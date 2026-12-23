from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.spatial.audit_downhill import scan, sensitivity, shape, trace


class DownhillAuditTests(unittest.TestCase):
    def test_local_rebound_and_unreadable_transition(self):
        values = [3]*12 + [None]*12 + [2, 1, 2, 1, 0]
        self.assertEqual(shape(values), {"interrupted": True, "rebound": True})
        self.assertEqual(sensitivity(lambda _: values), {"前方回升", "过渡不明"})

    def test_only_nearest_qualifying_high_run_is_used(self):
        values = [None]*19 + [3]*5 + [1]*5
        self.assertEqual(shape(values), {"interrupted": False, "rebound": False})
        values[19] = None
        self.assertIsNone(shape(values))
        with self.assertRaises(ValueError):
            shape(values[:-1])

    def test_five_low_samples_required(self):
        for low in ([1, 1, None, 1, 1], [1, 2, 1, 1, 1], [4]*5):
            self.assertIsNone(shape([4]*24 + low))

    def test_either_side_can_fail(self):
        center = [3]*24 + [2]*5
        for shift in (1, -1, 2, -2):
            self.assertEqual(sensitivity(lambda n: [2]*29 if n == shift else center),
                             {f"侧移{abs(shift)}格翻转"})
        self.assertEqual(sensitivity(lambda _: [1]*29), {"中心未复现"})

    def test_grid_units_rock_unknown_and_route_ends(self):
        class Grid:
            def point(self, x, y):
                return (255 if x == 12 else 5 if y == 4 else 1), x == 8
        path = [(0, 0), (0, 0), (16, 0)]
        samples = trace(path, [0, 0, 16], 4, 1., Grid(), 1)
        self.assertEqual(samples[-8:], [None,4,4,4,4,None,4,None])
        self.assertIsNone(trace(path, [0, 0, 16], 12, 1., Grid(), 0)[-1])
        with self.assertRaises(ValueError):
            trace(path, [0, 0, 16], 16, 1., Grid(), 0)

    def test_synthetic_candidate_is_counted_separately_from_protection(self):
        owner = SimpleNamespace(region="xysg", name="full-xysg-03",
                                waypoints=[SimpleNamespace(x=x, y=0) for x in (0, 400)])
        grid = SimpleNamespace(point=lambda x,y: (3 if x < 140 else 1, False))
        from tools.spatial.audit_downhill import route, terrain
        with patch.object(route.Route, "load", return_value=owner), \
             patch.object(route, "owner_actions_for", return_value=[]), \
             patch.object(terrain, "height_levels", return_value=grid), \
             patch.object(route.Navigator, "_valley_ridge", return_value=33):
            details = []
            counts = scan("xysg-03", details=details)
            self.assertGreater(len(details), 0)
            self.assertEqual(len(details), counts["预计越岭保护"])
            self.assertEqual(len(details), counts["下坡候选"])
            self.assertNotIn("中心未复现", counts)
