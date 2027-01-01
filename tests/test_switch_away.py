"""用自己的桌面跑，传送做到一半切出去：等人回来从头再传，不算失败，也不拿切出去以前认出来的位置接着点。"""
import threading
import types
import unittest
from unittest import mock

import numpy as np

import src.kibo.map_service  # noqa: F401  把 bsm 的位置加进搜索路径
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask, LaunchPaused
from tests.test_standing import DeskBench

W, H, PIN = 200, 100, (2000, 2000)
WORLD, MAP, PANEL, LOADING, MENU = "大世界", "大地图", "传送面板", "加载", "主菜单"


class Game:
    """一个会动的游戏：按键、点击真的换画面，看画面、认字都要花时间。用户什么时候切走、走开多久，由 trips 定。
    游戏不在前面的时候，框架一声不吭地不发按键，要画面就一直等到他回来。"""
    LOAD_S = 6.

    def __init__(self, trips=(), moves=0, closes=False, stops=()):
        self.stops, self.task = list(stops), None            # 游戏一直在前面，他在小窗上点了暂停，过一阵再点继续
        self.now, self.screen, self.shift, self.loaded = 0., WORLD, 0, 0.
        self.trips, self.moves, self.closes, self.back = list(trips), moves, closes, 0
        self.at, self.wrong, self.lost, self.watchers, self.front = (1800, 2000), [], [], [], True

    def spend(self, seconds):
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now += min(.05, end - self.now)
            if self.screen == LOADING and self.now >= self.loaded:
                self.screen, self.at = WORLD, (2010, 2000)
            if self.task is not None and self.stops:
                still = any(start <= self.now < start + long for start, long in self.stops)
                if self.task._paused and not still and self.screen in (MAP, PANEL):                # 停着的时候碰过地图
                    self.shift, self.screen = self.shift + self.moves, WORLD if self.closes else MAP
                self.task._paused = still
            front = not any(start <= self.now < start + long for start, long in self.trips)
            if front != self.front:
                self.front = front
                for one in list(self.watchers):
                    one.on_visible(front)
                if front:                                    # 他回来的时候碰过地图
                    self.back += 1
                    if self.screen in (MAP, PANEL):
                        self.shift += self.moves
                        self.screen = WORLD if self.closes else MAP
        self.now = end

    def frame(self):
        self.spend(.03)
        while not self.front:
            self.spend(.1)
        image = np.zeros((H, W, 3), np.uint8)
        if self.screen in (WORLD, MENU):
            image[:] = 90 if self.screen == WORLD else 120
        elif self.screen != LOADING:
            image[:] = 60
            image[0, :2, 0] = divmod(1000 + self.shift, 256)
            if self.screen == PANEL:
                image[:, 150:] = 235
                image[91:95, 156:192] = 50
        return image

    def key(self, key, **_):
        if self.stops and self.task._paused:
            self.wrong.append(f"暂停着按了 {key}")
        if not self.front:
            return self.lost.append(key)
        if key == "m":
            self.screen = {WORLD: MAP, MAP: WORLD, PANEL: MAP}.get(self.screen, self.screen)
        elif key == "esc":
            self.screen = {WORLD: MENU, MAP: WORLD, PANEL: MAP, MENU: WORLD}.get(self.screen, self.screen)
            if self.screen == MENU:
                self.wrong.append("在大世界里按了 Esc")

    def click(self, x, y, after_sleep=0, **_):
        if self.stops and self.task._paused:
            self.wrong.append("暂停着点了一下")
        if not self.front:
            self.lost.append((x, y))
        elif self.screen == PANEL and abs(x - .871) < .01 and abs(y - .926) < .01:
            self.screen, self.loaded = LOADING, self.now + self.LOAD_S
        elif self.screen == MAP and abs(x * W - (W / 2 + self.shift)) < 3 and abs(y - .5) < .03:
            self.screen = PANEL
        else:
            self.wrong.append((self.screen, round(x, 2), round(y, 2), self.shift))

    def drag(self, x, y, right, bottom, **_):
        self.spend(.7)
        if self.front and self.screen == MAP:
            self.shift += round((right - x) * W)

    def read(self, x, *_, frame=None, **__):
        self.spend(.2)
        if x == 0 and frame is not None and frame[50, 50, 0] == 60:
            return [types.SimpleNamespace(name="冒险地图")]
        return [types.SimpleNamespace(name="测试节点")] if x == .77 else []

    def register(self, frame, *_):
        self.spend(1.)
        return 1, (PIN[0] - (int(frame[0, 0, 0]) * 256 + int(frame[0, 1, 0]) - 1000), PIN[1]), .8

    def state(self):
        here = self.screen == WORLD
        return types.SimpleNamespace(located=here, region="xysg" if here else None, x=self.at[0], y=self.at[1], m_per_px=1, mounted=False)


