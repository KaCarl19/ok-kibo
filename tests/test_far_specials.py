"""扫描范围大于 100 米：特殊奇波多半只在小地图边上看得出方向，标记本要标在对的刷新点上，一只就是一条，两只就是两条。全是造的方向。"""
import json
import math
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

from apmap.bsm import kibo_screen
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import bearing, scan_range, snap
from src.kibo.kibo_marks import AIMED, LEANING, KiboMarks, intersect, is_confirmed, is_likely, judge, recent_mark
from src.kibo.map_service import MapService
from src.kibo.snap import ICON_PX, Table

REGION, RIM_M = "fls", 43.
S = METERS_PER_PIXEL[REGION]


def at(east, south):
    """离 (4000, 4000) 往东、往南几米 → 底图像素。"""
    return 4000 + east / S, 4000 + south / S


def points(*spots):
    return Table([{"id": n, "x": at(*spot)[0], "y": at(*spot)[1], "ground": 0., "site": "群落", "expect": 1e-3, "kibo": [["某只", 1.]], "stand": [[*at(*spot), 0.]]}
                  for n, spot in enumerate(spots, 1)], S, "1")


class Flight:
    """真的 KiboMarks、真的换算。每秒四拍；切人以后图标亮几秒就灭，所以六拍里两拍没有。reach 是游戏现在扫多远，也是软件设的数。"""

    def __init__(self, test, reach, spawns, known=True, wobble=.5, metres=False):
        folder = TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        inside = scan_range.pretend(reach)
        inside.__enter__()
        test.addCleanup(inside.__exit__, None, None, None)
        self.reach, self.table, self.random, self.wobble, self.metres = reach, points(*spawns), random.Random(3), wobble, metres
        self.now, self.beat, self.path = 1800000000., 0, Path(folder.name) / "marks.json"
        self.store = KiboMarks(self.path, lambda: self.now, (lambda region, spots: snap.fix(region, spots, self.table)) if known else None)
        self.store.aimer = (lambda region, looks, reach: bearing.guess(region, looks, reach, self.table)) if known else None
        self.service, self.flown = MapService(self.store), []

    def go(self, path, kibos, speed=10.):
        for a, b in zip(path, path[1:]):
            steps = max(1, round(math.dist(a, b) / speed * 4))
            for k in range(steps):
                self.look(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps, kibos)
        return self

    def look(self, east, south, kibos):
        self.now, self.beat = self.now + .25, self.beat + 1
        fix = NS(region=REGION, **dict(zip("xy", at(east, south))))
        self.flown.append((self.now, REGION, fix.x, fix.y, True))
        if self.beat % 6 >= 4:
            return
        edges, near = [], []
        for e, s in kibos:
            away = math.dist((e, s), (east, south))
            if not 1. < away <= self.reach:
                continue
            way = math.atan2(e - east, south - s) + math.radians(self.random.gauss(0, 3. if self.random.random() < .1 else self.wobble))
            u, v = math.sin(way) * min(away, RIM_M) / S + ICON_PX[0], -math.cos(way) * min(away, RIM_M) / S + ICON_PX[1]          # 认图标的模板没裁在正中
            if away > RIM_M:
                u, v = math.sin(way) * bearing.RIM_PX + ICON_PX[0], -math.cos(way) * bearing.RIM_PX + ICON_PX[1]
            shown = None
            if self.metres and self.beat % 6 == 1 and away >= 10.:
                shown = .5, int(math.hypot(away, 25.))                        # 画面上读到了米数；它比人低二十五米
            x, y, edge, source, radius = kibo_screen.estimate(fix, (fix.x + u, fix.y + v, away > RIM_M), None, shown, reach=self.reach)
            (edges if edge else near).append((REGION, x, y, edge, .9, source, radius, (fix.x, fix.y, math.atan2(u, -v)) if edge else None))
        self.random.shuffle(edges)
        if edges or near:
            self.service._kibo_batch(self.service.generation, self.beat, tuple(edges), tuple(near), False)

    def seen(self):
        """用户看得到的几条：(星还是可能, 差几米以内的那只是第几只刷新点)。"""
        out = []
        for mark in [*self.store.marks(), *self.store.likely()]:
            x, y = snap.where(mark["x"], mark["y"], mark.get("snap"))
            off = [math.hypot(px - x, py - y) * S for px, py in zip(self.table.x, self.table.y)]
            out.append(("星" if is_confirmed(mark) else "可能", off.index(min(off)) + 1 if min(off) <= 12 else 0))
        return sorted(out)


