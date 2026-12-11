import unittest
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo.teleport import nearest_transfer, register, screen_to_world, world_to_screen


class TeleportTest(unittest.TestCase):
    def test_task_verifies_selection_before_teleport(self):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer",
                                category="transfer", name="节点Ａ")
        origin = SimpleNamespace(located=True, region="xysg", x=1400, y=2000, m_per_px=.25)
        atlas = SimpleNamespace(points=[point])
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:, 960:] = 235  # 右侧传送点面板（浅色）
        frame[655:680, 998:1229] = 50  # 深色「传送」按钮
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)  # 大世界画面（有纹理）
        for title in ("节点 A", "", "其他节点"):
            with self.subTest(title=title):
                task = Mock()
                task._map_title_visible.side_effect = lambda frame=None: frame is not game
                task._panel_visible = task_type._panel_visible
                task._loading_screen = task_type._loading_screen
                # 点了「传送」后地图关闭，画面回到游戏
                task.next_frame.side_effect = lambda t=task: (
                    game if any(c.args == (.871, .926) for c in t.click.call_args_list) else frame if t.click.called else np.zeros_like(frame))
                task.ocr.return_value = [SimpleNamespace(name=title)]
                state = Mock(side_effect=[origin, SimpleNamespace(located=True, region="xysg",
                                                                  x=2010, y=2000)])
                with patch("src.kibo.susu.load", return_value=atlas), patch("apmap.bsm.mapdata.MapData"), patch(
                    "src.kibo.teleport.register", side_effect=[
                        (1, (1400, 2000), .7), (1, (1900, 2000), .7), (1, (2000, 2000), .7)
                    ]
                ):
                    if title == "其他节点":
                        with self.assertRaisesRegex(RuntimeError, "标题"):
                            task_type._teleport_to_start(task, route, state)
                        task._close_map_ui.assert_called_once()
                        self.assertEqual(task.click.call_count, 1)
                    else:
                        self.assertTrue(task_type._teleport_to_start(task, route, state))
                        task.click.assert_called_with(.871, .926)
                    task.swipe_relative.assert_called_once()

    def test_retries_teleport_button_until_map_closes(self):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer",
                                category="transfer", name="节点A")
        origin = SimpleNamespace(located=True, region="xysg", x=1400, y=2000, m_per_px=.25)
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[:, 960:] = 235
        panel[655:680, 998:1229] = 50
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)  # 大世界画面（有纹理）
        for presses_needed, ok in ((2, True), (99, False)):
            with self.subTest(presses_needed=presses_needed):
                task = Mock()
                task._map_title_visible.side_effect = lambda frame=None: frame is not game
                task._panel_visible = task_type._panel_visible
                task._loading_screen = task_type._loading_screen
                presses = lambda t=task: sum(c.args == (.871, .926) for c in t.click.call_args_list)
                task.next_frame.side_effect = lambda: game if presses() >= presses_needed else panel if task.click.called else np.zeros_like(panel)
                task.ocr.return_value = [SimpleNamespace(name="节点A")]
                state = Mock(side_effect=[origin, SimpleNamespace(located=True, region="xysg", x=2010, y=2000)])
                with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), \
                        patch("apmap.bsm.mapdata.MapData"), patch("src.kibo.teleport.register", side_effect=[
                            (1, (1400, 2000), .7), (1, (1900, 2000), .7), (1, (2000, 2000), .7)]):
                    if ok:
                        self.assertTrue(task_type._teleport_to_start(task, route, state))
                        self.assertEqual(presses(), 2)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "没有反应"):
                            task_type._teleport_to_start(task, route, state)
                        self.assertEqual(presses(), 3)
                        task._close_map_ui.assert_not_called()

    def test_panel_visible(self):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            visible = runpy.run_path(str(path))["KiboRouteTask"]._panel_visible
        panel = np.full((1080, 1920, 3), 60, dtype=np.uint8)
        panel[:, 1478:] = 235
        panel[983:1020, 1497:1843] = 50  # 深色「传送」按钮
        self.assertTrue(visible(panel))
        self.assertFalse(visible(np.full((1080, 1920, 3), 60, dtype=np.uint8)))  # 回到游戏画面
        self.assertFalse(visible(np.full((1080, 1920, 3), 250, dtype=np.uint8)))  # 白色加载画面
        self.assertFalse(visible(None))

    def test_loading_screen(self):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            loading = runpy.run_path(str(path))["KiboRouteTask"]._loading_screen
        frame = np.full((1080, 1920, 3), 180, dtype=np.uint8)
        frame[810:] = 22  # 下方深色提示栏
        frame[835:855, 740:1170] = 200  # 提示文字（在检测区下方）
        self.assertTrue(loading(frame))
        self.assertTrue(loading(np.zeros((1080, 1920, 3), dtype=np.uint8)))  # 黑屏过渡
        world = np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
        self.assertFalse(loading(world))
        self.assertTrue(loading(np.full_like(frame, 255)))
        self.assertFalse(loading(None))

    def test_coordinates(self):
        size, center, point = (1280, 720), (1400, 300), (1200, 600)
        screen = world_to_screen(point, center, .75, size)
        self.assertEqual(screen, (490, 585))
        self.assertEqual(screen_to_world(screen, center, .75, size), point)

    def test_transfer_filters(self):
        def marker(x, sub="transfer", region="xysg", category="transfer"):
            return SimpleNamespace(x=x, y=0, sub=sub, region=region, category=category)

        good = marker(400, "subTransfer")
        points = [marker(1, "sceneBorderTransfer"), marker(2, region="fls"),
                  marker(3, category="other"), marker(500), good]
        data = SimpleNamespace(points=points)
        self.assertIs(nearest_transfer(data, "xysg", 0, 0), good)

    def test_skips_scene_entrance_transfers(self):
        entrance = SimpleNamespace(x=100, y=0, sub="transfer", region="xysg", category="transfer")
        border = SimpleNamespace(x=150, y=0, sub="sceneBorderTransfer", region="xysg", category="transfer")
        normal = SimpleNamespace(x=400, y=0, sub="transfer", region="xysg", category="transfer")
        data = SimpleNamespace(points=[entrance, border, normal])
        self.assertIs(nearest_transfer(data, "xysg", 0, 0), normal)
        self.assertIsNone(nearest_transfer(data, "xysg", 1200, 0))

    def test_registration_with_panel(self):
        texture = np.random.default_rng(27).integers(0, 256, (1800, 1800, 3), dtype=np.uint8)
        atlas = SimpleNamespace(original_crop=lambda l, t, r, b: texture[t:b, l:r])
        frame = cv2.resize(texture[650:950, 750:1150], (600, 450))
        frame[:, 440:] = 255
        scale, center, score = register(frame, atlas, (900, 900), (.75, 1, 1.5))
        self.assertEqual(scale, 1.5)
        np.testing.assert_allclose(center, (950, 800), atol=2)
        self.assertGreater(score, .45)
        self.assertIsNone(register(np.zeros_like(frame), atlas, (900, 900), (1,)))


