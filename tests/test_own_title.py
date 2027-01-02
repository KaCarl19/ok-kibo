"""用自己的桌面、开跑时停在标题页：替他点一次「开始旅程」。认不准的、要他自己处理的，一下都不点。"""
import math
import time
import types
import unittest
from unittest import mock

import numpy as np

from src.kibo import kicked
from src.kibo.game_launcher import ENTER
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import Covered, KiboRouteTask
from tests.test_ui_state import Film


def words(*rows):
    return [types.SimpleNamespace(name=name, x=round(x * 1920) - 60, y=round(y * 1080) - 14, width=120, height=28, confidence=.99) for name, x, y in rows]


FOOT = ("AppVer:1.0.0.30", .1, .97), ("适龄提示", .05, .9)
TITLE = words(*FOOT, ("·开始旅程·", .5, .82))
MOVED = words(*FOOT, ("·开始旅程·", .5, .79))
AGAIN = words(*FOOT, ("重新连接", .5, .82))
LOGIN = words(*FOOT, ("开始旅程", .5, .82), ("请输入验证码", .5, .5))
KICKED = words(("退出登录", .5, .3), ("重复登录", .5, .5), ("开始旅程", .5, .82))
JAPAN = words(("旅を始める", .5, .82), ("アズールプロミリア", .5, .3))
PAID = words(("开始旅程", .5, .82), ("购买", .8, .9), ("￥30", .8, .8))
BAG = words(("背包", .05, .04))
UNREAD = words(*FOOT)                       # 是标题页，按钮上发光的字没读到
CARD = words(("请手动登录", .5, .5), ("密码", .5, .6))
LOADING, WORLD = words(("正在加载", .5, .9)), "大世界"
BLACK, GONE = [], "窗口没了"
CHECK = words(*FOOT, ("正在检查更新...", .5, .82))        # 进标题页以前自己会走完的检查，页脚已经在了
UPDATE = words(("发现新版本", .5, .4), ("立即更新", .5, .6))
ASKED = words(("提示", .5, .3), ("网络异常，是否重试", .5, .5), ("确认", .6, .7), ("取消", .4, .7))


