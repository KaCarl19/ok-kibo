"""跑完以后哪些地方不用回去补（Coverage.covered）：按每只奇波真正站的高度算直线距离。"""
import unittest
from types import SimpleNamespace

import numpy as np

from src.kibo.coverage import Coverage
from src.kibo.snap import Stand


def stand(name, x, z=None, y=0.):
    return Stand(name, "某只", x, y, z)


def fly(book, ticks, z=130., sigma=1., ground=lambda x, y: 100.):
    """一米一个像素，ticks 是 [(秒, x)]；x 是 None 就是没认出位置。"""
    for t, x in ticks:
        if x is None:
            book.observe_bound(t, None, 1., None, None, "fls", None, None)
        else:
            book.observe_exact(t, (x, 0.), 1., z, sigma, max(0., z - 100.), ground)
    return book


STAY = [(t, 0.) for t in (0., .5, 1., 1.5)]


class CoveredTests(unittest.TestCase):
    def test_height_comes_with_the_place(self):
        """洞里的、树上的，官方资料写着脚下多高，不再拿地表顶替；没写的才去问地面。"""
        asked = []
        book = Coverage([stand("洞里", 0., 20.), stand("树上", 80., 160.), stand("地面", 0.)])
        fly(book, STAY, ground=lambda x, y: asked.append((x, y)) or 100.)
        self.assertEqual({"树上", "地面"}, book.covered())
        self.assertEqual({(0., 0.)}, set(asked))

    def test_near_the_edge_by_the_best_guess_is_good_enough(self):
        """确认要多留误差，所以边上几米的确认不了；可是按最好的估计已经在 100 米里看够了，专门再飞一趟不值得。"""
        book = fly(Coverage([stand("里面", 60., 100.), stand("边上", 93., 100.), stand("外面", 97., 100.)]), STAY)
        self.assertEqual({"里面"}, book.scanned)
        self.assertEqual({"里面", "边上"}, book.covered())
        self.assertEqual(["SCANNED", "ESTIMATED", "UNSCANNED"], [r["status"] for r in fly(Coverage([stand("里面", 60., 100.), stand("边上", 93., 100.), stand("外面", 130., 100.)]), STAY).rows()])

    def test_a_deep_place_below_the_line_is_not_taken_for_seen(self):
        """原来跑完按「离地一律 30 米」估：从谷底正上方飞过、差了 110 米，也当成看过，就不去补了。"""
        book = Coverage([stand("谷底", 0., 20.)])
        for t, x in STAY:
            book.observe_fixed(t, (x, 0.), 1.)
        fly(book, STAY)
        self.assertEqual({"谷底"}, book.fixed.scanned)
        self.assertEqual(set(), book.covered())

    def test_without_real_height_the_old_guess_still_counts(self):
        book = Coverage([stand("甲", 90.), stand("乙", 99.)])
        for t, x in STAY:
            book.observe_fixed(t, (x, 0.), 1.)
            book.observe_bound(t, (x, 0.), 1., None, None, "fls", None, None)
        self.assertEqual((set(), {"甲"}), (book.scanned, book.covered()))

    def test_a_break_starts_the_wait_again(self):
        for name, ticks, seen in (("一直在看", STAY, True), ("丢了一下定位", [(0., 0.), (.5, 0.), (.8, None), (1., 0.), (1.5, 0.), (2., 0.)], False),
                                  ("隔得太久", [(0., 0.), (.5, 0.), (2.5, 0.), (3., 0.)], False)):
            with self.subTest(name):
                self.assertEqual(seen, bool(fly(Coverage([stand("边上", 93., 100.)]), ticks).covered()))
        book = Coverage([stand("边上", 93., 100.)])
        fly(book, STAY[:2])
        book.interrupt(.7)
        self.assertEqual(set(), fly(book, STAY[2:]).covered())

    def test_standing_at_a_station_below_a_cliff(self):
        """传送落地站着看的那几拍：崖上高 78 米的那只，水平 88 米、直线 117 米，看不到。以前当成和自己一样高，记成确认扫到。"""
        def look(ground):
            book = Coverage([stand("崖上", 88., 178.), stand("平地", 88., 101.)], ground)
            for t in (0., .5, 1., 1.5):
                book.observe_bound(t, (0., 0.), 1., 0., None, "fls", SimpleNamespace(point=lambda x, y: (3, 0)), None)
            return book
        self.assertEqual({"平地"}, look(lambda x, y: 100.).scanned)
        self.assertEqual({"平地", "崖上"}, look(None).scanned)          # 没有地形数据的电脑照旧
        self.assertEqual({"平地"}, look(lambda x, y: 100.).covered())   # 站着看的不算「飞着时按真实高度估」，后一半还是照离地 30 米

    def test_the_ledger_of_a_map_uses_the_same_places_as_the_big_map(self):
        from unittest.mock import patch
        from src.kibo import snap, swept
        cells = SimpleNamespace(data=object(), height=lambda x, y: 55.)
        with patch.object(snap, "places", return_value=(stand("甲", 1., 2., 3.), stand("乙", 4.))), patch.object(swept, "cells_for", return_value=cells):
            book = Coverage.of("xysg")
            self.assertEqual(({"甲": (1., 3.), "乙": (4., 0.)}, {"甲": 2.}), (book.targets, book.bases))
            self.assertEqual(55., book.ground_at(0., 0.))
            cells.data = None
            self.assertIsNone(Coverage.of("xysg").ground_at)
        with patch.object(snap, "places", return_value=(stand("甲", 1.),)), patch.object(swept, "cells_for", side_effect=ValueError("数据坏了")):
            self.assertEqual((1, None), (len(Coverage.of("xysg").targets), Coverage.of("xysg").ground_at))      # 地形读不出来，也不能带停跑图

    def test_two_kibo_above_each_other(self):
        book = fly(Coverage([stand("上层", 50., 110.), stand("下层", 50., 10.)]), STAY)
        self.assertEqual({"上层"}, book.covered())

    def test_never_more_generous_than_the_map(self):
        """不用补的，大地图上（swept.py）至少是「可能扫到」：不会一边说没看过、一边又不去补。"""
        from src.kibo import swept
        dice, none = np.random.default_rng(5), np.zeros((0, 0))
        rows = [(str(i), float(dice.uniform(0, 1500)), float(dice.uniform(-90, 90)), float(dice.uniform(20, 180))) for i in range(200)]
        ground = SimpleNamespace(surface=SimpleNamespace(sample=lambda x, z: np.full(len(x), 100.)), world=lambda x, y: (x, y))
        places = swept.Spots.build(SimpleNamespace(data=ground, scale=1.), [(n, "某只", x, y, z) for n, x, y, z in rows])
        mine = Coverage([stand(n, x, z, y) for n, x, y, z in rows])
        book = swept.Book("xysg", "", swept.Cells("xysg", "", 1., none, none, none, none, ground), places)
        t = x = 0.
        while x < 1500:
            t, x = t + float(dice.uniform(.3, 1.8)), x + float(dice.uniform(3, 14))
            z, sigma = float(dice.uniform(105, 150)), float(dice.uniform(0, 6))
            mine.observe_exact(t, (x, 0.), 1., z, sigma, None, lambda *_: 100.)
            book.observe(t, x, 0., z=z, sigma=sigma)
        seen = {places.ids[i] for i in np.nonzero(book.seen >= swept.MAYBE)[0]}
        self.assertGreater(len(mine.covered()), 60)
        self.assertLessEqual(mine.covered(), seen)
        self.assertLessEqual(mine.scanned, mine.covered())


if __name__ == "__main__":
    unittest.main()
