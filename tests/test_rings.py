"""响不响：同一只一分钟内不再响，冒出来的另一只照样响（玩家 2026-12-30：新芽山谷三次没提醒）。"""
import math
import unittest
from unittest.mock import patch

from apmap.bsm.special_kibo import SpecialKiboMonitor
from src.kibo.kibo_marks import METERS_PER_PIXEL
from src.kibo.rings import Rings
from test_two_specials import REGION, Flight, at

M = 1 / METERS_PER_PIXEL["xysg"]           # 一米是几格


def mark(name, x=0., sure=False, ray=None, **more):
    """x 是往东几米。sure：近处看准过。ray：人在往东几米的地方，朝哪边看（度，0 是北，90 是东）。"""
    rays = [(ray[0] * M, 0., math.radians(ray[1]))] if ray else []
    return dict(id=name, region="xysg", x=x * M, y=0., edge=not sure, precise_hits=2 * sure, hits=2, rays=rays, **more)


class RingTests(unittest.TestCase):
    def setUp(self):
        self.rings = Rings()

    def see(self, stamp, *marks, alerted=False):
        return self.rings.ring(list(marks), [one for one in marks if one and one["id"] and one["precise_hits"]], stamp, alerted)

    def test_another_one_right_after(self):
        """玩家那一趟：0 秒响过头一只，26 秒边上冒出第二只，26.5 秒看准。以前都不响。"""
        first, second = mark("甲", sure=True), mark("乙", 400., ray=(330., 90.))
        self.assertTrue(self.see(0., first, alerted=True))
        for t in (1., 5., 25.):
            self.assertFalse(self.see(t, first))
        self.assertFalse(self.see(26., second), "只看到一眼方向，再看一眼")
        self.assertTrue(self.see(26.5, second))
        for t in (27., 30., 80., 130.):
            self.assertFalse(self.see(t, first, second), "一直看着的不重复响")
        self.assertTrue(self.see(200., mark("乙", 400., sure=True)), "一分钟没看见，又见着了")

    def test_the_marker_overhead_rings_once(self):
        """照画面上的标记看到的：一只响一回，隔再久也不又响；近处早就看准过的星不响；后来近处看准了，还是它，也不响。"""
        one, star = mark("甲", source="照画面标记推的位置"), mark("星", 300., sure=True, source="照画面标记推的位置", float_at=5.)
        self.assertFalse(self.see(0., star, alerted=True))
        self.assertTrue(self.see(5., one, alerted=True))
        self.assertFalse(self.see(20., mark("甲", 5., sure=True)))
        self.assertFalse(self.see(200., one, alerted=True))
        self.assertFalse(self.see(210., mark("乙", 200., source="只有画面标记")), "路过顺眼看到的，地图进程不说响就不响")

    def test_the_marker_of_another_one_rings_inside_the_minute(self):
        """专门去看，照标记看到了：地图进程还在冷却（刚响过的是另一只，或者被旁边那颗星的标记占了）也要响一回。先前那一声就是它的，不又响。"""
        self.see(0., mark("甲", sure=True), alerted=True)
        other = mark("乙", 200., source="照画面标记推的位置", spotted=20.)
        self.assertTrue(self.see(20., other))
        self.assertFalse(self.see(21., other))
        self.assertFalse(self.see(60.5, other, alerted=True))
        self.see(100., asked := mark("丙", 400.), alerted=True)
        self.assertFalse(self.see(115., {**asked, "source": "照画面标记推的位置", "spotted": 115.}))

    def test_seen_clearly_rings_at_once(self):
        self.see(0., mark("甲", sure=True), alerted=True)
        self.assertTrue(self.see(5., mark("乙", 60., sure=True)))

    def test_the_same_one_getting_clearer_does_not_ring_twice(self):
        """远处只看到方向时响过，位置是猜的；飞近了在旁边几十米看准了，是同一只。"""
        self.see(0., mark("甲"), alerted=True)
        for t in (4., 30., 70., 120.):
            self.assertFalse(self.see(t, mark("乙", 50., sure=True)), "一直看着它，过了一分钟也不又响")
        self.assertTrue(self.see(121., mark("丙", 300., sure=True)))

    def test_flown_right_up_to_the_other_one(self):
        """头一只响的时候只看到方向，位置猜得再偏也就差三十来米。飞到跟前的那只离那里七十米，是另一只。"""
        self.see(0., mark("甲"), alerted=True)
        self.assertTrue(self.see(10., mark("乙", 70., sure=True)))

    def test_two_icons_in_one_look_are_two(self):
        """头一只只看到方向时响过，第二只就在旁边几十米：一拍里两个图标都在，就是两只。先前当成过同一只的也算。"""
        first, second = mark("甲", ray=(-70., 90.)), mark("乙", 50., ray=(-70., 60.))
        self.see(0., first, alerted=True)
        self.assertFalse(self.see(1., second) or self.see(1.25, second), "单独看到它，还分不清")
        self.assertFalse(self.see(2., first, second))
        self.assertTrue(self.see(2.25, first, second))
        self.setUp()
        self.see(0., first, alerted=True)
        self.assertTrue(self.see(2., first, mark("乙", 80., sure=True)), "近处看准的当场响")

    def test_it_walked_a_little(self):
        """看准过的那只走开几步，飞远了只剩方向，记成了新的一条：方向大致对得上，还是它。"""
        self.see(0., mark("甲", sure=True), alerted=True)
        for t, here, way in ((2., 100., 270.), (3., 100., 284.), (4., 20., 10.)):
            again = mark("乙", here - 71., ray=(here, way))
            self.assertFalse(self.see(t, again) or self.see(t + .25, again), (here, way))
        self.assertFalse(self.see(6., mark("丙", 20., sure=True), mark("甲", sure=True)), "一只画成两个图标的，隔得近")
        behind = mark("丁", 200., ray=(130., 90.))
        self.assertTrue(self.see(8., behind) or self.see(8.25, behind), "背对着它看到的")

    def test_the_ring_that_came_before_the_place(self):
        """没定出位置就先响了的，接着看到的那只就是它。认不出是哪个号的那几秒，标点没有编号。"""
        nameless = mark("")
        self.assertTrue(self.see(0., alerted=True))
        self.assertFalse(self.see(12., mark("甲", sure=True)))
        self.assertTrue(self.see(13., mark("乙", 300., sure=True)))
        self.setUp()
        self.assertTrue(self.see(0., nameless, alerted=True))
        for t in range(1, 80):
            self.assertFalse(self.see(float(t), nameless))
        self.assertFalse(self.see(80., mark("甲", sure=True)))
        self.setUp()
        self.see(0., alerted=True)
        self.assertTrue(self.see(61., mark("丙", 900., sure=True)), "隔太久，不是那一声")

    def test_moved_away_right_after(self):
        """没定出位置就响了，接着换了图、重新认位置：那边看到的不是它，要响。响过的那几只照旧记着。"""
        self.see(0., mark("老的", 900., sure=True), alerted=True)
        self.see(1., alerted=True)
        self.rings.lost()
        self.assertTrue(self.see(12., mark("甲", sure=True)))
        self.assertFalse(self.see(13., mark("老的", 900., sure=True)))

    def test_a_place_called_wrong_does_not_hide_the_next_one(self):
        """说过看错了的那一处又亮了一下：地图进程照旧响，可是后面真的那只也要响。"""
        self.assertTrue(self.see(0., None, alerted=True))
        self.assertTrue(self.see(6., mark("甲", 120., sure=True)))

    def test_the_map_process_does_not_ring_it_again(self):
        """标点这边先响了，下一拍地图进程才凑够两眼：还是那一只，不响两回。"""
        self.assertFalse(self.see(0., mark("甲", ray=(-70., 90.))))
        self.assertTrue(self.see(5., mark("甲", sure=True)))
        self.assertFalse(self.see(5.25, mark("甲", sure=True), alerted=True))
        self.assertTrue(self.see(6., mark("甲", sure=True), mark("乙", 300., ray=(230., 90.)), alerted=True), "它说响，又有新的，就响")

    def test_folded_into_an_old_star_and_out_again(self):
        """头一眼算到早先那颗星上（same_as），第二眼才分出来自己的编号：响过的认得出。"""
        self.assertTrue(self.see(0., mark("乙", 45., sure=True, same_as="老星"), alerted=True))
        self.assertFalse(self.see(.25, mark("乙", 45., sure=True)))
        self.setUp()
        self.see(0., mark("老星", sure=True), alerted=True)
        self.assertFalse(self.see(1., mark("乙", 45., sure=True, same_as="老星")))
        self.assertTrue(self.see(1.25, mark("乙", 45., sure=True)), "真是另一只的，第二眼响")


