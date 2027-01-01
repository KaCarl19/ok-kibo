"""新手清单、每页一小条、帮助页带他去哪，装在真的外壳上走一遍：自己打勾，不替他点，不抢焦点，动过摆法的也看得到。"""
from datetime import datetime
import json
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton

from tests import _floating_env as env
from tests.test_home_panels import clipped, inside, settle, words
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)
START = dict(where="desk", ran_before=False, setup=frozenset({"where", "game"}), risk=False)


class Guided(Shelled):
    tabs = [*env.ALL[:2], env.CYCLE]
    mode = "simple"
    capture = "WGC"
    before = False                                 # 以前跑过图没有

    def setUp(self):
        from src.ui.panels import p_hunt
        from src.kibo.run_index import RunIndex
        from tests import test_hunt_panel as hunt
        self.enterContext(patch.object(RunIndex, "_folders", lambda *_a: ("old",) if self.before else ()))
        super().setUp()
        hunt.fed(self, hunt.land)
        for one in (patch.object(p_hunt, "stamp", lambda: ("甲",)), patch.object(p_hunt, "grounds", dict)):
            self.enterContext(one)
        self.today = ()
        self.shell._today = lambda: (self.today, frozenset())
        self.runs = ()
        self.shell.state.index.recent = lambda count: self.runs[:count]

    def beat(self, **more):
        self.now(**more)
        self.shell.beat()
        settle()

    def find(self, id="k1", **more):
        from src.kibo.records import BEIJING
        from src.ui.panels.p_found import Find
        return Find(id, "xysg", 4100., 4090., datetime(2026, 12, 21, 20, 1, tzinfo=BEIJING), "2026-12-21", "唤雷遗迹传送点东边 40 米", mark=True, **more)

    def kept(self):
        return json.loads(env.PREFS.read_text("utf-8"))

    def list(self):
        """清单现在在首页上的那一份，没有是 None。"""
        shell = self.shell.bench.shells.get("newbie") if self.shell.bench.current == "home" else None
        return shell.body if shell is not None and shell.isVisible() else None

    def active(self, on=True):
        self.enterContext(patch.object(type(self.window), "isActiveWindow", lambda _self: on))


