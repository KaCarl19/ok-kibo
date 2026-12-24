"""失锁保留原 3 秒直推。只用合成画面和虚拟钟。"""
from dataclasses import replace
import unittest
from unittest.mock import Mock

import numpy as np

from src.kibo import route as r
from src.kibo.route_sim import SimWorld


class BlindReplayTest(unittest.TestCase):
    def test_lost_glide_and_recovery_deadlines(self):
        world = SimWorld()
        world.mounted = True
        lost, stops, restarts = [], [], []

        def state():
            if world.time < 6:
                return world.state()
            lost.append(world.time)
            return replace(world.state(), fix=False, x=None, y=None, heading=None, region=None)

        def forward(on):
            if lost and world.holding and not on:
                stops.append(world.time)
            world.forward(on)

        nav = r.Navigator(state, Mock(), forward, world.recover, world.sleep,
                          lambda: world.time, Mock(), tick=.25,
                          flight=r.FlightHeight(height=35), climb=Mock(return_value=None),
                          descend=Mock(return_value=None), on_frozen=lambda: restarts.append(world.time))
        nav.forward_held = lambda: world.holding
        nav.frame = lambda: np.full((90, 160), int(world.time*100) % 200, np.uint8)
        nav.on_owner_obstacle = Mock()
        route = r.Route("录制", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
        with self.assertRaises(r.Stuck):
            nav.walk(route)
        self.assertAlmostEqual(stops[0] - lost[0], 3, delta=.31)
        self.assertAlmostEqual(restarts[0] - lost[0], 12, delta=.31)
        self.assertAlmostEqual(world.time - lost[0], 40, delta=.31)
        nav.on_owner_obstacle.assert_not_called()
        self.assertFalse(world.holding)

    def stopping(self, lost_at, stops, back=None, far=300, asking=False):
        """丢定位的一段里，取画面的那一下（asking：问位置的那一下）卡住不回来。stops(过了几秒) 说这一下卡几秒；卡着的时候人没动，前进键已经由看门的线程松开。
        back：画面回来以后几秒认出位置，不给就一直认不出。返回 (世界, 导航, 路线)。"""
        world = SimWorld()
        world.mounted = True
        world.frozen = world.back_at = 0.

        def state():
            if asking:
                stuck()
            if world.time < lost_at or world.back_at and world.time >= world.back_at:
                return world.state()
            return replace(world.state(), fix=False, x=None, y=None, heading=None, region=None)

        def stuck():
            if seconds := stops(world.time):
                world.holding = False
                world.time += seconds
                world.frozen += seconds
                world.back_at = world.time + back if back else 0.

        def frame():
            if not asking:
                stuck()
            return np.full((90, 160), int(world.time * 100) % 200, np.uint8)
        nav = r.Navigator(state, Mock(), world.forward, world.recover, world.sleep,
                          lambda: world.time, Mock(), tick=.25,
                          flight=r.FlightHeight(height=35), climb=Mock(return_value=None),
                          descend=Mock(return_value=None), on_frozen=Mock())
        nav.forward_held = lambda: world.holding
        nav.frame, nav.on_skip = frame, Mock()
        return world, nav, r.Route("录制", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -far)], replay=True)

    def stopped_once(self, lost_at, stop_at, far=300, blind=False, back=10., asking=False):
        once = [100.]
        world, nav, route = self.stopping(lost_at, lambda now: once.pop() if once and now >= stop_at else 0., back=back, far=far, asking=asking)
        if blind:
            nav.was_blind = lambda: True
        nav.climb = Mock(side_effect=lambda *_, **__: world.climbed.append(world.time) or None)
        world.climbed = []
        nav.walk(route)
        nav.on_skip.assert_not_called()
        self.assertEqual(100., world.frozen)
        self.assertLess(world.y, 50 - far)
        return world

    def test_a_stopped_picture_does_not_count_as_being_lost(self):
        """游戏自己停了 100 秒，画面回来 10 秒后认出位置：不算迷路，接着飞完。"""
        for name, lost_at, stop_at in (("丢了定位以后停的", 6., 7.), ("正飞着停的，回来才发现丢了", 6., 5.7)):
            with self.subTest(name):
                self.stopped_once(lost_at, stop_at)
        with self.subTest("问位置的时候停的"):
            self.stopped_once(6., 7., asking=True)

    def test_nor_as_being_held_in_one_place(self):
        """刚才就拿不到画面，一直停在原地等的：认出来还在老地方，也不算困住了。"""
        self.stopped_once(6., 7., blind=True, back=5.)     # 5 秒：还没到重启定位的时候，刚重启过是不查原地的

    def test_nor_as_time_spent_on_the_way_to_a_point(self):
        """一个点本来就要飞两分多钟，中间停了 100 秒：不能说这个点飞了太久。"""
        self.stopped_once(90., 91., far=1100)

    def test_no_blind_climb_the_moment_the_picture_is_back(self):
        """丢着定位要先悬停看几秒画面才许往上升。停住的时候什么也没看见，不能一回来就升。"""
        world = self.stopped_once(6., 7.)
        after = [t for t in world.climbed if t > 100]
        self.assertTrue(after)
        self.assertGreater(after[0] - (world.back_at - 10.), 2)

    def test_a_stop_on_the_very_beat_it_got_lost_still_leaves_a_try_upward(self):
        """正好在刚丢的那一拍停住：松开前进是停完以后才记的，不能再往后推，不然一次都不升，干等到按被困处理。"""
        for name, stop_at in (("刚丢的那一拍", 6.), ("下一拍", 6.25), ("过了一秒", 7.)):
            with self.subTest(name):
                once, climbed = [100.], []
                world, nav, route = self.stopping(6., lambda now: once.pop() if once and now >= stop_at else 0.)
                nav.climb = Mock(side_effect=lambda *_, **__: climbed.append(world.time) or None)
                with self.assertRaises(r.Stuck):
                    nav.walk(route)
                after = [t for t in climbed if t > 100]
                self.assertTrue(after)
                self.assertGreater(after[0], stop_at + 100 + 2)
                self.assertLess(after[0], stop_at + 100 + 10)

    def test_its_own_slow_moves_are_not_a_stopped_picture(self):
        """丢着定位时自己放平镜头、原地升，一拍也要好几秒：画面一直在动，不能当成停住，40 秒照样按被困处理。"""
        for name in ("放平镜头", "原地升"):
            with self.subTest(name):
                world, nav, route = self.stopping(6., lambda now: 0.)
                took, slow = [], Mock(side_effect=lambda *_, **__: took.append(world.time) or world.sleep(5.))
                if name == "放平镜头":
                    nav.camera_flat = slow
                else:
                    nav.climb = slow
                with self.assertRaises(r.Stuck):
                    nav.walk(route)
                self.assertTrue(any(t > 6 for t in took))
                self.assertFalse([call for call in nav.log.call_args_list if "停了一阵" in call.args[0]])
                self.assertAlmostEqual(world.time - 6, 40, delta=.6)

    def test_a_picture_that_keeps_stopping_is_given_up_in_the_end(self):
        """每一拍都卡 20 秒，没完没了：最多扣掉 150 秒，照样按被困停下。"""
        world, nav, route = self.stopping(6., lambda now: 20. if now >= 6 else 0.)
        with self.assertRaises(r.Stuck):
            nav.walk(route)
        self.assertGreater(world.time - 6, 150)
        self.assertLess(world.time - 6, 150 + 40 + 2 * 21)
