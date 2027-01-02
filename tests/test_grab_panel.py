"""「小工具」里的「抓眼前这一只」：点一下先看清单，点了同意才交代一次作业；做不了的每一种都说清楚接下来怎么办。
任务是假的，作业名和选项照真的查，清单和凭证是真的；账、名单、同意过的事都在临时目录里。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QAbstractButton

from tests import _floating_env as env
from tests.test_box_panel import RISK, Task
from tests.test_home_panels import Board, clipped, inside, settle, space, words
from tests.test_shell import Shelled
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
CAP, DAY, EACH = "自动星结最高用到", "自动星结每天最多几张", "自动星结每只最多几张"


def on_paper(case) -> None:
    """账、名单放进临时文件夹。卡面图样当作有：没有的另外测。"""
    from src.kibo import account, capture_plan, catch_cards, catch_skips, consent
    folder = case.folder = Path(case.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
    case.enterContext(patch.object(capture_plan, "PATH", folder / "capture_log.jsonl"))
    case.enterContext(patch.object(catch_skips, "PATH", folder / "kibo_skips.json"))
    case.enterContext(patch.object(catch_cards, "PATH", folder / "kibo_cards.json"))
    case.enterContext(patch.object(capture_plan, "faces", lambda *_: {}))
    case.enterContext(patch.object(capture_plan, "_tickets", {}))
    case.enterContext(patch.object(consent, "PATH", folder / "consent.json"))
    case.who = SimpleNamespace(tag="甲", join=lambda *_a, **_k: None)
    case.enterContext(patch.object(account, "at", lambda *_: case.who))
    consent.reload()
    case.addCleanup(consent.reload)


class Panel(Board):
    SIZE = 420, 420

    def setUp(self):
        super().setUp()
        from ok import og
        from src.kibo import capture_plan, game_launcher
        from src.ui import actions
        from src.ui.panels import p_grab
        on_paper(self)
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 假游戏用核对过的版本
        self.plan, self.actions, self.ui = capture_plan, actions, p_grab
        self.task, self.route = Task(), env.make_task("KiboRouteTask", "自动跑图", **{CAP: "蓝卡", DAY: 10, EACH: 3})
        self.assertIn("蓝卡", capture_plan.TINTS)
        self.executor = SimpleNamespace(exclusive_owner=None, onetime_tasks=[self.route, self.task],
                                        get_task_by_class_name={"AIControlTask": self.task, "KiboRouteTask": self.route}.get)
        self.devices = SimpleNamespace(back=True, uses_child_session=lambda: self.devices.back, hwnd_window=SimpleNamespace(exists=True))
        for name, value in dict(executor=self.executor, device_manager=self.devices, app=None, main_window=None).items():
            self.enterContext(patch.object(og, name, value, create=True))
        self.server, self.clock = None, [100.]
        self.enterContext(patch.object(game_launcher, "playing", lambda: self.server))
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.enterContext(patch.object(actions, "_now", lambda: self.clock[0]))
        self.addCleanup(actions._stop_timer)
        self.panel = self.put(p_grab.GrabPanel(), *self.SIZE)
        self.look()

    def look(self):
        self.panel.sync()
        settle()

    def tap(self, button=None):
        """隔一会儿再点：字刚换过的那一下不算。"""
        self.clock[0] += 1
        (button or self.panel.go).clicked.emit()
        self.look()

    def said(self):
        return "\n".join(words(self.panel))


class Asks(Panel):
    def test_says_what_it_is_for(self):
        said = self.said()
        for word in ("特殊奇波", "跟前", "站在地上", "幻彩卡从来不"):
            self.assertIn(word, said)
        self.assertEqual("抓眼前这一只", self.panel.go.text())
        self.assertTrue(self.panel.go.isEnabled())

    def test_the_card_setting_is_the_one_there_already_is(self):
        """用到哪种卡就是跑图任务里那一项，这里改了那边也改，那边改了这里跟着变。"""
        self.assertEqual("蓝卡", self.panel.cap.currentText())
        self.route.config[CAP] = "白卡"
        self.look()
        self.assertEqual("白卡", self.panel.cap.currentText())
        self.panel.cap.activated.emit(self.plan.TINTS.index("紫卡"))
        self.assertEqual("紫卡", self.route.config[CAP])

    def test_nothing_happens_before_the_nod(self):
        """点一下只摊开清单：用哪些卡、最多几张。没有凭证，作业没交代，一个键都不会按。"""
        self.tap()
        self.assertEqual([], self.task.asked)
        self.assertEqual({}, self.plan._tickets)
        said = self.said()
        for word in ("眼前这只特殊奇波", "普通的星结卡", "每只最多 3 张", "不能撤回", "幻彩卡不会用"):
            self.assertIn(word, said)
        self.assertNotIn("碰到什么都抓", said, "上面才说过普通的不抓")
        self.assertEqual("同意，去抓", self.panel.go.text())
        self.tap(self.panel.no)
        self.assertEqual(([], "抓眼前这一只"), (self.task.asked, self.panel.go.text()))
        self.assertNotIn("不能撤回", self.said())

    def test_one_nod_one_errand(self):
        """点了同意只交代一次，凭证是真的、照他看过的那一张。"""
        self.tap()
        self.tap()
        self.assertEqual(1, len(self.task.asked))
        name, options = self.task.asked[0]
        self.assertEqual(("capture", {"ticket", "special"}), (name, set(options)))
        self.assertTrue(options["special"], "不说是特殊的，作业就当普通的抓")
        offer = self.plan.peek(options["ticket"])
        self.assertEqual((3, 3, "眼前这只特殊奇波"), (offer.each, offer.most, offer.who))
        self.assertTrue(all(self.plan.KINDS[key].tint <= self.plan.TINTS.index("蓝卡") for key in offer.listed))
        self.assertNotIn(self.plan.RAINBOW, offer.listed)

    def test_two_quick_presses_are_not_a_nod(self):
        self.tap()
        self.panel.go.clicked.emit()                                            # 双击的第二下，正落在「同意」上
        self.look()
        self.assertEqual([], self.task.asked)

    def test_every_time_is_asked_again(self):
        for n in (1, 2):
            self.tap()
            self.assertEqual("同意，去抓", self.panel.go.text())
            self.tap()
            self.assertEqual(n, len(self.task.asked))
            self.task.done(text="抓到了。")
            self.look()

    def test_unanswered_offscreen_dialog_is_reported(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog
        dialog = QDialog(self.panel)
        QTimer.singleShot(500, dialog.reject)      # 没装看门的也不会卡住
        with patch.object(env, "MODAL_MS", 10, create=True):
            dialog.exec()
        self.assertEqual(["QDialog"], self.unanswered)
        self.unanswered.clear()

    def test_confirmation_has_one_nondefault_button_and_can_be_closed(self):
        from PySide6.QtWidgets import QDialog, QLabel, QPushButton
        from src.ui import guard11_ui

        def answer(dialog):
            self.assertEqual(["测试提醒"], [line.text() for line in dialog.findChildren(QLabel)])
            yes, = dialog.findChildren(QPushButton)
            self.assertEqual("我知道了", yes.text())
            self.assertFalse(yes.autoDefault() or yes.isDefault())
            yes.clicked.emit() if accept else dialog.reject()
            return dialog.result()

        with patch.object(self.panel, "isActiveWindow", return_value=True), patch.object(QDialog, "exec", answer):
            for accept in (False, True):
                self.assertEqual(accept, guard11_ui._ask(self.panel, "测试提醒", "我知道了"))

    def test_stop_during_confirmation_invalidates_late_yes(self):
        from PySide6.QtWidgets import QDialog
        from src.ui import guard11_ui
        with patch.object(self.panel, "isActiveWindow", return_value=True), patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                patch("src.ui.actions.stopped_at", side_effect=(1, 2)):
            self.assertFalse(guard11_ui._ask(self.panel, "要继续吗？", "继续使用"))

    def test_confirmation_uses_the_detached_window(self):
        from PySide6.QtWidgets import QApplication, QDialog, QWidget
        from src.ui import guard11_ui, floating
        other = QWidget()
        self.addCleanup(other.deleteLater)
        with patch.object(self.panel, "isActiveWindow", return_value=False), patch.object(QApplication, "activeWindow", return_value=other), \
                patch.object(floating, "FloatingWindow", QWidget), patch.object(QDialog, "exec", lambda dialog: int(dialog.parent() is other)):
            self.assertTrue(guard11_ui._ask(self.panel, "测试", "我知道了"))

    def test_detached_dialog_is_visible_to_its_window(self):
        from PySide6.QtWidgets import QApplication, QDialog, QWidget
        from src.ui import guard11_ui, floating
        other = QWidget()
        self.addCleanup(other.deleteLater)
        dialogs = floating.FloatingWindow.dialogs

        def opened(dialog):
            dialog.show()
            try:
                self.assertIn(dialog, dialogs(other))
            finally:
                dialog.reject()
            return dialog.result()

        with patch.object(self.panel, "isActiveWindow", return_value=False), patch.object(QApplication, "activeWindow", return_value=other), \
                patch.object(floating, "FloatingWindow", QWidget), patch.object(QDialog, "exec", opened):
            self.assertFalse(guard11_ui._ask(self.panel, "测试", "我知道了"))

    def test_closing_the_owner_during_a_question_never_confirms(self):
        from PySide6.QtWidgets import QApplication, QDialog, QWidget
        from shiboken6 import delete
        from src.ui import guard11_ui
        owner = QWidget()

        def close_owner(_):
            delete(owner)
            return QDialog.DialogCode.Accepted

        with patch.object(owner, "isActiveWindow", return_value=True), patch.object(QApplication, "activeWindow", return_value=owner), \
                patch.object(QDialog, "exec", close_owner):
            self.assertFalse(guard11_ui._ask(owner, "测试", "我知道了"))

    def test_offer_replaced_while_confirming_game_update(self):
        self.tap()

        def confirm(*_):
            self.route.config[EACH] = 1
            self.panel.sync()
            return True

        with patch("src.ui.guard11_ui.permit", side_effect=confirm):
            self.tap()
        self.assertEqual([], self.task.asked)
        self.assertEqual({}, self.plan._tickets)

    def test_the_list_changed_while_he_was_reading(self):
        """看着的时候调低了一档：换成新的给他看，说一声，刚换过的那一下点了不算。"""
        self.tap()
        self.clock[0] += 1
        self.route.config[EACH] = 1
        self.panel.go.clicked.emit()
        self.look()
        self.assertEqual([], self.task.asked)
        self.assertIn("每只最多 1 张", self.said())
        self.assertIn("刚变过", self.said())
        self.tap()
        self.assertEqual(1, self.plan.peek(self.task.asked[0][1]["ticket"]).each)

    def test_not_taken_gives_the_nod_back(self):
        """任务没收下：凭证收回来，不留给别的事用。"""
        for why, word in (("busy", "别的事"), ("abroad", "没有动游戏"), ("risk", "打个勾"), ("别的缘故", "再点一次")):
            with self.subTest(why), patch.object(self.task, "run_errand", return_value=why) as run:
                self.tap()
                self.tap()
                self.assertEqual(1, run.call_count)
                self.assertEqual({}, self.plan._tickets)
                self.assertIn(word, self.said())
                self.assertEqual("抓眼前这一只", self.panel.go.text())


class OwnDesk(Panel):
    """用自己的桌面：点了同意先数五秒，让人把手拿开。"""

    def setUp(self):
        super().setUp()
        self.devices.back = False
        from ok import og
        self.bar = SimpleNamespace(hotkey=lambda: "F9", _kibo_hotkey_ok=True)
        self.enterContext(patch.object(og, "main_window", SimpleNamespace(run_bar=self.bar)))

    def test_a_stop_key_that_works(self):
        """用自己的桌面，抓的时候鼠标归软件，点不到「停止」：停止键按不动就不开始，和跑图一样。"""
        for change in (dict(hotkey=lambda: ""), dict(_kibo_hotkey_ok=False)):
            with self.subTest(change), patch.multiple(self.bar, **change):
                self.look()
                self.assertIn("停止键", self.panel.status.text())
                self.assertFalse(self.panel.go.isEnabled())
        self.look()
        self.assertTrue(self.panel.go.isEnabled())
        self.devices.back, self.bar._kibo_hotkey_ok = True, False
        self.look()
        self.assertTrue(self.panel.go.isEnabled(), "在后台做的，鼠标还是他的")

    def test_the_stop_key_went_away_while_counting(self):
        self.tap()
        self.tap()
        self.bar._kibo_hotkey_ok = False
        self.count_out()
        self.assertEqual(([], {}), (self.task.asked, self.plan._tickets))
        self.assertIn("停止键", self.said())

    def test_closed_on_his_own_desk(self):
        self.devices.hwnd_window.exists = False
        self.look()
        self.assertIn("游戏还没开", self.panel.status.text())
        self.assertNotIn("后台桌面", self.panel.status.text())

    def count_out(self):
        self.clock[0] += self.actions.COUNT_S + 1
        self.actions._tick()
        self.look()

    def test_counts_first(self):
        self.tap()
        self.assertIn("把手从鼠标键盘上拿开", self.said())
        self.tap()
        self.assertEqual(([], {}), (self.task.asked, self.plan._tickets))
        self.assertRegex(self.said(), "\\d 秒后开始")
        self.count_out()
        self.assertEqual(1, len(self.task.asked))

    def test_changed_his_mind_while_counting(self):
        self.tap()
        self.tap()
        self.assertEqual("先不开始", self.panel.go.text())
        self.tap()
        self.count_out()
        self.assertEqual(([], 0), (self.task.asked, self.actions.counting()))

    def test_things_changed_while_counting(self):
        """数着的这几秒里换了游戏号、改了设置、游戏关了：他点过头的那一张都不算了。"""
        def account(): self.who.tag = "乙"
        def setting(): self.route.config[EACH] = 1
        def closed(): self.devices.hwnd_window.exists = False
        for change, word in ((account, "换了游戏号"), (setting, "刚变过"), (closed, "游戏还没开")):
            with self.subTest(change.__name__):
                self.tap()
                self.tap()
                change()
                self.count_out()
                self.assertEqual(([], {}), (self.task.asked, self.plan._tickets))
                self.assertIn(word, self.said())
                self.panel.forget()
                self.look()


class Blocked(Panel):
    """做不了的时候：按不动，写着接下来怎么办，一种一句。"""

    def blocks(self):
        def risk(): self.task.config[RISK] = False
        def closed(): self.devices.hwnd_window.exists = False
        def running(): self.route.enabled = True
        def other():
            self.executor.onetime_tasks.append(env.make_task("别的"))
            self.executor.onetime_tasks[-1].enabled = True
        def chore(): self.task.run_errand("home_crew")
        def remote(): self.executor.exclusive_owner = object()
        def abroad(): self.server = "ja"
        def soon(): self.actions._run.due, self.actions._run.launch = self.clock[0] + 5, print
        def nothing(): self.executor.get_task_by_class_name = lambda _name: None
        return dict(risk=(risk, "打个勾"), closed=(closed, "先打开游戏"), running=(running, "跑图或者打奇波"), other=(other, "别的事"), chore=(chore, "看家园中枢该换谁"), remote=(remote, "断开"),
                    abroad=(abroad, "日服"), soon=(soon, "马上"), nothing=(nothing, "过几秒"))

    def test_each_says_what_to_do_next(self):
        seen = {}
        for name in self.blocks():
            with self.subTest(name):
                self.setUp()
                change, word = self.blocks()[name]
                change()
                self.look()
                self.assertIn(word, self.panel.status.text())
                self.assertFalse(self.panel.go.isEnabled())
                self.tap()                                                      # 就算点到了，也什么都不做
                self.assertFalse([one for one in self.task.asked if one[0] == "capture"])
                self.assertNotIn("不能撤回", self.said())
                seen[name] = self.panel.status.text()
                self.doCleanups()
        self.assertEqual(len(seen), len(set(seen.values())), "每一种都有自己的一句")

    def test_ticking_the_risk_box_here_is_enough(self):
        """没勾过的，勾就摆在这一块里；勾了马上点得动。只有他自己点了才写。"""
        self.assertFalse(self.panel.agree.isVisible())
        self.task.config[RISK] = False
        self.look()
        self.assertTrue(self.panel.agree.isVisible())
        self.assertEqual(RISK, self.panel.agree.text())
        space(self.panel.agree)
        self.look()
        self.assertIs(True, self.task.config[RISK])
        self.assertTrue(self.panel.go.isEnabled())

    def test_the_game_is_on_the_other_desk(self):
        """选的是在后台跑，人却在自己的桌面上玩、碰到了一只：只说「游戏还没开」他看不懂，要说去哪里换。"""
        self.devices.hwnd_window.exists = False
        self.look()
        for word in ("后台桌面", "首页", "用我现在的桌面"):
            self.assertIn(word, self.panel.status.text())

    def test_blocked_while_the_list_is_open(self):
        self.tap()
        self.devices.hwnd_window.exists = False
        self.look()
        self.assertIn("先打开游戏", self.panel.status.text())
        self.assertFalse(self.panel.go.isEnabled())
        self.assertTrue(self.panel.no.isEnabled())

    def test_no_cards_to_use(self):
        """今天的用完了、调成一张都不用、分不清卡、名单坏了：不摊清单，各说各的。"""
        def spent():
            for _ in range(10):
                self.plan.Book().begin("1000001")
        def zero(): self.route.config[EACH] = 0
        def blind(): self.enterContext(patch.object(self.plan, "faces", lambda *_: None))
        def torn(): (self.folder / "kibo_skips.json").write_text("{", "utf-8")
        seen = set()
        for change, word in ((zero, "调到 1 以上"), (torn, "名单读不出来"), (spent, "凌晨 4 点"), (blind, "自己在游戏里抓")):
            with self.subTest(change.__name__):
                self.route.config[EACH] = 3
                (self.folder / "kibo_skips.json").unlink(missing_ok=True)
                change()
                self.tap()
                self.assertIn(word, self.panel.status.text())
                self.assertEqual(([], "抓眼前这一只"), (self.task.asked, self.panel.go.text()))
                seen.add(self.panel.status.text())
        self.assertEqual(4, len(seen))


class Doing(Panel):
    def start(self):
        self.tap()
        self.tap()

    def test_says_how_far_it_got_and_stops(self):
        self.start()
        self.assertEqual("停止", self.panel.go.text())
        self.task.errand.said = "正在瞄准"
        self.look()
        self.assertIn("正在瞄准", self.panel.status.text())
        self.asked.clear()
        self.tap()
        self.assertEqual([("stop_all", None)], self.did())
        self.assertEqual(1, len(self.task.asked))
        self.task.errand.halt = True
        self.look()
        self.assertIn("正在停下", self.panel.status.text())
        self.assertFalse(self.panel.go.isEnabled())

    def test_why_it_did_not_work_stays_there(self):
        why = "转了几圈都没看到它。"
        self.start()
        self.task.done(ok=False, text=why)
        self.look()
        self.assertIn(why, self.said())
        self.assertTrue(self.panel.go.isEnabled(), "还能再点一次")
        self.tap()
        self.assertNotIn(why, self.said(), "又要抓了，上一回的收起来")
        self.tap(self.panel.no)
        self.tap()
        self.assertNotIn(why, self.said(), "点了算了、再点一次，收起来的不能又冒出来")

    def test_another_account(self):
        """换了号：上一个号的结果、摊着的清单都收起来。正在抓的不受影响：作业一开头就会认号。"""
        self.start()
        self.panel.forget()
        self.look()
        self.assertEqual("停止", self.panel.go.text())
        self.task.done(text="抓到了。")
        self.look()
        self.assertIn("抓到了。", self.said())
        self.panel.forget()
        self.look()
        self.assertNotIn("抓到了。", self.said())
        self.tap()
        self.assertNotIn("抓到了。", self.said(), "上一个号的结果不能混在这个号的清单上面")
        self.panel.forget()
        self.look()
        self.assertEqual("抓眼前这一只", self.panel.go.text())


class Fits(Panel):
    LONG = "瞄了一阵都没压住它，没有投。它的介绍页关没关掉没看清。还停在那一页上，就点一下左边空白的地方，别碰底下的「一键放生」；看到「退出星结」，就按一下 G，在那里别点左键。这一回用掉 3 张卡。"

    def states(self):
        def risk(): self.task.config[RISK] = False
        def listed(): self.tap()
        def doing():
            self.tap()
            self.task.errand.said = "正在回头看它还在不在，看清楚了再决定要不要接着投"
        def over(): self.task.done(ok=False, text=self.LONG)
        return dict(idle=lambda: None, risk=risk, listed=listed, doing=doing, over=over)

    def test_nothing_is_cut_off(self):
        from src.ui.panels import registry
        spec = registry.PANELS["grab"]
        for size in ((spec.min_w, spec.min_h), (420, 420), (700, 300)):
            self.setUp()
            for name, act in self.states().items():
                with self.subTest(name, size=size):
                    self.panel.setGeometry(0, 0, *size)
                    act()
                    self.look()
                    self.assertEqual([], clipped(self.panel))
                    self.assertTrue(inside(self.panel, self.panel.go), "大按钮一直看得见")
                    self.assertTrue(inside(self.panel, self.panel.status))
                    self.assertFalse([one.text() for one in self.panel.findChildren(QAbstractButton) if one.isVisible() and not (one.accessibleName() or one.text())])
                if name == "risk":
                    view = self.panel.area.viewport()
                    self.assertGreaterEqual(view.height(), self.panel.agree.mapTo(view, self.panel.agree.rect().bottomLeft()).y(), "叫他打勾，那个勾不能藏在要往下滚的地方")
                    self.task.config[RISK] = True

    def test_plain_words(self):
        from src.ui.texts import TEXTS
        mine = {key: text for key, text in TEXTS.items() if key.startswith("grab.") or key == "says.grab"}
        self.assertGreater(len(mine), 10)
        for key, text in mine.items():
            with self.subTest(key):
                self.assertNotRegex(text.replace("{what}", "").replace("{said}", ""), "[A-Za-z]")
                self.assertEqual([], [word for word in (*JARGON, "作业", "凭证", "通道", "任务线程") if word in text])
                self.assertLessEqual(max(map(len, text.split("。"))), 60, "一句话太长")


class OnThePage(Shelled):
    """真的主窗口：两种界面都有，拿得出去。"""
    tabs = [env.HOME, env.MAP]
    mode = "simple"

    def setUp(self):
        from src.kibo import susu
        from tests.test_tools_panel import with_chests
        real = susu.load
        super().setUp()
        with_chests(self, real)

    def test_there_in_both_modes(self):
        for mode in ("simple", "advanced"):
            for size in ((1280, 800), (1280, 720), (1920, 1040), (900, 640)):
                with self.subTest(mode, size=size):
                    self.window._kibo_mode.choose(mode)
                    self.window.resize(*size)
                    self.shell.go("tools")
                    settle()
                    panel = self.shell.widgets["grab"]
                    self.assertTrue(panel.isVisible())
                    self.assertEqual([], clipped(panel))
                    self.assertEqual("抓眼前这一只", panel.go.text())

    def test_as_a_small_window(self):
        self.shell.go("tools")
        settle()
        panel, host = self.shell.widgets["grab"], self.shell.host
        host.detach(panel, user=True)
        settle()
        self.assertTrue(host.is_out(panel))
        self.assertEqual([], clipped(panel))
        self.assertTrue(panel.go.isVisible())


if __name__ == "__main__":
    unittest.main()
