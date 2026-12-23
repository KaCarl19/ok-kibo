"""按三维地形保持离地净空（主人 2026-12-21：有碰撞网格的地方保持 30 米，提前按录制路线改动）。"""
import math
import types
import unittest

from src.kibo import terrain_floor as tf
from src.kibo.terrain_floor import AltitudeTrack, Sampler, build_profile, make_builder, pick


class Mesh:
    """x<400 平地 100 米；400–600 没有面（陡坡）；x>=600 高台 160 米，另有 101 米水面叠在下面。"""

    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        if 400 <= x < 600:
            return ()
        if x >= 600:
            return ((160., 0), (101., 1))
        return ((100., 0),)


class Island(Mesh):
    """平地 100 米；x 在 300–500 的头顶 310 米处有浮空岛（实跑 2026-12-21：把它当成山，原地白爬 24 秒）。"""

    def hits(self, x, z):
        return ((100., 0), (310., 0)) if 300 <= x <= 500 else ((100., 0),)


class SamplerTests(unittest.TestCase):
    def test_all_layers_come_back_sorted(self):
        self.assertEqual(Sampler(Mesh()).layers(700, 0), (101., 160.))
        self.assertEqual(Sampler(Mesh()).layers(100, 0), (100.,))

    def test_gaps_and_broken_mesh_read_as_nothing(self):
        class Bad(Mesh):
            def world(self, px, py):
                raise ValueError("超出底图")
        self.assertEqual(Sampler(Mesh()).layers(500, 0), ())
        self.assertEqual(Sampler(Bad()).layers(1, 1), ())


class PickTests(unittest.TestCase):
    def test_layer_far_overhead_is_not_the_ground(self):
        self.assertEqual(pick((100., 310.), 100.), 100.)

    def test_ledge_within_reach_is_the_ground_to_clear(self):
        self.assertEqual(pick((100., 150.), 100.), 150.)

    def test_nothing_within_reach_is_left_undecided(self):
        # 只看这一点分不出是悬崖还是头顶的岛，要看它沿路线延续多长
        self.assertIsNone(pick((220.,), 100.))
        self.assertIsNone(pick((200., 400.), 100.))

    def test_drop_below_is_always_within_reach(self):
        self.assertEqual(pick((100.,), 250.), 100.)

    def test_start_of_a_route_takes_the_lowest(self):
        self.assertEqual(pick((100., 310.), None), 100.)

    def test_no_layers(self):
        self.assertIsNone(pick((), 100.))


