"""只读跑图统计。python tools/run_kpi.py <一趟或 runs> [--since 20261215_1236] [--until 20261216_0158]
未结束、缺起止或坏行只列观测值，不进合并统计。前进为有效相邻采样间按住 W 的时间，
下探为指令时长，均非实际位移。普通传送和脱困传送分别合并单次计时，p90 用最近秩。
段首和脱困各自包含失败重试，与单次传送计时重叠，不可相加。未确认骑乘单列。"""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import median

if __package__:
    from . import accept_run as ar
else:
    import accept_run as ar

REGIONS = {"新芽山谷": "xysg", "弗利斯城邦": "fls"}
DURATION = r"(\d+(?:\.\d+)?)\s*秒"


def timing(values):
    values = sorted(values)
    return {"次数": len(values), "合计秒": round(sum(values), 3) if values else None,
            "p50秒": round(median(values), 4) if values else None,
            "p90秒": values[math.ceil(len(values) * .9) - 1] if values else None,
            "最长秒": values[-1] if values else None}


def intervals(rows):
    previous = None
    forward = sampled = 0.
    for row in rows:
        if row.get("type") != "flight" or "w" not in row:
            # 同一时间轴还穿插升降指令和测高记录，它们不更新前进键。
            if row.get("located") is False:
                previous = None
            continue
        if (not ar.number(row.get("t")) or row.get("located") is False
                or not all(type(row.get(k)) in (int, float) and math.isfinite(row[k]) for k in ("x", "y"))):
            previous = None
            continue
        if (previous and previous.get("region") == row.get("region")
                and previous.get("seg") == row.get("seg") and type(previous.get("w")) is bool):
            dt = row["t"] - previous["t"]
            if 0 < dt < 2:
                sampled += dt
                if previous["w"]:
                    forward += dt
        previous = row
    return round(sampled, 3), round(forward, 3) if sampled else None


def steering(rows):
    """有画面坐标也可能不能用于控制。独立按飞行采样记段，不用帧失效数代替。"""
    start = last = None
    runs = latent = count = 0
    for row in rows:
        if row.get("type") != "flight" or type(row.get("located_fix")) is not bool:
            continue
        count += 1
        if last and (not 0 <= row["t"] - last["t"] < 2 or row.get("region") != last.get("region")):
            start = None
        if row["located_fix"]:
            start = None
        else:
            if start is None:
                runs += 1
                start = row["t"]
            if row.get("position_present") is True:
                latent += 1
        last = row
    return {"样本数": count, "无效采样段": runs if count else None,
            "有位置但无效拍数": latent if count else None}


def draft_forward(rows):
    """仅用于核对旧草稿。它跳过缺坐标行，却把测高行当作前进结束。"""
    seq = [r for r in rows if r.get("type") == "flight" and r.get("x") is not None and r.get("y") is not None]
    if len(seq) < 2:
        return None
    return round(sum(b["t"] - a["t"] for a, b in zip(seq, seq[1:])
                     if a.get("w") and 0 < b["t"] - a["t"] < 2), 3)


def maps(folder, summary):
    # 取同趟总结的分图跳点及 30 米反事实对照，不把沿用读数算进估计覆盖。
    out = {}
    ar.coverage(out, folder, summary)
    data = {}
    for name, part in re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", summary, re.M | re.S):
        key = REGIONS.get(name.strip(), name.strip())
        if key not in REGIONS.values():
            continue
        gaps = re.search(r"跳点：补飞前 (\d+)，补飞后剩余 (\d+)", part)
        fixed = re.search(r"假定离地 30 米的航迹覆盖 (\d+) 个", part)
        data[key] = {"跳点": int(gaps[1]) if gaps else None,
                     "剩余跳点": int(gaps[2]) if gaps else None,
                     "假定30米": int(fixed[1]) if fixed else None}
    for key in REGIONS.values():
        snap = out.get("群落覆盖 " + key, {})
        if key not in data and not snap:
            continue
        dest = data.setdefault(key, {})
        for k in ("总数", "上界确认", "仅估计", "沿用读数估计", "已扫"):
            dest["估计含确认" if k == "已扫" else k] = snap.get(k)
        for k in ("跳点", "剩余跳点", "假定30米"):
            dest.setdefault(k, None)
    return data


WINDOWS = ("段首", "脱困")


def transfer_windows(events):
    windows = {name: [] for name in WINDOWS}
    for event in events:
        match = re.fullmatch(r"(段首|(?:传送)?脱困)(到确认骑乘|未确认骑乘)耗时 " + DURATION
                             + r"，传送失败 (\d{1,9}) 次", event)
        if match and math.isfinite(seconds := float(match[3])):
            windows[match[1].removeprefix("传送")].append((seconds, int(match[4]), match[2] == "到确认骑乘"))
    return windows


