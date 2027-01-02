"""设置页的六块：写的都是原来的设置项，不起作用时说为什么；同意过的事收回马上停；更新沿用框架的更新卡；最窄时也放得下。"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QLineEdit, QWidget
from ok.ui.qt.kit.theme import theme
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
RISK, PAID, RIDE = "我已了解键鼠模拟的封号风险", "允许操作氪金内容", "跑图时开启 AI 操控通道"
TO_TRAY = "Minimize Window to System Tray when Closing"


def specs() -> dict:
    """自动跑图、帮助、设置三页登记的每一块。"""
    from src.ui.panels import registry
    return {spec.id: spec for row in (registry.AUTO, registry.HELP, registry.SETTING) for spec in row if isinstance(spec, registry.PanelSpec)}


def only_in_the_sandbox() -> None:
    """下面要清空 configs、user_data 里的东西。不在临时目录里就一样都不许动：那是主人的设置和记录。"""
    if env.BOX is None or Path.cwd().resolve() != env.BOX.resolve():
        raise RuntimeError(f"不在临时目录里，不删：{Path.cwd()}")


def texts_in(widget) -> list:
    """这一块上现在看得见的字。"""
    return [label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget) and label.text()]


class Shell:
    """外壳的样子：小提示记下来，按钮和恢复默认只记叫没叫。"""

    def __init__(self):
        self.said, self.do, self.edit, self.bench = [], MagicMock(), MagicMock(), env.NS(pages={})

    def toast(self, text, *_args, **_kwargs):
        self.said.append(text)


class Panels(unittest.TestCase):
    """假的主窗口，真的框架设置和面板。每条测试用自己的 configs，在临时目录里。"""
    mode = "advanced"

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def setUp(self):
        from ok.util.GlobalConfig import register_basic_options, register_notification_options
        from src.kibo import consent
        from src.ui import actions, mode
        from src.ui.panels import p_set
        env.app()
        only_in_the_sandbox()
        for old in Path("configs").iterdir():
            old.unlink()
        self.p, self.consent = p_set, consent
        consent.reload()
        actions._run = actions._Run()
        self.enterContext(patch.object(actions, "FLIP_S", 0))          # 问句刚冒出来的那一会儿点了不算，另有一条专门查
        self.task, self.ai = env.make_task("KiboRouteTask", "自动跑图", **{RISK: False, RIDE: False}), env.make_task(
            "AIControlTask", "AI 操控通道", **{RISK: False, PAID: False})
        self.env = env.runtime([self.task, self.ai])
        register_basic_options(self.env.global_config)
        register_notification_options(self.env.global_config)
        from ok import og
        og.config = {"version": "v1.0.0", "links": {}}
        self.window = window = QWidget()
        window.resize(1200, 800)
        window.run_bar = env.NS(_kibo_hotkey_ok=True, hotkey=lambda: self.basic()["Start/Stop"])
        window.notification_manager = env.NS(submit=lambda *_a: None)
        window.about_tab = env.NS(update_card=None, get_url=lambda key: f"https://example/{key}", open_link=MagicMock())
        window._kibo_shell = self.shell = Shell()
        theme.install(window)                                      # 框架的样式从主窗口这一层下来，和真的一样
        window._kibo_mode = mode.Mode(mode.Prefs(env.PREFS), window)
        window._kibo_mode.choose(self.mode)
        self.said = self.shell.said
        window.show()
        self.addCleanup(lambda: (window.hide(), window.deleteLater(), env.pump()))

    def show(self, name, width=0, height=0):
        """像台面那样装进外壳，按最窄的宽摆出来。返回里面的内容，外壳是 self.frame。"""
        from src.ui.panels.bench import Panel
        spec = specs()[name]
        width = width or spec.min_w
        self.frame = frame = Panel(spec, self.window)
        body = spec.make()
        frame.put(body)
        for _ in range(2):                                         # 露出来以后内容才照设置摆好，再按它要的高度摆一遍
            frame.setGeometry(0, 0, width, height or max(frame.tall(width), spec.least() if spec.grow else 0))
            frame.show()
            env.pump()
        self.addCleanup(lambda: (frame.hide(), frame.deleteLater()))
        self.body = body
        body.pressed.connect(self.shell.do)
        return body

    def beat(self, **more):
        """外壳喂一拍。"""
        from src.ui.panels import Feed
        self.body.feed(Feed(facts=getattr(getattr(self.window, "_kibo_state", None), "facts", None), advanced=self.window._kibo_mode.advanced, **more))
        env.pump()

    def basic(self):
        return self.env.global_config.get_config("Basic Options")

    def on_disk(self, name):
        return json.loads(Path(f"configs/{name}.json").read_text("utf-8"))

    def flick(self, switch, on):
        """像人点了一下：它自己先翻过去，再说被点了。"""
        switch.setChecked(on)
        switch.clicked[bool].emit(on)
        env.pump()

    def pick(self, combo, text):
        combo.setCurrentIndex(combo.findText(text))
        combo.activated.emit(combo.currentIndex())
        env.pump()


class LookTests(Panels):
    def test_theme_writes_the_framework_choice(self):
        from ok.ui.qt.common.config import cfg
        body = self.show("look")
        self.assertEqual("dark", body.theme.current_key())
        for key in ("light", "auto", "dark"):
            body.theme.item(key).setChecked(True)
            env.pump()
            self.assertEqual(key, cfg.theme_mode)
        cfg.theme_mode = "light"                                   # 在别处换的
        self.beat()
        self.assertEqual("light", body.theme.current_key())
        cfg.theme_mode = "dark"

    def test_language_waits_until_the_run_is_over(self):
        from ok.ui.qt.common.config import Language, cfg
        body = self.show("look")
        self.assertTrue(body.language_line.isVisible())
        changed = []
        with patch.object(cfg, "set_language", side_effect=changed.append):
            self.pick(body.language, "English")
        self.assertEqual([Language.ENGLISH], changed)
        self.task.enabled = True
        self.beat()
        self.assertFalse(body.language.isEnabled())
        self.assertIn("停下以后再换。", texts_in(body), "跑图和只量一次的都会挡住，不说是哪一种")

    def test_text_size_is_not_offered_before_it_works(self):
        """字大小要 main.py 打开窗口前先设好，那一步没做之前不放一个点了没反应的控件。"""
        body = self.show("look")
        self.assertFalse(any("字大小" in text for text in texts_in(body)))
        with patch.object(self.p, "TEXT_SIZE_WORKS", True):
            body = self.show("look")
            self.assertIn("字大小", texts_in(body))
            body.letters.item("大").setChecked(True)
            env.pump()
            self.assertEqual("大", self.window._kibo_mode.prefs.data["text"])
            self.assertIn("重开软件以后生效。", texts_in(body))

    def test_simple_mode_leaves_out_the_language(self):
        self.window._kibo_mode.choose("simple")
        body = self.show("look")
        self.assertFalse(body.language_line.isVisible())


class HotkeyTests(Panels):
    """暂停、停止两个键。哪些能选、存在哪、怎么占在 test_hotkeys.py。"""
    CTRL, ALT, SHIFT, NONE = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.NoModifier

    def setUp(self):
        super().setUp()
        from src.ui import hotkeys
        self.keys, self.taken = hotkeys, set()
        self.enterContext(patch.object(hotkeys, "free", lambda key: key not in self.taken))
        self.body = self.show("hotkey")

    def now(self):
        return self.keys.key("pause"), self.keys.key("stop")

    def key(self, box, key, held=NONE, vk=0, down=True, text=""):
        kind = QEvent.Type.KeyPress if down else QEvent.Type.KeyRelease
        if down:
            QApplication.sendEvent(box, QKeyEvent(QEvent.Type.ShortcutOverride, key, held, 0, vk, 0, text))
        QApplication.sendEvent(box, QKeyEvent(kind, key, held, 0, vk, 0, text))
        env.pump()

    def choose(self, which, key, held=NONE, vk=0):
        box = self.body.picks[which]
        box.clicked.emit()
        self.key(box, key, held, vk)
        return self.note(which)

    def note(self, which):
        return self.body.lines[which].note.text()

    def test_two_rows(self):
        self.assertEqual(["暂停、接着跑", "停止"], [line.name.text() for line in self.body.lines.values()])
        self.assertEqual(["F10", "F9"], [box.text() for box in self.body.picks.values()])
        self.assertEqual("按一下暂停，再按一下接着跑。在哪个窗口都管用。", self.note("pause"))
        self.assertEqual("在哪个窗口都管用。没在跑的时候按它，什么都不会发生。", self.note("stop"))
        self.assertFalse(self.body.back.isVisible(), "都是默认的，没有什么要改回")
        self.assertEqual(1, len({(box.x(), box.width()) for box in self.body.picks.values()}), "两个框要对齐")

    def test_press_and_it_is_kept(self):
        box = self.body.picks["pause"]
        box.clicked.emit()
        self.assertEqual("按一下想要的键", box.text())
        self.assertIn("按 Esc 就不换了", self.note("pause"))
        self.key(box, Qt.Key.Key_F8)
        self.assertEqual((("F8", "F9"), "F8", "F8"), (self.now(), box.text(), self.on_disk("kibo_keys")["pause"]))
        self.choose("stop", Qt.Key.Key_F11)
        self.assertEqual("F11", self.on_disk("Basic Options")["Start/Stop"], "旧版本也认得")
        self.assertTrue(self.body.back.isVisible())

    def test_with_others_held(self):
        box = self.body.picks["stop"]
        box.clicked.emit()
        self.key(box, Qt.Key.Key_Control)
        self.assertEqual("Ctrl+…", box.text())
        self.key(box, Qt.Key.Key_Alt, self.CTRL)
        self.assertEqual("Ctrl+Alt+…", box.text())
        self.key(box, Qt.Key.Key_Control, self.CTRL | self.ALT, down=False)
        self.assertEqual("Alt+…", box.text())
        self.key(box, Qt.Key.Key_K, self.CTRL | self.ALT, 0x4B)
        self.assertEqual((("F10", "Ctrl+Alt+K"), "F9"), (self.now(), self.basic()["Start/Stop"]))

    def test_a_number_with_shift_is_still_that_number(self):
        """按着 Shift 的 8，Qt 说的是星号。"""
        self.choose("pause", Qt.Key.Key_Asterisk, self.ALT | self.SHIFT, 0x38)
        self.assertEqual("Alt+Shift+8", self.now()[0])

    def test_why_not(self):
        for key, held, vk, words in ((Qt.Key.Key_F3, self.NONE, 0x72, "F3 不能用：游戏里按 F2、F3、F6 会打开抽卡"), (Qt.Key.Key_F6, self.CTRL, 0x75, "不能用"),
                                     (Qt.Key.Key_W, self.ALT, 0x57, "W 是软件跑的时候自己要按的"), (Qt.Key.Key_F4, self.ALT, 0x73, "Alt+F4 是 Windows"), (Qt.Key.Key_F5, self.NONE, 0x74, "F5 游戏里要用"),
                                     (Qt.Key.Key_K, self.NONE, 0x4B, "单用 K，打字"), (Qt.Key.Key_Tab, self.NONE, 0x09, "单用 Tab"), (Qt.Key.Key_V, self.CTRL, 0x56, "Ctrl+V 在别的软件里"),
                                     (Qt.Key.Key_F9, self.NONE, 0x78, "和停止的键一样了"), (Qt.Key.Key_VolumeUp, self.NONE, 0xAF, "这个键用不了"), (Qt.Key.Key_K, Qt.KeyboardModifier.MetaModifier, 0x4B, "Windows 自己要用")):
            with self.subTest(words):
                self.assertIn(words, self.choose("pause", key, held, vk))
                self.assertEqual((("F10", "F9"), "F10"), (self.now(), self.body.picks["pause"].text()))
        self.choose("pause", Qt.Key.Key_F8)
        self.assertEqual("按一下暂停，再按一下接着跑。在哪个窗口都管用。", self.note("pause"), "换成了，先前那句收掉")

    def test_changed_his_mind(self):
        box = self.body.picks["pause"]
        box.clicked.emit()
        self.key(box, Qt.Key.Key_Escape)
        self.assertEqual(("F10", None), (box.text(), self.keys.waiting))
        box.clicked.emit()
        self.body.back.setVisible(True)
        self.window.activateWindow()
        box.setFocus()
        self.body.clears["stop"].setFocus()                    # 点了别处
        env.pump()
        self.assertEqual((("F10", "F9"), "F10", None), (self.now(), box.text(), self.keys.waiting))

    def test_enter_that_opened_it_is_not_the_key(self):
        box = self.body.picks["pause"]
        box.clicked.emit()
        QApplication.sendEvent(box, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, self.NONE, "", True))
        self.key(box, Qt.Key.Key_Return, down=False)
        self.assertTrue(box.waiting)

    def test_the_keys_in_use_come_from_the_other_side(self):
        """现在用着的两个键 Windows 直接交给我们，框自己收不到。"""
        box = self.body.picks["pause"]
        box.clicked.emit()
        self.assertTrue(self.keys.offer("F9"))
        self.assertIn("和停止的键一样了", self.note("pause"))
        box.clicked.emit()
        self.keys.offer("F10")
        self.assertEqual(("F10", "按一下暂停，再按一下接着跑。在哪个窗口都管用。"), (box.text(), self.note("pause")), "还是原来那个")
        self.assertFalse(self.keys.offer("F10"), "选完就不等了")

    def test_taken_by_another_program_is_not_changed(self):
        self.taken = {"F8"}
        self.assertEqual("F8 被别的软件占了，没有换，还是F10。", self.choose("pause", Qt.Key.Key_F8))
        self.assertEqual("F10", self.now()[0])
        self.body.clears["pause"].clicked.emit()
        self.assertEqual("F8 被别的软件占了，没有换。", self.choose("pause", Qt.Key.Key_F8))

    def test_taken_since(self):
        for which, name, key in (("stop", "_kibo_hotkey_ok", "F9"), ("pause", "_kibo_pause_ok", "F10")):
            setattr(self.window.run_bar, name, False)
            self.beat()
            self.assertEqual(f"{key} 被别的软件占了，换一个。", self.note(which))
            setattr(self.window.run_bar, name, True)
            self.beat()
            self.assertNotIn("占了", self.note(which))

    def test_clear_and_back(self):
        self.body.clears["pause"].clicked.emit()
        self.assertEqual((("", "F9"), "还没定", "没定也行，用按钮暂停。"), (self.now(), self.body.picks["pause"].text(), self.note("pause")))
        self.assertFalse(self.body.clears["pause"].isEnabled())
        self.body.clears["stop"].clicked.emit()
        self.assertEqual("None", self.basic()["Start/Stop"])
        self.assertEqual("用你的桌面跑，停止键必须能用。现在一个都没定。", self.note("stop"))
        self.body.back.clicked.emit()
        env.pump()
        self.assertEqual((("F10", "F9"), False), (self.now(), self.body.back.isVisible()))

    def test_the_stop_key_stays_while_it_runs_on_my_desktop(self):
        self.task.enabled = True
        self.env.devices.capture = "WGC"
        self.body.clears["stop"].clicked.emit()
        self.assertEqual("F9", self.now()[1])
        self.assertIn("停下以后再清", self.note("stop"))
        self.env.devices.capture = "ChildSession"
        self.body.clears["stop"].clicked.emit()
        self.assertEqual("", self.now()[1], "在后台跑的，还有按钮能停")

    def test_not_saved(self):
        with patch.object(self.keys.book().file, "save", return_value=False):
            self.assertIn("没存上", self.choose("pause", Qt.Key.Key_F8))
        self.assertEqual("F8", self.now()[0])

    def test_gone_while_waiting(self):
        self.body.picks["pause"].clicked.emit()
        self.frame.hide()
        env.pump()
        self.assertIsNone(self.keys.waiting)


class NotifyTests(Panels):
    def config(self):
        return self.env.global_config.get_config("Notification")

    def test_computer_notice(self):
        body = self.show("notify")
        self.assertTrue(body.pc.isChecked())
        self.flick(body.pc, False)
        self.assertIs(False, self.config()["System Notification"])
        self.assertIs(False, self.on_disk("Notification")["System Notification"])

    def test_phone_asks_before_anything_leaves(self):
        body = self.show("notify")
        self.flick(body.phone, True)
        env.pump()
        self.assertFalse(self.config()["Bark Notification"], "没同意之前不能打开")
        self.assertFalse(body.phone.isChecked())
        self.assertTrue(body.ask.isVisible())
        self.assertIn("通知的那句话，和特殊奇波在哪", body.ask.text.text())
        body.ask.no.clicked.emit()
        self.assertFalse(self.config()["Bark Notification"] or self.consent.given("send_phone", "Bark"))
        self.flick(body.phone, True)
        body.ask.yes.clicked.emit()
        env.pump()
        self.assertTrue(self.config()["Bark Notification"] and self.consent.given("send_phone", "Bark"))
        self.assertTrue(body.phone.isChecked())

    def test_changing_the_receiver_asks_again(self):
        body = self.show("notify")
        self.flick(body.phone, True)
        body.ask.yes.clicked.emit()
        self.pick(body.which, "Telegram")
        self.assertTrue(self.config()["Bark Notification"], "还没答应换之前，照旧发给原来那家")
        self.assertIn("Telegram", body.ask.text.text())
        body.ask.yes.clicked.emit()
        self.assertEqual((False, True), (self.config()["Bark Notification"], self.config()["Telegram Notification"]))
        self.assertEqual((False, True), (self.consent.given("send_phone", "Bark"), self.consent.given("send_phone", "Telegram")))

    def test_every_receiver_shows_only_its_own_fields_and_writes_old_keys(self):
        from ok.util.GlobalConfig import create_notification_options
        known = create_notification_options().default_config
        body = self.show("notify")
        self.flick(body.phone, True)
        body.ask.yes.clicked.emit()
        for name, switch, fields in self.p.PHONES:
            with self.subTest(name):
                self.assertIn(switch, known)
                self.pick(body.which, name)
                if body.ask.isVisible():
                    body.ask.yes.clicked.emit()
                env.pump()
                boxes = [box for box in body.findChildren(QLineEdit) if box.isVisibleTo(body)]
                self.assertEqual(len(fields), len(boxes))
                for (key, _label, secret), box in zip(fields, boxes):
                    self.assertIn(key, known)
                    self.assertEqual(secret, box.echoMode() == QLineEdit.EchoMode.PasswordEchoOnEdit)
                    box.setText("465" if key == "SMTP Port" else f"假的{key}")
                    box.editingFinished.emit()
                    self.assertEqual(465 if key == "SMTP Port" else f"假的{key}", self.config()[key])
                    self.assertIs(type(known[key]), type(self.config()[key]), "类型变了，重开软件时框架会把它丢掉")

    def test_try_sends_one_and_off_stops_everything(self):
        body = self.show("notify")
        self.flick(body.phone, True)
        body.ask.yes.clicked.emit()
        sent = []
        self.window.notification_manager.submit = lambda *args: sent.append(args)
        body.try_it.clicked.emit()
        self.assertEqual(1, len(sent))
        self.flick(body.phone, False)
        self.assertFalse(any(self.config()[switch] for _name, switch, _fields in self.p.PHONES))
        self.assertEqual([], self.consent.standing())

    def test_set_up_before_this_page_existed(self):
        """在旧的通知页开过的：照实写着开着，不悄悄关掉。"""
        self.config()["PushPlus Notification"] = True
        body = self.show("notify")
        self.assertTrue(body.phone.isChecked())
        self.assertEqual("PushPlus", body.which.currentText())

    def test_simple_mode_only_has_the_computer(self):
        self.window._kibo_mode.choose("simple")
        body = self.show("notify")
        self.assertEqual(["通知", "电脑右下角弹通知", "有发现、要你帮忙或点头、跑完、换号才弹。"], texts_in(self.frame))


class ConsentTests(Panels):
    def rows(self, body):
        return [(row.title.text(), row.note.text()) for row in body.rows]

    def press(self, body, title):
        next(row for row in body.rows if row.title.text() == title).button.clicked.emit()
        env.pump()

    def test_nothing_agreed(self):
        body = self.show("consent")
        self.assertEqual([], self.rows(body))
        self.assertIn("还没有同意过什么。", texts_in(body))

    def test_lists_what_was_agreed_and_when(self):
        with patch.object(self.consent, "now", return_value="2026-12-20 09:00"):
            self.consent.set_risk(self.task, True)
            self.consent.agree("send_ai_text", "DeepSeek")
            self.consent.agree("upload_found")
        self.ai.config[RISK] = True                                # 在旧的任务页打的，不知道哪天
        body = self.show("consent")
        with patch.object(self.p, "today", return_value=datetime(2026, 12, 22)):
            self.beat()
        self.assertEqual({("让软件自动跑图", "12 月 20 日 同意的"), ("让 AI 操作", "已经同意"), ("把资料发给 DeepSeek", "12 月 20 日 同意的"),
                          ("匿名参加大家的统计", "12 月 20 日 同意的")}, set(self.rows(body)))
        self.assertIn("收回以后，正在跑的会停下。反复打奇波的，先把世界等级调回去再停。", texts_in(body))

    def test_stop_and_delete_are_within_reach(self):
        """「统计」只在进阶里。简易里参加了的，在这里也停得了、找得到删的地方；停了以后，那边还有的也留一行。"""
        from src.kibo import stats_cloud
        from src.ui.panels import p_stats
        share = env.NS(state=lambda: env.NS(sent=self.sent, erasing=self.erasing), sent=lambda: [1] * self.sent)
        self.sent, self.erasing = 0, False
        self.enterContext(patch.object(p_stats, "desk", lambda: env.NS(share=share)))
        self.consent.agree("upload_found")
        body = self.show("consent")
        row, = body.rows
        self.assertEqual("传过什么", row.other.text())
        row.other.clicked.emit()
        self.assertEqual("see_share", self.shell.do.call_args.args[0].do)
        self.sent = 3
        self.press(body, "匿名参加大家的统计")
        self.assertFalse(self.consent.given("upload_found"))
        self.assertIn("以前传过的还在那边", self.said[-1])
        self.beat()
        self.assertEqual([("以前传给大家的统计的", "一共 3 天，还在那边。现在已经不传了。")], self.rows(body))
        self.shell.do.reset_mock()
        self.press(body, "以前传给大家的统计的")
        self.assertEqual("see_share", self.shell.do.call_args.args[0].do)
        self.erasing = True                                        # 已经请那边删了，等着就行
        self.beat()
        self.assertEqual([], self.rows(body))
        self.sent, self.erasing = 3, False
        with patch.object(stats_cloud, "ADDRESS", ""):
            self.beat()
            self.assertEqual([], self.rows(body))

    def test_another_year_says_which(self):
        self.assertEqual("2025 年 12 月 3 日 同意的", self.p.agreed_on("2025-12-03 08:00"))

    def test_taking_back_the_run_stops_it_right_now(self):
        from src.ui import actions
        self.task.config[RISK] = self.task.enabled = True
        body = self.show("consent")
        with patch.object(actions, "stop_all") as stop:
            self.press(body, "让软件自动跑图")
        self.assertIs(False, self.task.config[RISK])
        stop.assert_called_once_with(at_once=True)                  # 不许再按键了，打奇波的也不收尾
        self.assertEqual(["收回了，正在跑的先停下。"], self.said)
        self.assertEqual([], self.rows(body))

    def test_taking_back_when_nothing_runs_stops_nothing(self):
        from src.ui import actions
        self.task.config[RISK] = True
        self.ai.enabled = True                                     # AI 那边开着，和自动跑图没关系
        body = self.show("consent")
        with patch.object(actions, "stop_all") as stop, patch.object(actions, "close_channel") as close:
            self.press(body, "让软件自动跑图")
        stop.assert_not_called()
        close.assert_not_called()
        self.assertIs(False, self.task.config[RISK])

    def test_taking_back_ai_closes_its_door(self):
        from src.ui import actions
        self.ai.config[RISK] = True
        body = self.show("consent")
        with patch.object(actions, "stop_all") as stop, patch.object(actions, "close_channel") as close:
            self.press(body, "让 AI 操作")
            close.assert_called_once_with()
            stop.assert_not_called()
            self.ai.config[RISK] = self.task.enabled = self.task.config[RIDE] = True        # 跑图时 AI 也能按键
            self.beat()
            self.press(body, "让 AI 操作")
            stop.assert_called_once_with(at_once=True)
        self.assertIs(False, self.ai.config[RISK])

    def test_a_run_the_outside_ai_began_stops_too(self):
        """收回「让 AI 操作」：外面的 AI 自己开的那一趟马上停，用户自己开的那一趟不动。"""
        from src.ui import actions
        from src.ui.panels import p_ai
        self.task.enabled = True
        body = self.show("consent")
        for led in (False, True):
            self.ai.config[RISK] = True
            self.beat()
            with patch.object(p_ai, "door", return_value=env.NS(led=lambda led=led: led)), patch.object(actions, "stop_all") as stop, \
                    patch.object(actions, "close_channel"):
                self.press(body, "让 AI 操作")
            self.assertEqual(int(led), stop.call_count)
            self.assertIs(False, self.ai.config[RISK])
        self.assertIs(False, self.task.config[RIDE], "不关掉的话，下一趟它又能进来按键")

    def test_ai_riding_along_is_listed_even_without_its_own_tick(self):
        """跑图时放 AI 进来的那一项单独就管用，开着就得让人看得到、收得回。"""
        self.task.config[RIDE] = True
        body = self.show("consent")
        self.assertEqual([("让 AI 操作", "已经同意")], self.rows(body))
        self.press(body, "让 AI 操作")
        self.assertIs(False, self.task.config[RIDE])
        self.assertEqual([], self.rows(body))

    def test_paid_content_can_only_be_turned_off_here(self):
        body = self.show("consent")
        self.assertNotIn("允许操作付费内容", texts_in(body))
        self.ai.config[PAID] = True
        self.beat()
        self.assertEqual("允许操作付费内容", self.rows(body)[0][0], "最要紧的排最前面")
        self.press(body, "允许操作付费内容")
        self.assertIs(False, self.ai.config[PAID])
        self.assertEqual([], self.rows(body))

    def test_other_things_are_taken_back(self):
        self.consent.agree("act_ai", "配队伍")
        body = self.show("consent")
        self.consent.agree("first_r2", "捡蛋")
        self.beat()
        self.assertIn("让软件自己去捡蛋", texts_in(body), "同意的是什么事，要读得明白")
        self.press(body, "让 AI 操作：配队伍")
        self.assertFalse(self.consent.given("act_ai", "配队伍"))
        self.assertEqual(["收回了「让 AI 操作：配队伍」。"], self.said)

    def test_taking_back_eggs_stops_it_at_once(self):
        """正在捡蛋的时候收回：马上停，不等它把眼前这个也捡完。没在捡的、正在好好跑图的不动。"""
        from src.ui import actions
        from src.ui.ui_state import Facts
        from src.ui.panels import Feed
        body, now = self.show("consent"), datetime(2026, 12, 22, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        for facts, stops in ((Facts(now, phase="run", picking="弗利斯城邦"), 1), (Facts(now, phase="run", egg=(3, 19)), 1),
                             (Facts(now, phase="run"), 0), (Facts(now, picking="弗利斯城邦", ending="done"), 0)):
            with self.subTest(facts=(facts.phase, facts.picking, facts.egg)):
                self.said.clear()
                self.consent.agree("first_r2", "捡蛋")
                body.feed(Feed(facts=facts))
                env.pump()
                with patch.object(actions, "stop_all") as stop:
                    self.press(body, "让软件自己去捡蛋")
                self.assertEqual(stops, stop.call_count)
                self.assertFalse(self.consent.given("first_r2", "捡蛋"))
                self.assertEqual(["收回了，正在跑的先停下。" if stops else "收回了「让软件自己去捡蛋」。"], self.said)

    def test_taking_back_the_home_job_stops_it_too(self):
        """正在照单子派驻家园：走页面的那几十秒里也算正在做，马上停，不等流程走到要点的那一下才发现。做完了的、在做别的不动。
        只停这一件：给别的 AI 用的接口开着的话，不能跟着关。"""
        from src.ui import actions
        body = self.show("consent")
        for name, report, stops in (("home_dispatch", None, 1), ("home_swap", None, 1), ("home_dispatch", object(), 0), ("home_read", None, 0)):
            with self.subTest(name=name, over=report is not None):
                self.said.clear()
                self.consent.agree(*actions.SENDING)
                self.ai.errand = env.NS(name=name, report=report, halt=False)
                self.beat()
                with patch.object(actions, "stop_all") as stop:
                    self.press(body, "让软件自己去家园派驻")
                self.assertEqual((bool(stops), 0, False), (self.ai.errand.halt, stop.call_count, self.consent.given(*actions.SENDING)))
                self.assertEqual(["收回了，正在跑的先停下。" if stops else "收回了「让软件自己去家园派驻」。"], self.said)

    def test_taking_back_hunting_stops_it_too(self):
        """这一块底下写着「收回以后，正在跑的会停下」。飞一程是一口气飞完的，等流程自己去看，要再飞几分钟。"""
        from src.ui import actions
        from src.ui.hunting import Hunting
        from src.ui.panels import Feed
        from src.ui.ui_state import Facts
        body, now = self.show("consent"), datetime(2026, 12, 22, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        on = Facts(now, phase="run", flown="hunt", hunt=Hunting("甲"))
        for facts, closing, stops in ((on, False, 1), (on, True, 0), (Facts(now, phase="run"), False, 0), (Facts(now, flown="hunt", ending="done"), False, 0)):
            with self.subTest(facts=(facts.phase, facts.flown), closing=closing):
                self.consent.agree(*actions.HUNTING)
                body.feed(Feed(facts=facts))
                env.pump()
                still, asked = [], []
                body.pressed.connect(lambda press, asked=asked: asked.append(press.do))
                with patch.object(actions, "stop_all", side_effect=lambda **_: still.append(self.consent.given(*actions.HUNTING))) as stop, \
                        patch.object(actions, "closing_hunt", return_value=closing):
                    self.press(body, "让软件反复打一种奇波")
                self.assertEqual(stops, stop.call_count, "已经在收尾的不再叫：再叫一次就是马上放手")
                self.assertEqual(facts is on, "game_up" in asked, "用自己的桌面，要切到游戏才收得了尾")
                self.assertEqual([True] * stops, still, "先叫停再收回。反过来，流程自己查到没同意也叫一次停，两次叠起来就是马上放手")
                self.assertFalse(self.consent.given(*actions.HUNTING))

    def test_phone_taken_back_stops_sending(self):
        config = self.env.global_config.get_config("Notification")
        config["Bark Notification"] = True
        self.consent.agree("send_phone", "Bark")
        body = self.show("consent")
        self.assertEqual(["发到手机：Bark"], [title for title, _note in self.rows(body)])
        self.press(body, "发到手机：Bark")
        self.assertFalse(config["Bark Notification"] or self.consent.given("send_phone", "Bark"))

    def test_every_kind_has_a_plain_name(self):
        for kind in self.consent.KINDS:
            self.consent.agree(kind, "示例")
        body = self.show("consent", height=420)
        self.assertEqual(len(self.consent.KINDS), len(body.rows))
        for title, _note in self.rows(body):
            self.assertFalse(any(word in title for word in JARGON), title)

    def test_a_server_nobody_tried_is_named_in_plain_words(self):
        """记的是 ja:egg，给人看的是「日服捡蛋」。收回的时候正在捡，马上停。"""
        from src.ui.panels import Feed
        from src.ui.ui_state import Facts
        from src.ui import actions
        body = self.show("consent")
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        for who, name, facts, stops in (("ja:egg", "日服捡蛋", Facts(now, phase="run", picking=True), 1), ("zh-TW:chest", "繁中服捡每日宝箱", Facts(now, phase="run", flown="chest"), 1),
                                        ("zh-TW:hunt", "繁中服反复打奇波", Facts(now), 0)):
            with self.subTest(who=who):
                self.consent.agree("new_server", who)
                body.feed(Feed(facts=facts))
                env.pump()
                self.assertEqual([f"试没人试过的：{name}"], [title for title, _note in self.rows(body)])
                with patch.object(actions, "stop_all") as stop:
                    self.press(body, f"试没人试过的：{name}")
                self.assertEqual((stops, False), (stop.call_count, self.consent.given("new_server", who)))

    def test_rows_stay_put_while_nothing_changes(self):
        """每秒重画一遍的话，正按着的「收回」会被换掉，这一下就白点了。"""
        self.task.config[RISK] = True
        body = self.show("consent")
        before = body.rows[0]
        self.beat()
        self.assertIs(before, body.rows[0])


class SoftwareTests(Panels):
    def setUp(self):
        super().setUp()
        from src.ui import app_icons
        self.icons = app_icons
        self.enterContext(patch.object(app_icons, "kind", lambda: "setup"))        # 当成安装版开的

    def test_pause_notice_is_hidden_until_enabled(self):
        from src.kibo import pause_notice
        self.assertEqual("https://kacarl19.github.io/ok-kibo/pause.json", pause_notice.URL)
        with patch.object(pause_notice, "URL", ""):
            self.assertFalse(self.show("software").pause_line.isVisible())

    def test_pause_notice_can_be_disabled_locally(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import pause_notice
        with TemporaryDirectory() as tmp, patch.multiple(pause_notice, URL="https://example.invalid/notice", PREF=Path(tmp) / "pref"):
            body = self.show("software")
            self.assertTrue(body.pause_line.isVisible())
            self.assertTrue(body.pause_notices.isChecked())
            self.flick(body.pause_notices, False)
            self.assertFalse(pause_notice.enabled())

    def test_icon_rows_are_not_offered_from_source(self):
        with patch.object(self.icons, "kind", lambda: ""):
            body = self.show("software")
            self.assertFalse(body.menu_line.isVisible() or body.desk_line.isVisible())
        self.beat()
        self.assertTrue(body.menu_line.isVisible() and body.desk_line.isVisible())

    def test_closing_the_window(self):
        prefs = self.window._kibo_mode.prefs
        body = self.show("software")
        self.assertEqual("到时候问我", body.close_way.currentText())
        for text, tray, asked in (("留在右下角", True, True), ("退出软件", False, True), ("到时候问我", False, False)):
            with self.subTest(text):
                self.pick(body.close_way, text)
                self.assertEqual((tray, asked), (self.basic()[TO_TRAY], prefs.data["seen"]["close_ask"]))
                self.beat()
                self.assertEqual(text, body.close_way.currentText())

    def test_switches_write_framework_keys(self):
        body = self.show("software")
        with patch.object(self.icons, "put") as create:
            for switch, key in ((body.start_game, "Auto Start Game When App Starts"), (body.exit_game, "Exit App when Game Exits"),
                                (body.menu, "Create Start Menu Shortcut"), (body.desk, "Create Desktop Shortcut")):
                with self.subTest(key):
                    self.assertEqual(self.basic()[key], switch.isChecked())
                    for on in (not self.basic()[key], self.basic()[key]):
                        self.flick(switch, on)
                        self.assertIs(on, self.basic()[key])
                        self.assertIs(on, self.on_disk("Basic Options")[key])
        self.assertEqual(["Create Start Menu Shortcut", "Create Desktop Shortcut"], [call.args[0] for call in create.call_args_list],
                         "打开时当场就建那一个，不用等下次打开软件")

    def test_turning_an_icon_off_says_the_old_one_stays(self):
        self.basic()["Create Desktop Shortcut"] = False
        body = self.show("software")
        self.assertIn("以后不再放。已经有的那个，要自己删。", texts_in(body))

    def test_launcher_rows_only_in_the_installed_version(self):
        body = self.show("software")
        self.assertFalse(body.opens_line.isVisible() or body.update_line.isVisible())
        launcher = {"Auto Start {app_name}": False, "Auto Update": "Automatic Update(Release Only)"}
        self.env.global_config.configs["App Launcher"] = launcher
        self.beat()
        self.assertTrue(body.opens_line.isVisible() and body.update_line.isVisible())
        self.flick(body.opens, True)
        self.assertIs(True, launcher["Auto Start {app_name}"])
        self.pick(body.update_way, "我自己更新")
        self.assertEqual("Manual Update", launcher["Auto Update"])

    def test_open_by_itself_after_a_restart(self):
        """「开机自动打开」：从哪开的都有这一行，默认关，老实写着做不到什么。以前它拨的是启动器那一项，名字不对。"""
        from src.ui import chain_guard
        body = self.show("software")
        prefs = self.window._kibo_mode.prefs
        self.assertTrue(body.boot_line.isVisible())
        self.assertFalse(body.boot.isChecked())
        self.assertIn("没人输的话，打不开", body.boot_line.note.text())
        for on in (True, False):
            self.flick(body.boot, on)
            self.assertIs(on, prefs.data[chain_guard.BOOT])
            self.beat()
            self.assertIs(on, body.boot.isChecked())
        self.flick(body.boot, True)
        with patch.object(chain_guard.keep(), "boot_said", "blocked"):
            self.beat()
            self.assertIn("启动应用", body.boot_line.note.text())

    def test_update_choices_are_all_the_launcher_knows(self):
        from ok.util.GlobalConfig import UPDATE_METHOD_LABELS
        self.assertEqual(set(UPDATE_METHOD_LABELS), {value for value, _name in self.p.UPDATES})


class AboutTests(Panels):
    def setUp(self):
        super().setUp()
        from PySide6.QtCore import QObject, Signal

        class Fake(QObject):
            """框架更新卡的样子：忙的时候 _busy 为真，在查时还转着圈。名字和 test_the_real_card_still_looks_like_this 里核对的一样。"""
            _versions_loaded, _update_finished = Signal(object), Signal(object)

            def __init__(self):
                super().__init__()
                self.versions, self.checked, self._busy, self.check_progress = [], 0, False, QWidget()
                self.check_progress.hide()

            def check_for_updates(self):
                self.checked += 1
                self.work(True)

            def work(self, looking=False):
                self._busy = True
                self.check_progress.setVisible(looking)

            def _direction(self, item):
                return item["way"]
        self.card = Fake()
        self.window.about_tab.update_card = self.card

    def answer(self, ok=True, *ways, why="timeout"):
        self.card._busy = False
        self.card.check_progress.hide()
        self.card.versions = [{"version": f"v2.{i}", "kind": "tag", "way": way} for i, way in enumerate(ways)]
        self.card._versions_loaded.emit((ok, None if ok else why))
        env.pump()

    def test_uses_the_frameworks_update_card(self):
        body = self.show("about")
        body.check.clicked.emit()
        self.assertEqual(1, self.card.checked)
        self.assertIn("正在看有没有新版本…", texts_in(body))
        self.assertFalse(body.check.isEnabled())
        self.answer(True, 0, -1)
        self.assertIn("已经是最新的了", texts_in(body))
        self.assertFalse(body.update_go.isVisible())
        with patch("src.ui.panels.p_set._version", lambda: "1.1.0"):
            self.answer(True, 0, -1)
            self.assertIn("已经是最新的了", texts_in(body))
            self.assertFalse([text for text in texts_in(body) if "测试版" in text], "正式版里不能说自己是测试版")
        with patch("src.ui.panels.p_set._version", lambda: "1.1.0-beta.1"):
            self.answer(True, 0, -1)
            self.assertIn("测试版不会自己更新，到发布页看有没有新的", texts_in(body))
        self.answer(False)
        self.assertIn("没查成。看看能不能上网，过一会儿再试。", texts_in(body))
        self.assertTrue(body.check.isEnabled())

    def test_opened_without_the_launcher_is_not_the_networks_fault(self):
        """从图标打开的，查新版的那一半不知道启动器是几版，当场就说不行，根本没去上网。叫他看网络，他修多久都修不好。原话照 pyappify 抄，它改了要先在这里知道。"""
        import pyappify
        from pyappify import updates
        for version in (None, "1.1.0"):
            with patch.object(pyappify, "pyappify_version", version), patch.object(pyappify, "pyappify_executable", "ok-kibo.exe"), patch.dict(os.environ):
                os.environ.pop("PYAPPIFY_PYTHON_TEST", None)
                with self.assertRaises(RuntimeError) as said:
                    updates.get_version_list()
            with self.subTest(version):
                body = self.show("about")
                self.answer(False, why=str(said.exception))
                words = " ".join(texts_in(body))
                self.assertIn("「ok-kibo 启动器」", words)
                self.assertIn("先退出软件", words)
                self.assertNotIn("上网", words)
                self.assertTrue(body.check.isEnabled())
                self.answer(False)
                self.assertIn("没查成。看看能不能上网，过一会儿再试。", texts_in(body))

    def test_new_version_goes_through_the_shell(self):
        body = self.show("about")
        self.answer(True, 1, 0)
        self.assertIn("v2.0 可以装了", texts_in(body))
        body.update_go.clicked.emit()
        press, = self.shell.do.call_args.args                      # 外壳接的是 pressed
        self.assertEqual(("update", "v2.0"), (press.do, press.arg), "正在跑时外壳会拦住")

    def test_opened_from_the_icon_it_says_what_will_happen_first(self):
        """从图标打开的，换的时候软件自己先没了，停在启动器上：点了第一下只说清楚，不能写「自己重开」。"""
        from src.kibo import launcher_version
        body = self.show("about")
        self.answer(True, 1)
        pressed = lambda: [(call.args[0].do, call.args[0].arg) for call in self.shell.do.call_args_list]
        with patch.object(launcher_version, "by_icon", True), patch.object(launcher_version, "_launcher_open", return_value=False) as busy:
            body.update_go.clicked.emit()
            self.assertEqual([("ask_update", "v2.0")], pressed())
            self.assertTrue([one for one in texts_in(body) if "软件会先关掉" in one and "启动应用" in one], "提醒条上可能正摆着别的，这里也要写")
            body.update_go.clicked.emit()
            self.assertEqual(("update", "v2.0"), pressed()[-1])
            self.card.work()
            self.beat()
            said = " ".join(texts_in(body))
            self.assertIn("正在换新版", said)
            self.assertIn("启动应用", said)
            self.assertNotIn("自己重开", said)
            self.card._busy = False
            self.card._update_finished.emit((True, {}))
            env.pump()
            self.assertNotIn("自己重开", " ".join(texts_in(body)))
            self.answer(True, 1)
            busy.return_value = True                               # 启动器开着的换不了，只说怎么换，说几遍都一样
            body._told = ""
            for _ in range(2):
                self.shell.do.reset_mock()
                body.update_go.clicked.emit()
                self.assertEqual([("ask_update", "v2.0")], pressed())
                self.assertTrue([one for one in texts_in(body) if "先退出软件" in one])

    def test_says_what_the_update_is_doing(self):
        """框架只在它自己那张卡上写进度，新外壳里看不到那张卡。从提醒条上点的更新也要在这里说。"""
        body = self.show("about")
        self.answer(True, 1)
        self.card.work()                                           # 外壳叫它开始装了
        self.beat()
        self.assertIn("正在下载，好了以后软件会自己重开。", texts_in(body))
        self.assertFalse(body.update_go.isVisible() or body.check.isEnabled())
        self.card._busy = False
        self.card._update_finished.emit((False, "timeout"))
        env.pump()
        self.assertIn("没更新成。看看能不能上网，过一会儿再试。", texts_in(body))
        self.assertTrue(body.update_go.isVisible() and body.check.isEnabled(), "能再试一次")
        self.card._update_finished.emit((True, {}))
        env.pump()
        self.assertIn("下载好了，软件马上自己重开。", texts_in(body))
        self.assertFalse(body.update_go.isVisible())

    def test_checking_by_itself_when_the_software_opens(self):
        self.card.work(looking=True)
        body = self.show("about")
        self.assertIn("正在看有没有新版本…", texts_in(body))
        self.answer(True, 1)
        self.assertIn("v2.0 可以装了", texts_in(body))

    def test_the_real_card_still_looks_like_this(self):
        """用到了框架更新卡里头的几样，它换了版本要先在这里知道。"""
        from ok.ui.qt.about import UpdateCard as module
        source = Path(module.__file__).read_text("utf-8")
        for words in ("_versions_loaded = Signal(object)", "_update_finished = Signal(object)", "self._busy = busy", "self.check_progress.setVisible(loading)",
                      "def check_for_updates(self", "def _direction(self, item)", "signal.emit((True, result))", "signal.emit((False, str(error)))"):
            self.assertIn(words, source)

    def test_version_five_times_asks_for_the_developer_page(self):
        body, asked = self.show("about"), []
        body.dev_asked.connect(lambda: asked.append(1))
        for _ in range(4):
            body.version.clicked.emit()
        self.assertEqual([], asked)
        body.version.clicked.emit()
        self.assertEqual([1], asked)
        for _ in range(4):
            body.version.clicked.emit()
        self.assertEqual([1], asked, "数够五下就从头数")
        with patch.object(self.p.time, "monotonic", return_value=10 ** 9):
            body.version.clicked.emit()                            # 隔了很久才点的，不接着数
        self.assertEqual([1], asked)

    def test_old_look_and_default_layout(self):
        mode = self.window._kibo_mode
        body = self.show("about")
        with patch.object(mode, "change_look") as change:
            body.old_look.clicked.emit()
            change.assert_called_once_with(True)
        mode.prefs.put(legacy=True)
        self.beat()
        self.assertEqual("换回新界面", body.old_look.text())
        body.reset.clicked.emit()
        self.shell.edit.ask_reset.assert_called_once_with(body.reset, page=False)      # 先问一句，点了「全部恢复」才动

    def test_says_the_promise_and_the_credit(self):
        body = self.show("about")
        shown = texts_in(body)
        self.assertEqual("版本 1.0.0", body.version.text())
        for text in ("默认不碰任何花钱的画面。", "大地图上的点位和图标来自素素地图（lsxy.susudesu.com），CC BY-NC 4.0，2026-12-08 取的，没改过。"):
            self.assertIn(text, shown)
        self.assertFalse(any("氪" in text for text in shown))

    def test_says_how_the_game_data_is(self):
        """没有数据、和游戏对不上时，data_pack 有一句给人看的话，原样写在这里。一点都没有的、新的一份没装上的才给「再找一次」。"""
        from src.kibo.data_pack import State
        body = self.show("about")
        self.assertFalse(body.data.isVisible() or body.data_again.isVisible(), "还没看好，先不写")
        none, old = "这台电脑上没有游戏数据。跑图照录制好的路线飞，不贴地。", "游戏更新过了，软件带的数据还是上一版的。"
        for state, said, again in ((State("none", None, None, none), none, True), (State("old", 7, 8, old), old, False), (State("fits", 7, 7, ""), "游戏数据和你的游戏对得上。", False),
                                   (State("fits", 7, None, ""), "有游戏数据。打开过一次游戏，才知道对不对得上。", False)):
            self.shell.game_data, self.shell.finding_data = state, False
            self.beat()
            self.assertEqual((True, said, again), (body.data.isVisible(), body.data.text(), body.data_again.isVisible()))
        self.shell.game_data = State("old", 7, 8, old + "新的一份没装上：硬盘满了。")
        with patch("src.kibo.data_pack.why", return_value="硬盘满了。"):
            self.beat()
            self.assertEqual((old + "新的一份没装上：硬盘满了。", True), (body.data.text(), body.data_again.isVisible()))
        self.shell.finding_data = True                 # 找的时候缘故先清掉了，按钮不能忽然没了
        self.beat()
        self.assertEqual((True, False), (body.data_again.isVisible(), body.data_again.isEnabled()))

    def test_says_when_a_map_is_broken_and_being_put_back(self):
        from src.kibo.data_pack import State
        body = self.show("about")
        self.shell.finding_data = False
        doing, failed = "弗利斯城邦的地形数据坏了，正在重装，等十来秒。", "弗利斯城邦的地形数据坏了，没能重装好。硬盘满了。"
        abroad = "你上回玩的是日服。"
        for torn, busy, state, said, again in ((doing, True, State("fits", 7, 7, ""), doing, False), (failed, False, State("fits", 7, 7, ""), failed, True),
                                               (failed, False, State("abroad", 7, None, abroad), abroad + failed, True), ("", False, State("fits", 7, 7, ""), "游戏数据和你的游戏对得上。", False)):
            self.shell.game_data = state
            with patch("src.kibo.data_pack.torn", return_value=torn), patch("src.kibo.data_pack.busy", return_value=busy):
                self.beat()
            self.assertEqual((said, again), (body.data.text(), body.data_again.isVisible()))

    def test_coming_soon_lists_only_what_the_registry_says(self):
        from dataclasses import make_dataclass
        from src.ui.panels import registry
        body = self.show("about")
        self.assertFalse(body.later.isVisible(), "没有就不写这一段")
        Soon = make_dataclass("Soon", ["id", "name", "modes", "ready"])
        soon = {"team": Soon("team", "推荐队伍", registry.BOTH, False), "boxes": Soon("boxes", "整理仓库", registry.ADVANCED, False)}
        with patch.object(registry, "PANELS", soon):
            self.beat()
            self.assertEqual("推荐队伍、整理仓库。做好以后自己会出现。", body.later.text())
            self.window._kibo_mode.choose("simple")
            self.beat()
            self.assertEqual("推荐队伍。做好以后自己会出现。", body.later.text())


class MirrorTests(Panels):
    """填 Mirror酱 CDK 的那一处。不连网：mirror.ask 换成假的；不碰真的凭据管理器。"""
    KEY = "abcd-1234-efgh-5678"

    def setUp(self):
        super().setUp()
        from src.kibo import mirror, secret_store
        self.mirror, self.box, self.asked, self.answers, self.opened = mirror, {}, [], [], []
        self.enterContext(patch.dict("os.environ"))
        self.enterContext(patch.multiple(secret_store, load=self.box.get, save=lambda name, value: self.box.update({name: value}) is None,
                                         delete=lambda name: self.box.pop(name, None) is None or True, last4=lambda name: self.box.get(name, "")[-4:]))
        def ask(cdk, now, *, package):
            self.asked.append((cdk, now, package))
            return self.answers.pop(0)
        self.enterContext(patch.object(mirror, "ask", ask))
        from pyappify import package_update
        for name in ("_cdk", "get_version_list"):                  # 存好以后会换掉这两个，跑完放回去
            self.enterContext(patch.object(package_update, name, getattr(package_update, name)))
        self.page = self.show("about")
        self.page.sync()
        self.block, self.opens = self.page.mirror, True
        self.assertEqual(mirror.SETUP, self.block.way)
        self.enterContext(patch.object(type(self.block), "_open", staticmethod(lambda url: (self.opened.append(url), self.opens)[1])))

    def wait(self):
        import time
        end = time.monotonic() + 5.
        while self.block.busy and time.monotonic() < end:
            env.pump(.01)
        self.assertFalse(self.block.busy)
        env.pump()

    def fill(self, text, *answers):
        self.answers += answers
        self.block.cdk.setText(text)
        self.block.save.clicked.emit()
        self.wait()

    def shown(self):
        return self.block.entry.isVisibleTo(self.page), self.block.kept.isVisibleTo(self.page), self.block.said.text()

    def test_nothing_is_sent_until_he_fills_it(self):
        self.assertEqual((True, False, ""), self.shown())
        self.assertEqual("Password", self.block.cdk.echoMode().name, "输的时候别人看不到")
        self.fill("  ")
        self.fill("我的口令")
        self.assertEqual(([], {}), (self.asked, self.box))
        self.block.buy.clicked.emit()
        self.assertEqual([self.mirror.SITE], self.opened)

    def test_a_good_one_is_asked_at_once_and_kept(self):
        """填好当场就带着它问一次：对不对当场知道。"""
        import os
        self.fill(f" {self.KEY}\n", self.mirror.Answer(True, version="v1.1.0", until=1893456000.))
        self.assertEqual([self.KEY], [cdk for cdk, _now, _package in self.asked])
        self.assertEqual({self.mirror.NAME: self.KEY}, self.box)
        self.assertEqual("mirrorchyan", os.environ[self.mirror.SOURCE])
        self.assertEqual((False, True), self.shown()[:2])
        self.assertIn("CDK 能用，到 2030 年 1 月 1 日", self.shown()[2])
        self.assertIn("点「下载新版安装包」", self.shown()[2], "安装版上面那个「更新」走的是 GitHub，得告诉他点哪个")
        self.assertIn("上面的「更新」还是走 GitHub", self.block.about.text())
        self.assertEqual("", self.block.cdk.text())
        self.assertNotIn(self.KEY, "".join(texts_in(self.page)))
        self.block.drop.clicked.emit()
        self.assertEqual(({}, None, (True, False)), (self.box, os.environ.get(self.mirror.SOURCE), self.shown()[:2]))

    def test_a_wrong_one_is_not_kept(self):
        self.fill(self.KEY, self.mirror.Answer(False, "CDK 不对，回 Mirror酱 再复制一次。", False))
        self.assertEqual(({}, (True, False, "CDK 不对，回 Mirror酱 再复制一次。"), self.KEY), (self.box, self.shown(), self.block.cdk.text()))

    def test_no_network_does_not_throw_it_away(self):
        self.fill(self.KEY, self.mirror.Answer(False, "连不上 Mirror酱，看看网，过一会儿再试。"))
        self.assertEqual({self.mirror.NAME: self.KEY}, self.box)
        self.assertEqual("CDK 先存着了。连不上 Mirror酱，看看网，过一会儿再试。", self.shown()[2])

    def test_the_installed_one_downloads_the_installer(self):
        self.fill(self.KEY, self.mirror.Answer(True, version="v1.2.0", newer=True, url="https://cdn/one"))
        self.assertIn("有新版 1.2.0。点「下载新版安装包」去下。", self.shown()[2])
        self.assertTrue(self.block.fetch.isVisibleTo(self.page))
        self.answers += [self.mirror.Answer(True, version="v1.2.0", newer=True, url="https://cdn/two")]
        self.block.fetch.clicked.emit()
        self.wait()
        self.assertEqual((["https://cdn/two"], False), (self.opened, self.asked[-1][2]))
        self.assertIn("先退出软件", self.shown()[2])
        self.answers += [self.mirror.Answer(True, version="v1.1.0")]
        self.block.fetch.clicked.emit()
        self.wait()
        self.assertEqual("Mirror酱 上没有比你现在更新的。", self.shown()[2])
        self.answers += [self.mirror.Answer(False, "这个 CDK 过期了，去 Mirror酱 续上，或者换一个。", False)]
        self.block.fetch.clicked.emit()
        self.wait()
        self.assertEqual(({}, 1), (self.box, len(self.opened)))
        self.assertIn("过期了", self.shown()[2])
        self.assertIn("存着的这个已经删掉了。", self.shown()[2])

    def test_no_address_or_no_browser(self):
        """没给地址的、浏览器没开起来的，都不能说「浏览器在下」。"""
        self.fill(self.KEY, self.mirror.Answer(True, version="v1.2.0", newer=True, url="https://cdn/one"))
        for url, opens, said in (("", True, "没给下载地址"), ("https://cdn/two", False, "浏览器没打开")):
            self.answers, self.opens = [self.mirror.Answer(True, version="v1.2.0", newer=True, url=url)], opens
            self.block.fetch.clicked.emit()
            self.wait()
            self.assertIn(said, self.shown()[2])

    def test_the_kept_row_fits_too(self):
        self.box[self.mirror.NAME] = self.KEY
        self.page.sync()
        env.pump()
        EveryPanel.assert_fits(self, self.frame)

    def test_a_portable_one_that_cannot_use_it(self):
        """只认 GitHub 的老便携版：整块不摆出来，免得人家花钱买了用不上。"""
        self.block.way = self.mirror.NONE
        self.page.sync()
        self.assertFalse(self.block.isVisibleTo(self.page))

    def test_the_portable_one_uses_the_usual_button(self):
        self.block.way, looked = self.mirror.PACKAGE, []
        self.page.sync()
        self.block.looked.connect(lambda: looked.append(1))
        self.fill(self.KEY, self.mirror.Answer(True, version="v1.2.0", newer=True, url="https://cdn/one"))
        self.assertEqual((True, [1], []), (self.asked[-1][2], looked, self.opened))
        self.assertIn("点上面的「更新」", self.shown()[2])
        self.block.drop.clicked.emit()
        self.fill(self.KEY, self.mirror.Answer(True, version="v1.1.0"))
        self.assertNotIn("点上面的", self.shown()[2], "已经是最新的，上面没有「更新」可点")
        self.assertFalse(self.block.fetch.isVisibleTo(self.page))


class EveryPanel(Panels):
    MINE = ("look", "hotkey", "boot", "server", "notify", "consent", "software", "about")

    def test_fits_when_narrowest_in_both_modes(self):
        for mode in ("advanced", "simple"):
            self.window._kibo_mode.choose(mode)
            for spec in specs().values():
                if mode not in spec.modes or spec.id not in self.MINE:
                    continue
                with self.subTest(spec.id, mode=mode):
                    self.show(spec.id)
                    self.assert_fits(self.frame)
                    if not spec.grow:
                        self.assertLessEqual(self.frame.tall(spec.min_w), spec.tall + 8, "比登记表里写的高太多，宽窗口会摆不下")

    def assert_fits(self, frame):
        """字都露全，控件都在框里，没有谁压着谁。"""
        inside = frame.rect().adjusted(-1, -1, 1, 1)
        for child in frame.findChildren(QAbstractButton) + frame.findChildren(QLabel):
            if not child.isVisible() or not child.text() and isinstance(child, QLabel):
                continue
            at = child.mapTo(frame, child.rect().topLeft())
            box = child.rect().translated(at)
            if child.visibleRegion().isEmpty():                    # 在滚动区里、滚下去才看得到的
                continue
            self.assertTrue(inside.contains(box), f"{child.text() or child.accessibleName()} 露到外面去了 {box}")
            if isinstance(child, QLabel):
                need = child.heightForWidth(child.width()) if child.wordWrap() else child.sizeHint().height()
                self.assertGreaterEqual(child.height() + 1, need, f"「{child.text()}」下面被切掉了")
                if not child.wordWrap():
                    self.assertGreaterEqual(child.width() + 1, child.sizeHint().width(), f"「{child.text()}」右边被切掉了")

    def test_every_control_has_a_name_for_the_screen_reader(self):
        for name in self.MINE:
            with self.subTest(name):
                self.show(name)
                for button in self.frame.findChildren(QAbstractButton):
                    if button.isVisible() and button.focusPolicy() != env_no_focus():
                        self.assertTrue(button.accessibleName() or button.text(), button)


def env_no_focus():
    from PySide6.QtCore import Qt
    return Qt.FocusPolicy.NoFocus


class WithTheRealShell(env.Case):
    """和真的外壳接在一起：点叉时的判断是同一套，去更新时外壳拦得住。"""
    tabs = [env.HOME]
    old = False

    def test_which_server(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import game_version
        from src.ui.panels import p_set
        folder = Path(self.enterContext(TemporaryDirectory()))
        for name in ("SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, folder / f"{name}.json"))
        body = p_set.ServerPanel()
        body.setParent(self.window)
        body.show()
        env.pump()
        self.assertEqual("软件自己认", body.way.currentText())
        from src.kibo import servers
        self.assertEqual({"", "zh-CN", *servers.MADE}, {lang for lang, _name in body.WAYS}, "没做的服不能选")
        game_version.met("zh-TW", "")
        body.sync()
        self.assertIn("上回认成了繁中服", body.line.note.text())
        for i, lang, says in ((1, "zh-CN", "照国服的来"), (2, "ja", "日服现在只能跑图、捡蛋、捡每日宝箱、反复打奇波（游戏里的文字是简体中文的才行），别的"), (3, "zh-TW", "繁中服现在只能跑图、捡蛋、捡每日宝箱、反复打奇波，别的"), (0, "", "软件看画面上的字认")):
            body.way.activated.emit(i)
            with self.subTest(lang=lang):
                self.assertEqual((lang, i), (game_version.chosen(), body.way.currentIndex()))
                self.assertIn(says, body.line.note.text())
        with patch.object(game_version, "choose", side_effect=OSError):
            body.way.activated.emit(1)
        self.assertIn("没存上", body.line.note.text())

    def test_run_it_my_way(self):
        """选的服和开着的游戏不是一个：设置里和首页那条提示旁边都能点「就按我选的跑」，点过记住这一对，随时改得回来（主人 2026-12-30）。"""
        from tempfile import TemporaryDirectory
        from src.kibo import consent, game_version
        from src.ui import actions, ui_state
        from src.ui.panels import p_set
        folder = Path(self.enterContext(TemporaryDirectory()))
        for name in ("SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, folder / f"{name}.json"))
        body = p_set.ServerPanel()
        body.setParent(self.window)
        body.show()
        env.pump()
        self.assertFalse(body.force.isVisible())
        game_version.choose("zh-CN")
        body.sync()
        self.assertFalse(body.force.isVisible(), "还没见过开着的游戏是哪个服")
        game_version.met("ja", "")
        body.sync()
        self.assertEqual((True, "我知道，就按我选的跑"), (body.force.isVisible(), body.force.text()))
        for word in ("你选的是国服", "开着的游戏是日服", "改选日服"):
            self.assertIn(word, body.line.note.text())
        body.force.clicked.emit()
        self.assertEqual(("zh-CN", "ja"), (game_version.forced("ja"), game_version.server()))
        self.assertEqual("不强制了", body.force.text())
        for word in ("按国服", "日服", "付费"):
            self.assertIn(word, body.line.note.text())
        row = next(row for row in p_set.ConsentPanel()._agreed() if "按我选的服跑" in row[0])
        self.assertIn("选国服，游戏是日服", row[0])
        body.force.clicked.emit()
        self.assertEqual(("", "zh-CN"), (game_version.forced("ja"), game_version.server()))
        body.way.activated.emit(0)
        self.assertFalse(body.force.isVisible(), "改回自动认，就没有对不上")
        # 首页那条提示：点了记住，接着按那一块的大按钮
        game_version.choose("zh-CN")
        game_version.met("ja", "")
        shell, did = self.window._kibo_shell, []
        shell.toast = lambda text, *_a, **_k: did.append(text)
        main = ui_state.Button("再来", "start_run")
        with patch.object(shell, "do", lambda press, *_a, **_k: did.append(press)):
            shell._do_force_server(main)
            self.assertEqual(("zh-CN", main), (game_version.forced("ja"), did[-1]))
            consent.withdraw("force_server", "zh-CN:ja")
            did.clear()
            with patch.object(actions, "nod", return_value=False):
                shell._do_force_server(main)
            self.assertEqual((1, ""), (len(did), game_version.forced("ja")), "没存上的不开始，说一声")

    def test_close_choice_agrees_with_the_shell(self):
        from src.ui.panels import p_set
        shell = self.window._kibo_shell
        body = p_set.SoftwarePanel()
        body.setParent(self.window)
        body.show()
        env.pump()
        for i, asks in ((1, False), (2, False), (0, True)):
            body.close_way.activated.emit(i)
            self.assertEqual(asks, shell._must_ask())

    def test_update_waits_for_the_run(self):
        from src.ui.panels import p_set
        shell, said = self.window._kibo_shell, []
        shell.toast = lambda text, *_a, **_k: said.append(text)
        body = p_set.AboutPanel()
        body.pressed.connect(shell.do)
        body.setParent(self.window)
        body.show()
        env.pump()
        body.new = "v9"
        shell.now = type(shell.now)(stop=True)
        with patch.object(self.window, "_update_to_version") as go, patch.object(shell, "refresh"):
            body.update_go.clicked.emit()
        go.assert_not_called()
        self.assertEqual(["先停下正在做的事才能换"], said, "挡住的也可能是作业，不一定是跑图")


if __name__ == "__main__":
    unittest.main()
