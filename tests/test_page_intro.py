"""功能页说明条：每页都要说清用途和是否操作游戏。"""

import os
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication


class PageIntroTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def test_every_page_states_purpose_and_effect(self) -> None:
        from src.ui.page_intro import ACTS, PAGES, SAFE

        self.assertEqual(set(PAGES), {"map", "habitat", "cycle", "eggs", "gather", "routes", "agent", "apps"})
        for key, (title, what, kind, effect, _other) in PAGES.items():
            with self.subTest(key):
                self.assertTrue(title and len(what) >= 12)
                self.assertIn(kind, (SAFE, ACTS))
                self.assertTrue("不会" in effect or "不影响" in effect, effect)
                for jargon in ("预检", "同源", "净空", "只读", "子会话"):
                    self.assertNotIn(jargon, what + effect)

    def test_intro_exposes_title_badge_and_text(self) -> None:
        from src.ui.page_intro import ACTS, Intro

        intro = Intro("habitat")
        self.addCleanup(intro.deleteLater)
        self.assertEqual(intro.title.text(), "奇波栖息地")
        self.assertEqual(intro.badge.text(), ACTS)          # 「试走往返」会真的走
        self.assertIn("不会移动角色", intro.effect.text())
        self.assertIn("首页", intro.other.text())

    def test_nav_names_are_plain(self) -> None:
        from src.ui.AgentPanel import AgentPanel
        from src.ui.ChildAppsTab import ChildAppsTab
        from src.ui import PatrolFeatureTabs as tabs

        self.assertEqual(tabs.DailyPatrolTab.page_name, "奇波栖息地")
        self.assertEqual(tabs.HabitatCycleTab.page_name, "定点蹲守")
        self.assertEqual(AgentPanel.name, "AI 接入（进阶）")
        self.assertEqual(ChildAppsTab.name, "别让这些软件跟着开")


if __name__ == "__main__":
    unittest.main()
