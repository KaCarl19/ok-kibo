"""只读复核同一路段。区分无定位、位置不变、前进指令和实际运动。"""
from collections import Counter, defaultdict
from bisect import bisect_left, bisect_right
from statistics import median
import math
import re

from tools.spatial.flight_comparison import tail, paired, replay
from tools.spatial.compare_owner_frames import angle, snapshot

SEGMENT = re.compile(r"(新芽山谷|弗利斯城邦) 第 (\d/\d) 段(：|结束)")
REGION = {"新芽山谷": "xysg", "弗利斯城邦": "fls"}


def split(rows):
    out = defaultdict(list)
    active = None
    for r in rows:
        m = SEGMENT.match(r.get("event", ""))
        if m:
            key = REGION[m[1]], m[2]
            if m[3] == "结束":
                out[key].append(r)
                active = None
                continue
            active = key
        if active:
            out[active].append(r)
    return out


def windows(rows, scale, *, threshold=3., gap=1.6, radius=.55):
    """只取有前进指令、无升降的连续采样，位移相对窗口起点计算。"""
    anchor = last = None
    mode = None
    result = []
    def finish():
        if anchor and last["t"]-anchor["t"] >= threshold:
            result.append((mode, anchor["t"], last["t"]))
    for r in rows:
        if "level_down_px" in r:
            finish()
            anchor = last = mode = None
        if "w" not in r:
            continue
        nxt = None
        if r["w"] and not r.get("space") and not r.get("ctrl"):
            # observe() 将重复定位也标作无效，但 MapService 真正缺失时没有坐标。
            # 有坐标只统计输出是否停住，不代表该位置可信。
            if r.get("located_fix") is False and r.get("x") is None and r.get("y") is None:
                nxt = "lost"
            elif isinstance(r.get("located_fix"), bool) and all(
                    isinstance(r.get(k), (float,int)) and math.isfinite(r[k]) for k in ("x","y")):
                nxt = "still"
        if anchor and (mode != nxt or not 0 < r["t"]-last["t"] <= gap
                       or anchor.get("region") != r.get("region")
                       or (mode=="still" and math.hypot(r["x"]-anchor["x"],r["y"]-anchor["y"])*scale>radius)):
            finish()
            anchor = last = mode = None
        if nxt:
            anchor = anchor or r
            last, mode = r, nxt
    finish()
    return result


def _height_gaps(fixes, readings):
    """只统计首末定位之间。读数落在两次定位之间时，用前后投影夹住位置，不插值。"""
    times, positions = zip(*fixes)
    events = sorted({v["t"] for v in readings})
    bounds = [(times[0], positions[0], positions[0])]
    for t in events:
        i = bisect_left(times, t)
        lower = positions[i] if times[i] == t else positions[i-1]
        bounds.append((t, lower, positions[i]))
    bounds.append((times[-1], positions[-1], positions[-1]))

    # 同一时间的重复读数不能产生额外覆盖。首尾都算空白，两端未采到的区域不推算。
    pairs = list(zip(bounds, bounds[1:]))
    return dict(distinct_times=len(events),
                observed_m=round(positions[-1]-positions[0], 3),
                longest_s=round(max(b[0]-a[0] for a, b in pairs), 3),
                gap_lower_m=math.floor(max(max(0., b[1]-a[2]) for a, b in pairs)*1000)/1000,
                gap_upper_m=math.ceil(max(b[2]-a[1] for a, b in pairs)*1000)/1000)


def command_copy(previous, row):
    """_tap 会复制最近一次飞行状态再写按键。旧日志无来源标志，只排除强匹配候选。"""
    from tools.audit_basic_motion import numeric

    if (previous is None or previous.get("type") != "flight" or row.get("type") != "flight"
            or not all(numeric(v.get("t")) for v in (previous, row))
            or not 0 <= row["t"]-previous["t"] <= 1.6
            or not all(k in row for k in ("x", "y", "region", "height_integral", "position_present"))
            or not all(type(v.get(k)) is bool for v in (previous, row) for k in ("space", "ctrl"))
            or not any(row.get(k) is True and previous.get(k) is False for k in ("ctrl", "space"))):
        return False
    return (row.keys() == previous.keys() and
            all(row[k] == previous[k] for k in row if k not in ("t", "w", "space", "ctrl")))


