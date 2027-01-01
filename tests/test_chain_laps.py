"""一遍一遍做的时候这一遍先做哪几样：只算数的那一半。"""
import json
import unittest

from src.kibo import chain
from src.kibo.chain import Done
from src.kibo.chain_laps import REDO, Laps, met_once


class Lap(unittest.TestCase):
    def test_once_a_day(self):
        laps = Laps("2026-12-30")
        self.assertEqual([0, 2], laps.due([0, 2]))
        laps.did(0, "2026-12-30", False)
        self.assertEqual([2], laps.due([0, 2]))
        self.assertFalse(laps.turn("2026-12-30"))
        self.assertTrue(laps.turn("2026-12-31"))
        self.assertEqual([0, 2], laps.due([0, 2]), "换了新的一批，都再做一回")

    def test_begun_yesterday_still_counts_as_yesterday(self):
        laps = Laps("2026-12-30")
        laps.turn("2026-12-31")
        laps.did(0, "2026-12-30", False)
        self.assertEqual([0], laps.due([0]))

    def test_begun_just_after_four(self):
        """4 点到 4:05 之间开始的，做的已经是新的一批：做成了的新一天不再做；没做成的，账翻过去以后照样要做，不能跟着昨天的补做数一起清掉。"""
        for again, due in ((False, []), (True, [0])):
            laps = Laps("2026-12-30")
            laps.did(0, "2026-12-31", again)
            laps.turn("2026-12-31")
            self.assertEqual(due, laps.due([0]))

    def test_tried_again_only_so_often(self):
        laps = Laps("2026-12-30")
        for n in range(REDO + 1):
            self.assertEqual([1], laps.due([1]), n)
            laps.did(1, "2026-12-30", True)
        self.assertEqual([], laps.due([1]))
        laps.turn("2026-12-31")
        laps.did(1, "2026-12-31", True)
        laps.did(1, "2026-12-31", False)
        self.assertEqual([], laps.due([1]), "补成了就不再补")

    def test_kept_over_a_restart(self):
        laps = Laps("2026-12-30", 3, before=[Done(chain.RUN, "跑图", met=(("left", "", "新芽山谷", "a"),), lap=2)])
        laps.did(0, "2026-12-30", True)
        self.assertEqual(laps, Laps.of(json.loads(json.dumps(laps.row()))))
        for bad in ({"lap": "3"}, {"before": [{"kind": 3}]}, {"days": {"甲": "x"}}, {"没有这一格": 1}):
            with self.assertRaises((ValueError, TypeError, KeyError)):
                Laps.of({**laps.row(), **bad})

    def test_one_special_is_told_once(self):
        """跑图标下来的，后面打奇波时抓到了：早上不能还写着它留在那里。"""
        rows = [Done(chain.RUN, "跑图", met=(("left", "", "甲", "a"), ("left", "", "乙", "b"), ("left", "", "丙", ""))), Done(chain.HUNT, "反复打奇波", met=(("caught", "", "甲", "a"),))]
        self.assertEqual([["b", ""], ["a"]], [[one[3] for one in row.met] for row in met_once(rows)])


if __name__ == "__main__":
    unittest.main()
