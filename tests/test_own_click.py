"""自己的桌面上点一下：点在照整张画面算出来的那个像素上，画面不是 16:9 也不偏。"""
import types
import unittest
from unittest import mock

import numpy as np

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask

SIZES = (1920, 1080), (2560, 1440), (2560, 1362), (1920, 1200), (3440, 1440), (1440, 1080)
SPOTS = (.5, .5), (.62, .6), (.871, .926), (.392, .933)
WORLD_MAP = .93, .958                   # 「世界地图」按钮


def names(size, spot):
    """「新芽山谷」这几个字认在画面的 spot 那里。"""
    return [types.SimpleNamespace(name="新芽山谷", x=size[0] * spot[0] - 40, y=size[1] * spot[1] - 10, width=80, height=20)]


def task_on(size, window=None, spot=(.5, .5)):
    """真的 KiboRouteTask 加上真的框架点击，只有最后按鼠标那一下是记下来的。开着大地图，_open_region 会先点「世界地图」，再点写着地图名的 spot。"""
    clicks = []
    task = KiboRouteTask.__new__(KiboRouteTask)
    method = types.SimpleNamespace(width=size[0], height=size[1])
    task._executor = types.SimpleNamespace(
        method=method, reset_scene=lambda **_: None, nullable_frame=lambda: None, check_enabled=lambda **_: None,
        interaction=types.SimpleNamespace(click=lambda x, y, **_: clicks.append((x, y)), swipe=lambda *a, **_: clicks.append(a[:2]),
                                          scroll=lambda x, y, n: clicks.append((x, y))),
        device_manager=types.SimpleNamespace(supported_ratio=16 / 9, hwnd_window=window))
    task.config, task.logger, task.log_info, task._took_over, task._ai_on = {}, mock.Mock(), mock.Mock(), True, False
    task._game_front, task._map_title_visible, task._wait_still = lambda: True, lambda frame=None: True, lambda: True
    task.next_frame, task.ocr, task.sleep = lambda: np.zeros((size[1], size[0], 3), np.uint8), lambda *_, **__: names(size, spot), lambda seconds: None
    return task, clicks


class PixelTests(unittest.TestCase):
    def test_same_pixel_as_in_the_background(self):
        for size in SIZES:
            for x, y in SPOTS:
                with self.subTest(size=size, x=x, y=y):
                    task, clicks = task_on(size, spot=(x, y))
                    task._open_region("xysg")
                    self.assertEqual([(round(size[0] * a), round(size[1] * b)) for a, b in (WORLD_MAP, (x, y))], clicks)

    def test_pixels_are_left_as_they_are(self):
        """外面的 AI 给的已经是像素。"""
        task, clicks = task_on((2560, 1362))
        task._ai_child, task.held, task._check_owner = None, set(), lambda: None
        task._input("click", {"x": 700, "y": 31})
        self.assertEqual([(700, 31)], clicks)


