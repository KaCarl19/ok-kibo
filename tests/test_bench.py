"""台面：从 600×450 到 2560×1440 不丢、不叠、不切字；怎么乱挪、乱收、乱改大小都不丢；撤销一步步退得回去；一栏放不下就自己滚。

面板用假的，编号、最窄多宽、最矮多高照规格里定下来的写，真的面板第 3 步起才有。"""
from copy import deepcopy
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

APP = QApplication.instance() or QApplication([])

from src.ui import look
from src.ui.panels import WORDS, bench as module, named, registry
from src.ui.panels.bench import BAR, GAP, HEAD, MARGIN, PageBench, Workbench, fold, in_order, need, shares, tallest
from src.ui.panels.drag import Line
from src.ui.panels.edit import STEPS, History
from src.ui.panels.registry import PageSpec, PanelSpec


def panel(id, name, min_w=300, min_h=0, *, grow=False, max_h=0, tall=0, single=True, **more):
    """这里只有一份，台面上叫什么就是它的编号。每一页各一份的在 Copies 里另外测。"""
    return PanelSpec(id, name, min_w=min_w, min_h=min_h, grow=grow, max_h=max_h, tall=tall, single=single, **more)


PANELS = {one.id: one for one in (
    panel("start", "开始跑图", 420, 452, grow=True, max_h=600, bare=True, veil=False),
    panel("today", "今天的发现", 300, 120, grow=True),
    panel("last", "上一趟", tall=100),
    panel("watch", "帮我盯着", tall=94, label="look"),
    panel("map", "大地图", 420, 300, grow=True, label="look"),
    panel("swept", "扫过多少", tall=128),
    panel("missing", "还没扫到的", 300, 120, grow=True),
    panel("log", "运行日志", 300, 200, grow=True, max_h=500),
    panel("habits", "跑图习惯", tall=310),
    PanelSpec("old", "整页搬来的", old="OldPage", grow=True, bare=True))}
HOME = [["start"], ["today", "last", "watch"]]
PAGES = {one.id: one for one in (
    PageSpec("home", "首页", "home", ((4, ("start", "today", "last", "watch")), (9, ("map",))), ((5, ("start",)), (4, ("today", "last", "watch")))),
    PageSpec("map", "地图", "map", ((7, ("map",)), (3, ("today", "swept", "missing")))),
    PageSpec("mine", "盯跑图", "eye", ((4, ("start", "last")), (7, ("map",)), (3, ("today", "swept", "missing")), (3, ("log",)))),
    PageSpec("set", "设置", "gear", ((1, ("habits", "swept", "last", "watch")),)),
    PageSpec("old", "旧页", "file", ((1, ("old",)),)))}


class Body(QWidget):
    """一块里面的东西：一句会折行的话，一个按钮，大的那几块再多一个勾。高矮和登记的 tall 差不多。"""

    def __init__(self, spec):
        super().__init__()
        low = 0 < spec.tall < 200
        self.words = QLabel("这趟发现 2 只，都存好了。" if low else "停在新芽山谷第 12 段，这趟发现 2 只，都存好了。" * (5 if spec.tall else 1))
        self.words.setWordWrap(True)
        self.go = QPushButton("开始跑图" if spec.id == "start" else "看看")
        self.go.setMinimumHeight(look.BIG_BUTTON_SHORT if spec.id == "start" else 30)
        box = (QHBoxLayout if low else QVBoxLayout)(self)
        box.setContentsMargins(*look.PANEL_PAD)
        box.addWidget(self.words, 1)
        box.addWidget(self.go)
        if not low:
            box.addWidget(QCheckBox("发现了就停下来"))
            box.addStretch(1)


class Window(QWidget):
    """和真外壳一样的框：上面是标题栏和状态条，提醒条挤在它们下面，左栏从 960 起展开。"""

    def __init__(self, page, size, alert=False):
        super().__init__()
        self.alert, self.away = alert, set()
        self.bodies = {key: Body(spec) for key, spec in PANELS.items()}
        self.bench = bench = Workbench(dict(PANELS), dict(PAGES), self.bodies.get, self.away.__contains__)
        self.history = History(lambda: deepcopy(bench.board()), self.put_back)
        bench.step = self.history.step
        self.bench.setParent(self)
        self.resize(*size)
        self.bench.go(page)

    def put_back(self, board):
        self.bench.board().pages = board.pages
        self.bench.lay()

    def undo(self):
        return self.history.undo()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        top = 44 + look.STATUS_H + (look.ALERT_H if self.alert else 0)
        side = 148 if self.width() >= 960 else 60
        self.bench.setGeometry(side, top, self.width() - side, self.height() - top)


