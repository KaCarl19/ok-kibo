"""固定轨迹反事实。仅读本地历史表，输出分段分位数，不接触游戏或输入设备。"""
import argparse
from bisect import bisect_left
from collections import Counter
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.spatial.owner_height_pairs import closest, snapshot, usable
from tools.spatial.replay_obstacle_audit import navigator, segment, METERS_PER_PIXEL
from tools.spatial import owner_profile as r


def diagnostic(groups, obs, scale):
    """仅统计。按段约束 148 的 15 米 / 30 度近点，方向用录制弦代理，不作控制证据。"""
    options = []
    for group in groups:
        for i,(x,y,h) in enumerate(group):
            d = math.dist((x,y), obs.xy)*scale
            if d > 15:
                continue
            a,b = group[max(0,i-3)][:2], group[min(len(group)-1,i+3)][:2]
            if a == b:
                continue
            angle = abs(r.angle_diff(r.bearing(*a,*b), obs.heading))
            if angle <= 30:
                options.append((d+.6*angle, h))
    return min(options)[1] if options else None


def setup(key, offset, now, rates):
    nav = r.Navigator.__new__(r.Navigator)
    vars(nav).update(vars(navigator(key, offset)))
    nav._owner_polyline()
    nav.owner_segment_offset = offset
    groups = r.owner_profile(nav.owner_route, offset)
    if not groups:
        raise ValueError("缺剖面 " + key)
    nav.profile_trim = r.ProfileTrim(groups, now)
    nav.profile_ground = 0
    nav.flight = r.FlightHeight(up=rates["flight_up"], down=rates["flight_down"])
    nav.flight.profile_checked = False
    nav.owner_open_t = nav.owner_open_block_s = nav.owner_cal_unsafe_t = -math.inf
    nav.owner_cal_retry_s = nav.owner_takeoff_s = nav.owner_lost_debt = 0.
    nav.owner_rejoining = nav.takeoff_pending = False
    nav.owner_ridge_drop_at = None
    nav.owner_open_count = 0
    nav.owner_replay = True
    nav.descend = nav.climb = lambda sec: sec
    nav.forward = nav.route_event = nav.log = lambda *_: None
    nav.record_flight = None
    # 旧记录无逐拍战斗、完整禁探及本地障碍快照，按放行试算可产生的额外动作。
    nav.profile_safe = lambda state: True
    return nav


def candidate_windows(records):
    """只看三对以上连续偏高。刻意取消地形、置信度、触地、离群和动作否决，量化时空支持上限。"""
    windows = []
    for limit in (0, 1):
        hits = 0
        seq = []
        for t,xy,scale,values in records:
            d = values[limit]
            if d is None or d <= r.ProfileTrim.DEAD:
                seq.clear()
                continue
            if seq and t-seq[-1][0] > r.ProfileTrim.GAP:
                seq.clear()
            seq = [(a,b) for a,b in seq if t-a <= 4]
            seq.append((t,xy))
            if any(t-a >= 1.5 and math.dist(xy,b)*scale >= 10 for a,b in seq[:-2]):
                hits += 1
        windows.append(hits)
    return windows


