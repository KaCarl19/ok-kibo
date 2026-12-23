"""138 只读诊断。用日志当拍重算返降否决，固定原轨迹，不模拟后续飞行。"""
import argparse
import json
import math
import re
import sys
from collections import Counter, deque
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.spatial.compare_owner_frames import load, texture
from tools.spatial.open_settle_replay import METERS_PER_PIXEL, r


def floor_returns(rows):
    """日志在返降前、旧读数作废后写入事件，按行序保留作废前的样本。"""
    flight = r.FlightHeight()
    seg = None
    for row in rows:
        now = row["t"]
        if row.get("seg") and row["seg"] != seg:
            flight.replay_samples = ()
            seg = row["seg"]
        event = row.get("event", "")
        if match := re.search(r"补升处已飞过，降回 ([\d.]+) 秒", event):
            yield now, float(match[1]), r.floor_return_unsafe(flight.replay_samples, now)
            flight.replay_samples = ()
        if (row.get("space") or row.get("ctrl") or "calibrate_held" in row
                or "open_settle_held" in row or "贴树太低" in event):
            flight.replay_samples = ()
        if row.get("visual_height") is not None:
            flight.record_replay_height(now, row["visual_height"], row["visual_gated"])


def segment(label):
    match = re.search(r"(\d+)/([35])", label)
    return ("fls" if match[2] == "5" else "xysg") + match[1]


@lru_cache(None)
def navigator(seg, offset):
    route = r.Route.load(ROOT / f"assets/routes/full/full-{seg[:-1]}-0{seg[-1]}.json")
    route = replace(route, waypoints=route.waypoints[offset:])
    nav = r.Navigator.__new__(r.Navigator)
    nav.owner_route = route
    nav.owner_actions = r.owner_actions_for(route)
    nav.owner_heights = r.owner_heights_for(route)
    nav.owner_path = None
    nav.owner_progress = 0.
    return nav


def project(frame, offset):
    seg = segment(frame["seg"])
    nav = navigator(seg, offset)
    scale = METERS_PER_PIXEL[seg[:-1]]
    nav.remaining_index = max(0, frame["target"] - offset)
    nav.last_route_position = (seg[:-1], frame["x"], frame["y"])
    nav.owner_progress = 0.
    nav._owner_track(frame["x"], frame["y"])
    return nav, scale


def read_pair(run, owner, pair):
    """只返回同名尺度证据是否可用。退化相似变换不参与判高。"""
    o, v = pair["owner"], pair["replay"]
    paths = [owner / o["folder"] / (str(o["frame"]) + ".jpg"),
             run / "frames" / f"{v['frame']:06d}.jpg"]
    images = [load({"path": p}) for p in paths]
    if any(im is None for im in images):
        raise ValueError("对照帧缺失")
    ratio, _ = texture(*(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in images))
    return "无匹配" if ratio is None else "退化" if ratio < .01 else f"{ratio:.2f}"


def audit(run, owner, pairs):
    # regional() 在缺缓存时会尝试建图，审计工具必须保持只读。
    for region in {p["replay"]["region"] for p in pairs}:
        for suffix in ("", "_mask"):
            if not (ROOT / "apmap/maps/cache" / f"{region}_z7_d2{suffix}.png").is_file():
                raise ValueError("缺已有底图缓存，停止只读诊断")
    rows = [json.loads(line) for line in (run / "log.jsonl").read_text("utf-8").splitlines() if line.strip()]
    returns = list(floor_returns(rows))
    kept = [sec for _, sec, veto in returns if not veto]
    print(f"返降次数 {len(returns)} → {len(kept)}，日志计划秒数 "
          f"{sum(sec for _, sec, _ in returns):.1f} → {sum(kept):.1f}")
    print("取消时刻（秒）", [time for time, _, veto in returns if veto])
    wanted = {p["replay"]["frame"]: p for p in pairs}
    frames = {}
    fixes = deque()
    offset = 0
    label = None
    protected = Counter()
    for row in rows:
        if row.get("seg") and row["seg"] != label:
            label, offset = row["seg"], 0
            fixes.clear()
        if row.get("located_fix"):
            fixes.append((row["t"], row["x"], row["y"]))
        if row.get("seg") and row.get("located"):
            frame = row
            if row["frame"] in wanted:
                frames[row["frame"]] = row, offset
        event = row.get("event", "")
        if "被地形困住：传送脱困" in event:
            counts = Counter((x, y) for t, x, y in fixes if 0 <= row["t"] - t <= 80)
            xy, n = counts.most_common(1)[0]
            nav, scale = project(frame, offset)
            s, d, _ = r._project(nav.owner_path, nav.owner_cum, xy)
            seed = any((p["x"], p["y"]) == xy and p["region"] == nav.owner_route.region
                       for p in r.BUNDLED_OBSTACLES)
            nav.owner_progress = s
            print(segment(label), frame["target"] + 1, "众数次数", n, "内置命中", seed,
                  "离线米", round(d * scale, 1), "投影保护", nav._owner_obstacle_ahead(scale) is not None)
            offset = frame["target"]
            fixes.clear()
        # 日志只有离散位置。用最近的同段定位和标称速度估算拦截，不推断实际脱困。
        for key, hit in (("录制下降", "照主人录制下降" in event),
                         ("定距校准", "定距落地校准" in event),
                         ("补降", "open_settle_held" in row)):
            if hit and fixes:
                t, x, y = fixes[-1]
                nav, scale = project(dict(frame, x=x, y=y), offset)
                if row["t"] - t <= 3 and nav._owner_obstacle_ahead(scale) is not None:
                    protected[key] += 1
    print("按最近定位估计受保护事件", dict(protected))
    print("段 帧 主人中位 开阔目标 补降门槛 近读数 最近有效单值 距今秒 开阔受限 下坡候选 帧尺度")
    for key, pair in wanted.items():
        frame, start = frames[key]
        nav, scale = project(frame, start)
        here = nav.owner_progress
        ref = r.owner_height_at(nav.owner_heights, here, scale)
        peak = r.owner_height_max(nav.owner_heights, here, scale)
        target = max(r.OWNER_FLOOR_M, r.OWNER_OPEN_FLOOR_M, (peak or 0.) + r.OWNER_OPEN_MARGIN_M)
        fix = min((v for v in rows if v.get("located_fix") and v["region"] == nav.owner_route.region),
                  key=lambda v: abs(v["t"] - frame["t"]))
        recent = fix.get("replay_visual_height") if abs(fix["t"] - frame["t"]) <= 1 else None
        # 近读数来自最近定位快照，可能在动作后失效。另列截至该帧的最后有效单值与时间差。
        last = next((v for v in reversed(rows) if v["t"] <= frame["t"]
                     and v.get("visual_height") and v["visual_gated"] is None), None)
        print(segment(frame["seg"]), key, ref, round(target, 1), round(target+r.OWNER_OPEN_TRIGGER_M, 1),
              round(recent, 1) if recent else "-", round(last["visual_height"], 1) if last else "-",
              round(frame["t"] - last["t"], 2) if last else "-",
              nav._owner_open_blocked(scale), nav._owner_downhill(scale),
              read_pair(run, owner, pair))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("summary", type=Path)
    parser.add_argument("owner", type=Path)
    parser.add_argument("frames", type=int, nargs="+")
    args = parser.parse_args()
    selected = [p for p in json.loads(args.summary.read_text("utf-8"))["pairs"] if p["replay"]["frame"] in args.frames]
    if len(selected) != len(set(args.frames)):
        parser.error("对照表中缺少指定帧")
    audit(args.run, args.owner, selected)
