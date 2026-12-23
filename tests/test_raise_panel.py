"""配队养成页的四块：没资料、没看过、正在看、看了一半、没看清的各有样子；自己填的记得住；大字第一句就是今天刷什么；
三队看得懂；刷完一样勾一样，凌晨 4 点换新的；AI 说的能换上去也换得回来；关掉、换主题、拿出去都不崩。名字和数字全是编的。"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QLineEdit, QWidget
from ok.ui.qt.kit.inputs import ComboBox
from ok.ui.qt.kit.theme import Theme, theme
from tests import test_set_panel as base
from tests.test_set_panel import RISK, texts_in
from tests.test_ui_texts import JARGON
from src.kibo.battle import roster  # noqa: F401  下面那份样本用到造资料的工具，它会把仓库排到最前面，所以要用的先从临时目录里导进来
from src.kibo.growth import page  # noqa: F401
from tests import test_growth_page as sample

if env.BOX is not None:
    sys.path.insert(0, str(env.BOX))        # 换回来。不然后面导入的是仓库里那份，写的就是主人的 user_data 了

load_tests = env.own_process(__name__)
NOW = sample.NOW                            # 2026-12-22 17:00，上一次看是同一天 16:00


def specs() -> dict:
    """这一页的四块。登记表里有了就用登记表的，还没有就照回执里写的那几行。"""
    from src.ui.panels import p_raise as p, registry
    mine = (registry.PanelSpec("plan", "raise.plan", p.PlanPanel, min_w=480, min_h=330, grow=True),
            registry.PanelSpec("bag", "raise.bag", p.BagPanel, tall=150, label="move"),
            registry.PanelSpec("team", "raise.team", p.TeamPanel, min_h=180, grow=True),
            registry.PanelSpec("todo", "raise.todo", p.TodoPanel, tall=160))
    return {one.id: registry.PANELS.get(one.id, one) for one in mine}


class MadeUp:
    """编的资料：两份资料包、看过一次的、存下来的，都在临时目录里。"""
    write, growth, battle, seen = sample.Base.write, sample.Base.growth, sample.Base.battle, sample.Base.seen

    def make_up(self):
        from src.kibo.growth import mine, page
        from src.ui.panels import p_raise
        self.r, self.mines, self.at, self.beats = p_raise, mine, NOW, 1000.
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(mine, "PATH", self.root / "plan.json"))
        self.enterContext(patch.object(p_raise, "_now", lambda: self.at))
        self.enterContext(patch.object(p_raise, "_clock", lambda: self.beats))
        self.enterContext(patch.object(p_raise, "_ready", (float("-inf"), False)))
        self.enterContext(patch.object(p_raise, "_desk", None))
        self.packs = page.Packs(self.root / "packs", self.root / "now.json", self.root / "roster.json", self.root / "petbox.sqlite")

    def data(self, *wishes, seen=True, icons=True, **more):
        """两份资料、一次看过的，加上选好的几个。icons：认角色和材料用的小图也在。"""
        self.growth()
        self.battle()
        if icons:
            self.pictures()
        if seen:
            self.seen()
        self.keep(*wishes, **more)

    def pictures(self):
        """认角色和材料用的小图。这一页只看它在不在。"""
        next((self.root / "packs").iterdir()).joinpath("growth_icons.npz").write_bytes(b"x")

    def keep(self, *wishes, **more):
        self.mines.save(self.mines.Mine(wishes=[{"hero": key, "goal": goal, "own": own} for key, goal, own in wishes], **more))

    def stored(self):
        return self.mines.load()

    @property
    def desk(self):
        return self.r.desk()

    def settle(self):
        """等后台那一份算完。"""
        for _ in range(2000):
            if not self.desk.busy:
                env.pump()
                if not self.desk.busy:
                    return
            env.pump(.005)
        self.fail("一直没算完")


class Raise(MadeUp, base.Panels):
    """一块单独摆着，任务是假的。"""

    def setUp(self):
        super().setUp()
        from src.kibo.channel import work
        from src.ui import actions
        self.make_up()
        self.kinds = work
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        self.ai.errand, self.ai.asked = None, []
        self.ai.run_errand = self.run_errand
        self.ai.config[RISK] = True

    # ---- 假任务 ----
    def run_errand(self, name, **options):
        from src.tasks.AIControlTask import Errand
        self.kinds.check(name, options)                            # 作业名写错了当场报错，和真的一样
        if self.ai.config.get(RISK) is not True:
            return "risk"
        if self.ai.errand is not None and self.ai.errand.report is None:
            return "busy"
        self.ai.asked.append(name)
        self.ai.errand = Errand(name, self.kinds.KINDS[name].title, options)
        return ""

    def done(self, ok=True, text="看完了。"):
        self.ai.errand.report = self.kinds.Report(ok, text)

    # ---- 一块 ----
    def show(self, name, width=0, height=0):
        from src.ui.panels.bench import Panel
        if self.r._desk is None:
            self.r._desk = self.r.Desk(self.packs)
            self.addCleanup(self.settle)
        spec = specs()[name]
        width = width or spec.min_w
        self.frame = frame = Panel(spec, self.window)
        self.body = body = spec.make()
        frame.put(body)
        self.settle()
        for _ in range(2):
            frame.setGeometry(0, 0, width, height or max(frame.tall(width), spec.least() if spec.grow else 0))
            frame.show()
            env.pump()
        self.addCleanup(lambda: (frame.hide(), frame.deleteLater()))
        body.pressed.connect(self.shell.do)
        self.beat()
        return body

    def beat(self, **more):
        super().beat(**more)
        self.settle()

    def tap(self, button):
        """当作人点了一下：看得见、点得动才算。"""
        self.assertTrue(button.isVisible(), f"「{button.text()}」看不见")
        self.assertTrue(button.isEnabled(), f"「{button.text()}」点不动")
        button.clicked.emit()
        self.beat()

    def number(self, box, n):
        """在数字框里填一个数。"""
        self.assertTrue(box.isVisible())
        box.setValue(n)
        self.beat()

    def pick(self, combo, text):
        self.assertIn(text, [combo.itemText(i) for i in range(combo.count())])
        super().pick(combo, text)
        self.beat()

    def words(self, widget=None):
        """看得见的字，按钮上的也算。"""
        root = widget or self.body
        return "\n".join([*texts_in(root), *(one.text() for one in root.findChildren(QAbstractButton) if one.isVisibleTo(root) and one.text())])

    def says(self, *texts):
        for text in texts:
            self.assertIn(text, self.words())

    def silent(self, *texts):
        for text in texts:
            self.assertNotIn(text, self.words())

    def presses(self):
        return [(call.args[0].do, call.args[0].arg) for call in self.shell.do.call_args_list]


class SandboxTests(Raise):
    def test_nothing_comes_from_the_real_folder(self):
        """界面、任务、计算都得是临时目录里那份，不然会写到主人的 user_data 里去。"""
        for name in specs():
            self.show(name)
        real = [name for name, one in list(sys.modules.items()) if name.startswith("src.") and getattr(one, "__file__", None)
                and env.BOX.resolve() not in Path(one.__file__).resolve().parents]
        self.assertEqual([], real)


class BagTests(Raise):
    HOLE = {"阿扇": [{"kind": "角色", "name": "阿扇", "now": {"level": 4}}]}          # 第几阶、点亮几个没看清

    def test_no_data_on_this_computer(self):
        body = self.show("bag")
        self.says("这台电脑上没有养成用的游戏资料")
        self.assertEqual("再找一次", body.go.text())
        self.growth()
        self.tap(body.go)
        self.says("还没看过你的角色和背包")

    def test_starts_over_when_the_data_comes(self):
        """头一次开软件，包要展开十来秒。先翻到了这一页的，展开完自己变过来，不用他再点「再找一次」。"""
        self.show("bag")
        self.says("这台电脑上没有养成用的游戏资料")
        self.growth()
        self.battle()
        self.desk.data_came()
        self.settle()
        self.beat()
        self.says("还没看过你的角色和背包", "没有认角色和材料用的小图")
        self.pictures()                                                    # 旧的数据包里没有小图，新的那份刚换上
        self.desk.data_came()
        self.settle()
        self.beat()
        self.silent("没有认角色和材料用的小图")
        made = self.desk.made
        with patch.object(self.desk, "refresh") as refresh:
            self.desk.data_came()
            refresh.assert_not_called()                                    # 算好了的不动
            for got, times in ((made, 0), (type(made)(), 1)):              # 正算着的，算完一看还是「没有」才再来一次
                with self.subTest(times=times):
                    self.desk.busy = True
                    self.desk.data_came()
                    self.assertFalse(refresh.called)
                    self.desk._got(got)
                    self.assertEqual(times, refresh.call_count)
            self.desk._got(type(made)())
            self.assertEqual(1, refresh.call_count, "只为它多算一次")

    def test_a_pack_that_did_not_install_says_why_and_is_tried_again(self):
        """硬盘满了、文件被占着：说真正的缘故。腾出地方再点「再找一次」就行，不用重开软件。重装要十来秒，不能在界面线程里做。"""
        from src.kibo import data_pack
        for name in ("bag", "plan", "team"):
            shutil.rmtree(self.root / "packs", ignore_errors=True)
            self.packs, self.r._desk = type(self.packs)(self.root / "packs", self.root / "now.json", self.root / "roster.json", self.root / "petbox.sqlite"), None
            why, asked = ["硬盘满了，游戏数据展开要 84 MB。腾出地方以后再找一次，或者重开软件。"], []

            def again():
                asked.append(threading.current_thread() is threading.main_thread())
                self.growth()
                self.battle()
                self.pictures()
                why[0] = ""
                return True
            with self.subTest(name), patch.object(data_pack, "why", lambda: why[0]), patch.object(data_pack, "again", again):
                body = self.show(name)
                self.says("硬盘满了")
                self.silent("放好以后点一下")
                body.go.clicked.emit()
                self.assertFalse(body.go.isEnabled(), "正在找，别再点")
                self.says("正在找")
                self.settle()
                self.beat()
                self.assertEqual([False], asked)
                self.silent("硬盘满了", "正在找")
                self.assertTrue(body.go.isEnabled())

    def test_the_page_is_there_when_the_pack_did_not_install(self):
        """简易里没有资料就不出现这一页。可是没装成的时候要出现，不然没处看到缘故。"""
        from src.kibo import data_pack
        for why, there in (("", False), ("硬盘满了。", True)):
            with self.subTest(why), patch.object(data_pack, "why", lambda: why):
                self.assertIs(there, self.r.ready())
            self.beats += 60

    def test_pictures_that_arrive_while_it_is_working_are_noticed(self):
        """头一次开软件：算的时候在等数据包展开，算完小图也到了，不能还说没有。"""
        self.data(seen=False, icons=False)
        real = self.packs.work

        def slow(*args):
            self.pictures()
            return real(*args)
        with patch.object(self.packs, "work", slow):
            body = self.show("bag")
        self.silent("没有认角色和材料用的小图")
        self.assertTrue(body.go.isEnabled())

    def test_without_the_pictures_there_is_no_going_to_look(self):
        """这台电脑上没有认角色和材料用的小图：去了也认不出来。以前让他点、点完才说没有资料。"""
        self.data(seen=False, icons=False)
        body = self.show("bag")
        self.says("还没看过你的角色和背包", "没有认角色和材料用的小图", "自己填现在几级")
        self.assertFalse(body.go.isEnabled())
        self.seen()
        self.desk.refresh()
        self.settle()
        self.beat()
        self.assertFalse(body.go.isEnabled(), "看过的还能照常用，只是不能再去看")
        self.says("没有认角色和材料用的小图")

    def test_without_the_pictures_nobody_is_sent_there(self):
        """另外两块也不能叫人「先去看一遍」：带过去的那颗按钮是灰的。自己填过的，照样能配队。"""
        self.data(seen=False, icons=False)
        body = self.show("plan")
        self.says("直接选，自己填现在几级")
        self.silent("先去看一遍")
        self.assertFalse(body.go.isVisible())
        body = self.show("team", 640, 900)
        self.says("软件还不知道你有谁", "在「养成方案」里加上角色、填好几级，这里就能选关")
        self.assertFalse(body.go.isVisible() or body.finder.isVisible(), "没人可配，选了关也没用")
        self.keep(("1", "cap", {}), heroes={"1": {"level": [6, "2026-12-22 17:00:00"]}})
        self.r._desk = None
        body = self.show("team", 640, 900)
        self.says("要打什么？")
        self.assertTrue(body.finder.isVisible())

    def test_says_how_long_and_hands_off_before_anything_moves(self):
        self.data(seen=False)
        body = self.show("bag")
        self.says("还没看过你的角色和背包", "看过一遍，软件才知道你有谁")
        self.assertEqual("去游戏里看一遍", body.go.text())
        self.tap(body.go)
        self.says(f"大约 {round(self.kinds.KINDS['roster_read'].minutes)} 分钟", "只看，不升级、不用掉东西", "先别去碰游戏")
        self.silent("封你的号")
        self.assertTrue(body.no.hasFocus(), "按回车不会误点")
        self.assertEqual([], self.ai.asked, "还没点开始")
        self.tap(body.no)
        self.assertFalse(body.card.isVisible())
        self.assertTrue(body.go.hasFocus())
        self.tap(body.go)
        self.tap(body.yes)
        self.assertEqual(["roster_read"], self.ai.asked)
        self.assertFalse(body.card.isVisible() or body.go.isVisible())

    def test_risk_is_the_persons_own_tick(self):
        self.ai.config[RISK] = False
        self.data(seen=False)
        body = self.show("bag")
        self.tap(body.go)
        self.says("这个风险要你自己承担", "先看清上面的风险，打个勾", "「我同意过的事」里收回")
        self.assertIs(False, self.ai.config[RISK], "没人点，不能自己勾上")
        self.assertFalse(body.yes.isEnabled())
        self.flick(body.risk, True)
        self.assertIs(True, self.ai.config[RISK])
        self.beat()
        self.tap(body.yes)
        self.assertEqual(["roster_read"], self.ai.asked)

    def test_risk_taken_back_while_the_card_is_open(self):
        self.data(seen=False)
        body = self.show("bag")
        self.tap(body.go)
        self.ai.config[RISK] = False                               # 在「设置」里收回了
        body.yes.clicked.emit()
        self.beat()
        self.assertEqual([], self.ai.asked)
        self.assertFalse(body.yes.isEnabled())
        self.assertTrue(body.risk.isVisible())
        self.env.devices.capture = "WGC"                           # 用自己的桌面时，连倒数都不许开始
        body.yes.clicked.emit()
        self.beat()
        self.assertIsNone(self.desk.due)
        self.silent("还有 5 秒")

    def test_shows_where_it_is_and_stops(self):
        self.data()
        body = self.show("bag")
        self.tap(body.go)
        self.tap(body.yes)
        self.ai.errand.said = "看第 7 个角色的星赐"
        self.beats += 190
        self.beat()
        self.says("正在看你的角色和背包", "做到这一步：看第 7 个角色的星赐。已经 3 分钟")
        with patch.object(self.r.actions, "stop_all") as stop:
            with patch.object(self.r.actions, "FLIP_S", 1e9):
                self.tap(body.stop)
                stop.assert_not_called()                           # 「停止」刚冒出来，手还冲着「开始看」去
            self.tap(body.stop)
        stop.assert_called_once_with()
        self.ai.errand.halt = True
        self.beat()
        self.says("正在停下来")
        self.assertFalse(body.stop.isVisible())
        self.done(False, "你叫停了。")
        self.beat()
        self.says("今天 16:00 看过：1 个角色，2 种材料", "没看完：你叫停了。")

    def test_fresh_reading_is_taken_at_once(self):
        self.data(seen=False)
        body = self.show("bag")
        self.tap(body.go)
        self.tap(body.yes)
        self.at += timedelta(minutes=8)
        self.seen(at="2026-12-22 17:07:00")
        self.done()
        self.beat()
        self.says("今天 17:07 看过：1 个角色，2 种材料", "都看清楚了。")
        self.assertEqual("再看一遍", body.go.text())

    def test_old_and_half_read(self):
        self.data()
        self.seen(at="2026-12-18 09:00:00")
        self.show("bag")
        self.says("看过 4 天了，东西多半变了")
        self.seen(missing=["背包「养成」的第 3 个页签没翻到底"])
        self.beat()
        self.says("上次没看全：背包「养成」的第 3 个页签没翻到底。再看一遍就能补上。")

    def test_not_while_something_else_moves(self):
        self.data()
        body = self.show("bag")
        self.task.enabled = True
        self.beat()
        self.says("软件正忙着，停下以后再看。")
        self.assertFalse(body.go.isEnabled())
        self.task.enabled = False
        other = next(name for name, kind in self.kinds.KINDS.items() if name != "roster_read" and not kind.options)
        self.run_errand(other)
        self.beat()
        self.says(f"正在{self.kinds.KINDS[other].title}，等它做完再看。")
        self.done()
        self.beat()
        self.assertTrue(body.go.isEnabled())

    def test_software_is_still_starting(self):
        self.data()
        self.env.executor.onetime_tasks = []
        body = self.show("bag")
        self.assertFalse(body.go.isEnabled())
        self.says("软件还没准备好，过几秒再点。")

    def test_on_my_own_desktop_counts_down_first(self):
        self.env.devices.capture = "WGC"
        self.data(seen=False)
        body = self.show("bag")
        self.tap(body.go)
        self.says("点完有 5 秒，把手从鼠标键盘上拿开")
        self.tap(body.yes)
        self.says("还有 5 秒")
        self.beats += 3
        self.beat()
        self.says("还有 2 秒")
        self.tap(body.stop)
        self.beats += 2.5
        self.beat()
        self.assertEqual([], self.ai.asked, "停了就不能再自己开始")
        self.tap(body.go)
        self.tap(body.yes)
        self.beats += 5
        self.beat()
        self.assertEqual(["roster_read"], self.ai.asked)

    def test_walked_away_while_counting(self):
        """数着的时候翻到别的页去了，过一阵再翻回来，不能突然动起鼠标。"""
        self.env.devices.capture = "WGC"
        self.data(seen=False)
        body = self.show("bag")
        self.tap(body.go)
        self.tap(body.yes)
        self.frame.hide()
        self.beats += 60
        self.frame.show()
        self.beat()
        self.assertEqual([], self.ai.asked)
        self.assertTrue(body.go.isVisible())

    # ---- 没看清的 ----
    def test_filled_in_by_hand_is_remembered(self):
        self.data()
        self.seen(goals=self.HOLE)
        body = self.show("bag")
        self.says("「阿扇」第几阶、点亮了几个刻石没看清")
        self.tap(body.holes[0].do)
        self.says("「阿扇」现在什么样？", "填了就记住")
        self.assertTrue(body.fix.boxes["rank"].spin_box.hasFocus(), "光标先落在不知道的那一样上")
        self.number(body.fix.boxes["rank"], 2)
        self.number(body.fix.boxes["filled"], 3)
        self.tap(body.fix.yes)
        self.assertFalse(body.fix.isVisible())
        self.silent("没看清")
        self.assertEqual({"1": {"rank": [2, "2026-12-22 17:00:00"], "filled": [3, "2026-12-22 17:00:00"]}}, self.stored().heroes, "没改的不算自己填的")
        self.at += timedelta(hours=1)
        self.seen(goals=self.HOLE, at="2026-12-22 17:30:00")       # 又看了一遍，还是没看清
        self.beat()
        now = self.desk.made.sheet.seen.person("1").now
        self.assertEqual((4, 2, 3), (now["level"], now["rank"], now["filled"]), "下次看不会冲掉")

    def test_seen_differently_later_asks_whom_to_trust(self):
        self.data()
        self.mines.save(self.mines.Mine(heroes={"1": {"level": [6, "2026-12-22 15:00:00"]}}))
        body = self.show("bag")
        self.says("「阿扇」你填的是「6 级」，后来看到的是「4 级」")
        self.assertEqual(6, self.desk.made.sheet.seen.person("1").now["level"], "没问过，先听自己填的")
        self.tap(body.holes[0].other)                              # 还用我填的
        self.silent("后来看到的是")
        self.assertEqual({"1": {"level": [6, "2026-12-22 17:00:00"]}}, self.stored().heroes)
        self.mines.save(self.mines.Mine(heroes={"1": {"level": [6, "2026-12-22 15:00:00"]}}))
        self.r._desk = None
        body = self.show("bag")
        self.tap(body.holes[0].do)                                 # 用看到的
        self.assertEqual(({}, 4), (self.stored().heroes, self.desk.made.sheet.seen.person("1").now["level"]))

    def test_someone_it_could_not_name(self):
        self.data()
        self.seen(missing=["有个9 级的角色没算进去：名字没读清"])
        body = self.show("bag")
        self.says("有个 9 级的角色认不出是谁")
        self.tap(body.holes[0].do)
        self.assertEqual(["小旗", "灯灯"], [body.fix.who.itemText(i) for i in range(body.fix.who.count())], "看到过的不用再选")
        self.assertEqual(9, body.fix.boxes["level"].value(), "看清了几级的先填上")
        body.fix.who.setCurrentIndex(1)
        self.tap(body.fix.yes)
        self.silent("认不出是谁")
        self.assertEqual(9, self.desk.made.sheet.seen.person("3").now["level"])
        self.at += timedelta(days=1)                               # 下次看又认不出，可是升级了：不从头问，只问听谁的
        self.seen(at="2026-12-23 16:00:00", missing=["有个10 级的角色没算进去：名字没读清"])
        self.beat()
        self.silent("认不出是谁")
        self.says("「灯灯」你填的是「9 级」，后来看到的是「10 级」")
        self.tap(body.holes[0].do)
        self.silent("后来看到的是")
        self.assertEqual(10, self.desk.made.sheet.seen.person("3").now["level"])

    def test_everyone_is_known_but_one_more_is_not(self):
        """名单上的都看到过了，还多出来一个：没有可选的，就不摆出来让人对着空的框。"""
        self.data()
        self.seen(goals={name: [{"kind": "角色", "name": name, "now": {"level": 4, "rank": 1, "filled": []}}] for name in ("阿扇", "小旗", "灯灯")},
                  missing=["有个9 级的角色没算进去：名字没读清"])
        body = self.show("bag")
        self.assertFalse(any(one.isVisible() for one in body.holes))

    def test_materials_it_is_not_sure_about(self):
        self.data(("1", "next", {}))
        body = self.show("bag")
        self.says("1 样材料不知道你有多少：火尘")
        self.tap(body.holes[0].do)
        (key, box), = body.fix.boxes.items()
        self.assertEqual("不知道", box.spin_box.text())
        self.number(box, 30)
        self.tap(body.fix.yes)
        self.assertEqual([30, "2026-12-22 17:00:00"], self.stored().stock[key])
        self.silent("不知道你有多少")

    def test_pictures_to_check_against(self):
        """作业每一步都留了图。有图才给看，打开的就是那个文件夹。"""
        self.data()
        self.seen(goals=self.HOLE)
        with patch.object(self.kinds, "SHOTS", self.root / "shots"):
            body = self.show("bag")
            self.assertFalse(body.shots.isVisible())
            (self.root / "shots/roster_read").mkdir(parents=True)
            self.desk.redraw()
            with patch("ok.util.explorer.open_explorer_folder") as opened:
                self.tap(body.shots)
            opened.assert_called_once_with(str(self.root / "shots/roster_read"))

    def test_many_are_folded(self):
        people = {name: [{"kind": "角色", "name": name, "now": {}}] for name in ("阿扇", "小旗")}
        self.data()
        self.seen(goals=people, missing=["有个9 级的角色没算进去：名字没读清", "红石二：数量没读清，没算进去"])
        body = self.show("bag")
        self.assertEqual(3, sum(one.isVisible() for one in body.holes))
        self.assertEqual("还有 1 处", body.more.text())
        self.tap(body.more)
        self.assertEqual(4, sum(one.isVisible() for one in body.holes))

    def test_could_not_be_saved(self):
        self.data()
        self.seen(goals=self.HOLE)
        body = self.show("bag")
        self.tap(body.holes[0].do)
        self.number(body.fix.boxes["rank"], 2)
        with patch.object(self.mines, "save", side_effect=PermissionError):
            self.tap(body.fix.yes)
        self.says("刚才改的没存上")
        self.assertEqual(2, self.desk.made.sheet.seen.person("1").now["rank"], "这一次照样先用着")


class PlanTests(Raise):
    WIDE = 640, 900

    def plan(self, *wishes, **more):
        self.data(*wishes, **more)
        return self.show("plan", *self.WIDE)

    def test_never_looked(self):
        body = self.plan(seen=False)
        self.assertEqual("想练谁？", body.title.text())
        self.says("软件还没看过你有谁、有什么")
        self.tap(body.go)
        self.assertEqual([("see_block", "bag")], self.presses())
        self.pick(body.add, "小旗　没看到")                         # 不去看，直接选也行
        self.says("今天刷「数钱 一」1 次、「看书 一」1 次", "没看到「小旗」，先当刚拿到、1 级的算。", "没看到现在什么样，先当刚拿到")

    def test_no_data_on_this_computer(self):
        body = self.show("plan")
        self.says("算不出刷什么")
        self.growth()
        self.tap(body.go)
        self.assertEqual("想练谁？", body.title.text())

    def test_pick_someone_and_it_says_what_to_do_today(self):
        body = self.plan()
        self.assertEqual("想练谁？", body.title.text())
        self.assertEqual(["阿扇　4 级", "小旗　没看到", "灯灯　没看到"], [body.add.itemText(i) for i in range(body.add.count())])
        self.pick(body.add, "阿扇　4 级")
        self.assertEqual([{"hero": "1", "goal": "cap", "own": {}}], self.stored().wishes, "先给一个现成的目标，不让人对着空的发愣")
        self.assertEqual("今天刷「看书 一」1 次", body.title.text())
        self.says("一共 30 体力，今天能用 240。刷完今天的就够了。")
        self.assertEqual(-1, body.add.currentIndex(), "加完回到「加一个角色」")
        self.tap(body.swap)
        self.assertFalse(body.wishes["1"].isVisible() or body.add.isVisible(), "选好了就收起来")
        self.says("「阿扇」等级 4→5")

    def test_headline_and_the_list_are_one_thing(self):
        """大字、表、首页上那一小块，说的是同一份。"""
        body = self.plan(("1", "full", {}))
        rows = self.desk.rows()
        self.assertEqual("今天刷「大蛇 一」1 次、「看书 一」2 次、「石像 一」1 次，一共 5 样", body.title.text())
        self.assertEqual([("每周·大蛇 一", 1), ("日常·看书 一", 2), ("首领·石像 一", 1)], [(row["name"], row["times"]) for row in rows[:3]])
        self.says(f"一共 {sum(row['times'] * row['stamina'] for row in rows)} 体力，今天能用 240。", "大约 2 天够")
        for i in range(len(rows)):
            self.desk.tick(i, True)
        self.beat()
        self.assertEqual("今天的刷完了", body.title.text())
        self.says("明天凌晨 4 点换成新的一天，接着刷。")

    def test_goals_are_ready_made(self):
        body = self.plan(("1", "cap", {}))
        self.tap(body.swap)
        wish = body.wishes["1"]
        self.assertEqual(["升到等级上限（5 级）", "再升一阶（石阶 2）"], [wish.goal.itemText(i) for i in range(2)])
        self.assertTrue(wish.goal.itemText(2).startswith("主力技能点满（"))
        self.assertEqual(["全部拉满（等级、石阶、刻石）", "自己填"], [wish.goal.itemText(i) for i in (3, 4)])
        self.pick(wish.goal, "再升一阶（石阶 2）")
        self.assertEqual("next", self.stored().wishes[0]["goal"])
        self.says("「石像 二」1 次")
        self.assertFalse(wish.level.isVisible())
        self.pick(wish.goal, "自己填")
        self.assertEqual(({"level": 10}, 10), (self.stored().wishes[0]["own"], wish.level.value()), "先填比现在高 10 级，最高也就 10 级")
        self.assertEqual((10, 3), (wish.level.spin_box.maximum(), wish.rank.spin_box.maximum()), "填不出游戏里没有的")
        self.number(wish.level, 6)
        self.number(wish.rank, 2)
        self.assertEqual({"level": 6, "rank": 2}, self.stored().wishes[0]["own"])

    def test_a_goal_already_reached(self):
        self.data(("1", "cap", {}))
        self.seen(goals={"阿扇": [{"kind": "角色", "name": "阿扇", "now": {"level": 5, "rank": 1, "filled": []}}]}, stock={})
        self.at -= timedelta(minutes=1)
        body = self.show("plan", *self.WIDE)
        self.tap(body.swap)
        combo = body.wishes["1"].goal
        self.pick(combo, combo.itemText(0))
        self.assertIn("已经到了" if self.desk.made.choices["1"][0].done else "升到等级上限", combo.itemText(0))
        if self.desk.made.choices["1"][0].done:
            self.assertEqual("都练到了，不用刷", body.title.text())

    def test_several_people(self):
        body = self.plan(("1", "full", {}), ("2", "full", {}))
        self.assertIn("照你排的先后，先紧着「阿扇」要的刷。", self.words())
        self.tap(body.swap)
        first, second = body.wishes["1"], body.wishes["2"]
        self.assertFalse(first.up.isVisible())
        self.assertEqual("先练「小旗」", second.up.accessibleName())
        self.tap(second.up)
        self.assertEqual(["2", "1"], [wish["hero"] for wish in self.stored().wishes])
        self.assertLess(second.y(), first.y())
        self.says("先紧着「小旗」要的刷")
        self.tap(first.out)
        self.assertEqual(["2"], [wish["hero"] for wish in self.stored().wishes])
        self.assertIn("阿扇　4 级", [body.add.itemText(i) for i in range(body.add.count())], "拿掉的还能再加回来")
        self.tap(second.out)
        self.assertEqual("想练谁？", body.title.text())
        self.assertEqual(([], {}), (self.stored().wishes, self.stored().today))

    def test_the_pet_along_with_it(self):
        body = self.plan(("1", "own", {"level": 9}))
        self.tap(body.swap)
        wish = body.wishes["1"]
        self.assertEqual("带着的奇波「风团子」也练到一样高", wish.kibo.text())
        self.assertFalse(wish.gears.isVisible(), "没看到装备就不问")
        self.flick(wish.kibo, True)
        self.beat()
        self.assertIs(True, self.stored().wishes[0]["kibo"])
        self.assertTrue(any(goal["kind"] == "kibo" for goal in self.desk.made.sheet.plan["goals"]))

    def test_pets_and_factors(self):
        self.plan(("1", "own", {"level": 9}))
        self.says("「阿扇」带哪只奇波", "现在带着「风团子」，3 级。比要练到的低 6 级。", "正是游戏推荐的。",
                  "给「风团子」最好是「卓越」这一档的：勇气。退一步，「优良」的也行。", "照搬游戏自己的推荐，没有另外比过伤害。")

    def test_table_shows_what_is_missing_first(self):
        body = self.plan(("1", "next", {}))
        said = lambda: [body.table.rows.said(row) for row in body.table.rows.rows]
        self.assertEqual("材料，要，有，差，去哪刷，刷几次，体力", said()[0])
        self.assertIn("红石二，差 1，要 1，有 0　首领·石像 二，1 次，30 体力", said())
        self.assertIn("火尘，差 12，要 12，有多少不知道　刷「主线 1-1」顺带就有", said())
        self.assertFalse(any("铜板" in line for line in said()), "够了的先收着")
        self.assertEqual("另外 1 样已经够了", body.rest.text())
        self.tap(body.rest)
        self.assertIn("铜板，够了，要 1680，有 10000000", [line.replace("1000 万", "10000000") for line in said()])
        self.assertEqual(sum(row.stamina for row in self.desk.made.sheet.rows), self.desk.made.sheet.plan["stamina"])

    def test_narrow_table_says_the_same(self):
        body = self.plan(("1", "next", {}))
        wide = [body.table.rows.said(row) for row in body.table.rows.rows if not isinstance(row, tuple)]
        self.frame.setGeometry(0, 0, 480, 900)
        self.beat()
        self.assertFalse(body.table.cells.wide)
        self.assertEqual(wide, [body.table.rows.said(row) for row in body.table.rows.rows])
        self.assertEqual(body.table.height(), 2 + sum(body.table.cells.sizeHint(None, body.table.rows.index(i, 0)).height() for i in range(len(wide))), "自己不滚")

    def test_wrong_number_in_the_table_is_fixed_right_there(self):
        body = self.plan(("1", "next", {}))
        body.table.pressed_row.emit(next(row for row in self.desk.made.sheet.rows if row.name == "红石二"))
        self.beat()
        self.assertTrue(body.fix.isVisible())
        (key, box), = body.fix.boxes.items()
        self.number(box, 5)
        self.tap(body.fix.yes)
        self.assertEqual(5, self.stored().stock[key][0])
        self.silent("「石像 二」")
        body.table.pressed_row.emit(next(row for row in self.desk.made.sheet.rows if row.name == "红石二"))
        self.tap(body.fix.game)                                    # 都用看到的
        self.assertEqual({}, self.stored().stock)
        self.says("「石像 二」1 次")

    def test_experience_is_asked_book_by_book(self):
        body = self.plan(("1", "cap", {}))
        body.table.pressed_row.emit(next(row for row in self.desk.made.sheet.rows if row.key.startswith("exp:")))
        self.beat()
        self.assertIn("小书", self.words(body.fix))
        self.assertIn("大书", self.words(body.fix))

    def test_what_is_guessed_is_said_and_can_be_changed(self):
        body = self.plan(("1", "full", {}))
        guess = body.guess
        self.says("这几样是先估的，改准了算得更准", "有 1 样材料不知道你有多少，先当一个都没有：火尘。", "每天按 240 体力排，是一天自己回的量。",
                  "最高只排到 20 级的副本，是照你等级最高的角色估的。")
        self.assertFalse(guess.per_day.isVisible())
        self.tap(guess.change)
        self.assertTrue(guess.per_day.spin_box.hasFocus())
        self.number(guess.per_day, 60)
        self.assertEqual({"per_day": 60}, self.stored().set)
        self.says("今天能用 60。")
        self.silent("每天按 240 体力排")
        self.number(guess.spare, 30)
        self.says("今天能用 30。")
        self.pick(guess.reach, "都打得过")
        self.assertEqual(self.r.today.MANY, self.stored().set["reach"])
        self.silent("最高只排到")
        self.pick(guess.reach, "60 级")
        self.pick(guess.reach, guess.reach.itemText(0))
        self.assertNotIn("reach", self.stored().set)
        self.number(guess.player, 10)
        self.assertEqual((10, "升到等级上限（8 级）"), (self.stored().set["player"], self.goal_word("cap")))
        self.number(guess.player, 0)
        self.assertNotIn("player", self.stored().set)
        self.flick(guess.crisis, True)
        self.assertIs(True, self.stored().set["crisis"])
        self.at += timedelta(days=1)
        self.beat()
        self.says("今天能用 60。")                                  # 「今天还能用多少」只管那一天
        self.assertEqual(0, guess.spare.value())
        self.tap(guess.fill)
        self.assertTrue(body.fix.isVisible())

    def goal_word(self, id):
        return next(self.r.goal_words(one, self.desk.made) for one in self.desk.made.choices["1"] if one.id == id)

    def test_dropped_while_being_corrected(self):
        """正改着他现在几级，又点了「不练他了」：那张卡跟着收，不留一张点了会出错的。"""
        body = self.plan(("1", "next", {}), ("2", "cap", {}))
        self.tap(body.swap)
        self.tap(body.wishes["1"].fix)
        self.assertTrue(body.fix.isVisible())
        self.tap(body.wishes["1"].out)
        self.assertFalse(body.fix.isVisible())
        self.tap(body.wishes["2"].fix)
        self.tap(body.fix.no)
        self.assertFalse(body.fix.isVisible())

    def test_says_how_much_is_left_after_some_are_done(self):
        body = self.plan(("1", "next", {}))
        self.says("一共 90 体力，今天能用 240。刷完今天的就够了。")
        self.desk.tick(0, True)
        self.beat()
        self.says("还要 60 体力。刷完剩下的就够了。")
        self.assertEqual("今天还要刷「石像 二」1 次、「主线 1-1」1 次", body.title.text())

    def test_bad_luck_and_very_long_plans(self):
        body = self.plan(("1", "full", {}))
        self.says("照这样刷，大约 2 天够。")
        self.desk.made.sheet.plan["unlucky"]["days"] = 5
        body.draw()
        self.says("照这样刷，大约 2 天够；手气差一些要 5 天。")
        self.desk.made.sheet.plan["days"] = 1000                   # 算的那边最多数到一千天
        body.draw()
        self.says("照这样刷，要 1000 天以上。")

    def test_the_rest_waits_for_tomorrow(self):
        """今天的勾掉一半，剩下的就算一天装得下，也不能说刷完今天的就够了：后面还排着。"""
        self.plan(("1", "full", {}), set={"per_day": 160})
        self.assertGreater(self.desk.made.sheet.plan["days"], 1)
        while [row for row in self.desk.rows() if not row["done"]][1:]:
            self.desk.tick(next(i for i, row in enumerate(self.desk.rows()) if not row["done"]), True)
            self.beat()
            self.silent("就够了")

    def test_numbers_that_cannot_be(self):
        body = self.plan(("1", "next", {}))
        self.tap(body.swap)
        self.tap(body.wishes["1"].fix)
        self.number(body.fix.boxes["level"], 2)
        self.number(body.fix.boxes["rank"], 3)
        self.tap(body.fix.yes)
        self.says("填的几样对不上，先改一下才算得出来", "阿扇")
        self.assertFalse(body.table.isVisible() or body.home.isVisible() or body.swap.isVisible())
        self.assertTrue(body.wishes["1"].fix.isVisible(), "改的地方就在下面")
        self.tap(body.wishes["1"].fix)
        self.tap(body.fix.game)
        self.says("今天刷")

    def test_how_it_was_worked_out(self):
        body = self.plan(("1", "next", {}))
        self.assertEqual([], body.told, "没点开就不造，练满的那种有上百行")
        self.tap(body.how)
        self.says("从现在练到那一步，每一步要什么", "这些副本打一次给多少")
        self.assertEqual("收起来", body.how.text())
        self.desk.mine.wishes[0]["goal"] = "cap"                   # 换了目标，开着的也跟着换，多出来的几段收掉
        self.desk.change()
        self.beat()
        steps = self.desk.made.sheet.steps
        self.assertEqual([title for title, _lines in steps], [one.text() for one in body.told[::2] if one.isVisible()])
        self.assertEqual(["\n".join(lines) for _title, lines in steps], [one.text() for one in body.told[1::2] if one.isVisible()])
        self.tap(body.how)
        self.assertFalse(body.steps.isVisible())

    def test_put_on_the_front_page(self):
        body = self.plan(("1", "next", {}))
        self.assertFalse(self.r.at_home())
        self.tap(body.home)
        self.assertTrue(self.stored().home and self.r.at_home())
        self.says("记到首页了")
        self.tap(body.see_home)
        self.tap(body.drop)
        self.assertFalse(self.stored().home)
        self.assertEqual([("todo_home", True), ("see_block", "todo"), ("todo_home", False)], self.presses())

    def test_the_calculation_breaks(self):
        body = self.plan(("1", "next", {}))
        before = body.title.text()
        with patch.object(self.packs, "work", side_effect=RuntimeError), self.assertLogs("src.ui.panels.p_raise", "ERROR"):
            self.desk.change()
            self.settle()
        self.says("刚才没算成，是软件里头出的错。", before)
        self.desk.change()
        self.beat()
        self.silent("刚才没算成")

    def test_breaks_on_the_very_first_try(self):
        self.data(("1", "next", {}))
        with patch.object(self.packs, "work", side_effect=RuntimeError), self.assertLogs("src.ui.panels.p_raise", "ERROR"):
            for name in specs():
                self.show(name)
                self.assertTrue("刚才没算成" in self.words() or name == "todo", name)
                self.silent("没有养成用的游戏资料")

    def test_someone_who_is_not_in_the_new_data(self):
        """换了新版本的资料，以前选的那个没有了，别的照常。"""
        body = self.plan(("999", "cap", {}), ("1", "cap", {}))
        self.assertEqual("今天刷「看书 一」1 次", body.title.text())
        self.keep(("999", "cap", {}))
        self.r._desk = None
        self.assertEqual("想练谁？", self.show("plan", *self.WIDE).title.text())


class TeamTests(Raise):
    WIDE = 560, 1100

    def crowd(self, *wishes, levels=(60, 60, 60, 60, 60, 60), **more):
        """配队那边知道的六个人，各几级。"""
        self.data(*wishes, **more)
        self.seen(goals={})
        self.write("roster.json", {"characters": [{"id": i, "level": n} for i, n in enumerate(levels, 1)], "kibo": None})

    def team(self, *wishes, **more):
        self.crowd(*wishes, **more)
        return self.show("team", *self.WIDE)

    def fights(self):
        return [one.name for one in self.body.found.rows.rows]

    def cards(self):
        return [one for one in self.body.cards if one.isVisible()]

    def test_no_data_on_this_computer(self):
        self.growth()
        body = self.show("team", *self.WIDE)
        self.says("没有战斗用的游戏资料，配不了队")
        self.battle()
        self.tap(body.go)
        self.says("软件还不知道你有谁")

    def test_nobody_known_yet(self):
        self.data(seen=False)
        body = self.show("team", *self.WIDE)
        self.says("软件还不知道你有谁", "先去游戏里看一遍")
        self.assertFalse(body.finder.isVisible(), "选了也没人可配")
        self.tap(body.go)
        self.assertEqual([("see_block", "bag")], self.presses())

    def test_find_what_to_fight(self):
        body = self.team()
        self.says("要打什么？")
        self.assertEqual(["四不像", "电线杆子", "一堆木桩", "木桩大会"], self.fights())
        self.pick(body.kind, "委托")
        self.assertEqual(["电线杆子", "一堆木桩"], self.fights())
        self.pick(body.kind, "全部")
        body.word.setText("木 雷怪")                                # 记得首领叫什么，不记得关名；多打个空格也不要紧
        env.pump()
        self.assertEqual(["四不像"], self.fights())
        body.word.setText("没有这个")
        env.pump()
        self.says("没有找到。换个写法，或者把「哪一种」选成「全部」。")
        body.word.returnPressed.emit()                             # 什么都没找到时按回车，不出错
        self.assertEqual({}, self.stored().fight)
        body.word.setText("电线")
        body.word.returnPressed.emit()
        self.beat()
        self.assertEqual({"id": 503, "tier": None}, self.stored().fight)
        self.assertEqual("委托·电线杆子", body.title.text())

    def test_three_squads_anyone_can_read(self):
        body = self.team(fight={"id": 501, "tier": None})
        self.assertEqual(3, len(self.cards()))
        for n, card in enumerate(self.cards(), 1):
            words = self.words(card)
            self.assertIn(f"第 {n} 队", words)
            self.assertEqual(3, sum(mate.isVisible() for mate in card.mates))
            self.assertEqual("主打", card.mates[0].role.text(), "主打的在最前面")
            self.assertTrue(card.reason.text())
        first = self.cards()[0]
        self.assertIn("最合适", self.words(first))
        self.assertIn("出场先后：", self.words(first), "头一队先打开着")
        self.assertNotIn("出场先后：", self.words(self.cards()[1]))
        self.assertIn("奇波，照游戏的推荐，不知道你有没有：", self.words(first))
        self.says("是照资料打分排的，没有真打过。")
        self.assertFalse(first.parts.isVisible())
        self.tap(first.score)
        self.assertIn("克制：", first.parts.text())
        self.tap(first.more)
        self.assertNotIn("出场先后：", self.words(first))
        self.window._kibo_mode.choose("simple")
        self.beat()
        self.tap(first.more)
        self.assertFalse(first.score.isVisible(), "简易里不讲打分")

    def test_what_to_wear_only_when_the_game_says_so(self):
        self.crowd(fight={"id": 501, "tier": None})
        body = self.show("team", *self.WIDE)
        self.silent("装备，照游戏的推荐：")
        self.write("packs/7/outfits.json", {"schema": 1, "version": "7", "heroes": {"1": [{"level": 1, "gears": ["铁剑", "木盾"]}]}})
        self.packs.battle = None                                   # 当作重开了一次软件
        self.desk.change()
        self.beat()
        self.assertIn("装备，照游戏的推荐：\n阿扇：铁剑、木盾", body.cards[0].detail.text())

    def test_pick_how_hard(self):
        body = self.team(fight={"id": 501, "tier": None})
        self.assertEqual(["60 级", "80 级"], [body.level.itemText(i) for i in range(body.level.count())])
        self.pick(body.level, "80 级")
        self.assertEqual({"id": 502, "tier": None}, self.stored().fight)
        self.assertEqual("80 级", body.level.currentText())
        self.tap(body.swap)
        self.assertTrue(body.word.hasFocus())
        body.found.pressed_row.emit(next(one for one in body.found.rows.rows if one.name == "四不像"))
        self.beat()
        self.assertEqual({"id": 504, "tier": 2}, self.stored().fight, "没有那么高的，挑最难的一档")
        self.assertEqual("启之星泉，50 级", body.level.currentText())
        self.pick(body.level, "初之星溯，30 级")
        self.assertEqual({"id": 504, "tier": 1}, self.stored().fight)
        self.tap(body.swap)
        self.tap(body.swap)                                        # 点了「换一关」又算了
        self.assertEqual("世界首领·四不像", body.title.text())

    def test_too_low_goes_into_the_plan(self):
        body = self.team(fight={"id": 501, "tier": None}, levels=(56, 60, 60, 60, 60, 60))
        card = next(one for one in self.cards() if one.low.isVisible())
        self.assertEqual("阿扇等级不够，练到 60 级", card.low.text())
        self.tap(card.low)
        self.assertEqual([{"hero": "1", "goal": "own", "own": {"level": 60}}], self.stored().wishes)
        self.assertEqual(["加进养成方案了：阿扇练到 60 级。"], self.said)
        self.assertEqual([("see_block", "plan")], self.presses())
        self.desk.mine.wishes = [{"hero": "1", "goal": "cap", "own": {}}]
        self.tap(card.low)
        self.assertEqual([{"hero": "1", "goal": "cap", "own": {}}], self.stored().wishes, "他自己选好的不改")
        self.assertIn("阿扇已经在养成方案里了", self.said[-1])

    def test_todays_run_is_already_picked(self):
        """没选过，就先给今天要刷的那一关。"""
        self.crowd(("1", "own", {"filled": 4}), set={"reach": 60})
        pack = self.root / "packs/7/growth.json"
        raw = json.loads(pack.read_text("utf-8"))
        self.write("packs/7/growth.json", {**raw, "recipes": [], "stages": [row for row in raw["stages"] if row["id"] in ("boss:9", "daily:1")]})
        body = self.show("team", *self.WIDE)
        self.assertEqual("材料·木桩大会", body.title.text())
        self.assertEqual({}, self.stored().fight, "没点过就不替他记")
        self.tap(body.swap)
        body.found.pressed_row.emit(next(one for one in body.found.rows.rows if one.name == "电线杆子"))
        self.beat()
        self.says("今天要刷的")
        self.tap(body.near_buttons[0])
        self.assertEqual("材料·木桩大会", body.title.text())

    def test_that_fight_is_gone(self):
        self.team(fight={"id": 999, "tier": None})
        self.says("以前选的那一关没有了，重新选一个。", "要打什么？")

    def test_far_too_low_ones_are_left_out_and_said(self):
        self.team(fight={"id": 501, "tier": None}, levels=(60, 60, 60, 60, 1, 1))
        self.says("有 2 个角色比这一关低 30 级以上，没排进来。")
        self.assertFalse(any("雷子" in self.words(card) for card in self.cards()))

    def test_too_few_people(self):
        self.crowd(fight={"id": 501, "tier": None})
        self.write("roster.json", {"characters": [{"id": 1, "level": 60}], "kibo": None})
        self.show("team", *self.WIDE)
        self.says("只有 1 个角色，凑不满三个人。")
        card, = self.cards()
        self.assertEqual(1, sum(mate.isVisible() for mate in card.mates))


class TodoTests(Raise):
    def todo(self, *wishes, **more):
        self.data(*wishes, home=True, **more)
        return self.show("todo")

    def lines(self):
        return [one.box.text() for one in self.body.rows if one.isVisible()]

    def test_nothing_chosen_yet(self):
        body = self.todo()
        self.says("12 月 22 日", "还没算过今天该刷什么")
        self.tap(body.go)
        self.assertEqual([("see_block", "plan")], self.presses())

    def test_tick_one_by_one(self):
        body = self.todo(("1", "next", {}))
        self.assertEqual(["日常·看书 一", "首领·石像 二", "主线 1-1"], self.lines())
        self.says("还剩 3 样", "1 次，30 体力", "刷完一样勾一样。凌晨 4 点换新的一天。")
        self.flick(body.rows[1].box, True)
        self.beat()
        self.says("还剩 2 样")
        self.assertEqual(["日常·看书 一", "首领·石像 二", "主线 1-1"], self.lines(), "勾掉一样，后面的不跳来跳去")
        self.assertEqual([("boss:2", 1)], [(tick["id"], tick["times"]) for tick in self.stored().ticks])
        self.flick(body.rows[1].box, False)                        # 点错了
        self.beat()
        self.says("还剩 3 样")
        self.assertEqual([], self.stored().ticks)
        for one in body.rows[:3]:
            self.flick(one.box, True)
        self.beat()
        self.says("都刷完了", "今天的都刷完了，明天凌晨 4 点换新的。")

    def test_still_ticked_after_a_restart(self):
        body = self.todo(("1", "next", {}))
        self.flick(body.rows[0].box, True)
        self.beat()
        self.r._desk = None
        body = self.show("todo")
        self.assertEqual([True, False, False], [one.box.isChecked() for one in body.rows])

    def test_new_day_at_four(self):
        body = self.todo(("1", "full", {}))
        first = self.lines()
        for i in range(len(first)):
            self.flick(body.rows[i].box, True)
        self.at = datetime(2026, 12, 23, 3, 59, tzinfo=self.at.tzinfo)
        self.beat()
        self.says("12 月 22 日", "都刷完了")
        self.at = datetime(2026, 12, 23, 4, 0, tzinfo=self.at.tzinfo)
        self.beat()
        self.says("12 月 23 日", "还剩")
        self.assertFalse(any(one.box.isChecked() for one in body.rows if one.isVisible()))
        self.assertNotIn("每周·大蛇 一", self.lines(), "昨天打过了，这周的次数和缺的都少了")

    def test_nothing_left_to_run(self):
        self.data(("1", "own", {"level": 4}), home=True)
        self.show("todo")
        self.says("今天不用刷副本。")

    def test_long_name_drops_its_first_half(self):
        body = self.todo(("1", "next", {}))
        body.rows[0].box.resize(100, 30)
        body.rows[0]._fit()
        self.assertEqual("看书 一", body.rows[0].box.text())
        self.assertEqual("日常·看书 一，1 次，30 体力", body.rows[0].box.accessibleName(), "读屏软件念全名")
        self.assertEqual("日常·看书 一", body.rows[0].box.toolTip())

    def test_both_places_change_together(self):
        """首页一份、拿出去一份，或者和养成方案同时看着，勾一处全变。"""
        self.todo(("1", "next", {}))
        todo, frame = self.body, self.frame
        plan = self.show("plan", 640, 900)
        frame.show()
        self.assertTrue(plan.title.text().startswith("今天刷"))
        self.flick(todo.rows[0].box, True)
        self.settle()
        self.assertTrue(plan.title.text().startswith("今天还要刷"), "不等下一拍")


class SayTests(Raise):
    """「AI 说」那一格：平时是软件自己的话，AI 页把话送来就换上，写明可能不准，也换得回来。"""

    def test_ai_words_and_back(self):
        self.data(("1", "full", {}))
        body = self.show("plan", 640, 900)
        self.assertEqual("为什么这么排", body.why.title.text())
        own = body.why.body.text()
        self.desk.hear("plan", "先打大蛇，再看书。", ("今天能用 240 体力",), ("一共要 99 天",))
        self.assertEqual(("AI 说", "先打大蛇，再看书。"), (body.why.title.text(), body.why.body.text()))
        self.says("AI 写的，可能不准。数字以软件算的为准。", "这一句里的数和软件算的对不上，别当真：一共要 99 天")
        self.silent("今天能用 240 体力\n")
        self.tap(body.why.show_basis)
        self.assertEqual("依据：\n今天能用 240 体力", body.why.basis.text())
        self.tap(body.why.swap)
        self.assertEqual(("为什么这么排", own), (body.why.title.text(), body.why.body.text()))
        self.tap(body.why.swap)
        self.assertEqual("AI 说", body.why.title.text())
        self.desk.hear("plan", "")
        self.assertEqual(own, body.why.body.text())

    def test_goes_away_when_the_plan_is_another_one(self):
        self.data(("1", "full", {}))
        body = self.show("plan", 640, 900)
        self.desk.hear("plan", "说的是上一份。")
        self.desk.tick(0, True)
        self.beat()
        self.assertEqual("AI 说", body.why.title.text(), "勾掉一样还是同一份方案")
        self.desk.mine.wishes[0]["goal"] = "cap"
        self.desk.change()
        self.beat()
        self.assertEqual("为什么这么排", body.why.title.text())

    def test_ask_it_to_explain(self):
        """接好了 AI 才有「让 AI 讲讲」。点了写着在等，不能连点；讲过以后还能再问。没接 AI 的什么都不多。"""
        self.data(("1", "full", {}))
        body = self.show("plan", 640, 900)
        self.assertFalse(body.why.go.isVisible())
        self.desk.ai = "ready"
        self.desk.redraw()
        self.assertEqual("让 AI 讲讲", body.why.go.text())
        self.desk.cost = "约 0.03 元"
        self.desk.redraw()
        self.assertEqual("让 AI 讲讲（约 0.03 元）", body.why.go.text())
        self.desk.cost = ""
        self.tap(body.why.go)
        self.assertIn(("ask_ai", "plan"), self.presses())
        self.desk.ai = "plan"
        self.desk.redraw()
        self.assertEqual((True, False), (body.why.wait.isVisible(), body.why.go.isVisible()))
        self.assertIn("正在等 AI 回话", body.why.wait.text())
        self.assertFalse(body.why.nod.isVisible())
        self.desk.held = True
        self.desk.redraw()
        self.assertEqual(("有点贵，先等你点头。", True), (body.why.wait.text(), body.why.nod.isVisible()), "还没发出去，等多久都不会有回话")
        self.tap(body.why.nod)
        self.assertIn(("see_block", "myai"), self.presses())
        self.desk.held = False
        self.desk.ai = "ready"
        self.desk.hear("plan", "先刷书。")
        self.assertEqual((False, "让 AI 再讲一遍"), (body.why.wait.isVisible(), body.why.go.text()))
        question, facts = self.desk.brief("plan")
        self.assertEqual(self.desk.made.sheet.text, facts)
        self.assertIn("养成方案", question)

    def test_what_counts_as_the_same_plan(self):
        """勾掉一样还是同一份方案；换了练谁、练到哪就不是了。推荐看的是哪几队。"""
        self.data(("1", "full", {}), fight={"id": 501, "tier": None})
        self.show("plan", 640, 900)
        plan, team, facts = self.desk.topic("plan"), self.desk.topic("team"), self.desk.brief("plan")[1]
        self.assertTrue(plan and team)
        self.desk.tick(0, True)
        self.beat()
        self.assertEqual((plan, team), (self.desk.topic("plan"), self.desk.topic("team")))
        self.assertNotEqual(facts, self.desk.brief("plan")[1], "说明里的数会跟着变，不能拿整份文字比")
        self.desk.mine.wishes[0]["goal"] = "cap"
        self.desk.change()
        self.beat()
        self.assertNotEqual(plan, self.desk.topic("plan"))

    def test_team_can_be_asked_about(self):
        self.data(("1", "full", {}), fight={"id": 501, "tier": None})
        body = self.show("team", 560, 900)
        self.desk.ai = "ready"
        self.desk.redraw()
        self.assertTrue(body.why.isVisible() and body.why.go.isVisible())
        self.assertFalse(body.why.title.isVisible() or body.why.body.isVisible(), "每一队自己写着理由，不留一个空标题")
        self.tap(body.why.go)
        self.assertIn(("ask_ai", "team"), self.presses())
        question, facts = self.desk.brief("team")
        answer = self.desk.made.answer
        self.assertIn(answer.title, question)
        for squad in answer.squads:
            self.assertIn("、".join(who.name for who in squad.members) + "。" + squad.reason, facts)

    def test_nothing_to_ask_about_yet(self):
        self.data()
        body = self.show("plan", 640, 900)
        self.desk.ai = "ready"
        self.desk.redraw()
        self.assertFalse(body.why.isVisible())
        self.assertEqual(("", ""), self.desk.brief("plan"))
        self.assertEqual(("", ""), self.desk.brief("team"))

    def test_team_has_one_too(self):
        self.data(("1", "full", {}), fight={"id": 501, "tier": None})
        body = self.show("team", 560, 900)
        self.assertFalse(body.why.isVisible(), "每一队自己写着理由，不用再说一遍")
        self.desk.hear("team", "让阿扇当主力。")
        self.assertTrue(body.why.isVisible())
        self.assertFalse(body.why.swap.isVisible())
        self.desk.mine.fight = {"id": 503, "tier": None}
        self.desk.change()
        self.beat()
        self.assertFalse(body.why.isVisible())


class AliveTests(Raise):
    """关掉、换主题、拿出去再放回来、算到一半没了，都不能崩。"""

    def everything(self):
        self.data(("1", "full", {}), ("2", "full", {}), fight={"id": 501, "tier": None})
        self.write("roster.json", {"characters": [{"id": i, "level": 60} for i in range(1, 7)], "kibo": None})
        self.seen(missing=["有个9 级的角色没算进去：名字没读清"])

    def test_gone_before_the_answer_comes(self):
        import gc
        import weakref
        self.everything()
        self.show("todo")
        for name, spec in specs().items():
            with self.subTest(name):
                self.desk.change()                                 # 后台正算着
                body = spec.make()
                body.setParent(self.window)
                body.show()
                seen = weakref.ref(body)
                body.setParent(None)
                body.deleteLater()
                del body
                self.settle()
                gc.collect()
                self.assertIsNone(seen(), "后台线程、四块共用的那份里都不许留着它")

    def test_theme_changes_with_everything_open(self):
        self.everything()
        self.addCleanup(theme.set_theme, Theme.DARK)
        for name in specs():
            body = self.show(name, 640, 900)
            for button in {"plan": ("swap", "how", "rest"), "team": ("swap",), "bag": ("go",)}.get(name, ()):
                self.tap(getattr(body, button))
            if name == "bag":
                self.tap(body.no)
                self.tap(body.holes[0].do)
            for one in (Theme.LIGHT, Theme.DARK):
                theme.set_theme(one)
                env.pump()
                self.assertFalse(self.frame.grab().isNull())

    def test_taken_out_and_put_back(self):
        self.everything()
        for name in specs():
            body = self.show(name)
            out = QWidget()
            self.addCleanup(out.deleteLater)
            out.resize(500, 600)
            body.setParent(out)
            out.show()
            body.show()
            self.desk.change()
            self.settle()
            self.frame.put(body)
            self.beat()
            self.assertTrue(body.isVisible() and self.words())

    def test_hidden_ones_do_not_draw(self):
        """藏着的不画，露出来那一刻就是新的。"""
        self.everything()
        body = self.show("plan", 640, 900)
        self.frame.hide()
        with patch.object(type(body), "draw", side_effect=AssertionError("藏着也在画")):
            self.desk.tick(0, True)
            self.settle()
        self.frame.show()
        env.pump()
        self.assertTrue(body.title.text().startswith("今天还要刷"))

    def test_changes_made_while_it_is_counting_are_not_lost(self):
        self.data(("1", "cap", {}))
        body = self.show("plan", 640, 900)
        for goal in ("next", "full", "cap", "full"):               # 连着点，不等它算完
            self.desk.mine.wishes[0]["goal"] = goal
            self.desk.change()
        self.beat()
        self.assertEqual("full", self.stored().wishes[0]["goal"])
        self.assertIn("一共 5 样", body.title.text())

    def test_draws_fast(self):
        """每一拍都叫，没变的不重画；变了也不能占着界面。"""
        import time
        self.everything()
        body = self.show("plan", 640, 900)
        self.tap(body.how)
        started = time.process_time()
        for _ in range(200):
            body.sync()
        self.assertLess(time.process_time() - started, .2)


class EveryBlock(Raise):
    """每种样子，最窄的时候字都露全；每个能点的都有名字；写的都是平常话。"""

    def looks(self):
        """(哪一块, 什么样子, 摆好以后再点哪几下)。"""
        def nothing(): pass
        def fresh(): self.data(seen=False)
        def some():
            self.data(("1", "next", {}), ("2", "cap", {}), home=True, fight={"id": 501, "tier": None})
            self.write("roster.json", {"characters": [{"id": i, "level": 56} for i in range(1, 7)], "kibo": None})
            self.seen(goals=BagTests.HOLE, missing=["有个9 级的角色没算进去：名字没读清", "背包「养成」的第 3 个页签没翻到底"])
        def risky():
            some()
            self.ai.config[RISK] = False
        def wrong():
            some()
            self.mines.save(self.mines.Mine(wishes=[{"hero": "1", "goal": "next", "own": {}}], heroes={"1": {"level": [2, "2026-12-22 17:00:00"], "rank": [3, "2026-12-22 17:00:00"]}}))
        def reading(body):
            body.go.clicked.emit()
            body.yes.clicked.emit()
            self.ai.errand.said = "看第 7 个角色的星赐，再看它带着的奇波和装备"
        def hear(body):
            self.desk.hear("plan", "先打大蛇，再看书。" * 6, ("今天能用 240 体力",) * 3, ("一共要 99 天",))
            self.desk.hear("team", "让阿扇当主力。" * 6, ("阿扇克制大木桩",), ())
            body.why.show_basis.clicked.emit()
        yield from ((name, state) for state in (nothing, fresh, some) for name in specs())
        for state, name, act in ((risky, "bag", lambda body: body.go.clicked.emit()), (some, "bag", reading), (some, "bag", lambda body: body.holes[1].do.clicked.emit()),
                                 (some, "bag", lambda body: body.holes[0].do.clicked.emit()), (wrong, "plan", lambda _b: None), (some, "plan", hear), (some, "team", hear),
                                 (some, "plan", lambda body: (body.swap.clicked.emit(), body.guess.change.clicked.emit())), (some, "plan", lambda body: body.how.clicked.emit()),
                                 (some, "plan", lambda body: body.guess.fill.clicked.emit()), (some, "team", lambda body: body.swap.clicked.emit()),
                                 (some, "team", lambda body: body.cards[0].score.clicked.emit()), (some, "todo", lambda _b: self.desk.tick(0, True))):
            yield name, state, act

    def test_every_look(self):
        """两种模式、每种样子各摆一遍，三样一起查。"""
        for mode in ("advanced", "simple"):
            self.window._kibo_mode.choose(mode)
            for n, (name, state, *act) in enumerate(self.looks()):
                with self.subTest(name, mode=mode, n=n, state=state.__name__):
                    self.put_up(name, state, *act)
                    self.assert_fits(name)
                    self.assert_named()
                    self.assert_plain()
                    self.frame.hide()

    def put_up(self, name, state, act=None):
        for old in self.root.rglob("*.json"):
            old.unlink()
        self.packs.growth = self.packs.battle = None
        self.packs._last = None, None
        self.ai.errand, self.ai.config[RISK], self.r._desk = None, True, None
        state()
        grow = specs()[name].grow
        body = self.show(name, 0, 2600 if grow else 0)             # 高到不用滚，每个字都量得到
        if act:
            act(body)
            self.beat()
        for _ in range(2):
            self.frame.setGeometry(0, 0, self.frame.width(), self.frame.height() if grow else self.frame.tall(self.frame.width()))
            env.pump()

    def assert_fits(self, name):
        base.EveryPanel.assert_fits(self, self.frame)
        self.assertLessEqual(self.body.minimumSizeHint().width(), specs()[name].min_w, "比登记的最窄还宽，会撑破那一栏")

    def assert_named(self):
        for kind in (QAbstractButton, ComboBox, QLineEdit):
            for widget in self.body.findChildren(kind):
                if widget.isVisible() and widget.focusPolicy() != Qt.FocusPolicy.NoFocus and not isinstance(widget.parentWidget(), (QAbstractSpinBox, ComboBox)):
                    self.assertTrue(QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name), widget)
        for spin in self.body.findChildren(QAbstractSpinBox):
            if spin.isVisible():
                self.assertTrue(spin.accessibleName() or spin.parentWidget().accessibleName(), spin.parentWidget().parentWidget())

    def assert_plain(self):
        for text in self.words().split("\n"):
            self.assertEqual([], [word for word in JARGON if word in text], text)
            self.assertNotRegex(text, r"[a-z]{3,}|None|\{|\}", text)
            self.assertEqual([], [word for word in ("抽卡", "充值", "商城", "通行证", "月卡", "付费", "礼包") if word in text], text)


class WithTheRealShell(MadeUp, env.Case):
    """登记进外壳以后：左栏有这一页，「今天该刷」摆得上首页、拿得出去，也拿得掉。"""
    tabs = [env.HOME]
    old = False

    def setUp(self):
        from src.ui.panels import registry
        if "raise" not in registry.PAGES:
            self.skipTest("还没登记进外壳")
        self.make_up()
        self.data(("1", "next", {}))
        self.r._desk = self.r.Desk(self.packs)
        super().setUp()
        self.shell = self.window._kibo_shell
        self.addCleanup(self.settle)

    def open(self, page):
        self.r._ready = float("-inf"), False
        self.shell.refresh()
        self.shell.go(page)
        self.beat()

    def beat(self):
        self.shell._feed()
        self.settle()
        env.pump(.02)

    def shown(self):
        return [name for name, one in self.shell.bench.shells.items() if one.isVisible()]

    def body(self, slot):
        return self.shell.widgets[slot]

    def test_the_page_in_both_modes(self):
        self.window._kibo_mode.choose("simple")
        with patch.object(self.r, "_desk", self.r.Desk(type(self.packs)(self.root / "空的"))), patch.object(self.r, "_ready", (float("-inf"), False)):
            self.assertNotIn("raise", self.shell._visible_pages(), "简易里没有资料就不出现")
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            self.open("raise")
            self.assertIn("raise", self.shell._visible_pages())
            self.assertEqual({"plan", "bag", "team"}, set(self.shown()))
            self.assertTrue(self.body("raise/plan").title.text().startswith("今天刷"))

    def test_todays_runs_on_the_front_page(self):
        self.open("home")
        self.assertNotIn("todo", self.shown(), "没点「记到首页」就不占地方")
        self.open("raise")
        self.body("raise/plan").home.clicked.emit()
        self.body("raise/plan").see_home.clicked.emit()
        self.beat()
        self.assertEqual("home", self.shell.bench.current)
        self.assertIn("todo", self.shown())
        todo = self.body("home/todo")
        self.assertEqual(3, sum(one.isVisible() for one in todo.rows))
        frame = self.shell.host.detach(todo)                       # 拿出去放在游戏旁边
        self.beat()
        self.assertTrue(frame.isVisible() and todo.isVisible())
        todo.rows[0].box.clicked[bool].emit(True)
        self.beat()
        self.assertTrue(self.stored().today["rows"][0]["done"], "在外面照样能勾")
        self.open("raise")
        self.assertTrue(self.body("raise/plan").title.text().startswith("今天还要刷"))
        self.body("raise/plan").drop.clicked.emit()                # 从首页拿掉，外面那个小窗也一起收
        self.beat()
        self.assertFalse(frame.isVisible())
        self.open("home")
        self.assertNotIn("todo", self.shown())

    def test_putting_it_there_is_a_step_of_its_own(self):
        """首页自己调过以后点「记到首页」：自己算一步。「撤销」先退它，不会退更早那一步的时候把它一起抹掉。"""
        self.open("home")
        bench, history = self.shell.bench, self.shell.host.history
        bench.nudge("last", "up")
        moved = [list(keys) for keys in bench.shape]
        self.desk.mine.home = True                                 # 和真的点下去一个先后：先记下，再告诉外壳
        self.shell.do(self.r.Press("", "todo_home", True))
        self.beat()
        self.assertIn("todo", bench.shells)
        self.assertEqual(2, len(history.steps))
        history.undo()
        self.assertEqual(moved, [list(keys) for keys in bench.shape])

    def test_leads_to_where_it_is_done(self):
        self.desk.mine.home, self.desk.mine.wishes = True, []
        self.shell.do(self.r.Press("", "todo_home", True))
        self.open("home")
        self.body("home/todo").go.clicked.emit()
        self.beat()
        self.assertEqual("raise", self.shell.bench.current)
        self.assertTrue(self.body("raise/plan").isVisible())


if __name__ == "__main__":
    unittest.main()
