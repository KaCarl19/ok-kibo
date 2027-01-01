"""反复打一种奇波的眼睛和手（src/tasks/hunt_hands.py）。地形、奇波、档位都是编的；流程、打的循环、落地、端口都是真的代码。不碰游戏。"""
import json
import math
import tempfile
import time
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException

from src.kibo import capture_plan, catch_skips, consent, far_sight, farm_tally, hunt_loop, hunt_plan
from src.kibo.battle import hud, play
from src.kibo.channel import tier, work
from src.kibo.channel.work import Halted
from src.kibo.exact_ground import ExactGround
from src.kibo.far_sight import FarSight
from src.kibo.game_launcher import LaunchPaused
from src.kibo.hunt_loop import SOME, TIERS, UNSURE, Look, Result
from src.kibo.route import angle_diff, bearing
from src.kibo.run_summary import BackfillEnd, RunSummary
from src.kibo.species_index import SPECIES
from src.kibo.spot_approach import press_seconds
from src.kibo.battle.arms import Arms
from src.kibo.battle.roster import OwnedCharacter
from src.tasks import hunt_hands
from src.tasks.KiboRouteTask import KiboRouteTask
from src.tasks.hunt_hands import HuntPort, Land, Order
from tests.test_battle_play import DEAD, WAYS, Desk, Eyes, foe
from tests.test_hunt_plan import GroundTests

KIND, DRIVE = "500057", work.drive
LINES = hunt_plan.group((KIND,))                # 单子上只有它一系
NAME, OTHER = SPECIES[KIND][0], "加多利"        # 单子上的那种、不在单子上的一种
RATES = hunt_plan.Rates({KIND: .01}, {KIND: .05}, "测试")
SAID = {"sweep": "不扫了，直接刷", "switch": "我看着，你来切", "there": "还在", "yours": "抓到了", "keep": "调回去", "vanished": "先停下"}


class Watch(play.Lookout):
    """真的放哨，只是图标和标记直接写在假画面上。"""

    def _minimap(self, frame, t):
        rim, judge = frame.get("rim"), self.left()                  # rim：每个图标离圆心往右、往下几个半径
        return True if rim and not (judge is not None and judge(rim)) else frame.get("icon", False)

    def glance(self, frame, t):
        says, self.clue = super().glance(frame, t), None        # 画面是假的，没有图好存
        return says

    def written(self, t, clue, *more):
        super().written(t, clue, *more)
        self.clue = None                                    # 画面是假的，没有图好存

    def far(self, frame, t):
        shown, judge = frame.get("shown"), self.left()               # shown：画面上每个标记写着几米；floats：各在哪、一百米以上的写着几米（screen_marker.where）
        self.floats = frame.get("floats", ())
        if frame.get("marker") or shown and not (judge is not None and judge(frame.get("rim") or [], shown)):
            self.marked.append(t)
        self.far_at = t


class Senses:
    """从画面上认东西的几样，换成照假画面念。"""
    watch, reader = Watch, Eyes

    def __init__(self, world):
        self.world = world

    def mounted(self, frame):
        return frame["mounted"] if frame["scene"] == "world" else None

    def scene(self, hands, frame):
        self.world.advance(.6)
        return self.world.scene


class Mob:
    def __init__(self, at, kind="", name=NAME, elite=False):
        self.at, self.kind, self.name, self.hp, self.shown = at, kind, name, 100., -math.inf
        self.bar = self.elite = elite                       # bar：被招惹过，顶着血条了。精英怪一来就顶着，自己追着人咬，离家三十米就不追了
        self.home, self.back = at, math.inf                 # back：倒下以后几时重生


class World:
    """一片平地，几群奇波，一个人。时间只在有人等、有人按键的时候往前走。
    奇波照实机上的样子：没招惹过的头上只有名牌，走近了才看得到；锁上半秒后身上停着一颗星，镜头跟着它；挨了一下，它和旁边的才冒出血条。
    锁没锁着，一秒都走四米四；闪一下窜出去四米多，接着按住就一直快跑。"""
    SEE_M, LOCK_M, HIT_M = 18., 22., 5.

    def __init__(self, *, gap=70., n=2, respawn=60., tier=5, height=lambda x, z: x * 0. + 10., each=2, lag=0., blow=25., spread=3., **land):
        self.blow, self.lock, self.lit = blow, None, math.inf       # 一下掉多少血；锁着哪只，星什么时候亮
        self.lag = lag                                      # 特殊奇波冒出来以后，图标晚几秒才亮
        self.data = GroundTests.land(height, solids=lambda x, z: [], **land)
        self.ground = ExactGround(self.data, 15., None)
        spots = [hunt_plan.Spot(f"xysg:{i}", "xysg", f"演示群{i}", gap * i - 50., 0., ((KIND, each),), respawn, site=f"群落{i}",
                                stands=tuple((gap * i - 50., spread * k, 10.) for k in range(each))) for i in range(n)]
        spots, pace = tuple(hunt_plan.with_ground(spots, self.data)), hunt_plan.Pace()
        self.plan = hunt_plan.HuntPlan("xysg", hunt_plan.Want((KIND,)), spots, pace, RATES, hunt_plan.forecast(spots, RATES, pace, swept=True), {})
        self.t, self.at, self.z, self.mounted, self.yaw = 5000., (-85., -60.), 25., True, 0.
        self.face, self.faces, self.stepped = 0., [(0., 0.)], 0.        # 人脸朝哪边；小地图箭头跟着它，晚半秒；这一回走了多久
        self.mobs = {spot.key: [Mob(at[:2]) for at in spot.stands] for spot in self.plan.spots}
        self.respawn, self.tier, self.levels = respawn, tier, (1, 2, 3, 4, 5)
        self.scene, self.hp, self.icon_blur, self.walking = "world", (100, 100, 100), False, None
        self.flown, self.landed, self.fought, self.violations, self.keys, self.drives = [], [], [], [], [], []
        self.extra = []                                     # 打了单子外的哪几只
        self.fly_says = self.land_says = None               # 不是 None 就飞不到、落不下来
        self.fly_near = 4.                                  # 飞到离落点这么近就算到了
        self.told_marks, self.marks_, self.asked, self.told, self.answers, self.hands_up = [], {}, [], [], dict(SAID), []
        self.drive_says = {}                                # 档位那两件事改成返回什么
        self.ahead_first = False                            # 锁定挑镜头正对着的，不是最近的
        self.unreadable = self.no_tags = False              # 没有血条的时候，说不准有没有（红绳、红花像血条）；连有没有名牌都看不出来
        self.misread, self.missed = lambda name: name, 0    # 名牌上的字认成什么；空挥了几下
        self.on_tick, self.seen_at = lambda: None, -math.inf        # 每走一步叫一次；图标第一次亮起来的时刻
        self.dashed, self.dashes = -math.inf, []            # 什么时候闪的；每回闪的时候人在哪
        self.alive = lambda: True                           # 任务还开着没有
        self.who, self.after_ride, self.swaps, self.blew = 1, (), [], []       # 谁在场；每回骑完坐骑换成谁，用完就不变；按过的换人键；每一刀是几号位挥的
        self.nav = NS(observe=lambda *a, **k: None, direction=NS(yaw=None),
                      exact_source=lambda region: self.ground, _exact_book=lambda: NS(value=self.z, sigma=1.))

    # ---- 时间和东西 ----

    def advance(self, seconds):
        assert self.t < 5000. + 4 * 3600., "假世界里已经过了四个小时，一定是哪里转不出来了"
        for _ in range(max(1, round(seconds / .1))):
            step = seconds / max(1, round(seconds / .1))
            self.t += step
            self.stepped = self.stepped + step if self.walking is not None and not self.mounted else 0.
            if self.stepped > .2:                           # 走起来人才转过去。站着转镜头，人不动
                self.face = (self.yaw + self.walking) % 360
            if self.face != self.faces[-1][1]:
                self.faces.append((self.t, self.face))
            if self.lock and self.lock.hp > 0 and not self.mounted:
                off = self.side(self.lock)
                self.yaw += max(-90. * step, min(90. * step, off - max(-DEAD, min(DEAD, off))))
            if self.walking is not None and not self.mounted:
                at = self.ahead((14. if self.t - self.dashed < .3 else 6.2 if self.dashed > -math.inf else 4.4) * step, self.walking)
                if not any(dist(m.at, at) < 1.2 for m in self.living()):        # 身子挡着，穿不过去
                    self.at = at
            for m in self.living():
                far = dist(m.at, self.at)
                if m.elite and not self.mounted and far > 2. and dist(m.home, self.at) < 30.:
                    m.at = tuple(a + (b - a) * min(1., 5.5 * step / far) for a, b in zip(m.at, self.at))
            for group in self.mobs.values():                # 每只从自己倒下算，各自重生
                for k, m in enumerate(group):
                    if m.back <= self.t:
                        group[k] = Mob(m.home)
            near = self.signs()
            for mob in near:
                self.marks_[id(mob)] = dict(id=str(id(mob)), region="xysg", **dict(zip("xy", self.data.pixel(*mob.at))), last=self.t, near_at=self.t,
                                            precise_hits=3, snap={"id": 1, **dict(zip("xy", self.data.pixel(*mob.at)))})
            if near and self.seen_at == -math.inf:
                self.seen_at = self.t
            self.on_tick()

    def ahead(self, metres, way=0.):
        a = math.radians(self.yaw + way)
        return self.at[0] + metres * math.sin(a), self.at[1] + metres * math.cos(a)

    def living(self):
        return [m for group in self.mobs.values() for m in group if m.hp > 0 and m.shown <= self.t]

    def side(self, mob, back=0.):
        """它在人的哪边；back 填 4 是在镜头的哪边，镜头在人后面四米。"""
        x, z = self.ahead(-back)
        return (math.degrees(math.atan2(mob.at[0] - x, mob.at[1] - z)) - self.yaw + 180) % 360 - 180

    def specials(self):
        return [m for m in self.living() if m.kind]

    def signs(self):
        """小地图上已经亮了图标的。打起来以后图标不显示，停手几秒才又亮。"""
        return [] if self.fought and self.t - self.fought[-1][0] < 4. and not self.mounted else [m for m in self.specials() if m.shown + self.lag <= self.t and dist(m.at, self.at) <= 95.]

    def put(self, key, at=None, kind="闪光", after=0.):
        mob = Mob(at or self.mobs[key][0].at, kind)
        mob.shown = self.t + after
        self.mobs[key].append(mob)
        return mob

    def key_here(self):
        return min(self.mobs, key=lambda key: min(dist(self.at, at[:2]) for at in next(s for s in self.plan.spots if s.key == key).stands))

    def frame(self):
        near, foes, tags, star, rare = self.signs(), [], [], None, []
        for m in self.living():
            far, side, held = dist(m.at, self.at), self.side(m, 4.), m is self.lock and self.t >= self.lit
            if far > 28. or abs(side) >= 42.:
                continue
            x, top = 960 + 960 * math.tan(math.radians(side)), 470. - 1056. / (far + 4.)
            rare += [x] if m.kind and far <= 10. else []            # 头上的 SPECIAL，十米内看得清
            if m.bar:
                foes.append(foe(size=143. / (far + 4.), x=x, y=top + 20, hp=m.hp, locked=held, kind="精英" if m.elite else "小怪"))
            else:
                tags += [((x, top), self.misread(m.name))] if far <= self.SEE_M else []
                star = (x, 470.) if held else star
        return dict(foes=None if self.unreadable and not foes else tuple(foes), tags=None if self.no_tags else tuple(tags), star=star, rare=tuple(rare),
                    icon=None if self.icon_blur else bool(near), marker=False, scene=self.scene, mounted=self.mounted,
                    hp=self.hp, active=self.who, in_battle=bool(foes), menu=self.scene != "world")          # 真的读数也是这样：看得见血条就算在打

    def target(self):
        """按一下锁定：锁着的解开，没锁着的锁上镜头里最近的。"""
        near = [m for m in self.living() if dist(m.at, self.at) <= self.LOCK_M and abs(self.side(m, 4.)) < 42.]
        self.lock = None if self.lock and self.lock.hp > 0 else min(near, key=lambda m: abs(self.side(m, 4.)) if self.ahead_first else dist(m.at, self.at), default=None)
        self.lit = self.t + .5

    def hit(self):
        self.blew.append((self.t, self.who))
        near = [m for m in self.living() if dist(m.at, self.at) <= self.HIT_M and abs(self.side(m)) < 60.]
        if not near:
            self.missed += 1
            return
        m = self.lock if self.lock in near else min(near, key=lambda m: dist(m.at, self.at))
        self.fought.append((self.t, dist(m.at, self.at)))
        if m.name != NAME:
            self.extra.append((self.t, m.name))
        if m.kind or self.signs() and self.t - self.seen_at > .4:
            self.violations.append((self.t, m.kind or m.name))
        m.hp = max(0., m.hp - self.blow)
        key = next(key for key, mobs in self.mobs.items() if m in mobs)
        for other in self.mobs[key]:
            other.bar |= dist(other.at, m.at) <= 10.
        if m.hp <= 0. and m.name == NAME and not m.kind:
            m.back = self.t + self.respawn

    # ---- 定位、标记 ----

    def state(self):
        x, y = self.data.pixel(*self.at)
        return NS(located=True, fix=True, region="xysg", x=x, y=y, m_per_px=self.data.scale, mounted=self.mounted, heading=self.arrow())

    def arrow(self):
        """小地图箭头：半秒以前人脸朝哪边，不是镜头朝哪边。"""
        return next(face for t, face in reversed(self.faces) if t <= self.t - .5 or t == 0.)

    def marks(self, region=None, include_suspect=False):
        return [dict(mark) for mark in self.marks_.values() if include_suspect or not mark.get("suspect")]

    def note_catch(self, id, how, text):
        self.told_marks.append((id, how, text))

    def say(self, id, how):
        self.told_marks.append((id, how))

    def clock(self):
        return self.t

    # ---- 飞和落 ----

    def fly(self, region, point, label, direct):
        goal = self.data.world(point.x, point.y)
        self.flown.append((label, goal, direct))
        if self.fly_says:
            self.advance(20.)
            return self.fly_says
        self.mounted, self.z = True, 25.
        if self.after_ride:
            self.who, self.after_ride = self.after_ride[0], self.after_ride[1:]
        try:
            while dist(self.at, goal) > self.fly_near:
                far = dist(self.at, goal)
                self.at = tuple(a + (b - a) * min(1., 2.7 / far) for a, b in zip(self.at, goal))
                self.advance(.3)
                self.nav.observe(None, True, 0)
        except RuntimeError as error:                       # 和 _backfill_point 一样：打断、受阻都是没飞到
            return False, str(error)
        return True, "已到达"

    # ---- 档位 ----

    def drive(self, hands, job):
        self.drives.append((type(job).__name__, getattr(job, "target", None)))
        assert not self.keys_held(), "开大地图之前手上不能还按着键"
        assert not any(hand.opened for hand in self.hands_up), "快手也要收起来：它一直看着战斗界面和付费的字"
        hot = self.fought and self.t - self.fought[-1][0] < 5.       # 停手几秒就脱战了，追着咬的精英除外
        self.advance(13.)
        if any(m.bar and (hot or m.elite) and dist(m.at, self.at) <= 12. for m in self.living()) and not self.mounted:
            return tier.Done(False, None, "", "游戏停在「战斗」，脱战后再试。")
        if type(job).__name__ in self.drive_says:
            return self.drive_says[type(job).__name__]
        if isinstance(job, tier.ReadTier):
            return tier.Done(True, (self.tier, self.levels))
        self.tier = job.target
        return tier.Done(True, self.tier)

    def keys_held(self):
        return any(hand.held for hand in self.hands_up)


def dist(a, b):
    return math.dist(a[:2], b[:2])


class Quick(Desk):
    """假的快手：键按下去，假世界里就有反应。时间和世界是同一个钟。"""
    plain, strange = True, None                 # 日服打了汉化的才问：假世界里的名字都读得懂

    def odd_name(self, odd):
        self.strange(odd)

    def __init__(self, world):
        self.world, self.opened, self.start0 = world, None, world.t
        super().__init__(lambda t: ((frame := world.frame()), not frame["mounted"] and not frame["menu"]))
        self.start = world.t
        self.touched = self._touch
        world.hands_up.append(self)

    @property
    def t(self):
        return self.world.t

    @t.setter
    def t(self, value):
        if value > self.world.t and value != 100.:
            self.world.advance(value - self.world.t)

    def stopped(self):
        return super().stopped() or ("" if self.world.alive() else "已经停下了：你点了停止，或者别的任务要用游戏。")

    def __enter__(self):
        assert not self.world.mounted, "骑着坐骑不能拿起快手"
        self.opened = True
        return self

    def __exit__(self, *_):
        self.release()
        self.opened = False

    def _touch(self, name, t, down):
        if name == "attack" and down:
            self.world.hit()
        if name.startswith("swap") and down:
            self.world.swaps.append((self.world.t, int(name[-1])))
            self.world.who = int(name[-1]) if self.world.hp[int(name[-1]) - 1] > 0 else self.world.who
        if name == "target" and down:
            self.world.target()
        if name in WAYS:
            self.world.walking, self.world.dashed = WAYS[name] if down else None, -math.inf
        if name == "dodge" and down:
            self.world.dashed = self.world.t
            self.world.dashes.append(self.world.at)

    def turn(self, degrees):
        if self._may():
            self.world.yaw = (self.world.yaw + degrees) % 360
            self.world.advance(.2)
        super().turn(degrees)


class Wings:
    """假的翅膀（KiboRouteTask._EggHands）：转、往前、升降、下坐骑。"""

    def __init__(self, world):
        self.world, self.lifts, self.blind, self.hangs, self.bumps, self.bump_m, self.held = world, [], 0, False, 0, 5., False
        self.pressed = 0.                           # 刚按的那一下升降了几米

    def sleep(self, seconds):
        self.world.advance(seconds)

    def where(self):
        if self.blind > 0:
            self.blind -= 1
            return None
        return self.world.data.pixel(*self.world.at)

    def yaw(self):
        return self.world.yaw

    def height(self):
        return self.world.z

    def seconds(self, way, metres):
        return press_seconds(metres, 9.)

    def turn(self, degrees):
        if self.world.mounted:                              # 刚下坐骑就转的转不成，又回到身子背后（12-23 实机，七回里六回）
            self.world.yaw = (self.world.yaw + degrees) % 360

    def forward(self, seconds):
        self.world.face = self.world.yaw % 360                # 往前走，坐骑的身子才转过来；悬着只转镜头，身子不动
        self.world.advance(seconds)
        if self.world.land_says != "挡住":
            self.world.at = self.world.ahead(max(0., 8.9 * (seconds - .2)))

    def lift(self, way, seconds):
        self.world.advance(seconds)
        moved = way * max(.1, 9. * (seconds - .22) if seconds > .45 else 20. * seconds ** 2)
        floor = self.world.data.surface.at(*self.world.at)
        self.lifts.append((way, round(self.world.z - floor, 1)))
        if way < 0 and self.bumps:                  # 说碰到东西了，其实还悬着（12-23 实机一趟里两回）
            self.bumps, self.world.z = self.bumps - 1, max(floor + self.bump_m, self.world.z + moved)
            return True
        self.pressed = abs(moved)
        self.held = way < 0 and self.world.z == floor                       # 本来就踩着地，按下去人没动：真的不说碰到，只说没动
        self.world.z = max(floor, self.world.z + moved)
        return self.world.z == floor and seconds >= 1.2 and not self.held   # 真的也是这样：短短按一下看不出碰没碰到地

    def idle(self):
        return self.held

    def gave_up(self):
        return False

    def sank(self):
        return self.pressed


    def dismount(self, going=None):
        self.world.advance(1.)
        if self.world.land_says != "下不来":
            self.world.landed.append((self.world.at, self.world.z - self.world.data.surface.at(*self.world.at)))
            self.world.mounted, self.world.z = False, self.world.data.surface.at(*self.world.at)
            self.world.yaw = self.world.face                  # 一下坐骑，镜头甩回身子背后（12-23 录像）

    def look_up(self, degrees):
        self.world.raised = getattr(self.world, "raised", 0.) + degrees
        self.world.advance(.2)

    def mounted(self):
        return self.world.mounted

    def note(self, **fields):
        pass

    def still(self, name):
        pass

    def touched(self):
        """右边写着「起飞 双击」：踩到地了。写着「降低高度」：还在天上，挂在下面的坐骑踩到地也这么写。没骑着、认不出是 None。"""
        self.world.advance(.2)
        return None if not self.world.mounted else not self.hangs and self.world.z <= self.world.data.surface.at(*self.world.at)

    def riding(self):
        return self.world.mounted


class Task:
    """假的跑图任务，只有端口要用的那几样。"""

    def __init__(self, world, folder):
        self.world, self.enabled, self.paused = world, True, False
        self.config = {hunt_hands.RISK: True, "前进键": "w", "发现后": "记录并停止"}
        world.alive = lambda: self.enabled
        self._child, self._run_summary, self._stall, self._game_lang = object(), RunSummary(), Mock(fired=False), "zh-CN"
        self._recorder = NS(folder=Path(folder), flight=Mock(), event=Mock())
        self.executor = NS(paused=False, blocked_by_pause=lambda: self.executor.paused)
        self.info, self.said, self.stop_at = {}, [], math.inf
        self._mark_teleport_ground, self._recall_kibo, self._hold_forward, self._check_kibo = Mock(), Mock(), Mock(), Mock()
        self._hint_text = Mock(return_value="开启骑乘轮盘长按T召出奇波Z")
        self._transfer_failures = 0
        self._tap = lambda key, seconds: self.taps.append((world.t, key, world.mounted))
        self.taps = []

    def pause(self):
        self.paused = True

    def unpause(self):
        self.paused = self.executor.paused = False

    def log_info(self, text, notify=False):
        self.said.append((text, notify))

    def info_set(self, key, value):
        self.info[key] = value

    def sleep(self, seconds):
        self.world.advance(max(.001, seconds))
        if self.world.t >= self.stop_at:
            self.enabled = False
        if not self.enabled:
            raise LaunchPaused("跑图已停止或授权已撤销")      # 真任务里先查到的就是它，不是 TaskDisabledException

    def _new_frame(self, seconds):
        self.world.advance(.05)
        return self.world.frame()


class Bench(unittest.TestCase):
    """端口接好、流程能走的一套。"""
    pets = False                                                         # pets：打的时候带着自己的奇波
    feet = False                                                         # feet：几十米以内的跑过去。别的用例查的是飞
    skims = False                                                        # skims：一百多米以内的贴着地骑过去
    make, drops = Task, False                                            # drops：飞到跟前就在半空下坐骑。落地的老用例查的是落到地上再下的那一套，现在是落不准的时候才用

    def setUp(self):
        self.enterContext(patch.object(hunt_hands, "DROP", self.drops))
        self.enterContext(patch.object(hunt_hands, "ON_FOOT", self.feet))
        self.enterContext(patch.object(hunt_hands, "ALONG", self.pets))
        self.enterContext(patch.object(hunt_hands.skim, "ON", self.skims))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "frames").mkdir()
        self.enterContext(patch("src.kibo.hunt_loop.os.fsync"))         # 存检查点要等硬盘，用例里不用等
        self.enterContext(patch.object(hunt_hands, "STATE", self.folder / "state.json"))
        self.enterContext(patch.object(work, "TIER_FILE", self.folder / "tier_read" / "now.json"))          # 读到的世界等级会记一笔，别写到用户那里
        self.enterContext(patch.object(farm_tally, "PATH", self.folder / "farm_tally.json"))           # 打倒几只也是：主人的统计照它画，还会传出去
        self.enterContext(patch.object(hunt_hands, "_swept_today", lambda: False))
        self.enterContext(patch.object(consent, "given", lambda kind, who: self.agreed))
        self.enterContext(patch.object(hunt_hands.capture_plan, "load", lambda: self.sizes))       # 本机有没有资料，用例都一样
        self.enterContext(patch.object(hunt_hands.battle_data, "load", lambda: self.facts))
        self.enterContext(patch.object(hunt_hands.roster, "load", lambda facts: NS(characters=self.owned)))       # 不读本机真的名单
        self.agreed, self.sizes, self.facts, self.owned = True, None, None, ()
        self.weigh = HuntPort.weigh                                     # 真的那个另外测；假世界里调高总是划算
        self.enterContext(patch.object(HuntPort, "weigh", lambda port, high: (True, "")))
        self.enterContext(patch.object(hunt_hands.Record, "picture", lambda record, frame, t: None))       # 假画面是字典，存不成图
        chance = play.random.Random
        self.enterContext(patch.object(play.random, "Random", lambda seed=None: chance(1 if seed is None else seed)))      # 手的快慢每次都一样，用例不碰运气

    def begin(self, world=None, order=None, **rules):
        self.world = world = world or World()
        self.enterContext(patch.object(hunt_hands.work, "drive", world.drive))
        self.task = self.make(world, self.folder)
        order = order or Order("xysg", LINES, **{"hours": 1., "low": 1, "anyway": True, "raise_first": True, "after": "stop", **rules})
        self.wings = Wings(world)
        self.hands = NS(quick=lambda: Quick(world), look=Mock(return_value=None), open=Mock(), frame=None, sleep=world.advance, read=lambda part: "")
        self.record = hunt_hands.Record(self.folder, clock=world.clock)
        self.addCleanup(self.record.close)
        code = next(code for code, row in SPECIES.items() if row[0] == OTHER)
        land = Land(world.data, others=tuple((*m.at, {code}) for group in world.mobs.values() for m in group if m.name != NAME and not m.elite))
        self.port = HuntPort(self.task, world.nav, world.state, world.fly, world.plan, land, order=order, record=self.record,
                             hands=self.hands, wings=lambda: self.wings, senses=Senses(world), marks=world, clock=world.clock,
                             told=getattr(world, "heard", lambda: False), sights=getattr(world, "sights", None), far=getattr(world, "sight", None))
        self.loop = hunt_hands.loop_for(self.task, order, world.plan, self.port)
        return self.port, self.loop

    def go(self, until=lambda: False, seconds=3600.):
        """推到 until 成立或者结束。问什么照 world.answers 答；答案是 None 就先不答。"""
        world, loop = self.world, self.loop
        end = world.t + seconds
        while not until():
            self.assertLess(world.t, end, f"走不到头：{loop.phase}，{loop.message}")
            wait = loop.step()
            self.assertEqual("", loop.trouble)
            if wait is None:
                return
            world.advance(wait)
            if loop.question and loop._answer is None and (choice := world.answers.get(loop.question.key)):
                world.asked.append(loop.question.key)
                if choice == "抓到了":
                    for mob in world.specials():
                        mob.hp = 0.
                loop.reply(choice)

    def rows(self):
        self.record.close()
        return [json.loads(line) for line in (self.folder / "hunt.jsonl").read_text(encoding="utf-8").splitlines()]

    def said(self):
        return "\n".join(text for text, _ in self.task.said)


class WholeLineTests(Bench):
    """飞、落、看清、打、等重生、下一处，从头走到尾。"""

    def test_goes_round_and_round(self):
        port, loop = self.begin(World(n=3, gap=64.))
        self.go(lambda: loop.meter.visits >= 5)
        world = self.world
        self.assertEqual(1, world.tier, "刷的时候在低档")
        self.assertEqual([], world.violations)
        self.assertEqual(10, loop.meter.kills)
        self.assertEqual([loop.plan.spots[i % 3].name in label for i, (label, *_) in enumerate(world.flown[:4])], [True] * 4, "照计划的顺序轮着去")
        stands = [at for spot in loop.plan.spots for at in spot.stands]
        for at, high in world.landed:
            self.assertTrue(9. <= min(dist(at, s) for s in stands) <= 28., "落在旁边，不落在它们头上")
            self.assertTrue(1. <= high <= 4., f"离地两三米才下坐骑，现在 {high}")
        self.assertLessEqual(world.missed, len(world.fought) // 2, "走到跟前才打")
        loop.stop()
        self.go()
        self.assertEqual((5, "done"), (world.tier, loop.phase), "结束时把档位调回去")
        self.assertFalse(world.keys_held())
        self.assertTrue(all(hand.opened is False for hand in world.hands_up), "快手都收好了")

    def test_stop_in_the_middle_of_a_fight(self):
        """打到一半按停止：停手、跑开、快手收好，再开大地图把档位调回去。"""
        port, loop = self.begin(World(n=1, each=3))
        self.go(lambda: self.world.fought)
        blows = len(self.world.fought)
        loop.stop()
        self.go()
        self.assertEqual((5, "done", blows), (self.world.tier, loop.phase, len(self.world.fought)))
        self.assertIn("你按了停止", loop.message)

    def test_same_spot_again_is_not_flown_to(self):
        """只有一处的：打完就站在旁边等重生，不用再飞一趟。"""
        port, loop = self.begin(World(n=1))
        self.go(lambda: loop.meter.visits >= 3)
        self.assertEqual(1, len(self.world.flown))
        self.assertEqual(6, loop.meter.kills)
        self.assertEqual([], self.world.violations)

    def test_back_when_the_last_one_is_and_all_are_out_before_the_first_blow(self):
        """四只先后倒下：照末一只倒下算，不照走开的那一刻算。再晚三秒才算到点，站着看满六秒，四只都出来了、小地图也看清了才动手，一只都不会在打着的时候冒出来。"""
        self.enterContext(patch.object(hunt_hands, "ALONG", True))
        port, loop = self.begin(world := World(n=1, each=4, blow=100., spread=13.))
        fell = {}
        world.on_tick = lambda: [fell.setdefault(m.back, world.t) for m in world.mobs["xysg:0"] if m.hp <= 0.]
        self.go(lambda: loop.meter.visits >= 1)
        last = max(fell.values())
        self.assertAlmostEqual(last + port.zero + loop.spot.respawn_s + hunt_loop.LAST_S, loop.run["due"][loop.spot.key], delta=1.)
        self.go(lambda: loop.meter.visits >= 2)
        again = sorted(fell.values())[4]
        self.assertGreater(again, last + loop.spot.respawn_s + hunt_loop.LAST_S + hunt_hands.WAITED_S)
        self.assertEqual((8, []), (len(fell), world.violations))

    def test_every_visit_starts_with_a_fresh_hand(self):
        """上一群看到过什么、数到几只，不能带到下一群。"""
        port, loop = self.begin(World(n=2, gap=45.))
        self.go(lambda: loop.meter.visits >= 3)
        self.assertGreaterEqual(len(self.world.hands_up), 3)

    def test_the_record_shows_what_happened(self):
        port, loop = self.begin(World(n=1))
        self.go(lambda: loop.meter.visits >= 1)
        port.close()
        rows = self.rows()
        self.assertTrue({"look", "job", "say"} <= {key for row in rows for key in row})
        jobs = [row for row in rows if "job" in row]
        self.assertEqual(["read_tier", "locate", "set_tier", "go"], [row["job"] for row in jobs[:4]])
        self.assertTrue(all("seconds" in row and "ok" in row for row in jobs))
        fight = [row for row in rows if "press" in row]
        self.assertTrue(fight and all(row["fight"] == 1 for row in fight))
        self.assertGreater(fight[0]["t"], jobs[3]["t"], "打的那一段和前后用的是同一个钟")
        text = (self.folder / "hunt.md").read_text(encoding="utf-8")
        self.assertIn("演示群0", text)
        self.assertIn("2 只", text)
        self.assertNotIn(b"\r", (self.folder / "hunt.md").read_bytes())


class UnprovokedTests(Bench):
    """2026-12-22 第一次实机：三只就在十二米外，头上只有名牌、没有血条，数成了零，一下没打就走了。"""

    def test_walks_to_where_they_live_and_is_done_in_seconds(self):
        """落点上看不到它们：先走到站位跟前再找。第一档一下倒一只，打完马上去下一处，不多等。"""
        world = World(n=2, each=3, blow=100., gap=45.)
        world.SEE_M = 9.
        port, loop = self.begin(world)
        self.go(lambda: loop.phase == "watch")
        came = world.t
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(([], 3, 3), (world.violations, loop.meter.kills, len(world.fought)))
        self.assertLess(world.t - came, 25.)
        self.assertLess(world.t - world.fought[-1][0], 6.5, "打够了数，原地转完一圈，再按一下锁定找找远处的，就走")
        self.assertAlmostEqual(3., loop.meter.seen, msg="一共看到三只，记账也是三只")

    def test_other_kinds_nearby_do_not_get_in_the_way(self):
        """主人 2026-12-23：打到别的普通的没关系，只避开特殊的。旁边站着别的种类，单子上的照样一只不少地打完；别的不专门去打，也不算在只数里。"""
        for near in (((-57., 1.), (-44., 2.)), ((-52., 1.), (-48., 2.))):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=1, each=2)
            world.mobs["xysg:0"] += [Mob(at, name=OTHER) for at in near]
            port, loop = self.begin(world)
            self.go(lambda: loop.meter.visits >= 1 or "跳过" in loop.message)
            with self.subTest(near=near):
                self.assertEqual([], world.violations)
                self.assertEqual([0.] * 2, [max(0., m.hp) for m in world.mobs["xysg:0"] if m.name == NAME])
                self.assertIn(loop.meter.kills, (2, 3, 4))      # 旁边那两只的名字还没认准就顺手打了的，也会数进去：老毛病，血条上不写名字。模拟八百场，数多数少的场次新旧一样

    def test_two_lines_living_in_one_place(self):
        """单子上的两系住在一处：两种都打，去一次就都算去到了，账分开记。"""
        code = next(code for code, row in SPECIES.items() if row[0] == OTHER)
        lines = (*LINES, hunt_plan.Line(OTHER, (code,)))
        world = World(n=1, each=3)
        world.plan = replace(world.plan, want=replace(world.plan.want, codes=(KIND, code), lines=lines),
                             spots=tuple(replace(s, members=((KIND, 2), (code, 1))) for s in world.plan.spots))
        world.mobs["xysg:0"][2].name, group = OTHER, world.mobs["xysg:0"]
        port, loop = self.begin(world, Order("xysg", lines, hours=1., low=1, anyway=True))
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual([0., 0., 0.], [max(0., m.hp) for m in group])
        self.assertEqual(([], {OTHER}), (world.violations, {name for _, name in world.extra}))
        self.assertEqual([(NAME, 1, 2, 0), (OTHER, 1, 1, 0)], [(row.name, row.spots, row.kills, row.found) for row in loop.lines()])

    def test_a_group_that_is_spread_out(self):
        """站位拉开四十米：在第一个站位看不到最远那只，打完近的接着走过去找。"""
        world = World(n=1, each=3, spread=20.)
        world.SEE_M = world.LOCK_M = 13.
        port, loop = self.begin(world)
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(([], 3), (world.violations, loop.meter.kills))

    def test_an_elite_that_joins_in(self):
        """目标群还在，巡逻的精英怪自己冲上来打人。没有资料、分不清是不是单子上的：也打，打完了照样去下一处；数出来的不会比刷新点多。锁定先挑谁都一样。"""
        for ahead in (True, False):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=2, each=2, gap=45.)
            world.ahead_first = ahead
            port, loop = self.begin(world)
            self.go(lambda: loop.phase == "watch")
            wild = Mob((-55., 8.), name="野猪", elite=True)          # 冲过来就挡在人和要打的中间
            world.mobs["xysg:0"].append(wild)
            with self.subTest(ahead=ahead):
                self.go(lambda: loop.meter.visits >= 1)
                self.assertEqual((2, 0.), (loop.meter.kills, max(0., wild.hp)))
                self.go(lambda: loop.meter.visits >= 2)
                self.assertEqual(([], ""), (world.violations, loop.trouble))

    def test_nobody_home_is_known_soon(self):
        """还没重生：站位跟前转满一圈，没有名牌、锁也锁不上，就是没有。红绳红花让血条说不准的，不能把整处作废。"""
        world = World(n=1)
        world.mobs["xysg:0"], world.unreadable = [], True
        port, loop = self.begin(world)
        self.go(lambda: loop.phase == "watch")
        came = world.t
        self.go(lambda: port.fight and port.fight.sight() == 0)
        self.assertLess(world.t - came, 20.)
        self.go(lambda: loop.phase == "travel")
        self.assertIn("没有重生", loop.message)
        self.assertEqual([], world.fought)

    def test_a_passing_elite_during_the_wait_is_fought_off(self):
        """清完了在旁边等重生，一只巡逻的精英怪冲上来咬：也打，打完接着等。不算「没打成」。"""
        world = World(n=1, each=2, respawn=600., blow=100.)
        port, loop = self.begin(world)
        self.go(lambda: loop.phase == "rest")
        for k in range(3):
            wild = Mob((-50. + 12. * (-1) ** k, 14.), name="野猪", elite=True)
            world.mobs["xysg:0"].append(wild)
            end = world.t + 90.
            self.go(lambda: world.t > end)
            world.mobs["xysg:0"].remove(wild)
        self.go(lambda: loop.phase == "rest")
        self.assertEqual((0, 0., []), (loop._skips, max(0., wild.hp), world.violations))

    def test_back_sooner_than_the_data_says(self):
        """资料写六百秒才重生，两百秒就回来了：等的时候看到名牌就去打，不站在旁边等满。单子上没有的不算。"""
        for name in (NAME, OTHER):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=1, each=2, respawn=600., blow=100.)
            port, loop = self.begin(world)
            self.go(lambda: loop.phase == "rest")
            back = world.t + 200.
            world.mobs["xysg:0"] = [Mob(at, name=name) for at in ((-50., 0.), (-50., 3.), (-46., 1.), (-54., 1.))]
            for mob in world.mobs["xysg:0"]:
                mob.shown = back
            self.go(lambda: len(world.fought) > 2 or world.t > back + 120.)
            with self.subTest(name=name):
                self.assertEqual((name == NAME, []), (len(world.fought) > 2, world.violations))

    def test_one_that_comes_back_while_it_waits(self):
        """在旁边等的时候冒出来了：看清两秒没有特殊奇波，接着打。"""
        world = World(n=1, each=2)
        for mob in world.mobs["xysg:0"]:
            mob.shown = world.t + 100.
        port, loop = self.begin(world)
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(([], 2), (world.violations, loop.meter.kills))
        self.assertGreaterEqual(world.fought[0][0], world.mobs["xysg:0"][0].shown + 2.)

    def test_bars_that_cannot_be_read_do_not_stop_it(self):
        """血条一直说不准：名牌、锁定的星看得清，照样打。"""
        world = World(n=1, blow=100.)
        world.unreadable = True
        port, loop = self.begin(world)
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(([], 2), (world.violations, loop.meter.kills))

    def test_names_that_cannot_be_read_are_not_called_empty(self):
        """名牌看得到，字一直认不出来：普通的都打，不用等认出名字。"""
        for beside in (True, False):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=2)
            world.misread = lambda name: "石"
            for spot in ("xysg:0", "xysg:1") if beside else ():
                at = world.mobs[spot][0].at
                world.mobs[spot].append(Mob((at[0], at[1] - 15.), name=OTHER))
            port, loop = self.begin(world)
            with self.subTest(beside=beside):
                self.go(lambda: loop.meter.visits)
                self.assertGreater(len(world.fought), 0)
                self.assertEqual([], world.violations)

    def test_near_but_there_is_a_ditch_in_between(self):
        """就在旁边二十来米，中间隔着一道沟：不能当成「已经到了」，照样飞到落点。"""
        for ditch in (0., 30.):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=1, height=lambda x, z: x * 0. + 10. - ditch * ((x > -40.) & (x < -37.)))
            port, loop = self.begin(world)
            world.at, world.mounted, world.z = (-28., 0.), False, 10.
            with self.subTest(ditch=ditch):
                self.assertTrue(port._go(place=world.plan.spots[0].where, spot="xysg:0").ok)
                self.assertEqual(ditch > 0, bool(world.flown))

    def test_only_the_listed_ones_are_counted(self):
        """普通的都打，不挑种类；只数只算单子上的：挨着的别的种类不专门去打，算进来就永远数不够。"""
        for near, usual, count in ((None, 1., 2), (8., 1., 2)):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=1, each=2)
            port, loop = self.begin(world)
            beside = max(at[0] for at in world.plan.spots[0].stands) + near if near else None
            port.land = replace(port.land, usual=((beside, world.plan.spots[0].stands[0][1], usual),) if near else ())
            self.go(lambda: port.fight)
            one = port.fight
            with self.subTest(near=near, usual=usual):
                self.assertEqual((True, True, False, count), (one.heads.free, one.grand, one.heads.mixed, one.count))

    def test_tells_the_fight_what_is_on_the_list(self):
        """单子上的是哪几种、哪几种本来就是精英、这一处单子上的精英血条上是什么圆标，都要交给打的那一段。没有资料的不说。"""
        rank = {NAME: ("精英", ("风", "光")), OTHER: ("精英", ("暗",))}
        for known in (True, False):
            (self.folder / "state.json").unlink(missing_ok=True)
            self.facts = NS(custom_stage=lambda rows: NS(enemies=[NS(rank=(row := rank.get(rows[0][0], ("小怪", ("木",))))[0], elements=row[1])])) if known else None
            port, loop = self.begin(World(n=1, each=2))
            self.go(lambda: port.fight)
            with self.subTest(known=known):
                self.assertEqual((port.names.wanted, {NAME, OTHER} if known else set()), (port.fight.heads.names.first, port.fight.heads.names.big))
                self.assertEqual({frozenset({2, 8})} if known else None, port.fight.badges)

    def test_what_it_learnt_goes_on_to_the_next_spot(self):
        """谁够得着远处，一趟里只试一回：每一场用的是同一份。"""
        port, loop = self.begin(World(n=2, each=1, gap=60.))
        port.arms, seen = Arms(), []
        self.world.on_tick = lambda: port.fight is not None and port.fight.arms not in seen and seen.append(port.fight.arms)
        self.go(lambda: loop.meter.visits >= 2)
        self.assertEqual([port.arms], seen)

    def test_whoever_is_named_fights_at_every_spot(self):
        """骑一趟坐骑，在场的就换了人（12-23 实机三趟都是）：每一处都看，不是她才换。不指定的一个换人键都不按。"""
        for who, swaps, fought in ((2, [2, 2], {2}), (hunt_hands.HERE, [], {1, 2, 3})):
            world = World(n=3, gap=64.)
            world.after_ride = (1, 2, 3)
            port, loop = self.begin(world, who=who)
            port._members = Mock(return_value=((), "没认清"))
            self.go(lambda: loop.meter.visits >= 3)
            with self.subTest(who=who):
                self.assertEqual(2 * (who == 2), port._members.call_count, "点名了的，也看两眼她带着谁")
                self.assertEqual((swaps, fought), ([slot for _, slot in world.swaps], {slot for _, slot in world.blew}))
                self.assertEqual(([], 6), (world.violations, loop.meter.kills))
                self.assertNotIn("谁上场打", self.said())
            loop.stop()
            self.go()
            self.record.close()

    def crew(self, *rows, **more):
        """名单里有这几个人 (编号, 名字, 几级, 普攻几级, 装备)；编队页上站着的就是前三个。端口接好以后再叫：敌人的圆标不用这份资料。"""
        self.facts = NS(attack=lambda level: 10. * level)
        self.owned = tuple(OwnedCharacter(id, name, level, skills={"普攻": skill} if skill else {}, gear=gear) for id, name, level, skill, gear in rows)
        return tuple(row[:3] for row in rows[:3])

    def test_the_best_trained_one_is_picked_for_the_whole_trip(self):
        """主人 2026-12-25：打之前用练度最高的。单子写自动的，落了地看一回编队页，挑一个用一整趟，说一句挑了谁、为什么。"""
        world = World(n=3, gap=45.)
        world.after_ride = (1, 3, 1)
        port, loop = self.begin(world)
        members = self.crew((1, "甲", 80, 5, 0), (2, "乙", 100, 11, 12), (3, "丙", 82, 5, 0))
        port._members = Mock(return_value=(members, ""))
        self.go(lambda: loop.meter.visits >= 3)
        port._members.assert_called_once_with()
        self.assertEqual(({2}, []), ({slot for _, slot in world.blew}, world.violations))
        self.assertEqual([True], [loud for text, loud in self.task.said if text == "打群落：谁上场打：这一趟用 2 号位的乙（100 级、普攻 11 级、装备 +12），队里她练度最高。"])

    def test_not_sure_who_they_are_nobody_is_swapped(self):
        """没看过名单、编队页没认清、名单里没有的：谁在场谁打，说一次。写着谁在场谁打、几号位的，看都不看。"""
        some = (1, "甲", 80, 5, 0), (2, "乙", 100, 11, 12)
        for owned, members, who, looks, said in (((), (), 0, 0, "先看一遍角色和背包"), (some, (), 0, 2, "没认清某某，挑不出来"), (some, ((1, "甲", 80), (2, "乙", 100), (9, "新来的", 1)), 0, 1, "还没有新来的，挑不出来"),
                                                 (some, (), hunt_hands.HERE, 0, "")):
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=2, gap=45.)
            self.facts = None
            port, loop = self.begin(world, who=who)
            self.crew(*owned)
            port._members = Mock(return_value=(members, "没认清某某"))
            self.go(lambda: loop.meter.visits >= 3)
            with self.subTest(said=said):
                self.assertEqual((looks, [], 0), (port._members.call_count, world.swaps, port.who))
                self.assertEqual(int(bool(said)), sum(said in text for text, _ in self.task.said if "谁上场打" in text))
            self.record.close()

    def test_which_of_the_three(self):
        close, best = hunt_hands.FAR_HEROES, lambda *rows: hunt_hands.strongest(self.crew(*rows), {one.id: one for one in self.owned}, self.facts)
        far = min(close)
        self.assertEqual(1, best((1, "甲", 100, 11, 12), (2, "乙", 82, 5, 0), (3, "丙", 80, 5, 2))[0])
        self.assertEqual((3, "3 号位的丙（96 级、普攻 11 级、装备 +12），练度和甲差不多，又够得着远处"), best((1, "甲", 100, 11, 12), (2, "乙", 99, 11, 12), (far, "丙", 96, 11, 12)))
        self.assertEqual(1, best((1, "甲", 100, 11, 12), (2, "乙", 99, 11, 12), (far, "丙", 80, 5, 0))[0], "差得多的，够得着远处也不用")
        self.assertEqual(2, best((1, "甲", 80, 11, 9), (2, "乙", 90, None, None), (3, "丙", 70, 11, 9))[0], "有人没填的那几样，三个人都不比")
        self.assertEqual((0, "没看清她们各是几级"), best((1, "甲", None, 1, 0), (2, "乙", 90, 1, 0), (3, "丙", 70, 1, 0)))

    def test_reads_the_team_page(self):
        """三个站位都认得、连着两眼一样才算；看完一定回到大世界。有一个认不出的不算，也不用再看第二回。"""
        from src.kibo.growth import read
        page = lambda *ids: dict(page="编队", members=[dict(hero=id and dict(id=str(id), name=f"某{id}", level=60 + id), kibo=None) for id in ids], why={} if all(ids) else {"members": "第 2 位的角色没认出来"})
        for pages, found, why, picks in (([page(1, 2, 3)] * 2, ((1, "某1", 61), (2, "某2", 62), (3, "某3", 63)), "编队页没看清", 0), ([page(1, 0, 3)] * 2, (), "第 2 位的角色没认出来", 0),
                                         ([dict(page=None, members=[], why={"page": "画面不是编队页"})] * 6, (), "画面不是编队页", 2)):
            port, loop = self.begin(World(n=1))
            self.hands.picture, self.hands.boxes, went, left = Mock(), Mock(), [], iter(pages)
            with self.subTest(why=why), patch.object(read, "_local", lambda: NS(data=object())), patch.object(read, "read_team", lambda frame, boxes, know: next(left)), \
                    patch.object(hunt_hands.work, "go", lambda hands, need: went.append(need)):
                self.assertEqual((found, why), port._members())
                self.assertEqual((["team", (*hunt_hands.WORLD, "battle", "boss_battle")], picks), (went, port.picks))
        with patch.object(read, "_local", lambda: NS(data=object())), patch.object(hunt_hands.work, "go", side_effect=[Halted("战斗中不能调编队。"), "world"]):
            self.assertEqual(((), "战斗中不能调编队"), port._members())
        pages, went = page(1, 2, 3), Mock(side_effect=["team", Halted("输入已执行，随后未识别到文字，没有再动，先停下了。"), "world"])
        port, loop = self.begin(World(n=1))
        self.hands.picture, self.hands.boxes = Mock(), Mock()
        with patch.object(read, "_local", lambda: NS(data=object())), patch.object(read, "read_team", lambda frame, boxes, know: pages), patch.object(hunt_hands.work, "go", went):
            self.assertEqual(3, len(port._members()[0]), "关页那一眼没认出来：再看一回，认清的三个人不丢")

    def dressing(self, *does, **more):
        """假的衣柜：dress() 照 does 一样一样来，是错误就抛。返回 (端口, 衣柜, 开关过哪些页)。"""
        port, _ = self.begin(World(n=1), dress=True, **more)
        robe, went = Mock(), []
        robe.owed.return_value = ("", None)
        robe.dress.side_effect = list(does)
        self.enterContext(patch.object(port, "_wardrobe", lambda go_on=lambda: None: (setattr(robe, "go_on", go_on), robe)[1]))
        self.enterContext(patch.object(hunt_hands.work, "go", lambda hands, need: went.append(need)))
        self.proven = "aaaa"
        self.enterContext(patch.object(hunt_hands.account, "proven", lambda: self.proven))
        self.world.mounted = False
        return port, robe, went

    def test_dressing_needs_to_know_whose_it_is(self):
        """只当还是上次那个号的、自己的奇波收不回来的：编队一下都不碰，说清楚为什么，照样打。"""
        port, robe, went = self.dressing()
        self.proven = ""
        port._dress()
        self.proven = "aaaa"
        with patch.object(port, "_kibo_in", return_value=False):
            port._dress()
        robe.dress.assert_not_called()
        self.assertIn("编队没换成（自己的奇波收不回来），照现在的队伍打", self.said())
        robe.owed.return_value = ("源千代带着夜猫鸮", {})
        self.assertTrue(port.owes())
        self.proven = ""
        self.assertFalse(port.owes(), "收尾时也一样")
        self.assertIn("开跑前是：源千代带着夜猫鸮", port.owed())

    def test_consent_to_dress_taken_back(self):
        """开跑以后、换到一半、换回去到一半收回「换编队」的同意：马上停手，只把那一页退出来，账留着，结束那句里说。"""
        port, robe, went = self.dressing()
        self.agreed = False
        port._dress()
        robe.dress.assert_not_called()
        self.agreed = True

        def half(*_, **__):
            robe.go_on()
            self.agreed = False
            robe.go_on()
        port, robe, went = self.dressing()
        robe.dress.side_effect = half
        port._dress()
        port._dress()
        self.assertEqual((1, 1, 1), (robe.dress.call_count, robe.leave.call_count, len(went)))
        robe.go_on()                                # 退出来的那几下不再问同意
        self.assertIn("编队没换成（你收回了「换编队」的同意），照现在的队伍打", self.said())
        robe.owed.return_value = ("源千代带着夜猫鸮", {})
        self.assertFalse(port.owes())
        self.assertEqual("编队没换回去（你收回了「换编队」的同意），开跑前是：源千代带着夜猫鸮。想让软件换回去，打开「开跑前替我换编队」再打一回，等不及就自己换一下。", port.owed())
        self.agreed = True
        port, robe, went = self.dressing()
        robe.owed.return_value, robe.undress.side_effect = ("源千代带着夜猫鸮", {}), half
        got = port._undress()
        self.assertEqual((False, "你收回了「换编队」的同意", 1, 1), (got.ok, got.note, robe.leave.call_count, len(went)))
        robe.go_on()

    def test_logged_in_again_while_dressing(self):
        """开着编队页的时候掉线、重新登了进去：手上那本账是原来那个号的，马上停手。认准还是同一个号，再从头来；别的号不动。"""
        def again(*_, **__):
            robe.go_on()
            self.proven = ""
            robe.go_on()
        port, robe, went = self.dressing()
        robe.dress.side_effect = again
        port._dress()
        self.assertEqual((1, 1, 1), (robe.dress.call_count, robe.leave.call_count, port.undressed))
        self.assertEqual("游戏重新登进去过，还没认准是不是原来那个号", port.unrobed)
        robe.owed.return_value = ("源千代带着夜猫鸮", {})
        self.assertFalse(port.owes())
        self.proven = "aaaa"
        self.assertTrue(port.owes())
        robe.undress.side_effect = again
        got = port._undress()
        self.assertEqual((False, "游戏重新登进去过，还没认准是不是原来那个号"), (got.ok, got.note))
        self.assertTrue(port._undress().ok, "认不准的不动")
        self.assertEqual(1, robe.undress.call_count)

    def test_dressing_before_the_first_place(self):
        """开跑前换好编队：一趟一回，就用换上来的那一位，不再另外挑人；先收好自己的奇波，关掉那一页才走。"""
        done = dict(slot=3, changed=["「寒悠悠」替「兰香子」上场"], team=[dict(id=1, name="甲"), None, dict(id=101003, name="寒悠悠")])
        port, robe, went = self.dressing(done)
        port.along = True
        with patch.object(port, "_kibo_in", return_value=True) as stow:
            port._dress()
            port._dress()
            stow.assert_called_once()
        self.assertEqual((1, 3, 0, False, [(*hunt_hands.WORLD, "battle", "boss_battle")]), (robe.dress.call_count, port.who, port.picks, port.along, went))
        robe.leave.assert_called_once()
        self.assertIsNone(robe.dress.call_args.kwargs["fixed"])
        self.assertIn("这一趟用 3 号位的寒悠悠打。换好了：「寒悠悠」替「兰香子」上场。打完替你换回去", self.said())

    def test_dressing_keeps_the_seat_he_chose(self):
        done = dict(slot=2, changed=[], team=[dict(id=1, name="甲"), dict(id=2, name="乙"), None])
        port, robe, _ = self.dressing(done, who=2)
        port._dress()
        self.assertEqual((1, 2), (robe.dress.call_args.kwargs["fixed"], port.who))
        port, robe, _ = self.dressing(done, who=hunt_hands.HERE)
        port._dress()
        robe.dress.assert_not_called()

    def test_dressing_failed_goes_on_with_what_he_has(self):
        """换不成不耽误打：试两回，还不成就说清楚为什么，照现在的队伍打。关页照样做。"""
        port, robe, went = self.dressing(hunt_hands.outfit.Astray("筛选里没看到「雷属性」"), RuntimeError("坏了"), Halted("画面没认出来。"))
        for _ in range(5):
            port._dress()
        self.assertEqual((2, 2, 2), (robe.dress.call_count, len(went), port.picks))
        self.assertIn("编队没换成（坏了），照现在的队伍打", self.said())

    def test_dressing_waits_for_him(self):
        """换到一半他切走了：抛出去等他，那一回不算用掉。他按了暂停的也一样；按了停止的，先退出编队再抛，后面收尾才开得了大地图。"""
        port, robe, _ = self.dressing(work.Away(work.AWAY))
        with self.assertRaises(work.Away):
            port._dress()
        self.assertEqual(2, port.undressed)
        port, robe, _ = self.dressing(Halted("已经停下了：你点了停止。"))
        self.task.paused = self.task.executor.paused = True
        with self.assertRaises(Halted):
            port._dress()
        self.assertEqual((2, 0), (port.undressed, robe.leave.call_count))
        port, robe, _ = self.dressing(Halted("你按了停止"))
        self.loop.stop()
        with self.assertRaises(Halted):
            port._dress()
        robe.leave.assert_called_once()

    def test_signed_out_while_dressing(self):
        """号被别的机器挤下来：整趟停下，一下都不再点，也不当成没换成接着打。"""
        port, robe, went = self.dressing(work.SignedOut("你的号在别处登录了"))
        with self.assertRaises(work.SignedOut):
            port._dress()
        self.assertEqual(([], 0), (went, robe.leave.call_count))

    def test_undressing(self):
        """收尾那一件：没欠的不做；换不回去的说为什么；骑着的先下来，点过一回停止的照样下得来。"""
        port, robe, went = self.dressing()
        self.assertFalse(port.owes())
        self.assertEqual("", port.owed())
        robe.owed.return_value = ("源千代带着夜猫鸮、兰香子带着黑白无安", {})
        self.assertTrue(port.owes())
        robe.undress.side_effect = ["编队已经换回开跑前的样子", hunt_hands.outfit.Astray("「夜猫鸮」没换回去")]
        self.loop.stop()
        self.world.mounted = True
        self.assertTrue(port._undress().ok)
        self.assertFalse(self.world.mounted)
        self.assertIn("编队已经换回开跑前的样子", self.said())
        got = port._undress()
        self.assertEqual((False, "「夜猫鸮」没换回去"), (got.ok, got.note))
        with patch.object(port, "_kibo_in", return_value=False):
            self.assertFalse(port._undress().ok)
        port.unrobed = got.note
        self.assertEqual("编队没换回去（「夜猫鸮」没换回去），开跑前是：源千代带着夜猫鸮、兰香子带着黑白无安。下次开跑先替你换回去，等不及就自己换一下。", port.owed())
        self.assertEqual((2, 2), (robe.leave.call_count, len(went)))
        port._let_finish()                                                               # 点过一回停止的，照样做完
        self.loop.stop()
        with self.assertRaises(Halted):                                                  # 又点一回：马上放手
            port._let_finish()

    def test_the_real_wardrobe(self):
        """真的衣柜接得上：账跟着号走，一步一问的是端口给的那一个。"""
        port, _ = self.begin(World(n=1), dress=True)
        with patch.object(hunt_hands.outfit, "FILE", self.folder / "outfit.json"):
            robe = port._wardrobe(port._let_finish)
            self.assertEqual((hunt_hands.account.proven() or hunt_hands.account.at().tag, port._let_finish, ("", None)), (robe.who, robe.go_on, robe.owed()))
            self.assertEqual("", port.owed())
            self.assertFalse(port.owes())

    def test_looking_through_the_squads_is_not_a_hang(self):
        """看四队一两分钟不出声：每一下都报平安，不然看门狗满三分钟就把整趟停了。"""
        port, robe, _ = self.dressing()
        port.task._stall = Mock()
        port._dress_on("aaaa", lambda: None)
        port.task._stall.beat.assert_called_once_with()

    def test_another_squad_needs_its_own_leave(self):
        """换到他编好的另一队，又单独点一次头。没点过的、不换编队的，单子写着也不挑。"""
        for leave, order, want in ((("打群落", "换编队", "换小队"), dict(dress=True, squads=True), True), (("打群落", "换编队"), dict(dress=True, squads=True), False),
                                   (("打群落", "换小队"), dict(dress=True, squads=True), False), (("打群落", "换编队", "换小队"), dict(dress=True), False)):
            with self.subTest(leave=leave, order=order), patch.object(hunt_hands.consent, "given", lambda kind, who: who in leave), \
                    patch.object(hunt_hands, "read_order", return_value=replace(self.begin(World(n=1))[0].order, **{"dress": False, "squads": False, **order})):
                got = hunt_hands.begin(Mock())
                self.assertEqual(want, got.squads)
                self.assertEqual("换编队" in leave and order["dress"], got.dress)

    def test_not_undressing_without_leave(self):
        """这张单子不换编队、没点过头的，欠着也不动，只说一声。"""
        port, robe, _ = self.dressing()
        robe.owed.return_value = ("源千代带着夜猫鸮", {})
        self.agreed = False
        self.assertFalse(port.owes())
        self.agreed, port.order = True, replace(port.order, dress=False)
        self.assertFalse(port.owes())
        self.assertIn("打开「开跑前替我换编队」再打一回", port.owed())
        robe.owed.side_effect = hunt_hands.outfit.Astray("记着编队原来什么样的那份打不开")
        self.assertEqual("记着编队原来什么样的那份打不开。", port.owed())

    def test_abroad_the_team_is_left_alone(self):
        """外服那几页的字没核对过：不换。"""
        with patch.object(Task, "_game_lang", "ja", create=True):
            world = World(n=1)
            task = Task(world, self.folder)
            task._game_lang = "ja"
            with patch.object(self, "make", lambda *_: task):
                port, _ = self.begin(world, dress=True)
        self.assertEqual(0, port.undressed)

    def test_attacked_while_the_team_page_is_open(self):
        """开着编队页时精英怪打过来，关掉以后是战斗画面：也算关掉了，认清的三个人照用，这一处不能算到不了。"""
        from src.kibo.growth import read
        page = dict(page="编队", members=[dict(hero=dict(id=str(id), name=f"某{id}", level=60), kibo=None) for id in (1, 2, 3)], why={})

        def go(hands, need):
            if need != "team" and "battle" not in need:
                raise Halted("游戏停在「战斗」。")
        port, loop = self.begin(World(n=1))
        self.hands.picture, self.hands.boxes = Mock(), Mock()
        with patch.object(read, "_local", lambda: NS(data=object())), patch.object(read, "read_team", lambda frame, boxes, know: page), patch.object(hunt_hands.work, "go", go):
            self.assertEqual([1, 2, 3], [id for id, *_ in port._members()[0]])

    def test_the_named_one_is_down(self):
        """倒下了：整趟不停，用在场的打。每一处都记一笔，提示只弹一次。"""
        world = World(n=2, gap=45.)
        world.hp = (100, 0, 100)
        port, loop = self.begin(world, who=2)
        port._members = Mock(return_value=((), "没认清"))
        self.go(lambda: loop.meter.visits >= 2)
        self.assertEqual(([], 4), (world.swaps, loop.meter.kills))
        told = [loud for text, loud in self.task.said if text == "打群落：谁上场打：2 号位倒下了，这一处用现在在场的打。"]
        self.assertEqual([True, False], told)

    def test_slow_is_said_once_a_trip(self):
        world = World(n=2, gap=45., blow=.5, each=1)
        port, loop = self.begin(world)
        self.go(lambda: loop.meter.visits >= 2)
        self.assertEqual([True], [loud for text, loud in self.task.said if "打得很慢" in text])

    def test_a_special_one_nearby_nobody_is_swapped_in(self):
        world = World(n=1)
        world.put(world.plan.spots[0].key)
        port, loop = self.begin(world, who=2)
        self.go(lambda: loop.run["special"], seconds=900.)
        self.assertEqual(([], []), (world.swaps, world.blew))

    def test_never_says_more_fell_than_live_there(self):
        """刷新点就这么几个，数出来再多也是数错了：12-23 18:16 那趟第 1 场两只数成三只，每小时打几只、多久重生都跟着错。"""
        port, loop = self.begin(World(n=1, each=2))
        self.go(lambda: loop.phase == "fight")
        port.fight.tally.kills = 5
        look, _ = port._close_up()
        self.assertEqual(2, look.counted[1])

    def test_the_extra_ones_found_afterwards_are_counted(self):
        """够数以后转圈又找到、打倒的那只要进账：不然记录还写着「打倒 2 只」，看不出旁边的打了没有，也会当成还留着一只。"""
        port, loop = self.begin(World(n=1, each=2))
        self.go(lambda: loop.phase == "fight")
        fight = port.fight
        fight.tally.kills, fight.full_kills, fight.full_at = 3, 2, self.world.t
        look, _ = port._close_up()
        self.assertEqual((3, True), (look.counted[1], look.enough))

    def test_a_special_of_any_kind_is_never_hit(self):
        """不挑种类以后，单子外的特殊奇波也一样不许打：看到就停手，叫他来。"""
        world = World(n=1, each=2)
        port, loop = self.begin(world)
        self.go(lambda: loop.meter.kills >= 1)
        world.mobs["xysg:0"].append(rare := Mob((-46., 3.), name=OTHER, kind="异色"))
        rare.shown = world.t
        self.go(lambda: loop.run["special"] is not None or loop.phase == "done")
        self.assertEqual(([], 100.), (world.violations, rare.hp))

    def test_name_plates_that_cannot_be_looked_for(self):
        """连有没有名牌都看不出来：不能说成没有，跳过这一处。"""
        world = World(n=1)
        world.no_tags = True
        world.LOCK_M = 0.
        port, loop = self.begin(world)
        self.go(lambda: "看不清楚" in loop.message or loop.phase == "done")
        self.assertIn("看不清楚眼前的情况", loop.message)
        self.assertEqual([], world.fought)


class SpecialTests(Bench):
    """最要紧的一条：看到特殊奇波，停手、跑开、调高、回来、确认、叫人。"""

    def test_shows_up_in_the_middle_of_a_fight(self):
        port, loop = self.begin(World(n=1, each=3))
        world = self.world
        self.go(lambda: world.fought)
        special = world.put("xysg:0", at=(-50., 6.))
        self.go(lambda: loop.phase == "leave")
        blows = len(world.fought)
        self.go()
        self.assertEqual([], world.violations)
        self.assertEqual(blows, len(world.fought), "停手以后一下都不再打")
        self.assertEqual(["yours"], world.asked, "调高以后它还在，实机看清过：不用先问他")
        self.assertEqual(["ReadTier", "SetTier", "SetTier"], [name for name, _ in world.drives])
        self.assertEqual([None, 1, 5], [level for _, level in world.drives], "调高以后就是原来那一档，不用再调")
        self.assertTrue(any(notify and "特殊奇波" in text or notify and "已经停手" in text for text, notify in self.task.said), "要提醒用户")
        self.task._check_kibo.assert_called()
        self.assertEqual(0., special.hp, "是用户抓走的")

    def ghost(self, seconds, clear=False):
        """打到一半，旁边那条血条（不是正挨打的）的头上像写着那行字，写了这么久。真的从头到尾一只都没有。"""
        port, loop = self.begin(World(n=3, each=3))
        world, frame, special, since = self.world, self.world.frame, Eyes.special, []

        def seen():
            for one in world.living() if loop.phase in ("return", "confirm") else ():          # 跑开了一趟，它们都消了气
                one.bar = False
            now = frame()
            beside = [(one.box[0] + one.box[2]) / 2 for one in now["foes"] or () if not one.locked][:1]
            if loop.phase == "fight" and beside and not since:
                since.append(world.t)
            return {**now, "rare": tuple(beside) if since and world.t - since[0] < seconds else ()}
        self.enterContext(patch.object(world, "frame", seen))
        self.enterContext(patch.object(Eyes, "special", lambda eyes, frame, one: (got := special(eyes, frame, one)) and hud.Sign(.45, got[1], 30, 18, .4, clear)))
        self.go(lambda: loop.run["special"])
        return port, loop, loop.spot

    def test_a_blur_over_a_head_calls_nobody(self):
        """12-30 玩家：精英怪叠在一起，头上的红字认成了 SPECIAL，白等十八分钟。没看清楚的，跑开、走回去、等着看一遍；什么都没有就换一处接着打，不叫人。"""
        port, loop, spot = self.ghost(.5)
        self.assertTrue(loop.run["special"]["faint"])
        blows, world = len(self.world.fought), self.world
        self.go(lambda: loop.question or len(world.fought) > blows)
        self.assertEqual((None, []), (loop.question, world.asked))
        self.assertTrue(any("回去看了没有，多半看错了" in text for text, _ in self.task.said))
        self.assertNotEqual(spot.key, loop.spot.key)
        self.assertTrue(loop._off(spot))

    def test_one_clear_look_over_a_head_calls_him(self):
        """看清楚过一眼的，回去没看到也叫他：真的变成了敌人，头上没有标记。只有一眼也算。"""
        for seconds in (.5, .1):
            with self.subTest(seconds=seconds):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop, _ = self.ghost(seconds, clear=True)
                self.assertFalse(loop.run["special"]["faint"])
                blows = len(self.world.fought)
                self.go(lambda: "yours" in self.world.asked or len(self.world.fought) > blows)
                self.assertEqual(["yours"], self.world.asked)

    def test_what_made_it_stop_is_written_down_off_a_fight_too(self):
        """没在打的时候看到的（飞过去、站着等重生），也写清是哪个信号、几分像、在哪：不然小地图认错了，日志里只有一句「发现特殊奇波」（审查 2026-12-30）。说法没变的不重复写。"""
        port, loop = self.begin(World(n=1))
        port.sentry = play.Lookout(keep=False)
        port.sentry._minimap = lambda frame, t: setattr(port.sentry, "clue", ("小地图图标", .81, (120, 130), np.zeros((1080, 1920, 3), np.uint8))) or True
        port.sentry.far = lambda frame, t: None
        kept = self.enterContext(patch.object(play, "keep_signal"))
        with self.assertLogs("ok.kibo.notice", "INFO") as told:
            port._glance()
            port._glance()
        port.sentry._minimap = lambda frame, t: False
        self.world.advance(3.)
        port._glance()
        self.assertEqual((1, 1), (len(told.output), kept.call_count), told.output)
        self.assertIn("特殊奇波：有。信号是小地图图标，像 0.81 分，在画面 (120, 130)", told.output[0])
        self.record.close()
        self.assertEqual([dict(special="有", by="小地图图标", score=.81, at=[120, 130])], [{k: v for k, v in row.items() if k != "t"} for row in self.rows() if "by" in row])

    def test_what_was_seen_on_the_run_is_told(self):
        """跑开的路上又看到那行字：看没看清楚，跑完一起告诉流程。看清楚过一眼的，回去没看到也叫他（审查 2026-12-30）。"""
        for clear in (False, True):
            with self.subTest(clear=clear):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop, _ = self.ghost(.5)
                fight, told = port.fight, port._retreat
                run, results = fight.retreat, []
                fight.retreat = lambda seconds: (fight.lookout.written(self.world.t, ("SPECIAL", .6, (900, 300), None), (True, 0., -.38), clear), run(seconds))[-1]
                port._retreat = lambda: results.append(told()) or results[-1]
                blows = len(self.world.fought)
                self.go(lambda: "yours" in self.world.asked or len(self.world.fought) > blows)
                self.assertEqual((True, not clear), (results[0].seen, results[0].faint))
                self.assertEqual(["yours"] * clear, self.world.asked)

    def test_the_line_over_its_head_counts_when_coming_back(self):
        """走回来找它：它还顶着血条，小地图图标、画面上的标记都不亮，只看得到头上那一行。以前这一眼不看头上，就当成不在了。"""
        port, loop = self.begin(World(n=1))
        frame = self.world.frame
        self.enterContext(patch.object(self.world, "frame", lambda: {**frame(), "icon": False, "foes": (foe(size=20., x=900),), "rare": (900,), "in_battle": True}))
        for pending, says in ((None, ""), (dict(place=[-50., 6.], kind="闪光"), SOME)):
            loop.run["special"] = pending
            port.sentry = Senses(self.world).watch(keep=False)
            with self.subTest(pending=pending):
                self.assertEqual(says, port._glance()[0].head)
                self.world.advance(12.)

    def test_its_icon_comes_later_than_itself(self):
        """打到一半，旁边那一处重生出来一只特殊的，图标过一会儿才亮：多出来一只就先停手，等得到图标，一下都不能碰它。
        前一只刚倒下、它就在原地冒出来，也一样。"""
        for lag in (.6, 1.2, 1.9):
            for blows, blow in ((2, 25.), (4, 25.), (1, 100.)):          # 打到一半、刚好打倒、一下就打死
                with self.subTest(lag=lag, blows=blows):
                    (self.folder / "state.json").unlink(missing_ok=True)
                    port, loop = self.begin(World(n=1, each=1, lag=lag, blow=blow))
                    world = self.world
                    self.go(lambda: len(world.fought) >= blows)
                    world.put("xysg:0")
                    self.go(lambda: loop.phase == "leave")
                    self.assertEqual([], world.violations)

    def test_a_second_one_on_the_way_back_to_the_first(self):
        """回第一只那里的路上又冒出一只：掉一次头看看，之后先把第一只办完。第二只不能算说过了，办完第一只再说它。"""
        port, loop = self.begin(World(n=1))
        world = self.world
        loop.run["special"] = dict(kind="闪光", place=[-50., 6.], here=False, back=False, guess=False)
        loop.phase = "return"
        port.look()
        world.at = (40., 40.)
        world.put("xysg:0", at=(60., 60.))
        world.advance(.2)
        with port._watching() as cut, self.assertRaises(RuntimeError):
            world.nav.observe(None, True, 0)
        self.assertEqual(["路上看到了特殊奇波"], cut)
        with port._watching():
            world.nav.observe(None, True, 0)                 # 已经为它掉过一次头，不然去哪都飞不成
        self.assertTrue(port.look().found)
        self.assertEqual([(-50., 6.)], port.said)
        loop.run["special"], loop.phase = None, "again"
        world.advance(1.2)
        look = port.look()
        self.assertTrue(look.found)
        self.assertAlmostEqual(60., look.place[0], delta=.1)
        self.assertEqual(1, len(port._locate().value))

    def test_seen_while_a_question_is_still_open(self):
        """刚开始还在问「先扫图吗」，身边就标出来一只：答完那一题要接着管它，不能当成已经说过。"""
        port, loop = self.begin(World(n=1), anyway=False)
        world = self.world
        world.answers["sweep"] = None
        self.enterContext(patch.object(Watch, "_minimap", lambda self, frame, t: False))       # 只有定位线程看得见
        world.put("xysg:0", at=(-60., -40.))
        world.advance(.2)
        self.go(lambda: loop.question is not None)
        world.answers["sweep"] = "不扫了，直接刷"
        self.go(lambda: loop.run["special"] or world.fought or loop.phase == "travel")
        self.assertTrue(loop.run["special"])

    def test_already_there_on_arrival(self):
        port, loop = self.begin(World(n=1))
        self.world.put("xysg:0")
        self.go()
        self.assertEqual(([], []), (self.world.fought, self.world.violations))
        self.assertEqual("yours", self.world.asked[-1])

    def test_seen_on_the_way_turns_back_at_once(self):
        """飞去下一处的路上看到一只：不用飞到头，当场掉头去它旁边。"""
        port, loop = self.begin(World(n=1))
        world = self.world
        world.plan = replace(world.plan, spots=(replace(world.plan.spots[0], land=(90., 60.), stands=((95., 80., 10.),)),))
        self.loop.plan = port.plan = world.plan
        world.mobs = {"xysg:0": [Mob((95., 80.))]}
        world.at = (-90., -90.)
        special = world.put("xysg:0", at=(-20., 10.), after=20.)
        self.go(lambda: world.flown and world.specials())
        self.go(lambda: len(world.flown) >= 2)
        self.assertLess(dist(world.flown[1][1], special.at), 26.)
        self.assertGreater(dist(world.flown[1][1], special.at), 11., "也不能落在它头上")
        self.assertFalse(self.task._backfill_relocate, "是自己掉头的，不是卡住了，下一程不用先传送")
        self.go()
        self.assertEqual([], world.fought)

    def test_marks_from_before_are_not_news(self):
        """今天早就标过的，不算路上新看到的；开刷之前会问一句。"""
        world = World(n=1)
        old = world.put("xysg:0", at=(80., 80.))
        world.at = (60., 60.)
        world.advance(.1)
        old.hp = 0.                                          # 早就抓走了，标记还留着
        world.answers["leftover"] = "照样开始"
        world.at = (-85., -60.)
        port, loop = self.begin(world, anyway=False)
        self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(["sweep", "leftover"], world.asked)
        self.assertEqual(1, len(world.flown))

    def test_flying_past_one_from_before_does_not_turn_back(self):
        """开刷之前就标过的、用户说照样开始的：路过它不掉头，飞到那一处照打（离它够远，信号到不了）。"""
        world = World(n=1)
        world.put("xysg:0", at=(-20., 10.))
        world.at = (-40., 0.)
        world.advance(.1)
        world.at = (-90., -90.)
        world.plan = replace(world.plan, spots=(replace(world.plan.spots[0], land=(90., 60.), stands=((95., 80., 10.),)),))
        world.mobs["xysg:0"].append(Mob((95., 80.)))
        port, loop = self.begin(world)
        self.go(lambda: world.fought)
        self.assertTrue(world.fought)
        self.assertEqual((1, [], []), (len(world.flown), world.violations, world.asked))

    def test_the_map_thread_alone_is_enough(self):
        """画面上这边还没看出来，定位线程已经标出一只新的、就在眼前：也是有。"""
        self.enterContext(patch.object(Watch, "_minimap", lambda self, frame, t: False))
        port, loop = self.begin(World(n=1))
        world, loop.phase = self.world, "watch"
        world.mounted, world.at, world.z = False, (-50., -14.), 10.
        port.look()
        world.put("xysg:0", at=(-50., 40.))
        world.advance(1.2)
        look = port.look()
        self.assertEqual((SOME, False), (look.found, look.clear))
        self.assertAlmostEqual(40., look.place[1], delta=.1)

    def test_after_it_is_caught_it_is_not_found_again(self):
        """标记当天一直留着：抓走以后不能又当成新的，回头去找它。"""
        port, loop = self.begin(World(n=2, gap=45.), after="continue")
        world = self.world
        world.put("xysg:0")
        self.go(lambda: world.asked[-1:] == ["yours"])
        asked, visits = len(world.asked), loop.meter.visits
        self.go(lambda: loop.meter.visits >= visits + 3)
        self.assertEqual(asked, len(world.asked))
        self.assertEqual([], world.violations)
        self.assertEqual(1, world.tier)

    def test_the_place_comes_from_todays_marks(self):
        port, loop = self.begin(World(n=1))
        self.world.at = (-20., 0.)
        self.world.put("xysg:0", at=(-50., 40.))
        self.world.advance(.2)
        loop.phase = "travel"
        for _ in range(3):
            look = port.look()
        self.assertEqual(SOME, look.found)
        self.assertAlmostEqual(-50., look.place[0], delta=.1)
        self.assertAlmostEqual(40., look.place[1], delta=.1)

    def leaves_it(self, answer="先不管它", **more):
        """人停在一只特殊奇波跟前，答了「先不管它」。离它十米以内，图标叠在小地图正中的箭头上，定位线程认不出，标记不再更新。"""
        port, loop = self.begin(World(n=2, gap=80.), after="continue", raise_first=False, **more)
        world, marks = self.world, self.world.marks
        world.answers["yours"] = answer

        def seen(*args, **kwargs):
            under = {str(id(mob)) for mob in world.specials() if dist(mob.at, world.at) <= 10.}
            return [dict(mark, last=world.t - 100.) if mark["id"] in under else mark for mark in marks(*args, **kwargs)]
        world.marks = seen
        first = world.put("xysg:0", at=(-50., 6.))
        self.go(lambda: loop.run["left"])
        self.assertLess(dist(world.at, first.at), 45.)
        return port, loop

    def test_the_one_he_left_is_asked_about_once(self):
        """2026-12-30 实机：答了「先不管它」，人还站在它跟前，又停下来问，没完没了，还多记一只。"""
        for answer in ("先不管它", "没抓到"):
            with self.subTest(answer):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.leaves_it(answer)
                self.world.at = (-50., 0.)
                self.go(lambda: loop.meter.visits >= 2)
                self.assertEqual((1, 1, []), (self.world.asked.count("yours"), loop.found, self.world.violations))

    def test_the_one_he_left_is_still_known_when_it_goes_on_later(self):
        """答了「先不管它」，软件关掉再开、进度留着：新的端口什么都没听说过，照样认得出是它，不停、不问、不多记一只。"""
        port, loop = self.leaves_it()
        self.go(lambda: loop.phase == "travel")
        self.assertEqual(1, len(loop.run["placed"]))
        world = self.world
        world.answers["off"] = "还在，或者不知道"             # 开头照旧问一句那一处今天还打不打
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.assertEqual(([], 1), (port.said, len(loop.run["left"])))
        world.at = (-50., 0.)
        self.go(lambda: loop.meter.visits >= 2)
        self.assertEqual((1, 1, []), (world.asked.count("yours"), loop.found, world.violations))

    def test_another_one_beside_the_one_he_left_is_always_asked_about(self):
        """错当成同一只，新出的那只就悄悄漏了。看准的、只看到方向的，早点晚点冒出来，都要停。"""
        for phase in ("again", "marks", "lower", "travel"):
            for name, more in (("看准了", {}), ("只看到方向", dict(suspect=True))):
                with self.subTest(phase, name=name):
                    (self.folder / "state.json").unlink(missing_ok=True)
                    port, loop = self.leaves_it()
                    world = self.world
                    world.at = (-50., 0.)
                    self.go(lambda: loop.phase == phase)
                    mob, marks = world.put("xysg:1", at=(15., 20.)), world.marks
                    world.marks = lambda *args, include_suspect=False: [{**mark, **more} for mark in marks(*args) if mark["id"] == str(id(mob)) and (include_suspect or not more)] + [
                        mark for mark in marks(*args) if mark["id"] != str(id(mob))]
                    asked = world.asked.count("yours")
                    self.go(lambda: world.asked.count("yours") > asked or loop.meter.visits)
                    self.assertEqual(asked + 1, world.asked.count("yours"))
                    self.assertEqual([], world.violations)

    def test_telling_the_one_he_left_from_another(self):
        port, loop = self.begin(World(n=1))
        world, loop.phase = self.world, "travel"
        spot, it = (-50., 40.), dict(id="它", region="xysg", **dict(zip("xy", self.world.data.pixel(-50., 40.))), last=0., precise_hits=3)
        far = dict(id="另一只", region="xysg", **dict(zip("xy", world.data.pixel(60., 20.))), last=0., precise_hits=0, suspect=True)

        def says(at=(-45., 40.), known=6., place=None, other=None, stand=None, left=(spot,), said=(spot,)):
            """连着看 known 秒；other：另一只几秒以前看见的。"""
            world.at, loop.run["left"], port.said[:], port.knew = at or world.at, [list(p) for p in left], said, (math.inf, -math.inf)
            port.stand = stand and (len(left), [stand])
            state = NS(**{**vars(World.state(world)), "located": at is not None})
            port.state = lambda: state
            world.marks_ = {"它": it, **({} if other is None else {"另一只": {**far, "last": world.t - other}})}
            for _ in range(3):
                got = port._left_says(Look(world.t, SOME, SOME, SOME, 0, place=place))
                world.t += known / 2.
                if other is not None:
                    world.marks_["另一只"]["last"] = world.t - other
            return got
        self.assertEqual(dict(place=spot, old=False), says())
        self.assertIsNone(says(known=3.), "刚认出自己在哪，别的一只还来不及标")
        self.assertEqual(dict(place=spot, old=False), says(known=8.), "慢电脑四秒才看一眼，也认得出")
        self.assertIsNone(says(known=14.), "两眼隔得太久，中间开过大地图：从头看")
        self.assertIsNone(says(at=None), "自己在哪都认不出")
        self.assertEqual({}, says(place=spot), "标记还新着，本来就说得出")
        self.assertEqual({}, says(place=(30., 40.)), "说得出在哪，本来就是另一只：流程自己会停")
        self.assertEqual(dict(new=True), says(at=(0., 40.)), "离它太远，看到的不会叠在小地图正中")
        for place in (None, spot):
            self.assertEqual(dict(place=None, old=False, new=True), says(other=2., place=place), "定位线程看见了另一只，还没认准")
        self.assertEqual(dict(place=spot, old=False), says(other=30.), "很久以前看见的不算眼前的")
        self.assertEqual(dict(new=True), says(said=()), "它在哪没看准过，也不知道他答话时站在哪")
        self.assertEqual(dict(place=spot, old=False), says(said=(), stand=(-30., 40.)))
        with patch.object(port, "_others", lambda: None):
            self.assertEqual(dict(place=None, old=False, new=True), says(), "标记读不出来")

    def test_where_he_stood_belongs_to_that_question_only(self):
        """答完「先不管它」人站在哪，只算那一问的。几小时以后别的话问完，人在另一处，旁边新出的一只不能当成它。"""
        port, loop = self.begin(World(n=1))
        world, left = self.world, loop.run["left"]
        loop.run["special"] = dict(place=None, guess=True)
        world.at = (-60., 0.)
        port._told_him()
        loop.run["special"], world.at = None, (-30., 0.)
        left.append([-50., 0.])
        port._answered()
        self.assertEqual((1, [(-60., 0.), (-30., 0.)]), (port.stand[0], [tuple(round(v, 1) for v in at) for at in port.stand[1]]))
        port._told_him()                                        # 过了 4 点问要不要接着刷：没有特殊奇波的事
        world.at = (60., 0.)
        port._answered()
        self.assertEqual(2, len(port.stand[1]))
        loop.run["special"] = dict(place=None, guess=True)      # 又问一只，他抓到了：不记
        port._told_him()
        loop.run["special"] = None
        port._answered()
        self.assertEqual((1, None), (port.stand[0], port.asked_by))
        loop.run["special"] = dict(place=None, guess=True)      # 答话的时候人已经走到老远去了：只认问的时候那里
        port._told_him()
        loop.run["special"], world.at = None, (-60., 0.)
        left.append([60., 0.])
        port._answered()
        self.assertEqual((2, 1), (port.stand[0], len(port.stand[1])))

    def test_a_mark_that_turns_out_to_be_another_one(self):
        """问的时候眼前正好有一条没认准的标记，当成它自己的。后来在别处看准了，就是另一只；有两条的分不清，一条都不算。"""
        port, loop = self.begin(World(n=1))
        world = self.world
        far = lambda name, x: dict(id=name, region="xysg", **dict(zip("xy", world.data.pixel(x, 20.))), last=world.t, edge=True, precise_hits=0, suspect=True)
        loop.run["special"] = dict(place=None, guess=True)
        world.marks_ = {"一": far("一", 40.), "二": far("二", 90.)}
        port._told_him()
        self.assertIsNone(port.asked_by[1])
        world.marks_ = {"一": far("一", 40.)}
        port._told_him()
        loop.run["special"] = None
        loop.run["left"].append([-50., 0.])
        port._answered()
        self.assertEqual({}, port._others())
        world.marks_["一"].update(edge=False, precise_hits=3, suspect=False)
        self.assertEqual({"一"}, set(port._others()))

    def test_watching_the_one_he_left_comes_to_an_end(self):
        """说不准的时候多看几眼，不能没完没了；看着看着图标闪没了的，照样算看见过；他点了暂停、有谁打过来，马上交回去。"""
        port, loop = self.begin(World(n=1))
        world, loop.phase = self.world, "travel"
        loop.run["left"] = [[-50., 40.]]
        seen, looks = Look(world.t, SOME, SOME, SOME, 0), []
        for name, now, more, long in (("一直说不准", seen, dict(new=True), (10., 12.)), ("闪没了", Look(world.t, "", "", "", 0), dict(new=True), (10., 12.)),
                                      ("打过来了", replace(seen, fighting=True), {}, (0., 2.))):
            with self.subTest(name), patch.object(port, "_left_says", lambda look: None), patch.object(port, "_glance", lambda: (world.advance(.5), (replace(now, frame=world.t), None))[1]):
                begun = world.t
                look, _frame = port._left_again(seen, None)
                self.assertEqual((SOME, None, more.get("new", False)), (look.found, look.place, look.new))
                self.assertTrue(long[0] <= world.t - begun <= long[1], world.t - begun)
                self.assertAlmostEqual(world.t, look.frame, delta=1.)
        with patch.object(port, "_left_says", lambda look: None):
            loop.pause()
            begun = world.t
            self.assertEqual(seen, port._left_again(seen, None)[0])
            self.assertEqual(begun, world.t)

    def test_one_marked_before_we_began(self):
        """开刷之前今天就标过的，不是刷出来的：照样停手、过去、叫人，不算出过。旁边又新标出来一只，说的就是新的那只。"""
        world = World(n=1)
        world.put("xysg:0", at=(-50., 60.))
        world.at = (-50., 0.)
        world.advance(1.2)
        port, loop = self.begin(world, raise_first=False)
        for _ in range(3):
            look = port.look()
        self.assertEqual((SOME, True), (look.found, look.old))
        self.go(lambda: world.asked[-1:] == ["yours"])
        self.assertEqual((0, True), (loop.found, "今天早先标过的那只" in loop.question.text))
        world.put("xysg:0", at=(-50., 10.))
        world.advance(1.2)
        loop.phase = "travel"
        look = port.look()
        self.assertEqual((SOME, False), (look.found, look.old))

    def test_a_question_mark_he_says_he_caught_is_not_a_new_one(self):
        """地图上早先的问号，他点了「抓到了」，就算准了：不是刷出来的，不能停下来去找它。以后近处真看准了，才算。"""
        port, loop = self.begin(World(n=1))
        port.look()
        mark = dict(id="问号", region="xysg", **dict(zip("xy", self.world.data.pixel(95., 95.))), last=self.world.t, edge=True, precise_hits=0, mine=dict(how="caught", at=self.world.t))
        self.world.marks_["问号"] = mark
        self.world.advance(2.)
        self.assertEqual((0, []), (port.look().edge, port._locate().value))
        mark.update(edge=False, precise_hits=3)
        self.world.advance(2.)
        self.assertEqual(1, port.look().edge)

    def test_one_far_away_is_an_arrow_not_a_sighting(self):
        """离得远、这一趟才标出来的：不是眼前的，报成别处多了一只，由流程去找。告诉过一次就不再报。"""
        port, loop = self.begin(World(n=1))
        port.look()
        self.world.marks_["远"] = dict(id="远", region="xysg", **dict(zip("xy", self.world.data.pixel(95., 95.))), last=self.world.t, precise_hits=3)
        self.world.advance(2.)
        look = port.look()
        self.assertEqual(("", 1), (look.found, look.edge))
        self.loop.run["special"] = dict(place=None, guess=True)
        where = port._locate().value
        self.assertEqual(1, len(where))
        self.assertAlmostEqual(95. - 9 * self.world.data.scale, where[0][0], delta=.1)       # 没对上刷新点的，扣掉认图标的固定偏差
        self.loop.run["special"] = dict(place=list(where[0]), guess=False)                   # 流程接手去找它了，才算说过
        self.world.advance(2.)
        self.assertEqual((0, []), (port.look().edge, port._locate().value))


class FarWorld(World):
    """远处还有几只特殊奇波（stars，世界米），只在小地图边上露个方向。定位线程照真的样子报：四分之一秒一拍，同一只一分钟响一回，响一回提醒挂八秒。"""

    def __init__(self, *stars, crossed=True, blinks=False, **more):
        super().__init__(**more)
        self.blinks = blinks            # 图标每十秒灭两秒半，头顶的标记还在，写着几米
        self.stars, self.crossed, self.rows, self.rang, self.blind = list(stars), crossed, [], {}, lambda: False
        self.on_tick = self.report

    def rim(self):
        """小地图上画得出来的：[(哪一只, 朝哪边, 离圆心几个半径)]。近的在圆里头，远的夹在边上；打着的时候不画。"""
        if self.fought and self.t - self.fought[-1][0] < 4. and not self.mounted:
            return []
        near = [(star, dist(star, self.at)) for star in self.stars]
        return [(star, math.atan2(star[0] - self.at[0], star[1] - self.at[1]), min(gap / 65., .73)) for star, gap in near if gap <= 100.]

    def frame(self):
        seen, dark = self.rim(), self.blinks and self.t % 10. < 2.5
        return dict(super().frame(), rim=[] if dark else [(r * math.sin(way), -r * math.cos(way)) for _, way, r in seen],
                    shown=[round(dist(star, self.at)) for star, _, _ in seen] if self.blinks else [])

    def report(self):
        if self.rows and self.t - self.rows[-1][0] < .25 or self.blinks and self.t % 10. < 2.5 or not (seen := self.rim()):
            return
        me, sure, edges = self.data.pixel(*self.at), [], []
        for star, way, r in seen:
            if self.t - self.rang.get(star, -math.inf) >= 60.:
                self.rang[star] = self.t
            if self.blind():
                continue
            guess = star if r < .66 else (self.at[0] + 75. * math.sin(way), self.at[1] + 75. * math.cos(way))
            one = "xysg", *self.data.pixel(*guess), r >= .66, .9, "小地图边缘方向" if r >= .66 else "小地图图标推算", 14., (*me, way) if r >= .66 else None
            (edges if r >= .66 else sure).append(one)
            self.marks_[star] = dict(id=str(star), region="xysg", **dict(zip("xy", self.data.pixel(*star))), last=self.t, suspect=True, edge=True,
                                     **dict(source="小地图多方位交会", radius=8) if self.crossed else dict(source="小地图边缘方向", radius=55))
        self.rows.append((self.t, tuple(sure), tuple(edges)))

    def heard(self):
        return any(self.t - at < 8. for at in self.rang.values())

    def sights(self):
        return [(self.t - at, sure, edges) for at, sure, edges in self.rows]


class LeftBehindTests(Bench):
    """放着没抓的那只离这几处都远，只在小地图边上露个方向：认得准是它的，不停、不问、不走过去看，照打（2026-12-31 实机：三小时为同一只停了八回，还放掉了五处）。"""
    FAR = -27., 80.             # 离两处都是八九十米

    def leave(self, *stars, laps=6, **more):
        world = FarWorld(*(stars or (self.FAR,)), n=2, gap=64., **more)
        world.answers["yours"] = "先不管它"
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.go(lambda: loop.meter.visits >= laps)
        self.assertEqual([], world.violations)
        return world, port, loop

    def stops(self):
        return sum("已经停手" in text for text, _ in self.task.said)

    def test_one_left_behind_is_asked_about_once_and_every_group_is_still_fought(self):
        world, port, loop = self.leave()
        self.assertEqual((1, 1), (world.asked.count("yours"), self.stops()))
        self.assertLess(dist(loop.run["left"][0], self.FAR), 5., "记的是它真的在哪，不是人站的地方")
        self.assertFalse([spot.key for spot in loop.plan.spots if loop._shut(spot)], "哪一处都不挨着它，一处都不放掉")
        self.assertEqual({spot.key for spot in loop.plan.spots}, set(loop.run["bare"]), "两处都打过")
        self.assertGreater(len(world.rang), 0)
        self.assertEqual(1, self.said().count("小地图边上那只是刚才说先不管的那只，接着打"), "说一回就够了")
        self.assertIn("往外约", self.said())
        self.assertNotIn("今天都不去", self.said())

    def test_its_icon_blinks_all_along(self):
        """小地图上的图标亮一阵灭一阵，头顶的标记一直在：照样只问一回、一处不少。真来了另一只，照旧停。"""
        world, port, loop = self.leave(laps=8, blinks=True)
        self.assertEqual((1, 1), (world.asked.count("yours"), self.stops()))
        self.assertFalse([spot.key for spot in loop.plan.spots if loop._shut(spot)])
        world.stars += [(-60., 25.)]
        self.go(lambda: self.stops() > 1)
        self.assertEqual([], world.violations)

    def test_not_caught_counts_the_same(self):
        world = FarWorld(self.FAR, n=2, gap=64.)
        world.answers["yours"] = "没抓到"
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.go(lambda: loop.meter.visits >= 4)
        self.assertEqual((1, 1), (world.asked.count("yours"), self.stops()))

    def test_another_one_still_stops_it(self):
        """在别的方向；同一个方向、一前一后；进到小地图里头来的；头一只自己跟过来了：都照旧停。"""
        for name, change in (("别的方向", lambda stars: stars + [(-27., -80.)]), ("一前一后", lambda stars: stars + [(-27., 62.)]),
                             ("就在旁边", lambda stars: stars + [(-60., 25.)]), ("它自己过来了", lambda stars: [(-30., 28.)])):
            with self.subTest(name):
                (self.folder / "state.json").unlink(missing_ok=True)
                world, port, loop = self.leave(laps=3)
                self.assertEqual(1, self.stops())
                world.stars = change(world.stars)
                self.go(lambda: self.stops() > 1)
                self.assertEqual([], world.violations)

    def test_where_it_was_is_only_a_guess(self):
        """没看出它在哪、先当在脚下这一处的：以后不拿那个猜的地方认它，再看到照旧停。"""
        world, port, loop = self.leave(crossed=False, laps=1)
        self.go(lambda: self.stops() > 1)
        self.assertEqual([], port._ours())

    def test_gone_far_away_and_back(self):
        """传送走了再回来：头一两拍还没认出自己在哪就响了，后来认出来、都指着它的，不停；一直认不出的，说不准，照旧停。"""
        world, port, loop = self.leave(laps=2)
        loop.run["special"] = None
        for lost, heard in ((1., False), (99., True)):
            world.at = (400., 400.)
            world.advance(70.)
            since, world.at = world.t, (-45., 0.)
            world.blind = lambda: world.t - since < lost
            world.advance(4.)
            with self.subTest(lost=lost):
                self.assertTrue(world.heard())
                self.assertIs(heard, port.told())

    def judge(self, at=(-45., 0.), stars=None):
        """站在 at，放着 stars 这几只。"""
        world = FarWorld(n=2, gap=45.)
        port, loop = self.begin(world)
        world.at, loop.run["left"] = at, [list(star) for star in stars or [self.FAR]]
        port.said = [tuple(star) for star in loop.run["left"]]
        for star in port.said:
            loop._bar(star)
        return world, port, loop

    @staticmethod
    def icon(way, r=.73):
        return r * math.sin(math.radians(way)), -r * math.cos(math.radians(way))

    def test_direction_and_metres_must_both_fit(self):
        world, port, loop = self.judge()
        way, gap = math.degrees(math.atan2(18., 80.)), math.hypot(18., 80.)
        icon, ask = self.icon, port._left_there()
        self.assertTrue(ask([icon(way)]))
        self.assertTrue(ask([icon(way + 6.)]), "认出来的方向会差几度，它自己也会走几步")
        for name, icons, metres in (("转镜头时方位跳", [icon(way + 20.)], None), ("在背后", [icon(way + 180.)], None), ("进到圆里头了", [icon(way, .5)], None), ("有两个图标", [icon(way), icon(way + 1.)], None),
                                    ("一个都没有", [], None), ("米数差得多：前面还有一只", [icon(way)], [60]), ("米数读不出来", [icon(way)], [None]), ("画面上有两只", [icon(way)], [82, 82])):
            with self.subTest(name):
                self.assertFalse(ask(icons, metres))
        self.assertTrue(ask([icon(way)], [round(gap) + 4]), "米数把高低也算上了，会多几米")
        world.at = (-27., 35.)
        self.assertFalse(ask([icon(0.)]), "离它不到 50 米了，照旧停手")
        world.at = (-27., -60.)
        self.assertFalse(ask([icon(0.)]), "它那么远，小地图上不该还有")

    def test_a_blink_of_the_locator(self):
        world, port, loop = self.judge()
        ask, icon, real = port._left_there(), self.icon(math.degrees(math.atan2(18., 80.))), world.state
        self.assertTrue(ask([icon]))
        port.state = lambda: NS(**{**vars(real()), "located": False})
        world.advance(2.)
        self.assertTrue(ask([icon]))
        world.advance(3.)
        self.assertFalse(ask([icon]), "断久了，自己在哪都说不准")

    def test_not_while_one_is_being_handled(self):
        world, port, loop = self.judge()
        self.assertIsNotNone(port._left_there())
        loop.run["special"] = dict(kind="闪光", place=None, guess=True)
        self.assertIsNone(port._left_there())
        loop.run.update(special=None, left=[])
        self.assertIsNone(port._left_there())

    def seen_from(self, world, *at):
        """站在 at 的时候，定位线程看到它夹在小地图边上，报上来的那一条。"""
        me = world.data.pixel(*at)
        return "xysg", *world.data.pixel(*self.FAR), True, .9, "小地图边缘方向", 14., (*me, math.atan2(self.FAR[0] - at[0], self.FAR[1] - at[1]))

    def test_where_it_is_when_we_came_past_it_at_forty_five_metres(self):
        """2026-12-31 实机头一只就是这样：一路贴着地骑过去，离它最近四十五米，停手时又在八十米外。照旧看得出它在哪，不能因为路上近过就当说不准。"""
        world, port, loop = self.judge()
        loop.run.update(left=[], special=dict(kind="闪光", place=[-45., 0.], guess=True))
        port.said, loop.phase = [], "confirm"
        world.marks_[self.FAR] = dict(id="x", region="xysg", **dict(zip("xy", world.data.pixel(*self.FAR))), last=world.t, suspect=True, edge=True, source="小地图多方位交会", radius=8)
        for near, want in ((45., True), (20., False)):
            rows = [(12., (), (self.seen_from(world, self.FAR[0] - near, self.FAR[1]),)), (1., (), (self.seen_from(world, -45., 0.),))]
            port.sights = lambda: rows
            with self.subTest(near=near):
                self.assertEqual(want, port._pointed() is not None)

    def test_the_notice_from_passing_it_does_not_stop_the_next_group(self):
        """刚从它旁边四十五米过去、提醒还挂着：定位线程看到的就是它，不停。人这会儿还离它不到 50 米的，放哨自己照旧停。"""
        world, port, loop = self.judge()
        port.heard, port.sights = lambda: True, lambda: [(3., (), (self.seen_from(world, self.FAR[0] - 45., self.FAR[1]),))]
        self.assertFalse(port.told())
        world.at = self.FAR[0] - 45., self.FAR[1]
        self.assertFalse(port._left_there()([self.icon(90.)]))

    def test_its_mark_stays_while_its_icon_blinks(self):
        """小地图上的图标一灭两三秒，头顶的标记还在（2026-12-31 实机那一趟，头一处就有两回）：定位线程刚看到的都指着它、米数也对，就还是它。"""
        world, port, loop = self.judge()
        ask, gap, rows = port._left_there(), round(dist((-45., 0.), self.FAR)), []
        port.sights = lambda: rows
        other = ("xysg", *world.data.pixel(-45., 0.), False, .9)
        for name, seen, metres, says in (("刚看到过，米数对", 2., [gap], True), ("打了一阵，刚打完", 40., [gap], True), ("很久没看到了", 70., [gap], False), ("小标记读不出米数，可它没那么远", 2., [math.inf], False), ("从来没看到过", None, [gap], False),
                                         ("米数差得多：是另一只", 2., [30], False), ("读不出米数，又说不准远近", 2., [None], False), ("画面上有两只", 2., [gap, gap], False), ("连标记也没有", 2., [], False)):
            rows[:] = [] if seen is None else [(seen, (), (self.seen_from(world, -45., 0.),))]
            with self.subTest(name):
                self.assertIs(says, bool(ask([], metres)))
        world.at = -60., -12.
        rows[:] = [(2., (), (self.seen_from(world, -45., 0.),))]
        self.assertTrue(ask([], [math.inf]), "一百米上下，写的多半是三位数，读不出来")
        world.at = -45., 0.
        rows[:] = [(2., (), (self.seen_from(world, -45., 0.),)), (1., (other,), ())]
        self.assertFalse(ask([], [gap]), "旁边还看到了另一只")
        world.at = (-27., 35.)
        self.assertFalse(ask([], [45]), "离它不到 50 米了，照旧停手")

    def test_after_four_in_the_morning_it_may_be_another_one(self):
        """过了凌晨 4 点奇波换过一批，那个方向上的说不准还是不是它：再停一回、问一回。"""
        world, port, loop = self.leave(laps=2)
        self.assertIsNotNone(port._left_there())
        for row in loop.ledger["off"]:
            row["until"] = loop.port.now() - 1.
        self.assertIsNone(port._left_there())
        self.go(lambda: self.stops() > 1)
        self.assertEqual([], world.violations)

    def test_what_the_locator_saw_must_fit_too(self):
        world, port, loop = self.judge()
        me, star, scale = world.data.pixel(-45., 0.), world.data.pixel(*self.FAR), math.atan2(18., 80.)
        edge = lambda way=scale, x=star[0], y=star[1], source="小地图边缘方向", ray=True: ("xysg", x, y, True, .9, source, 14., (*me, way) if ray else None)
        rows, port.heard = [], lambda: True
        port.sights = lambda: rows
        near = world.data.pixel(-45. + 55. * math.sin(scale), 55. * math.cos(scale))
        for name, seen, says in (("一拍都没有", [], True), ("指着它", [(3., (), (edge(),))], False), ("早过去了的不算", [(20., (), (edge(2.),)), (3., (), (edge(),))], False),
                                 ("有一拍指着别处", [(3., (), (edge(),)), (2., (), (edge(2.),))], True), ("同一拍里两个", [(3., (), (edge(), edge()))], True),
                                 ("看准了位置，就是它", [(3., (("xysg", *star, False, .9),), ())], False), ("看准了位置，在别处", [(3., (("xysg", *me, False, .9),), ())], True),
                                 ("米数说的是前面另一只", [(3., (), (edge(x=near[0], y=near[1], source="画面测距＋小地图"),))], True), ("米数也对", [(3., (), (edge(source="画面测距＋小地图"),))], False),
                                 ("只有画面上的标记", [(3., (), (edge(ray=False),))], True), ("浮标报的不看", [(3., (), (edge(),)), (2., (), (edge(x=me[0], y=me[1], source="只有画面标记", ray=False),))], False), ("最后一拍说不出方向", [(3., (), (edge(),)), (2., (), ())], True)):
            with self.subTest(name):
                rows[:] = seen
                self.assertIs(says, port.told())


class DistantWorld(FarWorld):
    """游戏 1.1 版那样：几百米外的特殊奇波，图标也夹在小地图边上，一直不灭。远近是真的 far_sight 算的；证明在远处的，定位线程不再拿它提醒、不标。"""
    REACH = 1000.

    def __init__(self, *stars, **more):
        super().__init__(*stars, crossed=False, **more)
        self.sight = FarSight(self.clock)
        self.sight.scales = {"xysg": self.data.scale}

    def rim(self):
        if self.fought and self.t - self.fought[-1][0] < 4. and not self.mounted:
            return []
        seen = [(star, math.atan2(star[0] - self.at[0], star[1] - self.at[1]), dist(star, self.at)) for star in self.stars]
        return [(star, way, min(gap / 65., .73)) for star, way, gap in seen if gap <= self.REACH]

    def report(self):
        before = len(self.rows)
        super().report()
        if len(self.rows) == before or self.blind():
            return
        _, sure, edges = self.rows[-1]
        said = self.sight.see([far_sight.looked(one) for one in edges], [one[1:3] for one in sure])
        for (star, _, _), far in zip([row for row in self.rim() if row[2] >= .66], said):
            if far:
                self.marks_.pop(star, None)

    def heard(self):
        rows = [row for row in self.rows if self.t - row[0] <= 9.]
        return super().heard() and not (rows and all(not sure and self.sight.all_far(edges, at) for at, sure, edges in rows))


class FloatWorld(DistantWorld):
    """远处那只只画浮标，不画小地图图标。每回露面头三秒读得出几米，以后七眼里有两眼读不出来（一露面就读不出来的，照旧会停）；镜头转开了就钉在画面边上。"""
    since = seen = -math.inf

    def rim(self):
        return []

    def state(self):
        return NS(**vars(super().state()), view=self.yaw)

    def frame(self):
        frame = super().frame()
        if not self.stars or self.fought and self.t - self.fought[-1][0] < 4. and not self.mounted:
            return frame
        self.since, self.seen = self.t if self.t - self.seen > 5. else self.since, self.t
        (star,), read = self.stars, None if self.t - self.since > 3. and int(self.t * 10.) % 7 in (1, 4) else 695
        side = angle_diff(math.degrees(math.atan2(star[0] - self.at[0], star[1] - self.at[1])), self.yaw)
        ahead = abs(side) < 38.
        return dict(frame, shown=[math.inf], floats=((hunt_hands.FOCAL * math.tan(math.radians(side)) if ahead else math.copysign(.8, side), read, not ahead),))


class HopWorld(DistantWorld):
    """去哪一处都是传送，一程在别处耽搁五分多钟，路上看不到它。只有往旁边飞的那一段是真飞。"""
    dark = False

    def rim(self):
        return [] if self.dark else super().rim()

    def fly(self, region, point, label, direct):
        if "往旁边飞" in label:
            return super().fly(region, point, label, direct)
        goal = self.data.world(point.x, point.y)
        self.flown.append((label, goal, direct))
        self.mounted, self.z, self.dark = True, 25., True
        self.advance(310.)
        self.at, self.dark = goal, False
        self.sight.moved()
        self.advance(1.)
        return True, "已到达"


class DistantTests(Bench):
    """几百米外的那只：证明得出它远的，不停、不问、不封，照打。说不准的照旧停。"""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(far_sight, "PATH", self.folder / "kibo_far.json"))
        self.enterContext(patch.object(far_sight, "_switch", (-math.inf, True)))
        self.enterContext(patch.object(HuntPort, "_on_the_brink", lambda port, watch: True))          # 假画面没有图，说不出凭的是哪一样；这里的都只露过方向

    def stops(self):
        return sum("已经停手" in text for text, _ in self.task.said)

    FAR = -600., 350.                       # 七百米开外；头一程、两处之间来回，都不是正对着它飞

    def test_it_is_lit_all_night_and_every_group_is_fought(self):
        """七百米外一只，图标整晚不灭：刚开始站着就看到、还说不准的停一回，往旁边飞一小段就知道它远；转三圈，一处不封，一次不问，再没停过。证明它远的那几眼写进记录。"""
        world = DistantWorld(self.FAR, n=2, gap=64.)
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.go(lambda: loop.meter.visits >= 6)
        self.assertEqual([], world.violations)
        self.assertEqual((1, 0), (self.stops(), world.asked.count("yours")))
        self.assertFalse([spot.key for spot in loop.plan.spots if loop._shut(spot)])
        self.assertEqual(0, loop.found, "不算这几处刷出来的")
        self.assertIn("太远了，不为它停", self.said())
        rows = self.rows()
        proof = next(row["far"] for row in rows if "far" in row)
        self.assertEqual({"at", "ago", "way", "low", "high", "by", "new"}, set(proof))
        self.assertTrue(any("passed_far" in row for row in rows))
        self.assertEqual(1, sum("sidelong" in row for row in rows))

    def test_only_a_mark_and_no_icon(self):
        """远处那只只画浮标，读几眼就有一眼读不出几米，转镜头的时候还钉在画面边上：不停、不问、不封，照打。"""
        world = FloatWorld(self.FAR, n=2, gap=64.)
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.go(lambda: loop.meter.visits >= 4)
        self.assertEqual(([], 0, 0), (world.violations, self.stops(), world.asked.count("yours")))
        self.assertFalse([spot.key for spot in loop.plan.spots if loop._shut(spot)])

    def test_teleporting_to_every_group(self):
        """去哪一处都传送，走过的路说明不了远近，中间五分多钟看不到它：头一回停下、往旁边飞一段看出来是远的，再来就认得，不再停。"""
        world = HopWorld(self.FAR, n=2, gap=64.)
        port, loop = self.begin(world, after="continue", raise_first=False)
        self.go(lambda: loop.meter.visits >= 3)
        self.assertEqual([], world.violations)
        self.assertEqual((1, 0), (self.stops(), world.asked.count("yours")))

    def test_near_ones_still_stop_it(self):
        """八十来米外的、远的一直亮着时别的方向又冒出来一只的、远的没了换成近的：照旧停、照旧叫他，一刀都不打在它们身上。"""
        for name, first, change in (("八十来米外", LeftBehindTests.FAR, None), ("别的方向", self.FAR, lambda stars: [*stars, (-60., 25.)]), ("走近了", self.FAR, lambda stars: [(-60., 25.)])):
            with self.subTest(name):
                (self.folder / "state.json").unlink(missing_ok=True)
                world = DistantWorld(first, n=2, gap=64.)
                port, loop = self.begin(world, after="continue", raise_first=False)
                if change:
                    self.go(lambda: loop.meter.visits >= 2)
                    self.assertEqual((1, 0), (self.stops(), world.asked.count("yours")))
                    world.stars = change(world.stars)
                self.go(lambda: "yours" in world.asked)
                self.assertEqual([], world.violations)

    def test_switched_off_it_is_as_before(self):
        world = DistantWorld(self.FAR, n=2, gap=64.)
        port, loop = self.begin(world, after="continue", raise_first=False)
        with patch.object(far_sight, "ON", False):
            self.assertIsNone(port._left_there())
            self.go(lambda: "yours" in world.asked)

    def ask(self, view=0., **run):
        """站在 (-45, 0)，镜头朝 view，什么都还没证明。返回 (世界, 端口, 放哨, 问法)。"""
        world = DistantWorld(n=2, gap=45.)
        port, loop = self.begin(world)
        world.at, watch, real = (-45., 0.), NS(floats=()), world.state
        loop.run.update(run)
        port.state = lambda: NS(**{**vars(real()), "view": view})

        def says(icons, metres=None, floats=()):                # 一秒问一回：米数要隔开一秒读到两回才信
            world.t += 1.
            watch.floats = floats
            return bool(port._left_there(watch)(icons, metres))
        return world, port, watch, says

    icon = staticmethod(LeftBehindTests.icon)

    def test_metres_on_the_screen_must_be_the_same_one(self):
        """旁边六十米有一只，它自己的浮标让身子挡住了；远处另一只的浮标写着 412，差四十度：不能把近的当成远的。正对着的才算，还要读到两回。"""
        world, port, watch, says = self.ask()
        far = ((0., 412, False),)
        for _ in range(3):
            self.assertFalse(says([self.icon(40.)], [math.inf], far))
        self.assertFalse(says([self.icon(40.)]), "没有记下来")
        self.assertEqual([False, True], [says([self.icon(0.)], [math.inf], far) for _ in range(2)])
        self.assertTrue(says([self.icon(0.)]), "记下了：只剩图标也认得")
        self.assertFalse(says([self.icon(0.), self.icon(90.)]), "多出来一个")
        self.assertFalse(says([self.icon(0., .5)]), "进到圆里了")
        self.assertFalse(says([self.icon(0.)], [45], ((0., None, False),)), "画面上写着 45")
        self.assertFalse(says([self.icon(0.)], [None], ((0., None, False),)), "近处画得大的，读不出来")
        self.assertTrue(says([self.icon(0.)], [math.inf], ((0., None, False),)), "小的读不出几米，正朝着它")

    def test_not_told_by_metres(self):
        """镜头朝哪边不知道、浮标钉在画面边上、那个方向上有两个图标的，都对不上是谁的：有图标就照旧停。"""
        for name, view, icons, floats in (("不知道镜头朝哪", None, [self.icon(0.)], ((0., 412, False),)), ("钉在边上", 0., [self.icon(0.)], ((0., 412, True),)),
                                          ("两个图标", 0., [self.icon(0.), self.icon(9.)], ((0., 412, False),)), ("不够远", 0., [self.icon(0.)], ((0., 120, False),))):
            world, port, watch, says = self.ask(view)
            with self.subTest(name):
                self.assertFalse(any(says(icons, [math.inf], floats) for _ in range(3)))

    def test_a_near_one_is_not_let_off_for_the_far_one(self):
        """远处那只的图标亮着。画面上朝着别的方向的小浮标读不出几米，说的是另一只：停。说不出朝哪边的，远处那只自己的浮标已经在画面上了，也不能再拿它抵。"""
        world, port, watch, says = self.ask()
        far, right = (0., 412, False), hunt_hands.FOCAL * math.tan(math.radians(40.))
        for _ in range(2):
            says([self.icon(0.)], [math.inf], (far,))
        self.assertTrue(says([self.icon(0.)], [math.inf], ((.8, None, True),)), "钉在边上的那个就是它自己的")
        self.assertFalse(says([self.icon(0.)], [math.inf], ((right, None, False),)))
        self.assertFalse(says([self.icon(0.)], [math.inf] * 2, (far, (right, None, False))))
        self.assertFalse(says([self.icon(0.)], [math.inf] * 2, (far, (.8, None, True))))
        self.assertFalse(says([self.icon(0.)], [math.inf] * 2, (far, (.05, None, False))), "朝着同一边还有一个")

    def test_the_camera_was_turning(self):
        """镜头朝哪边量得太早、或者正在转：浮标的方向会错几十度，412 会配到旁边六十米那只的图标上。一条都不许记。"""
        for name, view, late in (("量得太早", lambda k: 40., .8), ("正在转", lambda k: 40. if k % 2 == 0 else 100., .1)):
            world, port, watch, says = self.ask()
            still, seen = port.state, []
            port.state = lambda: NS(**{**vars(still()), "view": view(len(seen)), "view_at": world.t - late, "t": world.t})
            with self.subTest(name):
                for _ in range(6):
                    self.assertFalse(says([self.icon(40.)], [math.inf], ((0., 412, False),)))
                    seen.append(port._looking())
                self.assertEqual(((), ()), (port.far._known, port.far._floats))
        self.assertTrue(all(one is None for one in seen[1:]))
        port.state = lambda: NS(**{**vars(still()), "view": 40., "view_at": world.t - .1, "t": world.t})
        world.t += 5.
        self.assertAlmostEqual(math.radians(40.), port._looking())

    def test_a_mark_that_cannot_always_be_read(self):
        """只有写着 412 的浮标，三眼里有一眼读不出来：站六十秒、再转三圈，一眼都不当在旁边。同时多一个写着 45 的，当场停。"""
        world, port, watch, says = self.ask()
        still, view = port.state, [0.]
        port.state = lambda: NS(**{**vars(still()), "view": view[0]})
        for k in range(96):
            view[0] = 0. if k < 60 else (k - 59) * 30. % 360.
            side = angle_diff(0., view[0])
            ahead = abs(side) < 38.
            self.assertTrue(says([], [math.inf], ((hunt_hands.FOCAL * math.tan(math.radians(side)) if ahead else .8, None if k % 3 == 2 else 412, not ahead),)), k)
        self.assertEqual((), port.far._known, "没有图标，不拿来说图标远")
        self.assertFalse(says([], [math.inf, 45], ((0., 412, False), (.2, None, False))))
        self.assertFalse(says([], [math.inf], ((.3, None, False),)), "别的方向上读不出来的")

    def test_only_marks_and_no_icon(self):
        """一个图标都没有、只有远处的浮标：这一眼放过，可是不留记录。写着 45 的、读不出来的停。"""
        world, port, watch, says = self.ask()
        self.assertTrue(says([], [math.inf], ((0., 412, False),)))
        self.assertTrue(says([], [math.inf], ((.5, 412, True),)), "钉在边上的也写着几米")
        self.assertEqual((), port.far._known)
        for metres, floats in (([45], ((0., None, False),)), ([None], ((0., None, False),)), ([math.inf], ((0., None, False),)), ([math.inf, 45], ((0., 412, False), (.2, None, False)))):
            with self.subTest(metres):
                self.assertFalse(says([], metres, floats))

    def test_while_one_is_being_handled(self):
        """正处理着一只、回去站着看的时候，只有远的图标亮着：不算它还在。"""
        world, port, watch, says = self.ask(special=dict(kind="闪光", place=[-45., 0.], guess=True))
        self.assertFalse(says([self.icon(0.)]))
        for _ in range(2):
            says([self.icon(0.)], [math.inf], ((0., 412, False),))
        self.assertTrue(says([self.icon(0.)]))

    def test_the_notice_rule_did_not_move(self):
        """手上正处理着一只、又放着另一只的时候，定位线程在提醒就是提醒，和以前一样。"""
        world, port, watch, says = self.ask(special=dict(kind="闪光", place=None, guess=True), left=[[-27., 80.]])
        port.said, port.heard = [(-27., 80.)], lambda: True
        port.loop._bar((-27., 80.))
        me = world.data.pixel(-45., 0.)
        port.sights = lambda: [(1., (), (("xysg", *world.data.pixel(-27., 80.), True, .9, "小地图边缘方向", 14., (*me, math.atan2(18., 80.))),))]
        self.assertIsNotNone(port._left_there())
        self.assertTrue(port._notice())
        port.loop.run["special"] = None
        self.assertFalse(port._notice())

    def test_both_kinds_at_once(self):
        """说好先不管的那只和远处那只同时挂在边上：各认各的，都当没看到。再多一个就停。"""
        world, port, watch, says = self.ask(left=[[-27., 80.]])
        port.said = [(-27., 80.)]
        port.loop._bar((-27., 80.))
        mine, far = self.icon(math.degrees(math.atan2(18., 80.))), self.icon(-90.)
        west = math.tan(math.radians(-90.) / 2)             # 镜头朝西北：远的在它左边四十五度
        port.state, real = lambda: NS(**{**vars(real()), "view": -45.}), port.state
        self.assertFalse(says([mine, far]))
        for _ in range(2):
            says([mine, far], [math.inf], ((west * hunt_hands.FOCAL, 412, False),))
        self.assertTrue(says([mine, far]))
        self.assertFalse(says([mine, far, self.icon(150.)]))

    def test_its_mark_does_not_keep_our_own_kibo_in(self):
        """远处那只在标记本里留过一条只有方向的：不耽误带着自己的奇波打，也不算旁边另有一只。没证明的照旧。"""
        world, port, watch, says = self.ask()
        me = world.data.pixel(-45., 0.)
        world.marks_["远"] = dict(id="远", region="xysg", x=me[0], y=me[1], last=world.t, suspect=True, edge=True, source="小地图边缘方向", radius=36, rays=[(*me, 0.)])
        self.assertEqual((False, ["远"]), (port._bare_of_specials(), list(port._others())))
        for _ in range(2):
            world.t += 1.
            port.far.told("xysg", *me, 0., 412)
        self.assertEqual((True, []), (port._bare_of_specials(), list(port._others())))
        world.marks_["近"] = dict(world.marks_["远"], id="近", rays=[(*me, 2.)])
        self.assertEqual((False, ["近"]), (port._bare_of_specials(), list(port._others())))

    def test_ports_that_know_nothing_of_it(self):
        """捡东西挨打还手、路上去抓的那两种端口不走这个 __init__：放哨照样问得出来，不报错，看到了照旧停、照旧走开。"""
        from src.tasks.clear_hands import ClearPort
        from src.tasks.route_catch import RoutePort, _Loop
        from tests.test_battle_play import Screen, minimap
        frame = minimap(Screen(3), icon=True).img
        for kind in (ClearPort, RoutePort):
            port = kind.__new__(kind)
            port.loop, port.told, port.senses = _Loop(), lambda: False, NS(watch=play.Lookout)
            with self.subTest(kind.__name__):
                self.assertIsNone(port._left_there())
                self.assertEqual(play.MAYBE, port._watch().glance(frame, 1.))
                self.assertEqual((None, (-math.inf, None)), (port.far, port.blink))

    def brink(self, **more):
        return dict(dict(kind=SOME, place=[-50., 0.], guess=True, brink=True, rough=False, drawn=False, touched=False, used=0, stirred=False, faint=False, here=False), **more)

    def test_a_look_from_the_side(self):
        """正对着它飞过来的，走过的路说明不了远近：叫他以前往旁边横着飞七十米，还说不准就顺着再飞五十五米，一只一回。"""
        world, port, watch, says = self.ask(special=self.brink())
        me, went = world.data.pixel(-45., 0.), []
        port._soar = lambda goal, label: went.append(goal) or ""
        port.sights = lambda: [(1., (), (("xysg", *me, True, .9, "小地图边缘方向", 36., (*me, 0.)),))]
        self.assertEqual("", port._sidelong((-50., 0.)))
        goal, more = went
        self.assertAlmostEqual(hunt_hands.SIDE_FLY_M, dist(goal, (-45., 0.)), places=3)
        self.assertLess(abs(goal[1]), 10., "它在北边，往东西两边飞")
        self.assertAlmostEqual(hunt_hands.SIDE_FLY_M + hunt_hands.SIDE_MORE_M, dist(more, (-45., 0.)), places=3)
        self.assertAlmostEqual(hunt_hands.SIDE_MORE_M, dist(more, goal), places=3)
        self.assertEqual("", port._sidelong((-50., 0.)))
        self.assertEqual(2, len(went), "一只只飞一回")
        port.loop.run["special"] = self.brink()
        port._soar = lambda goal, label: hunt_hands.STRUCK
        self.assertEqual(hunt_hands.STRUCK, port._sidelong((-50., 0.)), "路上挨打了：交给流程还手")

    def test_one_leg_is_enough(self):
        """飞完头一段就看出来是远的，或者图标没了：不再往外飞。"""
        for name, after in (("看出来了", "远"), ("图标没了", "没了")):
            world, port, watch, says = self.ask(special=self.brink())
            me, rows = world.data.pixel(-45., 0.), [(1., (), (("xysg", *world.data.pixel(-45., 0.), True, .9, "小地图边缘方向", 36., (*world.data.pixel(-45., 0.), 0.)),))]
            port.sights, went = lambda: rows, []

            def soar(goal, label):
                went.append(goal)
                if after == "没了":
                    rows.clear()
                for _ in range(2 * (after == "远")):
                    world.t += 1.
                    port.far.told("xysg", *me, 0., 412)
                return ""
            port._soar = soar
            with self.subTest(name):
                self.assertEqual("", port._sidelong((-50., 0.)))
                self.assertEqual((1, int(after == "没了")), (len(went), port.side_missed))

    def test_before_the_update_it_is_only_tried_twice(self):
        """改版以前边上那只都在一百米以内，往旁边飞白花半分钟：一趟只试两回。见过远的、扫描范围调大了的一直飞；单独关得掉。"""
        world, port, watch, says = self.ask()
        me = world.data.pixel(-45., 0.)
        port.sights = lambda: [(1., (), (("xysg", *me, True, .9, "小地图边缘方向", 36., (*me, 0.)),))]
        port._soar = Mock(return_value="")

        def times(n):
            before = port._soar.call_count
            for _ in range(n):
                port.loop.run["special"] = self.brink()
                self.assertEqual("", port._sidelong((-50., 0.)))
            return (port._soar.call_count - before) / 2         # 一回两段
        with hunt_hands.scan_range.pretend(100):
            self.assertEqual(hunt_hands.SIDE_TRIES, times(4))
            port.far.met = True
            self.assertEqual(2, times(2))
            port.far.met = False
        with hunt_hands.scan_range.pretend(300):
            self.assertEqual(1, times(1))
            (self.folder / "kibo_far.json").write_text('{"on": true, "side": false}', encoding="utf-8")
            with patch.object(far_sight, "_switch", (-math.inf, True, True)):
                self.assertEqual(0, times(1))

    def test_no_look_from_the_side(self):
        """近处看准过的、头上写着字的、碰过的、在打的不飞；两边都不许去、说不出它朝哪边、开关关着的也不飞。"""
        for name, special, more in (("看准过", self.brink(guess=False), {}), ("近处看到过", self.brink(brink=False), {}), ("头上的字", self.brink(rough=True), {}), ("在打", self.brink(stirred=True), {}), ("碰过", self.brink(touched=True), {}),
                                    ("没看到方向", self.brink(), {"sights": lambda: []}), ("不许去", self.brink(), {"shut": lambda x, z: "不行"}), ("关着", self.brink(), {"off": True})):
            world, port, watch, says = self.ask(special=special)
            me = world.data.pixel(-45., 0.)
            port._soar = Mock()
            port.sights = more.get("sights", lambda: [(1., (), (("xysg", *me, True, .9, "小地图边缘方向", 36., (*me, 0.)),))])
            port.land = replace(port.land, shut=more.get("shut"))
            with self.subTest(name), patch.object(hunt_hands, "SIDE_LOOK", not more.get("off")):
                self.assertEqual("", port._sidelong((-50., 0.)))
                port._soar.assert_not_called()


class CaptureTests(Bench):
    """单子上写了自己抓、带着凭证：停手、脱战、走回它旁边，把它交给 capture_hands，再照结果接着办。"""

    def capture(self, *ends):
        """capture_hands.start 换成假的，一回给一个结果。抓到、跑掉了，假世界里的它也没了。"""
        from src.tasks import capture_hands
        self.given, ends = [], iter(ends)
        self.go(lambda: self.world.fought)
        self.port.purse, special = NS(offer=NS(listed=()), over=Mock(), off=lambda: ""), self.world.put("xysg:0", at=(-50., 6.))

        def start(quick, bank, purse, target, **more):
            self.given.append((quick, purse, target, more, self.port.quick, self.world.mounted, dist(self.world.at, special.at)))
            end = next(ends)
            special.hp = 0. if end.how in ("caught", "gone") else special.hp
            for mob in self.world.living():
                mob.bar = False                     # 跑开以后它们都消了气：还在打人的话，capture_hands 自己就先退出来了
            self.world.advance(20.)
            return end
        self.enterContext(patch.object(capture_hands, "ready", lambda hands, cards: (hands, None)))
        self.enterContext(patch.object(capture_hands, "start", start))
        self.go()
        return special

    def end(self, how, why="星结成功。"):
        from src.tasks.capture_hands import Outcome
        return Outcome(how, why, 1)

    def test_caught_without_raising_the_tier(self):
        self.begin(World(n=1), special="capture", ticket="凭证", raise_first=False)
        self.capture(self.end("caught"))
        (hands, purse, target, more, quick, mounted, far), = self.given
        self.assertEqual((self.hands, self.port.purse, None, False), (hands, purse, quick, mounted), "打架的快手要先收起来")
        self.assertLess(far, 21., "再远就看不清它旁边有没有挨着普通的")
        self.assertEqual(("xysg", 1, True, ""), (more["plus"].region, more["plus"].tier, bool(target.special), more["halt"]()))
        self.assertEqual([], self.world.asked)
        self.assertEqual([], self.world.violations)
        self.assertEqual(["ReadTier", "SetTier", "SetTier"], [name for name, _ in self.world.drives], "只在开头调低、收尾调回")
        self.assertEqual([(target.id, "caught", "星结成功。")], self.world.told_marks, "「发现」里自动标上抓到了")
        self.assertIn("抓到了一只", self.said())

    def test_it_shook_it_off_and_is_the_same_one_next_time(self):
        self.begin(World(n=1), special="capture", ticket="凭证", raise_first=False)
        self.capture(self.end("escaped", "没抓住，它还在。"), self.end("left", "它身上已经用了 3 张。"))
        self.assertEqual(2, len(self.given))
        self.assertEqual(1, len({target.id for _, _, target, *_ in self.given}), "同一只前后要一样，它身上用过几张照这个数")
        self.port.purse.over.assert_called_once_with(self.given[0][2].id)       # 用户说抓到了：同一处以后再出来的从头数
        self.assertEqual([(self.given[0][2].id, "caught")], self.world.told_marks, "没抓住的不标，他说抓到了才标")
        self.assertEqual(["yours"], self.world.asked)
        self.assertRegex(self.said(), "找到一只特殊奇波，软件停下来等你抓，不是出错。它在「.+」旁边。它身上已经用了 3 张。处理完告诉我")

    def test_a_new_kind_is_left_on_its_page(self):
        from src.tasks.capture_hands import Outcome
        self.begin(World(n=1), special="capture", ticket="凭证", raise_first=False)
        self.world.answers["page"] = "弄好了"
        self.capture(Outcome("caught", "它是第一次抓到的，请你关掉它。", 1, page=True, back=False))
        self.assertEqual(["page"], self.world.asked)
        self.assertIn("抓到了一只", self.said())

    def test_says_when_the_odds_are_too_slim(self):
        """画面上写的把握太小、写着「等级过高」不让投的，告诉流程，它好调低再试：前面投过一张的也一样。别的缘故不投的、卡飞出去没等到结果的不算。"""
        from dataclasses import asdict
        from src.kibo import capture_view
        from src.tasks import capture_hands
        never = capture_view.said("奇波等级过高，暂无法星结").why
        slim = capture_plan.choose((capture_plan.Stock("1000001", 9, .04),), capture_plan.Rules(), 3).why
        port, loop = self.begin(World(n=1), special="capture", ticket="凭证")
        for end, poor in ((capture_hands.Outcome("left", slim), True), (capture_hands.Outcome("left", never), True), (capture_hands.Outcome("left", "没抓住，它还在。" + slim, 1), True), (capture_hands.Outcome("left", slim, 1, unsure=True), False), (capture_hands.Outcome("left", "成功率一直没看清，没有投。"), False)):
            with self.subTest(end.why, thrown=end.thrown), patch.object(capture_hands, "for_hunt", return_value=end):
                self.assertEqual({**asdict(end), "over": False, "poor": poor}, port._throw("闪光", (0., 0.)).value)

    def test_stricter_while_the_tier_can_still_go_back_down(self):
        """调高了的那一档：画面上最好的不到三成就不投，三张里留一张给低的那一档（只许一张的照用）。调回来以后照用户的设置。"""
        from src.tasks import capture_hands
        port, loop = self.begin(World(n=1), special="capture", ticket="凭证")
        used, mine = [0], capture_plan.Rules()
        purse = NS(offer=NS(each=3, listed=()), rules=lambda: mine)
        purse.left = lambda target, whole=False: (max(0, purse.rules().each - used[0]), "")
        port.purse = port._lend(purse)
        loop.low, loop.tier, loop.run["special"] = 1, 5, dict(eased=False, target="甲")
        rules = lambda: (purse.rules().least, purse.rules().each)
        self.assertEqual((hunt_hands.HIGH_LEAST, 2), rules())
        for best, do in ((.12, "leave"), (.29, "leave"), (.31, "throw")):
            self.assertEqual(do, capture_plan.choose((capture_plan.Stock("1000001", 9, best),), purse.rules(), 3).do, best)
        out = capture_hands.Outcome("left", f"没抓住，它还在。{capture_plan.ALL_USED} 2 张，每只最多 2 张。", 2, stirred=True)
        for spent, poor in ((2, True), (3, False)):
            used[0] = spent
            with self.subTest(spent=spent), patch.object(capture_hands, "for_hunt", return_value=out):
                got = port._throw("闪光", (0., 0.)).value
                self.assertEqual((poor, 2, not poor), (got["poor"], got["thrown"], "每只最多" in got["why"]))
                self.assertTrue(got["why"].startswith("没抓住，它还在。"))
        purse.offer.each = 1
        self.assertEqual((hunt_hands.HIGH_LEAST, 1), rules(), "只许一张的照用")
        purse.offer.each = 3
        for change in (lambda: loop.run["special"].update(eased=True), lambda: (loop.run["special"].update(eased=False), setattr(loop, "tier", 1)), lambda: (setattr(loop, "tier", 5), setattr(loop, "rules", replace(loop.rules, raise_first=False)))):
            change()
            self.assertEqual((mine.least, mine.each), rules())

    def test_gone_after_raising_nobody_needs_to_answer(self):
        """调高以后它不见了，人不在旁边：没有要他处理的，照单子上写的接着刷，不整夜停在那一问上。"""
        from src.kibo import hunt_loop
        self.enterContext(patch.object(hunt_loop, "KEPT_PROVEN", True))
        world = World(n=2, gap=45.)
        drive = world.drive

        def vanish(hands, job):
            done = drive(hands, job)
            for mob in world.specials() if getattr(job, "target", None) == 5 else ():
                mob.hp = 0.
            return done
        world.drive = vanish
        port, loop = self.begin(world, after="continue")
        self.go(lambda: world.fought)
        world.put(loop.spot.key, at=(world.at[0], world.at[1] + 6.))
        self.go(lambda: loop.ledger["raise"] == "vanished")
        visits = loop.meter.visits
        self.go(lambda: loop.meter.visits >= visits + 2)
        self.assertEqual(([], 1, []), (world.asked, world.tier, world.violations))

    def test_the_hand_that_captures_is_refused(self):
        """没有输入助手之类：停下，缘故交给用户，不是整趟结束。"""
        self.begin(World(n=1), special="capture", ticket="凭证", raise_first=False)
        from src.tasks import capture_hands
        self.go(lambda: self.world.fought)
        self.world.put("xysg:0", at=(-50., 6.))
        with patch.object(capture_hands, "for_hunt", side_effect=Halted("输入助手还是旧的，没有动手。")):
            self.go()
        self.assertEqual(["yours"], self.world.asked)
        self.assertIn("输入助手还是旧的", self.said())

    def test_both_sides_of_raising_in_one_sentence(self):
        from src.kibo.channel import knowledge
        port, loop = self.begin(World(n=1), low=1)
        loop.tier = 1
        loop.run["special"] = dict(place=[1., 2.])
        tiers = [dict(no=n, name=TIERS[n - 1], low=9 * n, high=9 * n, potential=potential) for n, potential in ((1, "C"), (5, "S"))]
        facts = capture_plan.Facts("1", areas={"xysg": {key: [0] * 7 for key in capture_plan.KINDS}}, bosses={}, species={KIND: (15000, 500)},
                                   boost={key: {rank: [1.1] * 7 for rank in capture_plan.RANKS} for key in capture_plan.KINDS},
                                   fade={rank: [.9, .5, .1] for rank in capture_plan.RANKS})
        with patch.object(knowledge, "world_tier", return_value={"data": {"tiers": tiers}}) as asked, patch.object(capture_plan, "load", return_value=facts):
            fair, both = self.weigh(port, 5)
            # 给它指定了卡的，只照那一种算；该用哪种说不准的，不调高
            weak, *_, strong = sorted(capture_plan.KINDS, key=lambda key: capture_plan.KINDS[key].power)
            loop.run["special"]["kind"], port.purse, said = "异色", Mock(), []
            for named in ((weak, ""), (strong, ""), ("", "没看清它是哪一种特殊奇波。")):
                port.purse.named.return_value = named
                said.append(self.weigh(port, 5))
            self.assertEqual((KIND, catch_skips.could_be("异色")), port.purse.named.call_args.args)
        self.assertEqual((False, True, (False, "")), (said[0][0], said[1][0], said[2]))
        self.assertNotIn(both, (said[0][1], said[1][1]), "没指定的照「最高用到」那一档算")
        self.assertEqual(("xysg", 0, "群落0"), asked.call_args.args)
        self.assertRegex(both, "就在第 1 档.*把握大约 .*潜能最高到 C；调到第 5 档.*潜能最高到 S。")
        self.assertIs(type(fair), bool)
        for broken in (dict(return_value={"data": {"status": "no_data"}}), dict(side_effect=OSError("库读不了"))):
            with patch.object(knowledge, "world_tier", **broken):
                self.assertEqual((False, ""), self.weigh(port, 5))


class UnsureTests(Bench):
    """端口的每一处「看不清」：绝不能填成没有。"""

    def stand(self, phase="watch"):
        """站在一群旁边，流程正走到 phase。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted, self.world.at, self.world.z = False, (-50., -14.), 10.
        loop.phase = phase
        return port, loop

    def test_nothing_special_needs_every_signal_clear(self):
        port, loop = self.stand()
        looks = [port.look() for _ in range(4)]
        self.assertTrue(looks[-1].clear)
        self.assertEqual(("", "", "", 0), (looks[-1].minimap, looks[-1].guide, looks[-1].head, looks[-1].edge))

    def test_minimap_that_cannot_be_read(self):
        port, loop = self.stand()
        self.world.icon_blur = True
        for phase in ("watch", "rest", "confirm"):
            loop.phase = phase
            look = port.look()
            self.assertEqual((UNSURE, False, ""), (look.minimap, look.clear, look.found), phase)

    def test_one_glimpse_is_unsure_two_are_certain(self):
        port, loop = self.stand("fight")
        port.look()
        special = self.world.put("xysg:0", at=(-50., 10.))
        look = port.look()
        self.assertEqual((UNSURE,) * 3, (look.minimap, look.guide, look.head), "只看到一眼：先当看不清，手停着")
        began = self.world.t
        while self.world.t < began + .8:
            self.assertEqual(UNSURE, port.look().minimap, "闪一下的不算，站着看满一秒")
        while self.world.t < began + 1.3:
            look = port.look()
        self.assertEqual(SOME, look.found)
        special.hp = 0.
        for _ in range(3):
            look = port.look()
        self.assertEqual(SOME, look.found, "打的时候看准过一次，这一场就一直算有")

    def test_marker_check_that_stopped_is_not_nothing(self):
        """画面上的标记在别的线程里认：它停了、慢了，那两样就是看不清。"""
        self.enterContext(patch.object(Watch, "far", lambda self, frame, t: None))
        port, loop = self.stand()
        for phase in ("watch", "rest"):
            loop.phase = phase
            port.look()
            look = port.look()
            self.assertEqual(("", UNSURE, UNSURE, False), (look.minimap, look.guide, look.head, look.clear), phase)

    def test_looks_on_until_it_is_sure(self):
        """两处之间隔一两秒才看一眼。像是有，就接着看到说得准为止：一直在就是有，闪一下就没了的不算。"""
        port, loop = self.begin(World(n=1))
        for gone, says in ((math.inf, SOME), (.4, "")):
            port.sentry, began, frame = Senses(self.world).watch(keep=False), self.world.t, self.world.frame
            with self.subTest(says=says), patch.object(self.world, "frame", lambda: {**frame(), "icon": self.world.t - began < gone}):
                look, _ = port._glance()
                self.assertEqual(says or UNSURE, look.minimap)
                self.assertLess(self.world.t - began, 2.5)
                self.world.advance(2.)
                self.assertEqual(says, port._glance()[0].minimap)

    def test_no_new_picture(self):
        port, loop = self.stand("rest")
        port.look()
        self.task._new_frame = lambda seconds: self.world.advance(seconds)
        look = port.look()
        self.assertEqual((UNSURE, UNSURE, UNSURE, None, None), (look.minimap, look.guide, look.head, look.targets, look.fighting))
        self.assertLess(look.frame, port.now() - .35, "旧画面不能拿来决定开打")
        loop.phase = "watch"
        port.look()
        self.world.hands_up[-1].dark_from = 0.
        look = port.look()
        self.assertFalse(look.clear)
        self.assertIsNone(look.targets)

    def test_battle_screen_hidden_for_a_moment(self):
        """特效盖住一下：看不清，不是没有，也不是换了画面。一直看不到才去认是哪一屏。"""
        port, loop = self.stand("fight")
        port.look()
        self.world.scene = "popup"
        look = port.look()
        self.assertEqual(("world", None, False), (look.scene, look.targets, look.clear))
        for _ in range(60):
            if (look := port.look()).scene != "world":
                break
        self.assertEqual("popup", look.scene)

    def test_a_screen_that_does_not_move(self):
        """加载、黑屏时画面静止，截图接口不给新的：照原来那张再认，不能出错。"""
        frame = object()
        task = NS(_boxes=Mock(return_value=[]))
        hands = NS(task=task, lent=nullcontext, sleep=Mock(), picture=Mock(return_value=None))
        with patch.object(hunt_hands, "look_at", lambda task, frame, boxes: frame), \
                patch.object(hunt_hands, "recognise", lambda look: NS(scene="loading")):
            self.assertEqual("other", hunt_hands.Senses().scene(hands, frame))
        self.assertEqual({id(frame)}, {id(call.args[0]) for call in task._boxes.call_args_list})

    def test_stopped_while_reading_the_screen(self):
        """认字的时候被叫停：这一眼就是没看清，不当成软件出错。"""
        port, loop = self.stand("rest")
        self.world.scene = "popup"
        port.senses.scene = Mock(side_effect=Halted("已经停下了"))
        look = port.look()
        self.assertEqual((UNSURE, None, "world"), (look.minimap, look.targets, look.scene))

    def test_nobody_in_view_is_not_nobody_there(self):
        """镜头外面还有没有，走到站位、转过一圈才知道。"""
        port, loop = self.stand()
        self.world.mobs["xysg:0"] = [Mob((-59., 2.))]            # 站位那边看得到，这里看不到
        looks = []
        while len(looks) < 90 and not (looks and looks[-1].targets):
            looks.append(port.look())
        self.assertIsNone(looks[0].targets)
        self.assertEqual(1, looks[-1].targets)
        self.assertNotIn(0, [look.targets for look in looks], "转到它之前不能说没有")
        self.world.mobs["xysg:0"] = []
        port._put_down()
        looks = [port.look() for _ in range(120)]
        self.assertIsNone(looks[0].targets)
        self.assertEqual(0, looks[-1].targets, "转了一整圈都没有，才算没有")

    def test_enemies_that_cannot_be_read(self):
        """有没有名牌一直看不出来，转多少圈都不能说没有。"""
        port, loop = self.stand()
        self.world.no_tags = self.world.unreadable = True
        self.world.LOCK_M = 0.
        for phase in ("watch", "rest"):
            loop.phase = phase
            self.assertEqual({None}, {port.look().targets for _ in range(120)}, phase)

    def test_health_that_cannot_be_read(self):
        port, loop = self.stand()
        self.world.hp = (None, 100, 100)
        self.assertIsNone(port.look().hp)
        self.world.hp = (40, 100, 100)
        self.assertAlmostEqual(.4, port.look().hp)

    def test_position_that_cannot_be_read(self):
        """不知道站在哪，就不能说已经在旁边了。"""
        port, loop = self.stand("travel")
        self.world.state = lambda: NS(located=False, fix=False, region=None, x=None, y=None, m_per_px=None, mounted=False, heading=None)
        port.state = self.world.state
        self.assertIsNone(port._here())
        port._go(place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual(1, len(self.world.flown))

    def test_marks_that_cannot_be_read(self):
        port, loop = self.stand("travel")
        self.world.marks = Mock(side_effect=OSError("文件坏了"))
        look = port.look()
        self.assertIsNone(look.edge)
        self.assertFalse(look.clear)

    def test_wandered_off(self):
        """追着追着离群落太远：不打了，别走进别人的领地。"""
        port, loop = self.stand()
        port.look()
        self.world.at = (20., 60.)
        look = port.look()
        self.assertIsNone(look.targets)
        self.assertIn("太远", look.why)


class FightTests(Bench):
    def ready(self, **more):
        port, loop = self.begin(World(n=1, **more))
        self.go(lambda: self.world.fought)
        return port, loop

    def test_how_a_fight_ends_reaches_the_flow(self):
        for why, targets, hp in (("won", 0, 1.), ("stuck", None, 1.), ("strong", None, 1.), ("high", None, 1.), ("downs", 3, 0.), ("retreat", 3, 0.)):
            with self.subTest(why):
                port, loop = self.ready(each=3)
                port.fight.end = play.End(why, "说明")
                look = port.look()
                self.assertEqual((targets, hp), (look.targets, look.hp))
                self.assertEqual(why == "high", look.high, "飞得太高的，流程要另外数")
                self.assertEqual(targets is None or why == "downs", bool(look.why))
                self.assertNotIn("点一次", look.why, "那是给「打眼前这一群」看的话")
        self.assertEqual(set(play.SAID), {"won", "fled", "special", "halted", "downs", "retreat"} | set(hunt_hands.OVER), "每一种结束都有说法")

    def test_asks_the_map_before_running(self):
        """往哪边走几米走不走得过去，问地形：前面有坎的不行；离这一群的站位超过十五米的不行，正往它们那边走的除外；认不出自己在哪的不行。"""
        port, loop = self.begin(World(n=1, height=lambda x, z: np.where(z > 6., 4., 10.)))
        self.go(lambda: port.fight is not None)
        world, port.aim = self.world, None                      # 镜头朝哪边，照小地图箭头
        for at, yaw, way, want in (((-50., 0.), 0., 0., True), ((-50., 3.), 0., 0., False), ((-50., 3.), 0., 180., True), ((-50., 3.), 90., -90., False),
                                   ((-50., -20.), 0., 0., True), ((-50., -20.), 180., 0., False), ((-50., -14.), 180., 0., False), ((-50., -11.), 180., 0., True)):
            world.at, world.faces = at, [(0., yaw)]
            with self.subTest(at=at, yaw=yaw, way=way):
                self.assertEqual(want, port._clear(way, 3.))
        world.at = (-50., 0.)
        port.state = lambda: NS(located=False, mounted=False, region="xysg")
        self.assertFalse(port._clear(0., 3.))

    def test_dashes_towards_a_far_one(self):
        """落在十几米外，锁上以后先闪一下再跑过去；一只最多闪一下，打完照样一只不多、一只不少。"""
        port, loop = self.begin(World(n=1, each=2, blow=100.))
        self.go(lambda: loop.meter.visits >= 1)
        self.assertTrue(1 <= len(self.world.dashes) <= 2, self.world.dashes)
        self.assertGreaterEqual(min(dist(self.world.dashes[0], m.at) for m in self.world.mobs["xysg:0"]), 5.)
        self.assertEqual(([], 2), (self.world.violations, loop.meter.kills))

    def test_only_a_group_that_is_always_full_is_left_at_once(self):
        """刷新点有几个就是几只的，打够数马上走；几个点里随机出一只的，数够了也还要看一圈。"""
        for members, want in ((((KIND, 3),), True), (((KIND, 1),), False)):
            world = World(n=1, each=3)
            world.plan = replace(world.plan, spots=tuple(replace(s, members=members) for s in world.plan.spots))
            port, loop = self.begin(world)
            self.go(lambda: port.fight is not None)
            with self.subTest(members=members):
                self.assertEqual(want, port.fight.exact)

    def test_where_everyone_lives_is_written_down(self):
        """每半秒记一行：人在哪、箭头朝哪、落地时镜头朝哪、转过多少、每个刷新点还有几米、在哪个方位。以后拿它对方向，现在只记不用。"""
        port, loop = self.begin(World(n=1, each=2))
        self.go(lambda: loop.meter.visits >= 1)
        posts = [row for row in self.rows() if row.get("post")]
        self.assertGreater(len(posts), 5)
        self.assertTrue(all(b["t"] - a["t"] >= .45 for a, b in zip(posts, posts[1:])))
        for row in posts:
            (x, z), spots = row["post"]["at"], row["post"]["spots"]
            self.assertEqual({"at", "arrow", "aim", "look", "spots"}, set(row["post"]))
            self.assertIsInstance(row["pan"], (int, float))
            for (far, way), stand in zip(spots, port.plan.spots[0].stands, strict=True):
                self.assertAlmostEqual(dist((x, z), stand), far, delta=.2)
                if far > 2.:
                    self.assertLess(abs((math.degrees(math.atan2(stand[0] - x, stand[1] - z)) - way + 180) % 360 - 180), 4.)

    def test_the_fix_that_comes_back_halfway(self):
        """头一眼认不出在哪、第二眼又认出来了：不能拿头一眼的空位置去算方位，把整趟弄停（12-23 22:38 实机）。"""
        port, world = self.ready()[0], self.world
        real, looks = port.state, []

        def state():
            looks.append(1)
            now = real()
            return NS(**{**vars(now), "located": False, "x": None, "y": None}) if len(looks) % 3 == 1 else now
        port.state = state
        for call in (port._post, lambda: port._ahead(port.plan.spots[0].stands[0][:2]), lambda: port._clear(0., 3.)):
            for _ in range(3):
                looks.clear()
                call()

    def test_the_height_of_the_plate_comes_from_the_facts(self):
        """个子高的走到多近才算够得着，照资料里名牌比身子高几米来算；没有资料、资料里没有的，就不说。"""
        for sizes, tall in ((None, {}), (NS(bodies={KIND: [2.5, 1.], "500133": [1., .9]}), {NAME: 2.5, SPECIES["500133"][0]: 1.}), (NS(bodies={}), {})):
            self.sizes = sizes
            with self.subTest(tall=tall):
                self.assertEqual(tall, self.ready()[0].fight.tall)

    def test_counting_does_not_jump_when_one_steps_out_of_view(self):
        """镜头里少了一只不等于打倒了一只：照血条数出来的算。"""
        port, loop = self.ready(each=3)
        kills = loop.meter.kills
        for m in self.world.mobs["xysg:0"]:
            if m.hp == 100.:
                m.at = (m.at[0], m.at[1] - 60.)
        look = port.look()
        self.assertGreaterEqual(look.targets, 3 - port.fight.tally.kills)
        self.assertEqual(kills, loop.meter.kills)

    def test_paused_in_a_fight_then_continued(self):
        """打到一半按暂停又继续：先跑开，再开大地图读档位，接着打。"""
        port, loop = self.ready(each=3)
        world = self.world
        loop.pause()
        self.go(lambda: loop.phase == "paused")
        blows = len(world.fought)
        loop.resume()
        self.go(lambda: len(world.fought) > blows)
        self.assertEqual("", loop.trouble)

    def test_low_health_is_left_to_the_user(self):
        """关掉「没人看着也接着打」的老样子。开着的在 test_hunt_alone_hands。"""
        self.enterContext(patch("src.kibo.hunt_loop.ALONE", False))
        port, loop = self.ready(each=3)
        self.world.hp = (20, 100, 100)
        self.go(lambda: loop.phase == "paused")
        blows = len(self.world.fought)
        self.assertIn("血量", loop.message)
        self.assertFalse(self.world.keys_held())
        self.world.hp = (100, 100, 100)
        loop.resume()
        self.go(lambda: len(self.world.fought) > blows)

    def test_our_own_kibo_is_called_back_before_and_after(self):
        """自己的奇波收不住手：开打之前确认它不在外面，停手以后也先叫它回来。"""
        port, loop = self.ready(each=3)
        calls = self.task._recall_kibo.call_count
        self.assertGreaterEqual(calls, 1)
        self.world.put("xysg:0", at=(-50., 6.))
        self.go(lambda: loop.phase == "return" or loop.question)
        self.assertGreater(self.task._recall_kibo.call_count, calls)

    def test_our_own_kibo_is_in_even_when_there_was_no_flight(self):
        """本来就站在旁边、不用飞的那一次，也要先把自己的奇波收回来。要看到「召出奇波」才算收好：收不回来、看不清，都不打这一处。"""
        for hint in ("开启骑乘轮盘长按T星结奇波动作表情唤回奇波Z", "", "动作表情"):
            with self.subTest(hint):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=1))
                world, self.task._hint_text.return_value = self.world, hint
                world.mounted, world.at, world.z = False, (-50., -14.), 10.
                self.go(lambda: loop.run["due"])
                self.assertEqual([], world.fought)
                self.assertIn("自己的奇波", self.said())
                self.task._recall_kibo.assert_called()
                self.task._hint_text.return_value = "召出奇波Z"
                self.go(lambda: world.fought)
                self.assertEqual([], world.flown)

    def test_an_account_without_a_kibo_can_fight_too(self):
        """新号可能没带奇波：别的提示都认得出，就是没有「召出」「唤回」这一行。连着三眼都这样才算，有一眼看不清就不算。"""
        port, loop = self.begin(World(n=1))
        self.task._hint_text.return_value = "开启骑乘轮盘长按T星结奇波G动作表情U"
        self.assertTrue(port._kibo_in())
        self.task._hint_text = Mock(side_effect=["开启骑乘轮盘星结奇波动作表情", "", "开启骑乘轮盘星结奇波动作表情"])
        self.assertFalse(port._kibo_in())

    def test_our_own_kibo_is_in_even_when_it_only_waits(self):
        """站在旁边等重生、守着特殊奇波的时候也一样：用户暂停时可能自己把奇波叫了出来。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted, self.world.at, self.world.z = False, (-50., -14.), 10.
        self.task._hint_text.return_value = "唤回奇波Z"
        for spot in ("xysg:0", ""):
            got = port._go(place=(-50., 0.), spot=spot)
            self.assertFalse(got.ok)
            self.assertIn("自己的奇波", got.note)
        self.task._hint_text.return_value = "召出奇波Z"
        self.assertTrue(port._go(place=(-50., 0.), spot="xysg:0").ok)
        loop.phase, self.task._hint_text.return_value = "watch", "唤回奇波Z"      # 等重生的工夫又叫了出来：动手前还要再看一次
        self.assertIn("自己的奇波", port.look().why)
        self.assertIsNone(port.quick)

    def test_screen_comes_back_at_the_very_last_moment(self):
        """黑了一阵，刚要去认是哪一屏，战斗界面又回来了：这一眼手里没有快手，不出手，也不算出错。"""
        port, loop = self.ready(each=3)
        world, real = self.world, self.task._new_frame

        def back(seconds):
            world.scene = "world"
            return real(seconds)
        world.scene, self.task._new_frame, blows = "popup", back, len(world.fought)
        self.go(lambda: len(world.fought) > blows)           # go 里会查流程有没有出错

    def test_looking_does_not_use_up_the_fights_own_eyes(self):
        """打的那一套读数要拿前后两帧对照（掉没掉血）。端口看的那一眼自己另读，同一帧不喂给它两遍。"""
        port, loop = self.ready(each=3)
        with patch.object(port.fight.reader, "read") as read:
            port.look()
        read.assert_not_called()

    def test_the_hand_is_refused(self):
        """没有后台桌面、助手是旧的：快手拿不起来，说清为什么，停下等人。"""
        port, loop = self.begin(World(n=1))
        self.hands.quick = Mock(side_effect=Halted("输入助手还是旧的，没有开打。"))
        self.go(lambda: loop.phase == "paused")
        self.assertIn("输入助手还是旧的", loop.message)

    def test_stopped_in_the_middle_of_a_look(self):
        """正看着，用户点了停止：这一步就放手，不说「点继续」，也不当成出错。"""
        port, loop = self.ready(each=3)
        self.task.enabled = False
        loop.step()
        self.assertEqual(("done", ""), (loop.phase, loop.trouble))
        self.assertIsInstance(port.fatal, TaskDisabledException)
        self.assertFalse([text for text, _ in self.task.said if "点继续" in text])

    def test_the_hand_gave_up(self):
        port, loop = self.ready(each=3)
        self.world.hands_up[-1].why = "画面上出现了「购买」，已经停手，什么都没点。"
        self.go(lambda: loop.phase == "paused")
        self.assertIn("购买", loop.message)
        self.assertFalse(self.world.hands_up[-1].opened)


    def test_says_whether_anything_got_hurt(self):
        """打着过没有，每一眼都跟着说：掉过血、倒过的才算，挥了几下都没掉血的不算。流程靠它分清「打着了、没打完」和「没找到」。"""
        for blow, want in ((25., True), (100., True), (0., False)):
            (self.folder / "state.json").unlink(missing_ok=True)
            port, loop = self.begin(World(n=1, each=1, blow=blow))
            look, hurt = port.look, []
            port.look = lambda: (one := look(), hurt.append(one.hurt))[0]
            self.go(lambda: len(self.world.fought) >= 4 or loop.meter.visits)
            with self.subTest(blow=blow):
                self.assertEqual((False, want), (hurt[0], any(hurt)))


class DropTests(Bench):
    """飞到跟前，在半空就下坐骑（没有摔落伤害）；底下不行的照旧停稳、压下去再下。"""
    drops = True

    def test_gets_off_in_the_air(self):
        port, loop = self.begin(World(n=1))
        world, spot = self.world, self.world.plan.spots[0]
        world.at, world.z, world.mounted, lifts = spot.where, 30., True, []
        self.wings.lift = lambda way, seconds: lifts.append(way)
        began, port.to_fight = world.t, True
        self.assertEqual("", port._land(spot.where, spot.stands))
        self.assertGreater(world.landed[0][1], 10.)
        self.assertEqual([], lifts, "不再往下压")
        self.assertLess(world.t - began, 1.6, "按下去就开打，不等站稳")

    def test_comes_down_the_old_way_when_the_ground_is_no_good(self):
        for what in ("还远", "底下不平", "不知道朝哪", "旁边没有它们"):
            with self.subTest(what):
                port, loop = self.begin(World(n=1))
                world, spot = self.world, self.world.plan.spots[0]
                world.at, world.z, world.mounted = (spot.where[0] + (60. if what == "还远" else 0.), spot.where[1]), 30., True
                if what == "底下不平":
                    port._drops_at = lambda at, stands, z=None: False
                if what == "不知道朝哪":
                    self.wings.yaw = lambda: None
                self.assertEqual("", port._land(spot.where, () if what == "旁边没有它们" else spot.stands))
                self.assertTrue(1. <= world.landed[0][1] <= 4., world.landed)

    def test_flies_the_last_stretch_when_it_stopped_short(self):
        """导航离落点十几二十米就说到了，脚下还有树：朝落点再飞一小段，到了就跳。中间比人还高的不去，照老样子挪。"""
        for tall in (False, True):
            port, loop = self.begin(World(n=1))
            world, spot = self.world, self.world.plan.spots[0]
            world.at, world.z, world.mounted, pushes, real = (spot.where[0] + 20., spot.where[1]), 30., True, [], self.wings.forward
            self.wings.forward = lambda seconds: (pushes.append(seconds), real(seconds))
            port._over_it, port.to_fight = lambda here, place, z: not tall, True
            self.assertEqual("", port._land(spot.where, spot.stands))
            with self.subTest(tall=tall):
                self.assertTrue(pushes)
                self.assertEqual(tall, world.landed[0][1] <= 4.)
                self.assertLess(dist(world.landed[0][0], spot.where), 15.)

    def test_drops_beside_them_wherever_it_can_stand_and_walk(self):
        """底下平、没有水、头顶空着、走得到就跳，离它们多近都行；头顶有树、站在水里、走不过去的不跳（12-29 实机：四十来次里只跳了十次，别的一步步挪下去，一处多花九秒）。"""
        port, loop = self.begin(World(n=1))
        stands = self.world.plan.spots[0].stands
        near = stands[0][0] + 2., stands[0][1]
        self.assertTrue(port._drops_at(near, stands))
        data = port.data
        with patch.object(data, "solids", NS(intervals=lambda x, z: [(18., 26.)])):
            self.assertFalse(port._drops_at(near, stands), "头顶有树")
        with patch.object(port, "land", hunt_hands.replace(port.land, shut=lambda x, z: True)):
            self.assertFalse(port._drops_at(near, stands), "不许去的")

    def test_changes_hands_well_before_getting_off(self):
        """换人和下坐骑挨得太近，下坐骑那一下游戏收不到，要在半空白挂四秒（12-29 实机八处都是）。已经是她在场的不按。"""
        port, loop = self.begin(World(n=1))
        world, spot = self.world, self.world.plan.spots[0]
        port.who, port.to_fight, times = 1, True, []
        real = self.wings.dismount
        self.wings.dismount = lambda going=None: (times.append(world.t), real(going))
        for up, press in (((3, time.monotonic()), True), ((1, time.monotonic()), False)):
            world.at, world.z, world.mounted, self.task.taps, port.up, port.swapped_at = spot.where, 30., True, [], up, -math.inf
            times.clear()
            self.assertEqual("", port._land(spot.where, spot.stands))
            taps = [t for t, key, _ in self.task.taps if key == play.key_for("swap1")]
            self.assertEqual(press, bool(taps))
            if press:
                self.assertGreaterEqual(times[0] - taps[-1], hunt_hands.SWAP_S - .05)
        self.task._last_digit = "2", time.monotonic() + 5.          # 飞的时候又轮着换过人
        self.assertEqual(2, port._on_field())

    def test_who_is_on_the_field_is_read_from_the_picture(self):
        """按过号不等于换成了：刚轮着换过人的那一下，游戏不收。照画面上放大的那个头像看，还不是她就再按（20261229_160449：三场落地都不是她，最久站了八秒）。"""
        port, loop = self.begin(World(n=1))
        port.who, port.to_fight, self.world.mounted, self.world.z = 1, True, True, 30.
        for slot, sure, taps in ((2, .95, 1), (1, .95, 0), (2, .4, 0), (None, 0., 0)):
            port.up, self.task._last_digit, self.task.taps = (1, time.monotonic()), ("1", time.monotonic()), []
            with self.subTest(slot=slot, sure=sure), patch("src.kibo.battle.hud.look", lambda frame, **how: NS(items={"active": NS(value=slot, sure=sure)})):
                port._swap_up(self.wings)
                self.assertEqual(taps, len([1 for _, key, _ in self.task.taps if key == play.key_for("swap1")]))

    def test_looks_up_after_getting_off_for_a_fight(self):
        """下来打一群的，镜头抬高一回，打的时候照抬高的算远近高低；骑上去以后又是放平的。去抓特殊奇波的不抬。"""
        port, loop = self.begin(World(n=1))
        world, spot = self.world, self.world.plan.spots[0]
        for fight, up in ((False, 0.), (True, hunt_hands.LIFT_DEG)):
            world.at, world.z, world.mounted, world.raised, port.to_fight = spot.where, 30., True, 0., fight
            self.assertEqual("", port._land(spot.where, spot.stands))
            self.assertEqual((up, fight), (world.raised, port.raised))
        self.assertTrue(port._go(place=spot.where, spot=spot.key).ok)
        port._take_up()
        self.assertEqual(play.LEAN - hunt_hands.LIFT_DEG, port.fight.lean)
        self.assertIs(port.drops, port.fight.drops, "一整趟共用一份：左边今天还出不出尤尼")
        port._put_down()

    def test_moves_away_from_rocks_before_calling_the_mount(self):
        """12-29 实机两回：贴着石头召，说「体型过大，无法在此上坐骑」，等满了再退出来，一回多花十一二秒。"""
        port, loop = self.begin(World(n=1))
        here, foot = (0., 0.), port.data.surface.at(0., 0.)
        self.assertFalse(port._walled(here))
        with patch.object(port, "data", NS(surface=NS(at=lambda x, z: foot + 5. * (x > .5)), solids=None)):
            self.assertTrue(port._walled(here))

    def test_a_stop_reached_on_foot_is_known_to_be_clear_too(self):
        """飞过来一路看清了没有特殊奇波，跑几步就到的下一处也算看清了，不再每只等两秒。隔得久了、远了、标着特殊奇波的不算。"""
        port, loop = self.begin(World(n=1))
        world, spot = self.world, self.world.plan.spots[0]
        here = spot.stands[0][0] + 20., spot.stands[0][1]
        world.at, world.mounted = here, False
        for cleared, want in (((world.t, here), True), ((world.t - 300., here), False), ((world.t, (here[0] + 200., here[1])), False), ((-math.inf, None), False)):
            port.cleared, port.scouted = cleared, False
            self.assertEqual("", port._beside(spot.where, spot.key))
            self.assertEqual(want, port.scouted, cleared)

    def test_turns_to_the_next_one_before_calling_the_mount(self):
        port, loop = self.begin(World(n=1))
        world, goal = self.world, self.world.plan.spots[0].where
        world.mounted, world.at, turns = False, (goal[0], goal[1] - 60.), []
        self.wings.turn = lambda degrees: turns.append(round(degrees))
        for parted, want in (((90., world.t), [-90]), ((5., world.t), []), ((None, world.t), []), ((90., world.t - 60.), [])):
            with self.subTest(parted=parted):
                turns.clear()
                port.parted = parted
                port._look_there((goal[0], goal[1] - 60.), goal)
                self.assertEqual(want, turns)


class FootTests(Bench):
    """几十米以内绕几步走得到的，跑过去，不上坐骑；洞里的点首领图标传送进去，再跑过去。"""
    feet = True

    def ready(self, world=None):
        port, loop = self.begin(world or World(n=2, gap=50.))
        world = self.world
        world.mounted, world.z, world.yaw, world.face, world.at = False, 10., 0., 0., (-50., 0.)
        self.task._hold_forward = lambda on: setattr(world, "walking", 0. if on else None)
        self.wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)
        for mob in world.mobs[world.plan.spots[0].key]:
            mob.hp = 0.                                     # 这一处刚打完，正要去下一处
        return port, loop, world

    WALL = staticmethod(lambda x, z: 10. + 30. * ((abs(x + 25.) < 3.) & (abs(z) < 9.)))          # 中间挡着一堵墙：直着走不过去，绕几步就行

    def test_runs_to_the_next_one_instead_of_flying(self):
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        spot = world.plan.spots[1]
        for k, look in enumerate((0., None, 170.)):          # 镜头朝哪边记对了、没记着、记错了
            world.at, world.yaw, world.face, port.parted, began = (-50., 0.), 0., 0., (look, world.t), world.t
            with self.subTest(look=look):
                self.assertEqual("", port._beside(spot.where, spot.key), [row for row in self.rows() if "ran" in row] if k == 2 else "")
                self.assertEqual([], world.flown)
                self.assertLessEqual(min(dist(world.at, at[:2]) for at in spot.stands), hunt_hands.CLOSE_IN_M + 1.)
                self.assertIsNone(world.walking, "到了要松开")
                self.assertLess(world.t - began, 20.)

    def test_asks_the_way_round_to_a_stand(self):
        """打的时候要去看的站位，直着走不到的绕过去：先朝拐弯的地方走，还有几米照绕着走的算；到了拐弯就朝下一个。"""
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        port.fight, goal = NS(heads=NS(pan=0.), strode=lambda: 0.), world.plan.spots[1].where
        port._facing, port._tread = lambda fix, sure=False: 0., lambda here: None
        ask = port._post_way(goal, None, ())
        far, side, leg = ask()
        self.assertGreater(far, dist(world.at, goal) + .5)
        self.assertLess(leg, far)
        self.assertAlmostEqual(dist(world.at, goal), ask.near()[0], msg="问离它多远的，还是直着量")
        world.at = goal[0] - 4., goal[1]
        world.t += 3.
        self.assertEqual(2, len(ask()), "绕过来了，直着走")

    def test_flies_when_it_cannot_run_there(self):
        """太远的、让东西卡住的，照旧飞过去；用户按了停止就停。"""
        port, loop, world = self.ready(World(n=2, gap=100.))
        spot = world.plan.spots[1]
        with patch.object(hunt_hands, "PORT_RIDE", False):
            self.assertEqual("", port._beside(spot.where, spot.key))
        self.assertEqual(1, len(world.flown), "一百米：飞")
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        spot, port.parted = world.plan.spots[1], (0., world.t)
        self.task._hold_forward = lambda on: None
        began = world.t
        self.assertEqual("", port._beside(spot.where, spot.key))
        self.assertEqual(1, len(world.flown), "推不动：飞")
        self.assertLess(world.t - began, 40.)
        port, loop, world = self.ready()
        spot, port.parted = world.plan.spots[1], (0., world.t)
        loop.stop()
        self.assertEqual("你按了停止", port._run_to((spot.where,)))
        self.assertIsNone(world.walking)

    def test_a_post_across_a_cliff_is_cut_off(self):
        """绕不过去的长墙那边的刷新点：说清走不到（第四个数是真），不给一个直着顶过去的方向。绕得过去的照旧。"""
        from src.kibo import foot_lane
        for height, cut in ((lambda x, z: 10. + 30. * (abs(x + 25.) < 3.), True), (self.WALL, False)):
            port, loop, world = self.ready(World(n=2, gap=50., height=height))
            port.parted, port._ahead = (90., world.t), lambda spot, sure=False: (dist(world.at, spot), 0.)
            port.patch = foot_lane.Patch(world.data, [(0., 0.), (-30., 0.)])
            way = port._post_way((0., 0.), None, ())()
            with self.subTest(cut=cut):
                self.assertEqual(cut, len(way) > 3 and way[3], way)

    def test_goes_round_what_stands_in_the_way(self):
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        way = port._on_foot((-50., 0.), world.plan.spots[1].stands)
        self.assertGreater(len(way), 1)
        self.assertLess(hunt_hands.foot_lane.length((-50., 0.), way), 60.)

    def test_standing_and_watching_counts_as_scouted(self):
        """开跑以前站着看了六秒、小地图没有特殊奇波：头一处走过去就到的，也算来路看清了。看不清的那一眼从头数，打过一场以后不看这个。"""
        port, loop, world = self.ready()
        look = lambda minimap="": NS(minimap=minimap, guide="", head="", found=False)
        port.cleared = -math.inf, None
        for doubt, number, clear in ((None, 0, True), (4., 0, False), (None, 1, False)):
            port.cleared, port.quiet_at, port.number = (-math.inf, None), None, number
            for k in range(8):
                port._stood_clear(look("?" if k == doubt else ""))
                world.t += 1.
            with self.subTest(doubt=doubt, number=number):
                self.assertEqual(clear, port.cleared[1] is not None)

    def test_the_ground_round_a_fight_is_known(self):
        """打斗周围那一片的碰撞网格：绕着走；站在上不去的地方的，走到离它最近的那里为止。"""
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        patch_ = hunt_hands.foot_lane.Patch(port.data, [(-25., 0.)])
        way, short = patch_.toward((-32., 0.), (-18., 0.))
        self.assertGreater(len(way), 1)
        self.assertLess(short, 1.)
        way, short = patch_.toward((-32., 0.), (-25., 0.))
        self.assertGreater(short, 2., "它在墙顶上")
        self.assertTrue(not way or abs(way[-1][0] + 25.) > 2.5)
        self.assertEqual(((-32., 8.),), patch_.toward((-32., 0.), (-32., 8.))[0], "没东西挡着，直着走")
        self.assertIsNone(patch_.toward((500., 0.), (0., 0.)))

    def test_gets_off_after_a_teleport_on_the_mount(self):
        """传送以前骑着的，传送完还骑着：先下来再跑。以前对着眼前干等四十五秒，后面几处全跟着没打（20261229_165959）。"""
        port, loop, world = self.ready()
        off = []
        port._hop_off = lambda wings, soft: off.append(1) or ""
        port.wings = lambda: NS(riding=lambda: True)
        port.data, port.task = world.data, NS(_transfer=lambda *_, **more: None, _finish_transfer_timing=lambda state: None, info_set=lambda *_: None, _hold_forward=lambda on: None, paused=False, config={},
                                         executor=NS(blocked_by_pause=lambda: False))
        port._on_foot = lambda here, stands: ()
        with patch.object(port, "_put_down", lambda: None):
            port._from_port(NS(point=NS(land=(0., 0.), name="甲")), world.plan.spots[1].stands)
        self.assertEqual([1], off)

    def test_what_the_minimap_says_wins(self):
        """小地图上量出来的镜头方向，比收手时记的、比箭头都准。"""
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        spot, port.parted, turns = world.plan.spots[1], (170., world.t), []
        port._eyed = lambda: world.yaw % 360
        real, self.wings.turn = self.wings.turn, lambda degrees: (turns.append(round(degrees)), setattr(world, "yaw", (world.yaw + degrees) % 360))
        self.assertEqual("", port._beside(spot.where, spot.key))
        self.assertEqual([], world.flown)
        self.assertLessEqual(len(turns), 4, turns)
        self.assertLess(abs(turns[0] - 90), 30)


    def test_goes_in_by_the_boss_icon_and_runs(self):
        """洞里的一处：人不在洞里，就点首领图标传送进去，再绕开首领跑过去；传送不成的这一趟不再试，照旧飞。"""
        port, loop, world = self.ready(World(n=2, gap=50., height=self.WALL))
        spot, moved = world.plan.spots[1], []
        vars(self.task).pop("_cave_no_port", None)
        by = NS(name="洞口的首领", land=world.data.pixel(-30., 14.))
        den = NS(boss_port=by, boss=None, name="演示洞")
        port._den = lambda at: den if at is not None and at[0] > -40. else None
        self.task._transfer = lambda route, state, force, station: (moved.append(station.point.name), setattr(world, "at", (-30., 14.)))
        self.task._finish_transfer_timing = lambda state: None
        world.at, port.parted = (-50., 0.), (0., world.t)
        self.assertEqual("", port._beside(spot.where, spot.key))
        self.assertEqual((["洞口的首领"], []), (moved, world.flown))
        self.assertLessEqual(min(dist(world.at, at[:2]) for at in spot.stands), hunt_hands.CLOSE_IN_M + 1.)
        self.task._transfer, world.at = Mock(side_effect=RuntimeError("点不开")), (-50., 0.)
        port._fly = lambda place, label: "飞不了"
        self.assertEqual("飞不了", port._beside(spot.where, spot.key))
        self.assertIsNone(port._port_in((-50., 0.), spot.stands), "这一趟不再试它")


port_progress = hunt_hands.HuntPort._progress


class SkimTests(Bench):
    """一百多米以内：边跑边召坐骑，贴着地骑过去，到了跟前半空跳下来（主人自己就这么走）。"""
    skims = drops = feet = True

    def ready(self, world, comes=True):
        from src.kibo import flight_motion as motion
        port, loop = self.begin(world)
        world.mounted, world.z, world.yaw, world.face, world.at = False, 10., 90., 90., (-50., 0.)
        port.parted, held, self.top = (90., world.t), [False], 0.
        for mob in world.mobs[world.plan.spots[0].key]:
            mob.hp = 0.
        self.task._flight_rates = NS(sure=True, model=motion.HANG, seconds=lambda way, metres, forward: motion.seconds_for(motion.HANG, 17., 9., way, metres, forward),
                                     gain=lambda way, seconds, forward: motion.gain(motion.HANG, 17., 9., way, seconds, forward))
        self.task._hold_forward = lambda on: held.__setitem__(0, on)
        self.wings.riding = lambda: world.mounted
        self.wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)
        ground = world.data.surface.at

        def tick():
            if held[0]:
                at = world.ahead(.9 if world.mounted else .45)
                if not world.mounted or (ground(*at) or 0.) <= world.z + .4:
                    world.at = at
            if world.mounted:
                self.top = max(self.top, world.z - ground(*world.at))
        world.on_tick = tick

        def tap(key, seconds):
            self.task.taps.append((world.t, key, world.mounted))
            if key == "space" and not world.mounted and seconds > .35:
                world.mounted, world.z = comes, ground(*world.at) + motion.summon_rise(motion.HANG, seconds)
            elif world.mounted and key in ("space", "ctrl"):
                world.z += self.task._flight_rates.gain(1 if key == "space" else -1, seconds, True)
            world.advance(seconds)
            return seconds
        self.task._tap = tap
        return port, world.plan.spots[1]

    def test_rides_low_and_jumps_off(self):
        """平的、中间有坎的、挡着一堵高墙的，都贴着地过去：不照常飞，升不到十几米，落在它们跟前，前进松开。"""
        hill = lambda x, z: 10. + 6. * (x > -20.) * (x < 20.)
        wall = lambda x, z: 10. + 60. * ((abs(x) < 3.) & (abs(z) < 12.))
        for height in (lambda x, z: x * 0. + 10., hill, wall):
            port, spot = self.ready(World(n=2, gap=90., height=height))
            world, began = self.world, self.world.t
            with self.subTest(height=height):
                self.assertEqual("", port._beside(spot.where, spot.key), [row for row in self.rows() if "skim" in row])
                self.assertEqual([], world.flown)
                self.assertFalse(world.mounted)
                self.assertLess(min(dist(world.at, at[:2]) for at in spot.stands), 14.)
                self.assertLess(world.t - began, 24.)
                self.assertLess(self.top, 14.)

    def eyes(self, port, odd=None):
        """站着看的那几眼：平常都看清了没有；odd = (第几秒, 那一眼不一样的几样, 不一样多久)。"""
        began = self.world.t

        def glance():
            self.world.advance(.2)
            here = {} if odd is None or not odd[0] <= self.world.t - began < odd[0] + (odd[2] if odd[2:] else .3) else odd[1]
            return Look(self.world.t, **{"scene": "world", "fighting": False, "targets": None, **here}), None
        return patch.object(port, "_glance", glance)

    def test_standing_and_looking(self):
        """看清满六秒才算。像有特殊奇波的、在打架的（图标会灭）、冒出血条的当场不算；糊一下的不从头数，那一会儿不算看过；糊满一秒半、眼看来不及的马上走，不站到头（20261230_071853：13 回没看成，每回白站八秒）。"""
        for odd, need, most, want, took in ((None, 6., 8., True, 6.), ((3., dict(minimap=SOME)), 6., 8., False, 3.), ((3., dict(head=SOME)), 6., 8., False, 3.), ((3., dict(fighting=True)), 6., 8., False, 3.),
                                            ((3., dict(targets=1)), 6., 8., False, 3.), ((3., dict(scene="other")), 6., 8., False, 3.), ((3., dict(minimap=UNSURE)), 6., 8., True, 6.5), ((3., dict(fighting=None)), 6., 8., True, 6.5),
                                            ((1., dict(guide=UNSURE)), 6., 8., True, 6.5), ((2., dict(fighting=None), 1.6), 6., 8., False, 3.6), ((0., dict(fighting=None), 99.), 6., 8., False, 1.6), ((0., dict(minimap=UNSURE), 99.), 1., 8., False, 1.6)):
            port, _ = self.ready(World(n=2, gap=50.))
            began = self.world.t
            with self.subTest(odd=odd), self.eyes(port, odd), patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True), patch.object(port.record, "row") as noted:
                self.assertIs(want, port._eye_up(need, most))
                self.assertAlmostEqual(took, self.world.t - began, delta=.8)
                self.assertEqual(bool(odd and SOME in odd[1].values()), port.spotted is not None)
                row = noted.call_args.kwargs
                self.assertEqual((want, bool(odd)), (row["eyed"], bool(row["broke"])), "成没成、断在哪一样，都要写下来")
        port, _ = self.ready(World(n=2, gap=50.))
        with self.eyes(port), patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True):
            with patch.object(port, "_at", lambda: None):
                self.assertFalse(port._eye_up(1., 5.), "不知道自己在哪")
            with self.eyes(port, (.1, dict(guide=UNSURE))):
                began = self.world.t
                self.assertTrue(port._eye_up(1., 5.), "只糊了一眼，路上看的还作数")
                self.assertLess(self.world.t - began, 2.)

    def test_a_ride_of_five_seconds_needs_one_more(self):
        """贴着地骑了五秒过来的，路上看过的减掉，只补一秒；传送那条已经站过一遍没看成的，不再站第二遍；上一处剩下的不带过来（20261230_071853，去 323 四回都多站了十秒）。"""
        for eyed, out, took, asked in ((5., False, 1., [1.]), (2., False, 4., [4.]), (0., False, 6., [6.]), (0., True, 0., [])):
            port, spot = self.ready(World(n=2, gap=90.))
            port.loop.run["due"][spot.key], port.scouted, port.eyed_s, port.eyed_out, was, needs = 0., False, 77., True, port._eye_up, []

            def beside(*_):
                self.assertFalse(port.eyed_out, "每一程先清掉")
                port.eyed_s, port.eyed_out = eyed, out
                return ""
            began = self.world.t
            with self.subTest(eyed=eyed, out=out), self.eyes(port), patch.object(port, "_beside", beside), patch.object(port, "_pet_ready", lambda: True), \
                    patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True), \
                    patch.object(port, "_eye_up", lambda need, most: (needs.append(need), was(need, most))[1]):
                port._go(spot.where, spot.key)
                self.assertEqual(asked, needs)
                self.assertAlmostEqual(took, self.world.t - began, delta=.5)
                self.assertIs(not out, port.scouted)

    def test_what_was_left_over_does_not_carry_on(self):
        port, spot = self.ready(World(n=2, gap=8.))
        port.eyed_s = 77.
        port._beside(spot.where, spot.key)
        self.assertLess(port.eyed_s, 10., "上一处路上看的，不算到这一处")

    def test_the_first_place_right_beside_him(self):
        """开跑时人就在头一处旁边：跑两步就到，路上没看够六秒。站着看满，自己的奇波照样带着打（20261230_022827 第 1、2 场都没带，飞得高的漏了一只）。还没到重生的先不看，等完了再看。"""
        for due, want in ((0., True), (math.inf, False)):
            port, spot = self.ready(World(n=2, gap=90.))
            port.loop.run["due"][spot.key], port.scouted, began = due, False, self.world.t
            with self.subTest(due=due), self.eyes(port), patch.object(port, "_beside", lambda *_: ""), patch.object(port, "_pet_ready", lambda: True), patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True):
                self.assertTrue(port._go(spot.where, spot.key).ok)
                self.assertIs(want, port.scouted)
                self.assertEqual(want, self.world.t - began >= hunt_hands.SCOUT_S)

    def test_one_seen_while_standing_is_handed_over(self):
        """站着补看的时候冒出来一只，标记又灭了：那一眼照样交给流程，不召奇波、不开打。"""
        port, _ = self.ready(World(n=2, gap=90.))
        with self.eyes(port, (2., dict(head=SOME))), patch.object(port, "_close_up", side_effect=AssertionError("不该拿起快手")), \
                patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True), patch.object(port, "_note_special") as noted:
            port.loop.phase = "rest"
            port._look()
            port.loop.phase = "watch"
            look = port._look()
        self.assertEqual((SOME, False, None), (look.found, port.scouted, port.spotted))
        self.assertAlmostEqual(port.clock() + port.zero, look.frame, delta=.3)
        noted.assert_called_once_with()

    def test_a_batch_that_has_just_come_out_is_watched_first(self):
        """飞到的时候刚过重生的点几秒：路上看小地图那会儿，这一批还没出来，「来路看清了」说的不是它们。和站着等到点的一样，看到过点满六秒才算；过了六秒才到的一秒都不多站。
        图标比奇波晚一会儿才亮：模拟里不补看，一批里有特殊的，到点以后两秒多就到的那几场会误伤。"""
        for late, took, want in ((.5, 5.5, True), (3., 3., True), (6.5, 0., True), (-5., 0., True)):
            port, spot = self.ready(World(n=2, gap=90.))
            port.loop.phase, port.loop.run["index"], port.scouted, began = "watch", 1, True, self.world.t
            port.loop.run["due"][spot.key] = port.now() - late
            with self.subTest(late=late), self.eyes(port), patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True), \
                    patch.object(port, "_close_up", lambda: (Look(port.now(), scene="world", fighting=False, targets=None), None)):
                port._look()
                self.assertAlmostEqual(took, self.world.t - began, delta=.5)
                self.assertIs(want, port.scouted)
        port, spot = self.ready(World(n=2, gap=90.))
        port.loop.phase, port.loop.run["index"], port.scouted = "watch", 1, True
        port.loop.run["due"][spot.key] = port.now() - .5
        with self.eyes(port, (2., dict(minimap=SOME))), patch.object(port, "_bare_of_specials", lambda: True), patch.object(hunt_hands, "ALONG", True), patch.object(port, "_note_special"), \
                patch.object(port, "_close_up", side_effect=AssertionError("看到了就不该拿起快手")):
            self.assertEqual(SOME, port._look().found)
            self.assertFalse(port.scouted)
        port.scouted, port.loop.run["due"][spot.key] = True, port.now() - .5          # 补看到一半他切走了：那一阵没人看着，回来不能还当来路看清了
        with patch.object(port, "_eye_up", side_effect=work.Away(work.AWAY)), self.assertRaises(work.Away):
            port._look()
        self.assertEqual((False, None), (port.scouted, port.cleared[1]))

    def test_looks_a_little_longer_after_teleporting(self):
        """传送过来走几步就到了，小地图没看够六秒：站着把剩下的看完，自己的奇波照样带着打。以前当成没看清、收了起来，山洞里四处只能近战干等（20261230_010312 第 8–11 场）。
        标着特殊奇波的、认不出自己在哪的，不白等，照旧收好。"""
        for more, marked, want in ((0., False, False), (hunt_hands.EYE_MORE_S, False, True), (hunt_hands.EYE_MORE_S, True, False)):
            port, spot = self.ready(World(n=2, gap=50.))
            port.scouted, port.eyed_s, began = False, 2., self.world.t
            with self.subTest(more=more, marked=marked), self.eyes(port), patch.object(hunt_hands, "ALONG", True), patch.object(hunt_hands, "EYE_MORE_S", more), patch.object(port, "_bare_of_specials", lambda: not marked), \
                    patch.object(port, "_port_in", lambda *_: object()), patch.object(port, "_from_port", lambda *_: (setattr(port, "eyed_s", 2.), "")[1]), patch.object(port, "_strolls", lambda *_: False), \
                    patch.object(port, "_skim_way", lambda *_: None), patch.object(port, "_on_foot", lambda *_: None):
                self.assertEqual("", port._beside(spot.where, spot.key))
                self.assertIs(want, port.scouted)
                self.assertLess(self.world.t - began, 5.5 if want else 1.)

    def test_rides_on_from_the_teleport_point(self):
        """太远、骑不过去的一处，旁边就有传送点：传送过去，再从那里贴着地骑。以前传送完照常升高飞，去 319 花了五十秒（20261229_183808）。"""
        port, spot = self.ready(World(n=2, gap=90.))
        world, moved = self.world, []
        beside = spot.stands[0][0] - 80., 0.
        world.at, port.land = (-400., 0.), replace(port.land, ports=(beside,))
        self.task._transfer = lambda route, state, force: (moved.append(route.waypoints[0]), setattr(world, "at", beside))
        self.task._finish_transfer_timing = lambda state: None
        self.assertEqual("", port._beside(spot.where, spot.key), self.rows()[-4:])
        self.assertEqual((1, []), (len(moved), world.flown))
        self.assertLess(min(dist(world.at, at[:2]) for at in spot.stands), 14.)
        with patch.object(hunt_hands, "PORT_RIDE", False):
            self.assertIsNone(port._port_in((-400., 0.), spot.stands, hunt_hands.PORT_RIDE))

    def test_lets_go_even_when_nothing_can_be_asked(self):
        """号被别的设备挤下线，一问在哪、朝哪就抛：手照样要收掉，不能留着没收的快手（20261229_221305）。"""
        port, spot = self.ready(World(n=2, gap=90.))
        gone = []
        port.quick, port.along = NS(__exit__=lambda *_: gone.append("手"), away=False), False
        port.fight = NS(scouted=True, pet=True, brain=NS(active=None), heads=NS(pan=0.), release=lambda: gone.append("打法"), struck_at=None)
        with patch.object(port, "state", side_effect=hunt_hands.work.SignedOut("这个号在别的设备上登录了")):
            port._put_down()
        self.assertEqual((["打法", "手"], None, None), (gone, port.quick, port.fight))
        self.assertIsNone(port.parted[0])

    def test_waiting_for_the_respawn_forgets_that_the_way_was_clear(self):
        """在原地等重生的：等下冒出来的是新的一批，来路看清了不作数，出来以后照旧先看两秒。最可能出特殊奇波的正是这一批。"""
        port, spot = self.ready(World(n=2, gap=90.))
        for phase, want in (("watch", True), ("rest", False)):
            port.scouted, port.cleared, port.loop.phase = True, (port.clock(), spot.where), phase
            with self.subTest(phase=phase), patch.object(port, "_close_up", return_value=(port._blur(), None)), patch.object(port, "_glance", return_value=(port._blur(), None)):
                port._look()
                self.assertIs(want, port.scouted)
                self.assertIs(want, port.cleared[1] is not None)

    def test_looks_again_once_the_wait_is_over(self):
        """等重生等完了：站着再看满六秒小地图，没有特殊奇波，才带着自己的奇波打。以前等过的那一处一律当没看清，奇波收着，飞得高的就放过了（20261230_013127 第 28、29 场）。
        这六秒里冒出特殊奇波的照旧收着；没带奇波的不白等。"""
        port, spot = self.ready(World(n=2, gap=90.))
        for marked, pet, want in ((False, True, True), (True, True, False), (False, False, False)):
            port.scouted, port.cleared, port.no_pet, port.quick, began = True, (port.clock(), spot.where), 0 if pet else hunt_hands.NO_PET, None, self.world.t
            with self.subTest(marked=marked, pet=pet), patch.object(port, "_close_up", return_value=(port._blur(), None)), self.eyes(port), \
                    patch.object(port, "_bare_of_specials", lambda: not marked), patch.object(hunt_hands, "ALONG", True):
                for phase in ("rest", "rest", "watch", "watch"):
                    port.loop.phase = phase
                    port._look()
                    self.assertIs(want and phase == "watch", port.scouted, phase)
                self.assertEqual(want, self.world.t - began >= hunt_hands.SCOUT_S)

    def test_the_ports_that_skip_the_setup_have_everything(self):
        """路上去抓的（RoutePort）、清掉缠上来的（ClearPort）不走 HuntPort 的 __init__：飞、落地、看一眼要用的，类上都得有。"""
        bare = object.__new__(hunt_hands.HuntPort)
        for name in ("along", "along_at", "no_pet", "up", "swapped_at", "raised", "cleared", "parted", "fallen", "whose", "patch", "stood", "quiet_at", "eyed_s", "eyed_out", "waited", "to_fight", "who", "scouted", "no_ride", "trail"):
            with self.subTest(name=name):
                getattr(bare, name)

    def test_a_long_low_ride_counts_as_having_looked(self):
        """贴着地骑了好几秒，小地图一路看着：到了就算看清过，不用从头等两秒。只骑两三秒的不算；看准过特殊奇波在旁边的不算。"""
        for gap, marks, want in ((125., (), True), (125., "旁边", False), (125., "边上的箭头", False), (30., (), False)):
            port, spot = self.ready(World(n=2, gap=gap))
            if marks == "边上的箭头":                       # 只看到方向、还没看准位置的
                marks, self.world.marks_ = (), {"甲": dict(id="甲", x=0., z=0., last=self.world.clock() + 5., suspect=True)}
            port.cleared, port.scouted = (-math.inf, None), False
            port._today = lambda marks=marks: marks
            port._near, port._new = lambda found: found or None, lambda: []
            with self.subTest(gap=gap, marks=marks):
                port._beside(spot.where, spot.key)
                self.assertEqual(want, port.scouted)

    def test_says_soon_only_when_the_fight_says_so(self):
        """来路看清了的才不用再等两秒：没有这一场、来路没看清、眼前刚冒出来一只的，都照旧等。只看不打的那一下（peace）流程来问的时候早过去了，不能拿它当条件。"""
        port, spot = self.ready(World(n=2, gap=90.))
        self.assertFalse(port.soon)
        for peace, scouted, eased, want in ((True, True, True, True), (False, True, True, True), (False, False, True, False), (False, True, False, False)):
            port.fight = NS(peace=peace, scouted=scouted, seen_t=1., _eased=lambda t, eased=eased: eased)
            with self.subTest(peace=peace, scouted=scouted, eased=eased):
                self.assertIs(want, port.soon)
        port.fight = None

    def test_turns_before_it_opens_menus(self):
        """没认出是什么画面：先转一下镜头，认出是大世界就接着走，不去开关菜单（20261229_185650：站在白花跟前，来回开关了两分钟）。"""
        port, spot = self.ready(World(n=2, gap=90.))
        seen, turned = iter(("other", "world")), []
        port.senses = NS(scene=lambda hands, frame: next(seen))
        port.hands = NS(picture=lambda: "图")
        self.wings.turn = turned.append
        port._to_world = lambda: self.fail("不用开关菜单")
        self.assertTrue(port._home().ok)
        self.assertEqual(2, len(turned))
        port.senses, port._to_world = NS(scene=lambda hands, frame: "other"), lambda: "开关菜单"
        self.assertEqual("开关菜单", port._home())

    def test_goes_the_usual_way_when_no_mount_comes_out(self):
        """坐骑没召出来的、低处过不去的（一堵长墙），照老办法。"""
        port, spot = self.ready(World(n=2, gap=90.), comes=False)
        port._beside(spot.where, spot.key)
        self.assertEqual(1, len([row for row in self.rows() if row.get("note") == "边跑边召，坐骑没出来"]))
        port, spot = self.ready(World(n=2, gap=90., height=lambda x, z: 10. + 60. * (abs(x) < 3.)))
        self.assertIsNone(port._skim_way(self.world.at, spot.stands))

    def trunk(self, world, wide=1.2):
        """路正中间一棵网格上没有的树：顶上去就过不去，横着让开才行。"""
        tick, tap = world.on_tick, self.task._tap

        def step():
            was = world.at
            tick()
            if dist(world.at, (0., 0.)) < wide:
                world.at = was

        def push(key, seconds):
            if key in ("a", "d") and world.mounted:
                a = math.radians(world.yaw + (90. if key == "d" else -90.))
                world.at = world.at[0] + 4. * seconds * math.sin(a), world.at[1] + 4. * seconds * math.cos(a)
            return tap(key, seconds)
        world.on_tick, self.task._tap = step, push

    def test_steps_aside_for_a_trunk(self):
        """顶在树干上：往旁边让开再骑，不是原地往上升（20261229_173646 第 13 处，前后花了七十五秒）。"""
        port, spot = self.ready(World(n=2, gap=90.))
        self.trunk(self.world)
        self.assertEqual("", port._beside(spot.where, spot.key), [row for row in self.rows() if "skim" in row])
        self.assertEqual([], self.world.flown)
        self.assertLess(self.top, 14.)

    def test_jumps_off_where_it_is_stuck(self):
        """怎么都过不去的：跳下来，从那里接着走，不传送。"""
        port, spot = self.ready(World(n=2, gap=90.))
        self.trunk(self.world, 14.)
        port._beside(spot.where, spot.key)
        self.assertEqual(1, len([row for row in self.rows() if row.get("note") == "骑过去的路上让东西挡住了"]))
        self.assertFalse(vars(self.task).get("_backfill_relocate"))

    def test_keeps_to_the_line(self):
        """照线走了几米、偏在哪边。"""
        line = ((10., 0.), (10., 10.))
        self.assertEqual((4., 1.), port_progress((0., 0.), line, (4., -1.), 0.))
        gone, aside = port_progress((0., 0.), line, (9., 6.), 4.)
        self.assertAlmostEqual(16., gone)
        self.assertAlmostEqual(-1., aside)
        self.assertEqual(16., port_progress((0., 0.), line, (10., 2.), 16.)[0], "不往回算")

    def test_stops_when_told_to(self):
        port, spot = self.ready(World(n=2, gap=90.))
        tick, began = self.world.on_tick, self.world.t
        self.world.on_tick = lambda: (tick(), self.world.t - began > 4. and port.loop.stop())
        self.assertEqual("你按了停止", port._beside(spot.where, spot.key))
        self.assertTrue(self.task._backfill_relocate, "还骑在半空：下一程先传送走")


class PetTests(Bench):
    """打的时候把自己的奇波带在身边；有特殊奇波的迹象就先收好。"""
    pets = True

    def ready(self, hint):
        port, loop = self.begin(World(n=1))
        self.task._hint_text = Mock(side_effect=lambda: hint[0])
        port.scouted, self.task.taps = True, []
        return port, lambda: [key for _, key, _ in self.task.taps].count("z")

    def test_calls_it_out_once_and_keeps_it(self):
        hint = ["开启骑乘轮盘长按T召出奇波Z"]
        port, pressed = self.ready(hint)
        self.assertTrue(port._pet_ready())
        self.assertEqual((1, False), (pressed(), port.along), "按了没出来的，不当它在外面")
        port, pressed = self.ready(hint)
        real = self.task._tap
        self.task._tap = Mock(side_effect=lambda *a, **k: (hint.__setitem__(0, "开启骑乘轮盘长按T唤回奇波Z"), real(*a, **k))[1])
        self.assertTrue(port._pet_ready())
        self.assertTrue(port.along)
        pressed = lambda: self.task._tap.call_count
        self.world.t += 10.
        self.assertTrue(port._pet_ready())
        self.world.t += 10.
        self.assertTrue(port._pet_ready())
        self.assertEqual(1, pressed(), "已经在外面了：再按就收回去了")
        self.assertEqual(2, self.task._hint_text.call_count, "看准了的，一分钟里不再看")
        self.task._recall_kibo.assert_not_called()

    def test_does_not_put_it_away_when_it_arrives(self):
        """20261229_154854：一路带着，一落地流程却照老规矩先收好，接着再按召出，游戏不理，一半的仗是一个人打的。去特殊奇波旁边的照旧先收。"""
        port, pressed = self.ready(["开启骑乘轮盘长按T唤回奇波Z"])
        port._beside, port._pick = Mock(return_value=""), Mock()
        self.assertTrue(port._go((0., 0.), "甲").ok)
        self.task._recall_kibo.assert_not_called()
        port._go((0., 0.))
        self.task._recall_kibo.assert_called()
        self.assertEqual(0, pressed())

    def test_a_loyal_one_stays_out(self):
        """带着星云伊欧的（主人 2026-12-30）：来路没看清、小地图边上闪过一只，都召在外面；飞、跑开也不收。旁边真看准了一只特殊的照旧收。"""
        port, pressed = self.ready(["开启骑乘轮盘长按T唤回奇波Z"])
        port.scouted, port.nebula, port.who, port._on_field, port._bare_of_specials = False, True, 1, lambda guess: 1, lambda: False
        self.assertTrue(port._pet_ready())
        self.assertEqual((True, 0), (port.along, pressed()))
        self.task._recall_kibo.assert_not_called()
        self.world.mounted, self.world.at = False, (-60., 0.)
        with patch.object(play.Play, "retreat", Mock(return_value=True)):
            self.assertTrue(port._retreat().ok)
        self.task._recall_kibo.assert_not_called()
        kept, port.to_fight, port.along, self.world.mounted = [], True, False, True
        real, port.fly = port.fly, lambda *args: (kept.append(vars(self.task).get("_kibo_along")), real(*args))[1]
        self.assertEqual("", port._soar(self.world.plan.spots[0].where, "演示"))
        self.assertEqual([True], kept)
        near = port._near
        for spotted, at in ((None, (0., 0.)), ((None, None), None)):          # 真看准过一只；刚才站着看的时候像是有一只，还没定出在哪
            port.spotted, port._near, port.along = spotted, lambda marks: at, True
            self.task._recall_kibo.reset_mock()
            port._pet_ready()
            self.task._recall_kibo.assert_called()
            self.assertFalse(port.along)
        port.spotted, port._near = None, near

    def test_a_loyal_one_is_called_until_it_is_out(self):
        """每回落了地都看：没在外面就召；头一下游戏没理的再按一回，出来了就不再按。别的奇波照旧三回召不出来就算了。"""
        hint, real = ["开启骑乘轮盘长按T召出奇波Z"], None
        port, _ = self.ready(hint)
        port.nebula, port.who, port._on_field, port.scouted, taps, real = True, 1, lambda guess: 1, False, [], self.task._tap

        def tap(*a, **k):
            taps.append(self.world.t)
            hint[0] = "开启骑乘轮盘长按T唤回奇波Z" if len(taps) == 2 else hint[0]
            return real(*a, **k)
        self.task._tap = tap
        self.assertTrue(port._pet_ready())
        self.assertEqual((2, True), (len(taps), port.along))
        self.world.t += 30.
        hint[0] = "开启骑乘轮盘长按T召出奇波Z"                 # 换过人、自己回去了
        self.assertTrue(port._pet_ready())
        self.assertGreater(len(taps), 2)
        for _ in range(9):
            self.world.t += 30.
            port._pet_ready()
        self.assertGreater(len(taps), 12, "不会召了几回就不管了")
        self.world.t += 30.
        before, port.wings().sleep = len(taps), lambda seconds: self.loop.stop()          # 按完头一下、等着的时候点了停止
        port._pet_ready()
        self.assertEqual(before + 1, len(taps))

    def test_only_hers_stays_out(self):
        """上场的不是带星云伊欧的那位（倒下了、没换上来、认不出）：跟着的是别人的奇波，会自己去打。来路没看清的照旧先收。"""
        for seat in (2, 0):
            port, pressed = self.ready(["开启骑乘轮盘长按T召出奇波Z"])
            port.nebula, port.who, port._on_field, port.scouted = True, 1, lambda guess: 1 if guess else seat, False          # 上次按过的是 1，可画面上认不出：不算
            port._pet_ready()
            with self.subTest(seat=seat):
                self.assertEqual((0, False), (pressed(), port.along))
                self.task._recall_kibo.assert_called()

    def test_a_loyal_one_is_checked_during_the_fight(self):
        """打着的时候隔三秒看一眼右边那行字：没在外面当场召出来。骑着、看不清的不按；像有特殊奇波的、刚收回去的不召。"""
        port, _ = self.ready([""])
        said, called = ["召出奇波"], []
        self.task.ocr = lambda *box, frame=None: [NS(name=said[0])]
        fight = port.fight = NS(pet=False, says=play.NONE, stowed_at=-math.inf)
        fight.call = lambda: (called.append(self.world.t), setattr(fight, "pet", None))
        self.loop.phase, port.nebula = "fight", True
        port._call_out(None, self.world.t)
        port._call_out(None, self.world.t)
        self.assertEqual((1, False), (len(called), port.along), "按了还没看见出来，不当它在外面")
        self.world.t += hunt_hands.CALL_S + .1
        said[0] = "唤回奇波"
        port._call_out(None, self.world.t)
        self.assertEqual((1, True), (len(called), port.along))
        for text, says, stowed, want in (("退出骑乘", play.NONE, -math.inf, 0), ("召出奇波", play.MAYBE, -math.inf, 0), ("召出奇波", play.NONE, 1., 0), ("召出奇波", play.NONE, 5., 1)):
            self.world.t += 10.
            called.clear()
            said[0], fight.says, fight.stowed_at, fight.pet = text, says, self.world.t - stowed, False
            port._call_out(None, self.world.t)
            with self.subTest(text=text, says=says, stowed=stowed):
                self.assertEqual(want, len(called))
        for name, off in (("旁边真看准过一只", lambda: setattr(port, "_near", lambda marks: (0., 0.))), ("不在打了", lambda: setattr(self.loop, "phase", "clean"))):
            self.world.t += 10.
            called.clear()
            near = port._near
            off()
            port._call_out(None, self.world.t)
            with self.subTest(name):
                self.assertEqual([], called)
            port._near, self.loop.phase = near, "fight"
        said[0], fight.says, fight.pet = "召出奇波", play.NONE, False
        self.world.t += 10.
        called.clear()
        read, port._pet_words = port._pet_words, lambda frame: (self.loop.stop(), "召出奇波")[1]          # 正认着字，他点了停止
        port._call_out(None, self.world.t)
        self.assertEqual([], called)
        self.assertTrue(self.loop.held)
        self.world.t += 10.
        port._pet_words = read
        port._call_out(None, self.world.t)
        self.assertEqual([], called)

    def test_does_not_let_it_out_when_it_means_to_put_it_away(self):
        """按了召出、还没看见它出来，这时候像有特殊奇波：看清在外面才按收回；没出来的一下都不按，按了反而放出来。"""
        for words, presses in ((["唤回奇波"], 1), (["召出奇波"], 0), (["", "唤回奇波"], 1)):          # 头一眼让特效盖住了的，下一眼接着认
            port, loop = self.begin(World(n=1, each=1))
            self.go(lambda: loop.phase == "fight")
            fight, stows = port.fight, []
            fight.pet, fight._stow, port._pet_words = None, lambda t: fight.pet and stows.append(t), lambda frame: words[0] if len(words) == 1 else words.pop(0)
            fight.lookout.glance = lambda frame, t: play.MAYBE
            for _ in range(len(words)):
                port._close_up()
            with self.subTest(words):
                self.assertEqual(presses, len(stows))
            loop.stop()

    def test_knows_who_she_brings(self):
        """带着的是不是星云伊欧：换编队的时候就知道；没换的、点名了几号位的，看一眼编队页。"""
        for bonds, who, want in (([None, "星彩星云伊欧", None], 2, True), (["星云伊欧", "夜猫鸮", None], 2, False)):
            port, _ = self.begin(World(n=1), who=who)
            self.world.mounted = False
            port._members = Mock(side_effect=lambda: (setattr(port, "bonds", bonds), (((1, "甲", 1), (2, "乙", 1), (3, "丙", 1)), ""))[1])
            port._pick()
            port._pick()
            with self.subTest(bonds):
                self.assertEqual((want, 1), (port.nebula, port._members.call_count))

    def test_gives_up_when_there_is_none_to_call(self):
        port, pressed = self.ready(["开启骑乘轮盘长按T召出奇波Z"])
        for _ in range(6):
            self.assertTrue(port._pet_ready())
            self.world.t += 100.
        self.assertEqual(hunt_hands.NO_PET, pressed(), "召不出来的，这一趟不再一处处白按")

    def test_put_away_when_something_special_is_around(self):
        """旁边标着特殊奇波的、来路没看清的：照旧先收好、亲眼看到收好了才动手。"""
        port, pressed = self.ready(["开启骑乘轮盘长按T召出奇波Z"])
        port.along, port._near = True, lambda marks: (0., 0.)
        self.assertTrue(port._pet_ready())
        self.task._recall_kibo.assert_called()
        self.assertEqual((0, False), (pressed(), port.along))
        port, pressed = self.ready(["开启骑乘轮盘长按T召出奇波Z"])
        port.scouted = False
        self.assertTrue(port._pet_ready())
        self.task._recall_kibo.assert_called()
        self.assertEqual(0, pressed())

    def test_flies_with_it_only_to_ordinary_ones(self):
        port, _ = self.ready(["开启骑乘轮盘长按T唤回奇波Z"])
        kept, spot = [], self.world.plan.spots[0]
        real = port.fly
        port.fly = lambda *args: (kept.append(vars(self.task).get("_kibo_along")), real(*args))[1]
        for fight, along, want in ((True, True, True), (True, False, False), (False, True, False)):
            port.to_fight, port.along, self.world.at, self.world.mounted = fight, along, (-300., 0.), True
            self.assertEqual("", port._soar(spot.where, "演示"))
            told = kept.pop()
            self.assertEqual(want, bool(told))
            self.assertIs(fight, told is not None, "去特殊奇波跟前的连这个名字都不设：起飞照老样子，不边升边压镜头")
            self.assertNotIn("_kibo_along", vars(self.task), "只管这一程")

    def test_comes_back_before_running_away(self):
        port, _ = self.ready(["开启骑乘轮盘长按T唤回奇波Z"])
        port.along, port.fight, began = True, NS(stowed_at=self.world.t - .2), self.world.t
        port._stow_pet()
        self.assertGreaterEqual(self.world.t - began, .6, "刚按过一下：等右边那行字换过来再看，不然又把它召出来")
        self.assertFalse(port.along)
        self.task._recall_kibo.assert_called_once()
        for away in (True, False):
            self.task._recall_kibo.return_value, port.fight = away, NS(pet=True)
            port._stow_pet()
            self.assertIs(not away, port.fight.pet, "收好了就告诉打法：等下看到特殊奇波别再按一下 Z，那是又放出来")


class TroubleTests(Bench):
    def test_tier_that_will_not_change(self):
        for done, said in ((tier.Done(False, None, "locked", "「初之星溯」还没解锁。"), "没能调到"),
                           (tier.Done(False, None, "", "游戏停在「大地图」，按了 3 次没有反应。"), "按了 3 次没有反应")):
            with self.subTest(said):
                port, loop = self.begin(World(n=1))
                self.world.drive_says["SetTier"] = done
                self.go()
                self.assertEqual("done", loop.phase)
                self.assertIn(said, self.said())
                self.assertEqual([], self.world.fought)

    def test_tier_goes_down_but_not_back(self):
        port, loop = self.begin(World(n=1))
        self.go(lambda: self.world.fought)
        self.world.drive_says["SetTier"] = tier.Done(False, None, "", "战斗中不能换难度。")
        loop.stop()
        self.go()
        self.assertIn(f"没调回「{TIERS[4]}」", loop.message)

    def leaving(self):
        """打过一场以后叫停，游戏一直说「战斗中」，要传送走了才让换。返回 (端口, 流程, 飞了几回)。"""
        port, loop = self.begin(World(n=2, gap=150.))
        self.go(lambda: self.world.fought)
        world, real, away = self.world, port.fly, []
        world.drive_says["SetTier"] = tier.Done(False, None, "", tier.CHASED)

        def gone(*args):
            away.append(world.at)
            world.drive_says.pop("SetTier", None)
            return real(*args)
        port.fly = gone
        return port, loop, away

    def test_teleports_away_once_when_the_game_says_still_fighting(self):
        """实机 20261225_065351。按了停止的、自己到时间的都一样：只传送一回，骑上去就停，等级调回来。"""
        for pressed in (True, False):
            port, loop, away = self.leaving()
            loop.stop() if pressed else loop._clean("打够时间了")
            self.go()
            with self.subTest(pressed=pressed):
                self.assertEqual((1, 5, "moved"), (len(away), self.world.tier, loop._parting))
                self.assertLess(math.dist(away[0], self.world.at), 10., "骑上去就停，不往下一处飞")
                self.assertNotIn("没调回", loop.message)

    def test_paused_just_before_teleporting_away(self):
        """交代了传送、还没做就按了暂停：继续以后照样传送，不能当成传过、没传成。"""
        port, loop, away = self.leaving()
        loop.stop()
        self.go(lambda: port.job and port.job[0] == "escape")
        self.task.paused = True
        with patch.object(self.task, "sleep", lambda seconds: setattr(self.task, "paused", False)):
            hunt_hands._wait(self.task, loop)
        self.go()
        self.assertEqual((1, 5), (len(away), self.world.tier))

    def test_a_hungry_mount_while_leaving(self):
        """收尾传送时坐骑饿了：不算他又按了一次停止，等级照样调回来，也不说骑着。"""
        port, loop, away = self.leaving()

        def hungry(*args):
            away.append(self.world.at)
            self.world.at, self.world.mounted = (900., 900.), False
            self.world.drive_says.pop("SetTier", None)
            raise LaunchPaused("坐骑饱腹不足")
        port.fly = hungry
        loop.stop()
        self.go()
        self.assertEqual((1, 5, 1), (len(away), self.world.tier, loop._quit))
        self.assertIn("已经传送到别处", loop.message)          # 没骑上，可人确实换了地方

    def test_cannot_get_there(self):
        port, loop = self.begin(World(n=3, gap=45.))
        self.world.fly_says = False, "补飞受阻"
        self.go()
        self.assertIn("连续 3 处都没打成（到不了：补飞受阻）", loop.message)
        self.assertEqual(5, self.world.tier)

    def test_blocked_once_is_not_blocked_for_the_whole_run(self):
        """补飞那一套受阻过的地方这一趟不再去；这里同一处要来很多回，每回都重新试。"""
        port, loop = self.begin(World(n=1))
        self.task._backfill_blocked = [("xysg", (1., 2.))]
        self.go(lambda: self.world.landed)
        self.assertNotIn("_backfill_blocked", vars(self.task))

    def test_cannot_come_down(self):
        for land, why in (("下不来", "下不了坐骑"), ("挡住", "挡着")):
            with self.subTest(land):
                port, loop = self.begin(World(n=3, gap=45.))
                self.world.land_says, self.world.fly_near = land, 6.        # 停得远一点，非往前挪不可
                port._fits = lambda here, stands: False
                self.go()
                self.assertIn("连续 3 处", loop.message)
                self.assertTrue(self.task._backfill_relocate, "还骑着、卡在半路：下一程先传送走")
                self.assertIn(why, "\n".join(str(row.get("note")) for row in self.rows() if row.get("job") == "go"))

    def test_down_is_told_by_the_screen_not_by_the_slow_map(self):
        """2026-12-23 实机：已经下了坐骑，定位那边好几秒以后才改口，当成「下不了坐骑」，又传送、又召唤，白花半分钟，一趟里两次。"""
        for slow in (True, None):
            with self.subTest(slow):
                (self.folder / "state.json").unlink(missing_ok=True)
                world, since = World(n=1), []
                real = world.state

                def state():
                    now = real()
                    if not world.mounted:
                        since or since.append(world.t)
                        now.mounted = slow if world.t < since[0] + 4. else False
                    return now
                world.state = state
                loop = self.begin(world)[1]
                self.go(lambda: loop.meter.visits)
                self.assertEqual((1, False), (len(world.landed), vars(self.task).get("_backfill_relocate", False)))
                self.assertEqual((True, ""), [(row["ok"], row["note"]) for row in self.rows() if row.get("job") == "go"][-1])

    def test_walks_off_as_soon_as_it_is_down(self):
        """下了坐骑一秒左右就站稳了（12-23 手动试的），定位那边改口要好几秒：不等它，按已经下来算。以前平均要等 3.4 秒。"""
        port, loop = self.begin(World(n=1))
        world, real, down = self.world, self.world.state, []

        def state():
            now = real()
            if not world.mounted:
                down or down.append(world.t)
                now.mounted = world.t < down[0] + 4.
            return now
        port.state = world.state = state
        self.assertTrue(port._go(place=world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertLess(world.t - down[0], 1.5)
        self.assertIsNotNone(port._here(), "刚下来，定位那边还说骑着")
        self.assertFalse(vars(self.task).get("_backfill_relocate", False))
        port._fly(world.plan.spots[0].where, "又飞走了")
        (here,), _ = self.task._mark_teleport_ground.call_args
        self.assertEqual(world.data.pixel(*world.landed[0][0]), (here.x, here.y), "从脚下起飞，高度从那里算起")
        world.mounted = True
        self.assertIsNone(port._here(), "骑上了就不能再当站着")

    def test_still_saying_riding_long_after_is_believed(self):
        """只信那几秒。过了还说骑着，就是又骑上去了（用户自己按的、游戏自己上的）。"""
        port, loop = self.begin(World(n=1))
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.world.mounted = True
        self.world.advance(hunt_hands.LATE_S + 1.)
        self.assertIsNone(port._here())

    def test_feet_on_the_ground_beat_the_reckoned_height(self):
        """12-23 群落 222：高度认高了一层，人早就踩在地上了，还一直以为差 12.8 米，按着往下降了 24 回，最后算去不了。
        右边那行「起飞 双击」是踩到地才有的，看到就下来。"""
        port, loop = self.begin(World(n=1))
        self.wings.height = lambda: self.world.z + 12.8
        self.assertEqual("", port._go(place=self.world.plan.spots[0].where, spot="xysg:0").note)
        self.assertLessEqual(sum(way < 0 for way, _ in self.wings.lifts), 4)
        self.assertEqual((False, 1), (self.world.mounted, len(self.world.landed)))

    def test_a_mount_that_hangs_never_says_it_has_landed(self):
        port, loop = self.begin(World(n=1))
        self.wings.hangs = True
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertTrue(1. <= self.world.landed[0][1] <= 4.)

    def test_comes_down_in_one_go(self):
        """已经在落点上空了：停一下，一口气降到两三米，下来。以前先停五米、再停两米半，一回多花一秒多。"""
        port, loop = self.begin(World(n=1))
        world, goal = self.world, self.world.plan.spots[0].where

        def there(region, point, label, direct):
            world.at, world.z, world.mounted = goal, 26., True
            return True, "已到达"
        port.fly, start = there, world.t
        self.assertTrue(port._go(place=goal, spot="xysg:0").ok)
        self.assertLessEqual(len(self.wings.lifts), 2, "一口气降下去，差一点的再补一下")
        self.assertTrue(1. <= world.landed[0][1] <= 4.)

    def test_faces_the_group_with_the_first_step(self):
        """悬着的时候、刚下坐骑的时候都不转镜头：转了也甩回身子背后（12-23 实机 16 回里 9 回）。开打的头一步才转过去。"""
        port, loop = self.begin(World(n=1))
        world, spot, turned = self.world, self.world.plan.spots[0], []

        def there(region, point, label, direct):
            world.at, world.z, world.mounted, world.yaw = tuple(world.data.world(point.x, point.y)), 26., True, 200.
            return True, "已到达"
        port.fly, turn = there, self.wings.turn
        self.wings.turn = lambda degrees: (turned.append(world.z), turn(degrees))
        self.assertTrue(port._go(place=spot.where, spot="xysg:0").ok)
        self.assertEqual([], turned)
        self.assertIsNone(port.aim, "还没记：开打的时候才看箭头")
        world.SEE_M = world.LOCK_M = 6.             # 看不到，要先往站位走
        port._take_up()
        end = world.t + 8.
        while not port.fight.heads.turns and world.t < end:
            port.fight.scout(.1)
        middle = [sum(axis) / len(spot.stands) for axis in list(zip(*spot.stands))[:2]]
        want = math.degrees(math.atan2(middle[0] - world.at[0], middle[1] - world.at[1]))
        self.assertLess(abs((world.yaw - want + 180.) % 360. - 180.), 25.)
        self.assertLess(dist(world.landed[-1][0], world.at), 1., "先转，再迈步")
        port._put_down()

    def test_does_not_turn_twice_after_facing_the_group(self):
        """在上空转的是镜头，人没转；小地图箭头是人脸朝向，走起来才跟上。落地以后照箭头再转一遍，就背对着它们走了。"""
        for start in (200., 90., 340.):
            with self.subTest(start):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=1))
                world, spot = self.world, self.world.plan.spots[0]
                world.SEE_M = world.LOCK_M = 8.             # 落地还看不到，要先往站位走

                def there(region, point, label, direct):
                    world.at, world.z, world.mounted, world.yaw = tuple(world.data.world(point.x, point.y)), 26., True, start
                    world.face, world.faces = start, [(0., start)]
                    return True, "已到达"
                port.fly = there
                (self.folder / "hunt.jsonl").write_text("", encoding="utf-8")
                self.go(lambda: loop.phase == "fight")
                turns = [row["turn"] for row in self.rows() if "turn" in row]
                self.assertLess(sum(abs(turn) for turn in turns[1:]), 60., turns)          # 头一下是转向它们

    def test_a_bump_in_mid_air_is_not_the_ground(self):
        """12-23 实机：说碰到地了，右边却还写着「降低高度」，人在五米高就按了 T。提示说还在天上的不信，再往下按，一直到真的碰到。"""
        for hangs, high in ((False, 5.), (True, 5.), (False, 8.), (False, 10.), (False, 13.), (True, 13.)):
            with self.subTest(hangs=hangs, high=high):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=1))
                self.wings.bumps, self.wings.hangs, self.wings.bump_m = 1, hangs, high
                self.wings.height = lambda: self.world.z - (0. if self.wings.bumps else self.wings.bump_m)         # 误报以后，高度也跟着记成到了地面
                self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
                self.assertLessEqual(self.world.landed[0][1], 4.)

    def test_waits_for_the_map_to_agree_that_it_is_on_foot(self):
        """打完要走了，定位那边忽然说骑着（人早就下来了）：以前就不召坐骑，在地上按着空格乱跑了 14 秒。
        右边的提示写着没骑，就等它改口；再起飞。"""
        port, loop = self.begin(World(n=1))
        world, real, seen = self.world, self.world.state, []
        world.mounted, world.at, wrong = False, (30., 40.), world.t + 2.

        def state():
            now = real()
            now.mounted = True if world.t < wrong else world.mounted
            return now
        port.state, fly = state, port.fly
        port.fly = lambda *args: (seen.append(state().mounted), fly(*args))[1]
        port._fly(world.plan.spots[0].where, "打完就走")
        self.assertEqual([False], seen)
        (here,), _ = self.task._mark_teleport_ground.call_args
        self.assertFalse(here.mounted)

    def test_runs_away_even_if_the_map_still_says_riding(self):
        """刚下来就挨打：定位那边还说骑着，不能当成没人追、不跑。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted, port.off_at = False, self.world.t - 1.
        port.state = lambda: NS(**{**vars(self.world.state()), "mounted": True})
        port._take_up = lambda: "拿不起快手"
        self.assertEqual("拿不起快手", port._retreat().note)
        port.off_at = -math.inf
        self.assertEqual("拿不起快手", port._retreat().note, "下来好一会儿了，定位还说骑着：看右边的提示")
        self.world.mounted = True
        self.assertTrue(port._retreat().ok, "真骑着的，没有人在追")

    def test_really_runs_before_opening_a_page(self):
        """带着自己的奇波、旁边都是普通的：接着赶路的不用先跑开，骑上就走。收尾、看等级的要打开页面，照样真跑开、收好奇波。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted, port.along, loop._after = False, True, ("done", "")
        for phase, ran in (("leave", 0), ("clean", 1), ("read", 1)):
            loop.phase = phase
            with patch.object(play.Play, "retreat", Mock(return_value=True)) as retreat, self.subTest(phase):
                self.assertTrue(port._retreat().ok)
                self.assertEqual(ran, retreat.call_count)
            port.along = True

    def test_says_why_it_did_not_get_away(self):
        """没跑开的缘故分得清：真有谁在追、说不准、手被收走了。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted = False
        for pinned in ("chased", "unsure"):
            with patch.object(play.Play, "retreat", lambda fight, seconds=25.: setattr(fight, "pinned", pinned)):
                got = port._retreat()
            self.assertEqual((False, pinned), (got.ok, got.value))
        with patch.object(play.Play, "retreat", lambda fight, seconds=25.: setattr(port.quick, "why", "游戏不在后台桌面的最前面了，已经停手。")):
            got = port._retreat()
        self.assertEqual((False, "hands"), (got.ok, got.value))
        self.assertIn("最前面", got.note)

    def test_tells_of_a_special_one_seen_while_running(self):
        """跑开的路上看准过一只：跑没跑开、手有没有被收走，都要告诉流程。跑完快手一收，这一眼就没了。"""
        for ok, why in ((True, ""), (False, ""), (False, "助手断了")):
            for sure in (True, False):
                port, loop = self.begin(World(n=1))
                self.world.mounted = False

                def ran(fight, seconds=25.):
                    fight.lookout.sure, port.quick.why = sure, why
                    return ok
                with patch.object(play.Play, "retreat", ran), self.subTest(ok=ok, why=why, sure=sure):
                    got = port._retreat()
                    self.assertEqual((ok, sure), (got.ok, got.seen))

    def test_gets_away_by_teleport(self):
        """跑不开：说死先传送，再飞到下一处上空，骑着停住。传走了没飞到的也算；哪儿也没去成的不算。"""
        port, loop = self.begin(World(n=2, gap=150.))
        world, seen, real = self.world, [], port.fly
        world.mounted, world.at, there = False, (-60., 0.), world.plan.spots[1].where
        port.fly = lambda *args: (seen.append((self.task._backfill_relocate, args[-1])), real(*args))[1]
        self.assertTrue(port._escape(place=there).ok)
        self.assertEqual(([(True, False)], True), (seen, world.mounted))
        for moved in (True, False):
            world.mounted, world.at, port.off_at = False, (-60., 0.), -math.inf
            port.fly = lambda *args: (setattr(world, "at", (90., 40.)) if moved else None, (False, "未确认地图标题，停止传送"))[1]
            with self.subTest(moved=moved):
                got = port._escape(place=there)
                self.assertEqual(moved, got.ok)
                self.assertIn("地图标题", got.note)
        port.state = lambda: NS(**{**vars(world.state()), "mounted": True})
        self.assertFalse(port._escape(place=there).ok, "定位那边还说骑着，右边的提示写着没骑：没走成")

    def test_a_screen_it_cannot_read_is_not_a_fight(self):
        """队伍栏、技能栏一直认不出来（玩家说的「一个也没打，然后就脱离不了战斗」）：一下没打过，不能说脱离不了战斗；换几处还是这样就收工，照实说。"""
        port, loop = self.begin(World(n=4))
        frame = self.world.frame
        self.world.frame = lambda: {**frame(), "in_battle": None, "foes": None, "tags": None, "menu": True}
        self.go()
        self.assertEqual([], self.world.fought)
        self.assertNotIn("脱离不了战斗", self.said())
        self.assertRegex(loop.message, "连续 3 处都没打成（看不清楚眼前的情况")
        self.assertGreater(len({at for at, _ in self.world.landed}), 2)

    def test_a_leg_that_failed_is_noted_as_failed(self):
        port, loop = self.begin(World(n=1))
        port.blow_at, self.world.fly_says = self.world.t - 3., (False, "撞上了")
        port._fly(self.world.plan.spots[0].where, "没飞成")
        row = [row for row in self.rows() if "left_after" in row][-1]
        self.assertEqual((3., False, "撞上了"), (row["left_after"], row["ok"], row["note"]), "几秒是出发时算的，不是飞完才算")

    def test_stops_going_down_once_its_feet_touch(self):
        """高度把握不大、一段一段往下降的时候，也是踩到地就停。"""
        port, loop = self.begin(World(n=1))
        self.world.mounted, self.world.z = True, 10.
        self.wings.height = lambda: self.world.z + 9.
        port._lower(self.wings)
        self.assertEqual(1, len(self.wings.lifts))

    def test_a_pause_forgets_that_it_just_got_off(self):
        """暂停的时候用户可能自己骑上去了：不能再当刚下来，下一程先传送。"""
        port, loop = self.begin(World(n=1))
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.world.mounted = True
        port.afresh()
        self.assertTrue(self.task._backfill_relocate)
        self.assertIsNone(port._here())

    def test_does_not_wait_after_turning_on_the_spot(self):
        """原地转镜头人不动，不用等它停稳。"""
        port, loop = self.begin(World(n=1))
        world, goal, waits = self.world, self.world.plan.spots[0].where, []

        def there(region, point, label, direct):
            world.at, world.z, world.mounted, world.yaw = (goal[0] - 12., goal[1]), 26., True, 270.
            return True, "已到达"
        port.fly, port._fits, turn, sleep = there, lambda here, stands: False, self.wings.turn, self.wings.sleep
        turned = []
        self.wings.turn = lambda degrees: (turn(degrees), turned.append(1))
        self.wings.sleep = lambda seconds: (sleep(seconds), turned and waits.append((turned.pop(), seconds)))
        self.assertTrue(port._go(place=goal, spot="xysg:0").ok)
        self.assertTrue(waits)
        self.assertLessEqual(max(seconds for _, seconds in waits), .3)

    def test_keeps_a_picture_when_it_cannot_get_off(self):
        port, loop = self.begin(World(n=1))
        self.world.land_says = "下不来"
        self.wings.still = Mock()
        self.assertEqual("下不了坐骑", port._go(place=self.world.plan.spots[0].where, spot="xysg:0").note)
        self.wings.still.assert_called_once()

    def test_height_unknown_means_no_landing(self):
        port, loop = self.begin(World(n=1))
        self.wings.height = lambda: None
        self.world.nav._exact_book = lambda: NS(value=None, sigma=math.inf)
        self.assertFalse(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertTrue(self.world.mounted)

    def test_never_gets_off_while_still_high_up(self):
        """按了几次都没降下去（按键没起作用、下面有东西托着又没碰到）：不能在半空就下坐骑。"""
        port, loop = self.begin(World(n=1))
        port._over, self.wings.lift = lambda wings, place, face=None: None, lambda way, seconds: self.world.advance(seconds)
        got = port._go(place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual((False, True, []), (got.ok, self.world.mounted, self.world.landed))
        self.assertIn("没降到地面", got.note)

    def test_keys_that_do_nothing_leave_the_place_at_once(self):
        """2026-12-22、12-23 实飞：按了升降键人没动，日志写着「换地方」却不换，每两秒再试一次，站了四十来秒。"""
        port, loop = self.begin(World(n=1))
        presses = []
        self.wings.lift, self.wings.gave_up = lambda way, seconds: (presses.append(way), self.world.advance(seconds))[0], lambda: len(presses) >= 2
        got = port._go(place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual((False, True, 2), (got.ok, self.world.mounted, len(presses)))
        self.assertIn("人没动", got.note)

    def test_sliding_down_a_slope_is_on_the_ground(self):
        """12-23 实机：人挂在坐骑下面，脚踩在坡上，头一下就说碰到了。提示照旧写着「降低高度」，再按就顺着坡往下滑，看着一直在动：按了十四回、半分钟，最后说「一直没降到地面」，又传送重来。"""
        port, loop = self.begin(World(n=1))
        world, presses = self.world, []
        real = self.wings.lift

        def slide(way, seconds):
            hit = real(way, seconds)
            if way > 0 or world.z > world.data.surface.at(*world.at):
                return hit
            presses.append(seconds)
            self.wings.held = False
            return len(presses) == 1                    # 头一下说碰到了；后来的都像在往下走
        self.wings.lift, self.wings.hangs = slide, True
        self.wings.height = lambda: world.z + (0. if presses else 14.)          # 推算的高了十几米，碰到了才改过来
        self.assertTrue(port._go(place=world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertEqual((False, 0.), (world.mounted, world.landed[0][1]))
        self.assertLessEqual(len(presses), 3)

    def test_losing_the_place_for_a_moment_on_the_way_down(self):
        """降的时候有一两眼认不出位置是常事：再看一眼，不算没落成。"""
        port, loop = self.begin(World(n=1))
        real = self.wings.lift

        def lift(way, seconds):
            self.wings.blind = 2 if way < 0 else 0
            return real(way, seconds)
        self.wings.lift = lift
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertTrue(1. <= self.world.landed[0][1] <= 4.)

    def test_height_guessed_wrong_goes_down_until_it_touches(self):
        """高度没把握时不能凭推算停在半空就下坐骑：一口气按到一定碰得到地。"""
        port, loop = self.begin(World(n=1))
        self.world.nav._exact_book = lambda: NS(value=self.world.z, sigma=9.)
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        self.assertEqual(0., self.world.landed[0][1])

    def test_flying_like_an_egg_run_and_putting_everything_back(self):
        """最后几十米照飞行的规矩看卡顿、丢定位；落了地就收起来，也不再转镜头；脚下的地面记作高度的起点。"""
        port, loop = self.begin(World(n=1))
        seen = []
        real = self.wings.turn
        self.wings.turn = lambda degrees: (seen.append((self.task._in_navigation, self.task._exact_region)), real(degrees))
        goal, spots = self.world.plan.spots[0].where, []

        def short(region, point, label, direct):                # 飞到了十米外，还要自己挪过去
            spots.append(self.world.data.world(point.x, point.y))
            self.world.at, self.world.z, self.world.yaw = (spots[0][0] - 10., spots[0][1]), 25., 180.
            return True, "已到达"
        port.fly, port._fits = short, lambda here, stands: False
        self.assertTrue(port._go(place=goal, spot="xysg:0").ok)
        self.assertLess(dist(self.world.landed[0][0], spots[0]), 4.)
        self.assertEqual([(True, "xysg")], sorted(set(seen), reverse=True))
        self.assertEqual((False, None), (self.task._in_navigation, self.task._exact_region))

    def test_height_starts_from_the_ground_it_takes_off_from(self):
        """打完一场人可能走出去几十米，暂停的时候用户也可能自己走开：每次从地上起飞都从那时脚下的地面算高度。骑着的接着原来的账算。"""
        port, loop = self.begin(World(n=1))
        port._fly(self.world.plan.spots[0].where, "骑着过去")
        self.task._mark_teleport_ground.assert_not_called()
        self.world.mounted, self.world.at = False, (30., 40.)
        port._fly(self.world.plan.spots[0].where, "从地上过去")
        (here,), _ = self.task._mark_teleport_ground.call_args
        self.assertEqual((self.world.data.pixel(30., 40.), False), ((here.x, here.y), here.mounted))

    def test_springs_up_in_one_go(self):
        """打的时候镜头转来转去，和人脸朝的早就不是一边：上坐骑以前先对齐，起飞照小地图箭头转向才转得对。空格要按到够高，一次说好。"""
        port, loop = self.begin(World(n=1))
        world, goal = self.world, self.world.plan.spots[0].where
        world.mounted, world.at, world.yaw, world.face = False, (goal[0], goal[1] - 60.), 120., 330.
        self.task._flight_rates, port.land = NS(sure=True), replace(port.land, ground=world.ground)
        asked, fly = [], port.fly
        port.fly = lambda *args: (asked.append((self.task._face_first, self.task._summon_to)), fly(*args))[1]
        port._fly(goal, "打完就走")
        (ahead, high), = asked
        self.assertTrue(ahead)
        self.assertAlmostEqual(hunt_plan.CRUISE_M + hunt_hands.SPARE_M, high, delta=1.)
        with patch.object(hunt_plan, "flat", lambda data, at: False):
            world.mounted, world.at = False, (goal[0], goal[1] - 60.)
            port._fly(goal, "站在崖边")
        self.assertFalse(asked[1][0], "站在崖边的不点那一下")
        for need, want in ((41.9, 40.), (30., 33.), (18., 21.)):           # 要越过四十来米的坡：一口气按到够，不升到一半停下来再站着起飞一回
            with patch.object(hunt_plan, "rise", lambda *args, need=need: need):
                world.mounted, world.at = False, (goal[0], goal[1] - 60.)
                port._fly(goal, "前面是坡")
            self.assertAlmostEqual(want, asked[-1][1])

    def beside_a_tree(self):
        """站在地上，召不出坐骑。假的翅膀改成站着也能转、能走。"""
        port, loop = self.begin(World(n=1))
        world, wings = self.world, self.wings
        world.mounted, world.at, world.yaw, world.face = False, (0., -40.), 0., 0.
        wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)

        def forward(seconds):
            world.face = world.yaw % 360
            world.advance(seconds)
            world.at = world.ahead(3.6 * seconds)
        wings.forward = forward
        return port, world

    def test_steps_aside_where_no_mount_came_out(self):
        """先往落地时站过的那边挪，挪开两米以上才算；没召出来的地方记下来。"""
        port, world = self.beside_a_tree()
        port.stood = (20., -40.)
        self.assertTrue(port._step_aside((0., 60.)))
        self.assertGreater(world.at[0], 3.)
        self.assertAlmostEqual(-40., world.at[1], delta=.5)
        (off,) = port.no_ride
        self.assertAlmostEqual(0., math.dist((0., -40.), off))
        (here,), _ = self.task._mark_teleport_ground.call_args
        self.assertEqual(world.data.pixel(*world.at), (here.x, here.y), "高度从挪过去的地方算起")
        self.assertEqual([], world.fought)

    def test_nowhere_to_step(self):
        """四面都走不得、骑着、认不出在哪，都不动。挪了却没动的，最多试两个方向。"""
        port, world = self.beside_a_tree()
        port.land = replace(port.land, shut=lambda x, z: True)
        self.assertFalse(port._step_aside((0., 60.)))
        self.assertEqual((0., -40.), world.at)
        port, world = self.beside_a_tree()
        world.mounted = True
        self.assertFalse(port._step_aside((0., 60.)))
        port, world = self.beside_a_tree()
        self.wings.forward = Mock(side_effect=world.advance)
        self.assertFalse(port._step_aside((0., 60.)))
        self.assertEqual(2, self.wings.forward.call_count)

    def test_offers_to_step_aside_only_when_leaving_from_the_ground(self):
        port, loop = self.begin(World(n=1))
        world, goal, asked, fly = self.world, self.world.plan.spots[0].where, [], port.fly
        port.fly = lambda *args: (asked.append("_step_aside" in vars(self.task)), fly(*args))[1]
        world.mounted, world.at = False, (goal[0], goal[1] - 60.)
        port._fly(goal, "打完就走")
        world.mounted, world.at = False, (goal[0], goal[1] - 60.)
        with patch.object(hunt_plan, "flat", lambda data, at: False):
            port._fly(goal, "站在崖边")
        self.assertEqual([True, False], asked)
        self.assertNotIn("_step_aside", vars(self.task), "没用掉的不留给下一次")
        world.mounted, world.at, port.no_ride = False, (goal[0], goal[1] - 60.), [(goal[0] + 3., goal[1] - 60.)]
        port._step_aside = Mock(return_value=True)
        port._fly(goal, "上回在这里没召出来")
        self.assertEqual({"face": True}, port._step_aside.call_args_list[0].kwargs, "召之前先挪")

    def test_does_not_spring_when_it_is_not_sure(self):
        """没认出是哪一类坐骑、头顶有东西、要先传送的：照老办法召，升多高起飞以后再说。"""
        for what in ("坐骑", "头顶", "传送"):
            with self.subTest(what):
                port, loop = self.begin(World(n=1))
                world, goal = self.world, self.world.plan.spots[0].where
                world.mounted, world.at = False, (goal[0], goal[1] - 60.)
                self.task._flight_rates, port.land = NS(sure=what != "坐骑"), replace(port.land, ground=world.ground)
                if what == "头顶":
                    port.land = replace(port.land, ground=NS(data=world.data, need_near=world.ground.need_near, _ledges=lambda x, z, above: [(above + 5., above + 6.)]))
                if what == "传送":
                    port._direct = lambda place: False
                asked, fly = [], port.fly
                port.fly = lambda *args: (asked.append(vars(self.task).get("_face_first") and "_summon_to" not in vars(self.task)), fly(*args))[1]
                port._fly(goal, "打完就走")
                self.assertNotIn("_summon_to", vars(self.task))
                self.assertTrue(asked, "传送过去的也要对齐：落地时身子朝哪边是定死的，镜头还是原来那边")
                self.assertNotIn("_face_first", vars(self.task), "没用掉的不留给下一次")

    def test_she_is_called_up_before_getting_off(self):
        """单子上写了谁上场：还骑着、正要往下落的时候就按她的号，下来就是她。谁在场谁打的不按；填假就是老样子，下来再换。"""
        for who, on, keys in ((2, True, {"2"}), (hunt_hands.HERE, True, set()), (2, False, set())):
            port, loop = self.begin(World(n=1), who=who)
            goal = self.world.plan.spots[0].where
            self.world.at, self.world.z, self.world.mounted, port.to_fight = goal, 30., True, True
            with self.subTest(who=who, on=on), patch.object(hunt_hands, "FIRST_UP", on):
                self.assertEqual("", port._land(goal, self.world.plan.spots[0].stands))
                self.assertEqual(keys, {key for _, key, _ in self.task.taps})
                self.assertTrue(all(mounted for *_, mounted in self.task.taps), "下来以后就不按了：地上换人会甩一招")
                self.task.taps.clear()
                self.world.at, self.world.z, self.world.mounted, port.to_fight = goal, 30., True, False
                self.assertEqual("", port._land(goal, self.world.plan.spots[0].stands))
                self.assertEqual([], self.task.taps, "落在特殊奇波旁边的，一下都不按")

    def test_does_not_wait_longer_than_it_takes_to_stop(self):
        """定位说得出是哪一刻的：停稳了就走下一步，不每回都等满零点七秒；还在往前滑的，等它停。"""
        spent = {}
        for on in (True, False):
            port, loop = self.begin(World(n=1))
            world, real = self.world, self.port.state
            port.state = lambda: NS(**{**vars(real()), "fix_at": 1000. + round(world.t, 1)})
            goal = world.plan.spots[0].where
            world.at, world.z, world.mounted = goal, 30., True
            with self.subTest(on=on), patch.object(hunt_hands, "SOON", on):
                began = world.t
                self.assertEqual("", port._land(goal, world.plan.spots[0].stands))
                self.assertTrue(1. <= world.landed[0][1] <= 4.)
                spent[on] = world.t - began
        self.assertLess(spent[True], spent[False] - 1.)
        at = [goal]
        port._at = lambda: at[0]
        world.on_tick = lambda: at.__setitem__(0, (at[0][0] + 1., at[0][1]))
        began = world.t
        port._still(self.wings, .7)
        self.assertGreaterEqual(world.t - began, .69, "一直在动，等满为止")

    def test_lands_on_the_side_it_came_from(self):
        """从哪边飞过来就落在哪一侧，下来身子正朝着它们。那一侧不平的，还用原来挑好的。"""
        port, loop = self.begin(World(n=1))
        spot = self.world.plan.spots[0]
        middle = [sum(axis) / len(spot.stands) for axis in zip(*(at[:2] for at in spot.stands))]
        for way in ((0., -300.), (0., 300.), (300., 0.), (-300., 0.)):
            self.world.at, self.world.mounted = (middle[0] + way[0], middle[1] + way[1]), True
            with patch.object(port, "_direct", lambda place: True), self.subTest(way=way):
                land = port._near_side(spot.where, spot.stands)
                side = sum(a * b for a, b in zip((land[0] - middle[0], land[1] - middle[1]), way))
                self.assertGreater(side, 0., land)
        with patch.object(hunt_plan, "landing", lambda *_, **__: ((1., 1.), 9.)):
            self.assertEqual(spot.where, port._near_side(spot.where, spot.stands))
        with patch.object(port, "_den", return_value=object()), patch.object(hunt_plan, "landing", side_effect=AssertionError("洞里的不换落点")):
            self.assertEqual(spot.where, port._near_side(spot.where, spot.stands))

    def test_the_arrow_says_nothing_after_stepping_back(self):
        """12-27 第 4 场 293 秒：退过一步，人脸朝着镜头，小地图箭头差了一百八十度，照它问前面走不走得过去，问的是背后，说「走不过去」。现在说不准；记着朝哪边的照记着的。"""
        port, loop = self.begin(World(n=1))
        self.assertTrue(port._go(place=self.world.plan.spots[0].where, spot="xysg:0").ok)
        port._take_up()
        world, z = self.world, port._here()[1]
        port.off_at, port.aim, port.aim_at, world.arrow = -math.inf, None, -math.inf, lambda: 180.
        with patch.object(hunt_plan, "_walkable", lambda data, a, b, shut: b[1] > z - 1.):          # 南边是水，镜头朝北
            self.assertFalse(port._clear(0., 3.))
            port.fight.bent_at = world.t
            self.assertIsNone(port._clear(0., 3.))
            port.aim, port.aim_at = 0. - port.fight.heads.pan, world.t
            self.assertTrue(port._clear(0., 3.))
            port.aim, port.aim_at = None, -math.inf
            with patch.object(hunt_hands, "SQUARE", False):
                self.assertFalse(port._clear(0., 3.))
        port._put_down()

    def test_lands_where_it_stopped(self):
        """停下来的地方离落点几米、一样落得了脚：就地落，不再一步步挪过去。落不了脚的照旧挪。"""
        for flat in (True, False):
            with self.subTest(flat=flat):
                port, loop = self.begin(World(n=1))
                world, stand = self.world, self.world.plan.spots[0].stands
                goal = self.world.plan.spots[0].where
                world.at, world.z, pushes, real = (goal[0] - 7., goal[1] + 2.), 35., [], self.wings.forward
                self.wings.forward = lambda seconds: (pushes.append(seconds), real(seconds))
                if not flat:
                    port._fits = lambda here, stands: False
                self.assertEqual("", port._land(goal, stand))
                self.assertEqual(flat, not pushes)
                self.assertLess(dist(world.landed[0][0], (goal[0] - 7., goal[1] + 2.) if flat else goal), 4.)
                self.assertTrue(1. <= world.landed[0][1] <= 4.)

    def test_walks_over_when_it_is_quicker_than_flying(self):
        """起落一趟要十五秒，四十米走过去不到十秒。路上挨着单子外的、隔着走不过去的、再远的，照样飞。"""
        port, loop = self.begin(World(n=1))
        spot = self.world.plan.spots[0]
        x, z = spot.stands[0][:2]
        near, far = (x + 40., z), (x + 45., z)                 # 再远打法一看就说「离它们太远了」：跑过去、骑过去
        self.assertTrue(port._strolls(near, spot.stands))
        self.assertFalse(port._strolls(far, spot.stands))
        port.land = replace(port.land, others=((x + 20., z + 5., {"别的"}),))
        self.assertFalse(port._strolls(near, spot.stands), "半路要从它身边过")
        self.assertTrue(port._strolls((x + 28., z), spot.stands), "三十米以内的，和以前一样走过去")
        port.land = replace(port.land, others=((x + 20., z + 13., {"别的"}), (x - 20., z, {"别的"})))
        self.assertTrue(port._strolls(near, spot.stands))
        with patch.object(hunt_plan, "_clear", lambda data, places, tall=2.: not any(abs(at[1] - z) > .5 for at in places)):
            self.assertFalse(port._strolls(near, spot.stands), "中线走得过，肩膀宽的地方有东西挡着")
        port.land = replace(port.land, others=(), shut=lambda x, z: True)
        self.assertFalse(port._strolls(near, spot.stands))

    def test_leaving_right_after_getting_off(self):
        """刚下来，定位那边还说骑着（真的那种记录是改不得的）：照样从脚下记高度，也不为扫图的账多站一秒半。"""
        from src.kibo.map_service import MapState
        port, loop = self.begin(World(n=1))
        port.state = lambda: MapState("xysg", 40., 50., 90., 1., True, .25, None, 1., mounted=True)
        port.off_at = self.world.t - 1.
        port._fly(self.world.plan.spots[0].where, "马上就走")
        (here,), more = self.task._mark_teleport_ground.call_args
        self.assertEqual((("xysg", 40., 50.), True, False, {"scan": False}), ((here.region, here.x, here.y), here.located, here.mounted, more))

    def test_notes_how_soon_after_the_last_blow_it_left(self):
        """打完马上走，坐骑召不召得出来还没有把握：每一程记下离最后一刀几秒、去没去成。"""
        port, loop = self.begin(World(n=2, gap=70.))
        self.go(lambda: loop.meter.visits >= 2)
        legs = [row for row in self.rows() if "left_after" in row]
        self.assertEqual((None, True), (legs[0]["left_after"], legs[0]["ok"]), "第一程还没打过")
        self.assertTrue(0. < legs[1]["left_after"] < 30.)

    def test_not_knowing_whether_it_is_riding_goes_by_teleport(self):
        """看不出骑没骑，就不知道高度从哪算起：先传送，落地以后重新定准。"""
        port, loop = self.begin(World(n=1))
        self.world.at = (-50., -40.)
        near = self.world.plan.spots[0].where
        self.assertTrue(port._direct(near))
        self.world.mounted = None
        self.assertFalse(port._direct(near))

    def test_never_walks_away_from_them_after_landing(self):
        """落地以后镜头在身子背后，朝哪边都有。头一步就转向它们，一步都不往外走。箭头认不出的，走出去才知道朝哪边，也只多走几米。"""
        for start in (200., 120., 300.):
            for arrow in (True, False):
                with self.subTest(start=start, arrow=arrow):
                    (self.folder / "state.json").unlink(missing_ok=True)
                    port, loop = self.begin(World(n=1))
                    world, spot, far, real = self.world, self.world.plan.spots[0], [], self.world.arrow
                    world.SEE_M = world.LOCK_M = 8.             # 落地还看不到，要先往站位走

                    def there(region, point, label, direct):
                        world.at, world.z, world.mounted, world.yaw = tuple(world.data.world(point.x, point.y)), 26., True, start
                        world.face, world.faces = start, [(0., start)]
                        return True, "已到达"
                    port.fly, world.arrow = there, lambda: real() if arrow or world.stepped > 1. else None
                    world.on_tick = lambda: far.append(min(dist(at, world.at) for at in spot.stands)) if port.fight is not None else None
                    self.go(lambda: loop.phase == "fight")
                    self.assertLess(max(far) - far[0], .5 if arrow else 5.)

    def test_learns_which_way_it_faces_from_where_it_walked(self):
        """20261225_155555 第 18 场：水边箭头一直认不出，落地又过了八秒、没有记着的方向，就背着它们一直走，十三米走到四十七米。走出去几米就该知道朝哪边，转回来。
        记着的方向是锁定转镜头以前的（20261225_080421 第 4 场），也一样改过来；定位一闪一闪的（20261225_192844 第 1 场）也认得出。"""
        for aim, blinks in ((None, False), (130., False), (-100., False), (None, True)):
            for start in (200., 120., 300.):
                with self.subTest(aim=aim, blinks=blinks, start=start):
                    (self.folder / "state.json").unlink(missing_ok=True)
                    port, loop = self.begin(World(n=1))
                    world, spot, far, real = self.world, self.world.plan.spots[0], [], self.world.state
                    world.SEE_M = world.LOCK_M = 8.
                    self.assertTrue(port._go(place=spot.where, spot="xysg:0").ok)
                    world.yaw, world.arrow, port.off_at = start, lambda: None, -math.inf
                    port.aim, port.aim_at = None if aim is None else start + aim, world.t
                    port.state = lambda: NS(**{**vars(real()), "located": not blinks or world.t % 1. < .6})
                    port._take_up()
                    end, gap = world.t + 25., lambda: min(dist(at, world.at) for at in spot.stands)
                    while gap() > world.SEE_M and world.t < end:
                        port.fight.scout(.1)
                        far.append(gap())
                    self.assertLess(gap(), world.SEE_M + .1, "一直没走到")
                    self.assertLess(max(far) - far[0], 8.)
                    port._put_down()

    def test_walked_ground_against_the_arrow_and_the_memory(self):
        """走出去的方向什么时候算数：不知道朝哪边的，走出两米半就算；和记着的差六十度以上、又是放开走的才改；箭头认得出的，差到一百三十五度以上（人不会倒着滑）才当它认反了。看到了、正追着的不归这条管。"""
        port, loop = self.begin(World(n=1))
        world, since, walked, home = self.world, [-math.inf], [0.], self.world.at
        world.mounted, heading = False, [None]
        port.state = lambda: NS(**{**vars(world.state()), "heading": heading[0]})
        port.fight = NS(heads=NS(pan=30., led_at=-math.inf), strode=lambda: walked[0], straight=lambda: since[0])

        def walk(way, seconds=1.5, pace=4.):
            """朝 way 走这么久，每 0.1 秒问一回。返回最后一回照什么转镜头。"""
            port.trail, world.at = (), home
            for _ in range(round(seconds / .1)):
                world.t += .1
                world.at = tuple(a + pace * .1 * f(math.radians(way)) for a, f in zip(world.at, (math.sin, math.cos)))
                port._ahead(spot, sure=True)
            return port._facing(port.state(), sure=True)
        spot, near = world.plan.spots[0].where, lambda want, got: self.assertLess(abs(angle_diff(want, got)), 12., got)
        port.aim, port.aim_at = None, -math.inf
        self.assertIsNone(walk(80., .5), "才走了两米")
        near(80., walk(80.))
        near(50., port.aim)                                         # 记下来的是没转过时候的方向
        for off, pace, want in ((40., 4., 0.), (90., 4., 90.), (90., 1.8, 0.), (180., 4., 180.)):          # 记着朝 0 度；走得慢的是贴着石头滑
            port.aim, port.aim_at = -30., world.t
            near(want, walk(off, 2., pace))
        heading[0], walked[0] = 0., 2.
        for off, want in ((90., 0.), (125., 0.), (170., 170.)):
            near(want, walk(off))
        self.assertEqual(0., port._facing(port.state()), "正追着的，箭头说哪边就哪边")
        heading[0], walked[0] = None, 0.
        for stop in ("转镜头", "站着"):
            port.aim_at = -math.inf
            since[0] = world.t + 1.5 if stop == "转镜头" else None
            self.assertIsNone(walk(80.), stop)
        since[0], port.aim_at, port.fight.heads.led_at = -math.inf, -math.inf, world.t + 1.5
        self.assertIsNone(walk(80.), "锁定带着镜头转")

    def strolls(self, away, start, seconds, arrow=lambda world: None, slip=lambda t: (0., 0.), aim=None):
        """站在离站位 away 米远的地方，镜头朝站位右边 start 度，往站位走这么久。arrow：小地图箭头指哪边；slip：定位偏出去几米。返回 (走到了没有, 最远多走开几米, 每回转了几度)。"""
        (self.folder / "state.json").unlink(missing_ok=True)
        port, loop = self.begin(World(n=1))
        world, spot, far, turns, real = self.world, self.world.plan.spots[0], [], [], self.world.state
        world.SEE_M = world.LOCK_M = 8.
        self.assertTrue(port._go(place=spot.where, spot="xysg:0").ok)
        x, z = spot.stands[0][:2]
        world.at, world.yaw, port.off_at, began = (x, z - away), start, -math.inf, math.inf
        world.arrow = lambda: arrow(world)
        port.aim, port.stood = aim, None

        def state():
            fix, (east, north) = real(), slip(world.t - began)
            at = world.data.pixel(world.at[0] + east, world.at[1] + north)
            return NS(**{**vars(fix), "x": at[0], "y": at[1]})
        port.state = state
        port._take_up()
        port.aim_at, began = world.t if aim is not None else -math.inf, world.t
        turn, gap = port.fight._turn, lambda: min(dist(at, world.at) for at in spot.stands)
        port.fight._turn = lambda degrees: (turns.append(round(degrees)), turn(degrees))[1]
        while gap() > world.SEE_M and world.t < began + seconds:
            port.fight.scout(.1)
            far.append(gap())
        port._put_down()
        return gap() <= world.SEE_M + .1, max(far) - far[0], turns

    def test_one_jump_in_where_it_is_does_not_turn_it_round(self):
        """记着的方向是对的，走着走着定位跳出去六米、半秒后又跳回来：那不是走过去的，不能照它改方向、掉头。"""
        for slip in ((0., -6.), (6., 0.), (-6., 0.)):
            for since, lasts in ((1., .6), (1.3, .3), (1.3, .6), (1.6, .6), (2., .6), (2., 1.2), (3., .6)):
                with self.subTest(slip=slip, since=since, lasts=lasts):
                    there, off, turns = self.strolls(24., 0., 9., slip=lambda t: slip if since <= t < since + lasts else (0., 0.), aim=0.)
                    self.assertTrue(there)
                    self.assertFalse([turn for turn in turns if abs(turn) > 45], turns)

    def test_an_arrow_the_walked_ground_has_disproved(self):
        """小地图箭头认反了，还一连好几眼都是反的（20261225_194221 第 5 场连着四眼 230.5 度）：走过的路推翻了它，掉头以后不能又信回去，来回转。"""
        for what in ("一直反着", "反着四秒", "停在一个数上两秒"):
            for start in (180., 150., -120.):
                with self.subTest(what, start=start):
                    began = []

                    def arrow(world):
                        began[:] = began or [world.t, (world.face + 180.) % 360]
                        if what == "停在一个数上两秒":
                            return began[1] if world.t - began[0] < 2. else world.face
                        return (world.face + 180. * (what == "一直反着" or world.t - began[0] < 4.)) % 360
                    there, off, turns = self.strolls(24., start, 14., arrow=arrow)
                    self.assertTrue(there, turns)
                    self.assertLess(off, 14.)
                    self.assertLessEqual(len([turn for turn in turns if abs(turn) > 45]), 3, turns)

    def test_an_arrow_is_believed_again_once_it_agrees(self):
        """推翻过的箭头，换了个数、又和走过的路对得上了，就照旧信它；手上记着的方向旧了，也不再拿它挡着箭头。"""
        port, loop = self.begin(World(n=1))
        world, heading, heads = self.world, [180.], NS(pan=0., led_at=-math.inf)
        world.mounted, spot = False, world.plan.spots[0].where
        port.state = lambda: NS(**{**vars(world.state()), "heading": heading[0]})
        port.fight = NS(heads=heads, strode=lambda: 2., straight=lambda: -math.inf)

        def disproved():
            port.trail, port.aim, port.aim_at, heading[0], heads.led_at = (), None, -math.inf, 180., -math.inf
            for _ in range(15):
                world.t += .1
                world.at = world.at[0], world.at[1] + .4
                port._ahead(spot, sure=True)
            port.trail = ()
            self.assertAlmostEqual(0., port._facing(port.state(), sure=True), delta=1.)
        for then, pan, want in ((183., 0., 0.), (100., 0., 0.), (20., 0., 20.), (180., 140., 140.)):         # 最后一样：掉头以后碰巧差不多了，可箭头根本没动过
            disproved()
            heading[0], heads.pan = then, pan
            with self.subTest(then=then):
                self.assertAlmostEqual(want, port._facing(port.state(), sure=True), delta=1.)
            heads.pan = 0.
        disproved()
        self.assertEqual(180., port._facing(port.state()), "正追着的，箭头说哪边就哪边")
        self.assertAlmostEqual(0., port.aim, delta=1., msg="可不拿它盖掉走出来的方向")
        heads.led_at = world.t + .1
        world.t += .2
        self.assertEqual(180., port._facing(port.state(), sure=True), "锁定带着镜头转过，记着的旧了")

    def test_does_not_step_aside_into_water_when_the_arrow_is_blank(self):
        """水边箭头空着，落地早过了八秒，可朝哪边刚照走过的路记下来了：往旁边挪以前，照它查那边是不是水。真不知道朝哪边的，还是说不准。"""
        port, loop = self.begin(World(n=1))
        world, spot = self.world, self.world.plan.spots[0]
        self.assertTrue(port._go(place=spot.where, spot="xysg:0").ok)
        world.arrow = lambda: None
        port._take_up()
        port.off_at, x = -math.inf, port._here()[0]
        with patch.object(hunt_plan, "_walkable", lambda data, a, b, shut: b[0] > x - 1.):       # 西边是水
            port.aim, port.aim_at = 0. - port.fight.heads.pan, world.t
            self.assertEqual((False, True), (port._clear(-90., 3.), port._clear(90., 3.)))
            port.aim, port.aim_at = None, -math.inf
            self.assertIsNone(port._clear(-90., 3.))
            port.trail = tuple((world.t - 1.5 + k / 10, (world.at[0], world.at[1] + k * .4), 0.) for k in range(10))
            port.fight.heads.led_at = world.t - .2
            self.assertIsNone(port._clear(-90., 3.), "走完那一段，锁定又带着镜头转过了")
            port.fight.heads.led_at, port.trail = -math.inf, ()
            port.lied, port.aim, port.aim_at = 180., 0. - port.fight.heads.pan, world.t         # 箭头刚被推翻过：不照它查
            world.arrow = lambda: 180.
            self.assertEqual((False, True), (port._clear(-90., 3.), port._clear(90., 3.)))
        port._put_down()

    def replayed(self, rows, trail=True):
        """把真记录里一场的走路、转镜头、位置喂给端口，每一眼问一回往哪转。返回 [(第几秒, 离最近的刷新点几米, 照它转的话往右几度, 朝哪边)]，认不出位置的不在里面。记着的方向（aim）照记录里那时候的，除非照走过的路改过。"""
        port, loop = self.begin(World(n=1))
        now, fix, heads = [0.], NS(located=False, mounted=False, region="xysg", heading=None, x=0., y=0.), NS(pan=0., led_at=-math.inf)
        way, walk, stop, bent, was, out = 0, 0., -math.inf, -math.inf, None, []            # 正往哪走：1 前，0 站着，-1 别处
        port.clock, port.state = lambda: now[0], lambda: fix
        port.fight = NS(heads=heads, strode=lambda: now[0] - walk if way > 0 else 0.,
                        straight=lambda: bent if way > 0 or now[0] - stop <= play.STROLL else None)
        port.off_at, noted = -math.inf, (None, -math.inf)           # noted：当时手上记着的方向、什么时候记的
        with patch.object(HuntPort, "_trod", HuntPort._trod if trail else lambda port: None):
            for t, what, *row in rows:
                now[0], stop, bent = t, t if way > 0 else stop, t if way < 0 else bent
                if what == "go":
                    walk, way = t if t - stop > .2 else walk, row[0]        # 走满两秒会松一下再按，不算停
                elif what == "turn":
                    bent, walk = (t, t + .5) if abs(row[0]) >= 45. else (bent, t)
                elif what == "led":
                    heads.led_at = t
                else:
                    fix.located = bool(row)
                    if row:
                        x, z, fix.heading, aim, heads.pan, spots = row
                        noted = noted if aim == was else (aim, t)
                        port.aim, port.aim_at, was = *noted, aim
                        (fix.x, fix.y), (gap, there) = port.data.pixel(x, z), min(spots)
                        port._tread(port._here())
                        look = port._facing(fix, sure=True)
                        noted = (port.aim, t) if port.aim_at == t and fix.heading is None else noted
                        out.append((t, gap, None if look is None else angle_diff(there, look), look))
        return out

    def test_the_six_fights_that_walked_off_the_wrong_way(self):
        """真记录里走反的六场（tests/stray_walks.jsonl，半秒一眼）：箭头空着、记着的又过了时，以前一直说不知道朝哪边。现在各在第几秒知道该掉头，那时候离最近的刷新点几米。
        20261225_194221 第 7、8 场箭头一直都在，也走远过十几米：一眼都不许变。"""
        fights = {(row["run"][-6:], row["fight"]): row["rows"] for row in map(json.loads, (Path(__file__).parent / "stray_walks.jsonl").read_text(encoding="utf-8").splitlines())}
        for fight, at, gap in ((("155555", 18), 1.8, 12.), (("155555", 1), 21., 23.), (("155555", 20), 10., 9.5), (("080421", 4), 18.4, 27.), (("192844", 1), 17.9, 26.5), (("194221", 2), 40.5, 14.)):
            rows = fights.pop(fight)
            old, new = self.replayed(rows, trail=False), self.replayed(rows)
            first = next((was, now) for was, now in zip(old, new) if was != now)
            with self.subTest(fight):
                self.assertIsNone(first[0][2])
                self.assertGreater(abs(first[1][2]), 80.)
                self.assertLess(first[1][0], at)
                self.assertLess(first[1][1], gap)
        self.assertEqual({("194221", 7), ("194221", 8)}, set(fights))
        for fight, rows in fights.items():
            with self.subTest(fight):
                self.assertEqual(self.replayed(rows, trail=False), self.replayed(rows))

    def test_a_white_spot_before_the_first_lock_is_nobody(self):
        """12-23 19:13 那趟第 2 处：刚落地，画面左边有一点白的闪了一秒，当成锁着谁：转不了身，镜头朝哪边也不算数了，背着它们走了一秒多才转 178 度。"""
        for every in (1, 3):                # 一直亮着；一闪一闪
            with self.subTest(every=every):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=1))
                world, spot = self.world, self.world.plan.spots[0]
                world.SEE_M = world.LOCK_M = 6.             # 落地还看不到，要先往站位走
                self.assertTrue(port._go(place=spot.where, spot="xysg:0").ok)
                port._take_up()
                began, real, stood = world.t, world.frame, world.at
                world.frame = lambda: {**real(), "star": (77., 438.)} if world.t - began < 1.5 and int(world.t * 10) % 3 < every else real()
                while not port.fight.heads.turns and world.t < began + 8.:
                    port.fight.scout(.1)
                self.assertLess(world.t - began, 1.3)
                self.assertLess(dist(world.at, stood), 1., "先转，再迈步")
                port._put_down()

    def test_the_arrow_counts_only_while_it_walks(self):
        """小地图箭头是人脸朝哪边，往前走了一会儿才和镜头一致：这时候信它，顺手记下来。停下来转镜头，信记下的加上自己转过的；锁定带着转过、记得太久了的，说不知道。"""
        port, loop = self.begin(World(n=1))
        world, walked = self.world, [0.]
        world.mounted, world.face, world.faces = False, 10., [(0., 10.)]
        port.off_at, port.stood, port.aim, port.aim_at = world.t, world.at, 100., world.t
        port.fight = NS(heads=NS(pan=0., led_at=-math.inf), strode=lambda: walked[0], askance=lambda: False)
        look = lambda **more: port._facing(port.state(), **more)
        self.assertEqual((100., 100.), (look(), look(sure=True)), "没走起来：信落地时记的")
        self.assertIsNone(port._clear(0., 1.), "还没走开，朝哪边没核对过：说不准")
        walked[0] = 1.
        self.assertEqual((10., 10.), (look(), look(sure=True)))
        self.assertTrue(port._clear(0., 1.))
        walked[0], port.fight.heads.pan = 0., 72.                   # 站住，转了一面：箭头没动
        self.assertEqual(82., look(sure=True))
        port.fight.heads.led_at = world.t                           # 锁定带着镜头转过：不知道转了多少
        self.assertIsNone(look(sure=True))
        port.fight.heads.led_at = -math.inf
        world.advance(hunt_hands.AIM_S + 1.)
        self.assertEqual((None, 10.), (look(sure=True), look()))
        port.off_at, port.stood, port.aim, port.aim_at, world.arrow, port.fight.heads.pan = world.t, world.at, None, world.t, lambda: None, 0.
        self.assertIsNone(look())
        world.at = (world.at[0], world.at[1] + 4.)                  # 箭头认不出、又没记着的，照真走出去的方向算
        self.assertLess(abs(angle_diff(0., look(sure=True))), 15.)
        port.fight.heads.pan = 72.                                  # 半路转过，走出去的方向就不作数了
        self.assertIsNone(look())

    def test_over_a_wall_it_teleports_instead(self):
        """直线不远，中间却隔着八十米高的树：升上去再降下来比传送还慢，就先传送。"""
        port, loop = self.begin(World(n=1))
        self.world.at, goal = (-50., -90.), self.world.plan.spots[0].where
        port.land = replace(port.land, ports=((goal[0] + 30., goal[1]),))
        self.assertTrue(port._direct(goal))
        surface, wall = NS(at=lambda x, z: 10.), lambda xs, zs: np.where(abs(zs + 40.) < 10., 105., 25.)
        port.land = replace(port.land, ground=NS(data=NS(surface=surface), need_near=wall))
        self.assertFalse(port._direct(goal))
        port.land = replace(port.land, ports=((goal[0], goal[1] - 120.),))
        self.assertTrue(port._direct(goal), "传送点也在墙那边，传过去一样要翻")

    def test_knocked_down(self):
        port, loop = self.begin(World(n=1, each=3))
        self.go(lambda: self.world.fought)
        self.world.scene = "down"
        with patch.object(hunt_hands.work, "go", side_effect=Halted("角色倒下了，请自己点「复活」，回到大世界后再点继续。")):
            self.go()
        self.assertEqual("done", loop.phase)
        self.assertIn("请自己点「复活」", self.said())
        self.assertNotIn("点继续", loop.message, "都结束了，没有继续可点")

    def test_a_window_in_the_way(self):
        port, loop = self.begin(World(n=1, each=3))
        self.go(lambda: self.world.fought)
        self.world.scene, blows = "popup", len(self.world.fought)

        def closed(hands, need):
            self.world.scene = "world"
        with patch.object(hunt_hands.work, "go", side_effect=closed) as went:
            self.go(lambda: len(self.world.fought) > blows)
        (hands, need), _ = went.call_args
        self.assertEqual((1, self.hands), (went.call_count, hands))
        self.assertLessEqual({*hunt_hands.WORLD, "battle"}, set(need), "关掉窗口以后还在打，也是回来了")

    def test_game_gone_is_reopened_by_the_route_task(self):
        port, loop = self.begin(World(n=1))
        self.task._recover_game, self.task._restore_game = Mock(return_value=True), Mock()
        self.assertTrue(port._reconnect().ok)
        self.task._restore_game.assert_not_called()
        self.task._recover_game.return_value = False             # 没说掉线，可是停在标题页
        self.assertTrue(port._reconnect().ok)
        self.task._restore_game.assert_called_once()

    def test_giving_up_for_good_never_presses_again(self):
        """风险勾取消、要人登录（付费画面看下面那条）：不收尾，把话说清楚。"""
        for error in (BackfillEnd("风险确认已取消，结束补飞"), LaunchPaused("需要登录")):
            with self.subTest(type(error).__name__):
                port, loop = self.begin(World(n=1))
                port.fly = Mock(side_effect=error)
                self.go()
                self.assertIn(str(error).split("，")[0], loop.message)
                self.assertIs(error, port.fatal)
                self.assertEqual([("ReadTier", None), ("SetTier", 1)], self.world.drives)

    def test_a_leg_the_route_gives_up_on_is_just_a_leg(self):
        """连着五次传送失败、有一眼整屏认不出字：跑图那边说结束补飞，这里只是这一处没去成。连着几处都不成，才好好收尾、调回档位。"""
        for said in ("连续五次传送失败，结束补飞", "无法确认当前界面，结束补飞"):
            with self.subTest(said):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=3, gap=45.))
                self.task._transfer_failures = 5
                port.fly = lambda *args, said=said: self.world.advance(5.) or self.task._run_summary.stop(said)
                self.go()
                self.assertEqual((None, None, 0), (port.fatal, self.task._run_summary.cancelled, self.task._transfer_failures))
                self.assertEqual(("done", 5), (loop.phase, self.world.tier))
                self.assertIn(said.split("，")[0], loop.message)

    def test_words_in_the_quest_list_are_not_a_paid_page(self):
        """左边任务栏里追踪着「购买1次奇波蛋」，跑图起飞前那一查会当成付费画面。人明明站在大世界里：飞不了就好好收尾，把档位调回去。"""
        port, loop = self.begin(World(n=3, gap=45.))
        port.fly = lambda *args: self.world.advance(5.) or self.task._run_summary.stop("发现付费相关画面，结束补飞")
        self.go()
        self.assertEqual((None, "done", 5), (port.fatal, loop.phase, self.world.tier))
        self.assertIn("追踪", loop.message)
        (self.folder / "state.json").unlink(missing_ok=True)
        for scene in ("paid", "other"):                     # 真的开着付费画面、或者看不出是哪一屏：当场放手
            with self.subTest(scene):
                port, loop = self.begin(World(n=1))

                def fly(*args, scene=scene):
                    self.world.scene = scene
                    self.task._run_summary.stop("发现付费相关画面，结束补飞")
                port.fly = fly
                self.go()
                self.assertIsInstance(port.fatal, BackfillEnd)
                self.assertIn("发现付费相关画面", loop.message)
                self.assertEqual([("ReadTier", None), ("SetTier", 1)], self.world.drives)
                (self.folder / "state.json").unlink(missing_ok=True)

    def test_a_mount_that_never_comes_ends_it_properly(self):
        """直接停的话，调低了的世界等级就留在那里了。"""
        from src.kibo import tested
        port, loop = self.begin(World(n=3, gap=45.))
        port.fly = Mock(side_effect=LaunchPaused(tested.stop_mount(None, None)))
        self.go()
        self.assertEqual((None, "done", 5, 1), (port.fatal, loop.phase, self.world.tier, port.fly.call_count))
        self.assertIn("空中骑乘快捷操作", loop.message)
        self.assertNotIn("。。", loop.message)

    def test_a_hungry_mount_ends_it_properly(self):
        port, loop = self.begin(World(n=3, gap=45.))
        port.fly = Mock(side_effect=LaunchPaused("坐骑饱腹不足"))
        self.go()
        self.assertEqual((None, "done", 5, 1), (port.fatal, loop.phase, self.world.tier, port.fly.call_count))
        self.assertIn("坐骑饱腹不足", loop.message)

    def test_paused_while_crossing_to_the_other_map(self):
        """去另一张图的路上按了暂停：不算没去成，停在原地等，别再传送一次。"""
        port, loop = self.begin(World(n=1))

        def fly(*args):
            self.task.paused = True
            port.nav.observe(None, True, 0)
        port.fly = Mock(side_effect=lambda *args: self.cut(fly))
        self.assertEqual("", port.cross())
        self.assertEqual(1, port.fly.call_count)

    def cut(self, fly):
        try:
            fly()
        except RuntimeError as error:
            return False, str(error)

    def test_paused_on_the_way_down_does_not_get_off(self):
        """正降着按了暂停：键一松坐骑就停住，看起来像碰到了地。不能信它，更不能在半空下坐骑。"""
        port, loop = self.begin(World(n=1))
        real = self.wings.lift

        def lift(way, seconds):
            if way > 0 or self.world.z - 10. > 8.:
                return real(way, seconds)
            self.task.paused = True
            self.world.advance(seconds)
            return True
        self.wings.lift = lift
        got = port._go(place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual((False, True, []), (got.ok, self.world.mounted, self.world.landed))
        self.assertIn("暂停", got.note)
        self.assertTrue(self.task._backfill_relocate, "停在半空，用户可能自己飞走了：下一程先传送")

    def test_the_route_setting_for_finds_does_not_end_the_hunt(self):
        """跑图设置里选了「记录并停止」：路上看到特殊奇波时那边会喊停，这里接着照自己的流程走。"""
        port, loop = self.begin(World(n=1))

        def fly(region, point, label, direct):
            self.world.put("xysg:0", at=(-80., -60.))
            self.world.advance(1.)
            self.task._run_summary.stop("已按发现特殊奇波后的设置停下")
        port.fly = fly
        got = port._run("go", place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual((False, None), (got.ok, port.fatal))
        self.assertIsNone(self.task._run_summary.cancelled, "这个记号留着，以后松开前进时就不会取消自动往前跑")


class LevelTests(Bench):
    """他在页面上选了打第几级的。"""

    def test_one_that_is_not_unlocked_pops_up_once(self):
        """选了第 5 级，这个号只解锁到第 4 级：就在第 4 级打，弹一次，记录里也有。平常调好等级只写进日志。"""
        self.begin(world := World(n=1, tier=2), low=5)
        world.levels = (1, 2, 3, 4)
        self.go(lambda: world.fought)
        said = "打群落：世界等级：你选的是「灵之星流」，这个号最高只能选到「莹之星洄」，这一趟就在「莹之星洄」打"
        self.assertEqual(([True], 4), ([loud for text, loud in self.task.said if text == said], world.tier))
        self.assertFalse([text for text, loud in self.task.said if loud and "已经调到" in text])
        from src.kibo.hunt_loop import LEVEL_SAYS
        from src.ui.ui_state import HUNT_ALONE
        self.assertIn(LEVEL_SAYS, HUNT_ALONE, "界面照这个开头弹那一条")
        self.record.close()
        self.assertIn(said.removeprefix("打群落："), (self.folder / "hunt.md").read_text(encoding="utf-8"))

    def test_what_can_be_chosen_is_written_down(self):
        """看等级的时候看清了能选哪几档：记下来，填单子的那一页好说「最高能选到哪」。写不进去的不耽误打。"""
        port, loop = self.begin(World(n=1))
        self.assertTrue(port._run("read_tier").ok)
        self.assertEqual((5, [1, 2, 3, 4, 5]), (lambda row: (row["level"], row["can"]))(work.saved_tiers()["新芽山谷"]))
        self.world.levels = None                                         # 这一眼没看清能选哪几档：以前看清的留着
        port._run("read_tier")
        self.assertEqual([1, 2, 3, 4, 5], work.saved_tiers()["新芽山谷"]["can"])
        with patch.object(work, "note_tier", side_effect=ValueError("坏了")):
            self.assertTrue(port._run("read_tier").ok)

    def test_the_slow_hint_names_the_level(self):
        """打得很慢：打的不是最低那一级、又是他自己选的，才说可以选低一点。"""
        for order, level, said in ((dict(low=3), 3, True), (dict(low=1), 1, False), (dict(low=None), 3, False)):
            port, loop = self.begin(World(n=1), **order)
            loop.low = level
            port._hint("slow", "打得很慢。想换一位伤害高的，先停下来，再在单子的「谁上场打」里选。")
            with self.subTest(order=order, level=level):
                self.assertIs(said, self.task.said[-1][0].endswith("里选。或者把世界等级选低一点。"), self.task.said[-1])


class TierTests(Bench):
    def test_reads_and_switches_with_the_real_driver(self):
        """真的状态机、真的驱动、真的手，画面用 test_tier 的假游戏：读出来的、切过去的，都是流程要的样子。"""
        from tests.test_tier import Game
        port, loop = self.begin(World(n=1))
        game, task = Game(5), self.task
        task._child_readonly, task._check_owner = True, lambda: None

        def execute(op, args, cid):
            self.assertEqual((task._child, False, False), (task._ai_child, task._child_readonly, task.allow_paid))
            game.act(tier.Press(args["key"]) if op == "key" else tier.Tap(args["x"], args["y"], ""))
            return "完成", {}
        task._execute, hands = execute, hunt_hands.RouteHands(task, self.record)

        def look():
            seen, hands.frame = game.look()
            return seen
        hands.look, hands.now, hands.sleep = look, lambda: game.at, lambda seconds: setattr(game, "at", game.at + seconds)
        port.hands = hands
        with patch.object(hunt_hands.work, "drive", DRIVE):
            got = port._run("read_tier")
            self.assertEqual((True, (5, (1, 2, 3, 4, 5))), (got.ok, got.value))
            got = port._run("set_tier", tier=2)
            self.assertEqual((True, 2), (got.ok, got.value))
        self.assertEqual((2, "world", True), (game.tier, game.place, task._child_readonly))
        self.assertTrue([row for row in self.rows() if row.get("event") == "tier"], "每按一下成没成，都写进记录")

    def test_says_it_is_on_the_level_while_it_is(self):
        """看、调世界等级十几秒，首页要写清在做这个，不能说「这一步做得有点久」。做成、没做成、切走、停止，都要收回来；本来在等别的，接着等那一样。"""
        port, loop = self.begin(World(n=1))
        waits = lambda: getattr(vars(self.task).get("_standing"), "key", "")
        for end in (tier.Done(True, 2), tier.Done(False, None, "", "没成"), Halted("你按了暂停"), work.Away(work.AWAY), LaunchPaused("跑图已停止")):
            for before in ("", "lost", "busy"):
                def drive(hands, job, end=end):
                    self.assertEqual("tier", waits())
                    if isinstance(end, Exception):
                        raise end
                    return end
                KiboRouteTask._stand(self.task, before)
                with self.subTest(end=repr(end), before=before), patch.object(hunt_hands.work, "drive", drive):
                    with self.assertRaises(type(end)) if isinstance(end, Exception) else nullcontext():
                        got = port._set_tier(tier=2)
                        self.assertEqual(end.ok, got.ok)
                    self.assertEqual("" if before == "busy" else before, waits(), "上一步太久是看门狗说的，这一步做完不能又挂回去")
        KiboRouteTask._stand(self.task)

    def test_a_game_that_hears_no_key_at_all(self):
        """大地图一眼都没见过的，去问是不是一下按键都不理：不理的整趟停，别叫他去看按键设置；又按得开的，从开着的大地图接着看。别的没看成不问。"""
        port, loop = self.begin(World(n=1))
        for shut, heard, tries in ((True, True, 2), (True, False, 1), (False, True, 1)):
            asked, ends = [], [tier.Done(True, (5, (1, 2))), tier.Done(False, None, "", "按 M 打开大地图试了 3 次都不行")]

            def drive(hands, job, shut=shut, ends=ends):
                job.shut_out = shut
                return ends.pop()
            with self.subTest(shut=shut, heard=heard), patch.object(hunt_hands.work, "drive", drive), \
                    patch.object(hunt_hands.deaf_hands, "knock", lambda task, state, asked=asked, heard=heard: asked.append(task) or heard):
                self.assertEqual(tries == 2, port._read_tier().ok)
                self.assertEqual((shut, tries), (bool(asked), 2 - len(ends)))
        with patch.object(hunt_hands.work, "drive", lambda hands, job: vars(job).update(shut_out=True) or tier.Done(False)), \
                patch.object(hunt_hands.deaf_hands, "knock", side_effect=LaunchPaused(hunt_hands.deaf_hands.DEAF)):
            self.assertFalse(port._run("read_tier").ok)
        self.assertIsInstance(port.fatal, LaunchPaused)
        self.assertIn("收不到按键", str(port.fatal))

    def test_the_map_it_was_just_standing_on(self):
        """20261225_194221 收尾：刚关掉大地图就再开一次，小地图还没认出人在哪，新芽山谷的图名又被首领的头像压着，换等级两回都等满 8 秒不敢动。两分钟内在这张图上认出过的，就算站在这张图上。
        早就没认出过了、后来在别的图上认出过、用户自己动过手、图名写得出是别的图的，都不动。"""
        from tests.test_tier import Game
        for case, changed in (("刚认出过", True), ("过了两分钟", False), ("后来在别的图上", False), ("他动过手", False), ("他切走又回来", False), ("写着别的图", False), ("等一会儿就认出来", True)):
            with self.subTest(case):
                (self.folder / "state.json").unlink(missing_ok=True)
                port, loop = self.begin(World(n=1))
                game, here = Game(5, region="弗利斯城邦" if case == "写着别的图" else "怯影之翼"), NS(located=True, region="xysg", x=0., y=0., heading=None, mounted=False)

                def spot(x, y, what="", game=game):
                    game.act(tier.Tap(x, y, what))

                def glance(game=game):
                    port.hands.frame = None
                    seen, port.hands.frame = game.look()
                    return seen
                port.hands = NS(look=glance, now=lambda game=game: game.at, sleep=lambda seconds, game=game: setattr(game, "at", game.at + seconds), frame=None,
                                key=lambda name, hold=.05, game=game: game.act(tier.Press(name, hold)), spot=spot, release=lambda: None)
                port.clock, port.state = lambda game=game: game.at, lambda here=here: here
                port._at()
                if case == "后来在别的图上":
                    here.region = "fls"
                    port._at()
                here.located = False
                if case == "过了两分钟":
                    game.at += 121.
                elif case == "他动过手":
                    port.afresh()
                elif case == "他切走又回来":
                    self.task._require_front = lambda: None
                    port._front_again()
                elif case == "等一会儿就认出来":
                    port.last_on, began = ("", -math.inf), game.at
                    port.state = lambda here=here, game=game: NS(**{**vars(here), "located": game.at >= began + 2.})
                with patch.object(hunt_hands.work, "drive", DRIVE):
                    got = port._run("set_tier", tier=2)
                self.assertEqual((changed, 2 if changed else 5), (got.ok, game.tier), got.note)


class DriverTests(Bench):
    """hunt_hands.run：任务线程上那一圈。"""

    def run_it(self, world=None, order=None, **more):
        self.begin(world, order)
        self.addCleanup(lambda: self.assertEqual("", self.loop.trouble))
        self.enterContext(patch.object(hunt_hands, "plan_for", lambda *a: (self.world.plan, Land(self.world.data))))
        self.enterContext(patch.object(hunt_hands, "HuntPort", lambda *a, **k: self.port))
        self.enterContext(patch.object(hunt_hands, "loop_for", lambda *a: self.loop))
        self.enterContext(patch.object(hunt_hands, "Record", lambda folder, **more: self.record))
        self.enterContext(patch.object(hunt_hands, "team_level", lambda: None))
        return hunt_hands.run(self.task, order or Order("xysg", LINES, after="stop"), self.world.nav, self.world.state, self.world.fly)

    def test_screen_marks_are_held_until_the_loop_closes(self):
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        store = KiboMarks(self.folder / "marks.json")
        screen = NS(held=0, quiet="on")
        checked = []

        def step():
            self.port.marks = store
            for _ in range(2):
                store.observe("xysg", 100., 100., True, source="只有画面标记", radius=30.)
            checked.append((screen.held, hunt_hands._told()(), self.port._new()))

        with (patch.dict("sys.modules", apmap_app=NS(kibo_screen=screen)),
              patch.object(MapService, "instance", return_value=MapService(store)),
              patch.object(hunt_hands, "loop_for", return_value=NS(run={"rounds": 0}, step=step))):
            self.begin()
            with (patch.object(hunt_hands, "plan_for", return_value=(self.world.plan, self.port.land)),
                  patch.object(hunt_hands, "HuntPort", return_value=self.port),
                  patch.object(hunt_hands, "Record", return_value=self.record),
                  patch.object(hunt_hands, "team_level", return_value=None)):
                hunt_hands.run(self.task, self.port.order, self.world.nav, self.world.state, self.world.fly)
        self.assertEqual([(1, False, [])], checked)
        self.assertEqual(0, screen.held)

    def test_stop_button_of_the_task_lets_go_and_says_the_tier(self):
        world = World(n=1, each=3)
        world.on_tick = lambda: self.world.fought and setattr(self.task, "enabled", False)
        screen = NS(held=0)
        with patch.dict("sys.modules", apmap_app=NS(kibo_screen=screen)), self.assertRaises(LaunchPaused):
            self.run_it(world)
        self.assertEqual(0, screen.held)
        self.assertFalse(world.keys_held())
        self.assertEqual("done", self.loop.phase)
        self.assertIn("没调回", self.loop.message)
        self.assertEqual("", self.loop.trouble, "不是出错")
        self.assertIsNone(self.task.hunt)
        self.assertFalse([text for text, _ in self.task.said if "点继续" in text], "任务都停了，别叫人点继续")
        doc = json.loads((self.folder / "state.json").read_text(encoding="utf-8"))
        self.assertEqual({"original": 5, "ours": [1]}, doc["ledger"]["restore"]["xysg"])
        self.assertIsNone(doc["run"], "是用户要停的：下次从头算时长")
        self.assertIn("你点了停止", self.loop.message)
        self.assertEqual(("", ""), (self.task.info.get("正在做", ""), self.task.info.get("等你回答", "")), "停了以后任务卡片上不能还写着正在打")

    def test_the_watchdog_is_not_the_user(self):
        """看门狗停的任务，不能说成用户点的；进度也留着。"""
        world = World(n=1, each=3)

        def tick():
            if world.fought:
                self.task._stall.fired, self.task.enabled = True, False
        world.on_tick = tick
        with self.assertRaises(LaunchPaused):
            self.run_it(world)
        self.assertNotIn("你点了停止", self.loop.message)
        self.assertIsNotNone(json.loads((self.folder / "state.json").read_text(encoding="utf-8"))["run"])

    def test_risk_box_unticked(self):
        world = World(n=1, each=3)

        def tick():
            if world.fought:
                self.task.config[hunt_hands.RISK], self.task.enabled = False, False
        world.on_tick = tick
        with self.assertRaises(LaunchPaused):
            self.run_it(world)
        self.assertIn("封号风险", self.loop.message)

    def test_consent_taken_back_in_the_middle(self):
        """跑着的时候用户在设置里收回了「打群落」的同意：马上收手，档位调回去。"""
        world = World(n=1, each=3)
        world.on_tick = lambda: world.fought and setattr(self, "agreed", False)
        self.run_it(world)
        self.assertEqual((5, "done"), (world.tier, self.loop.phase))
        self.assertIn("同意", self.loop.message)

    def taken_back(self, first):
        """出了特殊奇波、还没处理，收尾要问「世界等级调不调回去」。用户在问到它的时候，或者更早（first），收回了同意。"""
        world, asked = World(n=1, each=3), []

        def tick():
            if world.fought and not world.specials():
                world.put("xysg:0", at=(-50., 6.))
            if self.loop.question and self.loop._answer is None:         # 照单子已经替他答了的不算
                asked.append(self.loop.question.key)
                if first or asked[-1] == "keep":
                    self.agreed = False
                elif not self.loop.held:
                    self.loop.stop()
        world.on_tick = tick
        self.run_it(world, Order("xysg", LINES, anyway=True, raise_first=False))
        self.assertEqual(("yours", "keep", "done", 1), (asked[0], asked[-1], self.loop.phase, world.tier))
        self.assertIn("同意", self.loop.message)
        self.assertIn("没调回", self.loop.message)
        self.assertFalse(world.keys_held())

    def test_consent_taken_back_while_it_asks_about_the_tier(self):
        """正问着「调不调回去」时收回了同意：不再等他答，也不再替他动，当场结束，说清档位没调回去。"""
        self.taken_back(False)

    def test_consent_taken_back_before_it_asks_about_the_tier(self):
        """早就收回了，收尾时才问到这一句：一样不等。"""
        self.taken_back(True)

    def test_the_game_giving_out_keeps_the_progress(self):
        """不是用户要停的（游戏重开次数用完、要登录）：进度留着，下次接着做。"""
        world = World(n=1, each=3)
        real = Task.sleep

        def sleep(task, seconds):
            real(task, seconds)
            if world.fought:
                raise LaunchPaused("游戏重开次数已用完")
        with patch.object(Task, "sleep", sleep), self.assertRaises(LaunchPaused):
            self.run_it(world)
        self.assertIn("重开次数已用完", self.loop.message)
        self.assertIsNotNone(json.loads((self.folder / "state.json").read_text(encoding="utf-8"))["run"])

    def test_when_it_waits_for_someone_the_continue_button_works(self):
        """流程自己停下等人（血量低、有窗口不敢点）：任务也跟着暂停，界面上现成的「继续」就能接着来。血少了现在自己去回，这里用老样子弄出「停下等人」来。"""
        self.enterContext(patch("src.kibo.hunt_loop.ALONE", False))
        world, low = World(n=1, each=3), []

        def tick():
            if world.fought and not low:
                world.hp = (20, 100, 100)
                low.append(len(world.fought))
            elif self.task.paused and world.hp[0] == 20 and self.loop.phase == "paused":
                world.hp = (100, 100, 100)
                low.append(len(world.fought))
                self.task.unpause()
            elif len(low) == 2 and len(world.fought) > low[1] and not self.loop.held:
                self.loop.stop()
        world.on_tick = tick
        self.run_it(world)
        self.assertEqual(2, len(low), "停下来过，也接着打过")
        self.assertEqual("你按了停止", self.loop.message.split("。")[0])

    def test_stop_is_heard_while_it_waits(self):
        self.enterContext(patch("src.kibo.hunt_loop.ALONE", False))
        world = World(n=1, each=3)

        def tick():
            if world.fought:
                world.hp = (20, 100, 100)
            if self.task.paused and self.loop.waiting:
                self.loop.stop()
        world.on_tick = tick
        self.run_it(world)
        self.assertEqual((5, "done", False), (world.tier, self.loop.phase, self.task.paused))
        self.assertEqual("你按了停止", self.loop.message.split("。")[0])

    def test_stop_the_moment_it_pauses_itself(self):
        """流程刚自己停下等人，任务还没跟着暂停，就这一眨眼按了停止：照样收尾结束。以前接着那一下「暂停」把它盖过去，人一直站着等「继续」。"""
        self.enterContext(patch("src.kibo.hunt_loop.ALONE", False))
        world, stopped, stuck = World(n=1, each=3), [], []

        def tick():
            if world.fought:
                world.hp = (20, 100, 100)
            if stopped and not stuck and self.task.paused and world.t - stopped[0] > 60.:
                stuck.append(world.t)
                self.task.unpause()
        world.on_tick, pause = tick, Task.pause

        def late(task):
            if not stopped:
                stopped.append(world.t)
                self.loop.stop()                        # 界面那边看到任务没暂停，不会替它解开
            pause(task)
        with patch.object(Task, "pause", late):
            self.run_it(world)
        self.assertTrue(stopped)
        self.assertEqual([], stuck, "停在那里等「继续」了")
        self.assertEqual((5, "done", False), (world.tier, self.loop.phase, self.task.paused))
        self.assertRegex(self.loop.message, "^你按了停止")

    def test_stop_in_the_air_does_not_wait_for_the_flight(self):
        world = World(n=1)
        world.on_tick = lambda: world.flown and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertTrue(world.mounted)
        self.assertEqual((5, [], "done"), (world.tier, world.landed, self.loop.phase))

    def test_pause_button_waits_then_goes_on(self):
        world = World(n=1, each=3)
        paused = []

        def tick():
            if world.fought and not paused:
                paused.append(world.t)
                self.task.executor.paused = True
            elif paused and world.t - paused[0] > 120.:
                self.task.executor.paused = False
        world.on_tick = tick
        order = Order("xysg", LINES, hours=.12, anyway=True)
        self.run_it(world, order)
        blows = [t for t, _ in world.fought]
        self.assertFalse([t for t in blows if paused[0] + .5 < t < paused[0] + 119.], "暂停的时候一下都不打")
        self.assertTrue([t for t in blows if t > paused[0] + 120.])

    def test_stop_is_heard_when_paused_while_it_asks(self):
        """正等他来抓，他按了旧界面运行栏的暂停（停的是整个软件），再按停止：一眼画面都不取，收得了尾，等级调得回去。"""
        world, asked, paused, looks = World(n=1, each=3), [], [], []

        def tick():
            question = self.loop.question
            if world.fought and not world.specials():
                world.put("xysg:0", at=(-50., 6.))
            if question and question.key == "yours" and not asked:
                asked.append(world.t)
            if asked and not paused and world.t - asked[0] > 2.5:       # 正好在该看第一眼之前：流程自己还不知道暂停了
                self.task.executor.paused = True
                paused.append(world.t)
            elif paused and world.t - paused[0] > 30. and not self.loop._quit:
                self.loop.stop()
            elif question and question.key == "keep":
                self.loop.reply("调回去")
        world.on_tick = tick
        real = Task._new_frame

        def frame(task, seconds):
            if task.executor.paused:
                looks.append(world.t)
            return real(task, seconds)
        with patch.object(Task, "_new_frame", frame):
            self.run_it(world, Order("xysg", LINES, anyway=True, raise_first=False))
        self.assertTrue(paused)
        self.assertEqual([], looks)
        self.assertEqual((5, "done", False), (world.tier, self.loop.phase, self.task.executor.paused))
        self.assertRegex(self.loop.message, "^你按了停止")

    def test_pause_in_the_air_stops_there(self):
        """飞着的时候按暂停：停在原地，不接着飞过去、落下去。点了继续才接着来，先传送：停着的时候用户可能自己飞走了。"""
        world, marks = World(n=1), []

        def tick():
            if world.flown and not marks and world.t > 5000. and dist(world.at, (-85., -60.)) > 20.:
                self.task.paused = True
                marks.append((world.t, world.at))
            elif len(marks) == 1 and world.t - marks[0][0] > 60.:
                marks.append((world.t, world.at))
                self.task.unpause()
            elif len(marks) == 2 and world.fought and not self.loop.held:
                self.loop.stop()
        world.on_tick = tick
        self.run_it(world)
        self.assertLess(dist(marks[0][1], marks[1][1]), 6., "暂停以后几乎没再动")
        self.assertTrue(world.fought, "继续以后接着来")

    def test_pause_while_cleaning_up(self):
        """正在收尾，用户按暂停想接手：真的停下等他。点了继续，再把剩下的收尾做完。"""
        world, marks = World(n=1, each=3), []

        def tick():
            if world.fought and not marks:
                self.loop.stop()
                marks.append(world.t)
            elif len(marks) == 1 and self.loop.phase == "clean" and world.t - marks[0] > .5:
                self.task.paused = True
                marks.append(world.t)
            elif len(marks) == 2 and world.t - marks[1] > 30.:
                marks.append(world.tier)
                self.task.unpause()
        world.on_tick = tick
        self.run_it(world)
        self.assertEqual((1, 5, "done"), (marks[2], world.tier, self.loop.phase))

    def test_the_watchdog_is_told_we_are_alive(self):
        world, beats = World(n=1, each=3), []

        def tick():
            if world.fought:
                beats.append(self.task._stall.beat.call_count)
                if len(beats) == 100:
                    self.loop.stop()
        world.on_tick = tick
        self.run_it(world)
        self.assertGreater(beats[99], beats[0] + 5, "站在地上打的时候也要报平安，不只是飞的时候")

    def test_another_server_found_out_late_stops_it(self):
        """开头没认出是哪个服、半路才认出是日服的：读等级、开打都过不去，不再接着飞。"""
        world = World(n=1, each=3)
        world.on_tick = lambda: world.flown and setattr(self.task, "_game_lang", "ja")
        self.assertIn("画面上还没认出是简体中文，先不反复打奇波", self.run_it(world))
        self.assertFalse(world.fought)
        self.assertFalse(world.keys_held())

    def test_finds_do_not_turn_the_ending_into_a_route_report(self):
        world = World(n=1)
        world.on_tick = lambda: world.fought and self.loop.stop()
        self.begin(world)
        self.task._run_summary.maps["xysg"].sightings["一只"] = (1., 2., "")
        with patch.object(hunt_hands, "plan_for", lambda *a: (world.plan, Land(world.data))), \
                patch.object(hunt_hands, "HuntPort", lambda *a, **k: self.port), patch.object(hunt_hands, "loop_for", lambda *a: self.loop), \
                patch.object(hunt_hands, "Record", lambda folder: self.record), patch.object(hunt_hands, "team_level", lambda: None):
            hunt_hands.run(self.task, Order("xysg", LINES), world.nav, world.state, world.fly)
        self.assertFalse(self.task._run_summary.maps)
        self.assertEqual((f"打群落：{self.loop.message}", True), self.task.said[-1])

    def test_on_the_other_map_goes_over_first(self):
        """两张图的世界等级各调各的：人在另一张图，先传送过去，再读档位。"""
        world = World(n=1)
        real, away = world.state, NS(located=False, region=None, x=None, y=None, mounted=None, fix=False)
        world.state = lambda: real() if world.flown else away
        world.on_tick = lambda: world.fought and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertEqual(("先去新芽山谷", False), world.flown[0][::2])
        self.assertTrue(world.fought)

    def test_a_special_on_the_way_to_the_other_map(self):
        """过图的路上就看到一只，跑图设置又是「记录并停止」：不是跑图结束，正好从它开始。"""
        world = World(n=1)
        real, away = world.state, NS(located=False, region=None, x=None, y=None, mounted=None, fix=False)
        world.state = lambda: real() if world.flown else away

        def fly(region, point, label, direct):
            world.flown.append((label, None, direct))
            world.put("xysg:0", at=(-80., -60.))
            world.advance(1.)
            self.task._run_summary.stop("已按发现特殊奇波后的设置停下")
        world.fly = fly
        world.on_tick = lambda: self.loop.run["special"] and not self.loop.held and self.loop.stop()
        self.assertEqual("", self.run_it(world))
        self.assertTrue([text for text, _ in self.task.said if "发现特殊奇波" in text])
        self.assertEqual([], world.fought)

    def test_the_other_map_is_tried_twice(self):
        world, tries = World(n=1), []
        real, away = world.state, NS(located=False, region=None, x=None, y=None, mounted=None, fix=False)
        world.state, fly = lambda: real() if len(tries) > 1 else away, world.fly

        def again(*args):
            tries.append(vars(self.task).pop("_backfill_blocked", None))
            self.task._backfill_blocked = [("xysg", (1., 2.))]       # 头一回没飞成，那一片会记成受阻
            return fly(*args) if len(tries) > 1 else (False, "传送失败")
        world.fly = again
        world.on_tick = lambda: world.fought and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertEqual([None, None], tries[:2])
        self.assertTrue(world.fought)

    def test_the_first_moments_do_not_say_whether_it_is_riding(self):
        """刚开始那几拍还没定位、看不出骑没骑：等一等再决定，别当成人在另一张图。"""
        world = World(n=1)
        world.mounted, world.at, world.z = False, (-50., -14.), 10.
        real, began = world.state, world.t
        world.state = lambda: NS(**{**vars(real()), "located": world.t > began + 1.5, "mounted": None if world.t < began + 2.5 else False})
        world.on_tick = lambda: world.fought and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertEqual({"先离开这里"}, {label for label, *_ in world.flown}, "只有结束以前停到安全的地方那一下")

    def test_cannot_get_to_the_other_map(self):
        world = World(n=1)
        world.state, world.fly_says = lambda: NS(located=False, region=None, mounted=None), (False, "传送失败")
        self.assertIn("传送失败", self.run_it(world))
        self.assertEqual([], world.drives)
        self.assertIn(("没能去到新芽山谷：传送失败", True), self.task.said)

    def test_a_line_that_cannot_be_had_is_said_first(self):
        """有一系这张图上没有：别的照样刷，开头就说清楚是哪一种、为什么、哪张图有。"""
        world = World(n=1, each=3)
        lines = hunt_plan.Line("雷咚咚", ("500576",)), hunt_plan.Line("木灵苞", ("500046",))
        world.plan = replace(world.plan, absent=((lines[0], {"xysg": (0, {}), "fls": (3, {})}), (lines[1], {"xysg": (0, {"等级太高": 2})})))
        world.on_tick = lambda: world.fought and self.loop.stop()
        self.run_it(world, Order("xysg", (*LINES, *lines), anyway=True))
        why = "这次不打雷咚咚：新芽山谷没有，弗利斯城邦有 3 处能去；木灵苞：新芽山谷有 2 处，去不了（等级太高 2 处）。一趟只打一张图，别的图上有的要另开一单。"
        self.assertEqual((f"打群落：{why}", True), self.task.said[0], "弹一次就够，不一种弹一次")
        self.record.close()
        self.assertIn(why, (self.folder / "hunt.md").read_text(encoding="utf-8"))
        self.assertTrue(world.fought, "别的照样刷")

    def test_two_lines_are_told_apart_from_start_to_finish(self):
        """两系住在一处，从头走到尾：开头、转完一圈、收尾、界面上的进度，都是先说总的，再一系一系地说。"""
        code = next(code for code, row in SPECIES.items() if row[0] == OTHER)
        lines, world = (*LINES, hunt_plan.Line(OTHER, (code,))), World(n=1, each=3)
        world.plan = replace(world.plan, want=replace(world.plan.want, codes=(KIND, code), lines=lines),
                             spots=tuple(replace(s, members=((KIND, 2), (code, 1))) for s in world.plan.spots))
        world.mobs["xysg:0"][2].name = OTHER
        world.on_tick = lambda: self.loop.meter.visits == 1 and not self.loop.held and self.loop.stop()
        self.run_it(world, Order("xysg", lines, anyway=True))
        self.record.close()
        written = (self.folder / "hunt.md").read_text(encoding="utf-8").splitlines()
        begun, turned, ended = (next(line for line in written if words in line) for words in (" 开始打。", " 转完 1 圈。", " 你按了停止。"))
        self.assertRegex(begun, f"出一只.+。分开看：{NAME} 1 处，每小时约打 .+出一只；{OTHER} 1 处，每小时约打 .+照概率表出不了特殊奇波")
        for line in (turned, ended):
            self.assertRegex(line, f"打了 3 只.+。分开看：{NAME}打了约 2 只、出了 0 只，.+；{OTHER}打了约 1 只、出了 0 只，")
        self.assertIn("。分开看：", self.task.info["进度"])

    def test_every_round_leaves_a_line_in_the_record(self):
        """转完一圈，把进度写进记录一次：半路断了，事后也看得出打到哪、各系打了几只。"""
        world = World(n=1, each=1)              # 一只就打得完，不看手气
        world.on_tick = lambda: self.loop.meter.visits == 2 and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.record.close()
        order, *rounds = [line.partition(" ")[2] for line in (self.folder / "hunt.md").read_text(encoding="utf-8").splitlines() if " 转完 " in line or " 单子：" in line]
        self.assertRegex(order, "。一圈 1 处 1 只，大约 .+，在 10 分钟以内$")
        self.assertEqual(2, len(rounds))
        for n, line in enumerate(rounds, 1):
            self.assertRegex(line, rf"^转完 {n} 圈。一圈 1 处 1 只，上一圈实测 .+，在 10 分钟以内。第 1/1 处「演示群0」，已经打了 {n} 只，用了")

    def test_which_level_is_kept_for_later(self):
        """选了第几级、真在第几级打、能选到哪，记一行：以后量得出每一级一只要打多久。"""
        world = World(n=1, tier=2)
        world.levels = (1, 2, 3, 4)
        world.on_tick = lambda: world.fought and self.loop.stop()
        self.run_it(world, Order("xysg", LINES, hours=1., low=5, anyway=True))
        self.assertEqual([dict(chosen=5, used=4, unlocked=[1, 2, 3, 4])], [row["level"] for row in self.rows() if "level" in row])

    def levels_kept(self, **order):
        world = World(n=1, tier=4)
        world.on_tick = lambda: world.fought and self.loop.stop()
        self.run_it(world, Order("xysg", LINES, hours=1., anyway=True, **order))
        self.assertTrue(world.fought)
        return [row["level"] for row in self.rows() if "level" in row]

    def test_no_level_is_kept_when_it_leaves_the_level_alone(self):
        """不动等级的，流程拿第 1 档充数：不能当成在第 1 级打的记下来。"""
        self.assertEqual([], self.levels_kept(tiers=False))

    def test_no_level_is_kept_when_there_is_no_button(self):
        """左上角没看到等级、照现在的等级打的，也一样。"""
        with patch.object(HuntPort, "_read_tier", lambda _port: Result(False, note="unseen")):
            self.assertEqual([], self.levels_kept(low=1))

    def test_a_form_that_needs_a_higher_tier_is_explained(self):
        """有一种进化形态要到第 2 档才出现。为它调高了的，说清楚整张单子为什么在第 2 档刷；没调高的，说清楚这次碰不上它。"""
        lines, away = (hunt_plan.Line("木灵苞", (KIND, "500048"), True),), hunt_plan.Line("汐灵偶", ("500004",))
        home, late = hunt_plan.Spot("xysg:9", "xysg", "演示群", 0., 0., (("500048", 2),), 600., ((1, 10), (2, 40))), "蔓音花要到「启之星泉」才出现，这次打的时候世界等级比它低，碰不上。"
        self.enterContext(patch.object(hunt_plan, "load_rates", lambda: hunt_plan.Rates({"500048": .01}, {}, "测试")))
        for more, missed, tiers, spot, said in ((dict(min_tier=2), (), True, home, "蔓音花要到「启之星泉」才出现，所以这一单打的时候世界等级不会比这一档低。"),
                                                (dict(absent=((away, {"xysg": (0, {"要到更高的世界等级才出现": 1})}),)), ("500004", "500048"), True, home,
                                                 late + "想碰上蔓音花，就把打的时候的世界等级选成「启之星泉」。"),
                                                ({}, ("500048",), False, home, late), ({}, ("500048",), True, replace(home, appear="夜晚"), late)):       # 不能调档的、调上去也碰不上的，不出这个主意
            world = World(n=1, each=3)
            world.plan = replace(world.plan, want=replace(world.plan.want, codes=(KIND, "500048"), late=missed), **more)
            world.on_tick = lambda: world.fought and self.loop.stop()
            with patch.object(hunt_plan, "load", lambda region: hunt_plan.Book("1", (spot,), {"500048": 2, "500004": 2})):
                self.run_it(world, Order("xysg", lines, anyway=True, tiers=tiers))
            self.assertEqual([(f"打群落：{said}", False)], [row for row in self.task.said if "才出现，" in row[0]], "去不了的那一种开头说过了，不再说一遍")
            (self.folder / "state.json").unlink(missing_ok=True)

    def test_no_plan_is_said_and_nothing_is_done(self):
        self.begin()
        with patch.object(hunt_hands, "plan_for", side_effect=ValueError("没有能去打的地方（等级太高 3 处）")):
            why = hunt_hands.run(self.task, Order("xysg", LINES), self.world.nav, self.world.state, self.world.fly)
        self.assertIn("等级太高", why)
        self.assertEqual([], self.world.flown)
        self.assertIn(("没有能去打的地方（等级太高 3 处）", True), self.task.said)


class QuestionTests(Bench):
    def test_what_the_order_already_answers_is_not_asked(self):
        port, loop = self.begin(World(n=1), Order("xysg", LINES, anyway=True))
        self.go(lambda: self.world.flown)
        self.assertEqual([], self.world.asked)

    def test_otherwise_it_waits_for_the_user(self):
        port, loop = self.begin(World(n=1), Order("xysg", LINES))
        self.world.answers["sweep"] = None
        self.go(lambda: loop.question is not None)
        self.assertEqual("sweep", loop.question.key)
        self.assertIn("先去扫图", self.task.info["等你回答"])
        self.assertTrue(any("先扫图" in text and notify for text, notify in self.task.said))
        self.world.answers["sweep"] = "不扫了，直接刷"
        self.go(lambda: self.world.flown)
        self.assertEqual("", self.task.info["等你回答"])

    def test_he_said_he_would_come(self):
        """单子上写着一直等他的，流程拿到的也是。"""
        for waits in (True, False):
            self.assertIs(waits, self.begin(World(n=1), Order("xysg", LINES, waits=waits))[1].rules.waits)

    def test_only_what_matters_pops_up(self):
        """跳过一处、调好档这些只写进日志；发现特殊奇波、停下来等人才弹出来。"""
        port, loop = self.begin(World(n=1))
        self.go(lambda: self.world.fought)
        self.assertFalse([text for text, notify in self.task.said if notify and "先扫图" not in text])


class OrderTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.books, self.level = {}, None                   # 群落资料、队伍等级，默认都没有：写单子不靠它们
        self.enterContext(patch.object(hunt_plan, "load", lambda region: self.books.get(region)))
        self.enterContext(patch.object(hunt_plan, "load_rates", lambda: hunt_plan.Rates(dict.fromkeys(SPECIES, .01), {}, "测试")))
        self.enterContext(patch.object(hunt_hands, "team_level", lambda: self.level))
        self.enterContext(patch.object(hunt_hands, "ORDER", folder / "order.json"))
        self.enterContext(patch.object(consent, "given", lambda kind, who: (kind, who) == ("first_r2", "打群落")))
        self.enterContext(patch("src.kibo.map_service.uses_child_session", return_value=True))
        self.task = NS(log_info=Mock(), config={hunt_hands.RISK: True})

    def test_names_or_numbers_or_map_names_all_work(self):
        order = hunt_hands.write_order(["苗鸡", "500024"], "新芽山谷", hours=1.5, low=1, high=5, most=2, sites=["群落12"])
        self.assertEqual(("xysg", ("500023", "500024"), 1.5, 1, 5, 2, ("群落12",)),
                         (order.region, order.kinds, order.hours, order.low, order.high, order.most, order.sites))
        self.assertEqual(order, hunt_hands.read_order())
        self.assertEqual(order, hunt_hands.begin(self.task))
        self.task.log_info.assert_not_called()

    def test_an_account_that_has_no_tiers_yet(self):
        order = hunt_hands.write_order(["苗鸡"], "xysg", tiers=False)
        self.assertIn("不动大世界等级", order.text())
        self.assertFalse(hunt_hands.read_order().tiers)

    def test_family_takes_the_whole_line(self):
        self.assertEqual(("500023", "500024"), hunt_hands.write_order(["苗鸡"], "xysg", family=True).kinds)

    def test_every_kind_says_for_itself_whether_its_other_forms_come_along(self):
        order = hunt_hands.write_order([("苗鸡", True), ("木灵苞", False)], "新芽山谷")
        self.assertEqual([("苗鸡", ("500023", "500024"), True), ("木灵苞", ("500046",), False)], [(line.name, line.codes, line.family) for line in order.lines])
        self.assertEqual(("500023", "500024", "500046"), order.kinds)
        self.assertTrue(order.text().startswith("打苗鸡一系（苗鸡、菜鸡）、木灵苞，在新芽山谷，"), order.text())
        self.assertEqual(order, hunt_hands.read_order())
        self.assertEqual({"name": "苗鸡", "codes": ["500023", "500024"], "family": True}, json.loads(hunt_hands.ORDER.read_text(encoding="utf-8"))["lines"][0])

    def test_once_more_does_not_carry_the_old_nod(self):
        """挂机单子上点过头、自己抓的那一张，再打一次：凭证早用掉了，没有重新看过清单，这回只提醒。还没用过的照旧。"""
        ticket = "凭证"
        order = hunt_hands.write_order(["苗鸡"], "xysg", hours=1.5, special="capture", ticket=ticket, raise_first=False)
        with patch.object(hunt_hands.capture_plan, "peek", return_value=None):
            self.assertEqual(order, hunt_hands.read_again())
        with patch.object(hunt_hands.capture_plan, "peek", side_effect=hunt_hands.capture_plan.Refused("上次点的头已经用掉了")):
            again = hunt_hands.read_again()
        self.assertEqual(replace(order, special="remind", ticket=""), again)
        self.assertEqual(again, hunt_hands.begin(self.task), "开得了，不会一开始就说没点过头")
        plain = hunt_hands.write_order(["苗鸡"], "xysg")
        self.assertEqual(plain, hunt_hands.read_again())

    def test_waiting_for_him_is_only_for_that_list(self):
        """挂机单子上选了「停下来等我」的那一张，再打一次：人是自己来点的，照平常那样十分钟没人答就往下走。写得不对的不收。"""
        order = hunt_hands.write_order(["苗鸡"], "xysg", waits=True)
        self.assertEqual((order, True), (hunt_hands.read_order(), order.waits))
        self.assertEqual(replace(order, waits=False), hunt_hands.read_again())
        self.assertFalse(hunt_hands.read_order().waits)
        self.assertFalse(hunt_hands.write_order(["苗鸡"], "xysg").waits)
        with self.assertRaisesRegex(ValueError, "等不等他来"):
            hunt_hands.write_order(["苗鸡"], "xysg", waits=1)

    def test_raising_first_is_the_default_now(self):
        """1.2.1 以前界面上没得选，单子里却写着「不先调高」：照新的默认。新写的单子关掉了的，照他的。"""
        order = hunt_hands.write_order(["苗鸡"], "xysg")
        self.assertIn("先调到能选的最高档再叫你来", order.text())
        self.assertEqual((True, 0), (order.raise_first, order.who))
        old = json.loads(hunt_hands.ORDER.read_text(encoding="utf-8")) | {"raise_first": False}
        old.pop("made")
        hunt_hands.ORDER.write_text(json.dumps(old), encoding="utf-8")
        self.assertTrue(hunt_hands.read_order().raise_first)
        order = hunt_hands.write_order(["苗鸡"], "xysg", raise_first=False, who=hunt_hands.HERE)
        self.assertEqual(order, hunt_hands.read_order())
        self.assertIn("谁在场谁打", order.text())
        self.assertIn("不调高", order.text())

    def test_an_order_from_before_is_still_read(self):
        """以前的单子只有一串编号，不知道选的是哪个名字：同一系的归到一起。"""
        old = {"region": "xysg", "kinds": ["500023", "500024", "500132"], "sites": ["群落12"], "most": 3, "low": 1, "high": None, "hours": 2.0,
               "special": "remind", "after": "continue", "anyway": True, "tiers": True}
        hunt_hands.ORDER.write_text(json.dumps(old), encoding="utf-8")
        order = hunt_hands.begin(self.task)
        self.assertEqual((["苗鸡一系", "嘟噜"], tuple(old["kinds"]), ("群落12",)), ([line.text for line in order.lines], order.kinds, order.sites))
        self.assertEqual({**{name: value for name, value in old.items() if name not in ("kinds", "sites")}, "ticket": "", "raise_first": True, "who": 0, "dress": False, "squads": False, "past": None, "waits": False},
                         {name: value for name, value in vars(order).items() if name not in ("lines", "sites")})

    def demo(self):
        """新芽有两处苗鸡、一处木灵苞、一处蔓音花（要第 2 档才出现），弗利斯有三处雷咚咚。"""
        book = lambda region, gates, *homes: hunt_plan.Book("1", tuple(hunt_plan.Spot(f"{region}:{i}", region, "演示群", 900. * i, 0., ((code, 2),), 600., ((1, 40), (2, 60)), site=f"群落{region}{i}")
                                                                     for i, code in enumerate(homes)), gates)
        self.books = {"xysg": book("xysg", {"500048": 2}, "500023", "500023", "500046", "500048"), "fls": book("fls", {}, "500576", "500576", "500576")}

    def test_asking_while_filling_it_in(self):
        """选中一种，当场就能说这张图上有几处能去、哪张图有。"""
        self.demo()
        got = hunt_hands.places([("苗鸡", True), ("雷咚咚", False)])
        self.assertEqual({"苗鸡一系": "新芽山谷有 2 处能去，弗利斯城邦没有", "雷咚咚": "新芽山谷没有，弗利斯城邦有 3 处能去"},
                         {line.text: hunt_plan.told(found) for line, found in got.items()})
        self.assertEqual([{"xysg": (1, {"不在选的那几群里": 1}), "fls": (0, {})}], list(hunt_hands.places("苗鸡", region="新芽山谷", sites=["群落xysg1"]).values()))
        self.assertEqual([{"xysg": (0, {}), "fls": (3, {})}], list(hunt_hands.places("雷咚咚", region="xysg", sites=["群落xysg1"]).values()), "选的是这张图上的群，不管另一张图")
        self.level = 10
        self.assertEqual([{"xysg": (0, {"等级太高": 2}), "fls": (0, {})}], list(hunt_hands.places("苗鸡").values()))
        self.books.pop("fls")
        self.assertEqual([{"xysg": (0, {"等级太高": 2})}], list(hunt_hands.places("苗鸡").values()), "没有资料的图不乱说")
        with patch.object(hunt_plan, "load_rates", lambda: None):
            self.assertEqual([{}], list(hunt_hands.places("苗鸡").values()))

    def test_the_answer_knows_about_tiers(self):
        """蔓音花要第 2 档才出现。那一档打不过的、不能调档的，填单子的时候就说去不了，不能等开了游戏才说。"""
        self.demo()
        late, high = {"要到更高的世界等级才出现": 1}, {"等级太高": 1}
        for level, more, want in ((None, {}, (1, {})), (30, {}, (0, high)), (None, dict(tiers=False), (0, late)), (None, dict(region="xysg", low=2), (1, {})),
                                  (None, dict(region="xysg", low=2, tiers=False), (0, late))):
            self.level = level
            self.assertEqual([want], [found["xysg"] for found in hunt_hands.places("蔓音花", **more).values()], (level, more))
        self.level = 30
        self.assertEqual([(1, late)], [found["xysg"] for found in hunt_hands.places([("木灵苞", True)]).values()], "别的形态在低档照样有")
        self.assertEqual([(0, {"等级太高": 2})], [found["xysg"] for found in hunt_hands.places("苗鸡", region="xysg", low=2).values()], "自己选了档位的，照那一档看")
        with self.assertRaisesRegex(ValueError, "等级太高"):
            hunt_hands.write_order("蔓音花", "xysg")

    def test_the_level_he_chose_goes_for_every_map(self):
        """他选的第几级跟着单子走：换一张图看也照这一级。弗利斯城邦没有第 1 档，选 1 的照第 2 档看。只去哪几群的，照旧只管这张图。"""
        self.demo()
        self.level = 30                                                  # 45 级以上的不打：第 1 档 40 级的打得过，第 2 档 60 级的打不过
        got = lambda low, **more: {line.name: {region: n for region, (n, _why) in found.items()}
                                   for line, found in hunt_hands.places([("苗鸡", False), ("雷咚咚", False)], region="xysg", low=low, **more).items()}
        self.assertEqual({"苗鸡": {"xysg": 2, "fls": 0}, "雷咚咚": {"xysg": 0, "fls": 0}}, got(1), "弗利斯在第 2 档，那里 60 级")
        self.assertEqual({"苗鸡": {"xysg": 0, "fls": 0}, "雷咚咚": {"xysg": 0, "fls": 0}}, got(2))
        self.level = 50
        self.assertEqual({"苗鸡": {"xysg": 1, "fls": 0}, "雷咚咚": {"xysg": 0, "fls": 3}}, got(2, sites=["群落xysg1"]))
        self.assertEqual({"苗鸡": {"xysg": 2, "fls": 0}, "雷咚咚": {"xysg": 0, "fls": 3}}, got(2, tiers=False), "不能调等级的号，选了什么都不算")

    def test_the_level_he_chose_is_not_raised(self):
        """蔓音花要第 2 档才出现。选了 1 的不替他往上调：单打它就是去不了；没说打第几级的（AI 开的、以前的单子）照旧调上去。"""
        self.demo()
        late = {"要到更高的世界等级才出现": 1}
        for low, want in ((1, (0, late)), (2, (1, {})), (None, (1, {}))):
            self.assertEqual([want], [found["xysg"] for found in hunt_hands.places("蔓音花", region="xysg", low=low).values()], low)
        with self.assertRaisesRegex(ValueError, "要到更高的世界等级才出现"):
            hunt_hands.write_order("蔓音花", "xysg", low=1)
        self.assertEqual((2, None), (hunt_hands.write_order("蔓音花", "xysg", low=2).low, hunt_hands.write_order("蔓音花", "xysg").low))
        self.assertIsNone(hunt_hands.read_order().low, "没写就是没写，读回来也是")

    def test_the_level_is_named_as_the_map_has_it(self):
        self.assertIn("打的时候世界等级用「启之星泉」", hunt_hands.write_order("雷咚咚", "弗利斯城邦", low=1).text())
        self.assertIn("打的时候世界等级用「初之星溯」", hunt_hands.write_order("苗鸡", "新芽山谷", low=1).text())
        self.assertIn("打的时候世界等级用能选的最低档", hunt_hands.write_order("苗鸡", "新芽山谷").text())

    def test_the_other_map_is_asked_one_line_at_a_time(self):
        """别的图要另开一单，所以一系一系单独看：几系在那张图上凑不到同一档，也不说成去不了。选中的那张图才照一张单子合着看。"""
        self.level = 30
        spot = lambda key, code, levels: hunt_plan.Spot(f"xysg:{key}", "xysg", "演示群", 900. * key, 0., ((code, 2),), 600., levels, site=f"群落{key}")
        self.books = {"xysg": hunt_plan.Book("1", (spot(0, "500023", ((1, 10), (2, 90))), spot(1, "500048", ((1, 10), (2, 40)))), {"500048": 2}), "fls": hunt_plan.Book("1", (), {})}
        both, clash = [("苗鸡", False), ("蔓音花", False)], (0, {"和别的凑不到同一个世界等级，单独开一单能去": 1})
        for region, want in ((None, [(1, {}), (1, {})]), ("fls", [(1, {}), (1, {})]), ("xysg", [(1, {}), clash])):
            self.assertEqual(want, [found["xysg"] for found in hunt_hands.places(both, region=region).values()], region)

    def test_neighbours_do_not_spoil_the_answer(self):
        """旁边二十米站着单子上没有的：排计划的时候不会并在一起，填单子的时候也不能并，不然好好的一处说成去不了。"""
        spot = lambda key, code, respawn: hunt_plan.Spot(f"xysg:{key}", "xysg", "演示群", 20. * key, 0., ((code, 2),), respawn, ((1, 10),), site="群落9")
        for respawn in (600., None):
            self.books = {"xysg": hunt_plan.Book("1", (spot(0, "500046", 600.), spot(1, "敌人1", respawn)), {})}
            self.assertEqual([{"xysg": (1, {})}], list(hunt_hands.places("木灵苞").values()))
            self.assertEqual(("500046",), hunt_hands.write_order("木灵苞", "xysg", sites=["群落9"]).kinds)

    def test_what_cannot_work_is_refused_while_filling_it_in(self):
        """一处都没有的、处数放不下的，写单子的时候就说，不用等开了游戏才知道。"""
        self.demo()
        three = [("苗鸡", False), ("木灵苞", True), ("雷咚咚", False)]
        for kinds, more, said in (("雷咚咚", {}, "^没有能去打的地方。雷咚咚：新芽山谷没有，弗利斯城邦有 3 处能去$"), (three, dict(most=1), "最多去 1 处，放不下 2 种"),
                                  ("苗鸡", dict(sites=["群落7"]), "不在选的那几群里 2 处")):
            with self.subTest(said), self.assertRaisesRegex(ValueError, said):
                hunt_hands.write_order(kinds, "xysg", **more)
        self.assertFalse(hunt_hands.ORDER.exists())
        self.assertEqual(3, len(hunt_hands.write_order(three, "xysg", most=2).lines), "这张图上没有的那种不占名额，单子照样写")

    def test_a_protected_one_with_the_same_name_is_not_taken(self):
        """「苗鸡」有两个编号，另一个是不能打的特殊个体。"""
        self.assertEqual(("500023",), hunt_hands.write_order("苗鸡", "xysg").kinds)
        for kind in ("乌尔", "500297"):
            with self.assertRaisesRegex(ValueError, "不能打"):
                hunt_hands.write_order(kind, "xysg")

    def test_a_wrong_order_is_refused_with_the_reason(self):
        for more, said in ((dict(kinds=["没有这种"]), "没有这种"), (dict(kinds=[]), "哪种"), (dict(region="夏露露村"), "夏露露村"), (dict(low=9), "第 9 档"),
                           (dict(low=5, high=2), "低"), (dict(hours=0), "多久"), (dict(most=0), "几处"), (dict(after="别的"), "以后"),
                           (dict(sites=["12"]), "群落12"), (dict(special="capture"), "看过用卡的清单"), (dict(special="打死"), "要么提醒你"), (dict(raise_first="是"), "先不先调高"), (dict(ticket=3), "凭证"), (dict(low="1", high=5), "第几档"),
                           (dict(hours="2"), "几小时"), (dict(sites=[12]), "群落12"), (dict(most="3"), "个数"), (dict(who=4), "谁上场打"), (dict(who=-2), "谁上场打"), (dict(who=True), "谁上场打"), (dict(多写的=1), "多写的")):
            with self.subTest(said), self.assertRaisesRegex(ValueError, said):
                hunt_hands.write_order(**{"kinds": ["苗鸡"], "region": "xysg", **more})
        self.assertFalse(hunt_hands.ORDER.exists())

    def test_no_order_no_run(self):
        self.assertIsNone(hunt_hands.begin(self.task))
        self.assertIn("单子", self.task.log_info.call_args.args[0])
        whole = '{"region": "xysg", "sites": [], "lines": [{"name": "苗鸡", "codes": %s, "family": true}]}'
        for text in ("{半截", "[]", '{"kinds": ["500023"], "region": "xysg", "没有这一项": 1}', '{"kinds": [500023], "region": "xysg", "sites": []}', whole % "[]", whole % "[1]",
                     whole % "3", '{"region": "xysg", "sites": [], "lines": []}', '{"region": "xysg", "sites": [], "lines": ["500023"]}'):
            hunt_hands.ORDER.write_text(text, encoding="utf-8")
            self.assertIsNone(hunt_hands.begin(self.task), text)
            self.assertNotRegex(self.task.log_info.call_args.args[0], "[A-Za-z]")

    def test_first_time_needs_a_nod(self):
        hunt_hands.write_order(["苗鸡"], "xysg")
        with patch.object(consent, "given", return_value=False) as given:
            self.assertIsNone(hunt_hands.begin(self.task))
        given.assert_called_once_with("first_r2", "打群落")
        self.assertIn("点头", self.task.log_info.call_args.args[0])
        self.assertTrue(self.task.log_info.call_args.kwargs["notify"])
        for word in ("等级", "停手", "封号", "停止", "自己在大地图左上角调回来"):
            self.assertIn(word, hunt_hands.FIRST)

    def test_capturing_needs_the_ticket_from_the_list(self):
        """单子写了自己抓：凭证要有。开跑之前会问两遍，都只看不取；没有的、作废的，不开始。"""
        self.enterContext(patch.object(capture_plan, "_recognisable"))              # 这台电脑上有没有卡面图样另外测，见 test_capture_wiring.py
        ticket = capture_plan.agree(capture_plan.Offer("这一趟碰到的", (), ("1000001",), 3, 6, (None,)))
        hunt_hands.write_order(["苗鸡"], "xysg", special="capture", ticket=ticket)
        for _ in range(2):
            self.assertEqual("capture", hunt_hands.begin(self.task).special)
        capture_plan.withdraw(ticket)
        self.assertIsNone(hunt_hands.begin(self.task))
        self.assertIn("没看过这一回的用卡清单", self.task.log_info.call_args.args[0])
        hunt_hands.write_order(["苗鸡"], "xysg")
        self.assertIsNotNone(hunt_hands.begin(self.task), "只提醒的不用凭证")

    def listed(self):
        """挂机单子上的头换来的一张凭证，和收回那个头的办法。"""
        self.enterContext(patch.object(capture_plan, "_recognisable"))
        gone = []
        nod = NS(look=lambda book, clock: (0, gone[0], []) if gone else (6, "", []))
        return capture_plan.agree(capture_plan.Offer("做单子路上碰到的", (), ("1000001",), 3, 6, (None,), nod=nod)), lambda: gone.append("你收回了这张单子用卡的同意，不再投。")

    def test_the_lists_nod_taken_back_while_the_game_opens(self):
        """单子给的凭证，还没打起来他就点了「先别抓了」：照样打，只是不抓了。当面点头的那一套照旧不开始。"""
        ticket, back = self.listed()
        hunt_hands.write_order(["苗鸡"], "xysg", special="capture", ticket=ticket, raise_first=False, hours=2)
        self.assertEqual("capture", hunt_hands.begin(self.task).special)
        back()
        order = hunt_hands.begin(self.task)
        self.assertEqual(("remind", "", 2), (order.special, order.ticket, order.hours))
        said = self.task.log_info.call_args.args[0]
        self.assertIn("只记位置", said)
        self.assertIn("收回", said)

    def test_taken_back_between_the_last_look_and_the_start(self):
        """问过两遍都还算，真要开打那一下才收回的，也照样打。"""
        ticket, back = self.listed()
        hunt_hands.write_order(["苗鸡"], "xysg", special="capture", ticket=ticket)
        order, seen = hunt_hands.begin(self.task), {}
        back()

        class Enough(Exception):
            pass

        def port(*_args, order, purse, **_more):
            seen.update(order=order, purse=purse)
            raise Enough
        plan = Mock(absent=(), later=())
        plan.without.return_value = Mock(spots=(), lap_text=lambda: "")
        self.task._recorder, self.task.config = NS(folder=None), {}
        with (patch.object(hunt_hands, "plan_for", return_value=(plan, None)), patch.object(hunt_hands, "HuntPort", port), patch.object(hunt_hands, "Record", Mock()), patch.object(hunt_hands.server_trial, "foreign", return_value=""),
              patch.object(hunt_hands, "_behind", return_value=""), patch.object(hunt_hands, "_late_forms", return_value=()), patch.object(hunt_hands, "_others", return_value=()), patch.object(hunt_hands, "_sights", Mock()), patch.object(hunt_hands, "team_level", return_value=None)):
            with self.assertRaises(Enough):
                hunt_hands.run(self.task, order, None, lambda: NS(located=True, mounted=True), None)
        self.assertEqual(("remind", None), (seen["order"].special, seen["purse"]))

    def test_either_desktop_will_do(self):
        hunt_hands.write_order(["苗鸡"], "xysg")
        for back in (True, False):
            with self.subTest(back=back), patch("src.kibo.map_service.uses_child_session", return_value=back):
                self.assertIsNotNone(hunt_hands.begin(self.task))
        self.task.log_info.assert_not_called()
        with patch.object(consent, "given", return_value=False), patch("src.kibo.map_service.uses_child_session", return_value=False):
            self.assertIsNone(hunt_hands.begin(self.task), "没点过头的，哪种桌面都不开始")


class PlanTests(unittest.TestCase):
    """单子变成计划：资料、地形、禁飞区、首领领地都从本机来。"""

    def setUp(self):
        self.world = World(n=3, gap=45., respawn=600.)
        self.book = hunt_plan.Book("1", tuple(replace(s, land=None, rough=None, station=None, stands=()) for s in self.world.plan.spots), {})
        self.table = NS(rows=[{"id": i, "stand": [[*self.world.data.pixel(*at[:2]), at[2]] for at in spot.stands]}
                              for i, spot in enumerate(sorted(self.world.plan.spots, key=lambda s: s.key))])
        self.far = None                                     # 另一张图的群落资料
        for target, value in (("src.kibo.hunt_plan.load", lambda region: self.book if region == "xysg" else self.far), ("src.kibo.snap.table_for", lambda region: self.table),
                              ("src.kibo.hunt_plan.load_rates", lambda: RATES),
                              ("src.kibo.no_go.zones", lambda region, scale, by_land=False, enter=False: self.zones), ("src.kibo.no_go.walled_off", lambda *a: False),
                              ("src.kibo.boundary.inside", lambda *a: True), ("src.tasks.hunt_hands.team_level", lambda: None),
                              ("src.tasks.hunt_hands._swept_today", lambda: self.swept),
                              ("src.kibo.boss_territory.load", lambda path: {})):
            self.enterContext(patch(target, value))
        self.zones, self.bosses, self.swept = [], [], False
        self.task = NS(_boss_points=lambda region: self.bosses)

    def plan(self, lines=LINES, **order):
        return hunt_hands.plan_for(self.task, Order("xysg", lines, **order), self.world.nav, self.world.state)

    def test_lands_beside_the_official_stands(self):
        plan, land = self.plan()
        self.assertEqual(3, len(plan.spots))
        for spot in plan.spots:
            self.assertEqual(2, len(spot.stands))
            self.assertTrue(hunt_plan.BESIDE_M <= min(dist(spot.land, at) for at in spot.stands) <= 25.)
        self.assertEqual("xysg:0", plan.spots[0].key, "从离得近的一处开始")

    def test_keeps_out_of_boss_and_forbidden_ground(self):
        pixel = self.world.data.pixel
        self.bosses = [pixel(-50., 0.)]
        self.zones = [NS(contains=lambda p: self.world.data.world(*p)[0] > 60., town=False)]
        plan, land = self.plan()
        shut = land.shut
        self.assertEqual(["xysg:2"], [s.key for s in plan.spots])
        self.assertLessEqual(plan.spots[0].land[0], 60.)
        self.assertEqual({"在首领领地里": 2}, {why: n for why, n in plan.dropped.items() if "首领" in why})
        self.assertTrue(shut(-50., 5.))
        self.assertTrue(shut(61., 0.))
        self.assertFalse(shut(12., 0.))

    def test_the_form_counts_what_the_run_counts(self):
        """玩家在选种类的那一页看几处。看过地形以后，去得了的几处、落在哪、别的为什么不去，要和开跑时一样。挑过的不再读盘。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        data, line = self.world.data, LINES[0]
        self.bosses, self.zones = [data.pixel(-50., 0.)], [NS(contains=lambda p: data.world(*p)[0] > 60., town=False)]
        self.enterContext(patch.object(KiboRouteTask, "_boss_points", lambda task, region: self.bosses))
        with patch("src.kibo.game_data.load", return_value=data) as read:
            site = hunt_hands.Site("xysg")
            homes = site.fit(hunt_plan.merge(filter(line.at, site.spots)))
            asked = read.call_count
            self.assertEqual(homes, site.fit(hunt_plan.merge(filter(line.at, site.spots))))
            self.assertEqual(asked, read.call_count)
        (n, why), = hunt_plan.places([line], homes, RATES, keep_out=site.bosses, avoid=site.shut).values()
        plan, land = self.plan()
        self.assertEqual((len(plan.spots), plan.dropped), (n, why))
        lands = {s.key: s.land for s in homes}
        self.assertEqual([lands[s.key] for s in plan.spots], [s.land for s in plan.spots])

    def test_no_ground_no_site(self):
        """没有地形、没有资料的，不记着「没有」：装上了就能用。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.addCleanup(hunt_hands._site.cache_clear)
        self.enterContext(patch.object(KiboRouteTask, "_boss_points", lambda task, region: self.bosses))
        for have in (None, self.world.data):
            with patch("src.kibo.game_data.load", return_value=have):
                if have is None:
                    self.assertRaises(LookupError, hunt_hands.site_of, "xysg")
                else:
                    self.assertIs(hunt_hands.site_of("xysg"), hunt_hands.site_of("xysg"), "一次打开软件只造一回")

    def test_why_it_may_not_land_there(self):
        """跑图去抓特殊奇波也问同一个：说得出为什么；首领领地外面还能再多留几米。"""
        from src.kibo.boss_territory import DEFAULT_M
        data = self.world.data
        self.bosses, self.zones = [data.pixel(-50., 0.)], [NS(contains=lambda p: data.world(*p)[0] > 60., town=False)]
        where, wide = hunt_hands.no_landing(self.task, "xysg", data), hunt_hands.no_landing(self.task, "xysg", data, 10.)
        edge = -50. + DEFAULT_M
        self.assertEqual(("", ""), (where(edge + 5., 0.), wide(edge + 11., 0.)))
        for said, word in ((where(edge - 1., 0.), "首领"), (wide(edge + 5., 0.), "首领"), (where(61., 0.), "不能飞")):
            self.assertRegex(said, f"{word}.*。$")
        self.zones[0].town = True
        town = hunt_hands.no_landing(self.task, "xysg", data)
        self.assertEqual((hunt_hands.TOWN, ""), (town(61., 0.), town(edge + 5., 0.)))
        from src.kibo import no_go
        self.addCleanup(no_go.solo, no_go.solo())
        shut, self.zones[:] = self.zones[:], []
        no_go.solo(True)
        self.assertEqual("", town(61., 0.), "换成单人模式以后，城里就能落了：照当时的问")
        self.zones[:] = shut
        no_go.solo(False)
        self.assertEqual(hunt_hands.TOWN, town(61., 0.))
        self.bosses = [data.pixel(50., 0.)]
        self.assertIn("首领", hunt_hands.no_landing(self.task, "xysg", data)(61., 0.), "城区、首领圈都占的，先说首领：城区边上是可以停在外面投的")
        self.zones.append(NS(contains=lambda p: True, town=False))
        self.assertEqual(hunt_hands.NO_FLY, hunt_hands.no_landing(self.task, "xysg", data)(61., 0.))
        for name, word in (("src.kibo.boundary.inside", "边界"), ("src.kibo.no_go.walled_off", "空气墙")):
            with patch(name, lambda *a: name.endswith("walled_off")):
                self.assertIn(word, hunt_hands.no_landing(self.task, "xysg", data)(12., 0.))

    def test_todays_sweep_is_not_counted_twice(self):
        """今天扫过图了，第一轮见到的都已经看过，不算新机会，预计时间要长一些。"""
        fresh = self.plan()[0].forecast.mean_s
        self.swept = True
        self.assertGreater(self.plan()[0].forecast.mean_s, fresh)

    def test_keeps_off_the_heads_of_other_kinds(self):
        """单子上只有一种，旁边站着别种的也要避开；回特殊奇波旁边时也用这些站位。"""
        first = self.plan(most=1)[0].spots[0]
        other = replace(self.book.spots[0], key="xysg:9", members=(("别的", 1),), site="群落9")
        self.book = replace(self.book, spots=(*self.book.spots, other))
        self.table.rows.append({"id": 9, "stand": [[*self.world.data.pixel(*first.land), 10.]]})
        plan, land = self.plan(most=1)
        self.assertGreaterEqual(dist(plan.spots[0].land, first.land), 7.)
        self.assertTrue(any(dist(at, first.land) < .1 for at in land.crowd))

    def test_only_the_groups_on_the_order(self):
        self.assertEqual(["xysg:2"], [s.key for s in self.plan(sites=("群落2",))[0].spots])
        self.assertEqual(1, len(self.plan(most=1)[0].spots))

    def test_places_with_only_the_ordered_kinds_come_first(self):
        """单子上没有的不打，混着它们的那几处就打不光：有不混的就只去不混的。只能去混着的，要说清混着谁。"""
        other = next(code for code in SPECIES if code != KIND and hunt_plan.attackable(code))
        first, *rest = self.book.spots
        self.book = replace(self.book, spots=(replace(first, members=((KIND, 2), (other, 1))), *rest))
        order = Order("xysg", LINES)
        plan, land = self.plan()
        self.assertEqual(LINES, plan.lines)
        self.assertEqual(({"xysg:1", "xysg:2"}, []), ({s.key for s in plan.spots}, hunt_hands._others(order, plan)))
        self.assertEqual({(*at[:2], other) for at in self.world.plan.spots[0].stands}, {(round(x), round(z), *codes) for x, z, codes in land.others})
        self.assertEqual((land.others, ()), (plan.others, self.plan((hunt_plan.Line("都要", (KIND, other)),))[0].others), "出了特殊奇波，要靠它们站在哪分清是谁的")
        plan, land = self.plan(sites=("群落0",))
        self.assertEqual((["xysg:0"], [SPECIES[other][0]]), ([s.key for s in plan.spots], hunt_hands._others(order, plan)))

    def test_only_the_ones_usually_there_are_expected(self):
        """旁边别的群落要做任务才出来的、只在夜里出现的、是首领的，数「这一处有几只」的时候不算：算进去就会一直找它。"""
        other, (first, *rest) = next(code for code in SPECIES if code != KIND and hunt_plan.attackable(code)), self.book.spots
        for change, want in (({}, 1), (dict(quest=True), 0), (dict(appear="夜晚"), 0), (dict(kind="首领"), 0)):
            with self.subTest(change):
                self.book = replace(self.book, spots=(first, *rest, replace(first, key="xysg:9", members=((other, 1.),), site="群落9", stands=(), **change)))
                self.assertEqual(want, len(self.plan()[1].usual))

    def test_each_line_gets_its_place_and_the_missing_one_is_told(self):
        """三系：一系有两处，一系只有一处，一系这张图上没有、另一张图上有。"""
        poor, away = [code for code in SPECIES if code != KIND and hunt_plan.attackable(code)][:2]
        *first, last = self.book.spots
        self.book = replace(self.book, spots=(*first, replace(last, members=((poor, 1),))))
        self.far = hunt_plan.Book("1", (replace(last, region="fls", members=((away, 2),), site="群落400"),), {})
        rates = hunt_plan.Rates({KIND: .01, poor: .0001, away: .01}, {}, "测试")
        one, two, three = (hunt_plan.Line(SPECIES[code][0], (code,)) for code in (KIND, poor, away))
        with patch("src.kibo.hunt_plan.load_rates", lambda: rates):
            plan, _ = self.plan((one, two, three), most=2)
            self.assertEqual(((one, two), {"xysg:2"}), (plan.lines, {s.key for s in plan.spots if two.at(s)}))
            self.assertTrue(all(s.land for s in plan.spots), "去的每一处都挑过落点")
            self.assertEqual(((three, {"xysg": (0, {}), "fls": (1, {})}),), plan.absent)
            with self.assertRaisesRegex(ValueError, f"{three.name}：新芽山谷没有，弗利斯城邦有 1 处能去$"):
                self.plan((three,))
            with self.assertRaisesRegex(ValueError, "不在选的那几群里 1 处"):
                self.plan((two,), sites=("群落0",))

    def test_an_account_without_tiers_is_not_judged_by_the_higher_one(self):
        """有的进化形态要第 2 档才出现。还没有档位的号就在最低那一档：打不打得过照最低那一档看，要高档才出现的碰不上，也不去。"""
        high = next(code for code in SPECIES if code != KIND and hunt_plan.attackable(code))
        lines = (hunt_plan.Line(NAME, (KIND, high), True),)
        *first, last = (replace(s, levels=((1, 10), (2, 60))) for s in self.book.spots)
        self.book = replace(self.book, gates={high: 2}, spots=(*first, replace(last, members=((high, 2),))))
        with patch("src.kibo.hunt_plan.load_rates", lambda: hunt_plan.Rates({KIND: .01, high: .01}, {}, "测试")):
            for level, more, want in ((12, dict(tiers=False), (2, 1)), (99, dict(tiers=False), (2, 1)), (12, dict(tiers=False, low=2), (2, 1)), (12, {}, (2, 1)), (99, {}, (3, 2)),
                                      (None, {}, (2, 1)), (59, {}, (2, 1)), (99, dict(low=1), (2, 1)), (99, dict(low=2), (3, 2)), (12, dict(low=1), (2, 1))):       # 不知道队伍几级、比队伍高、用户自己选了档位的，都不只为多出几只就调高
                with patch("src.tasks.hunt_hands.team_level", lambda: level):
                    plan, _ = self.plan(lines, **more)
                    self.assertEqual(want, (len(plan.spots), plan.want.tier), (level, more))

    def test_the_level_he_chose_is_the_level_of_the_plan(self):
        """单子上只有一种要第 2 档才出现的：选 1 的开不了，说清为什么，不偷偷调上去；没说第几级的照旧替他调。"""
        high = next(code for code in SPECIES if code != KIND and hunt_plan.attackable(code))
        lines = (hunt_plan.Line(SPECIES[high][0], (high,)),)
        self.book = replace(self.book, gates={high: 2}, spots=tuple(replace(s, levels=((1, 10), (2, 60)), members=((high, 2),)) for s in self.book.spots))
        with patch("src.kibo.hunt_plan.load_rates", lambda: hunt_plan.Rates({high: .01}, {}, "测试")):
            with self.assertRaisesRegex(ValueError, "要到更高的世界等级才出现"):
                self.plan(lines, low=1)
            self.assertEqual([2, 2], [self.plan(lines, low=low)[0].want.tier for low in (2, None)])

    def test_missing_material_is_said(self):
        for target, said in (("src.kibo.hunt_plan.load", "奇波资料"), ("src.kibo.hunt_plan.load_rates", "概率")):
            with self.subTest(said), patch(target, lambda *a: None), self.assertRaisesRegex(ValueError, said):
                self.plan()
        for source in (lambda region: None, None):           # 没有这张图的数据；没开贴地飞行，连问法都没有
            self.world.nav.exact_source = source
            with self.assertRaisesRegex(ValueError, "没有新芽山谷的地形资料，或者没打开贴地飞行"):
                self.plan()


class SweptTests(unittest.TestCase):
    """「今天还没扫过图」这句话要说得准：照跑图的索引算。"""

    def test_both_maps_flown_to_the_end_today(self):
        from datetime import datetime
        from src.kibo.records import BEIJING
        from src.kibo.run_index import Run, day_of
        today, whole = day_of(datetime.now(BEIJING)), dict(ended="done", regions=("xysg", "fls"))
        for runs, want in (([Run("a", today, **whole)], True), ([Run("a", "2020-01-01", **whole)], False), ([], False),
                           ([Run("a", today, ended="done", regions=("xysg",))], False), ([Run("a", today, **{**whole, "ended": "stopped"})], False),
                           ([Run("a", today, **whole, first=3)], False), ([Run("a", today, **whole, whole=False)], False),
                           ([Run("a", today, ended="done", regions=("xysg",)), Run("b", today, ended="done", regions=("fls",))], True)):
            with self.subTest(runs=runs), patch("src.kibo.run_index.RunIndex", lambda: NS(recent=lambda n: runs)):
                self.assertIs(want, hunt_hands._swept_today())


class NoticeTests(unittest.TestCase):
    def test_never_waits_for_the_map_thread(self):
        """打的时候每一帧都要问一遍：定位那边正拿着锁存盘，也不能等它。"""
        from src.kibo.map_service import MapService
        service = MapService.__new__(MapService)       # 没有锁可拿
        service.clock, service.special_kibo_at, service.by_float = lambda: 100., 95., False
        with patch("src.kibo.map_service.MapService.instance", return_value=service), \
                patch("src.kibo.map_service.MapService.running", side_effect=AssertionError("它要等锁")):
            ask = hunt_hands._told()
            self.assertIs(True, ask())
            service.by_float = True
            self.assertIs(False, ask(), "画面上的浮标报的，可能在几十米外，不当成眼前有一只")
            service.special_kibo_at, service.by_float = 0., False
            self.assertIs(False, ask())


class SourceTests(unittest.TestCase):
    """群落循环打出来的特殊奇波，在长期记录里要分得开：算每天的机会时要排除。"""

    def test_told_apart_even_when_the_map_wrote_it_first(self):
        from src.kibo.records import HUNT, RecordBook
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        book = RecordBook(folder / "records.jsonl")
        book.add("xysg", 100., 100., None, "map_minimap", mark_id="甲", now=1.8e9)
        book.add("xysg", 100., 100., "第 1/1 处「嘟噜」", HUNT, mark_id="甲", now=1.8e9 + 5)
        book.add("xysg", 900., 900., None, "map_minimap", mark_id="乙", now=1.8e9)
        book.add("xysg", 900., 900., "跑图", "apmap_notice", mark_id="乙", now=1.8e9 + 5)
        self.assertEqual({"甲": "hunt", "乙": "map_minimap"}, {record.mark_id: record.source for record in book.all()})

    def test_only_the_new_ones_of_this_run(self):
        """开刷之前就标着的是每天刷出来的，路过又看到也不改。照头上那行字标的（spotted），开工以后标的才算循环里碰上的。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        for known, more, want in ((set(), {}, "hunt"), ({"甲"}, {}, "apmap_notice"), (set(), dict(precise_hits=0, spotted=90., radius=12.), "hunt"), (set(), dict(precise_hits=0, spotted=40., radius=12.), "apmap_notice")):
            task = NS(book=NS(add=Mock(return_value=None)), config={}, frame=None, hunt=NS(port=NS(known=known, opened=50.)), _run_summary=None, _route_locator=None)
            mark = {**dict(id="甲", x=1., y=1., last=100., precise_hits=3), **more}
            store = NS(clock=lambda: 100., marks=lambda region: [mark])
            with patch("src.kibo.kibo_marks.KiboMarks.shared", return_value=store):
                KiboRouteTask._check_kibo(task, NS(special_kibo=False, located=True, m_per_px=.5, region="xysg", x=1., y=1.), NS(name="跑图"))
            self.assertEqual(want, task.book.add.call_args.args[4])


class RecordTests(unittest.TestCase):
    def test_pictures_thin_out_in_a_long_run(self):
        """挂一夜也别把硬盘写满：图多到一定数目，以后十张只留一张。"""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        record, put = hunt_hands.Record(folder), []
        record._put = put.append
        for n in range(hunt_hands.MANY + 200):
            record.picture("画面", float(n))
        self.assertEqual(hunt_hands.MANY + 20, len(put))
        put.clear()
        record.pictures = 0
        for n in range(40):                                  # 一秒一眼，什么都没变：不用张张都留
            record.look("rest", Look(float(n)), "画面")
            record.began -= 1.
        self.assertTrue(3 <= sum(isinstance(job, tuple) for job in put) <= 5, put)
        record._put = play.Diary._put.__get__(record)
        record.close()

    def test_a_bite_is_written_down(self):
        """该还手没还手的，事后要查得出来：那一眼凭什么说挨打了，写进记录；没挨打的不写。"""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        record = hunt_hands.Record(folder)
        for t, hit in ((0., ""), (1., "血在掉"), (2., "")):
            record.look("rest", replace(Look(t), hit=hit), None)
        record.close()
        rows = [json.loads(line)["look"] for line in (folder / "hunt.jsonl").read_text(encoding="utf-8").splitlines() if '"look"' in line]
        self.assertEqual([None, "血在掉", None], [row.get("hit") for row in rows])

    def test_a_piece_of_the_picture_is_kept_as_it_is(self):
        """没敢打的、像特殊奇波的那一块，照原样存进这一趟的 frames 里，和别的画面一起清。各最多二十张，几场加起来算；别的大小的窗口也切得准。"""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        record = hunt_hands.Record(folder)
        screen = np.random.default_rng(1).integers(17, 255, (1440, 2560, 3), np.uint8)
        for n in range(3):
            page = hunt_hands._Page(record, 0., n)
            for _ in range(9):
                page.clip(screen, (300, 150, 480, 240), "名字")
        page.clip(screen, (-60, -60, 90, 90), "小地图", "像特殊奇波")
        page.clip("假的", (0, 0, 9, 9), "名字")
        record.close()
        names = sorted(path.name for path in (folder / "frames").iterdir())
        self.assertEqual(["hunt_像特殊奇波_01_小地图.png", *(f"hunt_没打_{n:02d}_名字.png" for n in range(1, 21))], names)
        kept = cv2.imdecode(np.fromfile(folder / "frames" / "hunt_没打_01_名字.png", np.uint8), cv2.IMREAD_COLOR)
        self.assertTrue(np.array_equal(screen[200:320, 400:640], kept))


class RouteHandsTests(unittest.TestCase):
    """跑图时 AI 通道在后台桌面里是只读的：借它的出口用一下，用完原样还回去。"""

    def setUp(self):
        self.task = NS(_child="助手", _child_readonly=True, cache="旧画面", enabled=True, exit_is_set=lambda: False, config={hunt_hands.RISK: True},
                       _check_owner=lambda: None, _release_all=Mock(), info_set=Mock(), _restore_game=Mock(), paused=False,
                       executor=NS(blocked_by_pause=lambda: False))
        self.hands = hunt_hands.RouteHands(self.task, Mock())

    def lent(self):
        task = self.task
        return (vars(task).get("_ai_child"), task._child_readonly, vars(task).get("allow_paid"), vars(task).get("held"))

    def test_borrows_the_guarded_exit_and_gives_it_back(self):
        seen = []
        self.task._execute = lambda op, args, cid: seen.append((op, args, self.lent())) or ("完成", {})
        self.hands.key("m")
        self.hands.spot(.5, .5, "等级按钮")
        self.assertEqual([("key", ("助手", False, False, set())), ("click", ("助手", False, False, set()))], [(op, lent) for op, _, lent in seen])
        self.assertEqual((True, "旧画面"), (self.task._child_readonly, self.task.cache))
        self.assertNotIn("_ai_child", vars(self.task))
        self.assertNotIn("allow_paid", vars(self.task))

    def test_gives_it_back_even_when_refused(self):
        self.task._execute = Mock(side_effect=ValueError("氪金界面，命中「购买」"))
        with self.assertRaisesRegex(Halted, "购买"):
            self.hands.key("m")
        self.assertTrue(self.task._child_readonly)
        self.assertNotIn("_ai_child", vars(self.task))

    def test_the_quick_hand_gets_the_helper_too(self):
        with patch.object(hunt_hands._Hands, "quick", lambda hands, keys: hands.task._ai_child):
            self.assertEqual("助手", self.hands.quick())
        self.assertNotIn("_ai_child", vars(self.task))

    def test_swapped_keys_come_from_what_this_run_read(self):
        """普攻、反制在游戏里对调过的照他的按。只信这一趟核对时读到的：没核对的照平常按，投卡的、自己说了按哪个的不管。"""
        asked = []
        swapped = {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        want = {"attack": "mouse_right", "heavy_attack": "mouse_right", "counter": "mouse_left"}
        with patch.object(hunt_hands._Hands, "quick", lambda hands, keys=None, **more: asked.append(keys)), \
                patch("src.kibo.game_settings.last", lambda *_: ("2026-12-24 20:00:00", "", swapped)):
            self.hands.quick()
            self.task._settings_now = {}
            self.hands.quick()
            self.task._settings_now = swapped
            self.hands.quick()
            self.hands.quick({"counter": "x"})
            self.hands.quick(table={"throw": ("mouse_left", "投卡")})
        self.assertEqual([{}, {}, want, {"counter": "x"}, None], asked)
        self.assertEqual(["mouse_right", "mouse_left", "shift"], [play.key_for(name, want) for name in ("attack", "counter", "dodge")])

    def test_reopening_the_game_is_the_routes_own_business(self):
        self.hands.open()
        self.task._restore_game.assert_called_once_with()
        self.task._restore_game.side_effect = LaunchPaused("等待游戏进入大世界超时，请在小地图可见后再点开始")
        with self.assertRaisesRegex(Halted, "再试一次"):         # 有个页面关不掉：停下等人，不是整趟结束
            self.hands.open()

    def test_a_pause_is_heard_between_two_presses(self):
        """开着大地图换档位的时候按了暂停：下一下就不按了。"""
        self.task._execute = Mock(return_value=("完成", {}))
        self.task.paused = True
        with self.assertRaisesRegex(Halted, "暂停"):
            self.hands.key("m")
        self.task._execute.assert_not_called()


class SideTroubleTests(Bench):
    """玩家反馈（2026-12-24）「群落循环遇到特殊奇波后直接报错不动了」：记东西、存图、弹通知这类旁枝做不成，不能让整趟停下，更不能不叫他来抓。"""

    def special(self, world=None, **rules):
        """打起来以后，旁边冒出一只特殊奇波；先不替他答。"""
        self.begin(world or World(n=1, each=3), **{"raise_first": False, **rules})
        self.world.answers.update(yours=None, keep=None)
        self.go(lambda: self.world.fought)
        return self.world.put("xysg:0", at=(-50., 6.))

    def test_things_on_the_side_do_not_stop_it(self):
        for what in ("_check_kibo", "log_info", "info_set", "_put", "marks"):
            for error in (TypeError, OSError, KeyError):
                with self.subTest(what=what, error=error.__name__):
                    (self.folder / "state.json").unlink(missing_ok=True)
                    self.special()
                    owner = {"marks": self.world, "_put": self.record}.get(what, self.task)
                    with patch.object(owner, what, Mock(side_effect=error("没料到的"))), self.assertLogs(hunt_hands.logger, "WARNING"):
                        self.go(lambda: self.loop.question)
                    self.assertEqual(("yours", []), (self.loop.question.key, self.world.violations))
                    self.assertFalse(self.world.keys_held())
                    self.assertTrue(all(hand.opened is False for hand in self.world.hands_up))

    def test_the_same_trouble_is_written_once(self):
        """一秒几十眼，眼眼都记不进去：完整的错误写一次就够，不能把日志冲掉。"""
        self.special()
        self.task._check_kibo.side_effect = TypeError("没料到的")
        with self.assertLogs(hunt_hands.logger, "WARNING") as seen:
            self.go(lambda: self.loop.question)
        self.assertGreater(self.task._check_kibo.call_count, 1)
        self.assertEqual(1, sum("没料到的" in line for line in seen.output))
        self.assertIn("Traceback", seen.output[0])

    def test_the_task_being_stopped_is_not_a_side_matter(self):
        """任务停了、号被退出来，从哪里抛出来都算数，照旧当场放手。"""
        self.special()
        self.task._check_kibo.side_effect = LaunchPaused("要你自己登录")
        self.go()
        self.assertEqual("done", self.loop.phase)
        self.assertRegex(self.loop.message, "^要你自己登录。")

    def test_the_card_account_is_not_lost(self):
        """抓完了，记录那一行写不进去：抓到没有、用了几张照样交回流程，不能当成没有回音。"""
        self.special()
        with patch.object(self.port, "_throw", lambda **args: Result(True, "账")), patch.object(self.record, "_put", Mock(side_effect=TypeError("没料到的"))):
            self.assertEqual("账", self.port._run("throw", kind="闪光", place=(0., 0.)).value)

    def test_the_same_one_is_not_reported_twice(self):
        """第一眼说不出它在哪、又一直脱离不了战斗，直接去问了他。他答抓到了：不能马上又说发现一只，再问一遍、多数一只。"""
        self.special(after="continue")
        self.world.answers["yours"] = "抓到了"
        with patch.object(play.Play, "retreat", lambda fight, seconds=25.: (self.world.advance(25.), False)[1]):
            self.go(lambda: self.loop.run["special"])
            self.go(lambda: "yours" in self.world.asked)
            end = self.world.t + 90.
            self.go(lambda: self.world.t > end or self.loop.phase == "done")
        self.assertEqual((1, 1), (self.world.asked.count("yours"), len(self.loop.run["found"])))

    def test_the_real_place_reaches_the_loop(self):
        """问他的时候才认出它在哪：猜的是这一处，它其实离下一处更近。他答没抓到（多半已经变成敌人、头上没有标记），下一处也不能打。"""
        self.begin(World(n=2, gap=65.), after="continue", raise_first=False)
        self.world.answers.update(yours=None, keep=None)
        self.go(lambda: self.world.fought)
        self.port.cease()
        mob = self.world.put("xysg:0", at=(-5., 0.))
        self.world.advance(6.)
        self.loop._found_one(SOME, (-50., 0.), guess=True)
        self.loop._hand_over("脱离不了战斗")
        special = self.loop.run["special"]
        self.assertFalse(special["guess"])
        self.assertLess(dist(special["place"], mob.at), 2.)
        self.assertEqual([True, True], [self.loop._shut(spot) for spot in self.world.plan.spots])
        self.assertTrue(self.port._heard(dict(x=-5., z=0.)))
        blows = len(self.world.fought)
        mob.kind = ""                                       # 头上没有标记了
        self.world.answers["yours"] = "没抓到"
        self.go()
        self.assertEqual((blows, "done"), (len(self.world.fought), self.loop.phase))

    def test_two_at_once_are_both_told(self):
        """旁边同时有两只、说不出问的是哪一只：不能把两只都当成说过了。"""
        self.special()
        self.world.put("xysg:0", at=(-50., 60.))
        self.world.advance(.1)
        self.loop.run["special"] = {"place": None, "guess": False}
        self.port.said.clear()
        self.port._told_him()
        self.assertEqual([], self.port.said)

    def test_marks_from_an_older_version(self):
        """旧版留下的标记没写最后看到的时刻：当很久以前看到的，不能一开跑就抛错。"""
        from src.kibo.kibo_marks import KiboMarks, is_confirmed
        now = 1_800_000_000.
        path = self.folder / "marks.json"
        mark = dict(id="a", region="xysg", x=10., y=20., precise_hits=3, restored=True)
        path.write_text(json.dumps(dict(day=KiboMarks._day(now), marks=[mark], deleted=[])), encoding="utf-8")
        self.begin(World(n=1))
        self.port.marks = KiboMarks(path, clock=lambda: now)
        got = self.port._today()
        self.assertEqual(["a"], [one["id"] for one in got])
        self.assertIsNone(self.port._near(got))
        self.assertTrue(all(now - one["last"] > 60. for one in self.port.marks.marks() if is_confirmed(one)))

    def test_no_flat_ground_close_to_it(self):
        """它旁边二十五米内没有平地：放远到四十米再找一处落脚，别把人丢在几百米外。只管叫人来抓的时候；自己抓要站得近，照旧。"""
        for special, landed in (("remind", True), ("capture", False)):
            with self.subTest(special):
                (self.folder / "state.json").unlink(missing_ok=True)
                self.begin(World(n=1), Order("xysg", LINES, hours=1., low=1, anyway=True, special=special, ticket="凭证"))
                self.port.land = replace(self.port.land, shut=lambda x, z: dist((x, z), (-50., 6.)) < 29.)
                why = self.port._beside((-50., 6.), "")
                if landed:
                    self.assertEqual("", why)
                    self.assertLess(dist(self.world.at, (-50., 6.)), 45.)
                else:
                    self.assertIn("平地", why)
                    self.assertEqual([], self.world.flown)

    def test_seen_from_afar_is_not_seen_as_gone(self):
        """停在四十米外，一直看不到它的标记：照样叫他来，不当成不在了。"""
        self.begin(World(n=1), after="stop", raise_first=False)
        self.world.answers.update(yours=None, keep=None)
        self.go(lambda: self.loop.phase == "rest")
        self.world.advance(6.)
        mob = self.world.put("xysg:0", at=(-50., 70.))
        self.port.land = replace(self.port.land, shut=lambda x, z: dist((x, z), (-50., 70.)) < 29.)
        self.go(lambda: self.loop.run["special"])
        self.assertFalse(self.loop.run["special"]["drawn"])
        mob.shown = math.inf
        self.go(lambda: self.loop.question or not self.loop.run["special"])
        self.assertEqual("yours", self.loop.question and self.loop.question.key)
        self.assertIn("没有平地", self.loop.question.text)
        self.assertTrue(27. < dist(self.world.at, (-50., 70.)) < 45., self.world.at)
        self.assertTrue(self.loop._barred((-50., 70.)))
        self.assertNotIn("不在了", self.said())

    def test_paused_means_no_picture(self):
        self.special()
        self.go(lambda: self.loop.question)
        self.task.executor.paused = True
        with patch.object(self.task, "_new_frame", Mock(side_effect=AssertionError("暂停着，取画面会一直卡住"))) as frame:
            self.assertIsNone(self.port.peek())
            frame.assert_not_called()

    def test_watching_him_while_it_waits(self):
        """等他来抓的时候，角色倒下了要看得见；一个键都不按，也不把那一问收掉。"""
        self.special()
        self.go(lambda: self.loop.question)
        self.world.scene, told = "down", len(self.task.said)
        hands, end = len(self.world.hands_up), self.world.t + 30.
        self.go(lambda: self.world.t > end)
        self.assertIn("倒下", self.loop.alarm)
        self.assertEqual(1, len(self.task.said) - told)
        self.assertEqual((hands, "yours"), (len(self.world.hands_up), self.loop.question.key))
        self.assertTrue(self.port.waiting)
        self.assertIn("奇波", self.task.info["等你回答"])


class CrashTests(DriverTests):
    """流程外面那一圈自己断了。"""

    def crash(self, sleep):
        world = World(n=1, each=3)
        tick = world.on_tick
        world.on_tick = lambda: (tick(), world.fought and not world.specials() and world.put("xysg:0", at=(-50., 6.)))
        real = Task.sleep
        with patch.object(Task, "sleep", lambda task, seconds: sleep(task, seconds, real)), self.assertLogs("src", "WARNING") as seen:
            screen = NS(held=0)
            with patch.dict("sys.modules", apmap_app=NS(kibo_screen=screen)):
                got = self.run_it(world, Order("xysg", LINES, anyway=True, after="stop", raise_first=False))
            self.assertEqual(0, screen.held)
        return world, got, "\n".join(seen.output)

    def run_it(self, *args, **more):
        try:
            return super().run_it(*args, **more)
        finally:
            self.said_trouble, self.loop.trouble = self.loop.trouble, ""          # 就是要它出错的

    def test_an_error_nobody_expected_while_it_waits(self):
        """正等他来抓，外面那一圈抛了没料到的错：松键，说清楚还有一只在哪、等级停在哪一档，完整的错误进日志。不把英文错误扔给框架去弹。"""
        def sleep(task, seconds, real):
            real(task, seconds)
            if self.loop.question and self.loop.question.key == "yours":
                raise TypeError("没料到的")
        world, got, log = self.crash(sleep)
        self.assertIn("软件出了错", got)
        self.assertEqual(("done", None), (self.loop.phase, self.task.hunt))
        self.assertRegex(self.loop.message, "^软件出了错，停下了，按键都松开了。还有一只特殊奇波没处理，它在")
        self.assertIn("没调回", self.loop.message)
        self.assertFalse(world.keys_held())
        self.assertIn("Traceback", log)
        self.assertIn("没料到的", log)
        self.assertEqual("", self.task.info["等你回答"])
        self.assertIsNotNone(json.loads((self.folder / "state.json").read_text(encoding="utf-8"))["run"], "进度留着")

    def test_a_progress_line_that_cannot_be_written(self):
        """报进度那一句算不出来：不是正事，接着走。"""
        def sleep(task, seconds, real):
            real(task, seconds)
            self.loop.status = Mock(side_effect=TypeError("没料到的"))
            if self.loop.question and self.loop.question.key == "yours":
                self.loop.reply("抓到了")
                for mob in self.world.specials():
                    mob.hp = 0.
                self.world.on_tick = lambda: None
        _, got, _ = self.crash(sleep)
        self.assertEqual(("", ""), (got, self.said_trouble))
        self.assertRegex(self.loop.message, "^特殊奇波处理完了")


for name in [name for name in dir(DriverTests) if name.startswith("test_")]:
    setattr(CrashTests, name, None)                         # 只借它的 run_it


class EntryTests(unittest.TestCase):
    """自动跑图任务那一头：「路线来源」多一个值，没单子、没点过头就什么都不做。"""

    def test_one_more_route_source(self):
        import inspect
        from src.tasks import KiboRouteTask as module
        self.assertEqual("反复打一种奇波", module.HUNT)
        source = inspect.getsource(module.KiboRouteTask.__init__)
        self.assertIn("EGGS, HUNT", source)

    def test_refused_before_anything_is_touched(self):
        from src.tasks import KiboRouteTask as module
        task = module.KiboRouteTask.__new__(module.KiboRouteTask)
        task.config = {"路线来源": module.HUNT}
        task._restore_game = task._start_child = Mock(side_effect=AssertionError("还没点头就动了"))
        with patch.object(hunt_hands, "begin", return_value=None) as begin:
            self.assertIsNone(task._run_route())
        begin.assert_called_once_with(task)

    def test_the_order_belongs_to_the_account_that_is_on_screen(self):
        """单子跟着游戏号走。点开始的时候还不知道换没换号，认准了要重新读一遍，不然会照上一个号的单子打。"""
        from src.tasks import KiboRouteTask as module
        task = module.KiboRouteTask.__new__(module.KiboRouteTask)
        task._recorder, task.sleep, steps = Mock(), Mock(), []
        with patch.object(module.account, "meet", side_effect=lambda sleep: steps.append("认号") or "abcd1234"), \
                patch.object(hunt_hands, "begin", side_effect=lambda task: steps.append("读单子") or "这个号的单子") as begin:
            self.assertEqual("这个号的单子", task._meet_account("上一个号的单子"))
            self.assertEqual(["认号", "读单子"], steps)
            begin.reset_mock()
            self.assertIsNone(task._meet_account(None))                     # 不是打群落，没有单子
            begin.assert_not_called()
        self.assertEqual({"account": "abcd1234"}, task._recorder.flight.call_args.kwargs)


class OwnTask(Task):
    """游戏开在用户自己的桌面上的跑图任务。等他切回来的那几样照 KiboRouteTask：等的时候记几回、等了几秒，满三分钟看门狗停整趟。"""

    def __init__(self, world, folder):
        super().__init__(world, folder)
        self._child, self._took_over, self._aways, self._refresh_paused, self._frame_paused, self.hunt, self.pauses = None, True, 0, 0., None, None, 0

    def _game_front(self):
        return self.world.front()

    def _check_owner(self):
        if not self.enabled:
            raise ValueError("任务已停止")

    def pause(self):
        self.pauses += 1
        super().pause()

    def _require_front(self):
        if self.world.front():
            return False
        self._aways, begun = self._aways + 1, self.world.t
        while not self.world.front():
            self.world.advance(.2)
            self._refresh_paused += .2
            if self.world.t - begun >= 180. and not self.paused:
                self._stall.fired, self.enabled = True, False
            if not self.enabled:
                raise LaunchPaused("跑图已停止或授权已撤销")
        self.world.advance(.5)
        return True

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.hunt is None or self.hunt.phase not in ("ask", "paused"):
            self._require_front()

    def _new_frame(self, seconds):
        self._require_front()
        return super()._new_frame(seconds)


class OwnQuick(Quick):
    """自己桌面上的快手：他切走就松手、作废，回来也不活过来。"""
    away = False

    def stopped(self):
        if not self.world.front() and not self.away:
            self.away = True
            self.release()
        return work.AWAY if self.away else super().stopped()

    def _touch(self, name, t, down):
        if down and not self.world.front():
            self.world.leaks.append((self.world.t, name))
        super()._touch(name, t, down)


class OwnHands(hunt_hands.RouteHands):
    """真的 RouteHands，只有眼睛和快手是假的。"""

    def quick(self, keys=None, **more):
        if not self.task.world.front():
            raise work.Away(work.AWAY)
        return OwnQuick(self.task.world)

    def look(self):
        self._mind()

    def sleep(self, seconds):
        self._mind()
        self.task.world.advance(seconds)

    def read(self, part):
        return ""


class OwnDeskTests(Bench):
    """自己的桌面：做到哪一步切走都一样，回来接着做同一件，一下都不按进别的程序，也不用他点「继续」。"""
    make = OwnTask

    def begin(self, trips=(), world=None, **more):
        world = world or World(n=2, gap=45.)
        world.trips, world.leaks, world.switched, world.went = list(trips), [], [], []
        world.front = lambda: not any(start <= world.t - 5000. < start + long for start, long in world.trips)
        super().begin(world, **more)
        self.task.hunt, self.port.hands = self.loop, OwnHands(self.task, self.record)
        self.enterContext(patch.object(hunt_hands.work, "drive", self.drive))
        self.enterContext(patch.object(hunt_hands.work, "go", self.walk))
        return self.port, self.loop

    def drive(self, hands, job):
        """看、换世界等级，每一步都可能碰上他切走。点下去以后才切走的，等级已经换了。"""
        world = self.world
        for second in range(13):
            world.advance(1.)
            hands._mind()                                   # 每一下都是先问再按
            if second == 8 and isinstance(job, tier.SetTier) and world.tier != job.target:
                world.tier = job.target
                world.switched.append(job.target)
        hands._mind()
        with patch.object(world, "advance", lambda seconds: None):
            return world.drive(hands, job)

    def walk(self, hands, need):
        for _ in range(2):
            hands._mind()
            self.world.advance(.5)
        hands._mind()
        self.world.went.append(self.world.t)
        return "world"

    def fine(self):
        world, loop = self.world, self.loop
        self.assertEqual(([], [], 0, ""), (world.leaks, world.violations, self.task.pauses, loop.trouble))
        self.assertNotIn("点继续", self.said())

    def test_nobody_leaves(self):
        """两种桌面是同一套流程：没人切走的时候，一样打完、一样把档位调回去。"""
        port, loop = self.begin()
        self.go(lambda: loop.meter.visits >= 2)
        loop.stop()
        self.go()
        self.fine()
        self.assertEqual((5, 4, "done", [1, 5]), (self.world.tier, loop.meter.kills, loop.phase, self.world.switched))

    def test_away_at_any_moment(self):
        """读等级、调低、飞、走近、打、跑开、调回去，每隔几秒切走一回十秒：接着做同一件，等级只调一次来回。"""
        plain, _ = self.begin()
        self.go(lambda: self.loop.meter.visits >= 2)
        self.loop.stop()
        self.go()
        whole = int(self.world.t - 5000.)
        self.assertGreater(whole, 60)
        for start in range(1, whole, max(1, whole // 45)):
            (self.folder / "state.json").unlink(missing_ok=True)
            port, loop = self.begin([(start, 10.)])
            with self.subTest(start=start):
                self.go(lambda: loop.meter.visits >= 2)
                loop.stop()
                self.go()
                self.fine()
                self.assertEqual((5, "done", [1, 5]), (self.world.tier, loop.phase, self.world.switched), "先读再调，不会多调")
                self.assertGreaterEqual(loop.meter.kills, 3, "正好在倒下那一刻切走的，会少数一只")
                self.assertTrue(all(hand.opened is False for hand in self.world.hands_up))

    def test_really_waiting_for_him(self):
        """只有真停着等他、问着他的时候，走开多久都行。叫了停的、点过继续的，等他切回来只等 3 分钟；收尾时问的那一句照旧不催。"""
        _, loop = self.begin()
        for phase, hold, quits, cleaning, still in (("paused", True, 0, "", True), ("paused", True, 1, "", False), ("paused", False, 0, "", False), ("ask", False, 0, "", True),
                                                    ("ask", False, 1, "", False), ("ask", False, 1, "收", True), ("fight", False, 0, "", False)):
            loop.phase, loop._hold, loop._held_at, loop._quit, loop._cleaning = phase, hold, 0, quits, cleaning
            with self.subTest(phase, hold=hold, quits=quits, cleaning=cleaning):
                self.assertIs(still, loop.still)

    def test_gone_right_after_the_last_one_fell(self):
        """打够了、正四处找漏的，他切走几秒：回来一只都没有。这一处是清完了，不是「走近了又不见了」，重生也从现在算起。"""
        port, loop = self.begin()
        self.go(lambda: loop.meter.kills >= 2 or loop.meter.visits >= 1)
        self.assertEqual(0, loop.meter.visits, "这一回要正好停在打完、还没收场的时候")
        self.world.trips = [(self.world.t - 5000. + .5, 7.)]
        with patch.object(loop, "_skip", side_effect=AssertionError("打完了还说没打成")):
            self.go(lambda: loop.meter.visits >= 1)
        self.assertEqual(1, loop.meter.visits)
        self.fine()

    def test_the_first_look_after_he_is_back_is_not_a_blow(self):
        """回来以后先前看到的全不算：重新看清够久，才挥下一刀。"""
        port, loop = self.begin()
        self.go(lambda: self.world.fought)
        left = self.world.t - 5000. + .3
        self.world.trips = [(left, 12.)]
        after = lambda: [t - 5000. - left for t, _ in self.world.fought if t - 5000. >= left]
        self.go(after)
        self.assertGreaterEqual(after()[0], 12. + 2., "开打以前要连着看清两秒，走开以前那一眼不算数")
        self.assertGreaterEqual(len(self.world.hands_up), 2, "先前那只快手作废，回来拿的是新的")
        self.fine()

    def test_a_hundred_seconds_away_is_not_time_spent(self):
        """离开一百秒：不当成「看不清楚眼前的情况」放弃这一处，也不算进刷了多久、一圈多久。"""
        used = []
        for long in (0., 100.):
            (self.folder / "state.json").unlink(missing_ok=True)
            port, loop = self.begin((), World(n=1))
            self.go(lambda: self.world.fought)
            self.world.trips = [(self.world.t - 5000. + .2, long)]
            self.go(lambda: loop.meter.visits >= 1)
            used.append(loop.meter.seconds)
            self.fine()
            self.assertNotIn("看不清", self.said())
            self.assertNotIn("跳过", self.said())
        self.assertLess(used[1] - used[0], 40., "多的只是重新看清、重新走近那一会儿")

    def test_something_keeps_stealing_the_front(self):
        """有的程序老是跑到前面来：一件事从头做五回就收手，说清楚，不会没完没了。"""
        port, loop = self.begin([(5. + 6. * n, 3.) for n in range(400)])
        result = port._run("read_tier")
        self.assertEqual((False, hunt_hands.STOLEN), (result.ok, result.note))
        self.assertLess(self.world.t, 5000. + 120.)
        self.assertEqual([], self.world.leaks)

    def test_pages_are_closed_before_it_starts_over(self):
        """看编队看到一半切走：先回到大世界，再从头做。读等级、调等级自己会从那一页接着走，不用先关。"""
        for name, args, went in (("home", {}, 2), ("read_tier", {}, 0)):
            port, loop = self.begin([(.2, 5.)])
            with patch.object(hunt_hands, "GLARE_TURNS", ()):
                result = port._run(name, **args)
            with self.subTest(name):
                self.assertTrue(result.ok, result.note)
                self.assertEqual(went, len(self.world.went))

    def test_waits_until_he_lets_go_of_alt(self):
        """切回来的那一下，Alt 常常还按着：等他松开再接着做。一直不松的，等十秒就不等了，后面那一下自己会再拦。"""
        for held, waits in ((2., 2.), (99., hunt_hands.HELD_S)):
            port, _ = self.begin()
            until = self.world.t + held
            with self.subTest(held), patch.object(hunt_hands, "his_keys", lambda: self.world.t < until):
                began = self.world.t
                port._front_again()
                self.assertAlmostEqual(waits, self.world.t - began, delta=.6)

    def test_reading_the_team_page_is_not_used_up(self):
        """看编队看到一半切走：抛出去等他，那一回不算看过，回来还能再看。"""
        from src.kibo.growth import read
        port, _ = self.begin()
        self.owned, self.facts, port.picks, self.world.mounted = (OwnedCharacter(id=1, name="甲", level=30),), object(), 2, False
        with patch.object(read, "_local", lambda: NS(data=object())), patch.object(hunt_hands.work, "go", side_effect=work.Away(work.AWAY)), self.assertRaises(work.Away):
            port._pick()
        self.assertEqual(2, port.picks)

    def test_the_hand_that_was_taken_away_is_not_a_reason_to_stop(self):
        """跑开、走近的半路快手作废：抛 Away 等他，不填成「要停下来等人」「手用不了」。"""
        port, loop = self.begin()
        self.go(lambda: self.world.fought)
        port.quick.away = True
        for step in (port._close_up, port._retreat):
            with self.subTest(step.__name__), self.assertRaises(work.Away):
                step()

    def test_paused_or_stopped_while_he_was_away(self):
        """走开的时候按了暂停、点了停止：回来不再接着做那一件，由流程去停。"""
        for how in ("pause", "stop"):
            port, loop = self.begin([(2., 5.)])
            loop.phase = "read"
            self.world.on_tick = lambda: self.world.t > 5004. and (setattr(self.task, "paused", True) if how == "pause" else loop._quit or loop.stop())
            with self.subTest(how):
                result = port._run("read_tier")
                self.assertEqual((False, "你按了暂停"), (result.ok, result.note))
            self.task.paused = False

    def test_stopping_while_he_is_away_still_puts_the_tier_back(self):
        """收尾做到一半他又切走：叫过停了也接着做完，不然等级没人调回去。"""
        port, loop = self.begin()
        self.go(lambda: self.world.fought)
        loop.stop()
        self.go(lambda: loop.phase == "clean")
        self.world.trips = [(self.world.t - 5000. + n, 6.) for n in (4., 20.)]
        self.go()
        self.assertEqual((5, "done", [1, 5]), (self.world.tier, loop.phase, self.world.switched))
        self.fine()

    def test_three_minutes_away(self):
        """满三分钟整趟停：写明缘故、等级没调回哪一档，下次还记得。"""
        port, loop = self.begin()
        self.go(lambda: self.world.fought)
        self.world.trips = [(self.world.t - 5000. + .2, 900.)]
        self.go()
        self.assertEqual(("done", 1), (loop.phase, self.world.tier))
        self.assertIn("你切出去满 3 分钟了", loop.message)
        self.assertIn(f"世界等级没调回「{TIERS[4]}」", loop.message)
        self.assertIn("xysg", json.loads((self.folder / "state.json").read_text(encoding="utf-8"))["ledger"]["restore"])
        self.assertEqual([], self.world.leaks)

    def test_while_it_asks_him_nothing_waits_and_nothing_is_pressed(self):
        """问着他的时候走开多久都行：不看画面、不按键、那一问一直挂着。回来答了接着做。"""
        port, loop = self.begin((), World(n=1))
        self.world.answers = {"yours": None}
        self.go(lambda: self.world.fought)
        self.world.put("xysg:0", at=(-50., 6.))
        self.go(lambda: loop.question is not None)
        self.world.trips, asked, waited = [(self.world.t - 5000., 600.)], self.world.t, self.task._refresh_paused
        self.assertIsNone(port.peek())
        self.go(lambda: self.world.t > asked + 580.)
        self.assertEqual(("yours", waited, True), (loop.question.key, self.task._refresh_paused, self.task.enabled))
        self.assertEqual([], self.world.leaks)
        self.world.answers = {"yours": "先不管它"}
        self.go(lambda: loop.question is None)
        self.assertEqual("", loop.trouble)

    def test_minimised_is_not_his_pause(self):
        """最小化的时候框架停掉整个软件：不当成他按了暂停。他自己按的照旧算。"""
        self.begin()
        self.task.executor.paused = True
        self.assertTrue(hunt_hands._paused(self.task))
        self.assertFalse(hunt_hands._away(self.task))
        self.task._frame_paused = 1.
        self.assertFalse(hunt_hands._paused(self.task))
        self.assertTrue(hunt_hands._away(self.task))
        self.task.paused = True
        self.assertTrue(hunt_hands._paused(self.task))
        self.task.paused, self.task._child = False, object()
        self.assertTrue(hunt_hands._paused(self.task), "后台桌面照旧")

    def test_a_dropped_line_is_his_to_fix(self):
        port, loop = self.begin()
        result = port._run("reconnect")
        self.assertFalse(result.ok)
        self.assertIn("请重新进到大世界", loop._gone)

    def test_stuck_on_a_page_says_which(self):
        """走不回大世界：停下来说停在哪一页、请他做什么。那条自己走回去的路，在他的桌面上没有。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.begin()
        self.task._restore_game = Mock(side_effect=AssertionError("那是后台的路"))
        with patch.object(KiboRouteTask, "_parked", lambda task, frame: "停在设置里。请关掉它"), self.assertRaisesRegex(Halted, "请关掉它"):
            self.port.hands.open()

    # ---- 抓 ----

    def catching(self, *ends):
        """一回一个 (Outcome, 半路切走多久)。切走从瞄准的第五秒开始。"""
        from src.tasks import capture_hands
        self.begin((), World(n=1), special="capture", ticket="凭证", raise_first=False)
        self.world.answers = dict(SAID, yours="先不管它", page="弄好了")
        self.go(lambda: self.world.fought)
        self.port.purse, special, given = NS(offer=NS(listed=()), over=Mock(), off=lambda: ""), self.world.put("xysg:0", at=(-50., 6.)), []

        def start(quick, bank, purse, target, **more):
            end, away = ends[min(len(given), len(ends) - 1)]
            given.append(self.world.t)
            for mob in self.world.living():
                mob.bar = False
            if away:
                self.world.trips = [(self.world.t - 5000. + 5., away)]
            self.world.advance(6. if away else 10.)
            special.hp = 0. if end.how in ("caught", "gone") else special.hp
            return end
        self.enterContext(patch.object(capture_hands, "ready", lambda hands, cards: (hands._mind(), (hands, None))[1]))
        self.enterContext(patch.object(capture_hands, "start", start))
        self.go()
        self.assertEqual(([], 0, ""), (self.world.leaks, self.task.pauses, self.loop.trouble))
        return given

    def left(self, why=work.AWAY + "。", **more):
        from src.tasks.capture_hands import Outcome
        return Outcome("left", why, **dict(back=False, stuck="游戏可能还停在星结界面里，是的话请按一下 G 退出来，在那里别点左键。") | more)

    def test_switching_away_while_aiming_costs_nothing(self):
        """瞄着、卡没投就切走：回来自己退出星结界面，走回去重来，不算一回，也不问他。"""
        from src.tasks.capture_hands import Outcome
        given = self.catching((self.left(), 8.), (Outcome("caught", "星结成功。", 1), 0.))
        self.assertEqual((2, 1), (len(given), self.loop.run["caught"] if self.loop.run else 1))
        self.assertTrue(self.world.went)
        self.assertNotIn("page", self.world.asked)
        self.assertIn("抓到了一只", self.said())

    def test_three_times_is_free_and_then_it_is_his(self):
        given = self.catching((self.left(), 8.))
        self.assertEqual(4, len(given), "白送三回，第四回照平常算：交给他")
        self.assertIn("yours", self.world.asked)

    def test_a_card_in_the_air_is_counted_and_he_is_asked(self):
        """卡已经飞出去才切走：记用掉一张，停下问他，绝不自己补投。"""
        given = self.catching((self.left(work.AWAY + "。刚投出去一张，还没看到结果，请你看一眼。", thrown=1, stirred=True, unsure=True), 8.))
        self.assertEqual(1, len(given))
        self.assertEqual("page", self.world.asked[-2] if self.world.asked[-1] == "yours" else self.world.asked[-1])
        self.assertRegex(self.said(), "用掉 1 张卡|请你看一眼")

    def test_cards_used_before_he_left_are_counted(self):
        """前一张没抓住、瞄第二张时切走，一直没回来：先把账交回去，再停。"""
        from src.kibo.hunt_loop import HuntLoop
        booked, real = [], HuntLoop._book
        with patch.object(HuntLoop, "_book", lambda loop, s, end: (booked.append(end["thrown"]), real(loop, s, end))):
            self.catching((self.left("没抓住，它还在。" + work.AWAY + "。", thrown=1, stirred=True), 900.))
        self.assertEqual([1], booked)
        self.assertIn("你切出去满 3 分钟了", self.loop.message)

    def test_after_he_was_away_the_place_stays_shut(self):
        """切走过的，不能当成没碰过它：他点回画面的那一下，就可能投出去一张。"""
        s = dict(clean=True, own=True, used=0, stirred=False, others=False, touched=True)
        self.begin()
        with patch.object(self.loop, "_untouch") as untouch, patch.object(self.loop, "_save"):
            end = dict(thrown=0, stirred=False, others=0, alone=False, how="left", why="", back=True)
            self.loop._book(dict(s), end | {"away": True})
            untouch.assert_not_called()
            self.loop._book(dict(s), end)
            untouch.assert_called_once()

    def test_the_intro_page_is_never_clicked_blindly(self):
        """停在新奇波的介绍页上的不自己去关：点空白也是左键，页面要是刚好关了，那一下就是投卡。照旧请他关。"""
        self.begin()
        end = self.left(page=True)
        self.assertEqual((end, False, False), self.port._home_again(end))
        self.assertEqual([], self.world.went)


if __name__ == "__main__":
    unittest.main()
