"""捡宝箱：停到上空看有没有、落到旁边、认清了字才按 F，一处一处去、记账、什么时候停。用会动的小世界和假的眼睛试，不碰游戏。"""
import math
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from ok.task.TaskExecutor import TaskExecutor

from src.kibo import chest_book, chest_pick, consent, egg_pick, look_down, side_way
from src.kibo.battle import play
from src.kibo.channel import work
from src.kibo.chest_book import FAILED, MAYBE, MIMIC, MIMIC_ONLY, NONE, OPENED, SEEN, SURE, UNSURE, Spot
from src.kibo.records import BEIJING
from src.kibo.run_summary import FOUND, BackfillEnd, RunSummary
from src.kibo import chest_look
from src.tasks import KiboRouteTask as module, chest_hands
from src.tasks.chest_hands import LATE, PAID, PRESSED, UNREAD, ChestHands
from src.tasks.KiboRouteTask import KiboRouteTask, _EggHands
from tests import test_egg_pick
from tests.test_egg_pick import SCALE, TOP
from tests.test_side_way import Cave

BOX = "宝箱"
SPOT = Spot(100905, 1009, "xysg", 1000., 1000., TOP, SURE, "", True)
FEET = (1000. + 1.4 / SCALE, 1000., TOP),
Ring = lambda u, v, wide: NS(u=u, v=v, wide=wide, score=.9)


class Covered(tuple):
    """翅膀正好盖在宝箱那一块上。"""


class Eyes:
    """眼睛的接口照 docs/spec/chests.md：光圈多宽算得出箱子在下面几米，找不到、找得到对不上的分得开。"""
    WIDE = 1.7

    @staticmethod
    def rings(frame):
        return frame

    def depth(self, ring):
        deep = look_down.FOCAL * self.WIDE / ring.wide
        return math.sin(look_down.PITCH) * (deep - look_down.BEHIND_M) + math.cos(look_down.PITCH) * ring.v / look_down.FOCAL * deep

    def judge(self, rings, dx, dz, below, sigma, fresh=False):
        if isinstance(rings, Covered):
            return "没看清", None
        for ring in rings:
            right, ahead = look_down.offset(ring.u, ring.v, self.depth(ring))
            if math.hypot(right - dx, ahead - dz) <= 4.:
                return "有", ring
        return ("没看清" if rings or sigma >= 4. else "没有"), None

    @staticmethod
    def clear(u, v):
        return True

    @staticmethod
    def named(rows):
        first = rows[0] if rows else ""
        return "" if not first else "box" if first == BOX else "other"

    loot = staticmethod(chest_look.loot)

    @staticmethod
    def costs(rows):
        return any("消耗" in row or "原初之流" in row for row in rows)


class World(test_egg_pick.World):
    """箱子在石头顶上，石头半径 3 米。飞和定位的毛病和捡蛋那个小世界一样；没有图标，只看得见光圈。"""
    REACH, HIGHEST = 2.2, 99.

    def __init__(self, seed=1, chest=True, rows=(BOX, "灌木"), **more):
        super().__init__(seed, rows=rows)
        self.behind = self.r.uniform(3.5, 4.3)
        self.chest, self.appears, self.sure, self.log = chest, 0., 1.5, []
        self.skies, self.kibo, self.enemy, self.outdoors, self.text = [True], True, False, True, []
        self.answers, self.minded, self.beside_it = {}, 0, False
        self.fresh, self.dark = True, False                     # 位置是不是这一眼认出来的；黑屏、弹出页面
        self.body = self.real_body = 0.                         # 身子比镜头往右转了多少度：手算的、真的
        self.roof, self.seen, self.winged = math.inf, False, True
        self.hit, self.lying, self.gains, self.bars = None, (), lambda since: (), lambda since: False         # 几时按的 F；左边本来就有的；按完冒什么、有没有血条
        for name, value in more.items():
            setattr(self, name, value)

    def turn(self, degrees):
        super().turn(degrees)
        self.body, self.real_body = chest_hands.swing(self.body, turned=degrees), chest_hands.swing(self.real_body, turned=degrees)

    def forward(self, seconds):
        super().forward(seconds)
        self.body, self.real_body = chest_hands.swing(self.body, pushed=seconds), chest_hands.swing(self.real_body, pushed=seconds * self.r.uniform(.85, 1.15))

    def covered(self):
        """照 2026-12-24 的照片：蝴蝶正面左右 45 度、背后左右 12 度看得见身子下面，别的方向翅膀正好盖着。"""
        return self.winged and self.riding and self.down and 12 < abs(self.real_body) < 135

    def rings(self):
        if self.covered():
            return Covered()
        if not self.chest or self.t < self.appears or not self.riding or not self.down:
            return ()
        a = math.radians(self.yaw_true)
        east, south = (1000 - self.x) * SCALE, (1000 - self.y) * SCALE
        ahead, right, below = east * math.sin(a) - south * math.cos(a), east * math.cos(a) + south * math.sin(a), self.z - TOP
        with patch.object(look_down, "BEHIND_M", self.behind):
            u, v = look_down.project(right, ahead, below)
        wide = look_down.FOCAL * Eyes.WIDE / (self.behind + below * math.sin(look_down.PITCH) + ahead * math.cos(look_down.PITCH))
        return (Ring(u, v, wide * self.r.uniform(.97, 1.03)),) if abs(u) < .85 and abs(v) < .46 else ()

    def offers(self):
        if self.riding or not self.chest or self.gap() > self.REACH or abs(self.z - TOP) > 1.5:
            return []
        way = math.degrees(math.atan2(1000 - self.x, self.y - 1000))
        return [] if abs((way - self.facing + 180) % 360 - 180) > 110 else list(self.rows)

    def face(self, way):
        assert not self.riding
        self.t, self.steps, self.facing = self.t + .1, self.steps + 1, (self.yaw_true + way) % 360
        a, far = math.radians(self.facing), self.r.uniform(.2, .5) / SCALE
        x, y = self.x + far * math.sin(a), self.y - far * math.cos(a)
        if .8 < math.dist((x, y), (1000, 1000)) * SCALE < 2.9:              # 箱子挡着，石头边上不掉下去
            self.x, self.y = x, y

    def now(self):
        return self.t

    def sigma(self):
        return self.sure

    def settle(self, height):
        self.WRONG, self.dived, self.sure = height - self.z, 0., 1.5
        self.log.append("改账")

    def level(self):
        self.down = False
        self.log.append("放平")

    def quiet(self):
        self.t += 2.
        return self.skies.pop(0) if len(self.skies) > 1 else self.skies[0]

    def kibo_in(self):
        return self.kibo

    def foes(self):
        return self.enemy

    def world(self):
        return self.outdoors

    def here(self):
        return self.beside_it

    def in_world(self):
        return not self.dark

    def words(self):
        return list(self.text)

    def loot(self):
        return tuple(self.gains(self.t - self.hit) if self.hit is not None else self.lying)

    def bitten(self):
        return self.hit is not None and self.bars(self.t - self.hit)

    def mind(self):
        self.minded += 1

    def press(self, key, same=None):
        if same is not None and not same(self.offers()):
            return LATE
        self.pressed.append(key if key != "f" else self.offers()[0])
        self.hit = self.t if self.pressed[-1] == BOX and self.hit is None else self.hit
        answer = self.answers.get(len(self.pressed), PRESSED)
        if callable(answer):
            answer = answer() or PRESSED
        return answer


def visit(world, eyes=None, spot=SPOT, feet=FEET, ways=(90.,)):
    return chest_hands.visit(world, eyes or Eyes(), spot, feet, ways, SCALE)


class VisitCase(unittest.TestCase):
    def setUp(self):
        self.results = []
        self.enterContext(patch.object(chest_hands, "result", lambda port, eyes, spot, had, seen: self.results.append(had) or OPENED))

    def miss(self, world, **more):
        with self.assertRaises(chest_hands.Miss) as got:
            visit(world, **more)
        return got.exception

    def untouched(self, world, why="", state=UNSURE, riding=None, **more):
        miss = self.miss(world, **more)
        self.assertIn(why, str(miss))
        self.assertEqual(state, miss.state)
        self.assertEqual([], world.pressed)
        if riding is not None:
            self.assertIs(riding, world.riding)
        return miss