class ListTests(Guided):
    def test_from_beginning_to_end(self):
        """走完三步点了开始才出现；做到一件自己打一个勾；四件齐了自己收起来。开始只在他按大按钮那一下叫过一次。"""
        from src.kibo.run_index import Run
        from src.ui import actions
        from src.ui.ui_state import Button as Press
        self.active()
        self.beat(**START)
        self.assertIsNone(self.list(), "三步还没走完")
        with patch.object(actions, "press", side_effect=lambda press, *_a: "" if press.do == "start_run" else None) as press, patch.object(actions, "start_run") as start:
            self.shell.do(Press("", "start_run"))
            ready = dict(START, setup=frozenset({"where", "game", "risk"}), risk=True)
            self.beat(**(ready | dict(phase="run", maps=("xysg",), seg=1, total=40, pct=2)))
            self.assertIn("正在跑。跑完自己打勾，现在什么都不用点。", words(self.list()))
            self.assertIn("做好 0 件，共 4 件", words(self.list()))
            self.runs, self.today = (Run("1", ended="done", found=1),), (self.find(),)
            ready["ran_before"] = True
            self.beat(**ready)
            self.assertIn("看看找到了什么", words(self.list()))
            self.list().go.clicked.emit()
            settle()
            self.assertEqual("found", self.shell.bench.current)
            self.beat(**ready)
            self.shell.go("home")
            settle()
            self.assertIn("自己去抓一只，回来标一下", words(self.list()))
            self.list().go.clicked.emit()
            settle()
            self.assertEqual(("found", "k1"), (self.shell.bench.current, self.shell._find), "选中最新的一只")
            self.today = (self.find(caught="caught"),)
            self.beat(**ready)
            self.shell.go("home")
            settle()
            self.assertIn("做好 3 件，共 4 件", words(self.list()))
            self.list().go.clicked.emit()
            settle()
            self.assertEqual("help", self.shell.bench.current)
            self.beat(**ready)
            self.assertIn("新手清单都做完了，先收起来。想再看，在「帮助」里。", self.says())
            self.shell.go("home")
            settle()
            self.assertIsNone(self.list())
            start.assert_not_called()
            self.assertEqual(1, sum(call.args[0].do.startswith(("start", "stop", "resume")) for call in press.call_args_list), "清单自己不开始、不停止")
        self.assertEqual({"tips": True, "list": False, "begun": True, "got": ["run", "look", "mark", "more"]}, self.kept()["newbie"])

    def test_waiting_for_him_is_not_running(self):
        """头一趟停着等他：清单不说「正在跑」，没话说的时候不空出一行。"""
        self.beat(**self.RUN)
        self.assertIn("正在跑。跑完自己打勾，现在什么都不用点。", words(self.list()))
        self.beat(**self.RUN, live="covered")
        self.assertNotIn("正在跑", " ".join(words(self.list())))
        self.assertFalse(self.list().note.isVisible())
        self.beat(**(self.RUN | dict(phase="pause")))
        self.assertIn("点首页的大按钮。跑完一张图，或者找到一只停下来，这里自己打勾。", words(self.list()))

    def test_not_wanted(self):
        self.beat()
        self.list().off.clicked.emit()
        settle()
        self.assertIsNone(self.list())
        self.assertIn("收起来了。想再看，在「帮助」的「新手引导」里。", self.says())
        self.beat()
        self.assertIsNone(self.list(), "以后都不出")

    def test_who_only_watches_gets_it_too(self):
        from src.ui.ui_state import Watching
        self.beat(**START, watch=Watching(True, datetime(2026, 12, 21, 20, 30)))
        self.assertIn("等它看到一只", words(self.list()))
        self.assertFalse(self.list().go.isVisible())

    def test_put_away_in_adjusting_counts_as_not_wanted(self):
        """他在「调整界面」里自己收起来的，重开也不再出。"""
        self.beat()
        self.host.set_unlocked(True)
        self.shell.edit.put_off("newbie")
        settle()
        self.host.set_unlocked(False)
        self.beat()
        self.assertFalse(self.kept()["newbie"]["list"])
        self.assertIsNone(self.list())

    def test_undo_is_not_disturbed(self):
        """它自己露面，不算他调了一步。"""
        self.beat(**START)
        steps = self.host.history.count
        self.beat()
        self.assertIsNotNone(self.list())
        self.assertEqual(steps, self.host.history.count)


class OldUsers(Guided):
    before = True

    def test_nothing_comes_by_itself_but_can_be_asked_for(self):
        """动过首页摆法的老用户：平时什么都不出，在「帮助」里点了才有；拿到外面再点「不用了」，小窗也收了。"""
        from src.kibo.run_index import Run
        self.runs = (Run("1", ended="done", found=0),)
        self.beat()
        self.assertIsNone(self.list())
        self.shell.go("map")
        settle()
        self.assertFalse(self.shell.tip.isVisible())
        self.shell.go("home")
        self.shell.bench.nudge("last", "up")                       # 动过了，照存着的摆
        settle()
        self.shell.go("help")
        settle()
        self.shell.widgets["help/guide"].list.clicked.emit()
        settle()
        self.beat()
        self.assertEqual("home", self.shell.bench.current, "点了就带他去看")
        body = self.list()
        self.assertIn("跑完头一趟", words(body))
        self.assertIn("做好 1 件，共 4 件", words(body), "跑过的那件是勾好的")
        self.out(body)
        body.off.clicked.emit()
        settle()
        self.assertFalse(self.host.is_out(body))
        self.assertIsNone(self.list())

    def test_put_away_before_and_asked_for_again(self):
        self.shell._do_guide_on(None)
        settle()
        self.shell.bench.set_shown("newbie", False)
        self.beat()
        self.assertFalse(self.kept()["newbie"]["list"])
        self.shell._do_guide_on(None)
        self.beat()
        self.assertIsNotNone(self.list())
        self.assertTrue(self.kept()["newbie"]["list"])


    def test_asked_for_in_one_mode_is_there_in_the_other(self):
        """两种模式各有一份摆法：在进阶里收起过、首页又动过的，在简易里点了「再看」，换过去也还在。"""
        self.shell._do_guide_on(None)
        self.window._kibo_mode.choose("advanced")
        self.shell.go("home")
        settle()
        self.shell.bench.nudge("last", "up")
        self.shell.bench.set_shown("newbie", False)
        self.beat()
        self.assertIsNone(self.list())
        self.window._kibo_mode.choose("simple")
        self.shell._do_guide_on(None)
        self.beat()
        self.assertIsNotNone(self.list())
        self.window._kibo_mode.choose("advanced")
        self.shell.go("home")
        self.beat()
        self.assertIsNotNone(self.list())
        self.assertTrue(self.kept()["newbie"]["list"])


