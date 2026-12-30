"""露面以前，那个方向是不是已经看过几眼、都没有它：看过的才算刚冒出来。"""
from types import SimpleNamespace
from unittest import TestCase, main

from src.kibo.battle import heads, play


def looking(looks, pan=0.):
    """looks：[(什么时候, 镜头对着哪边)]"""
    seen = heads.Heads()
    seen.pan = pan
    seen.looks.extend(looks)
    return seen


def judge(seen, head, began=9.9):
    """play.Play._popped 只用到这几样。began：刚落地，照老样子一律当成本来就在。"""
    game = SimpleNamespace(heads=seen, began=began, pops={}, scouted=False, _same_one=lambda head, t: False, _pressed=lambda: float("-inf"))
    return play.Play._popped(game, head, head.born)


def plate(way=0., born=10., size=1.35, x=960., y=300.):
    return heads.Head(way, x, y, born, born, 0., size=size)


STARE = [(9., 0.), (9.3, 0.), (9.6, 0.), (9.9, 0.)]


class WatchedTests(TestCase):
    def test_looked_there_and_it_was_not_there(self):
        self.assertTrue(judge(looking(STARE), plate()), "镜头刚动过，可那边一直看着、没有它：是刚冒出来的")

    def test_never_looked_there(self):
        self.assertFalse(judge(looking([(at, 120.) for at, _ in STARE]), plate()), "刚转过来才看到：本来就在")
        self.assertFalse(judge(looking([]), plate()))

    def test_one_missed_look_is_not_enough(self):
        self.assertFalse(judge(looking([(9.95, 0.)]), plate()), "名牌常漏看一眼")
        self.assertFalse(judge(looking([(9.9, 0.), (9.93, 0.), (9.96, 0.)]), plate()), "三眼挨得太近，算一下子")

    def test_old_looks_do_not_count(self):
        self.assertFalse(judge(looking([(7., 0.), (7.4, 0.), (7.8, 0.)]), plate()))

    def test_far_away_or_at_the_edge_was_only_too_small_to_read(self):
        self.assertFalse(judge(looking(STARE), plate(size=.7)))
        self.assertFalse(judge(looking(STARE), plate(x=1850.)))

    def test_off_is_the_old_way(self):
        was, play.WATCHED = play.WATCHED, 0
        try:
            self.assertFalse(judge(looking(STARE), plate()))
        finally:
            play.WATCHED = was

    def test_every_look_is_noted(self):
        seen = heads.Heads()
        for k in range(100):
            seen._match([], float(k), 5.)
        self.assertEqual((len(seen.looks), seen.looks[-1]), (60, (99., 5.)))


if __name__ == "__main__":
    main()
