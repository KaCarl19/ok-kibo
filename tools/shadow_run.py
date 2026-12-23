"""旁路实测：跟着一趟跑图记录边写边看，把新功能放在旁边验，绝不打断正在进行的实飞。

用法（趟名就是 user_data/runs 里的文件夹名；不写就看最新一趟，正在写的也行）：
    .venv/Scripts/python.exe tools/shadow_run.py
    .venv/Scripts/python.exe tools/shadow_run.py 20261222_015718
    .venv/Scripts/python.exe tools/shadow_run.py --minutes 5 --only 世界状态,地名

为什么不会打断实飞：只读 log.jsonl 和 frames 里的画面，打开时允许别人照常写、改名、删除；
不连软件的调试接口，不碰软件进程、游戏进程和后台桌面；单进程单线程、最低优先级，平均只用三成个核。
结果写在 user_data/shadow/<趟名>/，不往那一趟的文件夹里写东西。怎么加旁观者见 docs/spec/state.md。
"""
from __future__ import annotations

import os


def step_aside():
    """降到最低优先级，读盘也排在最后，只用一个线程。实飞要用电脑时，这个进程先让开。"""
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    try:
        import psutil
        me = psutil.Process()
        me.nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)
        if os.name == "nt":
            me.ionice(psutil.IOPRIO_VERYLOW)
    except Exception as error:
        print(f"没能降低优先级：{error}")


if __name__ == "__main__":      # 要赶在 numpy 载入之前，不然它会开满所有核
    step_aside()

import argparse
import importlib
import json
import math
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from src.kibo import game_data  # noqa: E402
from src.kibo.channel.events import NAMES, EventFinder  # noqa: E402
from src.kibo.channel.state import Atlas, Job, Observation, REGIONS, Special, build, changes, contradictions, same  # noqa: E402
from src.kibo.records import BEIJING  # noqa: E402

RUNS, OUT = ROOT / "user_data" / "runs", ROOT / "user_data" / "shadow"
CPU_SHARE = .25         # 自己限到这么多个核，给「三成」留点余量
MEMORY_MB = 600         # 超过就自己停下
POLL_S = .5
LATE_S = 1.5            # 日志行会晚一点才写到，每秒一次的钟点等这么久再走
LIVE_S = 120.           # 最后一行离现在不到这么久，就当这一趟还在飞（传送时会静默将近一分钟）
IDLE_S = 180.           # 这么久没有新行，就当这一趟已经停了
FRAME_LAG_S = 5.        # 画面比现在晚了这么久就跳过，先追上
MAX_ERRORS = 50         # 一个旁观者连着错这么多次，后面不再叫它
FRESH_S = 5.            # 导航行隔这么久没来，就不知道现在是哪一屏了
BLOCKED_S = 8.          # 「刚被挡住」提醒留这么久
FIGHT_S = 30.           # 进战以后没人说脱战，最多当这么久
MISS_S = 12.            # 「特殊奇波未命中」每 10 秒最多写一次，这么久以内算得上「看了，没有」

# 以后挂进来的旁观者：场景识别、战斗界面读数。模块里有 shadow_watcher(view)、返回带 name 和 watch 的对象就用，没有就跳过
LATER = ("src.kibo.channel.pages", "src.kibo.battle.hud")


# ---- 只读地打开正在写的文件 ----