class SwitchAwayTests(unittest.TestCase):
    def setUp(self):
        clock = types.SimpleNamespace(monotonic=lambda: self.game.now, sleep=lambda seconds: self.game.spend(seconds))
        point = types.SimpleNamespace(x=PIN[0], y=PIN[1], region="xysg", category="transfer", sub="transfer", name="测试节点")
        for patch in (mock.patch.object(module, "time", clock), mock.patch("apmap.bsm.mapdata.MapData"),
                      mock.patch("src.kibo.susu.load", return_value=types.SimpleNamespace(points=[point])),
                      mock.patch("src.kibo.teleport.register", lambda *a: self.game.register(*a)),
                      mock.patch("bsm.calibrate.detect_minimap", lambda frame: (1, 2, 3) if frame[50, 50, 0] == 90 else None)):
            self.enterContext(patch)

    def task(self, game):
        self.game, task = game, KiboRouteTask.__new__(KiboRouteTask)
        game.task, task._paused = task, False
        window = types.SimpleNamespace(is_foreground=lambda: game.front, visible_monitors=game.watchers)
        task._executor = types.SimpleNamespace(device_manager=types.SimpleNamespace(hwnd_window=window),
                                               reset_scene=lambda **_: None, check_enabled=lambda **_: None)
        task.config, task._took_over, task._ai_on, task._holding, task._pressed = {"前进键": "w"}, True, False, False, set()
        task._transfer_pending, task._box_next, task._transfer_failures = False, float("inf"), 0
        task.log_info = task._diagnostic = task._feedback = task._mark_teleport_ground = task._camera_reset = mock.Mock()
        task.send_key, task.click, task.swipe_relative, task.next_frame, task.ocr, task.logger = game.key, game.click, game.drag, game.frame, game.read, mock.Mock()
        task._world_hud = lambda frame: frame is not None and frame[50, 50, 0] == 90
        task._transfer_window = types.SimpleNamespace(name="段首", failures=0)
        return task

    def go(self, *trips, **more):
        game = Game(trips, **more)
        task, route = self.task(game), types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)])

        def state():
            task._require_front()
            return game.state()
        self.assertTrue(task._transfer(route, state, force=True))
        self.assertEqual((0, 0), (task._transfer_failures, task._transfer_window.failures))
        self.assertEqual([], game.wrong)
        self.assertEqual((WORLD, (2010, 2000)), (game.screen, game.at))
        self.assertEqual([], game.watchers, "传完了就不用框架再叫了")
        return game

    def test_nobody_leaves(self):
        self.assertLess(self.go().now, 20)

    def test_whenever_he_leaves_it_starts_over_and_never_clicks_an_old_spot(self):
        """什么时候切走都一样，正认着字、配着地图也一样。他回来时地图挪了一截，照旧位置点就点空了。"""
        for tenth in range(0, 170, 3):
            for moves, closes in ((30, False), (0, True)):
                with self.subTest(at=tenth / 10, closes=closes):
                    self.go((tenth / 10, 2.), moves=moves, closes=closes)

    def test_away_and_back_while_it_was_reading_the_map(self):
        """配一次地图要一秒，他就在这一秒里切走又回来：等到要点的时候，游戏已经好好地在前面了。"""
        for tenth in range(0, 120, 2):
            with self.subTest(at=tenth / 10):
                self.go((tenth / 10, .6), moves=30)

    def test_paused_half_way(self):
        """传送做到一半点了暂停，他自己挪了地图、关了地图，再点继续：停着的时候一下都不按，继续以后从头再传。"""
        for tenth in range(0, 170, 5):
            for moves, closes in ((30, False), (0, True)):
                with self.subTest(at=tenth / 10, closes=closes):
                    self.go(moves=moves, closes=closes, stops=((tenth / 10, 200.),))

    def test_twice_in_one_trip(self):
        for second in (4., 7., 12.):
            with self.subTest(second):
                self.assertEqual(2, self.go((2., 2.), (4. + second, 3.), moves=20).back)

    def test_a_long_break_while_it_loads_is_not_a_timeout(self):
        """点了「传送」就去回消息，三分钟才回来：人早到了，接着往下做，不用再传一次。"""
        game = Game()
        task = self.task(game)
        real, pressed = game.click, []

        def click(x, y, **more):
            real(x, y, **more)
            if game.screen == LOADING:
                pressed.append(game.now)
                game.trips = [(game.now + 2., 170.)]
        task.click = click
        route = types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)])
        self.assertTrue(task._transfer(route, game.state, force=True))
        self.assertEqual((1, 0), (len(pressed), task._transfer_failures))

    def test_a_program_that_keeps_stealing_the_focus_does_not_go_on_for_ever(self):
        game = Game([(n * 3., 1.) for n in range(400)])
        task = self.task(game)
        route = types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)])
        with self.assertRaisesRegex(RuntimeError, "切出去过"):
            task._transfer(route, game.state, force=True)
        self.assertLess(game.now, 300)

    def test_no_drag_and_no_scroll_on_another_window(self):
        """要拖、要滚的地方盖着别的程序：不拖不滚，说清是谁。用的是真的 swipe_relative、scroll_relative。"""
        for shift in (90, 400):                  # 差半屏的拖，差两屏的先滚一格
            game = Game()
            game.shift = shift
            task = self.task(game)
            del task.swipe_relative
            mouse = task._executor.interaction = mock.Mock()
            task._executor.method, task._executor.nullable_frame = types.SimpleNamespace(width=W, height=H), lambda: None
            route = types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)])
            with self.subTest(shift), mock.patch("src.kibo.pc_look.covering", return_value="player.exe"), self.assertRaisesRegex(RuntimeError, "player.exe"):
                task._transfer(route, game.state, force=True)
            self.assertEqual([], mouse.mock_calls)

    def covered(self, back=2., **more):
        """真的 click。要点「传送」的时候，右下角正好盖着一个小窗：过一秒他切过去关掉它，再切回来。back 是空的就一直盖着。"""
        game = Game(**more)
        task, asked, real = self.task(game), [], game.click
        del task.click
        task._mark_teleport_ground = mock.Mock()
        task._executor.method, task._executor.nullable_frame = types.SimpleNamespace(width=W, height=H), lambda: None
        task._executor.interaction = types.SimpleNamespace(click=lambda x, y, **_: real(x / W, y / H))

        def covering(window, x, y):
            if y < 85 or asked and back and game.now > asked[0] + 1.:
                return ""
            if not asked:
                asked.append(game.now)
                game.trips = [(game.now + 1., back)] if back else []
            return "QQ.exe"
        self.enterContext(mock.patch("src.kibo.pc_look.covering", covering))
        return game, task, types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)])

    def test_the_last_button_was_covered_and_he_went_to_close_it(self):
        """「传送」还没点下去，不能当成点过了：关了地图的，照旧位置会点在大世界里，还以为传到了；收了面板的，会对着地图干等一分半。"""
        for moves, closes in ((30, False), (0, True)):
            with self.subTest(closes=closes):
                game, task, route = self.covered(moves=moves, closes=closes)
                self.assertTrue(task._transfer(route, game.state, force=True))
                self.assertEqual(([], WORLD, (2010, 2000), 0), (game.wrong, game.screen, game.at, task._transfer_failures))
                self.assertLess(game.now, 40)

    def test_a_button_that_stays_covered_was_never_pressed(self):
        """一直盖着：人还在原处，可能正悬着，高度不能清成站在地上；地图要收起来。"""
        game, task, route = self.covered(back=None)
        with self.assertRaisesRegex(RuntimeError, "QQ.exe"):
            task._transfer(route, game.state, force=True)
        task._mark_teleport_ground.assert_not_called()
        self.assertEqual((WORLD, [], False), (game.screen, game.wrong, task._transfer_pending))

    def test_a_click_that_was_called_off_is_not_a_teleport(self):
        """按下去以前弹出了月卡，click 回了假：没有点，面板还在就再点一次。"""
        game = Game()
        task, tries, real = self.task(game), [], game.click

        def click(x, y, **more):
            if abs(y - .926) < .01 and not tries:
                tries.append(task._leaves.map)
                return False
            return real(x, y, **more)
        task.click = click
        self.assertTrue(task._transfer(types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)]), game.state, force=True))
        self.assertIsNotNone(tries[0], "点下去以前就当成地图关了，这时切出去的没人再拦")
        self.assertEqual([], game.wrong)

    def test_the_helper_breaks_in_the_middle_of_that_click(self):
        """后台桌面：助手断在点「传送」那一下里，点没点下去说不准。当成点过了，旧高度不能再用。"""
        game = Game()
        task, real = self.task(game), game.click
        task._mark_teleport_ground = mock.Mock()

        def click(x, y, **more):
            real(x, y, **more)
            if abs(y - .926) < .01:
                raise RuntimeError("助手断了")
            task._child = mock.Mock()
        task.click = click
        with mock.patch.object(KiboRouteTask, "_helpers_back", lambda task, ask=False: False), self.assertRaisesRegex(RuntimeError, "助手断了"):
            task._teleport_to_start(types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)]), game.state, force=True)
        task._mark_teleport_ground.assert_called_once_with()
        self.assertTrue(task._transfer_pending)

    def test_a_real_failure_is_still_a_failure(self):
        game = Game()
        task = self.task(game)
        game.register = lambda *_: None
        read = task.ocr
        task.ocr = lambda x, *rest, **more: [types.SimpleNamespace(name="新芽山谷")] if x == .35 else read(x, *rest, **more)        # 标题写着就是这张图，换也没用
        with mock.patch("src.kibo.teleport.register_global", return_value=None), self.assertRaisesRegex(RuntimeError, "配准失败"):
            task._transfer(types.SimpleNamespace(region="xysg", waypoints=[types.SimpleNamespace(x=2000, y=2000)]), game.state, force=True)
        self.assertEqual(1, task._transfer_failures)