class ProfileTests(unittest.TestCase):
    def profile(self, mesh=None, **kw):
        kw.setdefault("steep_extra", 0.)  # 陡坡余量单独测
        return build_profile([(0., 0.), (1000., 0.)], Sampler(mesh or Mesh()), 1., **kw)

    def test_need_is_ground_plus_clearance(self):
        p = self.profile(clearance=30.)
        self.assertEqual(p.need(100., 100.), 130.)
        self.assertEqual(p.need(800., 800.), 190.)

    def test_gap_is_estimated_from_the_higher_side_with_extra_margin(self):
        p = self.profile(clearance=30., fill_extra=15.)
        self.assertEqual(p.need(500., 500.), 160. + 30. + 15.)
        self.assertEqual(p.ground(500.), (160., False))

    def test_looking_ahead_sees_the_plateau_before_reaching_it(self):
        p = self.profile()
        self.assertEqual(p.need(300., 350.), 130.)
        self.assertEqual(p.need(300., 620.), 205.)

    def test_ground_reports_whether_it_is_real(self):
        self.assertEqual(self.profile().ground(100.), (100., True))

    def test_floating_island_overhead_does_not_raise_the_requirement(self):
        p = self.profile(Island())
        self.assertEqual(p.need(0., 1000.), 130.)

    def test_island_over_a_hole_in_the_ground_is_still_overhead(self):
        # 实跑 2026-12-21：岛下面有一小段地面没有面，只剩 246 米那层，被当成悬崖又白爬了 24 秒
        class Hole(Mesh):
            def hits(self, x, z):
                if 400 <= x <= 430:
                    return ((246., 0),)
                return ((101., 0), (246., 0)) if 300 <= x <= 500 else ((101., 0),)
        p = self.profile(Hole(), clearance=30., fill_extra=15.)
        self.assertEqual(p.need(0., 1000.), 101. + 30. + 15.)
        self.assertEqual(p.ground(415.), (101., False))

    def test_cliff_that_stays_high_is_ground_to_clear(self):
        class Cliff(Mesh):
            def hits(self, x, z):
                return ((250., 0),) if x >= 500 else ((100., 0),)
        p = self.profile(Cliff())
        self.assertEqual(p.need(400., 520.), 280.)
        self.assertEqual(p.ground(700.), (250., True))

    def test_faceless_centre_does_not_lower_the_reference(self):
        # 审查 2026-12-21（真实网格 full-xysg-01 第 454 站）：中线没有面、只有一侧看到崖下 100 米，
        # 参照被拉低后，后面 175 米的山顶全被当成头顶的东西
        class Ledge(Mesh):
            def hits(self, x, z):
                if x < 100:
                    return ((150., 0),)
                if 100 <= x < 104:
                    return ((100., 0),) if z > 8 else ()
                if 104 <= x < 144:
                    return ((175., 0),)
                if 144 <= x < 160:
                    return ()
                return ((100., 0), (175., 0))  # 后面又是谷底，上方还有同高的一层，看起来像浮空岛
        p = build_profile([(0., 0.), (300., 0.)], Sampler(Ledge()), 1., clearance=15., fill_extra=15., steep_extra=0.)
        self.assertGreaterEqual(p.need(110., 140.), 175. + 15.)

    def test_narrow_hill_with_faceless_flanks_is_ground(self):
        # 审查 2026-12-21：山谷 100 米，两侧陡坡没有面，中间 40 米宽的山顶 175 米。没有浮空岛的迹象就算地面
        class Hill(Mesh):
            def hits(self, x, z):
                if 100 <= x < 120 or 160 <= x < 180:
                    return ()
                return ((175., 0),) if 120 <= x < 160 else ((100., 0),)
        p = build_profile([(0., 0.), (300., 0.)], Sampler(Hill()), 1., clearance=15., fill_extra=15., steep_extra=0.)
        self.assertGreaterEqual(p.need(120., 160.), 175. + 15.)
        self.assertEqual(p.ground(140.), (175., True))

    def test_plateau_far_above_water_counts_once_it_lasts(self):
        # 审查 2026-12-21：平地后面是水面 101 米、上面 162 米的台地，连续 400 米
        class Lake(Mesh):
            def hits(self, x, z):
                return ((101., 1), (162., 0)) if x >= 600 else ((100., 0),)
        p = build_profile([(0., 0.), (1000., 0.)], Sampler(Lake()), 1., clearance=30., steep_extra=0.)
        self.assertEqual(p.need(700., 900.), 192.)
        self.assertEqual(p.ground(800.), (162., True))

    def test_short_structure_over_water_stays_overhead(self):
        # 真实网格 xysg-02（2888, 6086）一带：水面 125.5 米，上方 262–288 米的结构只有约 54 米宽，
        # 主人录制时从下面贴水飞过（离地 20 米）
        class Bridge(Mesh):
            def hits(self, x, z):
                if 400 <= x < 454:
                    return () if 420 <= x < 428 else ((125.5, 1), (262. + (x - 400) / 2, 0))
                return ((125.5, 1),)
        p = build_profile([(0., 0.), (1000., 0.)], Sampler(Bridge()), 1., clearance=20., steep_extra=0.)
        self.assertLess(p.need(380., 480.), 200.)

    def test_route_without_any_face_gives_no_requirement(self):
        class Empty(Mesh):
            def hits(self, x, z):
                return ()
        p = self.profile(Empty())
        self.assertIsNone(p.need(0., 1000.))
        self.assertEqual(p.ground(500.), (None, False))

    def test_side_of_the_track_counts(self):
        class Ridge(Mesh):
            def hits(self, x, z):
                return ((150., 0),) if z > 8 else ((100., 0),)
        p = build_profile([(0., 0.), (200., 0.)], Sampler(Ridge()), 1., lateral_m=12.)
        self.assertEqual(p.need(50., 60.), 180.)

    def test_ground_under_the_actual_position_follows_the_same_layer(self):
        p = self.profile(Island())
        self.assertEqual(p.ground_at(400., 30., 400.), (100., True))

    def test_ground_under_a_position_without_faces_is_only_an_estimate(self):
        p = self.profile()
        self.assertEqual(p.ground_at(450., 30., 300.), (100., False))

    def test_steep_ground_gets_extra_clearance_and_flat_ground_does_not(self):
        # 主人 2026-12-21：蹭到山坡时游戏会把角色往上推，按键推算的高度就不准了。陡处不贴地，提前升够
        class Slope(Mesh):
            def hits(self, x, z):
                return ((100. + max(0., min(100., x - 300.)), 0),)  # 300–400 之间每米升 1 米
        p = build_profile([(0., 0.), (1000., 0.)], Sampler(Slope()), 1., clearance=15., steep_extra=20.)
        self.assertEqual(p.need(100., 100.), 115.)
        self.assertEqual(p.need(348., 348.), 148. + 15. + 20.)
        self.assertEqual(p.need(800., 800.), 215.)

    def test_faceless_slope_counts_as_steep(self):
        p = self.profile(clearance=15., fill_extra=15., steep_extra=20.)
        self.assertEqual(p.need(500., 500.), 160. + 15. + 15. + 20.)

    def test_ground_under_a_landing_spot(self):
        # 传送落地处：水面叠在台地下面取台地，头顶的浮空岛不算，没有面就不知道
        self.assertEqual(self.profile().ground_under(700., 0.), 160.)
        self.assertEqual(self.profile(Island()).ground_under(400., 0.), 100.)
        self.assertIsNone(self.profile().ground_under(500., 0.))

    def test_small_hole_in_the_mesh_takes_the_ground_right_next_to_it(self):
        # 实跑 2026-12-22：唤雷遗迹传送落点正好在网格上 2–3 米宽的小洞里，四周都是 103 米地面，原来就当成高度未知
        class Hole(Mesh):
            def hits(self, x, z):
                return () if abs(x - 10.) < 1.5 and abs(z) < 1.5 else ((103., 0),)
        self.assertEqual(self.profile(Hole()).ground_under(10., 0.), 103.)

    def test_hole_between_two_levels_takes_the_lower_one(self):
        class Edge(Mesh):
            def hits(self, x, z):
                if abs(x - 10.) < 1.5 and abs(z) < 1.5:
                    return ()
                return ((130., 0),) if x > 10. else ((103., 0),)
        self.assertEqual(self.profile(Edge()).ground_under(10., 0.), 103.)

    def test_hole_search_prefers_dry_ground_over_water(self):
        # 审查 2026-12-22：洞边一圈里有水面点也有地面点时取了水面
        class Shore(Mesh):
            def hits(self, x, z):
                if abs(x - 10.) < 1.5 and abs(z) < 1.5:
                    return ()
                return ((90., 1),) if x < 10. else ((103., 0),)
        self.assertEqual(self.profile(Shore()).ground_under(10., 0.), 103.)

    def test_landing_spot_takes_the_plateau_however_high_above_the_water(self):
        # 审查 2026-12-21：水面上 62 米的台地被当成「够不着」，落地高度取成了水面
        class High(Mesh):
            def hits(self, x, z):
                return ((101., 1), (180., 0))
        self.assertEqual(self.profile(High()).ground_under(10., 0.), 180.)

    def test_landing_spot_under_an_overhang_takes_the_lower_dry_layer(self):
        # 弗利斯「瀑布湖」节点：235 米地面上方 278 米有一条窄带。分不清站在哪层时取低的，宁可多爬
        class Overhang(Mesh):
            def hits(self, x, z):
                return ((278., 0), (235., 0))
        self.assertEqual(self.profile(Overhang()).ground_under(10., 0.), 235.)

    def test_profile_remembers_its_clearance(self):
        self.assertEqual(self.profile(clearance=15.).clearance, 15.)

    def test_degenerate_route_has_no_profile(self):
        self.assertIsNone(build_profile([(0., 0.)], Sampler(Mesh()), 1.))
        self.assertIsNone(build_profile([(0., 0.), (10., 0.)], Sampler(Mesh()), 0.))


