"""松键余程临界值必须与所在地图的世界高度无关。只使用合成地形及速度。"""
from dataclasses import replace
from math import inf, nextafter
from types import SimpleNamespace
from unittest import TestCase

from src.kibo.patrol_mesh.apc_flight import Calibration, Fix, Flight, Hold, Profile, Rate


class FlightHeightBoundaryTest(TestCase):
    def airborne(self, target, *, floor_offset=0.):
        ground = target - 16.
        rate = Rate(8., 0., .1, .02)
        cal = Calibration("模拟", rate, rate, 10., verified=True)
        origin = Fix("xysg", (300., 400.), 1., .5, epoch=1)
        goal = (324., 400.)
        bands = ((ground, ground + 80.),)
        terrain = SimpleNamespace(
            region=origin.region, scale=origin.scale, ground=lambda xy: ground,
            profile=lambda a, b: Profile(ground, ground, ground + floor_offset,
                                         ground, bands, bands, b, 12.))
        flight = Flight(terrain, cal)
        flight.land(origin, cal.mount, grounded=True)
        return flight, origin, goal

    def test_exact_release_margin_is_inclusive_at_any_world_height(self):
        for target in (120.47, 0., -10.5, 240.):
            for sign in (-1, 1):
                with self.subTest(y=target, sign=sign):
                    flight, _, goal = self.airborne(target)
                    flight.y = target + sign * flight.cal.rise.speed * flight.overrun
                    self.assertEqual(flight.decide(goal, planned_y=target).action, "forward")

    def test_one_representable_step_outside_still_corrects(self):
        for sign, action in ((-1, "rise"), (1, "drop")):
            with self.subTest(sign=sign):
                target = 120.47
                flight, _, goal = self.airborne(target)
                boundary = target + sign * flight.cal.rise.speed * flight.overrun
                flight.y = nextafter(boundary, sign * inf)
                self.assertEqual(flight.decide(goal, planned_y=target).action, action)

    def test_clearance_and_error_budget_remain_mandatory(self):
        target = 120.47
        flight, _, goal = self.airborne(target, floor_offset=4.)
        flight.y = target - 1.2
        self.assertEqual(flight.decide(goal, planned_y=target).action, "rise")
        flight, _, goal = self.airborne(target)
        flight.y = target + 1.2
        flight.error = flight.max_error - 1.2
        with self.assertRaises(Hold):
            flight.decide(goal, planned_y=target)
        self.assertIsNone(flight.last)

    def test_next_leg_after_measured_maximum_delay_does_not_reverse(self):
        target = 120.47
        flight, start, goal = self.airborne(target)
        flight.y = target - 8.
        order = flight.decide(goal, planned_y=target)
        self.assertEqual(order.action, "rise")
        held = order.seconds + flight.overrun
        flight.observe(replace(start, time=start.time + held + .05), flight.cal.mount, order.action, held)
        self.assertAlmostEqual(flight.y, target + 1.2)
        self.assertEqual(flight.decide(goal, planned_y=target).action, "forward")

    def test_live_anchor_and_receipt_need_strict_positive_integer_epoch(self):
        for epoch in (True, 1., 0, -1, 2):
            flight, fix, goal = self.airborne(120.47)
            order = flight.decide(goal, planned_y=120.47)
            with self.subTest(epoch=epoch), self.assertRaises(Hold):
                flight.observe(replace(fix, epoch=epoch, time=fix.time+order.seconds+.1), flight.cal.mount,
                               order.action, order.seconds)
            self.assertIsNone(flight.last)
            self.assertIsNone(flight.pending)
            if epoch != 2:
                with self.assertRaises(Hold):
                    flight.land(replace(fix, epoch=epoch), flight.cal.mount, grounded=True)
        flight = Flight(flight.terrain, flight.cal, simulation=True)
        flight.land(replace(fix, epoch=0), flight.cal.mount, grounded=True)
        self.assertIsNotNone(flight.last)
        with self.assertRaises(Hold):
            flight.land(replace(fix, epoch=False), flight.cal.mount, grounded=True)
