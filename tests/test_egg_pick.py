"""把蛋捡起来：飞到正上方、降下去、下坐骑、看准了是蛋才按 F、把「获得」关掉。用一个会动的小世界试，不碰游戏。"""
import itertools
import math
import random
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import egg_pick, look_down
from src.kibo.spot_approach import press_seconds

SCALE, TOP = .2563, 100.
NEST = NS(id=7, x=1000., y=1000., height=TOP)


class World:
    """蛋窝在石头顶上，石头半径 3 米，旁边是 60 米的平地；窝有一圈边，落在离蛋 1.2 米以外就是落在窝外面，够不着蛋。
    骑着压到底，坐骑身子大，会被蛋和窝边顶到一旁；蛋在背后时不给提示。这两样都是 2026-12-22 实机看到的。
    定位总是偏一米左右，速度、转向也不完全准；镜头压到底时，画面上的蛋图标按另一只坐骑的镜头远近画。"""
    TREE = None                # (离蛋多远, 顶多高)：到这么近之前要高过它，不然走不动
    WRONG = 0.                 # 推算的高度比真的高多少
    REACH = 1.2                # 离蛋多近才给提示
    HIGHEST = 8.               # 最多从多高下坐骑。没有摔落伤害，只是越高掉得越偏

    def __init__(self, seed=1, away=40., egg="普通奇波蛋·风", rows=("神秘的蛋？？", "灌木")):
        self.r = random.Random(seed)
        self.x, self.y = 1000 + self.r.uniform(-away, away), 1000 + self.r.uniform(-away, away)
        self.z, self.yaw_true = TOP + self.r.uniform(4, 25), self.r.uniform(0, 360)
        self.off = self.r.uniform(-3, 3), self.r.uniform(-3, 3)          # 定位偏多少（像素）
        self.behind, self.blind = self.r.uniform(3., 6.), .25            # 这只坐骑的镜头离人多远；有多大可能读不出米数
        self.riding, self.down, self.egg, self.rows, self.shown = True, False, egg, rows, None
        self.t, self.pressed, self.said, self.low, self.calm, self.dived = 0., [], [], False, 0., 0.
        self.speed, self.fall = self.r.uniform(8.2, 9.8), self.r.uniform(9., 10.2)
        self.facing, self.steps = self.r.uniform(0, 360), 0                 # 下来以后人朝哪，和镜头没关系

    def gap(self):
        return math.dist((self.x, self.y), (1000, 1000)) * SCALE

    def floor(self):
        return TOP if self.gap() < 3. else 60.

    # ---- 眼睛 ----
    def where(self):
        return round(self.x + self.off[0]), round(self.y + self.off[1])

    def yaw(self):
        return (self.yaw_true + self.r.uniform(-5, 5)) % 360

    def height(self):
        return self.z + self.dived + self.WRONG + self.r.uniform(-1.5, 1.5)    # 低着头往下扎的那几米，按键推不出来

    def marks(self):
        far = [(-.3, -.25, 86)]                                          # 旁边另一个巢
        if not self.egg or not self.riding or not self.down:
            return far
        a = math.radians(self.yaw_true)
        east, south = (1000 - self.x) * SCALE, (1000 - self.y) * SCALE
        ahead, right, below = east * math.sin(a) - south * math.cos(a), east * math.cos(a) + south * math.sin(a), self.z - TOP
        with patch.object(look_down, "BEHIND_M", self.behind):
            u, v = look_down.project(right, ahead, below)
        size = math.hypot(u / .578, v / .325)                             # 出了椭圆就停在椭圆上
        u, v = (u / size, v / size) if size > 1 else (u, v)
        metres = int(math.hypot(right, ahead, below))
        return [(u, v, metres if metres and self.r.random() > self.blind else None), *far]

    def mounted(self):
        return self.riding

    def offers(self):
        if self.riding or self.gap() > self.REACH or abs(self.z - TOP) > 1.5:
            return []
        egg = math.degrees(math.atan2(1000 - self.x, self.y - 1000))
        if self.gap() > .3 and abs((egg - self.facing + 180) % 360 - 180) > 110:
            return []
        return [row for row in self.rows if self.egg or "蛋" not in row]

    def reward(self):
        if not self.shown or self.t < self.shown[0]:
            return None
        return self.shown[1] if self.t > self.shown[0] + .4 else ""          # 「获得！」先出来，蛋名晚一点

    # ---- 手 ----
    def seconds(self, way, metres):
        return press_seconds(metres, 9.8)

    def turn(self, degrees):
        self.yaw_true = (self.yaw_true + degrees) % 360

    def look_down(self):
        self.down = True

    def go(self, metres, drop=0.):
        a = math.radians(self.yaw_true)
        for _ in range(20):                    # 一小段一小段走，撞上石头、树就停
            x, y = self.x + math.sin(a) * metres / 20 / SCALE, self.y - math.cos(a) * metres / 20 / SCALE
            gap = math.dist((x, y), (1000, 1000)) * SCALE
            wall = TOP if gap < 3. else self.TREE[1] if self.TREE and gap < self.TREE[0] else -math.inf
            if self.z < wall - .3:
                self.low = True
                return
            self.x, self.y = x, y
            self.z = max(self.floor(), self.z - drop / 20)

    def forward(self, seconds):
        self.t += seconds
        assert self.riding, "下来以后窝边挡着，走不过去"
        far, before = self.travel(seconds, self.speed), self.z
        share = self.r.uniform(.28, .42) if self.down else 1.                # 低着头往前飞，多半是往下扎
        self.go(far * share, far * .94 if self.down else 0.)
        self.dived += before - self.z

    @staticmethod
    def travel(seconds, speed):
        ramp = speed ** 2 / 20
        return 20 * seconds ** 2 if seconds < speed / 20 else ramp + (seconds - speed / 20) * speed

    def lift(self, way, seconds):
        self.t += seconds
        want = self.z + way * self.travel(seconds, self.fall)
        self.z = max(self.floor() + 1., want)
        if self.z > want and self.gap() < 3.:                                # 碰着蛋、窝边了：滑到一旁
            a, far = self.r.uniform(0, 2 * math.pi), self.r.uniform(1.3, 2.4) / SCALE
            self.x, self.y = self.x + far * math.sin(a), self.y + far * math.cos(a)
        return self.z > want

    def gave_up(self):
        return False

    def dismount(self):
        high = self.z - self.floor()
        assert high < self.HIGHEST, "太高了，会掉偏"
        a, far = self.r.uniform(0, 2 * math.pi), .1 * high * self.r.random() / SCALE
        self.x, self.y = self.x + far * math.sin(a), self.y + far * math.cos(a)
        self.riding, self.z, self.calm = False, self.floor(), self.t + .8

    def face(self, way):
        """原地朝镜头的哪边点一下：人转过去，也往那边挪一点。窝边挡着走不出去。"""
        assert not self.riding
        self.t, self.steps, self.facing = self.t + .1, self.steps + 1, (self.yaw_true + way) % 360
        a, far = math.radians(self.facing), self.r.uniform(.2, .5) / SCALE
        x, y = self.x + far * math.sin(a), self.y - far * math.cos(a)
        if self.gap() > 1.2 or math.dist((x, y), (1000, 1000)) * SCALE < 1.2:
            self.x, self.y = x, y

    def clear(self):
        return False

    def take(self):
        self.pressed.append(self.offers()[0])
        if "蛋" in self.pressed[-1] and self.t >= self.calm:              # 刚下来还没站稳，按了没用
            self.shown, self.egg = (self.t + 3., self.egg), None

    def close(self):
        assert self.reward() is not None, "没有「获得」的时候不能按 Esc，会打开主菜单"
        self.shown = None

    def sleep(self, seconds):
        self.t += seconds

    def say(self, text):
        self.said.append(text)

    def note(self, **fields):
        pass

    def still(self, name):
        pass


