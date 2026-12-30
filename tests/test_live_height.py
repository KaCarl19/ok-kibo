"""自动飞的时候人在多高：任务放、界面看（src/kibo/live_height.py）。地形是编的，不连游戏。"""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import numpy as np

from src.kibo import colliders, live_height
from src.kibo.live_height import Flight, LiveHeight


def ground(need=None):
    s = np.arange(0., 101., 2.)
    need = np.full(len(s), 40.) if need is None else need
    return NS(scale=.25, ahead=lambda path, reach: NS(s=s, surface=np.full(len(s), 20.), need=need))


class LiveHeightTests(unittest.TestCase):
    def setUp(self):
        self.t = 100.
        self.live = LiveHeight(clock=lambda: self.t)

    def put(self, x, z=35., region="xysg", y=0., low=20.):
        self.live.put(Flight(region, x, y, z, low, 2., ((x, y), (x + 400, y)), ground(), self.t))

    def test_now_is_only_now_and_only_here(self):
        self.assertIsNone(self.live.now("xysg"))
        self.put(0)
        self.assertEqual(self.live.now("xysg").above, 15.)
        self.assertIsNone(self.live.now("fls"))
        self.t += live_height.OLD_S + .1
        self.assertIsNone(self.live.now("xysg"))              # 传送、认不出位置：别把老的高度当成现在的

    def test_landing_keeps_the_line(self):
        self.put(0)
        self.put(100)
        self.live.rest()
        self.assertIsNone(self.live.now("xysg"))
        self.assertEqual(len(self.live.trail("xysg")), 2)
        self.live.clear()
        self.assertEqual(self.live.trail("xysg"), [])

    def test_trail_skips_standing_still(self):
        for x in (0, 1, 2, 3, 40):
            self.put(x)
        self.put(40, z=37.)
        self.assertEqual([row[0] for row in self.live.trail("xysg")], [0, 40, 40])

    def test_above_never_goes_below_ground(self):
        self.put(0, z=18.)
        self.assertEqual(self.live.now("xysg").above, 0.)

    def test_profile_stops_at_a_teleport(self):
        self.put(-4000)
        self.put(-40)
        self.put(0)
        found = live_height.profile(self.live.now("xysg"), self.live.trail("xysg"))
        self.assertEqual([round(row[0]) for row in found.behind], [-10, 0, 0])
        self.assertTrue(np.allclose(found.need, 40))

    def test_line_ahead_can_really_be_flown(self):
        need = np.where(np.arange(51) < 25, 20., 60.)
        flight = Flight("xysg", 0, 0, 80., 20., 2., ((0, 0), (400, 0)), ground(need), 0.)
        rise = np.diff(live_height.profile(flight).need) / 2
        self.assertGreaterEqual(rise.min(), -live_height.DOWN - 1e-6)
        self.assertLessEqual(rise.max(), live_height.UP + 1e-6)

    def test_profile_smooths_steps_but_never_dips_under_a_peak(self):
        need = np.full(51, 40.)
        need[20:22] = 60.
        flight = Flight("xysg", 0, 0, 35., 20., 2., ((0, 0), (400, 0)), ground(need), 0.)
        found = live_height.profile(flight)
        self.assertAlmostEqual(found.need[20], 60., delta=.01)
        self.assertLess(np.abs(np.diff(found.need)).max(), 6.)

    def test_under_you_is_the_rock_not_the_ground_below_it(self):
        rows = {(i, j): (5., 18.) for i in range(3, 6) for j in range(3, 6)}      # 6 米见方的岩台
        rows[8, 8] = 5., 30.                                                       # 一根树桩
        cells = [rows.get((i, j)) for i in range(10) for j in range(10)]
        table = colliders.Table(-10., -10., 10, 10, 2., np.r_[0, np.cumsum([one is not None for one in cells])], *(np.array([one[k] for one in cells if one], np.float32) for k in (0, 1)))
        data = NS(solids=table)
        look = lambda x, z, limit: live_height.under(data, [x], [z], limit, [5.])[0]
        self.assertEqual(look(-1., -1., 30.), 18.)
        self.assertEqual(look(-1., -1., 12.), 5.)             # 人在它底下：头顶上的不算
        self.assertEqual(look(7., 7., 40.), 5.)               # 一根树桩不算
        self.assertEqual(look(500., 7., 40.), 5.)             # 图外
        self.assertEqual(live_height.under(NS(), [0.], [0.], 40., [5.])[0], 5.)

    def test_no_terrain_no_profile(self):
        self.assertIsNone(live_height.profile(Flight("xysg", 0, 0, 35., 20., 2.)))

    def test_task_hands_over_what_it_already_knows(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        nav = NS(_exact_path=lambda x, y: [(x, y), (9, 9)], _exact=lambda: "地形")
        task = NS(_live_height=self.live)
        KiboRouteTask._show_height(task, nav, "xysg", (1, 2), (50., 3., 12., None))
        now = self.live._now
        self.assertEqual((now.z, now.ground, now.above, now.path, now.terrain), (50., 38., 12., ((1., 2.), (9., 9.)), "地形"))
        KiboRouteTask._show_height(task, nav, "xysg", (1, 2), None, airborne=True)
        self.assertIsNotNone(self.live._now)                  # 一时没认出位置，还在飞：等它自己过时
        KiboRouteTask._show_height(task, nav, "xysg", (1, 2), None, airborne=False)
        self.assertIsNone(self.live._now)

    def test_a_broken_display_never_stops_the_flight(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = NS(_live_height=Mock(put=Mock(side_effect=RuntimeError)))
        nav = NS(_exact_path=lambda x, y: [(x, y)], _exact=lambda: None)
        KiboRouteTask._show_height(task, nav, "xysg", (1, 2), (50., 3., 12., None))
        self.assertIsNone(task._live_height)
        KiboRouteTask._show_height(task, nav, "xysg", (1, 2), (50., 3., 12., None))
        KiboRouteTask._show_height(NS(), nav, "xysg", (1, 2), (50., 3., 12., None))

    def test_service_starts_clean_and_rests_at_the_end(self):
        from src.kibo.map_service import MapService
        service = MapService()
        self.assertIsInstance(service.height, LiveHeight)
        service.height.put(Flight("xysg", 0, 0, 35., 20., 2., at=service.height.clock()))
        service.set_route(None)
        self.assertIsNone(service.height.now("xysg"))
        self.assertEqual(len(service.height.trail("xysg")), 1)
        service.set_route(NS(region="xysg", waypoints=[NS(x=1, y=1), NS(x=2, y=2)]))
        self.assertEqual(service.height.trail("xysg"), [])
