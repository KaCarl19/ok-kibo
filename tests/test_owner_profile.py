"""149 离线剖面与偏置。使用合成连续平地、独立坏读数和模拟时间。"""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.spatial import owner_profile as r
from tools.spatial.build_owner_profile import groups, coverage
from tools.spatial.replay_owner_profile import candidate_windows, distribution


def flat(height=24):
    return [[[x, 0, height] for x in range(0, 800, 2)]]


def sample(i, height=35, anchor=35):
    return r.ProfileSample(i*.75, (100+i*6, 0), 90., height, anchor, .9)


def feed(trim, observations):
    return [trim.request(p.t,p,1.,p.xy[0]) for p in observations]


class ProfileTest(unittest.TestCase):
    def test_numeric_resource_and_suffix(self):
        data = json.loads(r.PROFILE_PATH.read_bytes())
        self.assertEqual(8, len(data))
        for name in r.PROFILE_SEGMENTS:
            route = r.Route.load(Path(__file__).resolve().parents[1]/"assets/routes/full"/(name+".json"))
            profile = r.owner_profile(route)
            self.assertTrue(profile, name)
            self.assertEqual(profile, r.owner_profile(replace(route,waypoints=route.waypoints[2:]),2))
            self.assertFalse(r.owner_profile(replace(route,waypoints=route.waypoints[2:])))
            self.assertFalse(r.owner_profile(replace(route,region="其他地图")))
            self.assertTrue(all(len(p)==3 and all(type(v) in (float,int) for v in p)
                                for group in profile for p in group))

    def test_corrupt_or_absent(self):
        route = r.Route.load(Path(__file__).resolve().parents[1]/"assets/routes/full/full-fls-01.json")
        with TemporaryDirectory() as td:
            p = Path(td)/"missing"
            self.assertFalse(r.owner_profile(route,path=p))
            for bad in ("{", "null", "[[]]", "[]" , "42"):
                p.write_text(bad, "utf8")
                self.assertFalse(r.owner_profile(route,path=p))
            for bad in (0, -5, float("nan"), True, [], "3"):
                data = json.loads(r.PROFILE_PATH.read_bytes())
                data[0][1][0][0][2] = bad
                p.write_text(json.dumps(data), "utf8")
                self.assertFalse(r.owner_profile(route,path=p))

    def test_spike_and_gap_in_builder(self):
        seq = [dict(t=i*.2,x=2*i,y=0,scale=1) for i in range(22)]
        readings = [(i,[2*i,0,9 if i==4 else 30]) for i in range(22) if not 9 <= i < 16]
        runs = groups(seq,readings,0,21)
        self.assertEqual([4,4,6],list(map(len,runs)))
        self.assertTrue(all(p[2]==30 for g in runs for p in g))
        self.assertEqual((14,44), coverage([(0,0),(44,0)],runs,1))
        self.assertIsNone(r.ProfileTrim(runs,0).match(replace(sample(0),xy=(24,0)),1)[0])

    def test_consistency_rate_limit_and_undo(self):
        trim = r.ProfileTrim(flat(),0)
        self.assertEqual([0,0,1.2],feed(trim,[sample(i) for i in range(3)]))
        trim.applied(1.5,1.2)
        self.assertEqual(-.5, trim.request(1.75,None,1,112,"缺读"))
        trim.applied(1.75,-.5)
        self.assertAlmostEqual(-.7,trim.request(3,None,1,112))
        trim.applied(3,-.7)
        self.assertEqual(0,trim.request(4,None,1,112))
        self.assertEqual(0,trim.bias)

    def test_dead_band_and_negative(self):
        trim = r.ProfileTrim(flat(32),0)
        trim.applied(0,1.)
        self.assertEqual([0]*4,feed(trim,[sample(i,34,34) for i in range(1,5)]))
        self.assertEqual([-1],feed(trim,[sample(5,31,31)]))

    def test_no_noise_ratchet_or_negative_bias(self):
        trim = r.ProfileTrim(flat(),0)
        for i in range(1,65):
            h = 35 if i%3 else 23
            self.assertEqual(0,feed(trim,[sample(i,h,h)])[0])
        trim.applied(60,-10)
        self.assertEqual(0,trim.bias)
        trim.applied(62,50)
        self.assertEqual(trim.LIMIT,trim.bias)

    def test_cap_with_sustained_high(self):
        trim = r.ProfileTrim(flat(),0)
        for i in range(15):
            delta = feed(trim,[sample(i)])[0]
            if delta > 0:
                self.assertLessEqual(trim.bias+delta,trim.LIMIT)
                self.assertLessEqual(delta,1.2)
                trim.applied(i*.75,delta)
            if trim.bias == trim.LIMIT:
                break
        self.assertAlmostEqual(trim.LIMIT,trim.bias)

    def test_canopy_ground_confusion(self):
        for ref,h,anchor in [(14,34,34),(20,36,36),(24,35,24),(24,35,None),(24,65,65)]:
            trim = r.ProfileTrim(flat(ref),0)
            self.assertFalse(any(feed(trim,[sample(i,h,anchor) for i in range(12)])))
        bimodal = flat()
        for p in bimodal[0][::2]:
            p[2] += 12
        self.assertFalse(any(feed(r.ProfileTrim(bimodal,0),[sample(i) for i in range(10)])))
        self.assertFalse(any(feed(r.ProfileTrim(flat(),0),[sample(i,35+(i%2)*9) for i in range(10)])))

    def test_crest_misalignment_or_reversed(self):
        for change in (dict(heading=270.),dict(heading=120.),dict(confidence=.6)):
            self.assertFalse(any(feed(r.ProfileTrim(flat(),0),[replace(sample(i),**change) for i in range(6)])))
        self.assertFalse(any(feed(r.ProfileTrim(flat(),0),
                                  [replace(sample(i),xy=(100+i*6,6)) for i in range(6)])))
        ridge = flat()
        for p in ridge[0]:
            if p[0] > 112:
                p[2] -= 4
        self.assertFalse(any(feed(r.ProfileTrim(ridge,0),[sample(i) for i in range(3)])))

    def test_reference_low_impulse_and_missing(self):
        for heights in (flat(35),flat(),[]):
            if heights and heights[0][0][2] == 35:
                heights[0][56][2] = 18
            elif heights:
                heights[0] = heights[0][:55]
            self.assertFalse(any(feed(r.ProfileTrim(heights,0),[sample(i) for i in range(3)])))

    def test_timing_position_and_freshness(self):
        for seq in ([sample(0),sample(2)], [replace(sample(i),t=i*.45) for i in range(3)],
                    [replace(sample(i),xy=(100+i*4,0)) for i in range(3)],
                    [sample(0),sample(1),sample(1),sample(3)],
                    [sample(0),sample(1),replace(sample(2),height=math.nan)],
                    [sample(0),sample(1),replace(sample(2),t=.25)]):
            self.assertFalse(any(feed(r.ProfileTrim(flat(),0),seq)))
        trim = r.ProfileTrim(flat(),0)
        feed(trim,[sample(0),sample(1)])
        self.assertEqual(0., trim.request(2,sample(2),1,112))
        self.assertFalse(trim.window)

    def test_minute_summary(self):
        trim = r.ProfileTrim(flat(),0)
        log = Mock()
        feed(trim,[sample(0),sample(1)])
        trim.report(59.9,log)
        log.assert_not_called()
        trim.report(60,log)
        self.assertIn("偏置 0.00 米，配对 2，拒绝原因 持续不足 2",log.call_args.args[0])
        self.assertFalse(trim.reasons)
        self.assertEqual(0,trim.pairs)

    def test_diagnostics_do_not_fill_in_gaps(self):
        rows = [(i*.75,(6*i,0),1,(10,None)) for i in range(3)]
        self.assertEqual([1,0],candidate_windows(rows))
        self.assertEqual("—",distribution([]))


