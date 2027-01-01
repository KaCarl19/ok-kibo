import ok.task.exceptions  # noqa: F401  用例里换掉的只是 BaseTask，别的模块要的这几种错先装进来
import unittest
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from src.kibo.map_service import MapService
from src.kibo import teleport
from src.kibo.teleport import nearest_transfer, register, screen_to_world, world_to_screen


class BossPortTest(unittest.TestCase):
    """大地图上点首领图标能直接传送的，一共九个（主人 2026-12-22 提的办法，怯影之翼当天实机试过）。"""

    def test_landing_is_near_but_not_on_the_boss(self):
        self.assertEqual({"xysg": 5, "fls": 4}, {region: len(ports) for region, ports in teleport.BOSS_PORTS.items()})
        for region, ports in teleport.BOSS_PORTS.items():
            for port in ports:
                gap = np.hypot(port.x - port.land[0], port.y - port.land[1]) * teleport.METERS_PER_PIXEL[region]
                self.assertTrue(25 < gap < 72, (port.name, gap))

    def test_the_cave_is_seen_from_its_boss(self):
        cave = [(1424, 3267), (1248, 3054), (1163, 3048), (1202, 2999), (1204, 3147), (1552, 3069), (1537, 3104), (1420, 3332), (1322, 3160)]
        port, seen = teleport.lookout("xysg", [*cave, (5000, 5000)])
        self.assertEqual(("怯影之翼", tuple(range(9))), (port.name, seen))
        self.assertEqual((None, ()), teleport.lookout("xysg", [(5000, 5000)]))
        self.assertEqual((None, ()), teleport.lookout("xll", cave))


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

    def test_icons_on_top_of_each_other(self):
        """弗利斯城的节点和「奇波对决」叠在一起：点下去弹出来的不是面板，是几行名字。在里面点它，不能连点五回都说没面板。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        frame, box = np.zeros((1080, 1920, 3), np.uint8), lambda name, y: SimpleNamespace(name=name, x=1208, y=y, width=150, height=24)
        for names, want in ((("弗利斯城邦", "弗利斯城·星脉节点", "奇波对决"), (1283 / 1920, 612 / 1080)), (("弗利斯城邦", "奇波对决"), None),
                            (("弗利斯城·星脉节点", "弗利斯城·星脉节点"), None), ((), None)):
            task = SimpleNamespace(ocr=lambda *zone, frame, names=names: [box(name, 550 + 50 * k) for k, name in enumerate(names)])
            with self.subTest(names=names):
                self.assertEqual(want, KiboRouteTask._in_the_stack(task, frame, "弗利斯城·星脉节点"))

    def test_the_map_is_dragged_quickly_until_a_drag_does_nothing(self):
        """后台桌面里拖图，松手前会停一下，图不会滑，拖快些、少等些；上一下没拖动的，慢慢拖、多等一会儿。拖得准不准写进记录。"""
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=4000, y=2000)])
        point = SimpleNamespace(x=4000, y=2000, region="xysg", sub="transfer", category="transfer", name="节点A")
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[:, 960:] = 235
        panel[655:680, 998:1229] = 50
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        task = Mock()
        task._map_title_visible.side_effect = lambda frame=None: frame is not game
        task._panel_visible, task._loading_screen = task_type._panel_visible, task_type._loading_screen
        pressed = lambda: any(c.args == (.871, .926) for c in task.click.call_args_list)
        task.next_frame.side_effect = lambda: game if pressed() else panel if task.click.called else np.zeros_like(panel)
        task.ocr.return_value = [SimpleNamespace(name="节点A")]
        state = Mock(side_effect=[SimpleNamespace(located=True, region="xysg", x=1400, y=2000, m_per_px=.25),
                                  SimpleNamespace(located=True, region="xysg", x=4010, y=2000)])
        centers = [(1400, 2000), (1400, 2000), (1980, 2000), (3900, 2000)]
        with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), patch("apmap.bsm.mapdata.MapData"), \
                patch("src.kibo.teleport.register", side_effect=[(1, c, .7) for c in centers]):
            self.assertTrue(task_type._teleport_to_start(task, route, state))
        drags = [c.kwargs for c in task.swipe_relative.call_args_list]
        self.assertEqual(3, len(drags))
        self.assertLess(drags[0]["duration"] + drags[0]["settle_time"], .6)
        self.assertGreaterEqual(drags[1]["duration"] + drags[1]["settle_time"], 1.5)
        off = [c.kwargs["map_drag_off"] for c in task._recorder.flight.call_args_list if "map_drag_off" in c.kwargs]
        self.assertEqual([[-576, 0], [4, 0]], off[:2])
        want = [c.kwargs["map_drag_want"] for c in task._recorder.flight.call_args_list if "map_drag_off" in c.kwargs]
        self.assertEqual([576, 0], want[0], "想走多少；实际走的是它加上差的")
        self.assertEqual([.25, .5], [c.kwargs["map_drag_s"] for c in task._recorder.flight.call_args_list if "map_drag_off" in c.kwargs][:2])

    def test_a_point_beside_the_zoom_slider_is_moved_away_first(self):
        """弗利斯实飞：拖到位以后，要去的传送点正好贴着底下那条缩放条，点击被它吃掉，两个蛋巢都说「未确认传送点面板」。
        先再拖一下让它离开那里；地图已经拖到边、挪不动的，只好就在那里点。
        2026-12-30 新芽实飞：正好压在左上角的等级按钮底下，点开的是等级面板。那里绝不点，挪不动就缩小地图再找。"""
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer", category="transfer", name="节点A")
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[:, 960:] = 235
        panel[655:680, 998:1229] = 50
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        low, level = (2102, 1719), (2486, 2245)                             # 目标在屏幕的 (.42, .89)；(.12, .16)
        for centers, drags, at in (([low, (2000, 2000)], 1, (.5, .5)), ([low, low, low], 2, (.42, .89)),
                                   ([level, (2000, 2000)], 1, (.5, .5)), ([level, level, level, (2000, 2000)], 2, (.5, .5))):
            with self.subTest(at=at):
                task = Mock()
                task._map_title_visible.side_effect = lambda frame=None: frame is not game
                task._panel_visible, task._loading_screen = task_type._panel_visible, task_type._loading_screen
                pressed = lambda t=task: any(c.args == (.871, .926) for c in t.click.call_args_list)
                picked = lambda t=task: any(c.args[1] < .92 for c in t.click.call_args_list)          # 「−」在最底下，点它不出面板
                task.next_frame.side_effect = lambda t=task, picked=picked: game if pressed(t) else panel if picked() else np.zeros_like(panel)
                task.ocr.return_value = [SimpleNamespace(name="节点A")]
                state = Mock(side_effect=[SimpleNamespace(located=True, region="xysg", x=1400, y=2000, m_per_px=.25),
                                          SimpleNamespace(located=True, region="xysg", x=2010, y=2000)])
                with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), patch("apmap.bsm.mapdata.MapData"), \
                        patch("src.kibo.teleport.register", side_effect=[(1, c, .7) for c in centers]):
                    self.assertTrue(task_type._teleport_to_start(task, route, state))
                self.assertEqual(drags, task.swipe_relative.call_count)
                spots = [tuple(round(v, 2) for v in c.args) for c in task.click.call_args_list if c.args[1] < .92]          # 「−」在最底下
                self.assertEqual(at, spots[0])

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
                        task._mark_teleport_ground.assert_not_called()      # 面板一直开着：人还在原处，可能正悬在半空

    def test_a_swallowed_map_key_is_pressed_again_when_only_the_minimap_shows(self):
        """实飞：刚捡完一个蛋，地图键被游戏吞掉，人还站在大世界里，可那一眼没认出技能栏，一个蛋就这么放过了。
        小地图在就再按；一共按三次还不开才算了。两样都没有的画面（菜单、商城）一下都不多按。"""
        path = Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py"
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(path))["KiboRouteTask"]
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer", category="transfer", name="节点A")
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[:, 960:] = 235
        panel[655:680, 998:1229] = 50
        game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        for seen, presses, minimap in (([True], 1, True), ([False, True], 2, True), ([False, False, True], 3, True),
                                       ([False] * 9, 3, True), ([False] * 9, 1, None)):
            with self.subTest(seen=seen, minimap=minimap):
                task = Mock()
                task._world_hud.return_value = False                              # 技能栏那一眼认不出来
                task._map_title_steady.side_effect = lambda *a, _seen=list(seen), **k: _seen.pop(0) if _seen else True
                task._map_title_visible.side_effect = lambda frame=None: frame is not game
                task._panel_visible, task._loading_screen = task_type._panel_visible, task_type._loading_screen
                pressed = lambda t=task: any(c.args == (.871, .926) for c in t.click.call_args_list)
                task.next_frame.side_effect = lambda t=task: game if pressed(t) else panel if t.click.called else np.zeros_like(panel)
                task.ocr.return_value = [SimpleNamespace(name="节点A")]
                state = Mock(side_effect=[SimpleNamespace(located=True, region="xysg", x=1400, y=2000, m_per_px=.25),
                                          SimpleNamespace(located=True, region="xysg", x=2010, y=2000)])
                with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), \
                        patch("apmap.bsm.mapdata.MapData"), patch("bsm.calibrate.detect_minimap", return_value=minimap), \
                        patch("src.kibo.teleport.register", return_value=(1, (2000, 2000), .7)):
                    if len(seen) < 9:
                        self.assertTrue(task_type._teleport_to_start(task, route, state))
                    else:
                        with self.assertRaisesRegex(RuntimeError, "未确认地图标题"):
                            task_type._teleport_to_start(task, route, state)
                        task.click.assert_not_called()
                self.assertEqual(presses, [c.args for c in task.send_key.call_args_list].count(("m",)))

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

    def test_fix_on_the_new_map_before_going_there_is_not_believed(self):
        """2026-12-27 实机：弗利斯飞完回新芽补漏，瀑布的水面被认成新芽的一处，没换大地图，连着五次没传成。"""
        self.check_blind_transfer(SimpleNamespace(located=True, region="xysg", x=5000, y=5000, m_per_px=.25), changing=True)

    def test_wrong_fix_but_the_map_says_another_region(self):
        """认错了位置、又没人说过要换图：配不上的时候看一眼标题，写着别的图就换过去。"""
        self.check_blind_transfer(SimpleNamespace(located=True, region="xysg", x=5000, y=5000, m_per_px=.25), shown="弗利斯城邦", trusted=True)

    def test_map_shows_another_region(self):
        """2026-12-22 实跑：人卡在新芽的树丛里认不出位置，要飞弗利斯，拿新芽的地图去配弗利斯，连着失败。"""
        self.check_blind_transfer(SimpleNamespace(located=False, region=None, m_per_px=None), shown="弗利斯城邦")

    def test_map_already_shows_the_right_region(self):
        self.check_blind_transfer(SimpleNamespace(located=False, region=None, m_per_px=None), shown="新芽山谷")

    def test_a_map_the_software_does_not_have(self):
        """人在镜花洲：认不出位置的、定位硬说在新芽的，都先换到要去的那张图，只换一回。"""
        self.check_blind_transfer(SimpleNamespace(located=False, region=None, m_per_px=None), shown="镜花洲")
        self.check_blind_transfer(SimpleNamespace(located=True, region="xysg", x=5000, y=5000, m_per_px=.25), shown="镜花洲", trusted=True)

    def test_a_title_that_cannot_be_read_is_worth_one_more_try(self):
        self.check_blind_transfer(SimpleNamespace(located=True, region="xysg", x=5000, y=5000, m_per_px=.25), trusted=True)

    def check_blind_transfer(self, lost, changing=False, shown=None, trusted=False):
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
        task.ocr.side_effect = lambda *box, **options: [SimpleNamespace(name=shown if box[:2] == (.35, 0) and shown else "节点A")]
        changing = changing or shown == "弗利斯城邦"
        state = Mock(side_effect=lambda: (
            landed if any(c.args == (.871, .926) for c in task.click.call_args_list) else lost))
        failures = [None] * 4 if trusted or not (changing or shown) else []
        with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), \
                patch("apmap.bsm.mapdata.MapData"), \
                patch("src.kibo.teleport.register", return_value=None) as local, \
                patch("src.kibo.teleport.register_global", side_effect=failures + [(1, (2000, 2000), .7)]) as whole:
            self.assertTrue(task_type._teleport_to_start(task, route, state))
        if not trusted:
            local.assert_not_called()  # 没有定位就没有位置估计，只能整图配准
        if shown == "新芽山谷":
            task._open_region.assert_not_called()
        else:
            task._open_region.assert_called_once_with("xysg")
        self.assertEqual(whole.call_count, len(failures) + 1)
        task.click.assert_called_with(.871, .926)
        if not trusted and (not changing or shown):
            task.log_info.assert_any_call("当前位置认不出，打开地图直接传送到起点附近")
        self.assertFalse(any("从弗利斯城邦" in call.args[0] for call in task.log_info.call_args_list))


class TransferSafetyTests(unittest.TestCase):
    def setUp(self):
        from src.tasks.KiboRouteTask import KiboRouteTask, AUTO_PLAN
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.config = {"路线来源": AUTO_PLAN, "前进键": "w"}
        self.task._transfer_pending = False
        self.task._box_next = float("inf")                  # 不演「退出登录」的框，那个在 test_kicked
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
        self.enterContext(patch("bsm.calibrate.detect_minimap", return_value=None))      # 假画面上本来就没有，真去找一遍很慢

    def advance(self, secs):
        self.clock += secs

    def run_transfer(self, **more):
        return self.task._teleport_to_start(self.route, self.state, force=True, **more)

    def test_menu_never_receives_input(self):
        self.task.ocr = lambda *a, **kw: [SimpleNamespace(name="商城")]
        with self.assertRaisesRegex(RuntimeError, "地图标题"):
            self.run_transfer()
        self.register.assert_not_called()
        self.task.click.assert_not_called()
        self.task.swipe_relative.assert_not_called()
        self.task.send_key.assert_called_once_with("m")

    def test_a_swallowed_map_key_is_pressed_again(self):
        """2026-12-22 实机：刚关掉「获得！」就按 M，按键被吞掉，人还站在大世界里，这一程白白算失败。"""
        shown = lambda x: "冒险地图" if x == 0 and self.task.send_key.call_count >= 2 else "测试节点"
        self.task.ocr = lambda x, *args, **kwargs: [SimpleNamespace(name=shown(x))]
        self.task._world_hud = lambda frame: self.task.send_key.call_count < 2
        self.task.next_frame.side_effect = lambda: self.panel if self.task.click.called else self.map_frame
        with self.assertRaises(RuntimeError) as got:          # 走到确认面板就够了，后面的步骤别的用例管
            self.run_transfer()
        self.assertNotIn("地图标题", str(got.exception))
        self.assertEqual([("m",), ("m",)], [call.args for call in self.task.send_key.call_args_list])
        self.assertTrue(self.task.click.called)

    def test_a_whole_round_unheard_asks_whether_any_key_is_heard(self):
        """三下都没开、人还在大世界里：先问是不是一下按键都不理了（deaf_hands）。不理的整趟停，不是传送失败；又开着了的接着传；不是的照旧。"""
        from src.tasks.KiboRouteTask import LaunchPaused, deaf_hands
        self.task._world_hud = lambda frame: True
        self.task._close_map_ui = Mock()
        for answer, raised, said in ((True, RuntimeError, "面板标题"), (False, RuntimeError, "未确认地图标题"), (LaunchPaused(deaf_hands.DEAF), LaunchPaused, "收不到按键")):
            shown = [False]

            def settle(task, state, began, answer=answer, shown=shown):
                self.assertEqual(3, task.send_key.call_count)
                self.assertLess(began, self.clock)
                if isinstance(answer, Exception):
                    raise answer
                shown[0] = answer
                return answer
            self.task.send_key.reset_mock()
            self.task.click.reset_mock()
            self.task._transfer_pending = False
            self.task.ocr = lambda x, *_, shown=shown, **__: [SimpleNamespace(name="冒险地图" if x == 0 and shown[0] else "其他节点")]          # 停在传送按钮前就够了
            self.task.next_frame.side_effect = lambda: self.panel if self.task.click.called else self.map_frame
            with self.subTest(answer=str(answer)), patch.object(deaf_hands, "settle", settle), self.assertRaisesRegex(raised, said):
                self.run_transfer()
            self.assertEqual(answer is True, self.task.click.called)

    def test_the_first_press_that_leaves_the_world_is_not_asked_about(self):
        from src.tasks.KiboRouteTask import deaf_hands
        self.task._world_hud = lambda frame: False
        self.task.ocr = lambda *_, **__: [SimpleNamespace(name="商城")]
        with patch.object(deaf_hands, "settle") as settle, self.assertRaisesRegex(RuntimeError, "地图标题"):
            self.run_transfer()
        settle.assert_not_called()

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

    def test_far_up_or_down_is_dragged_in_long_steps(self):
        """差一屏半，一下拖 0.7 屏；拖过一下图没动的，换个地方、拖短一点。"""
        self.task.log_debug = self.task._still = Mock()
        self.task._child, self.task._map_title_steady = Mock(), lambda *_, **__: True
        for centers, steps in (([(2000, 1850), (2000, 1920), (2000, 2000)], [-.7, -.7]), ([(2000, 1850), (2000, 1850), (2000, 2000)], [-.7, -.55])):
            with self.subTest(steps):
                self.task.swipe_relative.reset_mock(), self.task.click.reset_mock()
                self.task._transfer_pending = False
                self.register.side_effect = [(1, center, .8) for center in centers]
                self.task.next_frame.side_effect = lambda: self.panel if self.task.click.called else self.map_frame
                self.task.ocr = lambda x, *args, **kwargs: [SimpleNamespace(name="冒险地图" if x == 0 else "其他节点")]          # 停在传送按钮前
                with self.assertRaisesRegex(RuntimeError, "标题"):
                    self.run_transfer()
                self.assertEqual(steps, [round(call.args[3] - call.args[1], 6) for call in self.task.swipe_relative.call_args_list])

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

    def prepare_last_hud(self, *, hit=51, second=True, value=91):
        self.after_transfer(90)
        self.task._world_hud = Mock(side_effect=[False] * (hit - 1) + [True, second])
        self.task._mark_teleport_ground = Mock()
        self.task._landing_rescue = Mock(side_effect=AssertionError("禁止自救"))
        self.landing = SimpleNamespace(located=True, region="xysg", x=2001, y=2001)
        self.state.side_effect = lambda: (self.origin if not self.task.click.called else
            self.landing if self.task._world_hud.call_count > hit else SimpleNamespace(located=False))
        self.short = self.enterContext(patch("src.tasks.KiboRouteTask._short_capture",
                                             return_value=np.full_like(self.panel, value)))

    def check_read_only(self):
        self.task._tap.assert_not_called()
        self.task._landing_rescue.assert_not_called()
        self.task.send_key.assert_called_once_with("m")
        self.assertEqual(self.task.click.call_count, 2)
        self.short.assert_called_once_with(self.task)

    def test_last_hud_near_avoids_another_transfer(self):
        self.prepare_last_hud()
        self.assertTrue(self.run_transfer())
        self.task._mark_teleport_ground.assert_called_once_with(self.landing)
        self.assertFalse(self.task._transfer_pending)
        self.check_read_only()

    def test_rejected_landing_spot_is_still_reported_as_a_teleport(self):
        self.prepare_last_hud()
        self.task._grid_landing_allows_ground = Mock(return_value=False)
        self.assertTrue(self.run_transfer())
        self.task._mark_teleport_ground.assert_called_once_with(self.landing, ground=False)

    def expect_last_timeout(self):
        with self.assertRaisesRegex(RuntimeError, "加载后 25 秒"):
            self.run_transfer()
        self.task._mark_teleport_ground.assert_called_once_with()        # 「传送」点下去了，人多半换了地方：旧高度作废，不给触地信用
        self.assertTrue(self.task._transfer_pending)
        self.check_read_only()

    def test_last_hud_no_second_hud(self):
        self.prepare_last_hud(second=False)
        self.expect_last_timeout()

    def test_last_hud_frozen(self):
        self.prepare_last_hud(value=90)
        self.expect_last_timeout()

    def test_last_hud_provisional(self):
        self.prepare_last_hud()
        self.landing.provisional = True
        self.expect_last_timeout()

    def test_last_hud_other_region(self):
        self.prepare_last_hud()
        self.landing.region = "fls"
        self.expect_last_timeout()

    def test_last_hud_too_far(self):
        self.prepare_last_hud()
        self.landing.x = 2151
        self.expect_last_timeout()

    def test_last_hud_slow_frame(self):
        self.prepare_last_hud()
        self.short.side_effect = lambda task: self.advance(2.1) or np.full_like(self.panel, 91)
        self.expect_last_timeout()

    def test_last_hud_capture_busy(self):
        from ok.task.exceptions import CaptureBusyException
        self.prepare_last_hud()
        self.short.side_effect = CaptureBusyException("busy")
        self.expect_last_timeout()

    def test_last_hud_global_deadline(self):
        self.prepare_last_hud()
        self.assertIsNone(self.task._last_landing_check(self.panel, self.state, "xysg",
                                                        (2000, 2000), self.clock + .4))
        self.short.assert_not_called()

    def test_last_hud_interrupt_propagates(self):
        from ok.task.exceptions import TaskDisabledException
        self.prepare_last_hud()
        self.short.side_effect = TaskDisabledException("stop")
        with self.assertRaises(TaskDisabledException):
            self.run_transfer()
        self.check_read_only()

    def test_last_hud_map_title(self):
        self.prepare_last_hud()
        detect = self.task._map_title_visible
        self.task._map_title_visible = lambda frame=None: self.short.called or detect(frame)
        self.expect_last_timeout()

    def test_last_hud_panel(self):
        self.prepare_last_hud()
        self.short.return_value = self.panel
        self.expect_last_timeout()

    def test_last_hud_old_hit_cannot_extend_timeout(self):
        self.prepare_last_hud(hit=50, second=False)
        self.state.side_effect = lambda: self.origin if not self.task.click.called else SimpleNamespace(located=False)
        with self.assertRaisesRegex(RuntimeError, "加载后 25 秒"):
            self.run_transfer()
        self.short.assert_not_called()
        self.task._tap.assert_not_called()

    def test_dark_landing(self):
        self.after_transfer(0)
        self.state.side_effect = [self.origin, SimpleNamespace(located=True, region="xysg", x=2000, y=2000)]
        with self.assertRaisesRegex(RuntimeError, "300 秒"):
            self.run_transfer()
        self.assertGreaterEqual(self.clock, 300)
        self.task._tap.assert_not_called()

    def test_transfer_steps_keep_total_and_do_not_probe_again(self):
        from src.tasks.KiboRouteTask import _summon_step
        self.after_transfer(90)
        self.task._world_hud = lambda frame: True
        self.state.side_effect = lambda: self.origin
        self.assertTrue(self.run_transfer())
        _summon_step(self.task)
        self.advance(2)
        check = Mock(return_value=SimpleNamespace(mounted=True))
        self.task._finish_transfer_timing(check)
        self.task._finish_transfer_timing(check)
        check.assert_called_once()
        lines = [c.args[0] for c in self.task.log_info.call_args_list]
        self.assertEqual(sum(s.startswith("传送至确认骑乘耗时") for s in lines), 1)
        timing, = [s for s in lines if s.startswith("分步计时（秒）")]
        for key in ("开图", "选点", "确认", "加载", "等技能栏", "等定位", "召唤=2.00"):
            self.assertIn(key, timing)
        self.assertNotIn("拖动", timing)
        self.assertEqual(self.task.click.call_count, 2)
        self.task._tap.assert_not_called()

    def test_transfer_steps_aggregate_repeats_and_separate_takeoff(self):
        from src.tasks.KiboRouteTask import _TransferSteps, _takeoff_step
        steps = _TransferSteps(self.clock)
        for label in ("拖动", "选点", "拖动", "选点"):
            steps.step(label)
            self.advance(.5)
        steps.finish(self.task, "中止")
        self.assertIn("拖动=1.00", self.task.log_info.call_args.args[0])
        _takeoff_step(self.task, "takeoff_start")
        self.advance(7.5)
        _takeoff_step(self.task, "takeoff_end")
        _takeoff_step(self.task, "takeoff_end")
        self.assertEqual(self.task.log_info.call_count, 2)
        self.assertIn("起飞=7.50", self.task.log_info.call_args.args[0])

    def test_transfer_steps_abort_never_credits_landing(self):
        self.after_transfer(0)
        with self.assertRaisesRegex(RuntimeError, "300 秒"):
            self.run_transfer()
        self.assertIsNone(self.task._transfer_steps)
        self.assertIn("中止", self.task.log_info.call_args.args[0])
        self.assertNotIn("召唤", self.task.log_info.call_args.args[0])
        self.task._tap.assert_not_called()

    def test_a_stalled_picture_does_not_use_up_the_wait(self):
        """2026-12-22 弗利斯：加载完画面卡了 16 秒没有新的，全算成「等了这么久」，一出画面就判超时，漏飞两处。"""
        self.after_transfer(90)
        slow, frames = iter((0., 16., 16.)), self.task.next_frame.side_effect

        def grab():
            if self.task.click.call_count >= 2:
                self.advance(next(slow, 0.))
            return frames()
        self.task.next_frame.side_effect = grab
        self.task._world_hud = Mock(side_effect=[False] * 3 + [True] * 60)
        self.state.side_effect = lambda: (self.origin if not self.task.click.called or self.task._world_hud.call_count > 4
                                         else SimpleNamespace(located=False))
        self.assertTrue(self.run_transfer())

    def loading_until(self, end, brightness=0):
        """点了「传送」以后，加载画面一直到第 end 秒，然后人在落点。"""
        self.after_transfer(90)
        world, black = np.full_like(self.panel, 90), np.full_like(self.panel, brightness) if brightness is not None else None
        self.task.next_frame.side_effect = lambda: (self.map_frame if not self.task.click.called else self.panel if self.task.click.call_count < 2
                                                    else black if self.clock < end else world)
        self.task._world_hud = lambda frame: True
        self.state.side_effect = lambda: self.origin if not self.task.click.called or self.clock >= end else SimpleNamespace(located=False)
        self.task._stall = Mock(fired=False, stopped=False)

    def test_long_loading(self):
        """游戏整个卡住过两分半，以前 90 秒就当成没传送成，丢掉那个点。真在加载、取不到画面的接着等，等的时候告诉看门狗一声。"""
        for brightness in (0, None):
            with self.subTest(brightness=brightness):
                self.clock, self.task._transfer_pending = 0, False
                self.task.click.reset_mock()
                self.loading_until(220, brightness)
                self.task.config["我已了解键鼠模拟的封号风险"] = True
                if brightness is None:                                      # 刚点完那几眼要有画面，不然在前一步就停了
                    late = self.task.next_frame.side_effect
                    self.task.next_frame.side_effect = lambda: np.zeros_like(self.panel) if self.task.click.call_count >= 2 and self.clock < 8 else late()
                self.assertTrue(self.run_transfer())
                self.assertGreaterEqual(self.clock, 220)
                self.assertGreater(self.task._stall.beat.call_count, 400)
                self.task._tap.assert_not_called()

    def test_loading_for_ever_still_ends(self):
        self.loading_until(9999)
        self.task.config["我已了解键鼠模拟的封号风险"] = True
        with self.assertRaisesRegex(RuntimeError, "^传送加载或等待画面超过 30\\d 秒"):
            self.run_transfer()
        self.assertLess(self.clock, 320)

    def test_a_broken_helper_while_loading_does_not_use_up_the_time(self):
        """加载的时候助手断了，等它接上花了三分钟：回来重新数，不能一眼不看就说没传送成。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.loading_until(9999)
        self.task.config["我已了解键鼠模拟的封号风险"] = True
        mended = []

        def back(task, ask=False):
            if self.clock > 60 and not mended:                              # 没人问，就一直没人发现它断了
                self.advance(180)
                self.loading_until(self.clock + 60)
                self.task.click.call_count = 2
                mended.append(self.clock)
                return True
        with patch.object(KiboRouteTask, "_helpers_back", back):
            self.assertTrue(self.run_transfer())
        self.assertGreaterEqual(self.clock, mended[0] + 60)

    def test_a_dark_place_is_not_loading(self):
        """落在很黑的地方，画面也像加载画面，可是小地图看得见：照旧 90 秒，不陪着等五分钟。"""
        self.after_transfer(0)
        with patch("bsm.calibrate.detect_minimap", return_value=(1, 2, 3)), self.assertRaisesRegex(RuntimeError, "9\\d 秒"):
            self.run_transfer()

    def test_a_panel_that_comes_back_is_not_loading(self):
        """传送面板又弹回来、一直开着的，不是在加载：照旧 90 秒。"""
        self.after_transfer(90)
        shown = []

        def frame():
            if not self.task.click.called:
                return self.map_frame
            if self.task.click.call_count < 2:
                return self.panel
            shown.append(1)
            return np.full_like(self.panel, 90) if len(shown) == 1 else self.panel
        self.task.next_frame.side_effect = frame
        with self.assertRaisesRegex(RuntimeError, "9\\d 秒"):
            self.run_transfer()
        self.assertLess(self.clock, 110)

    def test_a_game_that_died_while_loading_is_not_waited_for(self):
        """加载的时候游戏闪退了：不用傻等满五分钟，到 90 秒问一声，没了就停，外面那一层会重开。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.loading_until(9999)
        self.task.config["我已了解键鼠模拟的封号风险"], self.task._child = True, Mock(lost=False)
        with patch.object(KiboRouteTask, "_game_lost", return_value="游戏窗口不见了，可能崩溃或被关掉") as asked, \
                patch.object(KiboRouteTask, "_helpers_back", return_value=None), self.assertRaisesRegex(RuntimeError, "窗口不见了"):
            self.run_transfer()
        asked.assert_called_once()
        self.assertLess(self.clock, 110)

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

    def rescue_scene(self, *, reviewed=True):
        self.after_transfer(100)
        self.task._owner_replay = True
        self.task._transfer_pending = False
        self.task._route_locator = None
        self.enterContext(patch("src.kibo.map_service.MapService.running", return_value=None))
        if reviewed:
            for p in (self.route.waypoints[0], self.atlas.points[0]):
                p.x, p.y = 2665, 5254
            self.register.return_value = (1, (2665, 5254), .8)
        old = self.task.next_frame.side_effect
        self.actions = []
        self.mode = "world"
        self.start = None
        self.task._world_hud = lambda f: self.mode != "hud"
        self.enterContext(patch("bsm.calibrate.detect_minimap",
                                side_effect=lambda f: None if self.mode == "mini" else (1, 2, 3)))
        def frame():
            if self.task.click.call_count < 2:
                return old()
            if self.start is None:
                self.start = self.clock + 2.5
            if self.clock - self.start > 20:
                if self.mode == "none":
                    return None
                if self.mode == "load":
                    return self.map_frame
                if self.mode == "panel":
                    return self.panel
            return np.full_like(self.panel, 90 if self.mode == "frozen" else 80 + self.task.next_frame.call_count % 80)
        self.task.next_frame.side_effect = frame
        self.task._tap.side_effect = lambda key, sec: (self.actions.append((key, self.clock-self.start, sec)),
                                                      self.advance(sec))
        def press(key):
            if self.start is not None:
                self.actions.append((key, self.clock-self.start, 0))
        self.task.send_key.side_effect = press
        self.task._mark_teleport_ground = Mock()

    def test_early_step_then_map_and_original_deadline(self):
        self.rescue_scene()
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual([a[0] for a in self.actions], ["w", "m", "w", "w"])
        self.assertTrue(25 <= self.actions[0][1] < 26)
        self.assertEqual(self.actions[0][2], 1.2)
        self.assertTrue(85 < self.clock - self.start < 92)

    def test_unreviewed_station_keeps_old_order(self):
        self.rescue_scene(reviewed=False)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual([a[0] for a in self.actions], ["m", "w", "w", "w"])
        self.assertGreaterEqual(self.actions[0][1], 45)

    def whole_map(self, *, spare=False, loads=((0, 2),), **more):
        """跑整张图的时候落地。spare：附近还有别的合法传送点，换过去重传归外面那一层。loads：[(从第几秒, 到第几秒)] 是加载画面。"""
        self.rescue_scene(**{"reviewed": False, **more})
        from src.tasks.KiboRouteTask import FULL_MAP
        self.task.config["路线来源"] = FULL_MAP
        self.task._may_swap, self.task._recorder = spare, Mock(folder=Path("."))
        self.enterContext(patch("src.tasks.KiboRouteTask._alternate_station", return_value=self.alternate() if spare else None))
        world, dark = self.task.next_frame.side_effect, self.map_frame
        self.past = lambda: -1 if self.start is None else self.clock - self.start

        def frame():
            shown = world()
            return dark if any(a <= self.past() < b for a, b in loads) else shown
        self.task.next_frame.side_effect = frame
        self.task._world_hud = lambda frame: not np.array_equal(frame, dark)
        self.enterContext(patch("bsm.calibrate.detect_minimap", side_effect=lambda frame: None if np.array_equal(frame, dark) else (1, 2, 3)))

    def test_a_whole_map_does_not_wait_so_long(self):
        """12-24 有两次落地认不出位置，等了 74、76 秒。没有别的站可换的，开图、三次前进都照做。"""
        for loads in (((0, 2),), ((-3, -1),)):                              # 后一个加载得快，只有刚点完那一眼看得到
            with self.subTest(loads=loads):
                self.task.click.reset_mock()
                self.whole_map(loads=loads)
                with self.assertRaisesRegex(RuntimeError, "同区定位"):
                    self.run_transfer()
                self.assertEqual(["m", "w", "w", "w"], [a[0] for a in self.actions])
                self.assertTrue(15 <= self.actions[0][1] < 21, self.actions)
                self.assertLess(self.clock - self.start, 65)

    def test_picking_up_after_the_map_waits_like_before(self):
        """整图飞完接着捡宝箱、捡蛋的，没有人替它换站：照旧等满 45 秒，单独去捡的也是这样。"""
        for flown, at_least in ((False, 15), (True, 45)):
            with self.subTest(flown=flown):
                self.task.click.reset_mock()
                self.whole_map()
                self.task._run_summary = SimpleNamespace(flown=flown, check=lambda: None, cancelled=None)
                with self.assertRaisesRegex(RuntimeError, "同区定位"):
                    self.run_transfer()
                self.assertTrue(at_least <= self.actions[0][1] < at_least + 6, self.actions)

    def test_with_another_station_nearby_it_gives_up_sooner(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.whole_map(spare=True)
        self.task._route_locator = Mock(region="fls")                       # 上次认出来还是在另一张图：请定位重来，可是不在这里干等
        with self.assertRaises(LandingUnlocated):
            self.run_transfer()
        self.assertEqual(["m", "w"], [a[0] for a in self.actions])
        self.assertLess(self.clock - self.start, 45)
        self.task._route_locator.request_locator_reset.assert_called_once_with("xysg")
        (name, picture), = [call.args for call in self.task._recorder.still.call_args_list if "landing_lost" in call.args[0]]
        self.assertLess(picture.shape[0], self.panel.shape[0], "只存左上角那一块")

    def test_already_on_the_other_station_it_tries_everything(self):
        self.whole_map(spare=True)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer(station=self.alternate())
        self.assertEqual(["m", "w", "w", "w"], [a[0] for a in self.actions])

    def test_found_after_twenty_seconds(self):
        for spare in (False, True):
            with self.subTest(spare=spare):
                self.task.click.reset_mock()
                self.whole_map(spare=spare)
                lost = SimpleNamespace(located=False)
                self.state.side_effect = lambda: self.origin if self.start is None or self.clock - self.start >= 20 else lost
                self.assertTrue(self.run_transfer())
                self.assertNotIn("w", [a[0] for a in self.actions])

    def test_a_slow_load_does_not_count(self):
        """点了「传送」过几秒才开始加载，那几秒里看到的技能栏不算；加载完，技能栏又过十秒才出来，从那时起数。"""
        self.whole_map(loads=((5, 60),))
        self.task._world_hud = lambda frame: not 5 < self.past() < 70
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertTrue(85 <= self.actions[0][1] < 92, self.actions)

    def test_the_load_may_start_late(self):
        """点了「传送」过了二十来秒才出加载画面（12-10 见过一次 25 秒）：没见过加载画面以前还没走，看到的技能栏是原来那个地方的，不自救。"""
        lost = SimpleNamespace(located=False)
        for spare in (False, True):
            for began, took in ((22, 60), (20, 45), (22, 20)):
                for hitch in ((), ((3, 3.6),)):                             # 点完以后卡一下没有画面，不是加载画面
                    with self.subTest(spare=spare, began=began, took=took, hitch=hitch):
                        self.task.click.reset_mock()
                        self.whole_map(spare=spare, loads=((began, began + took),))
                        shown = self.task.next_frame.side_effect
                        self.task.next_frame.side_effect = lambda: None if any(a <= self.past() < b for a, b in hitch) and shown() is not None else shown()
                        self.state.side_effect = lambda: self.origin if self.start is None or self.past() >= began + took + 3 else lost
                        self.assertTrue(self.run_transfer())
                        self.assertEqual([], self.actions)
                        self.assertLess(self.past(), began + took + 8)

    def test_no_load_ever_seen_waits_as_before(self):
        self.whole_map(loads=())
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual(["m", "w", "w", "w"], [a[0] for a in self.actions])
        self.assertGreaterEqual(self.actions[0][1], 40)
        self.task.click.reset_mock()
        self.whole_map(loads=(), reviewed=True)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual(["w", "m", "w", "w"], [a[0] for a in self.actions])
        self.assertTrue(24 <= self.actions[0][1] < 27, self.actions)

    def test_the_map_is_being_read_again(self):
        """满 12 秒软件自己让定位线程重开，慢电脑要把几张地图重新读一遍：读完以前开图、往前走都没有用，读好了从头数。"""
        for reads, first in ((8, 35), (90, 45)):                           # 最多还是等到老规矩的 45 秒
            for spare in (False, True):
                with self.subTest(reads=reads, spare=spare):
                    self.task.click.reset_mock()
                    self.whole_map(spare=spare)

                    class Service:                                          # 叫它重开以后，过一秒界面那条线才真的动手
                        region, asked, request_locator_reset = "fls", float("inf"), Mock(return_value=False)
                        restart_requested = property(lambda one: one.asked <= self.past() < one.asked + 1, lambda one, _: setattr(one, "asked", self.past()))
                        status = property(lambda one: "正在加载地图" if one.asked + 1 <= self.past() < one.asked + 1 + reads else "定位中")
                    service = self.task._route_locator = Service()
                    with patch("src.kibo.map_service.MapService.running", return_value=service), self.assertRaisesRegex(RuntimeError, "同区定位"):
                        self.run_transfer()
                    self.assertEqual(["m", "w"] if spare else ["m", "w", "w", "w"], [a[0] for a in self.actions])
                    self.assertTrue(first - 2 <= self.actions[0][1] - 2 < first + 5, self.actions)
                    if spare:
                        self.assertEqual(0 if reads > 60 else 1, service.request_locator_reset.call_count, "正在读的不掐掉")

    def test_a_reviewed_station_walks_first(self):
        """两处落点先往前走比先开图管用（_EARLY_LANDING）：照旧先走，只是提早。"""
        self.whole_map(reviewed=True)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual(["w", "m", "w", "w"], [a[0] for a in self.actions])
        self.assertTrue(15 <= self.actions[0][1] < 18, self.actions)

    def test_only_the_first_try_of_a_segment_may_swap(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        seen = []

        def land(route, state, **more):
            seen.append(vars(self.task).get("_may_swap"))
            if len(seen) < 2:
                raise LandingUnlocated("认不出")
            return True
        self.task._teleport_to_start = land
        self.task._last_transfer = None
        with patch("src.tasks.KiboRouteTask._alternate_station", return_value=self.alternate()):
            self.task._segment_start(self.route, self.state)
        self.assertEqual([True, False], seen)
        seen[:] = [None, None]
        self.task._transfer(self.route, self.state)
        self.assertFalse(seen[-1], "省时间的中途传送没有人替它换站")

    def test_recheck_each_input_even_after_confirmed_hud(self):
        for mode in ("hud", "mini", "none", "frozen", "load", "panel", "map"):
            with self.subTest(mode=mode):
                self.task.click.reset_mock()
                self.rescue_scene()
                old = self.task._world_hud
                self.task._world_hud = lambda f: self.clock-self.start < 20 or old(f)
                self.mode = mode
                if mode == "map":
                    self.task.ocr = lambda x, *a, **kw: [SimpleNamespace(name="冒险地图" if x == 0 else "测试节点")]
                with self.assertRaises(RuntimeError):
                    self.run_transfer()
                self.assertEqual(self.actions, [])

    def test_signed_out_while_it_is_loading(self):
        """加载的时候被顶下线，那个框后面还是加载画面：马上问得出来，不用等满 90 秒、再重试五次。"""
        from src.kibo.game_launcher import SignedOut
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.rescue_scene()
        self.mode = "load"
        seen = lambda task: self.clock - (self.start or self.clock) > 22 and (_ for _ in ()).throw(SignedOut("被顶了"))
        with patch.object(KiboRouteTask, "_box_up", seen), self.assertRaisesRegex(SignedOut, "被顶了"):
            self.run_transfer()
        self.assertLess(self.clock - self.start, 25)

    def test_pre_step_recovery_and_near_vs_distant_confirmation(self):
        self.rescue_scene()
        hits = iter([SimpleNamespace(located=True, region="fls"),
                     SimpleNamespace(located=True, region="xysg", x=2665, y=5254, provisional=True),
                     self.origin, self.origin])
        def state():
            if self.start is None:
                return self.origin
            if self.clock - self.start < 23:
                return SimpleNamespace(located=False)
            return next(hits)
        self.state.side_effect = state
        self.assertTrue(self.run_transfer())
        self.assertEqual(list(hits), [])
        self.assertEqual(self.actions, [])

    def test_first_step_recovers_city_station_without_map(self):
        self.rescue_scene()
        self.route.region = self.atlas.points[0].region = self.origin.region = "fls"
        for point in (self.route.waypoints[0], self.atlas.points[0]):
            point.x, point.y = 4347, 2483
        self.register.return_value = (1, (4347, 2483), .8)
        old = self.state.side_effect
        self.state.side_effect = lambda: self.origin if self.actions else old()
        self.assertTrue(self.run_transfer())
        self.assertEqual([a[0] for a in self.actions], ["w"])
        self.assertTrue(25 <= self.actions[0][1] < 26)
        self.assertLess(self.clock - self.start, 29)

    def test_recovered_during_pre_key_check(self):
        self.rescue_scene()
        old = self.state.side_effect
        def state():
            if self.start is not None and self.clock-self.start >= 25.05:
                return self.origin
            return old()
        self.state.side_effect = state
        self.assertTrue(self.run_transfer())
        self.assertEqual(self.actions, [])

    def test_no_map_or_additional_step_after_freeze(self):
        self.rescue_scene()
        tap = self.task._tap.side_effect
        def freeze(*args):
            tap(*args)
            self.mode = "frozen"
        self.task._tap.side_effect = freeze
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual([a[0] for a in self.actions], ["w"])

    def test_capture_error_stale_ocr_or_hud_animation_only_blocks_keys(self):
        from ok.task.exceptions import CaptureException
        self.task._world_hud = lambda f: True
        self.task._map_title_visible = lambda f: self.advance(1.1)
        first = np.full_like(self.panel, 100)
        frozen = first.copy()
        frozen[0, 0] = 0
        with patch("bsm.calibrate.detect_minimap", return_value=(1, 2, 3)):
            for images in ([first, CaptureException()], [first, first + 1], [first, frozen]):
                self.task.next_frame.side_effect = images
                self.assertFalse(self.task._landing_action(lambda: SimpleNamespace(located=False), walk=True))
        self.assertAlmostEqual(self.clock, 1.4)
        self.task._tap.assert_not_called()

    def test_close_only_verified_map_without_key(self):
        frame = np.full_like(self.panel, 90)
        boxes = [SimpleNamespace(name="冒险地图", y=40), SimpleNamespace(name="世界地图")]
        self.task.next_frame.return_value = frame
        self.task._map_title_visible = lambda frame: not self.task.click.called
        for extra in ("充值", ""):
            self.task.ocr = lambda **kw: boxes + [SimpleNamespace(name=extra)]
            self.assertEqual(self.task._close_landing_map(), not extra)
            self.assertEqual(self.task.click.call_count, 0 if extra else 1)
        self.task.send_key.assert_not_called()

    def test_close_ignored_click_and_one_false_negative_do_not_confirm(self):
        self.task.next_frame.return_value = np.full_like(self.panel, 90)
        self.task._map_title_visible = Mock(side_effect=[True, False, True, True])
        self.task.ocr = lambda **kw: [SimpleNamespace(name="冒险地图", y=40), SimpleNamespace(name="世界地图")]
        self.assertFalse(self.task._close_landing_map())
        self.assertEqual(self.task.click.call_count, 2)
        self.task.send_key.assert_not_called()

    def test_close_stale_decision_and_missing_frames_are_not_success(self):
        from ok.task.exceptions import CaptureBusyException
        frame = np.full_like(self.panel, 90)
        self.task.next_frame.side_effect = [CaptureBusyException(), frame, None, None, None]
        self.task._map_title_visible = lambda frame: True

        def slow(**kw):
            self.advance(1.1)
            return [SimpleNamespace(name="冒险地图", y=40), SimpleNamespace(name="世界地图")]
        self.task.ocr = slow
        self.assertFalse(self.task._close_landing_map())
        self.task.click.assert_not_called()
        self.task.send_key.assert_not_called()

    def static_map_scene(self, *, close_on=1, miss_title=0, miss_pair=0, extra="", recover=3):
        self.rescue_scene()
        self.open_map = False
        self.closes = []
        self.map_reads = self.pair_reads = 0
        static = np.full_like(self.panel, 103)
        frame, press, tap, ocr = (self.task.next_frame.side_effect, self.task.send_key.side_effect,
                                  self.task._tap.side_effect, self.task.ocr)
        state = self.state.side_effect

        def key(key):
            self.assertFalse(self.open_map, "地图上发键")
            press(key)
            if self.start is not None and key == "m":
                self.open_map = True

        def walk(key, seconds):
            self.assertFalse(self.open_map, "地图上前进")
            tap(key, seconds)

        def read(*area, **kw):
            if not self.open_map:
                return [] if self.closes else ocr(*area, **kw)
            self.assertTrue(np.array_equal(kw["frame"], static))
            if area:
                if area[0] == 0:
                    self.map_reads += 1
                if self.map_reads <= miss_title or area[0] != 0:
                    return []
                return [SimpleNamespace(name="冒险地图")]
            self.pair_reads += 1
            boxes = [SimpleNamespace(name="冒险地图", y=40), SimpleNamespace(name=extra)]
            if self.pair_reads > miss_pair:
                boxes.append(SimpleNamespace(name="世界地图"))
            return boxes

        def click(x, y, *args, **kw):
            if self.start is None:
                return  # 正常选点、传送
            self.assertTrue(self.open_map)
            self.assertAlmostEqual(x, 1864 / 1920)
            self.assertAlmostEqual(y, 45 / 1080)
            self.closes.append(self.clock)
            if len(self.closes) >= close_on:
                self.open_map = False

        def capture():
            if self.open_map:
                return static.copy()
            if self.closes and self.task.click.call_count < 2:  # 仅复核残图的测试无选点、传送
                return np.full_like(static, 80)
            return frame()

        self.task.next_frame.side_effect = capture
        self.task.ocr = read
        self.task.send_key.side_effect = key
        self.task._tap.side_effect = walk
        self.task.click.side_effect = click
        self.state.side_effect = lambda: self.origin if self.task._tap.call_count >= recover else state()

    def test_static_map_closes_then_second_and_third_walk_recover(self):
        self.static_map_scene()
        self.assertTrue(self.run_transfer())
        self.assertEqual([a[0] for a in self.actions], ["w", "m", "w", "w"])
        self.assertEqual(len(self.closes), 1)
        self.assertEqual(self.actions[0][2], 1.2)
        self.assertEqual(sum("认不出位置" in c.args[0] for c in self.task.log_info.call_args_list), 1)

    def test_first_title_and_first_pair_missed_then_second_walk_recovers(self):
        self.static_map_scene(miss_title=1, miss_pair=1, recover=2)
        self.assertTrue(self.run_transfer())
        self.assertEqual([a[0] for a in self.actions], ["w", "m", "w"])
        self.assertEqual((len(self.closes), self.pair_reads), (1, 2))

    def test_close_retries_in_wait_after_three_ignored_clicks(self):
        self.static_map_scene(close_on=4)
        self.assertTrue(self.run_transfer())
        self.assertEqual(len(self.closes), 4)
        self.assertGreater(self.closes[3] - self.closes[2], 1)
        self.assertLess(self.clock - self.start, 82)

    def test_static_map_never_closes_blocks_keys_and_times_out(self):
        self.static_map_scene(close_on=100)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertGreater(len(self.closes), 3)
        self.assertEqual([a[0] for a in self.actions], ["w", "m"])
        self.assertTrue(85 < self.clock - self.start < 92)
        self.assertTrue(self.task._transfer_pending)
        self.assertTrue(any("未收起" in c.args[0] for c in self.task.log_info.call_args_list))

    def test_next_transfer_recovers_leftover_plain_map(self):
        self.static_map_scene(miss_title=1, miss_pair=1)
        self.start = 0
        self.open_map = self.task._transfer_pending = True
        self.task._await_world_after_transfer()
        self.assertEqual(len(self.closes), 1)
        self.assertFalse(self.task._transfer_pending)
        self.assertFalse(self.open_map)
        self.assertEqual(self.actions, [])

    def test_next_transfer_from_residual_map_through_new_landing(self):
        self.rescue_scene()
        self.task._transfer_pending = True
        residual = np.full_like(self.panel, 102)
        world = np.full_like(self.panel, 85)
        after_close = []
        normal_click = self.task.click
        normal_frame = self.task.next_frame.side_effect
        normal_ocr = self.task.ocr

        def close(x, y):
            self.assertTrue(self.task._transfer_pending)
            self.assertFalse(after_close)
            self.task.send_key.assert_not_called()
            after_close.append((x, y))
            self.task.click = normal_click

        def capture():
            if not self.task._transfer_pending:
                return normal_frame()
            return world if after_close else residual

        def read(*area, **kw):
            if not self.task._transfer_pending:
                return normal_ocr(*area, **kw)
            if after_close:
                return []
            return [SimpleNamespace(name="冒险地图", y=40), SimpleNamespace(name="世界地图")]

        self.task.ocr = read
        self.task.next_frame.side_effect = capture
        self.task.click = Mock(side_effect=close)
        self.state.side_effect = lambda: self.origin
        self.assertTrue(self.run_transfer())
        self.assertEqual(after_close, [(1864 / 1920, 45 / 1080)])
        self.assertEqual(normal_click.call_count, 2)
        self.task.send_key.assert_called_once_with("m")
        self.task._mark_teleport_ground.assert_called_once_with(self.origin)
        self.assertFalse(self.task._transfer_pending)

    def detail_scene(self, title="冒险地图", button="传送", extra=(), *, lang="zh-CN",
                     local=None, pos=(174, 93), after=None):
        self.task._transfer_pending = True
        self.task._game_lang = lang
        world = np.full_like(self.panel, 90)
        self.task.next_frame.side_effect = [self.panel, world if after is None else after]
        self.task.send_key.reset_mock()
        self.task._require_front.reset_mock()

        def read(*area, frame):
            if frame is not self.panel:
                return []
            if area:
                return [SimpleNamespace(name=title if local is None else local)] if area[0] == 0 else []
            return [SimpleNamespace(name=title, x=5, y=2, width=12, height=5),
                    SimpleNamespace(name=button, x=pos[0]-5, y=pos[1]-2, width=10, height=4),
                    *(SimpleNamespace(name=n) for n in extra)]
        self.task.ocr = read

    def test_detail_retry_localized_or_damaged_title(self):
        for lang, title, button, local in (
                ("zh-CN", "冒险地图", "传送", None),
                ("zh-TW", "冒險地圖", "傳送", "誤讀"),
                ("ja", "冒険マップ", "ワープ", "不明"),
                ("zh-CN", "冒地图", "传送", None),
                ("zh-CN", "误读", "传送", "冒检地扫")):
            with self.subTest(lang=lang, title=title):
                self.detail_scene(title, button, lang=lang, local=local)
                self.task._await_world_after_transfer()
                self.task.send_key.assert_called_once_with("m")
                self.task._require_front.assert_called_once()
                self.task.click.assert_not_called()
                self.assertFalse(self.task._transfer_pending)

    def test_detail_retry_refuses_overlays_and_uncertain_buttons(self):
        cases = [dict(extra=items) for items in (("充值",), ("購買",), ("購入",), ("月パス",),
                 ("ログイン",), ("验证码",), ("验", "证码"), ("98", "円"), ("今日奖励",),
                 ("公告",), ("确认",), ("世界地图",), ("传送",))]
        cases += [dict(button="前往传送"), dict(pos=(80, 90)), dict(pos=(174, 20)),
                  dict(title="无法辨别"), dict(button="")]
        for case in cases:
            with self.subTest(case=case):
                self.detail_scene(**case, after=self.panel)
                with self.assertRaisesRegex(RuntimeError, "尚未关闭"):
                    self.task._await_world_after_transfer()
                self.task.send_key.assert_not_called()
                self.task.click.assert_not_called()
                self.assertTrue(self.task._transfer_pending)

    def test_detail_retry_stale_frame_or_panel_remaining_blocks_transfer(self):
        for delay in (0., 1.1):
            self.detail_scene(after=self.panel)
            self.task._require_front.side_effect = lambda: self.advance(delay)
            with self.assertRaisesRegex(RuntimeError, "尚未关闭"):
                self.task._await_world_after_transfer()
            self.assertEqual(self.task.send_key.call_count, int(delay == 0))
            self.assertTrue(self.task._transfer_pending)

    def test_pending_protected_detail_never_receives_key(self):
        for extra in ("充值", "输入账号"):
            with self.subTest(extra=extra):
                self.task._transfer_pending = True
                self.task.next_frame.return_value = self.panel
                self.task.ocr = lambda *area, **kw: [SimpleNamespace(name="冒险地图", y=40),
                                                    SimpleNamespace(name="传送"), SimpleNamespace(name=extra)]
                with self.assertRaisesRegex(RuntimeError, "尚未关闭"):
                    self.run_transfer()
                self.task.click.assert_not_called()
                self.task.send_key.assert_not_called()
                self.assertTrue(self.task._transfer_pending)

    def test_paid_map_during_rescue_never_clicked(self):
        self.static_map_scene(extra="充值")
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertGreater(self.pair_reads, 0)
        self.assertEqual(self.closes, [])
        self.assertEqual([a[0] for a in self.actions], ["w", "m"])

    def test_pending_login_map_no_click_or_key(self):
        self.static_map_scene(extra="验证码")
        self.start = 0
        self.open_map = self.task._transfer_pending = True
        with self.assertRaisesRegex(RuntimeError, "尚未关闭"):
            self.task._await_world_after_transfer()
        self.assertGreater(self.pair_reads, 0)
        self.task.click.assert_not_called()
        self.assertEqual(self.actions, [])
        self.assertTrue(self.task._transfer_pending)

    def test_rejected_open_and_walk_retry_in_step_without_duplicates(self):
        self.static_map_scene()
        hud = self.task._world_hud
        blocked = []

        def visible(frame):
            if 46 < self.clock - self.start < 50:
                return False
            if self.closes and len(blocked) < 2:
                blocked.append(self.clock)
                return False
            return hud(frame)
        self.task._world_hud = visible
        self.assertTrue(self.run_transfer())
        self.assertEqual([a[0] for a in self.actions], ["w", "m", "w", "w"])
        self.assertGreaterEqual(self.actions[1][1], 50)
        self.assertEqual(len(blocked), 2)
        self.assertGreater(self.actions[2][1] + self.start, blocked[-1])
        rejected = [c.args[0] for c in self.task.log_info.call_args_list if "技能栏" in c.args[0] and "拒绝" in c.args[0]]
        self.assertEqual(len(rejected), 2, rejected)
        self.assertIn("开图", rejected[0])
        self.assertIn("前进", rejected[1])

    def test_segment_window_counts_failures_even_after_counter_resets(self):
        from src.tasks.KiboRouteTask import _TransferWindow
        self.task._transfer_window = _TransferWindow("段首", self.clock)
        self.task._await_world_after_transfer = Mock()
        self.task._transfer_failures = 0
        def teleport(*a, **kw):
            self.advance(100)
            if self.clock <= 400:
                raise RuntimeError("未定位")
            self.task._transfer_landed_start = self.clock - 45.5
            return True
        self.task._teleport_to_start = teleport
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "没有目标区域定位"):
                self.task._segment_start(self.route, lambda: SimpleNamespace(located=False))
        self.task._segment_start(self.route, self.state)
        self.advance(44.9)
        self.task._finish_transfer_timing(lambda: SimpleNamespace(mounted=True))
        self.assertEqual(self.task._transfer_failures, 0)
        self.task.log_info.assert_any_call("段首到确认骑乘耗时 544.90 秒，传送失败 4 次")
        self.task.log_info.assert_any_call("传送至确认骑乘耗时 90.40 秒")

    def test_escape_window_includes_failed_attempt(self):
        from src.kibo.route import Route, Stuck, Waypoint
        route = Route("合成", "xysg", [Waypoint(1, 2), Waypoint(3, 4)])
        nav = Mock()
        nav.walk.side_effect = [Stuck(1), None]
        self.task._hold_forward = Mock()
        self.task._state = lambda: SimpleNamespace(mounted=True)
        def attempt(*a, **kw):
            self.advance(10)
            if self.clock == 10:
                raise RuntimeError("模拟失败")
            self.task._transfer_landed_start = 10
            return True
        self.task._teleport_to_start = attempt
        self.task._walk(nav, route, 1, Mock(), Mock(), False)
        self.task.log_info.assert_any_call("脱困到确认骑乘耗时 20.00 秒，传送失败 1 次")
        self.task.log_info.assert_any_call("脱困单次至确认骑乘耗时 10.00 秒")
        self.assertFalse(any("传送脱困" in c.args[0] for c in self.task.log_info.call_args_list))

    def test_recall_z_and_t_retry_observe_without_controlling(self):
        self.task._hint_text = Mock(side_effect=["退出骑乘", "骑乘", "骑乘"])
        self.task._kibo_summoned = Mock(side_effect=[True, False])
        self.task.ocr = lambda *a, **kw: [SimpleNamespace(
            name="召出奇波" if self.task._tap.call_count == 2 else "骑乘")]
        self.task._owner_recall_kibo()
        self.assertAlmostEqual(self.clock, 5.2)
        self.assertEqual([c.args[0] for c in self.task._tap.call_args_list], ["t", "z", "t", "t"])
        lines = [c.args[0] for c in self.task.log_info.call_args_list if "召回提示" in c.args[0]]
        self.assertEqual(len(lines), 4)
        self.assertIn("Z 唤回奇波→召出奇波", lines[1])
        self.assertIn("未观测到变化", lines[-1])

    def test_owner_hint_two_consistent_frames_then_endpoint(self):
        self.task._hint_text = Mock(side_effect=["退出骑乘", "骑乘", "退出骑乘"])
        self.task._kibo_summoned = Mock(return_value=False)
        self.task.ocr = lambda *a, **kw: [SimpleNamespace(
            name="骑乘" if self.task._tap.call_count == 1 else "退出骑乘")]
        self.task._owner_recall_kibo()
        self.assertAlmostEqual(self.clock, .8)
        self.assertEqual([c.args[0] for c in self.task._tap.call_args_list], ["t", "t"])
        self.assertEqual(self.task._hint_text.call_count, 3)
        lines = [c.args[0] for c in self.task.log_info.call_args_list if "召回提示" in c.args[0]]
        self.assertEqual(len(lines), 2)
        self.assertIn("退出骑乘→骑乘", lines[0])
        self.assertNotIn("未观测", lines[0])

    def test_recall_flicker_late_disagreement_unknown_and_wheel_wait(self):
        from src.tasks.KiboRouteTask import _observe_recall
        for stream, endpoints, before in (
                (["骑乘", "", "骑乘"], ["退出骑乘"], "退出骑乘"),
                (["骑乘", "骑乘"], ["退出骑乘", "骑乘"], "退出骑乘"),
                (["开启骑乘轮盘"] * 6, ["退出骑乘"], "退出骑乘"),
                (["退出骑乘"] * 6, ["退出骑乘"], "其他")):
            with self.subTest(before=before, stream=stream):
                self.clock = 0
                it = iter(stream)
                self.task.ocr = lambda *a, **kw: [SimpleNamespace(name=next(it, ""))]
                self.task._hint_text = Mock(side_effect=endpoints)
                self.assertEqual(_observe_recall(self.task, "t", before, 2., check=True), endpoints[-1])
                self.assertAlmostEqual(self.clock, 2.)

    def city_rescue(self, *, failures=0, close_on=1):
        from src.tasks.KiboRouteTask import _TransferWindow
        self.static_map_scene(close_on=close_on, recover=100)
        self.task._transfer_window = _TransferWindow("段首", 0, failures)
        self.route.region = self.atlas.points[0].region = self.origin.region = "fls"
        for point in (self.route.waypoints[0], self.atlas.points[0]):
            point.x, point.y = 4347, 2483
        self.register.return_value = (1, (4347, 2483), .8)

    def test_city_first_attempt_saves_only_empty_tail(self):
        self.city_rescue()
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.task._teleport_to_start(self.route, self.state)
        self.assertEqual([a[0] for a in self.actions], ["w", "m", "w", "w"])
        self.assertTrue(8 <= self.clock-self.start-self.actions[-1][1]-1.2 < 8.6)
        self.assertTrue(self.task._transfer_pending)
        self.assertTrue(any("传送首轮等技能栏" in c.args[0] for c in self.task.log_info.call_args_list))

    def test_city_retry_keeps_full_wait(self):
        self.city_rescue(failures=1)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertGreater(self.clock-self.start-self.actions[-1][1], 16.)

    def test_city_without_verified_close_never_shortens_or_walks(self):
        self.city_rescue(close_on=100)
        with self.assertRaisesRegex(RuntimeError, "同区定位"):
            self.run_transfer()
        self.assertEqual([a[0] for a in self.actions], ["w", "m"])
        self.assertGreater(self.clock-self.start, 85.)

    def test_city_late_fix_before_eight_seconds_wins(self):
        self.city_rescue()
        old = self.state.side_effect
        self.state.side_effect = lambda: (self.origin if len(self.actions) == 4 and
            self.clock-self.start-self.actions[-1][1] >= 8.9 else old())
        self.assertTrue(self.run_transfer())
        self.assertFalse(self.task._transfer_pending)

    def test_prior_off_by_default_and_disabled(self):
        self.prepare_unlocated_landing()
        for setting in (None, False):
            if setting is not None:
                self.task.config["传送先验重定位"] = setting
            with self.assertRaisesRegex(RuntimeError, "仍未取得同区定位"):
                self.attempt_landing()
            self.task._route_locator.request_landing_prior.assert_not_called()

    def test_beside_a_boss_the_landing_is_looked_for_where_it_really_is(self):
        """首领的落点离图标 26 到 70 米：点的是图标，认落点要去落点那里认。"""
        self.prepare_unlocated_landing()
        self.task.config["传送先验重定位"] = True
        self.after_transfer(90)
        request = self.task._route_locator.request_landing_prior
        landing = SimpleNamespace(located=True, region="xysg", x=2003, y=2198)
        old = self.state.side_effect
        self.state.side_effect = lambda: landing if request.called else old()
        port = teleport.BossPort(self.atlas.points[0].name, 2000, 2000, (2000, 2200))
        self.assertTrue(self.run_transfer(station=SimpleNamespace(point=port, waypoint=SimpleNamespace(x=2000, y=2200))))
        request.assert_called_once_with("xysg", 2000, 2200)

    def test_a_look_beside_a_boss_is_not_booked_on_landing(self):
        """站着落在洞里，登记触地时会顺手记一遍扫描账：转完一圈才算看过，这一遍不能记。"""
        port = teleport.BossPort(self.atlas.points[0].name, 2000, 2000, (2000, 2000))
        for more in ({"scan": False}, {}):
            self.prepare_last_hud()
            self.task.click.reset_mock()
            self.assertTrue(self.run_transfer(station=SimpleNamespace(point=port, waypoint=SimpleNamespace(x=2000, y=2000), **more)))
            self.task._mark_teleport_ground.assert_called_once_with(self.landing, **more)

    def test_near_same_region_and_retry_require_confirmation(self):
        self.prepare_unlocated_landing()
        self.after_transfer(90)
        near = SimpleNamespace(located=True, region="xysg", x=2000, y=2000, provisional=True)
        far = SimpleNamespace(located=True, region="xysg", x=1750, y=2000, provisional=True)
        confirmed = SimpleNamespace(located=True, region="xysg", x=2010, y=2000)
        samples = iter([near, far, far, confirmed])
        self.state.side_effect = lambda: next(samples) if self.task.click.called else self.origin
        self.assertTrue(self.run_transfer())
        self.task._mark_teleport_ground.assert_called_once_with(confirmed)
        self.assertIsNone(self.task._wait_landing_fix(lambda: near, "xysg", 1))
        self.assertIs(self.task._wait_landing_fix(lambda: confirmed, "xysg", 1), confirmed)

    def test_provisional_near_then_confirmed_far_does_not_credit_station(self):
        self.prepare_unlocated_landing()
        self.after_transfer(90)
        near = SimpleNamespace(located=True, region="xysg", x=2000, y=2000, provisional=True)
        far = SimpleNamespace(located=True, region="xysg", x=1750, y=2000, provisional=False)
        samples = iter([near, near, far, far])
        self.task._landing_history = {}
        self.state.side_effect = lambda: next(samples) if self.task.click.called else self.origin
        self.assertTrue(self.run_transfer())
        self.task._mark_teleport_ground.assert_called_once_with(far)
        self.assertEqual(self.task._landing_history, {})

    def test_stable_hud_requests_once_before_walking(self):
        self.prepare_unlocated_landing()
        self.task.config["传送先验重定位"] = True
        self.after_transfer(90)
        request = self.task._route_locator.request_landing_prior
        landing = SimpleNamespace(located=True, region="xysg", x=2000, y=2000)
        old = self.state.side_effect
        self.state.side_effect = lambda: landing if request.called else old()
        self.assertTrue(self.run_transfer())
        request.assert_called_once_with("xysg", 2000, 2000)
        self.task._ensure_located.assert_not_called()
        self.assertEqual(self.task._landing_history[("xysg", 2000, 2000)], 1)

    def test_history_prefers_close_confirmed_legal_station(self):
        from src.tasks.KiboRouteTask import _select_transfer
        from src.kibo.teleport import METERS_PER_PIXEL
        near = self.atlas.points[0]
        other = SimpleNamespace(**dict(vars(near), x=2040))
        self.atlas.points.append(other)
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[]))

        def choice(allowed=lambda *_: True):
            return _select_transfer(self.task, "xysg", near, METERS_PER_PIXEL["xysg"], allowed=allowed)[0]

        self.assertIs(choice(), near)
        self.task._landing_history = {("xysg", 2000, 2000): -1}
        self.assertIs(choice(), other)
        self.task._landing_history = {("xysg", 2040, 2000): 1}
        self.assertIs(choice(), other)
        self.assertIs(choice(lambda p, q: p[0] == 2000), near)
        self.task._takeoff_bad = {("xysg", 2040, 2000)}
        self.assertIs(choice(), near)
        self.task._takeoff_bad.clear()
        other.x = 2200
        self.task._landing_history = {("xysg", 2200, 2000): 1}
        self.assertIs(choice(), near)

    def alternate(self, waypoint=0):
        from src.tasks.KiboRouteTask import _AlternateStation
        return _AlternateStation(self.atlas.points[0], self.route.waypoints[waypoint])

    def test_alternate_checks_range_from_selecting_waypoint(self):
        self.prepare_unlocated_landing()
        self.after_transfer(90)
        self.route.waypoints.insert(0, SimpleNamespace(x=3000, y=2000))
        self.state.side_effect = lambda: self.origin
        self.assertTrue(self.task._teleport_to_start(self.route, self.state, force=True,
                                                     station=self.alternate(1)))
        self.assertLess(self.clock, 25)
        self.task._ensure_located.assert_not_called()
        self.task._mark_teleport_ground.assert_called_once_with(self.origin)

    def test_alternate_excludes_all_failures_and_ranks_nearby_successes(self):
        from src.tasks.KiboRouteTask import _alternate_station
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[]))
        self.enterContext(patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True))
        base = vars(self.atlas.points[0])
        self.atlas.points.extend(SimpleNamespace(**dict(base, x=x)) for x in (2010, 2020, 2040, 2300))
        failed = {("xysg", 2000, 2000)}
        history = self.task._landing_history = {("xysg", 2010, 2000): -1, ("xysg", 2300, 2000): 1}
        self.assertEqual(_alternate_station(self.task, self.route, failed).point.x, 2020)
        history["xysg", 2040, 2000] = 1
        self.assertEqual(_alternate_station(self.task, self.route, failed).point.x, 2040)
        for x in (2020, 2040, 2300):
            history["xysg", x, 2000] = -1
        self.assertIsNone(_alternate_station(self.task, self.route, failed))

    def test_alternate_station_rejects_distant_same_region(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.prepare_unlocated_landing()
        self.after_transfer(90)
        self.origin.x = 1499  # 距图标及航点 501 米
        self.state.side_effect = lambda: self.origin
        with self.assertRaises(LandingUnlocated):
            self.task._teleport_to_start(self.route, self.state, force=True, station=self.alternate())
        self.task._mark_teleport_ground.assert_called_once_with()        # 只作废旧高度，不当作落在了传送点

    def test_alternate_station_accepts_two_confirmed_in_range_before_timeout(self):
        self.prepare_unlocated_landing()
        self.after_transfer(90)
        lost = SimpleNamespace(located=False)
        far = SimpleNamespace(**dict(vars(self.origin), x=1499))
        temp = SimpleNamespace(**vars(self.origin), provisional=True)
        hits = iter([self.origin, far, self.origin, temp, self.origin, lost, self.origin, self.origin])
        self.state.side_effect = lambda: next(hits) if self.task.click.called else self.origin
        self.assertTrue(self.task._teleport_to_start(self.route, self.state, force=True,
                                                     station=self.alternate()))
        self.assertFalse(list(hits))
        self.assertLess(self.clock, 25)
        self.task._ensure_located.assert_not_called()
        self.task._mark_teleport_ground.assert_called_once_with(self.origin)
        self.assertFalse(vars(self.task).get("_landing_history"))

    def test_segment_uses_second_waypoint_station_without_skipping_first(self):
        from src.kibo.route import Waypoint
        from src.tasks.KiboRouteTask import LandingUnlocated
        first = self.atlas.points[0]
        second = SimpleNamespace(**dict(vars(first), x=2700))
        self.atlas.points.append(second)
        self.route.waypoints = [Waypoint(2000, 2000), Waypoint(2000, 2100)]
        self.route.actions = [object()]
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[]))
        def allowed(a, b):
            return a != (second.x, second.y) or b != (first.x, first.y)
        self.enterContext(patch("src.kibo.planner.flight_edge_check", return_value=allowed))
        self.task._last_transfer = ("xysg", 2000, 2000)
        self.task._teleport_to_start = Mock(side_effect=[LandingUnlocated(), True])
        self.origin.x, self.origin.m_per_px = second.x, .3
        self.assertTrue(self.task._segment_start(self.route, self.state))
        self.assertEqual(self.task._teleport_to_start.call_count, 2)
        options = self.task._teleport_to_start.call_args.kwargs
        self.assertTrue(options["force"])
        self.assertIs(options["station"].point, second)
        self.assertIs(options["station"].waypoint, self.route.waypoints[1])
        self.assertEqual(self.route.waypoints[0].x, 2000)
        bends = []
        with patch("src.kibo.planner.grid_detour", return_value=[(2000, 2100)]):
            self.task._check_approach(self.route, 0, self.state, bends.extend, strict=True)
        self.assertEqual(bends, [(2000, 2100)])
        with self.assertRaisesRegex(RuntimeError, "存在障碍"):
            self.task._check_approach(self.route, 0, self.state, strict=True)
        self.origin.provisional = True
        self.task._ensure_located = Mock(return_value=False)
        with self.assertRaisesRegex(RuntimeError, "正式定位"):
            self.task._check_approach(self.route, 0, self.state, strict=True)

        self.task._ensure_located.assert_called_once()
        self.task._ensure_located.side_effect = lambda *a, **kw: True
        self.state.side_effect = [SimpleNamespace(located=False)] * 7 + [SimpleNamespace(
            located=True, region="xysg", x=2000, y=2000, m_per_px=.3)]
        self.task._check_approach(self.route, 0, self.state, strict=True)
        self.assertEqual(self.task._ensure_located.call_count, 2)

    def test_alternate_is_scoped_to_single_retry_and_next_point_can_skip_transfer(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.task._last_transfer = ("xysg", 2000, 2000)
        station = self.atlas.points[0]
        real = self.task._teleport_to_start
        self.task._teleport_to_start = Mock(side_effect=[LandingUnlocated(), RuntimeError("面板失败")])
        with patch("src.tasks.KiboRouteTask._alternate_station", return_value=station) as choose:
            self.task._await_world_after_transfer = Mock()
            self.task._map_title_visible = Mock(return_value=False)
            self.task.next_frame.return_value = np.full_like(self.panel, 90)
            with patch("src.kibo.no_go.zones", return_value=[]):
                self.assertIsNone(self.task._segment_start(self.route, self.state))
            self.task._await_world_after_transfer.assert_called_once()
            self.assertIn("从当前位置直接飞往起点", self.task._diagnostic.call_args.args[0])
            self.route.waypoints = [SimpleNamespace(x=1810, y=2000)]
            self.task._teleport_to_start = Mock(wraps=real)
            self.assertFalse(self.task._segment_start(self.route, self.state))
            self.assertEqual(self.task._teleport_to_start.call_args.kwargs, {})
            self.task.click.assert_not_called()
            choose.assert_called_once()

    def test_alternate_failure_keeps_world_region_and_no_go_checks(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.task._last_transfer = ("xysg", 2000, 2000)
        self.task._await_world_after_transfer = Mock()
        self.task._map_title_visible = Mock(return_value=False)
        self.task.next_frame.return_value = np.full_like(self.panel, 90)
        self.enterContext(patch("src.tasks.KiboRouteTask._alternate_station", return_value=self.alternate()))
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[Mock()]))
        for region, panel, error in (("fls", False, "目标区域"), ("xysg", True, "面板"),
                                     ("xysg", False, "穿过城区")):
            with self.subTest(error=error):
                self.task._transfer_failures = 0
                self.task._teleport_to_start = Mock(side_effect=[LandingUnlocated(), RuntimeError()])
                self.origin.region = region
                self.task._panel_visible = Mock(return_value=panel)
                with self.assertRaisesRegex(RuntimeError, error):
                    self.task._segment_start(self.route, self.state)
        self.assertEqual(self.task._await_world_after_transfer.call_count, 3)

    def test_segment_exhausted_border_or_trapped_station_retries_normally(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        base = vars(self.atlas.points[0])
        self.atlas.points.extend(SimpleNamespace(**dict(base, x=x, sub=sub)) for x, sub in (
            (2290, "sceneBorderTransfer"), (2300, "transfer"), (2550, "transfer")))
        self.task._takeoff_bad = {("xysg", 2550, 2000)}
        self.task._last_transfer = ("xysg", 2000, 2000)
        self.task._teleport_to_start = Mock(side_effect=LandingUnlocated())
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[]))
        self.enterContext(patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True))
        self.task._await_world_after_transfer = Mock()
        self.task._map_title_visible = Mock(return_value=False)
        self.task.next_frame.return_value = np.full_like(self.map_frame, 90)
        self.assertFalse(self.task._segment_start(self.route, self.state))
        self.assertEqual([c.kwargs for c in self.task._teleport_to_start.call_args_list], [{}, {}])
        self.task._await_world_after_transfer.assert_called_once()
        self.assertEqual(self.task._transfer_failures, 2)
        self.task._tap.assert_not_called()

    def test_service_scopes_landing_to_route_and_invalidates_old_frames(self):
        service = MapService()
        service.worker = Mock()
        request = service.worker.request_landing_prior
        service.set_region("xysg")
        self.assertFalse(service.request_landing_prior("xysg", 1, 2))
        service.set_locator_region("fls")
        self.assertFalse(service.request_landing_prior("xysg", 1, 2))
        self.assertFalse(service.request_landing_prior("fls", float("nan"), 2))
        request.assert_not_called()
        generation = service.generation
        service.fix = object()
        self.assertTrue(service.request_landing_prior("fls", 1, 2))
        request.assert_called_once_with(generation + 1, "fls", 1, 2)
        self.assertIsNone(service.fix)
        service.set_locator_region(None)
        self.assertFalse(service.request_landing_prior("fls", 1, 2))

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
        self.assertEqual([call(), call(self.origin)], self.task._mark_teleport_ground.call_args_list)     # 第一次没认出位置：只作废旧高度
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
        self.assertTrue(all(c == call() for c in self.task._mark_teleport_ground.call_args_list))    # 都没认出落在哪：旧高度作废，不给触地信用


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

    def test_long_drags_stay_off_the_buttons(self):
        """一下拖得长了，起点会挪到上下两头：左上角有世界等级的按钮，底下有缩放条，按在上面图不动。"""
        import numpy as np
        from src.kibo.teleport import drag_origin, drag_step
        frame = np.random.default_rng(1).integers(0, 255, (1080, 1920, 3), np.uint8)
        for dx, dy in ((0, 3), (0, -3), (3, 3), (3, -3), (-3, 3), (-3, -3), (.6, 1.2), (.3, 2), (.35, 1), (2, 0)):
            for bad in ((), ((.43, .15),), ((.43, .83), (.4, .8))):
                with self.subTest(dx=dx, dy=dy, bad=bad):
                    step = drag_step(dx, dy, short=bool(bad))
                    x, y = drag_origin(frame, *step, bad)
                    for at in (y, y + step[1]):
                        self.assertTrue(.12 <= at <= .9, at)
                    self.assertFalse(x < .25 and y < .22, (x, y))
                    self.assertFalse(.36 <= x <= .64 and y >= .85, (x, y))
        for want, got in ((.7, drag_step(0, 3)[1]), (-.55, drag_step(0, -3, short=True)[1]), (.45, drag_step(3, 0)[0]), (.2, drag_step(0, .2)[1])):
            self.assertAlmostEqual(want, got)

    def test_a_drag_that_fits_nowhere_does_not_go_round_for_ever(self):
        import numpy as np
        from src.kibo.teleport import drag_origin
        frame = np.zeros((1080, 1920, 3), np.uint8)
        self.assertEqual(2, len(drag_origin(frame, 0, .9)))
        self.assertEqual(2, len(drag_origin(frame, 0, .9, [(.43, .05)])))

    def test_falls_back_when_everything_excluded(self):
        import numpy as np
        from src.kibo.teleport import drag_origin
        frame = np.zeros((1080, 1920, 3), np.uint8)
        everything = [(x / 20, y / 20) for x in range(21) for y in range(21)]
        self.assertEqual(drag_origin(frame, .2, .1, everything), drag_origin(frame, .2, .1))
