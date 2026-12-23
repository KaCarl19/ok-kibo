"""关掉再开，小窗还在原来的地方。显示器拔掉或分辨率变了，窗口不能跑到看不见的地方。记录文件坏了也开得起来。"""
import json
from pathlib import Path
import random
import tempfile
import unittest

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import QPoint, QRect, QSize
from src.ui.layout_store import GRAB, LayoutStore, beside, fit, reachable, visible

load_tests = env.own_process(__name__)
TWO = env.SCREENS
ONE = TWO[:1]
SMALL = [["笔记本", 0, 0, 1366, 768, 1]]
LEFT = [["主屏", 0, 0, 1920, 1080, 1], ["左屏", -1920, 0, 1920, 1080, 1]]


def inside(rect, screens):
    return any(area.contains(rect) for area in env.areas(screens))


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="kibo-layout-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "kibo_layout.json"

    def files(self):
        return sorted(path.name for path in self.path.parent.iterdir())


class Restart(Folder):
    """每次都真的另起一个进程，等于关掉软件再打开。五个小窗摆好、退出、原样再开这两趟大家共用。"""

    PLACES = {"MapTab": dict(rect=[2700, 220, 900, 640], pinned=True, opacity=0.8), "AgentPanel": dict(rect=[120, 90, 700, 500]),
              "HomeTab": dict(rect=[100, 1000, 900, 900]), "TasksPage": dict(rect=[400, 300, 1900, 1050]),
              "LogPage": dict(rect=[2750, 260, 800, 600], maximized=True)}

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="kibo-layout-")
        cls.addClassCleanup(folder.cleanup)
        kept = Path(folder.name) / "kibo_layout.json"
        cls.before = env.boot("out", kept, TWO, cls.PLACES)
        cls.record = kept.read_bytes()
        cls.after = env.boot("back", kept, TWO)

    def open_on(self, screens):
        """照着那份记录，在另一套屏幕上打开。"""
        self.path.write_bytes(self.record)
        return env.boot("back", self.path, screens)

    def test_same_screens_everything_comes_back(self):
        self.assertEqual(set(self.PLACES), set(self.before))
        self.assertEqual(self.after, self.before)
        after = self.after["MapTab"]
        self.assertEqual(([2700, 220, 900, 640], True, 0.8, "副屏", True),
                         (after["rect"], after["pinned"], after["opacity"], after["screen"], after["visible"]))
        self.assertFalse(self.after["AgentPanel"]["pinned"])

    def test_half_hidden_on_purpose_stays_that_way_on_the_same_screens(self):
        self.assertEqual(self.after["HomeTab"]["rect"], [100, 1000, 900, 900])

    def test_maximized_window_remembers_its_normal_size_too(self):
        self.assertTrue(self.after["LogPage"]["maximized"])
        self.assertEqual(self.after["LogPage"]["normal"], [2750, 260, 800, 600])

    def test_second_monitor_unplugged(self):
        after = self.open_on(ONE)
        self.assertEqual([], [name for name, row in after.items() if not inside(QRect(*row["rect"]), ONE)])
        self.assertEqual(after["MapTab"]["rect"][2:], [900, 640])             # 放得下就不缩
        self.assertEqual(after["AgentPanel"]["rect"], [120, 90, 700, 500])    # 本来就在主屏的不动

    def test_moved_to_a_small_laptop(self):
        after = self.open_on(SMALL)
        self.assertEqual(set(self.PLACES), set(after))
        self.assertEqual([], [name for name, row in after.items() if not inside(QRect(*row["rect"]), SMALL)])

    def test_monitor_on_the_left_uses_negative_numbers(self):
        """副屏在左边时坐标是负数。框架的主窗口只认大于 0 的坐标，小窗要能认负数。"""
        env.boot("out", self.path, LEFT, {"MapTab": dict(rect=[-1700, 120, 800, 600])})
        after = env.boot("back", self.path, LEFT)
        self.assertEqual(after["MapTab"]["rect"], [-1700, 120, 800, 600])
        self.assertEqual(after["MapTab"]["screen"], "左屏")

    def test_open_window_with_a_broken_place(self):
        self.path.write_text('{"version": 2, "windows": {"panel:map": {"open": true, "rect": ["a", 1, 2, 3], "opacity": 0}}}', "utf-8")
        after = env.boot("back", self.path, TWO)["MapTab"]
        self.assertTrue(reachable(QRect(*after["rect"]), env.areas(TWO)))
        self.assertEqual(1.0, after["opacity"])


