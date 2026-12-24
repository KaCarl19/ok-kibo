"""问这台电脑几样：游戏是不是比软件高一级、画面和屏幕多大、几个 Windows 的设置。不连接游戏，问不出来的一样不写，绝不报错。"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import pc_look as pl

FRAME = np.zeros((864, 1536, 3), np.uint8)


def manager(child=False, hwnd=77, **window):
    return NS(uses_child_session=lambda: child, hwnd_window=NS(hwnd=hwnd, width=1920, height=1080, scaling=1.25, exe_full_path="C:/g/AzurPromilia.exe", **window))


class LookTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("_higher", lambda hwnd: True), ("_screen", lambda hwnd: (2560, 1440)), ("_swapped", lambda: False), ("_accelerated", lambda: True),
                            ("_auto_hdr", lambda path: False)):
            self.enterContext(patch.object(pl, name, value))

    def test_everything_on_the_users_desktop(self):
        self.assertEqual({"child": False, "higher": True, "frame": (1536, 864), "window": (1920, 1080), "screen": (2560, 1440), "scale": 125, "swap": False, "accel": True,
                          "hdr": False}, pl.look(manager(), FRAME))
        self.assertEqual(set(pl.KEYS), set(pl.look(manager(), FRAME)))

    def test_without_a_picture_nothing_is_said_about_the_picture(self):
        self.assertEqual({"frame", "window", "screen"}, set(pl.KEYS) - set(pl.look(manager())))

    def test_the_other_desktop_has_its_own_screen_and_helper(self):
        """那边的窗口在这边没有编号，这台屏幕多大也和它没关系。"""
        self.assertEqual({"child", "frame", "window", "swap", "accel"}, set(pl.look(manager(child=True, hwnd=0), FRAME)))

    def test_one_that_fails_does_not_take_the_others_along(self):
        for name in ("_higher", "_screen", "_swapped", "_accelerated", "_auto_hdr"):
            with self.subTest(name), patch.object(pl, name, side_effect=OSError("问不出来")):
                got = pl.look(manager(), FRAME)
                self.assertEqual(len(pl.KEYS) - 1, len(got))

    def test_nothing_connected_yet(self):
        for empty in (None, NS(), NS(hwnd_window=None, uses_child_session=lambda: False), manager(hwnd=0)):
            got = pl.look(empty)
            self.assertFalse({"higher", "screen", "frame"} & set(got))
        self.assertNotIn("window", pl.look(NS(uses_child_session=lambda: False, hwnd_window=NS(hwnd=5, width=0, height=0)), FRAME))


class WindowsTests(unittest.TestCase):
    """真的问一遍这台电脑，只看问得出来、样子对。"""

    def test_real_answers(self):
        self.assertIs(bool, type(pl._swapped()))
        self.assertIs(bool, type(pl._accelerated()))
        import win32gui
        wide, high = pl._screen(win32gui.GetDesktopWindow())
        self.assertGreater(min(wide, high), 200)
        self.assertIn(pl._auto_hdr(""), (True, False, None))

    def test_our_own_window_is_not_higher_than_us(self):
        import os
        with patch.object(pl, "_owner", lambda hwnd: os.getpid()):
            self.assertIs(False, pl._higher(1))

    def test_who_is_higher(self):
        import pywintypes
        cases = (((0, 1), True), ((0, 0), False), ((1, 1), False))
        for (we, they), higher in cases:
            with patch.object(pl, "_elevated", lambda pid: they), patch.object(pl, "_owner", lambda hwnd: 5), patch("ctypes.windll.shell32", NS(IsUserAnAdmin=lambda: we)):
                self.assertIs(higher, pl._higher(1))
        import os
        import win32api
        denied, opened = pywintypes.error(5, "", ""), win32api.OpenProcess
        with patch("win32security.OpenProcessToken", side_effect=denied):
            self.assertTrue(pl._elevated(os.getpid()), "别的看得到，只有身份不让看的，一定比我们高")
        # 打开是打开了，可是权限被削掉（0x100000 只能等它结束），什么都看不到：说不准，不算
        with patch("win32api.OpenProcess", lambda *_: opened(0x100000, False, os.getpid())), self.assertRaises(pywintypes.error):
            pl._elevated(5)
        with patch("win32api.OpenProcess", side_effect=pywintypes.error(5, "", "")), self.assertRaises(pywintypes.error):
            pl._elevated(5)               # 连进程都打不开，可能是反作弊挡的，说不准，不算

    def test_the_answer_about_colours_is_not_logged_every_time(self):
        """框架问一次就写一行日志，首页十秒问一次。设置没动过就用上次的。"""
        pl._hdr_of.cache_clear()
        with patch("ok.util.gpu_driver_settings.is_auto_hdr_enabled", return_value=True) as ask, \
                patch("winreg.OpenKey"), patch("winreg.QueryInfoKey", return_value=(0, 1, 7)):         # 新装的 Windows 没有这一项
            for _ in range(5):
                self.assertTrue(pl._auto_hdr("C:/g/a.exe"))
        self.assertEqual(1, ask.call_count)
        pl._hdr_of.cache_clear()


if __name__ == "__main__":
    unittest.main()
