from dataclasses import replace
import os
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import habitat_patrol as planning, card_menu as menu
from src.kibo.patrol_mesh import apc_remote
from src.kibo.patrol import Hold


class Remote(TestCase):
    def setUp(self):
        plan = self.plan = planning.Survey.__new__(planning.Survey)
        plan.folder = None
        plan.catalog = NS()
        plan.assignments = [planning.Assignment(NS(region="fls", category="kiboHabitat", sid=uid,
                                                  name="小浮蝶", sub="500043", x=44., y=56.))
                            for uid in ("a", "b")]
        self.row = apc_remote.RemoteCandidate("fls", (34., 45.), (45., 55.), 30., ("b",), 81)

    def simulate(self, results):
        with patch.object(apc_remote, "load_local", return_value=(object(), object())), \
                patch.object(planning, "alternatives", return_value=[NS(near=False, covered=("a",))]), \
                patch("src.kibo.nearby_patrol.prepare", return_value=None), \
                patch.object(apc_remote, "check", return_value=results) as fn:
            answer = self.plan.remote(("fls",), lambda: False, lambda _: None)
            self.assertEqual(fn.call_args.args[3], {"a"})
            return answer

    def test_return_and_repeated_or_malformed_coverage(self):
        result, = self.simulate((self.row,))
        self.assertEqual(result.alternative.points, (self.row.origin, self.row.scan, self.row.origin))
        self.assertEqual(result.passed, 81)
        self.assertFalse(result.near)
        for bad in (dict(region="xysg"), dict(groups=80), dict(covered=("a",)), dict(covered=("b", "b")),
                    dict(covered=("missing",))):
            with self.assertRaises(Hold):
                self.simulate([replace(self.row, **bad)])
        with self.assertRaises(Hold):
            self.simulate([self.row]*2)

    def test_no_partial_on_cancel(self):
        with self.assertRaises(Hold):
            self.plan.remote(("fls",), lambda: True, lambda _: None)

    def test_filter_preview_and_clear(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QEvent
        from src.ui.HabitatDialog import HabitatDialog, REMOTE
        from src.ui.PatrolTab import Preview
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
            results = self.simulate((self.row,))
            dialog = HabitatDialog(None, self.plan, Preview())
            self.addCleanup(app.sendPostedEvents, None, QEvent.DeferredDelete)
            self.addCleanup(dialog.deleteLater)
            dialog.filter.setCurrentIndex(REMOTE)
            self.assertIn("远端", dialog.run_button.text())
            self.assertEqual(dialog.groups.count(), 0)
            dialog.worker = NS(mode="remote", cancel=Event())
            dialog.apply_results(results)
            self.assertEqual(dialog.groups.count(), 1)
            self.assertIn("假设", dialog.description.text())
            self.assertEqual(dialog.preview.route.points[0], dialog.preview.route.points[-1])
            self.assertFalse(dialog.shortcuts or dialog.nearby or dialog.trials)
            dialog.worker = None
            dialog.filter.setCurrentIndex(0)
            self.assertIsNone(dialog.preview.route)
            dialog.region.setCurrentIndex(1)
            self.assertFalse(dialog.remote or dialog.remote_checked)
            dialog.close()


class CardCrossCheck(TestCase):
    def test_fill_only_absent_rows_and_never_promote_to_live(self):
        first = menu.MenuRead((True,)*5, (2, None, None, None, 4), 1, menu.expected_rows(1), b"x"*16,
                              wheel=object(), missing=(False, True, False, True, False))
        other = NS(counts=(2, 6, 8, None, None), conflict=False)
        with patch.object(menu, "inspect_menu", return_value=first), \
                patch("src.kibo.card_evidence.inspect_card_evidence", return_value=other):
            answer = menu.verify_menu(None, None)
            self.assertEqual(answer.counts, (2, 6, None, None, 4))
            self.assertIsNone(answer.wheel)
            other.conflict = True
            with self.assertRaises(ValueError):
                menu.verify_menu(None, None)
            other.conflict = False
            other.counts = (1, 6, 8, None, None)
            with self.assertRaises(ValueError):
                menu.verify_menu(None, None)
