"""同一屏少了几份游戏资料，只解释一次。拿出去、换摆法、只装上一部分，都还有路可走。"""
import time
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_box_panel import facts_in, home_in
from tests.test_raise_panel import MadeUp

load_tests = env.own_process(__name__)


class Missing(MadeUp, env.Case):
    tabs, old = [env.HOME], False

    def setUp(self):
        from src.kibo import data_pack
        from src.ui.panels import p_box
        self.make_up()
        self.r._desk = self.r.Desk(self.packs)
        self.again = self.enterContext(patch.object(data_pack, "again"))
        self.why = self.enterContext(patch.object(data_pack, "why", return_value="硬盘满了。"))
        for kind, path in ((p_box.BoxesPanel, "petbox/petbox.sqlite"), (p_box.CrewPanel, "home/crew.json")):
            self.enterContext(patch.multiple(kind, PATH=self.root / path, ROOT=self.root / "packs"))
        super().setUp()
        self.shell = self.window._kibo_shell
        self.window.resize(1280, 720)
        self.addCleanup(self.settle)

    def ready(self):
        end = time.monotonic() + 10
        while self.desk.busy or any(body.behind.busy or body.data is None for body in self.readers):
            self.assertLess(time.monotonic(), end, "一直没读完")
            env.pump(.01)
        self.shell.refresh()
        env.pump(.02)

    def open(self, page):
        self.shell.go(page)
        env.pump(.02)
        keys = ("plan", "bag", "team") if page == "raise" else ("boxes", "homework")
        bodies = [self.shell.widgets[f"{page}/{key}"] for key in keys]
        self.readers = bodies if page == "box" else []
        self.ready()
        self.buttons = [body.retry if self.readers else body.go for body in bodies]
        return bodies

    def retries(self):
        return [button for button in self.buttons if button.isVisible() and button.text() == "再找一次"]

    def test_raise_one_reason_and_one_retry(self):
        plan, bag, team = self.open("raise")
        self.assertEqual([plan.go], self.retries())
        self.assertEqual(1, sum("硬盘满了" in text.text() for text in (plan.line, bag.note, team.line)))
        self.again.side_effect = lambda: self.data(seen=False)
        plan.go.clicked.emit()
        self.assertFalse(plan.go.isEnabled())
        self.ready()
        self.again.assert_called_once_with()
        self.assertEqual([], self.retries())
        self.assertTrue(bag.go.isVisible() and bag.go.isEnabled())

    def test_raise_move_and_hide_even_before_next_beat(self):
        plan, bag, team = self.open("raise")
        self.out(plan)
        self.assertEqual([plan.go, bag.go], self.retries(), "主窗口和小窗各有一处能点")
        self.host.dock(plan, show=True)
        env.pump(.02)
        self.assertEqual([plan.go], self.retries())
        for key in ("plan", "bag"):
            self.assertTrue(self.shell.bench.set_shown(key, False))
        env.pump(.02)
        self.assertEqual([team.go], self.retries())

    def test_raise_retry_stays_in_view_in_one_column(self):
        self.window.resize(900, 640)
        self.shell.bench.board().pages["raise"] = [[1, ["plan", "bag", "team"]]]
        self.open("raise")
        bench = self.shell.bench
        self.assertEqual(1, len(bench.columns))
        self.assertGreater(bench.columns[0].over, 0)
        for y in (0, bench.columns[0].over, 0):
            bench.roll(0, y)
            env.pump(.02)
            visible = [button for button in self.retries() if button.visibleRegion().boundingRect().height() == button.height()]
            self.assertEqual(1, len(visible))

    def test_only_battle_missing(self):
        self.growth()
        self.pictures()
        plan, bag, team = self.open("raise")
        self.assertEqual([team.go], self.retries())
        self.assertTrue(plan.go.isVisible() and bag.go.isVisible() and bag.go.isEnabled())

    def test_box_one_retry_loads_both(self):
        boxes, home = self.open("box")
        self.assertEqual([boxes.retry], self.retries())
        self.assertEqual(1, sum("硬盘满了" in body.sub.text() for body in (boxes, home)))
        self.again.side_effect = lambda: home_in(facts_in(self.root / "packs"))
        boxes.retry.clicked.emit()
        self.assertFalse(boxes.retry.isEnabled())
        self.ready()
        self.again.assert_called_once_with()
        self.assertEqual(("never", "never"), (boxes.state, home.state))
        self.assertTrue(boxes.first.isVisible() and home.first.isVisible())

    def test_changing_pages_during_retry_still_refreshes_both(self):
        boxes, home = self.open("box")
        self.again.side_effect = lambda: home_in(facts_in(self.root / "packs"))
        env.push(boxes.retry)
        self.shell.go("home")
        self.ready()
        self.again.assert_called_once_with()
        self.assertEqual(("never", "never"), (boxes.state, home.state))

    def test_box_partial_retry_and_detached_home(self):
        boxes, home = self.open("box")
        self.out(home)
        self.assertEqual([boxes.retry, home.retry], self.retries())
        self.host.dock(home, show=True)
        env.pump(.02)
        self.assertEqual([boxes.retry], self.retries())
        self.again.side_effect = lambda: facts_in(self.root / "packs")
        boxes.retry.clicked.emit()
        self.ready()
        self.assertEqual(("never", "nodata"), (boxes.state, home.state))
        self.assertEqual([home.retry], self.retries())
        self.assertTrue(boxes.first.isVisible())