class Guarded(World):
    """旁边有奇波追着打：打着的时候按 F，捡的动作会被撞断。since：几时开始有人打；knocked：打完人离开了蛋巢。"""

    def __init__(self, seed=1, since=0., knocked=False, able=True, **more):
        super().__init__(seed, **more)
        self.since, self.knocked, self.able, self.beaten = since, knocked, able, 0

    def beset(self):
        return not self.riding and not self.beaten and self.t >= self.since

    def clear(self):
        if not self.able or not self.beset():
            return False
        self.t, self.beaten = self.t + 8., 1
        self.x += 6. / SCALE * self.knocked
        return True

    def take(self):
        if self.beset():
            self.pressed.append(self.offers()[0])
        else:
            super().take()


class OverTests(unittest.TestCase):
    """停到正上方：走一步等人停稳，光转镜头不用等满。"""

    def hands(self, seed, **more):
        """(每一下做的什么, 做的时候几点, 做完几点)。"""
        world, did = World(seed), []
        for name in ("turn", "forward", "lift"):
            def act(*args, name=name, real=getattr(world, name)):
                began, out = world.t, real(*args)
                did.append((name, began, world.t))
                return out
            setattr(world, name, act)
        for name, value in more.items():
            setattr(world, name, value)
        egg_pick._over(world, (NEST.x, NEST.y), NEST.height, SCALE)
        return world, did

    def test_only_the_camera_turned_so_it_goes_on_at_once(self):
        """转完马上按前进；往前、升降以后照旧等满，不然是照还在滑的位置走下一步。"""
        turns = 0
        for seed in range(60):
            world, did = self.hands(seed)
            self.assertLess(world.gap(), 4., seed)
            for (what, _, end), (then, began, _) in zip(did, did[1:]):
                waited = began - end
                if (what, then) == ("turn", "forward"):
                    turns += 1
                    self.assertAlmostEqual(egg_pick.TURNED_S, waited, 6, (seed, what, then))
                else:
                    self.assertGreaterEqual(waited, egg_pick.CALM_S - 1e-6, (seed, what, then))
        self.assertGreater(turns, 40)

    def test_turned_and_then_not_forward_waits_it_out(self):
        """转完看清位置，却要升降了：补满再按，升降那一下要拿画面认有没有碰着东西。"""
        steps = iter((("turn", 30.), ("up", .5), ("turn", 30.), ("forward", .3), ("there", 0.)))
        with patch.object(egg_pick.Approach, "step", lambda *_: next(steps)):
            _, did = self.hands(3)
        (_, _, turned), (up, began, _), *_ = did
        self.assertEqual("lift", up)
        self.assertGreaterEqual(began - turned, egg_pick.CALM_S - 1e-6)


