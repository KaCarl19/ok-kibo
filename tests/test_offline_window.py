"""离线入口必须在游戏和用户存储初始化之前分流。仅用临时目录和合成地图。"""
from concurrent.futures import Future
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import sys

from tests.test_map_view_modes import _render_stub
from tests.test_habitat_selection_ui import group, report
from tests.test_relief_view import Offscreen


class EntryTests(TestCase):
    def test_offline_only_and_no_fallthrough(self):
        import main
        from src.ui import OfflineWindow as ui
        before = Path.cwd()
        with (patch("ok.OK") as online, patch.object(sys, "argv", ["main.py", "--offline"]),
              patch.object(ui, "run", side_effect=Path.cwd) as run):
            temp = main.main()
            self.assertTrue(temp.name.startswith("ok-kibo-map-"))
            self.assertFalse(temp.exists())
            self.assertEqual(Path.cwd(), before)
            sys.argv.append("--other")
            with self.assertRaises(SystemExit):
                main.main()
            run.assert_called_once_with()
            online.assert_not_called()

    def test_existing_state_is_never_replaced(self):
        from src.ui import OfflineWindow as ui
        with TemporaryDirectory(prefix="ok-kibo-map-") as tmp, chdir(tmp):
            for obj, name in ((ui.MapService, "_instance"), (ui.MapService, "ui_start"),
                              (ui.SweepStore, "_shared")):
                with patch.object(obj, name, object()) as existing:
                    with self.assertRaises(RuntimeError), ui.public_data(Path.cwd()):
                        self.fail("接管了已运行的服务")
                    self.assertIs(getattr(obj, name), existing)


