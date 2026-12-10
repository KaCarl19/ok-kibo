"""ok-kibo 1.0 使用教程视频：现有实机素材 + 子会话里截的软件界面 + 文字说明。只用 ffmpeg + Pillow。

用法：.venv/Scripts/python.exe tools/video/tutorial.py [输出路径]
素材都在 user_data/video/（本地，不提交）：
  proxy/p_000.mp4 等（游戏实机 1080p 代理）、proxy/p_sbs.mp4（游戏 + 大地图画中画）、proxy/p_ui.mp4（ok-kibo 窗口录屏）、
  tutorial/*.png（tools/video/tut_ui.py 在子会话里截的界面）、tutorial/release.jpg（发布页截图）。
字幕避开「飞/空中/飞行」与绝对化用语；游戏画面打码 UID。
"""
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1920, 1080
V = "user_data/video"
TUT = f"{V}/tutorial"
TMP = f"{V}/tut_build"
OUT = sys.argv[1] if len(sys.argv) > 1 else f"{V}/tutorial.mp4"
FB = "C:/Windows/Fonts/msyhbd.ttc"
FR = "C:/Windows/Fonts/msyh.ttc"
BG = (20, 22, 28)
CARD = (30, 33, 42)
ACCENT = (240, 170, 70)
WHITE = (245, 245, 248)
GREY = (175, 180, 192)
UID = "delogo=x=36:y=1052:w=262:h=26"
os.makedirs(TMP, exist_ok=True)


def font(size, bold=False):
    return ImageFont.truetype(FB if bold else FR, size)


def canvas(opaque=True):
    return Image.new("RGBA", (W, H), BG + (255,) if opaque else (0, 0, 0, 0))


def header(im, step, title, total=None):
    d = ImageDraw.Draw(im)
    if step is not None:
        d.rounded_rectangle((80, 56, 80 + 64, 56 + 64), 14, fill=ACCENT)
        d.text((112, 88), str(step), font=font(40, True), fill=BG, anchor="mm")
    x = 168 if step is not None else 80
    d.text((x, 88), title, font=font(52, True), fill=WHITE, anchor="lm")


def paste(im, path, box, crop=None, radius=14):
    """把截图按 box=(x,y,w,h) 等比放进去，返回 (缩放, 左上角) 方便画高亮。"""
    src = Image.open(path).convert("RGBA")
    if crop:
        src = src.crop(crop)
    x, y, w, h = box
    s = min(w / src.width, h / src.height)
    src = src.resize((round(src.width * s), round(src.height * s)), Image.LANCZOS)
    ox, oy = x + (w - src.width) // 2, y + (h - src.height) // 2
    shadow = Image.new("RGBA", (src.width + 40, src.height + 40), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((20, 20, src.width + 20, src.height + 20), radius, fill=(0, 0, 0, 160))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)), (ox - 20, oy - 14))
    mask = Image.new("L", src.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, src.width - 1, src.height - 1), radius, fill=255)
    im.paste(src, (ox, oy), mask)
    return s, ox, oy, crop[:2] if crop else (0, 0)


def mark(im, geo, rect, label=None, side="right"):
    """在截图坐标 rect=(x0,y0,x1,y1) 处画高亮框和编号标签。"""
    s, ox, oy, (cx, cy) = geo
    x0, y0, x1, y1 = rect
    r = (ox + (x0 - cx) * s - 6, oy + (y0 - cy) * s - 6, ox + (x1 - cx) * s + 6, oy + (y1 - cy) * s + 6)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(r, 10, outline=ACCENT, width=5)
    if label:
        f = font(30, True)
        tw = d.textlength(label, font=f)
        if side == "right":
            bx, by = r[2] + 14, (r[1] + r[3]) / 2 - 24
        elif side == "below":
            bx, by = r[0], r[3] + 10
        else:
            bx, by = r[0], r[1] - 58
        d.rounded_rectangle((bx, by, bx + tw + 28, by + 48), 10, fill=ACCENT)
        d.text((bx + 14, by + 24), label, font=f, fill=BG, anchor="lm")


