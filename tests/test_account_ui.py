"""换游戏号的界面：在自己的线程里看画面，挪文件排到界面线程里；说一声；设置里起名、接回以前的号；看别的号今天找到的。
号都是编的，文件都在临时文件夹里，不截图不碰游戏。"""
import json
import os
from pathlib import Path
from threading import Event, Thread, current_thread
import time
from types import SimpleNamespace as NS
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

from src.kibo import account, swept
from src.kibo.kibo_marks import KiboMarks
from src.kibo.records import RecordBook
from src.kibo.sweep_store import SweepStore
from src.ui.texts import t
from tests.test_account import BIG, NOW, SMALL, Case, mark


def spin(until, seconds=5.):
    """转着界面等。"""
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)
    return until()


class Window(QWidget):
    """假的主窗口：只有盯号用得到的那几样。"""

    def __init__(self):
        super().__init__()
        self.exit_event, self.ocr = Event(), mock.Mock(return_value=[None])
        self.route, self.channel = (NS(enabled=False, name=name, errand=None) for name in ("KiboRouteTask", "AIControlTask"))
        self.executor = NS(onetime_tasks=[self.route, self.channel], ocr_lib=lambda _name: NS(ocr=self.ocr),
                           get_task_by_class_name=lambda name: next(task for task in self.executor.onetime_tasks if task.name == name))
        self._kibo_state = NS(tracker=mock.Mock())
        self._kibo_shell = mock.Mock(state=self._kibo_state)

    def write(self, uid):
        """画面左下角写着这个号。"""
        self.ocr.return_value = [[([[0, 0], [9, 0], [9, 9], [0, 9]], (f"UID:{uid}", .99))]] if uid else [None]


class UiCase(Case):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.marks = KiboMarks(self.root / "kibo_marks.json", clock=lambda: self.now.timestamp())
        self.sweep = SweepStore(self.root / "map_sweep.json", legacy=None)
        self.service = NS(special_alerts=mock.Mock(), state=lambda: NS(located=self.here))
        self.here = False
        from src.kibo import map_service
        for patch in (mock.patch.object(KiboMarks, "shared", lambda: self.marks), mock.patch.object(SweepStore, "shared", lambda: self.sweep),
                      mock.patch.object(account, "_keeper", None), mock.patch.object(account, "at", lambda *_: self.book),
                      mock.patch.object(map_service.MapService, "instance", lambda: self.service), mock.patch.object(map_service.MapService, "running", lambda: self.service),
                      mock.patch.object(map_service, "uses_child_session", lambda: False),
                      mock.patch.object(map_service, "ok_capture", lambda: NS(get_frame=lambda **_: np.zeros((1080, 1920, 3), np.uint8)))):
            patch.start()
            self.addCleanup(patch.stop)
        self.window = Window()
        self.addCleanup(self.window.deleteLater)

    def watch(self):
        from src.ui.account_watch import Watch
        self.eye = Watch(self.window)
        return self.eye

    def settle(self, uid):
        """画面上写着这个号，一直看到认准为止。"""
        self.window.write(uid)
        self.eye.keeper._doubt()
        for _ in range(account.NEW + 1):
            self.eye.keeper.tick(here=True)
        QApplication.processEvents()
        self.assertTrue(self.eye.keeper.sure)