class LookTests(VisitCase):
    def test_lands_beside_it_from_any_side_and_presses_once(self):
        """落在箱子旁边，不是落在它头上；认清了那四个字才按，只按一下。"""
        missed = onto = 0
        for seed in range(240):
            world = World(seed)
            try:
                self.assertEqual(OPENED, visit(world), seed)
            except egg_pick.Miss as miss:
                missed += 1
                self.assertEqual([], world.pressed, (seed, str(miss)))
                continue
            self.assertEqual([BOX], world.pressed)
            onto += world.gap() < .5
        self.assertLessEqual(missed, 12)
        self.assertLessEqual(onto, 12, "落在箱子头上的只能是个别")

    def test_an_empty_place_is_seen_twice_over_before_it_is_called_empty(self):
        for seed in range(30):
            world = World(seed, chest=False)
            self.assertEqual(NONE, visit(world), seed)
            self.assertTrue(world.riding, "没有就不下去")
            self.assertEqual([], world.pressed)

    def test_never_called_empty_on_half_a_look(self):
        """只看清一个方向、被压着、高度不可信、等了不到 3 秒：都只能说没看清。"""
        eyes = Eyes()
        eyes.clear = lambda u, v: False
        self.untouched(World(3, chest=False), eyes=eyes, riding=True)
        self.untouched(World(3, chest=False, sigma=lambda: 5.), riding=True)
        self.untouched(World(3, chest=False, height=lambda: None), riding=True)
        eyes = Eyes()
        eyes.judge = lambda *a: ("没有", None)
        self.untouched(World(3, chest=False, sigma=lambda: 5.), eyes=eyes, riding=True)
        world, eyes, looks = World(3, chest=False), Eyes(), []
        eyes.judge = lambda *a: ("没有" if looks.append(1) or len(looks) % 3 else "没看清", None)
        self.untouched(world, eyes=eyes, riding=True)
        world = World(3)
        look, world.look_down = world.look_down, lambda: (look(), setattr(world, "appears", world.t + 3.))
        self.assertEqual(OPENED, visit(world), "飞着时东西出现有延迟：等满 3 秒再下结论")

    def test_faces_the_mount_before_looking(self):
        """停着转镜头，坐骑不跟着转。先转到它正面再看：不管怎么飞来的，头一面就看得见，不用一面一面试。"""
        slow = 0
        for seed in range(40):
            world, looks = World(seed, chest=False), []
            rings, world.rings = world.rings, lambda: looks.append((world.covered(), world.body)) or rings()
            self.assertEqual(NONE, visit(world), seed)
            self.assertFalse(looks[0][0], seed)
            slow += len({body for _, body in looks}) > 2
        self.assertLessEqual(slow, 2, "看两面就够")

    def test_under_a_wing_it_keeps_turning(self):
        """盖着的方向不算数，换一面接着看：看清两个方向就够，四面里只有一个方向看得清也算；箱子在哪一面露出来都认得。"""
        def seen(sides, seed=3, chest=False):
            """离正面多少度的那几面看得见下面。"""
            world, eyes = World(seed, chest=chest, winged=False), Eyes()
            judge, looked = eyes.judge, []

            def side():
                return min(chest_hands.ASIDE, key=lambda aside: abs((world.body - 180 - aside + 180) % 360 - 180))
            eyes.judge = lambda *a: judge(*a) if looked.append(side()) or side() in sides else ("没看清", None)
            return visit(world, eyes), len(set(looked))
        self.assertEqual((NONE, 2), seen({0, 30}))
        self.assertEqual((NONE, 4), seen({30, 180}))
        for side in chest_hands.ASIDE:
            self.assertEqual((NONE, 4), seen({side}), side)
        for seed in range(10):
            for hidden in chest_hands.ASIDE[1:]:
                self.assertEqual(OPENED, seen({*chest_hands.ASIDE} - {hidden}, seed, True)[0], (seed, hidden))

    def test_seen_once_and_then_gone_is_not_empty(self):
        """先看到光圈，后来几面都空着：两眼不一样，不许说今天没有。"""
        world = World(3, chest=False)
        real, first = world.rings, iter([(Ring(0., .24, .11),)])
        world.rings = lambda: next(first, None) or real()
        self.untouched(world, chest_hands.FLICKER, riding=True)

    def test_the_eyes_are_told_whether_the_place_was_just_recognised(self):
        """记着的位置会偏，不许拿来嫌光圈离得远。"""
        for fresh in (True, False):
            world, eyes, told = World(3, fresh=fresh), Eyes(), []
            judge = eyes.judge
            eyes.judge = lambda *a: told.append(a[5]) or judge(*a)
            visit(world, eyes)
            self.assertEqual({fresh}, set(told))

    def test_two_flashes_right_where_it_should_be_are_enough(self):
        """光圈一闪一闪的、一面只看得见一眼：就在该在的地方 1 米以内的，几面加起来两眼就算，中间夹着「没有」也不清零。偏得远的照旧要连着两眼。"""
        def flashing(off, seed=3):
            world, looks = World(seed, chest=False), []

            def rings():
                looks.append(world.t)
                if world.t < looks[0] + 3.2 or sum(at >= looks[0] + 3.2 for at in looks) % 4 != 2:         # 头 3 秒看不见，后来四眼里看得见一眼
                    return ()
                at, yaw = world.where(), world.yaw_true
                dx, dz = chest_hands._turned((1000 - at[0]) * SCALE, (at[1] - 1000) * SCALE, yaw)
                return Ring(*look_down.project(dx + off, dz, below := world.z - TOP), look_down.FOCAL * Eyes.WIDE / (
                    look_down.BEHIND_M + below * math.sin(look_down.PITCH) + dz * math.cos(look_down.PITCH))),
            world.rings, world.yaw, world.height = rings, lambda: world.yaw_true, lambda: world.z
            egg_pick._over(world, (1000., 1000.), TOP, SCALE)
            return chest_hands._see(world, Eyes(), SPOT, SCALE)
        for seed in range(6):
            self.assertIsNotNone(flashing(.4, seed))
        with self.assertRaisesRegex(chest_hands.Miss, chest_hands.FLICKER):
            flashing(1.8)

    def test_unclear_is_looked_at_once_more_from_another_height(self):
        """没看清、闪了一眼就没了的，不传送走一圈：就地升降 4 米、挪 2 米，低头看正面和背后两面。还不行才算没看清，不再来。"""
        def looking(seed, second, **more):
            """第一回四面都看不清，挪过以后 second(眼睛, 参数) 说了算。"""
            world, eyes = World(seed, winged=False, **more), Eyes()
            judge, high, sides = eyes.judge, [], []
            level, moved = world.level, []
            world.level = lambda: moved.append((world.z - TOP, world.x, world.y)) or level()

            def says(*a):
                if moved:
                    high.append((world.z - TOP, math.dist((world.x, world.y), moved[0][1:]) * SCALE))
                    sides.append(round((world.body - 180) % 360 / 180) % 2)
                    return second(judge, a)
                return "没看清", None
            eyes.judge = says
            return world, eyes, high, sides, moved
        for seed in range(12):
            world, eyes, high, sides, moved = looking(seed, lambda judge, a: ("没看清", None), chest=False)
            miss = self.untouched(world, chest_hands.UNCLEAR, eyes=eyes, riding=True)
            self.assertFalse(miss.again, "不传送走再来")
            self.assertEqual(1, len(moved), "只挪一回")
            self.assertEqual({0, 1}, set(sides), "正面、背后两面")
            self.assertTrue(2.5 < abs(high[0][0] - moved[0][0]) < 5.5, (seed, high[0], moved))
            self.assertTrue(10. < high[0][0] < 23., (seed, high[0]))
            self.assertTrue(.8 < high[0][1] < 3.5, (seed, high[0]))
        opened = 0
        for seed in range(12):
            world, eyes, *_ = looking(seed, lambda judge, a: judge(*a))
            try:
                opened += visit(world, eyes) == OPENED
            except chest_hands.Miss as miss:
                self.assertNotEqual(chest_hands.UNCLEAR, str(miss))
        self.assertGreaterEqual(opened, 10, "第二眼看见了，照常下去")
        world, eyes, *_ = looking(3, lambda judge, a: judge(*a), chest=False)
        self.assertEqual(NONE, visit(world, eyes), "第二眼看清了是空的")

    def moved(self, world, sees=lambda *a: ("没看清", None)):
        """头一回四面都看不清，就地挪的时候按了哪些升降键、几次往前，第二回 sees 说了算。返回（抛出来的, 升降, 往前, 几面）。"""
        eyes, presses, ahead, looks = Eyes(), [], [], []
        eyes.judge = lambda *a: looks.append(round(world.body)) or sees(*a) if world.log else ("没看清", None)
        lift, forward = world.lift, world.forward
        world.lift = lambda way, seconds: (presses.append(way) if world.log else None, lift(way, seconds))[1]
        world.forward = lambda seconds: (ahead.append(seconds) if world.log else None, forward(seconds))[1]
        try:
            got = visit(world, eyes)
        except chest_hands.Miss as miss:
            got = miss
        self.assertEqual([], world.pressed)
        return got, presses, len(ahead), len(set(looks))

    def test_a_height_nobody_trusts_is_measured_again_not_moved_about(self):
        """2026-12-24、25 实机（101101、100809）：到了上空高度账的误差已经有 4 米多，就地再看多少眼都不许说没有。不挪，传送走重来，误差小了才说得出。"""
        for sure in (4.2, 4., math.inf):
            miss, presses, ahead, _ = self.moved(World(3, chest=False, winged=False, sure=sure))
            self.assertEqual((chest_hands.UNCLEAR, True, [], 0), (str(miss), miss.again, presses, ahead), sure)
        miss, presses, ahead, _ = self.moved(World(3, chest=False, winged=False, sure=3.9))
        self.assertEqual((False, 1, 1), (miss.again, len(presses), ahead))

    def test_bumping_into_something_on_the_way_down_starts_over(self):
        """就地往下降碰到了树顶：高度账会改成脚下的地面，低了十几米还显得很准。不照它看第二回，传送走从头量。往上碰到的不改账，接着看。"""
        ways = set()
        for seed in range(12):
            for bump in (-1, 1):
                world = World(seed, chest=False, winged=False)
                real = world.lift
                world.lift = lambda way, seconds: real(way, seconds) or bool(world.log) and way == bump
                miss, presses, ahead, sides = self.moved(world)
                hit = presses == [bump] == [-1]
                ways.add((bump, *presses))
                self.assertEqual((chest_hands.UNCLEAR, hit), (str(miss), miss.again), (seed, bump))
                self.assertEqual((0, 0) if hit else (1, 2), (ahead, sides), (seed, bump))
        self.assertTrue({(-1, -1), (1, 1)} <= ways, "升的、降的都试到了")

    def test_it_does_not_climb_above_the_leaves(self):
        """宝箱头上十几二十米有树的（100709、102113）：再升就到树上面去了，看见空地也只能当叶子。升不得就降，降了太低就只挪 2 米。"""
        went = set()
        for seed in range(12):
            for roof in (19.8, 18.7):
                world, high = World(seed, chest=False, winged=False, roof=roof), []
                level, world.height = world.level, lambda: world.z
                world.level = lambda: (high.append(world.z - TOP), level())
                got, presses, ahead, _ = self.moved(world, lambda rings, dx, dz, below, *_: ("没有", None))
                self.assertEqual(1, ahead)
                up = high[0] + chest_hands.SHIFT_M + chest_hands.CAMERA_M <= roof
                self.assertEqual([1] if up else [-1] if high[0] - chest_hands.SHIFT_M >= chest_hands.HIGH_M - 1. else [], presses, (seed, roof, high))
                if high[0] < roof - chest_hands.CAMERA_M - .5:
                    self.assertEqual(NONE, got, (seed, roof, high, str(got)))
                went.add(tuple(presses))
        self.assertGreater(len(went), 1)

    def test_after_the_height_was_changed_unclear_still_flies_over_again(self):
        """照光圈改过账、再看又没有了：多半是账改坏了，传送走从头量才有用。"""
        world, looks = World(3, WRONG=10.), []
        real = world.rings
        world.rings = lambda: () if "改账" in world.log else real()
        self.assertTrue(self.untouched(world, chest_hands.FLICKER, riding=True).again)

    def test_leaves_below_the_camera_are_not_the_ground(self):
        self.untouched(World(3, chest=False, roof=13.), "没看清", riding=True)
        self.assertEqual(NONE, visit(World(3, chest=False, roof=40.)))

    def test_under_a_tree_it_is_not_gone_back_to(self):
        """头上有树的，每回看见的都是叶子：看清两面就走，再飞几回也一样。真看见光圈的照样下去。"""
        world, looks = World(3, chest=False, roof=13.), []
        rings, world.rings = world.rings, lambda: looks.append(round(world.body)) or rings()
        miss = self.untouched(world, chest_hands.LEAVES, riding=True)
        self.assertFalse(miss.again)
        self.assertLessEqual(len(set(looks)), 2)
        self.assertEqual(OPENED, visit(World(3, roof=4.2)))

    def test_a_black_screen_is_not_an_empty_place(self):
        """转图、弹出页面、被退出来：画面上什么都没有，不是今天没有。看到一半才黑的也一样。"""
        self.untouched(World(3, chest=False, dark=True), "没看清", riding=True)
        self.untouched(World(3, chest=False, fresh=False), "没看清", riding=True)
        world, looks = World(3, chest=False), []
        world.in_world = lambda: looks.append(1) or len(looks) < 3
        self.untouched(world, "没看清", riding=True)
        self.assertEqual(OPENED, visit(World(3, fresh=False)), "宝箱就在画面里的，位置一时认不出也算")

    def test_the_view_from_the_front_is_kept_when_it_is_called_empty(self):
        world, kept = World(3, chest=False), []
        world.still = kept.append
        self.assertEqual(NONE, visit(world))
        self.assertEqual([f"chest_{SPOT.id}_none"], kept)

    def test_too_far_to_one_side_is_not_empty(self):
        world = World(3, chest=False)
        real = world.where
        world.look_down = lambda: (setattr(world, "down", True), setattr(world, "where", lambda: (real()[0] + 8 / SCALE, real()[1])))
        self.untouched(world, riding=True)

    def test_no_picture_is_not_an_empty_place(self):
        self.untouched(World(3, chest=False, rings=lambda: None), "没有画面", riding=True)

    def test_the_golden_light_is_waited_out(self):
        """刚冒出来那一两秒是一团金白光：算有，等它变成光圈再下去。"""
        world, eyes = World(3), Eyes()
        judge, light = eyes.judge, iter([1, 1])
        eyes.judge = lambda *a: ("有", None) if next(light, None) else judge(*a)
        self.assertEqual(OPENED, visit(world, eyes))

    def test_a_wrong_height_is_put_right_by_the_ring(self):
        """推算的高度实机差过十几米：照光圈的宽窄改账，重新停到该停的高度再看。"""
        for wrong in (-15., 10., 19.):
            opened = 0
            for seed in range(20):
                world, highs = World(seed), []
                world.WRONG = wrong
                quiet, world.quiet = world.quiet, lambda: highs.append(world.z - TOP) or quiet()
                try:
                    opened += visit(world) == OPENED
                except egg_pick.Miss as miss:
                    self.assertNotEqual(NONE, getattr(miss, "state", UNSURE))
                else:
                    self.assertTrue(9. < highs[0] < 24., (wrong, seed, highs))
            self.assertGreaterEqual(opened, 16, wrong)

    def test_two_looks_that_disagree_keep_us_up(self):
        """改完账、升降过再看，光圈还说差很多：有一眼认错了。照第二眼再改就没完没了，再看一次还不对就不下去。"""
        def misread(seed, wrong, *shares):
            """每一眼看到的光圈宽了几倍，后面的都看对了。"""
            world, real, share = World(seed, WRONG=wrong), chest_hands._see, iter(shares)

            def see(port, look, *rest):
                ring, wide = real(port, look, *rest), next(share, 1.)
                return Ring(ring.u, ring.v, ring.wide * wide)
            with patch.object(chest_hands, "_see", see):
                try:
                    return visit(world)
                except egg_pick.Miss as miss:
                    self.assertEqual((True, []), (world.riding, world.pressed), (seed, str(miss)))
                    return str(miss)
        for second in (.45, 2.2):
            got = [misread(seed, 20., 1., second) for seed in range(12)]
            self.assertNotIn(OPENED, got)
            self.assertGreaterEqual(got.count(chest_hands.LOST_HEIGHT), 4)
        self.assertGreaterEqual([misread(seed, -15., 2.2) for seed in range(12)].count(OPENED), 10, "头一眼认错、后两眼对得上的，照后两眼的")

    def test_the_camera_is_level_again_before_flying_back_over(self):
        """改完账重新停上去：镜头还压在底的话，往前飞是往下扎，高度账也不记。"""
        flown = 0
        for seed in range(20):
            world, downs = World(seed, WRONG=10.), []
            settle, world.settle = world.settle, lambda height: setattr(world, "x", world.x + (0 if world.log else 4. / SCALE)) or settle(height)      # 看的时候飘开了几米
            forward, world.forward = world.forward, lambda seconds: downs.append((world.log[-1:], world.down)) or forward(seconds)
            try:
                visit(world)
            except egg_pick.Miss:
                pass
            back = [down for log, down in downs if log == ["放平"]]
            self.assertFalse(any(back), seed)
            self.assertEqual(["改账", "放平"][:len(world.log)], world.log[:2], seed)
            flown += len(back)
        self.assertTrue(flown)

    def test_a_special_one_nearby_keeps_us_up(self):
        miss = self.untouched(World(3, skies=[False]), chest_hands.SPECIAL, riding=True)
        self.assertFalse(miss.again, "这一趟不再去第二回")
        miss = self.untouched(World(3, skies=[None, None]), "特殊奇波", riding=True)
        self.assertTrue(miss.again)
        self.assertEqual(OPENED, visit(World(3, skies=[None, True])), "换个方向看清了")

    def test_nowhere_to_stand_means_staying_up(self):
        self.untouched(World(3), "落脚", riding=True, feet=())

    def test_turning_half_way_round_must_swap_front_and_back(self):
        """转半圈以后还在同一边：人比算出来的高得多，不下去。"""
        world = World(3)
        real, spun, turn = world.rings, [], world.turn
        world.turn = lambda degrees: (spun.append(1) if degrees == 180 else None, turn(degrees))

        def rings():
            return tuple(Ring(ring.u, ring.v - .25, ring.wide) for ring in real()) if spun else real()
        world.rings = rings
        self.untouched(world, "算不准", riding=True)

    def half_turn(self, sure, *looks):
        """转两回，各看到偏多少（右, 前, 深浅差几米；None 是没看见），box 在 (0.8, -1.0)、7 米高。返回下不下去。"""
        looks, one = iter(looks), NS(x=1000, y=1000, height=0.)
        port = Mock(yaw=lambda: 0., height=lambda: 7., offers=lambda: [])
        turned = []
        port.turn = turned.append

        def seen(*_):
            off = next(looks)
            if off is None:
                return None
            right, ahead = chest_hands._turned(.8, -1., sum(turned))
            return right + off[0], ahead + off[1], 7. + off[2]
        with patch.object(chest_hands, "_again", seen), patch.object(chest_hands, "_close", lambda *a: False):
            try:
                chest_hands._half_turn(port, None, one, (.8, -1.), (0., 0.), (1000, 1000), (), .5, sure)
            except chest_hands.Miss:
                return False
        return True

    def test_a_wing_does_not_overturn_a_checked_height(self):
        """102107（2026-12-24 实机）：从 17.7 米一路看着降到 6.6 米，转过去两眼假光圈，偏 (1.6, 2.0) 和 (2.0, 1.5) 米，就说高度算不准，白飞一趟。
        高度算错，差只落在一个方向上：转 180 度是前后，300 度是斜着的。没有两头对过的，一眼对不上就不下。"""
        wings = (1.6, 2., .8), (2., 1.5, -.3)
        tall = lambda much: ((0., 2. * much, 0.), (-.87 * much, .5 * much, 0.))
        for sure, looks, down in ((chest_hands.TWICE, wings, True), (True, wings, False), (False, wings, False),
                                  (chest_hands.TWICE, tall(2.), False), (chest_hands.TWICE, tall(-2.), False),
                                  (chest_hands.TWICE, (None, tall(2.)[1]), False), (chest_hands.TWICE, (None, wings[1]), True),
                                  (chest_hands.TWICE, (wings[0], tall(2.)[1]), False),
                                  (chest_hands.TWICE, (None, None), True), (True, (None, None), True), (False, (None, None), False)):
            with self.subTest(sure=sure, looks=looks):
                self.assertEqual(down, self.half_turn(sure, *looks))

    def test_how_deep_it_looks_matters_less_right_on_the_spot(self):
        """102107 头一回：转到背后就在原处，深浅差了 2.7 米，当成认错了扔掉，白飞一趟。位置差不到 1 米的才放宽，到 3 米为止。"""
        for off, down in (((-.1, .5, -2.7), True), ((.1, .5, -3.5), False), ((0., 1.3, -2.7), False)):
            with self.subTest(off=off):
                self.assertEqual(down, self.half_turn(False, off, None))

    def test_only_both_ends_of_a_straight_way_down_count_as_checked(self):
        """只看见最后一眼的、对过以后又往前挪过的，不算两头对过。"""
        said, real = [], chest_hands._half_turn
        with patch.object(chest_hands, "_half_turn", lambda *a: (said.append(a[-1]), real(*a))[1]):
            for seed in range(12):
                world = World(seed)
                moves, ring, forward, look = [], world.rings, world.forward, []
                world.forward = lambda seconds: (moves.append(world.z), forward(seconds))[1]
                world.rings = lambda: (look.append(world.z) if (got := ring()) else None, got)[1]
                try:
                    visit(world)
                except chest_hands.Miss:
                    pass
                if said and said[-1] == chest_hands.TWICE:
                    since = [z for z in look if not moves or z <= min(moves) + .01]
                    self.assertGreaterEqual(max(since) - TOP - 7., 0.)
        self.assertIn(chest_hands.TWICE, said)
        self.assertIn(True, said)
        said.clear()
        with patch.object(chest_hands, "_half_turn", lambda *a: (said.append(a[-1]), real(*a))[1]):
            for seed in range(12):
                world = World(seed)
                world.rings = lambda world=world, ring=world.rings: ring() if world.z - TOP > 8.5 else ()
                try:
                    visit(world)
                except chest_hands.Miss:
                    pass
        self.assertTrue(said)
        self.assertNotIn(chest_hands.TWICE, said, "最后几眼被翅膀盖着的，位置是照推的力气估的")

    def test_nothing_after_the_half_turn_only_counts_when_the_height_was_checked(self):
        """转过去全被翅膀盖着：降的时候高度两头对过的照下，没对过的不下。"""
        def after(sure):
            world, spun = World(3), []
            real, turn, down = world.rings, world.turn, chest_hands._down
            world.turn = lambda degrees: (spun.append(1) if degrees == 180 else None, turn(degrees))
            world.rings = lambda: () if spun else real()
            with patch.object(chest_hands, "_down", lambda *a: (*down(*a)[:3], sure)):
                return self.untouched(world, "算不准", riding=True) if not sure else visit(world)
        after(False)
        self.assertEqual(OPENED, after(True))

    def test_covered_or_misread_close_to_the_ground(self):
        """2026-12-24 实机：对得好好的，降到五米左右翅膀把箱子盖住，或者把里圈当成外圈、算成还有十二米高，改坏了账。"""
        for close in (lambda rings: (), lambda rings: tuple(Ring(r.u, r.v, r.wide * .5) for r in rings)):
            opened = 0
            for seed in range(30):
                world = World(seed)
                real = world.rings
                world.rings = lambda: close(real()) if world.z - TOP < 7. else real()
                try:
                    opened += visit(world) == OPENED
                except chest_hands.Miss:
                    self.assertTrue(world.riding or world.gap() < 4., seed)
            self.assertGreaterEqual(opened, 24)

    def test_the_camera_looks_away_from_the_way_out(self):
        """往镜头这边退，退的就是算好的那条路：下坐骑以前镜头背朝它。"""
        for way in (0., 90., 225.):
            world, at = World(3), []
            off, world.dismount = world.dismount, lambda: (at.append(world.yaw_true), off())
            visit(world, ways=(way,))
            self.assertLess(abs((at[0] - way - 180 + 180) % 360 - 180), 12)

    def test_in_reach_while_still_riding_it_just_gets_off(self):
        """2026-12-24 实机：低低地骑在旁边，右边就已经写着「宝箱」了。不用再对准，看不见光圈也下去。"""
        for seed in range(20):
            world = World(seed)
            real, offers, down = world.rings, world.offers, world.look_down
            near = lambda world=world: world.riding and world.down and world.gap() < 4. and world.z - TOP < 11.
            world.offers = lambda: list(world.rows) if near() else offers()
            world.rings = lambda: () if near() else real()
            self.assertEqual(OPENED, visit(world), seed)

    def test_stays_up_when_it_cannot_get_off(self):
        self.untouched(World(3, dismount=lambda: None), "坐骑", riding=True)


