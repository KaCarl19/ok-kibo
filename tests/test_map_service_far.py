"""定位线程这边：远处那只特殊奇波不一路响、不当成就在旁边，标记本不越记越长（src/kibo/map_service.py）。方向全是造的，标点、响不响、远近都是真的代码。"""
import math
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apmap.bsm.render import METERS_PER_PIXEL
from apmap.bsm.special_kibo import SpecialKiboMonitor
from src.kibo import far_sight, scan_range
from src.kibo.kibo_marks import KiboMarks
from src.kibo.map_service import MapService
from tests.test_far_sight import ICON_PX, REGION, at, raw

GUESS_M = 71.5                  # 边上只有方向的，扫描范围 100 米时一律猜在这么远


class Trip:
    """真的 MapService、真的标记本、地图进程真的冷却。每秒四拍，图标几百米外就看得到。"""

    def __init__(self, test, seed=3):
        folder = Path(test.enterContext(TemporaryDirectory()))
        test.enterContext(scan_range.pretend(100))
        test.enterContext(patch.object(far_sight, "PATH", folder / "kibo_far.json"))
        test.enterContext(patch.object(far_sight, "_switch", (-math.inf, True)))
        self.now, self.beat, self.random, self.rang = 1_800_000_000., 0, random.Random(seed), []
        self.store = KiboMarks(folder / "marks.json", lambda: self.now)
        self.service, self.monitor = MapService(self.store), SpecialKiboMonitor()
        self.monitor._current_day = lambda *_stamp: True
        self.service.listeners.append(lambda event, stamp: self.rang.append(self.now) if event == "special_kibo" else None)

    def look(self, me, kibos, lost=False):
        self.now, self.beat = self.now + .25, self.beat + 1
        edges, near, here = [], [], at(*me)
        for it in () if lost else kibos:
            way = raw(me, it, self.random.gauss(0, .6))
            if math.dist(me, it) > 43.:
                true = far_sight.true_way(way)
                edges.append((REGION, *at(me[0] + GUESS_M * math.sin(true), me[1] + GUESS_M * math.cos(true)), True, .9, "小地图边缘方向", 36., (*here, way)))
            else:
                near.append((REGION, *(v + off for v, off in zip(at(*it), ICON_PX)), False, .9, "小地图图标推算", 8., None))
        edges = [one for one, stable in zip(edges, self.monitor.stable_edges(REGION, [one[7][2] for one in edges])) if stable]
        alerted = self.monitor.update(bool(edges or near) or lost and bool(kibos), self.beat / 4, confirmed=bool(near))
        if edges or near or alerted:
            self.service._kibo_batch(self.service.generation, self.beat / 4, tuple(edges), tuple(near), alerted)
        return alerted

    def go(self, *path, kibos, speed=10.):
        for a, b in zip(path, path[1:]):
            steps = max(1, round(math.dist(a, b) / speed * 4))
            for k in range(steps):
                self.look(tuple(p + (q - p) * k / steps for p, q in zip(a, b)), kibos)
        return self