def bullets(im, items, x, y, width, size=34, gap=26, num=True):
    d = ImageDraw.Draw(im)
    f, fs = font(size, True), font(size - 8)
    for i, it in enumerate(items):
        head, sub = it if isinstance(it, tuple) else (it, None)
        if num:
            d.ellipse((x, y + 2, x + 44, y + 46), fill=ACCENT)
            d.text((x + 22, y + 24), str(i + 1), font=font(26, True), fill=BG, anchor="mm")
        tx = x + (64 if num else 0)
        y = wrap(d, head, tx, y, width - (tx - x), f, WHITE, size + 14)
        if sub:
            y = wrap(d, sub, tx, y + 4, width - (tx - x), fs, GREY, size + 4)
        y += gap
    return y


def wrap(d, text, x, y, width, f, fill, lh):
    line = ""
    for ch in text:
        if d.textlength(line + ch, font=f) > width:
            d.text((x, y), line, font=f, fill=fill)
            y += lh
            line = ch
        else:
            line += ch
    if line:
        d.text((x, y), line, font=f, fill=fill)
        y += lh
    return y


def caption_bar(im, title, sub=None):
    """视频场景底部的半透明字幕条。"""
    d = ImageDraw.Draw(im)
    top = H - (230 if sub else 170)
    band = Image.new("RGBA", (W, H - top), (10, 12, 16, 200))
    im.alpha_composite(band, (0, top))
    d.text((80, top + 40), title, font=font(54, True), fill=WHITE)
    if sub:
        d.text((80, top + 130), sub, font=font(34), fill=GREY)


def step_tag(im, step, title):
    d = ImageDraw.Draw(im)
    tw = d.textlength(title, font=font(36, True))
    d.rounded_rectangle((60, 50, 60 + 92 + tw, 120), 14, fill=(10, 12, 16, 210))
    d.rounded_rectangle((70, 60, 120, 110), 10, fill=ACCENT)
    d.text((95, 85), str(step), font=font(32, True), fill=BG, anchor="mm")
    d.text((136, 85), title, font=font(36, True), fill=WHITE, anchor="lm")


# ---------------------------------------------------------------- 场景
SCENES = []


def scene(dur, png, video=None, dim=0.0, uid=True):
    SCENES.append(dict(dur=dur, png=png, video=video, dim=dim, uid=uid))


