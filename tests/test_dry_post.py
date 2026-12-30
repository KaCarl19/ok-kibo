"""站内走到跟前时短距离也不能把水面或没有高度的格子当成干地。"""
import math
from unittest import TestCase

from src.kibo import game_data, hunt_plan
from tests import test_hunt_plan as fixture


def flat():
    return fixture.GroundTests.land(lambda x, z: x * 0.)


class ShortApproach(TestCase):
    def test_wet_short_destination_does_not_depend_on_slope_pairs(self):
        field = flat()
        field.flags[:, 100:] = game_data.WATER
        for distance in (.1, .5, 1., 1.5, 1.99, 2., 2.01, 3., 4.):
            for drop in (False, True):
                with self.subTest(distance=distance, drop=drop):
                    self.assertFalse(hunt_plan._walkable(field, (-distance, 0.), (0., 0.), None, drop))

    def test_short_edge_cannot_manufacture_dry_land_in_a_lake(self):
        field = flat()
        field.flags[:] = game_data.WATER
        for goal in (0., .5, 1., 2., 4., 8., 12., 15.):
            with self.subTest(goal=goal):
                self.assertEqual([], hunt_plan.posts(field, (0., 0.), ((goal, 0., 0.),), drop=True))

    def test_due_north_water_stays_wet_when_coming_from_the_side(self):
        field = flat()
        field.flags[101, 100] = game_data.WATER
        self.assertEqual([], hunt_plan.posts(field, (-1., .7), ((.25, 1.5, 0.),), edge=False))

    def test_short_missing_height_including_boundary(self):
        field = flat()
        field.surface.values[100, 101] = game_data.NODATA
        self.assertFalse(hunt_plan._walkable(field, (0., 0.), (1.25, .25), None))
        self.assertFalse(hunt_plan._walkable(field, (99.5, 0.), (100.1, 0.), None))

    def test_invalid_pose_is_not_an_approach(self):
        field = flat()
        for a, b in (((math.nan, 0.), (0., 0.)), ((1., 0.), (math.inf, 0.))):
            with self.subTest(a=a):
                self.assertFalse(hunt_plan._walkable(field, a, b, None))

    def test_approach_is_allowed_to_leave_shallow_water(self):
        field = flat()
        field.flags[:, :100] = game_data.WATER
        for x in (0., .25, 1., 8.):
            self.assertTrue(hunt_plan._walkable(field, (-.4, 0.), (x, 0.), None))
        self.assertTrue(hunt_plan._walkable(field, (0., 0.), (0., 0.), None))
        self.assertFalse(hunt_plan._walkable(field, (-.4, 0.), (.3, 0.), lambda x, z: x >= .2))

    def test_short_is_allowed_to_find_a_real_near_bank(self):
        field = flat()
        field.flags[:, 101:] = game_data.WATER
        (at,) = hunt_plan.posts(field, (-1.25, 0.), ((4., 0., 0.),), drop=True)
        self.assertEqual((0., 0.), at)

    def test_posts_skips_the_edge_search_without_a_finite_origin(self):
        field = flat()
        for start, goal in (((math.inf, 1.), (0., 0., 0.)), ((math.nan, 2.), (0., 0., 0.)),
                            ((0., 0.), (1., math.nan, 0.))):
            with self.subTest(origin=start):
                self.assertEqual([], hunt_plan.posts(field, start, (goal,), drop=True))

    def test_invalid_station_does_not_hide_an_independent_dry_one(self):
        field = flat()
        self.assertEqual([(3., 0.)], hunt_plan.posts(field, (0., 0.), ((math.nan, 1., 0.), (3., 0., 0.))))
