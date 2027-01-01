"""人从半空落下来，站不站得住、走不走得到旁边的宝箱：照原始碰撞三角面算。

随包的碰撞体 1 米一格、连旁边一圈取最高，窄房脊、木栈道旁边的半空也当成平地，分不出好坏，所以要三角面，只有开发机有。
build_chests.py 核对挑好的落脚点、算它们多高，build_side_ways.py 挑停在哪，都用它。换了游戏版本，这两张表重做的时候就会用到。
东、北、多高都从箱子算，单位是米。三角面里没有水，水由 chest_pick 查。
只看落点直直往下、和朝箱子走的那几步：停着、降下去的时候身子旁边的墙（102013）、从旁边进去的那一路，这里都没算。几成几成的数只能拿来比大小，不是真的成功率。"""
import math

import numpy as np

WIDE_M, DEEP_M, TALL_M = 6., 12., 60.        # 往四面、往下、往上收多远的面
LOW_M, HIGH_M = -1., 1.2         # 落在箱底往下、往上这么多以内才算落到了箱子这一层
ROUND_M, LEVEL_M = .3, .6        # 脚边这么大一圈看八个点：比脚低这么多的有一半，是踩在角上；高这么多的有一半，是卡在矮墙的角里（高过 CLIMB_M 的墙这里看不出来）
CLIMB_M, HEAD_M = 1.2, 1.7       # 挨着走的时候，比脚高出这么多的面不算脚下；头顶这么高以内不能有东西
STRIDE_M, TOUCH_M = .25, .45     # 朝箱子走，隔这么远看一次脚下；离它这么近就顶着它了
DROP_M, RISE_M = .8, .7          # 走一步掉下去、迈上去到这么多，就过不去
GRID_M, REACH = .5, 3            # 落点的误差照这么密的格子算，往四面各算几格


class Landing:
    """一处箱子四周的碰撞面。"""

    def __init__(self, faces, floor=None):
        """faces：(几片, 三个角, 东上北)。floor(东, 北)：地形多高，没有是 None；不给就只看碰撞面。"""
        self.faces, self.floor, self._near, self._known = np.asarray(faces, float).reshape(-1, 3, 3), floor, {}, {}
        flat = self.faces[:, :, [0, 2]]
        self.low, self.high = flat.min(1), flat.max(1)
        self.corner, self.along, self.across = flat[:, 0], flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
        self.area = self.along[:, 0] * self.across[:, 1] - self.along[:, 1] * self.across[:, 0]          # 竖着的面是 0，落不到上头去

    def hits(self, east, north):
        """这一点从下到上碰得到的每一层多高，地形也算。"""
        cell = math.floor(east), math.floor(north)
        if cell not in self._near:                               # 一平米一平米地分好，不用每次全翻一遍
            self._near[cell] = np.nonzero((self.high >= cell).all(1) & (self.low <= np.add(cell, 1)).all(1) & (np.abs(self.area) > 1e-9))[0]
        near = self._near[cell]
        way, along, across, area = np.array([east, north]) - self.corner[near], self.along[near], self.across[near], self.area[near]
        u = (way[:, 0] * across[:, 1] - way[:, 1] * across[:, 0]) / area
        v = (along[:, 0] * way[:, 1] - along[:, 1] * way[:, 0]) / area
        on = (u >= 0) & (v >= 0) & (u + v <= 1)
        first, second, third = (self.faces[near[on], k, 1] for k in range(3))
        found = [float(high) for high in first + u[on] * (second - first) + v[on] * (third - first)]
        ground = self.floor(east, north) if self.floor else None
        return sorted(found if ground is None else [*found, ground])

    def first(self, east, north, high):
        """从 high 那么高垂直下来，先踩到多高的面。底下什么都没有是 None。"""
        return max((one for one in self.hits(east, north) if one <= high), default=None)

    def good(self, east, north, high):
        """从 high 那么高落到这里，站得住，又走得到箱子跟前。"""
        key = round(east, 2), round(north, 2), high
        if key not in self._known:
            self._known[key] = self._good(east, north, high)
        return self._known[key]

    def _good(self, east, north, high):
        foot = self.first(east, north, high)
        if foot is None or not LOW_M <= foot <= HIGH_M:
            return False
        ways = [k * math.pi / 4 for k in range(8)]
        ring = [self.first(east + ROUND_M * math.sin(way), north + ROUND_M * math.cos(way), foot + CLIMB_M) for way in ways]
        if sum(one is None or one < foot - LEVEL_M for one in ring) >= 4 or sum(one is not None and one > foot + LEVEL_M for one in ring) >= 4:
            return False
        if any(foot + LEVEL_M < one < foot + HEAD_M for one in self.hits(east, north)):
            return False
        far, last = math.hypot(east, north), foot
        for left in np.arange(max(0., far - STRIDE_M), TOUCH_M, -STRIDE_M):
            here = self.first(east * left / far, north * left / far, last + CLIMB_M)
            if here is None or not last - DROP_M <= here <= last + RISE_M:
                return False
            last = here
        return abs(last) <= DROP_M

    def share(self, east, north, high, off):
        """想落在这里，落点有 off 米上下的误差：几成落得住。"""
        steps = np.arange(-REACH, REACH + 1) * GRID_M
        weigh = {(a, b): math.exp(-(a * a + b * b) / 2 / off ** 2) for a in steps for b in steps}
        return sum(much for (a, b), much in weigh.items() if self.good(east + a, north + b, high)) / sum(weigh.values())


def around(mesh, terrain, at):
    """一处箱子四周的。mesh、terrain 照 build_side_ways.world 给的，at 是箱子在哪（世界 x, 高, z）。"""
    at, (heights, x0, z0) = np.asarray(at, float), terrain

    def floor(east, north):
        x, z = at[0] + east - x0 - .5, at[2] + north - z0 - .5              # 高度记在一格的正中，四个角之间匀着算
        i, j = math.floor(x), math.floor(z)
        if not (0 <= i < heights.shape[0] - 1 and 0 <= j < heights.shape[1] - 1):
            return None
        near, far = (float(heights[k, j]) * (1 - z + j) + float(heights[k, j + 1]) * (z - j) for k in (i, i + 1))
        high = near * (1 - x + i) + far * (x - i) - at[1]
        return high if math.isfinite(high) else None
    return Landing(mesh.faces(at - [WIDE_M, DEEP_M, WIDE_M], at + [WIDE_M, TALL_M, WIDE_M]) - at, floor)