class RequireFrontTests(unittest.TestCase):
    def task(self, front, **more):
        task = KiboRouteTask.__new__(KiboRouteTask)
        looks = iter(front)
        vars(task).update(dict(config={"前进键": "w"}, _holding=False, _pressed=set(), _took_over=True, _ai_on=False, log_info=mock.Mock(),
                               _game_front=lambda: next(looks, True), _force_release=mock.Mock(), _executor=mock.Mock()) | more)
        return task

    def test_waits_for_him_and_says_so(self):
        with mock.patch("time.sleep"):
            self.assertFalse(self.task([True])._require_front())
            self.assertTrue(self.task([False, False, True])._require_front(), "等过的要说一声，叫的人才知道先前看到的不算数了")

    def test_before_it_took_over_it_still_refuses(self):
        with self.assertRaisesRegex(RuntimeError, "切到前台"):
            self.task([False], _took_over=False)._require_front()

    def test_every_key_is_let_go_not_only_up_and_down(self):
        """按着 T 看轮盘时切出去：不松的话，T 一直按在他正用的程序里。"""
        with mock.patch("time.sleep"):
            task = self.task([False, True])
            task._pressed = {"t", "space"}
            task._wait_front()
        self.assertEqual({"t", "space"}, {call.args[0] for call in task._force_release.call_args_list})
        self.assertIsNotNone(task._tap_interrupted)

    def test_no_escape_is_pressed_on_what_it_saw_before(self):
        """看见地图开着，正要按 Esc 时他切走了，回来已经自己关了地图：再按就把主菜单打开了。"""
        shown = iter([True, False])
        with mock.patch("time.sleep"):
            task = self.task([False, True])
            task._map_title_visible, task.send_key = lambda: next(shown), mock.Mock()
            task._close_map_ui()
        task.send_key.assert_not_called()