SPAWNS = (200, 0), (260, 10), (-180, 60), (40, 250), (-90, -210), (150, 150), (20, -120), (-250, -40)


class OneFarAway(unittest.TestCase):
    def test_marked_on_the_right_point_from_directions_alone(self):
        """两百多米外的一只，从旁边飞过，一次都没飞近：标在它住的那个刷新点上，写「可能」，不算看准。"""
        for reach in (300, 500, 1000):
            for number, kibo in enumerate(SPAWNS, 1):
                with self.subTest(reach=reach, kibo=kibo):
                    flight = Flight(self, reach, SPAWNS).go([(-60, 60), (60, -60)] if abs(kibo[0]) < 200 else [(0, 70), (0, -70)], [kibo])
                    self.assertEqual([("可能", number)], flight.seen())
                    mark, = flight.store.likely()
                    self.assertEqual((AIMED, 12., number, False), (mark["source"], mark["radius"], mark["snap"]["id"], is_confirmed(mark)))

    def test_flown_up_to_it_turns_into_a_star(self):
        flight = Flight(self, 300, SPAWNS).go([(0, 60), (0, -60)], [(200, 0)])
        flight.go([(0, -60), (185, 0)], [(200, 0)])
        self.assertEqual([("星", 1)], flight.seen())
        self.assertEqual(1, len(flight.store.data["marks"]), "还是那一条，不另起")

    def test_guessed_wrong_then_seen_up_close(self):
        """头一眼一前一后两处都像，猜错了；飞过去看准的是后面那只：那条改过去，不留一个假问号。"""
        flight = Flight(self, 300, ((120, 0), (240, 0)))
        for _ in range(3):
            flight.look(0, 0, [(240, 0)])
        flight.go([(230, 30), (230, -30)], [(240, 0)])
        self.assertEqual([("星", 2)], flight.seen())
        self.assertEqual(1, len(flight.store.data["marks"]))

    def test_seen_by_its_marker_is_where_the_marker_says(self):
        """先照方向猜在后面那个刷新点，专门去看时照头上的标记推出来在前面：以后别的方向看过来，对的是推出来的那处，不另起一条。"""
        for source in (kibo_screen.SCREEN_SEEN, kibo_screen.SCREEN_ONLY):
            with self.subTest(source):
                flight = Flight(self, 300, ((0., -250.),)).go([(0, 60), (10, 0)], [(0., -100.)])
                flight.now += 1
                flight.store.observe(REGION, *at(0, -100), True, source=source, radius=15., frame_key=flight.now)
                for path in ([], [(0, 0), (0, 30)], [(100, 0), (150, -60)]):          # 刚推出来、还朝着那个刷新点飞、绕到旁边看
                    flight.go(path, [(0., -100.)])
                    mark, = flight.store.data["marks"]
                    self.assertEqual(source == kibo_screen.SCREEN_SEEN, is_confirmed(mark))
                    self.assertLess(math.dist(at(0, -100), snap.where(mark["x"], mark["y"], mark.get("snap"))) * S, 5, "路过时标的问号也画在推出来的那处")

    def test_metres_on_the_marker_help(self):
        """站着没动，一个方向上有两处：画面上读到米数，一下就分清。"""
        still = Flight(self, 300, ((120, 0), (240, 0)), wobble=.2)
        for _ in range(12):
            still.look(0, 0, [(240, 0)])
        self.assertGreater(still.store.marks(include_suspect=True)[0]["radius"], 12)
        read = Flight(self, 300, ((120, 0), (240, 0)), wobble=.2, metres=True)
        for _ in range(12):
            read.look(0, 0, [(240, 0)])
        mark, = read.store.marks(include_suspect=True)
        self.assertEqual((AIMED, 2), (mark["source"], mark["snap"]["id"]))
        self.assertIn((*at(0, 0), 241.), [(ray[0], ray[1], float(round(ray[3]))) for ray in mark["rays"] if len(ray) > 3])

    def test_no_spawn_data_still_crosses_the_lines(self):
        """没有刷新点资料的电脑：几条方向线交在哪就标在哪，不会都堆在猜的地方。"""
        flight = Flight(self, 300, SPAWNS, known=False, wobble=.2).go([(0, 80), (0, -80)], [(200, 0)])
        self.assertLessEqual(len(flight.store.likely()), 1)
        mark = max(flight.store.data["marks"], key=lambda mark: mark["hits"])
        self.assertLess(math.dist(snap.where(mark["x"], mark["y"]), at(200, 0)) * S, 45.)

    def test_a_real_one_is_not_written_off(self):
        """以前一律猜在七十来米外：真在两百多米外的，飞过猜的地方没看到，会被当成看错了收掉。"""
        flight = Flight(self, 300, SPAWNS).go([(-60, 0), (150, 60), (150, 120)], [(260, 10)])
        flight.go([(150, 120), (60, 60), (60, -60), (-60, -60)], [])
        self.assertEqual("", judge(flight.store.data["marks"][0], [flight.flown]))
        flight.go([(-60, -60), (250, 0), (290, 60)], [])
        self.assertIn("多半看错了", judge(flight.store.data["marks"][0], [flight.flown]), "真从它跟前飞过、没再看到，照旧收掉")


