import unittest
from math import dist
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.no_go import Zone
from src.kibo.planner import plan, plan_segments
from src.tasks.KiboRouteTask import KiboRouteTask, SENSITIVITY
from tools.plan_full import colonies


class CityRoutes(unittest.TestCase):
    def setUp(self):
        self.city = Zone({"polygon": [[-30,-50],[30,-50],[30,50],[-30,50]], "margin_m": 10}, 1)
        self.origin = (-130,0)
        self.points = [SimpleNamespace(x=x,y=0,id=i) for i,x in enumerate((100,115,130,0))]

    def check_chain(self, waypoints):
        chain = [self.origin, *((p.x,p.y) for p in waypoints)]
        self.assertFalse(any(self.city.contains(q) for q in chain))
        self.assertFalse(any(self.city.crosses(a,b) for a,b in zip(chain,chain[1:])))
        self.assertTrue(all(min(dist((p.x,p.y),q) for q in chain)<=20 for p in self.points[:3]))

    def test_plans_detour_and_skip_city_transfer_and_city_target(self):
        groups = colonies(self.points[:3],1)
        self.assertEqual(len(groups),1)
        with patch("src.kibo.planner.zones",return_value=[self.city]):
            segments, missing = plan_segments(self.points,[self.origin,(0,0)],"test",1,
                                               inside=lambda x,y:True,scan_m=25,groups=groups)
            self.assertEqual(missing,{3})
            self.assertEqual(len(segments),1)
            self.assertEqual(segments[0].transfer,self.origin)
            self.check_chain(segments[0].waypoints)
            result = plan(self.points,self.origin,"test",1,inside=lambda x,y:True,scan_m=25)
            self.assertEqual(result.skipped_ids,{3})
            self.check_chain(result.waypoints)

    def test_buffer_tangent(self):
        self.assertTrue(self.city.crosses((-80,60),(80,60)))
        self.assertFalse(self.city.crosses((-80,60.1),(80,60.1)))

    def test_walks_out_before_recall_and_mount(self):
        task = Mock()
        task._city_key = None
        task.config = {"骑乘方式":"长按空格","长按空格时长(秒)":1,SENSITIVITY:1}
        task._in_combat.return_value = task._cannot_mount_here.return_value = False
        task._flight = None
        task._mounted.return_value = True
        def sample(x):
            return SimpleNamespace(located=True,region="test",x=x,y=0,heading=90,m_per_px=1)
        task._state.side_effect = [sample(20),sample(35),sample(48)]
        actions = []
        task._hold_forward.side_effect = lambda on: actions.append("步行") if on else None
        task._recall_kibo.side_effect = lambda: actions.append("召回")
        task._tap.side_effect = lambda key, seconds: actions.append(key)
        task._leave_city = KiboRouteTask._leave_city.__get__(task)
        with patch("src.kibo.no_go.zones",return_value=[self.city]):
            self.assertTrue(KiboRouteTask._mount(task))
        self.assertEqual(actions,["步行","步行","召回","space"])
        self.assertEqual(task._summon_held, 1.)              # 高度账要从「被带高了多少」算起
        task.log_info.assert_any_call("在城区内，先走出城区")