class SideWorld(Cave, World):
    """盖子底下的箱子：没有图标，只有定位和推算的高度；落地才有字。"""

    def __init__(self, seed=1, side=None, **more):
        World.__init__(self, seed, **more)
        there = side or SIDED.side
        self.side, self.swept, self.hits, self.deepest, self.off_at = there, True, 0, 99., None
        self.x, self.y = there.at(SPOT, SCALE, there.start + self.r.uniform(-8, 12))
        self.z = TOP + self.r.uniform(18, 30)

    turn, forward, offers, level = World.turn, Cave.forward, World.offers, Cave.level

    def height(self):
        return self.z + self.WRONG + self.r.uniform(-.8, .8)

    face = World.face


SIDED = replace(SPOT, side=side_way.Side(170., 20., 0., 0., -1.4, 2.5))


class SideTests(VisitCase):
    """从上面下不去的箱子：平着进去，落地认字。"""

    def go(self, world, eyes=None):
        return chest_hands.visit_side(world, eyes or Eyes(), SIDED, SCALE)

    def lost(self, world):
        with self.assertRaises(chest_hands.Miss) as got:
            self.go(world)
        self.assertEqual([], world.pressed)
        return got.exception

    def test_goes_in_and_opens_it(self):
        got = 0
        for seed in range(60):
            world = SideWorld(seed)
            try:
                got += self.go(world) == OPENED
            except chest_hands.Miss as miss:
                self.assertEqual((UNSURE, []), (miss.state, world.pressed), (seed, str(miss)))
        self.assertGreaterEqual(got, 48)

    def test_nothing_there_is_never_called_empty(self):
        """没看到字，可能是没有，也可能差一两步：只说没看清，也不占今天的名额。照名额那里一定有的才再来一次。"""
        said = set()
        for seed in range(12):
            miss = self.lost(SideWorld(seed, chest=False))
            self.assertEqual((UNSURE, False), (miss.state, miss.again))
            said.add(str(miss))
        self.assertIn(chest_hands.ASIDE_NONE, said)

    def test_looks_round_before_going_in(self):
        """旁边有特殊奇波、看不清、高度说不准：在外头就停下，不进去。"""
        for more, why, again in ((dict(skies=[False]), chest_hands.SPECIAL, False), (dict(skies=[None]), "看不清旁边有没有特殊奇波", True), (dict(sure=3.2), chest_hands.LOST_HEIGHT, True)):
            world = SideWorld(3, **more)
            miss = self.lost(world)
            self.assertEqual((why, again, True), (str(miss), miss.again, world.riding))
            self.assertGreater(world.gap(), 14.)

    def test_blocked_it_comes_back_out(self):
        world, real = SideWorld(3), Cave.shut
        world.shut = lambda x, y, z: real(world, x, y, z) or world.place(x, y)[0] < 9.
        miss = self.lost(world)
        self.assertIn("挡着", str(miss))
        self.assertEqual((UNSURE, False, True), (miss.state, miss.again, world.riding))


    def test_lost_on_the_way_in_says_so(self):
        """进去的路上认不出自己在哪：宝箱没有图标，不说看不见蛋，也不白换人、白转镜头；传送走再来有用。"""
        for seed in range(6):
            world = SideWorld(seed, scan=Mock())
            real = world.where
            world.where = lambda world=world, real=real: real() if world.gap() > 14. else None
            miss = self.lost(world)
            self.assertEqual(("进去的路上认不出自己在哪", True), (str(miss), miss.again))
            world.scan.assert_not_called()


class StopTests(VisitCase):
    def test_stopping_at_any_step_goes_straight_out(self):
        """用户按了停止、暂停，或者收回了同意：不管停在哪一步，都直接出去，一下都不再按。"""
        for name in ("sleep", "where", "rings", "look_down", "turn", "forward", "lift", "quiet", "mind", "dismount", "kibo_in", "offers", "world", "foes", "words", "press"):
            for nth in (1, 2):
                world, calls = World(3), []
                real = getattr(world, name)

                def stop(*args, **kwargs):
                    calls.append(name)
                    if len(calls) >= nth:
                        raise BackfillEnd("停")
                    return real(*args, **kwargs)
                setattr(world, name, stop)
                if (name, nth) in (("look_down", 2), ("quiet", 2), ("dismount", 2), ("kibo_in", 2), ("foes", 2), ("world", 2), ("press", 2)):
                    continue                                    # 顺利的一处只走一回
                with self.assertRaises(BackfillEnd, msg=(name, nth)):
                    visit(world)
                self.assertEqual(nth, len(calls), name)
                self.assertLessEqual(len(world.pressed), int(name == "words"), name)