def pump():
    APP.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Base(unittest.TestCase):
    def open(self, page="home", size=(1280, 720), **more):
        window = Window(page, size, **more)
        window.show()
        pump()
        self.addCleanup(lambda: (window.hide(), window.deleteLater(), pump()))
        return window

    def sound(self, window, expected=None, note=""):
        """不丢、不重、不重叠、不出界；内容要么在自己的外壳里，要么在外面；这页没有的都看不见。"""
        bench = window.bench
        shown = [key for keys in bench.shape for key in keys]
        self.assertEqual(len(shown), len(set(shown)), note)
        if expected is not None:
            self.assertEqual(sorted(expected), sorted(shown), note)
        self.assertEqual(set(shown), set(bench.shells), note)
        for column, keys in zip(bench.columns, bench.shape):
            box, bottom = column.rect, column.rect.top() - column.offset - 1
            for key in keys:
                shell = bench.shells[key]
                rect = shell.geometry()
                self.assertGreater(rect.top(), bottom, (note, key))
                self.assertGreaterEqual(rect.width(), min(PANELS[key].min_w, box.width() - BAR), (note, key))
                self.assertTrue(box.left() <= rect.left() and rect.right() <= box.right(), (note, key))
                if rect.intersects(box):                         # 露出来的都在栏里，不会画到左栏或旁边那块上
                    seen = shell.mask().boundingRect() if not shell.mask().isEmpty() else shell.rect()
                    self.assertTrue(box.contains(seen.translated(rect.topLeft())), (note, key))
                bottom = rect.bottom()
            self.assertEqual(bottom + column.offset > box.bottom(), column.over > 0, note)      # 出了界就一定能滚
        for key, shell in bench.made.items():
            self.assertEqual(key in shown, shell.isVisible(), (note, key))
            self.assertEqual(key not in window.away, window.bodies[key].parentWidget() is shell, (note, key))

    def cut(self, bench):
        """被切掉的字。"""
        bad = []
        for label in bench.findChildren(QLabel):
            if label.isVisible() and label.text() and label.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Ignored:
                if label.heightForWidth(label.width()) > label.height() + 1 if label.wordWrap() else label.sizeHint().width() > label.width() + 2:
                    bad.append(label.text())
        return bad + [box.text() for box in bench.findChildren(QCheckBox) if box.isVisible() and box.sizeHint().width() > box.width() + 2]


class Numbers(unittest.TestCase):
    """只算数的那几个函数。"""

    def test_what_a_layout_needs(self):
        self.assertEqual(420 + GAP + 300, need(PAGES["home"].narrow, PANELS))
        self.assertEqual(128 + 2 * GAP + 2 * (120 + HEAD), tallest(PAGES["map"].wide, PANELS))
        self.assertEqual(452, tallest(PAGES["home"].narrow, PANELS))       # 自己有大标题的，不再加一行标题

    def test_wide_when_it_fits_narrow_when_not(self):
        page, width = PAGES["home"], need(PAGES["home"].wide, PANELS)
        height = tallest(page.wide, PANELS)
        self.assertEqual([["start", "today", "last", "watch"], ["map"]], [keys for _w, keys in fold(page, None, PANELS, width, height)])
        for size in ((width - 1, height), (width, height - 1)):
            self.assertEqual(HOME, [keys for _w, keys in fold(page, None, PANELS, *size)])
        self.assertEqual([["start", "today", "last", "watch"]], [keys for _w, keys in fold(page, None, PANELS, 540)])

    def test_wide_but_not_tall_gets_the_map_too(self):
        """够宽不够高时多摆一栏大地图，可以备几种，从前往后挑放得下的。台面不到 1400 宽就挤，还用窄的。"""
        roomy, low = ((4, ("start", "last", "watch")), (3, ("today",)), (6, ("map",))), ((4, ("start",)), (3, ("today", "last", "watch")), (6, ("map",)))
        page = PageSpec("home", "首页", "home", PAGES["home"].wide, PAGES["home"].narrow, mid=(roomy, low))
        names = lambda *size: [list(keys) for _w, keys in fold(page, None, PANELS, *size)]
        keys = lambda columns: [list(some) for _w, some in columns]
        self.assertGreater(tallest(roomy, PANELS), tallest(low, PANELS))
        for size, want in (((1700, tallest(page.wide, PANELS)), page.wide), ((1700, tallest(page.wide, PANELS) - 1), roomy), ((1700, tallest(roomy, PANELS)), roomy),
                           ((1700, tallest(roomy, PANELS) - 1), low), ((1400, tallest(low, PANELS)), low), ((1399, tallest(low, PANELS)), page.narrow),
                           ((1700, tallest(low, PANELS) - 1), page.narrow)):
            self.assertEqual(keys(want), names(*size), size)

    def test_what_this_mode_does_not_have_leaves_no_hole(self):
        page = PageSpec("found", "发现", "star", ((5, ("today",)), (4, ("swept", "last")), (3, ("log",))))
        names = lambda gone: [keys for _w, keys in fold(page, None, PANELS, 2000, shown=lambda key: key not in gone)]
        self.assertEqual([["today"], ["last"]], names({"swept", "log"}))
        self.assertEqual([["today"], ["swept", "last"], ["log"]], names({"today", "swept", "last", "log"}), "整页都没有的，人已经在那儿了，照样摆出来")

    def test_the_users_own_layout_wins(self):
        mine = [[1, ["watch"]], [1, ["today"]]]
        self.assertEqual(mine, fold(PAGES["home"], mine, PANELS, 2000))
        self.assertEqual([[1, ["watch", "today"]]], fold(PAGES["home"], mine, PANELS, 400))
        self.assertEqual([[1, ["watch"]], [1, ["today"]]], mine, "并栏只是这次的样子，他存的那份不能改")

    def test_shares(self):
        columns = [[1, ["start"]], [1, ["today"]]]
        self.assertEqual([494, 494], shares(columns, PANELS, 988 + GAP))
        self.assertEqual([420, 330], shares(columns, PANELS, 750 + GAP))   # 不够平分时，先保证各自最窄的
        self.assertEqual([700], shares(columns[:1], PANELS, 700))


