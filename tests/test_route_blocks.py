"""整图长路线按传送点切成区块（主人 2026-12-22：「一个路线太长会有很多不确定因素导致飞的特别高」）。
每块到路线最靠近传送点的地方停下，传送落地重新定高度再接着飞。"""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.route import BLOCK_MAX_M, BLOCK_MIN_M, Route, Waypoint, block_cuts, merge_cuts
from src.tasks import KiboRouteTask as task_module
from src.tasks.KiboRouteTask import BLOCK_SWITCH, KiboRouteTask

SCALE = 1.  # 测试里 1 像素 = 1 米


def station(x, y, sub="transfer", region="xysg"):
    return SimpleNamespace(x=float(x), y=float(y), region=region, category="transfer", sub=sub)


def line(length, step=50):
    return Route("长段", "xysg", [Waypoint(float(m), 0.) for m in range(0, length + 1, step)])


def blocks(route, cuts, begin=0):
    starts = [begin] + [b for _, b in cuts]
    ends = [a for a, _ in cuts] + [len(route.waypoints) - 1]
    return [route.waypoints[e].x - route.waypoints[s].x for s, e in zip(starts, ends)]


class BlockCutTest(unittest.TestCase):
    def cuts(self, route, stations, **options):
        options.setdefault("allowed", lambda a, b: True)
        return block_cuts(route, SimpleNamespace(points=list(stations)), SCALE, **options)

    def test_short_route_stays_one_block(self):
        self.assertEqual(self.cuts(line(700), [station(300, 20)]), [])

    def test_cut_where_the_route_passes_closest_to_a_station(self):
        # 2 公里直线，传送点在 700 米和 1400 米旁边：就在这两个航点前切开，进场只飞二三十米
        self.assertEqual(self.cuts(line(2000), [station(705, 20), station(1395, 30)]), [(13, 14), (27, 28)])

    def test_blocks_stay_under_the_limit_when_stations_allow(self):
        route = line(4000)
        cuts = self.cuts(route, [station(m, 40) for m in range(0, 4001, 250)])
        self.assertTrue(cuts)
        self.assertTrue(all(length <= BLOCK_MAX_M for length in blocks(route, cuts)))

    def test_no_tiny_blocks(self):
        # 起点和终点旁边也有传送点，但只飞几十米就传送不值得
        route = line(1600)
        cuts = self.cuts(route, [station(100, 10), station(800, 10), station(1550, 10)])
        self.assertEqual(cuts, [(15, 16)])
        self.assertTrue(all(length >= BLOCK_MIN_M for length in blocks(route, cuts)))

    def test_as_few_teleports_as_the_limit_needs(self):
        self.assertEqual(len(self.cuts(line(1500), [station(m, 20) for m in range(0, 1501, 100)])), 1)

    def test_resuming_mid_route_only_cuts_after_the_resume_point(self):
        cuts = self.cuts(line(2000), [station(705, 20), station(1395, 30)], begin=16)
        self.assertEqual(cuts, [(27, 28)])

    def test_far_stations_and_scene_border_nodes_are_not_used(self):
        stations = [station(1000, 900), station(1000, 10, sub="sceneBorderTransfer"), station(1000, 10, region="fls")]
        self.assertEqual(self.cuts(line(2000), stations), [])

    def test_station_more_than_150_m_away_is_not_used(self):
        # 实跑 2026-12-22：挪过的线离最近合法传送点 279 米，传送后飞回路线要越过山，升到 105 米
        self.assertEqual(self.cuts(line(2000), [station(1000, 200)]), [])

    def test_approach_over_a_hill_is_avoided(self):
        # 两处都能切：一处离传送点 30 米但飞回去要越过 80 米的坡，另一处 90 米但一路平地
        stations = [station(700, 30), station(1300, 90)]
        rise = lambda a, b: 80. if a == (700., 30.) else 0.
        self.assertEqual(self.cuts(line(2000), stations, rise=rise, max_m=1400.), [(25, 26)])
        self.assertEqual(self.cuts(line(2000), stations, max_m=1400.), [(13, 14)])

    def test_uses_the_same_station_choice_as_the_teleport(self):
        # 实跑 2026-12-22：挑切口时按「最近的合法传送点」，真正传送时还排除了穿禁区的连线，结果传到 279 米外、升到 90 米
        stations = [station(705, 20), station(1395, 30)]

        def chosen(w):
            if abs(w.x - 700) < 200:
                return None
            return min(stations, key=lambda s: math.hypot(s.x - w.x, s.y - w.y))
        cuts = self.cuts(line(2000), stations, station=chosen)
        self.assertEqual(len(cuts), 1)                       # 700 米旁的传送点不能用，只剩 1395 米那个
        self.assertLessEqual(abs(line(2000).waypoints[cuts[0][1]].x - 1395), 150)

    def test_station_with_a_blocked_approach_is_not_used(self):
        self.assertEqual(self.cuts(line(2000), [station(1000, 20)], allowed=lambda a, b: False), [])

    def test_without_a_station_near_enough_a_long_block_is_left_alone(self):
        # 只有一个传送点能用：切一刀总比不切好，但切口必须在它旁边
        self.assertEqual(self.cuts(line(2000), [station(1000, 20)]), [(19, 20)])