class PressTests(VisitCase):
    def test_only_those_two_words(self):
        for first in ("木制宝箱", "铁质宝箱", "金质宝箱", "开启宝箱", "领取奖励", "神秘的蛋？？"):
            for rows in ((first,), (first, BOX)):
                self.untouched(World(3, rows=rows), "没有按", FAILED, riding=False)

    def test_nothing_to_press_at_all(self):
        self.untouched(World(3, rows=()), "够不着", FAILED, riding=False)

    def test_a_flash_of_the_words_is_not_enough(self):
        world = World(3)
        flash = iter([[], [BOX], [], [BOX], []] + [[]] * 200)
        world.offers = lambda: next(flash)
        self.untouched(world, state=FAILED)

    def test_our_own_kibo_must_be_put_away(self):
        """放出去的奇波自己会接着打：跳出来的要是特殊的宝箱怪，会被它打死。"""
        self.untouched(World(3, kibo=False), "没看清自己的奇波收没收", riding=False)

    def test_no_pressing_in_a_fight_or_in_a_menu(self):
        for more in (dict(enemy=True), dict(enemy=None), dict(outdoors=False)):
            self.untouched(World(3, **more), state=FAILED, riding=False)
            self.untouched(World(3, rows=("灌木", BOX), **more), state=FAILED)              # 采花草也是按 F

    def test_guards_are_beaten_before_the_press(self):
        """旁边有普通奇波追着打：打掉了再认、再按，只按一下。落地就被打的、正要按才被打的都一样。"""
        for late in (False, True):
            world, beaten = World(3, enemy=not late), []

            def clear(world=world, beaten=beaten):
                if not world.enemy:
                    return False
                beaten.append(world.t)
                world.enemy = False
                return True
            world.clear = clear
            if late:
                real, asked = world.foes, []
                world.foes = lambda real=real, asked=asked, world=world: (asked or (asked.append(1), setattr(world, "enemy", True)), real())[1]
            self.assertEqual(OPENED, visit(world))
            self.assertEqual((1, [BOX]), (len(beaten), world.pressed), late)

    def test_what_cannot_be_beaten_is_left_unpressed(self):
        from src.tasks.clear_hands import BESET, Beset
        world = World(3, enemy=True, clear=Mock(side_effect=Beset(BESET)))
        with self.assertRaises(Beset) as got:
            visit(world)
        self.assertEqual((FAILED, False, []), (got.exception.state, got.exception.again, world.pressed))

    def test_beaten_but_out_of_reach_flies_over_again(self):
        world = World(3)
        world.clear = lambda: setattr(world, "chest", False) or True          # 打完离得远了，右边没有「宝箱」那一行
        miss = self.miss(world)
        self.assertEqual((egg_pick.STRAYED, FAILED, True, True), (str(miss), miss.state, miss.again, miss.extra))

    def test_after_the_press_nothing_is_fought(self):
        """按过一下、没反应，这时候冒出血条：可能是宝箱怪，不打，也不再按。"""
        with patch.object(chest_hands, "result", lambda *a: None):
            world = World(3)
            world.answers = {1: lambda: setattr(world, "enemy", True)}
            fights = []
            world.clear = lambda: bool(world.pressed) and fights.append(1) or False
            miss = self.miss(world)
        self.assertEqual(([BOX], [], FAILED), (world.pressed, fights, miss.state))

    def test_the_press_is_remembered_before_anything_can_cut_in(self):
        """按下去以后马上被暂停、取不到画面：也要记得按过，再来一回时冒出来的血条可能是宝箱怪。没真按下去的、采花草的不算。"""
        world = World(3)
        world.answers = {1: lambda: setattr(world, "sleep", Mock(side_effect=work.Halted("你按了暂停")))}
        with self.assertRaises(work.Halted):
            visit(world)
        self.assertEqual(([BOX], True), (world.pressed, world.tapped))
        world = World(3, rows=("灌木", BOX))
        world.answers = {1: lambda: setattr(world, "sleep", Mock(side_effect=work.Halted("你按了暂停")))}
        with self.assertRaises(work.Halted):
            visit(world)
        self.assertFalse(getattr(world, "tapped", False))
        world = World(3, press=lambda key, same=None: LATE)
        self.miss(world)
        self.assertFalse(getattr(world, "tapped", False))
        world = World(3, press=Mock(side_effect=work.Halted("你按了暂停")))
        with self.assertRaises(work.Halted):
            visit(world)
        self.assertFalse(getattr(world, "tapped", False), "还没发键就被暂停，这一箱没按过")

    def test_a_screen_nobody_recognises_is_fine_with_the_map_and_the_row_in_sight(self):
        self.assertEqual(OPENED, visit(World(3, outdoors=False, beside_it=True)))

    def test_plants_in_front_are_picked_at_most_twice(self):
        world = World(3, rows=("灌木", BOX))
        world.answers = {1: lambda: setattr(world, "rows", ("红果", BOX)), 2: lambda: setattr(world, "rows", (BOX,))}
        self.assertEqual(OPENED, visit(world))
        self.assertEqual(["灌木", "红果", BOX], world.pressed)
        world = World(3, rows=("灌木", BOX))
        self.miss(world)
        self.assertEqual(["灌木", "灌木"], world.pressed)
        world = World(3, rows=("灌木", BOX))
        world.answers = {1: lambda: setattr(world, "rows", ("铁质宝箱", BOX))}
        self.miss(world)
        self.assertEqual(["灌木"], world.pressed, "采完第一行变成别的，不按")

    def test_a_paid_screen_ends_it_all(self):
        """出口已经自己按过 Esc 了：再按一下会打开主菜单。"""
        for rows in ((BOX,), ("灌木", BOX)):
            world = World(3, rows=rows, answers={1: PAID})
            with self.assertRaises(chest_hands.Paid):
                visit(world)
            self.assertEqual(1, len(world.pressed))
        self.assertEqual([], self.results)

    def test_something_that_costs_is_left_with_one_escape(self):
        world = World(3)
        world.answers = {1: lambda: setattr(world, "text", ["消耗 原初之流 40", "确认"]), 2: lambda: setattr(world, "text", [])}
        with self.assertRaises(chest_hands.Spend) as got:
            visit(world)
        self.assertEqual([BOX, "esc"], world.pressed)
        self.assertTrue(got.exception.back)

    def test_a_health_bar_does_not_hide_the_bill(self):
        """露了血条就不多看了，可是框弹没弹还得看一眼：不看就走，下一程会在框开着的时候按键。"""
        world = World(3, bars=lambda since: True)
        world.answers = {1: lambda: setattr(world, "text", ["消耗 原初之流 40", "确认"]), 2: lambda: setattr(world, "text", [])}
        with self.assertRaises(chest_hands.Spend):
            visit(world)
        self.assertEqual([BOX, "esc"], world.pressed)

    def test_no_escape_once_the_box_is_gone(self):
        world, seen = World(3), iter([[], ["消耗 40"], []])
        world.words = lambda: next(seen, [])
        with self.assertRaises(chest_hands.Spend):
            visit(world)
        self.assertEqual([BOX], world.pressed)

    def test_already_asking_for_something_means_hands_off(self):
        self.untouched(World(3, text=["消耗 40"]), "花东西", FAILED)

    def test_unread_looks_again_before_a_second_press(self):
        """按下去没认清：那一行还在才按第二下。"""
        with patch.object(chest_hands, "result", lambda *a: None):
            world = World(3, answers={1: UNREAD})
            self.assertIn("没反应", str(self.miss(world)))
            self.assertEqual([BOX] * 3, world.pressed)
            world = World(3)
            world.answers = {1: lambda: setattr(world, "rows", ()) or UNREAD}
            miss = self.miss(world)
            self.assertEqual(([BOX], UNSURE), (world.pressed, miss.state), "那一行没了：说不准开没开，不再按")

    def test_the_first_row_is_read_once_more_right_before_the_key(self):
        """认清以后还要认整屏、看血条，一两秒里人滑一下，第一行就换了：发键以前再看一眼，不是它就不按。"""
        for first in ("木制宝箱", "领取奖励", ""):
            for rows in ((BOX,), ("灌木", BOX)):
                for name in ("foes", "words"):
                    world = World(3, rows=rows)
                    real = getattr(world, name)
                    setattr(world, name, lambda: setattr(world, "rows", (first, BOX) if first else ()) or real())
                    self.miss(world)
                    self.assertEqual([], world.pressed, (first, rows, name))
        self.assertEqual([], self.results, "没按过就不去看按了怎么样")

    def test_back_in_first_place_it_is_pressed_after_all(self):
        world, swapped = World(3), []
        foes, offers = world.foes, world.offers

        def look():
            rows = offers()
            world.rows = (BOX,)                                     # 看过这一眼，又滑回来了
            return rows
        world.offers = look
        world.foes = lambda: foes() if swapped else (swapped.append(1), setattr(world, "rows", ("木制宝箱", BOX)), foes())[2]
        self.assertEqual(OPENED, visit(world))
        self.assertEqual([BOX], world.pressed)


def framework():
    """真的框架，只搭暂停要用的那几样。"""
    executor = TaskExecutor.__new__(TaskExecutor)
    vars(executor).update(paused=False, debug_mode=False, current_job=None, current_task=None, scene=None, _frame=None, pause_start=0., pause_end_time=0.,
                          lock=threading.Lock(), thread=threading.current_thread())
    return executor


class ResultTests(unittest.TestCase):
    """按完 F 以后。照 2026-12-24 实机的录像：一箱真的，两只宝箱怪。"""
    REAL = "雷元素微粒 x2", "闪耀的星结卡 x1", "暗元素微粒x1", "尤尼 x200", "剪空之羽·烁x1"

    def opened(self, kind=1, stays=False, **more):
        spot = Spot(100905, 1009, "xysg", 1000., 1000., TOP, kind, "", True)
        world = World(3, **more)
        offers = world.offers
        world.offers = lambda: offers() if world.hit is None or stays else []
        return visit(world, spot=spot), world

    def test_things_flying_in_mean_it_was_opened(self):
        gains = lambda since: self.REAL[max(0, int(since) - 2):int(since)] if 1. < since < 7. else ()
        for kind in (1, 2):
            got, world = self.opened(kind, gains=gains)
            self.assertEqual((OPENED, [BOX]), (got, world.pressed))
            self.assertLess(world.t - world.hit, 4., "看见了就走，不用等满")

    def test_plants_picked_just_before_are_not_loot(self):
        with self.assertRaises(chest_hands.Miss) as miss:
            self.opened(lying=("灌木 x1", "薄荷 x2"), gains=lambda since: ("灌木 x1", "薄荷 x2"))
        self.assertFalse(miss.exception.again)

    def test_a_bar_for_half_a_second_is_a_mimic(self):
        """血条零点几秒就飞出镜头了，认完整屏的字再看就晚了。"""
        got, world = self.opened(2, bars=lambda since: since < .3)
        self.assertEqual(MIMIC, got)
        self.assertLess(world.t - world.hit, 2., "认出来就走，站着会挨打")

    def test_a_bar_between_two_looks_is_not_missed(self):
        """认一遍字要好几百毫秒，血条露一下就没了：一张一张看着，看见就走。"""
        for start in (.7, 2.1, 3.35, 4.9):
            got, world = self.opened(2, bars=lambda since: start < since < start + .15)
            self.assertEqual(MIMIC, got)
            self.assertLess(world.t - world.hit, start + .4, start)

    def test_somebody_elses_bar_does_not_make_a_real_box_a_mimic(self):
        """开的是真宝箱，旁边的怪冲过来露了血条：下结论以前掉落冒出来了，就是开到了。"""
        reads = []
        for nth in (2, 3):
            reads.clear()

            def loot(since):
                reads.append(since)
                return self.REAL[:1] if len(reads) >= nth else ()
            self.assertEqual(OPENED if nth == 2 else MIMIC, self.opened(2, gains=loot, bars=lambda since: True)[0], nth)

    def test_opened_and_empty_is_a_mimic_too(self):
        self.assertEqual(MIMIC, self.opened(2)[0])
        with self.assertRaises(chest_hands.Miss) as miss:
            self.opened(1)
        self.assertIn("没看清", str(miss.exception), "稳是宝箱的，没看见掉落就是没看清")

    def test_still_there_means_it_did_not_take(self):
        with self.assertRaises(chest_hands.Miss) as miss:
            self.opened(2, stays=True)
        self.assertIn("没反应", str(miss.exception))