class Flat(Mesh):
    def hits(self, x, z):
        return ((100., 0),)


class VoxelObstacleTests(unittest.TestCase):
    """游戏自带的 1 米飞行体素标了树、石柱、岩壁（导航网格里没有）。实跑 2026-12-22：唤雷遗迹北崖三趟顶住、一趟被困。"""

    def profile(self, solid, **kw):
        kw.setdefault("steep_extra", 0.)
        return build_profile([(0., 0.), (600., 0.)], Sampler(Flat(), solid=solid), 1., clearance=15., **kw)

    def test_tree_raises_the_needed_height_to_clear_it(self):
        tree = lambda x, y, ground: 125. if 300 <= x <= 320 else ground
        p = self.profile(tree)
        self.assertEqual(p.need(310., 310.), 125. + tf.OBSTACLE_MARGIN_M)
        self.assertEqual(p.need(100., 100.), 115.)          # 别处照旧离地 15 米
        self.assertEqual(p.ground(310.), (100., True))      # 地面不变：落地定高度、离地显示仍按地面

    def test_tree_beside_the_line_counts_too(self):
        beside = lambda x, y, ground: 125. if 300 <= x <= 320 and abs(y) > 5 else ground
        self.assertEqual(self.profile(beside).need(310., 310.), 125. + tf.OBSTACLE_MARGIN_M)

    def test_small_bumps_are_ignored(self):
        bump = lambda x, y, ground: ground + 2.
        self.assertEqual(self.profile(bump).need(310., 310.), 115.)

    def test_without_voxels_nothing_changes(self):
        self.assertEqual(self.profile(None).need(310., 310.), 115.)


