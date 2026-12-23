"""回放下坡候选按沿线距离检查，固定使用随包网格。"""
import math
import unittest
from unittest.mock import Mock, patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import route as r, terrain


class DownhillTest(unittest.TestCase):
    def nav(self, name):
        n = r.Navigator.__new__(r.Navigator)
        n.owner_route = b = r.Route.load(terrain.BUNDLED.parent / "routes/full" / f"full-{name}.json")
        n.owner_actions = r.owner_actions_for(b)
        n.owner_index = 0
        n.owner_path = [(w.x, w.y) for w in b.waypoints]
        n.owner_cum = [0.]
        for a, z in zip(n.owner_path, n.owner_path[1:]):
            n.owner_cum.append(n.owner_cum[-1] + math.dist(a, z))
        grid = terrain.display_grid
        with patch.object(terrain, "CACHE", terrain.BUNDLED):
            grid.cache_clear()
            bundled = grid(b.region)
            grid.cache_clear()
        self.assertIsNotNone(bundled)
        self.enterContext(patch.object(terrain, "height_levels", return_value=bundled))
        return n, METERS_PER_PIXEL[b.region]

    def test_real_slopes(self):
        for name, spots in [
            ("xysg-03", [(2106, 2540)]),
            ("fls-04", [(1864, 2670), (1890, 2690)]),
            ("fls-05", [(4752, 2770), (4634, 2788), (4568, 1536)]),
        ]:
            n, m = self.nav(name)
            for xy in spots:
                s = r._project(n.owner_path, n.owner_cum, xy)[0]
                for offset in range(-60, 61):
                    n.owner_progress = s + offset * .25 / m
                    if n._owner_downhill(m):
                        break
                else:
                    self.fail(str(xy))

    def test_flat_unknown_and_climb(self):
        for name in ("fls-03", "xysg-02"):
            n, m = self.nav(name)
            for frac in (.45, .50, .55, .60):
                n.owner_progress = n.owner_cum[-1] * frac
                self.assertFalse(n._owner_downhill(m))
        n, m = self.nav("xysg-03")
        for xy in [(1620, 3118), (3386, 1528), (2618, 2138)]:
            n.owner_progress = r._project(n.owner_path, n.owner_cum, xy)[0]
            self.assertFalse(n._owner_downhill(m))
        n, m = self.nav("fls-04")
        n.owner_progress = r._project(n.owner_path, n.owner_cum, (1940, 2846))[0]
        self.assertTrue(n._owner_key_ahead(m, 120, "up", 1.5))
        self.assertFalse(n._owner_downhill(m))

    def test_hover_budget_and_guards(self):
        n, m = self.nav("fls-04")
        n.owner_progress = 77.5 / m
        # 单独模拟主人未按下降键的回放，真实城邦 4 此处紧接一次录制下降。
        n.owner_actions = []
        n.flight = r.FlightHeight()
        n.owner_replay, n.takeoff_pending = True, False
        n.owner_heights = [(n.owner_progress, 36)]
        n.clock = Mock(return_value=100.)
        n.forward, n.log, n._descend = Mock(), Mock(), Mock(return_value=1.)
        n._owner_open_blocked = Mock(return_value=True)
        n.flight.replay_samples = ((96, 56), (98, 57), (100, 58))
        n.owner_downhill_count = r.OWNER_DOWNHILL_LIMIT
        self.assertFalse(n._owner_open_settle(m))
        n.owner_downhill_count -= 1
        n.owner_ridge_drop_at = n.owner_progress
        self.assertFalse(n._owner_open_settle(m))
        n.owner_ridge_drop_at = None
        n.owner_heights = [(n.owner_progress, 45)]
        self.assertFalse(n._owner_open_settle(m))
        n.owner_heights = [(n.owner_progress, 36)]
        n._descend.assert_not_called()
        self.assertTrue(n._owner_open_settle(m))
        n._descend.assert_called_once_with(1.)
        self.assertEqual(n.owner_downhill_count, r.OWNER_DOWNHILL_LIMIT)
        self.assertFalse(n.flight.replay_samples)

