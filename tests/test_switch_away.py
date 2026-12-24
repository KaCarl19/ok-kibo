"""用自己的桌面跑，传送做到一半切出去：等人回来从头再传，不算失败，也不拿切出去以前认出来的位置接着点。"""
import types
import unittest
from unittest import mock

import numpy as np

import src.kibo.map_service  # noqa: F401  把 bsm 的位置加进搜索路径
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask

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


if __name__ == "__main__":
    unittest.main()