def _height_context(inside, accepted, period):
    """只描述同一穿越。覆盖估计可来自区外，动作字段是指令状态，均不补测高。"""
    from tools.audit_basic_motion import numeric

    def span(values):
        return (round(min(values), 1), round(max(values), 1)) if values else None

    controls = [v for v, _ in inside]
    report = [v["replay_visual_height"] for v in controls
              if numeric(v.get("replay_visual_height")) and v["replay_visual_height"] > 0]
    # 旧趟可能没有按键或报告字段。保留未知，不能把缺字段解释为未操作。
    states = Counter()
    commands = [r for r in period if "w" in r]
    for v in commands:
        up, down = v.get("space"), v.get("ctrl")
        if type(up) is not bool or type(down) is not bool:
            states["未知"] += 1
        elif up or down:
            states["同时按下" if up and down else "升" if up else "降"] += 1
        else:
            states["未按升降"] += 1
    return dict(fix_interval=(controls[0]["t"], controls[-1]["t"]),
                visual_m=span([r["visual_height"] for r in accepted]),
                report_m=span(report), report_samples=len(report),
                report_fields=sum("replay_visual_height" in v for v in controls),
                command_samples=dict(states), command_copies=sum(
                    command_copy(a, b) for a, b in zip(commands, commands[1:])),
                leveling=sum("level_down_px" in v for v in period))


