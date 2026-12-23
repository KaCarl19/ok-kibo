"""仅用内存合成 NPZ、原生位图、公开类型和原算法，不依赖本机地图。"""
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from math import dist, nextafter
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

import numpy as np

from src.kibo import foot_approach as foot, foot_kernel as k
from src.kibo.patrol_mesh.apc_flight import Hold, Terrain
from src.kibo.patrol_mesh.terrain import Surface
from src.kibo.susu import SusuPoint


CENTER = (4096., 4096.)


def archive(**arrays):
    out = BytesIO()
    np.savez(out, **arrays)
    return out.getvalue()


class Packs(dict):
    name = "2868078"

    def __truediv__(self, key):
        return Obj(read_bytes=lambda: self[key])


def volume(cx, cz, scale):
    side = 64//scale
    chunks = {}
    for i in range(int(cx//64)-1, int(cx//64)+2):
        for j in range(int(cz//64)-1, int(cz//64)+2):
            full = np.full((side//4)**2//16, (1 << 64)-1, np.uint64)
            chunks[i, j] = full, np.zeros_like(full), np.zeros(len(full)+1, int), np.array([], np.uint64)
    return Obj(scale=scale, side=side, base=-4., ny=16, chunks=chunks,
               bounds=(cx-160, -4., cz-160, cx+160, 16*scale-4., cz+160))


class Scene:
    def __init__(self, region="xysg", *, distance=40., slope=.02, allowed=lambda a, b: True):
        cx, cz, size = foot.PROJECTIONS[region]
        self.m = m = Surface.__new__(Surface)
        m.region, m.version, m.map_params = region, "2868078", (cx, cz, size)
        m.origin, m.rot = np.array((cx-150., 0., cz-150.)), np.eye(3)
        m.grid = np.array([1, 1, 300., 300.])
        m.vertices = np.array([(cx+x, 1.+slope*x, cz+z)
                               for x, z in ((-150, -150), (150, -150), (150, 150), (-150, 150))])
        m.triangles = np.array([[0, 1, 2], [0, 2, 3]])
        m.first, m.tags = np.array([0, 2]), np.array([0, 0])
        self.links, self.starts = [1, 0], [0, 1, 2]
        self.t = Terrain(m, None, allowed)
        self.volumes = [volume(cx, cz, s) for s in ((1, 2) if region == "fls" else (1,))]
        self.gate = SusuPoint("station", "合成练习区·简易节点", "transfer", "subTransfer",
                              None, region, *CENTER, None)
        self.goal = SusuPoint("group", "库库", "kiboHabitat", "500304", None, region,
                              4096.+distance/self.t.scale, 4096., None)
        self.catalog = Obj(points=[self.gate, self.goal,
                                  replace(self.goal, sid="b", category="boss", x=5000.),
                                  replace(self.goal, sid="c", category="exploreChallenge", x=3000.)])
        self.border = [(3200, 3200), (4900, 3200), (4900, 4900), (3200, 4900)]
        self.zone = [(3400, 3400), (3500, 3400), (3500, 3500)]

    def block(self, x, y, z):
        # 在原生 1 米混合块里仅封闭一个体素，其余 63 格保持开放。
        v = self.volumes[0]
        iy = int(y-v.base)
        key = x//64, z//64
        full, mixed, prefix, _ = v.chunks[key]
        word, bit = divmod((z%64//4)*16+x%64//4, 64)
        index = word+4*(iy//4)
        mask = np.uint64(1 << bit)
        full[index] &= ~mask
        mixed[index] |= mask
        prefix[index+1:] = 1
        sub = (iy%4)*16+(z%4)*4+x%4
        v.chunks[key] = full, mixed, prefix, np.array([1 << sub], np.uint64)

    def pack(self):
        m = self.m
        files = self.t.verified_folder = Packs()
        files[m.region+".npz"] = archive(vertices=m.vertices, triangles=m.triangles, tags=m.tags,
                                         rotation=m.rot, origin=m.origin, grid=m.grid, tile_starts=m.first,
                                         links=self.links, link_starts=self.starts)
        for v in self.volumes:
            full, mixed, prefix, bits = zip(*v.chunks.values())
            files[f"{m.region}-space-{v.scale}m.npz"] = archive(
                chunks=list(v.chunks), full=full, mixed=mixed, prefix=prefix, bits=np.concatenate(bits),
                offsets=np.cumsum([0]+[len(a) for a in bits]), base=v.base, ny=v.ny, bounds=v.bounds)
        self.hashes = {name: sha256(blob).hexdigest() for name, blob in files.items()}

    def prepare(self, *, pack=True, stopped=lambda: False):
        if pack:
            self.pack()
        r = self.t.region
        border = {"regions": {r: self.border}}
        zones = {r: [dict(polygon=self.zone, margin_m=3.)]}
        with patch.object(foot, "FILES", {r: self.hashes}), patch.object(foot, "outer_buildings", return_value=[]), \
             patch.object(foot, "GAME_BOUNDARY_FILE", Obj(read_text=lambda enc: json.dumps(border))), \
             patch.object(foot, "BUNDLED", Obj(read_text=lambda enc: json.dumps(zones))):
            return foot.prepare(self.t, self.volumes, self.catalog, stopped=stopped)


def query(data, origin=CENTER, **options):
    kw = dict(stopped=lambda: False, clock=lambda: 1., deadline=2., region=data.terrain.region)
    kw.update(options)
    return foot.diagnose(data, origin=origin, **kw)


class Binding(unittest.TestCase):
    def test_tampered_pack_or_mesh(self):
        s = Scene()
        s.pack()
        s.t.verified_folder["xysg.npz"] += b"x"
        with self.assertRaisesRegex(Hold, "摘要"):
            s.prepare(pack=False)
        s.pack()
        s.m.vertices[0, 0] += .002
        with self.assertRaisesRegex(Hold, "原始网格"):
            s.prepare(pack=False)
        s.m.vertices[0, 0] -= .01
        with self.assertRaisesRegex(Hold, "分块越界"):
            s.prepare()

    def test_require_both_city_volumes_and_match_content(self):
        s = Scene("fls")
        s.pack()
        next(iter(s.volumes[1].chunks.values()))[0].fill(0)
        with self.assertRaisesRegex(Hold, "体素与原始网格不符"):
            s.prepare(pack=False)
        s.volumes.pop()
        with self.assertRaisesRegex(Hold, "体素精度不全"):
            s.prepare()

    def test_missing_restrictions_duplicate_habitats_or_version(self):
        s = Scene()
        s.catalog.points.pop()
        with self.assertRaises(Hold):
            s.prepare()
        s = Scene()
        s.catalog.points.append(s.goal)
        with self.assertRaisesRegex(Hold, "群落目录"):
            s.prepare()
        s.m.version = "old"
        with self.assertRaisesRegex(Hold, "版本"):
            s.prepare()

    def test_prepare_cancellation(self):
        with self.assertRaisesRegex(Hold, "停止"):
            Scene().prepare(stopped=iter([False, False, True]).__next__)

    def test_unknown_origin_region_and_changed_inputs(self):
        s = Scene()
        data = s.prepare()
        for p in (None, (True, 1.), (float("nan"), 0), (0., 8192.), (1.,), [4096., 4096.]):
            self.assertEqual(query(data, p).code, "rejected")
        self.assertEqual(query(data, region="fls").code, "rejected")
        s.volumes[0].chunks = {}
        self.assertIn("变化", query(data).issue)
        s = Scene()
        data = s.prepare()
        s.catalog.points[0] = replace(s.gate, x=4098.)
        self.assertIn("变化", query(data).issue)


class Geometry(unittest.TestCase):
    def test_both_regions_exact_origin_and_nominal_only(self):
        for region in ("xysg", "fls"):
            s = Scene(region)
            data = s.prepare()
            r = query(data, (4097.25, 4096.), station=s.gate)
            self.assertEqual(r.code, "candidate", r)
            self.assertEqual((r.region, r.station_sid, r.target_sid), (region, "station", "group"))
            self.assertEqual((r.attempts, r.refusals), (1, ()))
            self.assertEqual((r.executable, r.grounded, r.scanned, r.return_verified), (False, None, 0, False))
            self.assertIn("静态", r.summary())
            line = r.line
            self.assertTrue(line.nominal_only)
            self.assertEqual(line.relative_xyz[0], (0., 0., 0.))
            self.assertEqual(line.relative_xyz[0], line.relative_xyz[-1])
            self.assertAlmostEqual(line.relative_xyz[1][1], .02*4.845, places=4)
            self.assertAlmostEqual(line.remaining_m, 40.-1.25*s.t.scale-4.845)
            self.assertAlmostEqual(line.roundtrip_m, 9.69)
            self.assertGreater(line.gain_m, 0.)
            self.assertGreater(line.upper_3d_m, line.remaining_m+5.)
            self.assertGreater(line.margin_m, .001)
            self.assertNotIn("4097", repr(r))
            self.assertIsNone(s.t.bands)

    def test_voxels_unknown_and_city_second_veto(self):
        s = Scene("fls")
        for full, *_ in s.volumes[1].chunks.values():
            full.fill(0)
        self.assertEqual(query(s.prepare()).issue, "原起点/2米净空")
        s = Scene()
        del s.volumes[0].chunks[0, -1]
        self.assertIn("体素缺失", query(s.prepare()).issue)

    def test_water_nonordinary_slope_relief_and_missing_link(self):
        for slope, tag, expected in ((.02, 1, "水面"), (.02, 2, "非普通"), (.21, 0, "坡度"),
                                     (.18, 0, "高差"), (.02, 0, "双向连接")):
            s = Scene(slope=slope)
            s.m.tags[0] = tag
            s.links = [1, 1]
            self.assertIn(expected, query(s.prepare()).issue)

    def test_gap_overlap_and_discontinuous_seam(self):
        for dz, dy, reason in ((.005, 0., "缺面"), (-.005, 0., "叠层"), (0., .005, "断阶")):
            s = Scene()
            m = s.m
            moved = m.vertices[[0, 2]].copy()
            moved[0, 2] += max(dz, 0.)
            moved[1, 2] += min(dz, 0.)
            moved[:, 1] += dy
            m.vertices = np.vstack([m.vertices, moved])
            m.triangles[1] = [4, 5, 3]
            self.assertIn(reason, query(s.prepare()).issue)

    def test_augmented_zone_veto_and_static_points(self):
        s = Scene()
        s.zone = [(4128., 4096.), (4130., 4096.), (4130., 4100.)]
        self.assertIn("禁区", query(s.prepare()).issue)
        for index, reason in ((2, "首领"), (3, "挑战")):
            s = Scene()
            s.catalog.points[index] = replace(s.catalog.points[index], x=4096.)
            self.assertIn(reason, query(s.prepare()).issue)
        s = Scene()
        s.border[0], s.border[3] = (3970., 3200.), (3970., 4900.)
        self.assertIn("边界", query(s.prepare()).issue)

    def test_reverse_braking_only_vetoes_every_branch(self):
        s = Scene(allowed=lambda a, b: not (a[0] > 4096. and b[0] < 4096. and dist(a, b)*2100/8192 > 6.))
        r = query(s.prepare())
        self.assertEqual((r.code, r.attempts, r.line), ("blocked", 5, None))
        self.assertEqual(r.refusals, (("返程制动/原地形限制拒绝", 5),))

    def test_every_reverse_stop_spoke_is_required(self):
        scale = 2100/8192
        west = 4096.-1.5/scale, 4096.
        s = Scene(allowed=lambda a, b: not (dist(a, west) < 1.e-8 and b == CENTER))
        self.assertEqual(query(s.prepare()).issue, "原起点/原地形限制拒绝")

    def test_strict_nominal_reverse_and_offsets(self):
        def deny_straight_back(a, b):
            return not (b == CENTER and a[0] > 4096. and a[1] == 4096. and dist(a, b)*2100/8192 > 4.)
        r = query(Scene(allowed=deny_straight_back).prepare())
        self.assertEqual(r.refusals, (("返程/原地形限制拒绝", 1),))
        self.assertEqual((r.attempts, r.line.offset_deg), (2, -7.))

    def test_one_voxel_only_in_braking_tail(self):
        for x, stage in ((6, "返程制动"), (20, "去程制动")):
            s = Scene()
            s.block(x, 2, -44)
            r = query(s.prepare())
            self.assertEqual(r.refusals, ((stage+"/1米净空", 5),))
            self.assertIsNone(r.line)

    def test_outer_column_and_one_millimetre_upper_boundary(self):
        for level, code in ((1.499, "rejected"), (1.498, "candidate")):
            s = Scene(slope=0.)
            s.m.vertices[:, 1] = level
            s.block(11, 4, -41)
            r = query(s.prepare())
            self.assertEqual(r.code, code, r)
            if r.line:
                self.assertAlmostEqual(r.line.margin_m, .002)

    def test_exact_stop_before_near_and_no_uncertain_crossing(self):
        self.assertAlmostEqual(k.RADIUS, 3.214402165539029)
        self.assertAlmostEqual(k.MINIMUM, 3.36)
        self.assertAlmostEqual(k.TAIL, 6.82)
        with self.assertRaises(Hold):
            k.branch((0., 0.), (11.5, 0.), 0.)
        p = k.branch((0., 0.), (nextafter(11.5, 12.), 0.), 0.)
        self.assertTrue(p.near)
        self.assertLess(p.reverse[0], 0.)
        self.assertEqual(query(Scene(distance=15.).prepare()).code, "blocked")

    def test_near_requires_entire_two_way_target_link(self):
        self.assertTrue(query(Scene(distance=11.6).prepare()).line.horizontal_near)
        s = Scene(distance=11.6, allowed=lambda a, b: not (a[0] > b[0] and dist(a, b)*2100/8192 > 10.))
        r = query(s.prepare())
        self.assertIsNone(r.line)
        self.assertEqual(r.code, "blocked")
        self.assertIn("原地形限制拒绝", str(r.refusals))


class Identity(unittest.TestCase):
    def test_changed_projection_without_changed_metadata(self):
        s = Scene()
        data = s.prepare()
        project = s.m.world
        s.m.world = lambda x, y: project(x+.001, y)
        self.assertIn("投影不一致", query(data).issue)

    def test_original_station_radius_and_no_substitution(self):
        s = Scene()
        data = s.prepare()
        self.assertIsNone(query(data, station=replace(s.gate, x=4097.)).line)
        self.assertIsNone(query(data, station=s.gate.sid).line)
        edge = 4096.+15/s.t.scale
        self.assertEqual(query(data, (edge, 4096.), station=s.gate).code, "candidate")
        self.assertIn("15米", query(data, (nextafter(edge, 8192.), 4096.), station=s.gate).issue)

    def test_gate_name_conflict_border_or_newbud_changed(self):
        for values in (dict(region="fls", sid="other"),
                       dict(name="相邻场景门", sub="sceneBorderTransfer", sid="other")):
            s = Scene()
            s.catalog.points.append(replace(s.gate, **values))
            self.assertIn("原站点", query(s.prepare(), station=s.gate).issue)
        s = Scene()
        s.catalog.points[0] = gate = replace(s.gate, sid="transfer.1000015")
        self.assertIn("新芽二区", query(s.prepare(), station=gate).issue)

    def test_raw_nearest_must_be_used_even_when_identity_fails(self):
        s = Scene()
        s.catalog.points.append(replace(s.goal, sid="near", name="未知名称", x=4096.+25/s.t.scale))
        data = s.prepare()
        self.assertIn("物种", query(data).issue)
        self.assertEqual(query(data, target="group").line.site, "group")
        self.assertIn("不在本区", query(data, target="missing").issue)
        self.assertIsNone(query(data, target=123).line)

    def test_ambiguous_site_no_tiebreak(self):
        s = Scene()
        s.catalog.points.append(replace(s.goal, sid="second"))
        data = s.prepare()
        self.assertIn("同距", query(data).issue)
        self.assertIn("同址", query(data, target="group").issue)

    def test_source_changes_during_query(self):
        s = Scene()
        def changed(a, b):
            s.catalog.points[0] = replace(s.gate, x=4098.)
            return True
        s.t.allowed = changed
        r = query(s.prepare(), station=s.gate)
        self.assertIsNone(r.line)
        self.assertIn("变化", r.issue)


class Interrupt(unittest.TestCase):
    def test_no_result_when_stop_check_itself_expires(self):
        now = [1.]
        def stopped():
            now[0] = 2.
            return False
        r = query(Scene().prepare(), stopped=stopped, clock=lambda: now[0])
        self.assertEqual((r.code, r.line), ("timeout", None))

    def test_cancel_after_first_volume_does_not_try_second(self):
        data = Scene("fls").prepare()
        with patch.object(k, "bands", wraps=k.bands) as check:
            r = query(data, stopped=lambda: check.call_count == 1)
        self.assertEqual((r.code, r.line, check.call_count), ("cancelled", None, 1))

    def test_time_unknown_cancel_and_error_messages(self):
        data = Scene().prepare()
        def broken():
            raise Hold("私有信息")
        for code, options in (("clock", dict(deadline=float("nan"))), ("clock", dict(clock=broken)),
                              ("timeout", dict(deadline=1.)), ("clock", dict(clock=iter([1., .99]).__next__)),
                              ("cancelled", dict(stopped=lambda: True)), ("cancelled", dict(stopped=broken)),
                              ("cancelled", dict(stopped=lambda: None))):
            r = query(data, **options)
            self.assertEqual((r.code, r.line, r.attempts), (code, None, 0))
            self.assertNotIn("私有信息", repr(r))

    def test_allowed_is_veto_only_and_unknown_is_terminal(self):
        def broken(a, b):
            raise Hold("私有信息")
        r = query(Scene(allowed=broken).prepare())
        self.assertEqual((r.code, r.line), ("restriction", None))
        self.assertNotIn("私有信息", repr(r))
        self.assertIsNone(query(Scene(allowed=lambda a, b: 1).prepare()).line)

    def test_timeout_or_cancel_during_one_strip(self):
        data = Scene().prepare()
        for timeout in (True, False):
            calls = []
            original = foot.walk_strip
            def slow(*args, cancel):
                def step():
                    calls.append(1)
                    return cancel()
                return original(*args, cancel=step)
            with patch.object(foot, "walk_strip", side_effect=slow) as strip:
                r = query(data, clock=lambda: 2. if timeout and len(calls) >= 4 else 1.,
                          stopped=lambda: not timeout and len(calls) >= 4)
            self.assertEqual((len(calls), strip.call_count), (4, 2))
            self.assertEqual((r.code, r.line), ("timeout" if timeout else "cancelled", None))

    def test_no_late_result_after_success_or_rejection(self):
        data = Scene().prepare()
        late = []
        original = foot._Trial.line
        def delayed(*args):
            result = original(*args)
            late.append(True)
            return result
        with patch.object(foot._Trial, "line", delayed):
            r = query(data, stopped=lambda: bool(late))
            self.assertEqual((r.code, r.line, r.refusals), ("cancelled", None, ()))
        late.clear()
        def denied(*args):
            late.append(True)
            raise Hold("缺面")
        with patch.object(k, "surface", denied):
            r = query(data, clock=lambda: 2. if late else 1.)
        self.assertEqual((r.code, r.line), ("timeout", None))


if __name__ == "__main__":
    unittest.main()
