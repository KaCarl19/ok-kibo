"""41 秒发布视频·大地图版（B站审核把自动跑图归为第三方辅助，2026-12-10 退回后改版）。
只介绍只读截屏的内置大地图，不出现自动跑图 / 无人操作 / AI 操控的画面和文字。只用 ffmpeg。

用法：.venv/Scripts/python.exe tools/video/launch_map.py [输出路径]
素材与音乐都在 user_data/（本地，不提交）。字幕避开「飞/空中/飞行」与绝对化用语。
"""
import subprocess
import sys

# 原始 mkv 是录屏编码，GOP 很长，直接 -ss 会解出残影；先转 1080p、GOP 30 的代理（user_data/video/proxy/p_NNN.mp4）
RAW = "user_data/video/proxy/p_{}.mp4"  # p_map = ok-kibo 大地图区域裁切（不含任务栏）
MUSIC = "user_data/video/music/bgm_cinderella_41s.wav"
FONT = "C\\:/Windows/Fonts/msyhbd.ttc"
FONT_L = "C\\:/Windows/Fonts/msyh.ttc"
BAR = 1.672
BARS = [round(5.275 + BAR * k, 3) for k in range(-2, 21)]  # 1.931 … 38.715
END = 41.0

# (段号, 素材秒)
TITLE = [("000", 75)]
FEATURES = [("map", 20), ("map", 100), ("map", 174), ("map", 240), ("map", 300)]
MONTAGE = [("000", 150), ("map", 60), ("000", 240), ("001", 15), ("map", 130),
           ("001", 180), ("002", 30), ("map", 210), ("002", 195), ("000", 270)]
BREAK = [("001", 255)]
DATA = [("map", 270), ("001", 45), ("map", 320), ("002", 270)]
ENDING = [("000", 255)]

FEATURE_TEXT = [("实时定位", "读取游戏截屏识别位置，不碰键鼠"),
                ("奇波群落和点位", "素素地图点位，分类显示"),
                ("发现特殊奇波", "异色 / 闪光弹出提醒，并在地图上标记"),
                ("记录找过的范围", "哪里已经看过，一眼就知道"),
                ("两张地图自动切换", "新芽山谷 · 弗利斯城邦")]
DATA_TEXT = [("2 张地图", "新芽山谷 · 弗利斯城邦"), ("只读截屏", "不改游戏 · 不读内存 · 不碰键鼠"),
             ("实时定位", "跟着你在地图上移动"), ("免费开源", "代码公开在 GitHub")]


def timeline():
    shots = []
    t = 0.0
    bars = iter(BARS[0:] + [END])
    edges = [0.0] + BARS + [END]
    groups = [(TITLE, 2), (FEATURES, 1), (MONTAGE, 1), (BREAK, 1), (DATA, 1), (ENDING, None)]
    i = 0
    for clips, span in groups:
        for seg, src in clips:
            start = edges[i]
            if span is None:
                i = len(edges) - 1
            else:
                i += span
            shots.append((seg, src, start, edges[i]))
    return shots


def esc(text):
    return text.replace(":", "\\:").replace("'", "\\'")


def text(body, size, x, y, a, b, font=FONT, color="white", fade=0.25):
    alpha = (f"if(lt(t,{a}+{fade}),(t-{a})/{fade},if(gt(t,{b}-{fade}),({b}-t)/{fade},1))")
    return (f"drawtext=fontfile='{font}':text='{esc(body)}':fontsize={size}:fontcolor={color}"
            f":x={x}:y={y}:shadowcolor=black@0.7:shadowx=3:shadowy=3"
            f":alpha='{alpha}':enable='between(t,{a},{b})'")


