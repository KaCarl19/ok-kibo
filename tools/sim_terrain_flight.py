"""用真实地形离线模拟整图路线的贴地飞行：软件真正的导航代码在飞，看会不会撞、离地多高、要多久。只读数据，不发按键。

用法：.venv/Scripts/python.exe -X utf8 tools/sim_terrain_flight.py [--region xysg] [--runs 3] [--clearance 15] [--verbose]
需要本机数据包 user_data/game_data（见 docs/spec/exact-terrain-flight.md）。

模拟坐骑照 2026-12-22 标定飞行的结果做：速度按游戏自己的算法变（src/kibo/flight_motion），上限 8.91 米/秒起，
每 10 秒涨一档，到 10.24；读数慢 0.3 秒，碰到东西也不掉；碰到东西后镜头慢慢停稳；定位有约 1 米误差；
镜头俯角和软件以为的差一两度。每飞约 1200 米传送一次，高度重新定准。
"""
from __future__ import annotations

import argparse
import cmath
import math
import sys
from collections import deque
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apmap"))
from src.kibo.apmap_client import MapState  # noqa: E402
from src.kibo.exact_ground import ground_for  # noqa: E402
from src.kibo.flight_motion import ACCEL, BRAKE, FIXED, FIXED_MPS, HANG, REST_S, FlightKeys, Motion, aim  # noqa: E402
from src.kibo.flight_rates import FlightRates, HoldWatch  # noqa: E402
from src.kibo.nest_gauge import NestGauge, load_spots  # noqa: E402
from src.kibo.route import FlightHeight, Navigator, Route, Stuck, TransferRemainder, angle_diff  # noqa: E402
from src.kibo.still_watch import StillWatch  # noqa: E402

LEVEL, DT = 10.24, .05
HOOK_S = .35             # 按着升降键时每隔这么久转向、看前方一次，和 KiboRouteTask._watched_sleep 一致
STALL_S = .8             # 两拍隔了这么久算游戏卡住，同上
GAME_STEP_S = .35        # 游戏卡住一下，里面的时间最多走这么久
PITCH = {"xysg": 14.2, "fls": 6.9}