class WatchTest(UiCase):
    def test_the_picture_is_read_on_its_own_thread_and_files_move_on_the_ui_thread(self):
        self.watch()
        where = {"看": set(), "挪": set()}
        real_look, real_turn = self.eye.look, self.book.turn
        self.eye.keeper.read = lambda: (where["看"].add(current_thread().name), real_look())[1]
        self.window.write(BIG)
        self.here = True
        with mock.patch.object(self.book, "turn", lambda one: (where["挪"].add(current_thread().name), real_turn(one))[1]), \
                mock.patch("src.ui.account_watch.FIRST_S", .01), mock.patch.object(account.Keeper, "tick", autospec=True, side_effect=self.quick(account.Keeper.tick)):
            self.eye.start(self.window.exit_event)
            self.assertTrue(spin(lambda: self.eye.keeper.sure))
        self.window.exit_event.set()
        self.assertEqual({"kibo-account"}, where["看"])
        self.assertEqual({current_thread().name}, where["挪"])
        self.assertEqual(self.book.id_of(BIG), self.book.now)

    @staticmethod
    def quick(tick):
        return lambda keeper, *args, **more: (tick(keeper, *args, **more), .01)[1]

    def test_a_task_waits_for_the_ui_thread(self):
        self.watch()
        self.settle(BIG)
        self.eye.keeper._doubt()
        self.window.write(SMALL)
        got = []
        thread = Thread(target=lambda: got.append(account.meet(lambda seconds: time.sleep(.01))))
        thread.start()
        self.assertTrue(spin(lambda: got))
        thread.join()
        self.assertEqual([self.book.id_of(SMALL)[:8]], got)

    def test_a_frozen_window_is_not_waited_for_forever(self):
        self.watch()
        got = []

        def ask():
            try:
                self.eye.run(lambda: got.append("做了"))
            except account.Busy as error:
                got.append(error)
        with mock.patch("src.ui.account_watch.WAIT_S", .05):
            thread = Thread(target=ask)
            thread.start()
            thread.join(2)                                   # 界面这会儿没在转
        self.assertIsInstance(got[0], account.Busy)
        QApplication.processEvents()
        self.assertEqual(1, len(got))                        # 说了不等，后来也不再做

    def test_no_game_no_reading(self):
        from src.kibo import map_service
        self.watch()
        with mock.patch.object(map_service, "ok_capture", lambda: None):
            self.assertEqual("", self.eye.look())
        self.window.ocr.assert_not_called()

    def test_a_dead_helper_is_met_again(self):
        """后台桌面的助手重开过：下一眼另连一次。"""
        from src.kibo import map_service
        self.watch()
        self.window.write(BIG)
        eyes = [NS(read_frame=mock.Mock(side_effect=OSError("断了")), close_source=mock.Mock()),
                NS(read_frame=lambda: np.zeros((1080, 1920, 3), np.uint8), close_source=mock.Mock())]
        with mock.patch.object(map_service, "uses_child_session", lambda: True), mock.patch.object(map_service, "child_capture", mock.Mock(side_effect=eyes)):
            self.assertEqual(["", BIG, BIG], [self.eye.look() for _ in range(3)])
        eyes[0].close_source.assert_called_once()

    def test_working_means_flying_or_an_errand(self):
        self.watch()
        self.assertFalse(self.eye.working())
        self.window.channel.enabled = True                   # 通道一直开着，不算在做事
        self.assertFalse(self.eye.working())
        self.window.channel.errand = NS(report=None)
        self.assertTrue(self.eye.working())
        self.window.channel.errand = NS(report=object())
        self.assertFalse(self.eye.working())
        self.window.route.enabled = True
        self.assertTrue(self.eye.working())
        self.window.route.enabled = False
        self.addCleanup(swept.set_live, None)
        for hand, working in ((True, False), (False, True)):  # 开着「帮我盯着」自己玩，也有一本账在记，那不是在跑图
            swept.set_live(swept.Tracker("20261222_142800", hand=hand))
            self.assertIs(working, self.eye.working())

    def test_switching_while_it_watches_him_play(self):
        """开着「帮我盯着」自己玩，中途退出去换了个号：照样认得出、换得过去，看过的地方各归各的。"""
        self.watch()
        self.settle(BIG)
        turned, tracker = [], swept.Tracker("20261222_142800", hand=True)
        self.book.join(lambda: turned.append("换"), lambda: turned.append(("存", self.book.now)))
        self.addCleanup(swept.set_live, None)
        swept.set_live(tracker)
        old, keeper = self.book.now, self.eye.keeper
        self.window.write(SMALL)
        later = keeper.clock() + account.AWAY_S + 1             # 人不在大世界里，过了好一会儿
        with mock.patch.object(keeper, "clock", lambda: later):
            for _ in range(account.NEW + 2):
                keeper.tick(False, self.eye.working())
        self.assertEqual((True, self.book.id_of(SMALL)), (keeper.sure, self.book.now))
        self.assertEqual([("存", old), "换"], turned)

    def test_an_errand_for_the_wrong_account_is_stopped(self):
        self.watch()
        self.settle(BIG)
        errand = self.window.channel.errand = NS(report=None, halt=False)
        self.eye.keeper._doubt()
        self.window.write(SMALL)
        for _ in range(account.NEW):
            self.eye.keeper.tick(here=True, busy=True)
        self.assertTrue(errand.halt)
        self.window.channel.errand = None                    # 跑图不归这里停：它开头自己问过
        self.eye.clash()

    def test_a_rebuilt_window_takes_over(self):
        """换语言会重建主窗口。旧的那条线要自己停：两条一起盯，旧的会把看到的一直攒在手里。"""
        with mock.patch("src.ui.account_watch.FIRST_S", .01), mock.patch.object(account.Keeper, "tick", autospec=True, side_effect=self.quick(account.Keeper.tick)):
            old = self.watch()
            old.start(self.window.exit_event)
            self.assertTrue(old.worker.is_alive())
            first, self.window = self.window, Window()
            self.addCleanup(self.window.deleteLater)
            new = self.watch()
            new.start(self.window.exit_event)
            first.deleteLater()
            self.assertTrue(spin(lambda: not old.worker.is_alive()))
            self.assertTrue(new.worker.is_alive())
            self.window.write(BIG)
            self.here = True
            self.assertTrue(spin(lambda: new.keeper.sure))
            self.window.exit_event.set()
            self.assertTrue(spin(lambda: not new.worker.is_alive()))

    def test_broken_watching_does_not_hold_finds_back(self):
        self.watch()
        self.settle(BIG)
        self.eye.keeper._doubt()
        self.marks.observe("xysg", 1000, 1000, False, frame_key=1)
        with mock.patch.object(account.Keeper, "tick", side_effect=KeyError("坏了")), mock.patch("src.ui.account_watch.FIRST_S", .01), \
                mock.patch("src.ui.account_watch.AGAIN_S", .01), self.assertLogs("src.ui.account_watch", "ERROR") as said:
            self.eye.start(self.window.exit_event)
            self.assertTrue(spin(lambda: self.marks.marks()))
            self.window.exit_event.set()
        self.assertEqual(1, len(said.output))                # 同一个毛病只写一次

    def test_says_so_in_both_places(self):
        self.watch()
        self.settle(BIG)
        shell = self.window._kibo_shell
        shell.note.assert_not_called()                       # 头一次认出来，什么都没变，不说
        self.settle(SMALL)
        shell.on_notice.assert_called_once()
        words, go = shell.on_notice.call_args.args
        self.assertEqual(("换了一个游戏号，记录分开了：这个号从头记", "see_accounts"), (words, go.do), "点了通知，要落到「用过的游戏号」")
        self.assertEqual(("account", t("account.new")), shell.note.call_args.args[:2])
        self.assertEqual("see_accounts", shell.note.call_args.args[3].do)
        self.settle(BIG)
        self.assertEqual("换回来了，接着上次的", shell.on_notice.call_args.args[0])
        self.assertEqual(("account", t("account.back")), shell.note.call_args.args[:2])

    def test_points_to_the_button_when_an_old_account_is_waiting(self):
        self.put("kibo_marks.json", "{}", self.root / "accounts" / "old_20261222")
        self.watch()
        self.settle(BIG)
        self.settle(SMALL)
        press, = self.window._kibo_shell.note.call_args.args[3:]
        self.assertEqual(("see_accounts", "去设置"), (press.do, press.text))
        self.assertIn("这就是以前那个号", self.window._kibo_shell.note.call_args.args[2])

    def test_stuck_is_said_with_the_reason(self):
        self.fill("大")
        self.watch()
        self.settle(BIG)
        self.window.write(SMALL)
        self.eye.keeper._doubt()
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")), self.assertLogs("src.kibo.account", "WARNING"):
            for _ in range(account.NEW + account.TRIES):
                self.eye.keeper.tick(here=True)
        QApplication.processEvents()
        key, title, line = self.window._kibo_shell.note.call_args.args
        self.assertEqual(("account", t("account.stuck")), (key, title))
        self.assertIn("battle_roster.json", line)
        self.window._kibo_shell.on_notice.assert_not_called()

    def test_the_other_accounts_finds_are_not_new_finds(self):
        """换号的那一下就要撤，等说一声的时候再撤就晚了：状态机半秒看一眼，会把另一个号今天的全当成刚发现的。"""
        self.watch()
        self.settle(BIG)
        tracker = self.window._kibo_state.tracker
        tracker.reset_mock()
        tracker.old = frozenset("a")
        self.window.write(SMALL)
        self.eye.keeper._doubt()
        for _ in range(account.NEW):
            self.eye.keeper.tick(here=True)                  # 还没回到界面的消息里
        self.assertIsNone(tracker.old)
        tracker.dismiss.assert_called_once()
        self.service.special_alerts.stop.assert_called_once()

    def test_works_without_the_new_shell(self):
        self.window._kibo_shell = self.window._kibo_state = None
        self.watch()
        self.settle(BIG)
        with mock.patch("src.ui.account_watch.show_toast") as toast:
            self.settle(SMALL)
        self.assertIn(t("account.new"), toast.call_args.args[1])


