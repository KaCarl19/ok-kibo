"""给反复打奇波填单时，用不到跑起来以后的整套控件。"""
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_hunt_panel import Page
from tests.test_ui_state import facts, hunting

load_tests = env.own_process(__name__)


class Lazy(Page):
    def test_missing_data_can_be_retried_in_place_without_starting(self):
        from tests.test_hunt_panel import World, land
        self.land = World()
        panel = self.page(width=452, height=420)
        self.assertTrue(panel.retry.isVisibleTo(panel))
        self.assertIn("没有奇波住在哪的资料", panel.why.text())
        self.assertFalse(panel.empty.isVisible() or panel.add.isEnabled() or panel.go.isEnabled())
        self.assertEqual("再找一次", panel.retry.text())
        self.assertTrue(panel.rect().contains(panel.retry.mapTo(panel, panel.retry.rect().bottomRight())))
        self.land = land()
        with patch.object(self.p.data_pack, "again") as retry:
            env.push(panel.retry)
            self.assertFalse(panel.retry.isEnabled() or panel.go.isEnabled())
            env.push(panel.retry)
            self.ready(panel)
            retry.assert_called_once_with()
        self.assertTrue(panel.add.isEnabled() and panel.empty.isVisible())
        self.assertFalse(panel.retry.isVisible() or panel.go.isEnabled())
        self.assertFalse(self.asked)

    def test_retry_shows_the_real_reason_if_it_still_fails(self):
        from tests.test_hunt_panel import World
        self.land = World()
        with patch.object(self.p.data_pack, "again"), patch.object(self.p.data_pack, "why", return_value="硬盘满了。"):
            panel = self.page()
            env.push(panel.retry)
            self.ready(panel)
        self.assertTrue(panel.retry.isEnabled() and panel.retry.isVisible())
        self.assertEqual("硬盘满了。", panel.why.text())

    def test_initial_survey_waits_until_the_layout_is_ready(self):
        panel = self.p.HuntPanel()
        with patch.object(panel, "_survey") as survey:
            self.put(panel, 480, 640)
            panel.sync()
            panel.sync()
            survey.assert_not_called()
            env.pump()
            self.assertTrue(survey.called)

    def test_first_frame_can_wait_for_the_survey_without_reading_the_disk(self):
        panel = self.p.HuntPanel()
        with patch.object(panel, "_survey") as survey, patch.object(self.p, "stamp") as stamp, patch.object(self.p, "grounds") as grounds:
            self.put(panel, 480, 640)
            self.feed(panel, facts())
            self.assertTrue(survey.called)
            stamp.assert_not_called()
            grounds.assert_not_called()
            self.assertFalse(panel.add.isEnabled() or panel.go.isEnabled())
        self.last = facts()
        self.feed(panel, self.last)
        self.ready(panel)
        self.assertTrue(panel.add.isEnabled())

    def test_search_only_builds_when_adding(self):
        panel = self.page()
        self.assertFalse(panel.finder.findChildren(self.p.List))
        env.push(panel.add)
        self.assertTrue(panel.finder.isVisible())
        first = panel.list
        env.push(panel.shut)
        env.push(panel.add)
        self.assertIs(first, panel.list)

    def test_make_and_reuse_the_running_panel_only_when_needed(self):
        panel = self.page()
        self.assertFalse(panel.findChildren(self.p.StartPanel))
        self.feed(panel, hunting())
        self.assertTrue(panel.now.isVisible() and panel.now.go.isVisible())
        self.assertFalse(panel.now.asks_where or panel.now.shrinks)
        active = panel.now
        self.feed(panel, self.last)
        self.assertTrue(panel.form.isVisible() and active.isHidden())
        self.feed(panel, hunting())
        self.assertIs(active, panel.now)
