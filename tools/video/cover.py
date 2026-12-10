"""B站封面：实机画面 + ok-kibo 大地图窗口 + 标题。输出 16:10 与 16:9 两版到 dist_promo/。"""
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageEnhance

FB, FR = "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc"
T = "user_data/video/tutorial"
ACCENT = (255, 184, 72)


def make(W, H, out, bg_png="cover_bg.png", ui_png="cover_ui.png", top="蓝色星原：旅谣", big="全自动跑图",
         l1="两张地图整图跑完", l2="特殊奇波自动记录", badge="ok-kibo 1.0 · 免费开源"):
    bg = Image.open(f"{T}/{bg_png}").convert("RGB")
    z = 1.3  # 放大裁掉四角 HUD 和 UID
    cw, ch = bg.width / z, bg.height / z
    bg = bg.crop((bg.width / 2 - cw / 2 - 40, bg.height / 2 - ch / 2 + 30, bg.width / 2 + cw / 2 - 40, bg.height / 2 + ch / 2 + 30))
    s = max(W / bg.width, H / bg.height)
    bg = bg.resize((round(bg.width * s), round(bg.height * s)), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = ImageEnhance.Color(bg).enhance(1.15).convert("RGBA")
    # 左侧压暗渐变，给标题留底
    grad = Image.new("L", (W, 1))
    for x in range(W):
        grad.putpixel((x, 0), int(248 * max(0.0, 1 - x / (W * 0.66)) ** 1.1))
    shade = Image.new("RGBA", (W, H), (8, 10, 20, 255))
    shade.putalpha(grad.resize((W, H)))
    im = Image.alpha_composite(bg, shade)
    d = ImageDraw.Draw(im)

    # 右下：ok-kibo 大地图窗口（带「附近有特殊奇波」提示）
    ui = Image.open(f"{T}/{ui_png}").convert("RGBA")
    uw = int(W * 0.44)
    ui = ui.resize((uw, round(ui.height * uw / ui.width)), Image.LANCZOS)
    ux, uy = W - uw - int(W * 0.035), H - ui.height - int(H * 0.06)
    sh = Image.new("RGBA", (uw + 80, ui.height + 80), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((40, 40, uw + 40, ui.height + 40), 18, fill=(0, 0, 0, 200))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)), (ux - 40, uy - 28))
    m = Image.new("L", ui.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, uw - 1, ui.height - 1), 16, fill=255)
    im.paste(ui, (ux, uy), m)
    d.rounded_rectangle((ux - 4, uy - 4, ux + uw + 4, uy + ui.height + 4), 18, outline=(255, 255, 255, 230), width=4)

    def txt(xy, t, size, fill=(255, 255, 255), bold=True, stroke=6):
        d.text(xy, t, font=ImageFont.truetype(FB if bold else FR, size), fill=fill,
               stroke_width=stroke, stroke_fill=(10, 12, 24))

    x = int(W * 0.045)
    y = int(H * 0.08)
    txt((x, y), top, int(H * 0.055), fill=(225, 232, 255), stroke=4)
    y += int(H * 0.09)
    txt((x, y), big, int(H * 0.165), stroke=8)
    y += int(H * 0.20)
    txt((x, y), l1, int(H * 0.085))
    y += int(H * 0.11)
    txt((x, y), l2, int(H * 0.085), fill=ACCENT)
    # 角标
    f = ImageFont.truetype(FB, int(H * 0.05))
    label = badge
    tw = d.textlength(label, font=f)
    by = y + int(H * 0.15)
    d.rounded_rectangle((x, by, x + tw + 56, by + int(H * 0.085)), 20, fill=ACCENT)
    d.text((x + 28, by + int(H * 0.0425)), label, font=f, fill=(20, 16, 10), anchor="lm")
    im.convert("RGB").save(out, quality=95)


make(1920, 1200, "dist_promo/B站封面_16x10.jpg")
make(1920, 1080, "dist_promo/B站封面_16x9.jpg")
TUT = dict(bg_png="cover_bg_tut.png", ui_png="task_KiboRouteTask.png", top="ok-kibo 1.0", big="使用教程",
           l1="下载、设置、开跑", l2="2 分钟上手", badge="蓝色星原：旅谣 · 自动跑图")
make(1920, 1200, "dist_promo/B站教程封面_16x10.jpg", **TUT)
make(1920, 1080, "dist_promo/B站教程封面_16x9.jpg", **TUT)
print("ok")
# 大地图版（B站审核退回自动跑图内容后）：只讲只读大地图，插图只用地图区域，不带任务栏
MAP = dict(ui_png="cover_map.png", top="蓝色星原：旅谣", big="找奇波大地图", l1="实时定位 · 群落点位",
           l2="特殊奇波弹出提醒", badge="ok-kibo 1.0 · 免费开源")
make(1920, 1200, "dist_promo/B站封面_大地图版_16x10.jpg", **MAP)
make(1920, 1080, "dist_promo/B站封面_大地图版_16x9.jpg", **MAP)
