"""高度不知道时垂直降到地面定准：落在坡上人会一直往下滑，画面不停，要看位置才知道脚已经挨着地；哪里不能降，照真实水面看。

起因是 2026-12-23 实飞 014547：19 度的坡上按着下降滑了 19 米，14 秒里画面一直在动，软件说「没碰到地面」，后面一路都不知道自己多高。
"""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.flight_motion import HANG
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask
from tests import test_exact_wiring as wiring
from tests.test_exact_ground import make, px
from tests.test_exact_follow import route
from tools import sim_terrain_flight as sim


def slope(rise):
    """往东越来越高，每米高 rise 米；x=0 处高 150 米。"""
    return lambda x, z: 150 + rise * x


class LostHeightTest(unittest.TestCase):
    def drop(self, ground, above, seed=1, fixes=None):
        """人在 above 米高的地方、不知道自己多高，垂直降一次。返回 (世界, 导航, 日志, 用了几秒)。"""
        logs = []
        world = sim.World(ground, px(0, 0), np.random.default_rng(seed), region="test")
        nav = sim.navigator(world, ground, logs.append)
        nav.owner_replay, nav.owner_route = True, route((0, 0), (100, 0))
        nav.exact_target, nav.remaining_index = px(100, 0), 0
        nav.owner_path = nav.owner_cum = None
        nav.owner_progress = 0.
        nav.last_route_position = ("test", *px(0, 0))
        nav.flight_rates.kind = HANG
        world.z += above
        world.eye[0] = world.z
        if fixes is not None:
            real = nav.state
            nav.state = lambda: fixes(real())
        nav._exact_book().lose()
        began = world.t
        with patch.object(nav, "_climb", lambda *a, **k: None):          # 只看降下去定准这一半，不看之后再升
            self.assertTrue(nav._exact_touch(ground, *px(0, 0), ground.scale, unknown=True))
        return world, nav, logs, world.t - began

    def test_sliding_down_a_slope_counts_as_having_landed(self):
        for rise in (.16, .34, -.5, .7):
            with self.subTest(rise=rise):
                ground = make(height=slope(rise))
                world, nav, logs, seconds = self.drop(ground, 20.)
                self.assertEqual([], [line for line in logs if "没碰到地面" in line])
                self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=1.5)
                self.assertLess(seconds, 9.)                             # 不用按满 14 秒

    def test_flat_ground_is_still_told_by_the_picture(self):
        world, nav, logs, seconds = self.drop(make(), 20.)
        self.assertAlmostEqual(100., nav.owner_alt.value, delta=.6)
        self.assertLess(seconds, 6.)

    def test_too_high_to_reach_the_ground_stays_unknown(self):
        for seed in range(6):
            with self.subTest(seed=seed):
                world, nav, logs, _ = self.drop(make(height=slope(.3), limit=900.), 190., seed)
                self.assertIsNone(nav.owner_alt.value)
                self.assertEqual(1, sum("没碰到地面" in line for line in logs))

    def test_one_wrong_fix_in_the_air_is_not_a_slide(self):
        """半空里小地图认错一眼，位置跳开几米：不能当成在坡上滑。"""
        from dataclasses import replace
        for wrong in ((9,), (9, 10), (6, 14)):
            with self.subTest(wrong=wrong):
                seen = []

                def jumpy(fix):
                    seen.append(fix)
                    return replace(fix, x=fix.x + 40. / fix.m_per_px) if len(seen) in wrong else fix
                world, nav, logs, _ = self.drop(make(limit=900.), 190., fixes=jumpy)
                self.assertGreater(len(seen), max(wrong))
                self.assertIsNone(nav.owner_alt.value)

    def test_the_first_seconds_do_not_count(self):
        """刚松开前进时人还在往前滑，那几米不算。"""
        ground, real = make(limit=900.), sim.navigator

        def moving(w, g, *args):
            w.motion.vh, w.holding = 10., True
            w.inputs.clear()
            w.inputs.append((w.t, True, 0))
            return real(w, g, *args)
        with patch.object(sim, "navigator", moving):
            world, nav, logs, _ = self.drop(ground, 190.)
        self.assertIsNone(nav.owner_alt.value)


class HookTest(unittest.TestCase):
    """任务那一头：停着往下降的键按着时，隔一会儿问导航一次。"""

    def test_hover_descent_asks_and_lets_go(self):
        keys, asked = wiring.Keys(wiring.ramp(935)), []
        keys._slip_hook = lambda t: asked.append(t) or len(asked) >= 4
        self.assertLess(keys.press("ctrl", 14.), 2.)
        self.assertEqual(4, len(asked))
        self.assertEqual("up", keys.pressed[-1][1])
        self.assertFalse(keys.last.blocked)

    def test_only_a_hover_descent_asks(self):
        for key, forward in (("space", False), ("space", True), ("ctrl", True)):
            with self.subTest(key=key, forward=forward):
                keys = wiring.Keys(wiring.ramp(935), holding=forward)
                keys._slip_hook = Mock(return_value=True)
                self.assertAlmostEqual(1.5, keys.press(key, 1.5), delta=.06)
                keys._slip_hook.assert_not_called()

    def test_it_is_hooked_up_and_taken_off_again(self):
        helper = wiring.AttachTests()
        task, nav = helper.attach(make())
        self.assertIsNone(task._slip_hook)                       # 假导航没有这一样，也不出错
        nav.exact_slipping = lambda t: False
        KiboRouteTask._attach_exact(task, nav, 15.)
        self.assertIs(nav.exact_slipping, task._slip_hook)
        task.config[module.FOLLOW_SWITCH] = False
        KiboRouteTask._attach_terrain(task, nav, False)
        self.assertIsNone(task._slip_hook)


class WaterTest(unittest.TestCase):
    def test_water_nearby_is_read_from_the_real_ground(self):
        ground = make(height=lambda x, z: 100. if x < 20 else 80., water=90.)
        self.assertFalse(ground.wet(*px(0, 0), 15.))
        self.assertTrue(ground.wet(*px(8, 0), 15.))
        self.assertTrue(ground.wet(*px(60, 0), 5.))
        self.assertFalse(ground.wet(*px(0, 0), 0.))
        self.assertTrue(ground.wet(*px(198, 0), 15.))            # 数据边上也不出错
        self.assertFalse(ground.wet(*px(-198, 0), 15.))

    def test_touching_down_asks_the_real_ground_not_the_map_colours(self):
        """照地图颜色猜的水，新芽七百个点里多认了一百来处、漏了十几处：实飞 014735 一整片草地都不肯降。"""
        ground = make(height=lambda x, z: 100. if x < 20 else 80., water=90.)
        task, nav = wiring.AttachTests().attach(ground)
        nav._exact = lambda: ground
        nav.owner_route, nav.owner_scale = SimpleNamespace(region="xysg"), 1.
        task._in_combat, task._bosses = lambda: False, {"xysg": []}
        with patch.object(module, "probe_avoided", return_value=False), patch.object(module, "over_water", return_value=True), \
                patch.object(KiboRouteTask, "_nearest_boss", lambda self, *a: None), patch("src.kibo.no_go.zones", return_value=[]):
            self.assertTrue(nav.exact_touch_ok(*px(-40, 0)))
            self.assertFalse(nav.exact_touch_ok(*px(10, 0)))             # 十来米外就是水：滑过去会掉进去

    def test_outside_the_data_is_not_called_water(self):
        self.assertFalse(make().wet(*px(400, 0), 15.))


if __name__ == "__main__":
    unittest.main()
