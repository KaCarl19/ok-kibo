import json
import runpy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.apmap_client import MapState
from src.kibo.planner import shorten_segment
from src.kibo.route import FlightHeight, MOUNT_FAILED, Navigator, Route, Stuck, Waypoint
from src.kibo.servers import Proof


from src.kibo.terrain import Terrain

flat_grid = Terrain(np.zeros((1, 1), dtype=int), np.zeros((1, 1), dtype=bool))


class CruiseTests(unittest.TestCase):
    def test_ground_and_integrated_keys(self):
        flight = FlightHeight(up=10, down=5)
        flight.ground(1)
        flight.integrate(4)
        flight.integrate(1.2)
        self.assertEqual(flight.height, 52)
        pulse = flight.correction()
        self.assertLess(pulse, 0)
        flight.integrate(pulse)
        self.assertEqual(flight.height, 42)
        flight.ground(3)
        self.assertEqual(flight.height, 36)
        flight.ground(255)
        while (pulse := flight.correction(rise=3)) > 0:
            flight.integrate(pulse)
        self.assertEqual(flight.height, 75)
        self.assertEqual(flight.correction(rise=3), 0)

    def test_high_cruise_sends_down_then_stops_inside_band(self):
        t = [0.]
        downs = []
        import time
        flight = FlightHeight(height=56)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            downs.append(seconds)
            sleep(seconds)
            return seconds
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=self.fail)
        nav.lookahead = lambda _: flat_grid
        nav._height_trusted = lambda: True  # 有近期可信锚点才会下降
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertTrue(downs)
        self.assertTrue(all(pulse == .75 for pulse in downs))
        self.assertAlmostEqual(flight.height,50)

    def test_untrusted_height_never_descends(self):
        t = [0.]
        flight = FlightHeight(height=56)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=lambda s: self.fail("不该下降"), climb=self.fail)
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))

    def test_leveled_camera_allows_descent_without_anchor(self):
        # 2026-12-08：视角放平后估计高度可用，谷地上空要能降下来（主人「飞的太高」「完全不敢下降」）
        t, calls = [0.], []
        flight = FlightHeight(height=90)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            calls.append(seconds)
            return seconds
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=lambda s: None)
        nav.lookahead = lambda _: flat_grid
        nav.camera_level = lambda: True
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertTrue(calls)

    def test_periodic_ground_probe_descends_then_resets(self):
        # 2026-12-08：估计高度在谷地上空严重偏低，定期按住下降直到落地；水面不出落地提示时超时归零
        t, calls = [0.], []
        flight = FlightHeight(height=50, target=50)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*1.5, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            calls.append(seconds); t[0] += seconds
            return seconds
        climbs = []
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=climbs.append)
        nav.probe_period, nav.probe_max = 5., 6.
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertIn(15 / flight.up, climbs)
        self.assertTrue(calls)
        self.assertLessEqual(max(calls), nav.tick)

    def test_interrupted_probe_retries_after_half_period(self):
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        nav.probe_start, nav.probe_period = 5., 40.
        nav._cancel_probe(12.)
        self.assertIsNone(nav.probe_start)
        self.assertEqual(nav.last_ground + nav.probe_period, 32.)
        nav._cancel_probe(18.)
        self.assertEqual(nav.last_ground + nav.probe_period, 32.)

    def test_ground_change_during_descent_skips_integration(self):
        flight = FlightHeight(height=20)
        def descend(seconds):
            flight.grounded += 1
            return seconds
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock(),
                        flight=flight, descend=descend)
        nav._descend(.3)
        self.assertEqual(flight.height, 20)

    def test_ground_trust_requires_original_level_and_valid_fix(self):
        flight = FlightHeight(height=12, ground_time=8)
        flight.record_ground_level(True, 2)
        self.assertEqual(flight.observed_height(9, True, 2), 12)
        self.assertIsNone(flight.observed_height(9, False, 2))
        flight.ground(3)  # 相差一层：高度已按层修正，仍可信
        self.assertEqual(flight.observed_height(9, True, 3), flight.height)
        flight.ground(4)  # v6：上坡（地面更高）仍可信
        self.assertIsNotNone(flight.observed_height(9, True, 4))
        self.assertIsNone(flight.observed_height(9, True, 0))  # 地面下降超过一层：不可信
        flight.record_ground_level(False, 255)
        # 未审核地形：触地后 25 秒内可信，之后不可信
        self.assertEqual(flight.observed_height(9, True, 255), flight.height)
        self.assertIsNone(flight.observed_height(40, True, 255))
        self.assertIsNone(flight.observed_height(9, False, 255))

    def test_portrait_of_ridge_uses_highest_level_once(self):
        from src.kibo.terrain import Terrain
        levels = np.array([[1,3,1,3]], dtype=np.uint8)
        terrain = Terrain(levels, np.zeros_like(levels, dtype=bool))
        self.assertEqual(terrain.ahead((0,0),(12,0)),(False,2))

    def test_distance_anchor_needs_two_unambiguous_observations(self):
        flight = FlightHeight(height=50)
        def observe(points):
            flight.correct_marker(50,(0,0),1,points,lambda x,y: 1)
        observe([(30,0),(35,0)])
        self.assertEqual(flight.height,50)
        observe([(30,0)])
        self.assertEqual(flight.height,50)
        observe([(30,0)])
        self.assertEqual(flight.height,47)

    def test_frozen_fix_restarts_without_collision_and_resumes(self):
        t = [0.]
        events = []
        def state():
            return MapState("模拟", 0, 0 if t[0] < 6 else -40, 0, 1, True, 1, None, t[0], True)
        nav = Navigator(state, Mock(), Mock(), self.fail,lambda s:t.__setitem__(0,t[0]+s),
                        lambda:t[0],Mock(),on_frozen=lambda:events.append("重启"),takeoff=0,
                        climb=self.fail,route_event=lambda k,*p:events.append(k))
        nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual(events,["重启"])

    def test_three_failed_summons_without_text_enter_narrow(self):
        t=[0.]
        events=[]
        def state():
            return MapState("模拟",0,0,t[0] % 2,1,True,1,None,t[0],False)
        def sleep(s):
            t[0]+=s
        nav=Navigator(state,Mock(),Mock(),self.fail,sleep,lambda:t[0],Mock(),tick=.3,
                      climb=self.fail,reverse=sleep,mount=lambda:MOUNT_FAILED,takeoff=0,
                      on_frozen=self.fail,route_event=lambda k,*p:events.append(k))
        with self.assertRaises(Stuck):
            nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual(events,["L3","narrow"])

    def test_uncross_preserves_start_and_each_waypoint_object(self):
        points=[Waypoint(0,0),Waypoint(3,3,False),Waypoint(0,3),Waypoint(3,0)]
        order=shorten_segment(points,lambda a,b:True)
        self.assertIs(points[0],order[0])
        self.assertCountEqual(order,points)
        self.assertNotEqual(points,order)

    def test_refresh_waits_for_world_default_no_click(self):
        import ok.task.exceptions  # noqa: F401  下面换掉的只是 BaseTask，别的模块要的这几种错先装进来
        with patch.dict("sys.modules",{"ok":SimpleNamespace(BaseTask=object)}):
            guard=runpy.run_path(str(Path("src/tasks/KiboRouteTask.py")))["KiboRouteTask"]._refresh_guard
        ref=np.full((54,96,3),80,np.uint8)
        world=ref+80
        for enabled in (False, True):
            task=SimpleNamespace(_refresh_enabled=True,_refresh_paused=0.,_refresh_next=0.,
                                 _refresh_reference=lambda:ref,_in_navigation=True,_child=None,
                                 _force_release=Mock(),_pressed={"ctrl"},_holding=True,
                                 _game_front=lambda:True,config={"允许处理氪金相关画面":enabled},
                                 _checking_refresh=False,executor=Mock(),click=Mock(),_box_next=float("inf"),
                                 next_frame=Mock(side_effect=[ref,ref,world,world]))
            service=Mock()
            from src.kibo.map_service import MapService
            with patch.object(MapService,"instance",return_value=service), patch("time.sleep"), patch(
                    "bsm.calibrate.detect_minimap",side_effect=lambda f: (1,) if f is world else None):
                guard(task)
            task.click.assert_not_called()
            task._force_release.assert_any_call("ctrl")
            self.assertFalse(task._holding)
            self.assertEqual([c.args[0] for c in service.set_flight_status.call_args_list],
                             ["4 点刷新已暂停，请依次关闭月卡和奖励提示，返回大世界",""])
            self.assertEqual(task.next_frame.call_count, 4)