class TipTests(Guided):
    def visit(self, page):
        self.shell.go("home")
        settle()
        self.shell.go(page)
        settle()

    def test_comes_twice_at_most(self):
        self.beat()
        self.visit("map")
        self.assertTrue(self.shell.tip.isVisible())
        self.assertIn("点了才会动鼠标键盘", words(self.shell.tip))
        self.beat()
        self.assertTrue(self.shell.tip.isVisible(), "在这一页上就一直在")
        self.shell.go("home")
        settle()
        self.assertFalse(self.shell.tip.isVisible())
        self.visit("map")
        self.assertTrue(self.shell.tip.isVisible())
        self.visit("map")
        self.assertFalse(self.shell.tip.isVisible(), "没点的出过两次也不再出")
        self.assertEqual(2, self.kept()["seen"]["tip_map"])
        self.shell.strip.how.clicked.emit()
        settle()
        self.assertTrue(self.shell.tip.isVisible(), "「?」一直点得开")
        self.shell.strip.how.clicked.emit()
        settle()
        self.assertFalse(self.shell.tip.isVisible(), "再点收起")

    def test_got_it(self):
        self.beat()
        self.visit("map")
        self.shell.tip.ok.setFocus()
        self.shell.tip.ok.clicked.emit()
        settle()
        self.assertFalse(self.shell.tip.isVisible())
        self.assertIs(self.shell.strip.how, self.window.focusWidget(), "焦点交给「?」")
        self.visit("map")
        self.assertFalse(self.shell.tip.isVisible())
        self.assertIs(True, self.kept()["seen"]["tip_map"])

    def test_only_where_there_is_something_to_say(self):
        self.beat()
        for page, there in (("home", False), ("map", True), ("found", True), ("help", False), ("setting", False)):
            with self.subTest(page):
                self.shell.go(page)
                settle()
                self.assertEqual(there, self.shell.strip.how.isVisible())
                self.assertEqual(page == "map", self.shell.tip.isVisible(), "别的要点「?」才出")

    def test_never_pops_up_under_his_hand(self):
        """小条只在翻页的那一刻出现。"""
        self.beat()
        self.shell.go("map")
        self.shell.tip.ok.clicked.emit()
        for _ in range(3):
            self.beat()
        self.assertFalse(self.shell.tip.isVisible())

    def test_page_taken_out(self):
        self.beat()
        self.shell.go("map")
        settle()
        self.out(self.shell.widgets["map"])
        settle()
        self.beat()
        self.assertFalse(self.shell.tip.isVisible() or self.shell.strip.how.isVisible())

    def test_farming_says_which_desktop(self):
        from src.ui import texts
        self.window._kibo_mode.choose("advanced")
        self.beat(where="desk")
        self.visit("hunt")
        self.assertIn(texts.t("tip.hunt_desk"), words(self.shell.tip))
        self.beat(where="back")
        self.assertIn(texts.t("tip.hunt"), words(self.shell.tip))

    def test_hunt_tip_follows_missing_books_without_reopening(self):
        from src.ui.panels import p_hunt
        self.window._kibo_mode.choose("advanced")
        missing = p_hunt.Land(stamp=p_hunt.stamp())
        with patch.object(p_hunt.HuntPanel, "_survey"):
            self.beat(where="desk")
            self.visit("hunt")
            hunt = self.shell.widgets["hunt"]
            hunt._surveyed((missing, {}))
            self.beat(where="desk")
            self.assertTrue(hunt.retry.isVisible())
            self.assertIn(hunt.retry.text(), self.shell.tip.shown.words)
            self.assertNotIn("开始打", self.shell.tip.shown.words)
            self.assertIn("会动鼠标键盘", words(self.shell.tip))
            hunt.retry.setEnabled(False)
            self.shell._show_tip()
            self.assertIn("正在找", self.shell.tip.shown.words)
        hunt._surveyed((p_hunt.survey(), {}))
        self.beat(where="desk")
        self.assertIn("先自己打开游戏", self.shell.tip.shown.words)
        self.assertNotIn("再找一次", self.shell.tip.shown.words)
        self.assertEqual(self.kept()["seen"]["tip_hunt"], 1)
        self.shell.tip.ok.clicked.emit()
        hunt._surveyed((missing, {}))
        self.beat(where="desk")
        self.assertFalse(self.shell.tip.isVisible())
        self.shell.strip.how.clicked.emit()
        self.assertIn("再找一次", self.shell.tip.shown.words)

    def test_stop_is_never_covered(self):
        from src.ui import look
        self.beat(**self.RUN)
        for size in ((600, 560), (1280, 720)):
            self.window.resize(*size)
            self.visit("map")
            self.shell.strip.how.clicked.emit() if not self.shell.tip.isVisible() else None
            settle()
            self.assertTrue(inside(self.window, self.shell.strip.stop))
            self.assertTrue(self.shell.tip.isVisible())
            top = self.shell.tip.mapTo(self.window, self.shell.tip.rect().topLeft()).y()
            self.assertGreaterEqual(top, look.STATUS_H)


