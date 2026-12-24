"""用自己的桌面、开跑时停在标题页：替他点一次「开始旅程」。认不准的、要他自己处理的，一下都不点。"""
import types
import unittest
from unittest import mock

import numpy as np

from src.kibo import kicked
from src.kibo.game_launcher import ENTER
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import Covered, KiboRouteTask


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
                here[0] = False
                return "QQ.exe"
            return ""
        shown, here, self.asked, self.looks = [], [front], 0, looks
        window = types.SimpleNamespace(is_foreground=lambda: here[0], bring_to_front=lambda: here.__setitem__(0, front))
        task._executor = types.SimpleNamespace(device_manager=types.SimpleNamespace(hwnd_window=window))
        vars(task).update(config=config or {}, _game_lang=None, next_frame=next_frame, click=click, sleep=lambda seconds: None, log_info=mock.Mock(), info_set=mock.Mock(),
                          ocr=lambda frame: [] if shown[-1] == WORLD else shown[-1], _world_hud=lambda frame: shown[-1] == WORLD)
        with mock.patch.object(module.account, "entered") as self.met, mock.patch.object(kicked, "entered") as self.entered, \
                mock.patch("src.kibo.pc_look.covering", covering):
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


if __name__ == "__main__":
    unittest.main()