class ArrivalFloorTests(unittest.TestCase):
    def test_saved_stuck_spot_margin_and_cap(self):
        from types import SimpleNamespace
        from src.kibo.route import FlightHeight, Waypoint
        from src.tasks.KiboRouteTask import _arrival_floor
        from unittest.mock import Mock, patch
        flight = FlightHeight(target=50)
        sample = SimpleNamespace(x=0, y=0, region="模拟", m_per_px=.5)
        grid = Mock()
        grid.green_rise.return_value = (float("inf"), 1)
        with patch("src.tasks.KiboRouteTask.approved_terrain", return_value=grid), patch(
                "src.tasks.KiboRouteTask.load_avoid", side_effect=[[], [(160, 0, 10)], [(0, 0, 10)]]):
            def arrival():
                return _arrival_floor(flight, sample, [Waypoint(200, 0)], Mock())
            self.assertEqual(arrival(), 50)
            self.assertEqual(arrival(), 90)
            grid.green_rise.return_value = (30., 3)
            self.assertEqual(arrival(), 120)


class TitleMatchTests(unittest.TestCase):
    def test_tolerant_title_match(self):
        from src.kibo.teleport import titles_match
        name = "缘岩山地·星脉节点"
        for ocr in ("缘岩山地·星脉节点", "缘岩山地.星脉节点", "缘岩山地星脉节点", "缘岩山地-星脉节点", "缘岩山地·星脉节总"):
            self.assertTrue(titles_match(ocr, name), ocr)
        self.assertFalse(titles_match("花林幽境·简易节点", name))
        self.assertFalse(titles_match("", name))