class Heard(Flight):
    """真的标点，真的地图进程冷却，合成的一趟：什么时候响。"""

    def __init__(self, test, seed):
        super().__init__(test)
        self.random.seed(seed)
        self.monitor, self.rang, usual = SpecialKiboMonitor(), [], self.service._kibo_batch
        self.monitor._current_day = lambda *_stamp: True

        def batch(generation, beat, edges, near, _alerted):
            stamp = beat / 4
            angles = [one[7][2] for one in edges]
            edges = tuple(one for one, stable in zip(edges, self.monitor.stable_edges(REGION, angles)) if stable)
            alerted = self.monitor.update(bool(edges or near), stamp, confirmed=bool(near))
            if edges or near or alerted:
                usual(generation, stamp, edges, near, alerted)
        self.service._kibo_batch = batch
        self.service.listeners.append(lambda event, stamp: self.rang.append(stamp) if event == "special_kibo" else None)


class FlyingTests(unittest.TestCase):
    def rings(self, path, kibos, more=lambda flight: None):
        out = []
        for seed in range(8):
            flight = Heard(self, seed)
            flight.go(path, kibos)
            more(flight)
            out.append(len(flight.rang))
        return out

    def test_one_is_one_ring_two_are_two(self):
        self.assertEqual([1] * 8, self.rings([(-300., 20.), (300., 20.)], [(0., 0.)]))
        self.assertEqual([2] * 8, self.rings([(-300., 20.), (500., 20.)], [(-100., 0.), (200., 40.)]))

    def test_it_walked_while_out_of_sight(self):
        """响过、看准了，五秒没看见，走开二十米，飞远了只在边上看得到方向：还是它。"""
        def later(flight):
            flight.beat += 20
            flight.go([(60., 0.), (95., 0.)], [(0., 20.)])
        self.assertEqual([1] * 8, self.rings([(-90., 5.), (5., 5.)], [(0., 0.)], later))

    def test_one_drawn_as_two_icons(self):
        """一只画成两个图标，隔十几米：从四十米外飞过去，一个在小地图里，另一个贴在边上。还是一只。"""
        for one, twin in (((0., -36.), (0., -23.)), ((0., -40.), (13., -40.)), ((0., -40.), (12., -44.)), ((0., -44.), (0., -31.))):
            with self.subTest(one=one, twin=twin):
                self.assertEqual([1] * 8, self.rings([(-300., 0.), (300., 0.)], [one, twin]))

    def test_two_close_together(self):
        """两只隔八十米：头一只在边上响过，第二只飞到跟前也要响。"""
        self.assertEqual([2] * 8, self.rings([(-95., 0.), (-60., 0.), (0., 60.), (0., 95.)], [(0., 0.), (0., 80.)]))


if __name__ == "__main__":
    unittest.main()
