"""首页「和测过的比一比」：平时那一行说得对不对、软件看不到的不给绿勾；点开的清单换得回来、记得住「知道了」；
有人跑坏过的、要自己对的，点开始时先问，什么都没开始；别的字不切、不出横条。约定见 docs/spec/tested.md、ui-shell.md。"""
from pathlib import Path
import shutil
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtWidgets import QAbstractButton

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from tests import test_home_panels as home, test_ui_actions as acts
from tests.test_home_panels import FIRST, MAP, RISK, SOURCE, clipped, inside, settle, words
from tests.test_ui_state import facts, last, over, running
from tests.test_ui_texts import JARGON, contrast

load_tests = env.own_process(__name__)
FOLLOW, LOW, RADIUS, AHEAD, CHECK = "贴地 30 米（试验）", "贴地离地高度(米)", "到点半径(米)", "前进键", "开跑前核对游戏设置"
AUTO, FULL, EGGS = "自动规划未扫奇波", "整图全覆盖", "跑完顺便捡蛋"
SAME, SOFT = "要紧的几样都和测过的一样", "软件设置和测过的一样。"
WILL, ASKED, SELF = SOFT + "游戏里的，点开始以后先看一遍", SOFT + "游戏里的软件看不到，点开始时请你对三样", SOFT + "游戏里的是你自己对的"
RAN = SOFT + "游戏里的软件看不到，你跑完过一整张图"


def blank(case) -> None:
    """一份空的、放在沙箱里的 tested.json，和一个还没认出来的号。"""
    from src.kibo import tested
    path = Path("user_data/tested.json").resolve()
    path.unlink(missing_ok=True)
    case.assertEqual(tested.FILE.resolve(), path, "要落在沙箱里")
    case.enterContext(patch.object(tested, "_notes", tested.Notes(path)))


def broke(case) -> None:
    """当「让软件规划」还是有人跑坏过、作者没跑完过的：考的是先问一句的那一套，不是表上这一刻写着谁。12-30 作者自己跑完过一趟，真的表上不问了。"""
    from src.kibo import tested
    one = next(item for item in tested.ITEMS if item.id == "s.route")
    asks = one._replace(tried=one.tried[:1], odd={AUTO: (tested.ASK, tested.PLAYER, "软件现排的路线，有玩家这样跑，没跑成")})
    case.enterContext(patch.object(tested, "ITEMS", tuple(asks if item is one else item for item in tested.ITEMS)))


def row(n=1, id="", act="warn", put=None, fix="", now=""):
    from src.kibo.tested import Row
    return Row(id or f"s.x{n}", f"第 {n} 样", now or f"现在的 {n}", f"测过的 {n}", act, "别的数没有试过。", fix, {f"键{n}": n} if put is None else put)


GAME = dict(id="g.assist", put={}, fix="在游戏的 设置 → 其他 里改。")


def told(*rows, known=(), **more):
    """say() 给的那一份。"""
    from src.kibo import tested
    from src.ui.panels import p_tested
    notes = tested.Notes(Path("user_data/别的.json").resolve())
    notes._save = lambda: None
    notes.add("known", known)
    return p_tested.say(rows, notes, **{"sight": "look", **more})


class SayTests(home.Board):
    """3.1 那张表，一行一条。"""

    def test_every_line_of_the_table(self):
        from src.ui.panels import p_tested
        unclear = (row(7, id=p_tested.BLANK, put={}),) * 2
        a, b, c = row(1), row(2), row(3)
        for want, got in (
                ((SAME, "good", ""), told(whole=True)), ((WILL, "", ""), told()), ((ASKED, "", ""), told(sight="ask")), ((SELF, "", "sheet"), told(sight="self")), ((RAN, "", "sheet"), told(sight="ran")),
                (("看清的都一样，有 2 样没看清", "", "see"), told(blank=unclear, whole=True)), (("有 3 样和测过的不一样", "warn", "see"), told(a, b, c)),
                (("有 3 样和测过的不一样，你看过了", "", "see"), told(a, b, c, known=(a, b, c))), (("换成测过的了。", "", ""), told(undo=True, whole=True))):
            with self.subTest(want[0]):
                self.assertEqual(want, (got.line, got.tone, got.go))

    def test_a_new_value_is_told_again(self):
        self.assertEqual("warn", told(row(1), known=(row(1, now="以前的"),)).tone)
        self.assertEqual("warn", told(row(1), row(2), known=(row(1),)).tone, "还有一样没点过")

    def test_what_stops_the_run_stays_lit(self):
        """不改好就跑不起来的，点过「知道了」也不算没事了。"""
        a, b = row(1, act="stop"), row(2)
        for known in ((), (b,), (a, b)):
            got = told(a, b, known=known)
            self.assertEqual(("有 2 样和测过的不一样", "warn"), (got.line, got.tone))

    def test_software_that_cannot_look_never_gives_a_green_tick(self):
        for sight in ("ask", "self", "ran"):
            for more in ({}, dict(whole=True)):
                self.assertNotEqual("good", told(sight=sight, **more).tone)
                self.assertNotIn("先看一遍", told(sight=sight, **more).line)