def words_in(widget):
    """看得见的字。"""
    from PySide6.QtWidgets import QAbstractButton, QLabel
    return [one.text() for kind in (QLabel, QAbstractButton) for one in widget.findChildren(kind) if one.isVisibleTo(widget) and one.text()]


class AccountsBlockTest(UiCase):
    """设置里「用过的游戏号」。"""

    def setUp(self):
        super().setUp()
        self.watch()
        self.window._kibo_account = self.eye
        from src.ui.panels import p_account
        self.block = p_account.AccountsBlock()
        self.block.setParent(self.window)
        self.toasts = []
        self.enterContext(mock.patch.object(p_account, "main_window", lambda _widget: self.window))
        self.enterContext(mock.patch.object(p_account, "tell", lambda _widget, text: self.toasts.append(text)))
        self.enterContext(mock.patch("src.ui.actions.FLIP_S", 0))              # 问句刚冒出来的那一会儿点了不算

    def test_one_account_shows_nothing(self):
        self.block.sync()
        self.assertTrue(self.block.isHidden())
        self.come(BIG)
        self.block.sync()
        self.assertTrue(self.block.isHidden())

    def test_lists_them_and_takes_names(self):
        self.come(BIG)
        self.put("kibo_marks.json", json.dumps(dict(day="2026-12-22", deleted=[], marks=[mark("a", 1000, 1000, NOW.timestamp())])))
        self.marks.reload()
        self.come(SMALL)
        self.block.sync()
        self.assertFalse(self.block.isHidden())
        first, second = self.block.rows
        self.assertEqual(["第 1 个号", "第 2 个号"], [row.name.placeholderText() for row in (first, second)])
        self.assertIn(t("account.today", n=1), first.note.text())
        self.assertIn(t("account.now"), second.note.text())
        self.assertTrue(first.claim.isHidden() and second.claim.isHidden())
        first.name.setText(" 大号 ")
        first.name.editingFinished.emit()
        self.assertEqual("大号", self.book.title(self.book.known[0]["id"]))
        self.block.sync()
        self.assertIs(first, self.block.rows[0])             # 起了名不重造，正在打字的那一格不会被换掉
        self.assertEqual("大号", first.name.text())
        first.name.setText("")
        first.name.editingFinished.emit()
        self.assertEqual("第 1 个号", self.book.title(self.book.known[0]["id"]))

    def test_typing_is_not_interrupted(self):
        self.come(BIG)
        self.come(SMALL)
        self.block.sync()
        with mock.patch.object(type(self.block.rows[0].name), "hasFocus", lambda _self: True):
            self.block.rows[0].name.setText("大")
            self.block.sync()
        self.assertEqual("大", self.block.rows[0].name.text())

    def old(self):
        folder = self.root / "accounts" / "old_20261222"
        self.put("kibo_marks.json", json.dumps(dict(day="2026-12-22", deleted=[], marks=[mark("a", 1000, 1000, NOW.timestamp())])), folder)
        self.put("battle_roster.json", "旧", folder)
        self.settle(SMALL)                                   # 装上这一版时开着的是新号
        self.settle(BIG)                                     # 又换回旧号
        self.block.sync()

    def test_claiming_asks_first(self):
        self.old()
        row = self.block.rows[0]
        self.assertFalse(row.claim.isHidden())
        self.assertIn(t("account.put_away"), row.note.text())
        self.assertEqual([True, True], [one.claim.isHidden() for one in self.block.rows[1:]])
        row.claim.clicked.emit()
        self.assertFalse(self.block.question.isHidden())
        self.assertIn("第 3 个号", self.block.question.text.text())
        self.assertIn("第 1 个号", self.block.question.text.text())
        self.block.question.no.clicked.emit()
        self.assertFalse((self.root / "battle_roster.json").exists())
        row.claim.clicked.emit()
        self.block.question.yes.clicked.emit()
        self.assertEqual([t("account.claim_done")], self.toasts)
        self.assertEqual("旧", (self.root / "battle_roster.json").read_text(encoding="utf-8"))
        self.assertEqual([1000], [round(one["x"]) for one in self.marks.marks()])       # 地图上马上就有
        self.assertEqual(2, len(self.block.rows))
        self.assertTrue(self.block.rows[0].claim.isHidden())
        self.assertIn(t("account.now"), self.block.rows[0].note.text())

    def test_not_while_flying_and_not_while_unsure(self):
        self.old()
        self.window.route.enabled = True
        self.block.rows[0].claim.clicked.emit()
        self.block.question.yes.clicked.emit()
        self.assertEqual([t("account.claim_working")], self.toasts)
        self.window.route.enabled = False
        self.eye.keeper._doubt()
        self.block.rows[0].claim.clicked.emit()
        self.block.question.yes.clicked.emit()
        self.assertIn("还没认准", self.toasts[-1])
        self.assertFalse((self.root / "battle_roster.json").exists())

    def test_a_question_asked_for_one_account_is_never_answered_for_another(self):
        """问的时候开着的是大号，答的时候已经换成小号：那一问不算，两份记录一个字都不动。"""
        self.old()
        for moment in ("马上点", "界面先转了一拍"):
            with self.subTest(moment):
                self.settle(BIG)
                self.block.sync()
                self.block.rows[0].claim.clicked.emit()
                self.assertFalse(self.block.question.isHidden())
                self.settle(SMALL)                           # 两个号都见过：名单没变
                if moment != "马上点":
                    self.block.sync()
                    self.assertTrue(self.block.question.isHidden())
                self.block.question.yes.clicked.emit()
                self.assertFalse((self.root / "battle_roster.json").exists())
                self.assertEqual(3, len(self.book.known))
                self.assertTrue(self.book.claimable(self.book.known[0]))
                self.assertNotIn(t("account.claim_done"), self.toasts)
                self.assertTrue(self.block.question.isHidden())

    def test_a_guess_is_not_enough_to_merge(self):
        """一直认不出、当还是上次那个的（sure，但没有 proven）：合了就分不开，不接。"""
        self.old()
        self.block.rows[0].claim.clicked.emit()
        keeper = self.eye.keeper
        keeper._doubt()
        self.block.sync()
        self.assertTrue(self.block.question.isHidden(), "说不准了，那一问收起来")
        self.assertEqual(t("account.claim_gone"), self.toasts[-1])
        keeper.let_go()
        self.assertTrue(keeper.sure)
        self.block.rows[0].claim.clicked.emit()
        self.assertTrue(self.block.question.isHidden())
        self.assertIn("还没认准", self.toasts[-1])
        with self.assertRaises(account.Busy):
            keeper.claim("old_20261222", self.book.tag)
        self.assertFalse((self.root / "battle_roster.json").exists())

    def test_busy_file_says_which(self):
        self.old()
        self.put("battle_roster.json", "新")
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")):
            self.block.rows[0].claim.clicked.emit()
            self.block.question.yes.clicked.emit()
        self.assertIn("battle_roster.json", self.toasts[-1])


