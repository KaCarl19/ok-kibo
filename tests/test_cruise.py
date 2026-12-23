import runpy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.apmap_client import MapState
from src.kibo.planner import shorten_segment
from src.kibo.route import FlightHeight, MOUNT_FAILED, Navigator, Route, Stuck, Waypoint


from src.kibo.terrain import Terrain

flat_grid = Terrain(np.zeros((1, 1), dtype=int), np.zeros((1, 1), dtype=bool))


class CruiseTests(unittest.TestCase):
    def test_ground_and_integrated_keys(self):
        flight = FlightHeight(up=10, down=5)
        flight.ground(1)
        flight.integrate(4)
        flight.integrate(1.2)
        self.assertEqual(flight.height, 52)
        pulse = flight.correction()
        self.assertLess(pulse, 0)
        flight.integrate(pulse)
        self.assertEqual(flight.height, 42)
        flight.ground(3)
        self.assertEqual(flight.height, 36)
        flight.ground(255)
        while (pulse := flight.correction(rise=3)) > 0:
            flight.integrate(pulse)
        self.assertEqual(flight.height, 75)
        self.assertEqual(flight.correction(rise=3), 0)

    def test_high_cruise_sends_down_then_stops_inside_band(self):
        t = [0.]
        downs = []
        import time
        flight = FlightHeight(height=56)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            downs.append(seconds)
            sleep(seconds)
            return seconds
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=self.fail)
        nav.lookahead = lambda _: flat_grid
        nav._height_trusted = lambda: True  # 有近期可信锚点才会下降
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertTrue(downs)
        self.assertTrue(all(pulse == .75 for pulse in downs))
        self.assertAlmostEqual(flight.height,50)

    def test_untrusted_height_never_descends(self):
        t = [0.]
        flight = FlightHeight(height=56)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=lambda s: self.fail("不该下降"), climb=self.fail)
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))

    def test_leveled_camera_allows_descent_without_anchor(self):
        # 2026-12-08：视角放平后估计高度可用，谷地上空要能降下来（主人「飞的太高」「完全不敢下降」）
        t, calls = [0.], []
        flight = FlightHeight(height=90)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*6, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            calls.append(seconds)
            return seconds
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=lambda s: None)
        nav.lookahead = lambda _: flat_grid
        nav.camera_level = lambda: True
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertTrue(calls)

    def test_periodic_ground_probe_descends_then_resets(self):
        # 2026-12-08：估计高度在谷地上空严重偏低，定期按住下降直到落地；水面不出落地提示时超时归零
        t, calls = [0.], []
        flight = FlightHeight(height=50, target=50)
        def sleep(seconds):
            t[0] += seconds
        def state():
            return MapState("模拟", 0, -t[0]*1.5, 0, 1, True, 1, None, t[0], True)
        def descend(seconds):
            calls.append(seconds); t[0] += seconds
            return seconds
        climbs = []
        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda:t[0], Mock(),
                        tick=.3, flight=flight, descend=descend, climb=climbs.append)
        nav.probe_period, nav.probe_max = 5., 6.
        nav.walk(Route("测试","模拟",[Waypoint(0,-55)]))
        self.assertIn(15 / flight.up, climbs)
        self.assertTrue(calls)
        self.assertLessEqual(max(calls), nav.tick)

    def test_interrupted_probe_retries_after_half_period(self):
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        nav.probe_start, nav.probe_period = 5., 40.
        nav._cancel_probe(12.)
        self.assertIsNone(nav.probe_start)
        self.assertEqual(nav.last_ground + nav.probe_period, 32.)
        nav._cancel_probe(18.)
        self.assertEqual(nav.last_ground + nav.probe_period, 32.)

    def test_ground_change_during_descent_skips_integration(self):
        flight = FlightHeight(height=20)
        def descend(seconds):
            flight.grounded += 1
            return seconds
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock(),
                        flight=flight, descend=descend)
        nav._descend(.3)
        self.assertEqual(flight.height, 20)

    def test_ground_trust_requires_original_level_and_valid_fix(self):
        flight = FlightHeight(height=12, ground_time=8)
        flight.record_ground_level(True, 2)
        self.assertEqual(flight.observed_height(9, True, 2), 12)
        self.assertIsNone(flight.observed_height(9, False, 2))
        flight.ground(3)  # 相差一层：高度已按层修正，仍可信
        self.assertEqual(flight.observed_height(9, True, 3), flight.height)
        flight.ground(4)  # v6：上坡（地面更高）仍可信
        self.assertIsNotNone(flight.observed_height(9, True, 4))
        self.assertIsNone(flight.observed_height(9, True, 0))  # 地面下降超过一层：不可信
        flight.record_ground_level(False, 255)
        # 未审核地形：触地后 25 秒内可信，之后不可信
        self.assertEqual(flight.observed_height(9, True, 255), flight.height)
        self.assertIsNone(flight.observed_height(40, True, 255))
        self.assertIsNone(flight.observed_height(9, False, 255))

    def test_portrait_of_ridge_uses_highest_level_once(self):
        from src.kibo.terrain import Terrain
        levels = np.array([[1,3,1,3]], dtype=np.uint8)
        terrain = Terrain(levels, np.zeros_like(levels, dtype=bool))
        self.assertEqual(terrain.ahead((0,0),(12,0)),(False,2))

    def test_distance_anchor_needs_two_unambiguous_observations(self):
        flight = FlightHeight(height=50)
        def observe(points):
            flight.correct_marker(50,(0,0),1,points,lambda x,y: 1)
        observe([(30,0),(35,0)])
        self.assertEqual(flight.height,50)
        observe([(30,0)])
        self.assertEqual(flight.height,50)
        observe([(30,0)])
        self.assertEqual(flight.height,47)

    def test_frozen_fix_restarts_without_collision_and_resumes(self):
        t = [0.]
        events = []
        def state():
            return MapState("模拟", 0, 0 if t[0] < 6 else -40, 0, 1, True, 1, None, t[0], True)
        nav = Navigator(state, Mock(), Mock(), self.fail,lambda s:t.__setitem__(0,t[0]+s),
                        lambda:t[0],Mock(),on_frozen=lambda:events.append("重启"),takeoff=0,
                        climb=self.fail,route_event=lambda k,*p:events.append(k))
        nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual(events,["重启"])

    def test_three_failed_summons_without_text_enter_narrow(self):
        t=[0.]
        events=[]
        def state():
            return MapState("模拟",0,0,t[0] % 2,1,True,1,None,t[0],False)
        def sleep(s):
            t[0]+=s
        nav=Navigator(state,Mock(),Mock(),self.fail,sleep,lambda:t[0],Mock(),tick=.3,
                      climb=self.fail,reverse=sleep,mount=lambda:MOUNT_FAILED,takeoff=0,
                      on_frozen=self.fail,route_event=lambda k,*p:events.append(k))
        with self.assertRaises(Stuck):
            nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual(events,["L3","narrow"])

    def test_uncross_preserves_start_and_each_waypoint_object(self):
        points=[Waypoint(0,0),Waypoint(3,3,False),Waypoint(0,3),Waypoint(3,0)]
        order=shorten_segment(points,lambda a,b:True)
        self.assertIs(points[0],order[0])
        self.assertCountEqual(order,points)
        self.assertNotEqual(points,order)

    def test_refresh_waits_for_world_default_no_click(self):
        with patch.dict("sys.modules",{"ok":SimpleNamespace(BaseTask=object)}):
            guard=runpy.run_path(str(Path("src/tasks/KiboRouteTask.py")))["KiboRouteTask"]._refresh_guard
        ref=np.full((54,96,3),80,np.uint8)
        world=ref+80
        for enabled in (False, True):
            task=SimpleNamespace(_refresh_enabled=True,_refresh_paused=0.,_refresh_next=0.,
                                 _refresh_reference=lambda:ref,_in_navigation=True,_child=None,
                                 _force_release=Mock(),_pressed={"ctrl"},_holding=True,
                                 _game_front=lambda:True,config={"允许处理氪金相关画面":enabled},
                                 _checking_refresh=False,executor=Mock(),click=Mock(),_box_next=float("inf"),
                                 next_frame=Mock(side_effect=[ref,ref,world,world]))
            service=Mock()
            from src.kibo.map_service import MapService
            with patch.object(MapService,"instance",return_value=service), patch("time.sleep"), patch(
                    "bsm.calibrate.detect_minimap",side_effect=lambda f: (1,) if f is world else None):
                guard(task)
            task.click.assert_not_called()
            task._force_release.assert_any_call("ctrl")
            self.assertFalse(task._holding)
            self.assertEqual([c.args[0] for c in service.set_flight_status.call_args_list],
                             ["4 点刷新已暂停，请依次关闭月卡和奖励提示，返回大世界",""])
            self.assertEqual(task.next_frame.call_count, 4)
