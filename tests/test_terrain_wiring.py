"""跑图任务把三维地形接到导航上的几处接线（审查 2026-12-21：这些接线原来没有一条测试）。"""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo import boss_territory
from src.kibo.terrain_floor import CLEARANCE_M
from src.tasks.KiboRouteTask import FOLLOW_SWITCH, FOLLOW_CLEARANCE, AVOID_HILLS, COLONY_REACH_M, KiboRouteTask


class Mesh:
    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        return ((100., 0),)


def task(**config):
    terrain = SimpleNamespace(mesh=Mesh(), scale=1.)
    t = SimpleNamespace(config=dict(config), _grid_context=lambda region: (terrain, ("v",)),
                        log_info=Mock())
    return t


class AttachTerrainTests(unittest.TestCase):
    def attach(self, t, smoke=False):
        nav = SimpleNamespace()
        KiboRouteTask._attach_terrain(t, nav, smoke)
        return nav

    def test_default_mode_keeps_the_30_m_clearance(self):
        # 审查 2026-12-21：贴地开关关着时，「贴地离地高度」也漏进了默认的提前爬升
        nav = self.attach(task(**{FOLLOW_SWITCH: False, FOLLOW_CLEARANCE: 15.}))
        self.assertFalse(nav.floor_follow)
        self.assertEqual(nav.floor_profile("xysg", [(0., 0.), (100., 0.)]).clearance, CLEARANCE_M)
        self.assertTrue(callable(nav.rejoin_rise))

    def test_follow_mode_uses_the_configured_clearance(self):
        nav = self.attach(task(**{FOLLOW_SWITCH: True, FOLLOW_CLEARANCE: 15.}))
        self.assertTrue(nav.floor_follow)
        self.assertEqual(nav.floor_profile("xysg", [(0., 0.), (100., 0.)]).clearance, 15.)

    def test_follow_mode_leaves_less_extra_on_steep_and_faceless_ground(self):
        from src.tasks.KiboRouteTask import FOLLOW_STEEP_EXTRA_M, FOLLOW_FILL_EXTRA_M
        from src.kibo.terrain_floor import FILL_EXTRA_M, STEEP_EXTRA_M

        class Hole(Mesh):
            def hits(self, x, z):
                return () if 40 <= x <= 60 else ((100., 0),)
        terrain = SimpleNamespace(mesh=Hole(), scale=1.)
        for follow, steep, fill in ((True, FOLLOW_STEEP_EXTRA_M, FOLLOW_FILL_EXTRA_M), (False, STEEP_EXTRA_M, FILL_EXTRA_M)):
            t = task(**{FOLLOW_SWITCH: follow, FOLLOW_CLEARANCE: 15.})
            t._grid_context = lambda region: (terrain, ("v",))
            prof = self.attach(t).floor_profile("xysg", [(0., 0.), (100., 0.)])
            self.assertEqual(prof.need(50., 50.), 100. + prof.clearance + steep + fill)

    def test_switching_modes_between_runs_does_not_reuse_the_old_clearance(self):
        t = task(**{FOLLOW_SWITCH: True, FOLLOW_CLEARANCE: 15.})
        self.attach(t)
        t.config[FOLLOW_SWITCH] = False
        nav = self.attach(t)
        self.assertEqual(nav.floor_profile("xysg", [(0., 0.), (100., 0.)]).clearance, CLEARANCE_M)

    def test_clearance_is_clamped(self):
        for value, expected in ((1., 5.), (500., 80.), ("坏值", CLEARANCE_M)):
            nav = self.attach(task(**{FOLLOW_SWITCH: True, FOLLOW_CLEARANCE: value}))
            self.assertEqual(nav.floor_profile("xysg", [(0., 0.), (100., 0.)]).clearance, expected)

    def test_nothing_is_attached_when_switched_off_or_in_entry_smoke(self):
        self.assertEqual(vars(self.attach(task(**{"地形提前爬升": False}))), {})
        self.assertEqual(vars(self.attach(task(), smoke=True)), {})