class OthersBlockTest(UiCase):
    """发现页「别的号今天找到的」。"""

    def setUp(self):
        super().setUp()
        from src.ui.panels import p_account
        self.p, self.opened, self.toasts = p_account, [], []
        self.enterContext(mock.patch.object(p_account, "open_folder", self.opened.append))
        self.enterContext(mock.patch.object(p_account, "tell", lambda _widget, text: self.toasts.append(text)))
        self.block = p_account.OthersBlock()
        self.addCleanup(self.block.deleteLater)

    def two(self):
        self.come(BIG)
        self.put("kibo_marks.json", json.dumps(dict(day="2026-12-22", deleted=[], marks=[mark("a", 1000, 1000, NOW.timestamp()), mark("b", 3000, 3000, NOW.timestamp() - 60)])))
        RecordBook(self.root / "kibo_records.jsonl").add("xysg", 1000, 1000, None, "screen", now=NOW.timestamp(), mark_id="a", kind="闪光")
        self.come(SMALL)

    def test_nothing_found_nothing_shown(self):
        self.block.sync("2026-12-22")
        self.assertTrue(self.block.isHidden())
        self.come(BIG)
        self.come(SMALL)
        self.block.sync("2026-12-22")
        self.assertTrue(self.block.isHidden())

    def test_lists_them_without_touching_the_map(self):
        self.two()
        self.block.sync("2026-12-22")
        self.assertFalse(self.block.isHidden())
        head, *finds = self.block.list.rows.rows
        self.assertEqual("第 1 个号", head[0])
        self.assertEqual(["a", "b"], [one.id for one in finds])
        self.assertEqual([], self.marks.marks())
        self.now = NOW.replace(day=23)
        self.block.sync("2026-12-23")                        # 过了凌晨 4 点
        self.assertTrue(self.block.isHidden())

    def test_not_read_again_every_beat(self):
        self.two()
        self.block.sync("2026-12-22")
        with mock.patch.object(self.book, "others_today") as read:
            self.block.sync("2026-12-22")
        read.assert_not_called()

    def test_follows_a_switch(self):
        self.two()
        self.block.sync("2026-12-22")
        self.come(BIG)
        self.assertTrue(self.block.isHidden())               # 换回来了，它的就不是「别的号」的了
        self.come(SMALL)
        self.assertFalse(self.block.isHidden())

    def test_sits_in_the_finds_page_and_the_settings_page(self):
        from src.ui.panels import Feed, p_found, p_set
        self.two()
        history, about = p_found.HistoryPanel(), p_set.AboutPanel()
        for panel in (history, about):
            panel.setParent(self.window)
            self.addCleanup(panel.deleteLater)
        history.feed(Feed(facts=NS(now=NOW, fresh=()), finds=()))
        self.assertFalse(history.others.isHidden())
        about.accounts.sync()
        self.assertFalse(about.accounts.isHidden())

    def test_this_accounts_own_list_is_never_squeezed_out(self):
        from src.ui.panels import Feed, p_found
        self.come(BIG)
        self.put("kibo_marks.json", json.dumps(dict(day="2026-12-22", deleted=[], marks=[mark(str(i), 1000 + 300 * i, 1000, NOW.timestamp()) for i in range(9)])))
        self.come(SMALL)
        finds = tuple(p_found._from_mark(mark(f"m{i}", 1000 + 300 * i, 5000, NOW.timestamp())) for i in range(9))
        for height in (700, 400):
            history = p_found.HistoryPanel()
            self.addCleanup(history.deleteLater)
            history.resize(520, height)
            history.feed(Feed(facts=NS(now=NOW, fresh=()), finds=finds))
            history.show()
            QApplication.processEvents()
            self.assertGreaterEqual(history.list.height(), history.others.list.height())
            self.assertGreaterEqual(history.others.list.height(), p_found.FindPaint.TALL)

    def test_saves_a_sheet_and_opens_the_folder(self):
        from src.kibo import mark_sheet
        self.two()
        self.block.sync("2026-12-22")
        asked = []

        def save(who, day, marks, folder, *, kinds=None, maps=None):
            asked.append((who, day, [one["id"] for one in marks], kinds, current_thread() is main))
            return Path(folder) / "一份"
        main = current_thread()
        with mock.patch.object(mark_sheet, "save", save):
            self.block.save.clicked.emit()
            self.assertFalse(self.block.save.isEnabled())
            self.assertTrue(spin(lambda: self.opened))
        self.assertEqual([("第 1 个号", "2026-12-22", ["a", "b"], {"a": "闪光"}, False)], asked)
        self.assertEqual([self.root / "found_sheets" / "一份"], self.opened)
        self.assertTrue(self.block.save.isEnabled())
        with mock.patch.object(mark_sheet, "save", side_effect=OSError("满了")), self.assertLogs("src.ui.panels.p_box", "ERROR"):
            self.block.save.clicked.emit()
            self.assertTrue(spin(lambda: self.toasts))
        self.assertEqual([t("account.sheet_failed")], self.toasts)


