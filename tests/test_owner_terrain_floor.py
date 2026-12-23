"""回放时按三维地形保持离地高度（主人 2026-12-21：有碰撞网格的地方保持 30 米，提前按录制路线改动）。"""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.kibo import route as r
from src.kibo.route import Navigator, Route, Waypoint, owner_actions_for
from src.kibo.terrain_floor import AltitudeTrack


def profile(need, ground=(100., True), clearance=30.):
    """need: 里程 -> 所需高度（取区间内最大）；地面处处一样。"""
    return SimpleNamespace(
        clearance=clearance,
        need=lambda a, b: max((v for s, v in need.items() if a <= s <= b), default=None),
        ground=lambda s: ground,
        ground_at=lambda x, y, s: (ground[0] + 50., True) if abs(y) > 40 else ground,
        ground_under=lambda x, y: None if ground[0] is None else ground[0] + (50. if abs(y) > 40 else 0.))


class FloorTest(unittest.TestCase):
    def nav(self, actions=(), prof=None, altitude=None):
        route = Route("t", "xysg", [Waypoint(0, 0), Waypoint(600, 0)], actions=list(actions))
        n = Navigator.__new__(Navigator)
        n.owner_actions, n.owner_index = owner_actions_for(route), 0
        n.owner_route, n.owner_path, n.owner_cum, n.owner_progress = route, None, None, 0.
        n.remaining_index = 1
        n.forward, n.log = Mock(), Mock()
        n._climb, n._descend = Mock(return_value=True), Mock()
        n.clock = lambda: 50.
        if prof is not None:
            n.floor_profile = lambda region, path: prof
        if altitude is not None:
            n.owner_alt = AltitudeTrack()
            n.owner_alt.anchor(altitude)
        return n

    def logged(self, n):
        return " ".join(str(c.args[0]) for c in n.log.call_args_list)

    def test_climbs_in_place_before_a_hill_that_is_much_higher(self):
        n = self.nav(prof=profile({0: 110., 150: 160.}), altitude=130.)
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._climb.assert_called_once_with(7.5, hover=True)
        # 贴地档：停下原地爬升实测是设置速度的 1.5 倍（2026-12-22 两趟 278 个读数拟合），差 30 米按 30/(4×1.5) 秒
        n = self.nav(prof=profile({0: 110., 150: 160.}), altitude=130.)
        n.floor_follow = n.owner_replay = True
        self.assertTrue(n._owner_step(130, 0, 1.))   # 贴地档只往前看 30 米
        n._climb.assert_called_once_with(30. / (4. * r.OWNER_FLOOR_HOVER_GAIN), hover=True)
        n.forward.assert_any_call(False)
        self.assertIn("三维地形", self.logged(n))

    def test_small_shortfall_is_climbed_while_flying(self):
        # 边飞边爬按前进时的爬升倍率算秒数（实跑 2026-12-22 改）：差 10 米、原地 4 米/秒，前进时只按 10/(4×1.5) 秒
        n = self.nav(prof=profile({150: 140.}), altitude=130.)
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._climb.assert_called_once_with(2.5 / r.FORWARD_CLIMB_GAIN, hover=False)

    def test_one_climb_is_capped(self):
        n = self.nav(prof=profile({150: 400.}), altitude=130.)
        n._owner_step(100, 0, 1.)
        n._climb.assert_called_once_with(r.OWNER_FLOOR_LIFT_MAX_S, hover=True)

    def test_hill_beyond_the_look_ahead_waits(self):
        n = self.nav(prof=profile({100 + r.OWNER_FLOOR_AHEAD_M + 20: 400.}), altitude=130.)
        self.assertFalse(n._owner_step(100, 0, 1.))
        n._climb.assert_not_called()

    def test_high_enough_does_nothing(self):
        n = self.nav(prof=profile({150: 131.}), altitude=130.)
        self.assertFalse(n._owner_step(100, 0, 1.))
        n._climb.assert_not_called()

    def test_unknown_altitude_keeps_the_recording(self):
        acts = [{"x": 100, "y": 0, "key": "down", "dur": 2.}]
        n = self.nav(acts, prof=profile({150: 400.}))
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._climb.assert_not_called()
        n._descend.assert_called_once_with(2., cruise=True)

    def test_no_terrain_data_keeps_the_recording(self):
        acts = [{"x": 100, "y": 0, "key": "down", "dur": 2.}]
        for prof in (None, profile({})):
            n = self.nav(acts, altitude=130.)
            n.floor_profile = lambda region, path: prof
            self.assertTrue(n._owner_step(100, 0, 1.))
            n._descend.assert_called_once_with(2., cruise=True)

    def test_broken_terrain_lookup_keeps_the_recording(self):
        n = self.nav([{"x": 100, "y": 0, "key": "down", "dur": 2.}], altitude=130.)
        n.floor_profile = lambda region, path: 1 / 0
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._descend.assert_called_once_with(2., cruise=True)

    def test_recorded_descent_into_the_clearance_is_skipped(self):
        n = self.nav([{"x": 100, "y": 0, "key": "down", "dur": 2.}], prof=profile({150: 129.}), altitude=130.)
        self.assertFalse(n._owner_step(100, 0, 1.))
        n._descend.assert_not_called()
        self.assertEqual(n.owner_index, 1)
        self.assertIn("三维地形", self.logged(n))

    def test_recorded_descent_is_shortened_to_what_fits(self):
        n = self.nav([{"x": 100, "y": 0, "key": "down", "dur": 4.}], prof=profile({150: 117.}), altitude=130.)
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._descend.assert_called_once_with(2., cruise=True)  # 13 米余量 ÷ 6.5 米/秒

    def test_recorded_descent_with_room_is_untouched(self):
        n = self.nav([{"x": 100, "y": 0, "key": "down", "dur": 2.}], prof=profile({150: 100.}), altitude=130.)
        self.assertTrue(n._owner_step(100, 0, 1.))
        n._descend.assert_called_once_with(2., cruise=True)

    def test_fresh_height_reading_over_real_ground_sets_the_altitude(self):
        n = self.nav(prof=profile({}, ground=(100., True)))
        n.flight = SimpleNamespace(replay_samples=((46., 40.), (49., 44.)))
        self.assertEqual(n._owner_floor_room(0., 1.), None)  # 前方没有数据
        self.assertEqual(n.owner_alt.value, 142.)

    def test_ground_is_taken_under_the_actual_position_not_the_route_line(self):
        # 航线化简后角色常偏离几十米，画面测的是脚下的离地高度
        n = self.nav(prof=profile({}))
        n.flight = SimpleNamespace(replay_samples=((46., 40.), (49., 44.)))
        self.assertFalse(n._owner_step(100, 60, 1.))
        self.assertEqual(n.owner_alt.value, 192.)

    def test_one_reading_alone_is_not_trusted(self):
        # 实跑 2026-12-21：相邻两次读数相差中位 12 米、一成超过 53 米；单个读数 18 米后紧跟 197 米，
        # 照单个读数升降，高度忽上忽下
        n = self.nav(prof=profile({}))
        n.flight = SimpleNamespace(replay_samples=((49., 42.),))
        n._owner_floor_room(0., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_readings_that_disagree_are_not_trusted(self):
        n = self.nav(prof=profile({}))
        n.flight = SimpleNamespace(replay_samples=((46., 40.), (49., 44. + r.OWNER_FLOOR_AGREE_M)))
        n._owner_floor_room(0., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_readings_far_apart_in_time_are_not_trusted(self):
        n = self.nav(prof=profile({}))
        n.flight = SimpleNamespace(replay_samples=((30., 40.), (49., 44.)))
        n._owner_floor_room(0., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_stale_height_reading_is_ignored(self):
        n = self.nav(prof=profile({}))
        n.flight = SimpleNamespace(replay_samples=((38., 40.), (40., 44.)))
        n._owner_floor_room(0., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_reading_over_filled_ground_may_only_lower_the_estimate(self):
        n = self.nav(prof=profile({}, ground=(100., False)), altitude=120.)
        n.flight = SimpleNamespace(replay_samples=((46., 40.), (49., 44.)))
        n._owner_floor_room(0., 1.)
        self.assertEqual(n.owner_alt.value, 120.)
        n.flight.replay_samples = ((49., 8.), (49.5, 12.))
        n._owner_floor_room(0., 1.)
        self.assertEqual(n.owner_alt.value, 110.)

    def test_lifts_stop_after_the_budget_so_it_cannot_hover_forever(self):
        n = self.nav(prof=profile({150: 400.}), altitude=130.)
        lifts = sum(bool(n._owner_step(100, 0, 1.)) for _ in range(10))
        self.assertEqual(lifts * r.OWNER_FLOOR_LIFT_MAX_S, r.OWNER_FLOOR_BUDGET_S)
        self.assertIn("不再", self.logged(n))

    def test_budget_returns_after_flying_on(self):
        n = self.nav(prof=profile({150: 400., 230: 400.}), altitude=130.)
        for _ in range(10):
            n._owner_step(100, 0, 1.)
        self.assertTrue(n._owner_step(100 + r.OWNER_FLOOR_BUDGET_SPAN_M + 5, 0, 1.))

    def high(self, actions=(), altitude=170., need=130.):
        """画面刚在真实地面上测到高度，前方 70 米内所需高度是 need。"""
        n = self.nav(actions, prof=profile({350: need}), altitude=altitude)
        n.owner_alt.fresh = True
        n.floor_follow = True  # 「贴地 30 米（试验）」打开
        return n

    def test_follow_mode_looks_only_a_short_way_ahead(self):
        # 主人 2026-12-22：「还是过高」。往前看 70 米取最高点，目标离地中位就有 40 米；贴地时只看 30 米
        far = r.OWNER_FLOOR_FOLLOW_AHEAD_M + 20
        n = self.nav(prof=profile({100 + far: 400.}), altitude=130.)
        n.floor_follow = True
        self.assertFalse(n._owner_step(100, 0, 1.))
        n._climb.assert_not_called()
        n = self.nav(prof=profile({100 + far: 400.}), altitude=130.)
        self.assertTrue(n._owner_step(100, 0, 1.))  # 只升不降档仍看 70 米

    def test_without_the_trial_switch_it_only_climbs(self):
        # 实跑 2026-12-21：贴地版降得过头，被地形困住一次；只升不降的版本整图无脱困。默认只升
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 2.}])
        n.floor_follow = False
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(2., hover=False)
        n.owner_alt.fresh = True
        self.assertFalse(n._owner_step(340, 0, 1.))
        n._descend.assert_not_called()

    def test_too_high_comes_down_towards_thirty_metres(self):
        # 主人 2026-12-21 看实跑：「飞的好高啊」「一直贴着地形 30 米」，不管录制时飞多高
        n = self.high(altitude=150.)
        self.assertTrue(n._owner_step(330, 0, 1.))
        # 按着前进时按下降几乎不掉高度（实跑：降 2 秒只掉 1 米），要停下来垂直降
        n._descend.assert_called_once_with((20. - r.OWNER_FLOOR_KEEP_M) / 6.5)
        n.forward.assert_any_call(False)
        self.assertEqual(n.forward.call_args.args, (True,))
        self.assertIn("三维地形", self.logged(n))

    def test_one_descent_is_capped(self):
        n = self.high(altitude=400.)
        n._owner_step(330, 0, 1.)
        n._descend.assert_called_once_with(r.OWNER_FLOOR_DOWN_MAX_S)

    def test_descent_stops_short_of_the_clearance(self):
        n = self.high(altitude=130. + r.OWNER_FLOOR_KEEP_M + 6.5)
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._descend.assert_called_once_with(1.)

    def test_slightly_high_is_left_alone(self):
        n = self.high(altitude=130. + r.OWNER_FLOOR_KEEP_M + r.OWNER_FLOOR_BACK_MIN_M - 1)
        self.assertFalse(n._owner_step(330, 0, 1.))
        n._descend.assert_not_called()

    def test_height_is_set_from_the_ground_under_the_landing_spot(self):
        # 主人 2026-12-21：「结合apc的高度逻辑试试」。落地处用网格定准高度，之后只按升降键时长推算
        n = self.nav(prof=profile({}, ground=(100., True)))
        n.floor_follow = True
        n._owner_ground_anchor(10., 0.)
        self.assertEqual(n.owner_alt.value, 100.)
        n._owner_ground_anchor(10., 60.)  # 落在旁边 150 米的高处
        self.assertEqual(n.owner_alt.value, 150.)

    def test_climb_and_descent_speeds_come_from_this_mount_settings(self):
        # 实跑 2026-12-21：原来写的 4 米/秒，这只坐骑实际约 8–10 米/秒，每次都多爬一倍，飞得过高
        n = self.nav(prof=profile({}, ground=(100., True)))
        n.floor_follow = True
        n.flight = SimpleNamespace(up=8., down=20.)
        n._owner_ground_anchor(10., 0.)
        self.assertEqual((n.owner_alt.up, n.owner_alt.down), (8., 20.))

    def test_descent_is_never_assumed_slower_than_one_and_a_half_times_the_climb(self):
        # 设置里下降默认也写 8，但原地实测（升 6.1 秒 = 降 4.0 秒）和参考项目（6.5 / 4.45）都是约 1.5 倍。
        # 实跑按 8 算，每次降 4 秒实际多掉十几米，越降越低，在遗迹处顶住
        n = self.nav(prof=profile({}, ground=(100., True)))
        n.floor_follow = True
        n.flight = SimpleNamespace(up=8., down=8.)
        n._owner_ground_anchor(10., 0.)
        # 审查 2026-12-22：曾改成 1.25 倍，这条测试照样通过；写死数值，改倍数必须改这里
        self.assertEqual(n.owner_alt.down, 12.)

    def test_touching_the_ground_resets_the_height_to_the_ground_there(self):
        # 主人 2026-12-21：顶着山飞，游戏会把高度硬往上推，不能再只按空格和 Ctrl 推算。蹭到的那一刻就贴着地面
        n = self.high(altitude=300.)
        n._owner_contact(xy=(330., 0.))
        self.assertEqual(n.owner_alt.value, 100.)
        self.assertIn("重新定准", self.logged(n))

    def test_touching_something_where_the_mesh_has_no_face_drops_the_estimate(self):
        n = self.nav(prof=profile({400: 130.}, ground=(None, False)), altitude=300.)
        n.floor_follow = True
        n._owner_contact(xy=(330., 0.))
        self.assertIsNone(n.owner_alt)
        acts_nav = self.nav([{"x": 330, "y": 0, "key": "down", "dur": 2.}], prof=profile({400: 130.}))
        acts_nav.floor_follow = True
        self.assertTrue(acts_nav._owner_step(330, 0, 1.))  # 高度未知：升降照录制
        acts_nav._descend.assert_called_once_with(2., cruise=True)

    def test_losing_the_position_drops_the_estimate(self):
        n = self.high(altitude=300.)
        n._owner_contact(xy=None)
        self.assertIsNone(n.owner_alt)

    def test_contact_changes_nothing_outside_follow_mode(self):
        n = self.high(altitude=300.)
        n.floor_follow = False
        n._owner_contact(xy=(330., 0.))
        self.assertEqual(n.owner_alt.value, 300.)

    def test_recorded_climb_is_kept_near_a_remembered_obstacle(self):
        # 个别反复出事的点（曾卡住的树、遗迹）：那里照主人的爬升，不因为「网格上够高」就跳过
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 2.}], altitude=200.)
        n._owner_obstacle_pass = lambda scale: (10., (330., 0.))
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(2., hover=False)

    def test_landing_spot_without_a_face_leaves_the_height_unknown(self):
        n = self.nav(prof=profile({}, ground=(None, False)))
        n.floor_follow = True
        n.owner_alt = None
        n._owner_ground_anchor(10., 0.)
        self.assertIsNone(getattr(n.owner_alt, "value", None))

    def test_one_screen_reading_does_not_move_the_height_in_follow_mode(self):
        # 画面测高单次能差上百米：贴地模式下不拿单个读数重定高度
        n = self.high(altitude=140.)
        n.flight = SimpleNamespace(replay_samples=((46., 90.), (49., 94.)), visual_recent=None)
        n._owner_floor_room(330., 1.)
        self.assertEqual(n.owner_alt.value, 140.)

    def feed(self, n, readings, start=50.):
        """一个读数一拍：地面 100 米处画面测到的离地高度。"""
        for k, v in enumerate(readings):
            n.clock = lambda t=start + k: t
            n.flight = SimpleNamespace(replay_samples=((start + k - .5, v), (start + k, v)), visual_recent=None)
            n._owner_floor_room(330., 1.)

    def test_screen_readings_that_keep_disagreeing_pull_the_estimate(self):
        # 实跑 2026-12-22：只靠按键推算，一段下来实际比推算平均高 29 米，越飞越高。
        # 连着几次画面测高都比推算高，就把推算往上拉一半
        n = self.high(altitude=120.)
        self.feed(n, [40., 42., 38., 41.])
        self.assertAlmostEqual(n.owner_alt.value, 120. + 20. * r.OWNER_FLOOR_PULL, delta=1.)
        self.assertIn("画面测高", self.logged(n))

    def test_small_or_mixed_differences_leave_the_estimate_alone(self):
        n = self.high(altitude=120.)
        self.feed(n, [25., 22., 18., 24.])          # 只差几米
        self.assertEqual(n.owner_alt.value, 120.)
        n = self.high(altitude=120.)
        self.feed(n, [60., -10., 70., 0.])          # 忽高忽低，中位不明显
        self.assertEqual(n.owner_alt.value, 120.)

    def test_too_few_readings_do_not_pull(self):
        n = self.high(altitude=120.)
        self.feed(n, [40., 42., 38.])
        self.assertEqual(n.owner_alt.value, 120.)

    def test_readings_from_a_replaced_estimate_are_not_mixed_in(self):
        # 审查 2026-12-22：新建的推算从 moves=1 重新数，旧推算留下的 3 个差值会和新推算的 1 个读数凑成 4 个
        n = self.high(altitude=120.)
        n.owner_alt.climbed(1.)
        self.feed(n, [40., 42., 38.])            # 旧推算：比读数低 20 米左右，还差一个才校正
        n._owner_contact(xy=(330., 0.))          # 蹭地重新定准：新推算 100 米
        n.owner_alt.climbed(1.)
        before = n.owner_alt.value
        self.feed(n, [before - 100. + 12.], start=70.)
        self.assertEqual(n.owner_alt.value, before)

    def test_readings_taken_before_a_key_press_are_skipped(self):
        # 读数是按键之前测的，拿去和按键之后的推算比，差值会差一整次升降
        n = self.high(altitude=120.)
        n._owner_moved_t = 52.
        self.feed(n, [40., 42., 38., 41.])  # 前三对读数早于按键，只算最后一对
        self.assertEqual(n.owner_alt.value, 120.)
        self.feed(n, [40., 42., 38.], start=60.)
        self.assertNotEqual(n.owner_alt.value, 120.)

    def test_readings_across_key_presses_still_add_up(self):
        # 实跑 2026-12-22：贴地时每隔几秒就按一次升降键，原来要求四次读数之间不按键，校正一整段只触发了一次。
        # 按键记账准的话，按键前后「读数 - 推算」不变；差值漂移的正是记账误差，所以跨按键的差值照样累计
        n = self.high(altitude=120.)
        self.feed(n, [40., 42.])
        n.owner_alt.climbed(1.)
        n._owner_moved_t = 55.
        self.feed(n, [40., 42.], start=60.)
        self.assertGreater(n.owner_alt.value, 120. + n.owner_alt.up)
        self.assertIn("推算高度校正", self.logged(n))

    def test_follow_mode_recovers_the_height_from_agreeing_readings(self):
        # 实跑 2026-12-22：蹭到没有面的陡坡后推算作废，原来要等下次落地，剩下整段照录制爬升、越飞越高
        n = self.high(altitude=140.)
        n.owner_alt = None
        n.flight = SimpleNamespace(replay_samples=((49.5, 40.), (50., 42.)), visual_recent=None)
        n._owner_floor_room(330., 1.)
        self.assertEqual(n.owner_alt.value, 141.)

    def test_follow_mode_does_not_recover_from_readings_before_a_key_press(self):
        n = self.high(altitude=140.)
        n.owner_alt = None
        n._owner_moved_t = 49.8
        n.flight = SimpleNamespace(replay_samples=((49.5, 40.), (50., 42.)), visual_recent=None)
        n._owner_floor_room(330., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_follow_mode_does_not_recover_over_filled_ground(self):
        n = self.nav(prof=profile({350: 130.}, ground=(100., False)))
        n.floor_follow = True
        n.flight = SimpleNamespace(replay_samples=((49.5, 40.), (50., 42.)), visual_recent=None)
        n._owner_floor_room(330., 1.)
        self.assertIsNone(n.owner_alt.value)

    def test_no_terrain_descent_right_after_brushing_something(self):
        # 实跑 2026-12-22 唤雷遗迹：蹭到网格里没有的东西 → 抬升 → 按地形马上又降回去 → 又蹭到，两分钟四次
        n = self.nav(prof=profile({350: 130., 450: 130.}), altitude=170.)
        n.floor_follow = True
        n.owner_progress = 300.
        n._owner_contact(xy=(330., 0.))
        self.assertEqual(n._owner_contact_s, 300.)
        n.owner_alt.anchor(170.)
        self.assertFalse(n._owner_floor_settle(330., 1.))   # 蹭到后 30 米：不降
        self.assertTrue(n._owner_floor_settle(420., 1.))    # 120 米后：照常降

    def test_contact_hold_is_cleared_for_a_new_walk(self):
        n = self.high(altitude=140.)
        n._owner_contact_s = 10.
        n._owner_floor_reset()
        self.assertIsNone(n._owner_contact_s)

    def test_contact_on_real_ground_sets_an_unknown_height(self):
        n = self.high(altitude=140.)
        n.owner_alt = None
        n._owner_contact(xy=(330., 0.))
        self.assertEqual(n.owner_alt.value, 100.)

    def test_recorded_descents_are_left_out_in_follow_mode(self):
        # 录制的下降是按着前进降的，实际掉多少说不准，会把推算的高度带偏；下降统一由地形决定
        n = self.high([{"x": 330, "y": 0, "key": "down", "dur": 2.}], altitude=136.)
        self.assertFalse(n._owner_step(330, 0, 1.))
        n._descend.assert_not_called()
        self.assertEqual(n.owner_index, 1)

    def test_recorded_climb_is_skipped_when_already_high_enough(self):
        # 实跑：一段里照按了 28 次录制爬升，高度越垫越高。高度由地形决定，够高就不再照按
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 2.}], altitude=130. + r.OWNER_FLOOR_SKIP_UP_M)
        self.assertFalse(n._owner_step(330, 0, 1.))
        n._climb.assert_not_called()
        self.assertEqual(n.owner_index, 1)
        self.assertIn("跳过录制爬升", self.logged(n))

    def test_recorded_climb_is_kept_on_a_thin_margin(self):
        # 实跑：凭 2 米余量连跳三次录制爬升，随后飞进障碍丢了定位。主人按爬升多半在躲网格里没有的东西
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 2.}], altitude=130. + r.OWNER_FLOOR_SKIP_UP_M - 1)
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(2., hover=False)

    def test_recorded_climb_is_kept_when_height_is_unknown(self):
        n = self.nav([{"x": 330, "y": 0, "key": "up", "dur": 2.}], prof=profile({400: 130.}))
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(2., hover=False)

    def test_region_boss_no_longer_keeps_the_mount_high_in_follow_mode(self):
        # 主人 2026-12-21：「首领附近不用爬高了，直接贴地飞，绕开首领领地」（原来首领 120 米内不下降）
        n = self.high()
        n._owner_boss = lambda x, y, scale: (r.OWNER_BOSS_KEEP_M - 1, "首领")
        n._boss_lifted = {"首领"}
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._descend.assert_called_once()

    def test_no_boss_lift_in_follow_mode(self):
        n = self.high(altitude=140.)
        n._owner_boss = lambda x, y, scale: (r.OWNER_BOSS_LIFT_M - 1, "首领")
        n._owner_step(330, 0, 1.)
        self.assertNotIn(r.OWNER_BOSS_LIFT_S, [c.args[0] for c in n._climb.call_args_list])
        self.assertNotIn("首领", self.logged(n))

    def test_boss_lift_stays_without_follow_mode(self):
        n = self.high(altitude=140.)
        n.floor_follow = False
        n._owner_boss = lambda x, y, scale: (r.OWNER_BOSS_LIFT_M - 1, "首领")
        n._boss_lifted = set()
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(r.OWNER_BOSS_LIFT_S)

    def test_recorded_climb_is_kept_before_a_known_big_tree(self):
        # 审查 2026-12-21：两棵曾卡住的大树不在网格里，也不算「记过的障碍」，贴地时跳过了主人在树前的爬升。
        # 2026-12-22 起只在「看过树的所需高度 + 上限」以下照按：余量 10 米、1.5 秒只升 9 米，仍全按
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 1.5}], altitude=140.)
        n._owner_tree_ahead = lambda scale: 30.
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(1.5, hover=False)

    def test_recorded_climbs_before_a_known_big_tree_stop_at_the_cap(self):
        # 第八趟实跑 2026-12-22 新芽 (4236,5178)：余量 15 米时连按四次录制爬升（段首前三次挤到里程 0），推算离地 52→94 米
        acts = [{"x": 330, "y": 0, "key": "up", "dur": d} for d in (1.48, .5, .58, .51)]
        n = self.high(acts, altitude=130. + 14.7)
        n._owner_tree_ahead = lambda scale: 10.
        n._climb.side_effect = lambda seconds, hover=False: n.owner_alt.climbed(seconds * r.FORWARD_CLIMB_GAIN) or True
        for _ in acts:
            n._owner_step(330, 0, 1.)
        self.assertAlmostEqual(n.owner_alt.value - 130., r.OWNER_FLOOR_TREE_CAP_M)
        self.assertEqual(n._climb.call_count, 1)
        self.assertEqual(n.owner_index, len(acts))
        self.assertIn("大树前", self.logged(n))

    def test_tree_cap_looks_past_the_tree(self):
        # 树在 70 米外（贴地前瞻只有 30 米）：所需高度要看过树的另一侧，不能按近处的矮地面截短
        n = self.nav([{"x": 330, "y": 0, "key": "up", "dur": 2.}], prof=profile({340: 100., 450: 160.}), altitude=150.)
        n.owner_alt.fresh, n.floor_follow = True, True
        n._owner_tree_ahead = lambda scale: 70.
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(2., hover=False)   # 比 450 处的 160 米还低 10 米：全按

    def test_tree_cap_uses_the_hover_rate(self):
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 8., "hover": True}], altitude=130.)
        n.owner_replay = True
        n._owner_tree_ahead = lambda scale: 10.
        self.assertTrue(n._owner_step(330, 0, 1.))
        self.assertEqual(n._climb.call_args.kwargs, {"hover": True})
        self.assertAlmostEqual(n._climb.call_args.args[0], r.OWNER_FLOOR_TREE_CAP_M / (4. * r.OWNER_FLOOR_HOVER_GAIN))

    def test_remembered_obstacle_and_thin_margin_climbs_are_not_capped(self):
        # 记过的障碍（北崖第一次按推算余量约 45 米仍顶住）和开阔地余量不足 4 米：仍照主人全按，不受大树上限影响
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 4.8}], altitude=200.)
        n._owner_obstacle_pass = lambda scale: (10., (330., 0.))
        n._owner_tree_ahead = lambda scale: 10.
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(4.8, hover=False)
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 4.8}], altitude=130. + .4)
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(4.8, hover=False)

    def test_tree_cap_is_off_without_follow_mode(self):
        n = self.high([{"x": 330, "y": 0, "key": "up", "dur": 4.8}], altitude=200.)
        n.floor_follow = False
        n._owner_tree_ahead = lambda scale: 10.
        self.assertTrue(n._owner_step(330, 0, 1.))
        n._climb.assert_called_once_with(4.8, hover=False)

    def test_no_terrain_descent_right_before_a_known_big_tree(self):
        n = self.high()
        n._owner_tree_ahead = lambda scale: 30.
        self.assertFalse(n._owner_step(330, 0, 1.))
        n._descend.assert_not_called()

    def test_no_terrain_descent_before_a_known_obstacle(self):
        # 内置的崖边、石拱和跨趟确认的障碍：前方有就不按地形往下降（2026-12-22 唤雷遗迹北崖三趟顶住）
        n = self.high()
        n._owner_obstacle_pass = lambda scale: (40., (360., 0.))
        self.assertFalse(n._owner_step(330, 0, 1.))
        n._descend.assert_not_called()

    def test_log_reports_the_configured_clearance(self):
        n = self.nav([{"x": 100, "y": 0, "key": "down", "dur": 2.}], prof=profile({150: 129.}, clearance=15.),
                     altitude=130.)
        n._owner_step(100, 0, 1.)
        self.assertIn("上方 15 米", self.logged(n))

    def test_measured_only_over_real_ground_and_until_the_next_key(self):
        n = self.nav(prof=profile({}, ground=(100., True)))
        n.flight = SimpleNamespace(replay_samples=((46., 40.), (49., 44.)))
        n._owner_floor_room(0., 1.)
        self.assertTrue(n.owner_alt.fresh)
        n.owner_alt.climbed(1.)
        self.assertFalse(n.owner_alt.fresh)

    def test_status_line_shows_height_above_the_ground_below(self):
        # 主人 2026-12-21：「可以实时显示角色现在的离地高度吗」
        n = self.high(altitude=147.)
        n.owner_replay = True
        n._owner_step(330, 0, 1.)
        self.assertEqual(n._owner_floor_text(330, 0), "离地约 47 米（按三维地形）")
        self.assertEqual(n._owner_floor_text(330, 60), "离地约 0 米（按三维地形）")  # 脚下是 150 米的高处

    def test_status_line_falls_back_without_terrain_or_height(self):
        n = self.nav(prof=profile({}))
        n.owner_replay = True
        n._owner_step(330, 0, 1.)
        self.assertIsNone(n._owner_floor_text(330, 0))
        self.assertIsNone(self.nav()._owner_floor_text(0, 0))

    def test_visual_descents_are_blocked_without_room(self):
        # 审查 2026-12-21：原来只接在 _owner_open_blocked 上，_owner_settle 根本不看；
        # _owner_open_settle 还把它当成「下坡」照降 1 秒
        n = self.nav(prof=profile({50: 125.}), altitude=130.)
        n._owner_polyline()
        self.assertTrue(n._owner_floor_tight(1.))
        # 两个读数差 15 米，不拿来重定高度；画面中位数照样显示「偏高 200 米」
        n.flight = SimpleNamespace(visual_median=200., replay_samples=((49., 185.), (49.5, 200.)),
                                   visual_recent=(49.5, 200.), down=8.)
        n.owner_replay, n.takeoff_pending, n.owner_rejoining = True, False, False
        self.assertFalse(n._owner_settle(1.))
        self.assertFalse(n._owner_open_settle(1.))
        n._descend.assert_not_called()

    def test_room_check_no_longer_means_downhill(self):
        n = self.nav(prof=profile({50: 125.}), altitude=130.)
        n._owner_polyline()
        n._owner_open_mask = ((n.owner_route.name, id(n.owner_cum)), [])
        self.assertFalse(n._owner_open_blocked(1.))

    def test_visual_controllers_pause_while_the_terrain_height_is_known(self):
        # 审查 2026-12-21：贴地时画面测高的补升/补降还在跑，和地形下降来回拉扯
        n = self.high(altitude=135.)  # 高出 5 米：不到下降门槛
        for name in ("_owner_lift_back", "_owner_lift", "_owner_settle", "_owner_open_settle", "_owner_calibrate"):
            setattr(n, name, Mock(return_value=False))
        self.assertFalse(n._owner_replay_tick(330, 0, 1., None))
        for name in ("_owner_lift_back", "_owner_lift", "_owner_settle", "_owner_open_settle"):
            getattr(n, name).assert_not_called()
        n._owner_calibrate.assert_called_once()

    def test_visual_controllers_return_when_the_height_is_unknown(self):
        n = self.high(altitude=140.)
        n.owner_alt = None
        for name in ("_owner_lift_back", "_owner_lift", "_owner_settle", "_owner_open_settle", "_owner_calibrate"):
            setattr(n, name, Mock(return_value=False))
        self.assertFalse(n._owner_replay_tick(330, 0, 1., None))
        for name in ("_owner_lift_back", "_owner_lift", "_owner_settle", "_owner_open_settle"):
            getattr(n, name).assert_called_once()

    def test_contact_uses_the_position_where_it_happened(self):
        # 审查 2026-12-21：重新定准用的是上次 _owner_step 留下的旧位置（传送后飞回路线时不会更新）
        n = self.high(altitude=300.)
        n._owner_xy = (330., 0.)
        n._owner_contact(xy=(330., 60.))
        self.assertEqual(n.owner_alt.value, 150.)

    def test_contact_without_a_position_drops_the_estimate(self):
        n = self.high(altitude=300.)
        n._owner_xy = (330., 0.)
        n._owner_contact(xy=None)
        self.assertIsNone(n.owner_alt)

    def test_wall_lift_passes_its_position_on(self):
        n = self.high(altitude=300.)
        n.flight = SimpleNamespace(replay_samples=())
        n.sleep, n.owner_rejoining, n.last_climb_m = Mock(), False, 0.
        n._owner_contact = Mock()
        n._owner_wall_lift(1., xy=(330., 60.))
        n._owner_contact.assert_called_once_with(xy=(330., 60.))
        n._wall_budget = (None, 0)
        n._owner_wall_lift(1., blind=True, xy=(330., 60.))
        n._owner_contact.assert_called_with(xy=None)

    def test_aborted_landing_probe_drops_the_estimate(self):
        # 审查 2026-12-21：下探中止后回升记进了高度，下降却没记，估计偏高三十多米
        n = self.high(altitude=140.)
        n.takeoff_pending = False
        n._owner_after_touch()
        self.assertIsNone(n.owner_alt)

    def test_landing_probe_that_touched_down_reanchors_at_takeoff(self):
        n = self.high(altitude=140.)
        n.takeoff_pending = True
        n._owner_after_touch()
        self.assertTrue(n._owner_landed)

    def test_floor_state_is_cleared_for_a_new_walk(self):
        n = self.high(altitude=140.)
        n._owner_floor_cache, n._owner_floor_lifts, n._owner_floor_tired = ("x", object()), [(1., 8.)], True
        n._owner_landed = True
        n._owner_floor_reset()
        self.assertIsNone(n._owner_floor_cache)
        self.assertEqual((n._owner_floor_lifts, n._owner_floor_tired, n._owner_landed), ([], False, False))
        self.assertIsNone(n.owner_alt)

    def test_real_climb_and_descent_move_the_estimate(self):
        n = self.nav(altitude=100.)
        del n._climb, n._descend
        n.flight = n.frame = n.cruise_descend = n.record_flight = None
        n.route_event, n.last_route_position = Mock(), (0, 0)
        n.climb = n.descend = Mock(return_value=None)
        n._climb(2., hover=True)
        climbed = 108.   # 默认档原地爬按设置速度
        self.assertEqual(n.owner_alt.value, climbed)
        # 按着前进轻按下降几乎不掉高度（实测 2 秒约 1 米），原来按垂直下降记了 6.5 米
        n._descend(1., cruise=True)
        self.assertEqual(n.owner_alt.value, climbed - r.CRUISE_DESCENT_MPS)
        n._descend(1.)
        self.assertEqual(n.owner_alt.value, climbed - r.CRUISE_DESCENT_MPS - 6.5)

    def test_hover_climb_is_booked_at_the_measured_rate_in_follow_mode(self):
        # 停下原地爬升实测约 12 米/秒（设置 8）：两趟分块实跑 278 个画面读数拟合，原地爬每秒少记约 4 米（2026-12-22）
        n = self.nav(altitude=100.)
        del n._climb, n._descend
        n.flight = n.frame = n.cruise_descend = n.record_flight = None
        n.route_event, n.last_route_position = Mock(), (0, 0)
        n.climb = n.descend = Mock(return_value=None)
        n.floor_follow = n.owner_replay = True
        n._climb(2., hover=True)
        self.assertEqual(n.owner_alt.value, 100. + 2. * 4. * r.OWNER_FLOOR_HOVER_GAIN)

    def test_hover_gain_is_only_for_replay_walks(self):
        # 审查 2026-12-22：floor_follow 整个任务都开着，补飞（普通跑图）的起飞秒数按设置速度算，记账却按 1.5 倍，估高了往下压
        self.assertEqual(r.hover_gain(SimpleNamespace(floor_follow=True, owner_replay=False)), 1.)
        self.assertEqual(r.hover_gain(SimpleNamespace(floor_follow=False, owner_replay=True)), 1.)
        self.assertEqual(r.hover_gain(SimpleNamespace(floor_follow=True, owner_replay=True)), r.OWNER_FLOOR_HOVER_GAIN)

    def test_takeoff_climb_uses_the_measured_rate_in_follow_mode(self):
        # 传送后原地升到越障高度：按设置的 8 米/秒算秒数，实际 12 米/秒，48 米的目标会升到 72 米
        n = self.nav()
        n.flight = SimpleNamespace(up=8.)
        n.floor_follow = n.owner_replay = True
        self.assertEqual(n._owner_takeoff_seconds(24.), 24. / (8. * r.OWNER_FLOOR_HOVER_GAIN))
        n.floor_follow = False
        self.assertEqual(n._owner_takeoff_seconds(24.), 3.)

    def test_climb_while_flying_forward_is_booked_at_the_forward_gain(self):
        # 实跑 2026-12-22：按住前进时爬升约是原地的 1.5 倍（2026-12-09 甲乙对照，FORWARD_CLIMB_GAIN），
        # 按 1 倍记账，一段下来推算比画面测高低六七十米，前方要爬的坡都多爬，越飞越高
        n = self.nav(altitude=100.)
        del n._climb, n._descend
        n.flight = n.frame = n.cruise_descend = n.record_flight = None
        n.route_event, n.last_route_position = Mock(), (0, 0)
        n.climb = n.descend = Mock(return_value=None)
        n._climb(2.)
        self.assertEqual(n.owner_alt.value, 100. + 2. * n.owner_alt.up * r.FORWARD_CLIMB_GAIN)
        self.assertEqual(n._owner_moved_t, 50.)