class WhoTests(home.Board):
    """谁要自己对那三样。"""

    def test_who_cannot_be_looked_at(self):
        from src.kibo import tested
        from src.ui.panels.p_tested import blind
        on, off = {CHECK: True}.get, {CHECK: False}.get
        for want, args in ((False, ("", True, on)), (False, ("zh-CN", True, on)), (True, ("ja", True, on)), (True, ("zh-TW", True, on)), (True, ("", False, on)), (True, ("ja", False, on)), (True, ("", True, off))):
            self.assertEqual(want, blind(*args), args)
        with patch.object(tested, "DESK", True):
            self.assertFalse(blind("", False, on), "自己的桌面上也会去看了的，不用他对")

    def test_a_finished_map_proves_it_until_the_mount_fails(self):
        from src.ui.panels.p_tested import proved
        done, part, lost = last(ended="done"), last(), last(ended="help", why="lost")
        for want, runs in ((False, ()), (True, (done,)), (False, (part,)), (True, (part, done)), (True, (last(minutes={"xysg": 40}),)), (False, (last(ended="help", why="mount"), done)),
                           (False, (lost, done)), (True, (done, lost)), (True, (last(ended="help", why="stuck"), done)),
                           (False, (last(ended="done", whole=False),)), (False, (last(ended="done", route="eggs"),))):
            self.assertEqual(want, proved(runs))


