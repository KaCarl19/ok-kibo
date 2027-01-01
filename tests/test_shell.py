"""新外壳：装上、卸下、装到一半出错会还原；框架跳页、弹通知都走到新外壳里；停止键、点叉、右下角图标；任何提醒都不抢焦点。"""
import ast
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtGui import QContextMenuEvent, QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QSystemTrayIcon, QWidget

from tests import _floating_env as env
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
RISK = "我已了解键鼠模拟的封号风险"
TO_TRAY = "Minimize Window to System Tray when Closing"
LOW = (("xysg", "灵之星流"),)             # 打奇波时调低了、还没调回去的世界等级


class ChildPage(QWidget):
    """不用真的子会话页：它一放进主窗口就会去连后台桌面。只要属性一样就行。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("child_session_page")
        self.view = env.NS(is_connected=False)


def with_old_home(case) -> None:
    """照 registry.py 里写着的办法把首页退回旧样子：把备着的那一行换上去，别处不动。要在建主窗口之前叫。"""
    from src.ui.panels import registry
    source = Path(registry.__file__).read_text("utf-8")
    spare = re.search(r"^# (HOME = _old\(.*\))$", source, re.M)[1]
    changed = source.replace("\n_ROWS = (", f"\n{spare}\n\n_ROWS = (")
    case.assertTrue('"HomeTab"' in spare and changed != source)
    with_registry(case, changed)


def with_registry(case, source: str) -> None:
    """换一份登记表。要在建主窗口之前叫。"""
    from src.ui.panels import registry
    other = types.ModuleType("src.ui.panels.another_registry")
    case.enterContext(patch.dict(sys.modules, {other.__name__: other}))
    exec(compile(source, "registry.py", "exec"), other.__dict__)
    for name in ("PANELS", "PAGES", "RETIRED"):
        case.enterContext(patch.object(registry, name, getattr(other, name)))


def with_plain_home(case) -> None:
    """首页只摆开始跑图、今天的发现、上一趟、帮我盯着这四块：试挪动、撤销、拖出去的，不用跟着首页多一块、少一块改。要在建主窗口之前叫。"""
    from src.ui.panels import registry
    fewer = lambda columns: tuple((share, tuple(key for key in keys if key != "daily_home")) for share, keys in columns)
    home = registry.PAGES["home"]
    case.enterContext(patch.dict(registry.PAGES, home=replace(home, wide=fewer(home.wide), narrow=fewer(home.narrow), mid=tuple(map(fewer, home.mid)))))
    case.enterContext(patch.dict(registry.PANELS))
    del registry.PANELS["daily_home"]


class Listener(QObject):
    def note(self, *_args):
        pass


class Shelled(env.Case):
    old = False

    def setUp(self):
        super().setUp()
        self.shell = getattr(self.window, "_kibo_shell", None)
        self.told = []                 # 弹到电脑右下角的
        self.window.notification_manager.notify_system = lambda title, text, error, tray: tray and self.told.append(text)

    RUN = dict(phase="run", maps=("xysg",), seg=12, total=40, pct=31, left=43)
    HELP = dict(ending="help:hungry", maps=("xysg",), seg=12, total=40, carry=12)

    def now(self, **more):
        """当作状态机看到的是这些事实。它自己的定时器停掉，别让假任务的样子盖回来。"""
        from src.kibo.records import BEIJING
        from src.ui import ui_state
        state = self.shell.state
        state.timer.stop()
        state.tick = lambda: None
        base = dict(now=datetime(2026, 12, 21, 21, tzinfo=BEIJING), where="back", setup=frozenset({"where", "game", "risk"}), ran_before=True,
                    risk=True, hotkey="F9", link="on", located=True, region="xysg", choice="两图都跑")
        state.facts = ui_state.Facts(**(base | more))
        state.view = ui_state.view(state.facts)
        self.shell.refresh()
        env.pump()

    def finds(self, count):
        from src.kibo.records import BEIJING
        from src.ui.ui_state import Found
        return tuple(Found(f"k{i}", "xysg", 4100. + 90 * i, 4090., datetime(2026, 12, 21, 20, i, tzinfo=BEIJING), 5) for i in range(count))

    def shown_nav(self):
        return [key for key in self.shell.nav.keys() if not self.shell.nav.item(key).isHidden()]

    @staticmethod
    def game_data(have):
        """当作有、没有游戏数据。简易左栏里「配队养成」有数据才出现，别靠这台电脑上恰好有没有。"""
        from src.ui.panels import p_raise
        return patch.object(p_raise, "_ready", (float("inf"), have))

    def says(self, widget=None):
        """这个窗口上现在弹着的小提示。"""
        from ok.ui.qt.kit.feedback import toast_host
        return [toast.message_label.text() for toast in toast_host(widget or self.window).toasts]

    def child_page(self):
        self.window.child_session_tab = page = ChildPage()
        return page

    @staticmethod
    def mine(shell):
        """开始跑图之前要叫的里面，这个外壳登记的。自动跑图的设置也登记在那里，全软件一份，换了窗口也还在。"""
        from src.ui import actions
        return [each for each in actions.before_start if getattr(each, "__self__", None) is shell]


class BesideMap(Shelled):
    """大地图摆在别的页旁边：只剩一张地图。主人 2026-12-26 原话：「不用把所有地图功能都放上去，跟地图页面同步就行」。"""
    PAGES = "home", "daily", "hunt"

    def setUp(self):
        super().setUp()
        self.window.resize(1600, 900)
        self.map = self.shell.widgets["map"]
        self.shell.go("map")
        env.pump()

    def bare(self):
        page = self.map
        extra = page.tools, page.below, page.layers, page.day_bar, page.chest_bar, page.preview_bar, page.track_note
        return page.beside and page.canvas.isVisible() and page.whole.isVisible() and not any(one.isVisible() for one in extra)

    def whole(self):
        page = self.map
        return not page.beside and page.canvas.isVisible() and page.tools.isVisible() and page.below.isVisible() and not page.whole.isVisible() and page.tools.isAncestorOf(page.special_notice)

    def test_only_the_map_beside_and_everything_on_its_own_page(self):
        for mode in ("advanced", "simple"):
            self.window._kibo_mode.choose(mode)
            for key in self.PAGES if mode == "advanced" else self.PAGES[:2]:
                with self.subTest(mode, page=key):
                    self.shell.go(key)
                    env.pump()
                    self.assertTrue(self.bare())
                    self.assertEqual(self.map.canvas.size(), self.shell.bench.shells["map"].size(), "整块都是地图")
                    self.assertTrue(self.map.canvas.rect().contains(self.map.whole.geometry()))
                    self.map.whole.clicked.emit()
                    env.pump()
                    self.assertEqual("map", self.shell.bench.current)
                    self.assertTrue(self.whole())

    def test_the_toolbar_never_flashes(self):
        """换页那一下，工具条和下面那几条一次都不许在旁边画出来。"""
        class Watch(QObject):
            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.Paint and bench.current != "map":
                    seen.append(watched)
                return False
        seen, page, bench, watch = [], self.map, self.shell.bench, Watch(self.window)
        for one in (page.tools, page.below, page.layers):
            one.installEventFilter(watch)
        page.layers_button.setChecked(True)
        for key in (*self.PAGES, "map", "daily", "map"):
            self.shell.go(key)
            env.pump(.02)
        self.assertEqual([], seen)

    def test_the_panel_stays_open_and_drawing_is_put_down(self):
        from src.kibo.mesh_sketch import Drafts
        page, drafts = self.map, Drafts()
        self.enterContext(patch("src.ui.MapTab.drafts", drafts))
        page.canvas.region = "xysg"
        page._sync_view()
        drafts.commit("xysg", [(4000., 4000.), (4100., 4100.)])
        page.draw_route.setChecked(True)
        self.assertTrue(page.canvas.drawing and page.layers.isVisible())
        self.shell.go("daily")
        env.pump()
        self.assertTrue(self.bare())
        self.assertFalse(page.canvas.drawing or page.find_key.isEnabled())
        self.assertEqual(2, len(drafts.snapshot("xysg").points))
        self.shell.do(env.NS(do="see_day_chests", arg="xysg"))
        self.shell.go("map")
        env.pump()
        self.assertTrue(self.whole() and page.layers.isVisible() and page.layers_button.isChecked())
        self.assertTrue(page.find_key.isEnabled())

    def test_narrow_page_with_its_panel_open_still_shows_the_map_beside(self):
        self.window.resize(800, 700)
        self.map.layers_button.setChecked(True)
        env.pump()
        self.assertFalse(self.map.map_area.isVisible())
        self.window.resize(1600, 900)
        self.shell.go("home")
        env.pump()
        self.assertTrue(self.bare())

    def test_special_notice_is_still_there(self):
        self.shell.go("home")
        self.map.special_notice.present(self.map, env.NS(text="特殊提示待查看 · 附近", review=object(), places=(), stopped=False))
        env.pump()
        self.assertTrue(self.map.special_notice.isVisible() and self.bare())
        self.shell.go("map")
        env.pump()
        self.assertTrue(self.map.special_notice.isVisible() and self.whole())

    def test_go_there_never_covers_the_way_to_the_whole_map(self):
        """点在地图下边，「去这里」那一条贴到上边去，也不压着「打开地图」；够宽碰不到的，还是贴着最上边。"""
        page = self.map
        page.canvas.region = "xysg"
        for wide, high in ((1100, 700), (1280, 720), (1600, 900)):
            with self.subTest(wide=wide):
                self.window.resize(wide, high)
                self.shell.go("daily")
                env.pump()
                canvas, bar = page.canvas, page.go_bar
                self.assertTrue(page.whole.isVisible())
                bar.pick("xysg", canvas.center[0], canvas.center[1] + (canvas.height() / 2 - 20) / canvas.zoom)
                self.assertTrue(bar.isVisible() and bar.up)
                self.assertFalse(bar.geometry().intersects(page.whole.geometry()) or bar.geometry().contains(bar._at().toPoint()))
                self.assertEqual(wide == 1600, bar.y() == 12)
                bar.drop()

    def test_its_own_window_is_whole_and_a_page_window_is_not(self):
        self.shell.go("daily")
        self.out(self.map)
        self.assertTrue(self.whole())
        self.host.dock(self.map)
        env.pump()
        self.assertTrue(self.bare())
        self.out(self.host._on_page("daily"))
        self.assertTrue(self.bare())
        self.map.whole.clicked.emit()                            # 主窗口里也没有完整的：单独拿出来一个
        env.pump()
        self.assertTrue(self.host.alone_out(self.map) and self.whole())

    def test_the_locator_speed_follows_where_it_is(self):
        for key, beside in (("home", True), ("map", False)):
            self.shell.go(key)
            with patch.object(self.map.canvas, "on_frame") as frame:
                self.map._on_event("frame", None)
            frame.assert_called_once_with(beside)

    def test_a_chest_list_opens_on_the_whole_map(self):
        """「小工具」里点「在地图上看」要打开右边那一页，只有「地图」页上有。"""
        self.shell.go("home")
        with patch.object(self.map, "open_chests") as opened:
            self.shell.do(env.NS(do="see_chests", arg=("xysg", ())))
        self.assertEqual("map", self.shell.bench.current)
        opened.assert_called_once_with("xysg", ())


class Install(Shelled):
    tabs = env.ALL

    def test_framework_bars_are_hidden_not_removed(self):
        """停止键靠藏起来的顶栏听，插件和框架跳页还要用左栏，只能藏不能删。"""
        window, shell = self.window, self.shell
        self.assertIsNotNone(shell)
        self.assertEqual([True] * 3, [bar.isHidden() for bar in (window.run_bar, window.navigation, window.content_layer)])
        self.assertTrue(shell.strip.isVisible() and shell.nav.isVisible() and shell.bench.isVisible())
        self.assertFalse(window.run_bar.timer.isActive(), "藏着的顶栏还在每秒刷新")
        # 藏起来的那一行曾经照样分走一半高度，下半截是空的
        self.assertEqual((0, window.body.height()), (shell.top.y(), shell.frame.geometry().bottom() + 1))
        self.assertEqual(window.width(), shell.nav.width() + shell.bench.width())

    def test_statistics_wait_for_whatever_is_going(self):
        """统计要读一遍以前的日志，占处理器：跑图、去捡蛋、停还没停好的时候都让开，「帮我盯着」不碍事。"""
        from src.ui.panels import p_stats
        from src.ui.ui_state import Watching
        for more, busy in ((self.RUN, True), (dict(phase="run", picking="弗利斯城邦", egg=(3, 21), flown="eggs", maps=("fls",)), True), (dict(phase="stopping"), True),
                           ({}, False), (dict(watch=Watching(True, datetime(2026, 12, 21, 20, 30))), False)):
            with self.subTest(more), patch.object(p_stats, "beat") as beat:
                self.now(**more)
                self.shell.beat()
                beat.assert_called_once_with(busy)

    def test_the_modules_page_leaves_room_for_the_pull_out_button(self):
        """「看看有没有新的」和右上角「拿出去」叠在一起的话，点它的右边一截，整页就跑出去了。"""
        from src.kibo import module_sign, modules
        self.enterContext(patch.object(modules, "INDEX_URL", "https://example.invalid/list"))
        self.enterContext(patch.object(modules, "CONFIGURED", True))
        self.enterContext(patch.dict(module_sign.KEYS, k1="ab" * 32))
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            self.window.resize(self.window.minimumSize())
            self.shell.go("mods")
            env.pump()
            panel = self.shell.widgets["mods"]
            corner = next(one.corner for one in self.shell.bench.shells.values() if one.content is panel)
            self.assertTrue(panel.check.isVisible() and corner.isVisible())
            check, out = (QRect(one.mapToGlobal(QPoint(0, 0)), one.size()) for one in (panel.check, corner))
            self.assertFalse(check.intersects(out), (mode, check, out))

    def test_every_page_opens_and_keeps_its_name(self):
        from src.ui.panels import registry
        shell = self.shell
        self.assertEqual("首页 地图 发现 每天刷新 挂机单子 配队养成 小工具 功能包 自动跑图 找奇波 反复打奇波 蛋和材料 我的路线 仓库家园 别让这些软件跟着开 AI 任务列表 运行日志 截图和认字检查 统计 帮助 设置".split(),
                         [shell.nav.item(key).text() for key in shell.nav.keys()])
        for key, page in shell.bench.pages.items():
            with self.subTest(key):
                self.assertIn(page.group, registry.GROUPS)
                shell.nav.item(key).clicked.emit()
                shell.nav.current_changed.emit(key)
                env.pump()
                self.assertTrue(shell.nav.item(key).isChecked())
                first = shell.widgets[shell.bench.slot(page.wide[0][1][0], key)]
                self.assertTrue(first.isVisible())
                if key in ("home", "found", "daily", "chain", "raise", "tools", "mods", "auto", "hunt", "box", "ai", "stats", "help", "setting"):      # 新做的，不是框架认识的哪一页
                    self.assertIsNone(self.window.current_page())
                    continue
                self.assertIs(self.window.current_page(), first)
                self.assertEqual(shell.bench.size(), first.size(), "整页搬来的要铺满")
        self.window.resize(1100, 520)                            # 矮到左栏要滚，最长的名字也不能被滚动条挤掉一个字
        env.pump(0.05)
        self.assertTrue(shell.nav._scroll.verticalScrollBar().isVisible())
        for key in shell.nav.keys():
            label = shell.nav.item(key).text_label
            self.assertGreaterEqual(label.width(), label.sizeHint().width(), label.text())

    def test_the_old_guide_is_not_put_on(self):
        """新首页自己带着「第一次用」那三步，叫旧引导出来的按钮没有了，就不装。旧首页那一页也不在左栏最后多出来一项。"""
        self.assertIsNone(getattr(self.window, "_kibo_guide", None))
        self.assertNotIn(self.page("HomeTab"), self.shell.widgets.values())
        self.shell.go("map")
        for old, new in ((self.page("HomeTab"), "home"), (self.window.setting_tab, "setting"), (self.window.about_tab, "setting")):
            # 框架、旧代码要去旧页面的，去新的那一页
            self.assertNotIn(old, self.shell.widgets.values())
            self.shell.go("map")
            self.window.switch_to(old)
            self.assertEqual(new, self.shell.bench.current)

    def test_simple_shows_only_the_basics(self):
        shell = self.shell
        for have, more in ((True, ["raise"]), (False, [])):
            with self.subTest(have=have), self.game_data(have):
                self.window._kibo_mode.choose("advanced")
                self.window._kibo_mode.choose("simple")
                self.assertEqual(["home", "map", "found", "daily", "chain", *more, "tools", "mods", "help", "setting"], self.shown_nav())
        self.assertEqual([148, 0], [shell.nav.width(), sum(box.isVisible() for box, *_ in [shell.nav._sections[g] for g in ("run", "back", "look", "more")])])
        self.window.show_task(self.task)                         # 从别处跳到进阶才有的页：人在那儿时露出来，走开再藏
        self.assertIn("auto", self.shown_nav())
        shell.go("home")
        self.assertNotIn("auto", self.shown_nav())

    def test_framework_jumps_land_on_the_right_page(self):
        window, seen = self.window, {}
        window.child_session_tab = child = ChildPage()
        window.add_page(child, "monitor", "子会话", "run")
        for name in ("onetime", "trigger", "log", "diagnosis", "about", "child_session", "start"):
            window.navigate_tab(name)
            seen[name] = self.shell.bench.current
        self.assertEqual(dict(onetime="tasks", trigger="tasks", log="log", diagnosis="diagnosis", about="setting", child_session="child_session_page",
                              start="home"), seen)
        self.shell.go("ai")
        from ok.core.events import communicate
        communicate.tab.emit("start")                            # 任务跳页走的是事件，那头存着旧的方法，也要改接
        env.pump()
        self.assertEqual("home", self.shell.bench.current)
        self.assertFalse(window.run_bar.popover.isVisible(), "以前 start 会弹出连接设置")
        self.assertTrue(window.show_task(self.task))
        self.assertEqual("auto", self.shell.bench.current)
        self.assertTrue(window.show_task(self.ai))               # AI 页的「打开任务」：那个勾现在还只有任务列表里有
        self.assertEqual(("tasks", window.tasks_page), (self.shell.bench.current, window.current_page()))
        self.assertIs(self.ai, window.tasks_page.detail.task)
        communicate.global_config.emit("Start/Stop")
        env.pump()
        self.assertEqual("setting", self.shell.bench.current)
        self.assertTrue(self.host.hint.flashing())
        self.assertIs(self.shell.widgets["setting/hotkey"].key, window.focusWidget())

    def test_agent_page_asks_the_shell_whether_the_desktop_page_is_showing(self):
        """它以前直接看框架的 stack。页面搬走以后那里是空的，明明打开了也会说没打开。"""
        window, panel = self.window, self.page("AgentPanel")
        window.child_session_tab = child = ChildPage()
        window.add_page(child, "monitor", "子会话", "run")
        self.shell.go("ai")
        before = panel.status.text()
        panel.open_child_session()
        self.assertIs(child, window.current_page())
        self.assertEqual(before, panel.status.text())
        window.remove_page(child)
        window.child_session_tab = None
        panel.open_child_session()
        self.assertIn("未能打开", panel.status.text())


class Fallback(Shelled):
    """装到一半出错：全部还原，这次用旧界面，软件照样能打开。"""

    def picture(self):
        """主窗口现在的样子。"""
        from ok.core.events import communicate
        from ok.ui.qt.tasks import tasks_page
        from src.kibo import watch
        from src.ui import actions
        window = self.window
        body, tray = window.body.layout(), window.tray
        names = ("switch_to", "navigate_tab", "show_task", "goto_global_config", "current_page", "add_page", "remove_page", "dispose", "_kibo_shell",
                 "_kibo_state", "_kibo_pages")
        calls = {name: sorted(call.__qualname__ for call in getattr(communicate, name)._subscribers)
                 for name in ("notification", "starting_emulator", "executor_exclusive", "capture_error", "tab", "global_config")}
        return dict(swapped=[name for name in names if name in vars(window)], calls=calls, rows=[body.stretch(i) for i in range(body.count())],
                    hidden=[bar.isHidden() for bar in (window.run_bar, window.navigation, window.content_layer)],
                    pages=[window.stack.indexOf(page) for page in window._pages.values()], ticking=window.run_bar.timer.isActive(),
                    menu=[action.text() for action in tray.contextMenu().actions()], tip=tray.toolTip(), accent=window._system_accent().name(),
                    before=list(actions.before_start), shown=window.stack.currentWidget(), stop=tasks_page.stop_task, daily=watch.shared().daily,
                    edges=[page.vBoxLayout.contentsMargins().left() for page in window._pages.values() if hasattr(page, "vBoxLayout")])

    def test_whichever_step_fails_everything_is_put_back(self):
        from ok.ui.qt.common.config import cfg
        from ok.ui.qt.kit.theme import theme
        from src.ui.panels import shell as module
        cfg.theme_mode = "light"                                 # 浅色时新外壳和框架的主色不一样，才看得出有没有换回去
        self.window._sync_kit_theme()
        self.shell.go("log")
        self.shell.unbuild()
        env.pump()
        plain = self.picture()
        self.assertEqual(([], [False] * 3, [0, 1], True), tuple(plain[k] for k in ("swapped", "hidden", "rows", "ticking")))
        self.assertEqual((1, "ok-kibo"), (len(plain["menu"]), plain["tip"]))
        self.assertEqual(plain["accent"], theme.color("accent").name())
        self.assertIs(self.window.log_page, self.window.stack.currentWidget())
        for step in module.Shell.STEPS:
            original = getattr(module.Shell, step)

            def fails(shell, original=original):
                original(shell)
                raise RuntimeError("故意的")
            with self.subTest(step), patch.object(module.Shell, step, fails), patch.object(module.logger, "error") as said:
                self.assertIsNone(module.install(self.window))
                env.pump()
                self.assertEqual(1, said.call_count, said.call_args_list)       # 只有「没装上」那一句，还原的时候没再出错
                self.assertEqual(plain, self.picture())
        self.window.switch_to(self.page("MapTab"))
        self.window.switch_to(self.window.log_page)
        self.assertTrue(self.window.stack.is_animating())
        shell = module.install(self.window)                      # 还原得干净，再装一次也行。框架的切页动画还没播完也不要紧
        self.assertIsNotNone(shell)
        page = self.window.log_page
        self.assertIs(page, self.window.current_page())
        self.assertIsNone(page.graphicsEffect())
        env.pump(0.3)
        self.assertEqual(QRect(QPoint(0, 0), shell.bench.size()), page.geometry())

    def test_a_broken_first_picture_is_noticed(self):
        """状态条画不出来就没有停止按钮，不能装作装好了。Qt 的信号里出的错不会往外抛。"""
        from src.ui.panels import shell as module
        self.shell.unbuild()
        for target, name in ((module.StatusStrip, "show_state"), (module.UiState, "tick")):
            broken = MagicMock(side_effect=RuntimeError("故意的")) if name == "show_state" else lambda _self: None
            with self.subTest(name), patch.object(target, name, broken), patch.object(module.logger, "error"):
                self.assertIsNone(module.install(self.window))
                self.assertFalse(self.window.run_bar.isHidden())


class FallbackAtStart(Shelled):
    """真的从头打开一次，新外壳装不上。"""

    def setUp(self):
        from src.ui.panels import shell as module
        with patch.object(module.Shell, "_begin", side_effect=RuntimeError("故意的")), patch.object(module.logger, "error"):
            super().setUp()

    def test_old_interface_takes_over(self):
        from src.ui import floating
        window = self.window
        self.assertIsNone(self.shell)
        self.assertEqual("broken", window._kibo_mode.old)
        self.assertTrue(window.run_bar.isVisible() and window.navigation.isVisible())
        self.assertGreater(window.run_bar.layout().indexOf(window._kibo_guide.entry), 0)
        self.assertIsNotNone(floating.install(window))
        self.go(self.page("MapTab"))
        self.assertIs(self.page("MapTab"), window.stack.currentWidget())
        env.reopened()                                           # 下次打开还是先试新外壳
        self.rebuild()
        self.assertIsNotNone(getattr(self.window, "_kibo_shell", None))


class FirstEver(Shelled):
    """头一次打开：没跑过图，也没看过引导。"""

    def setUp(self):
        seen = Path("user_data/guide_seen")
        text = seen.read_text("utf-8")
        seen.unlink()
        self.addCleanup(seen.write_text, text, "utf-8")
        super().setUp()

    def test_nothing_pops_up_by_itself(self):
        self.assertIsNone(getattr(self.window, "_kibo_guide", None))
        self.assertEqual([], self.shell.stack.rows, "「界面换新了」是说给用过旧界面的人听的")


class Veteran(Shelled):
    """用过旧界面的人头一次看到新外壳。"""
    mode = "simple"

    def setUp(self):
        folder = Path("user_data/runs/20261219_101010")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "log.jsonl").write_text("", "utf-8")
        self.addCleanup(shutil.rmtree, folder.parent, True)
        super().setUp()

    def test_told_once_where_the_old_pages_went(self):
        row = self.shell.stack.rows[0]
        self.assertEqual("界面换新了。用得少的页面在「进阶」里，还有几页收进了进阶的「帮助」里。", row.title.full)
        self.assertEqual(["换到进阶", "用回旧界面", "知道了"], [button.text() for button in row.buttons])
        row.buttons[0].clicked.emit()
        env.pump()
        self.assertTrue(self.window._kibo_mode.advanced)
        self.assertNotIn("界面换新了。用得少的页面在「进阶」里，还有几页收进了进阶的「帮助」里。", [row.title.full for row in self.shell.stack.rows])
        env.reopened()
        self.rebuild()
        self.assertEqual([], self.window._kibo_shell.stack.rows)


class Pages(Shelled):
    """框架和插件加页、减页。"""

    def test_a_script_page_comes_and_goes(self):
        window, shell, page = self.window, self.shell, QWidget()
        page.setObjectName("script_page")
        window.add_page(page, "file", "我导入的脚本", "run")
        self.assertEqual("我导入的脚本", shell.nav.item("script_page").text())
        self.assertIn("script_page", self.shown_nav())
        window.switch_to(page)
        self.out(page)
        window.remove_page(page)
        self.assertNotIn("script_page", shell.nav.keys())
        self.assertEqual("home", shell.bench.current)
        self.assertEqual([], self.host.outside())
        self.assertNotIn("script_page", window._pages)
        shell.go("map")

    def test_the_desktop_page_shows_up_in_simple_only_when_chosen(self):
        window = self.window
        window.child_session_tab = child = ChildPage()
        self.shell.unbuild()
        window.add_page(child, "monitor", "子会话", "run")
        from src.ui.panels.shell import install
        self.shell = install(window)
        self.assertEqual("后台桌面", self.shell.nav.item("child").text())
        window._kibo_mode.choose("simple")
        for where, there in (("desk", False), ("back", True)):
            self.now(where=where)
            self.assertEqual(there, "child" in self.shown_nav(), where)
        window._kibo_mode.choose("advanced")
        self.now(where="desk")
        self.assertIn("child", self.shown_nav())


class Strip(Shelled):
    """状态条：一句话、停止、去处理。"""

    def test_stop_is_there_only_while_something_runs(self):
        shell, strip = self.shell, self.shell.strip
        self.now()
        self.assertFalse(strip.stop.isVisible() or strip.help.isVisible())
        self.now(**self.RUN)
        self.assertEqual(("停止", "F9"), (strip.stop.text(), strip.stop._hint_label.text()))
        self.assertTrue(strip.stop.isVisible() and strip.stop.isEnabled())
        self.assertIn("31%", strip.text.full)
        self.now(**(self.RUN | dict(hotkey_ok=False)))
        self.assertEqual("", strip.stop._hint_label.text(), "停止键被别的软件占着，不能还写着它")
        self.now(phase="stopping")
        self.assertEqual((False, "正在停下…"), (strip.stop.isEnabled(), strip.stop.text()))
        self.now(**self.HELP)
        self.assertEqual((False, True), (strip.stop.isVisible(), strip.help.isVisible()))
        self.task.enabled = True                                 # 还没退出来，正等着人去关月卡画面这类
        words = strip.text.full
        shell.refresh()
        self.assertEqual((True, True, words), (strip.stop.isVisible(), strip.help.isVisible(), strip.text.full))
        from src.kibo import kicked
        self.now(out=kicked.Out("kicked", "重复登录"), ending="help:kicked")          # 号刚被退出来，跑图那个任务还在收尾：说的是缘故，不是「正在运行」
        self.assertEqual((True, True, "停下来了，要你帮个忙：这个号在别的设备上登录了"), (strip.stop.isVisible(), strip.help.isVisible(), strip.text.full))

    def test_signed_out_by_the_game_is_said_everywhere(self):
        """被顶下线以后：状态条、首页、右下角图标都写着为什么停；翻到哪一页都有那一条，首页自己写着的不说两遍。点「今天不跑了」收起来以后也一样。"""
        from src.kibo import kicked
        from tests.test_home_panels import words
        out, strip = kicked.Out("kicked", "重复登录"), self.shell.strip
        said = "这个号在别的设备上登录了"
        shown = lambda: [(one.kind, one.title) for one in self.shell.stack.alerts if one.kind in ("help", "out")]
        for more, whole, line in ((dict(ending="help:kicked", ending_text=kicked.words(out)), f"停下来了，要你帮个忙：{said}", f"{said}，游戏就把这边退出来了"),
                                  ({}, said, "软件已经停下，不会自己登回去")):
            self.now(out=out, **more)
            self.assertEqual((whole, whole, bool(more)), (strip.text.full, self.window.tray.toolTip(), strip.help.isVisible()))
            self.assertEqual([], shown(), "首页「开始跑图」那一块自己写着")
            told = words(self.shell.start)
            self.assertTrue(any(text.startswith(line) for text in told) and any(said in text for text in told), "单独拿出来放的时候，只看得到这一块")
        self.shell.go("map")
        env.pump(.05)
        self.assertEqual([("help", said)], shown())
        self.now(out=out, ending="stopped")
        self.shell.go("home")
        env.pump(.05)
        self.assertEqual([("out", said)], shown(), "那一块在说刚停下的那一趟，这一条就得自己挂着")
        self.now()
        self.assertEqual([], shown())

    def test_the_stop_button_stops(self):
        self.task.enabled = True
        self.shell.state.tick()
        self.shell.refresh()
        self.assertTrue(self.shell.strip.stop.isVisible())
        with patch("src.ui.actions.FLIP_S", 0):                  # 刚冒出来的那一下不算，见 test_home_panels.Guard
            self.shell.strip.stop.clicked.emit()
        self.assertFalse(self.task.enabled)

    def test_the_hotkey_stops_and_never_starts(self):
        """按键那条路还是框架的，藏着的顶栏照样要听得见。"""
        bar, controller = self.window.run_bar, self.env.app.start_controller
        bar.toggle_requested.emit()
        self.assertEqual((False, []), (self.task.enabled, controller.started))
        self.task.enabled = True
        bar.toggle_requested.emit()
        self.assertFalse(self.task.enabled)

    def test_the_dot_is_not_green_without_the_game(self):
        """旁边写着「没连上游戏」，圆点就别是绿的。"""
        for link, dot in (("on", "dot"), ("none", "ring")):
            self.now(link=link, located=link == "on", region="xysg" if link == "on" else None)
            with self.subTest(link=link):
                self.assertEqual(dot, self.shell.now.dot, self.shell.state.view.id)

    def test_other_tasks_can_be_stopped_too(self):
        """录制、预检这些状态机不管，但也会动鼠标键盘。没有停止按钮就停不掉。号被退出来以后，「要你帮忙」会一直摆着，照样要写正在录。"""
        from src.kibo import kicked
        other = env.make_task("RouteRecordTask", "录制我的路线")
        other.enabled = True
        self.env.executor.onetime_tasks.append(other)
        out = kicked.Out("kicked", "重复登录")
        for more in ({}, dict(out=out, ending="help:kicked", ending_text=kicked.words(out))):
            self.now(**more)
            self.assertTrue(self.shell.strip.stop.isVisible())
            self.assertIn("录制", self.shell.strip.text.full)
            self.assertEqual("spin", self.shell.now.dot)
        with patch("src.ui.actions.FLIP_S", 0):
            self.shell.strip.stop.clicked.emit()
        self.assertFalse(other.enabled)

    def test_open_channel_and_paid_content_can_be_switched_off_here(self):
        from src.ui import actions
        strip = self.shell.strip
        self.now()
        self.assertFalse(strip.agent.isVisible() or strip.paid.isVisible())
        self.ai.enabled = self.ai.allow_paid = True
        self.ai.config[actions.PAID] = True
        self.shell.refresh()
        self.assertTrue(strip.agent.isVisible() and strip.paid.isVisible())
        self.assertFalse(strip.stop.isVisible(), "接口开着不等于在动鼠标键盘")
        strip.paid.clicked.emit()
        self.assertEqual((False, False, True), (self.ai.config[actions.PAID], self.ai.allow_paid, self.ai.enabled))
        strip.agent.clicked.emit()
        self.assertFalse(self.ai.enabled or strip.agent.isVisible())

    def test_pause_is_advanced_and_only_when_keys_are_let_go(self):
        strip, kind = self.shell.strip, type(self.task)
        self.now(**self.RUN)
        self.assertFalse(strip.pause.isVisible())
        kind.KEYS_UP_ON_PAUSE = True
        self.now(**self.RUN)
        self.assertEqual((True, "暂停"), (strip.pause.isVisible(), strip.pause.text()))
        self.now(**(self.RUN | dict(phase="pause", keys_up=True)))
        self.assertEqual("接着跑", strip.pause.text())
        self.window._kibo_mode.choose("simple")
        self.assertFalse(strip.pause.isVisible())

    def test_the_pause_button_shows_its_key(self):
        """换了键，下一拍就跟着变；没定、被占着的不写。"""
        type(self.task).KEYS_UP_ON_PAUSE = True
        for key in ("F10", "Ctrl+Alt+K", ""):
            self.now(**(self.RUN | dict(pause_key=key)))
            self.assertEqual(key, self.shell.strip.pause.hint())

    def test_long_key_names_make_way_when_narrow(self):
        type(self.task).KEYS_UP_ON_PAUSE = True
        strip = self.shell.strip
        for width, stop, keys in ((600, "F9", ("F9", "")), (600, "Ctrl+Alt+Shift+K", ("", "")), (760, "Ctrl+Alt+Shift+K", ("Ctrl+Alt+Shift+K", "F10"))):
            self.window.resize(width, 600)
            self.now(**(self.RUN | dict(hotkey=stop, pause_key="F10")))
            self.assertEqual(keys, (strip.stop.hint(), strip.pause.hint()), width)
            self.assertGreaterEqual(strip.say.width(), 60)

    def test_changed_keys_show_up_by_themselves(self):
        from src.ui import hotkeys
        bar, tick = self.window.run_bar, lambda: (self.shell.state.tick(), self.shell.refresh())
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.task.enabled = self.task.running = True
        tick()
        self.task.info["进度"] = "新芽山谷 第 1/5 段 · 点 3/51"
        tick()
        self.assertEqual(("F9", "F10"), (self.shell.strip.stop.hint(), self.shell.strip.pause.hint()))
        hotkeys.book().put(bar.basic_options, "stop", "F12")
        hotkeys.book().put(bar.basic_options, "pause", "Ctrl+Alt+K")
        tick()
        self.assertEqual(("F12", "Ctrl+Alt+K"), (self.shell.strip.stop.hint(), self.shell.strip.pause.hint()))
        self.assertIn("暂停按 Ctrl+Alt+K。", self.shell.state.view.small)
        bar._kibo_pause_ok = False
        tick()
        self.assertEqual("", self.shell.strip.pause.hint())

    def test_the_pause_key_pauses_and_never_starts(self):
        """从顶栏听到，一路到任务。"""
        from src.ui import actions
        bar, controller = self.window.run_bar, self.env.app.start_controller
        clock = [1000.]
        self.enterContext(patch.object(actions, "_now", lambda: clock[0]))

        def press():
            clock[0] += 5
            bar._kibo_pause()
            env.pump()
        press()
        self.assertEqual((False, []), (self.task.enabled, controller.started))
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.task.pause = lambda: setattr(self.task, "paused", True)
        self.task.enabled = self.task.running = True
        self.env.executor.current_task = self.task
        press()
        self.assertEqual((True, "pause"), (self.task.paused, self.shell.state.view.id))
        press()
        self.assertEqual((True, False, []), (self.task.enabled, self.task.paused, controller.started))
        self.task._entered = False
        press()
        self.assertTrue(any("停不下来" in text for text in self.says()), self.says())

    def test_nothing_is_squeezed_at_any_width(self):
        """最小 600×450。停止、换模式任何宽度都在，字一个都不能被切掉。"""
        shell, window = self.shell, self.window
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.ai.enabled = True
        for width, link, words, compact in ((600, False, False, True), (759, False, False, True), (760, True, False, True),
                                            (899, True, False, True), (900, True, True, True), (959, True, True, True), (960, True, True, False)):
            with self.subTest(width):
                window.resize(width, 450 if width == 600 else 700)
                self.now(**(self.RUN | dict(fresh=self.finds(3), pause_key="F10")))
                self.assertEqual(width, window.width())
                strip = shell.strip
                self.assertEqual((link, words, compact), (strip.link_text.isVisible(), bool(self.host.lock_button.text()), shell.nav._compact))
                for widget in (strip.stop, strip.pause, strip.agent, self.host.lock_button, shell.switch):
                    self.assertTrue(widget.isVisible() and strip.rect().contains(widget.geometry()), widget)
                self.assertGreaterEqual(strip.say.width(), 60)
                for button in shell.top.findChildren(QAbstractButton) + shell.nav.findChildren(QAbstractButton):
                    for label in button.findChildren(QLabel):
                        if label.isVisible() and label.text() and label is not strip.text:
                            self.assertGreaterEqual(label.width(), label.sizeHint().width(), f"「{label.text()}」被切掉了")
                self.assertEqual(shell.top.height(), shell.frame.y(), "提醒条盖住了下面的内容")
                self.assertGreater(shell.bench.height(), 150)


class Alerts(Shelled):
    """提醒条。"""

    def titles(self, stack):
        return [row.title.full for row in stack.rows]

    def test_two_at_most_and_the_rest_on_request(self):
        shell = self.shell
        shell.go("map")                                          # 首页自己写着「别的程序正在操作」，在那儿不再说一遍
        self.now(owner="别的程序", fresh=self.finds(1))
        self.assertEqual(2, len(shell.stack.rows))
        shell.note("a", "第三件事")
        shell.note("b", "第四件事")
        self.assertEqual((2, 112), (len(shell.stack.rows), shell.stack.height()))
        self.assertEqual("还有 2 条", shell.stack.rows[1].more.text())
        shell.stack.rows[1].more.clicked.emit()
        self.assertEqual((4, 224), (len(shell.stack.rows), shell.stack.height()))
        self.assertEqual(["第三件事", "第四件事"], self.titles(shell.stack)[2:])
        shell.stack.rows[2].buttons[-1].clicked.emit()
        env.pump()
        self.assertNotIn("第三件事", self.titles(shell.stack))
        self.now()
        self.assertEqual((1, 56), (len(shell.stack.rows), shell.stack.height()))

    def test_buttons_change_colour_with_their_words(self):
        """控件是反复用的。上一条的主按钮，换到下一条是「知道了」，颜色也要跟着换，按下去做的也是新的那件事。"""
        self.now(fresh=self.finds(1))
        row = self.shell.stack.rows[0]
        self.assertEqual([("在地图上看", "primary"), ("知道了", "secondary")], [(button.text(), button.variant) for button in row.buttons])
        self.now()
        self.shell.note("a", "说一声")
        self.assertIs(row, self.shell.stack.rows[0])
        self.assertEqual([("知道了", "secondary")], [(button.text(), button.variant) for button in row.buttons])
        self.assertFalse(row.made[1].isVisible())
        row.buttons[0].clicked.emit()
        env.pump()
        self.assertEqual([], self.shell.stack.rows)

    def test_small_windows_say_the_same_and_close_together(self):
        self.now(**(self.RUN | dict(fresh=self.finds(1))))
        frame = self.out(self.page("MapTab"))
        self.shell.refresh()
        self.assertEqual(self.titles(self.shell.stack), self.titles(frame.alerts))
        self.assertTrue(frame.stop_strip.isVisible())
        self.assertEqual(self.shell.strip.text.full, frame.stop_strip.text.full)
        with patch.object(self.shell.state, "ok_found") as known:
            frame.alerts.rows[0].buttons[-1].clicked.emit()
            known.assert_called_once_with(("k0",))
        self.now(**self.RUN)
        self.assertEqual(([], []), (self.shell.stack.rows, frame.alerts.rows))
        self.now()
        self.assertFalse(frame.stop_strip.isVisible())

    def test_a_pad_is_said_until_he_knows(self):
        from src.ui import look
        for pad in ("on", "move"):
            self.now(pad=pad, fresh=self.finds(1))
            self.assertEqual("pad", self.shell.stack.rows[0].alert.kind)
            button, = self.shell.stack.rows[0].buttons
            with patch.object(self.shell.state, "ok_pad") as known:
                button.clicked.emit()
            known.assert_called_once_with()
        self.assertEqual([], self.told)
        self.assertEqual([], self.says())

    def test_seeing_a_find_goes_to_the_map_and_clears_it(self):
        self.now(fresh=self.finds(1))
        with patch.object(type(self.page("MapTab")), "_focus_mark") as focus, patch.object(self.shell.state, "ok_found") as known:
            self.shell.stack.rows[0].buttons[0].clicked.emit()
        focus.assert_called_once_with({"region": "xysg", "x": 4100., "y": 4090.})
        known.assert_called_once_with(("k0",))
        self.assertIs(self.page("MapTab"), self.window.current_page())
        self.now(fresh=self.finds(2))
        with patch.object(type(self.page("MapTab")), "_focus_mark"), patch.object(self.shell.state, "ok_found") as known:
            self.shell.stack.rows[0].buttons[0].clicked.emit()
        known.assert_called_once_with(("k0",))                            # 看了一只，另一只还挂着

    def test_another_program_is_cut_off(self):
        self.env.executor.exclusive_owner = "别的程序"
        self.shell.go("map")
        from ok.core.events import communicate
        communicate.executor_exclusive.emit("别的程序")
        env.pump()
        self.assertEqual(["别的程序正在操作 ok-kibo"], self.titles(self.shell.stack))
        self.assertEqual([], self.says(), "框架自己那条提示不该再出")
        self.shell.stack.rows[0].buttons[0].clicked.emit()
        self.assertIsNone(self.env.executor.exclusive_owner)
        env.pump()
        self.assertEqual([], self.shell.stack.rows)

    def test_game_data_that_does_not_fit_is_said_once_and_leads_to_settings(self):
        from src.kibo.data_pack import State
        shell, old = self.shell, State("old", 7, 8, "游戏更新过了，软件带的数据还是上一版的。")
        shell._data_seen(old)
        self.assertEqual(["游戏更新过了，地形资料还是上一版的，照样能用"], self.titles(shell.stack))
        shell.stack.rows[0].buttons[0].clicked.emit()
        env.pump()
        self.assertEqual("setting", shell.bench.current)
        self.assertEqual(old.words, shell.bench.shells["about"].content.data.text())
        shell.stack.rows[0].buttons[-1].clicked.emit()             # 知道了
        env.pump()
        self.assertEqual([], shell.stack.rows)
        shell._data_seen(old)
        self.assertEqual([], shell.stack.rows, "还是这么回事，就不再提")
        shell._data_seen(State("ahead", 9, 8, "软件带的数据比你的游戏新。"))
        self.assertEqual(["软件里的资料比你的游戏新，照样能用"], self.titles(shell.stack))
        self.assertIn("先把游戏更新好", shell.notes["data"].line)
        shell._data_seen(State("fits", 9, 9, ""))
        self.assertEqual([], shell.stack.rows, "对上了，自己收掉")
        shell._data_seen(State("none", None, None, "这台电脑上没有游戏数据。"))
        shell.stack.rows[0].buttons[-1].clicked.emit()
        env.pump()
        shell._data_seen(State("none", None, 8, "这台电脑上没有游戏数据。"))
        self.assertEqual([], shell.stack.rows, "看到了游戏是哪一版，可数据还是没有，和刚才是一回事")

    def test_terrain_that_was_never_checked_on_this_server(self):
        """玩日服的：照用，但要说一声；换回国服自己收掉。"""
        from src.kibo.data_pack import State
        shell = self.shell
        shell._data_seen(State("abroad", 7, None, "你上回玩的是日服。它现在这一版的地形还没核对过。"))
        self.assertEqual(["你玩的这个服，现在这一版的地形还没核对过"], self.titles(shell.stack))
        self.assertIn("在旁边看着", shell.notes["data"].line)
        shell._data_seen(State("fits", 7, 7, ""))
        self.assertEqual([], shell.stack.rows)

    def test_game_data_missing_for_another_reason_is_said_again(self):
        """点过「知道了」的是「软件没带数据」。后来带了，却因为硬盘满没装上；或者装上过又没了：都不是同一回事，要再说。"""
        from src.kibo.data_pack import State
        shell, none = self.shell, State("none", None, 8, "这台电脑上没有游戏数据。")
        shown = lambda: [title for title in self.titles(shell.stack) if "游戏数据" in title]

        def known():
            shell.stack.rows[0].buttons[-1].clicked.emit()
            env.pump()
        shell._data_seen(none)
        known()
        with patch("src.kibo.data_pack.why", return_value="硬盘满了。"):
            shell._data_seen(none)
            self.assertEqual(1, len(shown()), "这回腾出地方就能用")
            known()
            shell._data_seen(none)
            self.assertEqual([], shown())
        shell._data_seen(State("fits", 8, 8, ""))
        shell._data_seen(none)
        self.assertEqual(1, len(shown()), "好过以后又没了")

    def test_pages_that_said_there_was_none_start_over_when_the_data_comes(self):
        """包要展开十来秒，人多半已经翻到养成、仓库那几页了，写着「没有资料」。它们自己只看存盘的东西变没变，装好了得有人叫一声。"""
        from src.kibo.data_pack import State
        from src.ui.panels import p_ai, p_raise, p_stats
        from src.ui.panels.p_box import Reading
        shell = self.shell
        shell.go("box")
        env.pump()
        self.assertTrue([one for one in shell.widgets.values() if isinstance(one, Reading)])
        shell.game_data = None
        with patch.object(p_raise.Desk, "data_came") as grow, patch.object(p_stats, "data_came") as count, patch.object(Reading, "data_came") as box, \
                patch.object(p_ai.Mind, "data_came") as ai:
            for data, times in ((State("none", None, None, "没有。"), 0), (State("fits", 7, 7, ""), 1), (State("fits", 7, 7, ""), 1), (State("old", 7, 8, "旧的。"), 1), (State("fits", 8, 8, ""), 2)):
                with self.subTest(data=data[:3]):
                    shell._data_seen(data)
                    self.assertEqual([times] * 3, [grow.call_count, count.call_count, ai.call_count])
                    self.assertEqual(times > 0, box.called)

    def test_eggs_are_counted_again_once_the_data_is_put_right(self):
        """地形数据坏了时数到的是没有；重装好以后蛋的记录没变，也要重数。"""
        from src.kibo import data_pack, egg_sightings
        shell = self.shell
        with patch.object(egg_sightings, "todo", return_value=[]) as todo, patch.object(data_pack, "busy", return_value=False), \
                patch.object(data_pack, "changes", return_value=1001) as changes:
            self.assertEqual((), shell._eggs_known())
            todo.return_value = [1, 2]
            self.assertEqual((), shell._eggs_known())
            changes.return_value += 1
            self.assertIn(("xysg", 2), shell._eggs_known())

    def test_game_data_is_looked_at_when_the_window_opens(self):
        from src.kibo.data_pack import State
        with patch("src.kibo.data_pack.state", return_value=State("none", None, None, "这台电脑上没有游戏数据。")):
            self.rebuild()
            shell = self.window._kibo_shell
            self.seen_data(shell)
        self.assertIn("这台电脑上没有游戏数据，有几样先用不了", self.titles(shell.stack))

    def seen_data(self, shell):
        until = time.monotonic() + 20
        while shell._looking.busy and time.monotonic() < until:
            env.pump(.02)

    def test_looking_for_the_game_data_again(self):
        """硬盘满了没装上，腾出地方以后在设置里点一下就行，不用重开软件。装的那十来秒写着正在找，按钮点不动。"""
        from threading import Event
        from src.kibo.data_pack import State
        shell, go, said = self.shell, Event(), []
        shell._data_seen(State("none", None, 8, "这台电脑上没有游戏数据。硬盘满了。"))
        shell.go("setting")
        env.pump(.05)
        block = shell.bench.shells["about"].content
        with patch("src.kibo.data_pack.again", side_effect=lambda: said.append("重装") or go.wait(20)):
            block.data_again.clicked.emit()
            env.pump(.05)
            self.assertEqual(("正在找。要重新装的话，得等十来秒。", False), (block.data.text(), block.data_again.isEnabled()))
            go.set()
            self.seen_data(shell)
        shell.beat()
        env.pump()
        self.assertEqual((["重装"], "游戏数据和你的游戏对得上。", False), (said, block.data.text(), block.data_again.isVisible()))
        self.assertEqual([], [title for title in self.titles(shell.stack) if "数据" in title])

    def test_game_data_is_looked_at_again_when_something_changed(self):
        """游戏是哪一版，软件打开以后、开游戏之前、游戏关上以后才看得到，每看一眼都写下来。别的页上点「再找一次」，装好了这里也要跟着变。"""
        from src.kibo import game_version
        shell = self.shell
        with TemporaryDirectory() as folder, patch.object(game_version, "STORE", Path(folder) / "game_version.json"), \
                patch.object(game_version, "SERVER", Path(folder) / "game_server.json"), patch.object(game_version, "CHOICE", Path(folder) / "choice.json"), \
                patch.object(shell, "look_at_data") as look, patch("src.kibo.data_pack.busy", return_value=False) as busy:
            shell._version_at = (0, 0, 0)
            shell.beat()
            look.assert_not_called()
            game_version.STORE.write_text('{"version": 8}', "utf-8")
            shell.beat()
            shell.beat()
            look.assert_called_once_with()
            busy.return_value = True
            shell.beat()
            shell.beat()
            look.assert_called_once_with()
            busy.return_value = False
            shell.beat()
            shell.beat()
            self.assertEqual(2, look.call_count)
            game_version.choose("zh-CN")                 # 他自己选了是哪个服，也算变了
            shell.beat()
            shell.beat()
            self.assertEqual(3, look.call_count)

    def test_new_version(self):
        with patch.object(type(self.window), "_update_to_version") as update:
            self.window.about_tab.update_card.new_version_available.emit("1.9.0")
            self.window.about_tab.update_card.update_available_changed.emit(True)
            self.assertIn("1.9.0", self.shell.stack.rows[0].line.full)
            self.assertFalse(self.shell.nav.item("setting").dot.isHidden())
            self.now(**self.RUN)
            self.shell.stack.rows[0].buttons[0].clicked.emit()
            update.assert_not_called()                           # 正在跑图，装了就停了
            self.now()
            self.shell.stack.rows[0].buttons[0].clicked.emit()
            update.assert_called_once()
        self.assertEqual([], self.says()[1:])

    def test_new_version_when_opened_from_the_icon(self):
        """从图标打开的换不了自己：只说怎么换，设置里那个「更新」点了也是这一句。"""
        from src.kibo import launcher_version
        with patch.object(type(self.window), "_update_to_version") as update, patch.object(launcher_version, "by_icon", True), \
                patch.object(launcher_version, "_launcher_open", return_value=True) as busy:
            self.window.about_tab.update_card.new_version_available.emit("1.9.0")
            row = self.shell.stack.rows[0]
            self.assertIn("1.9.0", row.line.full)
            self.assertIn("ok-kibo 启动器", row.line.full)
            self.assertEqual(["知道了"], [button.text() for button in row.buttons])
            row.buttons[0].clicked.emit()
            self.assertEqual([], self.titles(self.shell.stack))
            self.shell._do_update("1.9.0")
            self.assertIn("ok-kibo 启动器", self.shell.stack.rows[0].line.full)
            update.assert_not_called()
            busy.return_value = False                            # 启动器没开着的，说清楚会先关掉，再请它换
            self.shell.on_update("1.9.0")
            row = self.shell.stack.rows[0]
            self.assertIn("软件会先关掉", row.line.full)
            self.assertIn("启动应用", row.line.full)
            row.buttons[0].clicked.emit()
            update.assert_called_once_with("1.9.0")

    def test_asked_from_the_settings_page_it_is_said_first(self):
        """从图标打开的，设置里点「去更新」只把话摆出来，提醒条上那一颗才换。"""
        from src.kibo import launcher_version
        from src.ui.ui_state import Button
        with patch.object(type(self.window), "_update_to_version") as update, patch.object(launcher_version, "by_icon", True), \
                patch.object(launcher_version, "_launcher_open", return_value=False):
            self.shell.do(Button("", "ask_update", "1.9.0"))
            update.assert_not_called()
            row = self.shell.stack.rows[0]
            self.assertIn("软件会先关掉", row.line.full)
            row.buttons[0].clicked.emit()
            update.assert_called_once_with("1.9.0")

    def test_what_he_saw_is_kept_before_the_launcher_ends_us(self):
        """启动器换新版是直接结束软件的，「看过的地方」最后那一段要先存。没换成的，「帮我盯着」接着盯。"""
        from src.kibo import watch
        card, order, spy = self.window.about_tab.update_card, [], watch.shared()

        def ask(_window, _version):
            order.append("换")
            card._busy = busy
        self.addCleanup(setattr, card, "_busy", False)
        with patch.object(type(self.window), "_update_to_version", ask), patch.object(spy, "state", lambda: watch.Watching(on)), \
                patch.object(spy, "stop", lambda **how: order.append(("存", how))), patch.object(spy, "start", lambda: order.append("接着盯")):
            for on in (True, False):
                with self.subTest(on=on):
                    order.clear()
                    busy = True
                    self.shell._do_update("1.9.0")
                    self.assertEqual([("存", dict(handover=True)), "换"], order)
                    card._update_finished.emit((False, "timeout"))
                    self.assertEqual(["接着盯"] * on, order[2:])
                    card._update_finished.emit((False, "timeout"))
                    self.assertEqual(["接着盯"] * on, order[2:], "只接一次")
            on, busy = True, False                               # 根本没开始换：没有「换完了」那一声
            order.clear()
            self.shell._do_update("1.9.0")
            self.assertEqual([("存", dict(handover=True)), "换", "接着盯"], order)

    def test_what_happened_while_away(self):
        shell = self.shell
        with patch.object(shell.state, "while_away", return_value="你不在的时候：跑完了 2 趟") as asked:
            shell._app_state(Qt.ApplicationState.ApplicationInactive)
            shell._app_state(Qt.ApplicationState.ApplicationActive)
            asked.assert_not_called()                            # 刚走开就回来，不啰嗦
            shell._app_state(Qt.ApplicationState.ApplicationInactive)
            shell._app_state(Qt.ApplicationState.ApplicationHidden)
            shell._away -= timedelta(minutes=11)
            shell._app_state(Qt.ApplicationState.ApplicationActive)
        self.assertEqual(["你不在的时候：跑完了 2 趟"], self.titles(shell.stack))


class OldHome(Shelled):
    """首页退回旧样子时：「去处理」「接着跑」用状态条下面的小卡，旧引导也要在。"""

    def setUp(self):
        with_old_home(self)
        super().setUp()

    def test_the_guide_waits_to_be_asked(self):
        """旧引导不自己弹、不往顶栏放按钮，但首页上「第一次用」点了要有反应。"""
        guide = self.window._kibo_guide
        self.assertFalse(guide.isVisible() or guide._first)
        self.assertLess(self.window.run_bar.layout().indexOf(guide.entry), 0)
        self.page("HomeTab").first.clicked.emit()
        self.assertTrue(guide.isVisible())
        self.assertTrue(self.window.rect().contains(guide.geometry()))
        self.assertFalse(guide.geometry().intersects(QRect(self.shell.strip.mapTo(self.window, QPoint(0, 0)), self.shell.strip.size())), "盖住了停止")

    def test_risk_is_pointed_at_and_never_ticked(self):
        from src.ui.ui_state import Button
        self.shell.go("ai")
        self.shell.do(Button("开始跑图", "start_run"))
        env.pump()
        home = self.page("HomeTab")
        self.assertIs(home, self.window.current_page())
        self.assertTrue(self.host.hint.flashing())
        self.assertFalse(home.agree.isChecked())
        self.assertIsNot(True, self.task.config.get(RISK))
        self.assertFalse(self.task.enabled)

    def test_card_shows_the_steps_and_its_buttons_work(self):
        shell = self.shell
        self.now(**self.HELP)
        shell.strip.help.clicked.emit()
        card = shell.card
        self.assertTrue(card.isVisible() and self.window.rect().contains(card.geometry()))
        words = [label.text() for label in card.findChildren(QLabel) if label.isVisible()]
        view = shell.state.view
        for step in view.steps:
            self.assertIn(step.text, words)
        with patch("src.ui.actions.resume_run", return_value="") as resume:
            next(b for b in card.findChildren(QAbstractButton) if b.text() == view.main.text).clicked.emit()
        resume.assert_called_once_with(12, self.window, None, False)
        self.assertFalse(card.isVisible())

    def test_words_change_but_the_buttons_stay(self):
        """跑图时这张卡每几秒换一次字。连按钮一起换掉的话，正按着的那一下就白点了。"""
        shell = self.shell
        self.now(**self.RUN)
        shell.open_card()
        buttons = shell.card.findChildren(QAbstractButton)
        self.now(**(self.RUN | dict(seg=13, pct=33)))
        shell.card.fill(shell.state.view)
        self.assertEqual(buttons, shell.card.findChildren(QAbstractButton))
        self.assertIn(shell.state.view.line, [label.text() for label in shell.card.texts])
        self.now(**self.HELP)
        shell.card.fill(shell.state.view)
        self.assertNotEqual(buttons, shell.card.findChildren(QAbstractButton))
        from src.ui.hunting import Hunting
        self.now(phase="stopping", flown="hunt", where="desk", live="card", hunt=Hunting("甲", tier="灵之星流", closing=True))
        shell.card.fill(shell.state.view)
        self.assertIn("马上放手", [button.text() for button in shell.card.findChildren(QAbstractButton)], "大按钮点不动了，这张小卡上也得放得了手")


class OldPages(Shelled):
    """AI、自动跑图、帮助、设置退回旧样子：照 registry.py 里写着的办法换上那几行。外壳不用改，该去哪还去得到。"""
    tabs = [env.HOME, env.AGENT]

    def setUp(self):
        from src.ui.panels import registry
        source = Path(registry.__file__).read_text("utf-8")
        rows = re.findall(r"^#     (_old\(.*\)),$", source, re.M)
        self.assertEqual(5, len(rows))
        agent, guard = (next(row for row in rows if name in row) for name in ('"AgentPanel"', '"HabitatCycleTab"'))
        rows = [row for row in rows if row not in (agent, guard)]
        changed = source.replace("    AUTO,\n", "").replace("    HELP,\n    SETTING,\n", "".join(f"    {row},\n" for row in rows))
        changed = changed.replace("    AI,\n", f"    {agent},\n").replace(', "AgentPanel": "ai"', "")
        changed = changed.replace("    HUNT,\n", f"    {guard},\n").replace(',\n           "HabitatCycleTab": "hunt"', "")
        self.assertTrue(agent in changed and guard in changed and '": "hunt"}' not in changed)
        with_registry(self, changed)
        super().setUp()

    def test_jumps_still_land_somewhere(self):
        shell, window = self.shell, self.window
        self.assertIsNotNone(shell)
        self.assertEqual(["首页", "发现", "每天刷新", "挂机单子", "配队养成", "小工具", "功能包", "仓库家园", "AI", "任务列表", "运行日志", "截图和认字检查", "统计", "设置", "关于"], [shell.nav.item(key).text() for key in shell.nav.keys()],
                         "通知那一页这里没有：假的框架没登记那组设置")
        self.assertTrue(window.show_task(self.task))
        self.assertIs(window.tasks_page, window.current_page())
        shell.do(types.SimpleNamespace(do="pick_hotkey", arg=None))
        self.assertIs(window.setting_tab, window.current_page())
        window.navigate_tab("about")
        self.assertIs(window.about_tab, window.current_page())
        window.about_tab.update_card.update_available_changed.emit(True)
        self.assertFalse(shell.nav.item("about").dot.isHidden())
        shell.go("ai")
        self.assertIs(self.page("AgentPanel"), window.current_page())


class Help(Shelled):
    """要帮忙的那几样按钮。"""

    def test_going_to_the_game_keeps_the_steps_for_coming_back(self):
        """三步里的第一步就是去后台桌面。去了就翻篇的话，回来找不到「好了，接着跑」。"""
        from src.ui.ui_state import Button
        self.window.child_session_tab = child = ChildPage()
        self.window.add_page(child, "monitor", "子会话", "run")
        self.shell.widgets["screen"] = child
        with patch.object(self.shell.state, "dismiss") as over:
            self.now(**self.HELP)
            self.shell.do(Button("", "go_game"))
            over.assert_not_called()
            self.now(ending="found_stop", caught=self.finds(1)[0], maps=("xysg",), seg=3, total=9)
            self.shell.do(Button("", "go_game"))
            over.assert_called_once()

    def test_going_to_a_game_that_is_not_open_says_so(self):
        """用自己的桌面玩，游戏没开着：没有窗口可切。点了不能一声不响；叫他再来点的那颗按钮，也不能当场就没了。"""
        from src.ui.panels import shell as module
        from src.ui.texts import t
        for more in (self.HELP, dict(ending="found", caught=self.finds(1)[0], maps=("xysg",), seg=3, total=9)):
            self.now(**(more | dict(where="desk")))
            self.shell._said.clear()
            with patch.object(module, "native", env.NS(live=lambda: True)), patch.object(self.shell.state, "dismiss") as over:
                self.shell._do_go_game(None)
            env.pump()
            self.assertEqual(t("toast.game_closed"), self.says()[-1])
            over.assert_not_called()

    def test_opening_the_desk_again_really_starts_the_helper(self):
        """截图助手自己起过两次没起来的，要等人点头才再起。按钮上写着「软件重新连一次」，点了就得真去起，不然干等一分钟又回到这颗按钮。"""
        from src.kibo import helpers_alive
        from src.ui import actions
        for failed, again in (("", 0), (helpers_alive.FAILED, 1)):
            keeper = MagicMock(failed=failed)
            with self.subTest(failed=failed), patch.object(helpers_alive, "KEEPER", keeper), patch.object(actions, "resume_run", return_value="") as run:
                self.shell.do(ui_button("reconnect", 2))
                self.assertEqual((again, 1), (keeper.again.call_count, run.call_count))

    def test_every_button_the_state_machine_can_hand_out_is_handled(self):
        """ui_state 里写到的每一个 do，要么 actions 管，要么外壳有对应的一个。"""
        from src.ui import actions, ui_state
        source, handed = Path(ui_state.__file__).read_text("utf-8"), set()

        def either(node):
            """写成「甲 if … else 乙」的两个都算，中间比较用的字不算。"""
            if isinstance(node, ast.IfExp):
                return either(node.body) | either(node.orelse)
            return {node.value} if isinstance(node, ast.Constant) and isinstance(node.value, str) else set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Button" and len(node.args) > 1:
                handed |= either(node.args[1])
        handed |= set(re.findall(r'do="(\w+)"', source)) | {
            "show_risk", "pick_where", "pick_hotkey", "game_done", "first_back", "go_game", "see_found", "quit", "reconnect", "restart_admin",
            "watch_off", "go_help", "see_place", "ok_found", "cut_owner"}
        mine = {"start_run", "resume_run", "look_rest", "fetch_eggs", "do_daily", "look_again", "stop_all", "cancel_count"}
        self.assertTrue(mine <= handed)
        self.assertEqual([], [do for do in sorted(handed - mine) if do and not hasattr(self.shell, f"_do_{do}")])
        self.assertIsNone(actions.press(env.NS(do="go_help", arg=None)))


class Explains(Shelled):
    """养成页的「让 AI 讲讲」：外壳替它去问，答了放回去。AI 是假的，不联网。"""
    mode = "advanced"

    def setUp(self):
        super().setUp()
        from src.ui.panels import p_ai, p_raise
        self.mind, self.desk, self.asked = p_ai.mind(), p_raise.desk(), []
        self.brief, self.topic, self.checks = ("讲讲", "软件算好的"), "这一份", []
        self.enterContext(patch.object(type(self.mind), "step", lambda _mind: 0))
        self.enterContext(patch.object(type(self.desk), "brief", lambda _desk, _about: self.brief))
        self.enterContext(patch.object(type(self.desk), "topic", lambda _desk, _about: self.topic))
        self.enterContext(patch.object(type(self.mind), "check", lambda _mind: self.checks.append(1)))
        self.enterContext(patch.object(type(self.mind), "ask", self.ask))
        self.addCleanup(lambda: (setattr(self.mind, "talk", None), setattr(self.mind, "around", None), setattr(self.desk, "ai", ""), setattr(self.desk, "cost", ""), setattr(self.desk, "held", False),
                                 self.desk.words.clear()))
        self.mind.talk = self.mind.around = None                    # 前面哪一组翻开过 AI 页，会留着看过的
        self.mind.changed.emit()

    def ask(self, why, make, about=""):
        from src.ui.panels.p_ai import Talk
        if self.mind.asking():
            return "busy"
        self.asked.append(why)
        self.mind.talk = Talk(why, about, *make(), stage="asking")
        self.mind.changed.emit()
        return ""

    def answer(self, ok=True, text="先刷书。", kind=""):
        talk = self.mind.talk
        talk.answer = env.NS(ok=ok, text=text, kind=kind, used=(env.NS(text="今天能用 240 体力"),), doubts=(("一共 99 天", ("99",)),))
        talk.stage = "done"
        self.mind.changed.emit()

    def do(self, about="plan"):
        self.shell.do(env.NS(do="ask_ai", arg=about))

    def test_asked_waited_and_put_there(self):
        self.assertEqual("ready", self.desk.ai)
        self.do()
        self.assertEqual((["讲讲养成方案"], "plan"), (self.asked, self.desk.ai))
        self.do("team")
        self.assertIn("上一个还没答完。先等一等，或者点「不等了」。", self.says())
        self.answer()
        said = self.desk.words["plan"]
        self.assertEqual(("先刷书。", ("今天能用 240 体力",), ("一共 99 天",), "ready"), (said.text, said.basis, said.doubts, self.desk.ai))
        self.do("team")
        self.answer(text="第一队最稳。")
        self.assertEqual("第一队最稳。", self.desk.words["team"].text)

    def test_ticked_one_off_while_waiting(self):
        """等的时候在「今天该刷」勾掉一样：说明里的数跟着变了，方案还是那一份。答了照样放上来，不能把花了钱的那段扔掉。"""
        self.do()
        self.brief = ("讲讲", "勾掉一样以后的说明")
        self.answer()
        self.assertEqual("先刷书。", self.desk.words["plan"].text)

    def test_price_is_known_without_opening_the_ai_page(self):
        """按钮上先写大约多少钱。没翻过 AI 页也要知道：外壳替它看一眼，只看一回，看不成不能没完没了。"""
        self.assertEqual(([1], ""), (self.checks, self.desk.cost))
        self.mind.changed.emit()
        self.assertEqual([1], self.checks)
        self.mind.around = env.NS(price=env.NS(money="约 0.03 元"))
        self.mind.changed.emit()
        self.assertEqual("约 0.03 元", self.desk.cost)

    def test_changed_while_waiting(self):
        self.do()
        self.topic = "又改过的"
        self.answer()
        self.assertNotIn("plan", self.desk.words)
        self.assertIn("你刚才又改过，AI 讲的是改之前的，就没放上来。想听再点一次。", self.says())

    def test_did_not_work_out(self):
        from src.kibo.ai import providers
        self.do()
        self.answer(ok=False, text="连不上它。")
        self.assertIn("连不上它。", self.says())
        self.do()
        self.answer(ok=False, text="停下了，不等它了。", kind=providers.STOPPED)
        self.assertNotIn("停下了，不等它了。", self.says(), "自己点的，不用再说一遍")
        self.assertEqual("ready", self.desk.ai)

    def pricey(self):
        """算出来有点贵，要他先点头。"""
        self.do()
        self.mind.talk.stage = "price"
        self.mind.changed.emit()

    def test_a_bit_expensive_takes_him_to_say_yes(self):
        with patch.object(self.window, "isActiveWindow", return_value=True):
            self.pricey()
            self.assertEqual(("ai", True), (self.shell.bench.current, self.desk.held))
            self.shell.go("raise")
            self.mind.changed.emit()
            self.assertEqual("raise", self.shell.bench.current, "他先不答、翻去别处了，不能再拽回来")
        self.mind.talk.stage = "asking"
        self.mind.changed.emit()
        self.assertEqual(("plan", False), (self.desk.ai, self.desk.held))

    def test_a_bit_expensive_while_he_is_in_the_game(self):
        """价钱是后台算的，算好时人可能已经切去游戏：不能把主窗口弹到前面，也不翻页。放一条提醒，回来点一下再去答；答过了就收掉。"""
        said = lambda: [alert.title for alert in self.shell.alerts]
        with patch.object(self.window, "isActiveWindow", return_value=False), patch.object(self.shell, "_come") as come:
            self.pricey()
            come.assert_not_called()
        self.assertEqual("home", self.shell.bench.current)
        self.assertIn("有点贵，先等你点头。", said())
        press, = [button for alert in self.shell.alerts if alert.title == "有点贵，先等你点头。" for button in alert.buttons if button.text == "去看看"]
        self.shell.do(press)
        self.assertEqual("ai", self.shell.bench.current)
        self.answer()
        self.assertNotIn("有点贵，先等你点头。", said())

    def test_only_where_the_ai_page_is(self):
        self.window._kibo_mode.choose("simple")
        self.mind.changed.emit()
        self.assertEqual("", self.desk.ai)


class Eggs(Shelled):
    """去捡蛋的那种趟，在外壳里走一遍。"""
    PICKING = dict(phase="run", flown="eggs", picking="弗利斯城邦", egg=(3, 21), maps=("fls",))

    def test_said_everywhere_and_quitting_does_not_call_it_a_run(self):
        self.now(**self.PICKING)
        self.assertEqual("正在捡蛋：第 3/21 个", self.shell.strip.text.full)
        self.assertEqual("正在捡蛋：第 3/21 个", self.window.tray.toolTip())
        self.window.basic_global_config[TO_TRAY] = True
        self.window.close()
        env.pump()
        self.assertIn("软件还在忙", self.shell._ask.title_label.text())
        self.shell._ask.reject()

    def test_goes_on_with_what_is_left(self):
        from src.ui import actions
        self.now(ending="stopped", flown="eggs", picking="弗利斯城邦", maps=("fls",), told="没捡完（中途停止了）：弗利斯城邦，捡到 3 个。")
        with patch.object(actions, "fetch_eggs", return_value="") as go:
            self.shell.do(self.shell.state.view.main)
            self.shell.do(ui_button("reconnect", "弗利斯城邦"))
        self.assertEqual(["弗利斯城邦"] * 2, [call.args[0] for call in go.call_args_list])

    def test_agreement_taken_back(self):
        """同意书后来收回了：去地图那一页，说清楚在哪点，不能按了没反应。"""
        from src.ui import actions
        with patch.object(actions, "fetch_eggs", return_value="first"):
            self.shell.do(ui_button("fetch_eggs", "弗利斯城邦"))
        self.assertIs(self.page("MapTab"), self.window.current_page())
        self.assertIn("让软件自己去捡蛋，要你先点头。点地图下面的「去捡蛋」。", self.says())


    def test_not_ready_on_this_server(self):
        """首页「再去一趟」：这个服还不能捡，说清是哪个服、能做什么，不能按了没反应。"""
        from src.ui import actions
        with patch.object(actions, "fetch_eggs", return_value="abroad"), patch("src.kibo.game_version.server", return_value="ja"):
            self.shell.do(ui_button("fetch_eggs", "弗利斯城邦"))
        self.assertIn("日服现在只能跑图、捡蛋、捡每日宝箱、反复打奇波（游戏里的文字是简体中文的才行），别的还没做好", self.says()[0])


class GoThere(Shelled):
    """去一个地方的那种趟：没去成、要人帮忙、自己停了，大按钮是再去那一处，不是跑整张图。"""

    def test_goes_to_the_same_place_again(self):
        from src.kibo import goto
        from src.ui import actions
        goal = goto.Goal("xysg", 4000., 4000., "唤雷遗迹传送点")
        with patch.object(goto, "read_order", lambda: goal), patch.object(actions, "go_to", return_value="") as go, patch.object(actions, "start_run") as run:
            for more in (dict(ending="stopped"), dict(ending="help:dropped"), dict(ending="help:desk")):
                self.now(flown="goto", maps=("xysg",), **more)
                self.shell.do(self.shell.state.view.main)
            self.assertEqual([(goal, self.window)] * 3, [call.args for call in go.call_args_list])
            go.return_value = "busy"
            self.shell.do(ui_button("go_again"))
            self.assertIn("软件正忙着，先停下才能开始", self.says(), "没开始成的也要说")
            go.side_effect = PermissionError
            self.shell.do(ui_button("go_again"))
            self.assertIn("没存下来，看看硬盘满没满，再点一次。", self.says())
            run.assert_not_called()

    def test_closing_the_window_does_not_call_it_a_run(self):
        self.now(phase="run", flown="goto", going="唤雷遗迹传送点", maps=("xysg",))
        self.window.basic_global_config[TO_TRAY] = True
        self.window.close()
        env.pump()
        self.assertIn("软件还在忙", self.shell._ask.title_label.text())
        self.shell._ask.reject()

    def test_forgotten_where_to(self):
        from src.kibo import goto
        from src.ui import actions
        with patch.object(goto, "read_order", side_effect=ValueError("还没说要去哪。")), patch.object(actions, "go_to") as go:
            self.shell.do(ui_button("go_again"))
        go.assert_not_called()
        self.assertIs(self.page("MapTab"), self.window.current_page())
        self.assertIn("不记得刚才要去哪了，在「地图」上再点一次。", self.says())


def ui_button(do, arg=None):
    from src.ui.ui_state import Button
    return Button("", do, arg)


class Refused(Shelled):
    """点了开始却没开始成，把人带到要改的地方。"""

    def press_start(self):
        from src.ui.ui_state import Button
        self.shell.do(Button("开始跑图", "start_run"))
        env.pump()

    def test_risk_is_pointed_at_and_never_ticked(self):
        self.shell.go("ai")
        self.press_start()                                       # 第一次用，还没走到打勾那一步：带到首页，照着一步步做
        self.assertEqual("home", self.shell.bench.current)
        self.assertTrue(self.host.hint.flashing())
        self.assertTrue(self.shell.start.option_buttons[0].isVisible())
        self.assertFalse(self.shell.start.agree.isChecked())
        self.assertIsNot(True, self.task.config.get(RISK))
        self.assertFalse(self.task.enabled)

    def test_no_working_stop_key_opens_the_setting(self):
        self.task.config[RISK] = True
        self.env.devices.capture = "WGC"
        self.window.run_bar._kibo_hotkey_ok = False
        self.press_start()
        self.assertEqual("setting", self.shell.bench.current)
        self.assertTrue(self.host.hint.flashing(), "闪一下「快捷键」那一块，不用自己找")
        self.assertTrue(any("F9" in text for text in self.says()), self.says())
        self.assertFalse(self.task.enabled)


    def test_nothing_left_to_carry_on(self):
        """按钮上还写着接着跑，今天却没有哪一趟接得上了（刚过凌晨 4 点）：要说一句，不能点了一声不响。"""
        from src.ui.texts import TEXTS
        from src.ui.ui_state import Button
        self.task.config[RISK] = True
        with patch("src.ui.actions.resume_run", return_value="day"):
            self.shell.do(Button("接着跑", "resume_run", 2))
        env.pump()
        self.assertEqual([TEXTS["toast.new_day"]], self.says())


class CameUp(Shelled):
    """从 1.0.8 升上来的人：说一声界面和飞法换了，只说一次。"""

    def setUp(self):
        from src.ui import ok_patches
        ok_patches.bad_settings.append("KiboRouteTask")
        self.addCleanup(ok_patches.bad_settings.clear)
        super().setUp()

    def greet(self, ran, **facts):
        """这样的人打开软件，提醒条上说什么。没说是 None。"""
        self.now(**facts)
        self.shell.notes.pop("hello", None)
        with patch.object(self.shell.state.index, "ran_before", ran):
            self.shell._greet()
        return (note := self.shell.notes.get("hello")) and (note.title, note.line)

    def test_told_once_that_flying_changed(self):
        from src.ui.texts import TEXTS
        fly = TEXTS["mode.hello_fly"]
        for ran, low, told in ((True, 15, (TEXTS["mode.hello"], fly)), (True, None, (TEXTS["mode.hello"], "")), (False, 15, None)):
            with self.subTest(ran=ran, low=low):
                self.shell.prefs.put(seen={})
                self.assertEqual(told, self.greet(ran, low=low))
                self.assertIsNone(self.greet(ran, low=low), "只说一次")
        for name in ("auto.h_rec", "nav_adv.auto", "strip.advanced"):
            self.assertIn(f"「{TEXTS[name]}」", fly, "写的是界面上真有的字")

    def test_says_where_the_put_away_pages_really_are(self):
        """收起来的几页在「帮助」的「更多工具」里，那一块只有进阶有。光说「帮助」，用简易的人翻遍了也找不到。"""
        from src.ui.panels import registry
        from src.ui.texts import TEXTS
        self.assertEqual(registry.ADVANCED, registry.PANELS["check"].modes)
        self.assertIn(f"{TEXTS['strip.advanced']}的「{TEXTS['nav.help']}」", TEXTS["mode.hello"])

    def test_settings_that_could_not_be_read(self):
        """设置坏了换成默认，不能一声不吭：他以为还是照原来的跑。"""
        self.assertEqual("有 1 份设置坏了，这次用的是默认的", self.shell.notes["settings_bad"].title)


class StartupLost(Shelled):
    """以前的版本把别的软件的开机自启弄丢了：问一声，点了「恢复」才动。"""

    @staticmethod
    def parts():
        from src.ui.panels import shell
        return shell

    def look(self, found):
        with patch.object(self.parts().startup_apps, "leaked", return_value=found):
            self.shell._look_at_startup()
            self.wait(lambda: not self.shell._startup.busy)

    def wait(self, ready):
        for _ in range(200):
            if ready():
                return
            env.pump(.02)
        self.fail("后台那件事没做完")

    def test_nothing_to_say(self):
        self.look(())
        self.assertNotIn("startup", self.shell.notes)

    def test_asks_then_repairs(self):
        self.look(("mine", "everyone"))
        note = self.shell.notes["startup"]
        self.assertEqual(["startup_fix", "startup_own"], [one.do for one in note.buttons])
        with patch.object(self.parts().startup_apps, "repair", return_value=False):
            self.shell.do(note.buttons[0])
            self.wait(lambda: not self.shell._startup.busy)
        self.assertEqual("开机自动打开还没恢复好", self.shell.notes["startup"].title)
        with patch.object(self.parts().startup_apps, "repair", return_value=True):
            self.shell.do(self.shell.notes["startup"].buttons[0])
            self.wait(lambda: not self.shell._startup.busy)
        self.assertNotIn("startup", self.shell.notes)

    def test_his_own_choice_is_not_asked_again(self):
        self.look(("mine",))
        self.shell.do(self.shell.notes["startup"].buttons[1])
        self.assertNotIn("startup", self.shell.notes)
        self.look(("mine",))
        self.assertNotIn("startup", self.shell.notes)


class SignedOut(Shelled):
    """号被退出来以后，从状态机真走到屏幕上，不手搓那一屏。手搓的漏过一次：没给跑图打过勾的人，关掉再开，大按钮点了没反应。"""

    def setUp(self):
        super().setUp()
        from src.kibo import kicked
        from src.kibo.records import BEIJING
        from src.kibo.run_index import RunIndex
        from src.ui.ui_state import Raw
        self.out, self.state = kicked.Out("kicked", "重复登录"), self.shell.state
        self.state.timer.stop()
        self.state.index = self.state.tracker.index = RunIndex(self.enterContext(TemporaryDirectory()))       # 记的几趟别留给后面的测试
        self.state.index.ran_before = True
        self.raw = Raw(1000., datetime(2026, 12, 21, 21, tzinfo=BEIJING), choice="两图都跑", back=True, hotkey="F9")
        self.state.read = lambda: self.raw

    def look(self, seconds=1., **more):
        self.raw = replace(self.raw, clock=self.raw.clock + seconds, now=self.raw.now + timedelta(seconds=seconds), **more)
        self.state.tick()
        self.shell.refresh()
        env.pump()
        return self.state.view

    def test_opened_again(self):
        start = self.shell.start
        with patch("src.ui.actions.start_run", return_value="") as run:
            self.assertEqual("help", self.look(risk=True, out=self.out).id)
            self.shell.do(self.state.view.main)
            run.assert_called_once()
        got = self.look(risk=False)
        self.assertEqual(("need", True), (got.id, start.risk.isVisible()), "没打过勾：先看到要打的那个勾")
        self.assertEqual(["out"], [one.kind for one in self.shell.stack.alerts if one.kind in ("help", "out")], "为什么停，挂在上面")
        self.shell.do(got.main)
        env.pump()
        self.assertTrue(self.host.hint.flashing())
        self.assertFalse(start.agree.isChecked(), "绝不替人打勾")

    def test_not_today(self):
        """点「今天不跑了」，那一屏收起来，下一拍也不回来。为什么停还写着。"""
        self.assertEqual("今天不跑了", self.look(risk=True, out=self.out).second.text)
        self.shell.do(self.state.view.second)
        for _ in range(2):
            self.assertEqual(("ready", "这个号在别的设备上登录了"), (self.look().id, self.state.view.say))

    def test_he_came_back_by_himself(self):
        """他自己登回来在玩：红的那一屏没了，提醒条平平常常说一句软件还停着，点「知道了」就收。闸照样关着。"""
        shown = lambda: [(one.kind, one.title) for one in self.shell.stack.alerts if one.kind in ("help", "out", "still")]
        self.look(risk=True, here=None, out=self.out)
        self.look(here=(4000, 4000))
        self.assertEqual("help", self.state.view.id)
        self.assertEqual("ready", self.look(5).id)
        self.assertEqual([("still", "软件还停着")], shown())
        row = next(row for row in self.shell.stack.rows if row.alert.kind == "still")
        self.assertTrue(row.isVisible())
        self.shell.do(row.alert.buttons[0])
        self.look()
        self.assertEqual(("ready", []), (self.state.view.id, shown()))

    def test_consent_taken_back_while_it_waits_for_him(self):
        """刚说完一件事的那几屏上没有打勾的地方。跑图的勾没打过、收回了，点大按钮要换成「还差一步」，不能只闪一下边。打好了，号被退出来的那一屏还要摆回来。"""
        from src.kibo import kicked
        from src.ui.ui_state import Chore
        flown = dict(enabled=True, running=True), dict(enabled=False, running=False)
        for name, steps, said in (("help", flown, "坐骑饱腹不足"), ("help", flown, kicked.words(self.out)), ("chored", (dict(chore=Chore(7, "看一遍家园", ok=True, text="看完了。")),), "")):
            with self.subTest(name, said=said):
                self.look(risk=True, out=None)
                for step in steps:
                    self.look(**step)
                    self.state.tracker.note(self.raw.clock, said)
                thrown = self.out if said and "饱腹" not in said else None
                self.assertEqual(name, self.look(out=thrown).id)
                self.assertEqual(name, self.look(risk=False).id)
                self.assertFalse(self.shell.start.risk.isVisible())
                self.shell.do(self.state.view.main)
                env.pump()
                self.assertEqual("need", self.state.view.id)
                self.assertTrue(self.shell.start.risk.isVisible() and self.host.hint.flashing())
                self.assertFalse(self.task.enabled)
                self.assertEqual("help" if thrown else "ready", self.look(risk=True).id)

    def test_the_order_is_behind_the_steps(self):
        """打奇波时被退出来的，「反复打奇波」那一页摆的也是那几步。点「再打一次」要先点头的，得换回单子，点头的地方在那上面。"""
        from src.ui import hunting
        from tests.test_ui_state import last
        self.state.index.append(last(ended="help", why="kicked", whole=False, route="hunt"))
        self.assertEqual("hunt_again", self.look(risk=True, out=self.out).main.do)
        self.assertTrue(hunting.on(self.state.facts))
        self.shell._show_order("")
        self.assertFalse(hunting.on(self.state.facts))
        self.look()
        self.assertFalse(hunting.on(self.state.facts), "不能下一拍又盖回来")

    def test_another_program_at_the_wheel(self):
        """别的程序占着的时候，首页那一块只写这一件：号被退出来、要去点 × 的，提醒条上还得有。"""
        from src.kibo import kicked
        self.look(risk=True, enabled=True, running=True)
        self.state.tracker.note(self.raw.clock, kicked.STILL.format(go="到后台桌面里"))
        self.look(enabled=False, running=False)
        self.assertEqual("help", self.look(out=self.out).id)
        self.assertEqual(("remote", "help:popup"), (self.look(owner="mcp:1").id, self.state.facts.ending))
        shown = [one for one in self.shell.stack.alerts if one.kind in ("help", "out", "owner")]
        self.assertEqual(["help"], [one.kind for one in shown])
        self.assertIn("右上角的 ×", shown[0].line)


class Notices(Shelled):
    """一件事只说一遍。"""

    def tell(self, text, **more):
        from ok.core.events import communicate
        communicate.notification.emit(text, **more)
        env.pump()

    def test_finds_are_told_by_the_state_machine_only(self):
        """任务自己那条写的是坐标，不弹；状态机说地名，电脑通知弹一次。"""
        self.tell("发现特殊奇波：新芽山谷 (4100, 4090)", tray=True)
        self.assertEqual(([], []), (self.told, self.says()))
        self.shell.state.notice.emit("发现一只特殊奇波")
        self.assertEqual((["发现一只特殊奇波"], []), (self.told, self.says()))

    def test_other_words_become_one_toast(self):
        self.tell("路线文件已经保存", tray=True)
        self.tell("路线文件已经保存", tray=True)
        self.assertEqual((1, []), (len(self.says()), self.told))
        self.tell("Stopped")                                     # 框架自己的平常话，状态条已经说了
        self.tell("list index out of range", error=True)         # 翻不成中文的，看了也没用
        self.assertEqual(1, len(self.says()))
        self.tell("Paused because browser exited", error=True, tray=True)
        self.assertEqual(["浏览器已退出，任务已暂停"], self.says()[1:])
        self.assertEqual([], self.told)

    def test_words_about_trouble_wait_for_the_state_machine(self):
        """「坐骑饿了」这种话，任务停下来以后提醒条会说。没停才用小提示说。"""
        from src.ui.panels import shell as module
        text, waits, real = "坐骑饱腹不足，请先喂食", [], module.QTimer.singleShot

        class Held(module.QTimer):                               # 等的那几秒由测试说了算：真的去等，机器一忙就早了、晚了
            singleShot = staticmethod(lambda ms, *rest: waits.append(rest[-1]) if ms == module.WAIT_MS else real(ms, *rest))
        with patch.object(module, "QTimer", Held):
            self.now(**self.RUN)
            self.tell(text)
            self.assertEqual([], self.says())
            waits.pop()()
            self.assertEqual(1, len(self.says()))
            self.shell._said.clear()
            self.now(**self.RUN)
            self.tell(text)                                      # 总是它先到，状态机晚一拍
            self.now(**self.HELP)
            waits.pop()()
            self.assertEqual(1, len(self.says()), "提醒条已经说了，不再弹一遍")
            from src.kibo import kicked
            from src.ui.ok_patches import _SESSION_WAIT
            out = kicked.Out("kicked", "重复登录")
            self.now(out=out, ending="help:kicked", ending_text=kicked.words(out))      # 这一屏会一直摆着。说的是同一件事的不弹，别的照弹
            for words, more in ((kicked.words(out), 0), (_SESSION_WAIT, 1)):
                self.tell(words, error=True)
                waits.pop()()
                self.assertEqual(1 + more, len(self.says()), words)

    def test_no_picture(self):
        from ok.core.events import communicate
        communicate.capture_error.emit()
        communicate.capture_error.emit()
        env.pump()
        self.assertEqual((1, []), (len(self.says()), self.told))
        self.assertIn("看不到游戏画面", self.says()[0])

    def test_nothing_ever_takes_the_focus(self):
        """游戏在前台时，出什么事都不能把自己的窗口弹到前面。"""
        from src.ui.floating import FloatingWindow
        self.out(self.page("MapTab"))
        grabs = []
        kinds = (type(self.window), FloatingWindow)
        with patch.object(QApplication, "applicationState", staticmethod(lambda: Qt.ApplicationState.ApplicationInactive)):
            for kind in kinds:
                for name in ("activateWindow", "raise_", "show", "showNormal", "setFocus"):
                    self.enterContext(patch.object(kind, name, lambda *_a, name=name, kind=kind: grabs.append((kind.__name__, name)), create=True))
            for facts in (self.RUN, self.RUN | dict(fresh=self.finds(2), flash=True), self.HELP, dict(owner="别的程序"), dict(pad="on"), self.RUN | dict(pad="move"),
                          dict(ending="done", maps=("xysg",), minutes=30), {}):
                self.now(**facts)
                self.shell.beat()
            self.shell.state.notice.emit("跑完了")
            self.tell("坐骑饿了", error=True, tray=True)
            self.shell.on_update("9.9")
            self.shell.on_capture_error()
            self.shell._app_state(Qt.ApplicationState.ApplicationInactive)
        self.assertEqual([], grabs)


class Hunts(Shelled):
    """反复打一种奇波：问的话在哪一页都看得到，点一下就到能答的地方；答的是哪一问，只当那一问的。"""
    ASK = "sweep", "今天还没把两张图扫过一遍。", ("先去扫图", "不扫了，直接刷")

    def setUp(self):
        from src.ui import hunting
        super().setUp()
        hunting.passed.clear()

    def titles(self, stack):
        return [row.title.full for row in stack.rows]

    def buttons(self):
        """开着的那句话上有哪几个按钮。"""
        return {one.accessibleName(): one for one in self.shell._ask.panel.findChildren(QAbstractButton) if not one.isHidden()}

    def hunt(self, **more):
        from src.ui.hunting import Hunting
        self.now(phase="run", flown="hunt", maps=("xysg",), hunt=Hunting("甲", (1, 4), "ask", 0, 0, 0, "11 小时", "25 小时", **more))

    def test_question_is_seen_everywhere(self):
        from src.ui import actions
        shell = self.shell
        shell.go("map")
        self.hunt(ask=self.ASK)
        row = shell.stack.rows[0]
        self.assertEqual((["停下来了，等你选一个"], "去看看"), ([row.title.full], row.buttons[0].text()))
        row.buttons[0].clicked.emit()
        env.pump()
        self.assertEqual("home", shell.bench.current)
        self.assertEqual([], shell.stack.rows, "「开始跑图」那一块自己问着，这里不再说一遍")
        with patch.object(actions, "FLIP_S", 0), patch.object(actions, "answer_hunt", return_value=True) as answer:
            shell.bench.shells["start"].content.option_buttons[1].clicked.emit()
            env.pump()
            answer.assert_called_once_with("sweep", "不扫了，直接刷")
            self.assertEqual([], self.says())
            answer.return_value = False
            shell.bench.shells["start"].content.option_buttons[1].clicked.emit()
            env.pump()
            self.assertEqual(["它已经不在等这一句了，看看现在写着什么。"], self.says())

    def test_a_click_on_my_own_desktop_brings_the_game_up(self):
        """答完了、停止还要收尾、接着跑暂停着的那一趟：点的那一下就把游戏切到最前面，他不用再找。只在点击里做：
        在后台跑的、停止键、定时器、任务自己在走的，一次都不许把游戏拽到他正用的窗口上面。"""
        from src.ui import actions
        from src.ui.ui_state import Button as Press
        shell = self.shell
        up = self.enterContext(patch.object(shell, "_to_game"))
        answer, resume = Press("", "answer_hunt", ("sweep", "不扫了，直接刷")), Press("", "resume_run")
        self.enterContext(patch.object(actions, "just_started", return_value=False))
        with patch.object(actions, "answer_hunt", return_value=True) as answered, patch.object(actions, "stop_all", return_value=[]), patch.object(actions, "closing_hunt", return_value=True) as closing, \
                patch.object(actions, "resume_run", return_value="") as resumed, patch.object(actions, "on_hold", return_value=True) as hold:
            clicks = {"答完": lambda: shell.do(answer), "大按钮上的停止": lambda: shell.do(Press("", "stop_all")), "状态条、小窗、右下角图标上的停止": shell.stop, "接着跑": lambda: shell.do(resume),
                      "状态条上的继续": shell.toggle_pause}
            for where in ("desk", "back"):
                for name, click in clicks.items():
                    with self.subTest(name, where=where):
                        self.hunt(ask=self.ASK)
                        shell.state.facts = replace(shell.state.facts, where=where)
                        shell.now = replace(shell.now, pause="resume")
                        up.reset_mock()
                        click()
                        self.assertEqual(int(where == "desk"), up.call_count)
            shell.state.facts = replace(shell.state.facts, where="desk")
            up.reset_mock()
            answered.return_value, closing.return_value, hold.return_value = False, False, False
            shell.do(answer)                                   # 那一问已经过去了
            shell.do(Press("", "stop_all"))                    # 当场就停好了，不用收尾
            shell.stop()
            shell.do(Press("", "resume_run", 3))               # 另开一趟的，开跑时任务自己接管
            resumed.return_value = "hotkey"
            hold.return_value = True
            shell.do(resume)                                   # 没接上
            self.window.run_bar.toggle_requested.emit()        # 停止键
            closing.return_value = True
            self.window.run_bar.toggle_requested.emit()
            shell.beat()
            shell.refresh()
            up.assert_not_called()

    def test_leaving_while_hunting_on_my_own_desktop(self):
        """「停下并退出」也是点了我们窗口上的停止：不切到游戏，世界等级调不回去，只会干等两分钟。"""
        from src.ui import actions
        self.hunt(tier="灵之星流")
        self.shell.state.facts = replace(self.shell.state.facts, where="desk")
        with patch.object(self.shell, "_to_game") as up, patch.object(actions, "stop_all", return_value=[]), patch.object(actions, "closing_hunt", return_value=True), patch.object(self.shell, "_leave"):
            self.shell.quit()
        up.assert_called_once_with()

    def test_stops_on_other_pages_bring_the_game_up_too(self):
        """AI 那一页的「停止」、设置里收回同意：要收尾的也得切到游戏，不然世界等级调不回去。不用收尾的、在后台跑的不切。"""
        from src.ui import actions
        from src.ui.ui_state import Button as Press
        self.hunt(tier="灵之星流")
        for where, closing, times in (("desk", True, 1), ("desk", False, 0), ("back", True, 0)):
            self.shell.state.facts = replace(self.shell.state.facts, where=where)
            with self.subTest(where, closing=closing), patch.object(self.shell, "_to_game") as up, patch.object(actions, "closing_hunt", return_value=closing):
                self.shell.do(Press("", "game_up"))
                self.assertEqual(times, up.call_count)

    def test_bringing_the_game_up_presses_nothing(self):
        """只换前台窗口：最小化着的先还原。没有窗口可切的说没切成。"""
        from src.ui.panels import shell as module
        user = MagicMock()
        user.IsIconic.return_value = True
        window = self.env.devices.hwnd_window
        with patch.object(module, "native", env.NS(live=lambda: True, user32=lambda: user)):
            self.assertFalse(self.shell._to_game())
            self.assertEqual([], user.mock_calls)
            window.hwnd = 77
            self.addCleanup(setattr, window, "hwnd", 0)
            self.assertTrue(self.shell._to_game())
        self.assertEqual(["IsIconic", "ShowWindow", "SetForegroundWindow"], [call[0] for call in user.mock_calls])

    def test_away_while_closing_says_let_go_everywhere(self):
        """用自己的桌面，点了停止、还没切回游戏：大按钮是「切到游戏」，状态条、小窗上的停止要写「马上放手」，不然再点多少下都没反应。"""
        frame = self.out(self.page("MapTab"))
        self.hunt(tier="灵之星流", closing=True)
        self.now(phase="stopping", flown="hunt", where="desk", live="covered", hunt=self.shell.state.facts.hunt)
        self.assertEqual("go_game", self.shell.state.view.main.do)
        said = lambda: [button.text() for button in (self.shell.strip.stop, frame.stop_strip.stop_button, self.shell.tray.stop)]
        self.assertEqual(["马上放手"] * 3, said())
        self.now()
        self.hunt(tier="灵之星流", closing=True)
        self.now(phase="stopping", flown="hunt", where="desk", hunt=self.shell.state.facts.hunt)
        self.assertEqual((False, ["马上放手"] * 3), (self.shell.state.view.main.on, said()), "没切走的：首页的大按钮点不动，这几处照样放得了手")

    def test_the_stop_button_changes_its_word_everywhere(self):
        """收尾时再点一下是马上放手，等级就留在低的那一档了。哪里的按钮上都要写清楚，不能还写着「停止」。"""
        frame = self.out(self.page("MapTab"))
        self.hunt(tier="灵之星流")
        buttons = self.shell.strip.stop, frame.stop_strip.stop_button, self.shell.tray.stop
        self.assertEqual(["停止"] * 3, [button.text() for button in buttons])
        self.hunt(tier="灵之星流", closing=True)
        self.assertEqual(["马上放手"] * 3, [button.text() for button in buttons])
        self.assertFalse(self.shell.strip.settled or frame.stop_strip.settled, "刚换过字的那一下点了不算")
        self.hunt(tier="灵之星流", closing=True)
        self.now(phase="run", flown="hunt", live="card", hunt=self.shell.state.facts.hunt)
        self.assertEqual(["马上放手"] * 3, [button.text() for button in buttons], "月卡画面挡着，它在等人。写着「停止」的话点下去没反应")
        self.now()
        self.assertEqual("停止", self.shell.tray.stop.text())

    def test_the_level_stays_said_until_he_says_so(self):
        """世界等级没调回去：去看一眼那一只、换一张图，都不算看过这一句了。"""
        from src.ui.hunting import Hunting
        from src.ui.panels import p_auto
        from src.ui.ui_state import Button as Press
        for press in (Press("", "see_found"), Press("", "pick_map", "新芽山谷")):
            for tier, gone in (("灵之星流", False), ("", True)):
                self.now(flown="hunt", ending="stopped", found=1, told="停了。", hunt=Hunting("甲", tier=tier, said="停了。"))
                with self.subTest(press.do, tier=tier), patch.object(self.shell.state, "dismiss") as dismiss, \
                        patch.object(p_auto, "plan", lambda: MagicMock(get=lambda _key: "两张图都跑")), patch.object(p_auto, "changed", tuple):
                    self.shell.do(press)
                    self.assertIs(gone, dismiss.called)

    def test_again_asks_what_the_form_would_ask(self):
        """「再打一次」不经过单子那一页，可那一页要拦的、要先问的，一样不能少：单子上写着「照样开始」，进了游戏流程不再问。"""
        from src.tasks import hunt_hands
        from src.ui.hunting import Hunting
        from src.ui.panels import p_hunt
        from src.ui.panels.p_found import BEIJING, Find
        from src.ui.ui_state import Button as Press
        shell, order = self.shell, hunt_hands.Order("xysg", (), anyway=True)
        found = lambda *ids: lambda: (tuple(Find(one, "xysg", 4100., 4090., datetime(2026, 12, 22, 9, tzinfo=BEIJING), "2026-12-22", "某处") for one in ids), frozenset())
        again = lambda: (shell.go("home"), shell.do(Press("", "hunt_again")), env.pump(.05))        # 人多半是在首页点的
        helped = dict(flown="hunt", ending="help:desk", hunt=Hunting("甲", tier="灵之星流", region="xysg"), left_low=LOW)
        with patch.object(hunt_hands, "read_order", lambda: order), patch.object(shell, "_do_start_hunt") as start, \
                patch.object(shell, "_today", found("a")), patch.object(shell.state, "dismiss") as dismiss:
            for name, bad, where, words in (("没有地形", {"xysg": "none"}, "back", "没有新芽山谷的地形"), ("还没选在哪里跑", {}, None, "先回首页选一个"), ("用自己的桌面、游戏没开", {}, "desk", "先自己打开游戏")):
                with self.subTest(name), patch.object(p_hunt, "grounds", lambda: bad):
                    link = "none" if where == "desk" else "on"
                    self.now(where=where, link=link)
                    again()
                    self.assertEqual("hunt", shell.bench.current, "带回单子那一页，那里写着为什么")
                    self.assertIn(words, shell.bench.shells["hunt"].content.refused)
                    self.now(where=where, link=link, **helped)
                    again()
                    self.assertEqual("home", shell.bench.current, "停在要你帮忙的不翻走，他还要回来点")
                    self.assertIn(words, self.says()[-1])
            with patch.object(p_hunt, "grounds", dict):
                for more in ({}, helped):
                    self.now(**more)
                    again()
                    self.assertEqual("home", shell.bench.current, "在哪一页点的就在哪一页问")
                    self.assertIn("今天新芽山谷标出过 1 只特殊奇波", shell._ask.message_label.text())
                    self.assertTrue(shell._ask.ok_button.hasFocus() or not self.window.isActiveWindow(), "按回车是先去看看，不会误点成开始")
                    self.press(shell._ask, Qt.Key.Key_Escape)            # 框架自己的弹窗没有「取消」时，把 Esc 当成点了「好」
                    env.pump()
                    self.assertIsNone(shell._ask)
                    self.assertEqual("home", shell.bench.current)
                    start.assert_not_called()
                again()
                self.buttons()["先去看看"].clicked.emit()
                env.pump()
                start.assert_not_called()
                self.assertTrue(shell.showing(shell.widgets["map"]))
                dismiss.assert_not_called()                              # 帮忙那一页、没调回去的等级，回来都还在
                again()
                with patch.object(shell, "_today", found("a", "b")):     # 问着的时候又标出来一只
                    self.buttons()["都抓完了，开始打"].clicked.emit()
                    env.pump()
                    start.assert_not_called()
                    self.assertIn("标出过 2 只", shell._ask.message_label.text())
                    self.press(self.buttons()["都抓完了，开始打"], Qt.Key.Key_Return)          # 键盘走到哪一个，回车就是哪一个
                    env.pump()
                start.assert_called_once()
                self.assertEqual(({},), start.call_args.args, "不另写单子，就照文件里那一张")
                again()
                self.assertEqual((2, None), (start.call_count, shell._ask), "同样这几只答过一次，不再问")

    @staticmethod
    def press(widget, key):
        """键盘按一下，发给这一个。"""
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))

    def test_the_first_try_is_asked_about_before_another(self):
        """外服先试过一回反复打奇波、还没说做对没有：「再打一次」、手机上点的，带到单子那一页，马上就问，不是摆着一张单子什么都不说。"""
        from src.ui import actions
        shell = self.shell
        with patch.object(actions, "hunt", return_value="first"), patch.object(actions, "doubt", lambda job: ("做对了没有？", "zh-TW") if job == "hunt" else ()):
            shell.go("home")
            shell._do_start_hunt({})
            env.pump()
            asked = shell.bench.shells["hunt"].content.question
            self.assertEqual("hunt", shell.bench.current)
            self.assertEqual(("做对了没有？", False), (asked.text.text(), asked.isHidden()))
            asked.no.clicked.emit()
            self.assertTrue(asked.isHidden())
        with patch.object(actions, "hunt", return_value="first"), patch.object(actions, "doubt", lambda job: ()):
            shell._do_start_hunt({})
            env.pump()
            self.assertTrue(asked.isHidden(), "没有要问的，照旧只带到那一页")

    def test_the_order_could_not_be_written(self):
        """硬盘满了、单子正被别的程序占着：点了「开始打」不能什么反应都没有。"""
        from src.tasks import hunt_hands
        from src.ui import actions
        with patch("src.kibo.consent.given", return_value=True), patch.object(actions, "_refusal", return_value=""), patch.object(actions, "_run", actions._Run()), \
                patch.object(hunt_hands, "write_order", side_effect=OSError("满了")):
            self.shell._do_start_hunt(dict(kinds=[("500023", True)], region="xysg"))
        env.pump()
        self.assertIn("没存下来", self.shell.bench.shells["hunt"].content.refused)

    def test_quitting_waits_for_the_level_to_go_back(self):
        """收尾要十几秒。平时退出只等 8 秒，那样世界等级就留在低的那一档了。"""
        from src.ui import actions
        self.hunt(tier="灵之星流")
        with patch.object(actions, "stop_all"), patch.object(type(self.window), "tray_quit") as quit:
            self.shell.quit()
            self.hunt(tier="灵之星流", closing=True)
            self.assertGreater(self.shell._leaving, time.monotonic() + 60)
            self.window.close()                                          # 等得不耐烦又点了一下叉：放过去的话框架当场就关
            env.pump()
            self.assertTrue(self.window.isVisible())
            self.assertFalse(self.window.exit_event.is_set())
            self.assertIn("正在停，停好以后软件自己退出，不用再点。", self.says())
            self.window.hide()
            self.shell.tray.quit.trigger()                               # 又去右下角点了一次「退出」：亮出来说一声，不再问一遍
            env.pump()
            self.assertEqual((True, None), (self.window.isVisible(), self.shell._ask))
            self.shell.beat()
            quit.assert_not_called()
            self.now()
            self.shell.beat()
            quit.assert_called_once()

    def test_quitting_while_it_is_closing_up(self):
        """已经在收尾的时候退出：再叫一次停止就是马上放手，等级留在低档了，框里写的却是先调回去再退出。"""
        from src.ui import actions
        self.hunt(tier="灵之星流", closing=True)
        with patch.object(actions, "stop_all") as stop, patch.object(actions, "closing_hunt", return_value=True), \
                patch.object(type(self.window), "tray_quit") as quit:
            self.shell.quit()
            stop.assert_not_called()
            quit.assert_not_called()

    def test_level_not_put_back_is_said_before_leaving(self):
        """说好了先调回去再退。没调成的，说清楚、看过了再走，不能一声不吭就关掉。"""
        from src.ui.hunting import Hunting
        low = dict(flown="hunt", ending="stopped", hunt=Hunting("甲", tier="灵之星流", said="档位没调回。"), told="档位没调回。")
        for button, leaves in (("先不关", False), ("退出软件", True)):
            with self.subTest(button), patch.object(type(self.window), "tray_quit") as quit:
                self.hunt(tier="灵之星流", closing=True)
                self.shell._leaving = time.monotonic() + 60
                self.now(**low)
                self.shell.beat()
                quit.assert_not_called()
                self.assertIn("世界等级还没调回「灵之星流」。现在就退出吗？", [label.text() for label in self.shell._ask.findChildren(QLabel)])
                self.shell.beat()                                        # 问着的时候不再问一遍
                buttons = {one.accessibleName(): one for one in self.shell._ask.panel.findChildren(QAbstractButton)}
                buttons[button].clicked.emit()
                env.pump()
                self.assertEqual((leaves, None), (quit.called, self.shell._ask))
                self.shell.beat()
                self.assertEqual(int(leaves), quit.call_count, "说了先不关，就不再惦记着退出")

    def test_closing_with_the_level_left_low(self):
        """以前选过「点叉就退出」的：世界等级没调回去，点叉也要先问一句；正在停下的，停好了再走。框架自己来的话当场就关。"""
        from src.ui.hunting import Hunting
        self.window.basic_global_config[TO_TRAY] = False
        self.shell.prefs.put(seen={**self.shell._seen(), "close_ask": True})
        low = Hunting("甲", tier="灵之星流", region="xysg")
        cases = (("刚停下来", dict(flown="hunt", ending="stopped", hunt=low, left_low=LOW), True), ("后来又去跑了一趟图", dict(ending="done", left_low=LOW), True),
                 ("正在停下", dict(phase="stopping", flown="hunt", hunt=low), False))
        for name, more, asks in cases:
            with self.subTest(name), patch.object(QApplication, "exit") as leaving, patch.object(type(self.window), "tray_quit") as quit:
                self.now(**more)
                self.window.close()
                env.pump(.02)
                self.assertTrue(self.window.isVisible())
                self.assertFalse(leaving.called or quit.called)
                self.assertIs(asks, self.shell._ask is not None)
                if asks:
                    self.window.showMinimized()                          # 问着的时候缩到任务栏上了，又从那里关
                    self.window.close()
                    env.pump(.02)
                    self.assertTrue(self.shell._ask.isVisible() and not self.window.isMinimized())
                    self.buttons()["先不关"].clicked.emit()
                    env.pump()
                self.shell._leaving = None
        with patch.object(QApplication, "exit") as leaving:
            self.now()
            self.window.close()
            env.pump(.02)
            self.assertTrue(leaving.called, "没有这些事的，点叉还是点叉")

    def test_level_said_until_ok(self):
        from src.ui.hunting import Hunting
        from src.ui.ui_state import Button as Press
        shell = self.shell
        with patch.object(shell.state, "forget_tier") as forget:
            self.now(flown="hunt", ending="stopped", hunt=Hunting("甲", tier="灵之星流", region="xysg"), left_low=LOW)
            self.assertNotIn("新芽山谷的世界等级还没调回「灵之星流」", self.titles(shell.stack), "首页那一块、状态条写着同一句")
            shell.do(Press("", "quit"))
            forget.assert_called_once_with("xysg")
            self.now(ending="done", left_low=LOW)
            shell.do(Press("", "quit"))                                   # 跑图那一块的「知道了」，说的不是这件事
            forget.assert_called_once_with("xysg")
            self.assertIn("新芽山谷的世界等级还没调回「灵之星流」", self.titles(shell.stack))
            next(row for row in shell.stack.rows if "世界等级" in row.title.full).buttons[0].clicked.emit()
            env.pump()
            self.assertEqual(2, forget.call_count)

    def test_level_not_put_back_does_not_jump_in_front(self):
        """点了退出以后他去干别的了。等到这一句要问的时候，不能把主窗口抢到最前面：他正在打字的话，一个回车就把它答掉了。弹一条通知，点了再亮出来。"""
        from src.ui.hunting import Hunting
        low = dict(flown="hunt", hunt=Hunting("甲", tier="灵之星流", said="档位没调回。"), told="档位没调回。")
        with patch.object(type(self.window), "tray_quit") as quit, patch.object(type(self.window), "isActiveWindow", lambda _self: False), \
                patch.object(self.shell, "open_main") as front, patch.object(self.shell, "on_notice") as notice:
            self.hunt(tier="灵之星流", closing=True)
            self.shell._leaving = time.monotonic() + 60
            self.now(**low, ending="stopped")
            for _ in range(3):
                self.shell.beat()
            front.assert_not_called()
            notice.assert_called_once_with("世界等级还没调回「灵之星流」。现在就退出吗？")
            self.assertIsNotNone(self.shell._ask)
            self.shell.tray.quit.trigger()                               # 有话等他答：亮出来就行
            front.assert_called_once_with()
            quit.assert_not_called()

    def test_level_put_back_while_it_was_asking(self):
        """等满两分钟还没调回，先问了一句。后来它自己调回去了：话已经不对，也没什么好等的了，直接退。"""
        with patch.object(type(self.window), "tray_quit") as quit:
            self.hunt(tier="灵之星流", closing=True)
            self.shell._leaving = time.monotonic() - 1
            self.shell.beat()
            self.assertIsNotNone(self.shell._ask)
            self.window.close()
            env.pump()
            self.assertNotIn("正在停，停好以后软件自己退出，不用再点。", self.says(), "它在等他答")
            quit.assert_not_called()
            self.now()
            self.shell.beat()
            self.assertEqual((1, None), (quit.call_count, self.shell._ask))

    def test_the_button_that_says_let_go(self):
        """写着「马上放手」的按钮，点一下就放；写着「停止」的，先收尾。"""
        from src.ui import actions
        for closing in (False, True):
            self.hunt(tier="灵之星流", closing=closing)
            with self.subTest(closing=closing), patch.object(actions, "stop_all") as stop:
                self.shell.stop()
                stop.assert_called_once_with(at_once=closing)
        self.hunt(tier="灵之星流", closing=True, ask=("keep", "那只还没处理。", ("先不调", "调回去")))
        self.assertEqual("马上放手", self.shell.strip.stop.text(), "收尾时又问了一句的，也一样")

    def test_quitting_says_what_it_waits_for(self):
        self.hunt(tier="灵之星流")
        self.window.close()
        env.pump()
        self.assertIn("正在反复打奇波。停下并退出，还是留在右下角接着打？", [label.text() for label in self.shell._ask.findChildren(QLabel)])
        self.assertIn("先把世界等级调回去", self.shell._ask.message_label.text())
        self.shell._ask.reject()
        self.hunt()                                                      # 没动过世界等级的，不说要调回去
        self.window.close()
        env.pump()
        self.assertEqual("", self.shell._ask.message_label.text())
        self.shell._ask.reject()
        self.hunt(tier="灵之星流", closing=True)                         # 已经在收尾了：留着它也不会接着打
        self.window.close()
        env.pump()
        self.assertIn("正在收尾，好了自己会停。收完就退出，还是留在右下角？", [label.text() for label in self.shell._ask.findChildren(QLabel)])
        self.assertLessEqual({"留在右下角", "收完就退出"}, set(self.buttons()))
        self.shell._ask.reject()
        with patch.object(type(self.window), "tray_quit") as quit:
            self.shell.tray.quit.trigger()                               # 右下角的「退出」：不用再问停不停
            env.pump()
            self.assertEqual((None, False), (self.shell._ask, quit.called))
            self.assertIn("正在停，停好以后软件自己退出，不用再点。", self.says())


class Closing(Shelled):
    """点叉：第一次问一次，记住；正在跑图时一律先问。"""

    def setUp(self):
        super().setUp()
        self.window.basic_global_config[TO_TRAY] = False         # 框架把它存在盘上，别让上一条用例的答案留到这一条

    def close_once(self):
        with patch.object(QApplication, "exit") as leaving:
            self.window.close()
            env.pump(0.02)
        return leaving.called

    def answer(self, text):
        buttons = {b.accessibleName(): b for b in self.shell._ask.panel.findChildren(QAbstractButton)}       # 自动化按名字找按钮
        self.assertIn(text, buttons)
        with patch.object(type(self.window), "tray_quit") as quit:
            buttons[text].clicked.emit()
            env.pump()
        return quit.called

    def test_asks_once_and_remembers(self):
        self.assertFalse(self.close_once())
        self.assertTrue(self.window.isVisible() and self.shell._ask.isVisible())
        self.assertIn("「软件和游戏」", self.shell._ask.message_label.text())
        self.assertFalse(self.answer("先不关"))
        self.assertTrue(self.window.isVisible())
        self.window._kibo_mode.choose("simple")
        self.close_once()                                        # 没回答，下次还问
        self.assertIn("换到「进阶」", self.shell._ask.message_label.text(), "简易的设置里没有这一项，要说清在哪")
        self.assertFalse(self.answer("留在右下角，接着用"))
        self.assertFalse(self.window.isVisible())
        self.assertIs(True, self.window.basic_global_config[TO_TRAY])
        self.shell.open_main()
        self.close_once()
        self.assertIsNone(self.shell._ask)
        self.assertFalse(self.window.isVisible())

    def test_says_it_is_still_there(self):
        """主人 2026-12-23：点了叉，后台的游戏还开着，以为都关了。每次缩下去都说一句，点那一条能把主窗口叫回来。后台没开着游戏的只说一回。"""
        still = "软件还在右下角，后台的游戏也还开着。要全关，在右下角的图标上点右键，选「退出」。"
        self.now(link="on")
        self.close_once()
        self.assertEqual([], self.told, "还在问他，没缩下去")
        self.answer("留在右下角，接着用")
        self.assertEqual([still], self.told)
        self.shell.open_main()
        self.close_once()
        self.assertEqual([still] * 2, self.told)
        self.shell._from_notice = Mock()
        for more in (dict(link="none"), dict(link="on", where="desk")):
            self.shell.open_main()
            self.shell._said_still = False
            self.now(**more)
            self.close_once()
            self.assertEqual("软件还在右下角。要关掉，在右下角的图标上点右键，选「退出」。", self.told[-1], "后台没有开着游戏，不提它")
        self.assertIsNone(self.shell._from_notice, "点它就是叫主窗口回来，不接着做上一条的事")
        self.shell.open_main()
        told = len(self.told)
        self.close_once()
        self.assertEqual(told, len(self.told), "说过了，又没开着游戏，不再说")
        self.assertFalse(self.window.isVisible())
        self.assertEqual("退出", self.shell.tray.quit.text())
        self.window.exit_event.set()
        told = len(self.told)
        self.close_once()
        self.assertEqual(told, len(self.told), "真的在退，不说")

    def test_quit_is_remembered_too(self):
        self.close_once()
        self.assertTrue(self.answer("退出软件"))
        self.assertIs(False, self.window.basic_global_config[TO_TRAY])
        self.assertTrue(self.shell._leaving)

    def test_while_running_it_always_asks(self):
        from src.ui import actions
        self.window.basic_global_config[TO_TRAY] = True
        self.now(**self.RUN)
        self.close_once()
        self.assertTrue(self.window.isVisible())
        self.assertFalse(self.answer("留在右下角接着跑"))
        self.assertFalse(self.window.isVisible())
        self.shell.open_main()
        self.close_once()
        self.assertEqual("", self.shell._ask.message_label.text(), "跑图时问的只管这一次，不说以后在哪改")
        with patch.object(actions, "stop_all") as stop:
            self.assertFalse(self.answer("停下并退出"), "任务还没停好就走，前进键会一直按着")
            stop.assert_called_once()
        self.assertIsNot(True, self.shell._seen().get("close_ask"), "跑图时问的只管这一次")
        with patch.object(type(self.window), "tray_quit") as quit:
            self.now(phase="stopping")
            self.shell.beat()
            quit.assert_not_called()
            self.now()
            self.shell.beat()
            quit.assert_called_once()

    def test_from_the_corner_icon(self):
        """右键「退出」就是退出，不再问。正在跑图才先问一次，主窗口收着也看得见。"""
        with patch.object(type(self.window), "tray_quit") as quit:
            self.now(**self.RUN)
            self.window.hide()
            for _ in range(2):
                self.shell.tray.quit.trigger()
                env.pump()
            quit.assert_not_called()
        self.assertTrue(self.window.isVisible() and self.shell._ask.isVisible())
        self.assertFalse(self.answer("留在右下角接着跑"))
        self.assertFalse(self.window.isVisible())
        self.now()
        with patch.object(type(self.window), "tray_quit") as quit:
            self.shell.tray.quit.trigger()
            quit.assert_called_once()

    def test_only_a_run_is_called_a_run(self):
        """只量一次的、回大世界这些作业也停得掉，可那不是跑图，问的时候不能说错。"""
        for facts, title, stay in ((self.RUN, "正在跑图。停下并退出，还是留在右下角接着跑？", "留在右下角接着跑"),
                                   (self.RUN | dict(testing=True), "软件还在忙。停下并退出，还是留在右下角接着做？", "留在右下角接着做")):
            with self.subTest(title):
                self.now(**facts)
                self.close_once()
                self.assertIn(title, [label.text() for label in self.shell._ask.findChildren(QLabel)])
                self.assertIn(stay, [button.accessibleName() for button in self.shell._ask.panel.findChildren(QAbstractButton)])
                self.answer("先不关")

    def test_a_task_that_never_stops_cannot_keep_the_software_open(self):
        from src.ui.panels import shell as module
        clock = [100.]
        with patch.object(module.time, "monotonic", lambda: clock[0]), patch.object(type(self.window), "tray_quit") as quit:
            self.now(**self.RUN)
            self.shell.quit()
            quit.assert_not_called()
            clock[0] += 9
            self.shell.beat()
            quit.assert_called_once()

    def test_the_question_can_be_seen_when_closed_from_the_taskbar(self):
        self.window.showMaximized()
        self.window.showMinimized()
        self.close_once()
        self.assertTrue(self.shell._ask.isVisible() and not self.window.isMinimized() and self.window.isMaximized())

    def test_leaving_is_not_held_up(self):
        """软件自己正在退出、系统要关机，不能弹个问题拦着。"""
        self.window.exit_event.set()
        self.close_once()
        self.assertIsNone(self.shell._ask)


class LastSave(Shelled):
    def test_what_he_saw_himself_is_saved_when_the_program_closes(self):
        """开着「帮我盯着」直接关软件：等它把最后几秒看过的地方存完。定位归地图页自己收。"""
        from src.kibo import watch
        with patch.object(watch.Watch, "stop") as stop:
            self.env.app.app.aboutToQuit.emit()
            stop.assert_called_with(handover=True)
            before = stop.call_count                       # 前面别的测试留下的窗口也会叫
            stop.reset_mock()
            self.window._kibo_shell.unbuild()
            self.env.app.app.aboutToQuit.emit()
            self.assertEqual(before - 1, stop.call_count, "拆了就不再叫")


class TrayIcon(Shelled):
    def words(self):
        return [action.text() for action in self.window.tray.contextMenu().actions() if action.isVisible()]

    def test_menu_and_sentence(self):
        self.now()
        menu = ["打开主窗口", "小窗全部放回去", "界面恢复默认样子", "用回旧界面", "退出"]
        self.assertEqual(menu, self.words())
        self.assertEqual("准备好了，可以开始", self.window.tray.toolTip())
        plain = self.window.tray.icon().cacheKey()
        self.now(**self.RUN)
        self.assertEqual(["停止", *menu], self.words())
        self.assertEqual(self.shell.strip.text.full, self.window.tray.toolTip())
        running = self.window.tray.icon().cacheKey()
        self.assertNotEqual(plain, running)
        self.shell.beat()
        self.assertEqual(running, self.window.tray.icon().cacheKey(), "没变就别动它，动一次任务栏要重画一遍")
        with patch("src.ui.actions.stop_all") as stop, patch("src.ui.ui_state.may_ask", return_value=False):
            self.shell.tray.stop.trigger()
            stop.assert_called_once()

    def test_menu_survives_picking_a_task_in_the_task_list(self):
        """在任务列表里点一个任务，PySide 会把不是 Python 造的控件一起当成没了。菜单上那几项要是它造的，以后每一拍都在这里出错，
        后面的左栏、小窗、首页全都不再更新。"""
        self.window.show_task(self.ai)
        self.now(**self.RUN)
        self.assertEqual("停止", self.words()[0])
        self.assertTrue(self.shell.tray.stop.isVisible())

    def test_opening_keeps_a_maximized_window_maximized(self):
        """框架自己的打开方式会把最大化的窗口缩回去。"""
        self.window.showMaximized()
        self.window.hide()
        for reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.tray.activated.emit(reason)
        env.pump()
        self.assertTrue(self.window.isVisible() and self.window.isMaximized())

    def test_reset_brings_everything_back_to_the_main_screen(self):
        page = self.page("MapTab")
        self.out(page)
        self.window.setGeometry(9000, 9000, 700, 500)
        self.shell.tray.reset.trigger()
        env.pump()
        self.assertEqual([], self.host.outside())
        area = QApplication.primaryScreen().availableGeometry()
        self.assertTrue(area.contains(self.window.geometry()))
        self.assertEqual({}, self.saved())
        self.assertTrue(any("恢复好了" in text for text in self.says()))

    def test_old_look_next_time(self):
        self.shell.tray.old.trigger()
        self.assertIs(True, self.window._kibo_mode.prefs.data["legacy"])
        self.assertIsNotNone(self.window._kibo_shell)


class Modes(Shelled):
    def test_small_windows_of_advanced_pages_wait_for_the_way_back(self):
        """两边都有的原地不动，进阶才有的先收起来，换回来原样摆出来。"""
        mode, log, home = self.window._kibo_mode, self.window.log_page, self.page("MapTab")
        frame, other = self.out(log), self.out(home)
        frame.setGeometry(300, 200, 640, 500)
        self.host.set_unlocked(True)
        mode.choose("simple")
        env.pump()
        self.assertEqual([home], self.host.outside())
        self.assertFalse(self.host.unlocked, "换模式要自己锁上")
        self.assertIn("收起了 1 个", self.shell.stack.rows[-1].line.full)
        mode.choose("advanced")
        env.pump()
        self.assertCountEqual([home, log], self.host.outside())
        self.assertEqual(QRect(300, 200, 640, 500), self.host.frame_of(log).geometry())

    def test_said_once(self):
        shell, mode = self.shell, self.window._kibo_mode
        mode.choose("simple")
        self.assertEqual(1, len(shell.stack.rows))
        shell.stack.rows[0].buttons[0].clicked.emit()            # 换回进阶
        env.pump()
        self.assertTrue(mode.advanced)
        self.assertEqual(1, len(shell.stack.rows))
        shell.stack.rows[0].buttons[-1].clicked.emit()
        env.pump()
        mode.choose("simple")
        mode.choose("advanced")
        self.assertEqual([], shell.stack.rows)

    def test_leaving_an_advanced_page_behind(self):
        for have, more in ((True, ["raise"]), (False, [])):
            with self.subTest(have=have), self.game_data(have):
                self.window._kibo_mode.choose("advanced")
                self.shell.go("ai")
                self.window._kibo_mode.choose("simple")
                self.assertEqual("home", self.shell.bench.current)
                self.assertEqual(["home", "map", "found", "daily", "chain", *more, "tools", "mods", "help", "setting"], self.shown_nav())


class Invite(Shelled):
    """跑完一整张图，在首页问一次要不要匿名参加「大家的统计」。"""
    tabs = env.ALL
    TITLE = "要不要匿名参加大家的统计？能随时停、随时删。"

    def setUp(self):
        super().setUp()
        from src.kibo import consent
        from src.ui.panels import p_stats
        self.consent, self.p, self.enough = consent, p_stats, True
        consent.PATH.unlink(missing_ok=True)
        consent.reload()
        self.addCleanup(consent.reload)
        self.counted, self.sent = [], []
        self.enterContext(patch.object(p_stats, "enough", lambda *days: self.counted.append(days) or self.enough))
        self.enterContext(patch.object(p_stats.cloud, "web", lambda _address: lambda *what: self.sent.append(what)))
        self.enterContext(patch.object(p_stats, "_desk", None))
        self.shell.go("home")

    def run_of(self, **more):
        from src.kibo.run_index import Run
        return Run(**{**dict(id="20261221_200000", day="2026-12-21", start="2026-12-21 20:00:00", end="2026-12-21 20:50:00", choice="新芽山谷", regions=("xysg",),
                             ended="done", found=1, missed=0), **more})

    def finish(self, **more):
        """跑着，然后停下来；后台数完。"""
        run = self.run_of(**more)
        self.now(**self.RUN)
        self.now(ending=run.ended, last=run, maps=("xysg",))
        end = time.monotonic() + 10
        while "share" in self.shell._busy and time.monotonic() < end:
            env.pump(.01)
        self.assertNotIn("share", self.shell._busy)
        env.pump()

    def row(self):
        return next((row for row in self.shell.stack.rows if row.alert.title == self.TITLE), None)

    def tap(self, text):
        next(button for button in self.row().buttons if button.text() == text).clicked.emit()
        env.pump(.1)

    def test_said_once_the_whole_map_is_done(self):
        self.now()
        self.assertIsNone(self.row(), "没跑过，不问")
        self.finish()
        row = self.row()
        self.assertEqual("会传哪天看过哪些刷新点、出过哪几只，没有名字、UID、几点。", row.line.full)
        self.assertEqual(["先看看传什么", "参加", "不用了"], [button.text() for button in row.buttons])
        self.assertEqual([("2026-12-21", "2026-12-21")], self.counted)
        self.assertTrue(self.shell.start.isVisible(), "不挡开始")
        self.assertEqual([], self.told, "不弹电脑通知")
        self.assertEqual([], self.sent)

    def test_the_words_are_not_cut_short(self):
        self.finish()
        for size in ((1200, 800), (1024, 720), (900, 640), (700, 640)):
            self.window.resize(*size)
            env.pump(.05)
            for label in (self.row().title, self.row().line):
                with self.subTest(size=size):
                    self.assertEqual(label.full, label.text())

    def test_only_on_the_front_page_with_nothing_going_on(self):
        self.finish()
        self.shell.go("found")
        env.pump()
        self.assertIsNone(self.row())
        self.shell.go("home")
        env.pump()
        self.assertIsNotNone(self.row())
        self.now(**self.RUN)
        self.assertIsNone(self.row(), "跑起来了就让开")
        self.now()
        self.assertIsNotNone(self.row())
        self.shell.note("clean", "旧画面留不留", ok=False)
        self.assertIsNone(self.row(), "一次只问一件")
        self.shell._do_ok_note("clean")
        self.shell.refresh()
        self.assertIsNotNone(self.row())

    def test_not_for_every_run(self):
        for more in (dict(ended="stopped"), dict(ended="help"), dict(whole=False), dict(route="eggs"), dict(route="hunt"), dict(ended="error")):
            with self.subTest(more):
                self.finish(**more)
                self.assertEqual(([], None), (self.counted, self.row()))
        self.enough = False
        self.finish()
        self.assertEqual((1, None), (len(self.counted), self.row()), "装不出一包，不问")
        with patch.object(self.p.cloud, "ADDRESS", ""):
            self.finish()
        self.assertEqual((1, None), (len(self.counted), self.row()), "这一版没有这件事")

    def test_answered_is_answered(self):
        """三个随便哪个都算答过。记在电脑上，不跟着游戏号走。"""
        from src.kibo import account
        self.assertNotIn(Path(env.PREFS).name, account.MINE)
        for text in ("不用了", "先看看传什么", "参加"):
            with self.subTest(text):
                self.window._kibo_mode.prefs.put(seen={})
                self.shell.go("home")
                self.finish()
                self.tap(text)
                self.assertIsNone(self.row())
                self.assertIs(True, self.shell._seen().get("share"))
                self.shell.go("home")
                self.finish()
                self.assertIsNone(self.row(), "换了哪个游戏号都不再问")
                self.assertFalse(self.consent.ever("upload_found"), "点哪个都不等于点了头")
                self.assertFalse(self.p.cloud.PATH.exists())
        self.assertEqual([], self.sent)

    def test_leads_to_the_whole_story(self):
        for mode in ("advanced", "simple"):
            for text, tick in (("先看看传什么", False), ("参加", True)):
                with self.subTest(mode=mode, text=text):
                    self.window._kibo_mode.choose(mode)
                    self.window._kibo_mode.prefs.put(seen={})
                    self.shell.go("home")
                    self.finish()
                    self.tap(text)
                    self.assertEqual("stats", self.shell.bench.current)
                    self.assertEqual(mode == "advanced", self.window._kibo_mode.advanced, "不替他换模式")
                    block = self.shell.widgets["stats/share"]
                    self.assertTrue(block.agree.isVisible() and block.area.isVisible())
                    self.assertFalse(block.agree.isChecked())
                    self.assertEqual(tick, block.agree.hasFocus())
                    self.assertEqual(tick, block.step.isVisible(), "点了「参加」的，说清还没开始")

    def test_tick_stays_in_sight(self):
        """原文要等后台数好才有，那时这一块又长高一截：要打的勾和「开始参加」还得在眼前。"""
        self.window.resize(1280, 820)
        self.finish()
        self.tap("参加")
        block = self.shell.widgets["stats/share"]
        end = time.monotonic() + 10
        while not block.raw.toPlainText() and time.monotonic() < end:
            self.shell.beat()
            env.pump(.05)
        for _ in range(3):
            self.shell.beat()
            env.pump(.1)
        for one in (block.step, block.agree, block.join):
            rect = QRect(one.mapTo(self.shell.bench, QPoint(0, 0)), one.size())
            self.assertTrue(self.shell.bench.rect().contains(rect), f"「{one.text()}」在窗口外面：{rect}")

    def test_said_where_to_find_it_later(self):
        self.finish()
        self.tap("不用了")
        self.assertIn("「统计」", self.says()[-1])
        self.assertNotIn("「进阶」", self.says()[-1])
        self.window._kibo_mode.choose("simple")
        self.shell.do(env.NS(do="share_no", arg=None))
        self.assertIn("「进阶」", self.says()[-1])

    def test_decided_on_the_page_itself(self):
        """没理首页那句，自己去「统计」里答了的：那句收掉，以后也不问。"""
        self.finish()
        self.shell.do(env.NS(do="share_no", arg=True))
        self.assertIsNone(self.row())
        self.assertIs(True, self.shell._seen().get("share"))
        self.window._kibo_mode.prefs.put(seen={})
        self.finish()
        self.assertIsNotNone(self.row())
        self.consent.agree("upload_found")
        self.shell.refresh()
        self.assertIsNone(self.row())
        self.consent.withdraw("upload_found")
        self.finish()
        self.assertIsNone(self.row())

    def test_the_chart_opens_in_the_browser(self):
        from src.ui.panels import shell as module
        with patch.object(module.QDesktopServices, "openUrl", return_value=True) as go:
            self.shell.do(env.NS(do="see_chart", arg=None))
            self.assertEqual("https://stats.kacarl.com/", go.call_args.args[0].toString())
            self.assertEqual([], self.says())
            go.return_value = False
            self.shell.do(env.NS(do="see_chart", arg=None))
        self.assertIn("https://stats.kacarl.com/", self.says()[-1], "打不开就把网址告诉他")
        self.assertEqual([], self.sent)

    def test_what_was_sent_from_the_settings(self):
        self.window._kibo_mode.choose("simple")
        self.shell.do(env.NS(do="see_share", arg=None))
        self.assertEqual("stats", self.shell.bench.current)
        block = self.shell.widgets["stats/share"]
        self.assertEqual("", block.view, "一天都没传过，没有可看的")
        self.assertTrue(block.isVisible())


class SmallWindows(Shelled):
    """第 1 步的小窗在新外壳下照样能用。"""
    tabs = [env.HOME, env.MAP, env.AGENT]

    def test_out_and_back(self):
        page, shell = self.page("MapTab"), self.shell
        shell.go("map")
        log = env.seen_by(page)
        frame = self.out(page)
        note = shell.bench.shells["map"].note
        self.assertTrue(note.isVisible() and page.isVisible())
        self.assertIs(frame, page.window())
        self.assertIn("↗", shell.nav.item("map").text())
        shell.go("home")
        shell.nav.current_changed.emit("map")                    # 点左栏：小窗亮出来，主窗口写着它在哪
        self.assertTrue(frame.outline.flashing() and note.isVisible())
        self.assertIsNone(self.window.current_page())
        note.back_button.clicked.emit()
        env.pump()
        self.assertIs(page, self.window.current_page())
        self.assertEqual("地图", shell.nav.item("map").text())
        self.assertEqual(shell.bench.size(), page.size())
        self.assertEqual([], log[2:], log)                       # 除了翻去首页那一藏一显，页面自己感觉不到

    def test_dragged_out_by_its_name(self):
        """解锁以后按住左栏的名字拖到窗口外面。"""
        shell, item = self.shell, self.shell.nav.item("map")
        outside = self.window.frameGeometry().bottomRight() + QPoint(120, 60)
        env.pull(item, item.rect().center(), [outside - QPoint(5, 5), outside])
        env.pump(0.02)
        self.assertEqual([], self.host.outside(), "锁着的时候拖不动")
        self.host.lock_button.clicked.emit()
        self.assertTrue(self.host.strip.isVisible())
        env.pull(item, item.rect().center(), [outside - QPoint(5, 5), outside])
        env.pump(0.02)
        self.assertEqual([self.page("MapTab")], self.host.outside())
        frame = self.host.frame_of(self.page("MapTab"))
        self.assertTrue(frame.geometry().contains(outside))

    def test_right_click_menu(self):
        item = self.shell.nav.item("log")
        with patch.object(type(self.host.menu), "popup", create=True):
            at = item.rect().center()
            QApplication.sendEvent(item, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, item.mapToGlobal(at)))
        self.assertEqual(["整页拿出去", "改名", "往上移", "往下移", "从左边藏起来"], [action.text() for action in self.host.menu.actions()])
        self.host.menu.actions()[0].trigger()
        self.assertTrue(self.host.is_out(self.window.log_page))

    def test_locks_itself_after_two_idle_minutes(self):
        from src.ui.panels import shell as module
        clock = [1000.]
        with patch.object(module.time, "monotonic", lambda: clock[0]):
            self.host.set_unlocked(True)
            self.shell.beat()
            clock[0] += 119
            self.shell.beat()
            self.assertTrue(self.host.unlocked)
            clock[0] += 130
            self.shell.beat()
        self.assertFalse(self.host.unlocked)
        self.assertIn("两分钟没动，先锁上了。", self.says())

    def test_starting_a_run_locks_the_layout(self):
        from src.ui import actions
        self.host.set_unlocked(True)
        self.assertEqual([self.shell._lock], self.mine(self.shell))
        self.shell._lock()
        self.assertFalse(self.host.unlocked)
        self.now()
        self.host.set_unlocked(True)
        self.now(**self.RUN)                                     # 旧首页上的开始不经过 actions，也要锁
        self.assertFalse(self.host.unlocked)
        self.host.set_unlocked(True)                             # 跑起来以后想调还是能调
        self.now(**(self.RUN | dict(pct=40)))
        self.assertTrue(self.host.unlocked)


class Remembered(Shelled):
    """重开以后原样摆出来。旧界面记下的位置，新外壳照样认得。"""
    auto_start = 20
    record = {"version": 1, "screens": [], "pages": {
        "MapTab": {"open": True, "rect": [500, 300, 720, 560], "pinned": True, "opacity": 1.0, "maximized": False}}}

    def test_opens_where_it_was(self):
        env.pump(0.1)
        frame = self.host.frame_of(self.page("MapTab"))
        self.assertIsNotNone(frame)
        self.assertEqual(QRect(500, 300, 720, 560), frame.geometry())
        self.assertFalse(self.host.guard.timer.isActive(), "遮挡保护跟着外壳那一拍走，不另开定时器")
        with patch.object(self.host.guard, "check") as check:
            self.shell.beat()
            check.assert_called_once()

    def test_put_back_before_its_page_was_ever_open(self):
        """上次就在外面、这次没翻到那一页就放回来：内容当场回主窗口。留在藏起来的小窗里，换语言重建窗口时它挂在别处的回调就没人摘。"""
        env.pump(0.1)
        page = self.page("MapTab")
        self.assertTrue(self.host.dock(page))
        self.assertIs(self.window, page.window())

    def test_changing_the_language_leaves_nothing_behind(self):
        """换语言会重建主窗口：小窗要回来，旧窗口挂在别处的回调一个都不能剩。"""
        from ok.core.events import communicate
        from shiboken6 import isValid
        from src.ui import actions
        env.pump(0.1)
        old_window, old_shell = self.window, self.shell
        inside = Listener(self.page("MapTab"))                   # 页面里挂在事件总线上的东西
        communicate.task.connect(inside.note)
        self.rebuild()
        env.pump(0.1)
        shell = self.window._kibo_shell
        self.assertIsNot(old_shell, shell)
        self.assertFalse(isValid(old_window))
        self.assertEqual(([shell._lock], []), (self.mine(shell), self.mine(old_shell)))
        for name in communicate._event_names:
            for call in getattr(communicate, name)._subscribers:
                owner = getattr(call, "__self__", None)
                self.assertTrue(not isinstance(owner, QObject) or isValid(owner), f"{name}：{call}")
        self.assertEqual(QRect(500, 300, 720, 560), self.window._kibo_pages.frame_of(self.page("MapTab")).geometry())
        from ok.ui.qt.kit.theme import theme
        wrong = []
        with patch.object(sys, "excepthook", lambda *error: wrong.append(error)):
            theme.changed.emit()                                 # 换颜色时叫到旧窗口上的东西，它们已经没了
        self.assertEqual([], wrong)
        communicate.notification.emit("路线文件已经保存")
        env.pump()
        self.assertEqual(1, len(self.says() + self.says(self.window._kibo_pages.frame_of(self.page("MapTab")))))
        self.task.enabled = True
        self.window.run_bar.toggle_requested.emit()
        self.assertFalse(self.task.enabled)


class Look(Shelled):
    """颜色和文字。"""

    def test_accent_does_not_follow_windows(self):
        from ok.ui.qt.common.config import cfg
        from ok.ui.qt.kit.theme import theme
        from src.ui import look
        self.shell.go("map")                                     # 在首页时那一块自己写着，不出提醒条
        for mode in ("light", "dark"):
            cfg.theme_mode = mode
            self.window._sync_kit_theme()
            self.assertEqual(look.color("accent").lower(), theme.color("accent").name().lower(), mode)
            self.now(**self.HELP)
            self.host.set_unlocked(True)
            self.shell.refresh()
            self.assertTrue(self.shell.strip.help.isVisible())
            for button in (self.shell.strip.help, self.host.lock_button):      # 框架一律白字，压在浅蓝上看不清
                picture = button.grab().toImage()
                inks = {picture.pixelColor(x, y).name() for x in range(picture.width()) for y in range(picture.height())}
                self.assertIn(look.color("on_accent").lower(), inks, (mode, button.text()))
                self.assertNotIn({"dark": "#ffffff", "light": look.COLORS["on_accent"][0].lower()}[mode], inks, (mode, button.text()))
            self.assertIn(look.color("bad"), self.shell.strip.text.styleSheet())
            row = self.shell.stack.rows[0].grab().toImage()
            self.assertEqual([look.color("bad").lower(), look.color("bad_soft").lower()], [row.pixelColor(x, 4).name() for x in (2, 12)])

    def test_words(self):
        """新外壳多出来的话：不和 texts.py 撞名，简易里没有行话，用到的每一句都有。"""
        from src.ui import panels
        from src.ui.texts import TEXTS
        self.assertEqual(set(), set(panels.WORDS) & set(TEXTS))
        self.assertEqual({}, {key: text for key, text in panels.WORDS.items()
                              if "_adv." not in key and any(word in text for word in JARGON)})
        used = set()
        for path in Path(panels.__file__).parent.glob("*.py"):
            used |= set(re.findall(r'\bsay\(f?"([\w.]+)"', path.read_text("utf-8")))
        used |= set(re.findall(r'\bsay\(f?"([\w.]+)"', Path("src/ui/mode.py").read_text("utf-8")))
        self.assertEqual(set(), {key for key in used if "." in key} - set(panels.WORDS) - set(TEXTS))


if __name__ == "__main__":
    unittest.main()


class BeforeItIsDone(Shelled):
    """整张图没跑完，点界面上的停止、暂停先问一句（docs/spec/ui-shell.md「没跑完先别停」）。真的任务在跑，真的状态机。"""

    def setUp(self):
        super().setUp()
        from src.ui import actions
        self.actions = actions
        self.clock = [5000.]
        self.enterContext(patch.object(self.shell.state.tracker, "_lost_for", return_value=0.))        # 位置一直认得出：认不出满 30 秒的不问。上面那一拍照真的钟记，刚开机的电脑上差着一大截
        self.enterContext(patch.object(actions, "_now", lambda: self.clock[0]))
        self.enterContext(patch("src.ui.ui_state.time", env.NS(monotonic=lambda: self.clock[0])))
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.enterContext(patch.object(self.shell.state.index, "append"))          # 这里跑的几趟不记：写进这个进程共用的文件夹，后面的测试就成了跑过图的人
        self.enterContext(patch.object(self.task, "paused", False, create=True))
        self.game = self.enterContext(patch.object(actions, "game_open", return_value=True))
        self.task.pause = lambda: setattr(self.task, "paused", True)
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.task.enabled = self.task.running = True
        self.task.config |= {"路线来源": "整图全覆盖", RISK: True}
        self.shell.state.timer.stop()
        self.beat()
        self.task.info["进度"] = "新芽山谷 第 1/5 段 · 点 3/51"
        self.beat()
        self.assertEqual("run", self.shell.state.view.id)

    def beat(self, seconds=1.):
        self.clock[0] += seconds
        self.shell.state.tick()
        self.shell.refresh()
        env.pump()

    def asking(self):
        return self.shell.state.facts.leave

    def big(self):
        start = self.shell.start
        return start.go.text(), start.second.isVisible() and start.second.press.text

    def test_the_big_button_asks_in_its_own_place(self):
        """第一下就暂停，停止留在原位。接着跑只解开这一次暂停，不另开一趟。"""
        start, tops = self.shell.start, set(QApplication.topLevelWidgets())
        from dataclasses import replace
        read = self.shell.state.read
        self.enterContext(patch.object(self.shell.state, "read", lambda: replace(
            read(), overall=self.task.info["进度"], counts={1: 2}, plan=(51,) * 5)))
        self.beat()
        self.assertEqual(1, self.shell.state.facts.seg)
        trip = self.shell.state.tracker.trip
        with patch.object(self.shell, "_come", side_effect=AssertionError("不许把窗口弹到前面")), patch.object(self.shell, "_to_game", side_effect=AssertionError("不许切窗口")):
            start.go.clicked.emit()
            env.pump()
        self.assertEqual((True, "stop"), (self.task.enabled, self.asking()))
        self.assertTrue(self.task.paused)
        self.assertEqual("pause", self.shell.state.view.id)
        self.assertEqual(("就停在这里", "接着跑"), self.big())
        self.assertTrue(start.stay_card.isVisible())
        self.assertIn("还有 5 段没飞完", start.stay_title.text())
        self.assertIn("3 分钟", start.stay_line.text())
        self.assertEqual([], [one.kind for one in self.shell.stack.alerts if one.kind == "stay"], "这一块自己写着，上面不说两遍")
        self.assertEqual(tops, set(QApplication.topLevelWidgets()))
        self.beat()
        with patch.object(self.actions, "_start", side_effect=AssertionError("不能另开一趟")):
            start.second.clicked.emit()
            env.pump()
        self.assertFalse(self.task.paused)
        self.assertIs(trip, self.shell.state.tracker.trip)
        self.assertEqual(1, self.shell.state.facts.seg)
        self.assertEqual((True, "", "停止"), (self.task.enabled, self.asking(), self.big()[0]))
        self.assertFalse(start.stay_card.isVisible())

    def test_still_stop_really_stops(self):
        start = self.shell.start
        start.go.clicked.emit()
        self.assertTrue(self.task.paused)
        # 防误触只拦刚冒出来的「接着跑」，不拦原位的第二次停止。
        start.second.clicked.emit()
        self.assertTrue(self.task.paused)
        start.go.clicked.emit()
        env.pump()
        self.assertFalse(self.task.enabled)

    def test_the_strip_asks_once_and_never_twice(self):
        """状态条上的「停止」：头一下问，第二下真停。翻在别的页上，那一条出在状态条下面。"""
        self.shell.go("found")
        self.beat()
        self.shell.strip.stop.clicked.emit()
        env.pump()
        self.assertTrue(self.task.enabled and self.shell.strip.stop.isVisible())
        row = self.shell.stack.rows[0]
        self.assertEqual(("stay", ["接着跑", "就停在这里"]), (row.alert.kind, [button.text() for button in row.buttons]))
        self.shell.strip.stop.clicked.emit()
        self.assertFalse(self.task.enabled)

    def test_hidden_window_stops_normally_after_three_minutes(self):
        self.shell.strip.stop.clicked.emit()
        self.window.hide()
        with patch.object(self.actions, "nobody_came") as abandoned, patch.object(self.actions, "press_stop", wraps=self.actions.press_stop) as stop:
            for wait in (16, 163):
                self.beat(wait)
                self.assertEqual((True, True, "stop"), (self.task.enabled, self.task.paused, self.asking()))
            self.beat()
            self.assertEqual((False, ""), (self.task.enabled, self.asking()))
            self.beat()
            stop.assert_called_once()
            abandoned.assert_not_called()

    def test_lost_game_or_stale_reply_never_restarts(self):
        self.shell.strip.stop.clicked.emit()
        self.game.return_value = False
        with patch.object(self.actions, "resume_run") as resume:
            self.shell.do(ui_button("stay_on"))
            self.beat()
            self.assertFalse(self.task.enabled)
            self.assertEqual("", self.asking())
            self.shell.do(ui_button("stay_on"))
            resume.assert_not_called()

    def test_no_question_until_the_task_has_released_the_keys(self):
        with patch.object(self.task, "_fronting", False, create=True):
            self.shell.strip.stop.clicked.emit()
            self.assertTrue(self.task.paused)
            self.assertIsNone(self.shell.state.view.stay)
            self.assertEqual("stop_all", self.shell.state.view.main.do)
            self.task._fronting = True
            self.beat()
            self.assertEqual("stop", self.asking())
            self.assertIn("还有 5 段没飞完", self.shell.state.view.stay.line, "地图计数没跟上，仍可用任务这一段的进度")
            self.beat(179)
            self.assertFalse(self.task.enabled)

    def test_no_stale_timeout_after_resume_and_another_pause(self):
        with patch.object(self.task, "_pauses", 1, create=True):
            self.shell.strip.stop.clicked.emit()
            self.assertEqual("stop", self.asking())
            self.task._pauses = 2
            self.beat(181)
            self.assertEqual(("", True, True), (self.asking(), self.task.enabled, self.task.paused))

    def test_resume_at_the_deadline_cannot_continue(self):
        self.shell.strip.stop.clicked.emit()
        self.clock[0] += 180.
        with patch.object(self.actions, "resume_run") as resume:
            self.shell.do(ui_button("stay_on"))
            resume.assert_not_called()
        self.assertFalse(self.task.enabled)

    def test_lost_game_while_waiting_stops_without_an_answer(self):
        self.shell.strip.stop.clicked.emit()
        self.game.return_value = False
        self.beat()
        self.assertFalse(self.task.enabled)
        self.assertFalse(self.asking())

    def test_connection_lost_while_pausing_never_resumes_by_itself(self):
        with patch.object(self.task, "_fronting", False, create=True):
            self.shell.strip.stop.clicked.emit()
            self.task.info["跑图状态"] = "游戏掉线，正在重开游戏"
            self.beat()
            self.assertFalse(self.task.enabled)
            self.assertFalse(self.asking())

    def test_stop_still_works_before_the_pause_is_acknowledged(self):
        with patch.object(self.task, "_fronting", False, create=True):
            self.shell.strip.stop.clicked.emit()
            self.assertTrue(self.task.paused)
            self.shell.strip.stop.clicked.emit()
            self.assertFalse(self.task.enabled)

    def test_pausing_asks_too(self):
        self.window._kibo_mode.choose("advanced")
        self.shell.refresh()
        self.shell.strip.pause.clicked.emit()
        env.pump()
        self.assertEqual((False, "pause"), (self.task.paused, self.asking()))
        self.assertEqual(("接着跑", "还是要暂停"), self.big())
        self.beat()
        self.shell.start.second.clicked.emit()
        self.assertEqual((True, True), (self.task.paused, self.task.enabled))
        self.beat()
        self.assertEqual("pause", self.shell.state.view.id)
        self.shell.strip.stop.clicked.emit()
        self.assertFalse(self.task.enabled, "暂停着再点停止，不问")

    def test_keys_ai_chain_and_quitting_are_never_held(self):
        """停止键、暂停键一按就停。AI、挂机单子、收回风险勾、退出软件都不经过这一句；正问着的时候按也一样。"""
        from src.ui import ai_door
        ways = dict(停止键=lambda: self.window.run_bar.toggle_requested.emit(), 停止=lambda: self.actions.stop_all(), 按钮以外的停止=lambda: self.actions.press_stop(), 退出=lambda: self.shell.quit())
        for asked in (False, True):
            for name, way in ways.items():
                with self.subTest(name, asked=asked), patch.object(self.shell, "_leave"):
                    self.task.enabled = self.task.running = True
                    self.beat()
                    if asked:
                        self.shell.strip.stop.clicked.emit()
                        self.assertEqual("stop", self.asking())
                    way()
                    env.pump()
                    self.assertFalse(self.task.enabled)
                    self.task.running = False
                    self.beat(), self.beat()
                    self.assertEqual("", self.asking())
                    self.shell._leaving = None
                    self.task.paused = False
                    self.task.info["进度"] = ""
                    self.task.enabled = self.task.running = True
                    self.beat()
                    self.task.info["进度"] = "新芽山谷 第 1/5 段 · 点 3/51"
                    self.beat()
        source = Path(ai_door.__file__).read_text("utf-8") + (Path(ai_door.__file__).parent / "chain_run.py").read_text("utf-8")
        self.assertNotRegex(source, r"state\.hold\(|shell\._hold")
        self.env.executor.current_task = self.task
        self.window.run_bar._kibo_pause()
        env.pump()
        self.assertTrue(self.task.paused)

    def test_when_something_is_wrong_it_stops_at_once(self):
        self.task.info["跑图状态"] = "游戏掉线，正在重开游戏"
        self.beat(), self.beat(3)
        self.assertEqual("reopen", self.shell.state.facts.doing)
        self.shell.strip.stop.clicked.emit()
        self.assertFalse(self.task.enabled)

    def test_from_the_tray_with_no_window_open(self):
        """右下角菜单一下就停，收在后台也不用等他再选。"""
        self.window.hide()
        self.shell.tray.stop.trigger()
        self.assertEqual("", self.asking())
        self.assertFalse(self.task.enabled)

    def test_in_a_small_window(self):
        """「开始跑图」拿出去放：够大的自己写着；缩成小条的写不下，出在它上面那一条。"""
        frame = self.out(self.shell.start)
        for size, card in ((QPoint(520, 640), True), (QPoint(330, 200), False)):
            frame.resize(size.x(), size.y())
            env.pump()
            self.beat()
            self.shell.strip.stop.clicked.emit()
            env.pump()
            self.assertEqual((card, not card), (self.shell.start.stay_card.isVisible(), "stay" in [one.kind for one in frame.alerts.alerts]), size)
            self.assertTrue(self.task.paused)
            if not card:
                self.assertIn("3 分钟", frame.alerts.alerts[0].line)
                words = frame.alerts.rows[0]
                self.assertIn("3 分钟", words.line.text())
                self.assertNotIn("…", words.title.text() + words.line.text())
                self.assertEqual("stop_all", self.shell.start.mini_go.press.do)
            self.shell.do(ui_button("stay_on"))
            self.assertTrue(self.task.enabled)
            self.assertFalse(self.task.paused)

    def test_staying_on_his_own_desktop_goes_back_to_the_game(self):
        """用自己桌面的，切出来点的停止：点「接着跑」替他切回游戏，不然它一直停着等。后台跑的不切。"""
        for where in ("desk", "back"):
            with self.subTest(where), patch.object(self.shell, "_to_game", return_value=True) as game:
                self.shell.strip.stop.clicked.emit()
                self.assertEqual("stop", self.asking())
                # 「接着跑」现在会重读任务，模拟桌面也要改在读取处。
                read = self.shell.state.read
                with patch.object(self.shell.state, "read", lambda: replace(read(), back=where == "back")):
                    self.shell.do(ui_button("stay_on"))
                self.assertEqual((where == "desk", True), (game.called, self.task.enabled))
                self.beat()

    def test_on_the_daily_page(self):
        """「每天刷新」那一页的大按钮就是停止：同一个位置，头一下问，再点就停。"""
        from src.ui.panels.p_daily import bottom
        from tests.test_run_to_the_end import flying
        from src.ui.ui_state import view
        f = flying(2, phase="pause", leave="stop", daily=("新芽山谷", "run"), at="run")
        got = bottom(f, view(f), "新芽山谷", ("run",))
        self.assertEqual(("就停在这里", "leave_now", "stop"), (got.go.text, got.go.do, got.go.arg))
        self.assertIn("还没跑完", got.line)

    def test_carry_on_looking_from_the_home_page(self):
        with patch.object(self.actions, "look_rest", return_value="") as look:
            self.shell.do(ui_button("look_rest", ("xysg",)))
            look.assert_called_once()