class GuardedTests(unittest.TestCase):
    """2026-12-25 主人问的：捡蛋会进战斗，进了战斗按 F 没用。"""

    def test_beaten_first_and_then_picked(self):
        got = 0
        for seed in range(20):
            world = Guarded(seed)
            try:
                egg = egg_pick.pick(world, NEST, SCALE)
            except egg_pick.Miss:                       # 偶尔落到窝外面，和没人守着的一样
                continue
            got += 1
            self.assertEqual(("普通奇波蛋·风", 1, 1), (egg, world.beaten, len(world.pressed)), "打掉了才按，一下就捡到")
        self.assertGreaterEqual(got, 17)

    def test_knocked_out_of_the_first_press(self):
        """按下去的那一刻才被打：没捡成，打掉它，再按。"""
        world = Guarded(3)
        real, world.since = world.take, math.inf

        def take():
            if not world.pressed:
                world.since = world.t
            real()
        world.take = take
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
        self.assertEqual((1, 2), (world.beaten, len(world.pressed)))

    def test_away_from_the_nest_afterwards(self):
        world = Guarded(3, knocked=True)
        with self.assertRaises(egg_pick.Miss) as got:
            egg_pick.pick(world, NEST, SCALE)
        self.assertEqual((egg_pick.STRAYED, True, []), (str(got.exception), got.exception.extra, world.pressed))

    def test_left_alone_nothing_is_pressed(self):
        world = Guarded(3)
        world.clear = Mock(side_effect=egg_pick.Miss("被奇波缠住了，没捡成"))
        with self.assertRaisesRegex(egg_pick.Miss, "缠住"):
            egg_pick.pick(world, NEST, SCALE)
        self.assertEqual([], world.pressed)

    def test_switched_off_it_presses_as_before(self):
        world = Guarded(3, able=False)
        with self.assertRaises(egg_pick.Miss) as got:
            egg_pick.pick(world, NEST, SCALE)
        self.assertEqual((egg_pick.SILENT[1], egg_pick.TAKES), (str(got.exception), len(world.pressed)))


