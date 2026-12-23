import unittest
from types import SimpleNamespace

import numpy as np

from src.kibo.coverage import Coverage
from src.kibo.minimap_cloud import CloudWatch, moving, thumbnail
from src.kibo.planner import Segment, clean_segments
from src.kibo.route import Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld


class ReliabilityTests(unittest.TestCase):
    def test_motion_ignores_hud_and_mount(self):
        frame = np.zeros((360,640,3), np.uint8)
        first = thumbnail(frame)
        frame[:40] = 255            # 顶部 HUD 图标
        frame[140:, :] = 255        # 中下部：坐骑和大翅膀、按键提示
        frame[:, :150] = 255        # 左侧小地图、任务文字
        frame[:, 550:] = 255        # 右侧队伍头像
        self.assertFalse(moving([first,thumbnail(frame)]))
        frame[60:120, 200:500] = 255  # 上部背景在动
        self.assertTrue(moving([first,thumbnail(frame)]))

    def test_static_scene_stall_recovers_twice_then_records_skip(self):
        world = SimWorld(obstacle=lambda _:True)
        world.mounted = True
        events, skipped = [], []
        nav = Navigator(world.state,lambda d:None,world.forward,self.fail,world.sleep,
                        lambda:world.time,lambda m:None,climb=world.sleep,
                        reverse=world.sleep,takeoff=0,on_frozen=self.fail,
                        route_event=lambda k,*p:events.append(k))
        frames = iter([np.full((36,64,3),80,np.uint8)]*400)
        nav.frame = lambda:next(frames)
        nav.forward_held = lambda:world.holding
        nav.on_skip = lambda:skipped.append(True)
        nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual([k for k in events if k.startswith("L")],["L1","L2"])
        self.assertEqual(skipped,[True])

    def test_coverage_requires_continuous_trusted_sphere(self):
        book = Coverage(SimpleNamespace(id=i,x=x,y=0) for i,x in enumerate((80,81)))
        for t in (0,.75,1.5):
            book.observe(t,(0,0),1,None)
        book.observe(2,(0,0),1,60)
        book.observe(3,None,1,60)
        book.observe(4,(0,0),1,60)
        book.observe(5,(0,0),1,60)
        self.assertFalse(book.scanned)
        book.observe(5.5,(0,0),1,60)
        self.assertEqual(book.scanned,{0})

    def test_cloud_levels_and_clarity(self):
        rng = np.random.default_rng(1)
        grass = np.zeros((80,80,3),np.uint8)
        grass[::2,::2] = (140,50,0)
        watch = CloudWatch()
        for _ in range(3):
            self.assertEqual(watch.observe(grass,True)[0],0)
        snow = np.full((80,80,3),235,np.uint8)
        snow += rng.integers(0,20,(80,80,1),dtype=np.uint8)  # 白但有纹理
        snow[::2, ::2] = 90
        self.assertEqual(watch.observe(snow,True)[0],0)       # 雪地+定位正常：不动作
        fog = np.full((80,80,3),240,np.uint8)                  # 白且糊
        self.assertEqual(watch.observe(fog,True)[0],1)         # 定位还在：只是前兆
        self.assertEqual(watch.observe(fog,False)[0],2)        # 定位丢了：严重
        self.assertEqual(watch.observe(grass,False)[0],0)      # 定位丢但小地图正常：不是云

    def test_directed_edge_split_and_scan_responsibility(self):
        a,b,c=(0,0),(100,0),(200,0)
        part = Segment(a,[Waypoint(*b),Waypoint(*c)],0,set())
        result,moved,pending = clean_segments([part],[(20,0),(180,0)],[(0,10)],1,
            lambda a,b:True,{(b,c)},{b},set())
        self.assertEqual((moved,pending),(0,[b]))
        self.assertEqual(len(result),2)
        self.assertEqual(result[1].transfer,(0,10))

    def test_cloud_rechecks_and_caps_descent(self):
        from src.kibo.route import Stuck
        world = SimWorld()
        world.mounted = True
        pulses = []
        nav = Navigator(world.state,self.fail,world.forward,self.fail,world.sleep,lambda:world.time,
                        lambda m:None,climb=world.sleep,takeoff=0,
                        descend=lambda seconds:pulses.append((seconds,world.holding)) or world.sleep(seconds))
        nav.cloud = lambda state:2
        with self.assertRaises(Stuck):
            nav.walk(Route("测试","模拟",[Waypoint(0,-40)]))
        self.assertEqual(pulses,[(.5,False)]*10)

    def test_extrapolation_keeps_assigned_targets(self):
        part = Segment((0,0),[Waypoint(100,0)],0,set())
        result,moved,pending = clean_segments([part],[(110,0)],[(0,0)],1,
            lambda a,b:True,set(),{(100,0)},set())
        p = result[0].waypoints[0]
        self.assertEqual((moved,pending),(1,[]))
        self.assertLessEqual(np.hypot(p.x-110,p.y),80)
        self.assertGreaterEqual(np.hypot(p.x-100,p.y),50)

    def test_history_counts_physical_events_once_in_direction(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo.stuck_points import route_history
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"runs"/"synthetic"
            folder.mkdir(parents=True)
            hit = dict(type="route_obstacle",region="fls",x=5,y=0,edge=[[0,0],[10,0]],kind="L1")
            rows = [hit,{"event":"L1 受阻"}]*4
            path = folder/"log.jsonl"
            path.write_text("\n".join(map(json.dumps,rows)),encoding="utf8")
            self.assertFalse(route_history(root,"fls")[0])
            rows.extend([hit,dict(hit,kind="narrow")])
            path.write_text("\n".join(map(json.dumps,rows)),encoding="utf8")
            blocked,trapped,_ = route_history(root,"fls")
            self.assertEqual(blocked,{((0,0),(10,0))})
            self.assertEqual(trapped,{(10,0)})
