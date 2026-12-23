"""整图回放离线验收。只读运行目录和可选的任务日志。"""
import argparse
import json
import math
import re
import sys
from pathlib import Path
from statistics import median


def item(ok, reason, **data):
    return {"结论": {True: "通过", False: "不通过", None: "无法判定"}[ok],
            "依据": reason, **data}


def number(x):
    return type(x) in (float, int) and 0 <= x < math.inf


def read(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""


def task_window(path, stamp):
    """只取唯一匹配的开始标记到本趟总结，避免按本机时区猜测。"""
    lines = read(path).splitlines() if path else []
    starts = [i for i, line in enumerate(lines) if "跑图记录：" in line]
    hits = [i for i in starts if re.search(r"[/\\]" + re.escape(stamp) + r"(?!\w)", lines[i])]
    if len(hits) != 1:
        return []
    i = hits[0]
    result = []
    for line in lines[i+1:]:
        if "跑图记录：" in line:
            break
        result.append(line)
        if "# 跑图总结" in line:
            break
    return result


def progress(out, events, summary, task, clean):
    done = ("整图全部跑完", "整图已跑到末段，部分点段已跳过")
    end = next((s for s in done if s in events or any(s in l for l in task)), "")
    stop = [e for e in events if e.startswith(("跑图停止：", "连续五次传送失败，暂停跑图"))]
    if not stop and any("跑图停止：" in l for l in task):
        stop.append("任务日志出现跑图停止")
    out["正常结束"] = item(False if stop else True if end else None,
                         "；".join(stop) or end or "缺整图结束事件，总结也可能由中断产生")
    skips = [e for e in events if e.startswith("跳过") and "段" in e]
    if not skips:
        skips = [e for e in events if e.startswith("本轮跳过：") and e != "本轮跳过：无"]
    records = re.findall(r"([^：；\n]+?) 第 (\d+)/(\d+) 段（(未?到段尾)）", summary)
    maps = {}
    for name, k, n, status in records:
        maps.setdefault(name, {})[int(k)] = (int(n), status)
    details = {}
    for name, parts in maps.items():
        total = max(n for n, _ in parts.values())
        finished = sum(s == "到段尾" for _, s in parts.values())
        missing = [k for k in range(1, total+1) if k not in parts] if total <= 10000 else None
        details[name] = {"总段": total, "完成": finished, "未到段尾": [
            k for k, (_, s) in parts.items() if s != "到段尾"], "无记录段": missing}
    ok = None
    if skips or end == done[1] or stop:
        ok = False
    elif details:
        ok = all(d["完成"] == d["总段"] and d["无记录段"] == [] for d in details.values())
        if ok and (not end or not clean):
            ok = None
    out["整图分段"] = item(ok, "全段到尾且零跳点，缺原因时不推断" if details else
                         "缺 summary.md 分段记录或段号/总数", 分图=details, 跳过原因=skips, 停止原因=stop)
    return bool(clean and end and not stop and any(e.startswith("跑图记录：") for e in events))


def coverage(out, folder, summary):
    try:
        books = json.loads(read(folder / "coverage.json"))
    except ValueError:
        books = None
    if not isinstance(books, dict) or not books:
        counts = re.findall(r"全图 (\d+) 个目标，估计覆盖 (\d+) 个", summary)
        out["群落覆盖"] = item(False if any(int(a) > int(b) for a, b in counts) else None,
                           "缺有效 coverage.json，无法列漏点", 总结总数与估计覆盖=counts)
        return
    for region, book in books.items():
        targets = book.get("targets") if isinstance(book, dict) else None
        key = "群落覆盖 " + region
        if not isinstance(targets, list) or not targets or not all(
                isinstance(t, dict) and t.get("status") in ("SCANNED", "ESTIMATED", "CARRIED", "UNSCANNED")
                for t in targets):
            out[key] = item(None, "缺有效 targets/status")
            continue
        missed = [{k: t.get(k) for k in ("id", "x", "y")} for t in targets if t["status"] in ("UNSCANNED", "CARRIED")]
        confirmed = sum(t["status"] == "SCANNED" for t in targets)
        hits = len(targets) - len(missed)
        carried = sum(t["status"] == "CARRIED" for t in targets)
        out[key] = item(not missed, "上界确认与仅估计合计，要求100%，无名称用目标ID",
                        总数=len(targets), 已扫=hits, 上界确认=confirmed, 仅估计=hits-confirmed, 沿用读数估计=carried,
                        覆盖率=f"{hits/len(targets):.2%}", 漏点=missed)


def stability(out, rows, events, complete):
    ticks = [r for r in rows if "frame" in r and type(r.get("located")) is bool and number(r.get("t"))]
    gaps = [b["t"] - a["t"] for a,b in zip(ticks, ticks[1:])]
    blind = [gap for gap in gaps if gap > 15]
    reversed_time = any(gap < 0 for gap in gaps)
    intact = (complete and len(ticks) == sum("frame" in r for r in rows)
              and any(gap > 0 for gap in gaps) and not reversed_time)
    out["定位采样连续性"] = item(False if reversed_time or blind else True if intact else None,
                             "相邻采样间隔超过 15 秒视为证据空白，不推断定位失效或正常",
                             超限间隔数=len(blind), 最长间隔秒=round(max(gaps), 2) if gaps and not reversed_time else None,
                             时间回退=reversed_time)
    frozen = sum(bool(re.match(r"定位冻结与原地不动持续\s*\d+\s*秒，按被困处理", e)) for e in events)
    out["冻结判困"] = item(None, "仅为触发事件，需对照画面和操作判断原因，勿与被困事件相加",
                        次数=frozen if frozen or complete else None)
    start = None
    losses = []
    previous = None
    for r in ticks:
        if previous is not None and not 0 <= r["t"] - previous <= 15 and start is not None:
            losses.append(previous - start)
            start = None
        previous = r["t"]
        if not r["located"] and start is None:
            start = r["t"]
        elif r["located"] and start is not None:
            losses.append(r["t"] - start)
            start = None
    if start is not None:
        losses.append(ticks[-1]["t"] - start)
    longest = max(losses, default=0)
    valid = intact and not blind and start is None
    out["丢定位"] = item(False if longest > 15 else True if valid else None,
                     "仅按连续采样中的失效至恢复计时，含传送，跨空白截断，坐标冻结另列",
                     采样数=len(ticks), 次数=len(losses) if ticks else None,
                     最长秒=round(longest, 2) if ticks else None, 末尾未恢复=start is not None,
                     重启定位次数=sum(e.startswith("定位丢失 ") and "重启定位" in e for e in events))
    patterns = {
        "被困": r"被地形困住|跳过.*：断点重试后仍被困",
        "传送脱困尝试": r"被地形困住：传送脱困",
        "脱困失败": r"跳过.*：(原地脱困失败|断点重试后仍被困)",
        "传送失败": r"传送出错：",
        # 旧版单条提示和新版准备提示都只计尝试。短退确认后另有开始提示，不重复累加。
        "受阻侧绕": r"回放：抬升后仍顶住，(?:后退并从|准备从)[左右]侧绕开",
        "水平侧绕开始": r"回放：短退确认位移，开始水平侧绕",
        "侧绕短退未确认": r"回放：侧绕短退未确认",
        "侧绕失定位": r"回放：侧绕时定位或朝向失效",
        # owner_back_used 和 _owner_side_escape 是不同分支，前者不代表尝试过左右侧绕。
        "普通短退未确认": r"回放：短退未确认有效位移与朝向",
        "普通短退后重试": r"回放：短退后位置与朝向恢复，重试原途径点",
        "落地重飞尝试": r"坐骑落地在跑，双击空格起飞|地面起飞未成功，重新召唤飞行坐骑",
        "持续偏高原地降到落地": r"回放：持续偏高，原地降到落地",
    }
    notes = {
        "受阻侧绕": "仅为准备或尝试，不代表开始水平移动",
        "水平侧绕开始": "仅为短退确认后的开始提示，不证明绕过障碍",
        "侧绕短退未确认": "短退未确认后重启定位，与侧绕失定位分列",
        "普通短退未确认": "非侧绕路径，不与随后跳点重复计为两次被困",
        "普通短退后重试": "重试不代表已通过原途径点",
    }
    for name, pattern in patterns.items():
        n = sum(bool(re.match(pattern, e)) for e in events)
        ok = False if n and name in ("脱困失败", "传送失败", "侧绕失定位",
                                     "侧绕短退未确认", "普通短退未确认") else None
        if not n and complete and name not in ("受阻侧绕", "水平侧绕开始", "普通短退后重试"):
            ok = True
        reason = "按事件计次，动作不证明成功" if complete else "缺完整起止事件或有坏行，仅为下限"
        if name in notes:
            reason += "。" + notes[name]
        out[name] = item(ok, reason if events else "缺 event", 次数=n if n or complete else None)


def heights(out, rows):
    for key, title in (("visual_height", "视觉高度"), ("held_seconds", "下探触地")):
        visual = key == "visual_height"
        samples = [r for r in rows if r.get("type") == "flight" and
                   (key in r if visual else r.get("probe_result") == "下探已触地")]
        values = [r[key] for r in samples if number(r.get(key))]
        if not values:
            out[title] = item(None, "缺有效 " + key + ("" if visual else " 或下探已触地记录"))
            continue
        n = len(values)
        stats = dict(样本=n, 缺值=len(samples)-n, 最小=min(values), 中位=median(values), 最大=max(values))
        if visual:
            for m in (60, 80):
                stats[f"≥{m}米"] = f"{sum(v >= m for v in values)/n:.2%}"
            ok = median(values) < 60 and sum(v >= 80 for v in values) <= n*.1
            out[title] = item(None if ok and n < len(samples) else ok,
                              "原始读数建议中位<60米且≥80米占比≤10%，不代表真值", **stats)
        else:
            out[title] = item(None, "单位秒，按键时长仅作参考，无高度真值", **stats)


def bursts(out, folder, rows, task):
    groups = []
    missing = unknown = 0
    expected = {r["probe_frame"][:-4] + "_burst" for r in rows
                if re.fullmatch(r"probe_\d+\.jpg", str(r.get("probe_frame")))}
    seen = set()
    for r in rows:
        if "probe_burst" not in r:
            continue
        name = str(r["probe_burst"])
        seen.add(name)
        frames = r.get("frames")
        if not isinstance(frames, list):
            groups.append(item(None, "缺 frames", 组=name))
            unknown += 1
            continue
        times = []
        for i, f in enumerate(frames):
            if not isinstance(f, dict):
                unknown += 1
                continue
            if number(f.get("t")):
                times.append(f["t"])
            if not re.fullmatch(r"probe_\d+_burst", name) or f.get("file") != f"{i:04d}.jpg":
                unknown += 1
                continue
            path = folder / name / f["file"]
            try:
                if not path.resolve().is_relative_to(folder.resolve()):
                    unknown += 1
                elif not path.is_file() or not path.stat().st_size:
                    missing += 1
            except OSError:
                unknown += 1
        gaps = [b-a for a, b in zip(times, times[1:])]
        if len(times) != len(frames) or not gaps:
            groups.append(item(None, "不足两帧或缺 t", 组=name, 帧数=len(frames)))
        else:
            avg = sum(gaps)/len(gaps)
            ok = min(gaps) > 0 and .08 <= avg <= .125 and max(gaps) <= .25
            groups.append(item(ok, "实际帧间隔（毫秒）", 组=name, 帧数=len(frames),
                               平均=round(avg*1000, 2), 中位=round(median(gaps)*1000, 2),
                               最大=round(max(gaps)*1000, 2), Hz=round(1/avg, 2) if avg > 0 else None))
    statuses = {g["结论"] for g in groups}
    ok = False if "不通过" in statuses else True if statuses == {"通过"} else None
    reason = "建议平均80–125毫秒，最大≤250毫秒"
    if not groups:
        if any("probe_frame" in r for r in rows):
            ok, reason = False, "有下探，缺 probe_burst 行"
        else:
            reason = "本趟没有下探，连拍未检验"
    out["连拍频率"] = item(ok, reason,
                        行数=len(groups), 各组=groups)
    failures = sum(bool(re.search("下探密帧(处理|请求|采样)失败", l)) for l in task)
    closed = any("# 跑图总结" in l for l in task)
    unmatched = sorted(expected - seen)
    ok = None
    if failures or missing or (groups and unmatched) or any(g.get("帧数") == 0 for g in groups):
        ok = False
    elif groups and closed and not unknown and len(seen) == len(groups):
        ok = True
    out["连拍保存"] = item(ok, "检查已登记文件及本趟任务日志，缺完整日志无法排除未登记失败",
                        缺失或空文件=missing, 无法核对文件=unknown, 无对应连拍=unmatched,
                        失败日志数=failures if task else None, 已定位总结=closed)


def analyze(folder, ok_log=None):
    folder = Path(folder)
    rows = []
    bad = 0
    for line in read(folder / "log.jsonl").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if isinstance(row, dict):
            rows.append(row)
        else:
            bad += 1
    events = [r["event"] for r in rows if isinstance(r.get("event"), str)]
    summary = read(folder / "summary.md") or "\n".join(events)
    task = task_window(Path(ok_log) if ok_log else None, folder.name)
    out = {"运行记录": item(False if bad else True if rows else None,
                         "log.jsonl 可解析性" if rows or bad else "缺可读 log.jsonl 或为空",
                         有效行=len(rows), 坏行=bad, 事件=len(events))}
    complete = progress(out, events, summary, task, not bad and bool(events))
    coverage(out, folder, summary)
    stability(out, rows, events, complete)
    heights(out, rows)
    bursts(out, folder, rows, task)
    sightings = re.findall(r"特殊奇波记录 (\d+) 处", summary)
    out["范围标记"] = item(None, "日志无此信息。总结为去重发现数，新增或更新需对比跑前跑后 "
                         "user_data/kibo_marks.json 的 ID、last、坐标与半径",
                         总结发现处数=sum(map(int, sightings)) if sightings else None)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="一个或多个运行目录")
    parser.add_argument("--ok-log", type=Path, help="working/logs/ok-script.log")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    reports = {str(p): analyze(p, args.ok_log) for p in args.runs}
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
        return
    for path, report in reports.items():
        print(f"\n运行目录（北京时间） {path}\n项目 | 结论 | 依据")
        for title, entry in report.items():
            print(f"{title} | {entry['结论']} | {entry['依据']}")
            for key, value in entry.items():
                if key in ("结论", "依据"):
                    continue
                if key == "沿用读数估计":
                    print(f"  沿用读数估计 {value} 个（不计入通过条件）")
                    continue
                if isinstance(value, list) and value:
                    print(f"  {key} " + "\n    ".join(json.dumps(v, ensure_ascii=False) for v in value))
                else:
                    print(f"  {key} " + ("未知" if value is None else json.dumps(value, ensure_ascii=False)))


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