class PanelTests(home.Board):
    def setUp(self):
        from src.ui.panels.p_home import StartPanel
        self.panel = self.put(StartPanel(), 604, 536)

    THIRD = home.NEW | dict(setup=frozenset({"where", "game"}), where="desk", risk=True, spent=(("新芽山谷", 45, True),))

    FRESH = THIRD | dict(setup=frozenset({"where", "game", "risk"}))        # 三步走完、一趟都没跑过：还多一张「点开始以后会这样」和「试试停止键」

    def test_no_window_pops_up_while_it_is_made(self):
        """还没有上家的小件叫它露出来，会自己弹成一个窗口，把主窗口的焦点抢走。"""
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication, QWidget
        from src.ui.panels.p_home import StartPanel
        shown = []

        class Spy(QObject):
            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                    shown.append(type(watched).__name__)
                return False
        spy = Spy()
        QApplication.instance().installEventFilter(spy)
        self.addCleanup(lambda: QApplication.instance().removeEventFilter(spy))
        panel = StartPanel()
        self.addCleanup(panel.deleteLater)
        self.assertEqual([], shown)

    def test_which_screens_have_it(self):
        some = told(row(1), GAME and row(2, **GAME))
        for want, f in ((True, facts()), (True, facts(last=last())), (True, over("stopped")), (True, over("done")), (True, home.chores()["chored"]), (True, facts(**self.THIRD)),
                        (False, facts(**home.NEW)), (False, running()), (False, over("help:stuck")), (False, facts(phase="count", count=5, where="desk"))):
            panel = self.feed(self.panel, f, tested=some)
            self.assertEqual(want, panel.line_tested.isVisible(), panel.view.id)
        self.feed(self.panel, facts())
        self.assertFalse(self.panel.line_tested.isVisible(), "还没算出来，不占地方")

    def test_the_third_step_opens_the_list_and_keeps_the_tick(self):
        """新玩家就是在这一屏点开始的。"""
        panel = self.feed(self.panel, facts(**self.THIRD), tested=told(row(1)))
        panel.line_tested.go.clicked.emit()
        settle()
        self.assertTrue(panel.rows_tested.isVisible() and panel.go.isVisible())
        self.assertFalse(panel.risk.isVisible() or panel.then_card.isVisible(), "点开清单，下面那些先让开")
        panel.rows_tested.ok.clicked.emit()
        settle()
        self.assertTrue(panel.risk.isVisible() and panel.agree.isChecked())

    def test_the_list(self):
        rows = row(1), row(2), row(3, **GAME), row(4, id="p.admin", act="stop", put={}, fix="用管理员身份重开软件。")
        panel = self.feed(self.panel, facts(), tested=told(*rows))
        self.assertIn("有 4 样和测过的不一样", words(panel))
        panel.line_tested.go.clicked.emit()
        settle()
        self.assertEqual(("see_tested", None), self.did()[-1])
        said = words(panel)
        for line in ("第 1 样", "现在：现在的 1。测过的：测过的 1", "在游戏的 设置 → 其他 里改。改好直接点开始，软件会再看一遍。", "「测过的」是作者自己从头到尾跑完过的。写着「要先改」的，不改好跑不起来。"):
            self.assertIn(line, said)
        self.assertFalse(panel.basics.isVisible() or panel.line_tested.isVisible())
        self.assertEqual([], clipped(panel))
        shown = panel.rows_tested.rows
        self.assertEqual([True, True, False, True], [one.button.isVisible() for one in shown[:4]], "游戏里的软件不替他改")
        shown[1].button.clicked.emit()
        self.assertEqual(("put_tested", {"键2": 2}), self.did()[-1])
        shown[3].button.clicked.emit()
        self.assertEqual(("restart_admin", None), self.did()[-1])
        panel.rows_tested.all.clicked.emit()
        self.assertEqual(("put_tested", {"键1": 1, "键2": 2}), self.did()[-1])
        kept = shown[0]
        self.feed(panel, facts(), tested=told(*rows[1:]))
        self.assertIs(kept, panel.rows_tested.rows[0], "只换字，不重造")
        self.assertIn("有 3 样和测过的不一样", words(panel))
        panel.rows_tested.ok.clicked.emit()
        settle()
        self.assertEqual(("ok_tested", rows[1:]), self.did()[-1])
        self.assertTrue(panel.basics.isVisible() and not panel.rows_tested.isVisible())

    def test_the_list_says_what_the_software_cannot_see(self):
        """只列得出软件看得到的几样：别的它没看过，不说就像都查过、都一样。"""
        for sight, line, link in (("ask", "游戏里的设置软件看不到，点开始时请你对三样。", False), ("self", "游戏里的设置软件看不到，是你自己对的。", True), ("ran", "游戏里的设置软件看不到，你跑完过一整张图。", True), ("look", "", False)):
            with self.subTest(sight):
                panel = self.feed(self.panel, facts(where="desk"), tested=told(row(1), sight=sight))
                panel.line_tested.go.clicked.emit()
                settle()
                said = words(panel)
                self.assertEqual(bool(line), any("软件看不到" in one for one in said))
                if line:
                    self.assertIn(line, said)
                self.assertEqual(link, panel.rows_tested.sheet.isVisible())
                panel._open("")
        self.feed(self.panel, facts(where="desk"), tested=told(row(1), sight="self")).line_tested.go.clicked.emit()
        self.panel.rows_tested.sheet.clicked.emit()
        self.assertEqual(("see_sheet", None), self.did()[-1])

    def test_the_list_does_not_mix_up_what_stops_the_run(self):
        """「不一样不等于跑不了」和「动不了它」不能写在同一张卡上。"""
        from src.ui import look
        plain, mild = "不等于跑不了", "「测过的」是作者自己从头到尾跑完过的。写着「要先改」的，不改好跑不起来。"
        panel = self.feed(self.panel, facts(where="desk"), tested=told(row(1, id="p.admin", act="stop", put={}), row(2)))
        panel.line_tested.go.clicked.emit()
        settle()
        self.assertNotIn(plain, "".join(words(panel)))
        self.assertIn(mild, words(panel))
        self.assertIn("要先改：别的数没有试过。", words(panel))
        first, second = panel.rows_tested.rows[:2]
        self.assertEqual(("warn", "text2"), (first.will.property("ink"), second.will.property("ink")))
        self.assertEqual("别的数没有试过。", second.will.text())
        self.assertGreaterEqual(contrast(look.color("warn"), look.color("surface")), 4.5)
        self.feed(panel, facts(where="desk"), tested=told(row(2)))
        self.assertIn(plain, "".join(words(panel)))
        self.assertEqual("text2", first.will.property("ink"))

    def test_software_that_will_not_look_again_does_not_say_so(self):
        panel = self.feed(self.panel, facts(where="desk"), tested=told(row(1, **GAME), sight="ask"))
        panel.line_tested.go.clicked.emit()
        settle()
        self.assertIn("在游戏的 设置 → 其他 里改。", words(panel))

    def test_the_list_closes_itself_when_empty_and_can_undo(self):
        panel = self.feed(self.panel, facts(), tested=told(row(1)))
        panel.line_tested.go.clicked.emit()
        self.feed(panel, facts(), tested=told(undo=True))
        self.assertTrue(panel.basics.isVisible() and not panel.rows_tested.isVisible())
        self.assertIn("换成测过的了。", words(panel))
        panel.line_tested.undo.clicked.emit()
        self.assertEqual(("undo_plan", None), self.did()[-1])
        self.feed(panel, facts(), tested=told(row(1)))
        self.assertFalse(panel.rows_tested.isVisible(), "收起来了就不自己再弹出来")

    def test_asks_first(self):
        from src.ui.ui_state import Button
        press = Button("", "start_run")
        panel = self.feed(self.panel, facts(), tested=told(row(1)))
        route = row(1, id="s.route", act="ask")
        panel.show_ask(press, (route,), "")
        settle()
        self.assertEqual("这样跑，有人跑坏过", panel.title.text())
        self.assertFalse(panel.basics.isVisible() or panel.line_tested.isVisible() or panel.where_row.isVisible())
        with patch("src.ui.actions.FLIP_S", 0):
            panel.go.clicked.emit()
            panel.second.clicked.emit()
        self.assertEqual([("ask_put", (press, (route,))), ("ask_keep", (press, (route,)))], self.did()[-2:])
        self.assertEqual(("换成测过的，开始", "照现在的跑"), (panel.go.text(), panel.second.text()))
        panel.asks_no.clicked.emit()
        settle()
        self.assertTrue(panel.basics.isVisible() and panel.line_tested.isVisible())
        panel.show_ask(press, (row(1, id="s.kind", act="ask"),), "")
        self.assertEqual("这样跑，高度会对不上", panel.title.text())
        self.feed(panel, running())
        self.assertEqual("", panel.opened, "别处已经开始了，「停止」要露出来")

    def test_the_button_has_to_stand_still_first(self):
        """手冲着「开始跑图」点第二下，下面已经换成「都对过了，开始跑图」：没看就算对过了。"""
        from src.ui.ui_state import Button
        panel = self.feed(self.panel, facts())
        panel.show_ask(Button("", "start_run"), (), "zh-CN")
        panel.go.clicked.emit()
        self.assertEqual([], self.did())

    def test_the_sheet_is_written_in_his_language(self):
        from src.ui.ui_state import Button
        panel = self.feed(self.panel, facts())
        panel.show_ask(Button("", "start_run"), (), "ja")
        settle()
        said = words(panel)
        for line in ("先在游戏里对三样", "飛行騎乗ショートカット操作", "在「操作」里，选「長押しジャンプ」", "在「操作」里，调到 0", "外服的名字不一样，看不懂就照位置找。", "都对过了，开始跑图"):
            self.assertIn(line, said)
        panel.show_ask(Button("", "fetch_eggs", "新芽山谷"), (), "zh-CN")
        settle()
        said = words(panel)
        self.assertIn("空中骑乘快捷操作", said)
        self.assertIn("都对过了，开始", said)
        self.assertNotIn("外服的名字不一样，看不懂就照位置找。", said)

    def test_nothing_is_cut_off_and_nothing_scrolls(self):
        """有一条提醒时 1280×720 剩 536 高；台面上最窄 420，要滚时让出 12。话都用最长的。"""
        from src.ui.ui_state import Button
        rows = row(1), row(2, **GAME), row(3, id="p.admin", act="stop", put={})
        seen = rows[:2]
        lines = dict(same=told(whole=True), look=told(), ask=told(sight="ask"), mine=told(sight="self"), ran=told(sight="ran"), some=told(*rows, sight="ran"), known=told(*seen, known=seen, sight="self"), undo=told(undo=True), both=told(row(1), undo=True))
        for wide in (604, 571):
            self.panel.setGeometry(0, 0, wide, 536)
            for name, f in {"ready": facts(), "ready-desk": facts(where="desk"), "resume": facts(last=last()), "stopped": over("stopped"), "done": over("done", reached=(118, 120), missed=2),
                            "chored": home.chores()["chored"], "ready-new": facts(**self.FRESH), "ready-new-tried": facts(**(self.FRESH | dict(key_tried="F9"))), "third": facts(**self.THIRD), "third-back": facts(**(self.THIRD | dict(where="back")))}.items():
                for key, one in lines.items():
                    with self.subTest(name, line=key, wide=wide):
                        panel = self.feed(self.panel, f, tested=one)
                        self.assertTrue(inside(panel, panel.line_tested) and inside(panel, panel.go))
                        self.assertEqual(0, panel.area.verticalScrollBar().maximum(), "要滚才看得完")
                        self.assertEqual([], clipped(panel))
        for size in ((408, 490), (420, 600), (604, 536)):
            self.panel.setGeometry(0, 0, *size)
            for key, one in lines.items():
                with self.subTest(line=key, size=size):
                    panel = self.feed(self.panel, facts(where="desk"), tested=one)
                    self.assertEqual([], clipped(panel))
                    self.assertTrue(inside(panel, panel.line_tested) and inside(panel, panel.go))
                    if one.rows:
                        panel.line_tested.go.clicked.emit()
                        settle()
                        self.assertEqual([], clipped(panel))
                        self.assertLessEqual(panel.middle.parentWidget().minimumSizeHint().width(), panel.area.viewport().width(), "横着放不下")
                        panel._open("")
            for how in (((row(1, id="s.route", act="ask"), row(2, id="s.kind", act="ask")), ""), ((), "ja"), ((), "zh-CN")):
                with self.subTest(how[1] or "ask", size=size):
                    self.panel.show_ask(Button("", "start_run"), *how)
                    settle()
                    self.assertEqual([], clipped(self.panel))
                    self.assertTrue(inside(self.panel, self.panel.go) and inside(self.panel, self.panel.asks_no))
                    self.assertLessEqual(self.panel.middle.parentWidget().minimumSizeHint().width(), self.panel.area.viewport().width(), "横着放不下")
                    self.panel.drop_ask()

    def test_a_long_line_uses_the_whole_width(self):
        """窄的时候折行，要占满再折：只用半边会多出一行，把上面顶得要滚。"""
        self.panel.setGeometry(0, 0, 420, 550)          # 比以前多「发现以后」一行
        line = self.feed(self.panel, facts(where="desk"), tested=told(sight="ask")).line_tested
        self.assertGreater(line.words.width(), line.width() - 40)
        self.assertEqual(0, self.panel.area.verticalScrollBar().maximum(), "要滚才看得完")
        self.feed(self.panel, facts(), tested=told(row(1)))
        self.assertLess(line.go.x() - line.words.geometry().right(), 20, "放得下时链接紧跟着字")

    def test_readable_in_both_themes_and_plain(self):
        from src.ui import look, texts
        for ink in ("good", "warn", "text2", "accent_text"):
            for which in (0, 1):
                self.assertGreaterEqual(contrast(look.COLORS[ink][which], look.COLORS["surface"][which]), 4.5, ink)
        for key, text in texts.TEXTS.items():
            if key.startswith("tested."):
                self.assertEqual([], [word for word in (*JARGON, "和默认不一样", "安全") if word in text], key)

    def test_every_button_has_a_name(self):
        from PySide6.QtGui import QAccessible
        panel = self.feed(self.panel, facts(), tested=told(row(1), row(2)))
        panel.line_tested.go.clicked.emit()
        settle()
        names = [QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Name) for button in panel.rows_tested.findChildren(QAbstractButton) if button.isVisible()]
        self.assertEqual(4, len(set(names)), names)
        self.assertTrue(all(names))

    def test_the_desk_card_says_nobody_has_finished_that_way(self):
        from src.kibo import tested
        panel = self.feed(self.panel, facts(where="desk"))
        self.assertIn("别碰鼠标键盘。作者还没这样跑完过一趟", words(panel))
        with patch.object(tested, "ran", lambda *_: True):
            panel._seen = panel.NEVER
            self.feed(panel, facts(where="desk"))
        self.assertNotIn("别碰鼠标键盘。作者还没这样跑完过一趟", words(panel))

    def test_the_second_step_is_the_same_sheet(self):
        """第 2 步的三样就是那张单子上的三样，日服写日文原名。"""
        second = home.NEW | dict(setup=frozenset({"where"}), where="desk")
        said = "".join(words(self.feed(self.panel, facts(**second))))
        for text in ("空中骑乘快捷操作，选「长按跳跃」", "小地图锁定模式，选「锁定方向」", "柔和镜头，调到 0", "野外BOSS登场演出", "奇波对决邀请", "点亮的传送点越多，跑得越全。"):
            self.assertIn(text, said)
        said = "".join(words(self.feed(self.panel, facts(**(second | dict(server="日服"))))))
        for text in ("飛行騎乗ショートカット操作", "最左边是「操作」，最右边是「その他」", "移動方向カメラアシスト", "フィールドボスの登場演出", "キボファイトの招待", "OFF（閉じる）"):
            self.assertIn(text, said)
        for text in ("控制", "其他", "对决邀请"):
            self.assertNotIn(text, said, "上面写日文原名，下面又是国服的名字，对不上")
        said = "".join(words(self.feed(self.panel, facts(**(second | dict(server="繁中服"))))))
        for text in ("空中騎乘快捷操作，选「長按跳躍」", "移動方向視角輔助", "选「關閉」"):
            self.assertIn(text, said)
        self.assertNotIn("快捷操作，选「长按跳跃」", said)
        self.assertEqual([], clipped(self.panel))
        self.assertEqual(0, self.panel.area.verticalScrollBar().maximum(), "要滚才看得完")


