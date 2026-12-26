"""反复打一种奇波的眼睛和手（src/tasks/hunt_hands.py）。地形、奇波、档位都是编的；流程、打的循环、落地、端口都是真的代码。不碰游戏。"""
import json
import math
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException

from src.kibo import capture_plan, catch_skips, consent, hunt_plan
from src.kibo.battle import play
from src.kibo.channel import tier, work
from src.kibo.channel.work import Halted
from src.kibo.exact_ground import ExactGround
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
        return frame.get("icon", False)

    def written(self, t, clue):
        super().written(t, clue)
        self.clue = None                                    # 画面是假的，没有图好存

    def far(self, frame, t):
        if frame.get("marker"):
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
        self.home = at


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
        self.due, self.respawn, self.tier, self.levels = {}, respawn, tier, (1, 2, 3, 4, 5)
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
            for key in [key for key, at in self.due.items() if self.t >= at]:
                del self.due[key]
                self.mobs[key] = [Mob(at[:2]) for at in next(s for s in self.plan.spots if s.key == key).stands]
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
        if not any(o.hp > 0 and o.name == NAME for o in self.mobs[key]):
            self.due[key] = self.t + self.respawn

    # ---- 定位、标记 ----

    def state(self):
        x, y = self.data.pixel(*self.at)
        return NS(located=True, fix=True, region="xysg", x=x, y=y, m_per_px=self.data.scale, mounted=self.mounted, heading=self.arrow())

    def arrow(self):
        """小地图箭头：半秒以前人脸朝哪边，不是镜头朝哪边。"""
        return next(face for t, face in reversed(self.faces) if t <= self.t - .5 or t == 0.)

    def marks(self, region=None):
        return [dict(mark) for mark in self.marks_.values()]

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
    make = Task

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "frames").mkdir()
        self.enterContext(patch("src.kibo.hunt_loop.os.fsync"))         # 存检查点要等硬盘，用例里不用等
        self.enterContext(patch.object(hunt_hands, "STATE", self.folder / "state.json"))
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
                             hands=self.hands, wings=lambda: self.wings, senses=Senses(world), marks=world, clock=world.clock)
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
        port, loop = self.begin(World(n=3, gap=45.))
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
                self.assertEqual(2, loop.meter.kills)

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
            world = World(n=3, gap=45.)
            world.after_ride = (1, 2, 3)
            port, loop = self.begin(world, who=who)
            self.go(lambda: loop.meter.visits >= 3)
            with self.subTest(who=who):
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


