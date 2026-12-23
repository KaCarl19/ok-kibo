import unittest
from unittest.mock import Mock, patch

from src.kibo.child_apps import (
    ProcessRow, child_sessions, group_processes, is_generic, is_protected, merge,
)


class ChildAppsTests(unittest.TestCase):
    def test_protection(self):
        for name in ("Explorer.EXE", "AzurPromilia.exe", "AzurPromilia-Win64.exe", "pythonw.exe"):
            self.assertTrue(is_protected(name))
        self.assertFalse(is_protected("python.exe"))
        self.assertFalse(is_protected("AzurPromilia.exe.bak"))

    def test_generic(self):
        for name in ("PowerShell.EXE", "python.exe", "node.exe"):
            self.assertTrue(is_generic(name))
        self.assertFalse(is_generic("pythonw.exe"))
        self.assertFalse(is_generic("QQ.exe"))

    def test_group(self):
        rows = [ProcessRow(7, "QQ.exe"), ProcessRow(7, "qq.exe", "app/qq.exe", ("qq.exe", "-a"))]
        group, = group_processes(rows, ["QQ.EXE"])
        self.assertEqual((group.name, group.count, group.path, group.command),
                         ("QQ.exe", 2, "app/qq.exe", "qq.exe -a"))
        self.assertTrue(group.listed)

    def test_merge(self):
        self.assertEqual(merge(["QQ.exe", "b", "qq.EXE", "C"], ["B", "d", "D"], ["c"]),
                         ["QQ.exe", "b", "d"])

    def test_sessions(self):
        rows = [ProcessRow(1, "AzurPromilia.exe"), ProcessRow(0, "AzurPromilia.exe"),
                ProcessRow(2, "pythonw.exe"), ProcessRow(3, "QQ.exe")]
        self.assertEqual(child_sessions(rows, 1), set())
        rows.append(ProcessRow(4, "AZURPROMILIA-Win64.exe"))
        self.assertEqual(child_sessions(rows, 1), {4})
        rows.append(ProcessRow(5, "PYTHONW.EXE", argv=("pythonw", r"C:\ok\child_session\agent.py")))
        self.assertEqual(child_sessions(rows, 1), {5})

    def test_save_merges_latest_settings_and_syncs(self):
        from src.ui import ChildAppsTab as ui

        page = Mock()
        page.rows = []
        page._can_save = True
        page._scan_session = None
        self.enterContext(patch.object(ui.win_api, "child_session_id", return_value=None))
        page.status.text.return_value = ""
        section = page.tree.topLevelItem.return_value
        page.tree.topLevelItemCount.return_value = 1
        section.childCount.return_value = 2
        items = [Mock(), Mock()]
        section.child.side_effect = items
        for item, name, listed, checked in zip(items, ["Old.exe", "New.exe"], [True, False],
                                               [ui.Qt.Unchecked, ui.Qt.Checked]):
            item.data.return_value = ui.Program(name, listed)
            item.checkState.return_value = checked
        settings = {"close_apps": ["Old.exe", "AddedElsewhere.exe"]}
        with patch.object(ui.host, "settings", return_value=settings), patch.object(
            ui.host, "sync_agent_config"
        ) as sync, patch.object(ui, "og", config={"windows": {"test": True}}):
            ui.ChildAppsTab.save(page)
        self.assertEqual(settings["close_apps"], ["AddedElsewhere.exe", "New.exe"])
        sync.assert_called_once_with({"test": True})
        page.window.return_value.findChild.return_value.close_apps_edit.setText.assert_called_once_with(
            "AddedElsewhere.exe, New.exe")

    def test_new_session_cannot_inherit_old_cleanup_selection(self):
        from src.ui import ChildAppsTab as ui
        page = Mock(_can_save=True, _scan_session=5, rows=[ProcessRow(5, "Old.exe")])
        page.tree.topLevelItemCount.return_value = 0
        settings = {"close_apps": ["Keep.exe"]}
        with patch.object(ui.host, "settings", return_value=settings), \
                patch.object(ui.win_api, "child_session_id", return_value=6), \
                patch.object(ui.host, "sync_agent_config") as sync:
            ui.ChildAppsTab.save(page)
            self.assertFalse(page._can_save)
            self.assertEqual(settings["close_apps"], ["Keep.exe"])
            sync.assert_not_called()

    def test_late_result_ignored_and_refresh_is_single_flight(self):
        from src.ui import ChildAppsTab as ui
        page = Mock(_ticket=None, _disposed=False)
        with patch.object(ui, "QThreadPool") as pool:
            ui.ChildAppsTab.refresh(page)
            ui.ChildAppsTab.refresh(page)
            pool.globalInstance.return_value.start.assert_called_once()
        token = page._ticket
        ui.ChildAppsTab._accept(page, object(), None, [], "")
        ui.ChildAppsTab.dispose(page)
        ui.ChildAppsTab._accept(page, token, None, [], "")
        page.display.assert_not_called()
