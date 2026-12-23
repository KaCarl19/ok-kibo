"""跑完一趟看一眼：把一趟跑图记录收成中文小结，给两趟就并排对比。只读记录，不碰游戏。

用法（趟名就是 user_data/runs 里的文件夹名，写完整路径也行；不写就看最近一趟）：
    .venv/Scripts/python.exe tools/run_report.py 20261222_015718
    .venv/Scripts/python.exe tools/run_report.py 20261221_230742 20261222_015718

几个数的口径：
- 顶住：回放时顶着东西飞不动了几次。按真实地形飞的趟看速度读数，不到 1 秒就算一次，比以前灵敏，
  和旧趟比次数时要留意。受阻后退是补飞和普通跑图里的 L1 到 L3。
- 画面：从游戏画面估的离地高度。不是每刻都有，单个读数会跳，要看中位数。
- 推算：从落地处的三维地面起，按升降键时间推的离地高度。只和前后 0.6 秒内的画面读数比。
- 前进速度：每 3 秒的净位移。停下、传送、起飞、顶住前后和转弯都不算。
- 覆盖：程序按高度和航迹估的，不是游戏里确认扫到的。
中途断掉、没写总结的趟会注明哪些数看不出来，不拿 0 顶替。
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from math import dist, inf, isfinite
from pathlib import Path
import re
from statistics import median
import sys
from unicodedata import east_asian_width

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from apmap.bsm.render import METERS_PER_PIXEL  # noqa: E402

RUNS = ROOT / "user_data" / "runs"
BIN_S = 120         # 高度每 2 分钟汇总一次
PAIR_S = .6         # 画面读数和推算相差这么多秒以内才算同一时刻
HIGH_M = 60.        # 画面中位到这个高度就标出来
AGES = ((0, 30), (30, 60), (60, 120), (120, inf))  # 离上次定准高度多久（秒）
SPEED_S, SPEED_MAX_S, STRAIGHT = 3., 4.5, .97
STOP_WORDS = ("停下", "传送", "起飞", "顶住")
# 「真实地形：」开头的是 src/kibo/exact_follow.py 的说法，其余是 route.py 的
CONTACT = ("回放：顶住不动，往上抬升", "真实地形：顶住了")
ANCHORS = ("落地处地面", "蹭到地面", "推算高度校正",
           "真实地形：从", "真实地形：碰到地面", "真实地形：高度未知，先按画面测高", "真实地形：已到飞行限高")
DETOUR = "真实地形：走"
LOST = ("落地处没有网格面", "推算的高度不再可信", "真实地形：这里没有地面数据")
SHORT = {"新芽山谷": "新芽", "弗利斯城邦": "城邦", "夏露露村": "夏露露"}
DONE = {"整图全部跑完": "整图全部跑完", "整图已跑到末段，部分点段已跳过": "跑到最后一段，有跳过的点或段"}
REACHED = {"上界已确认": "确认扫到", "已到达，上界仍未确认": "飞到了，没确认扫到"}

SEGMENT = re.compile(r"(?:跳过)?([^\s：]+) 第 (\d+)/(\d+) 段")
STARTED = re.compile(r"\S+ 第 \d+/\d+ 段：.+，\d+ 个点")
RESULT = re.compile(r"([^：；]+?) 第 (\d+)/(\d+) 段（(未?)到段尾）")
DROPPED = re.compile(r"跳过\S+ 第 \d+/\d+ 段(?:（[^）]*）)?：(.+)")
SECONDS = re.compile(r"耗时 (\d+(?:\.\d+)?) 秒")
COVER = re.compile(r"全图 (\d+) 个目标，(?:估计覆盖 (\d+) 个（上界确认 (\d+)|按高度上界确认 (\d+)，按估计高度含已确认 (\d+))")


def number(value):
    return type(value) in (int, float) and isfinite(value)


@dataclass
class Cover:
    targets: int
    estimated: int
    confirmed: int
    flown: int | None = None      # 假定离地 30 米时航迹经过几个
    readable: str | None = None   # 飞行时间里有画面测高的占比


@dataclass
class Bin:
    place: str
    count: int
    reading: float
    low: float                    # 四分之一的读数比它低
    estimate: float | None


@dataclass
class Run:
    seconds: float = 0.
    refly_seconds: float | None = None
    ending: str | None = None
    closed: bool = False                                # 有没有写到「跑图总结」
    segments: dict = field(default_factory=dict)        # 地图 → {段号: 开始/结束/到/没到}
    totals: dict = field(default_factory=dict)          # 地图 → 总段数
    laps: dict = field(default_factory=dict)            # 不分段的路线：地图 → (跑了几圈, 到终点几圈)
    contacts: Counter = field(default_factory=Counter)  # 在哪一段 → 顶住几次
    sides: int = 0
    detours: int = 0                                    # 前面高，走旁边低处过去
    retreats: int = 0
    rescues: int = 0
    rescued: int = 0
    teleports: list = field(default_factory=list)       # 每次传送到骑上坐骑的秒数
    teleport_errors: int = 0
    skipped: int | None = None
    skipped_left: int | None = None
    skip_reasons: Counter = field(default_factory=Counter)
    skip_events: int = 0
    dropped: list = field(default_factory=list)         # 没跑完就放弃的段和原因
    refly_note: str | None = None
    refly: Counter = field(default_factory=Counter)
    kibo: list = field(default_factory=list)
    kibo_seen: int | None = None
    kibo_new: int = 0
    coverage: dict = field(default_factory=dict)
    readings: list = field(default_factory=list)        # (秒, 在哪一段, 画面测高)
    doubtful: int = 0
    estimates: list = field(default_factory=list)       # (秒, 推算离地)
    anchors: list = field(default_factory=list)
    stops: list = field(default_factory=list)
    track: list = field(default_factory=list)           # (秒, x, y, 地图)

    def pairs(self):
        """同一时刻的 (秒, 画面, 推算, 离上次定准高度几秒)。"""
        times, out = [t for t, _ in self.estimates], []
        for t, _, meters in self.readings:
            i = bisect_left(times, t)
            near = min((j for j in (i - 1, i) if 0 <= j < len(times)), key=lambda j: abs(times[j] - t), default=None)
            if near is not None and abs(times[near] - t) <= PAIR_S:
                k = bisect_right(self.anchors, t)
                out.append((t, meters, self.estimates[near][1], t - self.anchors[k - 1] if k else None))
        return out

    def bins(self):
        """每 2 分钟一格，只列有画面读数的。"""
        readings, estimates = defaultdict(list), defaultdict(list)
        for t, place, meters in self.readings:
            readings[int(t // BIN_S)].append((place, meters))
        for t, _, estimate, _ in self.pairs():
            estimates[int(t // BIN_S)].append(estimate)
        out = {}
        for k, items in readings.items():
            values = sorted(v for _, v in items)
            out[k] = Bin("、".join(dict.fromkeys(p for p, _ in items if p)), len(values), median(values),
                         values[len(values) // 4], median(estimates[k]) if estimates[k] else None)
        return out

    def speeds(self):
        """直线前进时每 3 秒的净位移（米/秒）。"""
        out, j, track = [], 0, self.track
        for i, (t, x, y, region) in enumerate(track):
            while j < len(track) and track[j][0] < t + SPEED_S:
                j += 1
            if j >= len(track):
                break
            end, x2, y2, other = track[j]
            k = bisect_left(self.stops, t - 2)
            if other != region or end - t > SPEED_MAX_S or k < len(self.stops) and self.stops[k] <= end + .5:
                continue
            path = sum(dist(track[n][1:3], track[n + 1][1:3]) for n in range(i, j))
            net = dist((x, y), (x2, y2))
            if path and net / path > STRAIGHT:
                out.append(net * METERS_PER_PIXEL[region] / (end - t))
        return out


def gap_by_age(pairs):
    """[(离上次定准多久, (对数, 画面减推算的中位))]，没有数据的时间段不列。"""
    out = []
    for low, high in AGES:
        gaps = [h - e for _, h, e, age in pairs if age is not None and low <= age < high]
        if gaps:
            out.append((f"{low}-{high} 秒" if high < inf else f"{low} 秒以上", (len(gaps), median(gaps))))
    return out


def place_of(text):
    """「新芽山谷 第 1/3 段…」写成「新芽1段」，补飞统一写「补飞」，画线路线原样。"""
    if text.startswith("补飞"):
        return "补飞"
    match = SEGMENT.match(text)
    return f"{SHORT.get(match[1], match[1])}{match[2]}段" if match else text


def cover_of(text):
    match = COVER.match(text)
    if not match:
        return None
    flown = re.search(r"航迹覆盖 (\d+) 个", text)
    readable = re.search(r"占比 ([\d.]+%)", text)
    return Cover(int(match[1]), int(match[2] or match[5]), int(match[3] or match[4]),
                 int(flown[1]) if flown else None, readable[1] if readable else None)


def summarize(rows):
    """按时间顺序走一遍记录。总结行也写在 log.jsonl 里，不用另读 summary.md。"""
    run = Run()
    where, name, refly_start, lost = "", "", None, False
    for row in rows:
        t, text = row["t"], row.get("event")
        run.seconds = max(run.seconds, t)
        if row.get("seg") and not run.closed:
            where = place_of(str(row["seg"]))
        if number(row.get("visual_height")):
            run.readings.append((t, where, row["visual_height"]))
            run.doubtful += row.get("visual_gated") is not None
        if number(row.get("floor_agl_m")):
            run.estimates.append((t, row["floor_agl_m"]))
            if lost:  # 作废后被画面读数重新定准时日志不写，按重新有值的时刻算
                run.anchors.append(t)
                lost = False
        if (row.get("type") == "flight" and row.get("located_fix") and row.get("region") in METERS_PER_PIXEL
                and number(row.get("x")) and number(row.get("y"))):
            run.track.append((t, row["x"], row["y"], row["region"]))
        if not isinstance(text, str):
            continue
        if any(word in text for word in STOP_WORDS):
            run.stops.append(t)
        if any(word in text for word in ANCHORS):
            run.anchors.append(t)
            lost = False
        elif any(word in text for word in LOST):
            lost = True
        if text.startswith("# 跑图总结"):
            run.closed, name = True, None
            run.skipped = run.skipped_left = run.kibo_seen = 0
            run.kibo = []
        elif run.closed:
            name = closing_line(run, name, text)
        else:
            match = SEGMENT.match(text)
            if match:
                name, where = match[1], place_of(text)
            elif re.match(r"\S+ 补飞 ", text):
                where = "补飞"
            if refly_start is None and (where == "补飞" or text.startswith("贴地绕山：没扫到的群落")):
                refly_start = t
            running_line(run, name, where, match, text)
    if refly_start is not None:
        run.refly_seconds = run.seconds - refly_start
    for times in (run.stops, run.anchors):
        times.sort()
    return run


def running_line(run, name, where, match, text):
    """跑图过程中的一条事件。"""
    if match and STARTED.fullmatch(text):
        run.segments.setdefault(name, {}).setdefault(int(match[2]), "开始")
        run.totals[name] = int(match[3])
    elif match and "段结束" in text:
        run.segments.setdefault(name, {})[int(match[2])] = "结束"
        run.totals[name] = int(match[3])
    elif dropped := DROPPED.fullmatch(text):
        run.dropped.append(f"{where}：{dropped[1]}")
    elif text.startswith("跳过") and "点：" in text:
        run.skip_events += 1
    elif text.startswith(CONTACT):
        run.contacts[where or "没有段号"] += 1  # 后面跟着的「判定顶住」说的是同一次
    elif text.startswith("回放：前方受阻，准备从"):
        run.sides += 1
    elif text.startswith(DETOUR):
        run.detours += 1
    elif re.match(r"L[123] 受阻", text):
        run.retreats += 1
    elif text.startswith("被地形困住：传送脱困"):
        run.rescues += 1
    elif re.match(r"(?:传送)?脱困到确认骑乘耗时", text):
        run.rescued += 1
    elif text.startswith("传送至确认骑乘耗时") and (seconds := SECONDS.search(text)):
        run.teleports.append(float(seconds[1]))
    elif text.startswith("传送出错："):
        run.teleport_errors += 1
    elif found := re.match(r"发现特殊奇波 @ \((-?\d+), (-?\d+)\)，已记录", text):
        run.kibo_new += 1
        run.kibo.append((int(found[1]), int(found[2])))
    elif text in DONE:
        run.ending = DONE[text]
    elif text.startswith("跑图停止："):
        run.ending = "停了：" + text.removeprefix("跑图停止：")
    elif run.ending is None and (head := re.match(r"没跑完（(.+?)）：", text)):
        run.ending = head[1]
    elif run.ending is None and text.startswith("跑完了："):
        run.ending = "跑完了"
    elif run.ending is None and text.startswith("跑完了，但有路段没到终点"):
        run.ending = "中途停了，有路段没到终点"
    elif cover := cover_of(text):
        run.coverage[name] = cover


def closing_line(run, name, text):
    """「跑图总结」里的一行，返回接下来几行属于哪张地图。"""
    if text.startswith("## "):
        return text[3:]
    if name is None:
        run.refly_note = text  # 总标题下面第一行写的是补飞结果
        return ""
    if text.startswith("分段记录："):
        for where, k, total, missed in RESULT.findall(text.removeprefix("分段记录：")):
            run.segments.setdefault(where, {})[int(k)] = "没到" if missed else "到"
            run.totals[where] = int(total)
    elif match := re.match(r"执行 (\d+) 段，跑到段尾 (\d+) 段", text):
        run.laps[name] = int(match[1]), int(match[2])
    elif match := re.match(r"跳点：补飞前 (\d+)，补飞后剩余 (\d+)", text):
        run.skipped += int(match[1])
        run.skipped_left += int(match[2])
    elif match := re.match(r"- 扫描目标 .+?：(.+)", text):
        run.refly[match[1]] += 1
    elif match := re.match(r"- .+ 点（-?\d+, -?\d+）：(.+?)；", text):
        run.skip_reasons[match[1]] += 1
    elif match := re.match(r"特殊奇波记录 (\d+) 处", text):
        run.kibo_seen += int(match[1])
    elif match := re.match(r"- 地图坐标（(-?\d+), (-?\d+)）", text):
        run.kibo.append((int(match[1]), int(match[2])))
    elif cover := cover_of(text):
        run.coverage[name] = cover
    return name


def read(folder):
    """(能用的行, 读不出来的行数)。还在写的最后半行也算读不出来。"""
    rows, bad = [], 0
    for line in (folder / "log.jsonl").read_bytes().splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if isinstance(row, dict) and number(row.get("t")):
            rows.append(row)
        else:
            bad += 1
    return rows, bad


def width(text):
    """终端里占几格：中文算两格。"""
    return sum(2 if east_asian_width(c) in "WF" else 1 for c in text)


def fit(text, size, right=False):
    space = " " * max(0, size - width(text))
    return space + text if right else text + space


def fold(text, limit):
    """按显示宽度折行，尽量断在标点后面。"""
    lines = []
    while width(text) > limit:
        used = cut = mark = 0
        for i, c in enumerate(text, 1):
            used += width(c)
            if used > limit:
                break
            cut = i
            if c in "，；：） ":
                mark = i
        lines.append(text[:mark or cut].rstrip())
        text = text[mark or cut:].lstrip()
    return lines + [text]


def table(names, rows, limit=None):
    """rows 是 [(项目, [每趟一格，格里是若干行])]。"""
    rows = [("", [[n] for n in names]), *rows]
    if limit:
        rows = [(label, [[part for line in cell for part in fold(line, limit)] for cell in cells])
                for label, cells in rows]
    label_size = max(width(label) for label, _ in rows)
    sizes = [max([0, *(width(line) for _, cells in rows for line in cells[i])]) for i in range(len(names))]
    for label, cells in rows:
        for i in range(max(1, *(len(cell) for cell in cells))):
            parts = [fit(label if not i else "", label_size)]
            parts += [fit(cell[i] if i < len(cell) else "", size) for cell, size in zip(cells, sizes)]
            yield "   ".join(parts).rstrip()


def clock(seconds):
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} 分 {rest} 秒" if minutes else f"{rest} 秒"


def counts(counter):
    return "，".join(f"{k} {n}" for k, n in counter.items())


def segment_lines(run):
    out = []
    for name, parts in run.segments.items():
        total = run.totals[name]
        if not run.closed:
            ended = sum(v == "结束" for v in parts.values())
            out.append(f"{name} 开始了 {len(parts)} 段，结束 {ended} 段，共 {total} 段")
            continue
        out.append(f"{name} {sum(v == '到' for v in parts.values())}/{total} 段")
        for words, picked in (("没到终点", [k for k, v in sorted(parts.items()) if v != "到"]),
                              ("没跑", [k for k in range(1, total + 1) if k not in parts])):
            if picked:
                out.append(f"第 {'、'.join(map(str, picked))} 段{words}")
    out += [f"{name} 跑了 {n} 圈，到终点 {done} 圈" for name, (n, done) in run.laps.items() if name not in run.segments]
    if out and not run.closed:
        out.append("没有总结，看不出到没到终点")
    return out or ["没有记录到路段"]


def contact_lines(run):
    total, refly = sum(run.contacts.values()), run.contacts["补飞"]
    minutes = (run.seconds - (run.refly_seconds or 0)) / 60
    out = [f"{total} 次" + (f"（{'补飞以外' if refly else ''}每 10 分钟 {(total - refly) * 10 / minutes:.1f} 次）"
                           if total > refly and minutes else "")]
    if total:
        out.append(counts(run.contacts))
    if run.sides:
        out.append(f"试过左右绕行 {run.sides} 次")
    if run.detours:
        out.append(f"走旁边低处绕过 {run.detours} 次")
    return out


def skip_lines(run):
    if run.skipped is None:
        out = [f"没有总结，记录里跳过 {run.skip_events} 个点"]
    elif not run.skipped:
        out = ["0 个"]
    else:
        left = f"，补飞后还剩 {run.skipped_left} 个" if run.skipped_left != run.skipped else ""
        out = [f"{run.skipped} 个{left}", *(f"{n} 个：{reason}" for reason, n in run.skip_reasons.most_common())]
    return out + [f"没跑完 {item}" for item in run.dropped]


def refly_lines(run):
    out = [run.refly_note or ("没有总结" if run.refly_seconds is not None else "没有")]
    if run.refly:
        out.append(f"没扫到的目标 {sum(run.refly.values())} 个")
        out += [f"{n} 个：{REACHED.get(status, status)}" for status, n in run.refly.most_common()]
    return out


def teleport_lines(run):
    out = [f"{len(run.teleports)} 次"]
    if run.teleports:
        out[0] += f"，共 {clock(sum(run.teleports))}"
        out.append(f"中位 {median(run.teleports):.0f} 秒，最长 {max(run.teleports):.0f} 秒")
    if run.teleport_errors:
        out.append(f"出错 {run.teleport_errors} 次")
    return out


def height_lines(run):
    out = []
    if run.readings:
        values = sorted(h for *_, h in run.readings)
        n = len(values)
        out = [f"画面 {n} 次，中位 {median(values):.0f} 米",
               f"四分之一低于 {values[n // 4]:.0f}，四分之一高于 {values[min(n - 1, n * 3 // 4)]:.0f}"]
        if run.doubtful:
            out.append(f"其中 {run.doubtful} 次标了不可靠，也算在内")
    if run.estimates:
        out.append(f"推算 {len(run.estimates)} 条，中位 {median(h for _, h in run.estimates):.0f} 米")
    return out or ["没有高度读数"]


def gap_lines(run):
    pairs = run.pairs()
    if not pairs:
        return ["没有能对上的读数"]
    return [f"中位 {median(h - e for _, h, e, _ in pairs):+.1f} 米，共 {len(pairs)} 对",
            *(f"定准后 {label} {gap:+.1f}（{n} 对）" for label, (n, gap) in gap_by_age(pairs))]


def speed_lines(run):
    values = sorted(run.speeds())
    n = len(values)
    if not n:
        return ["没有够长的直线段"]
    slow, fast = (values[min(n - 1, int(n * part))] for part in (.1, .9))
    return [f"中位 {values[n // 2]:.1f} 米/秒", f"慢的一成低于 {slow:.1f}，快的一成高于 {fast:.1f}",
            f"最快 {values[-1]:.1f}（{n} 个 3 秒窗口）"]


def kibo_lines(run):
    out = [f"没有总结，新记下 {run.kibo_new} 处" if run.kibo_seen is None else
           f"看到 {run.kibo_seen} 处，其中新记下 {run.kibo_new} 处"]
    spots = [f"({x}, {y})" for x, y in run.kibo]
    return out + ["  ".join(spots[i:i + 2]) for i in range(0, len(spots), 2)]


def cover_lines(run):
    out = []
    for name, c in run.coverage.items():
        def share(n):
            return f"{n}/{c.targets}（{n / c.targets:.0%}）" if c.targets else str(n)
        out.append(f"{SHORT.get(name, name) or '全图'} 估计扫到 {share(c.estimated)}")
        if c.flown is not None:
            out.append(f"按离地 30 米算经过 {share(c.flown)}")
        if c.readable:
            out.append(f"飞行时间里 {c.readable} 有画面测高")
    if out and not run.closed:
        out.append("只算到最后一个跑完的段")
    return out or ["没有记录"]


ITEMS = (
    ("总时长", lambda r: [clock(r.seconds)] + ([f"其中补飞 {clock(r.refly_seconds)}"] if r.refly_seconds else [])),
    ("怎么结束", lambda r: [r.ending or "没有跑完的记录（还在跑，或中途断了）"]),
    ("跑完的段", segment_lines),
    ("顶住", contact_lines),
    ("受阻后退", lambda r: [f"{r.retreats} 次"]),
    ("被困", lambda r: [f"{r.rescues} 次" + (f"，传送脱困成功 {r.rescued} 次" if r.rescues else "")]),
    ("跳过的点", skip_lines),
    ("补飞", refly_lines),
    ("传送", teleport_lines),
    ("离地高度", height_lines),
    ("画面减推算", gap_lines),
    ("前进速度", speed_lines),
    ("特殊奇波", kibo_lines),
    ("覆盖", cover_lines),
)


def height_rows(runs):
    """每 2 分钟一行。一趟里没读数写「没有读数」，已经跑完了就留空。"""
    bins = [run.bins() for run in runs]
    place = max([4, *(width(b.place) for group in bins for b in group.values())])

    def cell(where, *values):
        return [fit(where, place) + "".join(fit(v, 6, right=True) for v in values)]

    yield "时间", [cell("段", "画面", "低位", "推算", "次数") for _ in runs]
    for k in range(max((max(group) for group in bins if group), default=-1) + 1):
        cells = []
        for run, group in zip(runs, bins):
            b = group.get(k)
            if b is None:
                cells.append(["没有读数"] if group and k * BIN_S < run.seconds else [])
                continue
            cells.append(cell(b.place, f"{b.reading:.0f}" + ("!" if b.reading >= HIGH_M else ""), f"{b.low:.0f}",
                              "-" if b.estimate is None else f"{b.estimate:.0f}", str(b.count)))
        if any(cells):
            minutes = BIN_S // 60
            yield f"{k * minutes}-{(k + 1) * minutes} 分", cells


def render(reports):
    """reports 是 [(趟名, Run, 读不出来的行数)]，一趟或两趟。"""
    names, runs = [r[0] for r in reports], [r[1] for r in reports]
    out = ["跑图小结" if len(runs) == 1 else "两趟跑图对比", ""]
    out += table(names, [(label, [lines(run) for run in runs]) for label, lines in ITEMS],
                 limit=90 if len(runs) == 1 else 44)
    if any(run.readings for run in runs):
        out += ["", "每 2 分钟的离地高度（米）", *table(names, list(height_rows(runs))),
                "画面和推算都是中位数。低位的意思是有四分之一的画面读数比它低。",
                f"带 ! 的是画面中位到了 {HIGH_M:.0f} 米以上，偏高。"]
    out += [f"注意：{name} 有 {bad} 行读不出来，没算进去（还在跑或中途断掉时会这样）。" for name, _, bad in reports if bad]
    return "\n".join(out)


def locate(name):
    for path in (Path(name), RUNS / name):
        folder = path.parent if path.is_file() else path
        if (folder / "log.jsonl").is_file():
            return folder
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="*", metavar="趟", help="趟名或文件夹，一趟或两趟，不写就看最近一趟")
    args = parser.parse_args(argv)
    if len(args.runs) > 2:
        parser.error("只能看一趟或两趟")
    names = args.runs or [p.parent.name for p in sorted(RUNS.glob("*/log.jsonl"))[-1:]]
    if not names:
        parser.error(f"{RUNS} 里还没有跑图记录")
    reports = []
    for name in names:
        folder = locate(name)
        if folder is None:
            parser.error(f"找不到这一趟：{name}")
        rows, bad = read(folder)
        reports.append((folder.resolve().name, summarize(rows), bad))
    print(render(reports))
    return 0


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