class LeadTests(Guided):
    def test_every_place_it_leads_to(self):
        """「带我去」九个去处都到得了；在进阶里的，先换成进阶。什么都不开始。"""
        from src.ui import actions
        from src.ui.panels import p_help
        self.beat()
        with patch.object(actions, "press", side_effect=actions.press) as press, patch.object(actions, "start_run") as start, patch.object(actions, "stop_all") as stop:
            for id, page in dict(daily="daily", tools="tools", watch="home", goto="map", hunt="hunt", box="box", ai="ai", stats="stats").items() | {("raise", "raise")}:
                with self.subTest(id):
                    self.window._kibo_mode.choose("simple")
                    self.shell.go("help")
                    self.shell.widgets["help/more"].doors[id].clicked.emit()
                    settle()
                    self.assertEqual(page, self.shell.bench.current)
                    self.assertEqual(id in p_help.IN_ADVANCED, self.window._kibo_mode.advanced)
            start.assert_not_called()
            stop.assert_not_called()
            self.assertFalse([call for call in press.call_args_list if call.args[0].do.startswith(("start", "stop", "resume"))])
        self.assertEqual({one for one, *_ in p_help.MORE}, {"daily", "tools", "watch", "goto", "raise", "hunt", "box", "ai", "stats"})

    def test_every_page_on_the_left_is_explained_somewhere(self):
        """每天刷新、小工具做好了好几版，「还能做什么」里没有，点「这页怎么用」也没有。左栏里再多一页，这两处至少写一处。"""
        from src.ui import newbie
        from src.ui.panels import p_help
        from src.ui.panels.shell_guide import PAGES
        self.window._kibo_mode.choose("advanced")
        self.beat()
        told = {PAGES.get(one, one) for one, *_ in p_help.MORE} | set(newbie.TIPS)
        there = self.shell._visible_pages()
        self.assertLessEqual({"daily", "tools", "hunt"}, there)
        self.assertEqual(set(), there - told - {"home", "child", "help", "setting"}, "首页、帮助、设置、后台桌面自己写着怎么用")

    def test_every_trouble_button_goes_somewhere(self):
        from src.ui.panels import p_help
        self.beat()
        want = dict(still="help", paused="home", turn="auto", stop="setting", where="found", read="setting", lines="map")
        for one in p_help.TROUBLES:
            if one.go is None or one.go.do == "see_desk":
                continue
            with self.subTest(one.id):
                self.window._kibo_mode.choose("simple")
                self.shell.go("help")
                self.shell.widgets["help/trouble"].doors[one.id].clicked.emit()
                settle()
                self.assertEqual(want.pop(one.id), self.shell.bench.current)
        self.assertFalse(want)
        self.shell._do_see_guide("game")
        settle()
        self.assertIn("去游戏里弄好两样", words(self.shell.widgets["help/guide"]))

    def test_brings_the_window_back_too(self):
        """帮助那一块拿出去成了小窗、主窗口收着：点哪个带他去的，主窗口都要出来。"""
        from src.ui.panels import p_help
        self.beat()
        self.shell.go("help")
        settle()
        block = self.shell.widgets["help/trouble"]
        self.out(block)
        for one in p_help.TROUBLES:
            if one.go is None or one.go.do == "see_desk":
                continue
            with self.subTest(one.id), patch.object(self.shell, "_come") as come:
                block.doors[one.id].clicked.emit()
                come.assert_called()

    def test_readme_opens_at_the_right_place(self):
        from src.ui.panels import shell_guide
        with patch.object(shell_guide.QDesktopServices, "openUrl", return_value=True) as go:
            self.shell._do_see_readme(None)
        self.assertIn("github.com/KaCarl19/ok-kibo", go.call_args.args[0].toString())
        self.assertEqual("出了问题怎么说", go.call_args.args[0].fragment())
        with patch.object(shell_guide.QDesktopServices, "openUrl", return_value=False):
            self.shell._do_see_readme(None)
        self.assertTrue(any("没能打开浏览器" in one for one in self.says()))

    def packed(self, during=lambda: None, less=""):
        from src.ui.panels import p_help
        self.shell._later = lambda _name, work, done: (during(), done(work()), True)[-1]
        with patch.object(p_help, "pack", return_value=p_help.Packed(env.Path("x.png"), less)):
            self.shell._do_pack(False)
        settle()

    def test_packing_from_home_lands_on_the_same_card(self):
        self.beat(**self.HELP)
        self.packed()
        self.assertEqual("help", self.shell.bench.current)
        card = self.shell.widgets["help/trouble"].sent_card
        self.assertTrue(card.isVisible())
        self.assertIn("首页写着：停下来了，要你帮个忙：坐骑饿了", card.words.text())
        self.assertFalse(card.less.isVisible())

    def test_left_out_is_said_even_when_he_is_elsewhere(self):
        self.beat(**self.HELP)
        self.packed(lambda: self.shell.go("map"), "截图少带了 3 张。")
        self.assertTrue(any("截图少带了 3 张。" in one for one in self.says()))

    def test_packing_does_not_pull_him_back(self):
        """打包的时候他翻到别处去了，不拉他回来，弹一句就行。"""
        self.beat(**self.HELP)
        self.packed(lambda: self.shell.go("map"))
        self.assertEqual("map", self.shell.bench.current)
        self.assertTrue(any("打好了" in one for one in self.says()))


