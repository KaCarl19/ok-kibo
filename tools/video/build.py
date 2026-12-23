"""用本地 EDL 制作 1080p60 宣传片。用法见 --help。"""
import argparse
from bisect import bisect_right
from contextlib import ExitStack
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave

import cv2
import numpy as np
from PIL import Image, ImageDraw

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video import edl
from tools.video.hud import AMBER, DIM, INK, MINT, PAPER, Telemetry, clock, label, render_hud

W, H, FPS = edl.WIDTH, edl.HEIGHT, edl.FPS
FFMPEG = Path(r"ffmpeg.exe")
FLAGS = 0x08000000 | subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
HOLD = 1.6


def cover_uid(rgb):
    h, w = rgb.shape[:2]
    rgb[int(.85*h):, :math.ceil(.36*w)] = (16, 28, 37)
    return rgb


def read_rgb(path):
    bgr = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("素材图片无法解码")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


class Source:
    def __init__(self, spec, base, stack):
        self.spec = spec
        kind = spec["kind"]
        path = edl.asset(base, spec["path"], kind)
        self.capture = None
        self.index = -1
        if kind == "clip":
            cap = self.capture = cv2.VideoCapture(str(path))
            stack.callback(cap.release)
            self.fps = cap.get(cv2.CAP_PROP_FPS)
            self.length = round(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if not cap.isOpened() or not self.fps or spec["out"] > self.length / self.fps + 1e-6:
                raise ValueError("视频不可读，或选段超出时长")
        else:
            self.rgb = read_rgb(path)
            if kind == "image":
                cover_uid(self.rgb)

    def at(self, frac):
        if self.capture is not None:
            seconds = self.spec["in"] + frac*(self.spec["out"]-self.spec["in"])
            index = min(self.length-1, int(seconds*self.fps))
            if index != self.index:
                if index != self.index+1:
                    self.capture.set(cv2.CAP_PROP_POS_FRAMES, index)
                ok, frame = self.capture.read()
                if not ok:
                    raise ValueError("源视频选段解码失败")
                self.index = index
                self.rgb = cover_uid(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        return self.rgb


def fit(rgb, width, height, zoom=1):
    h, w = rgb.shape[:2]
    scale = max(width/w, height/h)*zoom
    rw, rh = min(w, max(1, round(width/scale))), min(h, max(1, round(height/scale)))
    x, y = (w-rw)//2, (h-rh)//2
    return cv2.resize(rgb[y:y+rh, x:x+rw], (width, height), interpolation=cv2.INTER_LINEAR)


class EventClock:
    """发现镜头内为每个真实事件预留定格，其余时间线性重映射。"""
    def __init__(self, start, end, duration, events):
        self.start, self.end = start, end
        events = [t for t in events if start <= t < end]
        remaining = duration - HOLD*len(events)
        if remaining <= 0:
            raise ValueError("镜头太短，无法容纳发现事件定格")
        self.rate = (end-start)/remaining
        self.holds = [((t-start)/self.rate + i*HOLD, t) for i, t in enumerate(events)]

    def sample(self, seconds):
        passed = 0
        for cue, t in self.holds:
            if seconds < cue:
                break
            if seconds < cue+HOLD:
                return t, (seconds-cue)/HOLD
            passed += 1
        return self.start + (seconds-passed*HOLD)*self.rate, None


def chrome(scene, index):
    layout = scene["layout"]
    im = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 80), fill=INK)
    d.rectangle((57, 25, 66, 52), fill=MINT)
    label(d, (81, 25), "OK-KIBO", 26, PAPER, True)
    label(d, (260, 31), "蓝色星原：旅谣", 19, DIM)
    label(d, (1595, 28), f"飞行档案     /     {index:02d}", 22, MINT, True)
    title, caption = scene["title"], scene["caption"]
    if layout in ("title", "safety", "end", "map"):
        edge = {"title": 1035, "safety": 1230, "end": 1125, "map": 688}[layout]
        d.rectangle((0, 81, edge, H), fill=(12, 25, 34, 243))
        d.rectangle((62, 188, 151, 195), fill=MINT)
        label(d, (62, 222), {"title": "航线回放", "safety": "运行前须知",
                             "end": "项目与赞助", "map": "区域航迹"}[layout], 26, MINT, True)
        label(d, (57, 298), title, 82, PAPER, True, edge-115)
        label(d, (64, 416), caption, 31, DIM, False, edge-128)
        if layout == "title":
            label(d, (64, 664), "自动三维飞行跑图", 54, MINT, True)
            label(d, (64, 748), "特殊奇波记录", 54, PAPER, True)
        elif layout == "safety":
            for i, line in enumerate(edl.SAFETY):
                y = 595+128*i
                d.line((64, y-22, edge-62, y-22), fill="#516569", width=2)
                label(d, (64, y), line, 42, PAPER if i else AMBER, True, edge-128)
        elif layout == "end":
            for i, (name, link) in enumerate(edl.LINKS):
                y = 534+i*91
                label(d, (64, y), name, 24, MINT, True)
                label(d, (318, y), link, 29, PAPER, False, edge-370)
            label(d, (64, 866), edl.VOTE, 34, PAPER, True)
    else:
        d.rectangle((0, 848, W, H), fill=INK)
        d.rectangle((58, 891, 69, 957), fill=MINT)
        label(d, (91, 889), title, 54, PAPER, True, 1490)
        label(d, (94, 980), caption, 28, DIM, False, 1720)
        if layout == "split":
            d.rectangle((953, 81, 966, 847), fill=MINT)
            for x, name in ((62, "下探前画面"), (1002, "游戏画面对照")):
                d.rectangle((x, 800, x+218, 841), fill=INK)
                label(d, (x+12, 808), name, 21, PAPER, True)
    return im


