"""从 RunRecorder 的 flight 和 event 记录生成透明 RGBA 飞行仪表。仅本地读取。"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .edl import HEIGHT, WIDTH

INK = "#101c25"
PAPER = "#f1f4e9"
MINT = "#9effcc"
AMBER = "#ffbb67"
DIM = "#acbfc0"
FIND = re.compile(r"发现特殊奇波\s*@\s*[(（]\s*(-?[\d.]+)\s*[,，]\s*(-?[\d.]+)\s*[)）]")
TOUCH = re.compile(r"触地实测约?\s*([\d.]+)\s*米")


@lru_cache(maxsize=80)
def font(size, bold=False):
    return ImageFont.truetype(str(Path("C:/Windows/Fonts") /
                                  ("msyhbd.ttc" if bold else "msyh.ttc")), size)


def label(draw, xy, value, size, color=PAPER, bold=False, max_width=None):
    face = font(size, bold)
    while max_width and face.getlength(value) > max_width and size > 10:
        size -= 1
        face = font(size, bold)
    draw.text(xy, value, font=face, fill=color, anchor="lt")


def clock(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


class Series:
    def __init__(self):
        self.times, self.values = [], []

    def add(self, t, v):
        self.times.append(t)
        self.values.append(v)

    def latest(self, t, age=math.inf):
        i = bisect_right(self.times, t) - 1
        if i >= 0 and t - self.times[i] <= age:
            return self.values[i]
        return None


class Telemetry:
    def __init__(self, rows, region):
        self.data = defaultdict(Series)
        self.track, self.fixes, self.breaks = [], [], []
        self.region = region
        self.end = 0
        connected = False
        current_region = None
        for row in sorted(rows, key=lambda r: r["t"]):
            t = row["t"]
            self.end = t
            if row.get("region"):
                current_region = row["region"]
            if current_region != region:
                connected = False
                continue
            if "located_fix" in row or "located" in row:
                valid = row.get("located_fix", row.get("located"))
                if valid and all(isinstance(row.get(k), (int, float)) for k in ("x", "y")):
                    xy = row["x"], row["y"]
                    cut = (not connected or t-self.fixes[-1] > 10 or math.dist(xy, self.track[-1]) > 320)
                    self.fixes.append(t)
                    self.track.append(xy)
                    self.breaks.append(cut)
                    connected = True
                else:
                    connected = False
            if row.get("type") == "flight":
                for key in ("height", "visual_height", "visual_horizon", "horizon"):
                    if key in row:
                        self.data[key].add(t, row[key])
            event = row.get("event", "")
            if m := TOUCH.search(event):
                self.data["touch"].add(t, f"触地实测 {float(m[1]):.0f} 米")
            if "前方地形上升" in event:
                self.data["terrain"].add(t, "前方地形上升，调整巡航高度")
            if m := FIND.search(event):
                self.data["find"].add(t, (float(m[1]), float(m[2])))

    @classmethod
    def read(cls, path, region):
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(0)
            rows = []
            while stream.tell() < size:
                line = stream.readline(size - stream.tell())
                if line.endswith(b"\n"):
                    rows.append(json.loads(line))
                elif line.strip().endswith(b"}"):
                    rows.append(json.loads(line))
        return cls(rows, region)

    def lines(self, start, t, project):
        lo, hi = bisect_left(self.fixes, start), bisect_right(self.fixes, t)
        line = []
        for i in range(lo, hi):
            if self.breaks[i] and line:
                yield line
                line = []
            point = project(*self.track[i])
            if not line or line[-1] != point:
                line.append(point)
        if line:
            yield line


def render_hud(telemetry, t, start=0, *, discovery=False):
    """输出当前日志秒数的 1920×1080 uint8 RGBA，轨迹只画 [start, t]。"""
    layer = Image.new("RGBA", (WIDTH, HEIGHT))
    d = ImageDraw.Draw(layer)
    series = telemetry.data
    estimated = series["height"].latest(t, 12)
    visual = series["visual_height"].latest(t, 15)
    horizon = series["visual_horizon"].latest(t, 8)
    if horizon is None:
        horizon = series["horizon"].latest(t, 8)
    d.rectangle((56, 118, 495, 289), fill=INK)
    d.rectangle((56, 118, 62, 289), fill=MINT)
    label(d, (82, 139), "高度遥测     /     AGL", 20, MINT, True)
    for x, key, value in ((82, "估算", estimated), (289, "视觉", visual)):
        label(d, (x, 191), "—" if value is None else f"{value:.0f}", 45, PAPER, True)
        label(d, (x, 255), key + "  /  米", 18, DIM)
    # 横梯仅表示画面地平线偏移；日志没有角度标定。
    y = 530 if horizon is None else round(530 + (horizon - .45) * 270)
    for delta in (-80, -40, 0, 40, 80):
        span = 70 if delta == 0 else 44
        for sign in (-1, 1):
            a, b = 960 + sign * 14, 960 + sign * span
            d.line((a, y+delta, b, y+delta), fill=INK, width=4)
            d.line((a, y+delta, b, y+delta), fill=MINT, width=2)
    if estimated is not None:
        for n in range(max(0, int(estimated)-30), int(estimated)+31):
            if n % 5:
                continue
            yy = round(510 - (n-estimated)*4)
            d.line((1440, yy, 1466 if n % 10 == 0 else 1454, yy), fill=MINT, width=3)
            if n % 10 == 0:
                d.text((1472, yy), str(n), anchor="lm", font=font(17, True),
                       fill=PAPER, stroke_width=2, stroke_fill=INK)
    x, y = 1590, 128
    d.rectangle((x, y, x+270, y+269), fill=INK)
    for k in range(1, 5):
        d.line((x+54*k, y, x+54*k, y+269), fill="#30434a")
        d.line((x, y+54*k, x+270, y+54*k), fill="#30434a")
    fix = bisect_right(telemetry.fixes, t)-1
    recent = fix >= 0 and t-telemetry.fixes[fix] < 10
    found = series["find"].latest(t, 3) if discovery else None
    if recent or found:
        cx, cy = found or telemetry.track[fix]
        # 局部坐标绘制后裁切，远处的轨迹不会穿过其他仪表。
        mini = layer.crop((x, y, x+270, y+270))
        md = ImageDraw.Draw(mini)
        def project(px, py):
            return round(135+(px-cx)*.45), round(135+(py-cy)*.45)
        for line in telemetry.lines(max(start, t-120), t, project):
            if len(line) > 1:
                md.line(line, fill=MINT, width=3)
        if recent:
            px, py = project(*telemetry.track[fix])
            md.ellipse((px-4, py-4, px+4, py+4), fill=PAPER)
        if found:
            md.ellipse((122, 122, 148, 148), outline=AMBER, width=4)
        layer.paste(mini, (x, y))
    d.rectangle((x, y+270, x+270, y+332), fill=INK)
    label(d, (x+14, y+284), f"{clock(t)}   /   记录 {bisect_right(series['find'].times,t):02d}", 23, MINT, True)
    alert = series["touch"].latest(t, 4) or series["terrain"].latest(t, 4)
    if found:
        alert = f"发现特殊奇波 @ ({found[0]:.0f}, {found[1]:.0f})"
    if alert:
        d.rectangle((56, 720, 730, 788), fill=INK)
        d.rectangle((56, 720, 63, 788), fill=AMBER)
        label(d, (81, 741), alert, 26, AMBER, True)
    return np.asarray(layer)
