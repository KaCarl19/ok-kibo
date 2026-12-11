import tempfile
import unittest
from pathlib import Path

from src.kibo.apmap_client import parse_state
from src.kibo.camera import turn_steps
from src.kibo.records import RecordBook
from src.kibo.route import Route, Waypoint, angle_diff, bearing, steer


class MountStateTest(unittest.TestCase):
    def test_optional_mount_state(self):
        from src.kibo.map_service import MapService
        service = MapService()
        self.assertIsNone(service.state().mounted)
        for mounted in (False, True):
            service._apply("mount_state", (0, mounted))
            self.assertIs(service.state().mounted, mounted)
            self.assertIs(parse_state({"mounted": mounted}).mounted, mounted)
        self.assertIsNone(parse_state({}).mounted)
        self.assertIsNone(parse_state({"mounted": "false"}).mounted)


class RouteMathTest(unittest.TestCase):
    def test_transfer_title_fullwidth_and_spacing(self):
        from src.kibo.teleport import normalized_title
        self.assertEqual(normalized_title("节点　Ａ · １"), "节点A·1")

    def test_bearing(self):
        self.assertAlmostEqual(bearing(0, 0, 0, -10), 0)  # 上
        self.assertAlmostEqual(bearing(0, 0, 10, 0), 90)  # 右
        self.assertAlmostEqual(bearing(0, 0, 0, 10), 180)
        self.assertAlmostEqual(bearing(0, 0, -10, 0), 270)

    def test_angle_diff(self):
        self.assertAlmostEqual(angle_diff(10, 350), 20)
        self.assertAlmostEqual(angle_diff(350, 10), -20)
        self.assertAlmostEqual(angle_diff(180, 0), 180)

    def test_steer(self):
        wp = Waypoint(100, 0)
        s = steer(0, 0, 0, wp, m_per_px=1, arrive_m=5)
        self.assertAlmostEqual(s.turn_deg, 90)
        self.assertFalse(s.forward)
        s = steer(0, 0, 85, wp, 1, 5)
        self.assertTrue(s.forward)
        self.assertTrue(steer(98, 0, 0, wp, 1, 5).arrived)

    def test_route_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            Route("测试", "region_a", [Waypoint(1, 2), Waypoint(3, 4, mount=True)]).save(path)
            route = Route.load(path)
            self.assertEqual(route.name, "测试")
            self.assertTrue(route.waypoints[1].mount)


class StateTest(unittest.TestCase):
    def test_parse(self):
        s = parse_state({"region": "r", "x": 1, "y": 2.5, "heading": 30, "fix": True,
                         "m_per_px": 0.5, "notice": "附近发现特殊奇波"})
        self.assertTrue(s.located)
        self.assertTrue(s.special_kibo)
        self.assertFalse(parse_state({"fix": False}).located)