class CaptureTests(Bench):
    """单子上写了自己抓、带着凭证：停手、脱战、走回它旁边，把它交给 capture_hands，再照结果接着办。"""

    def capture(self, *ends):
        """capture_hands.start 换成假的，一回给一个结果。抓到、跑掉了，假世界里的它也没了。"""
        from src.tasks import capture_hands
        self.given, ends = [], iter(ends)
        self.go(lambda: self.world.fought)
        self.port.purse, special = NS(offer=NS(listed=()), over=Mock()), self.world.put("xysg:0", at=(-50., 6.))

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
            self.assertEqual({"at", "arrow", "aim", "spots"}, set(row["post"]))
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
        goal = self.world.plan.spots[0].where

        def short(region, point, label, direct):                # 飞到了十米外，还要自己挪过去
            self.world.at, self.world.z, self.world.yaw = (goal[0] - 10., goal[1]), 25., 180.
            return True, "已到达"
        port.fly, port._fits = short, lambda here, stands: False
        self.assertTrue(port._go(place=goal, spot="xysg:0").ok)
        self.assertLess(dist(self.world.landed[0][0], goal), 4.)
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
        near, far = (x - 40., z), (x - 47., z)
        self.assertTrue(port._strolls(near, spot.stands))
        self.assertFalse(port._strolls(far, spot.stands))
        port.land = replace(port.land, others=((x - 20., z + 5., {"别的"}),))
        self.assertFalse(port._strolls(near, spot.stands), "半路要从它身边过")
        self.assertTrue(port._strolls((x - 28., z), spot.stands), "三十米以内的，和以前一样走过去")
        port.land = replace(port.land, others=((x - 20., z + 13., {"别的"}), (x + 20., z, {"别的"})))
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
        port.fight = NS(heads=NS(pan=0., led_at=-math.inf), strode=lambda: walked[0])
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
            self.task._run_summary.stop("已按发现特殊奇波后的设置停止补飞")
        port.fly = fly
        got = port._run("go", place=self.world.plan.spots[0].where, spot="xysg:0")
        self.assertEqual((False, None), (got.ok, port.fatal))
        self.assertIsNone(self.task._run_summary.cancelled, "这个记号留着，以后松开前进时就不会取消自动往前跑")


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
        """流程自己停下等人（血量低、有窗口不敢点）：任务也跟着暂停，界面上现成的「继续」就能接着来。"""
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
        self.assertIn("日服现在只能跑图", self.run_it(world))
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
            self.task._run_summary.stop("已按发现特殊奇波后的设置停止补飞")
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
        self.assertEqual([], world.flown)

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
        self.assertEqual({**{name: value for name, value in old.items() if name not in ("kinds", "sites")}, "ticket": "", "raise_first": True, "who": 0},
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
                              ("src.kibo.no_go.zones", lambda region, scale: self.zones), ("src.kibo.no_go.walled_off", lambda *a: False),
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
            self.assertTrue(12. <= min(dist(spot.land, at) for at in spot.stands) <= 25.)
        self.assertEqual("xysg:0", plan.spots[0].key, "从离得近的一处开始")

    def test_keeps_out_of_boss_and_forbidden_ground(self):
        pixel = self.world.data.pixel
        self.bosses = [pixel(-50., 0.)]
        self.zones = [NS(contains=lambda p: self.world.data.world(*p)[0] > 60.)]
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
        self.bosses, self.zones = [data.pixel(-50., 0.)], [NS(contains=lambda p: data.world(*p)[0] > 60.)]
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
        self.bosses, self.zones = [data.pixel(-50., 0.)], [NS(contains=lambda p: data.world(*p)[0] > 60.)]
        where, wide = hunt_hands.no_landing(self.task, "xysg", data), hunt_hands.no_landing(self.task, "xysg", data, 10.)
        edge = -50. + DEFAULT_M
        self.assertEqual(("", ""), (where(edge + 5., 0.), wide(edge + 11., 0.)))
        for said, word in ((where(edge - 1., 0.), "首领"), (wide(edge + 5., 0.), "首领"), (where(61., 0.), "城里")):
            self.assertRegex(said, f"{word}.*。$")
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
                                      (None, {}, (2, 1)), (59, {}, (2, 1)), (99, dict(low=1), (2, 1))):       # 不知道队伍几级、比队伍高、用户自己选了档位的，都不只为多出几只就调高
                with patch("src.tasks.hunt_hands.team_level", lambda: level):
                    plan, _ = self.plan(lines, **more)
                    self.assertEqual(want, (len(plan.spots), plan.want.tier), (level, more))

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
        service = NS(clock=lambda: 100., special_kibo_at=95.)       # 没有锁可拿
        with patch("src.kibo.map_service.MapService.instance", return_value=service), \
                patch("src.kibo.map_service.MapService.running", side_effect=AssertionError("它要等锁")):
            ask = hunt_hands._told()
            self.assertIs(True, ask())
            service.special_kibo_at = 0.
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
        """开刷之前就标着的是每天刷出来的，路过又看到也不改。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        for known, want in ((set(), "hunt"), ({"甲"}, "apmap_notice")):
            task = NS(book=NS(add=Mock(return_value=None)), config={}, frame=None, hunt=NS(port=NS(known=known)), _run_summary=None, _route_locator=None)
            mark = dict(id="甲", x=1., y=1., last=100., precise_hits=3)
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
        self.port.purse, special, given = NS(offer=NS(listed=()), over=Mock()), self.world.put("xysg:0", at=(-50., 6.)), []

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