class TitleTests(unittest.TestCase):
    def run_it(self, *before, after=(WORLD,), front=True, config=None, covered=False, over=0):
        """before：点以前一眼一眼看到的；after：点了以后的，最后一样一直在。
        over：小窗盖着按钮，问到第几回才被他挪开；挪开以后前台是那个小窗。返回 (往不往下跑, 点了哪里, task)。"""
        self.clicks, looks, frame = [], [], np.zeros((1080, 1920, 3), np.uint8)
        task = KiboRouteTask.__new__(KiboRouteTask)

        def next_frame():
            rows = after if self.clicks else before
            looks.append(1)
            shown.append(rows[min(len(looks) - 1, len(rows) - 1)])
            return frame

        def click(x, y, **_):
            if covered:
                raise Covered("要点的地方被其他窗口挡住了，挡着的是「player.exe」。请把它挪开或者关掉，再点开始。")
            KiboRouteTask._uncovered(task, x * 1920, y * 1080)              # 真的 click 里也问
            if not here[0]:                          # 框架见游戏不在前面，一声不吭地不点
                return
            self.clicks.append((round(x, 2), round(y, 2)))
            looks.clear()

        def covering(window, x, y):
            self.asked += 1
            if self.asked <= over:
                here[0] = here[0] and self.asked < 2            # 第二眼起，他正点着那个小窗
                return "QQ.exe"
            return ""
        shown, here, self.asked, self.looks = [], [front], 0, looks
        window = types.SimpleNamespace(is_foreground=lambda: here[0], bring_to_front=lambda: here.__setitem__(0, front))
        task._executor = types.SimpleNamespace(device_manager=types.SimpleNamespace(hwnd_window=window), next_frame=lambda time_out=6: next_frame())
        vars(task).update(config=config or {}, _game_lang=None, next_frame=next_frame, click=click, sleep=lambda seconds: None, log_info=mock.Mock(), info_set=mock.Mock(),
                          ocr=lambda frame: [] if shown[-1] == WORLD else shown[-1], _world_hud=lambda frame: shown[-1] == WORLD)
        with mock.patch.object(module.account, "entered") as self.met, mock.patch.object(kicked, "entered") as self.entered, \
                mock.patch("src.kibo.pc_look.covering", covering), mock.patch("src.kibo.pc_look.in_front", return_value="QQ.exe"):
            return task._leave_title(), self.clicks, task

    def test_clicks_once_and_waits_for_the_world(self):
        go, clicks, _ = self.run_it(TITLE, after=(TITLE, TITLE, LOADING, LOADING, LOADING, LOADING, WORLD))
        self.assertEqual((True, [(.5, .82)]), (go, clicks))
        self.entered.assert_called_once()
        self.met.assert_called_once()                   # 可能是用另一个号登进去的

    def test_waits_until_the_button_stands_still(self):
        self.assertEqual([(.5, .82)], self.run_it(MOVED, TITLE, TITLE)[1])
        self.assertEqual([(.5, .82)], self.run_it(TITLE, LOADING, TITLE, TITLE)[1])

    def test_never_clicks_what_it_is_not_sure_of(self):
        for name, seen in dict(大世界=(WORLD,), 背包=(BAG,), 重新连接=(AGAIN,), 要登录=(LOGIN,), 被顶下线=(KICKED,), 日服=(JAPAN,), 付费=(PAID,), 一直在动=(MOVED, TITLE) * 9).items():
            with self.subTest(name):
                self.assertEqual((True, []), self.run_it(*seen)[:2])

    def test_only_when_he_lets_it_and_the_game_is_in_front(self):
        self.assertEqual([], self.run_it(TITLE, config={ENTER: False})[1])
        self.assertEqual([], self.run_it(TITLE, front=False)[1])

    def test_something_he_has_to_do_himself_is_handed_over(self):
        """点了以后弹出登录：不再点，也不干等，往下走由 _take_over 说清停在哪一页。"""
        go, clicks, _ = self.run_it(TITLE, after=(LOADING, CARD))
        self.assertEqual((True, 1), (go, len(clicks)))
        self.entered.assert_not_called()

    def test_he_moves_the_window_that_was_in_the_way(self):
        """挪开以后前台是那个小窗：要把游戏叫回来，重新认两眼再点，不然一下都没点出去，还对着标题页干等。"""
        go, clicks, _ = self.run_it(TITLE, over=3)
        self.assertEqual((True, [(.5, .82)]), (go, clicks))

    def test_something_popped_up_while_it_waited(self):
        """等小窗让开的时候弹出了登录框：不照旧位置点。"""
        self.assertEqual((True, []), self.run_it(TITLE, TITLE, LOGIN, over=3)[:2])

    def test_a_button_nobody_could_read_is_not_enough(self):
        """字没读到的时候，按钮在哪是照页脚猜的，那上面写的可能是「重新连接」。读到过一眼就行，另一眼可以是猜的。"""
        self.assertEqual((True, []), self.run_it(UNREAD)[:2])
        self.assertEqual((True, []), self.run_it(UNREAD, AGAIN, UNREAD, UNREAD)[:2])
        for seen in ((UNREAD, UNREAD, TITLE), (TITLE, UNREAD)):
            self.assertEqual([(.5, .82)], self.run_it(*seen)[1])

    def test_the_click_did_nothing(self):
        """点了还是标题页：别干等四分半，早点停下，由 _take_over 请他自己点。"""
        go, clicks, _ = self.run_it(TITLE, after=(TITLE,))
        self.assertEqual((True, 1), (go, len(clicks)))
        self.assertLessEqual(len(self.looks), 20)
        self.entered.assert_not_called()

    def test_covered_by_another_window(self):
        go, clicks, task = self.run_it(TITLE, covered=True)
        self.assertEqual((False, []), (go, clicks))
        self.assertIn("player.exe", task.info_set.call_args.args[1])

    def test_the_game_number_is_looked_at_afterwards(self):
        """标题页上没有游戏号。先认号再进去的话，这一趟会记到上一个号头上。"""
        import inspect
        source = inspect.getsource(KiboRouteTask._run_route)
        self.assertLess(source.index("_leave_title("), source.index("_meet_account("))

    def test_korean_on_his_own_desktop_stops_first(self):
        """韩服软件没有做：开在自己的桌面上，标题页都不看就停。"""
        import inspect
        from src.kibo import game_launcher as launch
        from src.kibo.servers import Proof
        source = inspect.getsource(KiboRouteTask._run_route)
        self.assertLess(source.index("korean_here()"), source.index("_leave_title("))
        for proof, said in ((Proof("ko", "", True), "这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。"), (Proof("ko", "", False), "这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。"),
                            (Proof("zh-CN", "", True), ""), (Proof("ja", "", True), ""), (None, "")):
            with mock.patch.object(launch, "running", return_value=proof) as asked, mock.patch("ok.child_session.win_api.current_session_id", return_value=3):
                self.assertEqual(said, launch.korean_here())
            asked.assert_called_once_with(3)