class Registry(unittest.TestCase):
    """登记表写错一个字，那一页就悄悄没了。"""

    def test_every_row_is_complete(self):
        from ok.ui.qt.kit.icons import icon
        from src.ui.texts import TEXTS
        written = [spec for *specs, _page in registry._ROWS for spec in specs]
        written = [spec for spec in written if spec is not registry.START] + [registry.START]                 # 「开始跑图」两页都写着，是同一条
        self.assertEqual((len(registry.PANELS), len(registry.PAGES)), (len(written), len(registry._ROWS)), "编号写重了")
        self.assertLessEqual(set(registry.RETIRED.values()), set(registry.PAGES))
        for key, page in registry.PAGES.items():
            with self.subTest(key):
                self.assertIn(page.group, registry.GROUPS)
                self.assertTrue(page.name in TEXTS or page.name in WORDS, page.name)
                self.assertTrue(page.icon in look.ICONS or not icon(page.icon).isNull(), page.icon)
                self.assertTrue(page.modes and page.modes <= registry.BOTH)
                for columns in (page.wide, *page.mid, page.narrow):
                    keys = [one for _weight, some in columns for one in some]
                    self.assertEqual(len(keys), len(set(keys)), "一块在同一页上摆了两次")
                    self.assertLessEqual(set(keys), {one for _weight, some in page.wide for one in some}, "宽的摆法里要有每一块")
                    for one in keys:
                        self.assertTrue(page.modes & registry.PANELS[one].modes)
        for key, spec in registry.PANELS.items():
            self.assertEqual(1, bool(spec.make) + bool(spec.old), f"{key}：旧页面和新做的只能写一样")
            self.assertTrue(named(spec.name) != spec.name or spec.old, spec.name)
            self.assertTrue(not spec.label or f"label.{spec.label}" in TEXTS, spec.label)
            self.assertTrue(spec.grow and spec.min_h or spec.tall or spec.old, f"{key}：能伸缩的写最矮多高，不能的写大约多高")
        names = [named(page.name) for page in registry.PAGES.values()]
        self.assertEqual(len(names), len(set(names)))

    def test_simple_mode_pages(self):
        self.assertEqual(["home", "map", "found", "raise", "child", "help", "setting"], [key for key, page in registry.PAGES.items() if "simple" in page.modes])

    def test_a_page_nobody_registered(self):
        spec, page = registry.loose("abc_1", "我的脚本", "file")
        self.assertEqual(("abc_1", "abc_1", "more", registry.ADVANCED, "我的脚本"), (spec.old, page.id, page.group, page.modes, named(page.name)))


class Sizes(Base):
    def test_every_size(self):
        for page in PAGES:
            window = self.open(page)
            for wide in (600, 759, 823, 824, 959, 960, 1100, 1280, 1366, 1600, 1920, 2560):
                for tall in (450, 600, 720, 900, 970, 1032, 1392):          # 970：不出提醒条刚好放得下宽的，出了就放不下
                    shapes = []
                    for alert in (False, True):
                        note = page, wide, tall, alert
                        window.alert = alert
                        window.resize(wide + 1, tall)
                        window.resize(wide, tall)
                        pump()
                        self.sound(window, [k for _w, keys in window.bench.folded() for k in keys], note)
                        self.assertEqual([], self.cut(window.bench), note)
                        if wide >= 1280 and tall >= 720 and page not in ("mine", "set"):
                            self.assertEqual([0], sorted({column.over for column in window.bench.columns} or {0}), note)
                        shapes.append(window.bench.shape)
                    self.assertEqual(shapes[0], shapes[1], (page, wide, tall, "提醒条出来就换了摆法"))
            window.hide()

    def test_the_big_button_needs_no_scrolling(self):
        for size in ((1280, 720), (1366, 728), (1920, 1032), (2560, 1392)):
            for alert in (False, True):
                window = self.open("home", size, alert=alert)
                button = window.bodies["start"].go
                self.assertTrue(window.rect().contains(QRect(button.mapTo(window, QPoint(0, 0)), button.size())), (size, alert))

    def test_a_whole_old_page_has_no_frame_and_no_edge(self):
        window = self.open("old")
        shell = window.bench.shells["old"]
        self.assertEqual(window.bench.rect(), shell.geometry())
        self.assertEqual(shell.size(), window.bodies["old"].size())
        window.bench.set_editing(True)
        self.assertFalse(shell.veil.isVisible() or shell.head.isVisible())
        self.assertEqual(shell.size(), window.bodies["old"].size())

    def test_growing_panels_share_what_is_left(self):
        window = self.open("mine", (2560, 1392))
        bench = window.bench
        self.assertEqual(500, bench.shells["log"].height())              # 说好的最高，不再长
        self.assertAlmostEqual(bench.shells["today"].height(), bench.shells["missing"].height(), delta=1)
        self.assertEqual(bench.columns[1].rect.height(), bench.shells["map"].height())