class BlindTeleportTest(unittest.TestCase):
    def test_teleports_without_fix_using_global_registration(self):
        self.check_blind_transfer(SimpleNamespace(located=False, region=None, m_per_px=None))

    def test_foreign_fix_during_same_region_backfill_is_blind(self):
        self.check_blind_transfer(SimpleNamespace(located=True, region="fls", m_per_px=.25))

    def test_explicit_itinerary_change_selects_destination_directly(self):
        self.check_blind_transfer(SimpleNamespace(located=False, region="fls"), changing=True)

    def check_blind_transfer(self, lost, changing=False):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer",
                                category="transfer", name="节点A")
        landed = SimpleNamespace(located=True, region="xysg", x=2010, y=2000)
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[:, 960:] = 235
        panel[655:680, 998:1229] = 50
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)  # 大世界画面（有纹理）
        task = Mock()
        task._cross_target = "xysg" if changing else None
        task._map_title_visible.side_effect = lambda frame=None: frame is not game
        task._panel_visible = task_type._panel_visible
        task._loading_screen = task_type._loading_screen
        task.next_frame.side_effect = lambda: (
            game if any(c.args == (.871, .926) for c in task.click.call_args_list) else panel if task.click.called else np.zeros_like(panel))
        task.ocr.return_value = [SimpleNamespace(name="节点A")]
        state = Mock(side_effect=lambda: (
            landed if any(c.args == (.871, .926) for c in task.click.call_args_list) else lost))
        failures = [] if changing else [None] * 4
        with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), \
                patch("apmap.bsm.mapdata.MapData"), \
                patch("src.kibo.teleport.register") as local, \
                patch("src.kibo.teleport.register_global", side_effect=failures + [(1, (2000, 2000), .7)]) as whole:
            self.assertTrue(task_type._teleport_to_start(task, route, state))
        local.assert_not_called()  # 没有定位就没有位置估计，只能整图配准
        task._open_region.assert_called_once_with("xysg")
        self.assertEqual(whole.call_count, 1 if changing else 5)
        task.click.assert_called_with(.871, .926)
        if not changing:
            task.log_info.assert_any_call("当前位置认不出，打开地图直接传送到起点附近")
        self.assertFalse(any("从弗利斯城邦" in call.args[0] for call in task.log_info.call_args_list))