class Unknown(Folder):
    def test_unknown_page_in_the_file_is_kept_but_harmless(self):
        """插件暂时没装、或者换回旧版：不报错，记录也不丢。文件坏了怎么办在 test_layout_store 里。"""
        self.path.write_text(json.dumps({"version": 2, "windows": {"panel:FuturePage": {"open": True, "rect": [1, 2, 500, 400]}}}), "utf-8")
        self.assertEqual(env.boot("back", self.path, TWO), {})
        self.assertTrue(LayoutStore(self.path).spots["panel:FuturePage"].open)


class Fit(unittest.TestCase):
    def test_same_screens_leave_the_users_own_placement_alone(self):
        for rect in (QRect(2400, 300, 700, 500),                              # 横跨两屏
                     QRect(100, 1000, 900, 900),                              # 下半截在屏幕外，标题栏还在
                     QRect(4480 - GRAB, 300, 700, 500)):                      # 右边大半在外，还抓得到
            self.assertEqual(fit(rect, env.areas(TWO)), rect)

    def test_changed_screens_show_the_whole_window(self):
        for rect in (QRect(2400, 300, 700, 500), QRect(100, 1000, 900, 900), QRect(400, 300, 1900, 1050)):
            result = fit(rect, env.areas(SMALL), whole=True)
            self.assertTrue(visible(result, env.areas(SMALL)), result)

    def test_title_bar_hidden_above_the_screen_is_pulled_down(self):
        self.assertEqual(fit(QRect(300, -200, 700, 500), env.areas(ONE)).top(), 0)

    def test_random_layouts_always_end_up_usable(self):
        """两万组随机屏幕和窗口：一定抓得住；屏幕变了一定完整；再算一次不变；本来没问题的不动。"""
        rng, moved = random.Random(7), 0
        for _ in range(20000):
            screens = [QRect(rng.randint(-4000, 4000), rng.randint(-2500, 2500), rng.randint(640, 3840), rng.randint(480, 2160))]
            for _more in range(rng.randint(0, 2)):                            # 并排的几块屏，互不重叠
                last = screens[-1]
                screens.append(QRect(last.left() + last.width(), last.top() + rng.randint(-300, 300), rng.randint(640, 3840),
                                     rng.randint(480, 2160)))
            rect = QRect(QPoint(rng.randint(-9000, 9000), rng.randint(-6000, 6000)),
                         QSize(rng.randint(360, 5000), rng.randint(280, 3000)))
            loose, strict = fit(rect, screens), fit(rect, screens, whole=True)
            self.assertTrue(reachable(loose, screens), (rect, screens, loose))
            self.assertTrue(reachable(strict, screens) and visible(strict, screens), (rect, screens, strict))
            self.assertEqual(fit(loose, screens), loose)
            self.assertEqual(fit(strict, screens, whole=True), strict)
            if reachable(rect, screens):
                self.assertEqual(loose, rect)
            if visible(rect, screens):
                self.assertEqual(strict, rect)
            moved += loose != rect
        self.assertGreater(moved, 5000)

    def test_no_screen_at_all_does_not_crash(self):
        rect = QRect(5, 5, 500, 400)
        self.assertEqual(fit(rect, []), rect)
        self.assertEqual(fit(rect, [], whole=True), rect)
        self.assertEqual(QSize(500, 400), beside(rect, QSize(500, 400), []).size())


