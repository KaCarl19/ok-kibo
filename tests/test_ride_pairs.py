"""排路线时，哪两处之间贴着地骑得过去：近的先算，算得太久就不算了，剩下的照旧飞（主线后面 29 处挤在一起，2026-12-29 实机排了 110 秒）。"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo import hunt_plan as hp


def spot(name, x):
    return hp.Spot(name, "xysg", name, float(x), 0., (("900001", 1),), stands=((float(x), 0., None),))


class RidePairsTests(unittest.TestCase):
    def setUp(self):
        self.now, self.asked, self.data = 0., [], NS(surface=NS(at=lambda *_at: 0.))
        self.enterContext(patch.object(hp.skim, "lane", self.lane))

    def lane(self, _data, a, b, **_more):
        self.asked.append(round(abs(a[0] - b[0])))
        self.now += 10.
        return (b,), [0., abs(a[0] - b[0])], ()

    def test_near_ones_first_and_only_so_long(self):
        spots = [spot("a", 0), spot("b", 100), spot("c", 130), spot("d", 150), spot("e", 900)]
        known = hp._rides(spots, self.data, None, {}, clock=lambda: self.now)
        self.assertEqual([20, 30, 50, 100], self.asked, "近的先算；离得太远的一对都不算")
        self.assertEqual(6, len(known), "没来得及算的也记着，后面不会又去算")
        self.assertEqual({None}, {known[frozenset(pair)] for pair in (("a", "c"), ("a", "d"))})
        self.assertIsNone(hp._ride(self.data, spots[2], spots[0], None, (), known))
        self.assertAlmostEqual(hp.SKIM_S + 20 / hp.SKIM_MPS, hp._ride(self.data, spots[2], spots[3], None, (), known), 0)
        self.assertEqual(4, len(self.asked))

    def test_dens_only_with_their_own(self):
        den = NS(name="洞")
        with patch.object(hp, "den_off", lambda *_a: ()):
            known = hp._rides([spot("a", 0), spot("b", 20), spot("c", 40)], self.data, None, {"a": den, "c": den}, clock=lambda: self.now)
        self.assertEqual({frozenset("ac")}, set(known))


if __name__ == "__main__":
    unittest.main()