class VoxelTopTests(unittest.TestCase):
    class Volume:
        def __init__(self, solid):
            self.solid = solid          # [(低, 高)] 实心的高度段

        def at(self, x, y, z):
            return tf.BLOCKED if any(lo <= y < hi for lo, hi in self.solid) else tf.OPEN

    def top(self, solid, ground=100.):
        return tf.voxel_top(self.Volume(solid), Flat())(10., 10., ground)

    def test_coarser_volume_saying_open_wins(self):
        # 审查 2026-12-22：弗利斯 1 米体素把大片能走的地方标成实心一直到顶，2 米体素在那里是空的
        fine, coarse = self.Volume([(0, 400)]), self.Volume([(0, 100)])
        self.assertEqual(tf.voxel_top((fine, coarse), Flat())(10., 10., 100.), 100.)

    def test_top_of_what_stands_on_the_ground(self):
        self.assertEqual(self.top([(0, 125)]), 125.)

    def test_floating_island_above_open_air_is_ignored(self):
        self.assertEqual(self.top([(0, 100), (200, 230)]), 100.)

    def test_canopy_over_a_short_trunk_gap_counts(self):
        self.assertEqual(self.top([(0, 100), (104, 130)]), 130.)

    def test_tall_wall_is_capped(self):
        # 审查 2026-12-22：曾改成「一直实心到上限算体素错误」，结果把顶在上限附近的真东西也丢了；
        # 弗利斯 1 米体素的坏列已由「有一种精度说空就算空」去掉，这里恢复封顶
        self.assertEqual(self.top([(0, 400)]), 100. + tf.VOXEL_REACH_M)

    def test_top_just_under_the_reach_with_air_above_is_found(self):
        self.assertEqual(self.top([(0, 175)]), 175.)

    def test_nothing_solid_returns_none(self):
        self.assertIsNone(self.top([]))

    def test_builder_uses_the_terrain_voxels(self):
        volume = self.Volume([(0, 125)])
        terrain = types.SimpleNamespace(mesh=Flat(), scale=1., volumes=(volume,))
        p = make_builder(lambda region: terrain, clearance=15., steep_extra=0.)("xysg", [(0., 0.), (100., 0.)])
        self.assertEqual(p.need(50., 50.), 125. + tf.OBSTACLE_MARGIN_M)