class Moves(Base):
    def test_drop_lands_where_it_was_dropped(self):
        for page, size in (("home", (1280, 720)), ("mine", (2560, 1392))):
            window = self.open(page, size)
            bench = window.bench
            shape = [list(keys) for keys in bench.shape]
            for key in [k for keys in shape for k in keys]:
                for c, keys in enumerate(shape):
                    x, last = bench.columns[c].rect.center().x(), bench.shells[keys[-1]].geometry()
                    spots = [(QPoint(x, bench.shells[k].y() + 4), i) for i, k in enumerate(keys)] + [(QPoint(x, last.bottom() - 3), len(keys))]
                    for point, i in spots:
                        bench.land(key, bench.aim(key, point))
                        want = [[k for k in column if k != key] for column in shape]
                        want[c].insert(i - (key in keys[:i]), key)
                        self.assertEqual([column for column in want if column], bench.shape, (page, key, c, i))
                        while bench.shape != shape and window.undo():
                            pass
                        self.assertEqual(shape, bench.shape)

    def test_edge_opens_a_new_column(self):
        window = self.open()
        bench = window.bench
        bench.land("last", bench.aim("last", QPoint(bench.width() - 4, 200)))
        self.assertEqual([["start"], ["today", "watch"], ["last"]], bench.shape)
        window.undo()
        bench.land("last", bench.aim("last", QPoint(MARGIN + 3, 200)))
        self.assertEqual(["last"], bench.shape[0])
        self.assertFalse(bench.land("last", bench.aim("last", QPoint(MARGIN + 3, 200))), "已经是最左边单独一栏了，再拖到最左边等于没动")

    def test_buttons_can_reach_every_place(self):
        """不会拖的人：只用上下左右四个方向，也能把每一块挪到每一栏的每一个位置。做不到的方向是灰的。"""
        bench = self.open("mine", (2560, 1392)).bench
        shape = [list(keys) for keys in bench.shape]
        for key in ("today", "missing", "last"):
            for c, keys in enumerate(shape):
                for i in range(len(keys) + (key not in keys)):
                    bench.reset()
                    for _ in range(12):
                        now = bench.where(key)
                        if now == (c, i):
                            break
                        way = "right" if now[0] < c else "left" if now[0] > c else "down" if now[1] < i else "up"
                        self.assertTrue(bench.can(key, way) and bench.nudge(key, way), (key, now, (c, i)))
                    self.assertEqual((c, i), bench.where(key), key)
        bench.reset()
        self.assertEqual([False, True, False, True], [bench.can("start", way) for way in ("up", "down")] + [bench.can("log", way) for way in ("right", "left")])
        self.assertFalse(bench.nudge("start", "up"))

    def test_blue_line_shows_where_it_lands(self):
        """蓝线夹在哪两块中间，松手以后就在那两块中间。"""
        window = self.open()
        bench = window.bench
        line, shape = Line(window), [list(keys) for keys in bench.shape]
        at = lambda: QRect(bench.mapFrom(window, line.pos()), line.size())
        for key in ("watch", "start"):
            for x in range(20, bench.width(), 130):
                for y in range(20, bench.height(), 90):
                    point = QPoint(x, y)
                    spot = bench.aim(key, point)
                    column, index, fresh, _tight = spot
                    line.show_at(bench, spot)
                    above = below = None
                    if fresh:
                        side = bench.columns[0].rect.left() if column == 0 else bench.columns[-1].rect.right()
                        self.assertLessEqual(abs(at().center().x() - side), GAP)
                    else:
                        above = shape[column][index - 1] if index else None
                        below = shape[column][index] if index < len(shape[column]) else None
                        for near, edge in ((above, "bottom"), (below, "top")):
                            if near:
                                self.assertLessEqual(abs(at().center().y() - getattr(bench.shells[near].geometry(), edge)()), GAP)
                    bench.land(key, spot)
                    if not fresh and key not in (above, below):
                        c, i = bench.where(key)
                        keys = bench.shape[c]
                        self.assertEqual((above, below), (keys[i - 1] if i else None, keys[i + 1] if i + 1 < len(keys) else None))
                    while bench.shape != shape and window.undo():
                        pass
                    self.assertEqual(shape, bench.shape)

    def test_a_full_column_scrolls_by_itself(self):
        """小窗口放不下：滚轮能滚到底，露在栏外的裁掉，挪一块不会跳回最上面，按 Tab 走到的按钮自己滚进来。"""
        window = self.open("set", (760, 450))
        bench = window.bench
        column = bench.columns[0]
        self.assertTrue(column.over > 0 and bench.bars[0].isVisible())
        at = QPointF(200, 200)
        for _ in range(40):
            QApplication.sendEvent(bench, QWheelEvent(at, bench.mapToGlobal(at), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                                      Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertEqual(column.over, column.offset)
        self.sound(window)
        self.assertEqual(column.rect.bottom(), bench.shells["watch"].geometry().bottom())
        bench.nudge("watch", "up")
        self.assertGreater(bench.columns[0].offset, 0)
        first = window.bodies["habits"].go
        bench._reveal(window.bodies["watch"].go, first)
        column = bench.columns[0]
        self.assertTrue(column.rect.top() <= first.mapTo(bench, QPoint(0, 0)).y() <= column.rect.bottom())
        self.sound(window)
        bench.go("map")
        bench.go("set")
        self.assertEqual(0, bench.columns[0].offset, "换了一页回来，从头看起")

    def test_only_the_keyboard_rolls_the_column(self):
        """按 Tab 走到看不见的按钮上才滚。鼠标点的、切去游戏再切回来的不滚：手底下的东西一动，这一下就点到别处去了。"""
        window = self.open("set", (760, 450))
        bench, column = window.bench, lambda: window.bench.columns[0]
        first, last = (window.bodies[bench.shape[0][at]].go for at in (0, -1))
        window.activateWindow()
        first.setFocus()
        last.setFocus()
        self.assertGreater(column().offset, 0, "键盘走过去的")
        bench.roll(0, 0)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        other.show()
        for away in (lambda: other.activateWindow(), lambda: APP.focusChanged.emit(last, None)):
            away()
            window.activateWindow()
            APP.focusChanged.emit(None, last)
            self.assertIs(last, window.focusWidget())
            self.assertEqual(0, column().offset, "切回来的")
        first.setFocus()
        with patch("src.ui.panels.bench.QApplication.mouseButtons", return_value=Qt.MouseButton.LeftButton):
            last.setFocus()
        self.assertEqual(0, column().offset, "鼠标点的")

    def test_wider_and_narrower_stop_at_the_limit(self):
        window = self.open()
        bench = window.bench
        first, steps = [column.rect.width() for column in bench.columns], 0
        while bench.widen("today", True):
            steps += 1
            self.sound(window)
            self.assertLess(steps, 30)
        self.assertGreater(steps, 0)
        self.assertEqual(PANELS["start"].min_w, bench.columns[0].rect.width())       # 另一栏到了最窄，不会再挤
        self.assertEqual(steps, len(window.history.steps), "最后那下没用，不留一步空的撤销")
        while window.undo():
            pass
        self.assertEqual(first, [column.rect.width() for column in bench.columns])

    def test_wider_goes_by_what_is_on_screen(self):
        """左边那栏分不到它最窄要的，被撑大了：存着的比例比眼前的窄。旁边那栏还有余地，「宽一点」就得真的变宽，也不能一下跳到别的样子。"""
        window = self.open("home", (1000, 760))
        bench = window.bench
        bench.board().pages["home"] = [[1, ["start"]], [9, ["today"]]]
        bench.lay()
        wide = lambda: [column.rect.width() for column in bench.columns]
        before = wide()
        self.assertEqual(PANELS["start"].min_w, before[0])
        self.assertGreater(before[1], PANELS["today"].min_w + 60)
        self.assertTrue(bench.can("start", "wider"))
        self.assertTrue(bench.widen("start", True))
        self.assertGreater(wide()[0], before[0] + 20)
        self.assertLess(wide()[0], before[0] * 1.3)
        self.assertFalse(bench.can("start", "narrower") and not bench.widen("start", False), "亮着的点了一定有变化")

    def test_ratios_stay_within_what_the_file_accepts(self):
        """存档只认 0.5 到 20。再点「宽一点」存下 25，下次打开会被当成 4，宽窄一下子变回去。"""
        bench = self.open("mine", (2560, 1392)).bench
        for more in (True, False):
            for _ in range(40):
                bench.widen("today", more)
            self.assertTrue(all(.6 <= column[0] <= 19 for column in bench.board().pages["mine"]), bench.board().pages["mine"])

    def test_a_new_column_only_where_it_fits(self):
        """放不下还让点的话，松手看着像没反应，或者把别的块挤到下面去。"""
        for wide, fits in ((1280, True), (1200, False)):
            bench = self.open("home", (wide, 760)).bench
            self.assertEqual((fits, not fits), (bench.can("last", "right"), bench.tight("last", "right")), wide)
            self.assertEqual(fits, bench.nudge("last", "right"))
            self.assertEqual((False, False), (bench.can("start", "left"), bench.tight("start", "left")), "这一栏只有它，怎么宽也分不出去")

    def test_a_folded_page_keeps_its_columns(self):
        """窗口窄时并着栏，换先后、收起来、加回来都不能把他原来分的几栏压没。"""
        window = self.open("mine", (2560, 1392))
        bench = window.bench
        want = [["start", "last"], ["map"], ["today", "swept", "missing"], ["log"]]
        self.assertEqual(want, bench.shape)
        bench.widen("map", True)                         # 动过一下，从此照他的摆
        window.resize(1500, 1000)
        pump()
        self.assertEqual([["start", "last"], ["map"], ["today", "swept", "missing", "log"]], bench.shape)
        self.assertTrue(bench.nudge("log", "up"))
        self.assertTrue(bench.set_shown("last", False))
        self.assertTrue(bench.set_shown("watch", True))
        self.sound(window)
        window.resize(2560, 1392)
        pump()
        self.assertEqual([["start"], ["map"], ["today", "swept", "log"], ["missing", "watch"]], bench.shape)
        window.resize(1500, 1000)
        pump()
        self.assertTrue(bench.nudge("today", "left"))    # 换到别的栏：只动它自己
        window.resize(2560, 1392)
        pump()
        self.assertEqual([["start"], ["today", "map"], ["swept", "log"], ["missing", "watch"]], bench.shape)
        self.sound(window)

    def test_a_new_column_on_the_right_of_folded_ones(self):
        window = self.open("mine", (2560, 1392))
        bench = window.bench
        bench.widen("map", True)
        window.resize(1500, 1000)
        pump()
        shape = [list(keys) for keys in bench.shape]
        self.assertFalse(bench.nudge("log", "right"), "再多一栏放不下")
        with patch.object(bench, "_fits", return_value=True):
            bench.shift("log", len(shape), 0, new_column=True)
        self.assertEqual([["start", "last"], ["map"], ["today", "swept", "missing"], ["log"]], [keys for _w, keys in bench.board().pages["mine"]])

    def test_strange_layouts(self):
        """存着的摆法里有不认识的块、这种模式没有的块：不显示，原样留着；一块能用的都没有就用默认。"""
        for shown, want in ((lambda key: key in PANELS, [["today"], ["start"]]), (lambda key: key in PANELS and key != "today", [["start"]])):
            window = self.open()
            bench = window.bench
            bench.shown = shown
            bench.board().pages["home"] = [[4, ["没有的", "today"]], [3, ["也没有"]], [4, ["start"]]]
            bench.lay()
            self.assertEqual(want, bench.shape)
            bench.nudge(want[0][0], "right")
            kept = [key for _w, keys in bench.board().pages["home"] for key in keys]
            self.assertEqual({"没有的", "today", "也没有", "start"}, set(kept))
            window.hide()
        bench = self.open().bench
        bench.shown = PANELS.__contains__
        bench.board().pages["home"] = [[4, ["没有的"]]]
        bench.lay()
        self.assertEqual(HOME, bench.shape)

    def test_what_is_put_away(self):
        """只数现在这么大的窗口、没动过时该有的。1280 宽时本来就不摆大地图，不能算他收起来的。"""
        window = self.open()
        bench = window.bench
        self.assertEqual([], bench.hidden())
        bench.set_shown("watch", False)
        self.assertEqual(["watch"], bench.hidden())
        window.resize(2560, 1392)
        pump()
        self.assertEqual(["watch", "map"], bench.hidden())
        bench.reset("home")
        self.assertEqual([], bench.hidden())

    def test_reset_one_page_or_all(self):
        window = self.open()
        bench = window.bench
        for page in ("home", "map"):
            bench.go(page)
            bench.nudge("today", "down")
        bench.reset("map")
        self.assertEqual(["home"], list(bench.board().pages))
        bench.reset()
        self.assertEqual({}, bench.board().pages)
        count = len(window.history.steps)
        bench.reset()
        self.assertEqual(count, len(window.history.steps), "本来就是默认的，不算一步")

    def test_last_panel_cannot_be_put_away(self):
        bench = self.open().bench
        for key in ("today", "last", "watch"):
            self.assertTrue(bench.set_shown(key, False))
        self.assertFalse(bench.set_shown("start", False))
        self.assertEqual([["start"]], bench.shape)
        self.assertTrue(bench.set_shown("map", True))
        self.assertFalse(bench.set_shown("map", True))

    def test_undo_walks_back_twenty_steps(self):
        random.seed(7)
        window = self.open("mine", (2560, 1392))
        bench = window.bench
        seen = [str(bench.shape)]
        while len(seen) < 26:
            depth = str(bench.shape)
            key = random.choice([k for keys in bench.shape for k in keys])
            bench.land(key, bench.aim(key, QPoint(random.randrange(bench.width()), random.randrange(bench.height()))))
            if str(bench.shape) != depth:
                seen.append(str(bench.shape))
        for _ in range(STEPS):
            self.assertEqual(seen.pop(), str(bench.shape))
            self.assertTrue(window.undo())
        self.assertEqual(seen.pop(), str(bench.shape))
        self.assertFalse(window.undo())

    def test_random_mess(self):
        random.seed(20261222)
        window = self.open("home", (1500, 900))
        bench, want = window.bench, {}         # want：动过的页上该有哪几块。没动过的页看窗口大小，不归它管
        for step in range(700):
            page, shown = bench.current, [k for keys in bench.shape for k in keys]
            key, act, before = random.choice(shown), random.random(), str(bench.shape)
            changed = False
            if page != "old" and act < .24:
                changed = bench.nudge(key, random.choice(("up", "down", "left", "right")))
            elif page != "old" and act < .3:
                changed = bench.widen(key, random.random() < .5)
            elif page != "old" and act < .55:
                bench.land(key, bench.aim(key, QPoint(random.randrange(bench.width()), random.randrange(bench.height()))))
                changed = str(bench.shape) != before
            elif page != "old" and act < .65 and len(shown) > 1:
                changed = bench.set_shown(key, False)
                shown.remove(key)
            elif page != "old" and act < .72:
                extra = random.choice(sorted(set(PANELS) - set(shown) - {"old"}))
                changed = bench.set_shown(extra, True)
                shown.append(extra)
            elif act < .8:
                if key in window.away:
                    window.away.discard(key)
                    bench.panel(key).put(window.bodies[key])
                else:
                    bench.panel(key).leave(window.bodies[key])
                    window.bodies[key].setParent(None)
                    window.away.add(key)
            elif act < .9:
                bench.go(random.choice(list(PAGES)))
            elif act < .98:
                window.resize(random.randrange(600, 2560), random.randrange(450, 1400))
            else:
                bench.reset()
                want.clear()
            if changed or page in want:
                want[page] = set(shown) if changed else want[page]
            pump()
            self.sound(window, want.get(bench.current), (step, bench.current))


class Watcher(QObject):
    """记下控件真正收到的显示、隐藏和换爸爸。"""

    def __init__(self, widget):
        super().__init__(widget)
        self.seen = []
        widget.installEventFilter(self)

    def eventFilter(self, _watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.ParentChange):
            self.seen.append(event.type().name)
        return False


class Contents(Base):
    """大地图、后台画面这种，搬一次家就要停一下。翻页不能惊动它们。"""

    def test_turning_pages_does_not_disturb_what_stays(self):
        window = self.open("map")
        watcher = Watcher(window.bodies["map"])
        window.bench.go("mine")
        self.assertEqual([], watcher.seen)                               # 这一页也有它，只是挪了个位置
        window.bench.go("set")
        window.bench.go("map")
        self.assertEqual(["Hide", "Show"], watcher.seen)                 # 这一页没有它才算离开，它的定时器该停就停

    def test_moving_a_panel_does_not_disturb_it_either(self):
        window = self.open("mine", (2560, 1392))
        watchers = [Watcher(body) for body in window.bodies.values()]
        window.bench.nudge("today", "left")
        window.bench.widen("map", True)
        window.undo()
        self.assertEqual([[]] * len(watchers), [watcher.seen for watcher in watchers])

    def test_a_note_where_it_was(self):
        window = self.open("map")
        shell, asked = window.bench.shells["map"], []
        window.bench.back.connect(asked.append)
        window.bench.find.connect(asked.append)
        shell.leave(window.bodies["map"])
        window.bodies["map"].setParent(None)
        self.assertTrue(shell.note.isVisible())
        shell.note.back_button.clicked.emit()
        shell.note.find_button.clicked.emit()
        self.assertEqual(["map", "map"], asked)
        shell.put(window.bodies["map"])
        self.assertTrue(window.bodies["map"].isVisible() and not shell.note.isVisible())

    def test_already_outside_before_its_page_is_opened(self):
        window = Window("home", (1280, 720))
        window.away.add("swept")
        window.show()
        window.bench.go("map")
        self.assertTrue(window.bench.shells["swept"].note.isVisible())
        self.assertIsNone(window.bodies["swept"].parentWidget())
        window.deleteLater()

    def test_a_whole_page_in_a_window_of_its_own(self):
        """两个台面照同一份摆法，内容只有一份：谁该拿着就送到谁那里，别处写着它在外面，它自己感觉不到。"""
        window = self.open("home", (1280, 720))
        bench, away = window.bench, []
        other = PageBench(bench, "home")
        note = QWidget(bench)
        holder = lambda slot: other if away and (slot in other.shells or slot in HOME[0] + HOME[1]) else bench
        bench.gone = lambda page: note if away and page == "home" else None
        bench.house = other.house = lambda: module.house([bench, other], holder)
        frame = QWidget()
        self.addCleanup(frame.deleteLater)
        QVBoxLayout(frame).addWidget(other)
        frame.resize(900, 800)
        logs = [Watcher(body) for body in window.bodies.values()]
        away.append("home")
        for log in logs:
            log.seen.clear()
        bench.lay()
        frame.show()
        self.assertEqual({}, other.shells, "还没露面、不知道自己多大，先不摆")
        other.lay()                                         # 露面以后摆一次，软件里是 PanelHost._hush 叫的
        pump()
        self.assertTrue(note.isVisible() and note.size() == bench.size() and not bench.shells)
        self.assertEqual(HOME, other.shape)
        for keys in HOME:
            for key in keys:
                self.assertIs(other.shells[key], window.bodies[key].parentWidget())
                self.assertTrue(window.bodies[key].isVisible())
        bench.go("map")
        self.assertTrue(window.bodies["today"].parentWidget() is other.shells["today"] and bench.shells["today"].note.isVisible(), "只有一份的，写着在外面")
        self.assertFalse(note.isVisible())
        away.clear()
        bench.go("home")
        frame.hide()
        self.sound(window, [key for keys in HOME for key in keys])

    def test_the_small_window_keeps_its_layout_when_a_strip_appears(self):
        """小窗顶上多出「停止」那一条，台面矮了 40，不能因此换了摆法。"""
        window = self.open("home")
        other, above = PageBench(window.bench, "home"), QWidget()
        other.above = above
        for tall in range(500, 1100, 20):
            above.resize(900, 0)
            other.resize(900, tall)
            plain = other.room()
            above.resize(900, look.FLOAT_BAR_H)
            other.resize(900, tall - look.FLOAT_BAR_H)
            self.assertEqual(plain, other.room())
        self.assertEqual(420 + 2 * MARGIN, other.minimumSizeHint().width())
        for one in (other, above):
            one.deleteLater()

    def test_a_page_that_is_gone(self):
        window = self.open("old")
        window.bodies["old"].setParent(window)
        window.bench.go("home")
        window.bench.drop("old")
        self.assertNotIn("old", window.bench.pages)
        self.assertNotIn("old", window.bench.made)
        window.bench.set_editing(True)
        window.resize(900, 600)
        self.sound(window)


class Copies(unittest.TestCase):
    """轻的块每一页各有一份，重的全软件一份。"""

    def setUp(self):
        light = {key: panel(key, key, 300, 100, grow=True, single=False) for key in ("a", "b")}
        self.panels = light | {"map": panel("map", "大地图", 420, 300, grow=True), "old": PanelSpec("old", "旧页", old="OldPage", grow=True, bare=True)}
        pages = {one.id: one for one in (PageSpec("one", "一", "map", ((1, ("a", "map")), (1, ("b",)))), PageSpec("two", "二", "map", ((1, ("a", "old")),)),
                                         PageSpec("three", "三", "map", ((1, ("old",)),)))}
        self.made, self.away, self.hidden = {}, set(), set()
        self.bench = Workbench(self.panels, pages, self.content, self.away.__contains__, lambda key: key not in self.hidden)
        self.bench.resize(1200, 800)
        self.bench.show()
        self.addCleanup(self.bench.deleteLater)

    def content(self, slot):
        self.assertNotIn(slot, self.made, "造过的不再造")
        self.made[slot] = body = QWidget()
        body.vBoxLayout = QVBoxLayout(body)
        body.vBoxLayout.setContentsMargins(28, 20, 28, 28)
        return body

    def test_each_page_makes_its_own(self):
        bench = self.bench
        for page in ("one", "two", "one", "three", "two"):
            bench.go(page)
        self.assertEqual({"one/a", "one/b", "two/a", "map", "old"}, set(self.made))
        self.assertEqual({"a", "old"}, set(bench.shells))
        self.assertIs(self.made["two/a"].parentWidget(), bench.shells["a"])
        self.assertFalse(self.made["one/a"].isVisible())

    def test_taking_one_out_leaves_the_other(self):
        bench, asked = self.bench, []
        bench.out.connect(asked.append)
        bench.go("one")
        bench.shells["a"].out_button.clicked.emit()
        self.assertEqual(["one/a"], asked, "说的是哪一页的那份")
        bench.shells["a"].leave(self.made["one/a"])
        self.assertTrue(bench.shells["a"].note.isVisible())
        bench.go("two")
        self.assertTrue(self.made["two/a"].isVisible())

    def test_scroll_bars_are_dressed(self):
        """台面自己不带样式，一栏放不下时露出来的滚动条曾经是系统那种白的。"""
        self.bench.go("one")
        self.bench.resize(1200, 300)
        self.assertTrue(any(bar.isVisible() for bar in self.bench.bars))
        self.assertTrue(all("QScrollBar" in bar.styleSheet() for bar in self.bench.bars))

    def test_hidden_in_this_mode(self):
        self.bench.go("one")
        self.hidden.add("b")
        self.bench.lay()
        self.assertEqual([["a", "map"]], self.bench.shape)
        self.assertFalse(self.made["one/b"].isVisible())

    def test_an_old_page_is_snug_only_among_others(self):
        """搬来的旧页面自己带一圈边。和别的块摆在一起时去掉，单独一页、拿出去时原样还给它。"""
        edges = lambda: self.made["old"].vBoxLayout.contentsMargins().left()
        for page, left in (("two", 0), ("three", 28), ("two", 0)):
            self.bench.go(page)
            self.assertEqual(left, edges(), page)
        shell = self.bench.shells["old"]
        shell.leave(self.made["old"])
        self.assertEqual(28, edges())
        shell.put(self.made["old"])
        self.bench.lay()
        self.assertEqual(0, edges())

    def test_dropping_a_page_takes_its_copy(self):
        self.bench.go("one")
        self.bench.go("two")
        self.bench.drop("one")
        self.assertEqual({"two/a", "old"}, set(self.bench.made))
        self.assertEqual(({"a", "old"}, {"a", "old"}), (set(self.bench.shells), set(self.bench.panels)), "正看着的那页也有这一块，不能跟着没了")


class Editing(Base):
    def test_the_veil_keeps_presses_out(self):
        """调整界面时按到里面的按钮不算数。正在跑的「开始跑图」不盖，停止随时能点；没在跑也盖，不然拖着拖着就开始了。"""
        window = self.open("home", (1100, 760))
        bench = window.bench
        at = lambda key: bench.childAt(window.bodies[key].go.mapTo(bench, window.bodies[key].go.rect().center()))
        self.assertIs(window.bodies["today"].go, at("today"))
        for live, start in ((False, bench.shells["start"].veil), (True, window.bodies["start"].go)):
            bench.set_editing(True, live)
            self.assertEqual((bench.shells["today"].veil, start), (at("today"), at("start")))
        bench.set_editing(False)
        self.assertIs(window.bodies["today"].go, at("today"))

    def test_what_shows_up_while_adjusting(self):
        """平时没有「挪动」和左边那六个点；调整的时候露出来，点了有人接。"""
        window, asked = self.open("mine", (1920, 1032)), []
        bench = window.bench
        bench.nudged.connect(asked.append)
        self.assertFalse(any(shell.move_button.isVisible() or shell.grip.isVisible() for shell in bench.shells.values()))
        bench.set_editing(True)
        for shell in bench.shells.values():
            self.assertTrue(shell.out_button.isVisible() and shell.grip.isVisible())
            shell.move_button.clicked.emit()
        self.assertEqual(list(bench.shells), asked)

    def test_note_can_be_pressed_while_adjusting(self):
        """拿出去的那一块，原处写着「放回这里」。薄纱不盖它，不然调整的时候点不到。"""
        window = self.open("map")
        shell = window.bench.shells["map"]
        shell.leave(window.bodies["map"])
        window.bodies["map"].setParent(None)
        window.bench.set_editing(True)
        self.assertFalse(shell.veil.isVisible())
        shell.put(window.bodies["map"])
        self.assertTrue(shell.veil.isVisible())

    def test_buttons_fit_in_the_narrowest_column(self):
        window = self.open("mine", (1920, 1032))
        window.bench.set_editing(True)
        pump()
        for key, shell in window.bench.shells.items():
            for button in (shell.move_button, shell.out_button):
                self.assertTrue(button.isVisible())
                self.assertLessEqual(button.mapTo(shell, QPoint(button.width(), 0)).x(), shell.width(), key)
                self.assertGreaterEqual(button.width(), button.sizeHint().width(), key)
        window.bench.set_editing(False)
        self.assertFalse(window.bench.shells["start"].head.isVisible())
        self.assertTrue(window.bench.shells["start"].corner.isVisible())

    def test_a_panel_that_cannot_leave_says_why(self):
        spec = panel("screen", "后台画面", 420, 300, grow=True, stay=lambda: "连着的时候先不能拿出去")
        holder = QWidget()
        shell = module.Panel(spec, holder)
        self.assertFalse(shell.out_button.isEnabled())
        self.assertEqual("连着的时候先不能拿出去", shell.out_button.toolTip())

    def test_tab_walks_in_the_order_you_see(self):
        window = self.open("home", (1100, 760))
        bench, order = window.bench, []
        bench.land("last", bench.aim("last", QPoint(bench.columns[1].rect.center().x(), bench.columns[1].rect.top() + 2)))
        widget = window.bodies["start"].go
        for _ in range(400):
            widget = widget.nextInFocusChain()
            key = next((key for key, body in window.bodies.items() if body.go is widget), None)
            if key in bench.shells and key not in order:
                order.append(key)
        self.assertEqual(["last", "today", "watch", "start"], order)

    def test_areas_keep_their_own_order(self):
        holder = QWidget()
        row, areas = QHBoxLayout(holder), [QWidget() for _ in range(3)]
        buttons = [[QPushButton(area) for _ in range(2)] for area in areas]
        for area in areas:
            row.addWidget(area)
        in_order([areas[2], areas[0], areas[1]])
        chain, widget = [], buttons[2][0]
        for _ in range(6):
            chain.append(widget)
            while (widget := widget.nextInFocusChain()) not in sum(buttons, []):
                pass
        self.assertEqual(buttons[2] + buttons[0] + buttons[1], chain)


if __name__ == "__main__":
    unittest.main()