class ActionTests(acts.Running):
    """问不问、什么时候问，在 actions 里。"""

    def setUp(self):
        env.app()                                              # 这一组排在最前：不先装好字体，后面量字的都量不准
        super().setUp()
        broke(self)
        blank(self)
        from src.kibo import game_version, tested
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.ui.panels import p_auto
        self.enterContext(patch.object(p_auto, "_plan", None))
        self.enterContext(patch.object(acts.actions, "before_start", []))
        self.enterContext(patch.object(game_version, "SERVER", Path("user_data/没有这个.json")))
        real = KiboRouteTask(Mock(), Mock()).default_config
        self.task.default_config, self.task.config = dict(real), {**real, RISK: True}
        self.a, self.notes = acts.actions, tested.notes()

    def test_what_broke_for_someone_is_asked_first(self):
        self.task.config[SOURCE] = AUTO
        self.assertEqual("tested", self.a.start_run())
        self.start_task.assert_not_called()
        rows, sheet = self.a.to_ask()
        self.assertEqual((["s.route"], ""), ([one.id for one in rows], sheet))
        self.notes.add("asked", rows)
        self.assertEqual("", self.a.start_run())
        self.start_task.assert_called_once()

    def test_answered_or_nobody_to_ask(self):
        self.task.config[SOURCE] = AUTO
        self.assertEqual("", self.a.start_run(asked=True), "没地方摊的，由任务自己再看一次")

    def test_risk_comes_first_and_a_paused_run_goes_on(self):
        self.task.config.update({SOURCE: AUTO, RISK: False})
        self.assertEqual("risk", self.a.start_run())
        self.task.config[RISK] = True
        self.task.enabled = self.task.paused = True
        self.assertEqual("", self.a.resume_run(3), "跑着时改的，暂停再继续还是同一趟")
        self.task.unpause.assert_called_once_with()

    def test_the_sheet(self):
        """自己的桌面、软件看不到的，头一次先请他对。对过、换一个号、对的是还没认出号的那一份，都要分得清。"""
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        self.back = False
        self.assertEqual("tested", self.a.start_run())
        self.assertEqual(((), "zh-CN"), self.a.to_ask())
        self.assertEqual(0, self.a.counting(), "没有倒数")
        self.notes.check("")
        self.assertEqual("", self.a.start_run())
        self.assertGreater(self.a.counting(), 0)

    def test_who_has_finished_a_map_is_not_asked(self):
        self.back = False
        self.index.append(last(ended="done"))
        self.assertEqual("", self.a.start_run())

    def test_other_trips_only_ask_about_the_sheet(self):
        """捡蛋、去一处、画的线，路线是软件借好的，不问「让软件规划」；软件看不到的照样先请他对。地方由界面给，AI 叫的不拦。"""
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        from src.kibo import consent
        self.task.config[SOURCE] = AUTO
        with patch.object(consent, "given", lambda *_: True):
            self.assertEqual("", self.a.fetch_eggs("新芽山谷", ask=True))
            self.task.enabled, self.now, self.back = False, self.now + 5, False
            for call in (lambda **more: self.a.fetch_eggs("新芽山谷", **more), lambda **more: self.a.fly_line("甲.json", **more), lambda **more: self.a.go_to(None, **more), lambda **more: self.a.hunt(**more)):
                self.assertEqual("tested", call(ask=True))
            self.assertEqual(0, self.a.counting())
            self.assertEqual("", self.a.fly_line("甲.json"))

    def test_the_game_is_above_the_software(self):
        """游戏是管理员身份开的，软件不是：点开始那一下就说，不倒数。游戏也不是的照跑。"""
        from src.kibo import pc_look
        self.back = False
        self.notes.check("")
        with patch.object(pc_look, "look", lambda *_: {"child": False, "higher": True}):
            self.assertEqual("admin", self.a.start_run())
            self.assertEqual(0, self.a.counting())
            self.back = True
            self.assertEqual("", self.a.start_run(), "后台桌面里有自己的助手")
        self.task.enabled, self.back, self.now = False, False, self.now + 5
        with patch.object(pc_look, "look", lambda *_: {"child": False, "higher": False}):
            self.assertEqual("", self.a.start_run())

    def test_every_layer_can_say_why(self):
        from src.kibo.channel.orders import WHY
        from src.ui import egg_layer, go_layer, line_layer
        self.assertIn("admin", WHY)
        for layer in (egg_layer, go_layer, line_layer):
            words, door = layer.REFUSED["admin"]
            self.assertIn("管理员", words)
            self.assertEqual("restart_admin", line_layer.DOORS[door][1])