class Quiet(Guided):
    def test_nothing_takes_the_focus_or_starts_anything(self):
        """每一种引导都弄出来一遍：不抢焦点，不激活窗口，设置、风险勾没变。"""
        from src.ui import actions, native
        self.beat(**START)
        before = dict(self.task.config)
        self.shell.nav.item("home").setFocus()
        held = self.window.focusWidget()
        user = MagicMock()
        with patch.object(actions, "start_run") as start, patch.object(actions, "stop_all") as stop, patch.object(type(self.window), "activateWindow") as rise, patch.object(
                native, "user32", return_value=user):
            self.beat()
            self.today = (self.find(),)
            self.beat()
            for page in ("map", "found", "home"):
                self.shell.go(page)
                settle()
                self.beat()
            self.assertIs(held, self.window.focusWidget())
            for one in (start, stop, rise, user.SetForegroundWindow):
                one.assert_not_called()
        self.assertEqual(before, dict(self.task.config))


class Broken(Guided):
    """坏的 kibo_ui.json 打得开。"""

    def setUp(self):
        from src.ui.layout_store import JsonFile
        load = JsonFile.load
        self.enterContext(patch.object(JsonFile, "load", lambda file: load(file) | ({"newbie": 7, "seen": {"tip_map": "x"}} if file.path.name == env.PREFS.name else {})))
        super().setUp()

    def test_opens_and_starts_over(self):
        self.beat()
        self.assertIsNotNone(self.list())
        self.shell.go("map")
        settle()
        self.assertTrue(self.shell.tip.isVisible())

    def test_taken_off_leaves_nothing_behind(self):
        from src.ui import newbie
        self.beat()
        self.assertTrue(newbie.shown)
        self.shell.unbuild()
        self.assertFalse(newbie.shown)


