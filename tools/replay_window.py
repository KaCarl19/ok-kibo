"""从指定的本机跑图目录重放一段停滞。例：python tools/replay_window.py <目录> fls 2 63 65
按日志索引原地切片，不输出坐标、路径、原文或图像。点号从 1 开始，多次经过分开报。
灰度 JPEG 缺原始角色遮罩、导航朝向门槛及完整时间轴，WallSense 只作旁证。
"""
import argparse
import collections
import json
import math
from pathlib import Path
import re
import struct
import sys

import cv2
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.wall_sense import WallSense


HEADER = struct.Struct("<d4fBBI")
EVENTS = ("定位结果卡住", "重启定位", "定位输出冻结", "被地形困住", "判定顶住", "侧绕", "抬升")


def windows(path, region, segment, start, end):
    """遇其他区段、无效目标、倒序、截断或长空白断开，不能把缺失当成连续停滞。"""
    group = []
    active = False
    with path.open("rb") as stream:
        limit = path.stat().st_size
        while stream.tell() < limit:
            line = stream.readline(limit-stream.tell())
            try:
                row = json.loads(line.decode("utf-8-sig"))
            except ValueError:
                row = None
            valid = (isinstance(row, dict) and type(row.get("t")) in (int, float)
                     and math.isfinite(row["t"]) and row["t"] >= 0)
            if not valid or group and not 0 <= row["t"] - group[-1]["t"] <= 15:
                if group:
                    yield group
                group = []
                active = False
                if not valid:
                    continue
            if "seg" in row:
                match = re.search(r"第\s*(\d+)/\d+\s*段", str(row["seg"]))
                active = (row.get("region") == region and match and int(match[1]) == segment
                          and type(row.get("target")) is int and start <= row["target"] + 1 <= end)
            elif row.get("region") not in (None, region):
                active = False
            if active:
                group.append(row)
            elif group:
                yield group
                group = []
    if group:
        yield group


def motion(path, begin, end):
    if not path.is_file():
        return None
    sense = WallSense()
    frames = errors = signals = stale = changes = pairs = 0
    prev = None
    with path.open("rb") as stream:
        limit = path.stat().st_size
        while stream.tell() < limit:
            encoded = stream.read(HEADER.size)
            if len(encoded) != HEADER.size:
                errors += 1
                break
            t, x, y, scale, heading, mounted, w, size = HEADER.unpack(encoded)
            if not math.isfinite(t) or not 0 < size <= min(2_000_000, limit-stream.tell()):
                errors += 1
                break
            if t > end:
                break
            if t < begin:
                stream.seek(size, 1)
                continue
            image = cv2.imdecode(np.frombuffer(stream.read(size), np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape != (90, 160):
                errors += 1
                prev = None
                sense.reset()
                continue
            frames += 1
            if not (w and mounted and scale > 0 and all(map(math.isfinite, (x, y, heading, scale)))):
                prev = None
                sense.reset()
                continue
            if prev is not None:
                dt = t-prev[0]
                if .08 <= dt <= 2.5:
                    pairs += 1
                    if math.hypot(x-prev[1], y-prev[2])*scale/dt <= 1.8:
                        stale += 1
                        # 画面变化可能来自转镜、粒子或角色动画，不作为有效前进证明。
                        delta = cv2.absdiff(image, prev[3])
                        changes += int(delta[8:42, 42:118].mean() >= 4)
                else:
                    sense.reset()
            signals += int(sense.update(image, t, x, y, scale, heading) is True)
            prev = t, x, y, image
    return {"有效帧": frames, "坏包": errors, "可比对": pairs, "坐标慢": stale if pairs else None,
            "慢且画面变化": changes if pairs else None, "墙体算法信号": signals if pairs else None}


def analyze(folder, region, segment, start, end):
    for rows in windows(folder / "log.jsonl", region, segment, start, end):
        flight = [r for r in rows if type(r.get("located_fix")) is bool]
        begin, finish = rows[0]["t"], rows[-1]["t"]
        events = collections.Counter(k for r in rows if isinstance(r.get("event"), str)
                                     for k in EVENTS if k in r["event"])
        yield {"观察秒": round(finish-begin, 2),
               "控制跨度秒": round(flight[-1]["t"]-flight[0]["t"], 2) if len(flight)>1 else None,
               "控制拍": len(flight),
               "定位不可用": sum(not r["located_fix"] for r in flight) if flight else None,
               "位置缺失": sum(r.get("position_present") is False for r in flight)
                        if any("position_present" in r for r in flight) else None,
               "事件": dict(events), "画面对照": motion(folder / "wall.bin", begin, finish)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("region", choices=("xysg", "fls"))
    for key in ("segment", "start", "end"):
        parser.add_argument(key, type=int)
    args = parser.parse_args()
    if not (args.folder / "log.jsonl").is_file() or args.segment < 1 or not 1 <= args.start <= args.end:
        parser.error("请核对跑图目录、段号和点号")
    result = list(analyze(**vars(args)))
    if not result:
        parser.error("未找到对应的回放片段")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
