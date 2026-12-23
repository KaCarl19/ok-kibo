"""传送后飞回路线：按三维网格沿途最高地面决定先升多高（主人 2026-12-21：网格明明有山还往上撞）。"""
import unittest
from types import SimpleNamespace

from src.kibo import route as r
from src.tasks.KiboRouteTask import _rejoin_rise


class Mesh:
    """网格只有导航表面：陡坡处没有面，水面和地面可能叠在一起。"""

    def __init__(self, hill=None, hole=None, island=None):
        self.hill, self.hole, self.island = hill, hole, island

    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        if self.hole and self.hole[0] <= x <= self.hole[1]:
            return ()
        if self.hill and self.hill[0] <= x <= self.hill[1]:
            # 原来写成「水面上叠 190 米」；水面上方不足 60 米宽的高层现在按头顶的结构处理，山就写成山。
            return ((190., 0),)
        if self.island and self.island[0] <= x <= self.island[1]:
            return ((100., 0), (310., 0))
        return ((100., 0),)


def Ground(**kw):
    return SimpleNamespace(scale=1., mesh=Mesh(**kw))


class RejoinGoalTests(unittest.TestCase):
    def goal(self, rise):
        nav = SimpleNamespace(rejoin_rise=None if rise is ... else lambda region, a, b: rise)
        return r.Navigator._owner_rejoin_goal(nav, "xysg", (0., 0.), (500., 0.))

    def test_without_mesh_or_reading_keeps_the_old_height(self):
        for rise in (..., None, float("nan"), -5., 10.):
            self.assertEqual(self.goal(rise), r.OWNER_HIGH_M)

    def test_hill_on_the_way_raises_the_goal_with_margin(self):
        self.assertEqual(self.goal(90.), 90. + r.OWNER_REJOIN_CLEAR_M)

    def test_goal_is_capped(self):
        self.assertEqual(self.goal(900.), r.OWNER_REJOIN_MAX_M)

    def test_follow_mode_uses_its_own_clearance(self):
        # 实跑 2026-12-22：分块传送后沿直线飞回路线，越障按固定 30 米净空、至少 60 米，升到 105 米（主人「又飞的非常非常高」）。
        # 贴地档改用贴地离地高度
        nav = SimpleNamespace(rejoin_rise=lambda region, a, b: 75., floor_follow=True,
                              _owner_floor_clearance=lambda: 15.)
        self.assertEqual(r.Navigator._owner_rejoin_goal(nav, "xysg", (0., 0.), (500., 0.)), 90.)
        nav.rejoin_rise = lambda region, a, b: 0.
        self.assertEqual(r.Navigator._owner_rejoin_goal(nav, "xysg", (0., 0.), (500., 0.)), 15.)

    def test_follow_mode_without_mesh_keeps_the_old_height(self):
        nav = SimpleNamespace(rejoin_rise=lambda region, a, b: None, floor_follow=True,
                              _owner_floor_clearance=lambda: 15.)
        self.assertEqual(r.Navigator._owner_rejoin_goal(nav, "xysg", (0., 0.), (500., 0.)), r.OWNER_HIGH_M)

    def test_broken_callback_falls_back(self):
        nav = SimpleNamespace(rejoin_rise=lambda *a: 1 / 0)
        self.assertEqual(r.Navigator._owner_rejoin_goal(nav, "xysg", (0., 0.), (1., 0.)), r.OWNER_HIGH_M)


class RejoinRiseTests(unittest.TestCase):
    def test_peak_far_along_a_long_leg_is_found(self):
        self.assertEqual(_rejoin_rise(Ground(hill=(600., 640.)), (0., 0.), (900., 0.)), 90.)

    def test_flat_leg_has_no_rise(self):
        self.assertEqual(_rejoin_rise(Ground(), (0., 0.), (176., 0.)), 0.)

    def test_gaps_in_the_surface_are_skipped(self):
        self.assertEqual(_rejoin_rise(Ground(hill=(600., 640.), hole=(300., 420.)), (0., 0.), (900., 0.)), 90.)

    def test_floating_island_overhead_is_not_a_hill(self):
        # 审查 2026-12-21：取最高层时，航线从浮空岛下面过，越障高度直接顶到 160 米上限
        self.assertEqual(_rejoin_rise(Ground(island=(300., 500.)), (0., 0.), (900., 0.)), 0.)

    def test_island_over_the_start_does_not_hide_a_hill_ahead(self):
        rise = _rejoin_rise(Ground(island=(0., 40.), hill=(600., 640.)), (0., 0.), (900., 0.))
        self.assertEqual(rise, 90.)

    def test_tree_on_the_way_back_counts(self):
        # 审查 2026-12-22：贴地档飞回路线只按「沿途最高 + 15 米」升高，网格里没有树；改用游戏体素，树顶也算
        class Tree:
            scale = 1

            def at(self, x, y, z):
                return 0 if y < 100 or (400 <= x <= 420 and y < 130) else 1
        terrain = SimpleNamespace(scale=1., mesh=Mesh(), volumes=(Tree(),))
        self.assertEqual(_rejoin_rise(terrain, (0., 0.), (900., 0.)), 30.)
        self.assertEqual(_rejoin_rise(Ground(), (0., 0.), (900., 0.)), 0.)   # 没有体素照旧

    def test_pillar_standing_in_a_mesh_hole_counts(self):
        # 审查 2026-12-22：石柱、崖壁处导航网格是洞，原来只算有面的站，飞回路线不知道要越过它
        class Pillar:
            scale = 1

            def at(self, x, y, z):
                return 0 if y < 100 or (300 <= x <= 320 and y < 140) else 1
        terrain = SimpleNamespace(scale=1., mesh=Mesh(hole=(300., 320.)), volumes=(Pillar(),))
        self.assertEqual(_rejoin_rise(terrain, (0., 0.), (600., 0.)), 40.)

    def test_mostly_missing_surface_gives_no_answer(self):
        self.assertIsNone(_rejoin_rise(Ground(hole=(200., 900.)), (0., 0.), (900., 0.)))
        # 起点落在大片没有面的地方（2026-12-22 起脚下没有面会在 8 米内补找，起点放在洞中间）
        self.assertIsNone(_rejoin_rise(Ground(hole=(-50., 50.)), (0., 0.), (900., 0.)))
        self.assertIsNone(_rejoin_rise(None, (0., 0.), (900., 0.)))


if __name__ == "__main__":
    unittest.main()