def trajectory_draw(im, tel, start, t, duration):
    d = ImageDraw.Draw(im)
    x, y, side = 885, 100, 940
    def project(px, py):
        return round(x+px*side/8192), round(y+py*side/8192)
    tip = None
    for line in tel.lines(start, t, project):
        if len(line) > 1:
            d.line(line, fill=INK, width=7)
            d.line(line, fill=MINT, width=3)
        tip = line[-1]
    if tip:
        px, py = tip
        d.ellipse((px-7, py-7, px+7, py+7), fill=AMBER, outline=INK, width=2)
    label(d, (64, 578), clock(t), 77, PAPER, True)
    label(d, (68, 692), f"跑图计时    /    {duration:.0f} × 回放", 26, MINT)
    label(d, (68, 803), "轨迹取自成功定位的采样点", 24, DIM)


class SceneRender:
    def __init__(self, scene, index, duration, base, stack, get_telemetry):
        self.scene, self.duration = scene, duration
        self.source = Source(scene["source"], base, stack)
        self.right = Source(scene["right"], base, stack) if "right" in scene else None
        self.chrome = chrome(scene, index)
        spec = scene.get("telemetry")
        self.tel = None
        a, b, finds = 0, duration, []
        if spec:
            self.tel = get_telemetry(edl.asset(base, spec["path"], "telemetry"), spec["region"])
            a, b = spec["in"], spec["out"]
            if b > self.tel.end:
                raise ValueError("遥测选段超出记录")
            if "discovery" in scene["overlays"]:
                finds = self.tel.data["find"].times
                if not any(a <= t < b for t in finds):
                    raise ValueError("选段没有特殊奇波发现记录")
        self.timer = EventClock(a, b, duration, finds)
        self.back = None
        if scene["layout"] == "map":
            if not any(a <= t <= b for t in self.tel.fixes):
                raise ValueError("本区域选段内没有定位点")
            self.back = Image.new("RGB", (W, H), INK)
            self.back.paste(Image.fromarray(fit(self.source.at(0), 940, 940)), (885, 100))
            self.back.paste(self.chrome, mask=self.chrome.getchannel("A"))
        self.layer_key = self.overlay = None
        self.static = None

    def render(self, frame):
        scene, timer = self.scene, self.timer
        t, freeze = timer.sample(frame/FPS)
        frac = (t-timer.start)/(timer.end-timer.start)
        layout = scene["layout"]
        if layout == "map":
            # 底图不缩放移动；同一采样段只合成一次。
            key = (bisect_right(self.tel.fixes, t), int(t))
            if key != self.layer_key:
                im = self.back.copy()
                trajectory_draw(im, self.tel, timer.start, t, timer.rate)
                self.static, self.layer_key = np.asarray(im), key
            return self.static
        overlay_key = frame//6 if "hud" in scene["overlays"] else 0
        if freeze is not None:
            overlay_key = ("freeze", t)
        if self.layer_key != overlay_key:
            overlay = self.chrome.copy()
            if "hud" in scene["overlays"]:
                hud = Image.fromarray(render_hud(self.tel, t, timer.start,
                                                 discovery="discovery" in scene["overlays"]))
                overlay.alpha_composite(hud)
            self.overlay = overlay, overlay.getchannel("A")
            self.layer_key = overlay_key
        # 静态安全卡和链接保持可读；视频源仍逐帧解码。
        still_card = self.source.capture is None and layout in ("safety", "end") and "hud" not in scene["overlays"]
        if still_card and self.static is not None:
            return self.static
        rgb = self.source.at(frac)
        drift = 1 if self.source.capture is not None or still_card else 1 + .065*frac
        if freeze is not None:
            drift *= 1 + .17 * min(1, freeze*4)
        if layout == "split":
            im = Image.new("RGB", (W, H), INK)
            for x, img in ((0, rgb), (960, self.right.at(frac))):
                im.paste(Image.fromarray(fit(img, 960, 768, drift)), (x, 80))
        else:
            im = Image.fromarray(fit(rgb, W, H, drift))
        overlay, alpha = self.overlay
        im.paste(overlay, mask=alpha)
        result = np.asarray(im)
        if still_card:
            self.static = result
        return result