class SeveralAtOnce(unittest.TestCase):
    def test_two_on_the_rim_are_two(self):
        for pair in ((1, 3), (1, 6), (4, 6), (3, 8), (5, 7)):
            with self.subTest(pair=pair):
                flight = Flight(self, 300, SPAWNS).go([(-20, 70), (20, -70)], [SPAWNS[k - 1] for k in pair])
                self.assertEqual([("可能", k) for k in pair], flight.seen())

    def test_three_and_one_of_them_flown_up_to(self):
        flight = Flight(self, 500, SPAWNS).go([(0, 80), (0, -90), (12, -112)], [SPAWNS[0], SPAWNS[2], SPAWNS[6]])
        self.assertEqual([("可能", 1), ("可能", 3), ("星", 7)], flight.seen())

    def test_one_right_behind_a_star(self):
        """看准了近的那只以后，正后面又有一只：换个角度就分得出来，不会全算到近的头上。"""
        spawns = (0, 0), (0, -150), (120, 40)
        flight = Flight(self, 300, spawns).go([(0, 100), (0, 20)], [(0, 0)])
        flight.go([(0, 20), (70, 60), (140, 0)], [(0, 0), (0, -150)])
        self.assertEqual([("可能", 2), ("星", 1)], flight.seen())

    def test_one_is_never_more_than_one(self):
        """只有一只，随便怎么飞、远近来回：看得到的始终只有一条，标在对的地方。"""
        rng, extra, wrong = random.Random(11), 0, 0
        for trial in range(40):
            spawns = [(rng.uniform(-280, 280), rng.uniform(-280, 280)) for _ in range(25)]
            path = [(rng.uniform(-150, 150), rng.uniform(-150, 150)) for _ in range(4)]
            got = Flight(self, 300, spawns).go(path, [spawns[0]]).seen()
            extra += len(got) > 1
            wrong += any(number != 1 for _, number in got)
        self.assertLessEqual(extra, 1)
        self.assertLessEqual(wrong, 2)

    def test_two_are_found_as_two(self):
        rng, short, extra = random.Random(12), 0, 0
        for trial in range(40):
            spawns = [(rng.uniform(-280, 280), rng.uniform(-280, 280)) for _ in range(25)]
            while math.dist(spawns[0], spawns[1]) < 60:
                spawns[1] = rng.uniform(-280, 280), rng.uniform(-280, 280)
            path = [(rng.uniform(-150, 150), rng.uniform(-150, 150)) for _ in range(4)]
            got = Flight(self, 1000, spawns).go(path, spawns[:2]).seen()
            short += len(got) < 2
            extra += len(got) > 2
        self.assertLessEqual(short, 2)
        self.assertLessEqual(extra, 2)