class HandsOffTests(DeskBench):
    """借 AI 出口的那几下、停下来问他的时候。框架是真的：游戏不在最前面，它就一直睡。"""

    def setUp(self):
        super().setUp()
        self.window.bring_to_front = mock.Mock(side_effect=AssertionError("把游戏拽到他正用的窗口上面了"))
        self.task._refresh_guard = mock.Mock()

    def test_a_picture_for_the_guarded_door_lets_go_and_waits(self):
        """_execute、打群落平常那一眼都从 _new_frame 要画面：以前直接叫框架，一直睡到他回来，键没松。"""
        self.executor._frame, self.shot_at = None, self.clock.now
        self.executor.device_manager.capture_method.get_frame = lambda busy_wait=0: np.ones((9, 16, 3), np.uint8) if self.clock.now - self.shot_at > 1 else None
        self.front, self.task._holding, begun = False, True, self.clock.now
        self.at(40., front=True)
        self.assertIsNotNone(self.task._new_frame(.6))
        self.assertGreater(self.clock.now - begun, 39)
        self.task._force_release.assert_any_call("w")
        self.executor.device_manager.capture_method.get_frame = lambda busy_wait=0: None
        begun = self.clock.now
        self.assertIsNone(self.task._new_frame(.6))
        self.assertLess(self.clock.now - begun, 2, "没有新画面就是 None，不接着等")

    def test_it_never_pulls_the_game_over_his_window(self):
        self.front = False
        with self.assertRaisesRegex(ValueError, "未在前台"):
            self.task._front()
        self.front = True
        self.task._front()
        self.task.hwnd.bring_to_front.assert_not_called()
        self.task._took_over, self.front = False, False           # 开跑接管以前，许切过来一次
        self.window.bring_to_front = mock.Mock(side_effect=lambda: setattr(self, "front", True))
        with mock.patch("src.tasks.AIControlTask.time.sleep"):
            self.task._front()
        self.window.bring_to_front.assert_called_once_with()

    def test_a_side_thread_never_waits_for_him(self):
        """认付费的字、看门狗都在旁线：进来等的话，等完还会按键。"""
        self.front = False
        self.task._wait_front = mock.Mock(side_effect=AssertionError("旁线不许等"))
        got = []
        for ask in (self.task._see_front, lambda: self.task.ocr(frame="一张")):
            one = threading.Thread(target=lambda: got.append(ask()))
            one.start()
            one.join(5)
        self.assertEqual([False, ["一张"]], got)

    def asking(self, phase):
        self.task.hunt = types.SimpleNamespace(phase=phase)
        self.task._stall = mock.Mock(fired=False, stopped=False)

    def test_while_it_asks_him_he_may_stay_away_as_long_as_he_likes(self):
        """问着他、停着等他：切走四分钟也照样往下转，不等、不按键、不看月卡（那要画面）。"""
        for phase in ("ask", "paused"):
            self.asking(phase)
            self.front, begun, sent = False, self.clock.now, len(self.let_go)
            self.lines.clear(), self.task._refresh_guard.reset_mock(), self.task._force_release.reset_mock(), self.task.send_key_down.reset_mock()
            for _ in range(240):
                self.assertTrue(self.task.sleep(1.))
            with self.subTest(phase):
                self.assertAlmostEqual(240, self.clock.now - begun, delta=15)
                self.assertEqual([], self.lines, "首页要一直写着那一问，不能换成「你切出来了」")
                self.task._refresh_guard.assert_not_called(), self.task._force_release.assert_not_called(), self.task.send_key_down.assert_not_called()
                self.assertEqual(sent, len(self.let_go))
                self.task._stall.stopped = True
                with self.assertRaises(LaunchPaused):
                    self.task.sleep(1.)                          # 停了照样听得见
            self.clock.now, self.front = 100., True

    def test_stopped_from_another_window_while_paused(self):
        """暂停着、人在浏览器里按了停止键：这时候要收尾，得等他切回来。等也只等 3 分钟，看门狗要照数，不然永远停不下来。"""
        for still, counted in ((True, False), (False, True)):
            self.asking("paused")
            self.task.hunt.still = still
            self.front = False
            self.at(20., front=True)
            self.task._require_front()
            self.assertEqual(counted, not self.task._stall.beat.called)

    def test_a_window_half_off_the_screen_is_waited_for_before_a_key(self):
        """窗口有一截出了屏幕：游戏还在最前面，软件却被框架停着。按键以前也要等，不然一件事一秒里就白白重来五回。问着他的时候照旧不等。"""
        self.out(0., 30., front=True)
        self.clock.sleep(.1)
        begun = self.clock.now
        self.assertTrue(self.task._require_front())
        self.assertGreater(self.clock.now - begun, 29)
        self.assertFalse(self.executor.paused)
        self.asking("ask")
        self.out(0., 30., front=True)
        self.clock.sleep(.1)
        begun = self.clock.now
        self.task.sleep(1.)
        self.assertLess(self.clock.now - begun, 2)
        self.task._refresh_guard.assert_not_called()

    def test_at_any_other_time_it_waits_and_says_so(self):
        self.asking("fight")
        self.front = False
        self.at(30., front=True)
        self.task.sleep(1.)
        self.assertTrue(self.lines[0].startswith("游戏不在前台："))
        self.task._stall.beat.assert_not_called()                # 看门狗照数，满三分钟照停
        self.asking("ask")                                       # 要按键的那一步自己走到了等的地方：问着他的，看门狗不数
        self.front = False
        self.at(30., front=True)
        self.task._require_front()
        self.assertTrue(self.task._stall.beat.called)

    def test_a_key_that_changes_the_game_is_not_pressed_after_he_came_back(self):
        """捡起来、关掉奖励的那一下：等过他回来的，前面看清的都不作数，不按。"""
        self.task._execute = mock.Mock(return_value=("完成", {}))
        self.front = False
        self.at(5., front=True)
        with self.assertRaisesRegex(ValueError, "切出去过，没有按"):
            self.task._guarded_key("f")
        self.task._execute.assert_not_called()
        self.assertEqual(("完成", {}), self.task._guarded_key("f"))

    def test_three_minutes_away_names_the_right_button(self):
        for hunt, said in ((None, "「开始跑图」"), (types.SimpleNamespace(phase="fight"), "「开始打」")):
            task = self.task
            task.hunt, task._took_over, self.front, task._recorder = hunt, True, False, None
            task._stall = mock.Mock(reason="", wait_stopped=lambda seconds: True)
            task.disable, task.info_set, task.notification, task._jot = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
            with self.subTest(said), mock.patch.object(KiboRouteTask, "_jot", mock.Mock()):
                task._on_stall(180.)
                text = task.notification.call_args.args[0]
                self.assertIn("你切出去满 3 分钟了", text)
                self.assertIn(said, text)


if __name__ == "__main__":
    unittest.main()