class TakeoffAnchorWalkTest(unittest.TestCase):
    """整段 walk() 模拟：只有确实落过地，起飞时才按脚下网格定高度（审查 2026-12-21）。"""

    def walk(self, landed):
        from src.kibo.route import FlightHeight
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        messages = []
        n = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                      lambda: world.time, messages.append, tick=.25,
                      flight=FlightHeight(), climb=world.sleep, descend=world.sleep)
        n.floor_follow = True
        n.floor_profile = lambda region, path: profile({})
        n.flight.teleport_pending = landed
        n.walk(Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -60)], replay=True), teleported=landed)
        return n, " ".join(messages)

    def test_landing_after_a_teleport_sets_the_height_from_the_ground(self):
        n, text = self.walk(True)
        self.assertIn("落地处地面 100 米", text)

    def takeoff_presses(self, follow):
        from src.kibo.route import FlightHeight
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        presses = []

        def climb(seconds):
            presses.append(seconds)
            return world.sleep(seconds)
        n = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                      lambda: world.time, lambda message: None, tick=.25,
                      flight=FlightHeight(), climb=climb, descend=world.sleep)
        n.floor_follow = follow
        n.floor_profile = lambda region, path: profile({})
        n.flight.teleport_pending = True
        n.walk(Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -60)], replay=True), teleported=True)
        return presses

    def test_follow_takeoff_climbs_once_at_the_measured_rate(self):
        # 审查 2026-12-22：只把秒数除以 1.5，起飞循环按旧积分器（原地 1 倍）看没到目标，又补按一次，总时长几乎没少
        follow, default = self.takeoff_presses(True), self.takeoff_presses(False)
        self.assertEqual(len(follow), 1)
        self.assertAlmostEqual(sum(follow), sum(default) / r.OWNER_FLOOR_HOVER_GAIN, places=2)

    def test_walk_that_starts_in_the_air_leaves_the_height_unknown(self):
        n, text = self.walk(False)
        self.assertNotIn("落地处地面", text)
        self.assertIsNone(getattr(n.owner_alt, "value", None))


