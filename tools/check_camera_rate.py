"""镜头转速的量法（src/kibo/camera_rate.py）离线核对：在假的游戏里照步骤量一遍，和真的数比。不碰游戏，不发键鼠。

用法：
    .venv/Scripts/python.exe -X utf8 tools/check_camera_rate.py            各种灵敏度、景物各量一遍，出一张表（约一分钟）
    --rates 5,13,60    只试这几种灵敏度（每度几像素）
    --scenes 山野,夜里  只试这几种景物，全部见 SCENES
    --seeds 2          每种换几个地方
    --shaky 0.09       同样推这么多，每一下真转多少有几成出入。默认照实机最差的那次；写 0 只看量法本身准不准
    --frames 文件夹     拿真画面试：这种景物认不认得出来（把画面转几度、加噪声、压缩，再量回来）。只读，只打印几成量得出

假的游戏照真的做：镜头在人后面 5 米绕着人转，所以近处的东西转得比远处少；上下转到 70 度就到头；
角色、翅膀挡在中间，翅膀一直在扇；界面贴在屏幕上不动；树梢会晃；画面有噪声，还压缩过一遍。
还能让它丢掉几下鼠标、某一下多转几倍、整个卡住几秒、交出没更新的画面、镜头慢半拍。
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from src.kibo import camera_rate  # noqa: E402

SIZE = 960, 540                    # 假画面多大。测试用小一半的，快得多
BACK_M, LIMIT = 5., 70.            # 镜头离人多远；上下最多转到多少度
SCENES = {                         # 景物：(远山和地面的花纹有多明显, 立着的东西几件, 亮度, 雾有多浓)
    "山野": (1., 40, 1., 0.), "空旷": (.8, 6, 1., .1), "树林": (1., 110, .9, 0.),
    "夜里": (.8, 40, .45, .15), "薄雾": (.8, 40, 1., .55), "浓雾": (.5, 10, 1., .96), "海上": (0., 0, 1., 0.),
}


def _noise(rng, high, wide, cells):
    """几层粗细不同的花纹叠起来，左右接得上。"""
    out = np.zeros((high, wide), np.float32)
    for cell, much in cells:
        tile = rng.random((max(2, high // cell), max(2, wide // cell)), np.float32) - .5
        tile = np.hstack((tile, tile[:, :1]))
        out += much * cv2.resize(tile, (wide + cell, high), interpolation=cv2.INTER_CUBIC)[:, :wide]
    return out


DEG, GROUND = 9, 5                 # 远景每度几个像素、地面花纹每米几个像素


@lru_cache(maxsize=6)
def _place(seed, scene):
    """一处地方：远景、地面、立着的东西、人和翅膀的花纹。造一处要一秒，试不同的灵敏度时反复用。"""
    rough, count, _, _ = SCENES[scene]
    rng = np.random.default_rng(seed)
    az, el = 360 * DEG, 180 * DEG
    up = 90 - np.arange(el, dtype=np.float32)[:, None] / DEG
    far = 205 + .25 * up + 14 * _noise(rng, el, az, ((200, 1.), (80, .5)))
    if rough:
        ridge = 8 + 14 * _noise(rng, 2, az, ((270, 1.), (60, .5)))[0]              # 每个方位的山有多高（度）
        far = np.where(up > ridge, far, 150 + rough * 130 * _noise(rng, el, az, ((90, .5), (30, .5), (9, .6), (4, .5))))
    ground = 105 + rough * 120 * _noise(rng, 2048, 2048, ((200, .5), (50, .5), (14, .7), (5, .6)))

    def skin(high, wide, base, much, cells):
        return (base + much * _noise(rng, high, wide, cells)).clip(0, 255).astype(np.uint8)
    things = [dict(at=rng.uniform(0, 360), far=float(rng.choice((rng.uniform(13, 40), rng.uniform(40, 130)))), wide=rng.uniform(2, 9),
                   tall=rng.uniform(3, 26), skin=skin(96, 64, 110, 150, ((24, .6), (8, .7), (3, .6)))) for _ in range(count)]
    return (far.clip(0, 255).astype(np.uint8), [cv2.GaussianBlur(ground, (0, 0), s).clip(0, 255).astype(np.uint8) for s in (.6, 2., 5.)],
            sorted(things, key=lambda one: -one["far"]), skin(540, 1920, 120, 220, ((40, .5), (10, .7), (4, .6))),
            skin(256, 512, 150, 200, ((40, .5), (12, .7), (4, .5))))


class Camera:
    """假的镜头。push 推鼠标，sleep 过时间，grab 取一张画面，clock 看钟。画面长什么样由 draw(左右几度, 低头几度) 定。"""

    def __init__(self, yaw=13., pitch=13., lag=0., lose=(), tilt=6., busy=.12, stuck=None, stale=(), shaky=0., leap=None, luck=0,
                 deaf=(0., 0.), reset=()):
        """yaw、pitch 每度几像素；lag 镜头慢半拍（秒）；lose 第几下推鼠标不起作用；tilt 一开始低头几度；busy 取一张画面要多久；
        stuck {第几次取画面: 整个卡住几秒}，卡住时交出来的还是上一张；stale 第几次取画面交出来的是上一张。
        shaky 推同样多，每一下真转多少有几成出入（实机约 0.09）；leap {第几下: 转成该转的几倍}，游戏顿了一下；luck 换一套随机。
        deaf (从几秒, 到几秒) 游戏不理鼠标；reset ((第几秒, 低头几度), …) 到时候游戏自己把镜头摆成这样。"""
        self.rate, self.lag, self.lose, self.busy = (yaw, pitch), lag, set(lose), busy
        self.shaky, self.leap, self.dice = shaky, dict(leap or {}), np.random.default_rng(luck)
        self.stuck, self.stale, self.last = dict(stuck or {}), set(stale), None
        self.want, self.now, self.t, self.pushes, self.frames = [0., tilt], [0., tilt], 0., [], 0
        self.deaf, self.reset = deaf, sorted(reset)

    def push(self, dx, dy):
        number = len(self.pushes)
        self.pushes.append((dx, dy))
        if number not in self.lose and not self.deaf[0] <= self.t < self.deaf[1]:
            much = max(.3, 1 + self.shaky * self.dice.standard_normal()) * self.leap.get(number, 1.)
            self.want[0] += dx / self.rate[0] * much
            self.want[1] = min(LIMIT, max(-LIMIT, self.want[1] + dy / self.rate[1] * much))

    def sleep(self, seconds):
        self.t += seconds
        while self.reset and self.t >= self.reset[0][0]:
            self.want[1] = self.now[1] = self.reset.pop(0)[1]
        keep = math.exp(-seconds / self.lag) if self.lag else 0.
        self.now = [w + (n - w) * keep for w, n in zip(self.want, self.now)]

    def clock(self):
        return self.t

    def grab(self):
        self.sleep(self.busy)
        number, self.frames = self.frames, self.frames + 1
        if number in self.stuck:
            self.sleep(self.stuck[number])
        elif number not in self.stale:
            self.last = self.draw(*self.now)
        return self.last


class Game(Camera):
    """画得出画面的那种：远山、地面、树和石头，前面挡着人和翅膀。"""

    def __init__(self, seed=0, scene="山野", high=18., fov=60., size=SIZE, **options):
        super().__init__(**options)
        self.high, (self.wide, self.tall) = high, size
        self.focal = self.tall / 2 / math.tan(math.radians(fov / 2))
        self.light, self.fog = SCENES[scene][2:]
        self.rng = np.random.default_rng(seed)
        self.far, self.ground, self.things, self.body, self.wing = _place(seed, scene)
        self.words = cv2.resize((np.random.default_rng(9).random((90, 160)) > .55).astype(np.uint8) * 200 + 40, size, interpolation=cv2.INTER_NEAREST)
        y, x = np.mgrid[0:self.tall, 0:self.wide].astype(np.float32)
        self.rays = np.stack(((x - (self.wide - 1) / 2) / self.focal, (y - (self.tall - 1) / 2) / self.focal, np.ones_like(x)), -1)

    def draw(self, yaw, pitch):
        a, p = math.radians(yaw), math.radians(pitch)
        sa, ca, sp, cp = math.sin(a), math.cos(a), math.sin(p), math.cos(p)
        turn = np.float32([[ca, 0, -sa], [-sa * sp, cp, -ca * sp], [sa * cp, sp, ca * cp]])       # 世界 → 镜头；世界里右、下、前为正
        eye = -BACK_M * turn[2]                                                                # 镜头绕着人转，人在原点
        d = self.rays @ turn
        flat = np.hypot(d[..., 0], d[..., 2])
        az = np.degrees(np.arctan2(d[..., 0], d[..., 2])) % 360
        el = np.degrees(np.arctan2(-d[..., 1], flat))
        image = cv2.remap(self.far, (az * DEG).astype(np.float32), ((90 - el) * DEG).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        away = np.where(d[..., 1] > 1e-3, (self.high - eye[1]) / np.maximum(d[..., 1], 1e-3), 1e6)
        reach = away * flat
        for skin, near, far in zip(self.ground, (0, 45, 90), (45, 90, 170)):
            here = (reach >= near) & (reach < far)
            rows = np.flatnonzero(here.any(1))
            if not len(rows):
                continue
            rows = slice(rows[0], rows[-1] + 1)
            x, z = (((eye[k] + away[rows] * d[rows][..., k]) * GROUND).astype(np.float32) for k in (0, 2))
            image[rows][here[rows]] = cv2.remap(skin, x, z, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)[here[rows]]
        for one in self.things:
            self._stand(image, one, turn, eye)
        image = image.astype(np.float32)
        image = (image * (1 - self.fog) + 190 * self.fog) * self.light * (1 + .02 * math.sin(self.t * 3))
        return self._finish(image, yaw)

    def _stand(self, image, one, turn, eye):
        """立着的一块板：树、石头、房子。上沿随风晃。"""
        a, r, half = math.radians(one["at"]), one["far"], one["wide"] / 2
        sway = .12 * math.sin(self.t * 2 + one["at"])
        side = np.float32([math.cos(a), 0, -math.sin(a)])
        foot = np.float32([math.sin(a) * r, self.high, math.cos(a) * r])
        top = foot - (0, one["tall"], 0)
        corners = (np.float32([top - side * (half - sway), top + side * (half + sway), foot + side * half, foot - side * half]) - eye) @ turn.T
        if corners[:, 2].min() < .5:
            return
        spots = corners[:, :2] / corners[:, 2:] * self.focal + ((self.wide - 1) / 2, (self.tall - 1) / 2)
        low, big = spots.min(0), spots.max(0)
        if big[0] < 0 or big[1] < 0 or low[0] > self.wide or low[1] > self.tall:
            return
        h, w = one["skin"].shape
        x0, y0 = np.maximum(low.astype(int) - 1, 0)
        x1, y1 = np.minimum(big.astype(int) + 2, (self.wide, self.tall))
        shape = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), np.float32(spots - (x0, y0)))
        part = image[y0:y1, x0:x1].copy()
        image[y0:y1, x0:x1] = cv2.warpPerspective(one["skin"], shape, (int(x1 - x0), int(y1 - y0)), part, borderMode=cv2.BORDER_TRANSPARENT)

    def _finish(self, image, yaw):
        """角色、翅膀、界面、噪声、压缩。"""
        def shape(points, skin, share=1.):
            box = np.int32([(x * self.wide, y * self.tall) for x, y in points])
            cover = cv2.fillPoly(np.zeros((self.tall, self.wide), np.uint8), [box], 1).astype(bool)
            image[cover] = image[cover] * (1 - share) + skin[cover] * share * self.light
        body = cv2.resize(np.roll(self.body, round(yaw * 5) % 1920, 1)[:, :960], (self.wide, self.tall))      # 换个方向看，人身上的花纹就不一样
        shape([(.46, .22), (.54, .22), (.56, .55), (.54, .78), (.46, .78), (.44, .55)], body)
        beat = .06 * math.sin(self.t * 7)
        for flip in (0, 1):
            def at(x, y):
                return (1 - x if flip else x), y
            wing = [at(.5, .33), at(.40, .02 + beat), at(.14, .03 + 2 * beat), at(.17, .20 + 2 * beat), at(.33, .33 + beat)]
            skin = cv2.warpPerspective(self.wing, cv2.getPerspectiveTransform(np.float32([[0, 0], [512, 0], [512, 256], [0, 256]]),
                                       np.float32([(x * self.wide, y * self.tall) for x, y in (wing[2], wing[1], wing[0], wing[3])])), (self.wide, self.tall), borderMode=cv2.BORDER_REFLECT)
            shape(wing, skin, .8)
        for x0, y0, x1, y1 in ((.01, .02, .13, .2), (.0, .23, .2, .37), (.05, .5, .14, .56), (.68, .02, .99, .1), (.88, .15, .99, .42), (.86, .55, .99, .76), (.56, .72, .63, .78), (.36, .91, .64, .96)):
            part = slice(int(y0 * self.tall), int(y1 * self.tall)), slice(int(x0 * self.wide), int(x1 * self.wide))
            image[part] = np.where(self.words[part] > 100, 235, image[part] * .7)
        image = image + self.rng.normal(0, 2.5, image.shape).astype(np.float32)
        colour = cv2.merge([(image * k).clip(0, 255).astype(np.uint8) for k in (1.05, 1., .95)])
        return cv2.imdecode(cv2.imencode(".jpg", colour, [cv2.IMWRITE_JPEG_QUALITY, 88])[1], 1)


def try_once(**options):
    """照步骤量一遍。返回 (量到的或 None, 为什么没量成, 假游戏)。"""
    game = Game(**options)
    rates, why = camera_rate.follow(game.push, game.sleep, game.grab, game.clock)
    return rates, why, game


def table(rates, scenes, seeds, shaky):
    print(f"{'景物':　<4}  每度像素（左右/上下）  量到          差多少           用时    画面  推鼠标")
    for scene in scenes:
        for rate in rates:
            for seed in range(seeds):
                started = time.perf_counter()
                found, why, game = try_once(yaw=rate, pitch=rate * (1. if seed % 2 == 0 else 1.12), seed=seed * 7 + 1, scene=scene, shaky=shaky, luck=seed)
                true = game.rate
                got = why if found is None else (f"{found.yaw:6.2f}/{found.pitch:6.2f}  {found.yaw / true[0] - 1:+.2%} / {found.pitch / true[1] - 1:+.2%}")
                print(f"{scene:　<4}  {true[0]:5.1f} / {true[1]:5.1f}        {got}   {game.t:4.1f} 秒  {game.frames:2d}   {len(game.pushes):2d}   （算了 {time.perf_counter() - started:.1f} 秒）", flush=True)


def real_frames(folder, limit=60):
    """真画面转几度、加噪声、压缩，再量回来：看这种景物认不认得出。人和界面不跟着转。"""
    WIDE, HIGH = SIZE
    rng, focal = np.random.default_rng(0), HIGH * camera_rate.FOCAL
    files = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in (".jpg", ".png"))
    good = total = 0
    centre = np.float64([[focal, 0, (WIDE - 1) / 2], [0, focal, (HIGH - 1) / 2], [0, 0, 1]])
    for path in files[::max(1, len(files) // limit)][:limit]:
        image = cv2.imdecode(np.fromfile(path, np.uint8), 1)
        if image is None or image.shape[0] < 300:
            continue
        image = cv2.resize(image, (WIDE, HIGH), interpolation=cv2.INTER_AREA if image.shape[0] > HIGH else cv2.INTER_CUBIC)
        yaw, pitch = rng.uniform(3, 8) * rng.choice((-1, 1)), rng.uniform(-2, 2)
        a, p = math.radians(yaw), math.radians(pitch)
        spin = (np.float64([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]])
                @ np.float64([[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]]))
        moved = cv2.warpPerspective(image, centre @ spin @ np.linalg.inv(centre), (WIDE, HIGH), borderMode=cv2.BORDER_REFLECT)
        moved[:, int(.38 * WIDE):int(.62 * WIDE)] = image[:, int(.38 * WIDE):int(.62 * WIDE)]
        moved = (moved * .97 + rng.normal(0, 3, moved.shape)).clip(0, 255).astype(np.uint8)
        moved = cv2.imdecode(cv2.imencode(".jpg", moved, [cv2.IMWRITE_JPEG_QUALITY, 85])[1], 1)
        got = camera_rate.turned(camera_rate.see(image), camera_rate.see(moved), "左右")
        total += 1
        good += got is not None and abs(got.yaw - yaw) < .4
    print(f"{total} 张真画面，量得准的 {good} 张" if total else "这个文件夹里没有画面")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rates", default="5,8,13,25,40,60")
    parser.add_argument("--scenes", default="山野,空旷,夜里,浓雾,海上")
    parser.add_argument("--seeds", type=int, default=1)
    parser.add_argument("--shaky", type=float, default=.09)
    parser.add_argument("--frames")
    options = parser.parse_args()
    if options.frames:
        return real_frames(options.frames)
    table([float(v) for v in options.rates.split(",")], options.scenes.split(","), options.seeds, options.shaky)


if __name__ == "__main__":
    main()