def build_scenes():
    n = 0

    def save(im):
        nonlocal n
        n += 1
        p = f"{TMP}/s{n:02d}.png"
        im.save(p)
        return p

    # 0 片头
    im = canvas(False)
    d = ImageDraw.Draw(im)
    d.text((W / 2, 430), "ok-kibo 1.0 使用教程", font=font(96, True), fill=WHITE, anchor="mm",
           stroke_width=3, stroke_fill=(0, 0, 0))
    d.text((W / 2, 540), "蓝色星原：旅谣 · 自动跑图，记录特殊奇波", font=font(44), fill=WHITE, anchor="mm",
           stroke_width=2, stroke_fill=(0, 0, 0))
    d.text((W / 2, 610), "下载 → 准备 → 设置 → 开始 → 看结果", font=font(36), fill=ACCENT, anchor="mm",
           stroke_width=2, stroke_fill=(0, 0, 0))
    scene(5.0, save(im), ("p_000", 75), dim=0.30)

    # 1 下载安装
    im = canvas()
    header(im, 1, "下载安装")
    g = paste(im, f"{TUT}/release.jpg", (80, 160, 1000, 860), crop=(0, 100, 800, 569))
    mark(im, g, (48, 385, 220, 403))
    mark(im, g, (48, 490, 300, 544))
    bullets(im, [
        ("打开 GitHub 发布页", "github.com/KaCarl19/ok-kibo/releases"),
        ("国内用户下载 China-setup 安装包", "ok-kibo-win32-China-setup-1.0.1.exe"),
        ("下载慢可以用网盘", "夸克 / 百度网盘（提取码 xiwq），链接见视频简介"),
        ("只认这两个网盘和发布页", "其他来源的安装包可能被改过"),
    ], 1140, 200, 700)
    scene(10.0, save(im))

    # 2 准备游戏
    im = canvas(False)
    step_tag(im, 2, "准备游戏")
    card = Image.new("RGBA", (1000, 640), (14, 16, 22, 225))
    im.alpha_composite(card, (860, 200))
    bullets(im, [
        ("Windows 10 / 11，PC 版国服或日服", None),
        ("游戏画面设成 16:9", "1920×1080、2560×1440 已实机验证"),
        ("坐骑放在骑乘轮盘「上」格", "需要能起降、也能落地走的坐骑"),
        ("背包里备好坐骑食物", None),
        ("进入新芽山谷或弗利斯城邦", "1.0 只支持这两张地图"),
    ], 910, 240, 900, size=34, gap=18)
    scene(10.0, save(im), ("p_000", 105), dim=0.15)

    # 3 打开任务设置
    im = canvas()
    header(im, 3, "打开跑图任务")
    g = paste(im, f"{TUT}/task_KiboRouteTask.png", (80, 160, 1180, 860), crop=(0, 88, 1380, 1000))
    mark(im, g, (244, 222, 600, 268), "选这个任务", side="below")
    mark(im, g, (660, 256, 712, 280))
    bullets(im, [
        ("左侧点「任务」", None),
        ("选「自动跑图记录特殊奇波」", "右边会出现它的设置"),
        ("只想看地图？", "点左侧「大地图」，不会动键鼠"),
    ], 1320, 220, 520)
    scene(8.0, save(im))

    # 4 关键设置
    im = canvas()
    header(im, 4, "检查关键设置")
    cfg = f"{TUT}/task_KiboRouteTask_1.png"
    rows = [  # (截图区域, 说明)
        ((0, 56, 676, 136), "坐骑格：默认「上」，和游戏里放坐骑的格子一致"),
        ((0, 1300, 676, 1400), "整图地图：选一张或两张都跑"),
        ((0, 1400, 676, 1460), "从第几段开始：中途停了可以从这里续跑"),
        ((0, 596, 676, 656), "勾选「我已了解键鼠模拟的封号风险」才能开始"),
    ]
    y = 170
    for (rect, text) in rows:
        hgt = round((rect[3] - rect[1]) * 1.45)
        g = paste(im, cfg, (80, y, 980, hgt), crop=rect, radius=10)
        ImageDraw.Draw(im).text((1060, y + hgt / 2), text, font=font(34, True), fill=WHITE, anchor="lm")
        ImageDraw.Draw(im).rounded_rectangle((1030, y + hgt / 2 - 22, 1038, y + hgt / 2 + 22), 4, fill=ACCENT)
        y += hgt + 36
    ImageDraw.Draw(im).text((80, y + 10), "其他选项保持默认即可。前进键、切人键如果改过游戏按键，要在这里同步。",
                            font=font(30), fill=GREY)
    scene(12.0, save(im))

    # 5 开始
    im = canvas()
    header(im, 5, "开始跑图")
    g = paste(im, f"{TUT}/task_KiboRouteTask.png", (80, 160, 1180, 860), crop=(0, 88, 1380, 1000))
    mark(im, g, (1232, 192, 1334, 226), "点这里", side="below")
    bullets(im, [
        ("点「运行任务」", "先切回游戏，让游戏留在前台"),
        ("跑图时不要碰鼠标键盘", "会自动传送、切段、调高度"),
        ("要停下来", "回到任务页点停止"),
    ], 1320, 220, 520)
    scene(9.0, save(im))

    # 6 跑图中（画中画）
    im = canvas(False)
    step_tag(im, 6, "跑图中")
    caption_bar(im, "右上角是 ok-kibo 大地图，位置实时同步", "实机画面 · 全程无人操作")
    scene(8.0, save(im), ("p_sbs", 110))

    # 7 大地图
    im = canvas(False)
    step_tag(im, 7, "大地图")
    caption_bar(im, "路线、已覆盖范围、当前位置都显示在大地图上", "「回到我的位置」跟随角色 ·「记录跑图覆盖」画出扫过的范围")
    scene(9.0, save(im), ("p_ui", 150), uid=False)

    # 8 发现特殊奇波
    im = canvas(False)
    step_tag(im, 8, "发现特殊奇波")
    caption_bar(im, "附近出现异色 / 闪光奇波会弹出提示", "位置和截图自动记录，地图上留下标记")
    scene(7.0, save(im), ("p_sbs", 172))

    # 9 看结果
    im = canvas()
    header(im, 9, "跑完看结果")
    paste(im, f"{TUT}/map_ui_frame.png", (80, 160, 1100, 860))
    bullets(im, [
        ("大地图上点「今日特殊奇波」", "查看今天记录到的位置"),
        ("跑图总结在 user_data/runs/", "每次一个文件夹，打开 summary.md"),
        ("记录只留在你的电脑里", "不会上传"),
        ("到场请自己再核对一下", "坐标来自画面识别，可能有误差"),
    ], 1240, 200, 600)
    scene(10.0, save(im))

    # 10 AI 操控通道
    im = canvas()
    header(im, 10, "可选：AI 操控通道")
    g = paste(im, f"{TUT}/task_AIControlTask.png", (80, 160, 1180, 860), crop=(0, 88, 1380, 1000))
    mark(im, g, (650, 380, 1320, 430), "默认关闭", side="below")
    bullets(im, [
        ("让本机 AI 看画面、按键", "适合想自己写 AI 玩法的玩家"),
        ("抽卡、充值、购买默认禁止", "除非自己打开「允许操作氪金内容」"),
        ("不用可以完全不管它", None),
    ], 1320, 220, 520)
    scene(9.0, save(im))

    # 11 常见问题
    im = canvas()
    header(im, None, "常见问题")
    bullets(im, [
        ("没有定位 / 转向明显过头？", "确认小地图完整可见、画面不在菜单或加载页、窗口是 16:9；"
                                  "位置稳定但转向不准，用设置里的「仅校准转向」"),
        ("检查更新报错？", "1.0.0 的老问题，手动下载 1.0.1 安装一次，之后就能自动更新"),
        ("启动后选中了模拟器？", "1.0.1 已修复，请更新"),
        ("跑完没有总结？", "确认勾选了风险确认，并且任务真的开始走了"),
    ], 100, 180, 1700, size=36, gap=34)
    scene(12.0, save(im))

    # 12 片尾
    im = canvas(False)
    d = ImageDraw.Draw(im)
    d.text((W / 2, 440), "ok-kibo 1.0", font=font(96, True), fill=WHITE, anchor="mm", stroke_width=3,
           stroke_fill=(0, 0, 0))
    d.text((W / 2, 550), "免费 · 开源 · 基于 ok-script", font=font(44), fill=WHITE, anchor="mm", stroke_width=2,
           stroke_fill=(0, 0, 0))
    d.text((W / 2, 625), "github.com/KaCarl19/ok-kibo · 下载见简介", font=font(36), fill=ACCENT, anchor="mm",
           stroke_width=2, stroke_fill=(0, 0, 0))
    scene(6.0, save(im), ("p_000", 255), dim=0.30)