class MergeCutTest(unittest.TestCase):
    def test_block_cut_inside_a_shortcut_is_dropped(self):
        # 省时传送 (5, 20) 跳过 6–19；同一处的分块切口多余（省时传送本身也会落地重新定高度）
        self.assertEqual(merge_cuts([(5, 20)], [(9, 10), (30, 31)]), [(5, 20), (30, 31)])

    def test_block_cut_right_next_to_a_shortcut_is_dropped(self):
        self.assertEqual(merge_cuts([(5, 20)], [(20, 21), (3, 4)]), [(5, 20)])

    def test_without_shortcuts_all_block_cuts_stay_in_order(self):
        self.assertEqual(merge_cuts([], [(27, 28), (13, 14)]), [(13, 14), (27, 28)])


class TaskWiringTest(unittest.TestCase):
    def cut(self, keep_stops=True, blocks=True, allowed=lambda a, b: True, **config):
        fake = SimpleNamespace(points=[station(705, 20), station(1395, 30)])
        t = SimpleNamespace(config={BLOCK_SWITCH: True, "中途传送最少省时(秒)": 0, **config},
                            _travel_costs={}, log_info=Mock())
        self.picks, self.loads = [], 0

        def data(task, region, scale):
            self.loads += 1
            return fake, fake

        def ranked(task, points, region, w, scale, **kwargs):
            # 和真正传送同一个排序函数，只在过滤后的点里找 150 米内的
            self.picks.append(points)
            near = min(points.points, key=lambda s: math.hypot(s.x - w.x, s.y - w.y))
            return near if math.hypot(near.x - w.x, near.y - w.y) <= 150 else None
        with patch("src.kibo.susu.load", return_value=fake), \
                patch.object(task_module, "_transfer_data", data), \
                patch.object(task_module, "_ranked_transfer", ranked), \
                patch("src.kibo.planner.flight_edge_check", return_value=allowed), \
                patch.dict("src.kibo.teleport.METERS_PER_PIXEL", {"xysg": 1.}):
            return KiboRouteTask._transfer_cuts(t, line(2000), 0, keep_stops, blocks), t

    def logged(self, t):
        return " ".join(str(c.args[0]) for c in t.log_info.call_args_list)

    def test_full_map_segment_is_cut_into_blocks(self):
        cuts, t = self.cut()
        self.assertEqual(cuts, [(13, 14), (27, 28)])
        self.assertIn("分成 3 块", self.logged(t))
        # 审查 2026-12-22：原来每个航点都重读一次地图数据（每次约 54 毫秒，段首卡 3–7 秒），过滤空了还退回含受困点的全集
        self.assertEqual(self.loads, 1)
        self.assertTrue(self.picks and all(points is self.picks[0] for points in self.picks))

    def test_switch_off_keeps_the_segment_whole(self):
        self.assertEqual(self.cut(**{BLOCK_SWITCH: False})[0], [])

    def test_only_full_map_segments_are_cut(self):
        self.assertEqual(self.cut(keep_stops=False)[0], [])
        # 审查 2026-12-22：自动规划未扫奇波也传 keep_stops，不能因此分块
        self.assertEqual(self.cut(blocks=False)[0], [])

    def test_station_with_an_illegal_way_back_is_not_used(self):
        # 审查 2026-12-22：带录制动作的路线选站会退回「连线不合法也用最近的」，弗利斯第 2 段切到了禁区里的传送点
        cuts, t = self.cut(allowed=lambda a, b: a != (705., 20.))
        self.assertTrue(cuts)
        self.assertFalse(any(abs(line(2000).waypoints[d].x - 705) <= 150 for _, d in cuts))
        self.assertEqual(t._block_cut_set, set(cuts))

    def test_shortcut_settings_off_still_cut_blocks(self):
        # 「中途传送最少省时」「传送点距航点」是省时传送的设置，关掉它们不影响分块
        self.assertEqual(self.cut(**{"传送点距航点(米)": 0})[0], [(13, 14), (27, 28)])

    def test_switch_is_on_by_default(self):
        self.assertIs(KiboRouteTask(Mock(), Mock()).default_config[BLOCK_SWITCH], True)


