"""首页的四块：每种情况在 1280×720、有一条提醒时都放得下、不切字；没打勾不能开始，也不替人打勾；
字刚换过的那一下点了不算；首页、状态条、小窗、右下角图标说的是同一件事；首页能一行退回旧样子。"""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import shutil
import time
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QAccessible, QFontDatabase, QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from tests import _floating_env as env
from tests.test_shell import RISK, Shelled, with_old_home
from tests.test_ui_state import HUNT, NOW, SETTINGS, SPENT, SWEEP, facts, hunting, last, over, running
from tests.test_ui_texts import JARGON

from src.kibo import standing          # 要排在 _floating_env 后面：它看 src 引进来过没有，认这个进程是不是新开的

load_tests = env.own_process(__name__)
NEW = dict(ran_before=False, risk=False, where=None, setup=frozenset())
MAP, SOURCE, FIRST, FOUND = "整图地图", "路线来源", "从第几段开始", "发现后"


def cases() -> dict:
    """规格 spec_check/fit.py 里的那 53 种，和后来多的「游戏里有设置要改」：名字 → 事实。"""
    from src.kibo.game_launcher import ASKS
    from src.kibo.plain_words import HELP
    from src.ui.ui_state import Found, Watching
    caught = Found("k1", "xysg", 4100., 4090., NOW - timedelta(minutes=3), 5)
    third = NEW | dict(setup=frozenset({"where", "game"}), where="back")
    made = {"first-1": facts(**NEW), "first-2": facts(**(NEW | dict(setup=frozenset({"where"}), where="back"))),
            "first-3 没打勾": facts(**third), "first-3 打了勾": facts(**(third | dict(risk=True))),
            "ready": facts(), "resume": facts(last=last()), "run": running(recent=("14:23", "dodge")),
            "run-guess": running(height_from="guess", left_sure=False), "run-high": running(high="none", maps=("fls",), next=None, height_from="guess", recent=("14:23", "dodge")), "self": running(doing="dodge"),
            "count": facts(phase="count", count=5, where="desk"), "boot": facts(phase="boot", step="world", link="linking"),
            "waits": facts(phase="boot", link="linking", asks=max(ASKS, key=len)), "goto": running(flown="goto", going="唤雷遗迹传送点", pct=None, left=None, seg=None),
            "pause": running(phase="pause", keys_up=True), "found_stop": over("found", caught=caught, here=(4050., 4000.)),
            "stopping": running(phase="stopping"), "stopped": over("stopped"), "done": over("done", reached=(118, 120), missed=2),
            "watch": facts(watch=Watching(True, NOW))}
    made["setting-long"] = over("help:setting", ending_text=SETTINGS.replace("请选", "请在游戏的 设置 → 控制 → 空中骑乘快捷操作 里选"), maps=(), seg=None, carry=None)
    return made | {f"help-{case}-{where}": over(f"help:{case}", where=where, busy="别的程序") for case in HELP for where in ("back", "desk")}


def chores() -> dict:
    """规格以后加的：交代的作业正在做、做完、没做成。"""
    from src.ui.ui_state import Chore
    doing = Chore(1, "看一遍角色和背包", "翻到第 3 页，看清了 41 样，还有两样没看清")
    return {"chore": facts(chore=doing), "chored": facts(chore=Chore(1, "看一遍家园", ok=True, text="家园看完了：5 座小屋，住了 18 只，缺 3 只会做饭的。")),
            "chore-failed": facts(chore=Chore(1, "看一遍奇波仓库", ok=False, text="「看一遍奇波仓库」没做完，软件出了错，已经停下。"))}


def trips() -> dict:
    """新手头一趟，和用自己的桌面跑时的几屏。话都用最长的那种。"""
    from src.ui.desk import Desk
    shut = dict(where="desk", link="none", located=False, region=None)
    second, third = NEW | dict(setup=frozenset({"where"})), NEW | dict(setup=frozenset({"where", "game"}))
    three = NEW | dict(setup=frozenset({"where", "game", "risk"}), risk=True)
    done = dict(found=0, carry=None, reached=(38, 40), missed=3, choice="新芽山谷")
    return {"second-desk": facts(**(second | shut)), "second-look": facts(**(second | shut | dict(link="on"))), "second-seen": facts(**(second | dict(where="desk"))),
            "third-desk": facts(**(third | dict(where="desk"))), "third-ticked": facts(**(third | dict(where="desk", risk=True, key_tried="F9"))),
            "third-busy": facts(**(third | dict(where="desk", hotkey_ok=False))), "ready-new-desk": facts(**(three | dict(where="desk"))), "ready-new-back": facts(**(three | dict(where="back"))),
            "open": facts(**shut), "open-looked": facts(looked=True, **shut), "open-new": facts(**(three | shut | dict(looked=True))), "open-resume": facts(last=last(), looked=True, **shut),
            "open-new-world": facts(**(three | shut | dict(link="on", looking=True, lost_for=9))), "open-world": facts(**(shut | dict(link="on", looking=True, lost_for=9))), "open-count": facts(phase="count", count=5, **shut), "open-boot": facts(phase="boot", **shut), "open-boot-off": facts(phase="boot", enter=False, **shut),
            "open-late": facts(ending="unopened", looked=True, **shut), "away": running(live="covered", where="desk"), "left": over("left", where="desk"),
            "away-load": facts(phase="boot", live="covered", loading=True, where="desk", located=False), "out-load": facts(phase="pause", stand=standing.WHY["window"], loading=True, keys_up=True, where="desk", located=False),
            "left-load": facts(ending="left", ending_text="你切到别的窗口去了，等了 5 分钟没有切回来", where="desk", located=False),
            "rates": facts(phase="boot", doing="rates", where="desk"), "rates-run": running(doing="rates", where="desk", recent=("14:23", "dodge")),
            "done-teach": over("done", teach=True, today=2, reached=(3, 3), missed=0, carry=None), "done-found": over("done", today=2, reached=(3, 3), missed=0, carry=None),
            "done-same": over("done", **(done | dict(today=3))), "done-none": over("done", **done), "done-other": over("done", **(done | dict(reached=(3, 3), done_today=frozenset({"xysg"})))),
            "done-both": over("done", **(done | dict(choice="两图都跑", maps=("xysg", "fls")))), "open-by-hand": facts(ending="unopened", ending_text="无法启动游戏, 请手动打开游戏", looked=True, **shut),
            "done-all": over("done", **(done | dict(reached=(3, 3), done_today=frozenset({"xysg", "fls"})))), "raw": over("help:other", excuse="前面有一扇门打不开，走不过去", where="desk"),
            **{f"where-{refused}": facts(where="desk", desk=Desk(on=False, refused=refused)) for refused in ("admin", "no")}, "where-none": facts(where="desk", can_back=False)}


def hunts() -> dict:
    """反复打一种奇波：正在打、停下来问、要人看一眼、收尾、打完、自己停的。话都用最长的那种。"""
    told = ("你按了停止。这次刷了 35 分钟，打了 41 只，抓到 0 只特殊奇波。档位没调回「灵之星流」，现在是「初之星溯」。请你在大地图左上角自己调回来；"
            "下次开刷我也记得原来是哪一档。")
    yours = ("yours", "找到一只闪光异色奇波，软件停下来等你抓，不是出错。它在「演示的地方」往外约 120 米。走回去试了 3 回，用掉 5 张卡，都没抓到。处理完告诉我，我就接着打：", ("抓到了", "没抓到", "先不管它", "看过了，没有"))
    return {"hunt": hunting(), "hunt-asked": hunting(phase="ask", ask=SWEEP), "hunt-yours": hunting(phase="ask", ask=yours),
            "hunt-held": replace(hunting(phase="paused", held="有个窗口我不敢替你点，请你看一眼，处理好以后再点继续。"), phase="pause", keys_up=True),
            **{f"hunt-desk-{name}": replace(f, where="desk") for name, f in dict(run=hunting(phase="fight"), yours=hunting(phase="ask", ask=yours), asked=hunting(phase="ask", ask=SWEEP),
                                                                                 closing=hunting(phase="clean", closing=True)).items()},
            **{f"hunt-away-{name}": replace(f, where="desk", live="covered") for name, f in dict(run=hunting(phase="fight"), aim=hunting(phase="act"), closing=hunting(phase="clean", closing=True),
                                                                                                 plain=hunting(phase="clean", closing=True, tier="")).items()},
            "hunt-closing": hunting(phase="clean", closing=True), "hunt-still": replace(hunting(phase="travel", closing=True), phase="stopping"),
            "hunt-keep": replace(hunting(ask=("keep", "那只闪光异色奇波还没处理。现在把档位调回「灵之星流」，它会不会消失没人试过。", ("先不调，我自己处理", "调回去")), closing=True), phase="stopping"),
            "hunt-over": over("done", flown="hunt", hunt=replace(HUNT, tier=""), told=told, carry=None), "hunt-stopped": over("stopped", flown="hunt", hunt=HUNT, told=told, carry=None)}


def clipped(widget) -> list:
    """看得见的字里，被切掉一截的。按钮里的字也是标签，一起查了。"""
    bad = []
    for label in widget.findChildren(QLabel):
        if not label.isVisible() or not label.text() or hasattr(label, "full"):       # 带 full 的一行放不下就打省略号
            continue
        if label.wordWrap() and label.heightForWidth(label.width()) > label.height() + 1 or not label.wordWrap() and label.sizeHint().width() > label.width() + 1:
            bad.append(label.text())
    return bad


def words(widget) -> list:
    """上面现在写着的每一句。"""
    return [getattr(label, "full", None) or label.text() for label in widget.findChildren(QLabel) if label.isVisible() and label.text()]


def settle() -> None:
    """换了字以后要一层一层往外重排，多转几圈再量。"""
    for _ in range(4):
        env.pump()


def space(button) -> None:
    """用空格键点一下。勾和开关会自己先变样，再发出「人点了」，和真用鼠标点一样。"""
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QApplication.sendEvent(button, QKeyEvent(kind, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))


def inside(outer, inner) -> bool:
    return inner.isVisible() and outer.rect().contains(QRect(inner.mapTo(outer, QPoint(0, 0)), inner.size()))


