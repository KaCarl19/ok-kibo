import unittest
from collections import deque

import numpy as np
from src.kibo.route import _map_static


class MapMotionTests(unittest.TestCase):
    def test_only_turnbacks_qualify_for_early_turn(self):
        from src.kibo.route import Waypoint, owner_turnback
        points = [Waypoint(0,0), Waypoint(0,-35)]
        for end, qualifies in [((0,-70),False),((13,-71),False),((15,-35),False),
                               ((0,-35),False),((19,-30),True)]:
            self.assertEqual(owner_turnback(points+[Waypoint(*end)],1),qualifies)
        self.assertFalse(owner_turnback(points,1))
        self.assertFalse(owner_turnback(points,0))

    def test_straight_obstruction_does_not_skip_goal(self):
        from unittest.mock import Mock
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        for end in (-70, -15):
            world = SimWorld(obstacle=lambda w: w.time < 7)
            world.mounted = True
            messages = []
            points = [Waypoint(0,0), Waypoint(0,-35), Waypoint(0,end)]
            nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                            lambda: world.time, messages.append, tick=.25, on_frozen=Mock())
            ticks = iter(range(10000))
            nav.frame = lambda: np.full((180,320), next(ticks) % 2, dtype=np.uint8)
            nav.forward_held = lambda: world.holding
            nav.walk(Route("回放","模拟",points,replay=True))
            self.assertEqual(any("折返点" in msg for msg in messages),end==-15)
            if end==-70:
                self.assertLess(world.y,-55)

    def test_slow_drift_not_static(self):
        image = np.full((36,64), 40, dtype=np.uint8)
        self.assertFalse(_map_static([image,image+2,image+4]))

    def test_reverse_requires_two_confirmations(self):
        from dataclasses import replace
        from unittest.mock import patch
        from src.kibo.route import Navigator, _back_confirmed
        from src.kibo.route_sim import SimWorld
        start = replace(SimWorld().state(), mounted=True, heading=None)
        for dist in (.9,1.,24.,25.):
            p = replace(start,y=dist,heading=0)
            self.assertEqual(_back_confirmed(start,p,p,1.),1 <= dist <= 24)
        p = replace(start,y=6.,heading=0)
        for change in (dict(y=-6),dict(heading=180),dict(y=9),dict(fix=False),
                       dict(mounted=False),dict(region="other"),dict(heading=None)):
            self.assertFalse(_back_confirmed(start,p,replace(p,**change),1.))
        with patch("src.kibo.boundary.signed_distance",return_value=30):
            self.assertFalse(Navigator._back_clearance("模拟",0,0,1.))

    def test_center_animation_only_on_textured_map(self):
        y,x = np.indices((36,64))
        image = (40 + ((x+y)%2)*100).astype(np.uint8)
        pulse = image.copy()
        pulse[12:24,24:40] += 36
        self.assertTrue(_map_static(deque([image,pulse,image])))
        self.assertFalse(_map_static([image,pulse,np.roll(image,1,1)]))
        plain = np.full_like(image,40)
        self.assertFalse(_map_static([plain,plain+(pulse-image),plain]))

    def test_large_or_localized_changes_fail(self):
        rng = np.random.default_rng(104)
        frame = rng.integers(30,170,(36,64),dtype=np.uint8)
        change = frame.copy()
        change[12:24,24:40] += 70
        self.assertFalse(_map_static([frame,change,frame]))
        change = frame.copy()
        change[11:17,6:14] += 25
        change[12:24,24:40] += 24
        self.assertFalse(_map_static([frame,change,frame]))
        self.assertFalse(_map_static([frame,None,frame]))
        self.assertFalse(_map_static([frame,frame[:18],frame]))

    def test_blind_stall_backs_once_and_requires_reacquisition(self):
        from unittest.mock import Mock
        from src.kibo.route import Navigator, Route, Waypoint, FlightHeight
        from src.kibo.route_sim import SimWorld
        for scenario in ("recovered","no_heading","still","identical","animated"):
            with self.subTest(scenario=scenario):
                world = SimWorld(missing=1., obstacle=lambda w: not w.backwards and w.missing > 0)
                world.mounted = True
                calls = []
                def reverse(seconds):
                    self.assertFalse(world.holding)
                    calls.append(seconds)
                    if scenario != "still":
                        world.press("s",seconds)
                    if scenario != "no_heading":
                        world.missing = 0
                route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0,-100)],
                              actions=[dict(x=1000,y=1000,key="up",dur=1)])
                msgs = []
                nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                                lambda: world.time, msgs.append, tick=.25, on_frozen=Mock(), reverse=reverse)
                nav.flight = FlightHeight()
                nav.forward_held = lambda: world.holding
                nav.climb = world.sleep
                nav.descend = world.sleep
                it = iter(range(20000))
                amp = {"identical":0, "animated":150}.get(scenario,1)
                nav.frame = lambda: np.full((180,320),50+amp*(next(it)%2),dtype=np.uint8)
                nav.walk(route)
                self.assertEqual(calls,[] if scenario in ("identical","animated") else [.75])
                self.assertEqual(any("重试原途径点" in msg for msg in msgs),scenario=="recovered")
                if scenario=="recovered":
                    self.assertLess(world.y,-80)