class Front(home.Home):
    """真的主窗口。默认值从真的跑图任务上取，号还没认出来。"""

    def setUp(self):
        from src.kibo import game_version
        from src.tasks.KiboRouteTask import KiboRouteTask
        super().setUp()
        broke(self)
        blank(self)
        self.shell_plan().later, self.shell_plan().before = {}, {}        # 全软件一份，上一条测试记着的不带过来
        self.enterContext(patch.object(game_version, "SERVER", Path("user_data/没有这个.json")))
        real = dict(KiboRouteTask(MagicMock(), MagicMock()).default_config)
        self.task.default_config = real
        self.task.config.update(real | {MAP: "两图都跑"})
        self.set_up()
        from src.kibo import tested
        self.notes = tested.notes()
        self.notes.uncheck("")
        self.looked()

    def looked(self, game=None, who="", fresh=True, **pc):
        """当作后台刚看完这台电脑、读完上次的游戏设置。fresh：是这次开着软件读的。"""
        from src.ui.panels import p_tested
        self.shell._pc_at = float("inf")
        self.shell._pc = p_tested.Looked({"child": self.env.devices.uses_child_session(), "frame": (1920, 1080), "window": (1920, 1080), **pc}, who, game or {}, fresh)
        self.tick()

    @staticmethod
    def shell_plan():
        from src.ui.panels import p_auto
        return p_auto.plan()

    @property
    def said(self):
        return self.start.line_tested.words.text()

    def account(self, tag):
        from src.kibo import account
        self.enterContext(patch.object(account, "at", lambda *_: types.SimpleNamespace(tag=tag, now=tag, version=1)))

    @staticmethod
    def good():
        from src.kibo import game_settings as gs
        return {rule.name: rule.want if rule.want is not None else 5 for rule in gs.RULES} | {name: key for name, (key, _jobs) in gs.KEYS.items()} | dict(zip(gs.SWAPS, "123"))