def transition(previous, current, index, mode):
    # 从上一镜最后一帧进入下一镜，不吞掉音乐节拍上的帧。
    length = 21 if mode == "crossfade" else 12
    if previous is None or mode == "cut" or index >= length:
        return current
    mix = (index+1)/length
    if mode == "crossfade":
        return cv2.addWeighted(previous, 1-mix, current, mix, 0)
    cut = round(W*(1-(1-mix)**2))
    return np.concatenate((previous[:, cut:], current[:, :cut]), axis=1)


def ff(args, **kwargs):
    return subprocess.run([str(FFMPEG), "-hide_banner", "-nostdin", *map(str, args)],
                          creationflags=FLAGS, check=True, **kwargs)


def mix_audio(music, pings, folder):
    with wave.open(str(music), "rb") as track:
        if track.getnframes() != track.getframerate()*120:
            raise ValueError("配乐必须精确为 120 秒")
    sr = 48000
    fx = np.zeros(sr*120, np.float32)
    t = np.arange(int(.6*sr))/sr
    ping = .23*np.sin(2*np.pi*(980*t+560*t*t))*np.exp(-8*t)*np.minimum(1, 100*t)
    for cue in pings:
        i = round(cue*sr)
        n = min(len(ping), len(fx)-i)
        fx[i:i+n] += ping[:n]
    with wave.open(str(folder/"fx.wav"), "wb") as out:
        out.setparams((1, 2, sr, 0, "NONE", "not compressed"))
        out.writeframes(np.rint(np.clip(fx, -1, 1)*32767).astype("<i2").tobytes())
    inputs = ["-i", music, "-i", folder/"fx.wav"]
    mix = "[1:a]pan=stereo|c0=c0|c1=c0[fx];[0:a][fx]amix=inputs=2:normalize=0,"
    target = "loudnorm=I=-14:TP=-1.5:LRA=11"
    scan = ff([*inputs, "-filter_complex", mix+target+":print_format=json", "-f", "null", "-"],
              stderr=subprocess.PIPE).stderr.decode("utf8", "replace")
    measured = json.loads(re.findall(r'\{\s*"input_i".*?\}', scan, re.S)[-1])
    params = ":".join(f"measured_{k}={measured['input_'+k]}" for k in ("i", "tp", "lra", "thresh"))
    ff(["-v", "error", *inputs, "-filter_complex", mix+target+":"+params+
        f":offset={measured['target_offset']}:linear=true", "-ar", sr, "-c:a", "aac", "-b:a", "192k", folder/"audio.m4a"])


def build(edit, output):
    started = time.perf_counter()
    output = output.resolve()
    if not output.is_relative_to(edl.VIDEO) or output.suffix.lower() != ".mp4":
        raise ValueError("输出应为 user_data/video/ 下的 MP4")
    plan = edl.load(edit)
    base = edit.resolve().parent
    for sc in plan["scenes"]:
        for key in ("source", "right"):
            if key in sc and edl.asset(base, sc[key]["path"], sc[key]["kind"]) == output:
                raise ValueError("输出不能覆盖输入素材")
    music = edl.asset(base, plan["music"], "music")
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(1)
    get_telemetry = lru_cache(maxsize=3)(Telemetry.read)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".assembly-") as tmp:
        folder = Path(tmp)
        args = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "rawvideo",
                "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-an",
                "-vf", "scale=out_color_matrix=bt709,format=yuv420p", "-filter_threads", "2",
                "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "18",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                str(folder/"video.mp4")]
        pings, previous, first = [], None, 0
        with subprocess.Popen(args, stdin=subprocess.PIPE, creationflags=FLAGS) as enc:
            try:
                for i, scene in enumerate(plan["scenes"], 1):
                    last = edl.frame_at(scene["end_beat"])
                    with ExitStack() as stack:
                        shot = SceneRender(scene, i, (last-first)/FPS, base, stack, get_telemetry)
                        pings.extend(first/FPS+cue for cue, _ in shot.timer.holds)
                        for j in range(last-first):
                            current = shot.render(j)
                            enc.stdin.write(memoryview(transition(previous, current, j, scene["transition"])))
                        previous = current
                    first = last
                    print(f"镜头 {i:02d} 完成    {first/FPS:.2f} s", flush=True)
            except BaseException:
                enc.kill()
                raise
            finally:
                enc.stdin.close()
            if enc.wait():
                raise RuntimeError("视频编码失败")
        mix_audio(music, pings, folder)
        ff(["-v", "error", "-i", folder/"video.mp4", "-i", folder/"audio.m4a",
            "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-map_metadata", "-1",
            "-movflags", "+faststart", folder/"final.mp4"])
        (folder/"final.mp4").replace(output)
    print(f"成片 120.00 s，渲染耗时 {time.perf_counter()-started:.1f} 秒", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edl", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.edl, args.output)
