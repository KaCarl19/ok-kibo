"""离线复核参考线侧移对下坡判断的影响。仅用地图几何，不发出操作或推断实际高度。"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from math import ceil, dist, isfinite
from types import SimpleNamespace

from src.kibo import route, terrain
from tools.audit_basic_motion import METERS_PER_PIXEL


def trace(path, cum, here, scale, grid, shift):
    """沿原折线按两米采样，整条采样线沿当前位置法线平移若干地图格。"""
    i = bisect_right(cum, here)
    if not 0 < i < len(cum) or not isfinite(scale) or scale <= 0:
        raise ValueError("里程或比例尺无效")
    length = cum[i]-cum[i-1]
    dx = (path[i-1][1]-path[i][1])*shift*terrain.STEP/length
    dy = (path[i][0]-path[i-1][0])*shift*terrain.STEP/length
    result = []
    for offset in range(-48, 10, 2):
        s = here+offset/scale
        j = bisect_right(cum, s)
        if not 0 < j < len(cum):
            result.append(None)
            continue
        f = (s-cum[j-1])/(cum[j]-cum[j-1])
        x, y = path[j-1]
        u, v = path[j]
        level, rock = grid.point(x+f*(u-x)+dx, y+f*(v-y)+dy)
        result.append(None if rock or not 0 <= level <= 5 else min(4, level))
    return result


def shape(samples):
    """独立复算地势条件。用最近一段高地检查过渡带，另报低区局部回升。"""
    if len(samples) != 29:
        raise ValueError("需要身后 24 个采样和前方含当前的 5 个采样")
    low = samples[-5:]
    if None in low or not 0 <= low[0] < 4 or max(low) > low[0]:
        return None
    streak = 0
    for end in range(23, -1, -1):
        v = samples[end]
        streak = streak+1 if v is not None and v > low[0] else 0
        if streak == 5:
            return dict(interrupted=None in samples[end+5:24],
                        rebound=any(b > a for a, b in zip(low, low[1:])))
    return None


def sensitivity(profile):
    """只报告现有候选的敏感性，不能反向推出安全降高或碰撞概率。"""
    center = shape(profile(0))
    if center is None:
        return {"中心未复现"}
    flags = set()
    if center["interrupted"]:
        flags.add("过渡不明")
    if center["rebound"]:
        flags.add("前方回升")
    for width in (1, 2):
        if any(shape(profile(sign*width)) is None for sign in (-1, 1)):
            flags.add(f"侧移{width}格翻转")
    return flags or {"四条侧线均命中且中线无上述异常"}


def scan(name, point=None, radius=112, *, details=None):
    owner = route.Route.load(terrain.BUNDLED.parent/"routes/full"/f"full-{name}.json")
    grid = terrain.height_levels(owner.region)
    if grid is None:
        raise ValueError("缺地势网格")
    scale = METERS_PER_PIXEL[owner.region]
    path = [(w.x, w.y) for w in owner.waypoints]
    cum = [0.]
    for a, b in zip(path, path[1:]):
        cum.append(cum[-1]+dist(a, b))
    nav = SimpleNamespace(owner_path=path, owner_cum=cum, owner_route=owner,
                          owner_actions=route.owner_actions_for(owner))
    actions = [a["_s"] for a in nav.owner_actions or ()]
    start, stop = 0, ceil(cum[-1]*scale)
    if point is not None:
        if not 1 <= point <= len(cum):
            raise ValueError("航点不在路线内")
        mid = cum[point-1]*scale
        start, stop = max(0, ceil(mid-radius)), min(stop, ceil(mid+radius))
    counts = Counter()
    for m in range(start, stop):
        counts["采样"] += 1
        here = nav.owner_progress = m/scale
        if not route.Navigator._owner_downhill(nav, scale):
            continue
        counts["下坡候选"] += 1
        flags = sensitivity(lambda n: trace(path, cum, here, scale, grid, n))
        counts.update(flags)
        # 仅按已走过的录制里程近似动作索引，不代替实际导航器状态。
        nav.owner_index = bisect_left(actions, here)
        protected = route.Navigator._valley_ridge(nav, scale) is not None
        if protected:
            counts["预计越岭保护"] += 1
        if details is not None:
            details.append((m, flags, protected))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("routes", nargs="*", default=["xysg-02", "xysg-03", "fls-02", "fls-04", "fls-05"])
    args = parser.parse_args()
    print("每米取一处，异常可重叠。只核查地势和长爬升条件，另列预计越岭保护，不能证明补降已执行。")
    for name in args.routes:
        if name not in {f"{r}-{i:02d}" for r, n in (("xysg", 3), ("fls", 5)) for i in range(1, n+1)}:
            parser.error("路线名称无效")
        print(name, dict(scan(name)))
        for point in {"xysg-03": (33, 43), "fls-02": (15,)}.get(name, ()):
            print(f"第 {point} 点前后 112 米", dict(scan(name, point)))


if __name__ == "__main__":
    main()