class PagesTest(UiCase):
    """界面里记着的，换了号也要换。这几页开着、关着都可能碰上。"""

    def test_swept_layer_forgets_and_reads_again(self):
        from src.kibo import swept
        from src.ui import swept_layer
        page = QWidget()
        self.addCleanup(page.deleteLater)
        canvas = NS(region="xysg", public=False, _drag=None, _stroke=None, update=lambda: None, service=self.service)
        asked, gate = [], Event()

        def open_day(day, region, *_where):
            asked.append(region)
            gate.wait(5)
            return None
        with mock.patch.object(swept, "open_day", open_day), self.assertLogs("src.ui.swept_layer", "ERROR"):
            layer = swept_layer.SweptLayer(canvas, page)
            self.addCleanup(layer.timer.stop)
            page.show()
            layer.wake()
            self.come(BIG)
            with self.assertRaisesRegex(account.Busy, "后台"):
                self.come(SMALL)                             # 正在补算上一个号的，算完会存盘，等它存完再换
            gate.set()
            self.assertTrue(spin(lambda: not layer.writing()))
            layer._books, layer.book, layer._fresh = {layer._key: "上一个号的"}, "上一个号的", {layer._key}
            self.come(SMALL)
            self.assertEqual({}, layer._books)
            self.assertIsNone(layer.book)
            self.assertEqual(2, len(asked))                  # 马上重读这个号的
            self.assertTrue(spin(lambda: not layer.writing()))

    def test_raise_desk_does_not_carry_the_plan_over(self):
        """「配队养成」全软件一份。不重读的话，它会把上一个号选的练谁存进这个号里。"""
        from src.kibo.growth import mine as mines
        from src.ui.panels import p_raise
        path, gate = self.root / "growth" / "plan.json", Event()
        with mock.patch.object(mines, "PATH", path):
            wish = {"hero": "甲", "goal": "full", "own": True}
            mines.save(mines.Mine(wishes=[wish]))
            self.come(BIG)
            packs = NS(root=self.root, now=self.root / "growth" / "now.json", work=lambda mine, now: (gate.wait(5), seen.append(len(mine.wishes)))[1])
            seen = []
            desk = p_raise.Desk(packs)
            desk.words["plan"] = "AI 说过的"
            desk.refresh()                                   # 正拿着上一个号的在算
            self.come(SMALL)
            self.assertEqual(([], True, None, {}), (desk.mine.wishes, desk.editing, desk.made, desk.words))
            gate.set()
            self.assertTrue(spin(lambda: not desk.busy))
            self.assertEqual([1, 0], seen)                   # 算到一半的那份不要，照这个号的再算一遍
            self.assertFalse(path.exists())
            self.come(BIG)
            self.assertEqual(1, len(desk.mine.wishes))
            self.assertTrue(spin(lambda: not desk.busy))

    def test_box_and_home_forget_what_was_ticked(self):
        from src.ui.panels import p_box
        box, home = self.root / "petbox" / "petbox.sqlite", self.root / "home" / "now.json"
        self.put("petbox/by_hand.json", json.dumps({"version": 1, "release": {"7": 1.}}))
        self.put("home/by_hand.json", json.dumps({"version": 1, "at": "那一次", "skip": ["a"], "done": ["b"], "way": "best", "hand": True}))
        self.come(BIG)
        with mock.patch.object(p_box.BoxesPanel, "PATH", box), mock.patch.object(p_box.BoxesPanel, "ROOT", self.root / "没有"), \
                mock.patch.object(p_box.HomeworkPanel, "PATH", home), mock.patch.object(p_box.HomeworkPanel, "ROOT", self.root / "没有"):
            boxes, homework = p_box.BoxesPanel(), p_box.HomeworkPanel()
            for panel in (boxes, homework):
                self.addCleanup(panel.deleteLater)
            self.assertEqual({7: 1.}, boxes.ticks["release"])
            self.assertEqual(({"a"}, {"b"}, "best", "hand"), (homework.skip, homework.done, homework.way, homework.view))
            boxes.picked = boxes.at = "7"
            self.come(SMALL)
            self.assertEqual(({}, "", ""), (boxes.ticks["release"], boxes.picked, boxes.at))
            self.assertEqual((set(), set(), "small", ""), (homework.skip, homework.done, homework.way, homework.view))
            boxes.behind.busy = True                         # 刚点的「别动」还在存
            with self.assertRaises(account.Busy):
                self.come(BIG)
            boxes.behind.busy = False
            self.come(BIG)
            self.assertEqual({7: 1.}, boxes.ticks["release"])


if __name__ == "__main__":
    unittest.main()
