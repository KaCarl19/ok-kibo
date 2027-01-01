"""打群落的传送：看到了就往下走，不睡满写死的那几段（KiboRouteTask._panel_closes、_leaves_here）。约定见 docs/spec/hunt.md。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apmap"))           # 地图那一套（bsm）

from src.tasks import KiboRouteTask as module  # noqa: E402

Task = module.KiboRouteTask


class Trip:
    """一回传送：点了「传送」以后，面板 close 秒收起来，black 从几秒到几秒是加载黑屏，那以前还是原来的地方、以后是新地方。"""

    def __init__(self, *, close=.4, black=(1., 3.), was=(1400, 2000), lands=(2010, 2000), fix_s=.3):
        self.t, self.slept, self.pressed_at = 100., [], None
        self.close, self.black, self.was, self.lands, self.fix_s = close, black, was, lands, fix_s
        self.panel = np.zeros((720, 1280, 3), np.uint8)
        self.panel[:, 960:] = 235
        self.panel[655:680, 998:1229] = 50
        self.game = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), np.uint8)
        self.dark = np.zeros((720, 1280, 3), np.uint8)
        task = self.task = Mock()
        task.sleep.side_effect = self.sleep
        task._map_title_visible.side_effect = lambda frame=None: frame is not self.game
        task._panel_visible, task._loading_screen = Task._panel_visible, Task._loading_screen
        task.next_frame.side_effect = self.frame
        task.click.side_effect = self.click
        task.ocr.return_value = [SimpleNamespace(name="节点A")]
        task._world_hud.side_effect = lambda frame: frame is self.game

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds

    def click(self, *at, **more):
        self.picked = True
        self.t += more.get("after_sleep", 0.)
        if at == (.871, .926):
            self.pressed_at = self.t

    @property
    def since(self):
        return -1. if self.pressed_at is None else self.t - self.pressed_at

    def frame(self):
        self.t += .03
        if self.pressed_at is None:
            return self.panel if getattr(self, "picked", False) else self.dark
        return self.panel if self.since < self.close else self.dark if self.black and self.black[0] <= self.since < self.black[1] else self.game

    def state(self):
        there = self.pressed_at is not None and self.since >= (self.black[1] if self.black else 1.)
        blank = self.pressed_at is not None and self.black and self.black[0] <= self.since < self.black[1] + self.fix_s
        x, y = self.lands if there else self.was
        return SimpleNamespace(located=not blank, region="xysg", x=x, y=y, m_per_px=.25)

    def go(self, swift):
        if swift:
            self.task._swift_port = True
        point = SimpleNamespace(x=2000, y=2000, region="xysg", sub="transfer", category="transfer", name="节点A")
        route = SimpleNamespace(region="xysg", waypoints=[SimpleNamespace(x=2000, y=2000)])
        with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[point])), patch("apmap.bsm.mapdata.MapData"), patch("bsm.calibrate.detect_minimap", side_effect=lambda frame: None if frame is self.dark else (1, 1, 1)), \
                patch("src.kibo.teleport.register", side_effect=lambda *a: (1, (2000, 2000), .7)), patch.object(module.time, "monotonic", lambda: self.t), \
                patch.object(Task, "_mind_box", lambda task: None), patch.object(Task, "_helpers_back", lambda task: False):
            self.ok = Task._teleport_to_start(self.task, route, self.state, True)
        return self.since


class SwiftPortTests(unittest.TestCase):
    def test_goes_on_as_soon_as_it_is_there(self):
        """20261230_071853 的二十回：确认 1.77 秒、加载 2.58 秒，回回几乎一样长，就是写死的一秒半、两秒半；山洞那回早加载好了。"""
        for black in ((.7, 1.4), (1., 3.), (2.4, 6.)):
            fast, slow = (Trip(black=black) for _ in range(2))
            took, before = fast.go(True), slow.go(False)
            with self.subTest(black=black):
                self.assertGreater(took, black[1], "还没加载完，不能当成到了")
                self.assertLess(took, black[1] + 1.2)
                self.assertLess(took, before)

    def test_the_old_place_is_not_taken_for_the_new_one(self):
        """离落点不到 150 米传过去的，点下去以后一阵还是原来那个地方，技能栏、定位都好端端的：没见到黑屏就等满，和从前一样。"""
        for was in ((1700, 2000), (1950, 2000)):
            trip = Trip(was=was, black=(2.2, 4.))
            with self.subTest(was=was):
                self.assertGreater(trip.go(True), 4.)
        for afar, near_at, black, saw, least in ((True, 1., None, False, .9), (False, 0., None, False, 2.4), (True, 9., None, False, 2.4), (False, 9., .8, True, .7)):
            now, frames = [100.], {"黑": np.zeros((720, 1280, 3), np.uint8), "亮": np.full((720, 1280, 3), 120, np.uint8)}
            task = SimpleNamespace(sleep=lambda s: now.__setitem__(0, now[0] + s), _loading_screen=Task._loading_screen,
                                   next_frame=lambda: frames["黑" if black is not None and now[0] - 100. >= black else "亮"])
            state = lambda: SimpleNamespace(located=True, region="xysg", x=0. if now[0] - 100. >= near_at else 999., y=0.)
            with patch.object(module.time, "monotonic", lambda: now[0]), patch("bsm.calibrate.detect_minimap", lambda frame: None):
                self.assertEqual(saw, Task._leaves_here(task, frames["亮"], state, "xysg", (0., 0.), afar))
            self.assertGreaterEqual(now[0] - 100., least)
            self.assertLess(now[0] - 100., 2.8)

    def test_a_panel_that_stays_is_waited_for(self):
        for close, least, most in ((.3, .3, .9), (9., 1.5, 1.8)):
            trip = Trip(close=close)
            trip.pressed_at = trip.t
            with patch.object(module.time, "monotonic", lambda: trip.t):
                Task._panel_closes(trip.task)
            self.assertTrue(least <= trip.since <= most, trip.since)

    def test_everyone_else_waits_as_before(self):
        """跑图、捡蛋的一秒都不动。"""
        trip = Trip()
        trip.go(False)
        self.assertIn(1.5, trip.slept)
        self.assertIn(2.5, trip.slept)
        self.assertNotIn(.2, trip.slept)


if __name__ == "__main__":
    unittest.main()
