"""「游戏扫一次能看多远」那几行：改了就存、就照它排路线、说几分钟；跑着的时候不给改；看着像变远了只提示，他点了才改。"""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from tests.test_auto_panel import MINE, AutoPanels, texts_in

load_tests = env.own_process(__name__)


class RangePanel(AutoPanels):
    def setUp(self):
        super().setUp()
        from src.kibo import range_watch, scan_range, swept, sweep_plan
        from src.ui.panels import p_range
        self.p, self.scan, self.plans = p_range, scan_range, sweep_plan
        self.enterContext(patch.multiple(scan_range, PATH=Path(self.enterContext(tempfile.TemporaryDirectory())) / "scan.json", _mine=None, _read=False, _follow=None))
        self.enterContext(patch.object(p_range, "_planner", p_range.Planner()))
        self.asked, self.gate = [], threading.Event()
        self.gate.set()
        self.enterContext(patch.object(sweep_plan, "make", self.make))
        self.enterContext(patch.object(sweep_plan, "current", lambda region, root=None: None))
        self.renewed = self.enterContext(patch.object(swept, "renew"))
        self.hint, self.known = None, False
        self.enterContext(patch.object(p_range.scan_auto, "exact", lambda: self.known))
        self.enterContext(patch.object(range_watch, "hint", lambda path=None: self.hint))
        self.enterContext(patch.object(p_range, "WAIT_MS", 30))

    def make(self, region, clearance=15., root=None):
        reach = self.scan.metres()
        self.asked.append((region, reach, clearance))
        self.gate.wait(5)
        return self.kept(region, reach)

    def kept(self, region, reach):
        return self.plans.Kept(region, "r", reach, 4.2, 1100., ("a", "b", "c"), (("红宝虫", 1, 2, "在山洞里"),) if region == "xysg" else (), 15.)

    def words(self):
        return "".join(texts_in(self.body.range))

    def done(self, metres):
        return self.p._planner.of is not None and self.p._planner.of[0] == metres

    def wait_for(self, check):
        for _ in range(200):
            if check():
                return
            env.pump()
            threading.Event().wait(.01)
        self.fail(self.words())

    def test_as_the_game_is_now(self):
        line = self.show("routeset").range
        self.assertEqual(100, line.box.value())
        self.assertFalse(line.back.isVisibleTo(line) or line.agree.isVisibleTo(line))
        self.assertIn("平时不用改", self.words())
        line.box.valueChanged.emit(100)
        self.assertEqual((None, []), (self.scan.chosen(), self.asked))

    def test_change_it_and_the_routes_are_planned(self):
        line = self.show("routeset").range
        for metres in (290, 300):
            line.box.valueChanged.emit(metres)
        self.assertEqual((300, 300), (self.scan.chosen(), line.box.value()))
        self.assertIn("正在照 300 米排路线", self.words())
        self.assertIn("没看到的地方也会当成看过了", self.words())
        self.renewed.assert_called()
        self.wait_for(lambda: self.done(300))
        self.beat()
        self.assertEqual([("xysg", 300., 15.), ("fls", 300., 15.)], sorted(self.asked, reverse=True), "按着加号一路加上去的，只排最后那个数")
        self.assertIn("新芽山谷分 3 段，飞一遍大约 5 分钟。", self.words())
        self.assertIn("有 1 处在山洞", self.words())
        self.assertTrue(line.back.isVisibleTo(line))
        line.back.clicked.emit()
        self.assertEqual((None, 100), (self.scan.chosen(), line.box.value()))
        self.assertNotIn("排", self.words().replace("路线会照着重新排", ""))

    def test_when_the_software_follows_the_game_the_routes_follow_too(self):
        """他什么都没动：框里换成新的数，路线自己在后台重排，不说「比游戏现在的大」。"""
        line = self.show("routeset").range
        self.enterContext(patch.object(self.scan, "_follow", None))
        self.scan.follow(300)
        self.beat()
        self.assertEqual((None, 300), (self.scan.chosen(), line.box.value()))
        self.wait_for(lambda: self.done(300))
        self.assertEqual([("xysg", 300., 15.), ("fls", 300., 15.)], sorted(self.asked, reverse=True))
        self.assertIn("现在的游戏是 300 米", self.words())
        self.assertNotIn("也会当成看过了", self.words())
        self.assertFalse(line.back.isVisibleTo(line))

    def test_changed_again_while_planning(self):
        line = self.show("routeset").range
        self.gate.clear()
        line.box.valueChanged.emit(200)
        self.wait_for(lambda: self.asked)
        line.box.valueChanged.emit(500)
        self.wait_for(lambda: not line.timer.isActive())
        self.gate.set()
        self.wait_for(lambda: self.done(500))
        self.assertEqual({500.}, {one.reach for one in self.p._planner.results.values()}, "照旧的数排的不能拿来说")

    def test_one_map_failed(self):
        line = self.show("routeset").range
        with patch.object(self.plans, "make", side_effect=lambda region, *_: self.kept(region, 300.) if region == "fls" else None):
            line.box.valueChanged.emit(300)
            self.wait_for(lambda: self.done(300))
        self.beat()
        self.assertIn("新芽山谷没排成", self.words())
        self.assertIn("弗利斯城邦分 3 段", self.words())

    def test_failed_once_then_made_by_the_run(self):
        """资料还在展开时没排成，后来任务自己排成了：不能一直说没排成。"""
        line = self.show("routeset").range
        with patch.object(self.plans, "make", return_value=None):
            line.box.valueChanged.emit(300)
            self.wait_for(lambda: self.done(300))
        self.beat()
        self.assertIn("没排成", self.words())
        with patch.object(self.plans, "current", lambda region, root=None: self.kept(region, 300.)), patch.object(self.plans, "made", return_value=9):
            self.beat()
            self.assertIn("飞一遍大约 5 分钟", self.words())

    def test_not_while_flying(self):
        line = self.show("routeset").range
        line.box.valueChanged.emit(300)
        self.wait_for(lambda: self.done(300))
        self.running()
        self.beat()
        self.assertFalse(line.box.isEnabled() or line.back.isVisibleTo(line))
        self.assertIn("停下来以后才能改", self.words())
        line.box.valueChanged.emit(500)
        self.assertEqual(300, self.scan.chosen())

    def test_other_settings_are_another_plan(self):
        """排好以后换了离地高度：先前那套的分钟数不能再说；飞得高的不照它排，也不说。"""
        line = self.show("routeset").range
        line.box.valueChanged.emit(300)
        self.wait_for(lambda: self.done(300))
        self.a.plan().put({"贴地离地高度(米)": 40.})
        self.beat()
        self.assertIn("点开始以后会先照这个数排路线", self.words())
        with patch.object(self.plans, "current", lambda region, root=None: self.kept(region, 300.)):
            self.show("routeset")
            self.assertIn("点开始以后会先照这个数排路线", self.words(), "翻走再回来，也不能拿离地十五米的那套来说")
        self.a.plan().put({"贴地 30 米（试验）": False})
        self.beat()
        self.assertNotIn("照这个数排路线", self.words())

    def test_starting_a_run_stops_after_the_map_at_hand(self):
        line = self.show("routeset").range
        self.gate.clear()
        line.box.valueChanged.emit(300)
        self.wait_for(lambda: self.asked)
        self.running()
        self.gate.set()
        self.wait_for(lambda: not self.p._planner.busy)
        self.assertEqual(1, len(self.asked), "飞着的时候不和它抢电脑")
        self.assertIsNone(self.p._planner.of)

    def test_other_routes_are_not_planned(self):
        self.draw()
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        body.range.box.valueChanged.emit(300)
        self.wait_for(lambda: not body.range.timer.isActive())
        self.assertEqual((300, []), (self.scan.chosen(), self.asked))
        self.assertNotIn("排路线，十来秒", self.words())

    def test_it_looks_like_the_game_changed(self):
        """他自己填过数的，软件不会替他跟上，才提这一句。没填过的自己会跟；这一版查过准数的，看错几个蛋也不劝他改。"""
        self.hint = 4, 187, 200
        line = self.show("routeset").range
        self.assertNotIn("187 米", self.words())
        self.scan.choose(120)
        self.known = True
        line.look()
        self.beat()
        self.assertNotIn("187 米", self.words())
        self.known = False
        line.look()
        self.beat()
        self.assertIn("最远的有 187 米", self.words())
        self.assertEqual(120, self.scan.chosen(), "只提示，不替他改")
        self.assertEqual("改成 200 米", line.agree.text())
        line.agree.clicked.emit()
        self.assertEqual(200, self.scan.chosen())
        self.assertFalse(line.agree.isVisibleTo(line))

    def test_what_was_planned_before_is_told_at_once(self):
        self.scan.choose(300)
        with patch.object(self.plans, "current", lambda region, root=None: self.kept(region, 300.)):
            self.show("routeset")
        self.assertIn("飞一遍大约 5 分钟", self.words())
        self.assertEqual([], self.asked)

    def test_only_what_the_task_would_fly(self):
        """以前关掉过「地形提前爬升」的，任务飞的是录制那套：不排，也不报几分钟。"""
        self.a.plan().put({"地形提前爬升": False})
        line = self.show("routeset").range
        line.box.valueChanged.emit(300)
        self.wait_for(lambda: not line.timer.isActive())
        self.assertEqual([], self.asked)
        self.assertNotIn("十来秒", self.words())

    def test_it_could_not_be_saved(self):
        line = self.show("routeset").range
        with patch.object(self.scan, "replace_file", side_effect=OSError("磁盘满了")):
            line.box.valueChanged.emit(300)
        self.assertIn("没存下来", self.words())
        self.assertEqual(300., self.scan.metres(), "这一次照样算数")

    def test_fits_when_narrowest(self):
        self.hint = 4, 187, 1000
        self.scan.choose(120)
        line = self.show("routeset").range
        line.box.valueChanged.emit(300)
        self.wait_for(lambda: self.done(300))
        self.beat()
        for widget in (line.line.name, line.warn, line.said, line.grew):
            self.assertGreaterEqual(widget.height() + 1, widget.heightForWidth(widget.width()), widget.text())


if __name__ == "__main__":
    unittest.main()