class PauseTests(VisitCase):
    """真的手，假的世界。框架碰到暂停只是停在原地，继续以后照常往下走：停过的就要从头来，不能接着按 T、按 F。"""

    def go(self, where, kind="软件"):
        """做到 where(世界) 那一刻，用户按暂停，自己把人挪开、升高，再点继续。返回那个世界。"""
        world, task, stopped = World(5), KiboRouteTask.__new__(KiboRouteTask), []
        task.config, task._executor, task._paused, task._child = {}, framework(), False, None
        task._executor.current_task = task
        task.log_info = task._still = task.next_frame = Mock()
        self.enterContext(patch.object(chest_hands, "_mind"))

        def halt():
            if stopped or where is None or not where(world):
                return
            stopped.append(world.t)
            if kind == "切走":                                      # 自己的桌面：走开又回来了，跑图那边记了一回
                task._aways = vars(task).get("_aways", 0) + 1
            elif kind == "软件":                                      # 旧界面运行栏的暂停：停的是整个软件，卡在取画面里，继续了才往下走
                task._executor.pause()
                task._executor.start()
            else:                                                   # 首页的暂停：只停任务
                with patch("ok.task.task.communicate"), patch.object(module, "Thread"):
                    task.pause()
                    task.unpause()
            if world.riding:
                world.x, world.z = world.x + 6. / SCALE, world.z + 10.

        def through(name):
            def act(hands, *args, **more):
                got = getattr(world, name)(*args)
                halt()
                return got
            return act
        for name in ("height", "mounted", "seconds", "turn", "forward", "lift", "gave_up", "look_down", "face", "dismount", "offers"):
            self.enterContext(patch.object(_EggHands, name, through(name)))
        for name in ("where", "yaw", "rings", "sigma", "settle", "quiet", "kibo_in", "foes", "world", "here", "in_world", "words", "loot", "bitten", "now", "note", "level"):
            self.enterContext(patch.object(ChestHands, name, through(name)))
        task.sleep = lambda seconds: (world.sleep(seconds), halt())

        def guarded(key, still=None):
            if still is not None and not still("画面"):
                return "画面已经换了，没有点", {"late": True}
            world.press(key)
            return "完成", {}
        task._guarded_key = guarded
        with patch.object(TaskExecutor, "_start_thread_locked"), patch("ok.task.TaskExecutor.communicate"):
            hands = self.hands = ChestHands(task, Mock(), Mock(), "xysg", Eyes())
            try:
                visit(hands)
            except work.Halted as stop:
                self.why = str(stop)
            else:
                self.why = ""
        self.assertEqual(where is not None, bool(stopped), "没走到要暂停的那一步")
        return world

    def test_without_a_pause_it_opens(self):
        world = self.go(None)
        self.assertEqual(("", [BOX]), (self.why, world.pressed))

    def test_paused_after_lining_up_it_does_not_get_off(self):
        for kind in ("软件", "任务", "切走"):
            for nth in range(3):
                turns = []

                def lined_up(world):
                    if not turns:
                        real, world.turn = world.turn, lambda degrees: (turns.append(degrees), real(degrees))[1]
                        turns.append(None)
                    if 180 not in turns[:-1]:
                        return False
                    return world.t >= world.__dict__.setdefault("lined", world.t) + .1 * nth
                world = self.go(lined_up, kind)
                self.assertEqual(("你按了暂停", True, []), (self.why, world.riding, world.pressed), (kind, nth))

    def test_switching_away_anywhere_along_the_way_starts_over(self):
        """自己的桌面，每一步都切走一次又回来：前面看清的不作数，抛出去从头来（不占回数，见 RoundTests），一下都不多按。按过 F 的记得住。"""
        def once(name, right=lambda *a: True):
            """做完这一样的那一刻。"""
            def reached(world):
                if not vars(world).get("_watched"):
                    real, world._watched, world._done = getattr(world, name), True, False
                    setattr(world, name, lambda *a: (real(*a), setattr(world, "_done", world._done or right(world, *a)))[0])
                return world._done
            return reached
        for step, where, riding, pressed in (("到上空", once("look_down"), True, []), ("转镜头", once("turn", lambda world, degrees: degrees == 180 and world.z - TOP < 9.), True, []),
                                             ("落地", once("dismount"), False, []), ("按 F 前", once("words"), False, []), ("按 F 后", lambda world: bool(world.pressed), False, [BOX])):
            with self.subTest(step=step):
                world = self.go(where, "切走")
                self.assertEqual(("你按了暂停", riding, pressed, bool(pressed)), (self.why, world.riding, world.pressed, self.hands.tapped))

    def test_paused_after_the_kibo_is_away_it_does_not_press(self):
        """停着的时候他可能把奇波放出来了。"""
        for name in ("kibo_in", "offers", "foes", "words"):
            seen = []

            def reached(world):
                if not seen and (name != "offers" or not world.riding):      # 骑着的时候也会看一眼右边
                    real = getattr(world, name)
                    setattr(world, name, lambda: seen.append(name) or real())
                    seen.append("")
                return name in seen
            world = self.go(reached)
            self.assertEqual(("你按了暂停", False, []), (self.why, world.riding, world.pressed), name)

    def test_waiting_ends_the_moment_it_is_paused(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task._executor, task._paused, naps = framework(), False, []
        task.sleep = lambda seconds: naps.append(seconds) or setattr(task, "_paused", len(naps) > 2)
        with self.assertRaises(work.Halted):
            ChestHands(task, Mock(), Mock(), "xysg", Eyes()).sleep(2.)
        self.assertEqual(3, len(naps))
        self.assertLessEqual(max(naps), .1001)


class BarredTests(unittest.TestCase):
    def test_either_desktop_will_do(self):
        for child in (object(), None):
            task = NS(_child=child, chest_only=None)
            with self.subTest(child=child), patch.object(chest_hands, "eyes", lambda: object()), patch.object(chest_book, "READY", True), patch.object(consent, "given", return_value=True) as given:
                self.assertEqual("", chest_hands.barred(task))
                given.return_value = False
                self.assertIn("点头", chest_hands.barred(task))


class NotYetTests(unittest.TestCase):
    def test_nothing_that_was_never_seen_in_the_game_is_switched_on(self):
        self.assertEqual((False, True), (chest_hands.FIGHTS, chest_book.READY))


class HandsTests(unittest.TestCase):
    def setUp(self):
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.config = {"前进键": "w"}
        for name in ("log_info", "info_set", "sleep"):
            setattr(self.task, name, Mock())
        self.task._recorder, self.nav = Mock(), Mock()
        self.task._executor, self.task._paused = framework(), False
        self.task.next_frame = Mock(return_value=np.zeros((1080, 1920, 3), np.uint8))
        self.hands = ChestHands(self.task, self.nav, Mock(), "xysg", Eyes())

    def test_three_ways_a_key_can_end(self):
        for error, how in (("检测到「购买」，已发送 Esc，本次按键结果作废", PAID), ("检测到「购买」，退出失败", PAID), ("检测到氪金界面，失去焦点，无法退出", PAID),
                           ("氪金界面，命中「充值」", PAID), ("输入已执行，随后未识别到文字", UNREAD), ("未识别到文字，无法确认输入安全", UNREAD)):
            self.task._guarded_key = Mock(side_effect=ValueError(error))
            self.assertEqual(how, self.hands.press("f"), error)
            self.task._guarded_key.assert_called_once_with("f")
        for said, how in ((("已按下", {}), PRESSED), (("检测到「商城」，已发送 Esc", {}), PAID)):
            self.task._guarded_key = Mock(return_value=said)
            self.assertEqual(how, self.hands.press("f"))

    def test_the_last_look_is_inside_the_exit(self):
        """出口自己认完整屏、真要发键的那一刻才看：只认那一小块，不是它就一下都不发。"""
        asked = []
        self.task.ocr = lambda *part, frame=None: asked.append((part, frame)) or [NS(name=BOX, x=1150, y=9)]
        with patch.object(KiboRouteTask, "width", 1920, create=True):
            for same, how in ((lambda rows: rows == [BOX], PRESSED), (lambda rows: False, LATE)):
                self.task._child = "助手"
                self.task._execute = lambda op, args, cid, still: ("完成", {}) if still("这一眼") else ("画面已经换了，没有点", {"late": True})
                self.assertEqual(how, self.hands.press("f", same))
        self.assertEqual([(ChestHands.OFFERS, "这一眼")] * 2, asked)

    def test_stopping_and_being_signed_out_go_straight_through(self):
        from ok.task.exceptions import TaskDisabledException
        for stop in (TaskDisabledException("停"), work.SignedOut("号被退出来了"), work.Halted("你按了暂停")):
            self.task._guarded_key = Mock(side_effect=stop)
            with self.assertRaises(type(stop)):
                self.hands.press("f")

    def test_what_it_writes_down_is_called_chest(self):
        self.hands.note(egg_step="up", egg_high=3., other=1)
        self.task._recorder.flight.assert_called_once_with(chest_step="up", chest_high=3., other=1)

    def quiet(self, *says, clear=9.):
        looks, clock = iter(says), [0.]
        watch = Mock()
        watch.glance.side_effect = lambda frame, t: clock.__setitem__(0, clock[0] + .5) or next(looks, says[-1])
        watch.clear_for.side_effect = lambda t: clear if clear is not None else 0.
        self.task._new_frame = Mock(return_value=self.task.next_frame.return_value)
        self.hands.now = lambda: clock[0]
        with patch.object(play, "Lookout", return_value=watch) as made:
            got = self.hands.quiet()
        made.assert_called_once_with(keep=False)
        return got

    def test_watches_for_special_ones(self):
        self.assertIs(True, self.quiet(play.NONE))
        self.assertIs(False, self.quiet(play.MAYBE, play.FOUND))
        self.assertIsNone(self.quiet(play.NONE, clear=1.), "安静了不到 2 秒")
        self.assertIsNone(self.quiet(play.MAYBE), "像有，不能说没有")
        self.assertIsNone(self.quiet(play.UNSURE))

    def test_health_bars(self):
        self.task._new_frame = Mock(return_value="画面")
        for foes, fighting, said in (((), False, False), ((), None, False), (("一条",), False, True), ((), True, None), (None, None, None)):
            reader = Mock()
            reader.read.return_value, reader.hud = NS(in_battle=fighting), NS(foes=foes)
            with patch.object(chest_hands, "BattleHud", return_value=reader):
                self.assertIs(said, self.hands.foes(), (foes, fighting))

    def test_puts_the_kibo_away_the_way_hunting_does(self):
        self.task._recall_kibo = Mock()
        for hint, ok in (("骑乘 召出奇波", True), ("骑乘 唤回奇波", False), ("", False)):
            self.task._hint_text = lambda: hint
            self.assertIs(ok, self.hands.kibo_in(), hint)

    def test_knows_which_way_the_mount_faces(self):
        """停着转镜头，坐骑不跟着转；往前按一下转过来一些。照 2026-12-24 的 29 趟飞行对过。"""
        self.task._tap = Mock()
        self.assertEqual(0., self.hands.body)
        self.hands.turn(90.)
        self.assertEqual(-90., self.hands.body)
        self.hands.forward(.4)
        self.assertAlmostEqual(-34.5, self.hands.body, delta=1.)
        self.hands.turn(-134.5)
        self.assertAlmostEqual(100., self.hands.body, delta=1.)
        self.hands.look = NS(rings=Mock())
        self.hands.rings()
        self.assertAlmostEqual(100., self.hands.look.rings.call_args.args[1], delta=1.)

    def test_the_arrow_on_the_map_is_the_mount_not_the_camera(self):
        """2026-12-24 实机（100906）：只有小地图箭头可信的时候，转了四面，算出来的宝箱位置一直没变。"""
        here = NS(located=True, region="xysg", x=5., y=6., heading=100., mounted=True)
        self.hands.state, self.nav.direction.yaw = lambda: here, None
        self.assertEqual(100., self.hands.yaw())
        self.hands.turn(90.)
        self.assertEqual(190., self.hands.yaw())
        here.heading = None
        self.hands.turn(170.)
        self.assertEqual(0., self.hands.yaw(), "箭头一时认不出来，照转过的算")
        self.hands.turn(80.)
        self.assertEqual(80., self.hands.yaw())
        self.nav.direction.yaw = 33.
        self.assertEqual(33., self.hands.yaw())

    def test_hovering_it_stays_where_it_was_last_seen(self):
        """2026-12-24 实机（100905）：宝箱就在画面里，位置一时认不出，四面全白看了。"""
        here = NS(located=True, region="xysg", x=5., y=6., heading=100., mounted=True)
        self.hands.state, self.task._tap = lambda: here, Mock()
        self.assertEqual((5., 6.), self.hands.where())
        here.located = False
        self.hands.turn(90.)
        self.assertEqual((5., 6.), self.hands.where())
        self.hands.forward(.3)
        self.assertIsNone(self.hands.where(), "往前飞过就不知道了")

    def test_nothing_on_a_black_screen_is_not_empty(self):
        """2026-12-25 审出来的：先认出过一次位置，再黑屏、弹出纯色的页面，小地图认不出，用着记着的位置说成了「今天没有」。用真的眼睛试。"""
        here = NS(located=True, region="xysg", x=1000., y=1000., heading=0., mounted=True)
        self.hands.state, self.hands.look = lambda: here, chest_look
        self.nav.direction.yaw = None
        self.nav._exact_book.return_value = NS(value=TOP + 12., sigma=1.5)
        self.task._pitch, self.task._tap, clock = Mock(), Mock(), [0.]
        self.hands.now, self.hands.sleep = lambda: clock[0], lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        self.nav._turn = Mock()
        with patch.object(KiboRouteTask, "_still_in_world", side_effect=lambda: self.out), patch.object(KiboRouteTask, "_view", Mock()):
            for light, located, out in ((0, False, False), (20, False, True), (128, False, False), (200, False, False), (0, True, False)):
                self.task.next_frame.return_value = np.full((360, 640, 3), light, np.uint8)
                here.located, self.out = True, out
                self.hands.where(), self.hands.yaw()
                here.located = located
                with self.assertRaises(chest_hands.Miss, msg=(light, located, out)):
                    chest_hands._see(self.hands, chest_look, SPOT, SCALE)
            here.located, self.out = True, True
            self.task.next_frame.return_value = np.full((360, 640, 3), (45, 120, 80), np.uint8)
            self.assertIsNone(chest_hands._see(self.hands, chest_look, SPOT, SCALE), "看得见草地、认得出位置，就是没有")

    def test_the_height_is_set_by_the_ring(self):
        self.hands.settle(123.)
        self.assertEqual(123., self.nav._exact_book.return_value.anchor.call_args.args[0])
        self.nav._exact_book.return_value.sigma = 2.
        self.assertEqual(2., self.hands.sigma())
        self.nav._exact.return_value = None
        self.assertEqual(math.inf, self.hands.sigma())


class TreeTests(unittest.TestCase):
    """头顶、身边的树：碰撞体 (世界 x, z, 从多高, 到多高)，半米以内算碰着。"""

    def ground(self, *trees):
        solids = NS(intervals=lambda x, z: [(lo, hi) for a, b, lo, hi in trees if math.dist((x, z), (a, b)) < .5])
        return NS(data=NS(world=lambda x, y: (x, y), solids=solids))

    def test_a_foothold_under_a_tree_goes_last(self):
        feet = (10., 0., TOP), (0., 10., TOP), (-10., 0., TOP)
        self.assertEqual(feet, chest_hands._open_sky(self.ground(), feet))
        self.assertEqual((*feet[1:], feet[0]), chest_hands._open_sky(self.ground((11., 0., TOP + 2., TOP + 6.)), feet), "树枝")
        self.assertEqual((feet[1], feet[2], feet[0]), chest_hands._open_sky(self.ground((10., 2., TOP - 3., TOP + 9.)), feet), "树干")
        self.assertEqual(feet, chest_hands._open_sky(self.ground((11., 0., TOP - 1., TOP + .5)), feet), "矮石头不算")

    def test_how_low_the_leaves_hang_over_it(self):
        one = NS(x=0., y=0., height=TOP)
        self.assertEqual(math.inf, chest_hands._roof(self.ground((0., 0., TOP - 5., TOP + 2.)), one))
        self.assertEqual(13., chest_hands._roof(self.ground((1.5, 0., TOP + 13., TOP + 14.), (0., 0., TOP + 20., TOP + 21.)), one))


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=BEIJING)


def spot(id, x=1000., y=1000., kind=SURE, group=None, flee=True, closed=""):
    return Spot(id, group or id, "xysg", x, y, TOP, kind, closed, flee)