class WorldMapTests(unittest.TestCase):
    """换地图：「世界地图」照字找，图名出来得慢就多等几眼。"""
    SIZE = 1920, 1080

    def go(self, button, *pages, fails=False):
        """button：右下角读到的字 [(字, 横, 竖)]；pages：点了以后一眼一眼读到的整屏，最后一样一直在。返回点了哪几下（0–1）。"""
        task, clicks = task_on(self.SIZE)
        left, task._feedback = list(pages), mock.Mock()

        def rows(words):
            return [types.SimpleNamespace(name=name, x=1920 * x - 40, y=1080 * y - 10, width=80, height=20) for name, x, y in words]
        task.ocr = lambda *zone, **_: rows(button) if zone else rows(left.pop(0) if len(left) > 1 else left[0])
        self.task = task
        if fails:
            with self.assertRaisesRegex(RuntimeError, "世界地图上没找到"):
                task._open_region("xysg")
        else:
            task._open_region("xysg")
        return [(round(x / 1920, 2), round(y / 1080, 2)) for x, y in clicks]

    def test_the_button_is_found_by_its_words(self):
        here = [("新芽山谷", .4, .6)]
        self.assertEqual([(.88, .9), (.4, .6)], self.go([("世界地图", .88, .9)], here), "多了筛选开关，按钮挪了地方")
        for button in ([], [("世界地图", .88, .9), ("世界地图", .93, .96)], [("隐藏已完成世界地图", .88, .9)]):
            self.assertEqual([(.93, .96), (.4, .6)], self.go(button, here), button)

    def test_names_that_come_late(self):
        self.assertEqual([(.93, .96), (.4, .6)], self.go([], *[[]] * 6, [("新芽山谷", .4, .6)]))

    def test_the_title_on_top_is_not_the_place(self):
        top, place = ("新芽山谷", .5, .04), ("新芽山谷", .4, .6)
        self.assertEqual([(.93, .96), (.4, .6)], self.go([], [top, place]))
        self.assertEqual([(.93, .96), (.4, .6)], self.go([], [top], [top, place]), "世界地图还没出来")
        self.assertEqual([(.93, .96), (.5, .04)], self.go([], [top]), "一直只有这一处，照旧点它")

    def test_what_it_read_is_in_the_log(self):
        self.assertEqual([(.93, .96)], self.go([], [("弗利斯城邦", .6, .6), ("镜花洲", .8, .3)], fails=True))
        self.assertIn("弗利斯城邦、镜花洲", self.task.log_info.call_args.args[0])


class Windows:
    """屏幕上叠着的窗口，上面的在前：(编号, 程序号, 类名, 左, 上, 右, 下)。只答，不许碰。"""
    error = OSError
    GAME = (11, 500, "UnityWndClass", 0, 0, 1920, 1080)

    def __init__(self, *stack):
        self.stack = [*stack, self.GAME]

    def WindowFromPoint(self, at):
        return next((one[0] for one in self.stack if one[3] <= at[0] < one[5] and one[4] <= at[1] < one[6]), 0)

    def GetCursorPos(self):
        return self.mouse

    mouse = 1672, 1000

    def GetAncestor(self, hwnd, _):
        return hwnd

    def GetClassName(self, hwnd):
        return next(one[2] for one in self.stack if one[0] == hwnd)

    def GetWindowThreadProcessId(self, hwnd):
        return 0, next(one[1] for one in self.stack if one[0] == hwnd)


PLAYER, BAR, NOTE = (21, 600, "Player", 1500, 900, 1900, 1070), (22, 700, "Shell_TrayWnd", 0, 1032, 1920, 1080), (23, 700, "Toast", 1500, 900, 1900, 1070)
WINDOW = types.SimpleNamespace(hwnd=11, get_abs_cords=lambda x, y: (x, y))


