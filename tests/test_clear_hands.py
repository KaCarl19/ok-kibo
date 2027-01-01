"""捡东西时被普通奇波缠上（src/tasks/clear_hands.py）：打掉、走回原地；打不得的一刀不挥，走开。打的循环、端口都是真的代码，地形、奇波、键鼠是假的。不碰游戏。"""
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import tests.test_hunt_hands as port_tests           # 只借里面的假世界；测试类直接引进来会再跑一遍
from src.kibo import chest_book, egg_pick, hunt_plan
from src.kibo.battle import play
from src.kibo.channel.work import Halted
from src.kibo.run_summary import BackfillEnd
from src.tasks import clear_hands
from src.tasks.chest_hands import ChestHands
from src.tasks.clear_hands import Beset, ClearPort, Guard
from src.tasks.KiboRouteTask import CLEAR, CLEARING, _EggHands
from tests import test_egg_pick
from tests.test_hunt_hands import Mob, dist

START = -50., -6.                                    # 人站在这里捡东西，两只在前面六七米


class World(port_tests.World):
    """群落循环测试里的那片平地：人已经下了坐骑，旁边那一群顶着血条追着他。"""
    level = None

    def __init__(self, *, roused=True, **more):
        super().__init__(**{"n": 1, "each": 2, **more})
        self.at, self.mounted, self.z = START, False, 10.
        for mob in self.mobs["xysg:0"]:
            mob.bar = roused

    def frame(self):
        return {**super().frame(), "level": self.level}


class Feet(port_tests.Wings):
    """站在地上的手：转得动镜头，点一下前进身子就转过来，走一秒三米六。"""

    def turn(self, degrees):
        self.world.yaw = (self.world.yaw + degrees) % 360

    def forward(self, seconds):
        self.world.face = self.world.yaw % 360
        self.world.advance(seconds)
        if seconds > .2:
            self.world.at = self.world.ahead(3.6 * seconds)


class Hands(_EggHands):
    """要捡东西的那双手：有没有被缠上，直接看假世界。"""

    def beset(self):
        return any(mob.bar and dist(mob.at, self.task.world.at) < 20. for mob in self.task.world.living())


