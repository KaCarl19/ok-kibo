"""从本地看板生成纯静态的玩家进度快照。仅固定标题、验收计数和北京时间可输出。"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

GROUPS = ["定位与导航", "基础动作", "净空与避障", "巡图与覆盖", "特殊目标与扩展"]
STAGES = {"离线通过", "离线观察", "实机观察", "待返工", "实机已验收"}


def totals(progress, handoff):
    groups = {g: [0, 0, 0, 0] for g in GROUPS}
    seen = set()
    for line in progress.split("## 看板任务清单\n", 1)[1].split("\n## ", 1)[0].splitlines():
        if not line.startswith("| "):
            continue
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if cells[0] in ("编号", "---"):
            continue
        key, group, _, _, _, state, stamp, proof, _, _, ref = cells
        if key in seen or not key:
            raise ValueError("任务编号重复或缺失")
        seen.add(key)
        row = groups[group]
        marker = f"### {stamp} UTC+8 · Opus · {key} 实机验收通过 · {proof}"
        accepted = state == "实机已验收"
        if accepted and (not ref.startswith("H:") or proof in ("", "—") or marker not in handoff.splitlines()):
            raise ValueError("验收证据缺失")
        row[0] += 1
        row[1] += int(state in STAGES)
        row[2] += int(accepted or state == "实机观察")
        row[3] += int(accepted)
    if any(not row[0] for row in groups.values()):
        raise ValueError("清单不完整")
    return groups


def render(groups):
    n, started, observed, passed = map(sum, zip(*groups.values()))
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y.%m.%d  %H:%M")
    details = ""
    for i, (g, (size, count, live, done)) in enumerate(groups.items(), 1):
        pct = count / size * 100
        details += f'<section><div><span><small>0{i}</small> {g}</span><b>{pct:.1f}%</b></div><progress max="{size}" value="{count}"></progress><p>已验证或在验证 {count}/{size} 项　·　验收通过 {done} 项</p></section>'
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ok-kibo · 开发进度</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f5;color:#163337;font:16px/1.6 system-ui,'Microsoft YaHei',sans-serif}}
main{{width:min(94%,890px);margin:24px auto 64px}}header,div,nav{{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}}
header{{padding:12px 4px 24px}}header b{{font-size:22px;letter-spacing:-1px}}small,p,footer{{font-size:14px;color:#546f73}}
article{{background:radial-gradient(ellipse at 100% 0%,#256563,transparent 61%),#113439;color:white;border-radius:25px;padding:clamp(24px,5vw,48px)}}
h1{{margin:0;font-size:clamp(21px,4vw,30px)}}strong{{font-size:clamp(54px,10vw,85px);line-height:1.5;letter-spacing:-3px}}
article p{{color:#d0e5e2;margin:10px 0}}nav{{padding-top:14px;border-top:1px solid #ffffff36;margin-top:24px}}
progress{{appearance:none;width:100%;height:10px;border:0;background:#dfe9e8;border-radius:12px;overflow:hidden;accent-color:#118278}}
progress::-webkit-progress-bar{{background:#dfe9e8}}progress::-webkit-progress-value{{background:#118278;border-radius:12px}}
article progress::-webkit-progress-bar{{background:#466568}}article progress::-webkit-progress-value{{background:#7ce6c0}}
h2{{font-size:20px;margin:30px 4px 14px}}section{{background:white;padding:20px 24px;border-radius:16px;margin:10px 0}}
section div{{font-size:18px;font-weight:600}}section small{{color:#11746a;margin-right:8px}}section p{{margin:3px 0 0}}footer{{padding:16px 5px}}
</style><main><header><b>◈　ok-kibo</b><small>北京时间　{stamp} 更新</small></header>
<article><h1>开发进度 · 已进入验证</h1><div><strong>{started/n:.1%}</strong><span>{started} / {n} 项</span></div>
<progress value="{started}" max="{n}"></progress><p>包括离线验证、实机观察和需要返工的任务。仍在验证的功能可能会变化。</p>
<nav><span>实机观察或已验收　{observed} 项</span><span>正式验收　{passed}/{n} 项（{passed/n:.1%}）</span></nav></article>
<h2>各方向验证进度</h2>{details}
<footer>每项任务只计一次。总数包含规划、暂停及可选功能。验收通过须有独立实机证据。百分比反映任务状态，无法据此推算发布时间。<br>页面随项目发布更新，仅展示开发进度快照，不展示玩家报告。非官方社区项目。</footer></main></html>"""


if __name__ == "__main__":
    root = Path(sys.argv[1])
    counts = totals((root/"PROGRESS.md").read_text("utf8"), (root/"docs/AI_HANDOFF.md").read_text("utf8"))
    Path("public/progress.html").write_text(render(counts), encoding="utf8")
    print(counts)