class LineTests(Front):
    def test_green_only_after_everything_was_seen(self):
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        self.assertEqual(WILL, self.said)
        self.account("甲")
        self.looked(self.good(), "甲")
        self.assertEqual(SAME, self.said)
        self.looked(self.good(), "乙")
        self.assertEqual(WILL, self.said, "别的号的，当没读过")
        self.looked(self.good(), "甲", fresh=False)
        self.assertEqual(WILL, self.said, "上次开着软件读的：他后来改没改过不知道，点开始会再看一遍")
        some = self.good()
        for name in ("柔和镜头", "奇波对决邀请", "索敌方式"):
            del some[name]
        self.looked(some, "甲")
        self.assertEqual("看清的都一样，有 2 样没看清", self.said, "打奇波才要紧的那一样不算")
        self.env.devices.capture = "WGC"
        self.looked(self.good(), "甲")
        self.assertEqual(ASKED, self.said)
        self.notes.check("甲")
        self.tick()
        self.assertEqual(SELF, self.said)

    def test_only_the_software_is_told_before_the_game_is_there(self):
        self.account("甲")
        self.looked(self.good() | {"移动方向视角辅助": "开启"}, "甲", frame=(1280, 720), window=(1280, 720))
        self.assertEqual("有 2 样和测过的不一样", self.said)
        self.env.devices.hwnd_window.exists = False
        self.tick()
        self.assertEqual(("none", WILL), (self.shell.state.facts.link, self.said))

    def test_what_only_matters_for_fights_is_not_counted(self):
        self.account("甲")
        self.looked(self.good() | {"索敌方式": "距离优先", "伤害跳字": "大", "向前移动": "e"}, "甲")
        self.task.config[AHEAD] = "e"
        self.tick()
        self.assertEqual("要紧的几样都和测过的一样", self.said)

    def test_seen_put_back_and_undone_from_the_front_page(self):
        self.task.config.update({FOLLOW: False, RADIUS: 5., CHECK: False})
        self.tick()
        self.assertEqual("有 3 样和测过的不一样", self.said, [row.id for row in self.start.told.rows])
        self.assertNotIn("和默认不一样", " ".join(words(self.start)))
        self.tap(self.start.line_tested.go)
        before, rows = dict(self.task.config), self.start.rows_tested
        at = next(i for i, one in enumerate(rows.shown) if one.id == "s.tuning." + RADIUS)
        self.tap(rows.rows[at].button)
        self.assertEqual({RADIUS}, {key for key, value in self.task.config.items() if before[key] != value}, "只写那几个键")
        self.assertIn("有 2 样和测过的不一样", words(self.start))
        self.tap(rows.ok)
        self.assertEqual("有 2 样和测过的不一样，你看过了", self.said)
        self.tap(self.start.line_tested.undo)
        self.assertEqual((5., "有 3 样和测过的不一样"), (self.task.config[RADIUS], self.said), "换回来的那一样又算新的")
        self.task.config.update({FOLLOW: True, RADIUS: 10., CHECK: True})
        self.tick()
        self.task.config[FOLLOW] = False
        self.tick()
        self.assertEqual("有 1 样和测过的不一样", self.said, "改回去过的，不再记着「知道了」")

    def test_put_back_one_by_one_and_undone_together(self):
        """一行一个「换成测过的」，自然是一个一个点：撤销要都回得来，他原来的数别处没有写着。"""
        self.task.config.update({LOW: 60., RADIUS: 5.})
        self.tick()
        self.shell._do_put_tested({LOW: 15.})
        self.shell._do_put_tested({RADIUS: 10.})
        self.shell._do_put_tested({RADIUS: 10.})
        self.tick()
        self.assertEqual("换成测过的了。", self.said)
        self.tap(self.start.line_tested.undo)
        self.assertEqual((60., 5.), (self.task.config[LOW], self.task.config[RADIUS]))
        self.assertEqual({}, self.shell_plan().before)
        self.shell._do_put_tested({LOW: 15.})
        self.shell_plan().put({CHECK: False})
        self.shell._do_put_tested({RADIUS: 10.})
        self.assertEqual({RADIUS: 5.}, self.shell_plan().before, "中间改过别的，前面那些不再给撤销")

    def test_what_stops_the_run_is_still_lit_after_ok(self):
        """没改过游戏设置的新玩家正好碰上：点了「知道了」就灰掉，像是没事了，一点开始照样被拦。"""
        self.account("甲")
        self.looked(self.good() | {"空中骑乘快捷操作": "连续跳跃"}, "甲", frame=(1920, 1200), window=(1920, 1200))
        self.tap(self.start.line_tested.go)
        self.assertNotIn("不等于跑不了", "".join(words(self.start)))
        self.assertIn("软件会先试着自己缩成 16:9", "".join(words(self.start)))
        self.tap(self.start.rows_tested.ok)
        self.assertEqual(("有 2 样和测过的不一样", "warn"), (self.said, self.start.told.tone))

    def test_who_finished_a_map_is_not_told_he_checked(self):
        """跑完过一整张图的老玩家，从来没对过那三样：不能写成他自己对的。"""
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        self.env.devices.capture = "WGC"
        self.shell.state.index.recent = lambda *_: (last(ended="done"),)
        self.tick()
        self.assertEqual(RAN, self.said)
        self.notes.check("")
        self.tick()
        self.assertEqual(SELF, self.said)

    def test_put_back_waits_while_it_runs(self):
        self.task.config[RADIUS] = 5.
        self.task.enabled = True
        self.shell._do_put_tested({RADIUS: 10.})
        self.assertEqual(5., self.task.config[RADIUS])
        self.task.enabled = False
        self.assertEqual(10., self.shell_plan().get(RADIUS))

    def test_looking_at_the_games_own_settings_asks_for_another_look(self):
        """改好了首页还一直写着不一样，是没人再去看：点开看过的，下次开始重看一遍。
        清单只有「知道了」能收起来，点了也照样重看：上面写着「改好直接点开始，软件会再看一遍」。任务看完自己会清掉。"""
        self.account("甲")
        self.looked(self.good() | {"移动方向视角辅助": "开启"}, "甲")
        self.tap(self.start.line_tested.go)
        self.assertTrue(self.notes.again)
        self.tap(self.start.rows_tested.ok)
        self.assertTrue(self.notes.again)
        self.notes.look_again(False)
        self.task.config[RADIUS] = 5.
        self.looked(self.good(), "甲")
        self.tap(self.start.line_tested.go)
        self.assertFalse(self.notes.again, "都是软件自己的，用不着再去翻游戏")

    def test_a_new_size_drops_the_old_picture(self):
        """手上没有新画面时用上一眼的。游戏画面换过大小了，那一眼就不作数。"""
        from src.ui.panels.p_tested import Looked, keep
        old = Looked({"child": False, "frame": (1280, 720), "window": (1280, 720)}, "", {}, size=(1280, 720))
        self.assertIn("frame", keep(old, Looked({"child": False}, "", {}, size=(1280, 720))).pc)
        self.assertNotIn("frame", keep(old, Looked({"child": False}, "", {}, size=(1920, 1080))).pc)
        self.assertTrue(keep(old, Looked({"child": False}, "", {}, True, (1280, 720))).fresh)

    def test_read_since_the_software_was_opened(self):
        from src.kibo import game_settings, map_service, pc_look
        from src.ui.panels import p_tested
        manager = types.SimpleNamespace(hwnd_window=types.SimpleNamespace(width=1920, height=1080))
        with patch.object(map_service, "latest", lambda *_: None), patch.object(pc_look, "look", lambda *_: {}):
            for want, at in ((False, ""), (False, "2026-01-01 00:00:00"), (True, "2999-01-01 00:00:00")):
                with patch.object(game_settings, "last", lambda: (at, "甲", {})):
                    got = p_tested.look(manager, None)
                    self.assertEqual((want, (1920, 1080)), (got.fresh, got.size), at)

    def test_the_computer_is_asked_in_the_background(self):
        from src.ui.panels import p_tested
        self.shell._pc_at, self.shell._pc = float("-inf"), None
        with patch.object(p_tested, "look", return_value=p_tested.Looked({"child": True, "swap": True}, "", {})) as look:
            self.tick()
            env.pump(.3)
            self.tick()
            self.assertEqual("有 1 样和测过的不一样", self.said)
            self.tick()
            look.assert_called_once()
        self.shell._pc_at = float("-inf")
        self.shell.go("map")
        with patch.object(p_tested, "look") as look:
            self.tick()
            look.assert_not_called()                          # 「开始跑图」看不见，就不算