class RoundTests(unittest.TestCase):
    """一整轮：先后、记账、再去一次、什么时候停。真的账本，假的落地。"""

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(chest_book, "FILE", folder / "chests.json"))
        self.clock = at("2026-12-24 09:00")
        self.enterContext(patch.object(chest_book, "now", lambda: self.clock))
        self.spots, self.quota = [spot(1), spot(2, 1200.), spot(3, 5000., 5000.)], {}
        self.enterContext(patch.object(chest_book, "_shipped", lambda region, _able=None: ({one.group: self.quota.get(one.group, 9) for one in self.spots}, tuple(self.spots) if region == "xysg" else ())))
        self.enterContext(patch.object(chest_book, "READY", True))
        self.enterContext(patch.object(chest_hands, "eyes", lambda: Eyes()))
        self.enterContext(patch.object(KiboRouteTask, "_exact_ready", return_value=True))
        self.given = self.enterContext(patch.object(consent, "given", return_value=True))
        self.closed = self.enterContext(patch.object(chest_pick, "closed", return_value=""))
        self.leaves = self.enterContext(patch.object(chest_hands, "_leaves", return_value=[]))
        self.beside = self.enterContext(patch.object(chest_pick, "beside", return_value=FEET))
        self.ways = self.enterContext(patch.object(chest_pick, "ways", return_value=(90.,)))
        self.enterContext(patch("src.kibo.no_go.zones", return_value=()))
        door = lambda name, x, y: NS(name=name, x=x, y=y, region="xysg", category="transfer", sub="transfer")
        self.enterContext(patch.object(chest_hands, "_transfer_data", lambda *a: (NS(points=[door("甲站", 900., 1000.), door("乙站", 4800., 5000.)]),) * 2))
        self.task = task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"前进键": "w"}
        for name in ("log_info", "info_set", "sleep", "_mark_teleport_ground", "_still", "next_frame", "_release_forward_hard", "_release_all"):
            setattr(task, name, Mock())
        task._executor, task._paused = framework(), False
        task._child, task._run_summary, task._recorder, task._stall = "助手", RunSummary(), Mock(), Mock()
        task._boss_points = task._colony_points = lambda region: []
        task._check_kibo = Mock(return_value=False)
        self.enterContext(patch.object(chest_hands, "_paused", return_value=False))
        self.nav, self.here, self.flown, self.fly_says = Mock(exact_stood=None), NS(located=True, region="xysg", x=1010., y=1000., mounted=True), [], (True, "已到达")
        self.results, self.before = {}, lambda spot: None

    def visit(self, port, eyes, one, feet, ways, scale):
        """到了上空以后。results 是 {编号: [一次一次的结果]}：state，或者 Miss 之类的。没写的是「没有」。"""
        self.before(one)
        rows = self.results.get(one.id, [NONE])
        got = rows.pop(0) if len(rows) > 1 else rows[0]
        down = got in (OPENED, FAILED) or getattr(got, "state", "") == FAILED
        self.here.mounted = not down
        if down:
            port.stood = FEET[0]
        if isinstance(got, BaseException):
            raise got
        return got

    def go(self, regions=("xysg",)):
        def fly(region, point, label, direct):
            self.here.x, self.here.y, self.here.mounted = point.x, point.y, True
            self.flown.append((next(one.id for one in self.spots if (one.x, one.y) == (point.x, point.y)), direct))
            return self.fly_says
        with patch.object(chest_hands, "visit", self.visit):
            return chest_hands.trip(self.task, list(regions), self.nav, lambda: self.here, fly)

    def visited(self):
        return [id for id, _ in self.flown]

    def states(self, when=None):
        return {one.id: one.state for one in chest_book.known("xysg", when) if one.state}

    def rows(self):
        return [(one.id, state, why) for _, one, state, why in self.task._run_summary.chests]

    def said(self):
        return [call.args[0] for call in self.task.log_info.call_args_list]

    def test_one_after_another_and_written_down(self):
        self.results = {2: [OPENED]}
        self.assertEqual("", self.go())
        self.assertEqual([(1, True), (2, True), (3, False)], self.flown)            # 近的直接飞，远的先传送
        self.assertEqual({1: NONE, 2: OPENED, 3: NONE}, self.states())
        self.assertEqual([(1, NONE, ""), (2, OPENED, ""), (3, NONE, "")], self.rows())
        self.task.info_set.assert_any_call("进度", "新芽山谷 第 2/3 处宝箱")
        self.assertRegex(self.said()[0], r"^新芽山谷：今天还有 3 处要看，大约 \d+ 分钟$")
        self.assertIn("捡宝箱：第 2/3 处，开了", self.said())
        self.assertIn("捡宝箱：第 3/3 处，今天没有", self.said())

    def test_pressed_once_is_known_the_next_time_round(self):
        """按完 F 就被暂停的，继续以后这一处重来，手上要还记得按过；没开成、补的那一圈也一样。真开到了的不记。"""
        self.spots, seen, visit = self.spots[:1], [], self.visit

        def pressing(port, eyes, one, *rest):
            seen.append(port.tapped)
            port.tapped |= one.id == 1
            return visit(port, eyes, one, *rest)
        self.visit = pressing
        self.results = {1: [work.Halted("你按了暂停"), chest_hands.Miss("旁边在打架，或者看不清，没有按", FAILED), chest_hands.Miss("旁边在打架，或者看不清，没有按", FAILED), OPENED]}
        self.go()
        self.assertEqual([False, True, True, True], seen)
        self.assertEqual({}, self.task._chest_pressed)
        self.spots, self.results = [spot(1), spot(2, 1200.)], {1: [MIMIC]}          # 后面还有一处：坐骑带着走开，不用另外传送
        chest_book.FILE.unlink(missing_ok=True)
        self.go()
        self.assertEqual([("xysg", 1)], [*self.task._chest_pressed], "过了凌晨 4 点，账上没有了也还记得")

    def test_the_first_one_on_another_server_ends_the_round(self):
        """外服先试一个：按过的那一处做完就停，成不成都不再来第二回；是宝箱怪的，照样传送走开。"""
        from src.kibo import game_version, server_trial, servers
        self.enterContext(patch.object(server_trial, "STORE", chest_book.FILE.with_name("trial.json")))
        self.enterContext(patch.object(game_version, "chosen", return_value=""))
        self.task._game_lang = self.task._screen_lang = servers.JA
        self.task._server_proof = servers.Proof(servers.JA, "试的", True)
        real = self.visit

        def pressing(port, eyes, one, *rest):
            if one.id == 2:
                server_trial.begin(self.task, servers.JA, servers.CHEST)
            end = real(port, eyes, one, *rest)
            self.here.mounted = end != MIMIC            # 它跳出来的时候人站在地上
            return end
        self.visit = pressing
        for got in (OPENED, chest_hands.Miss("按了几次 F 都没反应", FAILED), MIMIC):
            for left in (server_trial.STORE, chest_book.FILE):
                left.unlink(missing_ok=True)
            self.flown.clear()
            self.here.x, self.here.y = 1010., 1000.
            self.results, self.task._trial, self.task._trial_missed = {2: [got]}, None, 0
            with patch.object(chest_hands, "_leave") as leave:
                self.assertIn("做完了，停在这里", self.go())
            self.assertEqual([1, 2], self.visited(), "头一处今天没有，不算；第二处按过就停")
            self.assertEqual(got == MIMIC, leave.called)
        self.assertIn("还没说做对没有", server_trial.why(self.task, servers.CHEST))
        self.flown.clear()
        with patch.object(chest_book, "todo", return_value=self.spots):
            self.assertIn("还没说做对没有", self.go())
        self.assertEqual([], self.flown)

    def test_those_out_of_reach_are_counted(self):
        self.spots.append(spot(4, 1300., closed="在山洞里"))
        self.go()
        self.assertIn("，1 处去不了", self.said()[0])
        self.assertNotIn(4, self.visited())

    def test_one_with_a_lid_goes_the_other_way_in(self):
        """从旁边进的飞到那一面外头，不走从上面看的那一套；完了不在底下召坐骑，下一处先传送走。"""
        self.spots = [replace(spot(1), side=SIDED.side), spot(2, 1200.)]
        seen, real = [], self.task
        out = SIDED.side.at(self.spots[0], chest_hands.METERS_PER_PIXEL["xysg"])

        def fly(region, point, label, direct):
            seen.append(((point.x, point.y), vars(real).pop("_backfill_relocate", False)))
            self.here.x, self.here.y, self.here.mounted = point.x, point.y, True
            return True, "已到达"
        for why in (chest_hands.ASIDE_NONE, "旁边有东西挡着，进不去"):              # 里头已经试过两回，一圈完了不再去
            with patch.object(chest_hands, "visit", self.visit), patch.object(chest_hands, "visit_side", side_effect=chest_hands.Miss(why, again=False)) as aside:
                chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, fly)
            self.assertEqual([(out, False), ((1200., 1000.), True)], seen)
            aside.assert_called_once()
            self.assertEqual({1: UNSURE, 2: NONE}, self.states())
            seen.clear()
            chest_book.FILE.unlink()
            self.here.x = 1010.

    def test_owed_on_the_side(self):
        """照名额那里一定有一个：从旁边没飞进去的，里头已经试过两回，不再去；进去了没看到字的，可能只差一两步，一圈完了再去一次。"""
        def fly(region, point, label, direct):
            self.here.x, self.here.y, self.here.mounted = point.x, point.y, True
            return True, "已到达"
        for why, times in (("旁边有东西挡着，进不去", 1), ("头顶有东西挡着，进不去", 1), ("和它对不到一样高，没有进去", 1), ("绕来绕去，没飞进去", 1), (chest_hands.ASIDE_NONE, 2)):
            with self.subTest(why=why):
                self.quota_of(1, [NONE], [NONE])
                self.spots[1] = replace(self.spots[1], side=SIDED.side)
                with patch.object(chest_hands, "visit", self.visit), patch.object(chest_hands, "visit_side", side_effect=chest_hands.Miss(why, again=False)) as aside:
                    chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, fly)
                self.assertEqual(times, aside.call_count)
                self.assertEqual((2, UNSURE, f"{why}。{chest_hands.OWED}"), self.rows()[-1])

    def test_without_eyes_it_never_takes_off(self):
        with patch.object(chest_hands, "eyes", lambda: None):
            self.go()
        self.assertEqual([], self.flown)

    def test_what_was_glimpsed_on_the_way_goes_first(self):
        chest_book.note("xysg", 3, SEEN, self.clock)
        self.go()
        self.assertEqual([3, 1, 2], sorted(self.visited(), key=lambda id: id != 3))
        self.assertEqual(3, self.visited()[0])

    def test_unclear_ones_get_one_more_go_at_the_end(self):
        """一处里头自己就再试一回。够不着的换一处落，一圈完了再去一次，只一次；看过两回还没看清的不再去，再去也一样。没开成的（够不着、旁边在打架）照旧再去。"""
        self.results = {1: [chest_hands.Miss("没看清下面")], 2: [chest_hands.Miss("够不着宝箱", FAILED), chest_hands.Miss("够不着宝箱", FAILED), OPENED]}
        self.go()
        self.assertEqual([1, 1, 2, 2, 3], self.visited()[:5])
        self.assertEqual([2], self.visited()[5:])
        self.assertEqual({1: UNSURE, 2: OPENED, 3: NONE}, self.states())
        self.assertEqual([(1, UNSURE, "没看清下面"), (2, OPENED, ""), (3, NONE, "")], self.rows())
        self.task.info_set.assert_any_call("进度", "新芽山谷 补 第 1/1 处宝箱")

    def test_what_was_there_once_is_gone_back_to(self):
        """头一回没开成、第二回没看清：那里明明有一个，次序反过来也一样，补的那一圈还要去。"""
        for first, second in ((chest_hands.Miss("够不着宝箱", FAILED), chest_hands.Miss("没看清下面")), (chest_hands.Miss("没看清下面"), chest_hands.Miss("旁边在打架", FAILED))):
            chest_book.FILE.unlink(missing_ok=True)
            self.flown.clear()
            self.spots, self.results = self.spots[:1], {1: [first, second, OPENED]}
            self.go()
            self.assertEqual(([1] * 3, {1: OPENED}), (self.visited(), self.states()))

    def test_it_does_not_stay_beside_the_last_mimic(self):
        """最后一处是宝箱怪：没有下一处带着走开，自己传送走、骑着停住，「正在跑开」那句也收掉。"""
        self.spots, self.results, trips = self.spots[:2], {2: [MIMIC]}, []
        visit = self.visit

        def grounded(port, eyes, one, *rest):
            got = visit(port, eyes, one, *rest)
            self.here.mounted = got != MIMIC
            return got

        def fly(region, point, label, direct):
            trips.append((label, (point.x, point.y), direct, vars(self.task).pop("_backfill_relocate", False)))
            self.here.x, self.here.y, self.here.mounted = point.x, point.y, True
            return self.fly_says
        for says, told in (((True, "已到达"), False), ((False, "传送没成"), True)):
            chest_book.FILE.unlink(missing_ok=True)
            trips.clear()
            self.task.log_info.reset_mock()
            self.task.info_set.reset_mock()
            self.fly_says = (True, "已到达")

            def leaving(region, point, label, direct):
                self.fly_says = says if label == "离开宝箱怪" else (True, "已到达")
                return fly(region, point, label, direct)
            with patch.object(chest_hands, "visit", grounded):
                self.assertEqual("", chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, leaving))
            self.assertEqual(("离开宝箱怪", (900., 1000.), False, True), trips[-1])
            status = [call.args[1] for call in self.task.info_set.call_args_list if call.args[0] == "跑图状态"]
            self.assertEqual(["宝箱怪跳出来了，正在跑开"] + ([] if told else [""]), status)
            self.assertEqual(told, any("没能从宝箱怪旁边走开，请看一眼游戏" in line for line in self.said()))

    def test_the_next_place_takes_it_away_from_a_mimic(self):
        """后面还有的，下一程的坐骑带着走开，不多传送一回。"""
        self.results = {1: [MIMIC]}
        self.go()
        self.assertEqual([1, 2, 3], self.visited())
        self.assertEqual(["宝箱怪跳出来了，正在跑开", ""], [call.args[1] for call in self.task.info_set.call_args_list if call.args[0] == "跑图状态"])

    def test_after_a_miss_in_the_air_it_teleports_first(self):
        relocated = []
        self.before = lambda one: relocated.append(vars(self.task).pop("_backfill_relocate", False))
        self.spots, self.results = self.spots[:1], {1: [chest_hands.Miss("高度不可信"), NONE]}
        self.go()
        self.assertEqual([False, True], relocated)
        self.assertFalse(vars(self.task).get("_backfill_relocate"), "看清了没有，骑得好好的：下一处近就直接飞")

    def test_on_the_ground_the_next_flight_knows_how_high_it_stands(self):
        self.spots, self.results = self.spots[:1], {1: [OPENED]}
        self.go()
        self.assertEqual(FEET[0], self.nav.exact_stood)
        self.task._mark_teleport_ground.assert_called()
        self.assertFalse(self.task._in_navigation)

    def test_a_special_one_nearby_is_not_gone_back_to(self):
        self.results = {1: [chest_hands.Miss(chest_hands.SPECIAL, again=False)]}
        self.go()
        self.assertEqual(1, self.visited().count(1))
        self.assertEqual((1, UNSURE, chest_hands.SPECIAL), self.rows()[0])
        self.task._check_kibo.assert_called()
        self.flown.clear()
        self.task._check_kibo.return_value = True                 # 「发现后」是停：跟跑图一样停在这里
        chest_book.FILE.unlink()
        self.here.x, self.here.y = 1010., 1000.
        self.assertEqual(FOUND, self.go())
        self.assertEqual([1], self.visited())
        self.task._release_forward_hard.assert_called_once()
        self.assertEqual(UNSURE, self.states()[1])

    def test_a_group_that_filled_up_is_left_alone(self):
        self.spots, self.quota = [spot(1, group=7), spot(2, 1200., group=7), spot(3, 1400., group=7)], {7: 1}
        self.results = {1: [OPENED]}
        self.go()
        self.assertEqual([1], self.visited())

    def test_a_group_that_opened_up_again_is_finished(self):
        """满了的那一组，没开成的那处回头再看原来没有：剩下的又该去了。"""
        self.spots, self.quota = [spot(1, group=7), spot(2, 1200., group=7)], {7: 1}
        self.results = {1: [chest_hands.Miss("够不着宝箱", FAILED), chest_hands.Miss("够不着宝箱", FAILED), NONE]}
        self.go()
        self.assertEqual([1, 1, 1, 2], self.visited())

    def test_at_most_four_rounds(self):
        """哪怕账一直说还有，也不能没完没了。"""
        self.spots = self.spots[:1]
        with patch.object(chest_book, "note", side_effect=OSError("满了")), patch.object(chest_hands, "_due", lambda *a, **k: list(self.spots)):
            self.go()
        self.assertEqual(4, len(self.visited()))
        self.assertTrue(any("没存下来" in line for line in self.said()))

    def test_past_four_it_starts_on_the_new_day(self):
        """3 点 50 开始：4 点以前看的记在前一天，4 点以后照新的一天从头看。"""
        self.clock = at("2026-12-24 03:50")
        early = self.clock

        def before(one):
            if one.id == 2 and self.clock == early:
                self.clock = at("2026-12-24 04:05")
        self.before = before
        self.go()
        self.assertEqual([1, 2], self.visited()[:2])
        self.assertEqual({1: NONE, 2: NONE}, self.states(early), "看见它的那一刻还没到 4 点")
        self.assertEqual({1: NONE, 2: NONE, 3: NONE}, self.states())
        self.assertEqual([1, 2, 3], sorted(self.visited()[2:]))
        self.assertTrue(any("凌晨 4 点" in line for line in self.said()))

    def past_four(self, id):
        """3 点 59 分到了这一处上空，看着看着过了 4 点。"""
        self.clock = early = at("2026-12-24 03:59")
        self.before = lambda one: setattr(self, "clock", at("2026-12-24 04:01")) if one.id == id and self.clock == early else None
        return early

    def test_the_one_it_was_looking_at_belongs_to_the_day_before(self):
        """记在新的一天，会白占那一组今天的名额，整组都不去了。"""
        self.spots, self.quota = [spot(1, group=7), spot(2, 1200., group=7)], {7: 1}
        for ends in ([chest_hands.Miss("够不着宝箱", FAILED, again=False)], [chest_hands.Paid()], [chest_hands.Spend(True)], [OPENED]):
            early = self.past_four(1)
            self.results = {1: ends}
            with patch.object(chest_hands, "_order", side_effect=chest_hands._order) as order:
                self.go()
            self.assertIn(1, self.states(early), ends)
            self.assertNotEqual("", self.states(early)[1])
            if isinstance(ends[0], (chest_hands.Paid, chest_hands.Spend)):
                self.assertEqual({}, self.states())
            else:
                self.assertEqual({1, 2}, {one.id for one in order.call_args_list[1].args[1]}, "新的一天两处都还在")
            chest_book.FILE.unlink()
            self.flown.clear()
            self.task._run_summary = RunSummary()

    def test_a_flight_that_failed_across_four_is_flown_again(self):
        self.spots = self.spots[:1]
        early = self.clock = at("2026-12-24 03:59")
        says = iter([(False, "补飞受阻"), (True, "已到达")])

        def fly(region, point, label, direct):
            self.flown.append(label)
            self.clock = at("2026-12-24 04:01")
            return next(says)
        with patch.object(chest_hands, "visit", self.visit):
            chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, fly)
        self.assertEqual(({}, {1: NONE}), (self.states(early), self.states()), "传送走再来的那回已经是新的一天")

    def test_both_flights_failed_and_four_passed_meanwhile(self):
        """没飞到的照出发的那一刻算：第二回 4 点以前出发、4 点以后才说没飞到，记在前一天。"""
        self.spots, times = self.spots[:1], iter(["2026-12-24 03:59", "2026-12-24 04:01"])
        early = self.clock = at("2026-12-24 03:58")
        says = iter([(False, "补飞受阻"), (False, "补飞受阻"), (True, "已到达")])

        def fly(region, point, label, direct):
            self.clock = at(next(times, "2026-12-24 04:05"))
            return next(says)
        with patch.object(chest_hands, "visit", self.visit):
            chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, fly)
        self.assertEqual(({1: UNSURE}, {1: NONE}), (self.states(early), self.states()))

    def test_four_strikes_on_the_very_last_one(self):
        """最后一处看着看着过了 4 点：也要照新的一天从头看，不能就这样结束。"""
        self.past_four(3)
        self.go()
        self.assertEqual([1, 2, 3], self.visited()[:3])
        self.assertEqual([1, 2, 3], sorted(self.visited()[3:]))
        self.assertEqual({1: NONE, 2: NONE, 3: NONE}, self.states())
        self.assertTrue(any("照新的一天接着看" in line for line in self.said()))

    def test_what_was_opened_before_four_still_counts(self):
        self.past_four(3)
        self.results = {1: [OPENED, NONE], 2: [OPENED, NONE]}
        self.go()
        summary = self.task._run_summary
        self.assertIn("开了 2 个，4 处今天没有", summary.headline({"xysg": "新芽山谷"}))
        lines = [line for line in summary.lines({}, {}) if line.startswith("- 宝箱 1（")]
        self.assertEqual(["开了", "今天没有"], [line.rsplit("：", 1)[1] for line in lines])

    def test_places_it_does_not_go_to_are_written_once(self):
        self.spots.append(spot(4, 1300., kind=MAYBE, flee=False))
        self.closed.side_effect = lambda ground, one, *a: chest_pick.NO_FOOT if one.id == 2 else ""
        self.past_four(3)
        self.go()
        self.assertEqual([2], sorted(id for id, state, _ in self.rows() if not state))

    def test_only_starts_over_once(self):
        days = iter(range(1, 60))
        self.before = lambda one: setattr(self, "clock", at(f"2026-11-{1 + next(days) % 28:02d} 09:00"))
        self.go()
        self.assertLessEqual(len(self.visited()), 2)
        self.assertIn("过了凌晨 4 点，宝箱换了一批，这回先到这里", self.said()[-1])

    def test_taking_the_yes_back_stops_it(self):
        self.before = lambda one: setattr(self.given, "return_value", False)
        self.assertEqual("你收回了「捡宝箱」的同意", self.go())
        self.assertEqual([1], self.visited())
        self.assertEqual({"xysg": 2}, self.task._run_summary.chest_left)

    def test_another_server_stops_it(self):
        self.before = lambda one: setattr(self.task, "_game_lang", "ja")
        self.assertIn("日服", self.go())
        self.assertEqual([1], self.visited())

    def test_a_paid_screen_stops_everything(self):
        self.results = {1: [chest_hands.Paid()]}
        self.assertIn("付费", self.go(("xysg", "fls")))
        self.assertEqual([1], self.visited())
        self.assertEqual({1: UNSURE}, self.states())
        self.assertFalse(self.task._in_navigation)

    def test_something_that_costs_ends_the_chests_only(self):
        """蛋还可以接着捡：不算整趟停下，也不再开别的宝箱。"""
        self.results = {1: [chest_hands.Spend(True)]}
        self.assertEqual("", self.go())
        self.assertEqual("", self.go(), "换一张图也不再开")
        self.assertEqual([1], self.visited())
        self.assertIn("这里的宝箱要花东西才能开，没有开。这一趟不再捡宝箱", self.said())
        self.assertIn("花东西", self.task._run_summary.chest_shut)
        self.assertEqual({1: FAILED}, self.states())

    def test_a_box_that_will_not_close_stops_everything(self):
        self.results = {1: [chest_hands.Spend(False)]}
        self.assertTrue(self.go())

    def test_stopping_is_not_written_down(self):
        from ok.task.exceptions import TaskDisabledException
        from src.kibo.game_launcher import LaunchPaused
        for stop in (TaskDisabledException("停"), LaunchPaused("要登录"), work.SignedOut("号被退出来了")):
            self.flown.clear()
            self.results = {1: [stop]}
            with self.assertRaises(type(stop)):
                self.go()
            self.assertEqual({}, self.states())
            self.assertFalse(self.task._in_navigation)
            self.assertEqual({"xysg": 3}, self.task._run_summary.chest_left)

    def test_a_pause_goes_back_to_the_same_place(self):
        self.results = {1: [work.Halted("你按了暂停")] * 3 + [OPENED]}
        waits = iter([True, True, False] * 3)
        relocated = []
        self.before = lambda one: relocated.append(vars(self.task).pop("_backfill_relocate", False))
        with patch.object(chest_hands, "_paused", lambda task: next(waits, False)):
            self.go()
        self.assertEqual([1, 1, 1, 1, 2, 3], self.visited(), "暂停几回都不算没弄成")
        self.assertEqual(OPENED, self.states()[1])
        self.assertTrue(relocated[1], "暂停的时候人可能被用户挪过：高度重新定")
        self.task._release_all.assert_called()

    def test_a_pause_that_is_already_over_goes_back_too(self):
        """停在取画面里，点了继续才往下走：这时候已经没停着了，不能当成叫停。"""
        self.results = {1: [work.Halted("你按了暂停"), OPENED]}
        self.assertEqual("", self.go())
        self.assertEqual([1, 1, 2, 3], self.visited())

    def test_paused_on_the_ground_it_takes_off_from_there(self):
        """站在地上暂停的：停在半空时的旧高度账不能用，按脚下的地面起飞；他可能走开了，也不当还站在箱子旁边。"""
        halt = work.Halted("你按了暂停")
        halt.state = FAILED                                          # 假的落地照它把人放到地上
        self.spots, self.results, self.nav.exact_stood, marked, stood = self.spots[:1], {1: [halt, NONE]}, "上一处", [], []
        self.task._mark_teleport_ground.side_effect = lambda here: marked.append(here.mounted)
        self.before = lambda one: (marked.append("到了"), stood.append(self.nav.exact_stood), setattr(self.nav, "exact_stood", "上一处"))
        self.go()
        self.assertEqual(["到了", False, "到了"], marked)
        self.assertEqual(["上一处", None], stood)
        self.assertFalse(vars(self.task).get("_backfill_relocate"))

    def test_switching_away_goes_back_to_the_same_place(self):
        """自己的桌面：他切走了，等他回来，这一处从头来，不占回数，整趟不停。按过 F 的记号还在。"""
        self.task._require_front = Mock()
        self.results = {1: [work.Away(work.AWAY)] * 4 + [OPENED], 2: [work.Halted("按到一半，" + work.AWAY + "。"), NONE]}
        self.before = lambda one: vars(self.task).setdefault("_chest_pressed", {}).setdefault(("xysg", one.id), (one.x, one.y, 1e12)) if one.id == 2 else None
        self.assertEqual("", self.go())
        self.assertEqual([1, 1, 1, 1, 1, 2, 2, 3], self.visited())
        self.assertEqual(({1: OPENED, 2: NONE, 3: NONE}, 5), (self.states(), self.task._require_front.call_count))
        self.assertIn(("xysg", 2), self.task._chest_pressed)

    def test_another_halt_ends_the_trip_with_its_own_words(self):
        self.results = {1: [work.Halted("游戏不在后台桌面的最前面了，已经停手。")]}
        self.assertEqual("游戏不在后台桌面的最前面了，已经停手。", self.go())
        self.assertEqual({}, self.states())

    def test_a_hiccup_only_costs_this_one(self):
        from ok.task.exceptions import CaptureException
        self.results = {1: [CaptureException("没有画面")], 2: [RuntimeError("助手没回话")]}
        self.go()
        self.assertEqual({1: UNSURE, 2: UNSURE, 3: NONE}, self.states())

    def test_places_it_cannot_fly_to(self):
        self.fly_says = False, "补飞受阻"
        self.go()
        self.assertEqual({1: UNSURE, 2: UNSURE, 3: UNSURE}, self.states())
        self.assertEqual(9, len(self.flown), "每处传送走再来一回；一圈完了各再去一回，那回不再多试")

    def test_not_getting_there_is_tried_once_more_by_teleport(self):
        """2026-12-24 实机：上一处刚开完，窄地方召不出坐骑、半路卡住，一口气漏了三处。传送走再来，不占看两回的名额，也不把旁边那一处连累掉。飞不进去的不重来。"""
        for why, flights in (("此处无法上坐骑", 3), ("在空气墙围住的地方里，飞不进去", 1), ("边界或禁飞区限制", 1)):
            chest_book.FILE.unlink(missing_ok=True)
            self.spots, self.results, self.task._backfill_relocate, trips = self.spots[:1], {1: [chest_hands.Miss("高度不可信"), NONE]}, False, []

            def fly(region, point, label, direct):
                trips.append((vars(self.task).pop("_backfill_relocate", False), list(self.task._backfill_blocked)))
                if len(trips) == 1:
                    self.task._backfill_blocked.append((region, (point.x, point.y)))
                    return False, why
                return True, "已到达"
            with self.subTest(why), patch.object(chest_hands, "visit", self.visit), patch.object(chest_hands, "_due", lambda task, region, tried, more, again, real=chest_hands._due: () if tried else real(task, region, tried, more, again)):
                chest_hands.trip(self.task, ["xysg"], self.nav, lambda: self.here, fly)
                self.assertEqual([(False, []), (True, []), (True, [])][:flights], trips)
                self.assertEqual({1: NONE if flights > 1 else UNSURE}, self.states())

    def test_no_foothold_on_this_machine_means_not_going(self):
        self.closed.side_effect = lambda ground, one, *a: chest_pick.NO_FOOT if one.id == 2 else ""
        self.go()
        self.assertEqual([1, 3], self.visited())
        self.assertIn((2, "", chest_pick.NO_FOOT), self.rows())

    def test_a_mimic_with_no_way_out_is_left_by_teleport(self):
        """旁边没有路跑的也去看：真是宝箱怪，就不去骑了，直接开大地图传送走（打着的时候也传得走，2026-12-24 实机）。"""
        self.spots = [spot(1), spot(2, 1200., kind=MAYBE, flee=False), spot(3, 1300., kind=MAYBE), spot(4, 1400., kind=MIMIC_ONLY)]
        self.ways.side_effect = lambda ground, one, *a: () if one.id == 3 else (90.,)
        self.go()
        self.assertEqual([1, 2, 3], self.visited(), "稳是宝箱怪的才不去")
        for ways, away in (((), True), ((90.,), False)):
            chest_book.FILE.unlink(missing_ok=True)
            self.spots, self.results, self.task._backfill_relocate, trips = [spot(1, kind=MAYBE), spot(2, 1300.)], {1: [MIMIC]}, False, []
            self.ways.side_effect = lambda ground, one, *a: ways
            self.before = lambda one: trips.append((one.id, vars(self.task).pop("_backfill_relocate", False)))
            self.here.x, self.here.y = self.spots[0].x, self.spots[0].y
            with self.subTest(ways=ways):
                self.go()
                self.assertEqual([(1, False), (2, away)], trips[:2])

    def test_hitting_and_catching_are_not_written_yet(self):
        for name in ("打掉", "抓", "乱写的", None):
            self.task.config[module.ON_MIMIC] = name
            self.assertEqual("leave", chest_hands.mimic(self.task))

    def test_looking_again_at_the_unclear_ones(self):
        """一处没看的都没有了，页面还叫它来：是点了「再去看看」。"""
        for id, state in ((1, UNSURE), (2, FAILED), (3, NONE)):
            chest_book.note("xysg", id, state, at("2026-12-24 08:00"))
        self.go()
        self.assertEqual([1, 2], sorted(self.visited()))

    def test_named_places_only(self):
        """实机试验：只去点名的几处，今天看过的也再去。"""
        chest_book.note("xysg", 2, NONE, at("2026-12-24 08:00"))
        self.task.chest_only = 2,
        with patch.object(chest_book, "READY", False):
            self.go()
        self.assertEqual([2], self.visited())

    def test_the_whole_way_with_a_world_that_moves(self):
        """不换掉落地那一段，从飞到记账走一遍。"""
        self.spots = self.spots[:1]

        def fly(*_):
            world.riding, world.down, world.z = True, False, TOP + 15.
            return True, "已到达"
        for result, state, pressed in ((lambda *a: OPENED, OPENED, [BOX]), (lambda *a: MIMIC, MIMIC, [BOX])):
            world = World(5)
            world.stood = None
            state_now = lambda: NS(located=True, region="xysg", x=world.x, y=world.y, mounted=world.riding)
            with patch.object(chest_hands, "result", result), patch.object(chest_hands, "ChestHands", return_value=world):
                self.assertEqual("", chest_hands.trip(self.task, ["xysg"], self.nav, state_now, fly))
            self.assertEqual((state, pressed, FEET[0]), (self.states()[1], world.pressed, self.nav.exact_stood))
            chest_book.FILE.unlink()

    def test_the_second_flight_measures_the_height_from_the_start(self):
        """到了上空误差已经有 4 米多的（101101）、就地往下降碰到树顶的：下一程先传送走，飞第二回，这回看清是空的就记「没有」。"""
        self.spots = self.spots[:1]
        for sure, high in ((4.2, 15.), (1.5, 20.)):
            with self.subTest(sure=sure):
                world, relocated = World(5, chest=False, winged=False, sure=sure, stood=None), []
                world.height, lift, judge = lambda: world.z, world.lift, Eyes().judge
                world.lift = lambda way, seconds: lift(way, seconds) or bool(world.log) and way < 0

                def fly(*_):
                    relocated.append(vars(self.task).pop("_backfill_relocate", False))
                    world.riding, world.down, world.z = True, False, TOP + high
                    if len(relocated) > 1:
                        world.sure = 3.5
                    return True, "已到达"
                eyes = Eyes()
                eyes.judge = lambda *a: judge(*a) if len(relocated) > 1 else ("没看清", None)
                with patch.object(chest_hands, "ChestHands", return_value=world), patch.object(chest_hands, "eyes", lambda: eyes):
                    self.assertEqual("", chest_hands.trip(self.task, ["xysg"], self.nav, lambda: NS(located=True, region="xysg", x=world.x, y=world.y, mounted=world.riding), fly))
                self.assertEqual(([False, True], {1: NONE}), (relocated, self.states()))
                chest_book.FILE.unlink()

    def test_seen_the_first_time_and_gone_the_second_is_unclear(self):
        """2026-12-24 实机（100906）：第一回看到有，第二回没看见，记成了「今天没有」。"""
        def glimpse(port, eyes, one, *rest):
            port.seen = not self.flown[1:]
            if port.seen:
                raise chest_hands.Miss("降的时候看不到宝箱了，没有下去")
            return NONE
        self.spots, self.visit = self.spots[:1], glimpse
        self.go()
        self.assertEqual({1: UNSURE}, self.states())
        self.assertEqual(chest_hands.FLICKER, self.rows()[0][2])

    def test_what_was_seen_yesterday_says_nothing_about_today(self):
        """过了凌晨 4 点换了一批：昨天看到过、今天空着的，就是今天没有。"""
        self.clock = at("2026-12-24 03:50")

        def glimpse(port, eyes, one, *rest):
            port.seen = self.clock < at("2026-12-24 04:00")
            if port.seen:
                self.clock = at("2026-12-24 04:10")
                raise chest_hands.Miss("到了上面，没看清有没有", again=False)
            return NONE
        self.spots, self.visit = self.spots[:1], glimpse
        self.go()
        self.assertEqual({1: NONE}, self.states(at("2026-12-24 05:00")))

    def test_lands_somewhere_else_after_falling_short(self):
        """落到树底下够不着的，再来就换一处落，补的那一圈也不回去。别的缘故没弄成的，和落脚点没关系，不换。"""
        feet, tried = ((1., 0., TOP), (2., 0., TOP), (3., 0., TOP)), []
        self.beside.return_value, self.spots = feet, self.spots[:1]

        def fails(why):
            def go(port, eyes, one, places, *rest):
                tried.append(places)
                raise chest_hands.Miss(why, FAILED)
            return go
        self.visit = fails(chest_hands.TOO_FAR)
        self.go()
        self.assertEqual([feet, (*feet[1:], feet[0]), (feet[2], feet[0], feet[1])], tried)
        tried.clear()
        chest_book.FILE.unlink()
        self.visit = fails("旁边在打架，或者看不清，没有按")
        self.go()
        self.assertEqual([feet] * 3, tried)

    def test_the_same_flicker_twice_is_enough(self):
        """两回都没看清的，一圈完了不再去：只闪了一眼的多半是认错，别的再去也一样。"""
        def glimpse(port, eyes, one, *rest):
            port.seen = not self.flown[1:] or always
            if port.seen:
                raise chest_hands.Miss(first)
            return NONE
        self.spots, self.visit = self.spots[:1], glimpse
        for first, always, times in ((chest_hands.FLICKER, True, 2), (chest_hands.FLICKER, False, 2), ("降的时候看不到宝箱了，没有下去", False, 2)):
            self.flown.clear()
            chest_book.FILE.unlink(missing_ok=True)
            self.go()
            self.assertEqual((times, {1: UNSURE}), (len(self.flown), self.states()), (first, always))

    def test_unclear_is_flown_to_once(self):
        """没看清的只飞一回，也不传送走；高度算不准的照旧再飞一回。高度账已经不可信的，下一处先传送走。"""
        unseen = lambda why, adrift=False: chest_hands.Unseen(why, again=False, adrift=adrift)
        relocated, start = [], (self.here.x, self.here.y)
        self.before = lambda one: relocated.append(vars(self.task).pop("_backfill_relocate", False))
        for miss, flown, away in ((unseen(chest_hands.UNCLEAR), [1, 2], [False] * 2), (unseen(chest_hands.FLICKER), [1, 2], [False] * 2),
                                  (unseen(chest_hands.UNCLEAR, True), [1, 2], [False, True]), (chest_hands.Miss(chest_hands.LOST_HEIGHT), [1, 1, 2], [False, True, True])):
            with self.subTest(why=str(miss)):
                self.flown.clear()
                relocated.clear()
                self.here.x, self.here.y = start
                chest_book.FILE.unlink(missing_ok=True)
                self.spots, self.results = self.spots[:2], {1: [miss, miss]}
                self.go()
                self.assertEqual((flown, away), (self.visited(), relocated))
                self.assertEqual(UNSURE, self.states()[1])

    def quota_of(self, many, *states):
        """一组几处，名额 many 个，每处依次怎样（一次一次的结果）。"""
        self.spots, self.quota = [spot(id, 1000. + 100 * id, group=7) for id in range(1, len(states) + 1)], {7: many}
        self.results = dict(enumerate(states, 1))
        self.flown.clear()
        self.here.x, self.here.y = 1010., 1000.
        chest_book.FILE.unlink(missing_ok=True)

    def test_the_one_that_has_to_be_there_is_looked_at_once_more(self):
        """名额 2 个，开了 1 个，说不清的只剩 1 处：一圈走完再去看一次，只一次。说不准的不补。"""
        unseen = lambda why=chest_hands.UNCLEAR: chest_hands.Unseen(why, again=False)
        self.quota_of(2, [OPENED], [NONE], [unseen(), OPENED])
        self.go()
        self.assertEqual(([1, 2, 3, 3], OPENED), (self.visited(), self.states()[3]))
        self.quota_of(2, [OPENED], [unseen()], [unseen()])
        self.go()
        self.assertEqual(3, len(self.visited()), "两处里有一处有：不知道是哪一处，不补")
        self.assertEqual([chest_hands.UNCLEAR] * 2, [why for _, state, why in self.rows() if state == UNSURE][-2:])
        self.quota_of(2, [OPENED], [NONE], [unseen()])
        self.go()
        self.assertEqual([1, 2, 3, 3], self.visited(), "再去一次还是没看清，就到这里")
        self.assertEqual((3, UNSURE, f"{chest_hands.UNCLEAR}。{chest_hands.OWED}"), self.rows()[-1])
        self.assertEqual(f"{chest_hands.UNCLEAR}。{chest_hands.OWED}", chest_book.known("xysg", self.clock)[2].why)

    def test_a_quota_that_does_not_add_up_sends_nobody(self):
        """名额比说不清的还多：多半是有人先开过几个，或者有一处「没有」看错了。只记进记录，不照它多跑，也不写那句话。"""
        self.quota_of(3, [OPENED], [NONE], [chest_hands.Unseen(chest_hands.UNCLEAR, again=False)])
        self.go()
        self.assertEqual([1, 2, 3], self.visited())
        self.assertEqual((3, UNSURE, chest_hands.UNCLEAR), self.rows()[-1])
        self.task._recorder.flight.assert_any_call(chest_over={7: 2.})

    def test_owed_but_no_use_going_back(self):
        """头上有树的、旁边有特殊奇波的，再去也一样：不补，只在缘故里写一句。去不了的算进分母。"""
        for why in (chest_hands.LEAVES, chest_hands.SPECIAL):
            self.quota_of(2, [OPENED], [NONE], [chest_hands.Miss(why, again=False)])
            self.go()
            self.assertEqual([1, 2, 3], self.visited(), why)
            self.assertEqual((3, UNSURE, f"{why}。{chest_hands.OWED}"), self.rows()[-1])
        for shut in ({"closed": "在首领圈里"}, {}):                       # 随包写着去不了的；这台电脑上算出来去不了的
            self.quota_of(2, [OPENED], [NONE], [chest_hands.Unseen(chest_hands.UNCLEAR, again=False)])
            self.spots.append(spot(4, 1900., group=7, **shut))
            self.closed.side_effect = lambda ground, one, *rest: "旁边没有落脚的地方" if one.id == 4 else ""
            self.go()
            self.assertEqual([1, 2, 3], self.visited())
            self.assertNotIn(chest_hands.OWED, "".join(why for *_, why in self.rows()))

    def test_the_one_that_was_pressed_is_not_called_owed(self):
        """按过 F、没看清开没开到的，多半已经开了：不因为名额多飞，也不叫用户去找它。重开过软件的，照账上的缘故认。"""
        blind, visit = "按了 F，没看清怎么样", self.visit

        def pressing(port, eyes, one, *rest):
            port.tapped |= one.id == 3
            return visit(port, eyes, one, *rest)
        self.quota_of(2, [OPENED], [NONE], [chest_hands.Miss(blind, again=False), chest_hands.Unseen(chest_hands.UNCLEAR, again=False)])
        with patch.object(self, "visit", pressing):
            self.go()
        self.assertEqual([1, 2, 3, 3], self.visited(), "没弄成的照旧再去一次，不去第三次")
        self.assertEqual((3, UNSURE, chest_hands.UNCLEAR), self.rows()[-1])
        self.quota_of(2, [OPENED], [NONE], [NONE])
        vars(self.task).pop("_chest_pressed")
        for id, state, why in ((1, OPENED, ""), (3, UNSURE, blind)):
            chest_book.note("xysg", id, state, self.clock, why)
        self.go()
        self.assertEqual(([2], blind), (self.visited(), chest_book.known("xysg", self.clock)[2].why))

    def test_stopped_half_way_nothing_is_worked_out(self):
        self.quota_of(2, [OPENED], [NONE], [chest_hands.Unseen(chest_hands.UNCLEAR, again=False)], [BackfillEnd("停")])
        self.assertEqual("停", self.go())
        self.assertEqual([1, 2, 3, 4], self.visited())
        self.assertNotIn(chest_hands.OWED, "".join(why for *_, why in self.rows()))

    def test_leaves_over_it_are_looked_at_once(self):
        self.spots, self.results = self.spots[:1], {1: [chest_hands.Miss(chest_hands.LEAVES, again=False)]}
        self.go()
        self.assertEqual((1, {1: UNSURE}), (len(self.flown), self.states()))

    def test_the_side_away_from_the_kibo(self):
        self.task._colony_points = lambda region: [(1010., 1000.), (3000., 3000.)]
        self.go()
        self.assertEqual([(1010., 1000.), (3000., 3000.)], self.beside.call_args.args[4])


if __name__ == "__main__":
    unittest.main()