def window_totals(windows):
    result = {}
    for name in WINDOWS:
        rows = windows[name]
        confirmed = [sec for sec, _, ok in rows if ok]
        missed = [sec for sec, _, ok in rows if not ok]
        result[name + "到确认骑乘"] = {
            **timing(confirmed), "失败次数": sum(n for _, n, ok in rows if ok),
            "未确认次数": len(missed), "未确认合计秒": round(sum(missed), 3) if missed else None,
            "未确认失败次数": sum(n for _, n, ok in rows if not ok),
        } if rows else None
    return result


def analyze(folder, *, pooled=None):
    rows, bad = [], 0
    for line in ar.read(folder / "log.jsonl").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict) or not ar.number(row.get("t")):
            bad += 1
        else:
            rows.append(row)
    events = [v["event"] for v in rows if isinstance(v.get("event"), str)]
    summary = ar.read(folder / "summary.md")
    out = {}
    complete = ar.progress(out, events, summary, [], bool(rows) and not bad)
    ar.stability(out, rows, events, complete)
    duration = max((v["t"] for v in rows), default=None)
    sampled, forward = intervals(rows)

    def times(pattern):
        return [float(m[1]) for e in events if (m := re.search(pattern + DURATION, e))
                and math.isfinite(float(m[1]))]

    tp, escape = [], []
    for i, event in enumerate(events):
        match = re.fullmatch(r"(传送|脱困单次)至确认骑乘耗时\s*" + DURATION, event)
        if match and math.isfinite(seconds := float(match[2])):
            # 162 先写计时窗口，紧接着才写未区分类型的单次成功。旧趟不能凭一次尝试推断成功。
            legacy = i > 0 and events[i - 1].startswith("传送脱困到确认骑乘耗时 ")
            (escape if match[1] == "脱困单次" or legacy else tp).append(seconds)
    probe = times(r"下探.*按住下降键\s*")
    lost = out["丢定位"]
    info = {"完整": complete, "坏行": bad, "总秒": duration,
            "段数": sum(bool(re.search(r"第 \d+/\d+ 段：", e)) for e in events) if events else None,
            "有效前进采样秒": sampled, "按住前进秒": forward, "旧稿前进秒": draft_forward(rows),
            "前进占比": round(forward / duration, 5) if duration and forward is not None else None,
            "传送": timing(tp), "脱困传送": timing(escape), "下探": timing(probe),
            "受阻事件": sum(bool(re.search(r"L[123] 受阻", e)) for e in events) if events else None,
            "判困": out["被困"]["次数"], "传送脱困尝试": out["传送脱困尝试"]["次数"],
            "定位失效段": lost["次数"], "采样空白": out["定位采样连续性"].get("超限间隔数") if lost["采样数"] else None,
            "控制定位": steering(rows), "定位卡住提示": sum("定位结果卡住" in e for e in events) if events else None,
            # 旧验收器的「重启定位次数」仅统计“定位丢失 N 秒”，不包含冻结与朝向异常。
            "重启定位": sum("重启定位" in e for e in events) if events else None,
            "丢定位重启": lost["重启定位次数"] if events else None,
            "分图": maps(folder, summary)}
    windows = transfer_windows(events)
    info.update(window_totals(windows))
    if complete and pooled is not None:
        for name in WINDOWS:
            pooled[name].extend(windows[name])
        pooled.setdefault("脱困传送", []).extend(escape)
    return info, tp


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--since", default="")
    parser.add_argument("--until", default="")
    args = parser.parse_args(argv)
    base = args.folder
    if not base.is_dir():
        parser.error("需要一趟跑图目录或 runs 目录")
    folders = [base] if (base / "log.jsonl").is_file() else sorted(
        p for p in base.iterdir() if re.fullmatch(r"\d{8}_\d{6}", p.name) and (p / "log.jsonl").is_file())
    times, count, total = [], 0, 0
    pooled = {name: [] for name in WINDOWS}
    for folder in folders:
        if folder.name < args.since or (args.until and folder.name[:len(args.until)] > args.until):
            continue
        info, tp = analyze(folder, pooled=pooled)
        total += 1
        if info["完整"]:
            count += 1
            times.extend(tp)
        label = folder.name if re.fullmatch(r"\d{8}_\d{6}", folder.name) else "单趟"
        print(json.dumps({"趟": label, **info}, ensure_ascii=False, allow_nan=False))
    if not total:
        parser.error("没有匹配的跑图记录")
    merged = {"合并" + key: value for key, value in window_totals(pooled).items()}
    print(json.dumps({"完整趟数": count, "未计入": total-count, "合并传送": timing(times),
                      "合并脱困传送": timing(pooled.get("脱困传送", [])), **merged},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