class AltitudeTrackTests(unittest.TestCase):
    def test_unknown_until_anchored(self):
        t = AltitudeTrack()
        t.climbed(3.)
        self.assertIsNone(t.value)

    def test_keys_move_the_estimate_on_the_low_side(self):
        t = AltitudeTrack(up=4., down=6.5)
        t.anchor(100.)
        t.climbed(5.)
        self.assertEqual(t.value, 120.)
        t.descended(2.)
        self.assertEqual(t.value, 107.)

    def test_visual_reading_replaces_the_estimate(self):
        t = AltitudeTrack()
        t.anchor(100.)
        t.climbed(10.)
        t.anchor(131.5)
        self.assertEqual(t.value, 131.5)

    def test_bad_numbers_are_ignored(self):
        t = AltitudeTrack()
        t.anchor(float("nan"))
        self.assertIsNone(t.value)
        t.anchor(100.)
        t.climbed(float("inf"))
        t.descended(-1.)
        self.assertEqual(t.value, 100.)


class BuilderTests(unittest.TestCase):
    """跑图任务注入给导航的入口：每张图只取一次网格，读不到就不给结论。"""

    def test_profile_for_a_region_with_mesh(self):
        calls = []
        terrain = types.SimpleNamespace(mesh=Mesh(), scale=1.)
        build = make_builder(lambda region: calls.append(region) or terrain)
        first = build("xysg", [(0., 0.), (100., 0.)])
        build("xysg", [(0., 0.), (0., 100.)])
        self.assertEqual(calls, ["xysg"])
        self.assertEqual(first.need(0., 10.), 130.)

    def test_clearance_can_be_set_lower_for_ground_hugging(self):
        # 主人 2026-12-21：「高度还是过高…贴地飞行也是可以的」
        terrain = types.SimpleNamespace(mesh=Mesh(), scale=1.)
        made = make_builder(lambda region: terrain, clearance=12.)("xysg", [(0., 0.), (100., 0.)])
        self.assertEqual(made.need(0., 10.), 112.)

    def test_no_mesh_gives_no_profile(self):
        for terrain in (None, types.SimpleNamespace(mesh=None, scale=1.),
                        types.SimpleNamespace(mesh=Mesh(), scale=0.)):
            self.assertIsNone(make_builder(lambda region: terrain)("xysg", [(0., 0.), (100., 0.)]))