class AvoidHillsGateTests(unittest.TestCase):
    def test_only_replay_segments_in_follow_mode(self):
        on = {FOLLOW_SWITCH: True, AVOID_HILLS: True}
        self.assertTrue(KiboRouteTask._should_avoid_hills(task(**on), True))
        self.assertFalse(KiboRouteTask._should_avoid_hills(task(**on), False))
        self.assertFalse(KiboRouteTask._should_avoid_hills(task(**{FOLLOW_SWITCH: True, AVOID_HILLS: False}), True))
        self.assertFalse(KiboRouteTask._should_avoid_hills(task(**{AVOID_HILLS: True}), True))
        self.assertFalse(KiboRouteTask._should_avoid_hills(task(**dict(on, 地形提前爬升=False)), True))


class BackfillGateTests(unittest.TestCase):
    """主人 2026-12-10 要求回放不补飞；2026-12-22 改为贴地绕山时，扫不到的群落传送过去补。"""

    def test_replay_backfills_only_in_follow_mode(self):
        on = {FOLLOW_SWITCH: True, AVOID_HILLS: True, "跑完后补飞(分钟)": 15}
        self.assertEqual(KiboRouteTask._backfill_minutes(task(**on), True), 15)
        self.assertEqual(KiboRouteTask._backfill_minutes(task(**dict(on, **{FOLLOW_SWITCH: False})), True), 0)
        self.assertEqual(KiboRouteTask._backfill_minutes(task(**dict(on, **{AVOID_HILLS: False})), True), 0)

    def test_planned_routes_keep_their_setting(self):
        self.assertEqual(KiboRouteTask._backfill_minutes(task(**{"跑完后补飞(分钟)": 7}), False), 7)
        self.assertEqual(KiboRouteTask._backfill_minutes(task(), False), 20)


class LeaveReplayTests(unittest.TestCase):
    def test_backfill_flies_as_a_normal_run(self):
        # 审查 2026-12-22：补飞时回放专用的状态还在（召回奇波、低头视角、不走出城），先清掉；
        # 回放里延后记录的最后一次扫描要先记上
        service = Mock()
        t = SimpleNamespace(_owner_replay=True, _owner_region="xysg", _owner_horizon=.24,
                            _report_heights=[1.], _report_height=2., _pending_scan=(service, "位置"))
        KiboRouteTask._leave_replay_for_backfill(t)
        service.record_scan.assert_called_once_with("位置")
        self.assertEqual((t._owner_replay, t._owner_region, t._owner_horizon, t._pending_scan),
                         (False, None, None, None))
        self.assertEqual((t._report_heights, t._report_height), ([], None))