class BlockTeleportFailureTest(unittest.TestCase):
    """审查 2026-12-22：分块传送默认开，落地认不出位置原来直接抛到段外，整段剩下的块全跳过。"""

    def run_walk(self, located, cuts=((2, 3),), block=True, retry_lands=False):
        from src.tasks.KiboRouteTask import LandingUnlocated
        task = Mock()
        task._transfer_cuts.return_value = list(cuts)
        task._block_cut_set = set(cuts) if block else set()
        # 实跑 2026-12-22：只等 5 秒定位就放弃，第 2 段后半段全跳过。先像段首一样换站（或原站）再传一次
        task._transfer.side_effect = [LandingUnlocated("落地认不出"),
                                      True if retry_lands else LandingUnlocated("又认不出")]
        task._transfer_failures = 1
        task._transfer_pending = True
        task._owner_replay = True
        # 审查 2026-12-22：重新定位要拿到同区的正式定位才算（_ensure_located 只看「有定位」，不看区域）
        task._wait_landing_fix.return_value = SimpleNamespace(located=True, region="xysg", x=0., y=0.) if located else None
        task._block_landing_retry = lambda sub, region, state: KiboRouteTask._block_landing_retry(task, sub, region, state)
        self.task = task
        seen = []

        def walk(nav, part, count, visit, progress, teleported, segment, start_index):
            for i in range(len(part.waypoints)):
                progress(0, start_index + i)
        task._walk.side_effect = walk
        with patch.object(task_module, "_alternate_station", lambda task, route, failed: None):
            KiboRouteTask._walk_with_transfers(task, Mock(), line(300), 1, Mock(), lambda lap, i: seen.append(i), False,
                                               lambda: SimpleNamespace(mounted=True), lambda: False, blocks=True)
        return task, seen

    def test_unlocated_landing_teleports_again(self):
        task, seen = self.run_walk(located=False, retry_lands=True)
        self.assertEqual(seen, list(range(len(line(300).waypoints))))
        self.assertEqual(task._transfer.call_count, 2)
        task._ensure_located.assert_not_called()

    def test_unlocated_landing_relocates_and_carries_on(self):
        task, seen = self.run_walk(located=True)
        self.assertEqual(seen, list(range(len(line(300).waypoints))))
        task._ensure_located.assert_called_once()
        self.assertEqual(task._transfer.call_count, 2)
        # 照常登记落地（审查 2026-12-22：原来跳过，传送一直挂着「未完成」）
        self.assertFalse(task._transfer_pending)
        self.assertEqual(task._transfer_failures, 0)
        task._mark_teleport_ground.assert_called_once()
        task._await_world_after_transfer.assert_called()
        task._owner_recall_kibo.assert_called_once()

    def test_unlocated_landing_that_cannot_relocate_still_stops(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        with self.assertRaises(LandingUnlocated):
            self.run_walk(located=False)

    def test_shortcut_teleport_failure_is_unchanged(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        with self.assertRaises(LandingUnlocated):
            self.run_walk(located=True, block=False)

    def approach(self, error, fix):
        task = Mock()
        task._transfer_cuts.return_value = [(2, 3)]
        task._block_cut_set = {(2, 3)}
        task._transfer.return_value = True
        task._transfer_failures = 0
        task._check_approach.side_effect = RuntimeError(error)
        seen = []

        def walk(nav, part, count, visit, progress, teleported, segment, start_index):
            for i in range(len(part.waypoints)):
                progress(0, start_index + i)
        task._walk.side_effect = walk
        KiboRouteTask._walk_with_transfers(task, Mock(), line(300), 1, Mock(), lambda lap, i: seen.append(i), False,
                                           lambda: fix, lambda: False, blocks=True)
        return seen

    def test_failed_approach_check_after_a_block_teleport_carries_on(self):
        lost = SimpleNamespace(mounted=True, located=False, region=None, m_per_px=None)
        self.assertEqual(self.approach("无法确认当前位置，停止飞往航点", lost), list(range(len(line(300).waypoints))))

    def test_obstacle_on_the_approach_still_stops(self):
        # 审查 2026-12-22：位置清楚时进场检查失败是真障碍（禁区、红线），不能吞掉
        known = SimpleNamespace(mounted=True, located=True, region="xysg", m_per_px=.25)
        with self.assertRaises(RuntimeError):
            self.approach("当前位置到第 4 个航点之间存在障碍，停止直飞", known)


if __name__ == "__main__":
    unittest.main()
