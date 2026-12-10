import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class NumberBoxPatchTest(unittest.TestCase):
    def test_typed_value_saved_without_enter(self):
        from PySide6.QtWidgets import QApplication
        from src.ui import ok_patches
        ok_patches.apply()
        from ok.ui.qt.kit.inputs import NumberBox
        app = QApplication.instance() or QApplication([])
        box = NumberBox(5, 1, 99)
        seen = []
        box.valueChanged.connect(seen.append)
        box.spin_box.lineEdit().selectAll()
        box.spin_box.lineEdit().insert("6")  # 只打字，不按回车、不移开焦点
        self.assertEqual(seen, [6])
        box.deleteLater()

    def test_number_box_with_renamed_spin_attribute(self):
        from unittest.mock import patch
        from src.ui import ok_patches

        class ChangedNumberBox:
            pass

        with patch("ok.ui.qt.kit.inputs.NumberBox", ChangedNumberBox):
            ok_patches.number_box_commits_while_typing()
            ChangedNumberBox()

    def test_start_commits_focused_spin_before_dispatch(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QSpinBox
        from ok.ui.qt.tasks import tasks_page
        from src.ui import ok_patches
        app = QApplication.instance() or QApplication([])
        box = QSpinBox()
        box.setRange(10, 99)
        box.setValue(50)
        box.setKeyboardTracking(False)
        box.lineEdit().setText("67")
        observed = []
        with patch.object(tasks_page, "start_task", lambda *args: observed.append(box.value())):
            ok_patches.apply()
            with patch.object(QApplication, "focusWidget", return_value=box.lineEdit()):
                tasks_page.start_task(None, None)
        self.assertEqual(observed, [67])
        box.deleteLater()


if __name__ == "__main__":
    unittest.main()


class DesktopShortcutDefaultTests(unittest.TestCase):
    def test_new_installs_do_not_create_desktop_shortcut(self):
        from ok.util import GlobalConfig as G
        from src.ui import ok_patches
        ok_patches.no_desktop_shortcut_by_default()
        self.assertFalse(G._shortcut_options_default[G.CREATE_DESKTOP_SHORTCUT])
        self.assertFalse(G._basic_options_default[G.CREATE_DESKTOP_SHORTCUT])
        self.assertTrue(G._shortcut_options_default[G.CREATE_START_MENU_SHORTCUT])