def build(out):
    shots = timeline()
    args = ["ffmpeg", "-v", "error", "-y"]
    for seg, src, a, b in shots:
        args += ["-ss", str(src), "-t", f"{b - a:.3f}", "-i", RAW.format(seg)]
    args += ["-i", MUSIC]
    parts = []
    for k, (seg, _, a, b) in enumerate(shots):
        uid = "" if seg == "map" else ",delogo=x=36:y=1052:w=262:h=26"
        parts.append(f"[{k}:v]fps=60,setpts=PTS-STARTPTS,"
                     f"trim=duration={b - a:.3f}{uid},setsar=1[v{k}]")
    chain = "".join(f"[v{k}]" for k in range(len(shots)))
    parts.append(f"{chain}concat=n={len(shots)}:v=1:a=0[base]")

    e = BARS
    over = []
    # 标题
    over.append("eq=brightness=-0.12:saturation=1.05:enable='lt(t,3.603)'")
    over.append(text("ok-kibo", 168, "(w-text_w)/2", "(h-text_h)/2-60", 0.25, 3.55, fade=0.2))
    over.append(text("蓝色星原：旅谣 · 实时定位大地图", 54, "(w-text_w)/2", "(h)/2+70", e[0], 3.55, font=FONT_L))
    # 功能
    for k, (big, small) in enumerate(FEATURE_TEXT):
        a, b = e[1 + k], e[2 + k]
        over.append(f"drawbox=x=0:y=ih-300:w=iw:h=300:color=black@0.45:t=fill:enable='between(t,{a},{b})'")
        over.append(text(big, 92, 110, "h-250", a, b))
        over.append(text(small, 44, 114, "h-135", a, b, font=FONT_L, color="0xE8F4FF"))
    # 实机段角标
    m0, m1 = e[6], e[16]
    over.append(text("实机画面 · 2560×1440", 34, "w-text_w-40", 36, m0, m1, font=FONT_L))
    over.append(text("游戏里走到哪，地图就跟到哪", 58, "(w-text_w)/2", "h-170", m0 + 0.3, e[9]))
    # 过渡
    b0, b1 = e[16], e[17]
    over.append(f"eq=brightness=-0.25:enable='between(t,{b0},{b1})'")
    over.append(text("专门为找奇波做的地图", 70, "(w-text_w)/2", "(h-text_h)/2", b0, b1))
    # 数据
    for k, (num, label) in enumerate(DATA_TEXT):
        a, b = e[17 + k], e[18 + k]
        over.append(f"eq=brightness=-0.2:enable='between(t,{a},{b})'")
        over.append(text(num, 150, "(w-text_w)/2", "(h-text_h)/2-70", a, b))
        over.append(text(label, 56, "(w-text_w)/2", "(h)/2+70", a, b, font=FONT_L, color="0xE8F4FF"))
    # 片尾
    f0 = e[21]
    over.append(f"eq=brightness=-0.25:enable='gte(t,{f0})'")
    over.append(text("ok-kibo 1.0 现已发布", 110, "(w-text_w)/2", "(h-text_h)/2-110", f0, END, fade=0.3))
    over.append(text("免费 · 开源 · 基于 ok-script", 52, "(w-text_w)/2", "(h)/2+10", f0 + 0.3, END, font=FONT_L))
    over.append(text("github.com/KaCarl19/ok-kibo  ·  下载见简介", 46, "(w-text_w)/2", "(h)/2+90",
                     f0 + 0.6, END, font=FONT_L, color="0xE8F4FF"))
    over.append(f"fade=t=out:st={END - 1.2}:d=1.2")
    parts.append("[base]" + ",".join(over) + "[vout]")
    n = len(shots)
    parts.append(f"[{n}:a]atrim=0:{END},asetpts=PTS-STARTPTS[aout]")
    args += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
             "-c:v", "h264_nvenc", "-preset", "p6", "-rc", "vbr", "-cq", "18", "-b:v", "0",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k", "-t", str(END),
             "-movflags", "+faststart", out]
    subprocess.run(args, check=True)


if __name__ == "__main__":
    for s in timeline():
        print(s)
    build(sys.argv[1] if len(sys.argv) > 1 else "user_data/video/launch_map.mp4")