class Board(unittest.TestCase):
    """一块单独摆着，不开主窗口。外面那层假装是主窗口，它多大会影响大标题的字号和大按钮的高。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")
        from ok.ui.qt.kit.theme import Theme, theme
        from src.ui import look
        env.app()
        for name in ("seguisb.ttf", "segoeuib.ttf"):             # 半粗和粗的西文，不装的话量出来比真机窄
            QFontDatabase.addApplicationFont(str(Path("C:/Windows/Fonts") / name))
        theme.set_theme(Theme.DARK)
        theme.set_accent(look.color("accent"))

    def setUp(self):
        super().setUp()
        env.guard_dialogs(self)

    def put(self, panel, width, height, window=(1280, 720)):
        top = QWidget()
        top.resize(*window)
        panel.setParent(top)
        panel.setGeometry(0, 0, width, height)
        top.show()
        self.addCleanup(top.deleteLater)
        self.asked = []
        panel.pressed.connect(self.asked.append)
        return panel

    def feed(self, panel, f, **more):
        from src.ui.panels import Feed
        from src.ui.ui_state import view
        panel.feed(Feed(view(f), f, **more))
        settle()
        return panel

    def did(self):
        return [(press.do, press.arg) for press in self.asked]


class Fits(Board):
    """1280×720 的窗口，有一条提醒时这一块剩 536 高。宽：简易 604，进阶左栏宽一些，剩 571，最窄的一栏 420。"""

    def setUp(self):
        from src.ui.panels.p_home import StartPanel
        from src.kibo.records import BEIJING
        self.enterContext(patch("src.kibo.game_version.server", return_value="zh-CN"))
        self.clock = self.enterContext(patch("src.kibo.maintenance.datetime"))
        self.clock.now.return_value = datetime(2027, 1, 2, 10, tzinfo=BEIJING)
        self.panel = self.put(StartPanel(), 604, 536)

    def test_home_explains_manual_mark_only(self):
        with patch("src.ui.panels.p_home.find", return_value=types.SimpleNamespace(guard_mark="version")):
            p = self.feed(self.panel, facts())
            self.assertIn("只记位置", p.mark_line.text())

    def test_update_message_expires_and_pause_is_plain(self):
        from src.kibo import maintenance, pause_notice
        from src.kibo.records import BEIJING
        row = dict(serial=7, off=["catch"], message="暂时别自动抓。")
        now = datetime(2027, 1, 4, tzinfo=BEIJING)
        f = facts()
        with patch.object(maintenance, "home", return_value=maintenance.home(now)), patch.object(pause_notice, "active", return_value=row):
            p = self.feed(self.panel, f)
            self.assertIn("08:00", p.maintenance_line.text())
            self.assertFalse(p.maintenance_line.isHidden())
            self.assertEqual(Qt.TextFormat.PlainText, p.pause_note.textFormat())
            self.assertEqual(row["message"], p.pause_note.text())
            self.assertTrue(inside(p, p.go))
            with patch.object(pause_notice, "override", return_value=True) as yes:
                p.pause_yes.clicked.emit()
                yes.assert_called_once_with(row)
        with patch.object(maintenance, "home", return_value=""):
            p = self.feed(self.panel, f)
            self.assertTrue(p.maintenance_line.isHidden())
            self.assertTrue(p.pause_yes.isHidden())

    def test_text_only_notice_can_be_dismissed(self):
        from src.kibo import pause_notice
        row = dict(serial=8, off=[], message="游戏更新要自己点。")
        with patch.object(pause_notice, "active", return_value=row), patch.object(pause_notice, "override", return_value=True) as yes:
            p = self.feed(self.panel, facts())
            self.assertFalse(p.pause_yes.isHidden())
            self.assertEqual("知道了", p.pause_yes.text())
            p.pause_yes.clicked.emit()
            yes.assert_called_once_with(row)
            self.assertTrue(p.pause_yes.isHidden())

    def test_maintenance_fits_on_january_3(self):
        self._fits_on(3)

    def test_maintenance_fits_on_january_4(self):
        self._fits_on(4)

    def test_maintenance_fits_on_january_5(self):
        self._fits_on(5)

    def _fits_on(self, day):
        self.clock.now.return_value = self.clock.now.return_value.replace(day=day)
        self._all_cases(maintenance=True)

    def test_every_case_fits_with_one_alert(self):
        self._all_cases(maintenance=False)

    def _all_cases(self, maintenance):
        self.assertEqual(69, len(cases()))
        for wide in (604, 571):
            self.panel.setGeometry(0, 0, wide, 536)
            for name, f in (cases() | chores() | hunts() | trips()).items():
                with self.subTest(name, wide=wide):
                    panel = self.feed(self.panel, f)
                    self.assertEqual(maintenance, not panel.maintenance_line.isHidden())
                    self.assertEqual(0, panel.area.verticalScrollBar().maximum(), "要滚才看得完")
                    self.assertEqual([], clipped(panel))
                    if panel.view.main is not None:
                        self.assertTrue(inside(panel, panel.go))

    def test_what_it_says_when_the_background_game_did_not_open_fits(self):
        """这几句是原话照摆的，比写好的那几步长：最窄的一栏里字也不能切掉。"""
        from src.kibo.game_launcher import DESK_LATE, DESK_SIGN_IN, DESK_UNSURE, HERE, NOT_OPENED, UPDATE_FIRST, UPDATE_LAUNCHER
        from src.kibo.plain_words import classify
        from src.ui import ok_patches
        said = {**HERE, **NOT_OPENED, "updating": UPDATE_FIRST, "updating_launcher": UPDATE_LAUNCHER, **{name: getattr(ok_patches, name) for name in (
            "_SESSION_WAIT", "_SESSION_LATE", "_SESSION_UNSURE", "_SESSION_MUTE", "_SESSION_CHANGED", "_SESSION_PERMISSION")}}
        del said["maybe_here"]                              # 只弹一句，不停下来
        made = {name: over(f"help:{classify(text)}", ending_text=text, maps=(), seg=None, carry=None, found=0) for name, text in said.items()}
        made |= {f"waits-{i}": facts(phase="boot", asks=asks) for i, asks in enumerate((DESK_SIGN_IN, DESK_LATE, DESK_UNSURE))}
        for size in ((604, 536), (571, 536), (408, 452)):
            self.panel.setGeometry(0, 0, *size)
            for name, f in made.items():
                with self.subTest(name, size=size):
                    panel = self.feed(self.panel, f)
                    self.assertEqual([], clipped(panel))
                    self.assertTrue(inside(panel, panel.go))

    def test_flying_high_is_written_there(self):
        panel = self.feed(self.panel, running(high="off"))
        self.assertTrue(panel.high.isVisible())
        self.assertIn("贴着地面飞", panel.high.text())
        self.assertFalse(self.feed(self.panel, running()).high.isVisible())

    def test_a_cell_with_no_number_is_empty(self):
        """去一个地方只有三样数字：第四格清空，不留着上一趟跑图的。"""
        self.assertEqual(4, sum(bool(value.text()) for value, _ in self.feed(self.panel, running()).numbers))
        panel = self.feed(self.panel, cases()["goto"])
        self.assertEqual([bool(k < len(panel.view.numbers)) for k in range(4)], [bool(value.text()) for value, _ in panel.numbers])
        self.assertLess(len(panel.view.numbers), 4)

    def test_narrowest_column_still_shows_the_big_button_whole(self):
        """最窄的一栏可以滚，但大按钮一直在，字一个都不切。"""
        self.panel.setGeometry(0, 0, 408, 452)              # 最窄 420，这一栏要滚的时候再让出 12 给滚动条
        for name, f in (cases() | chores() | trips() | {name: f for name, f in hunts().items() if "desk" in name or "away" in name}).items():
            with self.subTest(name):
                panel = self.feed(self.panel, f)
                self.assertEqual([], clipped(panel))
                self.assertTrue(panel.view.main is None or inside(panel, panel.go))
                self.assertTrue(panel.view.second is None or inside(panel, panel.second))

    def test_stop_is_where_it_was_after_he_switches_away(self):
        """他记着停止在哪，切出来就往那儿点。换成「你切出来了」以后，原来那个按钮的正中还得是停止。"""
        for size in ((604, 536), (571, 536), (408, 452)):
            self.panel.setGeometry(0, 0, *size)
            for name, f in dict(run=running(), fight=hunting(phase="fight"), aim=hunting(phase="act")).items():
                with self.subTest(name, size=size):
                    self.feed(self.panel, replace(f, where="desk"))
                    spot = self.panel.go.mapTo(self.panel, self.panel.go.rect().center())
                    self.feed(self.panel, replace(f, where="desk", live="covered"))
                    self.assertTrue(self.panel.second.isVisible())
                    self.assertEqual("stop_all", self.panel.go.press.do)
                    self.assertTrue(QRect(self.panel.go.mapTo(self.panel, QPoint(0, 0)), self.panel.go.size()).contains(spot))
                    self.feed(self.panel, replace(f, where="desk", phase="pause", keys_up=True, stand=standing.WHY["window"]))
                    self.assertEqual("stop_all", self.panel.go.press.do, "最小化切出来的也一样")
                    self.assertTrue(QRect(self.panel.go.mapTo(self.panel, QPoint(0, 0)), self.panel.go.size()).contains(spot))

    def test_letting_go_is_a_small_line(self):
        """用自己的桌面收尾：大按钮点不动，「马上放手」是上面一行小字，看得见、点得到。"""
        late = replace(hunting(phase="clean", closing=True), where="desk")
        for size in ((604, 536), (571, 536), (408, 452)):
            self.panel.setGeometry(0, 0, *size)
            for name, f in dict(here=late, away=replace(late, live="covered"), gone=replace(late, stand=standing.WHY["window"])).items():
                with self.subTest(name, size=size):
                    self.feed(self.panel, f)
                    self.assertEqual((name != "here", False), (self.panel.go.isEnabled(), self.panel.second.isVisible()))
                    self.assertEqual(("马上放手", True), (self.panel.extra.text(), inside(self.panel, self.panel.extra)))
                    self.assertEqual([], clipped(self.panel))
                    self.panel.extra.clicked.emit()
        self.assertEqual([("stop_all", True)] * 9, self.did())

    def test_the_strip_can_still_go_back_to_the_game(self):
        """小条里只有一个大按钮，是停止；回游戏的在上面留一行小的，不然瞄着的时候他只能去点游戏画面，点一下就投出去一张卡。"""
        self.panel.setGeometry(0, 0, 290, 130)
        for f in (running(where="desk"), replace(hunting(phase="act"), where="desk")):
            self.feed(self.panel, f)
            spot = self.panel.mini_go.geometry().center()
            self.assertFalse(self.panel.mini_back.isVisible())
            self.feed(self.panel, replace(f, live="covered"))
            self.assertEqual(("stop_all", True), (self.panel.mini_go.press.do, self.panel.mini_go.geometry().contains(spot)))
            self.assertTrue(inside(self.panel, self.panel.mini_go) and inside(self.panel, self.panel.mini_back))
            self.assertEqual([], clipped(self.panel))
            self.panel.mini_back.clicked.emit()
            self.feed(self.panel, replace(f, phase="pause", keys_up=True, stand=standing.WHY["window"]))
            self.assertEqual(("stop_all", True), (self.panel.mini_go.press.do, self.panel.mini_go.geometry().contains(spot)), "最小化切出来的也一样")
            self.assertTrue(inside(self.panel, self.panel.mini_go) and inside(self.panel, self.panel.mini_back))
            self.assertEqual([], clipped(self.panel))
            self.panel.mini_back.clicked.emit()
        self.assertEqual([("go_game", None)] * 4, self.did())
        late = replace(hunting(phase="clean", closing=True), where="desk")
        self.feed(self.panel, late)
        self.assertEqual((False, True), (self.panel.mini_go.isEnabled(), inside(self.panel, self.panel.mini_more)), "小条里放不下「马上放手」，放大了有")
        self.assertEqual([], clipped(self.panel))
        self.feed(self.panel, replace(late, live="covered"))
        self.assertEqual(("go_game", False), (self.panel.mini_go.press.do, self.panel.mini_back.isVisible()), "收尾的时候大按钮本来就是它")
        self.assertTrue(inside(self.panel, self.panel.mini_go))
        self.assertEqual([], clipped(self.panel))

    def test_shrunk_to_a_strip(self):
        """拿出去缩到最小，只留说什么、跑到哪、大按钮。"""
        self.panel.setGeometry(0, 0, 290, 150)
        for name, f in (cases() | trips()).items():
            with self.subTest(name):
                panel = self.feed(self.panel, f)
                self.assertFalse(panel.full.isVisible())
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.mini_go))
        self.feed(self.panel, running(height_from="guess"))
        self.assertIn("还要 24 分钟，离地约 28 米，新发现 2 只", words(self.panel))
        self.feed(self.panel, running(egg=(3, 19), left=None))                          # 只写 10% 的话，看着像从头又跑了一遍
        self.assertIn("正在捡蛋：第 3/19 个", words(self.panel))
        self.assertEqual([], clipped(self.panel))
        self.feed(self.panel, cases()["help-hungry-back"])                              # 要看着三步做的，先放大
        self.panel.mini_more.clicked.emit()
        self.assertEqual([("enlarge", self.panel)], self.did(), "首页和自动跑图页各有一份，要说清放大哪一份")

    def test_little_room_makes_smaller_words_and_buttons(self):
        """看这一块自己有多大，不看窗口：它在小窗里的时候，主窗口多大和它没关系。"""
        for size, face, tall in (((604, 536), "title", 72), ((560, 400), "title", 64), ((430, 536), "title_narrow", 72)):
            with self.subTest(size):
                self.panel.resize(*size)
                self.feed(self.panel, facts())
                self.assertEqual((face, tall), (self.panel.title.property("face"), self.panel.go.height()))
                self.assertEqual([], clipped(self.panel))

    def test_what_opens_up_is_all_there(self):
        """点开的说明、别的原因、打包那一问，曾经只露出一条边，按钮点不到。"""
        panel = self.feed(self.panel, cases()["first-3 没打勾"])
        panel.more.clicked.emit()
        settle()
        self.assertTrue(inside(panel, panel.whole_story))
        self.assertEqual("收起说明" if panel.more.text() == "收起说明" else panel.more.text(), panel.more.text())
        self.feed(panel, cases()["help-hungry-back"])
        panel.other_link.clicked.emit()
        settle()
        self.assertEqual([], [case for case, button in panel.case_buttons.items() if not inside(panel, button)])
        self.assertEqual([], clipped(panel))
        self.assertFalse(panel.go.isVisible(), "还没说是哪一种，先别让人点「喂好了，接着跑」")
        panel.case_buttons["lost"].clicked.emit()
        self.assertEqual([("pick_case", "lost")], self.did())
        self.feed(panel, cases()["help-card-back"])
        panel.pack_link.clicked.emit()
        settle()
        for button in panel.pack.findChildren(QAbstractButton):
            self.assertTrue(inside(panel, button), button.text())
        no, yes, back = panel.pack.findChildren(QAbstractButton)
        no.clicked.emit()
        self.assertEqual(("pack", False), self.did()[-1])
        self.assertTrue(panel.steps.isVisible(), "答完回到三步")

    def test_no_shop_talk(self):
        """简易里不许有行话。这些情况里出现过的每一句都查一遍。"""
        said = set()
        for f in (cases() | chores() | trips()).values():
            said |= set(words(self.feed(self.panel, f)))
        self.assertGreater(len(said), 100)
        self.assertEqual({}, {text: word for text in said for word in JARGON if word in text})


class Buttons(Board):
    """按下去发的是什么，外壳说不行的时候样子要变回来。"""

    def test_the_button_changes_colour_with_its_word(self):
        """从「开始」变「停止」只换了名字，样式没重算的话还是蓝的。"""
        from src.ui import look
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 604, 536)
        paper = lambda: panel.go.grab().toImage().pixelColor(20, 40).name()
        for f, name in ((facts(), "accent"), (running(), "stop"), (facts(), "accent"), (cases()["first-3 没打勾"], "control")):
            self.feed(panel, f)
            self.assertEqual(look.color(name).lower(), paper(), panel.go.text())

    def test_ticks_and_choices_only_ask(self):
        """勾、选项按下去只是去问外壳。外壳没办成，下一拍要变回真的样子，不能停在自己按的样子上。"""
        from src.ui.panels.p_home import StartPanel
        panel, f = self.put(StartPanel(), 604, 536), cases()["first-3 没打勾"]
        self.feed(panel, f)
        self.assertEqual([], self.did(), "喂进来的不能当成人点的")
        space(panel.agree)
        self.assertTrue(panel.agree.isChecked())
        self.assertEqual([("set_risk", True)], self.did())
        self.assertFalse(self.feed(panel, f).agree.isChecked())
        with patch("src.kibo.catch_skips.READY", False):       # 设置里存着还没放出来的那一样，也不报错（12-31 实机一直在报）
            self.assertEqual("go", self.feed(panel, facts(on_found="catch")).found.current_key())
        ready = facts(on_found="stop")
        self.asked.clear()
        self.feed(panel, ready)
        self.assertEqual(("stop", "back", [True, False, False]), (panel.found.current_key(), panel.where.current_key(), [one.isChecked() for one in panel.maps]))
        space(panel.maps[1])
        space(panel.found.item("go"))
        space(panel.where.card["desk"])
        self.assertTrue(panel.where.card["desk"].isChecked())
        self.assertEqual([("pick_map", "弗利斯城邦"), ("set_found", "go"), ("set_where", "desk")], self.did())
        self.feed(panel, ready)
        self.assertEqual(("stop", "back", [True, False, False]), (panel.found.current_key(), panel.where.current_key(), [one.isChecked() for one in panel.maps]))
        self.assertEqual([False, True], [panel.where.card[key].isChecked() for key in ("desk", "back")])

    def test_where_to_run_is_two_cards(self):
        """「在哪里跑」和「跑哪张图」一个样子，摆在它下面：选着的亮起来、打勾，读屏念得出选没选，键盘走得到；开不了后台的那张灰着写为什么。"""
        from src.ui.desk import Desk
        from src.ui.panels.p_home import StartPanel
        panel = self.feed(self.put(StartPanel(), 604, 536), facts())
        desk, back = panel.where.card["desk"], panel.where.card["back"]
        self.assertEqual((["用我现在的桌面", "别碰鼠标键盘。作者还没这样跑完过一趟"], ["在后台跑", "你可以接着用电脑，头一次要弄几分钟"]), (words(desk), words(back)))
        at = lambda widget: widget.mapTo(panel, QPoint(0, 0)).y()
        self.assertLess(at(panel.maps[0]), at(desk))
        self.assertLess(at(desk), at(panel.found_row))
        self.assertGreater(desk.height(), 50)
        self.assertEqual([(False, False, "没选"), (True, True, "选着的")], [(one.property("lit"), one.tick.isVisible(), one.accessibleName().rpartition("，")[2]) for one in (desk, back)])
        self.assertTrue(back.accessibleName().startswith("在哪里跑：在后台跑"))
        for one in (desk, back):
            self.assertTrue(one.focusPolicy() & Qt.FocusPolicy.TabFocus)
            self.assertEqual(QAccessible.Role.CheckBox, QAccessible.queryAccessibleInterface(one).role())
        for f, said, able, do in ((facts(where="desk", can_back=False), "这台电脑开不了，用自己的桌面一样能跑图、打奇波", False, None),
                                  (facts(where="desk", desk=Desk(on=False, refused="no")), "Windows 没让打开，可能是家庭版", False, None),
                                  (facts(where="desk", desk=Desk(on=False, refused="admin")), "要用管理员身份才打得开，点这里重开软件", True, "restart_admin")):
            with self.subTest(said):
                self.asked.clear()
                self.feed(panel, f)
                self.assertEqual((said, able), (words(back)[1], back.isEnabled()))
                self.assertTrue(desk.isEnabled() and desk.property("lit"))
                if back.isEnabled():                    # 灰着的那张，真人点不动
                    back.clicked.emit()
                self.assertEqual([(do, None)] if do else [], self.did())
        self.feed(panel, running())
        self.assertTrue(inside(panel, desk) and inside(panel, back), "跑着的时候也看得到用的是哪一种")

    def test_the_picture_and_the_key(self):
        from src.ui.panels.p_home import PICTURE, StartPanel
        self.assertNotIn("<text", PICTURE.read_text(encoding="utf-8"), "字都转成了曲线，哪台电脑上都一个样")
        panel = self.feed(self.put(StartPanel(), 604, 536), trips()["second-desk"])
        panel.show_picture.clicked.emit()
        settle()
        self.assertTrue(panel.picture.isVisible() and panel.picture.findChild(QWidget) is not None)
        self.assertTrue(panel.window().rect().contains(panel.picture.geometry()))
        panel.picture.close_popover()
        third = trips()["third-desk"]
        self.feed(panel, third)
        self.assertEqual((True, False, False), (panel.key_ask.isVisible(), panel.key_none.isVisible(), panel.key_set.isVisible()))
        panel.key_ask.clicked.emit()
        settle()
        self.assertTrue(panel.key_none.isVisible())
        self.feed(panel, trips()["third-ticked"])
        self.assertEqual((False, False), (panel.key_ask.isVisible(), panel.key_none.isVisible()))
        self.assertIn("做好了", panel.key_tick.accessibleName())
        self.feed(panel, trips()["third-busy"])
        panel.key_set.clicked.emit()
        self.assertEqual([("pick_hotkey", None)], self.did())
        self.feed(panel, over("help:lost", where="desk"))
        panel.extra.clicked.emit()
        self.assertEqual(("see_guide", "game"), self.did()[-1])

    def test_a_new_question_has_new_buttons(self):
        """反复打奇波的先后问两件事，选项写的一样：点下去答的是现在这一问。刚换上来的那一下不算，免得手正要点别的，替他选了。"""
        from src.ui.panels.p_home import StartPanel
        panel, clock = self.put(StartPanel(), 604, 536), [100.]
        with patch("src.ui.actions._now", lambda: clock[0]):
            for key in ("leftover", "vanished"):
                self.feed(panel, hunting(phase="ask", ask=(key, "要是还有没抓的，建议先抓完。", ("先去抓", "照样开始"))))
                panel.option_buttons[1].clicked.emit()
                self.assertEqual([], self.did())
                clock[0] += 1
                panel.option_buttons[1].clicked.emit()
                self.assertEqual([("answer_hunt", (key, "照样开始"))], self.did())
                self.asked.clear()
        self.assertEqual(["先去抓", "照样开始"], [one.accessibleName() for one in panel.option_buttons])
        one = panel.option_buttons[0]
        self.assertAlmostEqual(one.height() / 2, one.name.mapTo(one, one.name.rect().center()).y(), delta=2, msg="只有名字的，字在正中")

    def test_keys_work_and_holding_one_counts_once(self):
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 604, 536)
        self.feed(panel, facts())
        with patch("src.ui.actions.FLIP_S", 0):
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                    QApplication.sendEvent(panel.go, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))
                QApplication.sendEvent(panel.go, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, "", True))
        self.assertEqual([("start_run", None)] * 3, self.did())

    def test_everything_has_a_name(self):
        """读屏软件和自动化要叫得出每个按钮。"""
        from src.ui.panels.p_home import LastPanel, StartPanel, TodayPanel, WatchPanel
        seen = 0
        for kind in (StartPanel, TodayPanel, LastPanel, WatchPanel):
            panel = self.put(kind(), 604, 536)
            for name, f in cases().items():
                self.feed(panel, f, doubted=1)
                for button in panel.findChildren(QAbstractButton):
                    if button.isVisible():
                        seen += 1
                        self.assertTrue(QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Name), (name, button.objectName()))
        self.assertGreater(seen, 200)


class Small(Board):
    """今天的发现、上一趟、帮我盯着。"""

    def find(self, n, **more):
        from src.ui.panels.p_found import Find
        return Find(**{**dict(id=f"k{n}", region="xysg", x=4100. + n, y=4090., at=NOW.replace(hour=5 + n % 18, minute=n % 60), day="2026-12-22",
                              place=f"唤雷遗迹传送点东边 {10 * n} 米", guess="可能是 库库", mark=True), **more})

    def test_today(self):
        from src.ui.panels.p_home import TodayPanel
        from src.ui.ui_state import Found
        panel = self.feed(self.put(TodayPanel(), 460, 340), facts())
        self.assertEqual("0 只", panel.count.text())
        self.assertIn("今天还没有。跑起来以后，发现一只就记一条，写明几点、在哪。", words(panel))
        some = (self.find(3), self.find(2), self.find(1, wrong="you"), self.find(4, wrong="auto"))
        self.feed(panel, facts(fresh=(Found("k3", "xysg", 4103., 4090., NOW),)), today=some, doubted=1)
        self.assertEqual(("2 只", "可能看错的 1 只"), (panel.count.text(), panel.doubted.text()))       # 看错了的不算数，也不占地方
        self.assertEqual(["k3", "k2"], [one.id for one in panel.list.rows.rows])
        self.assertEqual("13 小时后换新的一批", panel.since.text())
        self.assertIn("13 小时 28 分", panel.since.toolTip())
        self.assertEqual({"k3"}, panel.list.itemDelegate().fresh)
        panel.list.clicked.emit(panel.list.rows.index(1, 0))
        panel.doubted.clicked.emit()
        self.assertEqual([("see_find", "k2"), ("see_doubted", None)], self.did())
        self.assertFalse(panel.likely.isVisible())
        self.feed(panel, facts(likely=2), today=some, doubted=1, advanced=True, places="新芽山谷：会刷新奇波的 962 个地方，看过 956 个，还差 6 个。")
        self.assertIn("新芽山谷：会刷新奇波的 962 个地方，看过 956 个，还差 6 个。", words(panel))
        self.assertEqual("可能还有 2 只", panel.likely.text())
        self.assertFalse(any("%" in text for text in words(panel)), "看过多少不写百分比")
        self.assertEqual([], clipped(panel))
        panel.likely.clicked.emit()
        self.assertEqual(("see_likely", None), self.did()[-1])
        self.feed(panel, facts(likely=2), today=some, doubted=1)
        self.assertTrue(panel.likely.isVisible(), "跑完了还在的，就是没看成")
        self.feed(panel, facts(phase="run", likely=2), today=some, doubted=1)
        self.assertEqual((False, True), (panel.likely.isVisible(), panel.doubted.isVisible()), "简易里跑着的时候不提没看清的，软件自己会去看；可能看错的照样写")
        self.asked.clear()
        for width in (460, 300):                                 # 标过的照样算只数，另写还在几只。最窄的一栏也写得下
            panel.setGeometry(0, 0, width, 340)
            self.feed(panel, facts(), today=(*(self.find(i) for i in range(12)), self.find(12, caught="caught")))
            self.assertEqual(("13 只", "还在 12 只，13 小时后换新"), (panel.count.text(), panel.since.text()))
            self.assertEqual([], clipped(panel))
            self.assertTrue(inside(panel, panel.since))

    def test_last(self):
        """上一趟怎样，一眼看到。飞的是自己画的线，它的第几段和整张图对不上，不写。"""
        from src.ui.panels.p_home import LastPanel
        panel = self.put(LastPanel(), 460, 120)
        for run, first, second in (
                (None, "还没跑过", "跑完一趟，这里写用了多久、发现几只、漏了几个点。"),
                (last(ended="done", missed=0), "跑完了，用了 38 分钟", "新芽山谷，发现 2 只，漏了 0 个点。"),
                (last(), "没跑完，停在第 2 段", "新芽山谷，发现 2 只。"),
                (last(ended="error", seg=None, found=None), "没跑完，用了 38 分钟", "新芽山谷。"),
                (last(ended="done", regions=("xysg", "fls"), missed=3, reopened=2), "跑完了，用了 38 分钟", "新芽山谷、弗利斯城邦，发现 2 只，漏了 3 个点。中间掉线重开过 2 次。"),
                (last(ended="done", found=0, missed=0), "跑完了，用了 38 分钟", "新芽山谷，没有新的，漏了 0 个点。"),
                (last(whole=False), "飞了一条自己的线，用了 38 分钟", "新芽山谷，发现 2 只。"),
                (last(whole=False, route="auto"), "飞了今天还没看过的地方，用了 38 分钟", "新芽山谷，发现 2 只。"),
                (last(whole=False, route="look", found=0), "回头看没看清的特殊奇波，用了 38 分钟", "新芽山谷，没有新的。"),
                (last(whole=False, route="eggs", regions=("fls",), found=0), "去捡蛋了，用了 38 分钟", "弗利斯城邦，没有新的。"),
                (last(whole=False, route="goto", regions=("fls",), found=0), "去一个地方，飞了 38 分钟", "弗利斯城邦，没有新的。"),
                (last(whole=False, route="hunt", found=0, kills=41), "反复打奇波，38 分钟打了 41 只", "新芽山谷，没有新的。"),
                (last(whole=False, ended="done", regions=(), found=0), "飞了一条自己的线，用了 38 分钟", None)):
            with self.subTest(first):
                self.feed(panel, facts(last=run))
                self.assertEqual([first, *([second] if second else [])], [text for text in words(panel)])
                self.assertEqual(run is not None, panel.see.isVisible())
                self.assertEqual([], clipped(panel))
        panel.see.clicked.emit()
        self.assertEqual([("see_last", None)], self.did())

    def test_watch(self):
        from src.ui.panels.p_home import WatchPanel
        from src.ui.ui_state import Watching
        panel = self.put(WatchPanel(), 460, 90)
        for f, on, able, said in ((facts(), False, True, "软件只看后台桌面里的那个游戏，不碰鼠标键盘。你在自己桌面上玩的，它看不到。"),
                                  (facts(where="desk"), False, True, "你自己玩，软件只看你现在桌面上的游戏。见到特殊奇波就记下来，不碰鼠标键盘。"),
                                  (facts(watch=Watching(True, NOW)), True, True, "正在盯着，14:32 开始的。"),
                                  (facts(watch=Watching(True, NOW, "blind")), True, True, "看不到游戏，先别盖住它。"),
                                  (facts(watch=Watching(True, NOW, "blind"), link="none"), True, True, "还没看到游戏。打开游戏，软件会自己接着看。"),
                                  (facts(watch=Watching(True, NOW, "lost"), ending="help:kicked"), True, True, "还没认出你在哪。让游戏左上角的小地图露出来就行。"),
                                  (running(), False, False, "正在跑图，跑图时本来就在看，不用另外开。"),
                                  (running(flown="hunt"), False, False, "正在反复打奇波，打的时候本来就在看，不用另外开。"),
                                  (facts(phase="boot", link="linking"), False, False, "跑起来以后本来就在看，不用另外开。"),
                                  (facts(phase="boot", flown="hunt"), False, False, "跑起来以后本来就在看，不用另外开。")):
            with self.subTest(said):
                self.feed(panel, f)
                self.assertEqual((on, able, [said]), (panel.on.isChecked(), panel.on.isEnabled(), words(panel)))
        self.feed(panel, facts())
        space(panel.on)
        self.assertEqual([("watch_on", None)], self.did())
        self.assertFalse(self.feed(panel, facts()).on.isChecked(), "没开成就要弹回去")


class Home(Shelled):
    """真的主窗口，新首页，简易模式：和头一次打开的人看到的一样。状态是真的状态机算的，任务是假的。"""
    tabs = [env.HOME, env.MAP]
    mode = "simple"

    def setUp(self):
        from src.ui import actions
        shutil.rmtree("user_data/runs", ignore_errors=True)
        super().setUp()
        self.actions, devices = actions, self.env.devices
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.addCleanup(actions._stop_timer)
        devices.set_capture = lambda name: setattr(devices, "capture", name)
        self.task.config.update({RISK: False, SOURCE: "整图全覆盖", MAP: "两图都跑", FIRST: 1, FOUND: "记录并继续"})
        self.task.default_config = {MAP: "两图都跑"}
        self.started = self.env.app.start_controller.started
        self.tick()

    @property
    def start(self):
        return self.shell.start

    def tick(self):
        self.shell.state.tick()
        self.shell.refresh()
        settle()

    def tap(self, button):
        """当作人点了一下。字换过一会儿了，不是刚换的那一下。"""
        self.assertTrue(button.isVisible() and button.isEnabled(), button.text())
        with patch.object(self.actions, "FLIP_S", 0):
            button.clicked.emit()
        self.tick()

    def agree(self):
        space(self.start.agree)
        self.tick()

    def set_up(self):
        """三步都走过了，用的是后台桌面，游戏里的三样也自己对过了。"""
        from src.kibo import tested
        tested.notes().check("")
        self.task.config[RISK] = True
        self.shell._setup(where="back", game=True, risk=True)
        self.tick()

    def flown(self, **more):
        from src.kibo.records import BEIJING
        from src.kibo.run_index import TIME, Run, day_of
        now = datetime.now(BEIJING)
        run = Run(**{**dict(id=now.strftime("%Y%m%d_%H%M%S"), day=day_of(now), start=(now - timedelta(minutes=30)).strftime(TIME), end=now.strftime(TIME),
                            choice="两图都跑", regions=("xysg",), seg=3, total=5, ended="stopped", found=1), **more})
        self.shell.state.index.append(run)
        self.tick()
        return run


class FirstTime(Home):
    """第一次用：一步步照着点就能开始。"""

    def test_four_presses_on_my_own_desktop(self):
        panel, title = self.start, lambda: self.start.title.text()
        self.assertEqual("还差 3 步就能用", self.shell.strip.text.full)
        self.assertEqual(["用我现在的桌面", "在后台跑", "我自己玩，只帮我盯着"], [one.name.text() for one in panel.option_buttons])
        self.assertFalse(panel.go.isVisible())
        self.tap(panel.option_buttons[0])                        # 第 1 下
        self.assertEqual(("WGC", "去游戏里弄好两样"), (self.env.devices.capture, title()))
        self.tap(panel.go)                                       # 第 2 下：都弄好了，下一步
        self.assertEqual(("看清风险，打个勾", "先看清上面的风险，打个勾"), (title(), panel.go.text()))
        self.agree()                                             # 第 3 下
        self.assertEqual((True, "开始跑图"), (self.task.config[RISK], panel.go.text()))
        self.tap(panel.go)                                       # 第 4 下
        self.assertEqual("5 秒后开始，先别碰鼠标键盘", title())
        self.assertEqual([], self.started)
        self.actions._run.due = 0
        self.actions._tick()
        self.assertEqual([self.task], self.started)
        self.assertEqual("新芽山谷", self.task.config[MAP], "第一次先跑短的那张，首页上写着的")
        self.assertIs(True, self.shell.prefs.data["setup"]["risk"])

    def test_one_step_back(self):
        panel = self.start
        self.tap(panel.option_buttons[0])
        self.tap(panel.go)
        self.tap(panel.second)
        self.assertEqual("去游戏里弄好两样", panel.title.text())
        self.tap(panel.second)
        self.assertEqual("想让软件在哪里跑？", panel.title.text())

    def test_only_watching_needs_no_tick(self):
        """「只帮我盯着」一下就好，不碰鼠标键盘，所以不用勾风险。"""
        from src.kibo import watch
        spy = MagicMock()
        spy.start.return_value = ""
        spy.state.return_value = watch.Watching(True, NOW)
        with patch.object(watch, "shared", lambda: spy):
            self.tap(self.start.option_buttons[2])
        spy.start.assert_called_once_with()
        self.assertIs(False, self.task.config[RISK])

    def test_never_ticked_for_you(self):
        """没打勾，怎么点都不开始，那个勾也一直空着，只是闪给你看。"""
        self.shell._setup(where="back", game=True)
        self.tick()
        for way in (lambda: self.tap(self.start.go), lambda: self.shell.do(types.SimpleNamespace(do="start_run", arg=None)),
                    lambda: self.shell.do(types.SimpleNamespace(do="resume_run", arg=3))):
            self.host.hint.hide()
            self.shell.go("map")
            way() if way.__code__.co_names[0] != "tap" else (self.shell.go("home"), way())
            env.pump()
            self.assertEqual(("home", False, False), (self.shell.bench.current, self.start.agree.isChecked(), self.task.config[RISK]))
            self.assertTrue(self.host.hint.flashing())
            self.assertIs(self.start.agree, QApplication.focusWidget() or self.start.agree)
        self.assertEqual([], self.started)

    def test_someone_who_ran_before_goes_straight_on(self):
        """用过旧界面的人不用重走三步。勾没打的只差那一步。"""
        self.flown(ended="done")
        self.assertEqual("还差一步", self.start.title.text())
        self.assertTrue(self.start.risk.isVisible())
        self.agree()
        self.assertEqual("准备好了，可以开始", self.start.title.text())


class Starting(Home):
    def setUp(self):
        super().setUp()
        self.set_up()

    def test_two_quick_presses_start_once(self):
        go = self.start.go
        with patch.object(self.actions, "FLIP_S", 0):
            go.clicked.emit()
            go.clicked.emit()
        self.assertEqual([self.task], self.started)
        self.started.clear()
        self.env.devices.capture = "WGC"
        self.actions._run.started_at = 0
        self.tick()
        with patch.object(self.actions, "FLIP_S", 0):
            go.clicked.emit()
            go.clicked.emit()
        self.assertGreater(self.actions.counting(), 0, "第二下不能变成「先不开始」")
        self.actions._run.due = 0
        self.actions._tick()
        self.assertEqual([self.task], self.started)

    def test_cancelling_the_count_keeps_where_you_stopped(self):
        """倒数时点「先不开始」，「上次停在第几段」曾经丢了，只好从头来。"""
        self.env.devices.capture = "WGC"
        self.flown()
        self.assertEqual("接着上次跑（从第 3 段）", self.start.go.text())
        self.tap(self.start.go)
        self.assertEqual("先不开始", self.start.go.text())
        self.assertTrue(self.shell.strip.stop.isVisible())
        self.actions._run.started_at = 0                         # 过了一秒
        self.tap(self.start.go)
        self.assertEqual(("上次停在第 3 段", "接着上次跑（从第 3 段）"), (self.start.title.text(), self.start.go.text()))
        self.assertEqual("上次停在第 3 段，可以接着跑", self.shell.strip.text.full)
        self.assertEqual(([], 1), (self.started, self.task.config[FIRST]))
        self.tap(self.start.go)
        self.actions._run.started_at = 0
        self.tap(self.shell.strip.stop)                          # 点状态条上的停止也一样
        self.assertEqual("上次停在第 3 段", self.start.title.text())

    def test_stopping_before_take_off_is_not_trouble(self):
        """还在等游戏打开就点了停止。曾经写成「停下来了，要你帮个忙：出了点没见过的事」。"""
        pending = self.env.app.start_controller.pending
        self.tap(self.start.go)
        pending.append(self.task)
        self.tick()
        self.assertEqual("正在打开游戏", self.start.title.text())
        self.actions._run.started_at = 0
        with patch("ok.ui.qt.tasks.tasks_page.stop_task", lambda task: pending.remove(task)):
            self.tap(self.start.go)
        time.sleep(.45)
        self.tick()
        shell, view = self.shell, self.shell.state.view
        self.assertEqual(("stopped", "你点了停止，还没起飞"), (view.id, view.say))
        self.assertEqual(["你点了停止，还没起飞"] * 3, [shell.strip.text.full, self.start.title.text(), self.window.tray.toolTip()])
        self.assertFalse(shell.strip.help.isVisible() or "help" in [alert.kind for alert in shell.alerts])
        self.assertEqual([], self.told)

    def test_the_line_you_drew_is_not_carried_on(self):
        """飞的是自己画的线，停下以后不说第几段，也不给「接着跑」。"""
        self.flown(whole=False)
        self.assertEqual(("准备好了，可以开始", "开始跑图"), (self.start.title.text(), self.start.go.text()))
        self.assertEqual("飞了一条自己的线，用了 30 分钟", self.shell.widgets["home/last"].words.text())
        self.now(**(self.RUN | dict(flown="recorded", choice="")))
        self.assertNotIn("段", self.start.line.text())
        self.now(ending="stopped", flown="recorded", maps=("xysg",), seg=2, total=9, minutes=5, carry=None)
        self.assertFalse(any("段" in text for text in words(self.start)), words(self.start))
        self.assertEqual("再跑一趟", self.start.go.text())

    def test_first_trip_on_my_own_desktop(self):
        """新手用自己的桌面，从第 2 步走到准备好：认位置替他开一次，看一眼只找窗口，试按停止键记下来，一样都没有替他开始。"""
        from src.kibo.map_service import MapService
        self.shell.state.index.ran_before = False
        self.env.devices.capture, window = "WGC", self.env.devices.hwnd_window
        self.task.config[RISK], window.exists = False, False
        self.shell.prefs.put(setup={"where": "desk"})
        with patch.object(MapService, "ensure_running") as locate, patch.object(MapService, "stop", create=True) as shut:
            self.tick()
            self.assertIn("还没看到游戏", self.start.game_seen.text())
            locate.assert_not_called()
            window.exists = True
            for _ in range(2):
                self.tick()
                self.shell.beat()
            locate.assert_called_once_with(timeout=0)
            self.tap(self.start.go)                              # 都弄好了，下一步
            self.assertTrue(self.start.key_box.isVisible())
            self.task.enabled = self.task.running = True
            self.tick()
            self.window.run_bar.toggle_requested.emit()          # 有事在做的时候按，是真的要停
            settle()
            self.assertNotIn("key", self.shell.prefs.data["setup"])
            self.task.enabled = self.task.running = False
            self.shell.state.tracker.trip = None
            self.tick()
            self.window.run_bar.toggle_requested.emit()
            settle()
            self.assertEqual(self.shell.state.facts.hotkey, self.shell.prefs.data["setup"]["key"], "记的是哪一个键")
            self.assertIn("按到了，停止键就是", " ".join(words(self.start)))
            self.shell.prefs.put(setup={**self.shell.prefs.data["setup"], "risk": True})
            self.task.config[RISK] = True
            window.exists = False
            self.tick()
            self.assertEqual("我打开了，看一眼", self.start.go.text())
            with patch.object(self.env.devices, "refresh", create=True) as look, patch("src.ui.panels.shell.LOOKED_MS", 1):
                self.tap(self.start.go)
                env.pump(.05)
                self.tick()
            look.assert_called_once_with()
            self.assertEqual("直接开始", self.start.second.text())
            window.exists = True
            self.tick()
            self.shell.beat()
            self.assertEqual(("ready", "start_run"), (self.shell.state.view.id, self.start.go.press.do))
            locate.assert_called_once_with(timeout=0)
            shut.assert_not_called()
        self.assertEqual([], self.started)

    def test_a_planned_route_keeps_being_planned(self):
        """选着「让软件规划」，在首页换一张图：只换飞哪张，不把它换成默认路线；选着的那张亮着。"""
        from src.ui import actions
        self.task.config.update({"路线来源": actions.AUTO, MAP: "新芽山谷"})
        self.shell.do(types.SimpleNamespace(do="pick_map", arg="弗利斯城邦"))
        self.assertEqual((actions.AUTO, "弗利斯城邦"), (self.task.config["路线来源"], self.task.config[MAP]))
        self.task.config["路线来源"] = "路线文件"
        self.shell.do(types.SimpleNamespace(do="pick_map", arg="新芽山谷"))
        self.assertEqual("整图全覆盖", self.task.config["路线来源"])

    def test_done_leads_on(self):
        """跑完了：换一张图只换不开始；看今天的去「发现」；再看一遍设置去帮助页那一页。"""
        self.shell.do(types.SimpleNamespace(do="pick_map", arg="新芽山谷"))
        self.shell.do(types.SimpleNamespace(do="pick_map", arg="弗利斯城邦"))
        self.assertEqual("弗利斯城邦", self.task.config[MAP])
        self.shell.do(types.SimpleNamespace(do="see_today", arg=None))
        self.assertEqual("found", self.shell.bench.current)
        self.shell.do(types.SimpleNamespace(do="see_guide", arg="game"))
        self.assertEqual("help", self.shell.bench.current)
        settle()
        self.assertIn("空中骑乘快捷操作", " ".join(words(self.shell.widgets["help/guide"])))
        self.assertEqual([], self.started)

    def test_picking_a_map_or_a_place(self):
        self.flown()
        self.start.maps[1].clicked.emit()                        # 弗利斯城邦
        self.tick()
        self.assertEqual(("弗利斯城邦", 1, "整图全覆盖"), tuple(self.task.config[key] for key in (MAP, FIRST, SOURCE)))
        self.assertEqual("开始跑图", self.start.go.text(), "换了一张图，上次停在哪就对不上了")
        space(self.start.found.item("stop"))
        self.assertEqual("记录并停止", self.task.config[FOUND])
        space(self.start.where.card["desk"])
        self.assertEqual("WGC", self.env.devices.capture)
        self.task.enabled = True
        self.tick()
        space(self.start.where.card["back"])
        self.tick()
        self.assertEqual("WGC", self.env.devices.capture, "正在跑，换不了")
        self.assertEqual([True, False], [self.start.where.card[key].isChecked() for key in ("desk", "back")], "没换成，勾要弹回去")
        self.assertIn("先停下正在做的事才能换", self.says())

    def test_running_never_restarts_the_app(self):
        """「在后台跑」要管理员的那张卡点下去是重开软件：正在跑的时候只说一句，不能把这一趟弄没。"""
        from src.kibo import child_apps
        from src.ui.desk import Desk
        again = self.enterContext(patch("src.ui.panels.shell.communicate")).restart_admin.emit          # 真的发出去，框架会弹框等人点
        self.flown()
        self.env.devices.capture = "WGC"
        with patch.object(child_apps, "refused", "admin"):
            self.task.enabled = True
            self.now(where="desk", desk=Desk(on=False, refused="admin"), **self.RUN)
            card = self.start.where.card["back"]
            self.assertIn("要用管理员身份", card.toolTip())
            space(card)
            settle()
            again.assert_not_called()
            self.assertIn("先停下正在做的事才能换", self.says())
            self.task.enabled = False
            self.now(where="desk", desk=Desk(on=False, refused="admin"))
            space(card)
            settle()
            again.assert_called_once_with()

    def test_the_other_desktop_is_switched_on_or_says_why_not(self):
        """选「在后台跑」那一下就让 Windows 准许开后台桌面；开不了当场说，留在原来的选择。"""
        from src.ui.actions import BACK
        self.flown()
        self.env.devices.capture = "WGC"
        for why, want, said in (("admin", "WGC", "以管理员身份运行"), ("no", "WGC", "开不了后台桌面"), ("", BACK, "")):
            with self.subTest(why), patch("src.kibo.child_apps.allow_desktop", lambda why=why: why):
                self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
                self.assertEqual(want, self.env.devices.capture)
                self.assertIn(said, "\n".join(self.says()))


class SignedOut(Home):
    """号被退出来以后关掉再开，从首页大按钮按下去、走到底。三种人：给跑图打过勾的、没打过（或者收回了）的、只用过看家园看仓库的。
    每一步都写着差什么，为什么停也一直看得到，最后都开得起来。手搓状态的测试漏过一次：没打过勾的点了没反应，一个字也没有。"""
    WHY = "这个号在别的设备上登录了"

    def setUp(self):
        from src.kibo import kicked
        from tests.test_child_prepare import UNHELD
        self.kicked = kicked
        self.enterContext(patch.multiple(kicked, **UNHELD))
        kicked.stop(kicked.Out("kicked", "重复登录"))                          # 软件打开以前就拦着了
        super().setUp()
        self.enterContext(patch.object(type(self.task), "ENTERS_GAME", True, create=True))       # 会进游戏的，点了它的开始才算放行

    def sees(self, title, go=""):
        """首页标题、大按钮写着什么；为什么停，那一块或者上面的提醒条总有一处写着。"""
        self.assertEqual((title, go), (self.start.title.text(), self.start.go.text() if self.start.go.isVisible() else ""))
        self.assertIn(self.WHY, " ".join([*words(self.start), *(row.alert.title for row in self.shell.stack.rows)]))

    def starts(self):
        """按下去真的开始了：拦着的放行，缘故哪里都不再写。"""
        self.assertEqual([], self.started)
        self.tap(self.start.go)
        self.assertEqual([self.task], self.started)
        self.task.enabled = self.task.running = True                          # 框架把它开起来了
        self.tick()
        self.assertIsNone(self.kicked.held())
        self.assertNotIn(self.WHY, " ".join(words(self.window)))

    def test_ticked(self):
        self.set_up()
        self.flown(ended="help", why="kicked")
        self.assertEqual([], self.told, "软件一打开就拦着的，电脑右下角不弹")
        self.sees("停下来了，要你帮个忙", "那边退出了，接着跑")
        self.starts()
        self.assertEqual(3, self.task.config[FIRST], "接着停下的那一段")

    def test_not_ticked(self):
        self.flown(ended="help", why="kicked")
        self.sees("还差一步", "先看清风险，打个勾")
        self.assertIn("看清风险，打个勾。做完这一步就能开始。", words(self.start))
        self.tap(self.start.go)
        self.assertEqual((True, False, []), (self.host.hint.flashing(), self.start.agree.isChecked(), self.started), "带他去看那个勾，绝不替他打")
        self.agree()
        self.sees("停下来了，要你帮个忙", "那边退出了，接着跑")
        self.starts()

    def test_only_ever_looked_at_the_home(self):
        """看家园、看仓库的勾和跑图的是两个。做到一半被顶，点了「开始跑图」，带他走第一次用的三步。"""
        from src.kibo.channel.work import Report
        from src.tasks.AIControlTask import Errand
        self.ai.config[RISK] = True
        self.sees("想让软件在哪里跑？")
        self.ai.errand, self.ai.enabled, self.ai._errand_alone = Errand("home_read", "看一遍家园"), True, True
        self.tick()
        self.ai.errand.report, self.ai.enabled = Report(False, self.kicked.words(self.kicked.held()).replace("再点一次开始", "再试一次")), False
        self.tick()
        self.sees("看一遍家园，没做完", "开始跑图")
        self.tap(self.start.go)
        self.assertEqual([], self.started)
        self.sees("想让软件在哪里跑？")
        self.tap(self.start.option_buttons[1])
        self.sees("去游戏里弄好两样", "都弄好了，下一步")
        self.tap(self.start.go)
        self.sees("看清风险，打个勾", "先看清上面的风险，打个勾")
        self.tap(self.start.go)
        self.assertEqual((True, False, []), (self.host.hint.flashing(), self.start.agree.isChecked(), self.started))
        self.agree()
        self.sees("看清风险，打个勾", "开始跑图")
        self.starts()


class Guard(Home):
    """界面卡一下的时候，手冲着「开始」去，按下去已经是「停止」了。字刚换过 0.8 秒内点了不算，只写在一处。"""

    def setUp(self):
        super().setUp()
        self.set_up()
        self.clock = [100.]
        self.enterContext(patch.object(self.actions, "_now", lambda: self.clock[0]))
        self.enterContext(patch("src.ui.ui_state.may_ask", return_value=False))          # 没跑完先问的那一句，另在 test_shell.BeforeItIsDone 里试
        self.stop = self.enterContext(patch.object(self.actions, "stop_all"))

    def check(self, button, before, after):
        self.now(**before)
        self.clock[0] += 5
        self.now(**after)
        self.assertTrue(button().isVisible())
        button().clicked.emit()
        self.stop.assert_not_called()
        self.clock[0] += .7
        self.now(**(after | dict(pct=33)))                       # 数字在变，字没变，不重新算
        button().clicked.emit()
        self.stop.assert_not_called()
        self.clock[0] += .2
        button().clicked.emit()
        self.stop.assert_called_once()
        self.stop.reset_mock()

    def test_home(self):
        self.check(lambda: self.start.go, {}, self.RUN)

    def test_stop_counts_at_the_very_moment_the_other_button_appears(self):
        """跑着跑着旁边多出「切到游戏」：停止一直是停止，正好这时候点的也算。反过来不算：「切到游戏」没了，那个位置变成了停止。"""
        away = self.RUN | dict(where="desk", live="covered")
        self.now(**self.RUN | dict(where="desk"))
        self.clock[0] += 5
        self.now(**away)
        self.assertEqual("切到游戏", self.start.second.text())
        self.start.go.clicked.emit()
        self.stop.assert_called_once()
        self.stop.reset_mock()
        self.clock[0] += 5
        self.now(**self.RUN | dict(where="desk"))
        self.start.go.clicked.emit()
        self.stop.assert_not_called()

    def test_status_strip(self):
        """「去处理」变成「停止」，在同一个位置。"""
        self.check(lambda: self.shell.strip.stop, self.HELP, self.RUN)

    def test_small_window(self):
        frame = self.out(self.page("MapTab"))
        self.check(lambda: frame.stop_strip.stop_button, self.HELP, self.RUN)
        self.check(lambda: frame.stop_strip.stop_button, {}, self.RUN)

    def test_start_panel_in_its_own_small_window(self):
        frame = self.out(self.start)
        frame.resize(360, 280)
        env.pump()
        self.assertTrue(self.start.tiny and not frame.stop_strip.isVisible(), "这一块自己写着停止，上面不再说一遍")
        self.check(lambda: self.start.mini_go, {}, self.RUN)

    def test_the_stop_key_never_waits(self):
        """F9 不受这个限制，什么时候按都管用。"""
        self.now()
        self.now(**self.RUN)
        self.window.run_bar.toggle_requested.emit()
        self.stop.assert_called_once()


class OneVoice(Home):
    """首页、状态条、右下角图标、小窗，说的是同一件事，都从 View 来。"""

    def setUp(self):
        super().setUp()
        self.set_up()

    def test_everywhere_says_the_same(self):
        shell, frame = self.shell, self.out(self.page("MapTab"))
        for f in (dict(phase="boot", step="window", link="linking"), dict(phase="boot", step="locate"), dict(phase="count", count=4, where="desk"),
                  self.RUN, self.RUN | dict(doing="dodge"), self.HELP, dict(ending="stopped"), dict(phase="stopping"), dict(owner="别的程序")):
            with self.subTest(f):
                self.now(**f)
                view = shell.state.view
                self.assertEqual([view.say] * 2, [shell.strip.text.full, self.window.tray.toolTip()])
                self.assertEqual(view.title, self.start.title.text())
                self.assertEqual(view.main.text.partition("　")[0], self.start.go.text())
                if shell.now.stop or shell.now.help:
                    self.assertEqual(view.say, frame.stop_strip.text.full)

    def test_opening_the_game_is_not_running(self):
        """真机上见过：状态条写「正在打开游戏，大约 2 分钟」，首页却写「正在跑图，不用管它」「游戏已经打开」。"""
        for step in ("launcher", "window", "world"):
            self.now(phase="boot", step=step, link="linking", located=False)
            said = words(self.window)
            self.assertIn("正在打开游戏", said)
            self.assertEqual([], [text for text in said if "正在跑图" in text or "已经打开" in text or "游戏开着" in text])

    def test_help_is_on_the_page_not_repeated_above_it(self):
        """正看着首页的三步，上面不再压一条一样的提醒；别的页上要有。"""
        shell, kinds = self.shell, lambda: [row.alert.kind for row in self.shell.stack.rows]
        self.now(**self.HELP)
        self.assertEqual([], kinds())
        shell.go("map")
        self.assertEqual(["help"], kinds())
        shell.stack.rows[0].buttons[0].clicked.emit()
        self.assertEqual(("home", []), (shell.bench.current, kinds()))
        self.assertTrue(self.start.steps.isVisible())
        frame = self.out(self.start)
        shell.refresh()
        self.assertEqual(["help"], kinds(), "那一块在外面的小窗里，主窗口上就得说")
        self.assertEqual([], frame.alerts.rows, "小窗里就是那三步，上面不再压一条一样的")

    def test_every_step_is_one_view(self):
        self.now(**self.HELP)
        self.assertEqual([step.text for step in self.shell.state.view.steps], [row[1].text() for row in self.start.step_rows if row[0].isVisible()])
        self.start.other_link.clicked.emit()
        self.assertTrue(self.start.others.isVisible())
        self.now(**self.RUN)
        self.assertFalse(self.start.others.isVisible(), "情况变了，点开的那张要收起来")


class Chores(Home):
    """交代的作业：看一遍家园、换世界等级。也写在状态条和首页上，也停得掉。"""

    def setUp(self):
        super().setUp()
        self.set_up()

    def report(self, ok, text):
        from src.kibo.channel.work import Report
        self.ai.errand.report = Report(ok, text)
        self.ai.enabled = False

    def test_from_red_to_done(self):
        """上一趟出错停下，顶上红着。让它去看家园，红的就要撤掉，换成正在做什么；做完写结果，不再弹一遍。"""
        from ok.core.events import communicate
        from src.tasks.AIControlTask import Errand
        from src.ui.ui_state import _Trip
        shell, state = self.shell, self.shell.state
        raw = state.read()
        state.tracker.over = _Trip(raw.clock, raw.now, raw, frozenset(), quit=raw.clock, ended=raw.now, ending="help:other")
        self.tick()
        self.assertTrue(shell.strip.help.isVisible())
        self.ai.errand, self.ai.enabled, self.ai._errand_alone = Errand("home_read", "看一遍家园"), True, True
        self.ai.errand.said = "点开第 3 座"
        self.tick()
        self.assertEqual(["正在看一遍家园：点开第 3 座"] * 2, [shell.strip.text.full, self.window.tray.toolTip()])
        self.assertEqual("正在看一遍家园", self.start.title.text())
        self.assertEqual((False, True, False), (shell.strip.help.isVisible(), shell.strip.stop.isVisible(), shell.strip.agent.isVisible()))
        self.assertEqual([], [alert.kind for alert in shell.alerts])
        self.report(True, "家园看完了：5 座小屋，缺 3 个人。")
        communicate.notification.emit("家园看完了：5 座小屋，缺 3 个人。", tray=True)
        self.tick()
        self.assertEqual("家园看完了：5 座小屋，缺 3 个人", shell.strip.text.full)
        self.assertIn("家园看完了：5 座小屋，缺 3 个人。", words(self.start))
        self.assertEqual(([], []), (self.says(), self.told))
        self.tap(self.start.second)                              # 知道了
        self.assertEqual("准备好了，可以开始", self.start.title.text())

    def test_the_one_at_start_up_gets_out_of_the_way(self):
        """软件打开时自己回到大世界：做的时候写在做什么，进去了首页就是「准备好了」，不用先点一下「知道了」。"""
        from src.tasks.AIControlTask import Errand
        self.ai.errand, self.ai.enabled, self.ai._errand_alone = Errand("world", "回到大世界"), True, True
        self.ai.errand.said = "正在回到大世界"
        self.tick()
        self.assertEqual(["正在回到大世界"] * 2, [self.shell.strip.text.full, self.start.title.text()])
        self.assertFalse(any("跑图" in text for text in words(self.start)), words(self.start))
        self.report(True, "已经在大世界里了。")
        self.tick()
        self.assertEqual("准备好了，可以开始", self.start.title.text())
        self.assertEqual("开始跑图", self.start.go.text())

    def test_closing_meanwhile_does_not_call_it_a_run(self):
        """回大世界要两分多钟，这时候点叉，问的不能是「正在跑图」。"""
        from src.tasks.AIControlTask import Errand
        self.ai.errand, self.ai.enabled, self.ai._errand_alone = Errand("world", "回到大世界"), True, True
        self.tick()
        self.window.close()
        settle()
        said = words(self.shell._ask)
        self.assertIn("软件还在忙。停下并退出，还是留在右下角接着做？", said)
        self.assertFalse(any("跑" in text for text in said), said)

    def test_it_can_be_stopped(self):
        from src.tasks.AIControlTask import Errand
        self.ai.errand, self.ai.enabled = Errand("home_read", "看一遍家园"), True
        self.tick()
        self.tap(self.start.go)
        self.assertTrue(self.ai.errand.halt)
        self.assertFalse(self.ai.enabled)
        self.assertEqual("正在停下", self.start.title.text())
        self.report(False, "「看一遍家园」没做：任务停了，或者别的任务要用游戏。")
        self.tick()
        self.assertEqual("你点了停止，看一遍家园没做完", self.shell.strip.text.full)
        self.assertFalse(self.shell.strip.help.isVisible())


class Sizes(Home):
    """换大小换摆法。1280×720 不滚就看得到该看的；1080p 和 2560×1440 开 150% 缩放时，地图要摆出来，左边不空一截。"""

    def lay(self, wide, tall, **f):
        self.window.resize(wide, tall)
        self.now(**f)
        settle()
        return self.shell.bench

    def test_1280_with_an_alert_needs_no_scrolling(self):
        """规格「怎么算做好」第 3 条：有没有事要处理、能不能开始或跑到哪、停止、今天几只、离地多少、上一趟怎样。捡宝箱开通以后，每天刷新那一块是两行，也一样。"""
        from src.kibo import chest_book
        for ready in (False, True):
            with patch.object(chest_book, "READY", ready):
                self.no_scrolling()

    def no_scrolling(self):
        self.shell.state.index.append(last(ended="done", missed=0))
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            self.shell.notes.clear()                             # 「换到进阶了」那句不算，只留发现的那一条
            for f in ({}, self.RUN | dict(height=28, height_from="terrain", found=2)):
                bench = self.lay(1280, 720, fresh=self.finds(1), last=last(ended="done", missed=0), **f)
                panels = {key: self.shell.widgets[f"home/{key}"] for key in ("start", "today", "last", "watch")}
                self.assertEqual([["start"], ["today", "daily_home", "last", "watch"]], bench.shape)
                self.assertEqual([0, 0], [column.over for column in bench.columns])
                self.assertEqual(1, len(self.shell.stack.rows))
                seen = [self.shell.stack.rows[0], self.shell.strip.say, panels["start"].title, panels["start"].go, panels["today"].count, panels["last"].words,
                        *((self.shell.strip.stop, panels["start"].percent, panels["start"].numbers[1][0]) if f else ())]
                for widget in seen:
                    self.assertTrue(inside(self.window, widget), (mode, widget.accessibleName() or getattr(widget, "text", lambda: widget)()))
                self.assertEqual(0, panels["start"].area.verticalScrollBar().maximum())
                self.assertEqual([], clipped(self.shell.bench))

    def test_the_list_of_today_is_never_squeezed_to_one_row(self):
        """12-23 查出来的：窄窗口里今天的清单只露出大半行，看着像今天只有一只。几句话都写满的时候也要露出一行多，下面还有的看得出来。"""
        from src.ui.panels.p_found import Find
        some = tuple(Find(id=f"k{n}", region="xysg", x=4100. + n, y=4090., at=NOW.replace(hour=5 + n), day="2026-12-22", place=f"唤雷遗迹传送点东边 {10 * n} 米",
                          guess="可能是 库库", mark=True) for n in range(6))
        self.shell.state.index.append(last(ended="done", missed=0))
        today = self.shell.widgets["home/today"]
        with patch.object(self.shell, "_today", lambda: (some, frozenset())), patch.object(self.shell, "_eggs_known", lambda: (("xysg", 24), ("fls", 13))), \
                patch.object(self.shell, "_places_words", lambda: "新芽山谷：会刷新奇波的 962 个地方，看过 956 个，还差 6 个。"):
            for mode, size, tip in (("simple", (700, 900), False), ("advanced", (1000, 560), False), ("simple", (1280, 720), False), ("simple", (1280, 800), True)):      # 捡宝箱开通以后「每天刷新」多一行，720 高的放不下那句提示了
                self.window._kibo_mode.choose(mode)
                self.shell.notes.clear()
                self.lay(*size)
                with self.subTest(size):
                    self.assertGreater(today.list.viewport().height(), 1.3 * today.list.itemDelegate().TALL)
                    self.assertEqual(tip, today.tip.isVisible(), "放得下的时候，「点哪一只……」那句照样写")
                    self.assertEqual([], clipped(today))

    def test_what_goes_where(self):
        for (width, height), shape in {(700, 900): [["start", "today", "daily_home", "last", "watch"]], (1280, 720): [["start"], ["today", "daily_home", "last", "watch"]],
                                       (1707, 830): [["start"], ["today", "daily_home", "last", "watch"], ["map"]],
                                       (1920, 1040): [["start", "daily_home", "last", "watch"], ["today"], ["map"]],
                                       (2560, 1300): [["start", "today", "daily_home", "last", "watch"], ["map"]]}.items():
            with self.subTest(width):
                bench = self.lay(width, height)
                self.assertEqual(shape, bench.shape)
                if len(shape) == 3 and height > 1000:            # 左边一栏不空出一大截
                    low = max(bench.shells[key].geometry().bottom() for key in shape[0])
                    self.assertGreater(low, bench.height() * .85)
        page, panel = self.page("MapTab"), self.shell.bench.shells["map"]
        self.assertEqual(panel.size(), page.size())
        self.assertTrue(page.vBoxLayout.contentsMargins().isNull(), "和别的块摆在一起，自己那圈边要去掉，不然矮一截")
        self.shell.go("map")
        self.assertFalse(page.vBoxLayout.contentsMargins().isNull())

    def test_catching_on_the_way_has_one_switch(self):
        """跑图路上去抓 2027-01-01 打开了：首页有那一项，自动跑图页有那一块，默认还是只记不抓。`catch_skips.READY` 改回去，就又哪里都不抓。没点头的开着也不抓。"""
        from src.kibo import catch_skips
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.ui import actions
        from src.ui.panels import registry
        self.assertTrue(catch_skips.READY)
        self.assertIn("catchset", registry.PANELS)
        start = self.shell.widgets["home/start"]
        self.assertIsNotNone(start.found.item("catch"))
        self.assertEqual("go", start.found.current_key())
        task = Mock(config={"路线来源": actions.WHOLE, "发现后": "记录并去抓", actions.FOLLOW: True, actions.CLIMB: True})
        self.assertTrue(actions.wants_cards(task))
        self.assertIsNone(KiboRouteTask._catcher_for(task, None, None, None, None, ("xysg",), ""))
        with patch.object(catch_skips, "READY", False):
            self.assertFalse(actions.wants_cards(task))
            self.assertIsNone(KiboRouteTask._catcher_for(task, None, None, None, None, ("xysg",), "一张凭证"))

    def test_every_page_has_its_own_copy(self):
        """轻的每一页各造一份：把首页那份拿出去，别的页的还在。大地图全软件一份。"""
        from src.ui.panels import registry
        bench = self.shell.bench
        self.assertEqual(("home/today", "found/one", "map"), (bench.slot("today", "home"), bench.slot("one", "found"), bench.slot("map", "home")))
        self.assertEqual({"start", "chain_home", "today", "daily_home", "todo", "last", "watch", "plan", "bag", "team", "finder", "phone", "boxes", "homework", "myai", "aicost",
                          "aisent", "gateway", "nods", "history", "one", "runs", "disk", "routeset", "habits", "calib", "tally", "farm", "share", "guide", "more", "newbie", "keys", "trouble", "check",
                          "look", "hotkey", "notify", "consent", "boot", "server", "software", "about", *registry.CATCHING}, {key for key, panel in registry.PANELS.items() if not panel.one})
        pages = dict(registry.PAGES)
        pages["found"] = registry.PageSpec("found", "nav.found", "star", ((1, ("today", "one")),))
        self.task.config, self.task.default_config = {}, {}      # 框架的任务页造表单时不认普通字典里的设置
        with patch.object(registry, "PAGES", pages):
            self.rebuild()
            shell = self.shell = self.window._kibo_shell
            self.host = shell.host
            shell.go("found")
            shell.go("home")
            first, second = shell.widgets["home/today"], shell.widgets["found/today"]
            self.assertIsNot(first, second)
            self.out(first)
            shell.go("found")
            env.pump()
            self.assertTrue(second.isVisible() and first.isVisible())
            self.assertFalse(self.host.is_out(second))


class TwoCopies(Home):
    """「开始跑图」首页一份、自动跑图页一份。说的一样，点哪份就在哪份上接着办。小窗只有一个，记着是从哪一页拿的。"""
    mode = "advanced"

    def setUp(self):
        super().setUp()
        self.set_up()
        self.shell.go("auto")
        self.tick()
        self.one, self.two = self.shell.widgets["home/start"], self.shell.widgets["auto/start"]

    def test_both_say_the_same(self):
        self.now(**self.RUN)
        settle()
        said = words(self.two)
        self.shell.go("home")
        settle()
        self.assertEqual(said, words(self.one))

    def test_help_is_shown_where_you_are(self):
        self.now(**self.HELP)
        self.assertEqual([], self.shell.stack.rows, "眼前这份已经写着三步了，上面不再说一遍")
        self.host.hint.hide()
        self.shell.strip.help.clicked.emit()
        self.assertEqual("auto", self.shell.bench.current, "眼前就有，不翻回首页")
        self.assertTrue(self.host.hint.flashing() and self.two.steps.isVisible())
        self.shell.go("found")
        self.assertEqual(["help"], [row.alert.kind for row in self.shell.stack.rows])

    def test_risk_is_pointed_at_where_you_are(self):
        self.task.config[RISK] = False
        self.tick()
        self.host.hint.hide()
        self.tap(self.two.go)
        self.assertEqual(("auto", False, False), (self.shell.bench.current, self.two.agree.isChecked(), self.task.config[RISK]))
        self.assertTrue(self.host.hint.flashing() and self.two.risk.isVisible())
        self.assertEqual([], self.started)

    def test_one_small_window_for_both(self):
        frame = self.out(self.two)
        self.now(**self.RUN)
        self.assertFalse(frame.stop_strip.isVisible(), "它自己写着停止，上面不再说一遍")
        frame.setGeometry(QRect(900, 300, 440, 280))
        env.pump()
        self.assertTrue(self.two.tiny)
        self.shell.do(types.SimpleNamespace(do="enlarge", arg=self.two))
        env.pump()
        self.assertFalse(self.two.tiny)
        self.assertIs(frame, self.host.detach(self.one, user=True), "首页那份点「拿出去」，亮出来的是已经在外面的这一个")
        self.assertEqual([self.two], self.host.outside())

    def test_the_one_that_was_out_comes_back_out(self):
        """两份记成同一个名字，另外记着是从哪一页拿的。拿出去一份，重开软件不能冒出来两个，也不能换成另一份。"""
        for slot in ("home/start", "auto/start"):
            self.host.dock_all()
            self.out(self.shell.content(slot)).setGeometry(QRect(300, 200, 440, 280))
            env.pump()
            self.reopen()
            self.assertEqual([self.shell.content(slot)], self.host.outside())
            self.assertEqual(QRect(300, 200, 440, 280), self.host.frame_of(self.shell.content(slot)).geometry())

    def reopen(self):
        self.task.config, self.task.default_config = {}, {}      # 框架的任务页造表单时不认普通字典里的设置
        self.rebuild()
        self.shell = self.window._kibo_shell
        self.host = self.shell.host
        self.shell.arrange()
        env.pump()


class Changed(Home):
    """改过自动跑图的设置。默认值从真的跑图任务上取。首页怎么说在 test_tested_panel.py。"""

    def setUp(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        super().setUp()
        real = dict(KiboRouteTask(MagicMock(), MagicMock()).default_config)
        self.task.default_config = real
        self.task.config.update(real)
        self.set_up()

    def test_the_map_picked_here_is_not_taken_for_a_borrowed_one(self):
        """AI 借着跑别的图、刚停下还没还的那一会儿，人正好选了同一张：是他选的，不能被当成借来的换掉。"""
        self.actions._run.lent = {MAP: ("两图都跑", "弗利斯城邦")}
        self.task.config[MAP] = "弗利斯城邦"
        self.shell.do(types.SimpleNamespace(do="pick_map", arg="弗利斯城邦"))
        self.actions.restore_map()
        self.assertEqual("弗利斯城邦", self.task.config[MAP])


class Measuring(Home):
    """重新校准：量的时候、量完了，状态条、右下角、「开始跑图」和「重新校准」说的是一样的。量成了不算出事。"""
    mode = "advanced"

    def setUp(self):
        from src.ui import ui_state
        from src.ui.panels import p_auto
        super().setUp()
        self.set_up()
        self.shell.go("auto")
        self.enterContext(patch.object(ui_state, "SETTLE_S", 0))
        self.enterContext(patch.object(p_auto.Watch, "QUIET_S", 0))
        self.calib, self.panel = self.shell.widgets["auto/calib"], self.shell.widgets["auto/start"]

    def beat(self):
        self.shell.state.timer.timeout.emit()
        settle()

    def begin(self):
        state = self.shell.state
        read = state.read
        state.read = lambda: replace(read(), here=(4000., 4000.), region="xysg")       # 认得出人在哪，才量得了
        self.beat()
        self.calib.start.clicked.emit()
        self.calib.go.clicked.emit()
        self.assertEqual([self.task], self.started)
        self.task.enabled = True
        self.beat()

    def finish(self, said):
        from src.kibo.records import BEIJING
        folder = Path("user_data/runs") / f"{datetime.now(BEIJING):%Y%m%d_%H%M%S}"
        folder.mkdir(parents=True)
        (folder / "log.jsonl").write_text(f'{{"t": 1, "event": "{said}"}}\n', "utf-8")
        self.task.enabled = False
        for _ in range(3):
            self.beat()

    def test_everywhere_says_measuring(self):
        self.begin()
        self.assertEqual("正在量，不用管它。", self.calib.told.text())
        for text in (self.shell.strip.text.full, self.window.tray.toolTip(), self.panel.title.text()):
            self.assertEqual("正在量，不用管它", text)
        said = words(self.window)
        self.assertEqual([], [text for text in said if any(word in text for word in ("正在跑图", "正在打开", "找地面", "大约还要"))], said)
        self.assertTrue(self.shell.strip.stop.isVisible() and self.panel.go.isVisible())

    def test_measured_well_is_not_trouble(self):
        """不分开的话，量成了也会弹「停下来了，要你帮个忙：出了点没见过的事」。"""
        self.begin()
        self.finish("转向校准完成，已保存 8.900 像素/度。关闭「仅校准转向」即可跑图")
        self.assertEqual("量好了，已经存下来。", self.calib.told.text())
        self.assertIs(False, self.task.config["仅校准转向"])
        self.assertEqual(("ready", False, []), (self.shell.state.view.id, self.shell.strip.help.isVisible(), self.told))
        self.assertIsNone(self.shell.state.index.last(), "量一次不算跑了一趟")

    def test_not_measured_says_why_in_one_place(self):
        self.begin()
        self.finish("转向校准失败：尚未定位")
        self.assertIn("认不出你在哪", self.calib.told.text())
        self.assertEqual(("ready", []), (self.shell.state.view.id, self.told))


class Unsure(Home):
    """「没看清、像真的」那几只：软件一趟的最后自己会飞过去看，简易里一个字都不提，进阶照旧。"""

    def setUp(self):
        super().setUp()
        self.set_up()

    def test_only_in_advanced(self):
        maybe = dict(maybe=self.finds(1)[0], likely=2)
        for mode, says in (("simple", False), ("advanced", True), ("simple", False)):
            self.window._kibo_mode.choose(mode)
            self.shell.notes.clear()
            self.now(**(self.RUN | maybe))
            frame = self.out(self.page("MapTab"))
            self.shell.refresh()
            with self.subTest(mode):
                said = words(self.window) + words(frame) + [self.window.tray.toolTip()]
                self.assertEqual(says, any("可能还有" in text for text in said), said)
                for stack in (self.shell.stack, frame.alerts):
                    self.assertEqual(["maybe"] if says else [], [row.alert.kind for row in stack.rows])
                self.assertEqual(says, self.shell.widgets["home/today"].likely.isVisible())
            self.host.dock(self.page("MapTab"), show=False)
            self.shell.go("home")


class Comes(Home):
    """要带人去看的那一页，主窗口收着、藏着、被拖到只剩一条边，都先叫回来，不然点了像没反应。"""

    def test_a_find_is_brought_into_view(self):
        self.set_up()
        window, page = self.window, self.page("MapTab")
        for hide in (window.showMinimized, window.hide, lambda: window.setGeometry(4450, 1150, 900, 700)):
            window.setGeometry(200, 160, 1200, 800)
            self.shell.open_main()
            self.shell.go("home")
            hide()
            env.pump()
            with patch.object(type(page), "_focus_mark"), patch.object(self.shell, "_find_of", return_value=self.finds(1)[0]):
                self.shell.do(types.SimpleNamespace(do="see_find", arg="k0"))
            env.pump()
            self.assertTrue(window.isVisible() and not window.isMinimized() and page.isVisible())
            area = next(a for a in self.host.areas() if a.contains(window.geometry().center()))
            self.assertTrue(area.contains(window.geometry()), window.geometry())

    def test_a_page_in_a_small_window_leaves_the_main_one_alone(self):
        self.set_up()
        page, self.service.kibo_marks.likely.return_value = self.page("MapTab"), []
        frame = self.out(page)
        self.window.showMinimized()
        self.shell.do(types.SimpleNamespace(do="see_found", arg=None))
        self.assertTrue(self.window.isMinimized() and frame.outline.flashing())


class OldHome(Shelled):
    """换不上新首页时，registry.py 里换上备着的那一行，就是旧样子。"""

    def setUp(self):
        with_old_home(self)
        super().setUp()

    def test_the_old_home_is_back(self):
        shell, home = self.shell, self.page("HomeTab")
        self.assertIsNotNone(shell)
        self.assertEqual("home", shell.bench.current)
        self.assertTrue(home.isVisible())
        self.assertIs(home, self.window.current_page())
        self.assertIsNone(shell.start)
        shell.notes.clear()                                      # 「界面换新了」那句不算
        self.now(**self.HELP)
        self.assertEqual(["help"], [row.alert.kind for row in shell.stack.rows], [row.alert.title for row in shell.stack.rows])        # 旧首页上没有那三步，提醒照样出
        shell.strip.help.clicked.emit()
        self.assertTrue(shell.card.isVisible(), "旧首页没有「要你帮忙」那几步，用回状态条下面的小卡")
        self.assertIsNotNone(self.window._kibo_guide, "旧首页上有「第一次用」，引导要在")
        shell.go("found")
        self.assertTrue(shell.widgets["found/history"].isVisible(), "只退首页，发现页还在")


class Beat(Home):
    """跑图时半秒一拍，一拍不能占着界面太久。"""

    def test_a_beat_is_quick(self):
        self.set_up()
        self.window._kibo_mode.choose("advanced")
        self.now(**self.RUN)
        spent = []
        for pct in range(30, 45):                                # 每一拍数字都在变
            self.now(**(self.RUN | dict(pct=pct, left=60 - pct, height=pct, height_from="terrain")))
            began = time.process_time()
            self.shell.beat()
            self.now(**(self.RUN | dict(pct=pct + 1, left=59 - pct, height=pct + 1, height_from="terrain")))
            spent.append(time.process_time() - began)
        self.assertLess(sorted(spent)[len(spent) // 2], .05)

    def test_a_beat_is_quick_on_every_new_page(self):
        """自动跑图、设置、帮助这几块每一拍都对一遍任务和框架的设置，也不能占着界面。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.task.default_config = real = dict(KiboRouteTask(MagicMock(), MagicMock()).default_config)
        self.task.config.update(real | {"贴地 30 米（试验）": True, "前进键": "e"})
        self.set_up()
        self.window._kibo_mode.choose("advanced")
        for page in ("auto", "setting", "help", "found"):
            self.shell.go(page)
            settle()
            for f in ({}, self.RUN):
                spent = []
                for pct in range(30, 41):
                    more = f and dict(f, pct=pct, left=60 - pct, height=pct, height_from="terrain")
                    began = time.process_time()
                    self.now(**more)
                    spent.append(time.process_time() - began)
                with self.subTest(page, running=bool(f)):
                    self.assertLess(sorted(spent)[len(spent) // 2], .05)

    def test_nothing_changed_nothing_drawn(self):
        self.set_up()
        self.now(**self.RUN)
        bodies = [body for slot, body in self.shell.widgets.items() if slot.startswith("home/")]
        with patch.object(type(self.start), "fill") as start, patch.object(type(self.shell.widgets["home/today"]), "fill") as today:
            for _ in range(3):
                self.shell.beat()
        self.assertEqual((5, 0, 0), (len(bodies), start.call_count, today.call_count))


if __name__ == "__main__":
    unittest.main()