class PickTests(unittest.TestCase):
    def miss(self, world, nest=NEST):
        with self.assertRaises(egg_pick.Miss) as got:
            egg_pick.pick(world, nest, SCALE)
        return got.exception

    def test_picks_the_egg_from_any_side(self):
        slow = missed = 0
        for seed in range(200):
            world = World(seed)
            try:
                self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE), seed)
            except egg_pick.Miss as miss:
                missed += 1
                self.assertFalse(miss.gone, "蛋明明在，图标也看得见")
                continue
            self.assertEqual({"神秘的蛋？？"}, set(world.pressed))
            self.assertIsNone(world.shown, "「获得」没有关掉")
            self.assertFalse(world.low, "比石头顶矮还往里走，撞上了")
            slow = max(slow, world.t)
        self.assertLessEqual(missed, 2)                       # 偶尔落到窝外面，再来一次就是
        self.assertLess(slow, 45)

    def test_a_wrong_height_does_not_hide_the_egg(self):
        """2026-12-22 实机：推算的高度差了 12 米，图标明明就在正下方、写着 21 米，当成别的巢的，记成了没有蛋。"""
        for wrong in (-14., -8., 3., 8., 12.):                               # 239：巢正好在身后一米多，图标钉在下缘
            for seed in (*range(40), 239):
                world = World(seed)
                world.WRONG = wrong
                self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE), (wrong, seed))

    def test_the_icon_of_another_nest_pinned_to_the_edge_is_not_this_one(self):
        """2026-12-22 实机：三十米外另一个巢的图标钉在画面下缘、写着 31 米，正好落在「正下方」附近，照它挪了四米、扎下去十二米。"""
        for seed in range(60):
            world = World(seed)
            real = world.marks
            world.marks = lambda: [(.12, .318, 31), *real()] if world.down and world.riding else real()
            self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE), seed)

    def test_pinned_icon_without_metres_is_never_trusted(self):
        """独立审查 2026-12-22：蛋已经没了，旁边那个巢的图标钉在下缘，隔一眼读不出米数，读不出的那一眼就又被当成本巢的。"""
        for seed in range(60):
            world, reads = World(seed), itertools.cycle([31, None])
            world.egg, real = None, world.marks
            world.marks = lambda: [(.12, .318, next(reads)), *real()]
            self.assertTrue(self.miss(world).gone, seed)
            self.assertTrue(world.riding, seed)

    def test_never_gets_off_beside_the_nest(self):
        """升回去两次还是没对准：不下去，留给下一趟。屋顶、石头顶上的巢，下错地方就掉到街上了。"""
        for seed in range(40):
            world = World(seed)
            real = world.look_down

            def look_down():
                real()
                world.x, world.y, world.z = 1000 + 4.5 / SCALE, 1000., TOP + 4.6
            world.look_down = look_down
            try:
                egg_pick.pick(world, NEST, SCALE)
            except egg_pick.Miss as miss:
                self.assertFalse(miss.gone, seed)
                self.assertTrue(world.riding, (seed, str(miss)))

    def test_leaves_more_room_when_the_metres_were_never_readable(self):
        """奶油色的蛋一路读不出米数，全凭推算，推算平常就差一两米：多留一点，不然又骑着压到蛋上被顶开。"""
        got = 0
        for seed in range(100):
            world = World(seed)
            world.blind, world.WRONG = 1., 2.
            try:
                got += egg_pick.pick(world, NEST, SCALE) == "普通奇波蛋·风"
            except egg_pick.Miss:
                pass
        self.assertGreaterEqual(got, 90)

    def test_does_not_jump_from_high_up_on_a_wrong_guess(self):
        """推算低了十来米，米数又一直读不出来：转半圈再看一眼，两回都在身后，就是人比推算的高得多，不下去。"""
        for seed in range(100):
            world = World(seed)
            world.blind, world.WRONG, world.behind = 1., -12., 3.87
            self.assertFalse(self.miss(world).gone, seed)
            self.assertTrue(world.riding, seed)

    def test_goes_back_up_when_it_is_low_and_still_off(self):
        """离蛋四五米了还偏一米多：再往前扎就碰着了，硬下来又落在外面。升回去对准再下。"""
        for seed in range(40):
            world = World(seed)
            real = world.look_down

            def look_down():
                real()
                world.x, world.y, world.z = 1000 + 1.4 / SCALE, 1000., TOP + 4.6
            world.look_down = look_down
            self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE), seed)

    def test_gets_off_above_the_egg_without_touching_it(self):
        """压到碰着东西，坐骑会被蛋顶到一旁。"""
        for seed in range(60):
            world = World(seed)
            heights, real = [], world.dismount
            world.dismount = lambda: (heights.append(world.z - TOP), real())
            egg_pick.pick(world, NEST, SCALE)
            self.assertTrue(1.05 < heights[0] < 5.5, (seed, heights))

    def test_steps_towards_an_egg_it_came_down_beside(self):
        """2026-12-22 弗利斯屋顶：挨着屋脊挪不过去，差一米下来了。蛋就在旁边看得见，只在原地转身，等不到提示，飞走重来一趟要四十秒。"""
        for seed in range(80):
            world, way, far = World(seed), math.radians(seed * 37), .9 + .01 * (seed % 60)
            right, ahead = far * math.sin(way), far * math.cos(way)
            a = math.radians(world.yaw_true)
            world.x, world.y = 1000 - (ahead * math.sin(a) + right * math.cos(a)) / SCALE, 1000 + (ahead * math.cos(a) - right * math.sin(a)) / SCALE
            world.riding, world.z, world.REACH = False, TOP, .75
            self.assertEqual("", egg_pick._offered(world, egg_pick._towards(right, ahead)), seed)
            self.assertLessEqual(world.steps, 9)
        self.assertEqual([], egg_pick._towards(.2, -.3))                      # 已经在蛋跟前了，照原来的转身

    def test_knows_which_side_the_egg_is_on_when_it_gets_off(self):
        """下来以后要朝蛋那边挪：最后转过半圈的，方向也要跟着反过来。"""
        for blind in (.25, 1.):
            for seed in range(40):
                world = World(seed)
                world.blind = blind
                try:
                    egg_pick._over(world, (NEST.x, NEST.y), NEST.height, SCALE)
                    right, ahead = egg_pick._down(world, NEST.height)
                except egg_pick.Miss:
                    continue
                a, east, south = math.radians(world.yaw_true), (1000 - world.x) * SCALE, (1000 - world.y) * SCALE
                self.assertLess(math.dist((right, ahead), (east * math.cos(a) + south * math.sin(a), east * math.sin(a) - south * math.cos(a))), .5, (blind, seed))

    def test_turns_round_when_the_egg_is_behind(self):
        world = World(6)
        real = world.dismount

        def dismount():
            real()
            world.x, world.y, world.facing = 1000 + .8 / SCALE, 1000., 90.    # 蛋在西边，人朝东
        world.dismount = dismount
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
        self.assertGreaterEqual(world.steps, 1)

    def test_presses_nothing_when_the_first_row_is_not_an_egg(self):
        """按 F 选中的是第一行。第一行是别的东西（和人说话、开门）就不按。"""
        world = World(3, rows=("和村民说话", "神秘的蛋？？"))
        self.assertIn("别的", str(self.miss(world)))
        self.assertEqual([], world.pressed)
        self.assertLessEqual(world.steps, 2, "蛋的提示已经在了，不用再转")

    def test_plants_on_the_first_row_are_gathered_out_of_the_way(self):
        """灌木、花草野菜采了没关系，采掉就轮到蛋。实飞（2026-12-23）：一个巢边长着两朵飞燕花，只认灌木，两回都没敢按。"""
        for rows in (("灌木",), ("飞燕花", "飞燕花"), ("红果",), ("夜明菇", "灌木"), ("脆心红萝",)):
            with self.subTest(rows=rows):
                world = World(3, rows=(*rows, "神秘的蛋？？"))

                def take(world=world):
                    world.pressed.append(world.offers()[0])
                    if "蛋" not in world.pressed[-1]:
                        world.rows = world.rows[1:]
                    else:
                        world.shown, world.egg = (world.t + 1.5, world.egg), None
                world.take = take
                self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
                self.assertEqual([*rows, "神秘的蛋？？"], world.pressed)

    def test_no_icon_from_above_means_somebody_took_it(self):
        """悬在上面往下看，换了几个方向都没有蛋图标：别人捡走了，不用下去。"""
        world = World(5)
        world.egg = None
        self.assertTrue(self.miss(world).gone)
        self.assertEqual([], world.pressed)
        self.assertTrue(world.riding)

    def test_a_look_without_a_picture_is_not_a_look(self):
        """画面停住的时候什么都看不到，不能数进「看了九眼」里，更不能说没有蛋。"""
        world = World(5)
        real, blank = world.marks, iter([True] * 12 + [False] * 99)
        world.marks = lambda: None if next(blank) else real()
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
        world = World(5)
        world.marks = lambda: None
        miss = self.miss(world)
        self.assertIn("没有画面", str(miss))
        self.assertFalse(miss.gone)
        self.assertTrue(world.riding)
        self.assertLess(world.t, 60)

    def test_from_very_high_up_it_comes_down_before_lining_up_closely(self):
        """2026-12-22 实飞：刚进游戏，人停在蛋上面八十米。镜头俯角只要差半度，那么高看着就偏七十厘米，怎么挪都对不进半米，十二次用完就放弃了。"""
        for tilt in (-.01, -.005, .005, .01):
            for seed in range(20):
                world = World(seed)
                world.WRONG, real = -65., world.marks
                world.marks = lambda real=real, tilt=tilt: [(u, v + tilt, metres) for u, v, metres in real()]
                self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE), (tilt, seed))

    def test_gives_up_soon_when_something_is_overhead(self):
        """头顶有东西升不上去：再按也一样。换个方向重新飞过来，别把二十几步都耗在按上升上。"""
        world, real, ups = World(3), World.lift, []

        def lift(way, seconds):
            real(world, way, seconds)
            ups.append(way)
            stuck, world.z = world.z > TOP - 12., min(world.z, TOP - 12.)
            return stuck
        world.z, world.lift = TOP - 40., lift
        self.assertIn("头顶", str(self.miss(world)))
        self.assertLessEqual(ups.count(1), 3)
        self.assertTrue(world.riding)

    def test_keys_that_do_nothing_are_not_pressed_over_and_over(self):
        """2026-12-22、12-23 实飞：按了升降键人没动，日志写着「换地方」却不换，每两秒再试一次，站了四十来秒。"""
        world, presses = World(3), []
        world.z, world.lift = TOP - 40., lambda way, seconds: presses.append(way)
        world.gave_up = lambda: len(presses) >= 2
        self.assertIn("人没动", str(self.miss(world)))
        self.assertEqual(2, len(presses))

    def test_unreadable_metres_do_not_mean_there_is_no_egg(self):
        """2026-12-22 实机：大巢里的蛋是奶油色的，图标压在上面读不出米数，那趟又正好不知道多高，八眼都当成没有。
        知道自己多高就照推算的下去；两样都不知道就不敢下去，也不说没有蛋。"""
        got = 0
        for seed in range(100):
            world = World(seed)
            world.blind = 1.
            try:
                got += egg_pick.pick(world, NEST, SCALE) == "普通奇波蛋·风"
            except egg_pick.Miss as miss:
                self.assertFalse(miss.gone)
        self.assertGreaterEqual(got, 90)
        world = World(1)
        world.blind, world.height = 1., lambda: None
        miss = self.miss(world)
        self.assertIn("看不清", str(miss))
        self.assertFalse(miss.gone)
        self.assertTrue(world.riding)

    def test_an_icon_that_flickers_is_still_there(self):
        world = World(5)
        real, turns = world.marks, iter([False] * 3 + [True] * 99)
        world.marks = lambda: real() if next(turns) else []
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))

    def test_climbs_over_a_tree_on_the_way(self):
        world = World(8)
        world.x, world.y, world.z, world.TREE = 1040., 1000., TOP + 5, (8., TOP + 22)
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))

    def test_gives_up_when_something_too_tall_stands_in_the_way(self):
        world = World(8)
        world.x, world.y, world.z, world.TREE = 1040., 1000., TOP + 5, (8., TOP + 90)
        why = self.miss(world)
        self.assertIn("挡", str(why))
        self.assertFalse(why.gone)

    def test_does_not_wander_without_a_position(self):
        world = World(2)
        world.where = lambda: None
        x, y = world.x, world.y
        self.assertIn("认不出", str(self.miss(world)))
        self.assertEqual((x, y), (world.x, world.y))

    def test_finds_out_which_way_the_camera_looks(self):
        """不知道镜头朝哪：先往前走一小步，看走到哪去了。"""
        world = World(9)
        world.yaw = lambda: None
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))

    def test_tries_the_key_again_while_the_egg_is_still_offered(self):
        """2026-12-22 实机：下来马上按 F 没反应，提示还在。提示还在就再按，没了就等「获得」。"""
        world = World(4)
        world.take = lambda: world.pressed.append("F")
        self.assertIn("没反应", str(self.miss(world)))
        self.assertEqual(["F"] * egg_pick.TAKES, world.pressed)

        gone = World(4)
        gone.take = lambda: (gone.pressed.append("F"), setattr(gone, "egg", None))
        self.assertIn("没看到", str(self.miss(gone)))
        self.assertEqual(["F"], gone.pressed)                 # 提示没了就不再按：再按不知道会按到什么

    def test_a_prompt_that_flashes_by_while_turning_is_not_enough(self):
        """2026-12-22 实机：转身走那半步时提示闪了一下，停下来又没了，按 F 白等七秒。转过身要连着两眼都看到才按。"""
        world = World(6)
        real, flash = world.offers, iter([[], [], [], ["神秘的蛋？？"], [], []])
        world.offers = lambda: next(flash, None) or real()
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
        self.assertEqual(["神秘的蛋？？"], world.pressed)

    def test_finds_the_prompt_again_when_it_slipped_away(self):
        """2026-12-22 实机：站在斜着的大叶子上滑了一下，按 F 之前提示没了，按了没用。转身把提示找回来再按。"""
        world = World(6)
        real, slips = world.take, iter([True])

        def take():
            if next(slips, False):
                world.pressed.append("F")
                egg = math.degrees(math.atan2(1000 - world.x, world.y - 1000))
                world.facing = (egg + 180) % 360
                world.x += .6 / SCALE * math.sin(math.radians(world.facing))
                world.y -= .6 / SCALE * math.cos(math.radians(world.facing))
            else:
                real()
        world.take = take
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NEST, SCALE))
        self.assertEqual(["F", "神秘的蛋？？"], world.pressed)

    def test_stays_put_when_it_cannot_get_off(self):
        world = World(4)
        world.dismount = lambda: None
        self.assertIn("坐骑", str(self.miss(world)))
        self.assertEqual([], world.pressed)


