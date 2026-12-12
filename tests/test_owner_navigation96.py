import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from src.kibo.coverage import Coverage
from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld


class ReplayNavigation(unittest.TestCase):
    def make_nav(self, world):
        self.messages = []
        self.restart = Mock()
        self.route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)],
                           actions=[dict(x=1000, y=1000, key="up", dur=1)])
        nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                        lambda: world.time, self.messages.append, tick=.25, on_frozen=self.restart)
        nav.forward_held = lambda: world.holding
        return nav

    def test_still_map_then_move(self):
        world = SimWorld(obstacle=lambda w: w.time < 3)
        nav = self.make_nav(world)
        nav.frame = lambda: np.zeros((180, 320), dtype=np.uint8)
        nav.walk(self.route)
        self.restart.assert_not_called()
        self.assertEqual(sum("补按前 W=" in m for m in self.messages), 1)
        self.assertTrue(nav.owner_replay)
        self.assertEqual(nav.owner_actions, [])

    def test_moving_map_stale_coordinates(self):
        world = SimWorld(obstacle=lambda w: w.time < 3)
        nav = self.make_nav(world)
        frames = iter(range(10000))
        nav.frame = lambda: np.full((180, 320), 255*(next(frames)%2), dtype=np.uint8)
        nav.walk(self.route)
        self.restart.assert_called_once()

    def test_canopy_and_blind_lifts(self):
        for blind, pressed in ((True, False), (True, True), (False, False)):
            with self.subTest(blind=blind, pressed=pressed):
                world = SimWorld(obstacle=lambda w: not blind and w.time < 12)
                world.mounted = True
                nav = self.make_nav(world)
                nav.flight = FlightHeight()
                ticks = iter(range(100000))
                # 盲飞时画面在动 = 只是看不见小地图；画面不动 = 顶在岩壁/树上。Claude
                nav.frame = ((lambda: np.zeros((180, 320), dtype=np.uint8)) if pressed or not blind else
                             (lambda: np.random.default_rng(next(ticks)).integers(0, 255, (180, 320), dtype=np.uint8)))
                nav.state = lambda: replace(world.state(), fix=not (blind and nav.remaining_index == 1 and 3 < world.time < 25))
                lifts = []
                nav.camera_flat = lambda: (world.forward(False), world.sleep(4))
                nav.climb = lambda seconds: (lifts.append((world.time, world.holding)), world.sleep(seconds))[-1]
                nav.descend = world.sleep
                nav.walk(self.route)
                if blind:
                    # 1.0.7 节奏：调平 4 秒后滑行 7 秒抬一次，之后每 7 秒再抬，每点最多 3 次（2026-12-12 实跑恢复）。Claude
                    lifts = [(t, held) for t, held in lifts if 3 < t < 25]
                    self.assertGreaterEqual(len(lifts), 2)
                    self.assertLessEqual(len(lifts), 3)
                    self.assertGreaterEqual(lifts[0][0], 1 + 4 + 7)
                    self.assertGreaterEqual(lifts[1][0] - lifts[0][0], 7)
                    self.assertTrue(lifts[0][1])
                    self.assertGreater(nav.owner_lost_debt, 0)
                else:
                    self.assertTrue(any("顶住不动" in m for m in self.messages))

    def test_side_escape_after_lifts_fail(self):
        # 主人 2026-12-12：受困要聪明脱困——抬升无效后后退、再抬、斜着绕开，左右各一次，之后才交给传送。
        from types import SimpleNamespace
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.remaining_index = 3
        nav.owner_progress = 100.
        nav.owner_lost_debt = 0.
        calls = []
        nav.reverse = lambda seconds: calls.append(("back", seconds))
        nav._climb = lambda seconds, hover=False: (calls.append(("up", seconds, hover)), setattr(nav, "last_climb_m", 16.))
        nav.turn = lambda angle: calls.append(("turn", round(angle)))
        nav.forward = lambda on: calls.append(("w", on))
        nav.sleep = lambda seconds: calls.append(("sleep", seconds))
        state = SimpleNamespace(located=True, heading=0., x=0., y=0.)
        nav.state = lambda: state
        point = SimpleNamespace(x=0., y=-100.)  # 正前方
        self.assertTrue(nav._owner_side_escape(state, point, 1.))
        self.assertEqual(calls, [("w", False), ("back", 1.25), ("up", 2., True), ("turn", -60), ("w", True), ("sleep", 2.)])
        self.assertEqual(nav.owner_lost_debt, 16.)  # 多抬的高度记账，之后降回去
        self.assertEqual(nav.owner_repay_at, 150.)
        calls.clear()
        self.assertTrue(nav._owner_side_escape(state, point, 1.))
        self.assertIn(("turn", 60), calls)  # 第二次换另一侧
        self.assertFalse(nav._owner_side_escape(state, point, 1.))  # 同一航点最多两次
        nav.remaining_index = 4
        self.assertTrue(nav._owner_side_escape(state, point, 1.))  # 换了航点重新计数
        self.assertFalse(nav._owner_side_escape(SimpleNamespace(located=True, heading=None, x=0., y=0.), point, 1.))

    def test_side_escape_rechecks_position_before_advancing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        state = SimpleNamespace(located=True, heading=0., region="A", x=0., y=0.)
        for change in (dict(located=False), dict(heading=None), dict(region="B")):
            with self.subTest(change=change):
                nav = self.make_nav(SimWorld())
                nav.flight = FlightHeight()
                nav.remaining_index = 1
                nav.owner_progress = nav.owner_lost_debt = 0.
                nav.last_climb_m = 16.
                nav.state = lambda: SimpleNamespace(**(vars(state) | change))
                nav._climb, nav.reverse = Mock(), Mock()
                nav.turn, nav.forward, nav.sleep = Mock(), Mock(), Mock()
                self.assertTrue(nav._owner_side_escape(state, state, 1.))
                nav.forward.assert_called_once_with(False)
                nav.turn.assert_not_called()
                nav.sleep.assert_not_called()
                self.assertEqual(nav.owner_lost_debt, 16.)

    def test_repayment_and_recorded_climb(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.owner_repay_at = nav.owner_progress = 50
        nav.owner_lost_debt = 24
        nav.owner_index = 0
        nav.owner_actions = [dict(_s=80, key="down")]
        nav._descend = Mock(side_effect=lambda seconds: seconds)
        for expected in (8, 0):
            nav.flight.visual_recent = world.time, 45
            self.assertTrue(nav._owner_lift_back(1))
            self.assertEqual(nav.owner_lost_debt, expected)
            self.assertFalse(nav._owner_lift_back(1))
        nav.flight.visual_median = 100
        self.assertTrue(nav._owner_settle(1))
        nav.owner_actions.append(dict(_s=100, key="up"))
        nav.owner_lost_debt = 24
        nav.flight.visual_recent = world.time, 50
        self.assertFalse(nav._owner_lift_back(1))
        self.assertEqual(nav.owner_lost_debt, 24)  # 主人要爬升：先不还，但不再清零
        world.sleep(20)
        nav.flight.visual_median = 70
        self.assertFalse(nav._owner_settle(1))  # 略偏高且前方有主人爬升：不降

    def test_visual_availability_expires_mid_interval(self):
        book = Coverage([])
        self.assertEqual(book.replay_height(10, True, (10, 50)), 50)
        self.assertIsNone(book.replay_height(30, True, (10, 50)))
        self.assertEqual((book.visual_seconds, book.air_seconds), (15, 20))

    def test_short_key_preserves_visual_history_and_forward_gain(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.owner_route = self.route
        nav.owner_path = None
        nav.owner_index = nav.owner_progress = 0
        nav.owner_actions = [dict(_s=0, key="down", dur=.3)]
        nav.flight = FlightHeight()
        nav.flight.visual_recent = (0, 14)
        nav._descend = Mock()
        nav._climb = Mock()
        self.assertTrue(nav._owner_step(0, 0, 1))
        self.assertEqual(nav.flight.visual_epoch, 0)
        self.assertTrue(nav._owner_lift(1))
        nav._climb.assert_called_once_with(11 / 8)  # 补升秒数按 1.0.7 公式（实跑 2026-12-12 ×1.5 后森林里太低）

    def test_settle_gate_yields_to_climbs_and_long_descents(self):
        # Claude：2026-12-12 弗利斯第 3 段「偏高」降 2 秒后紧接主人降 4.5 秒落地被困；短下降照旧不拦。
        nav = self.make_nav(SimWorld())
        nav.owner_index = nav.owner_progress = 0
        for actions, expected in (([dict(_s=30, key="down", dur=.7)], False),
                                  ([dict(_s=30, key="down", dur=4.5)], True),
                                  ([dict(_s=30, key="up", dur=.4)], True),
                                  ([dict(_s=90, key="down", dur=4.5)], False)):
            with self.subTest(actions=actions):
                nav.owner_actions = actions
                gate = (nav._owner_key_ahead(1, key="up")
                        or nav._owner_key_ahead(1, key="down", min_dur=1.5))
                self.assertEqual(gate, expected)

    def test_refused_scan_is_discarded(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        sample = SimpleNamespace(region="模拟", x=10, y=20)
        service = Mock()
        task = SimpleNamespace(_notice_due=0, _owner_replay=True, _switch_count=0,
                               _switch_refused=False, _fed_notice=False, _pressed={"w"},
                               _holding=True, _last_digit=("2", 0), _pending_scan=(service, sample),
                               ocr=Mock(return_value=[SimpleNamespace(name="当前无法切换角色")]),
                               log_info=Mock())
        KiboRouteTask._route_notice(task, sample)
        service.record_scan.assert_not_called()
        self.assertIsNone(task._pending_scan)
        self.assertIn("上次数字键 2", task.log_info.call_args.args[0])
        task._notice_due = 0
        task._pending_scan = service, sample
        task.ocr.return_value = []
        KiboRouteTask._route_notice(task, sample)
        service.record_scan.assert_called_once_with(sample)
