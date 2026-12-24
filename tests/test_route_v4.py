import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.game_launcher import LaunchPaused
from src.kibo.route import FlightHeight
from src.kibo.teleport import map_header
from src.kibo.terrain import Terrain, canopy_extra
from src.tasks.KiboRouteTask import KiboRouteTask, SENSITIVITY


class RouteV4Tests(unittest.TestCase):
    def test_continuity_includes_intermediate_cells(self):
        # 中间格（相邻层或未知岩格）都不打断：回到触地层 ±1 内仍可信，超过 120 秒不可信（Claude 2026-12-08）
        for middle in (2, 255):
            grid = Terrain(np.array([[1, middle, 1]]), np.zeros((1, 3), bool))
            f = FlightHeight(height=40, ground_time=0)
            f.record_ground_level(True, 1)
            f.track_terrain(grid, (1, 1))
            self.assertEqual(f.observed_height(120, True, 1), 40)
            self.assertIsNone(f.observed_height(121, True, 1))
            f.track_terrain(grid, (11, 1))
            self.assertIsNotNone(f.observed_height(10, True, 1))
            self.assertIsNotNone(f.observed_height(10, True, 3))  # v6：上坡可信
            f2 = FlightHeight(height=40, ground_time=0)
            f2.record_ground_level(True, 3)
            self.assertIsNone(f2.observed_height(10, True, 1))  # 下降两层不可信

    def test_visual_veto_expires(self):
        f = FlightHeight(height=40, ground_time=0)
        f.record_ground_level(True, 1)
        f.visual_samples = ((3, 120), (4, 95), (5, 110), (6, 15))  # v6：需 4 个读数
        self.assertIsNone(f.observed_height(7, True, 1))
        self.assertEqual(f.observed_height(18, True, 1), 40)

    def test_single_downhill_step_stays_in_cruise_band(self):
        f = FlightHeight(height=40, target=40)
        f.record_ground_level(True, 3)
        f.ground(2)
        self.assertEqual(f.height, 43)
        self.assertEqual(f.correction(), 0)

    def test_layered_header_requires_independent_evidence(self):
        self.assertTrue(map_header("冒险地丹考地", "汐变圆影 ０ 层"))
        self.assertTrue(map_header("新芽山谷", "汐变圆影0层"))
        self.assertTrue(map_header("G国险地巡游团", "沙变潮影0层"))  # 2026-12-09 实际读到的标题
        self.assertFalse(map_header("G国险地巡游团", ""))
        self.assertFalse(map_header("商城", "0层"))
        self.assertFalse(map_header("新芽山谷", ""))
        self.assertTrue(map_header("冒地图克大风车", ""))  # 2026-12-10 实跑读到的标题
        self.assertTrue(map_header("冒检地扫克大风车", ""))  # 2026-12-11 实跑读到的标题
        self.assertFalse(map_header("敬请期待", ""))
        self.assertFalse(map_header("?EscN", ""))

    def test_ground_mount_and_airborne_controls(self):
        task = Mock()
        for text, expected in (("退出骑乘 跳跃", True), ("提升高度 降低高度", False),
                               ("退出骑乘", None), ("无法起飞", None)):
            task.ocr.return_value = [SimpleNamespace(name=text)]
            self.assertIs(KiboRouteTask._landed(task), expected)
            self.assertEqual(task._ground_mount_only, "跳跃" in text)

    def test_yaw_correction_stops_when_aligned(self):
        task = Mock(config={SENSITIVITY: 10})
        with patch("src.kibo.camera_check.yaw_offset", side_effect=[-172, -35, 5]):
            KiboRouteTask._align_mount_camera(task)
        self.assertEqual([c.args for c in task._pixels.call_args_list], [(500,), (350,)])

    def test_filled_fan_needs_consistent_inner_rings(self):
        from src.kibo import boundary  # noqa: F401  （把 apmap 加进 sys.path）
        from src.kibo.camera_check import _filled_fan
        from bsm.locator import CENTER, FRAME_SIZE
        y, x = np.indices(FRAME_SIZE[::-1])
        dx, dy = x-CENTER[0], CENTER[1]-y
        angle = np.degrees(np.arctan2(dx, dy)) % 360
        gray = np.full(x.shape, 90, dtype=np.uint8)
        self.assertIsNone(_filled_fan(gray))
        gray[(np.hypot(dx, dy) < 60) & (abs(angle-270) < 40)] = 175
        self.assertAlmostEqual(_filled_fan(gray), 270, delta=4)

    def test_transfer_retries_once_then_resummons(self):
        task = Mock(config={"长按空格时长(秒)": 1.5})
        task._transfer_takeoff = True
        task._landed_check = task._landed_tries = 0
        task._holding = False
        task._mounted.return_value = True
        task._flight = FlightHeight()
        task._landed.side_effect = [True, True, True, False]
        sample = SimpleNamespace(mounted=True)
        for now in (10, 20):
            task._landed_check = 0
            KiboRouteTask._takeoff_if_landed(task, sample, now)
        self.assertEqual(task.send_key.call_count, 2)
        task._tap.assert_any_call("space", 1.5)
        task._align_mount_camera.assert_called_once()
        task._level_camera.assert_called_once()

    def test_notices_are_debounced_and_food_shortage_stops_run(self):
        task = Mock()
        task._switch_count = 0
        task._switch_refused = task._fed_notice = False
        for msg in ("当前无法切换角色", "当前无法切换角色", "吃掉了饼恢复了25点饱腹值", "饱腹值不足"):
            task._notice_due = 0
            task.ocr.return_value = [SimpleNamespace(name=msg)]
            if "不足" in msg:
                with self.assertRaises(LaunchPaused):
                    KiboRouteTask._route_notice(task)
            else:
                KiboRouteTask._route_notice(task)
        self.assertEqual(task._switch_count, 1)
        self.assertEqual(task.log_info.call_count, 2)
        task.info_set.assert_called_once()

    def notices(self, *lines):
        """这几句话依次弹出来（一句可能认成几块）。返回 (停没停, 说过的话)。"""
        task = Mock(_switch_refused=False, _fed_notice=False, _switch_count=0)
        stopped = False
        for line in lines:
            task._notice_due, task.ocr.return_value = 0, [SimpleNamespace(name=part) for part in line.split("|")]
            try:
                KiboRouteTask._route_notice(task)
            except LaunchPaused:
                stopped = True
        return stopped, [call.args[0] for call in task.log_info.call_args_list]

    def test_hungry_kibo_at_home_is_not_the_mount(self):
        """客户端原文：家园里派去干活的饿了，也写「饱腹值不足」，和坐骑没有关系。"""
        for line in ("奇波饱腹值不足，不能工作", "奇波的饱腹值不足，请先补充奇波餐桌", "奇波饱腹值不足，|不能工作", "饱腹值不足，不能工作"):
            self.assertEqual((False, []), self.notices(line), line)
        for line in ("饱腹值不足，无法冲刺", "饱腹值不足，无法释放技能", "奇波饱腹值不足，不能工作|饱腹值不足，无法冲刺", "饱腹值不足，无法冲刺|奇波饱腹值不足，不能工作"):
            self.assertTrue(self.notices(line)[0], line)

    def test_an_empty_snack_bag_is_told_once(self):
        stopped, said = self.notices("零食袋中的料理不足", "", "坐骑零食袋零食数量不足")
        self.assertFalse(stopped)
        self.assertEqual(["零食袋空了，坐骑会越飞越慢，请补料理"], said)

    def test_saved_segment_bends_without_losing_scan_stops(self):
        from src.kibo.no_go import Zone
        from src.kibo.route import Route, Waypoint, avoid_field_obstacles
        zone = Zone(dict(field_obstacle=True, margin_m=8,
                         polygon=[(-2,-2), (2,-2), (2,2), (-2,2)]), 1)
        route = Route("绕岩壁", "test", [Waypoint(-50, 0), Waypoint(50, 0)])
        allowed = lambda a, b: not zone.crosses(a, b)
        with patch("src.kibo.no_go.zones", return_value=[zone]), patch(
                "src.kibo.planner.flight_edge_check", return_value=allowed):
            avoid_field_obstacles(route, 1)
        self.assertEqual(sum(p.scan for p in route.waypoints), 2)
        self.assertGreater(len(route.waypoints), 2)
        for a, b in zip(route.waypoints, route.waypoints[1:]):
            self.assertTrue(allowed((a.x,a.y), (b.x,b.y)))

    def test_xysg_canopies(self):
        for xy in ((5326,4806), (6130,4512)):
            self.assertGreater(canopy_extra("xysg", *xy), 0)
