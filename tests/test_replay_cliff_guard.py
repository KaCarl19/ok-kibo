import itertools
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.route import (FlightHeight, Navigator, Route, Stuck, Waypoint,
                            OWNER_SIDE_BACK_S, owner_actions_for)
from src.kibo.route_sim import SimWorld


class ReplayCliffGuardTest(unittest.TestCase):
    def setUp(self):
        self.world = w = SimWorld()
        w.mounted = True
        self.messages = []
        self.nav = n = Navigator(w.state, Mock(), w.forward, w.recover, w.sleep,
                                 lambda: w.time, self.messages.append, tick=.25,
                                 flight=FlightHeight(), climb=w.sleep, descend=w.sleep)
        n.owner_replay = True
        n.owner_touch = Mock(return_value=True)
        n.owner_actions, n.owner_index, n.owner_heights = [], 0, []
        n.owner_progress, n.owner_cum = 200., [0., 500.]
        n.owner_takeoff_s = None
        n.owner_cal_count = n.owner_cal_retry_s = n.owner_cal_s = 0
        n.owner_cal_unsafe_t = n.last_climb_end = -100.

    def test_missing_height(self):
        from src.kibo.route import OWNER_CAL_FALLBACK_M
        n = self.nav
        n.owner_touch.side_effect = lambda: setattr(n, "takeoff_pending", True) or True
        self.assertTrue(n._owner_calibrate(2))
        self.assertEqual(n._owner_takeoff_goal(), OWNER_CAL_FALLBACK_M)

    def test_aborted_probe_never_recovers_more_than_drop(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        n = self.nav
        sample = Mock(located=True, mounted=True, region="fls", x=1, y=2, m_per_px=2.)
        n.state = lambda: sample
        n.last_route_position = ("fls", 1, 2)
        n.owner_calibrating = True
        n.owner_cal_goal = 8
        task = Mock(_transfer_pending=False)
        task._in_combat.return_value = False
        for seconds in (.5, 9.2):
            n.flight.height = 0.
            task._descend_probe.return_value = ("下探中止", seconds, sample)
            with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), patch(
                    "src.tasks.KiboRouteTask.over_water", return_value=False):
                self.assertTrue(KiboRouteTask._owner_touch(task, n))
            self.assertAlmostEqual(n.flight.height, min(8, seconds * n.flight.down))  # #121：按校准目标回升

    def test_xysg01_rock(self):
        n = self.nav
        n.owner_route = Route.load(Path(__file__).resolve().parents[1] / "assets/routes/full/full-xysg-01.json")
        n.owner_actions = owner_actions_for(n.owner_route)
        n.owner_path, n.remaining_index = None, 27
        here = n._owner_track(4152, 2496)
        scale = 1203 / here
        n.owner_index = next(i for i, a in enumerate(n.owner_actions) if a["_s"] > here)
        climb = n.owner_actions[n.owner_index]
        self.assertEqual((climb["key"], climb["dur"]), ("up", 4.83))
        self.assertAlmostEqual((climb["_s"] - here) * scale, 196, delta=1)
        self.assertFalse(n._owner_calibrate(scale))
        n.owner_touch.assert_not_called()
        self.assertIn("长爬升", self.messages[-1])

    def test_xysg03_and_other_routes(self):
        n = self.nav
        for name in ("full-xysg-03", "自录"):
            n.owner_route = Route(name, "xysg")
            for gap in (74, 200, -37):
                n.owner_index = int(gap < 0)
                n.owner_actions = [dict(key="up", dur=4.0, _s=200 + gap / 2)]  # #121：200 米保护只对崖壁级长爬升
                self.assertFalse(n._owner_calibrate(2))
        n.owner_touch.assert_not_called()

    def _run_overhang(self, missing=False):
        n, w = self.nav, self.world
        w.obstacle = lambda world: True
        actions = []
        def restart():
            if w.missing:
                actions.append("restart")
                w.missing = 0
        n.on_frozen = restart
        n.forward_held = lambda: w.holding
        ticks = itertools.count()
        n.frame = lambda: np.full((180, 320), 180 * (next(ticks) % 2), dtype=np.uint8)
        def climb(sec):
            if w.holding or actions:  # 忽略起飞
                actions.append("lift" if w.holding else "hover")
            if missing and w.holding:
                w.missing = 1
            w.sleep(sec)
        n.climb = climb
        n.reverse = lambda sec: actions.append(("back", w.holding, sec))
        n.turn = lambda angle: actions.append(angle) if angle else None
        with self.assertRaises(Stuck):
            n.walk(Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)], replay=True))
        self.assertTrue(any("左右侧绕后仍不动" in msg for msg in self.messages))
        return actions

    def test_frozen_with_moving_map(self):
        back = ("back", False, OWNER_SIDE_BACK_S)
        # 后退没有位移，既不能继续抬升也不能盲转。
        self.assertEqual(self._run_overhang(), ["lift", back, back])

    def test_missing_heading_before_side_escape(self):
        self.assertEqual(self._run_overhang(missing=True)[:3],
                         ["lift", "restart", ("back", False, OWNER_SIDE_BACK_S)])

    def test_distant_retry(self):
        n, w = self.nav, self.world
        n.flight.teleport_pending = n.flight.retry_transfer = True
        checks = []
        n._owner_settle = lambda scale: checks.append(w.y) or False
        n.walk(Route("回放", "模拟", [Waypoint(0, -250), Waypoint(0, -350)], replay=True),
               teleported=True)
        self.assertAlmostEqual(n.flight.height, 60)
        self.assertLessEqual(checks[0], -190)
        self.assertTrue(any("已接近断点" in m for m in self.messages))