class DailyCardTests(unittest.TestCase):
    """凌晨 4 点飞着飞着弹出月卡、奖励画面：用户让关的，替他关掉接着飞。时钟、画面、关的那条路都是假的。"""

    def fly_into(self, *seen, on=True, child=True, clicking=False, restore=None, lang="zh-CN", minutes=5, held=None, prepare=False, proof=None):
        """seen：每看一眼是哪一屏，看完了停在最后一个上；_restore_game 关掉它以后是大世界。返回这个任务。
        held：弹出来的时候前进已经按了几秒。prepare：_restore_game 用真的，只把它里面带人回大世界的那一步换成假的。"""
        from src.kibo import game_launcher as launch
        from src.kibo.channel import pages
        from src.kibo.map_service import MapService
        from src.tasks import KiboRouteTask as module
        from tests.test_navigate import SCREENS
        self.now, looks = 1000., list(seen)
        self.world = False
        task = module.KiboRouteTask.__new__(module.KiboRouteTask)

        def sleep(seconds):
            self.now += seconds
            self.flag = vars(task).get("_card_up")
            if self.now > 1000 + 60 * 8:
                self.world = True                                       # 用户自己来关了

        def look_at(_task, frame, boxes):
            return SCREENS[looks.pop(0) if len(looks) > 1 else looks[0]]

        def closing(*_, **more):
            self.now += 20
            if restore is not None:
                raise restore
            self.world = True

        def call(cmd, **more):
            self.sent.append((cmd, more.get("key"), self.world, self.waited))

        def located():
            self.waited = self.world
            return SimpleNamespace(located=True)
        self.sent, self.waited = [], False
        locator = SimpleNamespace(state=located)
        vars(task).update(config={"我已了解键鼠模拟的封号风险": True, launch.MONTHLY: on}, _refresh_enabled=True, _refresh_paused=0., _in_navigation=True,
                          _child=Mock(call=call) if child else None, _box_next=float("inf"), _pressed=set(), _holding=held is not None, _forward_since=1000. - (held or 0), _game_lang=lang, _server_proof=proof, _monthly_ref=None,
                          _executor=Mock(), logger=Mock(), log_info=Mock(), info_set=Mock(), ocr=Mock(return_value=()), _route_locator=locator, _force_release=Mock(),
                          _stall=Mock(fired=False, stopped=False), _restore_game=Mock(side_effect=closing), _map_title_visible=Mock(return_value=False),
                          next_frame=lambda: np.full((90, 160, 3), 160 if self.world else 40, np.uint8))
        if prepare:
            del task._restore_game
            task._prepare_game = Mock(side_effect=closing)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=sleep, perf_counter=lambda: self.now, time=lambda: self.now)
        with patch.object(module, "time", clock), patch.object(module, "datetime", SimpleNamespace(now=lambda zone: SimpleNamespace(hour=4, minute=minutes))), \
                patch.object(MapService, "instance", return_value=Mock()), patch("src.tasks.AIControlTask.look_at", look_at), \
                patch("bsm.calibrate.detect_minimap", side_effect=lambda frame: (1,) if self.world else None):
            self.assertTrue(task._refresh_guard(clicking=clicking))
        return task

    def test_the_daily_card_is_closed_when_the_user_said_so(self):
        for seen in (("reward",), ("monthly_card",), ("monthly_card", "reward"), ("world_walk", "reward", "loading", "reward", "reward")):
            with self.subTest(seen):
                task = self.fly_into(*seen)
                task._restore_game.assert_called_once_with()
                self.assertLess(self.now, 1060)
                self.assertEqual((True, False), (self.flag, task._card_up), "停下来时靠它知道说什么")
                self.assertAlmostEqual(self.now - 1000, task._refresh_paused, places=6, msg="等的时间只算一遍")

    def test_the_game_does_not_keep_running_forward_by_itself(self):
        """前进按满三秒，游戏就自己往前走，松开也不停，要再点一下。画面一关坐骑会没人管着直飞：回到大世界先点那一下，再等定位。"""
        from src.kibo.game_launcher import LaunchPaused
        for name, held, more, taps in (("按了很久", 100., {}, 1), ("刚按下", 1., {}, 0), ("没按着", None, {}, 0),
                                       ("没关成", 100., dict(restore=LaunchPaused("遇到氪金画面")), 0)):
            with self.subTest(name):
                task = self.fly_into("reward", held=held, prepare=True, **more)
                task._prepare_game.assert_called_once()
                self.assertEqual("release_all", self.sent[0][0])
                self.assertEqual([("tap", "w", True, False)] * taps, [one for one in self.sent if one[0] != "release_all"])
                self.assertFalse(task._holding)
                self.assertAlmostEqual(self.now - 1000, task._refresh_paused, places=6)

    def test_not_sure_or_not_asked_only_waits(self):
        for name, seen, more in (("只有一眼像", ("reward", "loading", "reward", "loading"), {}), ("认不出", ("unknown",), {}), ("氪金画面", ("paid",), {}),
                                 ("开关关着", ("reward",), dict(on=False)), ("自己的桌面", ("reward",), dict(child=False)),
                                 ("正在点大地图", ("reward",), dict(clicking=True)), ("外服", ("reward",), dict(lang="ja")),
                                 ("强制按国服跑的日服", ("reward",), dict(proof=Proof("ja", "试的", True)))):
            with self.subTest(name):
                task = self.fly_into(*seen, **more)
                task._restore_game.assert_not_called()
                self.assertGreater(self.now, 1400, "一直等到用户自己关了")

    def own(self, *walks, on=True, held=None, lent=False):
        """用自己的桌面跑、已经接管过：关的那条路换成假的，一回一个结果。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        walks, self.walked = iter(walks), []

        def go(hands, need):
            self.assertTrue(hands.own)
            self.walked.append(need)
            got = next(walks)
            self.now += 5
            if got is not None:
                raise got
            self.world = True
            return "world_ride"
        real = KiboRouteTask._refresh_guard

        def guard(task, **more):
            task._took_over, task._game_front, task._require_front = True, lambda: True, Mock()
            if lent:
                task._ai_child = None
            return real(task, **more)
        with patch("src.kibo.channel.work.go", go), patch.object(KiboRouteTask, "_refresh_guard", guard):
            return self.fly_into("reward", child=False, on=on, held=held)

    def test_on_his_own_desktop_it_is_closed_too(self):
        task = self.own(None, held=100.)
        self.assertEqual((1, []), (len(self.walked), self.sent), "没有助手可用；也不用再点一下前进")
        task._restore_game.assert_not_called()
        self.assertLess(self.now, 1060)

    def test_on_his_own_desktop_he_switches_away_in_the_middle(self):
        from src.kibo.channel import work
        task = self.own(work.Away(work.AWAY), work.Away(work.AWAY), None)
        self.assertEqual((3, 2), (len(self.walked), task._require_front.call_count))
        self.assertLess(self.now, 1060)

    def test_on_his_own_desktop_it_leaves_it_to_him(self):
        """开关关着的、正借着出口按别的：不关。关不掉的：请他自己关，接着等。"""
        from src.kibo.channel import work
        self.own(on=False)
        self.assertEqual([], self.walked)
        self.own(lent=True)
        self.assertEqual([], self.walked)
        task = self.own(work.Halted("画面上写着「购买」，软件没有碰它。请自己关掉这个画面。"))
        self.assertTrue(any("请自己关掉" in call.args[0] and call.kwargs.get("notify") for call in task.log_info.call_args_list))
        self.assertGreater(self.now, 1400)

    def test_on_his_own_desktop_a_sign_out_still_stops(self):
        from src.kibo.channel.work import SignedOut
        from src.kibo.game_launcher import LaunchPaused
        with self.assertRaises(LaunchPaused):
            self.own(SignedOut("在别的设备上登录了"))

    def test_when_it_cannot_be_closed_the_user_does_it(self):
        from src.kibo.game_launcher import LaunchPaused
        task = self.fly_into("reward", restore=LaunchPaused("遇到氪金画面"))
        task._restore_game.assert_called_once_with()                                   # 这一次弹窗里不再试
        self.assertGreater(self.now, 1400)
        self.assertTrue(any("遇到氪金画面" in call.args[0] and call.kwargs.get("notify") for call in task.log_info.call_args_list))
        task.info_set.assert_called_with("游戏准备", "")                                  # 还在跑，首页不能一直写着那句停下的话

    def test_a_card_left_open_is_not_why_a_later_run_was_stopped(self):
        """没关成的，用户自己关掉接着跑了，过后又自己点了停止。从日志补这一趟时，不能把那句「没关成」当成停下来的缘故。
        号被退出来、要更新的是真停，照写。"""
        from src.kibo import run_index
        from src.kibo.game_launcher import LaunchPaused, SignedOut
        from src.tasks.KiboRouteTask import KiboRouteTask
        for error, on, ended in ((LaunchPaused("遇到氪金画面"), True, ("stopped", "")), (LaunchPaused("遇到氪金画面"), False, ("help", "popup")),
                                 (SignedOut("这个号在别的设备上登录了"), True, ("help", "kicked"))):
            with self.subTest(str(error), on=on), patch("src.kibo.camera.enter_world", side_effect=error), \
                    patch("ok.child_session.win_api.child_session_id"), patch("ok.og"):
                task = KiboRouteTask.__new__(KiboRouteTask)
                vars(task).update(config={"我已了解键鼠模拟的封号风险": True}, _child=Mock(), _executor=Mock(), logger=Mock(), log_info=Mock(), info_set=Mock(),
                                  _pressed=set(), _holding=False)
                try:
                    KiboRouteTask._shut_card(task) if on else KiboRouteTask._restore_game(task)
                except LaunchPaused as got:
                    self.assertIs(error, got)
                said = [call.args[0] for call in task.log_info.call_args_list]
                self.assertTrue(any(str(error) in one for one in said))
                lines = [reason for one in reversed(said) if (reason := run_index._reason(one))]
                self.assertEqual(ended, run_index.ending([*lines, "没跑完（中途停止了）：新芽山谷"]))

    def test_signed_out_and_updates_still_stop(self):
        from src.kibo.game_launcher import SignedOut, UpdateRequired
        for error in (SignedOut("在别的设备上登录了"), UpdateRequired()):
            with self.subTest(error), self.assertRaises(type(error)):
                self.fly_into("reward", restore=error)

    def test_stopped_by_the_watch_says_what_was_left_open(self):
        """4 点 10 分以后还没人关，看门狗停下来：说的是月卡画面没关，不是「没有进展」。"""
        from src.kibo import run_index
        from src.kibo.plain_words import classify
        from src.tasks.KiboRouteTask import KiboRouteTask
        for card, kind in ((True, "card"), (False, "stuck")):
            task = KiboRouteTask.__new__(KiboRouteTask)
            vars(task).update(config={}, _child=None, _stall=SimpleNamespace(reason="任务线程没有响应"), _card_up=card, disable=Mock(), logger=Mock(),
                              info_set=Mock(), notification=Mock())
            task._on_stall(180)
            text, status = task.notification.call_args.args[0], task.info_set.call_args.args[1]
            self.assertEqual((kind, kind), (classify(text), classify(status)))
            self.assertEqual(("help", kind), run_index.ending([text]))


class RecordTests(unittest.TestCase):
    """只写进跑图记录的几样：转镜头、坐骑是哪一类、特殊奇波头一回像真的那时离人多远。"""

    def rows(self, task):
        return [call.kwargs for call in task._recorder.flight.call_args_list]

    def test_only_real_turns_are_written(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = SimpleNamespace(_recorder=Mock())
        for degrees, way in ((4.9, None), (-4.9, None), (np.float32(12.34), None), (-30., [(0, 0), (1, 1)])):
            KiboRouteTask._note_turn(task, SimpleNamespace(_exact_way=way), degrees, 7)
        self.assertEqual([dict(turn=12.3, turn_to=7, turn_way=False), dict(turn=-30., turn_to=7, turn_way=True)], self.rows(task))
        json.dumps(self.rows(task))
        KiboRouteTask._note_turn(SimpleNamespace(_recorder=None), None, 90., None)

    def test_the_turning_really_goes_through_it(self):
        from tests import test_run_summary as full
        with patch("src.tasks.KiboRouteTask.Navigator") as made:
            task, _ = full.SummaryTests().run_two_maps(early=True)
            turn = made.call_args.args[1]
            task._recorder = Mock()                                      # 收尾时关掉了，换一个
            turn(3.), turn(-20.)
        self.assertEqual([-20.], [row["turn"] for row in self.rows(task) if "turn" in row])
        self.assertEqual([24., -160.], [round(call.args[0], 6) for call in task._pixels.call_args_list[-2:]], "转还是照转")

    def test_a_mark_is_written_once_when_it_starts_to_look_real(self):
        from src.tasks import KiboRouteTask as module
        now, marks = [100.], []
        rates = SimpleNamespace(sure=False, model="吊挂")
        task = SimpleNamespace(_recorder=Mock(), _flight_rates=rates, _sight_next=0., _mount_told=False, _likely_told=set())
        store = SimpleNamespace(likely=Mock(side_effect=lambda region: list(marks)), clock=lambda: now[0])
        here = SimpleNamespace(located=True, region="xysg", x=1000., y=1000., m_per_px=.25)
        notes = self.enterContext(patch.object(module.tested, "notes")).return_value          # 不写进这台电脑上真的那份

        def look(sample=here):
            now[0] += 1.
            with patch.object(module, "time", SimpleNamespace(monotonic=lambda: now[0])):
                module.KiboRouteTask._note_sights(task, sample, store)
                module.KiboRouteTask._note_sights(task, sample, store)
        look()
        self.assertEqual(1, store.likely.call_count, "一秒最多问一次")
        self.assertEqual([], self.rows(task))
        marks[:] = [dict(id="甲", x=1207., y=990., last=101., snap=dict(id=5, x=1200., y=1000.)),
                    dict(id="早上的", x=9000., y=1000., last=-9000., snap=dict(id=6, x=9000., y=1000.))]
        rates.sure = True
        look(), look()
        self.assertEqual([dict(mount_kind="吊挂"), dict(kibo_likely="甲", away_m=50)], self.rows(task))
        notes.rode.assert_called_once()
        marks[1]["last"] = now[0]                                        # 早上看到过的，这趟又看到了才记
        look(SimpleNamespace(located=False, region=None, x=None, y=None, m_per_px=None)), look()
        self.assertEqual([dict(kibo_likely="早上的", away_m=2000)], self.rows(task)[2:])

    def test_every_run_writes_its_own(self):
        """真的开跑：飞着的每一拍都会问；上一趟记过的，这一趟重新记。"""
        from tests import test_run_summary as full
        mark = dict(id="甲", x=0., y=0., last=0., snap=dict(id=5, x=0., y=0.))
        rates = SimpleNamespace(sure=True, model="吊挂", level=None, seen=0, starts=0)
        box, got = full.SummaryTests(), []

        def rig(task):
            box.service.kibo_marks = SimpleNamespace(likely=lambda region: [mark], clock=lambda: 0.)
            task._mount_told, task._likely_told, task._sight_next, task._owner_replay = True, {"甲"}, float("inf"), False          # 上一趟留下的

            def walk(*_, **__):
                task._flight_rates, kept, task._recorder = rates, task._recorder, Mock()
                made.call_args.kwargs["on_tick"](SimpleNamespace(located=True, region="xysg", x=0., y=4., m_per_px=.25, mounted=True, heading=0))
                got.append(self.rows(task))
                task._recorder = kept
            task._walk_with_transfers.side_effect = walk
        with patch("src.tasks.KiboRouteTask.Navigator") as made:
            box.run_two_maps(early=True, rig=rig)
        self.assertEqual([[dict(mount_kind="吊挂"), dict(kibo_likely="甲", away_m=1)]], got)