class RerouteTests(unittest.TestCase):
    """主人 2026-12-21：「路线尽量绕开山体或者类似山体的三维地形网格」。航点个数不变，只往旁边挪。"""

    PATH = [(float(x), 0.) for x in range(0, 1001, 100)]

    class Hill(Mesh):
        """x 400–600、z > -10 的一块是山（陡坡，网格没有面），其余平地。"""

        def hits(self, x, z):
            return () if 400 <= x <= 600 and z > -10 else ((100., 0),)

    def test_flat_ground_leaves_the_route_alone(self):
        class Flat(Mesh):
            def hits(self, x, z):
                return ((100., 0),)
        from src.kibo.terrain_floor import reroute
        self.assertEqual(reroute(self.PATH, Sampler(Flat()), 1.), self.PATH)

    def test_route_moves_to_the_side_of_a_hill(self):
        from src.kibo.terrain_floor import reroute
        moved = reroute(self.PATH, Sampler(self.Hill()), 1.)
        self.assertEqual(len(moved), len(self.PATH))
        self.assertEqual((moved[0], moved[-1]), (self.PATH[0], self.PATH[-1]))
        for (x, y), (ox, _) in zip(moved, self.PATH):
            self.assertEqual(x, ox)  # 这条路线沿 x 走，只会横向挪
            if 400 <= ox <= 600:
                self.assertLess(y, -10.)

    def test_shift_is_bounded(self):
        from src.kibo.terrain_floor import reroute
        class Wide(Mesh):
            def hits(self, x, z):
                return () if 400 <= x <= 600 else ((100., 0),)  # 两边都绕不开
        moved = reroute(self.PATH, Sampler(Wide()), 1., max_shift_m=45.)
        self.assertTrue(all(abs(y) <= 45. for _, y in moved))
        self.assertEqual(moved, self.PATH)  # 绕不开就不白挪

    def test_rolling_ground_is_avoided_when_a_level_way_is_beside_it(self):
        from src.kibo.terrain_floor import reroute
        class Mound(Mesh):
            def hits(self, x, z):
                on = 400 <= x <= 600 and z > -10
                return ((100. + (60. if on and int(x // 20) % 2 else 0.), 0),)
        moved = reroute(self.PATH, Sampler(Mound()), 1.)
        self.assertTrue(all(y < -10. for (x, y) in moved if 400 <= x <= 600))

    def test_no_mesh_or_bad_input_leaves_the_route_alone(self):
        from src.kibo.terrain_floor import reroute
        class Empty(Mesh):
            def hits(self, x, z):
                return ()
        self.assertEqual(reroute(self.PATH, Sampler(Empty()), 1.), self.PATH)
        self.assertEqual(reroute(self.PATH[:2], Sampler(self.Hill()), 1.), self.PATH[:2])
        self.assertEqual(reroute(self.PATH, Sampler(self.Hill()), 0.), self.PATH)

    def test_spots_that_are_not_allowed_are_never_used(self):
        # 边界外、禁区、记过的障碍里不能放航点；原来的位置总是可以保留
        from src.kibo.terrain_floor import reroute
        moved = reroute(self.PATH, Sampler(self.Hill()), 1., ok_point=lambda p: p[1] >= -1.)
        self.assertEqual(moved, self.PATH)

    def test_legs_that_are_not_allowed_are_never_flown(self):
        from src.kibo.terrain_floor import reroute
        moved = reroute(self.PATH, Sampler(self.Hill()), 1.,
                        ok_leg=lambda a, b: not (min(a[1], b[1]) < -20.))
        self.assertTrue(all(y >= -20. for _, y in moved))
        self.assertTrue(all(y < -10. for x, y in moved if 400 <= x <= 600))


class KeepOutTests(unittest.TestCase):
    """主人 2026-12-21：「首领附近不用爬高了，直接贴地飞，绕开首领领地」。"""

    PATH = [(float(x), 0.) for x in range(0, 1001, 100)]

    class Flat(Mesh):
        def hits(self, x, z):
            return ((100., 0),)

    def test_route_moves_out_of_a_boss_territory(self):
        from src.kibo.terrain_floor import reroute
        boss = (500., 0., 60.)
        moved = reroute(self.PATH, Sampler(self.Flat()), 1., keep_out=[boss])
        self.assertEqual(len(moved), len(self.PATH))
        self.assertEqual((moved[0], moved[-1]), (self.PATH[0], self.PATH[-1]))
        self.assertGreater(min(math.dist(p, boss[:2]) for p in moved), 60.)

    def test_legs_do_not_cut_through_the_territory(self):
        from src.kibo.terrain_floor import reroute
        boss = (550., 0., 60.)  # 两个航点正中间
        moved = reroute(self.PATH, Sampler(self.Flat()), 1., keep_out=[boss])
        for a, b in zip(moved, moved[1:]):
            for k in range(21):
                p = (a[0] + (b[0] - a[0]) * k / 20, a[1] + (b[1] - a[1]) * k / 20)
                self.assertGreater(math.dist(p, boss[:2]), 55.)

    def test_segment_end_inside_a_territory_is_moved_out(self):
        # 真实路线 full-xysg-01 的最后一个点离首领只有 25 米；首尾原本固定不动
        from src.kibo.terrain_floor import reroute
        boss = (1000., 20., 60.)
        moved = reroute(self.PATH, Sampler(self.Flat()), 1., keep_out=[boss])
        self.assertGreater(math.dist(moved[-1], boss[:2]), 60.)
        self.assertEqual(moved[0], self.PATH[0])

    def test_far_territory_changes_nothing(self):
        from src.kibo.terrain_floor import reroute
        self.assertEqual(reroute(self.PATH, Sampler(self.Flat()), 1., keep_out=[(500., 400., 60.)]), self.PATH)

    def test_shift_near_a_boss_is_bounded(self):
        from src.kibo.terrain_floor import reroute
        moved = reroute(self.PATH, Sampler(self.Flat()), 1., keep_out=[(500., 0., 200.)], far_shift_m=90.)
        self.assertTrue(all(abs(y) <= 90. + 1e-6 for _, y in moved))


class KeepNearTests(unittest.TestCase):
    """主人 2026-12-22：「不能靠绕山覆盖到的群落就传送过去」——绕山不能把原来扫得到的群落甩掉。"""

    PATH = RerouteTests.PATH

    def test_route_still_moves_around_a_hill_without_colonies(self):
        from src.kibo.terrain_floor import reroute
        moved = reroute(self.PATH, Sampler(RerouteTests.Hill()), 1.)
        self.assertTrue(any(y < -10 for x, y in moved if 400 <= x <= 600))

    def test_colony_next_to_the_line_keeps_that_stretch_in_place(self):
        from src.kibo.terrain_floor import reroute
        colony = (500., 70., 80.)  # 原线 70 米外的群落；往 -y 绕开山会超过 80 米
        moved = reroute(self.PATH, Sampler(RerouteTests.Hill()), 1., keep_near=[colony])
        best = min(math.dist(colony[:2], (a[0] + (b[0] - a[0]) * k / 20, a[1] + (b[1] - a[1]) * k / 20))
                   for a, b in zip(moved, moved[1:]) for k in range(21))
        self.assertLessEqual(best, 80.)

    def test_colony_the_original_line_never_reached_changes_nothing(self):
        from src.kibo.terrain_floor import reroute
        far = (500., 400., 80.)
        self.assertEqual(reroute(self.PATH, Sampler(RerouteTests.Hill()), 1., keep_near=[far]),
                         reroute(self.PATH, Sampler(RerouteTests.Hill()), 1.))


class AvoidHillsTests(unittest.TestCase):
    """跑图任务用的入口：直接改航点坐标，个数和其它属性不变；出错就不动。"""

    def route(self):
        from src.kibo.route import Route, Waypoint
        return Route("t", "xysg", [Waypoint(x, 0., scan=(x != 500.)) for x, _ in RerouteTests.PATH])

    def test_waypoints_are_moved_in_place(self):
        from src.tasks.KiboRouteTask import _avoid_hills
        route = self.route()
        kept = list(route.waypoints)
        terrain = types.SimpleNamespace(mesh=RerouteTests.Hill(), scale=1.)
        moved, far = _avoid_hills(route, terrain)
        self.assertEqual([id(w) for w in route.waypoints], [id(w) for w in kept])
        self.assertGreaterEqual(moved, 3)
        self.assertLessEqual(far, 45.)
        self.assertLess(route.waypoints[5].y, -10.)
        self.assertFalse(route.waypoints[5].scan)

    def test_broken_terrain_leaves_the_route_alone(self):
        from src.tasks.KiboRouteTask import _avoid_hills
        route = self.route()
        self.assertEqual(_avoid_hills(route, None), (0, 0.))
        self.assertEqual(_avoid_hills(route, types.SimpleNamespace(mesh=RerouteTests.Hill(), scale=1.),
                                      ok_point=lambda p: 1 / 0), (0, 0.))
        self.assertTrue(all(w.y == 0. for w in route.waypoints))


if __name__ == "__main__":
    unittest.main()