class AskTests(Front):
    def test_asked_before_anything_starts(self):
        self.task.config[SOURCE] = AUTO
        self.tick()
        self.tap(self.start.go)
        self.assertEqual(([], "ask", "这样跑，有人跑坏过"), (self.started, self.start.opened, self.start.title.text()))
        self.assertIn("现在：让软件规划。测过的：默认路线", words(self.start))
        self.tap(self.start.asks_no)
        self.assertEqual(([], ""), (self.started, self.start.opened))
        self.tap(self.start.go)
        self.assertEqual("ask", self.start.opened, "先不跑的，什么都没记")
        self.tap(self.start.second)
        self.assertEqual(([self.task], "整图全覆盖", True), (self.started, self.task.config[SOURCE], self.task.config[self.actions.LEFT]), "照整图飞、飞现排的，只借这一趟")
        self.actions.restore_map()
        self.assertEqual(AUTO, self.task.config[SOURCE], "他选的不动")
        self.started.clear()
        self.actions._run.started_at = 0
        self.tick()
        self.tap(self.start.go)
        self.assertEqual([self.task], self.started, "同一个值下次不问")

    def test_put_back_and_start(self):
        self.task.config[SOURCE] = AUTO
        self.tick()
        self.tap(self.start.go)
        self.tap(self.start.go)
        self.assertEqual(([self.task], FULL), (self.started, self.task.config[SOURCE]))

    def test_changing_it_elsewhere_closes_the_question(self):
        self.task.config[SOURCE] = AUTO
        self.tick()
        self.tap(self.start.go)
        self.task.config[SOURCE] = FULL
        self.shell.beat()
        settle()
        self.assertEqual("", self.start.opened)

    def desk(self, lang=""):
        from src.ui.panels import p_tested
        self.env.devices.capture = "WGC"
        self.enterContext(patch.object(p_tested, "tongue", lambda _manager: lang))
        self.looked()

    def test_the_sheet_once(self):
        self.desk("ja")
        self.tap(self.start.go)
        self.assertEqual((0, "先在游戏里对三样"), (self.actions.counting(), self.start.title.text()))
        self.assertIn("ミニマップの回転", words(self.start))
        self.tap(self.start.go)
        self.assertGreater(self.actions.counting(), 0)
        self.actions.cancel_count()
        self.actions._run.started_at = 0
        self.tick()
        self.assertIn("有 1 样和测过的不一样", self.said)       # 日服
        self.tap(self.start.line_tested.go)                    # 日服这一样永远在：对过没有、再对一遍，只有清单里说得到
        self.assertIn("游戏里的设置软件看不到，是你自己对的。", words(self.start))
        self.tap(self.start.rows_tested.sheet)
        self.assertEqual("先在游戏里对三样", self.start.title.text())
        self.tap(self.start.asks_no)
        self.tap(self.start.go)
        self.assertGreater(self.actions.counting(), 0, "对过不再摊")

    def test_the_second_step_counts(self):
        self.shell._setup(game=False, risk=False)
        self.desk()
        self.tap(self.start.go)                              # 都弄好了，下一步
        self.assertTrue(self.notes.checked(""))
        self.tap(self.start.go)
        self.assertGreater(self.actions.counting(), 0)

    def test_checked_in_vain(self):
        """对过了还是叫不出坐骑：下次再请他对。只作废一次，不然他重新对过的又没了。"""
        self.desk()
        self.notes.check("")
        self.now(where="desk", ending="help:mount", maps=("xysg",), seg=2, total=3, carry=2)
        self.shell.beat()
        self.assertFalse(self.notes.checked(""))
        self.notes.check("")
        self.shell.beat()
        self.assertTrue(self.notes.checked(""))

    def test_check_again(self):
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        self.desk()
        self.notes.check("")
        self.tick()
        self.tap(self.start.line_tested.go)
        self.assertEqual("先在游戏里对三样", self.start.title.text())
        self.tap(self.start.go)
        self.assertEqual(([], 0, ""), (self.started, self.actions.counting(), self.start.opened), "只是再对一遍，不开始")

    def test_admin(self):
        from src.kibo import pc_look
        self.desk()
        self.notes.check("")
        self.tick()
        with patch.object(pc_look, "look", lambda *_: {"child": False, "higher": True}):
            self.tap(self.start.go)
        self.assertEqual((0, "tested"), (self.actions.counting(), self.start.opened))
        self.assertIn("用管理员身份重开", [button.accessibleName().partition("：")[0] for button in self.start.rows_tested.findChildren(QAbstractButton) if button.isVisible()])

    def test_somewhere_else_goes_on_after_the_sheet(self):
        """地图上点的「去这里」「去捡蛋」：先翻到首页请他对，对过了接着做，不用回去再点一次。"""
        self.enterContext(patch("src.kibo.tested.DESK", False))         # 软件看不到设置的那种：现在是外服，以前自己的桌面也是
        from src.ui import line_layer
        self.desk()
        again = Mock()
        line_layer.check_first(self.start, again)
        self.tick()
        self.assertEqual("先在游戏里对三样", self.start.title.text())
        again.assert_not_called()
        self.tap(self.start.go)
        again.assert_called_once_with()
        self.assertTrue(self.notes.checked(""))


