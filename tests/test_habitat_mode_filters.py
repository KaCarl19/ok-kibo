"""用内存路网和手动发送的线程信号复核寻踪筛选，不启动后台任务。"""
from dataclasses import replace
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from src.kibo import daily_search
from src.kibo.lineage import SPECIES
from src.kibo.patrol import Hold
from src.ui.HabitatDialog import HabitatDialog, REMOTE, SurveyThread, WALK
from tests import test_daily_shortlist as fixture
from tests.test_relief_view import Offscreen


class HabitatModeFilters(Offscreen):
    def setUp(self: "HabitatModeFilters") -> None:
        self.clock = self.enterContext(patch.object(daily_search, "time"))
        self.clock.time.return_value = fixture.RESET + 5
        self.enterContext(patch.object(SurveyThread, "start", autospec=True))
        self.data = fixture.DailyShortlist()
        self.data.setUp()
        self.enterContext(patch.dict(SPECIES, {"500044": ("合成群落", *SPECIES["500044"][1:])}))
        self.d = HabitatDialog(None, self.data.survey, QWidget())
        self.d.day_check.stop()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.d.deleteLater)
        self.addCleanup(self.d.close)

    def _start(self: "HabitatModeFilters") -> SurveyThread:
        self.d.run_check(self.d.primary_mode())
        worker = self.d.worker
        self.assertIsInstance(worker, SurveyThread)
        return worker

    def _survey(self: "HabitatModeFilters", *, empty: bool = False, near: bool = False) -> None:
        worker = self._start()
        self.assertEqual(worker.mode, "survey")
        rows = {} if empty else {"xysg": [replace(fixture.line(), near=near)]}
        worker.ready.emit(self.data.check(rows, plan=worker.selection))
        worker.finished.emit()
        self.assertIs(self.d.checked_network, worker.selection)

    def _assert_reset(self: "HabitatModeFilters") -> None:
        d = self.d
        self.assertEqual(d.filter.currentText(), "全部栖息地")
        self.assertIsNone(d.checked_network)
        self.assertIsNone(d._short_batch)
        self.assertFalse(d.trials or d.shortcuts or d._line_index or d.nearby)
        self.assertTrue(d.lines.isHidden() and d.next_stop.isHidden() and d.nearest.isHidden())
        self.assertIsNone(d.preview.route)

    def test_daily_round_trip_drops_short_lines_and_accepts_a_fresh_check(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey()
        self.assertEqual(d.filter.currentText(), "小段路线模拟通过")
        self.assertEqual(d.groups.count(), 3)
        d.lines.setCurrentIndex(1)
        d.groups.setCurrentRow(2)
        point = d.current_point()
        d.switch_mode(True)
        self.assertEqual(d.groups.count(), 0)
        d.switch_mode(False)
        self._assert_reset()
        self.assertEqual(d.groups.count(), len(self.data.survey.assignments))
        self.assertEqual(d.current_point(), point)
        self._survey()
        self.assertEqual(d.groups.count(), 3)
        self.assertEqual(d.lines.currentIndex(), 0)

    def test_nearby_and_cycle_filters_reset_without_losing_species_or_site(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey(near=True)
        d.filter.setCurrentIndex(5)
        self.assertEqual(d.groups.count(), 3)
        d.switch_mode(True, species="500044")
        d.family.setChecked(False)
        d.site.setCurrentIndex(2)
        site = d.site.currentData()
        self.assertTrue(site)
        d.filter.setCurrentIndex(6)
        d.switch_mode(False)
        self._assert_reset()
        d.switch_mode(True)
        self._assert_reset()
        self.assertEqual(d.policy.site, site)
        self.assertFalse(d.family.isChecked())
        self.assertEqual(d.groups.count(), 1)

    def test_valid_empty_batch_and_empty_search_stay_empty(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey()
        self._survey(empty=True)
        self.assertEqual(d.filter.currentIndex(), 2)
        self.assertEqual(d.groups.count(), 0)
        d.search.setText("不存在的编号")
        d.switch_mode(True)
        d.switch_mode(False)
        self._assert_reset()
        self.assertEqual(d.search.text(), "不存在的编号")
        self.assertEqual(d.groups.count(), 0)
        self.assertIsNone(d.current_point())
        d.search.clear()
        self.assertEqual(d.groups.count(), 10)

    def test_independent_filters_keep_their_scope_and_action(self: "HabitatModeFilters") -> None:
        d = self.d
        d.region.setCurrentIndex(d.region.findData("fls"))
        for index, mode in ((3, "survey"), (4, "survey"), (REMOTE, "remote"), (WALK, "walk")):
            with self.subTest(index=index):
                d.filter.setCurrentIndex(index)
                before = d.groups.count(), d.run_button.isEnabled()
                d.switch_mode(True)
                d.switch_mode(False)
                self.assertEqual(d.regions, ("fls",))
                self.assertEqual(d.filter.currentIndex(), index)
                self.assertEqual(d.primary_mode(), mode)
                self.assertEqual((d.groups.count(), d.run_button.isEnabled()), before)

    def test_changed_region_and_game_day_clear_the_active_filter(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey()
        d.region.setCurrentIndex(d.region.findData("xysg"))
        self._assert_reset()
        self.assertEqual(d.groups.count(), 5)
        self._survey()
        self.clock.time.return_value = fixture.RESET + 86400
        d.day_check.timeout.emit()
        self._assert_reset()
        self.assertEqual(d.groups.count(), 5)
        self.assertIn("04:00", d.status.text())

    def test_failed_recheck_cannot_keep_an_old_preview(self: "HabitatModeFilters") -> None:
        self._survey()
        with patch.object(daily_search, "network_plan", side_effect=Hold("目录变化")):
            self.d.run_check()
        self.assertIsNone(self.d.worker)
        self._assert_reset()
        self.assertIn("路网", self.d.status.text())

    def test_reset_before_or_after_ready_discards_the_batch(self: "HabitatModeFilters") -> None:
        d = self.d
        for ready_first in (False, True):
            with self.subTest(ready_first=ready_first):
                self.clock.time.return_value = fixture.RESET + 5
                d.filter.setCurrentIndex(2)
                worker = self._start()
                batch = self.data.check({"xysg": [fixture.line()]}, plan=worker.selection)
                if ready_first:
                    worker.ready.emit(batch)
                    self.assertEqual(d.groups.count(), 3)
                self.clock.time.return_value = fixture.RESET + 86400
                d.day_check.timeout.emit()
                if not ready_first:
                    worker.ready.emit(batch)
                worker.finished.emit()
                self._assert_reset()
                self.assertIn("重新检查", d.status.text())

    def test_hidden_filter_resets_without_switching_away_from_drawing(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey()
        with patch.object(daily_search, "drawn_plan", side_effect=Hold("没有草稿")):
            d.source.setCurrentIndex(1)
            d.switch_mode(True)
            d.switch_mode(False)
            self.assertEqual(d.primary_mode(), "drawn")
            self.assertFalse(d.run_button.isEnabled())
            self.assertFalse(d.visible_rows)
            d.source.setCurrentIndex(0)
        self._assert_reset()
        self.assertEqual(d.groups.count(), 10)

    def test_cancel_and_late_signals_cannot_affect_the_next_check(self: "HabitatModeFilters") -> None:
        d = self.d
        self._survey()
        old = self._start()
        result = self.data.check({"xysg": [fixture.line()]}, plan=old.selection)
        d.switch_mode(True)
        self.assertFalse(d.cycling)
        d.run_check()
        old.ready.emit(result)
        old.finished.emit()
        self._assert_reset()
        d.switch_mode(True)
        d.switch_mode(False)
        d.filter.setCurrentIndex(REMOTE)
        current = self._start()
        message = d.status.text()
        old.ready.emit(result)
        old.failed.emit("上次失败")
        old.finished.emit()
        self.assertIs(d.worker, current)
        self.assertFalse(d.remote_checked or d.remote)
        self.assertEqual(d.status.text(), message)
        current.ready.emit(())
        current.finished.emit()
        self.assertTrue(d.remote_checked)
        self.assertEqual(d.groups.count(), 0)

    def test_region_round_trip_invalidates_pending_results(self: "HabitatModeFilters") -> None:
        d = self.d
        for index in (2, REMOTE):
            with self.subTest(index=index):
                d.filter.setCurrentIndex(index)
                worker = self._start()
                result = self.data.check({"xysg": [fixture.line()]}, plan=worker.selection) if index == 2 else ()
                d.region.setCurrentIndex(1)
                d.region.setCurrentIndex(0)
                message = d.status.text()
                worker.progress.emit("旧范围的进度")
                self.assertEqual(d.status.text(), message)
                worker.ready.emit(result)
                worker.finished.emit()
                self.assertFalse(d.remote_checked or d.remote or d.shortcuts)
                self.assertIsNone(d.checked_network)
                self.assertEqual(d.filter.currentIndex(), 0 if index == 2 else REMOTE)
