"""一个一个去的顺序：近的连着飞，远的传送，总用时短，一个不漏。"""
import math
import random
import unittest

from src.kibo.egg_tour import Leg, order, seconds


class TourTests(unittest.TestCase):
    def test_neighbours_are_flown_and_far_ones_teleported(self):
        doors = [("甲站", (0., 0.)), ("乙站", (5000., 0.))]
        spots = [(5100., 0.), (100., 0.), (300., 0.), (5300., 0.)]
        legs = order(spots, doors, 1.)
        self.assertEqual([0, 1, 2, 3], sorted(leg.spot for leg in legs))
        pairs = {(a.spot, b.spot) for a, b in zip(legs, legs[1:])}
        self.assertTrue({(1, 2), (0, 3)} <= pairs, legs)                      # 站边上的先去，再飞到旁边那个
        self.assertEqual({"甲站", "乙站"}, {leg.door[0] for leg in legs if leg.door})
        self.assertEqual(2, sum(leg.door is None for leg in legs))

    def test_starting_beside_one_saves_a_teleport(self):
        legs = order([(1000., 0.)], [("甲站", (0., 0.))], 1., start=(950., 0.))
        self.assertEqual([Leg(0, None)], legs)
        self.assertEqual(("甲站", (900., 0.)), order([(1000., 0.)], [("甲站", (900., 0.))], 1., start=(5000., 0.))[0].door)

    def test_beats_going_in_file_order_and_never_loses_one(self):
        for seed in range(20):
            r = random.Random(seed)
            place = lambda: (r.uniform(0, 2000), r.uniform(0, 2000))
            doors, spots = [(str(i), place()) for i in range(8)], [place() for _ in range(24)]
            legs = order(spots, doors, 1.)
            self.assertEqual(list(range(24)), sorted(leg.spot for leg in legs))
            plain = [Leg(i, min(doors, key=lambda door: math.dist(door[1], spots[i]))) for i in range(24)]
            self.assertLess(seconds(legs, spots, 1.), .8 * seconds(plain, spots, 1.))

    def test_nothing_to_do_and_no_doors(self):
        self.assertEqual([], order([], [("甲站", (0., 0.))], 1.))
        legs = order([(0., 0.), (100., 0.)], [], 1., start=(0., 10.))
        self.assertEqual([None, None], [leg.door for leg in legs])


if __name__ == "__main__":
    unittest.main()