class ProfileNavigationTest(unittest.TestCase):
    def nav(self):
        n = r.Navigator(Mock(),Mock(),Mock(),Mock(),Mock(),Mock(),Mock(),
                        climb=Mock(return_value=None),descend=Mock(return_value=None),
                        flight=r.FlightHeight(height=35))
        n.owner_route = r.Route("test","test",[r.Waypoint(0,0),r.Waypoint(800,0)])
        n.owner_path,n.owner_cum = [(0,0),(800,0)], [0,800]
        n.remaining_index = 1
        n.owner_actions,n.owner_index = [],0
        n.owner_heights = []
        n.owner_lost_debt = n.owner_cal_retry_s = n.owner_takeoff_s = 0.
        n.owner_open_t = n.owner_open_block_s = -math.inf
        n.owner_ridge_drop_at = None
        n.owner_open_count = 0
        n.owner_rejoining = n.takeoff_pending = False
        n._owner_open_mask = (("test",id(n.owner_cum)), [(x,False,1) for x in range(0,800,4)])
        n.profile_safe = Mock(return_value=True)
        n.profile_trim = r.ProfileTrim(flat(),0)
        n.profile_ground = 0
        return n

    def tick(self,n,i,valid=True):
        obs = sample(i)
        n.clock.return_value = obs.t
        n.owner_progress = obs.xy[0]
        state = SimpleNamespace(region="test", x=obs.xy[0],y=0,heading=90,score=.9)
        n.last_route_position = ("test",state.x,0)
        n.flight.profile_checked = True
        n.flight.profile_sample = obs if valid else None
        if valid:
            n.flight.record_replay_height(obs.t,obs.height,None)
        return n._profile_tick(state,1,True)

    def test_flight_bookkeeping_and_return(self):
        n = self.nav()
        self.assertEqual([False,False,True],[self.tick(n,i) for i in range(3)])
        self.assertAlmostEqual(.15,n.descend.call_args.args[0])
        self.assertAlmostEqual(33.8,n.flight.height)
        self.assertFalse(n.flight.replay_samples)
        self.assertTrue(self.tick(n,3,False))
        self.assertAlmostEqual(35,n.flight.height)
        self.assertAlmostEqual(0,n.profile_trim.bias)
        self.assertAlmostEqual(.15,n.climb.call_args.args[0])
        self.assertFalse(self.tick(n,4,False))
        self.assertEqual(1,n.climb.call_count)

    def test_short_hold_uses_actual_seconds_and_ground_reset(self):
        n = self.nav()
        n.descend.return_value = .09
        for i in range(3):
            self.tick(n,i)
        self.assertAlmostEqual(.72,n.profile_trim.bias)
        n.flight.grounded += 1
        self.assertFalse(self.tick(n,3))
        self.assertEqual(0,n.profile_trim.bias)
        n.climb.assert_not_called()

    def test_vetoes(self):
        for field,value in (
            ("owner_heights",[(111,30)]), ("owner_lost_debt",1), ("owner_floor_back",(200,1)),
            ("owner_actions",[dict(_s=220,key="up",dur=.1)]),
            ("owner_actions",[dict(_s=510,key="up",dur=3.5)]),
            ("owner_actions",[dict(_s=158,key="down",dur=.1)]),
            ("owner_takeoff_s",80), ("owner_open_t",0), ("owner_open_block_s",120),
            ("owner_deferred_down",[1]), ("_deferred_trim_m",3), ("owner_wall_t",0),
            ("owner_ridge_drop_at",80), ("_owner_open_blocked",Mock(return_value=True)),
            ("_owner_tree_ahead",Mock(return_value=30)), ("profile_safe",Mock(return_value=False)),
            ("local_obstacles",[dict(region="test",segment="test",count=2,x=180,y=0)]),
            ("owner_open_count",r.OWNER_OPEN_LIMIT), ("descent_ready",3),
            ("flight.floor",34), ("flight.hit_floor",34), ("flight.floor_pending",30),
            ("flight.terrain_credit",3), ("flight.canopy",30), ("flight.height",28), ("flight.awaiting_takeoff",True)):
            with self.subTest(field=field):
                n = self.nav()
                setattr(n.flight if field.startswith("flight.") else n,field.split(".")[-1],value)
                self.assertFalse(any(self.tick(n,i) for i in range(3)))
                n.descend.assert_not_called()

    def test_bundled_and_terrain(self):
        for level in (2,None):
            n = self.nav()
            n._owner_open_mask[1][38] = (152,False,level)
            self.assertFalse(any(self.tick(n,i) for i in range(3)))
        with patch.object(r,"BUNDLED_OBSTACLES",
                          r.BUNDLED_OBSTACLES+[dict(region="test",x=220,y=0,reason="大树")]):
            n = self.nav()
            self.assertFalse(any(self.tick(n,i) for i in range(3)))

    def test_missing_read_breaks_confirmations_but_throttle_does_not(self):
        for checked in (True, False):
            n = self.nav()
            self.tick(n,0)
            self.tick(n,1)
            n.clock.return_value = 1.
            n.flight.profile_checked = checked
            state = SimpleNamespace(score=.9)
            self.assertFalse(n._profile_tick(state,1,True))
            self.assertEqual(not checked,self.tick(n,2))

    def test_no_runtime_profile_hooks(self):
        from src.kibo import route
        from src.tasks.KiboRouteTask import KiboRouteTask
        for obj, names in ((route, ("ProfileTrim", "ProfileSample", "owner_profile")),
                           (route.Navigator, ("_profile_tick", "_profile_veto")),
                           (KiboRouteTask, ("_profile_safe", "_profile_route"))):
            for name in names:
                self.assertFalse(hasattr(obj, name))
        self.assertFalse(any(k.startswith("profile_") for k in route.FlightHeight.__dataclass_fields__))
