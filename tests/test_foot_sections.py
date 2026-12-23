"""合成三角面和内存体素。净空复核不使用游戏、账号或运行时地图。"""
from math import dist, isfinite
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

import numpy as np
import shapely as sh

from src.kibo import foot_approach as foot, foot_kernel as k
from src.kibo.patrol_mesh import corridor
from src.kibo.patrol_mesh.apc_flight import Hold

A, B = (0., 0.), (6., 0.)


class Plane(foot._Trial):
    def __init__(self, *, slope=.034, both=False, poll=lambda: False):
        vertices = np.array([(x, .465+slope*x, z) for x, z in
                             [(-14., -14.), (16., -14.), (16., 14.), (-14., 14.)]])
        mesh = Obj(vertices=vertices, triangles=np.array([[0, 1, 2], [0, 2, 3]]),
                   tags=np.array([0, 0]), first=np.array([0, 2]), origin=np.array([-20., 0., -20.]),
                   rot=np.eye(3), grid=(1, 1, 40., 40.), region="xysg", map_params=(0., 0., 2100.))
        volumes = tuple(Obj(scale=s, ny=8, base=0.) for s in ((1, 2) if both else (1,)))
        super().__init__(Obj(terrain=Obj(mesh=mesh, allowed=lambda a, b: True), volumes=volumes,
                             starts=np.array([0, 1, 2]), links=np.array([1, 0])), poll)

    def patch(self, area):
        return k.surface(self.mesh, self.data.links, self.data.starts, area, self.poll)


def occupied(*blocks, missing=None):
    def column(volume, x, z):
        if (volume.scale, x, z) == missing:
            return None
        flags = np.ones(volume.ny, dtype=bool)
        for pitch, ix, iz, layer in blocks:
            if (pitch, ix, iz) == (volume.scale, x, z):
                flags[layer] = False
        return flags
    return patch.object(corridor, "column", column)


class Sections(unittest.TestCase):
    def test_no_resplit_after_success_or_point_hold(self):
        with occupied(), patch.object(k, "clearance", wraps=k.clearance) as kernel:
            Plane().inspect(A, B)
            self.assertEqual(kernel.call_count, 1)
        with occupied((1, 0, 0, 0)), patch.object(k, "clearance", wraps=k.clearance) as kernel:
            with self.assertRaisesRegex(Hold, "1米净空"):
                Plane().inspect(A, A)
            self.assertEqual(kernel.call_count, 1)

    def test_one_obstacle_below_high_end_but_never_below_low_end(self):
        with occupied((1, 9, 0, 0)):
            for start, end in ((A, B), (B, A)):
                trial = Plane(both=True)
                whole, outer = k.capsule(start, end, k.RADIUS)
                original = trial.patch(whole)
                with self.assertRaisesRegex(k.ClearanceHold, "1米净空"):
                    k.clearance(trial.mesh, trial.data.volumes, start, end, outer, original, trial.poll)
                parts = []
                check = k.clearance

                def capture(*args):
                    value = check(*args)
                    parts.append((args[4], args[5].area, value))
                    return value
                with patch.object(k, "clearance", capture):
                    patch_result, margin = trial.inspect(start, end)
                self.assertEqual(patch_result, original)
                self.assertEqual(len(parts), 3)
                self.assertTrue(all(radius > outer for radius, _, _ in parts))
                self.assertTrue(sh.covers(sh.union_all([p for _, p, _ in parts]), whole))
                self.assertTrue(isfinite(margin) and margin >= k.EPS)
                self.assertEqual(margin, min(v for _, _, v in parts))

    def test_no_opening_of_mixed_occupied_or_missing_columns(self):
        for ix, height in [(-3, 0), (9, 1), (0, 1), (2, 2)]:
            with self.subTest(ix=ix, height=height), occupied((1, ix, 0, height)):
                with self.assertRaisesRegex(Hold, "1米净空"):
                    Plane().inspect(A, B)
        with occupied((1, 9, 0, 0), (2, 2, 0, 0)), self.assertRaisesRegex(Hold, "2米净空"):
            Plane(both=True).inspect(A, B)
        with occupied((1, 9, 0, 0), missing=(2, 0, 0)), self.assertRaisesRegex(Hold, "2米体素缺失"):
            Plane(both=True).inspect(A, B)
        with occupied(missing=(1, 1, 1)), patch.object(k, "clearance", wraps=k.clearance) as kernel:
            with self.assertRaisesRegex(Hold, "1米体素缺失"):
                Plane().inspect(A, B)
            self.assertEqual(kernel.call_count, 1)

    def test_preserve_global_surface_and_only_handle_known_clearance(self):
        for grade, reason in ((.21, "坡度"), (.095, "整带高差")):
            with self.subTest(grade=grade), patch.object(k, "clearance") as kernel:
                with self.assertRaisesRegex(Hold, reason):
                    Plane(slope=grade).inspect(A, B)
                kernel.assert_not_called()
        for exc in (Hold("1米净空"), foot._Stop("timeout", "中断"), RuntimeError("异常")):
            with patch.object(k, "clearance", side_effect=exc) as kernel:
                with self.assertRaises(type(exc)):
                    Plane().inspect(A, B)
                self.assertEqual(kernel.call_count, 1)

    def test_subsection_cannot_bypass_restriction_or_cancellation(self):
        for exc in (Hold("避让格"), foot._Stop("cancelled", "已取消"), foot._Stop("timeout", "超时")):
            trial = Plane()
            with patch.object(trial, "patch", side_effect=[trial.patch(k.capsule(A, B, k.RADIUS)[0]), exc]), \
                 patch.object(k, "clearance", side_effect=k.ClearanceHold("外扩净空复核")) as kernel:
                with self.assertRaises(type(exc)):
                    trial.inspect(A, B)
                self.assertEqual(kernel.call_count, 1)

    def test_max_depth(self):
        with patch.object(k, "clearance", side_effect=k.ClearanceHold("1米净空")) as kernel:
            with self.assertRaises(k.ClearanceHold):
                Plane().inspect(A, B)
        self.assertEqual([dist(row.args[2], row.args[3]) for row in kernel.call_args_list], [6., 3., 1.5, .75])

    def test_missing_independent_column_vetoes(self):
        trial = Plane(both=True)
        columns = trial._columns
        outer = k.capsule(A, B, k.RADIUS)[1]
        for scale in (1, 2):
            def omit(u, v, r):
                result = columns(u, v, r)
                if r > outer:
                    result.discard((scale, 0, 0))
                return result
            with patch.object(trial, "_columns", omit), occupied((1, 9, 0, 0)):
                with self.assertRaisesRegex(Hold, "体素覆盖不完整"):
                    trial.inspect(A, B)

    def test_bad_margin_and_polygon_gap(self):
        for bad in (float("nan"), .00099, float("inf"), -1.):
            with patch.object(k, "clearance", side_effect=[k.ClearanceHold("1米净空"), bad]):
                with self.assertRaisesRegex(Hold, "余量"):
                    Plane().inspect(A, B)
        trial = Plane()
        real = sh.covers
        def covers(polys, area, *args, **kw):
            return False if polys.area < 100 else real(polys, area, *args, **kw)
        with occupied((1, 9, 0, 0)), patch.object(sh, "covers", covers):
            with self.assertRaisesRegex(Hold, "地面覆盖不完整"):
                trial.inspect(A, B)
