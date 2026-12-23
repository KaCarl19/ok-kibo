"""奇波功能分栏的最小离屏回归。"""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication


class PatrolFeatureTabsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self.app.processEvents()

    def test_config_exposes_separate_feature_pages(self) -> None:
        from src.config import config

        names = [name for _, name in config["custom_tabs"]]
        self.assertEqual(names, ["HomeTab", "MapTab", "AgentPanel", "ChildAppsTab"])          # 拿掉的五页为什么、怎么加回来，写在那张表上面

    def test_daily_and_cycle_pages_keep_distinct_modes(self) -> None:
        from src.ui import PatrolFeatureTabs as tabs

        plan = SimpleNamespace(assignments=[])
        with patch.object(tabs, "Survey", return_value=plan), \
                patch.object(tabs.susu, "load", return_value=SimpleNamespace(points=[])):
            daily = tabs.DailyPatrolTab()
            cycle = tabs.HabitatCycleTab()
        self.addCleanup(daily.dispose)
        self.addCleanup(cycle.dispose)
        self.addCleanup(daily.deleteLater)
        self.addCleanup(cycle.deleteLater)
        self.assertEqual(daily.name, "奇波栖息地")
        self.assertEqual(cycle.name, "定点蹲守")
        self.assertFalse(daily.dialog.cycling)
        self.assertTrue(cycle.dialog.cycling)

    def test_missing_habitat_data_is_presented_without_crashing(self) -> None:
        from src.ui import PatrolFeatureTabs as tabs

        with patch.object(tabs.susu, "load", side_effect=OSError("missing")):
            page = tabs.DailyPatrolTab()
        self.addCleanup(page.deleteLater)
        self.assertIsNone(page.dialog)
        self.assertIn("没找到", page.error.text())
        self.assertIn("首页", page.error.text())

    def test_drawn_route_can_be_saved_from_the_route_page(self) -> None:
        """这一页平时不登记了，加回来的时候按钮还得在。"""
        from src.ui import PatrolFeatureTabs as tabs

        original, folder = tabs.PatrolTab.__init__, TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch.object(tabs.PatrolTab, "__init__",
                          lambda page, **options: original(page, data=Path(folder.name), terrain_root=Path(folder.name), **options)):
            page = tabs.RoutePlanTab()
        self.addCleanup(page.deleteLater)
        button = page.save_draft_button
        self.assertFalse(button.isHidden())
        button.clicked.emit()                                       # 还没画线：说清楚先做什么，不弹命名框
        self.assertIn("大地图", page.status.text())

    def test_materials_are_read_when_the_page_is_opened(self) -> None:
        """打开软件时不排，翻到才排；没有地形资料的电脑上不摆「看看一路高低」；捡蛋不在这里。"""
        from src.kibo.susu import SusuPoint
        from src.ui import PatrolFeatureTabs as tabs

        points = [SusuPoint("gate", "起点", "transfer", "transfer", None, "xysg", 4096., 4096., None),
                  SusuPoint("berry", "浆果", "gather", "果子", None, "xysg", 4100., 4100., None),
                  SusuPoint("nest", "神秘的蛋", "eggNest", "神秘的蛋", None, "xysg", 4090., 4100., None)]
        with TemporaryDirectory() as folder, patch.object(tabs, "DATA", Path(folder)), \
                patch.object(tabs.susu, "load", return_value=SimpleNamespace(points=points)) as load:
            page = tabs.GatherTab()
            self.addCleanup(page.deleteLater)
            self.addCleanup(page.dispose)
            load.assert_not_called()
            page.show()
            page.hide()
            page.show()
            load.assert_called_once()
        self.assertTrue(page.gather.check.isHidden())
        self.assertEqual(["全部材料", "果子"], [page.gather.kind.itemText(i) for i in range(page.gather.kind.count())])
        self.assertEqual(["1. 浆果"], [page.gather.items.item(i).text() for i in range(page.gather.items.count())])
        self.assertEqual(3, len(points), "读来的那份大家一起用，不能改")
        self.assertFalse(page.show_map())                           # 没有主窗口：不出错，也不说成了
        page.hide()

    def test_missing_materials_are_presented_without_crashing(self) -> None:
        from src.ui import PatrolFeatureTabs as tabs

        with patch.object(tabs.susu, "load", side_effect=OSError("missing")):
            page = tabs.GatherTab()
            self.addCleanup(page.deleteLater)
            page.show()
        self.assertIsNone(page.gather)
        self.assertIn("没读出来", page.error.text())
        page.hide()

    def test_missing_egg_data_is_presented_without_crashing(self) -> None:
        from src.ui import PatrolFeatureTabs as tabs

        with patch.object(tabs.susu, "load", side_effect=ValueError("invalid")):
            page = tabs.EggsTab()
        self.addCleanup(page.deleteLater)
        self.assertIsNone(page.panel)
        self.assertIn("没找到", page.error.text())
        self.assertIn("首页", page.error.text())


if __name__ == "__main__":
    unittest.main()