class Fits(Guided):
    def test_fits_everywhere(self):
        """每种大小、两种模式、深浅：没有切掉的字，按钮都用键盘走得到。"""
        from ok.ui.qt.common.config import cfg
        from ok.ui.qt.kit.theme import Theme, theme
        self.enterContext(patch.object(self.shell.prefs, "put", side_effect=lambda **values: self.shell.prefs.data.update(values) or True))
        self.today = (self.find(),)
        for size in ((600, 560), (700, 900), (1000, 560), (1200, 800), (1280, 720), (1707, 830), (1920, 1040)):
            for mode in ("simple", "advanced"):
                dark = mode == "simple"
                cfg.theme_mode = "dark" if dark else "light"
                theme.set_theme(Theme.DARK if dark else Theme.LIGHT)
                self.window._kibo_mode.choose(mode)
                self.window.resize(*size)
                self.shell.prefs.data["newbie"] = {"tips": True, "list": True, "begun": True, "got": ["run", "look"]}
                self.shell._put_list(True)
                self.beat()
                self.shell.go("home")
                settle()
                with self.subTest(size=size, mode=mode, page="home"):
                    self.assertEqual([], clipped(self.list()))
                for page in ("map", "found", *(() if dark else ("auto", "hunt", "box", "ai", "stats"))):
                    self.shell.go(page)
                    settle()
                    if not self.shell.tip.isVisible():
                        self.shell.strip.how.clicked.emit()
                        settle()
                    with self.subTest(size=size, mode=mode, page=page):
                        self.assertEqual([], clipped(self.shell.tip))
                        self.assertLessEqual(self.shell.tip.height(), 120)
                        self.assertTrue(inside(self.window, self.shell.tip.ok) and inside(self.window, self.shell.strip.how))
                self.shell.go("help")
                settle()
                with self.subTest(size=size, mode=mode, page="help"):
                    for key in ("guide", "more", "trouble"):
                        self.assertEqual([], clipped(self.shell.widgets[f"help/{key}"]))
        for button in (*self.shell.widgets["home/newbie"].findChildren(QAbstractButton), self.shell.tip.ok, self.shell.strip.how):
            self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
            self.assertTrue(button.accessibleName())


if __name__ == "__main__":
    unittest.main()
