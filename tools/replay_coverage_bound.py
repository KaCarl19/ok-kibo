"""只读回放同一批定位帧；参数为一个或多个 user_data/runs/<运行> 目录。"""
import json
import re
import sys
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo.coverage import Coverage, HeightBound
from src.kibo.route import flight_zone, flight_zones
from src.kibo.terrain import approved


class Segment:
    def __init__(self, label, targets, bound):
        self.label = label
        self.old, self.new = Coverage(targets), Coverage(targets)
        self.margin = Coverage(targets)
        self.flat = Coverage(targets)
        self.bound = bound
        self.count = Counter()
        self.key = self.anchor = None

    def event(self, row):
        message = row.get("event", "")
        if (row.get("calibration_event") == "landed" or row.get("probe_result") == "下探已触地"
                or message.startswith("传送至确认骑乘耗时")):
            self.anchor = row["t"]
            self.bound.invalidate()
            self.key = None
        if row.get("probe_result") and row["probe_result"] != "下探已触地":
            self.anchor = self.key = None
            # 中止/耗尽期间的定位、补爬时长无法从旧记录完整恢复。
            self.bound.invalidate()
        if "located" in row and not row["located"]:
            self.anchor = None
            self.bound.invalidate()
        if "ground_bound" in row:
            region = row["region"]
            if row.get("ground_start"):
                self.new.interrupt()
                self.flat.interrupt()
            self.new.observe_bound(row["t"], (row["x"], row["y"]), METERS_PER_PIXEL[region],
                                   0., None, region, approved(region), flight_zones(region))
            self.flat._observe(row["t"], (row["x"], row["y"]), METERS_PER_PIXEL[region], 0., 96, 5)

    def flight(self, r):
        region = r["region"]
        grid, labels = approved(region), flight_zones(region)
        if r["space"] or r["ctrl"]:
            # _tap 写入的是上一定位帧的副本，不能拿来延长停留。
            self.key = r
            return
        now, h = r["t"], r["height"]
        xy = (r["x"], r["y"]) if r["located_fix"] else None
        scale = METERS_PER_PIXEL[region]
        z = flight_zone(labels, *xy) if xy else 0
        self.old.observe(now, xy, scale, h if r["height_trusted"] else None)
        self.margin._observe(now, xy, scale, h if r["height_trusted"] else None, 96, 5)
        if "height_bound" in r:
            value = r["height_bound"]
        else:
            if self.anchor is not None and xy and h is not None:
                # 真触地/传送后的首个积分样本包含起飞的双击或召唤偏移。
                self.bound.land(self.anchor, region, xy, z)
                self.bound.integrate(h / 8., 8., 8.)
            elif self.key and self.bound.height is not None and h is not None and xy:
                # 两有效样本间的高度变化，剔除旧控制器每层 3 米的地形修正。
                old = self.key
                if old["height"] is not None:
                    delta = h - old["height"]
                    a, b = old["terrain_level"], r["terrain_level"]
                    if grid and a != 255 and b != 255:
                        delta += 3 * (b-a)
                    if old["space"]:
                        self.bound.integrate(max(0., delta)/8., 8., 8., old["w"])
                    elif not old["w"]:
                        self.bound.integrate(min(0., delta)/8., 8., 8.)
            if not xy or h is None:
                self.bound.invalidate()
            value = self.bound.advance(now, region, xy, scale, z)
        self.count["定位"] += bool(xy)
        self.count["上界有效"] += value is not None
        self.flat._observe(now, xy, scale, value, 96, 5)
        self.new.observe_bound(now, xy, scale, value, h, region, grid, labels)
        self.anchor = self.key = None


def replay(folder):
    payload = json.loads((folder / "coverage.json").read_text(encoding="utf8"))
    targets = {reg: [SimpleNamespace(**r) for r in book["targets"]] for reg, book in payload.items()}
    segments = []
    active = None
    bound = HeightBound()
    with (folder / "log.jsonl").open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < end:
            line = stream.readline(end-stream.tell())
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            msg = row.get("event", "")
            match = re.match(r"(新芽山谷|弗利斯城邦) 第 (\d+/\d+) 段：", msg)
            if match:
                region = "xysg" if match[1] == "新芽山谷" else "fls"
                active = Segment((region, match[2]), targets[region], bound) if region in targets else None
                if active:
                    segments.append(active)
            if active:
                active.event(row)
                if "height_trusted" in row and row["region"] == active.label[0]:
                    active.flight(row)
    return [s for s in segments if s.old.previous is not None]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+", metavar="录像目录")
    print("运行 区域 段 旧规则 新规则 仅收紧半径 使用坐骑上界 上界有效帧 有效定位帧")
    for folder in parser.parse_args().folders:
        for seg in replay(folder):
            print(folder.name, *seg.label, len(seg.old.scanned), len(seg.new.scanned),
                  len(seg.margin.scanned), len(seg.flat.scanned), seg.count["上界有效"], seg.count["定位"])