class CoveredTests(unittest.TestCase):
    def setUp(self):
        self.now, self.windows = 0., Windows()
        names = {600: "player.exe", 700: "explorer.exe"}
        self.enterContext(mock.patch.dict("sys.modules", {name: types.SimpleNamespace(**{one: (lambda *a, one=one: getattr(self.windows, one)(*a)) for one in calls}, error=OSError)
                                                          for name, calls in (("win32gui", ("WindowFromPoint", "GetAncestor", "GetClassName", "GetCursorPos")), ("win32process", ("GetWindowThreadProcessId",)))}))
        self.enterContext(mock.patch("psutil.Process", lambda pid: types.SimpleNamespace(name=lambda: names[pid])))
        self.enterContext(mock.patch.object(module, "time", types.SimpleNamespace(monotonic=lambda: self.now, sleep=lambda seconds: None)))
        self.task, self.clicks = task_on((1920, 1080), WINDOW)
        self.task.sleep = self.wait
        self.gone = float("inf")

    def wait(self, seconds):
        self.now += seconds
        if self.now >= self.gone:
            self.windows = Windows()

    def test_nothing_in_the_way(self):
        self.windows = Windows((21, 600, "Player", 0, 0, 900, 500))
        self.task._open_region("xysg")
        self.assertEqual([(1786, 1035), (960, 540)], self.clicks)
        self.task.log_info.assert_not_called()

    def test_never_clicks_on_another_program(self):
        self.windows = Windows(PLAYER)
        with self.assertRaisesRegex(RuntimeError, "挡着的是「player.exe」"):
            self.task._open_region("xysg")
        self.assertEqual([], self.clicks)
        said = self.task.log_info.call_args
        self.assertIn("player.exe", said.args[0])
        self.assertTrue(said.kwargs["notify"])

    def test_a_notice_that_goes_away_by_itself_is_waited_for(self):
        self.windows, self.gone = Windows(NOTE), 7.
        self.task._open_region("xysg")
        self.assertFalse([one for one in self.task.log_info.call_args_list if one.kwargs.get("notify")], "几秒就自己收的不用弹：弹出来的那条自己又盖在右下角")
        self.assertEqual((1786, 1035), self.clicks[0])
        self.assertGreaterEqual(self.now, 7.)

    def told(self):
        return [one.args[0] for one in self.task.log_info.call_args_list if one.kwargs.get("notify")]

    def test_covered_again_it_says_so_again(self):
        """让开过、点成过，或者另开了一趟：又是它盖着，还得再说一次，不然他不知道在等什么。同一次里只弹一条。"""
        self.windows, self.gone = Windows(PLAYER), 12.
        self.task._open_region("xysg")
        self.assertEqual(1, len(self.told()))
        self.windows, self.gone = Windows(PLAYER), self.now + 12.
        self.task._open_region("xysg")
        self.assertEqual(2, len(self.told()))

    def test_what_it_said_last_time_is_forgotten_at_the_start(self):
        import inspect
        self.windows = Windows(PLAYER)
        for told in (1, 1):                      # 没点成又试一次的，不重复弹
            with self.assertRaises(RuntimeError):
                self.task._open_region("xysg")
            self.assertEqual(told, len(self.told()))
        self.assertIn("self._covered_by", inspect.getsource(KiboRouteTask._run_route).partition("_leave_title(")[0])

    def test_the_taskbar_is_called_the_taskbar(self):
        self.windows = Windows(BAR)
        with self.assertRaisesRegex(RuntimeError, "「任务栏」"):
            self.task._open_region("xysg")

    def test_the_games_own_windows_are_the_game(self):
        self.windows = Windows((24, 500, "Child", 0, 0, 1920, 1080))
        self.task._open_region("xysg")
        self.assertEqual(2, len(self.clicks))

    def test_the_background_desktop_does_not_ask(self):
        self.windows, self.task._child = Windows(PLAYER), mock.Mock()
        self.task._open_region("xysg")
        self.task._child.call.assert_any_call("click", x=.93, y=.958)

    def test_the_home_page_knows_what_to_say(self):
        from src.kibo.plain_words import classify
        self.windows = Windows(PLAYER)
        with self.assertRaises(RuntimeError) as got:
            self.task._open_region("xysg")
        self.assertEqual("covered", classify(str(got.exception)))

    def test_outside_programs_are_told_too(self):
        """外面的 AI 从通道里点：当场回一句是谁挡着，不替它等。"""
        self.windows = Windows(PLAYER)
        self.task._ai_child, self.task.held, self.task._check_owner = None, set(), lambda: None
        for op, where in (("click", {"x": 1672, "y": 1000}), ("scroll", {"x": 1672, "y": 1000, "count": 1}), ("drag", {"x1": 1672, "y1": 1000, "x2": 9, "y2": 9})):
            with self.subTest(op), self.assertRaisesRegex(ValueError, "player.exe"):
                self.task._input(op, where)
        self.assertEqual(([], set()), (self.clicks, self.task.held))

    def test_holding_the_mouse_down_asks_as_well(self):
        """先挪鼠标、再按住左键：问的是鼠标现在在哪。"""
        self.task._ai_child, self.task.held, self.task._check_owner, self.task.mouse_down = None, set(), lambda: None, mock.Mock()
        self.windows = Windows(PLAYER)
        with self.assertRaisesRegex(ValueError, "player.exe"):
            self.task._input("down", {"key": "mouse_left"})
        self.assertEqual(set(), self.task.held)
        self.task.mouse_down.assert_not_called()
        self.windows.mouse = 700, 500
        self.task._input("down", {"key": "mouse_left"})
        self.task.mouse_down.assert_called_once_with(key="left")


if __name__ == "__main__":
    unittest.main()
