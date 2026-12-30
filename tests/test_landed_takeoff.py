import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from src.kibo.flight_motion import DOUBLE_TAP_S, FIXED, HANG, summon_rise
from src.tasks.KiboRouteTask import GLIDE_S, HIGH_TRIES, KiboRouteTask


class LandedTakeoffTest(unittest.TestCase):
    def make(self, texts):
        task = Mock()
        task._landed_check = 0
        task._landed_tries = 0
        task._holding = False
        task._mounted.return_value = True
        task._flight = SimpleNamespace(grounded=0, height=40., level=3., last_anchor=1)
        task._landed = KiboRouteTask._landed.__get__(task)
        task._takeoff_if_landed = KiboRouteTask._takeoff_if_landed.__get__(task)
        task.ocr = Mock(side_effect=[[SimpleNamespace(name=t)] for t in texts])
        return task

    def spot(self):
        return SimpleNamespace(mounted=True, located=True, region="xysg", x=5760, y=4378, m_per_px=1.)

    def test_negative_or_mixed_hud_does_not_start_takeoff(self):
        from src.kibo.mounts import flight_hud
        for text in ("不可起飞", "起飞不可 双击", "无法在此处起飞 双击空格起飞",
                     "不能 起 飞 退出骑乘 跳跃", "双击起飞 提升高度",
                     "下降 双击空格起飞", "起飞できません 双击", "起飞失败"):
            with self.subTest(text=text):
                self.assertIsNone(flight_hud(text))
                task = self.make([text])
                task._ground_mount_only = True
                self.assertFalse(task._takeoff_if_landed(self.spot(), now=10))
                self.assertFalse(task._ground_mount_only)
                task.send_key.assert_not_called()
                task._tap.assert_not_called()
                self.assertEqual(task._flight.grounded, 0)
                self.assertEqual(task._landed_tries, 0)

    def test_split_hint_and_transitional_frame(self):
        task = self.make([])
        task.ocr.side_effect = [[SimpleNamespace(name=t) for t in words] for words in (
            ["提升高度", "降低高度"], ["双击", "起飞", "降低高度"],
            ["不", "可", "起飞", "双击"], ["起飞", "双击", "Space"], ["上升"])]
        self.assertEqual([task._landed() for _ in range(5)], [False, None, None, True, False])

    def test_read_failure_does_not_reuse_ground_mount(self):
        task = self.make([])
        task.ocr.side_effect = [[SimpleNamespace(name="退出骑乘 跳跃")], RuntimeError()]
        self.assertIs(task._landed(), True)
        self.assertTrue(task._ground_mount_only)
        self.assertIsNone(task._landed())
        self.assertFalse(task._ground_mount_only)

    def test_foreign_keycaps_must_not_override_conflicting_text(self):
        import numpy as np
        frame = np.zeros((180,320,3),np.uint8)
        for lang in ("zh-TW","ja"):
            task = self.make(["双击起飞 降低高度", "起 飞 不可", ""])
            task._game_lang = lang
            task.executor._last_frame = frame
            detect = Mock(return_value=True)
            with patch.dict("sys.modules", {"bsm.mount": SimpleNamespace(detect_flight_keycaps=detect)}):
                self.assertIsNone(task._landed())
                self.assertIsNone(task._landed())
                detect.assert_not_called()
                self.assertIs(task._landed(), False)
                detect.assert_called_once()

    def test_fly_only_probe_return_and_miss(self):
        if __package__:
            from .test_route_v7 import TouchProbeTest
        else:
            from test_route_v7 import TouchProbeTest
        for result, seconds in (("下探已触地", 18.8), ("下探未触地", 15.)):
            with self.subTest(result=result):
                probe = TouchProbeTest()
                probe.setUp()
                probe.task._fly_only = True
                probe.nav._climb = Mock()
                with patch.object(KiboRouteTask, "_descend_probe", return_value=(result, seconds, probe.sample)):
                    self.assertTrue(probe.run_probe())
                self.assertTrue(probe.nav.takeoff_pending)
                if result == "下探已触地":
                    # 回升上限 = 巡航目标 + 35（主人贴地飞，实跑 150 米来回下探）
                    self.assertAlmostEqual(probe.flight.floor_pending, min(150, probe.flight.target + 35))
                else:
                    probe.nav._climb.assert_called_once_with(10. / probe.flight.up, hover=True)
                    self.assertFalse(any(c.args == (True,) for c in probe.task._hold_forward.call_args_list))

    def test_scan_before_hover_return(self):
        from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        for scan_time in (1., 8.):
            world = SimWorld()
            world.mounted = True
            flight = FlightHeight(target=50, floor_pending=150)
            scans, climbs = [], []
            def scan(state):
                self.assertFalse(world.holding)
                scans.append(world.time)
                return world.time - scans[0] < scan_time
            def climb(seconds):
                climbs.append((seconds, world.time, world.holding))
                world.sleep(seconds)
            nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                            Mock(), flight=flight, climb=climb, tick=.25)
            nav.scan_near = scan
            nav.walk(Route("测试", "模拟", [Waypoint(0, 0)]))
            self.assertEqual([c[0] for c in climbs], [50/8, (150-50)/8])
            self.assertTrue(all(not c[2] for c in climbs))
            self.assertAlmostEqual(climbs[1][1] - scans[0], min(3., scan_time), delta=.26)
            self.assertEqual((flight.floor, flight.floor_pending, flight.height), (150, 0, 150))

    def test_hop_counts_as_failure(self):
        task = self.make(["起飞", "下降", "起飞", "起飞"])
        with patch("time.monotonic", return_value=10), patch("time.sleep"):
            self.assertTrue(task._takeoff_if_landed(self.spot(), now=10))
            self.assertFalse(task._takeoff_if_landed(self.spot(), now=12))
        task.log_info.assert_any_call("起飞后又落回原地，按跳跃算")
        self.assertEqual((task._takeoff_fail[0], task.send_key.call_count), (2, 4))

    def test_ladder_summon_escape_giveup(self):
        task = self.make(["起飞"] * 12)
        sample = self.spot()
        task._last_landing = ("xysg", 5760, 4378)
        task._last_transfer = ("xysg", 5750, 4370)
        with patch("time.sleep"):
            for n, double_taps in enumerate([1, 2, 2, 2, 3, 3], 1):
                task._landed_check = 0
                self.assertFalse(task._takeoff_if_landed(sample))
                self.assertEqual(task.send_key.call_count, 2 * double_taps)
                self.assertEqual(task._tap.call_count, 3 if n >= 3 else 0)
                if n == 4:
                    self.assertTrue(task._flight.takeoff_escape)
                    self.assertEqual(task._landed_check, 0)
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "s", "space"])
        self.assertTrue(task._flight.takeoff_blocked)
        self.assertEqual(task._takeoff_traps, [task._last_landing])
        self.assertEqual(task._takeoff_bad, {task._last_transfer})

    def test_moving_resets_counter(self):
        task = self.make(["起飞"] * 8)
        sample = self.spot()
        with patch("time.sleep"):
            for _ in range(4):
                task._landed_check = 0
                sample.x += 50
                task._takeoff_if_landed(sample)
                self.assertEqual(task._takeoff_fail[0], 1)
        self.assertEqual(task.send_key.call_count, 8)

    def test_old_claim_resets_counter(self):
        task = self.make(["起飞", "下降", "起飞", "起飞"])
        with patch("time.monotonic", return_value=10), patch("time.sleep"):
            self.assertTrue(task._takeoff_if_landed(self.spot(), now=10))
            self.assertFalse(task._takeoff_if_landed(self.spot(), now=19))
        self.assertEqual(task._takeoff_fail[0], 1)

    def test_double_space_when_landed(self):
        task = self.make(["双击空格起飞", "下降"])
        self.assertTrue(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["space", "space"])
        self.assertAlmostEqual(task._flight.height, 1.2 * 8.)  # 双击起飞跃起高度

    def test_right_after_a_touch_it_does_not_wait(self):
        """贴地飞行点完地：右下写着双击起飞就马上双击，不等平时那 1.5 秒；没当场认出飞起来也算交代了，不许再按住空格。"""
        for after, up in (("下降", 1), ("双击空格起飞", 0)):
            with self.subTest(after=after):
                task = self.make(["双击空格起飞", after])
                task._fly_only, task._landed_check, task._summon_held, task._state = False, 1e9, None, self.spot
                with patch("time.sleep"):
                    self.assertTrue(KiboRouteTask._leave_ground(task))
                self.assertEqual(["space", "space"], [c.args[0] for c in task.send_key.call_args_list])
                task._tap.assert_not_called()
                self.assertEqual((up, not up), (task._flight.grounded, task._flight.awaiting_takeoff))
                self.assertEqual(DOUBLE_TAP_S if up else None, task._summon_held)

    def summon(self, *texts, **more):
        """真的走一遍长按空格召唤，texts 是右下的提示：召唤出来那一眼，和后来每一眼。"""
        task = self.make(texts)
        task.config, task._summon_held, task._state = {"骑乘方式": "长按空格", "长按空格时长(秒)": 1.5}, None, self.spot
        task._in_combat.return_value = task._cannot_mount_here.return_value = False
        task._wheel_hud = KiboRouteTask._wheel_hud.__get__(task)
        for name, value in ({"_fly_only": None, "_flight_rates": None} | more).items():
            setattr(task, name, value)
        with patch("time.sleep"):
            self.assertTrue(KiboRouteTask._mount(task))
        task._summon_held = None
        return task

    def spring(self, seen=(True,), fight=False, high=30., **more):
        """群落循环起飞：召出来以后空格接着按，一口气升到 high 米。seen 是松手以后一眼眼问骑上了没有。"""
        from src.kibo.flight_motion import FIXED
        task = self.make(["提升高度 降低高度"])
        task.config, task._summon_held, task._state, task._summon_to = {"骑乘方式": "长按空格", "长按空格时长(秒)": 1.5, "前进键": "w"}, None, self.spot, high
        task._in_combat.return_value, task._cannot_mount_here.return_value = fight, False
        task._wheel_hud = KiboRouteTask._wheel_hud.__get__(task)
        task._fly_only, task._flight_rates = None, SimpleNamespace(model=FIXED)
        task._mounted = Mock(side_effect=[*seen, *[True] * 9])
        task._tap = Mock(return_value=3.7)
        for name, value in more.items():
            setattr(task, name, value)
        with patch("time.sleep"):
            return task, KiboRouteTask._mount(task)

    def test_keeps_holding_so_it_comes_out_high_enough(self):
        from src.kibo.flight_motion import FIXED, summon_hold
        task, done = self.spring()
        self.assertTrue(done)
        task._tap.assert_called_once_with("space", summon_hold(FIXED, 30.))
        self.assertEqual(3.7, task._summon_held, "高度照真按了多久算")
        task._cannot_mount_here.assert_not_called()
        self.assertNotIn("_summon_to", vars(task), "只管这一次")
        self.assertIn(call(GLIDE_S), task.sleep.call_args_list, "松手以后还在往上滑，停稳了再放平镜头")
        self.assertEqual(HIGH_TRIES, task._level_tries)
        task, _ = self.spring(high=2.)
        self.assertEqual((1.5, 1.5), (task._tap.call_args.args[1], task._summon_held), "不用升那么高的，照平常按")
        self.assertNotIn(call(GLIDE_S), task.sleep.call_args_list)
        self.assertNotIn("_level_tries", vars(task))

    def test_switching_away_while_going_up_does_not_count_the_wait(self):
        """用自己的桌面，正按着空格往上升，人切出去回了条消息：当场松开，高度只算按到那一刻。原来等了二十秒就当升了二十秒，账上多出一百多米，接着一路往地上降。"""
        task = Mock(_pressed={"space", "w"}, _holding=False, _tap_interrupted=None)
        task._game_front.side_effect = [False, False, True, True]       # 回来以后过半秒再看一眼
        with patch("time.sleep"), patch("time.monotonic", return_value=12.5):
            KiboRouteTask._wait_front(task)
        self.assertEqual({"space", "w"}, {one.args[0] for one in task._force_release.call_args_list}, "点着前进的也松")
        self.assertEqual(12.5, task._tap_interrupted)
        task, _ = self.spring(_tap=Mock(return_value=21.5))
        self.assertLess(task._summon_held, 6., "再加一道保险：最多当按满了要按的那么久")

    def test_faces_the_way_the_camera_looks_before_it_is_summoned(self):
        """坐骑一出来朝的是身子那边，小地图箭头也是，起飞前照它转向。先在地上点一下前进对齐，并且说清楚：箭头就是镜头的方向。"""
        from src.kibo.route import MotionDirection
        for ahead, cone, want in ((True, None, 0.), (True, 7., 7.), (False, None, None)):
            with self.subTest(ahead=ahead, cone=cone):
                task, _ = self.spring(_face_first=ahead, _align_mount_camera=Mock(return_value=cone), _route_direction=MotionDirection())
                self.assertEqual((["w"] if ahead else []) + ["space"], [one.args[0] for one in task._tap.call_args_list])
                self.assertEqual(want, task._route_direction.offset)
                self.assertNotIn("_face_first", vars(task))

    def test_nothing_came_out_so_it_steps_aside_and_tries_once_more(self):
        """贴着树、石头召不出来（12-25 实机五回，每回认输要七秒，再后退、传送）：右下连着两眼写着步行，就挪几步再召。只挪一回。"""
        for denied in ([False, False], [True, False]):
            hints, step = iter(["步行", "步行"]), Mock(return_value=True)
            with self.subTest(denied=denied):
                task, done = self.spring(seen=(False,) * (1 if denied[0] else 4), _face_first=True, _step_aside=step, _wheel_hud=Mock(side_effect=lambda: next(hints, "空中")),
                                         _cannot_mount_here=Mock(side_effect=denied))
                self.assertTrue(done)
                step.assert_called_once_with()
                self.assertEqual(["w", "space", "w", "space"], [one.args[0] for one in task._tap.call_args_list], "挪开以后身子先转到镜头那边")
                task._mount_failed.assert_not_called()
                self.assertNotIn("_step_aside", vars(task))

    def test_lets_go_early_when_no_mount_comes_out(self):
        """空格还按着，到 .65 秒右下还写着步行的那几行：这里召不出来，不按满就松手、挪开再召（12-29 实机，一回白等六秒）。只看到一眼的、没处可挪的不提前松。"""
        press = lambda key, seconds, meanwhile=None: (meanwhile and meanwhile(), seconds)[1]
        for first, moved in (("步行 步行", True), ("步行 空中", False), ("空中", False)):
            hints, step = iter(first.split()), Mock(return_value=True)
            with self.subTest(first=first):
                task, done = self.spring(_face_first=True, _step_aside=step, _wheel_hud=Mock(side_effect=lambda: next(hints, "空中")), _tap=Mock(side_effect=press))
                self.assertTrue(done)
                self.assertEqual(["w", "space"] * (2 if moved else 1), [one.args[0] for one in task._tap.call_args_list])
                self.assertEqual(int(moved), step.call_count)
        step = Mock(return_value=False)
        task, done = self.spring(_face_first=True, _step_aside=step, _wheel_hud=Mock(return_value="步行"), _tap=Mock(side_effect=press))
        task._mount_failed.assert_called_once()

    def test_waits_as_before_when_there_is_nowhere_to_step(self):
        """挪不开的、没给办法的（跑图、捡蛋）、提示不是步行的（坐骑正在出来）：照旧等，不多召一回。"""
        for hint, more in (("步行", dict(_step_aside=Mock(return_value=False))), ("步行", {}), (None, dict(_step_aside=Mock(return_value=True))), ("空中", dict(_step_aside=Mock(return_value=True)))):
            with self.subTest(hint=hint, given=bool(more)):
                task, done = self.spring(seen=(False,) * 5, _face_first=True, _wheel_hud=Mock(return_value=hint), **more)
                self.assertTrue(done)
                self.assertEqual(["w", "space"], [one.args[0] for one in task._tap.call_args_list])
                if more and hint != "步行":
                    more["_step_aside"].assert_not_called()

    def test_steps_aside_only_when_setting_out(self):
        """头一次就召出来了，半路掉下来、传送以后又要召：这时候身子没和镜头对齐，挪出去的不是查过的那条线，可能掉下坎、踩进水里。不挪，照旧等。"""
        step = Mock(return_value=True)
        task, done = self.spring(_face_first=True, _step_aside=step)
        self.assertTrue(done)
        task._mounted, task._wheel_hud = Mock(side_effect=[False] * 4 + [True] * 9), Mock(return_value="步行")
        with patch("time.sleep"):
            self.assertTrue(KiboRouteTask._mount(task))
        step.assert_not_called()
        self.assertNotIn("_step_aside", vars(task))

    def test_a_long_hold_that_did_not_summon_is_asked_about_as_usual(self):
        task, done = self.spring(seen=(False,))
        self.assertTrue(done)
        task._cannot_mount_here.assert_called_once()
        task, done = self.spring(fight=True)
        task._tap.assert_not_called()
        self.assertNotIn("_summon_to", vars(task), "这一下没召，过一会儿人已经在别处了，不能拿来用")

    def test_a_mount_summoned_into_the_air_can_still_turn_out_to_run(self):
        """长按空格召唤，能跑能飞的坐骑也一出来就在天上（12-08、12-09 的旧日志 20 次全是这样），看那一眼分不出来。
        原来当场记死成只能飞，落了地右下写着「双击起飞」也不理，再也飞不起来。"""
        for how in ("点地", "传送、半路落地", "老的下探"):
            with self.subTest(how):
                task = self.summon("提升高度 降低高度", "双击空格起飞", "提升高度 降低高度")
                self.assertTrue(task._fly_only)                                  # 先当它只能飞：老的下探靠这个认落地
                with patch("time.sleep"):
                    self.assertTrue(KiboRouteTask._leave_ground(task) if how == "点地" else
                                    task._takeoff_if_landed(self.spot(), now=10, confirmed=how == "老的下探"))
                self.assertEqual(["space", "space"], [c.args[0] for c in task.send_key.call_args_list])
                self.assertEqual((2, False), (task._flight.grounded, task._fly_only))
                task.log_info.assert_any_call("当前坐骑能跑能飞")

    def test_what_was_seen_on_the_ground_is_not_forgotten_when_summoned_again(self):
        self.assertIs(self.summon("提升高度 降低高度", _fly_only=False)._fly_only, False)

    def test_a_mount_that_really_only_flies_is_never_tapped(self):
        """老的下探靠速度读数归零、画面停住认落地：只能飞的坐骑到了地面也还在飞，右下照样写着「提升高度」。
        这时双击只是白按两下，账上却多出十米。"""
        task = self.summon(*["提升高度 降低高度"] * 2)
        height = task._flight.height
        self.assertFalse(task._takeoff_if_landed(self.spot(), now=10, confirmed=True))
        task.send_key.assert_not_called()
        self.assertEqual((height, 1), (task._flight.height, task._flight.grounded))

    def test_in_the_air_the_hint_is_looked_at_less_often(self):
        """认字要花时间，飞着的时候少看：先当只能飞的隔 5 秒，别的隔 1.5 秒；亲眼认出来是人挂在下面的，从来不落地，一眼也不看。"""
        hangs = SimpleNamespace(sure=True, kind=HANG)
        for known, rates, looks, check in ((True, None, 1, 15.), (True, SimpleNamespace(sure=False, kind=HANG), 1, 15.), (True, SimpleNamespace(sure=True, kind=FIXED), 1, 15.),
                                           (True, hangs, 0, 0), (None, hangs, 0, 0), (None, None, 1, 11.5), (False, hangs, 1, 11.5)):
            with self.subTest(known=known, rates=rates):
                task = self.make(["提升高度 降低高度"])
                task._fly_only, task._flight_rates = known, rates
                with patch("time.monotonic", return_value=10.):
                    self.assertFalse(task._takeoff_if_landed(self.spot(), now=10.))
                self.assertEqual((looks, check), (task.ocr.call_count, task._landed_check))

    def test_no_action_in_air(self):
        task = self.make(["唤回奇波Z"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        task.send_key.assert_not_called()
        self.assertEqual(task._flight.height, 40.)

    def test_summoning_again_after_a_failed_takeoff_is_booked_too(self):
        """起飞不成、重新长按空格召唤：坐骑出来以后空格还按着，人一样被带高十米，高度账要知道。"""
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        task.config, task._summon_held = {"长按空格时长(秒)": 1.2}, None
        task._tap.side_effect = lambda key, seconds: seconds
        for _ in range(3):
            self.assertIsNone(task._summon_held)
            task._landed_check = 0
            task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10)
        self.assertEqual(1.5, task._summon_held)

    def test_a_double_tap_lifts_her_too(self):
        """能跑能飞的坐骑传送后落在地上，双击起飞会跃起一截：两只标定过，都和按住上升 1.2 秒一样高。没飞起来的不算。"""
        task = self.make(["双击空格起飞", "双击空格起飞", "双击空格起飞", "下降"])
        task._summon_held = None
        self.assertFalse(task._takeoff_if_landed(self.spot(), now=10))
        self.assertIsNone(task._summon_held)
        task._landed_check = 0
        self.assertTrue(task._takeoff_if_landed(self.spot(), now=20))
        self.assertAlmostEqual(6.6, summon_rise(FIXED, task._summon_held))

    def test_the_lift_is_remembered_until_the_takeoff_shows(self):
        """右下的提示、骑乘状态都慢一两秒：按完当拍认不出来，下一拍才认出飞起来了，带高的那一截照样要记。又落回地上的不算。"""
        task = self.make(["双击空格起飞", "双击空格起飞", "下降"])
        task._summon_held = None
        self.assertFalse(task._takeoff_if_landed(self.spot(), now=10))
        task._landed_check = 0
        self.assertTrue(task._takeoff_if_landed(self.spot(), now=20))
        self.assertAlmostEqual(6.6, summon_rise(FIXED, task._summon_held))
        again = self.make(["双击空格起飞"] * 6 + ["下降"])                       # 双击两次不成，重新召唤那次也晚一拍才认出来
        again.config, again._summon_held = {"长按空格时长(秒)": 1.2}, None
        again._tap.side_effect = lambda key, seconds: seconds
        for _ in range(4):
            again._landed_check = 0
            done = again._takeoff_if_landed(SimpleNamespace(mounted=True), now=10)
        self.assertTrue(done)
        self.assertEqual(1.5, again._summon_held)

    def test_dismount_and_long_press_after_two_failed_double_taps(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        task.config = {"长按空格时长(秒)": 1.2}
        for attempt in range(3):
            task._landed_check = 0
            self.assertEqual(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10), attempt == 2)
            self.assertEqual(task._flight.grounded, int(attempt == 2))
        task._hold_forward.assert_called_with(False)
        self.assertEqual([c.args for c in task._tap.call_args_list], [("t", 0.08), ("s", 1.0), ("space", 1.5)])
        self.assertEqual(task.send_key.call_count, 4)

    def test_takeoff_holds_position_and_rejects_reentry(self):
        task = self.make(["双击空格起飞", "下降"])
        task._holding = True
        sample = SimpleNamespace(mounted=True)
        task.sleep.side_effect = lambda _: self.assertFalse(task._takeoff_if_landed(sample))
        task._level_camera.side_effect = lambda: task._hold_forward.assert_called_with(False)
        self.assertTrue(task._takeoff_if_landed(sample))
        task._hold_forward.assert_called_with(True)
        self.assertEqual(task._flight.grounded, 1)

    def test_throttled_and_needs_mount(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=False), now=10))
        task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10)
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=11))
        self.assertEqual(task.ocr.call_count, 2)


if __name__ == "__main__":
    unittest.main()