class World:
    """一只坐骑在真实地形里飞，给真正的 Navigator 当眼睛和手。时钟只在 sleep 里走。
    撞上缓坡被往上推，撞上陡壁停住；游戏里的速度不受碰撞影响。"""
    LAG, TURN = .1, 300.            # 坐骑自己转身（小地图箭头）很快；真往哪边挪另算，见 _drive
    WORK_S, STALE = .15, .12        # 实飞 20261222_103841：每拍中位 0.51 秒、一成超过 0.74 秒；一成多的拍里位置没有更新
    READ_S, CAMERA_S = .2, .2       # 画面上的速度数字、镜头各要这么久跟上
    PX_PER_M, SWAY_PX = 16., .3     # 镜头动 1 米，两侧景物约移动这么多像素（标定飞行：全速升降每 0.25 秒 15–60）；停住了树叶还在晃
    LOST_PER_MIN, LOST_S = .3, (1., 11.)   # 同一趟：按着前进时每分钟约 0.3 次丢定位，一次 1 到 11 秒
    RELOCK_S = .8, 2.5              # 从认不出位置的地方飞出来，还要这么久才接得上（定位要连着几眼都对得上）
    HANG_PER_MIN, HANG_S = 2., (.8, 2.7)   # 20261222 两趟：按着升降键时每分钟卡一两次，一次 0.8 到 2.7 秒（当时后台很忙）
    EGG_SHARE, EGG_SEEN_M, EGG_MISS = .67, 110., .15    # 三分之二的蛋点这一轮有蛋，这么近才有图标，有时读不出来（docs/spec/nest-gauge.md）
    PICTURE_STEPS = 2               # 画面比人慢这么多步；定位慢五步，两样差 0.15 秒（实测 0.17）

    def __init__(self, ground, start, rng, kind=HANG, pitch=14.2, tilt=None, steps=True, blank=.08, blur=.1,
                 noise_m=.55, arrow=6., region="test", work=None, stale=None, lost_per_min=0., hang_per_min=0., fickle=0.,
                 dark=(), fooled=0., askew=0., arrowless=0.):
        """fickle：骑在背上的坐骑，松开前进马上按升降，有几成会被游戏当成停稳了（只有 5.5 米/秒）。软件不知道是哪一种。
        dark：小地图上什么也认不出的地方，[(x, y, 半径米)]。人在里面就没有位置；fooled：每看一眼有这么大可能认到别处去。
        askew：传送下来，镜头和人最多差这么多度（2026-12-23 实飞 064739 差 47 度，起飞后左右摆了五秒才对准）。
        arrowless：每看一眼有这么大可能读不出小地图箭头（真记录平飞时约一成）。"""
        self.ground, self.rng, self.region, self.dark, self.fooled, self.askew, self.arrowless = ground, rng, region, dark, fooled, askew, arrowless
        # 定位误差每个方向约 0.55 米（两趟 440 个蛋图标读数反推），小地图箭头多数偏差在 ±6 度内（2026-12-22 四趟实跑统计）
        self.kind, self.pitch, self.blank, self.blur, self.noise, self.arrow = kind, pitch, blank, blur, noise_m / ground.scale, arrow
        self.tilt = pitch + (rng.normal(0, 1.5) if tilt is None else tilt)      # 镜头真正的俯角
        self.steps = steps
        self.work, self.stale, self.fix = self.WORK_S if work is None else work, self.STALE if stale is None else stale, None
        self.t, self.yaw, self.heading, self.holding, self.key = 0., 0., 0., False, 0
        self.lost_per_min, self.lost_until, self.seen_t = lost_per_min, -math.inf, 0.
        self.rates, self.keys = FlightRates(), FlightKeys(clock=self.clock)
        self.motion, self.way = Motion(), 0j     # 速度有多快、正往哪边去（底图方向的单位矢量）
        self.last_hold, self.released, self.during, self.froze, self.roof_near = None, -math.inf, None, None, None
        self.slipping, self.fickle, self.stood = None, fickle, None
        self.hang_per_min, self.hangs, self.hang = hang_per_min, 0, (-math.inf, -math.inf)
        self.hits, self.agl, self.track, self.flown, self.taps, self.hovered = [], [], [], 0., 0, 0.
        self.scene = None
        spots = [(*ground.data.pixel(x, z), y) for x, y, z in load_spots(ground.data)]
        self.eggs = [s for s in spots if np.random.default_rng(abs(hash(s)) % 2 ** 32).random() < self.EGG_SHARE]
        self.place(*start)

    def place(self, x, y):
        """传送：落在地上，面朝任意方向。"""
        self.x, self.y = float(x), float(y)
        place = self.ground.place(x, y)
        self.z = place if place is not None else self.ground.surface(x, y)
        for lo, hi in self.ground.data.solids.intervals(*self.ground.data.world(x, y)):
            if place is None and lo - 2. < self.z < hi:
                self.z = hi                      # 航点正好在石头、屋子里：站到它顶上
        if self.askew:
            self.yaw = (self.heading + self.rng.uniform(-self.askew, self.askew)) % 360
        self.motion.stop()
        self.mounted_t, self.fix, self.fix_t = self.t, None, self.t
        self.shown = self.seen = self.far = 0.   # 读数、镜头现在显示的速度；一共往前走了多远
        self.eye = [self.z, 0.]                  # 镜头跟着人走，慢半拍：(高度, 往前)
        self.watch = self.watcher(0.)
        self.inputs = deque([(self.t, False, 0)])
        self.past = deque([(self.t, self.x, self.y, self.z)], maxlen=6)   # 定位比人慢约 0.25 秒
        self.view = self.past[0]

    @property
    def speed(self):
        return LEVEL * (1. - .0435 * (3 - min(3, int((self.t - self.mounted_t) // 10)))) if self.steps else LEVEL

    def clock(self):
        return self.t

    def _input(self):
        self.inputs.append((self.t, self.holding, self.key))

    def forward(self, on):
        if on != self.holding:
            self.holding = bool(on)
            self.keys.key("forward", self.holding)
            self._input()

    def turn(self, degrees):
        self.yaw = (self.yaw + degrees) % 360
        self.sleep(.03)

    def state(self):
        self.shoot()
        self.sleep(.05)
        self.view = self.past[max(0, len(self.past) - 1 - self.PICTURE_STEPS)]      # 画面和位置是同一拍取的
        if self.lost_per_min and self.t >= self.lost_until and self.motion.vh > 5.:
            if self.rng.random() < 1. - math.exp(-self.lost_per_min * (self.t - self.seen_t) / 60.):
                low, high = self.LOST_S
                self.lost_until = self.t + low * (high / low) ** self.rng.random()
        self.seen_t = self.t
        if any(math.dist((self.x, self.y), (x, y)) * self.ground.scale < r for x, y, r in self.dark):
            self.lost_until = max(self.lost_until, self.t + self.rng.uniform(*self.RELOCK_S))
            if self.fooled and self.rng.random() < self.fooled:
                a, far = self.rng.uniform(0., 2 * math.pi), self.rng.uniform(60., 250.) / self.ground.scale
                self.fix_t = self.past[0][0]
                return MapState(self.region, self.x + far * math.cos(a), self.y + far * math.sin(a), math.degrees(a) % 360, .5, True, self.ground.scale, None, self.t, True)
        if self.t < self.lost_until:
            self.fix = None                      # 接回来的第一眼是新认的，不是丢之前那个
            return MapState(None, None, None, None, None, False, None, None, self.t, True)
        if self.fix is None or self.rng.random() >= self.stale:
            self.fix_t, x, y, _ = self.past[0]      # 定位比画面慢一点
            self.fix = (x + self.rng.normal(0, self.noise), y + self.rng.normal(0, self.noise),
                        (self.heading + self.rng.normal(0, self.arrow)) % 360)
        x, y, heading = self.fix
        if self.arrowless and self.rng.random() < self.arrowless:
            heading = None
        return MapState(self.region, x, y, heading, .9, True, self.ground.scale, None, self.t, True)

    def icons(self, _):
        """画面上的奇波蛋图标，和 nest_gauge.read 一个写法；没有画面，只有后面的米数有用。"""
        _, *at, z = self.view
        far = [math.hypot(math.dist(at, (x, y)) * self.ground.scale, z - y3) for x, y, y3 in self.eggs]
        return [(0., 0., int(d)) for d in far if 1. <= d <= self.EGG_SEEN_M and self.rng.random() >= self.EGG_MISS]

    def busy(self):
        """主循环每一拍截图、认字、记日志要的时间。落地以后马上再升那种连着的动作里没有它。"""
        self.sleep(self.work * self.rng.lognormal(0., .7))

    def readout(self):
        return None if self.rng.random() < self.blank else int(round(100 * self.shown))

    def watcher(self, slowed):
        """和软件里同一个「画面停住没有」，只是两张画面差多少像素由镜头走了多远直接算。"""
        def shift(a, b):
            return None if self.rng.random() < self.blur else float(np.abs(b - a).max(1).sum()) + abs(self.rng.normal(0, self.SWAY_PX))
        return StillWatch(shift, slowed)

    def shot(self):
        up, far = (np.float32(v * self.PX_PER_M) for v in self.eye)
        return np.array([[up, up], [up, up], [far, far], [far, far]], np.float32)

    def scene_still(self):
        """画面停住多少秒。镜头还在动、或者刚好看不出来时照实说。"""
        return self.watch.feed(self.shot(), self.t)

    def picture(self):
        """大画面：人在动就整幅变，停住了也还有树叶、粒子在动。只给「画面动没动」这类判断用。"""
        if self.scene is None:
            self.scene, self.shots = np.random.default_rng(0).integers(0, 255, (3, 90, 160, 3), dtype=np.uint8), 0
        if self.seen > .8:
            self.shots += 1                      # 每看一次都不一样：照时刻取的话，拍子正好时会连着三张一样，像画面卡住
            return self.scene[self.shots % 3]
        still = self.scene[0].copy()
        still[int(self.t * 10) % 80, :8] ^= 1
        return still

    def tap(self, key, seconds):
        """和任务里的 _tap 一样：边按边看，碰到东西就松键。"""
        roof = self.roof_near is None or key < 0 or self.holding or self.roof_near()
        watch, start = HoldWatch(self.rates, key, self.holding, roof=roof, rest=self.keys.rested()), self.t
        scene = None if self.holding else StillWatch(self.watch._shift, watch.slowed)
        name, self.key = "up" if key > 0 else "down", key
        off = self.keys.let_go("forward")
        if self.fickle and self.kind == FIXED and not self.holding and off is not None and self.t - off < REST_S and self.rng.random() < self.fickle:
            self.stood = self.t                  # 这几毫秒里正好换了一帧
        self.keys.key(name, True)
        self._input()
        self.taps += 1
        beat, seen = HOOK_S, 0.
        while (left := start + seconds - self.t) > .05:
            self.sleep(min(.06, left))
            self.sleep(.04)
            self.shoot()
            t = self.t - start
            if self.froze and t - seen >= STALL_S:
                more = self.froze(start + seen, start + t)
                if more is None:
                    break
                seconds, watch.lost = seconds + more, watch.lost + more
            seen = t
            still = None if scene is None else scene.feed(self.shot(), t)
            if watch.sample(self.readout(), t, still, scene is not None and scene.moved):
                break
            asks = self.during if self.holding else self.slipping if key < 0 else None
            if asks and t >= beat:
                beat = t + HOOK_S
                if asks(t):
                    break
        else:
            self.sleep(max(0., left))
        held = self.t - start
        self.key = 0
        self.keys.key(name, False)
        self._input()
        self.released = self.t
        if not self.holding:
            self.hovered += held
        self.last_hold = watch.finish(held)
        return held

    def descend(self, seconds):
        resume = self.holding
        if resume:
            self.forward(False)
            self.sleep(.15)
        held = self.tap(-1, seconds)
        self.forward(resume)
        return held

    def reverse(self, seconds):
        self.forward(False)
        self.sleep(seconds)
        for _ in range(int(seconds / DT)):
            self._shift(cmath.rect(-.4 * LEVEL * DT, math.radians(self.yaw - 90.)))

    def take_hold(self):
        hold, self.last_hold = self.last_hold, None
        return hold

    def sleep(self, seconds):
        steps = max(1, math.ceil(max(0., seconds) / DT))
        for _ in range(steps):
            self._step(seconds / steps)

    def shoot(self):
        """取一张画面。游戏卡住时要等它缓过来才有新画面，软件也跟着等；按键照样送得进去，游戏缓过来才处理。"""
        while self.t < self.hang[1]:
            self._step(DT)

    def _drive(self, dt, forward, key):
        """照游戏的算法走一小步，返回 (往哪边挪了几米，底图方向的矢量, 升了几米)。水平方向也是矢量：镜头一转，人还带着原来的速度，
        每秒往镜头那边加 20 米/秒，再压到全速，所以要飞出十来米才转得过去（真记录里的 45 个弯，37 个最合这样算）。"""
        m, look = self.motion, cmath.rect(1., math.radians(self.yaw - 90.))
        if type(m) is not Motion:                # 能跑能飞的坐骑在地上跑着：说转就转
            step, rise = m.advance(dt, forward, key, self.speed, self.tilt, self.kind)
            return step * look, rise
        m._press(dt, forward, key)
        far, up, steps = 0j, 0., 3
        dt /= steps
        for _ in range(steps):
            v, z = m.vh * self.way, m.vz
            if self.kind == FIXED and key and m.rest:
                nv, nz = v * max(0., 1. - BRAKE * dt / max(1e-9, m.vh)), z + max(-BRAKE * dt, min(ACCEL * dt, FIXED_MPS * key - z))
            elif forward or key:
                h, lift = aim(self.tilt, forward, key)
                nv, nz = v + ACCEL * h * dt * look, z + ACCEL * lift * dt
                over = max(1., math.hypot(abs(nv), nz) / self.speed)
                nv, nz = nv / over, nz / over
            else:
                keep = max(0., 1. - BRAKE * dt / max(1e-9, math.hypot(m.vh, z)))
                nv, nz = v * keep, z * keep
            far, up = far + (v + nv) / 2 * dt, up + (z + nz) / 2 * dt
            m.vh, m.vz = abs(nv), nz
            self.way = nv / m.vh if m.vh > 1e-6 else look
        return far, up

    def _shift(self, far):
        """挪一下（米，底图方向的矢量）。被挡住返回假。"""
        x, y = self.x + far.real / self.ground.scale, self.y + far.imag / self.ground.scale
        base = self.ground.surface(x, y)
        here = self.ground.surface(self.x, self.y)
        if base is not None and base > self.z:
            if here is not None and base - max(here, self.z - 1.) > 1.5 * abs(far) + .3:
                return False                     # 陡壁：停住
            self.z = base                        # 缓坡：被推着往上走
            self.x, self.y = x, y
            return False
        if any(lo - 2. <= self.z <= hi and (base is None or hi > base + .5)
               for lo, hi in self.ground.data.solids.intervals(*self.ground.data.world(x, y))):
            return False
        self.x, self.y = x, y
        return True

    def _slip(self, dt):
        """按着下降落在坡上：人顺着坡往下滑，画面不会停；平地上不动。2026-12-23 实飞 014547：19 度的坡上十来秒滑了 19 米，
        大约是速度顺着坡分出来的那一份的六成。"""
        here, r = self.ground.surface, 1. / self.ground.scale
        sides = here(self.x - r, self.y), here(self.x + r, self.y), here(self.x, self.y - r), here(self.x, self.y + r)
        if None in sides:
            return
        gx, gy = (sides[1] - sides[0]) / 2, (sides[3] - sides[2]) / 2
        steep = math.hypot(gx, gy)
        if steep < .05:
            return
        far = .6 * self.speed * steep / (1 + steep ** 2) * dt / self.ground.scale
        x, y = self.x - gx / steep * far, self.y - gy / steep * far
        base = here(x, y)
        if base is not None and base <= self.z:
            self.x, self.y, self.z = x, y, base

    def _step(self, dt):
        if dt <= 0:
            return
        self.t += dt
        if self.hang_per_min and self.t > self.hang[1] and self.motion.vh > 1. and self.rng.random() < self.hang_per_min * dt / 60.:
            low, high = self.HANG_S
            self.hangs, self.hang = self.hangs + 1, (self.t + GAME_STEP_S, self.t + low * (high / low) ** self.rng.random())
        if self.hang[0] <= self.t < self.hang[1]:
            return                               # 游戏卡住：钟照走，里面的时间不走
        while len(self.inputs) > 1 and self.inputs[1][0] <= self.t - self.LAG:
            self.inputs.popleft()
        when, forward, key = self.inputs[0]
        if key and when == self.stood:
            self.motion.rest = True
        was = self.x, self.y, self.z
        far, rise = self._drive(dt, forward, key)
        step = abs(far)
        if self.motion.vh > .5:
            turn = angle_diff(self.yaw, self.heading)
            self.heading = (self.heading + max(-self.TURN * dt, min(self.TURN * dt, turn))) % 360
        z = self.z + rise
        limit, base = self.ground.data.limit_y, self.ground.surface(self.x, self.y)
        if limit is not None and z > limit - 1.:
            z = max(self.z, limit - 1.)
        if base is not None and z <= base:
            z = base
        for lo, hi in self.ground.data.solids.intervals(*self.ground.data.world(self.x, self.y)):
            if lo - 2. < z < hi and (base is None or hi > base + .5):
                if self.z <= lo - 1.9:
                    z = min(self.z, lo - 2.)     # 顶到上面的东西
                elif self.z >= hi - .5:
                    z = hi                       # 落在它顶上
        self.z = z
        if key < 0 and not forward and base is not None and z <= base + .05:
            self._slip(dt)
        if step > 1e-4 and not self._shift(far):
            if self.holding and (not self.hits or self.flown - self.hits[-1][0] > 25):   # 特意点地校准不算擦碰
                self.hits.append((self.flown, self.x, self.y, self.z, 0. if base is None else self.z - base))
        elif step > 1e-4:
            self.flown += step
        ahead = math.dist((self.x, self.y), was[:2]) * self.ground.scale
        self.far += ahead
        self.eye = [e + (v - e) * (1 - math.exp(-dt / self.CAMERA_S)) for e, v in zip(self.eye, (self.z, self.far))]
        moved = math.hypot(ahead, self.z - was[2]) / dt
        self.seen += (moved - self.seen) * (1 - math.exp(-dt / self.CAMERA_S))
        due = math.hypot(self.motion.vh, self.motion.vz)
        self.shown = due if abs(due - self.shown) < .2 else self.shown + (due - self.shown) * (1 - math.exp(-dt / self.READ_S))
        self.past.append((self.t, self.x, self.y, self.z))
        if base is not None:
            self.agl.append(self.z - base)


def navigator(world, ground, log=lambda text: None):
    """软件真正的导航，手和眼睛接到模拟世界。接线和 KiboRouteTask._attach_exact 一致。"""
    flight = FlightHeight(50., 8., 8.)
    nav = Navigator(world.state, world.turn, world.forward, lambda: world.sleep(1.), world.sleep, world.clock, log,
                    tick=.35, arrive_m=10., climb=lambda s: world.tap(1, s), reverse=world.reverse, mount=lambda: True,
                    flight=flight, descend=world.descend, sensitivity=.35)
    nav.cruise_descend = lambda s: world.tap(-1, s)
    nav.forward_held = lambda: world.holding
    nav.floor_follow, nav.flight_rates = True, world.rates
    nav.exact_source = lambda region: ground
    nav.take_hold, nav.speed_now, nav.pitch_now = world.take_hold, world.readout, lambda: world.pitch
    nav.flight_keys, nav.scene_still = world.keys, world.scene_still
    nav.on_frozen, nav.frame = lambda: None, world.picture     # 和真机一样：坐标箭头不变时会先进「定位冻结」分支
    nav.exact_holds, world.during, world.froze, world.roof_near = True, nav.exact_during, nav.exact_froze, nav.exact_roof_near
    world.slipping = getattr(nav, "exact_slipping", None)
    nav.fix_age = lambda fix: world.t - world.fix_t
    if world.eggs:
        gauge = NestGauge(ground.data, look=world.icons)
        nav.nest_height = lambda *a: gauge.feed(world, *a)
    return nav


def station(ground, region, x, y):
    """软件会传送到的那个传送点的落脚处（在图标旁边十来米）；没有传送点数据的假地图直接落在航点上。"""
    from src.kibo import susu
    from src.kibo.teleport import METERS_PER_PIXEL, nearest_transfer
    icon = nearest_transfer(susu.load(), region, x, y, max_m=5000) if region in METERS_PER_PIXEL else None
    if icon is None:
        return x, y
    landings = [ground.data.pixel(p.x, p.z) for p in ground.data.places]
    near = min(landings, key=lambda p: math.dist(p, (icon.x, icon.y)))
    return near if math.dist(near, (icon.x, icon.y)) * ground.scale <= 25 else (icon.x, icon.y)


def navigate(route, ground, rng, block_m=1200., log=lambda text: None, world=None, **tuning):
    """整条路线用真正的导航飞完。每飞约 block_m 传送一次（按传送点分块）；卡住就传送到断点接着飞，和任务一样。"""
    world = world or World(ground, (route.waypoints[0].x, route.waypoints[0].y), rng, region=route.region, **tuning)
    nav = navigator(world, ground, lambda text: log(f"{world.t:7.1f}s 离地 {world.z - (ground.surface(world.x, world.y) or 0):5.1f} "
                                                    f"推算 {nav._exact_agl(world.x, world.y) if nav._exact_agl(world.x, world.y) is not None else math.nan:5.1f}  {text}"))
    gaps, stuck, begin, failed = [], [], 0, {}
    read = nav.observe
    points = route.waypoints

    def observe(state, valid, severity):
        world.busy()
        book = getattr(nav, "owner_alt", None)
        if getattr(book, "value", None) is not None:
            gaps.append((book.value - world.z, book.sigma))
    nav.observe = observe
    start_t = world.t
    while begin < len(points) and world.t - start_t < 7200:
        end, walked = begin + 1, 0.
        while end < len(points) and walked < block_m:
            walked += math.dist((points[end - 1].x, points[end - 1].y), (points[end].x, points[end].y)) * ground.scale
            end += 1
        world.forward(False)
        world.place(*station(ground, route.region, points[begin].x, points[begin].y))
        world.sleep(8.)                          # 传送、上坐骑
        nav.flight.height, nav.flight.teleport_pending = 0., True
        reached = [begin]
        try:
            nav.walk(replace(route, waypoints=points[begin:end], replay=True), 1,
                     progress=lambda lap, index: reached.__setitem__(0, begin + index), teleported=True)
            begin = end
        except (Stuck, TransferRemainder) as error:
            stuck.append((points[reached[0]].x, points[reached[0]].y, str(error)))
            again = failed.get(reached[0], 0)
            failed[reached[0]] = again + 1
            begin = reached[0] + (1 if again else 0)
    return dict(seconds=world.t - start_t, metres=world.flown, hits=world.hits, agl=np.array(world.agl),
                drift=np.array([abs(g) for g, _ in gaps]), moves=world.taps, hovered=world.hovered, done=begin >= len(points),
                stuck=stuck, world=world, gaps=gaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", choices=("xysg", "fls"), action="append")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--clearance", type=float, default=15.)
    parser.add_argument("--kind", default=HANG, help="坐骑类别：吊挂 或 固定（龙，升降 5.5 米/秒）")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--verbose", action="store_true", help="打印导航日志")
    args = parser.parse_args()
    for region in args.region or ("xysg", "fls"):
        ground = ground_for(region, args.clearance)
        if ground is None:
            print(region, "没有本机数据包"); continue
        folder = ROOT / "user_data" / "routes"
        files = sorted(folder.glob(f"full-{region}-*.json")) or sorted((ROOT / "assets/routes/full").glob(f"full-{region}-*.json"))
        for f in files:
            route = Route.load(str(f))
            rows = [navigate(route, ground, np.random.default_rng(args.seed + k), kind=args.kind, pitch=PITCH[region],
                             log=print if args.verbose else lambda text: None) for k in range(args.runs)]
            agl = np.concatenate([r["agl"] for r in rows])
            print(f"{f.stem}：{rows[0]['metres']:.0f} 米 {np.mean([r['seconds'] for r in rows]) / 60:.1f} 分钟，"
                  f"撞到 {[len(r['hits']) for r in rows]} 次，"
                  f"离地中位 {np.median(agl):.0f} 九成 {np.percentile(agl, 90):.0f} 最低百分之一 {np.percentile(agl, 1):.0f} 米，"
                  f"升降 {np.mean([r['moves'] for r in rows]):.0f} 次、停下 {np.mean([r['hovered'] for r in rows]):.0f} 秒，"
                  f"推算误差九成 {np.percentile(np.concatenate([r['drift'] for r in rows]), 90):.1f} 米"
                  + ("" if all(r["done"] for r in rows) else "，有的没飞到尾"))
            for r in rows[:1]:
                for h in r["hits"][:8]:
                    print(f"     {h[0]:.0f} 米处 ({h[1]:.0f}, {h[2]:.0f}) 离地 {h[4]:.0f} 米")
                for x, y, why in r["stuck"]:
                    print(f"     卡住 ({x:.0f}, {y:.0f})：{why}")


if __name__ == "__main__":
    main()
