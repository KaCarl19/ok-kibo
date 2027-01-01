"""新外壳共用的标题、按钮和小屏布局。只在临时设置里测。"""
from tests import _floating_env as env
from tests.test_home_panels import settle
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)


class Rhythm(Shelled):
    def test_shared_heading_matches_body_and_controls(self):
        from src.ui import look
        from src.ui.panels import Text
        self.window.resize(1280, 720)
        self.now()
        for page in ("home", "found", "auto", "hunt", "setting"):
            self.shell.go(page)
            settle()
            for key, frame in self.shell.bench.shells.items():
                if not frame.head.isVisible() or frame.plain:
                    continue
                with self.subTest(page=page, key=key):
                    self.assertEqual(look.PANEL_HEAD, frame.head.height())
                    self.assertEqual(look.PANEL_PAD[0], frame.head.layout().contentsMargins().left())
                    self.assertEqual(look.BUTTON_SMALL, frame.out_button.height())
                    self.assertIsInstance(frame.heading, Text)
                    self.assertEqual(look.FONTS["panel"][0], frame.heading.font().pixelSize())
                    self.assertEqual(frame.title_text, frame.heading.text())
        self.assertEqual((12, 10, 12, 12), look.CARD_PAD)
        self.assertEqual((36, 30), (look.BUTTON, look.BUTTON_SMALL))


class FirstPaint(Shelled):
    def test_first_style_applies_in_the_panel_only_once(self):
        from unittest.mock import patch
        from src.ui import panels
        from src.ui.panels import bench
        self.now()
        styled = []
        original = panels.style

        def watch(body, *args):
            if isinstance(body, panels.Body):
                styled.append((body, body.parentWidget()))
            return original(body, *args)

        with patch.object(panels, "style", watch):
            self.shell.go("auto")
            settle()
        self.assertTrue(styled)
        for body, parent in styled:
            self.assertIsInstance(parent, bench.Panel)
            self.assertIs(body.parentWidget(), parent)
            self.assertTrue(body.isVisible())
        self.assertEqual(len(styled), len(set(body for body, _ in styled)))

    def test_failed_build_leaves_no_partial_panel_or_parent(self):
        from dataclasses import replace
        from unittest.mock import patch
        from src.ui.panels import Body
        from src.ui.panels.bench import Panel
        self.now()
        bench = self.shell.bench

        class Broken(Body):
            def __init__(self):
                super().__init__()
                raise ValueError("造不出来")

        def build(slot):
            return Broken()

        slot = "auto/routeset"
        spec = replace(bench.panels["routeset"], make=Broken)
        before = set(bench.findChildren(Panel))
        with patch.dict(bench.panels, routeset=spec), patch.object(bench, "content", build):
            with self.assertRaisesRegex(ValueError, "造不出来"):
                bench.panel(slot)
        env.pump()
        self.assertNotIn(slot, bench.made)
        self.assertEqual(before, set(bench.findChildren(Panel)))
        self.assertIsNone(Body().parentWidget())
