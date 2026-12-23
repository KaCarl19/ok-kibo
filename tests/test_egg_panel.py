"""只使用临时路线库、离屏窗口和合成点，检查寻踪中的蛋点预览。"""
from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo import habitat_patrol, susu
from src.kibo.patrol import Route
if __package__:
    from . import test_map_view_modes as modes, test_relief_view as relief
else:
    import test_map_view_modes as modes, test_relief_view as relief


NEST = susu.SusuPoint("eggNest.200", "神秘的蛋", "eggNest", "神秘的蛋", None, "xysg", 4090., 4100., None)
SECOND = replace(NEST, sid="eggNest.300", x=4021.)
NAMED = replace(NEST, name="柔风鹰蛋", sub="柔风鹰蛋", region="fls", x=3800.)
ATLAS = NS(points=(NEST, SECOND, NAMED, replace(NEST, category="gate")))


class EggPanelTest(relief.Offscreen):
    def setUp(self):
        from src.ui import PatrolTab as ui
        self.ui = ui
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.load = self.enterContext(patch.object(susu, "load", return_value=ATLAS))
        self.enterContext(patch.object(ui, "tile", return_value=ui.QPixmap()))
        self.tab = self.create(False)
        self.jump = self.enterContext(patch.object(self.tab, "show_map", wraps=self.tab.show_map))

    def create(self, standalone):
        tab = self.ui.PatrolTab(self.root, standalone=standalone)
        self.addCleanup(self.cleanup_widget, tab)
        tab.resize(990, 720)
        tab.show()
        self.flush()
        return tab

    def flush(self):
        for _ in range(7):
            self.app.processEvents()

    def open(self):
        self.tab.eggs_page.clicked.emit()
        self.flush()
        page = self.tab.eggs
        self.assertTrue(page.isVisible())
        self.assertFalse(page.isWindow() or self.tab.editor.isVisible())
        return page

    def test_exact_key_same_id_and_search(self):
        page = self.open()
        self.assertIn("3 个蛋点", page.summary.text())
        self.assertEqual(page.points.count(), 3)
        self.assertIn("第 2 处", page.points.item(1).text())
        page.search.setText(" EGGNEST.200 ")
        self.assertEqual(page.points.count(), 2)
        page.region.setCurrentIndex(page.region.findData("fls"))
        self.assertIs(page.current(), NAMED)
        self.assertEqual(page.preview.focus_point, (NAMED.region, NAMED.x, NAMED.y))
        self.assertIn("固定蛋点 1 个", page.summary.text())
        page.locate.clicked.emit()
        self.jump.assert_called_once_with(None, NAMED)
        page.kind.setCurrentIndex(1)
        self.assertIsNone(page.current())
        self.assertIsNone(page.preview.focus_point)
        self.assertFalse(page.preview.isVisible() or page.locate.isEnabled())
        page.locate.clicked.emit()
        self.assertEqual(self.jump.call_count, 1)
        page.region.setCurrentIndex(0)
        self.assertIs(page.current(), NEST)
        page.kind.setCurrentIndex(2)
        page.search.setText("柔风")
        self.assertIs(page.current(), NAMED)
        page.points.itemActivated.emit(page.points.currentItem())
        self.assertEqual(self.jump.call_count, 2)

    def test_stale_item_hidden_page_and_other_objects_never_jump(self):
        from PySide6.QtCore import Qt
        page = self.open()
        page.activate(page.points.item(1))
        item = page.points.currentItem()
        for bad in (None, (), ("bad", NEST.sid), ("fls", NEST.sid), ("xysg","gone")):
            item.setData(Qt.UserRole, bad)
            page.show_point()
        item.setData(Qt.UserRole, (NEST.region, NEST.sid))
        page.preview.focus_point = None
        page.show_point()
        page.select()
        self.tab.open_routes()
        page.show_point()
        self.jump.assert_not_called()

    def test_empty_selection_and_repeated_busy_actions_are_safe(self: "EggPanelTest") -> None:
        from types import SimpleNamespace

        page = self.open()
        page.points.clear()
        page.show_point()
        self.assertIsNone(page.current())
        self.assertFalse(page.locate.isEnabled())
        self.jump.assert_not_called()

        worker = SimpleNamespace(cancel=Event(), practice=False)
        page.worker = worker
        try:
            page.plan.clicked.emit()
            page.practice.clicked.emit()
            page.plan.clicked.emit()
            self.assertTrue(worker.cancel.is_set())
            self.assertFalse(self.jump.called)
        finally:
            page.worker = None

    def test_page_and_editor_selections_survive_switch(self):
        tab = self.tab
        line = Route("only", "试验路线", "xysg", ((3995., 4096.), (4003., 4096.)))
        tab.samples[line.key] = line
        tab.refresh_routes(line.key)
        page = self.open()
        page.search.setText("神秘")
        page.points.setCurrentRow(1)
        tab.refresh_routes(line.key)
        self.assertEqual(tab.summary.text(), "奇波蛋")
        tab.routes_page.clicked.emit()
        self.assertEqual(tab.summary.text(), line.name)
        self.assertIs(tab.preview.route, line)
        self.assertTrue(tab.editor.isVisible())
        self.assertIs(self.open(), page)
        self.assertEqual(page.search.text(), "神秘")
        self.assertIs(page.current(), SECOND)
        self.load.assert_called_once()

    def test_group_scope_and_running_check(self):
        from src.kibo.lineage import SPECIES, attackable
        species = next(i for i in SPECIES if attackable(i))
        habitat = replace(NEST, category="kiboHabitat", name=SPECIES[species][0], sub=species)
        plan = NS(folder=self.root, assignments=[habitat_patrol.Assignment(habitat)], lines={}, catalog=ATLAS)
        self.enterContext(patch.object(habitat_patrol, "Survey", return_value=plan))
        tab = self.tab
        tab.worker = object()
        try:
            tab.open_eggs()
            self.assertIsNone(tab.eggs)
            self.assertIn("停止", tab.status.text())
        finally:
            tab.worker = None
        tab.open_survey()
        dialog = tab.habitats
        dialog.search.setText("没有这种群落")
        dialog.worker = object()
        try:
            tab.open_eggs()
            self.assertIsNone(tab.eggs)
            self.assertIn("停止", dialog.status.text())
        finally:
            dialog.worker = None
        self.open()
        self.load.assert_called_once()
        tab.survey.clicked.emit()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(tab.eggs.isHidden())
        self.assertEqual(dialog.search.text(), "没有这种群落")

    def test_missing_or_damaged_catalog_keeps_route_controls(self):
        from src.ui.EggPanel import EggPanel
        for data in (None, NS(points=()), NS(points=(NEST, NEST)), NS(points=(replace(NEST,x=float("nan")),))):
            self.load.return_value = data
            self.tab.open_eggs()
            self.assertIsNone(self.tab.eggs)
            self.assertTrue(self.tab.editor.isVisible())
            self.assertFalse(self.tab.panel.findChildren(EggPanel))
            self.assertIn("目录不可用", self.tab.status.text())
        self.load.return_value = ATLAS
        self.open()

    def test_standalone_no_map_and_no_main_window_feedback(self):
        page = self.open()
        page.show_point()
        self.assertIn("主窗口", page.detail.text())
        tab = self.create(True)
        tab.open_eggs()
        self.flush()
        self.assertFalse(tab.eggs.locate.isEnabled() or tab.eggs.locate.isVisible())
        self.assertIsNone(tab.eggs.open_map)
        tab.eggs.activate(tab.eggs.points.currentItem())
        self.assertIn("粉圈", tab.eggs.detail.text())

    def test_resizing_keeps_filters_list_preview_and_button(self):
        from PySide6.QtCore import QRect, QPoint
        page = self.open()
        page.count.setText("显示 119 处")
        for width in (420, 480, 740, 990, 420):
            self.tab.resize(width, 708)
            self.flush()
            self.assertLessEqual(self.tab.view.width(), self.tab.viewport().width(), width)
            widgets = (page.region, page.kind, page.search, page.count, page.summary, page.points,
                       page.outcome, page.plan, page.practice,
                       page.preview, page.detail, page.locate)
            rects = [QRect(w.mapTo(page,QPoint()), w.size()) for w in widgets]
            self.assertTrue(all(page.rect().contains(r) for r in rects), (width, rects))
            self.assertFalse(any(x.intersects(y) for i,x in enumerate(rects) for y in rects[i+1:]))
            self.assertGreaterEqual(page.search.width(),page.search.fontMetrics().horizontalAdvance("查找蛋名或编号")+8)
            for w in (self.tab.summary, self.tab.routes_page, self.tab.survey, page.count, page.locate,
                      page.plan, page.practice):
                self.assertGreaterEqual(w.width(),w.fontMetrics().horizontalAdvance(w.text()),(width,w.text()))
            self.assertFalse(page.preview.grab().isNull())

    def wait_done(self, page):
        deadline = monotonic()+4
        while page.worker is not None and monotonic() < deadline:
            self.flush()
            sleep(.005)
        self.assertIsNone(page.worker)
        self.flush()

    def test_select_egg_routes_and_no_jump_after_filter(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        page = self.open()
        line = Route(f"egg-preview/xysg/{NEST.sid}", "近地候选", "xysg", ((3995.,4096.),(4003.,4096.)))
        result = (routes.Visit(NEST, routes.NEAR, "", line), routes.Visit(SECOND, routes.UNSEEN, "地面缺失"),
                  routes.Visit(NAMED, routes.UNSEEN, "地面缺失"))
        with patch.object(routes, "prepare", return_value=((), result)), \
                patch.object(collect, "prepare_preview", wraps=collect.prepare_preview) as check:
            page.plan.clicked.emit()
            self.wait_done(page)
        check.assert_called_once()
        self.assertEqual(check.call_args.args[2], ("xysg","fls"))
        self.assertIn("近地候选 1",page.summary.text())
        self.assertIn("无路线 2",page.summary.text())
        self.assertIs(page.preview.route, line)
        page.locate.clicked.emit()
        self.jump.assert_called_once_with(line,NEST)
        page.outcome.setCurrentIndex(3)
        self.assertEqual(page.points.count(), 2)
        self.assertIsNone(page.preview.route)
        page.preview.route = line
        page.show_point()
        self.jump.assert_called_once()
        page.outcome.setCurrentIndex(2)
        self.assertEqual(page.points.count(), 0)
        page.region.setCurrentIndex(2)
        self.assertIs(page.current(), NAMED)
        self.assertIn("无路线 1",page.summary.text())
        page.region.setCurrentIndex(0)
        self.assertTrue(page.outcome.isEnabled())
        self.assertEqual(len(page.results), 3)
        self.assertIn("近地候选 1", page.summary.text())

    def test_single_region_results_disappear_outside_checked_scope(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        page = self.open()
        line = Route(f"egg-preview/xysg/{NEST.sid}", "近地候选", "xysg", ((3995.,4096.), (4003.,4096.)))
        rows = (routes.Visit(NEST, routes.NEAR, "", line), routes.Visit(SECOND, routes.UNSEEN, "地面缺失"))
        for practice, destination in ((False, None), (True, None), (True, "fls")):
            with self.subTest(practice=practice, destination=destination):
                page.region.setCurrentIndex(page.region.findData("xysg"))
                report = collect.Practice(rows, (("xysg", NEST.sid),))
                with patch.object(routes, "prepare", return_value=((), rows)), \
                        patch.object(collect, "rehearse", return_value=report):
                    (page.practice if practice else page.plan).clicked.emit()
                    self.wait_done(page)
                page.outcome.setCurrentIndex(1)
                self.assertIs(page.preview.route, line)
                self.assertEqual("背包 +1" in page.detail.text(), practice)
                page.region.setCurrentIndex(0 if destination is None else page.region.findData(destination))
                self.assertFalse(page.results)
                self.assertIsNone(page.report)
                self.assertFalse(page.outcome.isEnabled())
                self.assertEqual(page.outcome.currentIndex(), 0)
                self.assertEqual(page.points.count(), 3 if destination is None else 1)
                self.assertNotIn("背包 +1", page.detail.text())
                self.assertNotIn("回执", page.summary.text())
                for i in range(page.points.count()):
                    self.assertNotIn("近地候选", page.points.item(i).text())
                    self.assertNotIn("无路线", page.points.item(i).text())
                page.region.setCurrentIndex(page.region.findData("xysg"))
                self.assertIsNone(page.preview.route)
                page.locate.clicked.emit()
                self.jump.assert_called_once_with(None, NEST)
                self.jump.reset_mock()

    def test_preview_and_practice_share_non_queuing_guard(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        from src.kibo.patrol import Hold
        page = self.open()
        args = page.folder, ATLAS, page.regions(), lambda: False, lambda _: None
        rows = tuple(routes.Visit(p, routes.UNSEEN, "未核") for p in (NEST, SECOND, NAMED))

        def while_practising(*_):
            page.plan.clicked.emit()
            self.wait_done(page)
            self.assertIn("已有拾蛋任务", page.summary.text())
            self.assertFalse(page.results)
            raise Hold("结束模拟")

        with patch.object(collect, "prepare_sweep", side_effect=while_practising), \
                patch.object(routes, "prepare") as prepare, self.assertRaisesRegex(Hold, "结束模拟"):
            collect.rehearse(*args)
        prepare.assert_not_called()

        entered, finish = Event(), Event()
        def while_planning(*_):
            entered.set()
            finish.wait(4)
            return (), rows

        with patch.object(routes, "prepare", side_effect=while_planning), \
                patch.object(collect, "prepare_sweep") as sweep:
            page.plan.clicked.emit()
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaisesRegex(Hold, "已有拾蛋任务"):
                    collect.rehearse(*args)
                sweep.assert_not_called()
            finally:
                finish.set()
                self.wait_done(page)
        self.assertEqual(len(page.results), 3)

    def test_practice_scope_and_visible_trip_order(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        page = self.open()
        visits = (routes.Visit(NEST, routes.UNSEEN, "测试"),
                  routes.Visit(SECOND, routes.SCOUT, "近地待核", station="山谷", trip=2, number=1, total=1),
                  routes.Visit(NAMED, routes.NEAR, "", station="松林", trip=1, number=2, total=3))
        report = collect.Practice(visits, (("fls", NAMED.sid),))
        with patch.object(collect, "rehearse", return_value=report) as run:
            page.practice.clicked.emit()
            self.wait_done(page)
        self.assertEqual(run.call_args.args[2], ("xysg", "fls"))
        self.assertIn("模拟拾蛋回执 1/1",page.summary.text())
        self.assertIn("未实际拾取",page.summary.text())
        self.assertEqual([page.points.item(i).text().split()[0] for i in range(3)],
                         [routes.NEAR, routes.SCOUT, routes.UNSEEN])
        page.points.setCurrentRow(0)
        self.assertIs(page.current(), NAMED)
        self.assertIn("松林",page.detail.text())
        self.assertIn("2/3",page.detail.text())
        self.assertIn("背包 +1",page.detail.text())
        page.region.setCurrentIndex(1)
        self.assertNotIn("1/1",page.summary.text())
        self.assertNotIn("背包 +1",page.detail.text())
        self.jump.assert_not_called()

    def test_filtered_list_does_not_hide_the_actual_practice_scope(self):
        page = self.open()
        page.search.setText("柔风")
        self.assertEqual(page.points.count(), 1)
        self.assertIn("1/3", page.count.text())
        self.assertIn("双图", page.practice.text())
        self.assertIn("全部蛋点", page.practice.toolTip())
        page.region.setCurrentIndex(page.region.findData("fls"))
        self.assertIn("本图", page.practice.text())
        self.assertIn("1/1", page.count.text())
        self.assertIs(page.current(), NAMED)
        self.jump.assert_not_called()

    def test_wrong_egg_segment_or_impossible_simulated_pick_is_not_displayed(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        page = self.open()
        near = routes.Visit(NEST, routes.NEAR, "")
        scout = routes.Visit(SECOND, routes.SCOUT, "仅可远望")
        unseen = routes.Visit(NAMED, routes.UNSEEN, "地面缺失")
        key = (NEST.region, NEST.sid)
        wrong = Route(f"egg-preview/xysg/{SECOND.sid}", "其他蛋点", "xysg", ((1., 2.), (3., 4.)))
        for visit, picks in ((replace(near, route=wrong), (key,)),
                             (replace(near, route=replace(wrong, region="fls")), (key,)),
                             (near, (key, key)), (near, ((SECOND.region, SECOND.sid),)),
                             (near, ((NAMED.region, NAMED.sid),))):
            report = collect.Practice((visit, scout, unseen), picks)
            with self.subTest(report=report), patch.object(collect, "rehearse", return_value=report):
                page.practice.clicked.emit()
                self.wait_done(page)
                self.assertIn("不符", page.summary.text())
                self.assertIsNone(page.report)
                self.assertFalse(page.results or page.outcome.isEnabled())
                self.assertIsNone(page.preview.route)
                self.assertNotIn("背包 +1", page.detail.text())
        self.jump.assert_not_called()

    def test_practice_cancel_does_not_keep_results_or_enter_regular_check(self):
        from src.kibo import egg_collection as collect, egg_routes as routes
        page = self.open()
        hold = Event()
        def pending(*args):
            hold.wait(2.)
            return collect.Practice(tuple(routes.Visit(p, routes.UNSEEN, "测试") for p in (NEST,SECOND,NAMED)), ())
        with patch.object(collect, "rehearse", side_effect=pending) as task, patch.object(collect,"prepare_preview") as normal:
            page.practice.clicked.emit()
            try:
                self.assertFalse(page.practice.isEnabled())
                self.assertEqual(page.plan.text(), "停止模拟")
                page.practice.clicked.emit()
                page.plan.clicked.emit()
                self.assertIn("停止模拟", page.summary.text())
            finally:
                hold.set()
                self.wait_done(page)
            normal.assert_not_called()
            task.assert_called_once()
        self.assertFalse(page.results)
        self.assertIsNone(page.report)
        self.assertTrue(page.practice.isEnabled())
        self.assertIn("已停止", page.summary.text())

    def test_worker_exclusion_cancellation_and_changed_region(self):
        from src.kibo import egg_routes as routes
        page = self.open()
        go = Event()
        result = tuple(routes.Visit(p,routes.UNSEEN,"不可用") for p in (NEST,SECOND,NAMED))
        def late(*args):
            go.wait(2)
            return (), result
        with patch.object(routes, "prepare", side_effect=late):
            page.plan.clicked.emit()
            try:
                self.tab.open_routes()
                self.tab.open_mode(False)
                self.tab.open_mode(True)
                self.assertTrue(page.isVisible())
                page.show_point()
                self.jump.assert_not_called()
                page.plan.clicked.emit()
                self.assertTrue(page.worker.cancel.is_set())
            finally:
                go.set()
                self.wait_done(page)
            self.assertFalse(page.results)
            self.assertIn("未保存",page.summary.text())
            page.plan.clicked.emit()
            page.region.setCurrentIndex(1)
            self.wait_done(page)
            self.assertFalse(page.results)
        with patch.object(routes, "prepare", return_value=((), result[:1])):
            page.plan.clicked.emit()
            self.wait_done(page)
        self.assertFalse(page.results)
        self.assertFalse(page.outcome.isEnabled())
        self.assertIn("不符",page.summary.text())