class RerouteLimitsTests(unittest.TestCase):
    def limits(self, t, nav=None, rows=(), bosses=((500., 500.),), territory=None):
        with patch("src.kibo.no_go.zones", return_value=[]), \
                patch("src.kibo.obstacles.regional", return_value=None), \
                patch("src.kibo.boundary.inside", return_value=True), \
                patch("src.tasks.KiboRouteTask.BUNDLED_OBSTACLES", list(rows)), \
                patch("src.tasks.KiboRouteTask.TERRITORY_FILE", territory or "不存在.json"):
            t._boss_points = lambda region: list(bosses)
            t._colony_points = lambda region: []
            return KiboRouteTask._reroute_limits(t, "xysg", 1., nav)

    def test_moved_points_stay_off_remembered_stuck_spots(self):
        # 审查 2026-12-21：原来只查地图图像里的建筑，内置和本机记下的卡住点都不在里面
        rows = [dict(region="xysg", x=100., y=0., reason="石拱")]
        nav = SimpleNamespace(local_obstacles=[dict(region="xysg", segment="s", x=300., y=0., count=2),
                                               dict(region="xysg", segment="s", x=700., y=0., count=1)])
        ok_point, ok_leg, _, _ = self.limits(task(), nav, rows)
        self.assertFalse(ok_point((110., 0.)))
        self.assertFalse(ok_point((310., 0.)))
        self.assertTrue(ok_point((710., 0.)))   # 只碰过一趟的不算
        self.assertTrue(ok_point((200., 0.)))
        self.assertFalse(ok_leg((50., -100.), (150., 100.)))
        self.assertTrue(ok_leg((50., 200.), (150., 200.)))

    def test_moved_legs_do_not_cut_through_map_buildings(self):
        # 审查 2026-12-22：只查了航点落在建筑里，没查航段穿过建筑
        wall = SimpleNamespace(contains=lambda p: False, crosses=lambda a, b: min(a[0], b[0]) < 100 < max(a[0], b[0]))
        t = task()
        t._colony_points = lambda region: []
        t._boss_points = lambda region: []
        with patch("src.kibo.no_go.zones", return_value=[]), \
                patch("src.kibo.obstacles.regional", return_value=wall), \
                patch("src.kibo.boundary.inside", return_value=True), \
                patch("src.tasks.KiboRouteTask.BUNDLED_OBSTACLES", []), \
                patch("src.tasks.KiboRouteTask.TERRITORY_FILE", "不存在.json"):
            limits = KiboRouteTask._reroute_limits(t, "xysg", 1., None)
        self.assertFalse(limits.ok_leg((50., 0.), (150., 0.)))
        self.assertTrue(limits.ok_leg((150., 0.), (250., 0.)))

    def test_colonies_are_kept_within_scan_reach(self):
        t = task()
        t._colony_points = lambda region: [(10., 20.), (30., 40.)]
        with patch("src.kibo.no_go.zones", return_value=[]), \
                patch("src.kibo.obstacles.regional", return_value=None), \
                patch("src.tasks.KiboRouteTask.BUNDLED_OBSTACLES", []), \
                patch("src.tasks.KiboRouteTask.TERRITORY_FILE", "不存在.json"):
            t._boss_points = lambda region: []
            limits = KiboRouteTask._reroute_limits(t, "xysg", 1., None)
        self.assertEqual(limits.keep_near, [(10., 20., COLONY_REACH_M), (30., 40., COLONY_REACH_M)])

    def test_bosses_become_keep_out_circles_with_learned_radius(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.json")
            boss_territory.record(path, "xysg", (500., 500.), 90.)
            _, _, keep, _ = self.limits(task(), bosses=[(500., 500.), (900., 100.)], territory=path)
        self.assertIn((500., 500., 90. + boss_territory.MARGIN_M), keep)
        self.assertIn((900., 100., boss_territory.DEFAULT_M), keep)


class TerritoryPromptTests(unittest.TestCase):
    def box(self, name, y):
        return SimpleNamespace(name=name, x=800, y=y, width=200, height=30)

    def scan(self, boxes, bar=False):
        t = SimpleNamespace(frame=SimpleNamespace(shape=(1080, 1920, 3)), ocr=Mock(return_value=boxes))
        t._boss_bar = lambda frame: bar
        return KiboRouteTask._combat_scan(t)

    def test_territory_prompt_is_read_without_counting_as_combat(self):
        self.assertEqual(self.scan([self.box("已进入菜鸡的领地", 135)]), (False, "菜鸡"))

    def test_only_the_boss_bar_counts_as_combat(self):
        self.assertEqual(self.scan([self.box("Lv.84 环影狼", 60)], bar=True), (True, None))
        self.assertEqual(self.scan([self.box("Lv.12 奇波", 60)]), (False, None))  # 画面里野生奇波的名牌

    def test_entering_a_territory_is_remembered_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.json")
            t = SimpleNamespace(log_info=Mock(), _nearest_boss=lambda region, x, y, scale: (72., (500., 500.)))
            sample = SimpleNamespace(located=True, region="xysg", x=1., y=2., m_per_px=.25)
            with patch("src.tasks.KiboRouteTask.TERRITORY_FILE", path):
                KiboRouteTask._note_territory(t, sample, "菜鸡")
                KiboRouteTask._note_territory(t, sample, "菜鸡")
            self.assertEqual(boss_territory.radius(boss_territory.load(path), "xysg", (500., 500.)),
                             72. + boss_territory.MARGIN_M)
            self.assertEqual(t.log_info.call_count, 1)
            self.assertIn("菜鸡", t.log_info.call_args.args[0])

    def test_unlocated_sample_records_nothing(self):
        t = SimpleNamespace(log_info=Mock(), _nearest_boss=Mock())
        KiboRouteTask._note_territory(t, SimpleNamespace(located=False, region=None), "菜鸡")
        t._nearest_boss.assert_not_called()


if __name__ == "__main__":
    unittest.main()
