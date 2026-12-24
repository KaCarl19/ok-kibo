"""游戏画面的大小不对时，说框架真会把它缩成多大。拿框架自己的 try_resize_to 对答案。"""
import types
import unittest
from unittest import mock

from src.config import config
from src.kibo import pc_look

RULE = config["supported_resolution"]
METRICS = {4: 23, 32: 4, 33: 4, 92: 4}             # 显示缩放 100% 时的标题栏、边框


def framework(screen, window, edge):
    """框架真的会缩成多大：真的 try_resize_to，只有问 Windows、挪窗口是假的。"""
    from ok.device.capture_methods import hwnd_window as module
    asked = []
    one = types.SimpleNamespace(hwnd=1, window_width=window[0] + edge[0], window_height=0, width=0, height=0, do_update_window_size=lambda: None)
    bounds = (0, 0, window[0] + edge[0], window[1] + edge[1], *window, 1.)
    with mock.patch.multiple(module, show_title_bar=lambda hwnd: None, get_window_bounds=lambda hwnd: bounds, resize_window=lambda hwnd, w, h: asked.append((w - edge[0], h - edge[1])),
                             win32api=types.SimpleNamespace(GetSystemMetrics=lambda n: screen[n])):
        module.HwndWindow.try_resize_to(one, RULE["resize_to"], force=True)
    return asked[0] if asked else None


class MisfitTests(unittest.TestCase):
    def ask(self, screen, window, edge=(16, 39), auto=True):
        user = types.SimpleNamespace(GetSystemMetrics=lambda n: screen[n] if n < 2 else METRICS[n])
        with mock.patch.object(pc_look.ctypes, "windll", types.SimpleNamespace(user32=user)), mock.patch.object(pc_look, "_screen", lambda hwnd: screen):
            return pc_look.misfit(types.SimpleNamespace(hwnd=1, width=window[0], height=window[1], window_width=window[0] + edge[0], window_height=window[1] + edge[1]), RULE, auto)

    def test_same_answer_as_the_framework(self):
        for screen in ((2560, 1440), (1920, 1080), (1920, 1200), (3440, 1440), (1680, 1050), (1366, 768), (3840, 2160)):
            for window in ((1920, 1000), (800, 600), (1280, 800)):
                with self.subTest(screen=screen, window=window):
                    want = framework(screen, window, (16, 39))
                    self.assertEqual((window, want or RULE["min_size"], want is not None), self.ask(screen, window))

    def test_the_one_seen_in_the_game(self):
        self.assertEqual(((2560, 1362), (1920, 1080), True), self.ask((2560, 1440), (2560, 1362)))

    def test_fine_as_it_is(self):
        for window in ((1920, 1080), (1280, 720), (1366, 768), (1600, 900), (0, 0)):
            self.assertIsNone(self.ask((2560, 1440), window))

    def test_what_the_framework_can_not_change(self):
        self.assertEqual(((2560, 1600), (1920, 1080), False), self.ask((2560, 1600), (2560, 1600), edge=(0, 0)))
        self.assertEqual(((2560, 1362), (1920, 1080), False), self.ask((2560, 1440), (2560, 1362), auto=False))


if __name__ == "__main__":
    unittest.main()