class RecordTest(unittest.TestCase):
    def test_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            book = RecordBook(Path(d) / "k.jsonl")
            self.assertIsNotNone(book.add("r", 100, 100, "route", "test", now=1000))
            self.assertIsNone(book.add("r", 110, 105, "route", "test", now=1010))
            self.assertIsNotNone(book.add("r", 500, 500, "route", "test", now=1020))
            # 同一游戏日回到同一位置：同一只，不再新记
            self.assertIsNone(book.add("r", 100, 100, "route", "test", now=1100))
            self.assertEqual(len(book.all()), 2)

    def test_same_kibo_across_books_and_runs(self):
        # 大地图页和跑图任务各有一个 RecordBook；第二次跑图又经过同一只（xysg 实测相差约 15 米）
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "k.jsonl"
            day1 = 1765220000  # 北京时间 2025-12-09 02:53，加半小时仍是同一游戏日（04:00 刷新）
            self.assertIsNotNone(RecordBook(path).add("xysg", 3491, 5114, None, "map_minimap", now=day1))
            filled = RecordBook(path).add("xysg", 3491, 5114, "full-xysg-05", "apmap_notice",
                                          screenshot="kibo_a", now=day1 + 1)
            self.assertIsNotNone(filled)  # 首次补全路线
            self.assertEqual((filled.route, filled.screenshot), ("full-xysg-05", "kibo_a"))
            self.assertIsNone(RecordBook(path).add("xysg", 3436, 5094, "full-xysg-05", "apmap_notice",
                                                   screenshot="kibo_b", now=day1 + 1800))
            records = RecordBook(path).all()
            self.assertEqual(len(records), 1)
            self.assertEqual((records[0].x, records[0].screenshot), (3491, "kibo_a"))

    def test_new_game_day_is_new_record(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "k.jsonl"
            self.assertIsNotNone(RecordBook(path).add("xysg", 3491, 5114, None, "t", now=1765220000))
            self.assertIsNotNone(RecordBook(path).add("xysg", 3491, 5114, None, "t", now=1765220000 + 86400))
            self.assertIsNotNone(RecordBook(path).add("xysg", 3800, 5114, None, "t", now=1765220000 + 86400))
            self.assertEqual(len(RecordBook(path).all()), 3)

    def test_continuous_sighting_recorded_once(self):
        # 飞过同一只奇波：玩家位置一路前移、持续提示 → 只记一次
        with tempfile.TemporaryDirectory() as d:
            book = RecordBook(Path(d) / "k.jsonl")
            added = [book.add("r", 100 + 60 * i, 100, "route", "test", now=1000 + i) for i in range(8)]
            self.assertIsNotNone(added[0])
            self.assertTrue(all(a is None for a in added[1:]))
            self.assertEqual(len(book.all()), 1)


class CameraTest(unittest.TestCase):
    def test_turn_steps(self):
        self.assertEqual(sum(turn_steps(90, 8)), 720)
        self.assertTrue(all(abs(s) <= 120 for s in turn_steps(-90, 8)))
        self.assertEqual(turn_steps(0, 8), [])



class PresetTest(unittest.TestCase):
    def test_spacing_across_corner_and_endpoint(self):
        from tools.preset_to_route import resample
        points = resample([(0, 0), (3, 0), (3, 0), (3, 6)], 4)
        self.assertEqual([(p.x, p.y) for p in points], [(0, 0), (3, 0), (3, 1), (3, 5), (3, 6)])


if __name__ == "__main__":
    unittest.main()


class SuspectMarkTests(unittest.TestCase):
    def test_edge_only_marks_hidden_until_precise_hit(self):
        import tempfile
        from pathlib import Path
        from src.kibo.kibo_marks import KiboMarks
        with tempfile.TemporaryDirectory() as d:
            store = KiboMarks(Path(d) / "m.json", clock=lambda: 1796840000.0)
            store.observe("fls", 1000, 1000, True, source="小地图边缘方向", radius=40)
            self.assertEqual(store.marks(), [])
            self.assertEqual(store.suspect_count(), 1)
            self.assertEqual(len(store.marks(include_suspect=True)), 1)
            store.observe("fls", 1002, 1001, False)
            self.assertEqual(len(store.marks()), 1)
            self.assertEqual(store.suspect_count(), 0)


class MonthlyCardTests(unittest.TestCase):
    def test_only_dismisses_plain_monthly_card(self):
        from types import SimpleNamespace as B
        from src.kibo.game_launcher import decision
        box = lambda n: B(name=n, x=0, y=0, width=1, height=1)
        plain = [box("月卡"), box("今日奖励")]
        self.assertEqual(decision(plain, False)[0], "遇到氪金画面")
        action, target = decision(plain, False, close_monthly=True)
        self.assertEqual(action, "点击")
        self.assertEqual(target.name, "关闭月卡画面")
        for bad in ("续费", "前往购买", "30元", "¥30"):
            self.assertEqual(decision([box("月卡"), box(bad)], False, close_monthly=True)[0], "遇到氪金画面")


class DailyRewardTests(unittest.TestCase):
    def test_reward_screen_closed_only_when_enabled(self):
        from types import SimpleNamespace as B
        from src.kibo.game_launcher import decision
        box = lambda n: B(name=n, x=0, y=0, width=1, height=1)
        frame = [box("获得"), box("90"), box("1"), box("20"), box("点击下方空白处关闭")]
        self.assertNotEqual(decision(frame, False)[0], "点击")
        action, target = decision(frame, False, close_monthly=True)
        self.assertEqual((action, target.name, target.base), ("点击", "关闭获得奖励", (1920, 1080)))
        self.assertEqual(decision(frame + [box("前往购买")], False, close_monthly=True)[0], "遇到氪金画面")


class ClimbGainTests(unittest.TestCase):
    def test_gain_converges_and_clamps(self):
        from src.kibo.route import FlightHeight
        f = FlightHeight()
        for _ in range(12):  # 真实爬升是积分的 1.8 倍：估算随倍率变大
            f.learn_touchdown(90. / 1.8 * f.climb_gain, 90.)
        self.assertAlmostEqual(f.climb_gain, 1.8, delta=.15)
        f.learn_touchdown(5., 90.)  # 刚起飞的估算不学
        g = f.climb_gain
        f.height = 0.; f.integrate(1.)
        self.assertAlmostEqual(f.height, 8. * g)
        for _ in range(30):
            f.learn_touchdown(20., 200.)
        self.assertEqual(f.climb_gain, 3.)

class AutoRecordTests(unittest.TestCase):
    def test_eligible_marks_recorded_once_with_image(self):
        from unittest.mock import Mock, patch
        import cv2
        import numpy as np
        from src.kibo.apmap_client import MapState
        from src.tasks.KiboRouteTask import KiboRouteTask
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as folder:
            task = Mock(frame=np.zeros((16, 20, 3), dtype=np.uint8), config={})
            task.book.path = Path(folder) / "records.jsonl"
            state = MapState("fls", 0, 0, 0, 1, True, .5, None, 100)
            marks = [dict(id=i, x=x, y=0, last=last, precise_hits=hits)
                     for i, (x, last, hits) in enumerate([
                         (300, 90, 2), (10, 99, 2), (0, 100, 0), (0, 100, 1),
                         (0, 89, 2), (301, 100, 2)])]
            with patch("src.kibo.kibo_marks.KiboMarks.shared") as shared:
                shared.return_value.clock.return_value = 100
                shared.return_value.marks.return_value = marks
                for _ in range(2):
                    KiboRouteTask._check_kibo(task, state, SimpleNamespace(name="测试"))
            self.assertEqual(task._kibo_recorded, {0, 1})
            self.assertEqual(task.book.add.call_count, 2)
            for call in task.book.add.call_args_list:
                path = Path(call.kwargs["screenshot"])
                self.assertEqual(cv2.imdecode(np.fromfile(path, np.uint8), 1).shape, (16, 20, 3))

    def test_near_miss_logs_only_and_is_throttled(self):
        from unittest.mock import Mock, patch
        from types import SimpleNamespace
        from src.tasks.KiboRouteTask import KiboRouteTask

        sample = dict(hit=False, score=.39, age_ms=50)
        worker = SimpleNamespace(diagnostic_snapshot=(None, None, None, {
            "recognition": {"last_special_kibo_sample": sample}}))
        task = Mock(_recorder=Mock(), _route_locator=SimpleNamespace(worker=worker))
        state = SimpleNamespace(located=False)
        with patch("src.tasks.KiboRouteTask.time.monotonic", side_effect=[1, 2, 3, 12, 13]):
            for score, hit in [(.39, False), (.4, False), (.5, False), (.7, True), (.5, False)]:
                sample.update(score=score, hit=hit)
                KiboRouteTask._check_kibo(task, state, None)
        self.assertEqual(task._recorder.event.call_count, 2)
        task.book.add.assert_not_called()