class ClosedTests(unittest.TestCase):
    """从上面下不去的、不该去的，出发前就挑出来，说得出为什么。"""

    def why(self, base=60., over=(), zones=(), bosses=()):
        ground = NS(surface=lambda x, y: base, overhead=lambda x, y: list(over), scale=SCALE)
        return egg_pick.closed(ground, NEST, zones, bosses)

    def test_open_nests_are_fine(self):
        self.assertEqual("", self.why())
        self.assertEqual("", self.why(over=[(70., 100.2)]))                       # 自己站着的那块石头
        self.assertEqual("", self.why(bosses=[((1300., 1000.), 234.)]))

    def test_covered_and_forbidden_ones_are_named(self):
        self.assertIn("顶", self.why(over=[(70., 100.), (106., 112.)]))
        self.assertIn("山洞", self.why(base=140.))
        self.assertIn("地形", self.why(base=None))
        self.assertIn("首领", self.why(bosses=[((1100., 1000.), 234.)]))
        self.assertIn("禁飞", self.why(zones=[NS(contains=lambda xy: xy == (1000., 1000.))]))

    def test_a_way_in_from_the_side_beats_the_lid_but_not_the_boss(self):
        """从旁边进得去的，盖着、在地底下都不拦；首领领地、禁飞区照旧不去。"""
        from src.kibo.side_way import Side
        with patch.object(NEST, "side", Side(90., 20., 0., 0., 0., 2.), create=True):
            self.assertEqual(["", ""], [self.why(over=[(106., 112.)]), self.why(base=140.)])
            self.assertIn("首领", self.why(bosses=[((1100., 1000.), 234.)]))
            self.assertIn("禁飞", self.why(zones=[NS(contains=lambda xy: True)]))
            out = 1000. + 20. / SCALE                       # 巢在外面，飞进去的那条线碰着了也不去
            self.assertIn("首领", self.why(bosses=[((out + 100., 1000.), 101.)]))
            self.assertEqual("", self.why(bosses=[((out + 100., 1000.), 99.)]))
            self.assertIn("禁飞", self.why(zones=[NS(contains=lambda xy: 1030. < xy[0] < 1050.)]))


if __name__ == "__main__":
    unittest.main()