class Bench(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.folder, self.chests, self.notice = Path(self.enterContext(tempfile.TemporaryDirectory())), (), False
        self.nodded = True                                          # 点过「打掉缠上来的奇波」没有
        (self.folder / "frames").mkdir()
        for target, value in (("src.kibo.no_go.zones", lambda region, scale, by_land=False, enter=False: []), ("src.kibo.no_go.walled_off", lambda *a: False), ("src.kibo.boundary.inside", lambda *a: True),
                              ("src.kibo.boss_territory.load", lambda path: {}), ("src.kibo.goto._grounds", lambda region: []),
                              ("src.tasks.hunt_hands._told", lambda: lambda: self.notice), ("src.tasks.hunt_hands.team_level", lambda: 40),
                              ("src.tasks.hunt_hands.battle_data.load", lambda: None), ("src.tasks.hunt_hands.capture_plan.load", lambda: None),
                              ("src.kibo.chest_book.known", lambda region: self.chests),
                              ("src.kibo.consent.given", lambda *who: who != CLEARING or self.nodded)):
            self.enterContext(patch(target, value))
        chance = play.random.Random
        self.enterContext(patch.object(play.random, "Random", lambda seed=None: chance(1 if seed is None else seed)))      # 手的快慢每次都一样，用例不碰运气
        self.enterContext(patch.object(clear_hands.hunt_hands.Record, "picture", lambda record, frame, t: None))        # 假画面是字典，存不成图

    def begin(self, world=None, **config):
        self.world = world = world or World()
        self.task = task = port_tests.Task(world, self.folder)
        task.config.update({CLEAR: True, **config})
        task._boss_points = lambda region: []
        self.feet, guard = Feet(world), Guard(world.nav)
        self.hands = NS(quick=Mock(side_effect=lambda: port_tests.Quick(world)), look=Mock(return_value=None), sleep=world.advance, read=lambda part: "")
        self.port = guard.ports["xysg"] = ClearPort(task, world.nav, world.state, "xysg", guard, hands=self.hands, wings=lambda: self.feet, senses=port_tests.Senses(world),
                                                    marks=world, clock=world.clock)
        task._clearer = guard
        return self.eyes()

    def eyes(self):
        return Hands(self.task, self.world.nav, self.world.state, "xysg")

    def refused(self, eyes, why):
        """一刀没挥，走开了，说得出为什么。"""
        with self.assertRaises(Beset) as got:
            eyes.clear()
        self.assertIn(why, str(got.exception))
        self.assertEqual(([], 0), (self.world.fought, self.world.missed), "一刀都不许挥")
        self.assertFalse(self.world.keys_held())
        self.assertTrue(all(hand.opened is False for hand in self.world.hands_up), "快手收好了")
        self.assertTrue(eyes.strayed)
        return got.exception


class ClearTests(Bench):
    def test_ordinary_ones_are_beaten_and_it_walks_back(self):
        eyes = self.begin()
        self.assertTrue(eyes.clear())
        self.assertEqual([], [mob for mob in self.world.mobs["xysg:0"] if mob.hp > 0])
        self.assertEqual([], self.world.violations)
        self.assertLessEqual(dist(self.world.at, START), clear_hands.BACK_M)
        self.assertEqual((1, False), (eyes.fought, eyes.strayed))
        self.assertFalse(self.world.keys_held())
        self.assertLess(self.world.t - 5000., clear_hands.MOST_S + 10.)
        self.assertIn("打倒", (self.folder / "clear.md").read_text(encoding="utf-8"))

    def test_nobody_around_means_nothing_is_done(self):
        eyes = self.begin(World(roused=False))
        self.assertFalse(eyes.clear())
        self.hands.quick.assert_not_called()

    def test_not_sure_means_nothing_is_done(self):
        eyes = self.begin()
        eyes.beset = lambda: None
        self.assertFalse(eyes.clear())
        self.hands.quick.assert_not_called()

    def test_switched_off_is_the_old_way(self):
        for value in (False, None):
            eyes = self.begin(**{CLEAR: value})
            eyes.beset = Mock(side_effect=AssertionError("关着的看都不用看"))
            self.assertFalse(eyes.clear())
            clear_hands.ready(self.task, Mock(), None, "fls")
            self.assertEqual(["xysg"], [*self.task._clearer.ports], "关着的不造")

    def test_an_old_yes_still_picks_and_never_strikes(self):
        """以前只点过「捡蛋」的，被缠上了：照旧捡，一刀不挥。看过新说明点了头的：先打掉再捡。两样都捡得到。"""
        for self.nodded in (False, True):
            eyes, nest = self.begin(), test_egg_pick.World(3)
            nest.clear = eyes.clear
            self.assertEqual("普通奇波蛋·风", egg_pick.pick(nest, test_egg_pick.NEST, test_egg_pick.SCALE))
            self.assertEqual((self.nodded, self.nodded), (bool(self.world.fought), self.hands.quick.called))

    def test_taken_back_halfway_it_stops_fighting_at_once(self):
        eyes = self.begin()
        self.nodded = False
        self.assertFalse(eyes.clear())
        self.hands.quick.assert_not_called()

    def test_one_that_was_never_bothered_is_left_alone(self):
        """旁边站着一只没招惹过的，离得远、挨不着那一刀：不去惹它。"""
        world = World(each=1)
        world.mobs["xysg:0"].append(other := Mob((-36., 4.)))
        eyes = self.begin(world)
        self.assertTrue(eyes.clear())
        self.assertEqual((100., False), (other.hp, other.bar))

    def test_a_special_one_nearby_is_never_struck(self):
        world = World()
        world.put("xysg:0", at=(-50., 30.))
        eyes = self.begin(world)
        world.advance(.1)                                           # 定位线程看准了，记下标记
        end = self.refused(eyes, egg_pick.SPECIAL)
        self.assertEqual((egg_pick.SPECIAL, chest_book.UNSURE, False), (str(end), end.state, end.again))

    def test_the_notice_alone_is_enough(self):
        eyes = self.begin()
        self.notice = True
        self.refused(eyes, egg_pick.SPECIAL)

    def test_a_special_one_told_only_by_the_word_over_its_head(self):
        """打起来以后小地图图标不亮，只剩头上那行 SPECIAL。"""
        world = World(each=1, lag=1e9)
        world.mobs["xysg:0"][0].kind = "闪光"
        self.refused(self.begin(world), egg_pick.SPECIAL)

    def test_a_chest_monster_is_not_an_ordinary_one(self):
        eyes = self.begin()
        self.task._chest_mimic = "xysg", None
        self.refused(eyes, "宝箱怪")
        x, y = self.world.data.pixel(-50., 20.)
        for state, why in ((chest_book.MIMIC, ""), (chest_book.UNSURE, "按了 F，没看清怎么样")):
            eyes = self.begin()
            self.chests = NS(state=state, why=why, x=x, y=y),
            self.refused(eyes, "宝箱怪")
        eyes = self.begin()
        self.chests = NS(state=chest_book.OPENED, why="", x=x, y=y),
        self.assertTrue(eyes.clear(), "旁边开出来的是真宝箱")

    def test_a_chest_monster_known_by_its_name(self):
        world = World(each=1)
        world.mobs["xysg:0"].append(Mob((-49., 6.), name=clear_hands.MIMIC_NAME))
        with patch.object(clear_hands, "BEAT_S", .1):
            self.refused(self.begin(world), "宝箱怪")

    def test_an_elite_is_left(self):
        world = World(each=1)
        world.mobs["xysg:0"] = [Mob((-50., 2.), elite=True)]
        self.refused(self.begin(world), "精英")

    def test_not_shaken_off_leaves_by_teleport(self):
        """打着的时候坐骑召不出来，大地图照样开得了：没甩开的，下一程先传送。"""
        for gone in (True, False):
            eyes = self.begin()
            self.world.level = 80
            with patch.object(play.Play, "retreat", lambda fight, seconds=25.: gone):
                self.refused(eyes, "等级")
            self.assertIs(not gone, vars(self.task).get("_backfill_relocate", False))

    def test_far_too_strong_is_left(self):
        eyes = self.begin()
        self.world.level = 80
        end = self.refused(eyes, "等级")
        self.assertEqual((chest_book.FAILED, False, False), (end.state, end.again, end.extra), "不当场再试，过一会儿再来一次")
        self.assertTrue(str(end).startswith(clear_hands.BESET))

    def test_low_blood_ends_the_fighting_for_the_whole_trip(self):
        eyes = self.begin()
        self.world.hp = (20, 100, 100)
        self.refused(eyes, "血太少")
        loud = [text for text, notify in self.task.said if notify]
        self.assertEqual(1, len(loud))
        self.world.hp, self.world.at = (100, 100, 100), START
        self.refused(self.eyes(), "这一趟不再打")
        self.assertEqual(loud, [text for text, notify in self.task.said if notify], "只说一回")

    def test_taken_back_or_switched_off_in_the_middle_it_stops_striking(self):
        """打到一半收回同意、关掉开关：当场停手，走开。"""
        for how in ("收回", "关掉"):
            self.nodded = True
            eyes, blows = self.begin(World(blow=5.)), []             # 一下只掉百分之五：打得久，停得下来
            world = self.world

            def tick(world=world, blows=blows, how=how):
                if len(world.fought) >= 2 and not blows:
                    blows.append(world.t)
                    if how == "收回":
                        self.nodded = False
                    else:
                        self.task.config[CLEAR] = False
            world.on_tick = tick
            with self.assertRaises(Beset) as got:
                eyes.clear()
            self.assertIn("收回了同意", str(got.exception))
            self.assertTrue(blows)
            self.assertLess(world.fought[-1][0], blows[0] + 2 * clear_hands.BEAT_S, how)
            self.assertTrue([mob for mob in world.mobs["xysg:0"] if mob.hp > 0])

    def test_nothing_to_fight_with_means_picking_as_before(self):
        """快手拿不起来：什么都还没动，照旧捡，不为这个停整趟。旁边有特殊奇波的照样走开。"""
        eyes = self.begin()
        self.hands.quick.side_effect = Halted("游戏不在后台桌面的最前面，没有开打。")
        self.assertFalse(eyes.clear())
        self.assertEqual(([], 0, False), (self.world.fought, eyes.fought, eyes.strayed))
        self.assertFalse(vars(self.task).get("_backfill_relocate", False))
        self.assertTrue(any("最前面" in text and not notify for text, notify in self.task.said))
        self.notice = True
        self.refused(self.eyes(), egg_pick.SPECIAL)
        self.assertTrue(self.task._backfill_relocate, "跑不了，下一程先传送")

    def test_a_pause_on_the_way_back_moves_nobody(self):
        """走回去的半路按暂停、又继续：他可能挪了人，不能照刚才认的方向再跑一步，这一处从头来。"""
        eyes, walked = self.begin(), []
        turn, forward = self.feet.turn, self.feet.forward

        def turned(degrees):
            turn(degrees)
            self.task._pauses = 1                                   # 停过，已经又继续了
        self.feet.turn = turned
        self.feet.forward = lambda seconds: walked.append(seconds) or forward(seconds)
        with self.assertRaises(Beset) as got:
            eyes.clear()
        self.assertEqual((clear_hands.PAUSE, True, True), (str(got.exception), got.exception.extra, eyes.strayed))
        self.assertLessEqual(max(walked), .2, "一步都没走，只点过前进对齐")

    def test_a_chest_pressed_and_never_booked_is_remembered(self):
        """按过 F 就被暂停、过了凌晨 4 点：账上没有，也不能忘。隔得久了、在另一张图上的不算。"""
        x, y = self.world_at(-50., 20.)
        for key, ago, why in ((("xysg", 7), 60., "宝箱怪"), (("xysg", 7), clear_hands.TAPPED_S + 1., ""), (("fls", 7), 60., "")):
            eyes = self.begin()
            self.task._chest_pressed = {key: (x, y, clear_hands.time.monotonic() - ago)}
            if why:
                self.refused(eyes, why)
            else:
                self.assertTrue(eyes.clear())

    def world_at(self, x, z):
        return World().data.pixel(x, z)

    def test_our_own_kibo_must_be_put_away_first(self):
        eyes = self.begin()
        self.task._hint_text.return_value = "唤回奇波Z"
        self.refused(eyes, "自己的奇波")

    def test_it_does_not_go_on_for_ever_at_one_place(self):
        eyes = self.begin()
        eyes.fought = clear_hands.FIGHTS
        self.refused(eyes, "又来")

    def test_beaten_but_no_way_back(self):
        """掉下石头了、隔着坎：不硬走，重新飞过来，这一回不占名额。"""
        eyes = self.begin()
        with patch.object(hunt_plan, "_walkable", lambda *a: False), patch.object(clear_hands, "BACK_M", -1.):
            with self.assertRaises(Beset) as got:
                eyes.clear()
        self.assertEqual((egg_pick.STRAYED, True, True), (str(got.exception), got.exception.extra, eyes.strayed))
        self.assertFalse([mob for mob in self.world.mobs["xysg:0"] if mob.hp > 0])

    def test_a_pause_starts_this_one_over(self):
        eyes = self.begin()
        self.world.on_tick = lambda: self.world.t > 5001. and setattr(self.world.hands_up[-1], "why", "你按了暂停，已经停手。") if self.world.hands_up else None
        with self.assertRaises(Beset) as got:
            eyes.clear()
        self.assertEqual((clear_hands.PAUSE, True), (str(got.exception), got.exception.extra))
        self.assertTrue(self.task._backfill_relocate, "他可能动过手")

    def test_he_switched_away_and_this_one_starts_over(self):
        """自己的桌面：打到一半切走，或者切走又马上回来：这一处从头来，不占最多打几场，整趟不停。"""
        from src.kibo.channel import work
        for how in ("快手说的", "记着切走过"):
            eyes = self.begin()

            def tick(how=how):
                if not self.world.hands_up or self.world.t < 5001.:
                    return
                if how == "快手说的":
                    self.world.hands_up[-1].why = work.AWAY
                else:
                    self.world.hands_up[-1].why, self.task._aways = "别的什么话。", 1
            self.world.on_tick = tick
            with self.subTest(how), self.assertRaises(Beset) as got:
                eyes.clear()
            self.assertEqual((clear_hands.PAUSE, True, 0), (str(got.exception), got.exception.extra, eyes.fought))
            self.assertIsNone(self.task._run_summary.cancelled)
            self.assertTrue(self.task._backfill_relocate)
        self.assertNotEqual(clear_hands.pauses(NS(executor=NS(), _aways=1)), clear_hands.pauses(NS(executor=NS())))

    def test_away_on_the_flight_here_does_not_count(self):
        eyes = self.begin()
        self.hands.renew = Mock()
        self.assertTrue(eyes.clear())
        self.hands.renew.assert_called_once_with()

    def test_a_paid_screen_stops_the_whole_trip(self):
        eyes = self.begin()
        self.world.on_tick = lambda: self.world.t > 5001. and setattr(self.world.hands_up[-1], "why", "画面上出现了「购买」，已经停手，什么都没点。") if self.world.hands_up else None
        with self.assertRaisesRegex(BackfillEnd, "购买"):
            eyes.clear()
        self.assertFalse(self.world.keys_held())

    def test_once_a_chest_was_pressed_nothing_is_fought(self):
        """按过 F 以后冒出来的血条可能是宝箱怪：看都不看，照老规矩。"""
        self.begin()
        hands = ChestHands.__new__(ChestHands)
        hands.awake, hands.tapped = Mock(), True
        with patch.object(clear_hands, "clear", side_effect=AssertionError("不许走到这里")):
            self.assertFalse(hands.clear())


class ReadyTests(Bench):
    def test_made_once_for_each_map_and_anew_for_another_trip(self):
        self.begin()
        made = []
        with patch.object(clear_hands, "ClearPort", lambda task, nav, state, region, guard: made.append(region) or region):
            for nav in (one := Mock(), one, Mock()):
                clear_hands.ready(self.task, nav, None, "fls")
        self.assertEqual(["fls", "fls"], made)

    def test_an_old_yes_makes_nothing_and_says_so_without_a_popup(self):
        self.begin()
        self.nodded, self.task._clearer = False, None
        clear_hands.ready(self.task, Mock(), None, "fls")
        self.assertIsNone(self.task._clearer)
        (text, notify), = [row for row in self.task.said if "看说明" in row[0]]
        self.assertFalse(notify)

    def test_made_on_either_desktop(self):
        for child in (object(), None):
            eyes = self.begin()
            self.task._child, self.task._clearer = child, None
            with self.subTest(child=child), patch.object(clear_hands, "ClearPort", lambda task, nav, state, region, guard: region):
                clear_hands.ready(self.task, eyes.nav, None, "xysg")
                self.assertEqual(["xysg"], [*self.task._clearer.ports])

    def test_without_the_terrain_it_just_does_not_fight(self):
        eyes = self.begin()
        self.task._clearer = None
        with patch.object(clear_hands, "ClearPort", side_effect=OSError("读不出来")):
            clear_hands.ready(self.task, eyes.nav, None, "xysg")
        self.assertFalse(eyes.clear())
        self.assertEqual([], self.world.fought)


if __name__ == "__main__":
    unittest.main()