def replay(rows):
    frame = closest([s for s in rows if s.get("seg")])
    fix = closest([s for s in rows if "located_fix" in s])
    rates = next(s for s in rows if "flight_down" in s)
    nav = key = None
    totals = {}
    misses = Counter()
    vertical = -math.inf
    for row in rows:
        t = row["t"]
        f = frame(t)
        k = segment(f["seg"])
        event = row.get("event","")
        if k != key or "被地形困住：传送脱困" in event:
            if nav:
                misses.update(nav.profile_trim.reasons)
            offset = 0 if k != key else f["target"]
            key = k
            stats = totals.setdefault(k, dict(deltas=[], minimum=[], actions=0, pairs=0, strict=[], valid=0, records=[]))
            nav = setup(k, offset, t, rates)
            nav.clock = lambda: t
            scale = METERS_PER_PIXEL[k[:-1]]
            actions = [a["_s"] for a in nav.owner_actions]
        trim = nav.profile_trim
        if "calibrate_held" in row or "起飞爬升" in event:
            trim.bias = 0.
            trim.interrupt("重建基准")
        if row.get("space") or row.get("ctrl") or "calibrate_held" in row or "open_settle_held" in row:
            vertical = t
            nav._owner_forget_height()
            trim.interrupt("升降中")
            if row.get("space"):
                nav.last_climb_end = t
            if "open_settle_held" in row:
                nav.owner_open_t = t
            continue
        if "located_fix" in row and not row["located_fix"]:
            nav.owner_cal_unsafe_t = t
            trim.interrupt("失锁")
        if not usable(row) and not row.get("located_fix"):
            if row.get("visual_height") is not None:
                trim.interrupt("测高被拒")
            continue
        p = fix(t)
        obs = None
        h = row.get("visual_height")
        if usable(row):
            stats["valid"] += 1
            stats["minimum"].append((h, h-trim.bias))
            nav.flight.record_replay_height(t, h-trim.bias, None)
        if (abs(t-p["t"]) > .35 or abs(t-f["t"]) > 1 or not f["mounted"] or not p["located_fix"]
                or p["region"] != k[:-1] or p["observed_heading"] is None or p["cloud"]
                or p["space"] or p["ctrl"] or not p["w"]):
            trim.interrupt("定位或姿态")
            continue
        xy = p["x"],p["y"]
        state = SimpleNamespace(region=k[:-1], x=p["x"], y=p["y"], heading=p["observed_heading"],
                                score=1., mounted=True, located=True, m_per_px=scale)
        if usable(row):
            anchor = p["height"] if p["height_trusted"] and not p["transfer_ground_unverified"] else None
            obs = r.ProfileSample(t, xy, state.heading, h-trim.bias,
                                  None if anchor is None else anchor-trim.bias, row["visual_confidence"])
            ref = diagnostic(trim.groups, obs, scale)
            if ref is not None:
                stats["deltas"].append((h-ref, h-trim.bias-ref))
            pair, _ = trim.match(obs,scale)
            stats["records"].append((t,xy,scale,(None if ref is None else h-ref,
                                                    None if not pair else h-pair[2])))
            if pair:
                stats["strict"].append((h-pair[2], h-trim.bias-pair[2]))
        nav.remaining_index = max(0, f["target"]-offset)
        nav.last_route_position = (k[:-1], *xy)
        if not nav._owner_on_line(*xy,scale):
            trim.interrupt("离线")
            continue
        nav.owner_index = bisect_left(actions, nav.owner_progress)
        nav.flight.height = max(0., (p["height_integral"] or 0.)-trim.bias)
        nav.flight.profile_sample = obs
        prior, pairs = trim.bias, trim.pairs
        nav._profile_tick(state, scale, t-vertical >= 1.)
        stats["pairs"] += trim.pairs-pairs
        if trim.bias > prior:
            stats["actions"] += 1
            stats["minimum"].append((h,h-trim.bias))
    misses.update(nav.profile_trim.reasons)
    return totals,misses


def distribution(pairs):
    if not pairs:
        return "—"
    return " → ".join("/".join(f"{v:+.2f}" for v in a)
                      for a in np.percentile(pairs, [50,25,75], axis=0).T)


def report(totals, misses):
    print("段 有效 近点 中位/P25/P75 严格近点 严格分布 控制配对 下调 最低前后")
    for k, st in sorted(totals.items()):
        if not st["minimum"]:
            print(k, "无可用测高")
            continue
        lo = np.min(st["minimum"],axis=0)
        print(k, st["valid"],len(st["deltas"]),distribution(st["deltas"]),
              len(st["strict"]),distribution(st["strict"]),st["pairs"],st["actions"],lo.round(3))
        if lo[1] < lo[0]-1e-6:
            raise ValueError("最低估计净空降低 " + k)
    print("仅检查持续偏高的窗口末拍（统计/严格）",
          np.sum([candidate_windows(st["records"]) for st in totals.values()], axis=0))
    print("首拒因",misses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs",type=Path,nargs="+")
    for run in parser.parse_args().runs:
        print(run.name)
        report(*replay(snapshot(run/"log.jsonl")))