class TransferSafetyTests(unittest.TestCase):
    def setUp(self):
        from src.tasks.KiboRouteTask import KiboRouteTask, AUTO_PLAN
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.config = {"路线来源": AUTO_PLAN, "前进键": "w"}
        self.task._transfer_pending = False
        for name in ("send_key", "click", "swipe_relative", "_require_front", "_diagnostic",
                     "_tap", "log_info"):
            setattr(self.task, name, Mock())
        self.task._game_front = lambda: True
        self.clock = 0
        self.task.sleep = self.advance
        self.route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        self.origin = SimpleNamespace(located=True, region="xysg", x=1800, y=2000, m_per_px=1)
        self.state = Mock(return_value=self.origin)
        self.atlas = SimpleNamespace(points=[SimpleNamespace(x=2000, y=2000, region="xysg",
            category="transfer", sub="transfer", name="测试节点")])
        self.panel = np.zeros((100, 200, 3), dtype=np.uint8)
        self.panel[:, 150:] = 235
        self.panel[91:95, 156:192] = 50
        self.map_frame = np.zeros_like(self.panel)
        self.task.next_frame = Mock(return_value=self.map_frame)
        self.task.ocr = lambda x, *args, **kwargs: [SimpleNamespace(name="冒险地图" if x == 0 else "测试节点")]
        self.register = self.enterContext(patch("src.kibo.teleport.register", return_value=(1, (2000, 2000), .8)))
        self.enterContext(patch("apmap.bsm.mapdata.MapData"))
        self.enterContext(patch("src.kibo.susu.load", return_value=self.atlas))
        self.enterContext(patch("src.tasks.KiboRouteTask.time.monotonic", lambda: self.clock))

    def advance(self, secs):
        self.clock += secs

    def run_transfer(self):
        return self.task._teleport_to_start(self.route, self.state, force=True)

    def test_menu_never_receives_input(self):
        self.task.ocr = lambda *a, **kw: [SimpleNamespace(name="商城")]
        with self.assertRaisesRegex(RuntimeError, "地图标题"):
            self.run_transfer()
        self.register.assert_not_called()
        self.task.click.assert_not_called()
        self.task.swipe_relative.assert_not_called()
        self.task.send_key.assert_called_once_with("m")

    def test_detail_then_distant_pin_zooms_and_registers_again(self):
        self.task.log_debug = self.task._still = Mock()
        self.task.scroll_relative = Mock()
        # 第一帧给开地图前的「轮盘还开着吗」检查
        frames = iter([self.map_frame, self.panel, self.panel, self.map_frame, self.map_frame,
                       self.map_frame, self.panel])
        self.task.next_frame.side_effect = lambda: next(frames, None)
        self.register.side_effect = [(1, (2000, 1750), .8), (.5, (2000, 2000), .8)]
        # 停在传送按钮前，单测只验证地图操作。
        self.task.ocr = lambda x, *args, **kwargs: [SimpleNamespace(name="冒险地图" if x == 0 else "其他节点")]
        with self.assertRaisesRegex(RuntimeError, "标题"):
            self.run_transfer()
        self.assertIn(("esc",), [call.args for call in self.task.send_key.call_args_list])
        self.task.scroll_relative.assert_called_once_with(.45, .5, -1)
        self.task.swipe_relative.assert_not_called()
        self.assertEqual(self.register.call_count, 2)

    def test_missing_transfer_during_escape(self):
        self.atlas.points.clear()
        with self.assertRaisesRegex(RuntimeError, "没有可用传送点"):
            self.run_transfer()
        self.task.send_key.assert_not_called()

    def test_missing_frames_after_button(self):
        self.task.next_frame.side_effect = lambda: None if self.task.click.call_count >= 2 else self.panel if self.task.click.called else self.map_frame
        with self.assertRaisesRegex(RuntimeError, "未取得面板画面"):
            self.run_transfer()
        self.assertEqual(self.task.click.call_count, 2)
        self.task._tap.assert_not_called()

    def test_missing_panel_before_button(self):
        self.task.next_frame.side_effect = lambda: None if self.task.click.called else self.map_frame
        with self.assertRaisesRegex(RuntimeError, "未确认传送点面板"):
            self.run_transfer()
        # 面板迟迟不出：等待后在同一位置补点一次，但不会去点传送按钮
        self.assertEqual(self.task.click.call_count, 2)
        first, second = self.task.click.call_args_list
        self.assertEqual(first.args[:2], second.args[:2])

    def after_transfer(self, brightness):
        frame = np.full_like(self.panel, brightness)
        self.task.ocr = lambda x, *args, **kwargs: ([] if self.task.click.call_count >= 2 else
            [SimpleNamespace(name="冒险地图" if x == 0 else "测试节点")])
        self.task.next_frame.side_effect = lambda: frame if self.task.click.call_count >= 2 else self.panel if self.task.click.called else self.map_frame
        self.state.side_effect = lambda: SimpleNamespace(located=False) if self.task.click.called else self.origin

    def test_dark_landing(self):
        self.after_transfer(0)
        self.state.side_effect = [self.origin, SimpleNamespace(located=True, region="xysg", x=2000, y=2000)]
        with self.assertRaisesRegex(RuntimeError,"90 秒"):
            self.run_transfer()
        self.assertGreaterEqual(self.clock, 90)
        self.task._tap.assert_not_called()

    def test_long_loading(self):
        self.after_transfer(0)
        with self.assertRaisesRegex(RuntimeError, "90 秒"):
            self.run_transfer()
        self.task._tap.assert_not_called()

    def test_late_distant_same_region_landing(self):
        self.after_transfer(90)
        self.task._world_hud = lambda frame: True
        self.state.side_effect = lambda: (self.origin if not self.task.click.called or self.clock > 32
                                         else SimpleNamespace(located=False))
        self.assertTrue(self.run_transfer())
        self.assertGreater(self.clock, 32)
        self.task._tap.assert_not_called()

    def test_unlocated_after_loading(self):
        self.after_transfer(90)
        actions = Mock()
        actions.attach_mock(self.task._require_front, "front")
        actions.attach_mock(self.task._tap, "tap")
        with self.assertRaisesRegex(RuntimeError, "加载后 25 秒"):
            self.run_transfer()
        taps = [i for i, action in enumerate(actions.mock_calls) if action[0] == "tap"]
        self.assertEqual(len(taps), 0)
        self.assertTrue(all(actions.mock_calls[i - 1][0] == "front" for i in taps))

    def prepare_unlocated_landing(self):
        self.task._world_hud = lambda frame: True
        self.task._ensure_located = Mock(return_value=False)
        self.task._route_locator = Mock(region=None)
        self.task._mark_teleport_ground = Mock()
        self.enterContext(patch("src.kibo.map_service.MapService.running", return_value=None))
        self.task._await_world_after_transfer = Mock()

    def attempt_landing(self, recovered=None):
        self.task.click.reset_mock()
        self.after_transfer(90)
        if recovered is not None:
            old_state = self.state.side_effect
            self.state.side_effect = lambda: (recovered if self.task._route_locator.request_locator_reset.called
                                              else old_state())
        return self.run_transfer()

    def test_second_unlocated_landing_can_recover_current_point(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.prepare_unlocated_landing()
        with self.assertRaises(LandingUnlocated):
            self.attempt_landing()
        reset = self.task._route_locator.request_locator_reset
        reset.assert_not_called()

        self.assertTrue(self.attempt_landing(recovered=self.origin))
        reset.assert_called_once_with("xysg")
        self.task.log_info.assert_any_call("定位长时间失灵，重置定位模块")
        self.task._mark_teleport_ground.assert_called_once_with(self.origin)
        self.assertFalse(self.task._transfer_pending)
        reset.reset_mock()
        with self.assertRaises(LandingUnlocated):
            self.attempt_landing()
        reset.assert_not_called()

    def test_first_wrong_region_landing_resets_at_current_point(self):
        self.prepare_unlocated_landing()
        self.task._route_locator.region = "fls"
        self.assertTrue(self.attempt_landing(recovered=self.origin))
        self.task._route_locator.request_locator_reset.assert_called_once_with("xysg")
        self.task._mark_teleport_ground.assert_called_once_with(self.origin)

    def test_other_failure_breaks_streak_and_wrong_region_still_skips(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.prepare_unlocated_landing()
        with self.assertRaises(LandingUnlocated):
            self.attempt_landing()
        self.atlas.points.clear()
        with self.assertRaisesRegex(RuntimeError, "没有可用传送点"):
            self.attempt_landing()
        self.atlas.points.append(SimpleNamespace(x=2000, y=2000, region="xysg",
                                                category="transfer", sub="transfer", name="测试节点"))
        with self.assertRaises(LandingUnlocated):
            self.attempt_landing()
        reset = self.task._route_locator.request_locator_reset
        reset.assert_not_called()
        with self.assertRaises(LandingUnlocated):
            self.attempt_landing(recovered=SimpleNamespace(located=True, region="fls"))
        reset.assert_called_once_with("xysg")
        self.task._mark_teleport_ground.assert_not_called()


class MapTitleTest(unittest.TestCase):
    def test_title_merged_with_map_label(self):
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            visible = runpy.run_path(str(path))["KiboRouteTask"]._map_title_visible
        frame = np.zeros((10, 10, 3), dtype=np.uint8)
        for texts, expected in ((["冒险地图气息·影"], True), (["冒险地图"], True), (["世界地图"], True),
                                (["G", "2", "Esc", "N"], False), ([], False)):
            task = Mock()
            task.ocr.return_value = [SimpleNamespace(name=t) for t in texts]
            self.assertEqual(visible(task, frame), expected, texts)


class DragOriginTests(unittest.TestCase):
    """玩家反馈 2026-12-10：拖地图起点压在 BOSS 图标上会原地无限重复，失败的起点要换掉。"""

    def test_avoids_failed_origins(self):
        import numpy as np
        from src.kibo.teleport import drag_origin
        frame = np.zeros((1080, 1920, 3), np.uint8)
        first = drag_origin(frame, .2, .1)
        second = drag_origin(frame, .2, .1, [first])
        self.assertTrue(abs(second[0] - first[0]) >= .06 or abs(second[1] - first[1]) >= .06)
        third = drag_origin(frame, .2, .1, [first, second])
        for bad in (first, second):
            self.assertTrue(abs(third[0] - bad[0]) >= .06 or abs(third[1] - bad[1]) >= .06)
        # 起点和终点都在地图可拖动区域内
        for x, y in (second, third):
            self.assertTrue(.1 <= x <= .64 and .1 <= x + .2 <= .64 and .12 <= y <= .9)

    def test_falls_back_when_everything_excluded(self):
        import numpy as np
        from src.kibo.teleport import drag_origin
        frame = np.zeros((1080, 1920, 3), np.uint8)
        everything = [(x / 20, y / 20) for x in range(21) for y in range(21)]
        self.assertEqual(drag_origin(frame, .2, .1, everything), drag_origin(frame, .2, .1))