class OfflineTabTests(Offscreen):
    def setUp(self):
        from src.ui import MapTab, PatrolTab, OfflineWindow as ui, ReliefView
        from src.kibo import habitat_patrol, susu
        from src.kibo.patrol_mesh import apc_session
        from src.kibo.mesh_sketch import Drafts
        self.ui = ui
        self.session = apc_session
        use = self.enterContext
        self.root = Path(use(TemporaryDirectory(prefix="ok-kibo-map-")))
        use(chdir(self.root))
        for obj, name in ((ui.MapService, "_instance"), (ui.MapService, "ui_start"),
                          (ui.SweepStore, "_shared")):
            use(patch.object(obj, name, None))
        use(ui.public_data(self.root))
        self.blocks = []
        for obj, name in ((apc_session, "connected"), (apc_session, "check"), (apc_session, "check_menu"),
                          (ui.MapService, "start"), (MapTab.LiveWeb, "start"), (ui.MapService, "set_region")):
            self.blocks.append(use(patch.object(obj, name, side_effect=AssertionError("不允许现场调用"))))
        self.addCleanup(self.check_offline)
        self.p = group()
        data = susu.SusuData([susu.SusuCategory("kiboHabitat", "测试群落", None, [], False, 1.)],
                             [self.p, group("fls", "second")], {})
        plan = NS(assignments=[habitat_patrol.Assignment(p) for p in data.points],
                  lines={}, catalog=data, folder=self.root)
        use(patch.object(ui, "Survey", return_value=plan))
        use(patch.object(ui.susu, "load", return_value=data))
        use(patch.object(MapTab, "load", return_value=data))
        use(patch.object(MapTab, "MAP_FILE", Path(__file__).resolve()))
        use(patch.object(PatrolTab, "tile", return_value=PatrolTab.QPixmap()))
        use(patch.object(MapTab.MapCanvas, "_base", return_value=None))
        use(patch.object(ReliefView, "ThreadPoolExecutor")).return_value.submit.side_effect = _render_stub
        for mod in (MapTab, ReliefView):
            use(patch.object(mod, "drafts", Drafts()))
        use(patch.dict(apc_session.STARTS, {("xysg", self.p.sid): (0., 0.)}, clear=True))
        def atlas(_read, region, _stopped):
            future = Future()
            future.set_result(ReliefView.PublicAtlas(region, {2: object()}))
            return future
        use(patch.object(MapTab, "ThreadPoolExecutor")).return_value.submit.side_effect = atlas
        w = self.window = ui.OfflineWindow(terrain=self.root/"maps")
        self.addCleanup(self.cleanup_widget, w)
        w.patrol.open_survey()
        w.resize(1050, 720)
        w.show()
        self.app.processEvents()

    def check_offline(self):
        for mock in self.blocks:
            mock.assert_not_called()

    def test_actual_library_roundtrip_lives_only_in_current_scratch(self):
        import main
        from src.kibo.patrol import Library
        w = self.window
        w.patrol.open_routes()
        self.assertIn("退出后清空", w.patrol.queue_tip.text())
        library = w.patrol.library
        self.assertEqual(library.path, self.root / "plans" / "patrol.json")
        route = library.save_route("测试", NS(region="xysg", points=[(12.,12.),(16.,14.)]))
        library.save_plan("仅本次", (route.key,))
        self.assertEqual(Library(library.path).plans["仅本次"], (route.key,))
        self.assertFalse((self.root / "user_data").exists() and
                         (self.root / "user_data/offline/patrol.json").exists())
        with (patch.object(sys, "argv", ["main.py", "--offline"]),
              patch.object(self.ui, "run", side_effect=lambda: self.ui.PublicPatrol(self.root / "maps"))):
            with self.assertRaisesRegex(RuntimeError, "离线入口"):
                main.main()
        self.assertEqual(Library(library.path).plans["仅本次"], (route.key,))

    def test_offline_entry_cleans_up_real_queue_and_never_reuses_it(self):
        import main
        ui = self.ui
        def save_trial():
            with ui.public_data(Path.cwd()):
                window = ui.OfflineWindow(terrain=self.root / "maps")
                try:
                    lib = window.patrol.library
                    self.assertFalse(lib.path.exists())
                    lib.save_plan("临时方案", ())
                    self.assertTrue(lib.path.is_file())
                    self.assertEqual(lib.path.parent.parent, Path.cwd())
                    return lib.path
                finally:
                    self.cleanup_widget(window)
        with (patch.object(sys, "argv", ["main.py", "--offline"]),
              patch.object(ui.MapService, "_instance", None),
              patch.object(ui.MapService, "ui_start", None),
              patch.object(ui.SweepStore, "_shared", None),
              patch.object(ui, "run", side_effect=save_trial)):
            first = main.main()
            second = main.main()
            self.assertNotEqual(first, second)
            for path in (first, second):
                self.assertFalse(path.parent.parent.exists())

    def test_service_start_and_web_are_blocked_even_for_queued_requests(self):
        w = self.window
        w.switch_to(w.map)
        w.map.start_requested.emit()
        w.map._start_preview_location()
        w.map._toggle_web(True)
        with self.assertRaises(RuntimeError):
            w.map.service.start()
        self.app.processEvents()
        self.assertIsNone(w.map.service.worker)
        self.assertTrue(w.map.canvas.public)
        self.assertFalse(w.map.timer.isActive())
        self.assertEqual(w.map.service.maps, {})
        self.assertEqual(w.map.store.path.parent, self.root)
        self.assertEqual(w.map.service.kibo_marks.path.parent, self.root)
        self.assertEqual(w.patrol.library.path.parent, self.root/"plans")

    def test_hidden_commands_fail_before_creating_worker(self):
        d = self.window.patrol.habitats
        for button in (d.live_button, d.selected_button, d.cards_button):
            self.assertTrue(button.isHidden())
            button.clicked.emit()
            self.assertIsNone(d.worker)
        for mode in ("field", "selected", "cards", "unexpected"):
            d.run_check(mode)
            self.assertIsNone(d.worker)
            self.assertIn("不连接", d.status.text())

    def test_batch_only_for_visible_public_starts_and_clears_on_change(self):
        d = self.window.patrol.habitats
        self.assertTrue(d.walk_button.isVisible())
        self.assertIn("1 条", d.walk_button.text())
        self.assertIn("库库 #01", d.examples.itemText(1))
        d.search.setText("库库 #02")
        self.assertFalse(d.walk_button.isVisible())
        d.search.setText("库库 #01")
        with patch.object(self.session, "example_routes", return_value=(report(self.p, True),)) as run:
            d.walk_button.clicked.emit()
            self.wait_for(lambda: d.worker is None)
        self.assertEqual(run.call_args.args[1], (self.p,))
        self.assertEqual(d.groups.count(), 1)
        self.assertIn("1/1", d.status.text())
        self.assertTrue(d.foot_button.isVisible())
        self.assertIs(d.preview.route, d.field.route)
        d.foot_button.clicked.emit()
        self.assertIs(self.window.stack.currentWidget(), self.window.map)
        self.window.map.back_to_patrol()
        self.assertEqual(d.field.point, self.p)
        d.region.setCurrentIndex(d.region.findData("fls"))
        self.assertIsNone(d.field)
        self.assertIsNone(d.preview.route)
        self.assertFalse(d.walk_results or d.run_button.isEnabled())
        self.assertTrue(d.foot_button.isHidden())
        self.assertIn("没有步行候选", d.status.text())
        d.run_check("walk")
        self.assertIsNone(d.worker)

    def test_batch_rejects_mismatched_or_partial_output(self):
        from dataclasses import replace
        d = self.window.patrol.habitats
        sample = report(self.p, True)
        for results in (None, (), (report(self.p),), (report(group(sid="wrong"), True),),
                        (replace(sample, route=replace(sample.route, region="fls")),),
                        (replace(sample, route=replace(sample.route, points=sample.route.points[:2])),),
                        (replace(sample, air=NS()),), (sample,sample)):
            d.filter.setCurrentIndex(0)
            with patch.object(self.session, "example_routes", return_value=results):
                d.walk_button.clicked.emit()
                self.wait_for(lambda: d.worker is None)
            self.assertFalse(d.walk_results)
            self.assertIn("未保留", d.status.text())
            self.assertIsNone(d.field)
            self.assertIsNone(d.preview.route)
            self.assertTrue(d.foot_button.isHidden())

    def test_batch_cancel_or_search_changed_back_while_running(self):
        from threading import Event
        d = self.window.patrol.habitats
        for cancel in (False, True):
            d.filter.setCurrentIndex(0)
            release = Event()
            def pending(*args, **kwargs):
                release.wait(2.)
                return report(self.p, True),
            with patch.object(self.session, "example_routes", side_effect=pending):
                d.walk_button.clicked.emit()
                try:
                    self.assertFalse(d.search.isEnabled() or d.groups.isEnabled())
                    if cancel:
                        d.run_button.clicked.emit()
                    else:
                        d.search.setText("其它")
                        d.search.clear()
                finally:
                    release.set()
                self.wait_for(lambda: d.worker is None)
            self.assertFalse(d.walk_results or d.field)
            self.assertIn("停止" if cancel else "未保留", d.status.text())
            self.assertTrue(d.run_button.isEnabled())

    def test_example_and_directory_preview_always_stay_public(self):
        w = self.window
        d, tab = w.patrol.habitats, w.map
        with patch.object(self.session, "example_route", return_value=report(self.p, True)):
            d.examples.activated.emit(1)
            self.wait_for(lambda: d.worker is None)
        self.assertTrue(d.foot_button.isVisible())
        d.foot_button.clicked.emit()
        self.assertIs(w.stack.currentWidget(), tab)
        self.assertTrue(tab.canvas.public)
        self.assertTrue(tab.preview_live.isHidden())
        self.assertTrue(tab.follow_button.isHidden())
        tab.back_to_patrol()
        self.assertIs(w.stack.currentWidget(), w.patrol)
        self.assertTrue(tab.canvas.public)
        w.patrol.show_map(None, group("fls", "second"))
        self.assertEqual(tab.canvas.region, "fls")
        self.assertTrue(tab.canvas.public)
        w.switch_to(w.patrol)
        self.assertIsNone(tab._preview)
        self.assertIsNone(tab.canvas.preview_route)
        self.assertTrue(tab.canvas.public)

    def test_region_search_and_return_when_narrow(self):
        w, tab = self.window, self.window.map
        w.resize(700, 560)
        w.switch_to(tab)
        for region in ("fls", "xysg"):
            tab.region_box.setCurrentIndex(tab.region_box.findData(region))
            tab.layers_button.setChecked(True)
            tab.search.setText(self.p.name)
            self.app.processEvents()
            self.assertEqual(tab.results.count(), 1)
            tab._jump_first()
            self.assertEqual(tab.canvas.selected_point.region, region)
            self.assertTrue(tab.canvas.public)
        self.assertFalse(tab.timer.isActive())

    def test_close_during_work_cancels_and_waits(self):
        from threading import Event
        d = self.window.patrol.habitats
        waiting, closed = Event(), Event()
        def check(*args, stopped, **kwargs):
            waiting.set()
            for _ in range(200):
                if stopped():
                    closed.set()
                    return
                closed.wait(.01)
        with patch.object(self.session, "example_route", side_effect=check):
            d.examples.activated.emit(1)
            self.wait_for(waiting.is_set)
            self.window.close()
            self.assertTrue(closed.is_set())
            self.assertTrue(self.window.map._map_disposed)