class LoadingTests(unittest.TestCase):
    """刚点完启动器的「启动游戏」就点了开始：等到标题页再替他进去。时间是假的，照画面和等的动作往前走。"""

    def run_it(self, *before, after=(WORLD,), later=(), away=(), still=(), last=None, config=None, cover=(), shade=0):
        """before：[(到第几秒为止, 看到什么)]，最后一样一直在。away：[(从第几秒, 到第几秒)] 他在别的窗口里。
        cover：[(从第几秒, 到第几秒, 哪个程序)] 盖着「开始旅程」。他切走的时候，最前面的是浏览器。
        still：[(从第几秒, 到第几秒)] 画面一动不动，没有新的一张。last：上一回开着游戏时，框架手里留下的最后一张是什么。
        later：和 before 一样写，是点了以后的，从点的那一下数起，给了就不看 after。shade：画面有多亮，0 是全黑。"""
        self.now, self.clicks, self.raised, self.asked, self.beats = 0., [], [], 0, [0.]
        blank = np.full((1080, 1920, 3), shade, np.uint8)
        pictures, old = {}, blank[:]
        pictures[id(old)] = old, last
        task, raised = KiboRouteTask.__new__(KiboRouteTask), []

        def seen():
            rows = before if not self.clicks else [(self.clicks[0] + until, what) for until, what in later] or [(math.inf, one) for one in after]
            return next((what for until, what in rows if self.now < until), rows[-1][1])

        def front():
            return bool(seen() != GONE and (raised or not any(a <= self.now < b for a, b in away)))

        def grab(time_out=6):
            """照框架的样子：没有新画面，截图自己等上四秒；见游戏不在最前面就一直睡，说好的几秒不算数。"""
            self.assertTrue(front(), "他在别的窗口里，框架要不到画面")
            self.asked += 1
            until = self.now + time_out
            while True:
                if not any(a <= self.now < b for a, b in still):
                    self.now += .3
                    frame = blank[:]
                    pictures[id(frame)] = frame, seen()
                    executor._last_frame, executor._last_frame_time = frame, time.time()
                    return frame
                self.now += 4
                if self.now >= until:
                    return None
                while not front():
                    sleep(.1)

        def shown(frame):
            return pictures[id(frame)][1]

        def hud(frame):
            self.now += .1
            return shown(frame) == WORLD

        def ocr(frame):
            self.assertTrue(front(), "窗口最小化了，软件停着，一认字就睡在里面")
            self.now += .4
            return [] if shown(frame) in (WORLD, GONE) else shown(frame)

        def next_frame():                            # 点过以后：不在最前面的，先等他回来
            while task._took_over and not front():
                sleep(.1)
            return grab()

        def sleep(seconds):
            self.now += seconds
            if self.now > 900:
                raise AssertionError("一直等下去了")
            if self.now > 1:                     # 只有刚点开始那一下叫过的才算
                raised.clear()

        def bring():
            self.raised.append(self.now)
            raised.append(1)

        class Window:
            exists = property(lambda _: seen() != GONE)
            is_foreground = staticmethod(front)
            bring_to_front = staticmethod(bring)
        executor = task._executor = types.SimpleNamespace(device_manager=types.SimpleNamespace(hwnd_window=Window()), next_frame=grab,
                                                          _last_frame=None if last is None else old, _last_frame_time=time.time() - 600)
        vars(task).update(config=config or {}, _game_lang=None, next_frame=next_frame, sleep=sleep, log_info=mock.Mock(), info_set=mock.Mock(), _child=None,
                          click=lambda x, y, **_: self.clicks.append(round(self.now)), ocr=ocr, _world_hud=hud,
                          _stall=mock.Mock(beat=mock.Mock(side_effect=lambda: self.beats.append(self.now))))
        self.task = task
        import src.kibo.map_service  # noqa: F401  它把 bsm 的位置加进搜索路径
        from bsm import calibrate
        finder = calibrate.detect_minimap if isinstance(calibrate.detect_minimap, mock.Mock) else lambda *_: None          # 假画面是一张纯色的，里头没有小地图：真找一遍要好几十毫秒，下载那几条要看上千眼。自己摆了小地图的照它摆的
        with mock.patch.object(module.account, "entered"), mock.patch.object(kicked, "entered"), mock.patch("src.kibo.pc_look.in_front", lambda: "chrome.exe"), \
                mock.patch("src.kibo.pc_look.covering", lambda *_: next((name for a, b, name in cover if a <= self.now < b), "")), \
                mock.patch.object(module.time, "monotonic", lambda: self.now), mock.patch.object(module.time, "sleep", sleep), \
                mock.patch("src.kibo.map_service._seen", (None, 0., 0.)), mock.patch("bsm.calibrate.detect_minimap", finder):
            return task._leave_title()

    def told(self):
        """弹出来的那几句。"""
        return [call.args[0] for call in self.task.log_info.call_args_list if call.kwargs.get("notify")]

    def left(self):
        """他切走时写进日志的那几句，首页照它认。"""
        return [call.args[0] for call in self.task.log_info.call_args_list if call.args[0].startswith("游戏不在前台：")]

    @mock.patch("src.kibo.game_launcher.EXTRA_TITLE", True)
    def test_extra_line_on_own_title(self):
        extra = words(("新篇启程", .85, .08))
        self.assertTrue(self.run_it((999, TITLE + extra)))
        self.assertEqual(1, len(self.clicks))
        self.assertGreaterEqual(self.clicks[0], 8)
        for unsafe in (UNREAD + extra, TITLE + words(("新篇启程", .5, .5)), LOGIN + extra, TITLE + extra * 2):
            self.run_it((999, unsafe))
            self.assertEqual([], self.clicks)

    def test_notice_after_login_does_not_end_wait(self):
        notice = words(("公告", .5, .3), ("关闭", .8, .2), ("活动说明", .5, .4))
        self.assertTrue(self.run_it((4, LOGIN), (6, notice), (999, TITLE)))
        self.assertEqual(1, len(self.clicks))
        self.assertTrue(self.run_it((999, TITLE), later=((5, LOGIN), (7, notice), (999, WORLD))))
        self.assertGreater(self.now - self.clicks[0], 8)

    def test_waits_for_the_title_and_goes_in(self):
        self.assertTrue(self.run_it((10, BLACK), (50, LOADING), (58, CHECK), (999, TITLE)))
        self.assertEqual(1, len(self.clicks))
        self.assertLess(self.clicks[0], 63)
        self.assertGreater(self.task._stall.beat.call_count, 20)          # 看门狗三分钟没听到动静就停

    def test_already_in_the_world_says_nothing_about_loading(self):
        """技能栏头两眼没认出来，照整屏认是大世界。"""
        import tests.test_pages as pages
        walk = words(*((one[0], one[1], one[2]) for one in pages.WALK))
        with mock.patch("bsm.calibrate.detect_minimap", return_value=object()):
            self.assertTrue(self.run_it((999, walk)))
        self.assertEqual([], self.told())
        self.assertLess(self.now, 4)

    def test_he_went_in_by_himself(self):
        self.assertTrue(self.run_it((60, LOADING), (999, WORLD)))
        self.assertEqual([], self.clicks)
        self.assertLess(self.now, 70)

    def test_never_pulls_the_window_back_while_it_waits(self):
        """加载的时候他切去做别的：不拽，不要画面，说一声；他回来了接着进。"""
        self.assertTrue(self.run_it((40, LOADING), (999, TITLE), away=((20, 90),)))
        self.assertEqual([], self.raised)
        self.assertEqual(1, len(self.clicks))
        self.assertGreater(self.clicks[0], 90)
        self.assertEqual((1, []), (len(self.left()), [one for one in self.told() if "切" in one]), "首页会换成「切到游戏」，满一分钟再弹，不另外弹")

    def test_he_leaves_while_the_picture_stands_still(self):
        """黑屏、读条卡住，几秒没有新画面，就在取这一张的时候他切走了：一样当场说一声、继续报平安，不能睡在框架里。"""
        self.assertTrue(self.run_it((100, BLACK), (999, TITLE), still=((8, 95),), away=((12, 260),)))
        self.assertEqual(([], 1), (self.raised, len(self.clicks)))
        self.assertGreater(self.clicks[0], 260)
        self.assertEqual(1, len(self.left()))
        self.assertLess(max(b - a for a, b in zip(self.beats, self.beats[1:])), 15)          # 看门狗三分钟没听到动静就停

    def test_the_game_dies_while_the_picture_stands_still(self):
        self.assertFalse(self.run_it((20, LOADING), (999, GONE), still=((17, 999),)))
        self.assertLess(self.now, 60)
        self.assertIn("没有找到游戏窗口", self.task.info_set.call_args.args[1])

    def test_he_may_leave_at_any_moment(self):
        """拿到画面以后、认字以前切走、最小化的，也不能去认字。"""
        for n in range(8, 16):
            with self.subTest(n):
                self.assertTrue(self.run_it((40, LOADING), (999, TITLE), away=((20 + n / 10, 50),)))
                self.assertEqual(([], 1), (self.raised, len(self.clicks)))

    def test_only_the_first_moment_may_raise_it(self):
        self.assertTrue(self.run_it((40, LOADING), (999, TITLE), away=((0, 5), (20, 30))))
        self.assertEqual([0.], self.raised)

    def test_the_take_over_does_not_pull_it_back_either(self):
        self.run_it((40, LOADING), (999, TITLE))
        task, waited = self.task, []
        task._executor.device_manager.hwnd_window = types.SimpleNamespace(is_foreground=lambda: bool(waited), bring_to_front=lambda: self.fail("把窗口拽回来了"))
        vars(task).update(_wheel_requested=lambda: False, _wait_front=lambda: waited.append(task._took_over), _run_summary=None, next_frame=lambda: None,
                          _route_screen_warning=lambda frame: None, _world_hud=lambda frame: True)
        with mock.patch.object(KiboRouteTask, "_wait_front", lambda self: waited.append(self._took_over)), mock.patch.object(kicked, "entered"), \
                mock.patch.object(module, "_check_route_active"), mock.patch.object(KiboRouteTask, "_tested_screen"):
            task._take_over()
        self.assertEqual([True], waited)

    def test_a_browser_he_switched_to_is_not_in_the_way(self):
        """认准的那一下里他切到了浏览器，浏览器又正好盖着按钮：是他走开了，不是窗口挡路。不催他挪开，等他回来。"""
        for n in range(24, 31):
            away = 41 + n / 10, 100
            with self.subTest(away):
                self.assertTrue(self.run_it((40, LOADING), (999, TITLE), away=(away,), cover=((*away, "chrome.exe"),)))
                self.assertEqual(([], []), (self.raised, [one for one in self.told() if "盖住" in one]))
                self.assertGreaterEqual(self.clicks[0], 100 if self.left() else 41)

    def test_he_leaves_while_a_small_window_is_in_the_way(self):
        """小窗盖着按钮，正等它让开，他切去了别的程序：小窗没了也不把游戏拽到他正用的窗口上面。"""
        self.assertTrue(self.run_it((40, LOADING), (999, TITLE), away=((46, 100),), cover=((40, 50, "QQ.exe"),)))
        self.assertEqual([], self.raised)
        self.assertGreater(self.clicks[0], 100)

    def test_what_is_his_to_do_is_handed_back(self):
        """登录、更新、弹窗、付费：连着三眼才算，一下都不点，不等满五分钟。"""
        for name, what in dict(登录=CARD, 更新=UPDATE, 弹窗=ASKED, 付费=PAID, 日服=JAPAN, 被顶下线=KICKED, 重新连接=AGAIN).items():
            with self.subTest(name):
                self.assertTrue(self.run_it((20, LOADING), (999, what)))
                self.assertEqual([], self.clicks)
                self.assertTrue(22 < self.now < 32, self.now)

    def test_one_odd_look_is_not_enough(self):
        self.assertTrue(self.run_it((20, LOADING), (22, ASKED), (40, LOADING), (999, TITLE)))
        self.assertEqual(1, len(self.clicks))

    def test_five_minutes_is_the_end(self):
        self.assertFalse(self.run_it((999, LOADING)))
        self.assertEqual([], self.clicks)
        self.assertTrue(295 < self.now < 310, self.now)
        self.assertIn("加载画面", self.task.info_set.call_args.args[1])

    def test_he_never_came_back(self):
        self.assertFalse(self.run_it((999, LOADING), away=((20, 999),)))
        self.assertIn("你切到别的窗口去了", self.task.info_set.call_args.args[1])

    @staticmethod
    def download(seconds, step=10, more=(("正在下载资源", .5, .8),)):
        """画面上的百分数每 step 秒走一格，走到第几秒为止。more：同一屏上还有什么字。"""
        return [(at + step, words(*more, (f"{at // step}%", .7, .8))) for at in range(0, seconds, step)]

    def test_a_download_that_moves_is_waited_for(self):
        """更新后头一次进游戏，要下载、编译十来分钟：数字还在走就接着等。"""
        self.assertTrue(self.run_it(*self.download(600), (999, TITLE)))
        self.assertEqual(1, len(self.clicks))
        self.assertGreater(self.clicks[0], 600)
        said = [call.args[0] for call in self.task.log_info.call_args_list if "在准备资源" in call.args[0]]
        self.assertTrue(5 < len(said) < 25, said)
        self.assertIn("还在加载", said[0])

    def test_a_download_that_stands_still_is_not(self):
        rows = self.download(290)
        self.assertFalse(self.run_it(*rows, (999, rows[-1][1])))
        self.assertTrue(395 < self.now < 415, self.now)
        self.assertIn("等了 7 分钟", self.task.info_set.call_args.args[1])

    def test_a_download_has_an_end_too(self):
        from src.kibo import game_launcher
        with mock.patch.object(game_launcher, "PROGRESS_MOST_S", 400.):
            self.assertFalse(self.run_it(*self.download(850)))
        self.assertTrue(395 < self.now < 415, self.now)
        with mock.patch.object(game_launcher, "PROGRESS_MOST_S", 0.):
            self.assertFalse(self.run_it(*self.download(850)))
        self.assertTrue(295 < self.now < 310, "写 0 就是老样子")

    def test_he_leaves_in_the_middle_of_a_download(self):
        """下载到第七分钟切去做别的，四分钟后回来：不能按两分钟没动静算。"""
        self.assertTrue(self.run_it(*self.download(420), (999, TITLE), away=((415, 660),)))
        self.assertEqual(([], 1), (self.raised, len(self.clicks)))
        self.assertGreater(self.clicks[0], 660)

    def test_he_leaves_early_in_a_download(self):
        """一看要下载很久，第二分钟就切走，第七分钟前回来：也给满 5 分钟。"""
        self.assertTrue(self.run_it(*self.download(450), (999, TITLE), away=((120, 400),)))
        self.assertEqual(([], 1), (self.raised, len(self.clicks)))
        self.assertGreater(self.clicks[0], 450)

    COMPILING = (*FOOT, ("首次进入需要编译着色器", .5, .5))
    WORDY = tuple((text, .5, .3 + .05 * k) for k, text in enumerate(("正在编译着色器", "头一回进游戏要做这一步", "快慢看显卡，中间别关游戏", "做好以后画面会顺一些", "以后再进就不用等了", "风扇响一点是正常的")))

    def test_compiling_is_waited_for_too(self):
        """不带「下载」「更新」的编译页：底下有备案、版本号的像认不清的标题页，字多的像游戏里的一页，原来三眼就交还给他。"""
        for name, more, shade in (("带备案", self.COMPILING, 0), ("字多", self.WORDY, 90)):          # 全黑的图本来就当在加载，要灰的才试得出
            with self.subTest(name):
                self.assertTrue(self.run_it(*self.download(400, step=5, more=more), (999, TITLE), shade=shade))
                self.assertEqual(1, len(self.clicks))
                self.assertGreater(self.clicks[0], 400)

    def test_compiling_that_stands_still_is_handed_back(self):
        self.assertTrue(self.run_it((999, words(*self.COMPILING, ("12%", .7, .8)))))
        self.assertEqual([], self.clicks)
        self.assertLess(self.now, 30)

    def test_a_download_that_begins_after_the_click(self):
        """点了「开始旅程」才开始下载：数字在走就接着等，不再点第二下。"""
        with mock.patch.object(KiboRouteTask, "_came_in") as came:
            self.assertTrue(self.run_it((10, LOADING), (999, TITLE), later=(*self.download(600), (999, WORLD))))
        came.assert_called_once()
        self.assertEqual(1, len(self.clicks))
        self.assertGreater(self.now, 600)
        said = [call.args[0] for call in self.task.log_info.call_args_list if "在准备资源" in call.args[0]]
        self.assertTrue(5 < len(said) < 25, said)

    def test_after_the_click_it_still_has_an_end(self):
        for name, later, most in (("数字不走", ((999, self.download(10)[0][1]),), 350), ("要他点更新", (*self.download(60), (999, UPDATE)), 100)):
            with self.subTest(name), mock.patch.object(KiboRouteTask, "_came_in") as came:
                self.assertTrue(self.run_it((10, LOADING), (999, TITLE), later=later))
                came.assert_not_called()
                self.assertEqual(1, len(self.clicks))
                self.assertLess(self.now, most)

    def test_the_game_was_closed(self):
        self.assertFalse(self.run_it((20, LOADING), (999, GONE)))
        self.assertLess(self.now, 60)
        self.assertIn("没有找到游戏窗口", self.task.info_set.call_args.args[1])

    def test_the_window_may_be_made_anew(self):
        """加载时游戏自己换一次窗口，不是关掉了。"""
        self.assertTrue(self.run_it((10, BLACK), (15, GONE), (999, TITLE)))
        self.assertEqual(1, len(self.clicks))

    def test_a_picture_of_the_wrong_shape_does_not_wait(self):
        """比例不对的，在大世界里也认不出来，看着像一直在加载。"""
        with mock.patch.object(KiboRouteTask, "_tested_screen", lambda task, frame: KiboRouteTask._pause_here(task, "长宽比例不对")), \
                mock.patch.object(module, "_check_route_active"):
            self.assertFalse(self.run_it((999, BLACK)))
        self.assertLess(self.now, 8)
        self.assertEqual("长宽比例不对", self.task.info_set.call_args.args[1])

    def test_a_picture_from_the_last_game_does_not_count(self):
        """上一趟跑过图，游戏关了重开，软件没关：手里那张还是上次的大世界、标题页，新游戏正黑着屏，一张都还没给。"""
        for name, last in dict(大世界=WORLD, 标题页=TITLE, 背包=BAG).items():
            with self.subTest(name):
                self.assertTrue(self.run_it((25, BLACK), (40, LOADING), (999, TITLE), still=((0, 24),), last=last))
                self.assertEqual(1, len(self.clicks))
                self.assertGreater(self.clicks[0], 40)

    def test_two_looks_at_one_picture_are_one_look(self):
        """标题页闪了一下又去加载，这期间没有新画面：同一张看两遍，位置当然没动，不能当成认准了。"""
        self.assertTrue(self.run_it((1, TITLE), (40, LOADING), (999, TITLE), still=((1, 30),)))
        self.assertEqual(1, len(self.clicks))
        self.assertGreater(self.clicks[0], 40)

    def test_never_a_single_picture(self):
        """一直截不到画面的，不陪着等五分钟：往下走，由 _take_over 说。"""
        self.assertTrue(self.run_it((999, BLACK), still=((0, 999),)))
        self.assertEqual([], self.clicks)
        self.assertTrue(28 < self.now < 60, self.now)

    def test_not_a_single_click_when_he_said_no(self):
        self.assertTrue(self.run_it((20, LOADING), (999, TITLE), config={ENTER: False}))
        self.assertEqual(([], 0), (self.clicks, self.asked))

    def test_short_sign_in_page_yields_to_navigation_without_a_click(self):
        sign = words(("星临旅记", .3, .2), ("每日登录", .4, .6), ("第3天", .45, .3), ("已领取", .6, .5))
        self.assertTrue(self.run_it((999, sign)))
        self.assertLess(self.now, 8)
        self.assertEqual([], self.clicks)

    def test_a_page_in_the_game_does_not_wait(self):
        self.assertTrue(self.run_it((999, BAG)))
        self.assertLess(self.now, 8)


