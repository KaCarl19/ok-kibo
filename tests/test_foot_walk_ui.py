"""合成群落和现场回执，只通过离屏 Qt 信号测试一次试走。"""
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from src.kibo import camera, daily_search, walk_session
from src.kibo.foot_kernel import STEP
from src.kibo.habitat_patrol import Assignment, Targets
from src.kibo.patrol import Hold, PROJECTIONS, Route
from src.kibo.patrol_mesh import apc_session
from src.kibo.patrol_mesh.apc_session import FieldReport
from src.kibo.susu import SusuPoint
from src.ui.HabitatDialog import HabitatDialog
from tests.test_relief_view import Offscreen


class FootWalkUI(Offscreen):
    def setUp(self: "FootWalkUI") -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.first = SusuPoint("one", "库库", "kiboHabitat", "500304", None, "xysg", 4200., 4100., None)
        self.second = replace(self.first, sid="two", x=4210.)
        offset = STEP * 8192 / PROJECTIONS["xysg"][2]
        self.route = Route("field-preview", "往返", "xysg", ((4100., 4100.), (4100.+offset, 4100.), (4100., 4100.)))
        self.report = FieldReport("两档通过", None, self.route, self.first)
        self.day = self.enterContext(patch.object(daily_search, "game_day", return_value="第一天"))
        self.enterContext(patch.object(daily_search, "network_plan", side_effect=Hold("无路网")))
        self.connection = self.enterContext(patch.object(apc_session, "connected", side_effect=AssertionError))
        self.read = self.enterContext(patch.object(apc_session, "check"))
        self.walk = self.enterContext(patch.object(camera, "try_walk_segment", create=True, return_value="往返完成"))
        self.enterContext(patch.object(apc_session, "describe", return_value="现场核对结束"))
        plan = SimpleNamespace(folder=self.root / "terrain", lines={},
                               assignments=[Assignment(self.first), Assignment(self.second)])
        self.d = HabitatDialog(None, plan, QWidget(), session_project=self.root)
        self.d.day_check.stop()
        self.addCleanup(self._close)
        self.d.show()
        self.app.processEvents()

    def _close(self: "FootWalkUI") -> None:
        if self.d.worker is not None:
            self.d.worker.shutdown()
            self.app.processEvents()
        self.d.close()
        self.d.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.connection.assert_not_called()

    def _finish(self: "FootWalkUI") -> None:
        self.wait_for(lambda: self.d.worker is None)
        self.app.processEvents()

    def _check(self: "FootWalkUI", report: FieldReport, *, nearest: bool = False) -> None:
        self.read.return_value = ({"region": "xysg"}, report)
        button = self.d.live_button if nearest else self.d.selected_button
        button.clicked.emit()
        self._finish()

    def test_selected_click_is_explicit_background_and_single_use(self: "FootWalkUI") -> None:
        d = self.d
        d.set_compact(True)
        d.switch_mode(True, species="500304")
        d.site.setCurrentIndex(1)
        self.wait_for(lambda: d.minimumWidth() <= 420)
        d.resize(420, 710)
        self._check(self.report)
        self.assertTrue(d.try_walk_button.isVisible())
        self.assertFalse(d.try_walk_button.autoDefault())
        self.assertLessEqual(d.width(), 420)
        self.assertTrue(d.detail_panel.rect().contains(d.try_walk_button.geometry()))
        self.assertFalse(d.try_walk_button.geometry().intersects(d.practice.geometry()))
        for text in ("真实移动", "4.85", "随时停止", "青色线", "库库 #01", "9.69 米", "距群落中心"):
            self.assertIn(text, d.description.text())
        d.run_check("try_walk")
        self.walk.assert_not_called()
        calls: list[tuple[int, Path, Path, FieldReport, Targets, bool]] = []

        def segment(project: Path, folder: Path, field: FieldReport, targets: Targets, *,
                    stopped: Callable[[], bool], progress: Callable[[str], None]) -> str:
            calls.append((get_ident(), project, folder, field, targets, stopped()))
            progress("核对回程")
            return "往返完成"

        self.walk.side_effect = segment
        d.try_walk_button.clicked.emit()
        d.try_walk_button.clicked.emit()
        self._finish()
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0][0], get_ident())
        self.assertEqual(calls[0][1:], (self.root, d.plan.folder, self.report, d.policy, False))
        self.assertIs(calls[0][3], self.report)
        self.assertIn("往返完成", d.status.text())
        self.assertIn("未击杀、未捕捉", d.status.text())
        self.assertIn("核对现场", d.status.text())
        self.assertIsNone(d.preview.route)
        self.assertNotIn("可试走", d.description.text())
        self.assertTrue(d.try_walk_button.isHidden())
        d.try_walk_button.clicked.emit()
        self.walk.assert_called_once()

    def test_real_review_identity_without_an_agent_or_game(self: "FootWalkUI") -> None:
        d = self.d
        frames = SimpleNamespace(session=8, source=(3, 4.), window=(7, 1280, 720))
        self.enterContext(patch.object(walk_session, "_latest", None))
        self.enterContext(patch.object(walk_session, "game_day", return_value=self.day.return_value))
        walk_session.remember(self.report, d.policy, frames, self.day.return_value)
        self._check(self.report)

        def consume(project: Path, folder: Path, field: FieldReport, targets: Targets, *,
                    stopped: Callable[[], bool], progress: Callable[[str], None]) -> str:
            review = walk_session.consume(field, targets)
            review.verify(frames)
            return "原始报告一致"

        self.walk.side_effect = consume
        d.try_walk_button.clicked.emit()
        self._finish()
        self.assertIn("原始报告一致", d.status.text())
        with self.assertRaises(Hold):
            walk_session.consume(self.report, d.policy)

    def test_nearest_must_be_visible_and_current(self: "FootWalkUI") -> None:
        d = self.d
        other = replace(self.report, point=self.second)
        d.search.setText("one")
        self._check(other, nearest=True)
        self.assertTrue(d.try_walk_button.isHidden())
        d.search.clear()
        self._check(other, nearest=True)
        self.assertEqual(d.current_point(), self.second)
        self.assertTrue(d.try_walk_button.isVisible())
        d.groups.setCurrentRow(0)
        d.groups.setCurrentRow(1)
        d.try_walk_button.clicked.emit()
        self.walk.assert_not_called()

    def test_no_examples_wrong_target_or_incomplete_routes(self: "FootWalkUI") -> None:
        d = self.d
        for report in (replace(self.report, route=None), replace(self.report, point=self.second),
                       replace(self.report, example=self.first),
                       replace(self.report, route=replace(self.route, points=((1., 2.), (9., 3.), (1., 2.)))),
                       replace(self.report, route=replace(self.route, points=self.route.points[:2])),
                       replace(self.report, route=replace(self.route, key="sample-preview")),
                       replace(self.report, route=replace(self.route, key="drawn-preview/1"))):
            with self.subTest(report=report):
                self._check(report)
                self.assertTrue(d.try_walk_button.isHidden())
        with patch.object(apc_session, "example_route", return_value=self.report):
            d.run_check("example")
            self._finish()
        self.assertTrue(d.try_walk_button.isHidden())
        d.offline = True
        d.run_check("selected")
        self.assertIsNone(d.worker)
        self.walk.assert_not_called()

    def test_scope_day_page_and_route_replacement_invalidate(self: "FootWalkUI") -> None:
        d = self.d
        self._check(self.report)
        d.search.setText("库")
        d.search.clear()
        self.assertTrue(d.try_walk_button.isHidden())
        self._check(self.report)
        d.hide()
        d.show()
        self.assertTrue(d.try_walk_button.isHidden())
        self._check(self.report)
        self.day.return_value = "次日"
        d._check_day()
        self.assertTrue(d.try_walk_button.isHidden())
        self._check(self.report)
        d.preview.route = replace(self.route)
        d.try_walk_button.clicked.emit()
        self.assertTrue(d.try_walk_button.isHidden())
        self._check(self.report)
        d.offline = True
        d.try_walk_button.clicked.emit()
        self.walk.assert_not_called()

    def test_stale_field_reply_never_enables_walk(self: "FootWalkUI") -> None:
        d = self.d
        for invalidation in ("day", "page", "scope", "offline", "folder"):
            with self.subTest(invalidation=invalidation):
                self.read.return_value = ({"region": "xysg"}, self.report)
                d.selected_button.clicked.emit()
                if invalidation == "day":
                    self.day.return_value = "次日"
                elif invalidation == "page":
                    d.hide()
                    d.show()
                elif invalidation == "scope":
                    d.search.setText("库")
                    d.search.clear()
                elif invalidation == "offline":
                    d.offline = True
                else:
                    d.plan.folder = self.root / "other"
                self._finish()
                self.assertTrue(d.try_walk_button.isHidden())
                d.offline = False
        self.walk.assert_not_called()

    def test_deadline_and_explicit_recheck(self: "FootWalkUI") -> None:
        d = self.d
        self._check(self.report)
        self.assertIsNotNone(d._walk_offer)
        d._walk_offer = replace(d._walk_offer, checked_at=d._walk_offer.checked_at - 120.)
        d._check_day()
        self.assertTrue(d.try_walk_button.isHidden())
        self.assertIn("失效", d.status.text())
        d.try_walk_button.clicked.emit()
        self.walk.assert_not_called()
        self._check(self.report)
        self.assertTrue(d.try_walk_button.isVisible())

    def test_result_queued_before_cancel_is_not_displayed(self: "FootWalkUI") -> None:
        self._check(self.report)
        d = self.d
        d.try_walk_button.clicked.emit()
        self.assertTrue(d.worker.wait(2000))
        d.run_button.clicked.emit()
        self._finish()
        self.assertIn("已停止", d.status.text())
        self.assertNotIn("往返完成", d.status.text())
        self.walk.assert_called_once()

    def test_stop_hide_and_rollover_ignore_late_success(self: "FootWalkUI") -> None:
        d = self.d
        for stop in ("button", "hide", "day", "filter"):
            with self.subTest(stop=stop):
                release = Event()
                cancelled = Event()

                def pending(*args: object, stopped: Callable[[], bool], progress: Callable[[str], None]) -> str:
                    progress("正在折返")
                    release.wait(3.)
                    if stopped():
                        cancelled.set()
                    progress("迟到的成功提示")
                    return "往返成功"

                self.walk.side_effect = pending
                self._check(self.report)
                d.try_walk_button.clicked.emit()
                try:
                    self.wait_for(lambda: d.status.text() == "正在折返")
                    self.assertEqual(d.run_button.text(), "停止")
                    if stop == "button":
                        d.run_button.clicked.emit()
                    elif stop == "hide":
                        d.hide()
                        d.show()
                    elif stop == "day":
                        self.day.return_value = "第二天"
                        d._check_day()
                    else:
                        d.search.setText("库")
                finally:
                    release.set()
                    self._finish()
                self.assertTrue(cancelled.is_set())
                self.assertNotIn("成功", d.status.text())
                self.assertTrue(d.try_walk_button.isHidden())
        self.assertEqual(self.walk.call_count, 4)

    def test_failure_does_not_retry_or_claim_success(self: "FootWalkUI") -> None:
        for count, error in enumerate((Hold("位置变化"), RuntimeError("private")), 1):
            self.walk.side_effect = error
            self._check(self.report)
            self.d.try_walk_button.clicked.emit()
            self._finish()
            self.assertIn("试走中止", self.d.status.text())
            self.assertNotIn("private", self.d.status.text())
            self.d.try_walk_button.clicked.emit()
            self.assertIsNone(self.d.worker)
            self.assertEqual(self.walk.call_count, count)