class Beside(unittest.TestCase):
    """第一次点「拿出去」：放主窗口右边，放不下放左边，再放不下叠在右下角。"""

    def test_right_then_left_then_corner(self):
        size, one, two = QSize(700, 500), env.areas(ONE), env.areas(TWO)
        self.assertGreater(beside(QRect(200, 160, 1200, 800), size, one).left(), 1400)
        self.assertLess(beside(QRect(1300, 160, 1200, 800), size, one).right(), 1300)
        main = QRect(300, 160, 2000, 1000)
        corner = beside(main, size, one)
        self.assertEqual(main.bottomRight(), corner.bottomRight())
        self.assertEqual(QPoint(32, 32), corner.topLeft() - beside(main, size, one, 1).topLeft())
        # 有副屏时也整个待在一块屏幕里，不横跨两块
        for rect in (beside(QRect(1300, 160, 1200, 800), size, two), beside(main, size, two)):
            self.assertTrue(inside(rect, TWO), rect)

    def test_never_bigger_than_eighty_percent_of_the_screen(self):
        rect = beside(QRect(0, 0, 1366, 768), QSize(1366, 768), env.areas(SMALL))
        self.assertLessEqual(rect.width(), 1366 * 0.8)
        self.assertLessEqual(rect.height(), 768 * 0.8)

    def test_random_places_are_always_fully_visible(self):
        rng = random.Random(3)
        for _ in range(3000):
            screens = env.areas(rng.choice((ONE, TWO, SMALL, LEFT)))
            home = rng.choice(screens)
            main = QRect(QPoint(home.left() + rng.randint(-300, home.width()), home.top() + rng.randint(0, home.height())),
                         QSize(rng.randint(600, 2600), rng.randint(450, 1400)))
            rect = beside(main, QSize(rng.randint(360, 2600), rng.randint(280, 1400)), screens, rng.randint(0, 13))
            self.assertTrue(any(area.contains(rect) for area in screens), (main, rect))


class Wiring(env.Case):
    """用正式接线（ok_patches 里那几行）启动，不手动装。"""

    auto_start = 40
    record = {"version": 1, "screens": [[0, 0, 2560, 1440], [2560, 100, 1920, 1080]],
              "pages": {"MapTab": {"open": True, "rect": [2700, 220, 900, 640], "pinned": True, "opacity": 0.9}}}

    def test_startup_restores_windows_by_itself(self):
        env.pump(0.3)
        host, page = self.window._kibo_pages, self.page("MapTab")
        self.assertTrue(host.is_out(page))
        frame = host.frame_of(page)
        self.assertEqual(frame.geometry(), QRect(2700, 220, 900, 640))
        self.assertTrue(frame.pinned)
        self.assertTrue(host.guard.timer.isActive())
        self.assertIsNotNone(self.window._kibo_guide)                         # 原来的引导照常装上
        self.assertIsNotNone(self.window._kibo_mode)


class BrokenAtStart(env.Case):
    auto_start = 40
    record = "这不是一份记录"

    def test_says_so_and_opens_anyway(self):
        env.pump(0.3)
        self.assertEqual([], self.window._kibo_pages.outside())
        from ok.ui.qt.kit.feedback import toast_host
        self.assertIn("坏的那份留着没删", toast_host(self.window).toasts[0].message_label.text())


class Unplug(env.Case):
    def test_unplugging_while_running_brings_windows_back(self):
        kept, lost = self.out(self.page("AgentPanel")), self.out(self.page("MapTab"))
        kept.setGeometry(300, 200, 700, 500)
        lost.setGeometry(2900, 300, 900, 640)
        self.host.areas = lambda: env.areas(ONE)
        self.host._screens_changed()
        env.pump(0.45)
        self.assertEqual(kept.geometry(), QRect(300, 200, 700, 500))
        self.assertTrue(inside(lost.geometry(), ONE))
        self.host.areas = lambda: env.areas(TWO)                              # 插回来：不自动搬回去
        place = lost.geometry()
        self.host._screens_changed()
        env.pump(0.45)
        self.assertEqual(place, lost.geometry())

    def test_stable_names_do_not_depend_on_memory_addresses(self):
        names = {self.host.stable_key(page) for page in self.window._pages.values()}
        self.assertEqual(len(names), len(self.window._pages))
        for name in ("panel:map", "page:home", "page:ai", "panel:tasks", "page:setting", "panel:log"):
            self.assertIn(name, names)
        self.assertTrue(self.page("MapTab").objectName().split("_")[-1].isdigit())     # 框架给的名字带内存地址


if __name__ == "__main__":
    unittest.main(verbosity=2)