class HomePageTests(Film):
    """等加载的时候他切走了，首页写什么。话用任务真写的那几句。"""

    def setUp(self):
        super().setUp()
        self.loading = LoadingTests()
        self.assertFalse(self.loading.run_it((999, LOADING), away=((20, 999),)))
        self.gone, = self.loading.left()
        self.sorry = self.loading.task.info_set.call_args.args[1]
        self.wait()

    def wait(self, **more):
        self.start(back=False, here=None, region=None, **more)
        self.next(15, log="游戏还在加载，软件等它到标题页，再替你点「开始旅程」。请让游戏留在最前面")

    def gives_up(self):
        return self.finish(prepare=self.sorry, log=f"游戏准备暂停：{self.sorry}")

    def finish(self, **more):
        self.next(.5, enabled=False, running=False, paused=False, whose="", **more)
        return self.next(.5)

    def test_he_can_go_back_from_there(self):
        self.assertEqual("boot", self.view.id)
        self.next(1, log=self.gone, front=False)
        got = self.next(4)
        self.assertEqual(("away", "stop_all", "go_game"), (got.id, got.main.do, got.second.do))
        self.assertIn("最多等 5 分钟", got.line)
        self.assertNotIn("3 分钟", f"{got.line}{got.small}{got.notify}")
        self.tracker.turned = False
        got = self.next(60)
        self.assertTrue(self.tracker.turned, "满一分钟弹一次")
        self.assertIn("5 分钟", got.notify)
        self.assertNotIn("再过 2 分钟", got.notify)
        self.assertEqual("boot", self.next(1, log="切回来了，接着等游戏加载", front=True).id)

    def test_he_never_came_back(self):
        """满 5 分钟停下的，是他没回来，不是被别的窗口挡住了。过一会儿也不收：他人不在，回来才看得到。"""
        self.next(1, log=self.gone, front=False)
        self.next(270)
        self.tracker.turned = False
        got = self.gives_up()
        self.assertEqual(("stopped", "left", "start_run", "go_game"), (got.id, self.facts.ending, got.main.do, got.second.do))
        self.assertIn("5 分钟", got.title)
        self.assertNotIn("3 分钟", got.title + got.line)
        self.assertNotIn("挡", got.title + got.line)
        self.assertTrue(self.tracker.turned and got.notify)
        self.assertEqual("stopped", self.next(600).id)

    def test_what_he_was_going_to_do_is_what_the_button_does(self):
        for route, do in (("hunt", "hunt_again"), ("goto", "go_again"), ("eggs", "fetch_eggs")):
            with self.subTest(route):
                self.next(1, front=True)
                self.tracker.dismiss()
                self.next(stopped_at=self.raw.clock + .1)
                self.finish()
                self.wait(route=route, stopped_at=None)
                self.next(1, log=self.gone, front=False)
                self.assertEqual("away", self.next(5).id)
                got = self.gives_up()
                self.assertEqual(("stopped", do), (got.id, got.main.do))

    def test_minimised_while_it_loads(self):
        """最小化的也只等 5 分钟，不是 30 分钟。过十几秒日志换成「停在原地等」那一句，写的还是这个。"""
        out = dict(paused=True, whose="frame", front=False)
        for more in ({}, dict(log=self.gone), dict(log=module.standing.HEAD + module.standing.WHY["window"])):
            got = self.next(8, **out, **more)
            self.assertEqual(("pause", "stop_all", "go_game"), (got.id, got.main.do, got.second.do))
            self.assertIn("5 分钟", got.small)
            self.assertNotIn("30 分钟", got.small)
        self.assertEqual("left", (self.gives_up(), self.facts.ending)[1])
        self.setUp()
        self.fly(1, 5)
        self.assertIn("30 分钟", self.next(1, **out, log="视觉测高 20").small, "跑着的时候最小化，还是老样子")


if __name__ == "__main__":
    unittest.main()
