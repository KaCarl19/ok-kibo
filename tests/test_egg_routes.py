"""用纯合成目录复核拾蛋分区和近地路径，不读玩家数据。"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import egg_routes as routes, susu
from src.kibo.patrol import PROJECTIONS, VERSION, Hold
from src.kibo.patrol_mesh import apc_eggs as eggs, apc_network as net


def sample(region="xysg"):
    mesh = NS(map_params=PROJECTIONS[region])
    def at(i):
        return net.pixel(mesh, net.world((i, 1)))
    gate = susu.SusuPoint("transfer.1", "起点", "transfer", "subTransfer", None, region, *at(-1), None)
    a = susu.SusuPoint("eggNest.a", "神秘的蛋", "eggNest", "神秘的蛋", None, region, *at(2), None)
    b = replace(a, sid="eggNest.b", x=at(13)[0])
    c = replace(a, sid="eggNest.c", x=at(8)[0])
    d = replace(a, sid="eggNest.d", x=at(9)[0])
    catalog = NS(points=(a,b,c,d,gate))
    nests = eggs.directory(catalog, region)
    stop = eggs.Approach(nests[0], (1,1), 30., 10., mesh.map_params[2]/8192, at(2))
    trip = eggs.Trip(gate.sid, 28., ((0,1),(1,1)), ((0,1,29.),), ((1,stop),))
    scout = eggs.Trip(gate.sid, 28., tuple((i,1) for i in range(5)), ((0,4,29.),),
                      ((2,b.sid),(4,c.sid)))
    blocked = {s.sid:"地面不清" for s in nests[1:]}
    plan = eggs.Plan(region, nests, (trip,), blocked, 0, (scout,), (d.sid,))
    return catalog, plan, at


class Tests(TestCase):
    def test_exact_route_and_scout_never_connect_to_egg(self):
        for region in PROJECTIONS:
            catalog, plan, at = sample(region)
            near, scout, next_stop, unknown = routes.review(plan, catalog)
            self.assertEqual(near.kind, routes.NEAR)
            self.assertEqual(near.route.points, tuple(at(i) for i in (-1,0,1,2)))
            self.assertEqual(scout.route.points, tuple(at(i) for i in (-1,0,1,2)))
            self.assertEqual(next_stop.route.points, tuple(at(i) for i in (2,3,4)))
            self.assertEqual(scout.kind, routes.SCOUT)
            self.assertEqual(unknown.kind, routes.UNSEEN)
            self.assertIsNone(unknown.route)
            for item in (near, scout, next_stop):
                self.assertEqual(item.route.preview_kind, "egg-preview")
                self.assertEqual(item.route.region, region)
            self.assertNotIn((scout.point.x,scout.point.y), scout.route.points)

    def test_duplicate_stop_preserves_same_path_and_long_section_clips(self):
        catalog, plan, at = sample()
        scout, = plan.scouts
        scout = replace(scout, path=tuple((i,1) for i in range(41)),
                        spans=((0,40,29.),), stops=((40,"eggNest.b"),(40,"eggNest.c")))
        _, a, b, _ = routes.review(replace(plan, scouts=(scout,)), catalog)
        self.assertEqual(a.route.points, b.route.points)
        self.assertTrue(a.clipped and b.clipped)
        self.assertLessEqual(a.route.metres, 250.)
        self.assertEqual(a.route.points[-1], at(40))
        self.assertGreater(a.route.metres, 230.)

    def test_integrity(self):
        catalog, plan, _ = sample()
        scout, = plan.scouts
        for other in (replace(plan, unseen=()), replace(plan, unseen=("eggNest.b",)),
                      replace(plan, nests=plan.nests[:-1]), replace(plan, region="fls"),
                      replace(plan, blocked={}), replace(plan, trips=(scout,)),
                      replace(plan, scouts=(replace(scout, station="transfer.unknown"),)),
                      replace(plan, scouts=(replace(scout, stops=tuple(reversed(scout.stops))),)),
                      replace(plan, scouts=(replace(scout, path=((0,1),(5,1))),)),
                      replace(plan, scouts=(replace(scout, path=((0,1),(1,1),(0,1),(1,1),(2,1))),))):
            with self.subTest(other=other), self.assertRaises(Hold):
                routes.review(other, catalog)

    def test_two_maps_with_matching_ids_all_or_nothing(self):
        batches = {r: sample(r) for r in PROJECTIONS}
        data = NS(points=sum((c.points for c,p,_ in batches.values()), ()))
        def load(folder, region, catalog):
            return NS(region=region, mesh=NS(map_params=PROJECTIONS[region]))
        def prepare(t, *args, **kw):
            return batches[t.region][1]
        args = Path(VERSION), data, tuple(PROJECTIONS)
        with patch.object(routes.apc_local, "load", load), patch.object(routes.apc_local,"cached",return_value=()), \
                patch.object(routes.eggs, "plan", side_effect=prepare) as planner:
            items = routes.check(*args, lambda:False, lambda _:None)
            self.assertEqual(len(items), 8)
            self.assertEqual(len({(v.point.region,v.point.sid) for v in items}), 8)
            self.assertEqual(planner.call_count, 2)
            events = []
            with self.assertRaises(Hold):
                routes.check(*args, lambda:len(events)>=2, events.append)
            self.assertEqual(planner.call_count, 3)
            planner.side_effect = lambda *a, **k: batches["xysg"][1]
            with self.assertRaises(Hold):
                routes.check(*args, lambda:False, lambda _:None)