class FarAwayTests(unittest.TestCase):
    def test_it_rings_once_and_does_not_stop_the_next_group(self):
        """七百米外一只，直着飞四百米：只响头一回，落地的时候不当成就在旁边。"""
        trip = Trip(self).go((-200., 0.), (200., 0.), kibos=[(0., 700.)])
        self.assertLessEqual(len(trip.rang), 1)
        self.assertFalse(trip.service.beside())
        self.assertLessEqual(len(trip.store.data["marks"]), 3)

    def test_proved_while_the_notice_is_still_up(self):
        """刚响过，飞几秒就证明它远：提醒要留八秒，这八秒里也不当成就在旁边。"""
        trip = Trip(self)
        for _ in range(3):                          # 头一眼不算，连着两眼同一个方向才响
            trip.look((-40., 0.), [(0., 700.)])
        self.assertEqual(1, len(trip.rang))
        self.assertTrue(trip.service.beside(), "还说不准的时候照旧")
        trip.go((-40., 0.), (30., 0.), kibos=[(0., 700.)])
        self.assertLess(trip.now - trip.rang[0], 8.)
        self.assertFalse(trip.service.beside())

    def test_a_near_one_still_rings(self):
        """八十米外的照旧响，飞近看准也响；远处还有一只的时候，近的照样响、照样算在旁边。"""
        for far in ((), ((0., 900.),)):
            with self.subTest(far=len(far)):
                trip = Trip(self).go((-300., 0.), (-120., 0.), kibos=far)
                told = len(trip.rang)
                trip.go((-90., 0.), (-60., 0.), kibos=(*far, (0., -60.)))
                self.assertGreater(len(trip.rang), told)
                self.assertTrue(trip.service.beside())
                trip.go((-60., 0.), (-24., -36.), kibos=(*far, (0., -60.)))         # 到了三十来米，图标进到圆里
                self.assertTrue(trip.service.beside())
                self.assertEqual(1, sum(mark["precise_hits"] > 0 for mark in trip.store.data["marks"]))

    def test_far_from_where_it_was_proved(self):
        """在一处证明了远的那只，飞开两百米，它那个扇面里有一只八十米外的：眼前这一拍说不准，照旧响、照旧算在旁边。"""
        trip = Trip(self).go((-60., 0.), (60., 0.), kibos=[(0., 400.)])
        trip.go((60., 0.), (260., 0.), kibos=[])
        (one,) = trip.service.far._known
        told, me = len(trip.rang), (260., 0.)
        _, way, _ = trip.service.far._from(one, *at(*me))[0]
        for _ in range(5):
            trip.look(me, [(me[0] + 80. * math.sin(way), 80. * math.cos(way))])
        self.assertGreater(len(trip.rang), told)
        self.assertTrue(trip.service.beside())

    def test_a_teleport_starts_the_way_afresh(self):
        """传送走的是 _next_generation：走过的路从头记，证明过的那一只还在原处，留着。"""
        trip = Trip(self).go((-60., 0.), (60., 0.), kibos=[(0., 700.)])
        far = trip.service.far
        known = far._known
        self.assertTrue(known and far._beats)
        trip.service._next_generation()
        self.assertEqual((known, 0), (far._known, len(far._beats)))

    def test_an_alert_that_names_no_place(self):
        """刚传送过来还没认出自己在哪就响了，边上、近处都是空的：照旧响、照旧算在旁边。早先证明过远处有一只的也一样。"""
        for before in ((), ((-60., 0.), (60., 0.))):
            with self.subTest(before=bool(before)):
                trip = Trip(self)
                if before:
                    trip.go(*before, kibos=[(0., 700.)])
                told = len(trip.rang)
                trip.now += 70.
                trip.beat += 280
                trip.service._kibo_batch(trip.service.generation, trip.beat / 4, (), (), True)
                self.assertEqual(told + 1, len(trip.rang))
                self.assertTrue(trip.service.beside())

    def test_its_marks_do_not_pile_up(self):
        """来回飞十分钟，远处一直有一只：标记本就那么几条。"""
        trip = Trip(self).go(*[(-150. + 300. * (n % 2), 0.) for n in range(21)], kibos=[(0., 700.)])
        self.assertLess(len(trip.store.data["marks"]), 12)
        self.assertLess(len(trip.rang), 4)

    def test_another_account_or_the_switch(self):
        """换了游戏号，标记换了一份：先前证明过的不算了。开关关掉的，和以前一样。"""
        trip = Trip(self).go((-60., 0.), (60., 0.), kibos=[(0., 700.)])
        look = REGION, *at(60., 0.), raw((60., 0.), (0., 700.))
        self.assertTrue(trip.service.far_today().covers(*look))
        trip.store.reload()
        self.assertFalse(trip.service.far_today().covers(*look))
        with patch.object(far_sight, "ON", False):
            trip = Trip(self).go((-200., 0.), (200., 0.), kibos=[(0., 700.)])
            self.assertGreaterEqual(len(trip.rang), 1)
            self.assertFalse(trip.service.far_today().covers(REGION, *at(200., 0.), raw((200., 0.), (0., 700.))), "关着就什么都不证明")

    def test_something_breaks_while_measuring(self):
        """算远近的时候出了错：当说不准，照旧响、照旧标，别的不耽误。"""
        trip = Trip(self)
        with patch.object(far_sight.FarSight, "see", side_effect=RuntimeError("坏了")), self.assertLogs("src.kibo.map_service", "ERROR"):
            trip.go((-20., 0.), (20., 0.), kibos=[(0., 700.)])
        self.assertEqual(1, len(trip.rang))
        self.assertTrue(trip.store.data["marks"])


if __name__ == "__main__":
    unittest.main()
