"""只读汇总指定航点的抽帧与脱困记录。不在缺少目标帧时推定经过。"""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
import re
import time

from tools.audit_basic_motion import numeric
from tools.spatial.audit_open_descent import followup
from tools.spatial.segment_audit import SEGMENT, snapshot, split

POINTS = (("fls","1/5",45),("fls","1/5",48),("fls","1/5",114),("fls","2/5",15),
          ("fls","5/5",20),("fls","5/5",36),("xysg","1/3",46),
          ("xysg","2/3",3),("xysg","2/3",4),("xysg","2/3",30),("xysg","2/3",35),("xysg","2/3",76),("xysg","3/3",33),("xysg","3/3",43))


def visits(rows, point):
    """目标编号在抽帧时才可见，事件归属只描述相邻帧之间的时间窗口。"""
    active = None
    for row in rows:
        event = row.get("event","")
        edge = SEGMENT.match(event)
        has_frame = type(row.get("frame")) is int
        match = has_frame and type(row.get("target")) is int and row["target"] == point-1
        if active is not None and (edge or (has_frame and not match)):
            active["end"] = "航段边界" if edge else "目标变化"
            yield active
            active = None
        if match and active is None:
            active = dict(first=row.get("t"),last=None,frames=0,located=0,lifts=0,attempts=0,
                          confirmed=0,failed=0,stuck=0,skip=0,restart=0,end="待后帧")
        if active is None:
            continue
        if match:
            active["frames"] += 1
            active["last"] = row.get("t")
            active["located"] += int(row.get("located") is True and numeric(row.get("x"))
                                     and numeric(row.get("y")))
        for key,term in (("lifts","顶住不动，往上抬升"),("attempts","抬升后仍顶住"),
                         ("confirmed","短退确认位移"),
                         ("stuck","按被困处理"),("skip","跳过该途径点"),("restart","重启定位")):
            active[key] += int(term in event)
        # 两种文案的区别是定位线程能否重启，均未确认后退。重启次数单独计。
        active["failed"] += int("侧绕短退未确认" in event or "侧绕时定位或朝向失效" in event)
    if active is not None:
        yield active


def render(log):
    groups = split(snapshot(log))
    post = Counter(followup(rows, i, region)[0] for (region, _), rows in groups.items()
                   for i, r in enumerate(rows) if "open_settle_held" in r)
    height = "　".join(f"{key} {count} 次" for key, count in post.items()) or "暂无补降记录"
    parts = []
    for region,leg,point in POINTS:
        label = ("城邦" if region=="fls" else "新芽") + f" {leg[0]} · {point}"
        rows = groups.get((region,leg),[])
        seen = list(visits(rows,point))
        if not seen:
            end = any("段结束" in r.get("event","") for r in rows)
            why = "段结束，缺目标帧" if end else "未见目标帧" if rows else "尚无本段记录"
            parts.append(f'<tr><td>{label}</td><td colspan="6" class="muted">{why}</td></tr>')
        for i,v in enumerate(seen,1):
            span = "—"
            if (v["frames"]>1 and numeric(v["first"]) and numeric(v["last"])
                    and v["last"] > v["first"]):
                span = f'{v["last"]-v["first"]:.1f} 秒'
            tag = f" · 第{i}次" if len(seen)>1 else ""
            extra = [text+str(v[k]) for k,text in (("failed","短退未确认 "),("stuck","判困 "),
                      ("skip","跳点 "),("restart","重定位 ")) if v[k]]
            flag = "alarm" if extra else "good"
            parts.append(f'<tr><td>{label}{tag}</td><td>{v["located"]}/{v["frames"]}</td>'
                         f'<td>{span}</td><td>{v["lifts"]}</td><td>{v["attempts"]}</td>'
                         f'<td>{v["confirmed"]}</td><td class="{flag}">{" · ".join(extra) or v["end"]}</td></tr>')
    times = datetime.fromtimestamp(log.stat().st_mtime,timezone(timedelta(hours=8)))
    name = datetime.strptime(log.parent.name,"%Y%m%d_%H%M%S")
    return """<!doctype html><meta charset="utf-8"><style>
body{margin:0;font:14px/1.6 'Microsoft YaHei',sans-serif;color:#dceafa;background:#192333}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{padding:5px 10px;text-align:left;border-bottom:1px solid #2d4059}th,.muted,small{color:#9fb5cd}
.alarm{color:#ffbb88}.good,b{color:#70e1cc}small{display:block;margin:5px}
</style>""" + f"""<b>起跑 {name:%m/%d %H:%M}　记录截至 {times:%H:%M:%S} 北京时间</b>
<div>开阔地与下坡补降后 12 秒　{height}</div>
<small>仅比较视觉估高与目标，排除前 4 秒可能跨动作的读数。再次升高指令不能单独证明过降。</small>
<table><tr><th>航段 · 点</th><th>有定位 / 抽帧</th><th>首末帧跨度</th><th>受阻抬升</th><th>侧绕尝试</th>
<th>短退确认</th><th>记录提示</th></tr>{''.join(parts)}</table>
<small>仅按相邻抽帧目标归组，首末帧跨度不代表受困时长。按键提示和目标变化均不能单独证明动作成功。</small>"""


def follow(root,out,duration):
    until = time.monotonic()+duration
    last = None
    while True:
        files = [p for p in root.glob("*/log.jsonl") if re.fullmatch(r"\d{8}_\d{6}",p.parent.name)
                 and p.stat().st_size]
        if files:
            log = max(files)
            stamp = (log,log.stat().st_mtime_ns)
            if stamp != last:
                try:
                    content = render(log)
                    temp = out.with_suffix(".tmp")
                    temp.write_text(content,encoding="utf8")
                    temp.replace(out)
                    last = stamp
                except (OSError, ValueError):
                    if duration <= 0:
                        raise
        if time.monotonic() >= until:
            break
        time.sleep(10)


if __name__ == "__main__":
    from dist.progress.report import APP, HERE
    from src.kibo import ai_control as protocol
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--follow",action="store_true")
    args = parser.parse_args()
    with protocol.lock(HERE/"obstacle_progress.lock"):
        follow(APP/"user_data/runs",HERE/"obstacle_progress.html",10800 if args.follow else 0)
