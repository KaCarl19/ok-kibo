import unittest
from math import dist, isinf
from types import SimpleNamespace

import numpy as np

from src.kibo.obstacles import Obstacles
from src.kibo.planner import _terrain_penalty, plan_segments, relocate


class HardObstaclesTest(unittest.TestCase):
    def test_short_corner_crossing_counts_in_both_directions(self):
        from src.kibo.terrain import STEP
        mask = np.zeros((3,3), dtype=bool)
        mask[1,1] = True
        grid = Obstacles(mask, 1)
        a, b = (0,2*STEP+.2), (2*STEP+.2,0)
        self.assertTrue(grid.crosses(a,b))
        self.assertTrue(grid.crosses(b,a))

    def test_building_timber_and_cliff_leave_grass_road_and_water_open(self):
        image = np.full((100,120,3),(57,157,65),np.uint8)
        image[10:28,10:30] = (114,108,106)
        image[38:48,10:30] = (115,142,160)
        image[67:82] = (50,94,55)  # 岩壁另一侧低两级
        image[60:67,10:80] = (63,76,78)
        image[10:80,90:92] = (130,150,166)
        image[82:] = (168,140,64)
        grid = Obstacles.extract(image,np.ones(image.shape[:2],bool),1,0)
        for y,x in [(18,18),(42,20),(63,40)]:
            self.assertTrue(grid.contains((4*x,4*y)))
        for y,x in [(30,50),(45,91),(90,35)]:
            self.assertFalse(grid.contains((4*x,4*y)))

    def test_long_road_and_riverbank(self):
        image = np.full((100,160,3),(57,157,65),np.uint8)
        image[20:30,5:155] = (130,131,134)
        image[61:67,:] = (60,77,75)
        image[67:,:] = (170,145,67)
        grid = Obstacles.extract(image,np.ones(image.shape[:2],bool),.25,0)
        self.assertFalse(grid.mask.any())

    def test_target_rejects_connected_roof_and_protects_buffer(self):
        image = np.full((100,160,3),(57,157,65),np.uint8)
        image[20:50,10:45] = image[20:50,85:120] = (114,108,106)
        grid = Obstacles.extract(image,np.ones(image.shape[:2],bool),.25,15,
                                 [(80,120),(500,120)])
        self.assertTrue(grid.rejected[30,30])
        self.assertFalse(grid.mask[:,10:45].any())
        self.assertTrue(grid.mask[30,96])
        self.assertFalse(grid.mask[30,115:136].any())

    def test_registered_city_village_tower_and_town(self):
        from unittest.mock import patch
        from src.kibo.no_go import Zone
        from src.kibo.obstacles import Obstacles
        image = np.full((950,1150,3),(57,157,65),np.uint8)
        centers = [(780,880),(1100,685)]
        zones = [Zone({"polygon":[(4*(x+i),4*(y+j)) for i,j in
                                  ((-10,-10),(10,-10),(10,10),(-10,10))],"margin_m":0},.3)
                 for x,y in centers]
        with patch("src.kibo.no_go.zones",return_value=zones):
            grid = Obstacles.extract(image,np.ones(image.shape[:2],bool),.3,0,region="fls")
        for x,y in [*centers,(1038,520),(631,590)]:
            self.assertTrue(grid.buildings[y,x])

    def test_cost_and_relocation_preserve_responsibility(self):
        mask = np.zeros((40,40),bool)
        mask[15:22,17:21] = True
        grid = Obstacles(mask,1)
        self.assertTrue(isinf(_terrain_penalty(None,(40,72),(120,72),1,grid)))
        targets = [(72,68),(79,75)]
        q = relocate((76,72),targets,24,lambda x,y:not grid.contains((x,y)))
        self.assertFalse(grid.contains(q))
        self.assertTrue(all(dist(q,p)<=24 for p in targets))

    def test_planned_path_bends_around_wall(self):
        mask = np.zeros((40,40),bool)
        mask[8:28,15:20] = True
        grid = Obstacles(mask,1)
        target = SimpleNamespace(x=103,y=72,id=1)
        segments,missing = plan_segments([target],[(30,72)],"test",1,
            inside=lambda x,y: 0<=x<160 and 0<=y<160,obstacles=grid,scan_m=15)
        self.assertFalse(missing)
        path = [segments[0].transfer,*[(w.x,w.y) for w in segments[0].waypoints]]
        self.assertGreater(len(path),2)
        self.assertFalse(any(grid.crosses(a,b) for a,b in zip(path,path[1:])))
