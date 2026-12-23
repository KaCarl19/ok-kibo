"""撞墙后该爬多高：合成网格和体素，不读本机地形文件。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo import grid_pilot


class GridPilotTest(unittest.TestCase):
    def terrain(self, levels=(100.,)):
        mesh = SimpleNamespace(world=lambda px, py: (px * .5, -py * .5), levels=lambda x, z: levels)
        return SimpleNamespace(mesh=mesh, scale=.5)

    def run_advise(self, floors, *, agl=None, levels=(100.,)):
        calls = iter(floors)
        with patch.object(grid_pilot, "_sky_floor", side_effect=lambda *_a: next(calls)):
            return grid_pilot.advise(self.terrain(levels), (object(),), (100., 100.), 90., agl=agl)

    def test_tall_wall_asks_for_more_than_the_old_two_seconds(self):
        advice = self.run_advise([110., 135., 120.])
        self.assertEqual(advice.clear_from, 135.)
        self.assertEqual(advice.need_m, 135. + grid_pilot.MARGIN_M - 100.)
        self.assertEqual(advice.pieces, 3)

    def test_known_height_above_ground_is_subtracted(self):
        advice = self.run_advise([110., 135., 120.], agl=20.)
        self.assertEqual(advice.need_m, 135. + grid_pilot.MARGIN_M - 120.)

    def test_low_wall_keeps_old_lift_and_huge_wall_is_capped(self):
        self.assertEqual(self.run_advise([101., 102., 103.]).need_m, grid_pilot.MIN_LIFT_M)
        self.assertEqual(self.run_advise([400., 102., 103.]).need_m, grid_pilot.MAX_LIFT_M)

    def test_untrusted_height_reading_is_ignored(self):
        for agl in (-5., 500., float("nan")):
            with self.subTest(agl=agl):
                self.assertEqual(self.run_advise([130., 130., 130.], agl=agl).need_m, 36.)

    def test_missing_data_gives_no_advice(self):
        self.assertIsNone(self.run_advise([None, None, None]))
        self.assertIsNone(self.run_advise([120., 120., 120.], levels=()))
        self.assertIsNone(grid_pilot.advise(self.terrain(), (), (float("nan"), 1.), 0.))
        self.assertEqual(self.run_advise([None, 130., None]).pieces, 1)

    def test_module_sends_no_input(self):
        import inspect

        source = inspect.getsource(grid_pilot)
        for word in ("send_key", "pynput", "SendInput", "mouse", "camera_agent"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
