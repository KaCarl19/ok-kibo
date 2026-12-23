"""模拟开发机单次菜单，绝不访问实机、玩家记录或真实输入设备。"""
from dataclasses import replace
from itertools import count
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import camera
from src.kibo.patrol_mesh.apc_flight import Hold
from src.kibo.patrol_mesh.apc_entry import Capture

if __package__:
    from . import test_mesh_station as data
else:
    import test_mesh_station as data


class MenuTest(TestCase):
    def setUp(self):
        self.frames = Mock(session=2, source=(72, 3.5), window=(17, 800, 450), generation=7)
        self.frames.clock.return_value = 10.
        self.frames.wall.return_value = 21.
        self.frame = data.screen()
        times = count(9., .1)
        self.frames.read.side_effect = lambda: (self.frame, 21., next(times), .06)
        self.refine = self.enterContext(patch.object(data.m.Placement, "refine", autospec=True,
                                                     side_effect=lambda base, *a, **kw: base))
        self.guard = Mock()
        self.channel = Mock()
        self.result = dict(id=14, ok=True, msg="完成", child_guard_v1=True, held_seconds=.07, helper_version=camera.VERSION, idle=True)
        self.channel.send.return_value = self.result
        self.menu = camera._CheckedMenu(self.frames, Mock(), self.channel, self.guard, Mock(), Mock())
        self.gate = data.station(x=2000., y=2000.)
        self.maps = {key: NS(region=key) for key in ("xysg", "fls", "xll")}
        self.atlas = self.enterContext(patch("src.kibo.mesh_station.check_atlas"))
        self.distant = self.enterContext(patch("src.kibo.mesh_station.verify_distant"))
        self.compare = self.enterContext(patch("src.kibo.teleport.register_global",
                                side_effect=lambda frame, atlas: (1., self.fix.xy, .8) if atlas.region=="xysg" else None))
        self.fix = Capture(7, 20.86, 20.8, "xysg", (1970., 2010.), .5, True, False)
        self.fresh = replace(self.fix, frame=20.9, received=20.95, mounted=None)
        self.reader = Mock(frames=self.frames)
        self.reader.menu_frame.return_value = (self.frame, 9.9, self.fresh)
        self.menu.text = Mock(return_value="冒险地图")
        self.world = patch("src.kibo.mesh_station.world")
        self.world.start()
        self.addCleanup(self.world.stop)

    def test_preview_opens_and_closes_without_select(self):
        self.menu.open(self.fix, self.reader)
        match = (1., self.fix.xy, .55)
        with patch("src.kibo.teleport.register", side_effect=[match, match]):
            self.menu.register(self.maps, self.gate, self.fix, preview=True)
        self.assertEqual(self.compare.call_count, 3)
        self.assertTrue(self.menu.report["region_checked"])
        self.menu.close_menu()
        self.assertTrue(self.menu.report["world"] and self.menu.report["in_view"])
        self.assertEqual([x.kwargs["key"] for x in self.channel.send.call_args_list], ["m", "esc"])
        for request in self.channel.send.call_args_list:
            self.assertIs(request.kwargs["front"], False)
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.assertEqual(self.channel.send.call_count, 2)

    def test_one_confirmation_requires_two_clean_panels(self):
        self.menu.state = "map"
        match = (1., self.fix.xy, .55)
        with patch("src.kibo.teleport.register", side_effect=[match, match]):
            self.menu.register(self.maps, self.gate, self.fix, preview=False)
        self.menu.map_frame = Mock(side_effect=[(data.screen(True), stamp) for stamp in (9.8, 9.9)])
        self.menu.text.side_effect = [self.gate.name, "传送", "说明"]*2
        self.assertEqual(self.menu.confirm(self.gate), 21.)
        self.assertTrue(self.menu.sent and self.menu.report["response"])
        self.assertEqual(self.menu.map_frame.call_count, 2)
        self.assertEqual([req.kwargs["child_guard"]["intent"] for req in self.channel.send.call_args_list],
                         ["select", "transfer"])
        with self.assertRaises(Hold):
            self.menu.dispatch("transfer", self.frame, 9.9, args=dict(x=.871, y=.926), name=self.gate.name)
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.assertEqual(self.channel.send.call_count, 2)

    def test_ambiguous_different_or_shifted_global_match_cannot_pan_or_select(self):
        match = (1., self.fix.xy, .72)
        for local, competitor in ((None, None), (match, (1., (100., 100.), .69)),
                                  (match, (1., self.fix.xy, .89)), ((1., (1977., 2010.), .8), None),
                                  ((1.001, self.fix.xy, .8), None), ((1., self.fix.xy, float("nan")), None)):
            self.compare.side_effect = [local, competitor, None]
            with patch("src.kibo.teleport.register", return_value=match), self.assertRaises(Hold):
                self.menu.register(self.maps, self.gate, self.fix, preview=False)
            self.channel.send.assert_not_called()
            self.refine.assert_not_called()
        with patch("src.kibo.teleport.register", return_value=match), self.assertRaises(Hold):
            self.menu.register({"xysg":self.maps["xysg"]}, self.gate, self.fix, preview=False)
        self.channel.send.assert_not_called()

    def test_guard_in_every_global_search_and_only_on_initial_frame(self):
        self.menu.state = "map"
        self.guard.side_effect = [None]*6+[Hold("停止核对")]
        with patch("src.kibo.teleport.register", return_value=(1., self.fix.xy, .72)), self.assertRaisesRegex(Hold, "停止"):
            self.menu.register(self.maps, self.gate, self.fix, preview=False)
        self.assertEqual(self.compare.call_count, 1)
        self.refine.assert_not_called()
        self.channel.send.assert_not_called()

    def test_ambiguous_remote_peak_blocks_preview_and_selection(self):
        self.distant.side_effect = Hold("同区配准远处存在相似地形")
        for preview in (True, False):
            with patch("src.kibo.teleport.register", return_value=(1., self.fix.xy, .89)), self.assertRaises(Hold):
                self.menu.register(self.maps, self.gate, self.fix, preview=preview)
        self.assertEqual(self.distant.call_count, 2)
        self.assertFalse(self.menu.report.get("region_checked"))
        self.refine.assert_not_called()
        self.channel.send.assert_not_called()

    def test_failed_phase_is_anonymous_and_not_authorization(self):
        self.channel.send.return_value = dict(ok=False, guard_phase="post_frame", msg="取帧超时（时钟间隔超过 150 毫秒）")
        with self.assertRaises(Hold):
            self.menu.open(self.fix, self.reader)
        self.assertEqual([c.args[0] for c in self.menu.stage.call_args_list][-2:],
                         ["guard_post_frame", "hold_slow_frame"])
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.channel.send.assert_called_once()

    def test_conflicting_card_title_never_sends_escape(self):
        self.menu.state = "cards"
        for suffix in ("切换星结卡", "冒险地图", "世界地图", "骑乘轮盘", "确认使用", "购买"):
            self.menu.text.return_value = "切换星结卡"+suffix
            with self.assertRaises(Hold):
                self.menu.close_menu()
            self.channel.send.assert_not_called()
        self.menu.text.side_effect = ["切换星结卡", "星结"]
        self.menu.close_menu()
        self.assertEqual(self.channel.send.call_args.kwargs["key"], "esc")

    def test_cost_or_renamed_station_in_second_frame_aborts(self):
        self.menu.state = "panel"
        self.menu.report["selected"] = True
        self.menu.map_frame = Mock(side_effect=[(data.screen(True), stamp) for stamp in (9.8, 9.9)*3])
        for words in ((self.gate.name, "传送", "确认消费"), ("假冒模拟节点", "传送", "说明"),
                      (self.gate.name, "购买", "说明")):
            self.menu.text.side_effect = [self.gate.name, "传送", "说明", *words]
            with self.assertRaises(Hold):
                self.menu.confirm(self.gate)
            self.assertFalse(self.menu.sent or self.menu.report["panel_verified"])
            self.channel.send.assert_not_called()

    def test_drag_must_move_in_right_direction(self):
        self.menu.state = "map"
        match = (1., self.fix.xy, .55)
        values = [match, match, (1., (1800., 2010.), .78), (1., (1800., 2010.), .78)]
        with patch("src.kibo.teleport.register", side_effect=values), self.assertRaisesRegex(Hold, "未按预期"):
            self.menu.register(self.maps, data.station(x=3200., y=2010.), self.fix, preview=False)
        self.channel.send.assert_called_once()
        self.assertEqual(self.menu.pans, 1)
        self.assertEqual(self.channel.send.call_args.kwargs["child_guard"]["intent"], "pan")

    def test_pan_restarts_scale_search_and_only_final_frame_may_select(self):
        self.menu.state = "map"
        start = (1., self.fix.xy, .84)
        finish = (1., (2216., 2010.), .78)
        with patch("src.kibo.teleport.register", side_effect=[start, start, finish, finish]) as search:
            self.menu.register(self.maps, data.station(x=2200., y=2010.), self.fix, preview=False)
        self.assertEqual([x.args[-1] for x in search.call_args_list], [None, (1.,), None, (1.,)])
        self.assertEqual(self.compare.call_count, 3)
        self.assertEqual(self.refine.call_count, 4)
        proof = [c.kwargs["child_guard"] for c in self.channel.send.call_args_list]
        self.assertEqual([p["intent"] for p in proof], ["pan", "select"])
        self.assertAlmostEqual(proof[-1]["stamp"], 9.3)

    def test_no_selection_after_side_slip_overshoot_short_drag_or_zoom(self):
        self.menu.state = "map"
        start = (1., self.fix.xy, .8)
        for dx, dy, scale in ((26., 100., 1.), (600., 0., 1.), (10., 0., 1.), (3., 11., 1.),
                              (246., 0., .98), (246., 16., 1.)):
            after = (scale, (self.fix.xy[0]+dx, self.fix.xy[1]+dy), .92)
            self.menu.pans = 0
            self.frames.read.side_effect = [(self.frame, 21., t, .06) for t in (9., 9.2, 9.6, 9.8)]
            self.channel.send.reset_mock()
            with self.subTest(move=(dx, dy, scale)), patch("src.kibo.teleport.register",
                    side_effect=[start, start, after, after]), self.assertRaisesRegex(Hold, "未按预期"):
                self.menu.register(self.maps, data.station(x=2200., y=2010.), self.fix, preview=False)
            self.channel.send.assert_called_once()
            self.assertEqual(self.channel.send.call_args.kwargs["child_guard"]["intent"], "pan")

    def test_disagreeing_projection_zoom_boundary_or_stamp_blocks_both_actions(self):
        self.menu.state = "map"
        match = (1., self.fix.xy, .84)
        for dx, scale, x, second in ((4., 1., 2000., 9.2), (0., 1.024, 2000., 9.2),
                                      (2., 1., 2051., 9.2), (0., 1., 2000., 9.)):
            self.frames.read.side_effect = [(self.frame, 21., t, .06) for t in (9., second)]
            self.refine.side_effect = [data.m.Placement(*match), data.m.Placement(scale, (1970.+dx, 2010.), .9)]
            with self.subTest(zoom=scale, dx=dx, second=second), patch("src.kibo.teleport.register",
                    return_value=match), self.assertRaisesRegex(Hold, "配准"):
                self.menu.register(self.maps, data.station(x=x, y=2010.), self.fix, preview=False)
            self.channel.send.assert_not_called()

    def test_same_panel_timestamp_does_not_authorize_transfer(self):
        self.menu.state = "panel"
        self.menu.report["selected"] = True
        self.menu.map_frame = Mock(return_value=(data.screen(True), 9.9))
        self.menu.text.side_effect = [self.gate.name, "传送", "说明"]*2
        with self.assertRaisesRegex(Hold, "时间"):
            self.menu.confirm(self.gate)
        self.channel.send.assert_not_called()

    def test_ambiguous_result_cannot_replay_or_exit(self):
        for bad in (dict(ok=False), dict(error=""), dict(msg="非原始回执"),
                    dict(helper_version=5), dict(idle=False), dict(child_guard_v1=False)):
            self.menu.pending = False
            self.channel.send.reset_mock()
            self.channel.send.return_value = dict(self.result, **bad)
            with self.assertRaises(Hold):
                self.menu.open(self.fix, self.reader)
            with self.assertRaises(Hold):
                self.menu.open(self.fix, self.reader)
            with self.assertRaises(Hold):
                self.menu.close_menu()
            self.channel.send.assert_called_once()

    def test_old_fix_expired_frame_and_operation_revoked(self):
        self.frames.wall.return_value = 23.
        with self.assertRaisesRegex(Hold, "开菜单"):
            self.menu.open(self.fix, self.reader)
        self.frames.wall.return_value = 21.
        self.frames.clock.return_value = 13.
        with self.assertRaisesRegex(Hold, "新定位"):
            self.menu.open(self.fix, self.reader)
        self.frames.clock.return_value = 10.
        self.guard.side_effect = Hold("撤销")
        with self.assertRaisesRegex(Hold, "撤销"):
            self.menu.open(self.fix, self.reader)
        self.channel.send.assert_not_called()

    def test_map_open_only_with_new_same_world_location(self):
        for change in (dict(frame=20.81), dict(received=20.89), dict(frame=22., received=22.1),
                       dict(valid=False), dict(generation=8), dict(generation=7.), dict(region="fls"), dict(scale=.45),
                       dict(xy=(1973.01, 2010.)), dict(xy=(float("nan"), 0.)), dict(mounted=True)):
            self.reader.menu_frame.return_value = (self.frame, 9.9, replace(self.fresh, **change))
            with self.subTest(change=change), self.assertRaises(Hold):
                self.menu.open(self.fix, self.reader)
        self.reader.menu_frame.return_value = (self.frame, 9.9, self.fresh)
        self.frames.wall.side_effect = [21., 21.551]
        with self.assertRaisesRegex(Hold, "新定位"):
            self.menu.open(self.fix, self.reader)
        self.channel.send.assert_not_called()

    def test_menu_ocr_uses_same_new_fix_and_never_rereads_before_submit(self):
        self.frames.wall.side_effect = [20.87, 21.5, 21.5]
        self.frames.clock.return_value = 10.5
        self.menu.open(self.fix, self.reader, cards=True)
        self.reader.menu_frame.assert_called_once_with()
        self.frames.read.assert_not_called()
        self.assertEqual(self.channel.send.call_args.kwargs["key"], "g")
        self.assertEqual(self.channel.send.call_args.kwargs["child_guard"]["stamp"], 9.9)

    def test_timing_failure_consumes_attempt_and_is_reported(self):
        self.channel.send.return_value = {"ok":False, "msg":"按键时长超出容差", "held_seconds":.063}
        with self.assertRaises(Hold):
            self.menu.open(self.fix, self.reader)
        self.menu.stage.assert_called_with("hold_timing")
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.channel.send.assert_called_once()

    def test_still_needs_clean_interval_and_no_unusual_signal(self):
        terrain = NS(region="xysg", scale=.5, mesh=NS(world=lambda *p: p, hits=lambda *p: [(1., 0)]))
        reader = Mock()
        reader.read.return_value = NS(special=True)
        with self.assertRaisesRegex(Hold, "特殊"):
            self.menu.standby(reader, terrain)
        self.channel.send.assert_not_called()
