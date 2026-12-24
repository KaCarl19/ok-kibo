"""寻踪原窗口的点选、切换、地图回看与只读距离，不访问玩家数据。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import habitat_patrol, susu
from src.kibo.patrol import Route, PROJECTIONS
from src.kibo.patrol_mesh import apc_session as session
from src.kibo.patrol_mesh.apc_entry import Capture
from tests.test_relief_view import Offscreen


def group(region="xysg", sid="first"):
    return susu.SusuPoint(sid, "库库", "kiboHabitat", "500304", None, region, 4196., 4096., None)


def report(point, sample=False):
    route = Route("sample-preview" if sample else "field-preview", "测试首段", point.region,
                  ((4096., 4096.), (4115., 4096.), (4096., 4096.)))
    return session.FieldReport("测试往返", None, route, point)


class Distances(TestCase):
    def test_direction_is_from_player_not_from_camera(self):
        from src.ui.MapTab import _preview_distances
        for region in ("xysg","fls"):
            point = group(region)
            route = report(point, True).route
            fix = Capture(9, 20.05, 20., region, (4096.,4096.), PROJECTIONS[region][2]/8192, True, None)
            text = _preview_distances(point, route, fix, 9, 20.65)
            self.assertIn("起点约 2 米内", text)
            self.assertIn("折返东", text)
            self.assertIn(f"群落东 {100*fix.scale:.0f} 米", text)
            self.assertNotIn("到达", text)
            for x, y, bearing in ((0,-50,"北"), (40,-40,"东北"), (-40,40,"西南"), (0,50,"南")):
                target = replace(point, x=4096.+x, y=4096.+y)
                self.assertIn("群落"+bearing, _preview_distances(target, None, fix, 9, 20.2))

    def test_invalid_samples_never_keep_numbers_on_screen(self):
        from src.ui.MapTab import _preview_distances
        point = group()
        route = report(point, True).route
        fix = Capture(9, 20.05, 20., "xysg", (4096.,4096.), PROJECTIONS["xysg"][2]/8192, True, None)
        for edit in (dict(valid=1), dict(valid=False), dict(region="fls"), dict(received=20.151),
                     dict(received=20.21), dict(received=19.9), dict(generation=True), dict(generation=10),
                     dict(xy=(float("nan"),1.)), dict(scale=True), dict(scale=1.), dict(frame=None)):
            with self.subTest(edit=edit):
                self.assertEqual(_preview_distances(point, route, replace(fix, **edit), 9, 20.2), "")
        for now in (20.650001, float("nan"), 20.049):
            self.assertEqual(_preview_distances(point, route, fix, 9, now), "")
        self.assertEqual(_preview_distances(point, replace(route, region="fls"), fix, 9, 20.2), "")


class SelectedPreview(Offscreen):
    def setUp(self):
        from src.ui import PatrolTab
        root = Path(self.enterContext(TemporaryDirectory()))
        self.page = PatrolTab.PatrolTab(root)
        self.addCleanup(self.cleanup_widget, self.page)
        self.points = [group(), replace(group(sid="second"), x=4300.), group("fls")]
        plan = NS(folder=root, assignments=[habitat_patrol.Assignment(p) for p in self.points], lines={})
        self.enterContext(patch.object(habitat_patrol, "Survey", return_value=plan))
        self.enterContext(patch.object(susu, "load", return_value=object()))
        self.enterContext(patch.object(PatrolTab, "tile", return_value=PatrolTab.QPixmap()))
        self.enterContext(patch.dict(session.STARTS, {("xysg", "second"): (0.,0.)}, clear=True))
        self.jump = self.enterContext(patch.object(self.page, "show_map"))
        self.forbidden = self.enterContext(patch.object(session, "connected", side_effect=AssertionError("真实连接")))
        self.page.resize(990,708)
        self.page.show()
        self.page.open_survey()
        self.d = self.page.habitats
        self.settle()

    def settle(self):
        for _ in range(9):
            self.app.processEvents()

    def completed(self):
        self.wait_for(lambda: self.d.worker is None)
        self.settle()
        self.forbidden.assert_not_called()

    def test_today_button_scopes_confirmed_and_suspect_without_counting_scans(self) -> None:
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from tests.test_daily_shortlist import RESET

        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: RESET)
        store.observe("xysg", 500., 400., False, frame_key=1)
        store.observe("fls", 900., 300., True, frame_key=2)            # 只闪过一下，不提
        for i in range(12):
            store.observe("fls", 600., 900., True, frame_key=3 + i, source="小地图多方位交会", radius=8)
        service = MapService(store)
        before = store.path.read_bytes()
        self.d.region.setCurrentIndex(0)
        summary = self.d._today_marks(service)
        self.assertEqual((summary.confirmed, summary.suspect, summary.scanned), (1, 1, 0))
        self.assertEqual("今天看到 1 只，可能还有 1 只", self.d.marks.text())
        self.d.region.setCurrentIndex(self.d.region.findData("fls"))
        self.assertNotIn("看到 1", self.d.marks.text())
        self.assertEqual(self.d._today_marks(service).total, 1)
        self.assertEqual("今天看到 0 只，可能还有 1 只", self.d.marks.text())
        self.assertEqual(store.path.read_bytes(), before)
        self.assertIsNone(service.worker)

    def test_today_button_says_the_same_number_as_the_map(self) -> None:
        """星旁边 5 米又交出一处来的，地图上不另算一只，这里也不算。"""
        from apmap.bsm.render import METERS_PER_PIXEL
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from tests.test_daily_shortlist import RESET

        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: RESET)
        for i in range(12):
            store.observe("fls", 600., 900., True, frame_key=i, source="小地图多方位交会", radius=8)
        store.data["marks"].append({**store.observe("fls", 2000., 900., False, frame_key=20), "id": "star", "x": 600. + 5 / METERS_PER_PIXEL["fls"], "y": 900.})
        self.d.region.setCurrentIndex(self.d.region.findData("fls"))
        self.d._today_marks(MapService(store))
        self.assertEqual("今天看到 2 只", self.d.marks.text())

    def test_today_marks_roll_at_four_not_last_fraction_before_four(self) -> None:
        from math import nextafter
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from tests.test_daily_shortlist import RESET

        now = nextafter(RESET, 0.)
        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: now)
        store.observe("xysg", 5., 6., False)
        service = MapService(store)
        self.assertEqual(self.d._today_marks(service).confirmed, 1)
        now = RESET
        self.assertEqual(self.d._today_marks(service).total, 0)
        now -= 1
        self.assertIsNone(self.d._today_marks(service))
        self.assertNotIn("可能还有", self.d.marks.text())

    def test_mark_start_requires_readable_current_snapshot_and_never_replays(self) -> None:
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from tests.test_daily_shortlist import RESET

        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: RESET)
        mark = store.observe("xysg", 500., 400., False)
        read = Mock(return_value=(False, "未开启定位"))
        page = NS(service=MapService(store), daily_marking=read)
        with patch.object(self.d, "_map_page", return_value=page):
            for error in (OSError(), RuntimeError(), [mark, dict(mark, x=1200.)]):
                with self.subTest(error=type(error)), patch.object(store, "marks", side_effect=[error, []]):
                    self.d._mark_status(start=True)
                    self.assertFalse(self.d.mark_button.isEnabled())
                    self.assertIn("无法核对", self.d.status.text())
                    self.assertNotIn("看到 1", self.d.marks.text())
            read.assert_not_called()
            self.d._mark_status()
            read.assert_called_once_with(start=False)
            self.assertTrue(self.d.mark_button.isEnabled())
            self.assertIn("今天看到 1 只", self.d.marks.text())
            read.return_value = (True, "已开启")
            self.d.mark_button.clicked.emit()
            read.assert_called_with(start=True)
            self.assertEqual(read.call_count, 2)
            self.assertFalse(self.d.mark_button.isEnabled())
            self.assertEqual(self.d.mark_button.text(), "标记已开启")
        self.forbidden.assert_not_called()

    def test_missing_map_service_clears_last_count_and_blocks_start(self) -> None:
        page = NS(daily_marking=Mock())
        self.d.marks.setText("今天看到 9 只，可能还有 1 只")
        with patch.object(self.d, "_map_page", return_value=page):
            self.d._mark_status(start=True)
            self.d.show_marks()
        self.assertFalse(self.d.mark_button.isEnabled())
        self.assertNotIn("看到 9", self.d.marks.text())
        self.assertIn("无法核对", self.d.status.text())
        page.daily_marking.assert_not_called()
        self.jump.assert_not_called()

    def test_today_button_holds_on_unreadable_or_conflicting_rows(self) -> None:
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from tests.test_daily_shortlist import RESET

        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: RESET)
        mark = store.observe("xysg", 500., 400., False)
        service = MapService(store)
        with patch.object(self.d, "_map_page", return_value=NS(service=service)):
            self.d._today_marks(service)
            for error in (OSError(), [mark, dict(mark, x=1200.)]):
                with self.subTest(error=type(error)), patch.object(store, "marks", side_effect=[error, []]):
                    self.d.show_marks()
                    self.assertIn("无法核对", self.d.status.text())
                    self.assertNotIn("看到 1", self.d.marks.text())
        self.jump.assert_not_called()

    def test_cycle_preserves_valid_site_when_toggling_lineage_and_switching_tabs(self):
        d = self.d
        self.page.open_mode(True)
        self.assertIn("不会使用彩色星结卡", d.card_notice.text())
        self.assertIn("滚轮", d.card_notice.text())
        self.assertIn("10 分钟", d.scope.text())
        self.assertFalse(d.practice.isEnabled())
        self.assertTrue(d.preview.isHidden())
        d.species.setCurrentIndex(d.species.findData("500304"))
        target = self.points[1]
        key = target.region, target.sid
        d.site.setCurrentIndex(next(i for i in range(d.site.count()) if d.site.itemData(i) == key))
        for family in (False, True):
            d.family.setChecked(family)
            self.assertEqual(d.policy.site, key)
            self.assertEqual([r.point for r in d.visible_rows], [target])
            self.assertIs(d.current_point(), target)
        self.page.open_mode(False)
        self.assertEqual(d.groups.count(), len(self.points))
        self.assertTrue(d.practice.isHidden() and d.cards_button.isHidden())
        self.page.open_mode(True)
        self.assertEqual(d.policy.site, key)
        self.assertIs(d.current_point(), target)
        self.assertTrue(d.practice.isEnabled())

    def test_card_review_can_be_stopped_even_before_selecting_a_species(self):
        d = self.d
        self.page.open_mode(True)
        self.assertFalse(d.run_button.isEnabled())
        started, release = Event(), Event()

        def reading(project, *, stopped, progress, compare):
            started.set()
            release.wait(2.)
            return "测试结束"

        with patch.object(session, "check_menu", side_effect=reading) as check:
            d.cards_button.clicked.emit()
            try:
                self.assertTrue(started.wait(1.))
                self.assertTrue(check.call_args.kwargs["compare"])
                self.assertTrue(d.run_button.isEnabled())
                self.assertIn("停止", d.run_button.text())
                d.run_button.clicked.emit()
                self.assertTrue(d.worker.cancel.is_set())
            finally:
                release.set()
                self.completed()
        self.assertIn("已停止", d.status.text())

        self.assertFalse(d.run_button.isEnabled())
        self.assertTrue(d.cards_button.isEnabled())

    def test_empty_selection_and_repeated_actions_are_safe(self: "SelectedPreview") -> None:
        from types import SimpleNamespace

        dialog = self.d
        dialog.groups.clear()
        dialog.show_group(-1)
        self.assertIsNone(dialog.current_point())
        dialog.show_network()
        dialog.locate_current()
        dialog.preview_foot()
        dialog._next_stop()
        self.assertIsNone(dialog.worker)

        worker = SimpleNamespace(cancel=Event(), mode="survey")
        dialog.worker = worker
        try:
            dialog.run_button.clicked.emit()
            dialog.run_button.clicked.emit()
            dialog.cards_button.clicked.emit()
            self.assertTrue(worker.cancel.is_set())
        finally:
            dialog.worker = None

    def test_daily_mode_never_launches_a_hidden_card_review(self):
        with patch.object(session, "check_menu", return_value="不应读取") as check:
            self.assertTrue(self.d.cards_button.isHidden())
            self.d.cards_button.clicked.emit()
            self.completed()
            check.assert_not_called()

    def test_drawing_keeps_region_and_verified_preview_only_until_reset(self):
        from src.kibo import daily_search as ds
        from src.kibo.mesh_sketch import Drafts
        from tests.test_daily_shortlist import RESET
        d = self.d
        store = Drafts()
        for r in ("fls", "xysg"):
            store.commit(r, [(4000., 4000.), (4100., 4000.)])
        now = RESET - 1
        with patch.object(ds, "time", NS(time=lambda: now)), \
                patch.object(ds.drafts, "snapshot", side_effect=store.snapshot), \
                patch.object(ds, "check_drawn", return_value=("模拟成功",)) as check:
            d.source.setCurrentIndex(1)
            d.groups.setCurrentRow(d.regions.index("fls"))
            d.run_button.clicked.emit()
            self.completed()
            check.assert_called_once()
            self.assertEqual(d.preview.route.region, "fls")
            self.assertIsNotNone(d.guidance_for(d.preview.route, None))
            d.refresh()
            self.assertEqual(d.preview.route.region, "fls")
            self.assertIsNotNone(d.guidance_for(d.preview.route, None))
            now = RESET
            d.day_check.timeout.emit()
            self.assertIsNone(d.checked_drawing)
            self.assertEqual(d.drawn.day, ds.game_day())
            self.assertEqual(d.preview.route.region, "fls")
            self.assertIsNone(d.guidance_for(d.preview.route, None))
            self.assertIn("04:00", d.status.text())
            self.assertIn("重新预检", d.status.text())
            d.locate.clicked.emit()
            self.jump.assert_called_once_with(d.preview.route)

    def test_example_chooses_matching_id_and_shows_only_static_route(self):
        d = self.d
        self.assertEqual(d.examples.count(), 2)
        target = self.points[1]
        answer = report(target, True)
        self.assertNotEqual(d.groups.item(0).text(), d.groups.item(1).text())
        with patch.object(session, "example_route", return_value=answer) as check, patch.object(session,"check") as live:
            d.examples.activated.emit(1)
            self.completed()
            live.assert_not_called()
            self.assertEqual(check.call_args.args[1], target)
        self.assertIn("公开起点", d.description.text())
        self.assertIn("#02", d.description.text())
        self.assertIs(d.preview.route, answer.route)
        self.assertEqual(d.preview.focus_point[1:], (target.x, target.y))
        d.foot_button.clicked.emit()
        self.jump.assert_called_once_with(answer.route,target)
        d.groups.setCurrentRow(0)
        self.assertIsNone(d.field)
        self.assertTrue(d.foot_button.isHidden())
        self.assertIsNone(d.preview.route)
        d.region.setCurrentIndex(d.region.findData("fls"))
        self.assertTrue(d.examples.isHidden())

    def test_selection_and_origin_must_both_match_returned_route(self):
        d = self.d
        d.groups.setCurrentRow(1)
        target = d.current_point()
        evidence = dict(region=target.region, continuous_frames=14, duration=3.5, latency_ms=24,
                        label="步行提示", votes=14, signals=0)
        for response in (report(self.points[0]), report(target, True), report(target)):
            with patch.object(session, "check", return_value=(evidence, response)) as check:
                d.selected_button.clicked.emit()
                self.completed()
                self.assertEqual(check.call_args.kwargs["selection"], target)
                self.assertEqual(check.call_args.kwargs["targets"], d.policy)
                if response.point != target or response.route.key == "sample-preview":
                    self.assertIsNone(d.field)
                    self.assertTrue(d.foot_button.isHidden())
                else:
                    self.assertIs(d.field, response)
                    self.assertIn("核对时的位置", d.description.text())

    def test_changing_row_while_working_or_cancel_drops_candidate(self):
        d = self.d
        for cancel in (True, False):
            released = Event()
            def pending(folder, point, targets, **kwargs):
                released.wait(1.)
                return report(point, True)
            with patch.object(session, "example_route", pending):
                d.examples.activated.emit(1)
                try:
                    self.assertFalse(d.selected_button.isEnabled() or d.examples.isEnabled() or d.groups.isEnabled())
                    if cancel:
                        d.run_button.clicked.emit()
                    else:
                        d.groups.setCurrentRow(0)
                        d.groups.setCurrentRow(1)
                finally:
                    released.set()
                    self.completed()
                self.assertIsNone(d.field)
                self.assertTrue(d.foot_button.isHidden())
                self.assertIn("停止" if cancel else "变化", d.status.text())

    def test_foreign_scope_excludes_example_and_selected_request(self):
        d = self.d
        d.species.setCurrentIndex(d.species.findData("500304"))
        d.site.setCurrentIndex(next(i for i in range(d.site.count()) if d.site.itemData(i) == ("xysg","first")))
        self.assertEqual([r.point for r in d.visible_rows], [self.points[0]])
        d.groups.setCurrentRow(1)
        self.assertIsNone(d.current_point())
        self.assertTrue(d.examples.isHidden())
        with patch.object(session, "check") as check:
            d.selected_button.clicked.emit()
            self.completed()
            check.assert_not_called()
        self.assertIn("范围", d.status.text())

    def test_compact_does_not_overlap_list_image_description_or_footer(self):
        from PySide6.QtCore import QPoint, QRect
        d = self.d
        self.page.open_mode(True)
        d.species.setCurrentIndex(d.species.findData("500304"))
        d.count.setText("显示 1582 处")
        d.foot_button.show()
        d.status.setText("公开起点的往返距离和折返点只供试算，不代表已到达。" * 3)
        for width in (990, 740, 500, 420, 1140, 420):
            self.page.resize(width, 708)
            self.settle()
            self.assertLessEqual(self.page.view.width(), self.page.viewport().width(), width)
            widgets = (d.groups, d.preview, d.description, d.card_notice, d.practice, d.locate, d.status,
                       d.selected_button, d.live_button, d.run_button, d.cards_button, d.filter, d.search,
                       d.count, d.examples, d.foot_button, d.air_button, d.network)
            self.assertTrue(all(w.isVisible() for w in widgets))
            rects = [QRect(w.mapTo(d, QPoint()), w.size()) for w in widgets]
            for i, a in enumerate(rects):
                self.assertTrue(d.rect().contains(a), (width, i, a))
                for j, b in enumerate(rects[i+1:], i+1):
                    self.assertFalse(a.intersects(b), (width, i, j, a, b))


class NearestEntryTests(Offscreen):
    """使用真正的短线复核和范围过滤，模拟本机已在运行的定位。"""

    def setUp(self):
        from threading import RLock
        from tests import test_daily_shortlist as fixtures
        from src.kibo import daily_search as ds
        from src.ui import HabitatDialog as ui, PatrolTab
        self.ds = ds
        self.stamp = fixtures.RESET+3.1
        self.enterContext(patch.object(ds, "time", NS(time=lambda:self.stamp)))
        self.enterContext(patch.object(ui, "time", NS(time=lambda:self.stamp)))
        data = fixtures.DailyShortlist()
        data.setUp()
        trial = fixtures.line()
        batch = data.check({"xysg":[trial], "fls":[fixtures.line("fls")]})
        self.svc = svc = NS(_lock=RLock(), worker=object(), generation=1, restart_requested=False,
                           _pending_locator_reset=None, state=lambda:NS(notice=self.notice), special_alerts=None)
        self.notice = None
        self.running = self.enterContext(patch("src.kibo.map_service.MapService.running", return_value=svc))
        self.snapshot = self.enterContext(patch("src.kibo.patrol_mesh.apc_entry.snapshot",
                                                return_value=data.fix(fixtures.GATE)))
        self.enterContext(patch.object(PatrolTab, "tile", return_value=PatrolTab.QPixmap()))
        self.opened = []
        d = self.d = ui.HabitatDialog(None, data.survey, PatrolTab.Preview(),
                                      locate=lambda *args:self.opened.append(args))
        from PySide6.QtCore import QEvent
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(d.deleteLater)
        self.addCleanup(d.close)
        d.checked_network = data.plan
        d._set_lines(ds.shortlist(data.plan,batch),batch)
        d.filter.setCurrentIndex(2)
        d.show()
        self.app.processEvents()
        self.assertTrue(d.nearest.isVisible())
        self.assertEqual(d.groups.count(),6)

    def test_preserves_visible_range_and_opens_the_matching_whole_line(self):
        d = self.d
        d.search.setText("#03")
        self.assertEqual(d.groups.count(),2)
        d.nearest.clicked.emit()
        self.assertTrue(d.nearest.isHidden())
        self.assertEqual(d.lines.currentData(), 1)
        self.assertEqual((d.current_point().region,d.current_point().sid), ("xysg","b"))
        self.assertEqual(d.search.text(),"#03")
        self.assertIn("入口图标",d.status.text())
        d.network.clicked.emit()
        route, point = self.opened[-1]
        guide = d.guidance_for(route, point)
        self.assertEqual(guide.stations, (1,3))
        self.assertEqual(guide.index,0)
        self.assertEqual(guide.section.groups,(("a","ab"),("b",)))
        self.assertIsNone(d.guidance_for(replace(route,name="其它路线"),point))
        self.stamp += 86400
        self.assertIsNone(d.guidance_for(route,point))
        d.show_network()
        self.assertEqual(len(self.opened), 1)
        self.assertIsNone(d._short_batch)
        self.assertTrue(d.nearest.isHidden())

    def test_revalidates_read_before_displaying_nearest_entry(self):
        original = self.ds.nearest_entry
        for reason in ("reset", "notice", "time", "worker", "identity"):
            self.notice = None
            self.svc._pending_locator_reset = None
            self.running.return_value = self.svc
            self.stamp = self.snapshot.return_value.frame + .1
            def change(*args, **kwargs):
                selected = original(*args, **kwargs)
                if reason=="notice":
                    self.notice = "特殊提示"
                elif reason=="time":
                    self.stamp += .7
                elif reason=="worker":
                    self.svc.worker = object()
                elif reason=="identity":
                    self.running.return_value = None
                else:
                    self.svc._pending_locator_reset = object()
                return selected
            with self.subTest(reason=reason), patch.object(self.ds,"nearest_entry",side_effect=change) as read:
                self.d.nearest.clicked.emit()
                read.assert_called_once()
                self.assertEqual(self.d.lines.currentIndex(),0)
                self.assertNotIn("入口图标",self.d.status.text())

    def test_offline_and_missing_service_never_create_a_connection(self):
        self.running.return_value = None
        with patch("src.kibo.map_service.MapService.start") as start:
            self.d.nearest.clicked.emit()
            self.assertIn("开启定位",self.d.status.text())
            self.d.offline = True
            self.d.refresh()
            self.assertTrue(self.d.nearest.isHidden())
            self.d._nearest_entry()
            self.snapshot.assert_not_called()
            start.assert_not_called()