class MovedRouteTest(unittest.TestCase):
    """审查 2026-12-21：绕开山体把航点挪了最多 45 米，录制的升降按新线重新投影，离线远的被丢掉；
    高度未知退回照录制时也不再是主人那趟。现在按原线投影，再按「第几段、走了几成」搬到新线上。"""

    def moved(self):
        route = Route("t", "xysg", [Waypoint(0, 0), Waypoint(500, 0), Waypoint(1000, 0)],
                      actions=[{"x": 250, "y": 0, "key": "up", "dur": 2.}, {"x": 490, "y": 10, "key": "down", "dur": 1.}])
        for w in route.waypoints:
            w.origin = (w.x, w.y)
        route.waypoints[1].y = 200.  # 中间航点挪开 200 像素
        return route

    def test_actions_keep_their_place_along_the_recording(self):
        route = self.moved()
        acts = owner_actions_for(route)
        self.assertEqual(sorted(a["_source"] for a in acts), [0, 1])
        leg = math.dist((0, 0), (500, 200))
        by = {a["_source"]: a["_s"] for a in acts}
        self.assertAlmostEqual(by[0], leg * .5, places=3)
        self.assertAlmostEqual(by[1], leg * .98, places=3)

    def test_heights_follow_the_same_mapping(self):
        route = self.moved()
        route.heights = [{"x": 250, "y": 0, "m": 30.}]
        [(s, m)] = r.owner_heights_for(route)
        self.assertAlmostEqual(s, math.dist((0, 0), (500, 200)) * .5, places=3)

    def test_origin_is_not_written_into_saved_routes(self):
        import json, tempfile, os
        route = self.moved()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "r.json")
            route.save(path)
            data = json.load(open(path, encoding="utf-8"))
        self.assertTrue(all("origin" not in w for w in data["waypoints"]))


if __name__ == "__main__":
    unittest.main()