def render():
    parts = []
    for i, sc in enumerate(SCENES):
        out = f"{TMP}/part{i:02d}.mp4"
        dur = sc["dur"]
        fade = f"fade=t=in:st=0:d=0.35,fade=t=out:st={dur - 0.35}:d=0.35"
        if sc["video"]:
            name, start = sc["video"]
            vf = "scale=1920:1080,fps=60"
            if sc["uid"]:
                vf += "," + UID
            if sc["dim"]:
                vf += f",eq=brightness=-{sc['dim']}"
            inputs = ["-ss", str(start), "-t", str(dur), "-i", f"{V}/proxy/{name}.mp4", "-loop", "1", "-t", str(dur),
                      "-i", sc["png"]]
            fc = f"[0:v]{vf}[b];[b][1:v]overlay=0:0:format=auto,format=yuv420p,{fade}[v]"
        else:
            inputs = ["-loop", "1", "-framerate", "60", "-t", str(dur), "-i", sc["png"]]
            fc = f"[0:v]format=yuv420p,{fade}[v]"
        cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-f", "lavfi", "-t", str(dur), "-i",
               "anullsrc=r=48000:cl=stereo", "-filter_complex", fc, "-map", "[v]", "-map",
               f"{2 if sc['video'] else 1}:a", "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "18",
               "-b:v", "0", "-g", "60", "-r", "60", "-c:a", "aac", "-b:a", "128k", "-shortest", out]
        subprocess.run(cmd, check=True)
        parts.append(out)
    lst = f"{TMP}/list.txt"
    with open(lst, "w", encoding="utf-8") as f:
        for p in parts:
            f.write(f"file '{os.path.abspath(p)}'\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                    "-movflags", "+faststart", OUT], check=True)
    print(OUT, sum(s["dur"] for s in SCENES), "s")


if __name__ == "__main__":
    build_scenes()
    render()