def height_passes(rows, region, scale, path, point, *, lo=33., hi=71., with_gaps=False,
                  with_context=False, rejected=None):
    """按界面点号（从 1 起）复核完整穿越。只数窗口内首末定位之间的测高，不插值。"""
    from src.kibo.route import _project
    from tools.audit_basic_motion import numeric

    if not (1 <= point <= len(path) and len(path) > 1 and lo < hi and scale > 0):
        raise ValueError("航点、区间或比例尺无效")
    anchors = [r["t"] for r in rows if "frame" in r and r.get("target") == point-1
               and numeric(r.get("t"))]
    if not anchors:
        return []
    cum = [0.]
    for a, b in zip(path, path[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    still = windows(rows, scale)
    result = []
    prev = None
    inside = []
    entered = False
    pending = []

    def trailing():
        return dict(Counter("升降同按" if v["space"] and v["ctrl"] else
                            "升" if v["space"] else "降" for v in pending))

    def incomplete(reason, dt=None):
        if rejected is None or not inside:
            return
        start, stop = inside[0][0]["t"], inside[-1][0]["t"]
        # 片段边缘可能与另一片段同时间戳。只展示严格在两次采样之间的估高。
        local = [v["visual_height"] for v in rows if numeric(v.get("t")) and start < v["t"] < stop
                 and v.get("visual_gated", "unknown") is None
                 and numeric(v.get("visual_height")) and v["visual_height"] > 0]
        rejected.append(dict(reason=reason, fixes=len(inside), valid=len(local),
                             visual_m=(round(min(local), 1), round(max(local), 1)) if local else None,
                             interval=round(dt, 2) if dt is not None else None,
                             pending_commands=trailing()))

    for r in rows:
        if "w" not in r:
            continue
        if prev and command_copy(prev[0], r):
            pending.append(r)
            continue
        invalid = None
        if r.get("region") != region:
            invalid = "区域不符"
        elif not numeric(r.get("t")):
            invalid = "时间无效"
        elif not any(-12 <= r["t"]-t <= 20 for t in anchors):
            invalid = "超出目标时间窗"
        elif not all(numeric(r.get(k)) for k in ("x", "y")):
            invalid = "坐标缺失或无效"
        elif r.get("located_fix") is not True or r.get("position_present") is False:
            invalid = "有坐标但定位未采信"
        if invalid:
            incomplete(invalid)
            prev, inside, pending = None, [], []
            continue
        s, cross, _ = _project(path, cum, (r["x"], r["y"]), point-4, point+3)
        offset = (s-cum[point-1])*scale
        if cross*scale > 40:
            incomplete("横向偏离")
            prev, inside, pending = None, [], []
            continue
        if prev is None:
            if lo <= offset < hi:
                inside, entered = [(r, offset)], False
        else:
            last, old = prev
            dt = r["t"]-last["t"]
            reason = ("时间未递增" if dt <= 0 else "定位间隔过长" if dt > 1.6
                      else "投影回退" if offset < old else "位置跳变"
                      if max(offset-old, _distance(r, last, scale)) > 35*dt else None)
            if reason:
                incomplete(reason, dt)
                inside = [(r, offset)] if lo <= offset < hi else []
                entered = False
            elif lo <= offset < hi:
                if not inside:
                    entered = old < lo
                inside.append((r, offset))
            elif offset >= hi and inside:
                if not entered or len(inside) < 2:
                    incomplete("缺少连续入口" if not entered else "定位不足两次")
                else:
                    a, b = inside[0][0]["t"], inside[-1][0]["t"]
                    period = [v for v in rows if numeric(v.get("t")) and a <= v["t"] <= b]
                    readings = [v for v in period if "visual_height" in v]
                    accepted = [v for v in readings if v.get("visual_gated", "unknown") is None
                                and numeric(v["visual_height"]) and v["visual_height"] > 0]
                    valid = len(accepted)
                    gated = sum(bool(v.get("visual_gated")) for v in readings)
                    result.append(dict(fixes=len(inside), seconds=round(b-a, 2),
                                       travel=round(_distance(inside[0][0], inside[-1][0], scale), 1),
                                       still=any(k == "still" and x <= b and y >= a for k,x,y in still),
                                       valid=valid, gated=gated, unknown=len(readings)-valid-gated))
                    if with_gaps:
                        result[-1]["gaps"] = _height_gaps([(v["t"], s) for v, s in inside], accepted)
                    if with_context:
                        result[-1]["context"] = _height_context(inside, accepted, period)
                        result[-1]["context"]["trailing_commands"] = trailing()
                    # 旧记录缺少诊断字段，不能把缺失当成尝试次数为零。
                    for name in ("visual_miss", "visual_wait"):
                        counts = Counter(v[name] for v in period if isinstance(v.get(name), str))
                        if counts:
                            result[-1][name] = dict(counts)
                inside = []
        pending = []
        prev = r, offset
    incomplete("未见连续出口")
    return result


def repeated_lifts(rows, scale):
    """相邻两次受阻抬升间，坐标始终未离开 3 米。计后一次，不推断碰撞原因。"""
    origin = last = started = None
    repeats = samples = 0
    for r in rows:
        if "w" in r:
            if not all(isinstance(r.get(k), (float, int)) and math.isfinite(r[k]) for k in ("x", "y")):
                origin = last = None
                continue
            if origin and (r.get("region") != origin.get("region") or not 0 <= r["t"]-last["t"] <= 3
                           or _distance(origin, r, scale) >= 3):
                origin = None
            last = r
            samples += 1
        if "顶住不动" not in r.get("event", ""):
            continue
        if last is None or not 0 <= r["t"]-last["t"] <= 1.6:
            origin = None
            continue
        if origin and samples >= 2 and 0 < r["t"]-started <= 15:
            repeats += 1
        origin, started, samples = last, r["t"], 0
    return repeats


def summarize(rows, region, scale):
    frames = [r for r in rows if "frame" in r]
    intervals = windows(rows, scale)
    levels = [r["t"] for r in rows if "level_down_px" in r]
    result = dict(frames=len(frames), levels=len(levels),
                  blind_lifts=sum("丢定位后抬升" in r.get("event","") for r in rows),
                  rapid=sum(b-a<12 for a,b in zip(levels,levels[1:])),
                  done=any((m := SEGMENT.match(r.get("event", ""))) and m[3] == "结束"
                           and REGION[m[1]] == region for r in rows),
                  no_heading=sum(r.get("heading") is None for r in frames),
                  blocked=sum("顶住不动" in r.get("event","") for r in rows),
                  repeated_lifts=repeated_lifts(rows, scale),
                  restart=sum("重启定位" in r.get("event","") for r in rows))
    for flag in ("still", "lost"):
        spans = [(a,b) for k,a,b in intervals if k==flag]
        result[flag] = len(spans)
        result[flag+"_max"] = round(max((b-a for a,b in spans),default=0),1)
        result[flag+"_blind"] = 0
        for a,b in spans:
            samples = [r for r in frames if a<=r["t"]<=b]
            if len(samples)>=2 and all(r.get("heading") is None for r in samples):
                result[flag+"_blind"]+=1
    result.update(next(iter(tail(rows,region).values()),{}))
    return result


def analyze(folder, owner, region, cache, legs):
    groups = split(snapshot(folder/"log.jsonl"))
    scale = owner[0]["scale"]
    frames = replay(folder, region, scale)
    angles = paired(owner, [p for p in frames if p["leg"] in legs], cache)
    return {leg: {**summarize(groups[(region,leg)],region,scale),**angles.get(leg,{})}
            for leg in legs if (region,leg) in groups}


def _distance(a, b, scale):
    return math.hypot(a["x"]-b["x"], a["y"]-b["y"]) * scale


def _bearing(a, b):
    return math.degrees(math.atan2(b["y"]-a["y"], b["x"]-a["x"]))


def straight_readings(rows, region, scale):
    """按实际位移方向筛直飞。不能跨越放平、丢定位、悬停或转弯。"""
    moves = [r for r in rows if "w" in r]
    times = [p["t"] for p in moves]
    levels = [(r["t"]-r.get("level_elapsed_s", 0), r["t"]+.5)
              for r in rows if "level_down_px" in r]
    for r in rows:
        if (r.get("visual_gated", "unknown") is not None or r.get("visual_confidence", 0) < .5
                or not all(isinstance(r.get(k), (int, float)) and math.isfinite(r[k])
                           for k in ("visual_height", "visual_horizon")) or r["visual_height"] <= 0):
            continue
        t = r["t"]
        j = bisect_left(times, t)
        near = moves[max(0,j-1):j+1]
        if not near:
            continue
        p = min(near, key=lambda q: abs(q["t"]-t))
        if abs(p["t"]-t) > .25:
            continue
        window = moves[bisect_left(times,p["t"]-1):bisect_right(times,p["t"])]
        if len(window)<2 or any(not q["w"] or q.get("space") or q.get("ctrl")
                                or q.get("region") != region or not q.get("located_fix")
                                or not all(isinstance(q.get(k),(float,int)) and math.isfinite(q[k])
                                           for k in ("x","y")) for q in window):
            continue
        a = window[0]
        if _distance(a,p,scale)<2 or any(l<=max(t,p["t"]) and h>=a["t"] for l,h in levels):
            continue
        bearing = _bearing(a,p)
        if all(.1 <= _distance(u,v,scale) <= 35*(v["t"]-u["t"])
               and angle(_bearing(u,v), bearing) <= 12 for u,v in zip(window,window[1:])):
            yield dict(t=t,x=p["x"],y=p["y"],bearing=bearing,
                       meters=r["visual_height"],pitch=r["visual_horizon"])


def compare_leg(old, new, region, scale):
    """一对一匹配同段同向的直飞读数，俯仰差过大的只参与视角对比。"""
    left, right = [list(straight_readings(rows,region,scale)) for rows in (old,new)]
    options = sorted((_distance(a,b,scale),i,j) for i,a in enumerate(left) for j,b in enumerate(right)
                     if angle(a["bearing"],b["bearing"])<=12 and _distance(a,b,scale)<=8)
    used_left, used_right, pairs = set(), set(), []
    for _, i, j in options:
        if i not in used_left and j not in used_right:
            pairs.append((left[i],right[j]))
            used_left.add(i)
            used_right.add(j)
    same = [(a,b) for a,b in pairs if abs(a["pitch"]-b["pitch"])<=.08]
    return dict(usable=[len(left),len(right)],matched=len(pairs),comparable=len(same),
                pitch=round(median(abs(a["pitch"]-b["pitch"]) for a,b in pairs),3) if pairs else None,
                change=round(median(b["meters"]-a["meters"] for a,b in same),1) if same else None,
                high=[sum(pair[i]["meters"]>=80 for pair in same) for i in (0,1)],
                repeated=sum(min(a["meters"],b["meters"])>=80 for a,b in same))