class HuntTests(home.Board):
    def test_keys_the_fight_needs(self):
        """打起来只按 W 往前走。自动抓的，还要「星结奇波」是 G；改好了要有办法再看一遍，不然一直开始不了。"""
        from src.kibo import game_settings as gs, tested
        from src.ui.panels import p_auto, p_hunt
        blank(self)
        book = {AHEAD: "w"}
        with patch.object(p_auto, "plan", lambda: types.SimpleNamespace(get=book.get)), patch.object(gs, "last", lambda: ("", "甲", {gs.LINK: "t"})), \
                patch.object(p_hunt.account, "at", lambda: types.SimpleNamespace(tag="甲")):
            self.assertEqual(("", False), p_hunt.unfit(False))
            words_, again = p_hunt.unfit(True)
            self.assertIn("T", words_)
            self.assertTrue(again)
            tested.notes().look_again(True)
            self.assertEqual(("", False), p_hunt.unfit(True))
            book[AHEAD] = "e"
            self.assertIn("往前走的键不是 W", p_hunt.unfit(False)[0])


class TongueTests(unittest.TestCase):
    def test_the_open_game_comes_before_last_time(self):
        """台服的程序名和国服一样，靠文件认。国服的就是国服；认不出、韩服的，还是看他选的和上回认出来的。"""
        from types import SimpleNamespace as NS
        from src.kibo.servers import Proof
        from src.ui.panels import p_tested
        manager = NS(hwnd_window=NS(exe_full_path="X:/装在哪/AzurPromilia.exe"))
        for proof, last, want in (("zh-TW", None, "zh-TW"), ("ja", "zh-TW", "ja"), ("zh-CN", None, ""), ("zh-CN", "zh-TW", ""), (None, "ja", "ja"), ("ko", None, "")):
            with self.subTest(proof=proof, last=last), patch.object(p_tested, "of_game", return_value=Proof(proof, "", True)) as asked, \
                    patch.object(p_tested.game_version, "server", return_value=last):
                self.assertEqual(want, p_tested.tongue(manager))
                asked.assert_called_once_with("X:/装在哪/AzurPromilia.exe")
                self.assertEqual(last or "", p_tested.tongue(NS()), "没开着游戏的不问文件")


if __name__ == "__main__":
    unittest.main()