def open_shared(path):
    """只读打开，同时允许别人写、改名、删除。Python 自带的 open 在 Windows 上会挡住改名和删除。"""
    if os.name != "nt":
        return open(path, "rb", buffering=0)
    import ctypes
    import msvcrt
    from ctypes import wintypes
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    read_only, share_all, must_exist, normal = 0x80000000, 7, 3, 0x80
    handle = create(str(path), read_only, share_all, None, must_exist, normal, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb", buffering=0)


class Tail:
    """像 tail 一样读日志：每次只取新写完的整行，写到一半的留到下次。"""

    def __init__(self, path):
        self._file, self._rest, self.bad = open_shared(path), b"", 0

    def read(self):
        *lines, self._rest = (self._rest + self._file.read()).split(b"\n")
        rows = []
        for line in filter(None, lines):
            try:
                row = json.loads(line)
                row["t"] = float(row["t"])
            except (ValueError, KeyError, TypeError):
                self.bad += 1
                continue
            rows.append(row)
        return rows

    def close(self):
        self._file.close()


def read_frame(folder, number):
    with open_shared(folder / "frames" / f"{number:06d}.jpg") as stream:
        return cv2.imdecode(np.frombuffer(stream.read(), np.uint8), cv2.IMREAD_COLOR)


def started(folder):
    """这一趟从哪一刻开始（Unix 秒）：文件夹名就是北京时间。"""
    try:
        return datetime.strptime(folder.name[:15], "%Y%m%d_%H%M%S").replace(tzinfo=BEIJING).timestamp()
    except ValueError:
        return (folder / "log.jsonl").stat().st_ctime


# ---- 省着用电脑 ----

class Pace:
    """用多了处理器就睡够再继续，平均不超过 share 个核；闲着的时候不攒额度，免得攒够了一口气用完。"""

    def __init__(self, share=CPU_SHARE, cpu=time.process_time, wall=time.monotonic, sleep=time.sleep):
        self.share, self.cpu, self.wall, self.sleep = share, cpu, wall, sleep
        self.debt, self._cpu, self._wall = 0., cpu(), wall()

    def rest(self):
        cpu, wall = self.cpu(), self.wall()
        self.debt = max(0., self.debt + (cpu - self._cpu) / self.share - (wall - self._wall))
        self._cpu, self._wall = cpu, wall
        if self.debt > .05:
            self.sleep(self.debt)


def memory_mb(peak=False):
    try:
        import psutil
        info = psutil.Process().memory_info()
        return (getattr(info, "peak_wset", info.rss) if peak else info.rss) / 2**20
    except Exception:
        return 0.


# ---- 从日志行里记住最近知道的事 ----

SEGMENT = re.compile(r"(\S+) 第 (\d+)/(\d+) 段：\S+，(\d+) 个点$")
PART = re.compile(r"第 (\d+)/(\d+) 段")
FOUND = re.compile(r"发现特殊奇波 @ \((-?[\d.]+), (-?[\d.]+)\)")
TERRITORY = re.compile(r"已进入首领「(.+?)」的领地")
FINISHED = re.compile(r"(整图全部跑完$|跑完了|没跑完)")
BLOCKED = re.compile(r"顶住不动|顶住了|受阻，|被地形困住")
ON_GROUND = re.compile(r"^(真实地形：从|真实地形：碰到地面|三维地形：落地处地面|下探已触地|.*判定已贴地|分步计时（秒）已骑乘)")
BACKFILL = Job("补飞", "飞去没扫到的群落")


class RunView:
    """把一行行日志记成「最近知道的事」，随时拿得出一份观测。日志里没写的一律留空，不猜。"""

    def __init__(self, start):
        self.start = start
        self.fix = self.fix_t = self.heading = self.mounted = self.airborne = None
        self.above = self.err = self.altitude = self.height_t = None
        self.page, self.nav_t = (None, -math.inf), -math.inf
        self.fight, self.fight_t = None, -math.inf
        self.job, self.points, self.specials = None, {}, []
        self.territory, self.blocked_t = (None, -math.inf), -math.inf
        self.air_t = self.miss_t = -math.inf
        self.raw_zero = 0        # 日志说在空中、离地却是 0 的行数：不是本工具的错，记下来给飞行那边看

    def take(self, row):
        t = row["t"]
        if row.get("located") or row.get("located_fix"):
            self.fix, self.fix_t = (row["region"], row["x"], row["y"]), t
            self.page, self.nav_t = ("world", t), t
        if "located" in row:
            self.mounted = row.get("mounted")
            self._progress(row)
        if "located_fix" in row:
            self._heights(row)
        heading = row.get("heading", row.get("observed_heading"))
        if heading is not None:
            self.heading = heading
        if "event" in row:
            self._event(row["event"], t)
        elif str(row.get("still", "")).startswith("teleport_drag"):
            self.page = "map", t
            self._leave()

    def _leave(self):
        """要传送走了：原来的高度、在不在飞都不算数了。"""
        self.airborne = self.above = self.altitude = self.heading = None

    def _air(self, airborne, t):
        self.airborne, self.air_t = airborne, t

    def _heights(self, row):
        above, integral = row.get("floor_agl_m"), row.get("height_integral")
        exact = above is not None and row.get("exact_z") is not None
        for name in ("replay_visual_height", "height"):      # 没有真实地形时，退到画面测高和巡航估计
            above = row.get(name) if above is None else above
        self.above, self.height_t = above, row["t"]
        self.altitude = row["exact_z"] if exact else None
        self.err = 2 * row["exact_sigma"] if exact and row.get("exact_sigma") is not None else None
        # 传送落地后按键累计从 0 重新算，那时人还站在地上
        self._air(None if integral is None else not (integral <= .05 and above is None), row["t"])
        self.raw_zero += bool(self.airborne and above is not None and above < 1)

    def _progress(self, row):
        seg, target = row.get("seg"), row.get("target")
        if seg and "补飞" in seg:
            self.job = BACKFILL
        elif seg:
            total, which, done = self.points.get(seg), PART.search(seg), None
            if total and target is not None and which:
                done = (int(which[1]) - 1 + min(1., target / total)) / int(which[2])     # 按段平分，只是大概
            self.job = Job("跑图", which[0] if which else seg, "running", done)

    def _event(self, text, t):
        if match := SEGMENT.search(text):
            self.points[f"{match[1]} 第 {match[2]}/{match[3]} 段"] = int(match[4])
        elif match := FOUND.search(text):
            x, y = float(match[1]), float(match[2])
            self.specials.append(Special(f"{x:.0f},{y:.0f}", x, y, self.start + t))
        elif text.startswith("特殊奇波未命中"):
            self.miss_t = t
        elif match := TERRITORY.search(text):
            self.territory = match[1], t
        elif text.startswith("进入首领战斗"):
            self.fight, self.fight_t = True, t
        elif text.startswith("已脱战"):
            self.fight = False
        elif text.startswith("召回提示 T 退出骑乘→骑乘"):    # 提示变成「骑乘」，说明人已经下来了
            self.mounted = False
            self._air(False, t)
        elif text.startswith("召回提示 T 骑乘→退出骑乘"):
            self.mounted = True
            self._air(False, t)
        elif text.startswith("传送加载中"):
            self.page = "loading", t
            self._leave()
        elif text.startswith("起飞爬升"):
            self._air(True, t)
        elif ON_GROUND.match(text):
            self._air(False, t)
        elif FINISHED.match(text):
            state = "failed" if text.startswith("没跑完") else "done"
            result = text.split("：", 1)[1][:60] if "：" in text else None
            self.job = Job("跑图", "", state, None, None, result or (self.job and self.job.result))
        if BLOCKED.search(text):
            self.blocked_t = t

    def observation(self, t):
        fresh = t - self.nav_t <= FRESH_S
        page, since = self.page
        if t - since > (FRESH_S if page == "world" else 20):
            page = None
        region, x, y = self.fix or (None, None, None)

        def at(value):
            return None if value is None else self.start + value
        # 跑图任务每秒看一次首领血条，进战才写日志，最多跑开 25 秒：导航还在走又没写，就是没进战
        fighting = self.fight and t - self.fight_t <= FIGHT_S
        fight = True if fighting else False if fresh else None
        # 站在地上会一直站着，在空中就说不准：久了没有新消息就当不知道
        airborne = self.airborne if self.airborne is False or t - self.air_t <= FRESH_S else None
        return Observation(
            now=self.start + t, region=region, x=x, y=y, fix_at=at(self.fix_t), heading=self.heading,
            altitude=self.altitude, above=self.above, above_err=self.err, above_at=at(self.height_t),
            mounted=self.mounted, airborne=airborne, page=page, combat=fight,
            # 当天见过的再见到时日志不写，所以没有「未命中」作证，就只能说不知道
            specials=tuple(self.specials) if self.specials or t - self.miss_t <= MISS_S else None,
            territory=self.territory[0] if t - self.territory[1] <= 20 else None, job=self.job,
            alerts=("刚才被挡住了，正在绕",) if t - self.blocked_t <= BLOCKED_S else ())


# ---- 第一批旁观者 ----

class StateWatcher:
    """每秒整理一份世界状态，查摘要字数、查有没有自相矛盾。"""
    name = "世界状态"
    FULL_EVERY = 10

    def __init__(self, view, atlas=None):
        self.view, self.atlas, self.finder = view, atlas, EventFinder()
        self.told = None
        self.count, self.short, self.long, self.unsure = 0, [], [], 0
        self.problems, self.events = Counter(), Counter()

    def watch(self, row, frame):
        if row.get("type") != "tick":
            return None
        state = build(self.view.observation(row["t"]), self.atlas)
        brief, standard = state.brief(), state.standard()
        problems, events = contradictions(state), self.finder.feed(state)
        news = changes(self.told, state)
        if news:
            self.told = state
        self.count += 1
        self.short.append(len(brief))
        self.long.append(len(standard))
        self.unsure += state.data["page"]["id"] is None
        self.problems.update(problems)
        self.events.update(e.kind for e in events)
        out = {"brief": brief, "chars": [len(brief), len(standard)]}
        if news and news != brief:
            out["news"] = news
        if events:
            out["events"] = [e.row() for e in events]
        if problems:
            out["problems"] = problems
        if self.count % self.FULL_EVERY == 1 or events:
            out.update(standard=standard, state=state.full())
        return out

    def summary(self):
        if not self.count:
            return "还没到一秒，没有状态。"
        lines = [f"给出 {self.count} 份状态。简要最长 {max(self.short)} 字（上限 150），标准最长 {max(self.long)} 字（上限 400）。",
                 f"认不出是哪一屏的有 {self.unsure} 秒（传送、换段时日志里没有画面信息）。",
                 f"自相矛盾 {sum(self.problems.values())} 处" + ("：" + "；".join(f"{k} {n} 次" for k, n in self.problems.most_common(5))
                                                         if self.problems else "。"),
                 f"原始日志里「在空中却离地 0 米」{self.view.raw_zero} 行，状态里都写成了不确定。",
                 "事件：" + ("、".join(f"{NAMES[k]} {n}" for k, n in self.events.most_common()) or "没有")]
        return "\n".join(lines)


def surface_grid(region):
    """本机数据包里的地面高度，只取这一张表，读完就关文件。没有数据包返回 None。"""
    for _, folder, manifest in game_data.packages():
        row = manifest["regions"].get(region)
        if row:
            values = np.load(folder / f"{region}-surface.npy", allow_pickle=False)
            return game_data.Grid(float(row["x0"]), float(row["z0"]), float(row["cell"]), values)
    return None


class CoverageWatcher:
    """按真实高度算：100 米球以内、连续 1.5 秒，才算扫到一个登记点。和软件自己记的账分开算，好互相对。"""
    name = "扫描覆盖"
    RADIUS_M, HOLD_S = 100., 1.5
    GAP_S, STEP_S, TOP_SPEED = 5., .25, 40.
    PROGRAM = re.compile(r"全图 (\d+) 个目标，估计覆盖 (\d+) 个（上界确认 (\d+)")

    def __init__(self, view, atlas=None, ground=surface_grid):
        self.atlas, self.ground = atlas or Atlas.load(), ground
        self.books, self.last, self.said, self.heights = {}, None, {}, Counter()

    def _book(self, region):
        if region not in self.books:
            spots = self.atlas.spots(region, "clusters")
            at = np.array([self.atlas.world(region, x, y) for _, _, x, y in spots], np.float64).reshape(-1, 2)
            grid = self.ground(region)
            high = grid.sample(*at.T) if grid is not None else np.full(len(at), np.nan)
            self.books[region] = {"spots": spots, "weight": np.array([len(s[0]) for s in spots], np.int64),
                                  "at": np.column_stack([at[:, 0], high, at[:, 1]]), "grid": grid,
                                  "inside": np.zeros(len(at)), "done": np.zeros(len(at), bool),
                                  "near": np.full(len(at), np.inf), "flat": np.full(len(at), np.inf)}
        return self.books[region]

    @staticmethod
    def _points(book):
        """扫到多少个登记点。同一处登记了几种奇波就算几个，和软件自己的数法一样。"""
        return int(book["weight"][book["done"]].sum())

    def watch(self, row, frame):
        if match := self.PROGRAM.search(row.get("event", "")):
            here = self.books.get(self.last and self.last[1])
            self.said = {"total": int(match[1]), "program": int(match[2]), "confirmed": int(match[3]),
                         "shadow": self._points(here) if here else 0}
            return dict(self.said)
        if not row.get("located_fix"):
            return None
        region = row["region"]
        book, world = self._book(region), self.atlas.world(region, row["x"], row["y"])
        base = book["grid"].at(*world) if book["grid"] is not None and world else None
        high = exact = row.get("exact_z")
        if high is None and row.get("floor_agl_m") is not None and base is not None:
            high = base + row["floor_agl_m"]
        last, self.last = self.last, (row["t"], region, world, high)
        self.heights["没有" if high is None or world is None else "倒推" if exact is None else "真实"] += 1
        if (last is None or last[1] != region or None in (high, last[3], world) or not 0 < row["t"] - last[0] <= self.GAP_S
                or math.dist(world, last[2]) > self.TOP_SPEED * (row["t"] - last[0]) + 10):
            book["inside"][:] = 0
            return None
        return self._pass(book, (last[2][0], last[3], last[2][1]), (world[0], high, world[1]), row["t"] - last[0])

    def _pass(self, book, a, b, seconds):
        steps = max(1, math.ceil(seconds / self.STEP_S))
        path = np.linspace(a, b, steps + 1)[1:]
        gap = path[:, None, :] - book["at"][None]
        flat, far = np.hypot(gap[..., 0], gap[..., 2]), np.sqrt((gap**2).sum(axis=2))
        book["flat"] = np.fmin(book["flat"], flat.min(axis=0))
        book["near"] = np.fmin(book["near"], far.min(axis=0))
        fresh = []
        for row in far:
            book["inside"] = np.where(row <= self.RADIUS_M, book["inside"] + seconds / steps, 0.)
            new = (book["inside"] >= self.HOLD_S) & ~book["done"]
            book["done"] |= new
            fresh += list(np.nonzero(new)[0])
        return [{"id": book["spots"][i][0][0], "name": "、".join(book["spots"][i][1]), "near_m": round(float(book["near"][i])),
                 "x": round(book["at"][i, 0]), "z": round(book["at"][i, 2]), "count": self._points(book)} for i in fresh]

    def summary(self):
        lines = []
        for region, book in self.books.items():
            missed = ~book["done"] & (book["flat"] <= self.RADIUS_M)
            lines.append(f"{REGIONS.get(region, region)}：扫到 {self._points(book)}/{int(book['weight'].sum())} 个登记点；"
                         f"平面上飞到了 100 米内、因为太高或太快没算扫到的还有 {int(book['weight'][missed].sum())} 个。")
            if book["grid"] is None:
                lines.append("本机没有这张图的地面数据，算不了真实高度。")
        if self.said:
            lines.append(f"软件自己最后一次报 {self.said['program']}/{self.said['total']}（其中确认 {self.said['confirmed']}），"
                         f"那一刻旁路算出 {self.said['shadow']} 个。")
        if self.heights:
            lines.append(f"高度按真实地形记的 {self.heights['真实']} 行，靠离地高度倒推的 {self.heights['倒推']} 行，"
                         f"不知道高度没算的 {self.heights['没有']} 行。")
        return "\n".join(lines) or "没有定位行，没得算。"


class PlaceWatcher:
    """把位置写成人话，换了地方才写一行。"""
    name = "地名"

    def __init__(self, view, atlas=None):
        self.view, self.atlas = view, atlas
        self.last, self.seconds, self.nameless, self.lines = None, Counter(), 0, 0

    def watch(self, row, frame):
        if row.get("type") != "tick":
            return None
        state = build(self.view.observation(row["t"]), self.atlas)
        player = state.data["player"]
        if not player["fix"] or player["scene_name"] is None:
            return None
        area = player["scene_name"] + (f"的{player['area']}" if player["area"] else "")
        self.seconds[area] += 1
        self.nameless += not (player["area"] and player["place"])
        clause = next(c for c in state.clauses if c.key == "place")
        if self.last is not None and same(self.last, clause.sig):
            return None
        self.last, self.lines = clause.sig, self.lines + 1
        return {"place": f"{area}，{player['place']}", "x": player["x"], "z": player["z"]}

    def summary(self):
        if not self.seconds:
            return "一直没认出位置。"
        return (f"写了 {self.lines} 句地名；说不出地名的有 {self.nameless} 秒。\n各处停留："
                + "、".join(f"{k} {n} 秒" for k, n in self.seconds.most_common()))


FIRST = (StateWatcher, CoverageWatcher, PlaceWatcher)


def make_watchers(view, only=None):
    """登记好的旁观者。以后的模块有就用，没有或载入失败就说明一声、跳过。"""
    found, notes = [make(view) for make in FIRST], []
    for path in LATER:
        try:
            make = getattr(importlib.import_module(path), "shadow_watcher", None)
            if make is None:
                notes.append(f"{path} 里还没有旁观者，跳过。")
            else:
                found.append(make(view))
        except ModuleNotFoundError:
            notes.append(f"{path} 还没写，跳过。")
        except Exception as error:
            notes.append(f"{path} 用不了，跳过：{type(error).__name__} {error}")
    return [w for w in found if not only or w.name in only], notes


# ---- 边写边喂 ----

class Seat:
    """一个旁观者的座位：它的结果文件、出错次数和用时。它出错只记一笔，不影响别人。"""

    def __init__(self, watcher, folder):
        self.watcher, self.wants = watcher, getattr(watcher, "wants_frame", False)
        self.file = (folder / f"{watcher.name}.jsonl").open("w", encoding="utf-8", newline="\n")
        self.errors, self.streak, self.seconds, self.rows = Counter(), 0, 0., 0

    def feed(self, row, frame):
        if self.streak >= MAX_ERRORS:
            return
        began = time.perf_counter()
        try:
            got = self.watcher.watch(row, frame)
            for item in [got] if isinstance(got, dict) else got or ():
                self.write({"t": row["t"], **item})
            self.streak = 0
        except Exception as error:
            text = f"{type(error).__name__}：{error}"
            self.streak += 1
            if text not in self.errors:
                trace = error.__traceback__
                while trace.tb_next:
                    trace = trace.tb_next
                self.write({"t": row["t"], "error": text, "where": f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}"})
            self.errors[text] += 1
        self.seconds += time.perf_counter() - began

    def write(self, item):
        self.file.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
        self.rows += 1

    def report(self):
        try:
            text = getattr(self.watcher, "summary", lambda: "没有小结。")()
        except Exception as error:
            text = f"小结没写出来：{type(error).__name__} {error}"
        bad = sum(self.errors.values())
        more = f"\n出错 {bad} 次：" + "；".join(f"{k} {n} 次" for k, n in self.errors.most_common(3)) if bad else ""
        stop = "\n连着出错太多，后面没再叫它。" if self.streak >= MAX_ERRORS else ""
        return f"## {self.watcher.name}\n{text}{more}{stop}\n写了 {self.rows} 行，自己用时 {self.seconds:.1f} 秒。"


class Shadow:
    """跟着一趟记录走到头。live 为真时跟着时钟走，否则尽快放完。"""

    def __init__(self, folder, watchers, out, view, *, pace=None, now=time.time, sleep=time.sleep, live=None):
        self.folder, self.view, self.live = Path(folder), view, live
        out = Path(out)
        if out.resolve().is_relative_to(self.folder.resolve()):
            raise ValueError("结果不能写进那一趟的文件夹")
        out.mkdir(parents=True, exist_ok=True)
        self.out, self.seats = out, [Seat(w, out) for w in watchers]
        self.pace, self.now, self.sleep = pace or Pace(), now, sleep
        self.start, self.tick, self.newest = started(self.folder), -1, 0.
        self.rows = self.frames = self.lagged = self.early = self.lost = self.odd = 0
        self.joined = self.ended = None

    def _deliver(self, row):
        frame, number = None, row.get("frame")
        if number is not None and any(s.wants for s in self.seats):
            if self.live and self.now() - self.start - row["t"] > FRAME_LAG_S:
                self.early += row["t"] < self.joined
                self.lagged += row["t"] >= self.joined
            else:
                try:
                    frame = read_frame(self.folder, number)
                except (OSError, cv2.error):
                    frame = None
                self.frames += frame is not None
                self.lost += frame is None
        for seat in self.seats:
            seat.feed(row, frame if seat.wants else None)

    def _clock(self, until):
        """到点就递一行 {"type": "tick"}，一秒一行：日志静默的时候也要有状态。"""
        while self.tick + 1 <= until:
            self.tick += 1
            self._deliver({"t": float(self.tick), "type": "tick"})
            self.pace.rest()

    def run(self, minutes=None, idle=IDLE_S, said=lambda text: None):
        tail = Tail(self.folder / "log.jsonl")
        try:
            rows = tail.read()
            self.newest = max((r["t"] for r in rows), default=0.)
            self.joined = self.now() - self.start
            if self.live is None:
                self.live = self.joined - self.newest < LIVE_S and not any(self._last(r) for r in rows)
            said(f"{'跟着正在飞的' if self.live else '快放'} {self.folder.name}，已有 {len(rows)} 行。")
            quiet = report = self.now()
            while True:
                for row in rows:
                    self._clock(row["t"] - 1e-9)
                    try:
                        self.view.take(row)
                    except Exception:           # 日志以后可能加新写法，读不懂的行只数一数
                        self.odd += 1
                    self._deliver(row)
                    self.rows += 1
                    self.newest = max(self.newest, row["t"])
                    self.ended = self.ended or self._last(row)
                    self.pace.rest()
                if rows:
                    quiet = self.now()
                if self.live and not self.ended:
                    self._clock(self.now() - self.start - LATE_S)
                for seat in self.seats:
                    seat.file.flush()
                if self.live and self.now() - report >= 60:
                    report = self.now()
                    said(f"跟到第 {self.newest / 60:.1f} 分钟，内存 {memory_mb():.0f} MB。")
                if why := self._stop(rows, quiet, minutes, idle):
                    if self.ended or not self.live:
                        self._clock(math.ceil(self.newest))     # 最后几行之后再出一份状态
                    return self._finish(why, tail.bad)
                self.sleep(POLL_S if self.live else 0)
                rows = tail.read()
        except KeyboardInterrupt:
            return self._finish("手动停下", tail.bad)
        finally:
            tail.close()
            for seat in self.seats:
                seat.file.close()

    @staticmethod
    def _last(row):
        return row.get("event") == "# 跑图总结"

    def _stop(self, rows, quiet, minutes, idle):
        if memory_mb() > MEMORY_MB:
            return f"内存超过 {MEMORY_MB} MB，自己停下"
        if minutes is not None and self.live and self.now() - self.start - self.joined >= minutes * 60:
            return f"到了设定的 {minutes:g} 分钟"
        if rows:
            return None
        if not self.live:
            return "放完了"
        if self.ended and self.now() - quiet >= 5:
            return "这一趟跑完了"
        return f"{idle:.0f} 秒没有新行，当作已经停了" if self.now() - quiet >= idle else None

    def _finish(self, why, bad):
        lines = [f"# 旁路小结 {self.folder.name}", "", f"{'跟着实飞' if self.live else '快放'}，{why}。"
                 f"读了 {self.rows} 行日志，走到第 {self.newest / 60:.1f} 分钟" + (f"，{bad} 行读不懂" if bad else "")
                 + (f"，{self.odd} 行长得和说好的不一样" if self.odd else "") + "。"]
        if any(s.wants for s in self.seats):
            lines.append(f"看了 {self.frames} 张画面；跟不上跳过 {self.lagged} 张，接上之前的 {self.early} 张没看，读不出 {self.lost} 张。")
        text = "\n".join(lines) + "\n\n" + "\n\n".join(s.report() for s in self.seats) + "\n"
        (self.out / "小结.md").write_text(text, encoding="utf-8", newline="\n")
        return text


def find_run(name, root=RUNS):
    if name:
        folder = Path(name) if Path(name).is_dir() else root / name
        if not (folder / "log.jsonl").is_file():
            raise SystemExit(f"没有这一趟的记录：{folder}")
        return folder
    runs = sorted(p for p in root.iterdir() if (p / "log.jsonl").is_file()) if root.is_dir() else []
    if not runs:
        raise SystemExit("还没有跑图记录。")
    return runs[-1]


def main(argv=None):
    parser = argparse.ArgumentParser(description="旁路实测：跟着一趟跑图记录边写边看，不打断实飞。")
    parser.add_argument("run", nargs="?", help="趟名或文件夹，不写就看最新一趟")
    parser.add_argument("--minutes", type=float, help="跟着实飞时最多跟几分钟")
    parser.add_argument("--only", help="只要这几个旁观者，用逗号隔开")
    parser.add_argument("--idle", type=float, default=IDLE_S, help="多少秒没有新行就停")
    parser.add_argument("--out", type=Path, default=OUT, help="结果放哪")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cv2.setNumThreads(1)
    began, pace = time.monotonic(), Pace()
    folder = find_run(args.run)
    view = RunView(started(folder))
    watchers, notes = make_watchers(view, args.only and set(args.only.split(",")))
    for note in notes:
        print(note)
    text = Shadow(folder, watchers, args.out / folder.name, view, pace=pace).run(
        args.minutes, args.idle, lambda words: print(words, flush=True))
    wall, cpu = time.monotonic() - began, time.process_time()       # 载入库用掉的也算进去
    cost = f"\n用时 {wall:.0f} 秒，处理器 {cpu:.1f} 秒（平均占一个核的 {cpu / max(wall, .1):.1%}），内存最高 {memory_mb(peak=True):.0f} MB。"
    with (args.out / folder.name / "小结.md").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(cost.lstrip("\n") + "\n")
    print(text + cost)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