class Around(unittest.TestCase):
    def test_deleted_ones_stay_deleted(self):
        """他说看错了的，远处的方向线又指过来，不再标出来。"""
        flight = Flight(self, 300, SPAWNS).go([(0, 60), (0, -60)], [(200, 0)])
        flight.store.delete(flight.store.likely()[0]["id"])
        flight.go([(0, -60), (0, 60)], [(200, 0)])
        self.assertEqual([], flight.store.likely())

    def test_a_deleted_one_does_not_hide_another_beyond_it(self):
        """删掉的那只近，后面差不多的方向上还有一只：几百米里同一边的不能都不收。"""
        flight = Flight(self, 300, SPAWNS).go([(0, 60), (0, -60)], [(200, 0)])
        flight.store.delete(flight.store.likely()[0]["id"])
        flight.go([(230, -140), (120, -60)], [(260, 10)])
        before = max(mark["hits"] for mark in flight.store.data["marks"])
        flight.go([(120, -60), (80, -40)], [(260, 10)])
        self.assertGreater(max(mark["hits"] for mark in flight.store.data["marks"]), before, "两只的方向只差几度，也还在记后面那只")

    def test_the_book_survives_going_back_to_100(self):
        """存着带米数的方向线，再把范围改回 100 米：照样读、照样记。"""
        flight = Flight(self, 300, SPAWNS, metres=True).go([(0, 60), (0, -60)], [(200, 0)])
        self.assertTrue(any(len(ray) == 4 for ray in json.loads(flight.path.read_text(encoding="utf8"))["marks"][0]["rays"]))
        with scan_range.pretend(100):
            again = KiboMarks(flight.path, lambda: flight.now)
            again.observe(REGION, *at(200, 0), True, ray=(*at(150, 60), .7), frame_key=9)
            self.assertEqual(1, len(again.likely()))
            self.assertIsNotNone(again.marks(include_suspect=True))

    def test_lines_cross_as_far_as_the_range(self):
        rays = [(*at(0, y), math.atan2(200, y)) for y in (60, 0, -60)]
        self.assertIsNone(intersect(rays, S))
        x, y, _ = intersect(rays, S, 300.)
        self.assertLess(math.dist((x, y), at(200, 0)) * S, 1.)

    def test_the_latest_one_is_found_far_off(self):
        """跑图总结、手动记位置时找「刚看到的那只」：范围大了，它可以在一百五十米以外。"""
        flight = Flight(self, 300, SPAWNS)
        flight.go([(20, 0), (0, 0)], [(20, -5)])
        near = flight.store.data["marks"][0]
        near.update(zip("xy", at(260, 10)), last=flight.now)
        state = NS(fix=True, region=REGION, **dict(zip("xy", at(0, 0))))
        self.assertIsNotNone(recent_mark(state, flight.store))
        with scan_range.pretend(100):
            self.assertIsNone(recent_mark(state, flight.store))

    def test_not_sure_which_point_but_surely_there(self):
        """一前一后两处分不清、可看了十几眼：照样画问号，差多少照实写，跑完有人去看。"""
        flight = Flight(self, 300, ((120, 0), (240, 0)), wobble=.2)
        for _ in range(20):
            flight.look(0, 0, [(240, 0)])
        mark, = flight.store.likely()
        self.assertEqual(LEANING, mark["source"])
        self.assertGreater(mark["radius"], 30.)
        self.assertNotIn("snap", mark)

    def test_likely_needs_more_than_a_glance(self):
        flight = Flight(self, 300, SPAWNS)
        for _ in range(3):
            flight.look(0, 0, [(200, 0)])
        self.assertFalse(any(map(is_likely, flight.store.data["marks"])))


if __name__ == "__main__":
    unittest.main()
