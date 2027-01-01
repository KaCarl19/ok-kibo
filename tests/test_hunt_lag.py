"""网络卡的时候一圈越来越长（20261231_222744：12、11.5、12.8、17、14.5、18.5、23 分）。多出来的一多半是回去补：34 回里 27 回一只没有。
约定见 docs/spec/hunt.md「网络卡的时候越转越慢」、docs/spec/fight.md「左边今天不出尤尼了」。"""
import math
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import test_battle_play as fights
from src.kibo import hunt_loop
from src.kibo.battle import heads, play
from src.tasks.clear_hands import ClearPort
from src.tasks.route_catch import RoutePort
from test_battle_play import Meadow
from test_hunt_loop import World, make_plan, start

KINDS = "嘟噜", "菇噜噜"


class ReturnTests(unittest.TestCase):
    """这一圈转完了（站在第 at 处），还要不要回去补。"""

    def begin(self, n=8, at=7, owed=(), bare=(), ripe=(), lap=900., gap=60., aside=()):
        """ripe 里的几处已经重生了，别的还要 560 秒。aside 里的几处在四百米外的岔路上。"""
        plan = make_plan(n=1)
        plan = replace(plan, lap=600., most=24, spots=tuple(replace(plan.spots[0], key=f"xysg:{k}", name=f"演示群{k}", x=gap * k, z=400. * (k in aside)) for k in range(n)))
        self.world = World(plan, unsure=0., blink=0.)
        self.world.makes_up = True
        self.loop = loop = start(self.world.plan, self.world, dict(hours=20., after="continue"))
        now = self.world.t
        loop.run["due"] = {s.key: now - 60. if k in ripe else now + 560. for k, s in enumerate(loop.plan.spots)}
        loop.run.update(index=at, lap=lap, here=30.)
        loop._owed, loop._bare, loop._got = [*owed], {*bare}, 99
        return loop

    def back(self, loop, seconds=40.):
        """一直走到下一圈，每回去一处花 seconds 秒。返回回去过哪几处。"""
        went, round_ = [], loop.run["rounds"]
        loop._onward()
        while loop.run["rounds"] == round_ and len(went) < 20:
            went.append(loop.run["index"])
            self.world.t += seconds
            loop.run["here"], loop.run["lap"], loop._got = seconds, loop.run["lap"] + seconds, 0
            loop._onward()
        return went

    def test_the_first_place_done_last_is_no_measure_of_time_left(self):
        """圈首那两处上一圈末才打，这一圈先放着、转完才去：离它们再重生还有九分多钟，可第三处早就重生了，正等着人去。以前拿头一处算，
        觉得有的是工夫，打掉过几只的也一处一处回去（第 6、7 圈一共多花了八分钟）。"""
        loop = self.begin(at=1, owed=(4, 5, 6), ripe=(2, 3, 4, 5, 6, 7))
        loop._making, loop._back_to, loop._put_off, loop._late, loop._bare = True, None, {1}, {0, 1}, {1}          # 圈末刚打完先放着的那处
        self.assertEqual([], self.back(loop))
        self.assertEqual(2, loop.run["index"], "接着去的是等着的那一处")

    def test_time_to_spare_still_goes_back(self):
        """网络不卡、几处的短单子：转完离哪一处重生都还早，照旧回去补，站着也是站着。"""
        self.assertEqual([6, 5, 4], self.back(self.begin(owed=(4, 5, 6))))

    def test_nothing_struck_is_worth_only_so_much(self):
        """一只都没打着的，以前再远、一圈再长也一定回去。现在没有工夫的，一圈里最多为它们多花 MAKE_UP_MORE_S 秒：顺着下一圈的路的还去，来回一百秒的不去。"""
        ripe = range(8)
        self.assertEqual([], self.back(self.begin(owed=(5,), bare=(5,), ripe=ripe, aside=(5,))), "岔出去四百米")
        self.assertEqual([1], self.back(self.begin(owed=(1,), bare=(1,), ripe=ripe)), "就在下一圈头一处旁边")
        went = self.back(self.begin(owed=(1, 2, 3), bare=(1, 2, 3), ripe=ripe))
        self.assertLessEqual(len(went), 2, "几处都近的，也只花那么多")
        with patch.object(hunt_loop, "MAKE_UP_MORE_S", math.inf):
            self.assertEqual({1, 2, 3}, {*self.back(self.begin(owed=(1, 2, 3), bare=(1, 2, 3), ripe=ripe, aside=(1, 2, 3)))}, "老样子")

    def test_the_allowance_starts_afresh_each_lap(self):
        loop = self.begin(owed=(1,), bare=(1,), ripe=range(8))
        loop._dear = True
        self.assertEqual([1], self.back(loop, 80.))
        self.assertEqual(0., loop._strayed)

    def test_a_second_look_does_not_loosen_the_measure(self):
        """圈首那处打掉过几只、圈末又回去补过的，几时重生没有变，还得拿它算。不然每补一处，尺子就往后挪一处，稳的时候也越补越长。"""
        for bare, want in (((), [0]), ((0,), [0, 1])):          # 头一回一只没打着、回去才打掉的：离它再重生还有十分钟，才换下一处算
            loop = self.begin(owed=(0, 1, 2), bare=bare)
            spots = loop.plan.spots
            loop.plan = replace(loop.plan, spots=(*spots[:-1], replace(spots[-1], x=-60., stands=((-60., 0., None),))))         # 圈末那处就在圈首旁边
            now = self.world.t
            loop.run["due"].update({spots[0].key: now + 65., spots[1].key: now + 130., spots[2].key: now + 130.})
            loop._onward()
            went = [loop.run["index"]] if loop._making else []
            self.world.t += 40.
            if bare:
                loop.run["due"][spots[0].key] = self.world.t + 600.
            loop.run["here"], loop._got = 40., 1
            loop._onward()
            went += [loop.run["index"]] if loop._making else []
            with self.subTest(bare=bare):
                self.assertEqual(want, went)

    def test_a_place_that_is_shut_is_no_measure_either(self):
        """圈首那处今天不去（飞不进去的山洞、旁边有没处理完的特殊奇波）：不等它重生，拿后面真要去的那一处算。"""
        loop = self.begin(owed=(5, 6), lap=600.)
        loop.run["due"][loop.plan.spots[0].key] = self.world.t - 1.
        with patch.object(loop, "_shut", lambda spot: spot is loop.plan.spots[0]):
            self.assertEqual([6, 5], self.back(loop))

    def test_places_put_off_are_always_visited(self):
        """先放着的那几处这一圈还没去过，到点了就去，不算回去补，也不占那一分钟。"""
        loop = self.begin(owed=(0, 1), bare=(0, 1), ripe=range(8))
        loop._put_off, loop._strayed = {0, 1}, 1e9
        self.assertEqual({0, 1}, {*self.back(loop)})

    def test_on_the_way_costs_only_the_detour(self):
        """半路上：前面那几处还要好几分钟，赶不回去的，打掉过几只的不去；一只都没打着、就在旁边的去。放着的头一处离重生还早，也不能拿它算。"""
        for bare, want in (((), 5), ((3,), 3)):
            loop = self.begin(at=4, owed=(3,), bare=bare, ripe=(1, 2, 3, 5, 6, 7), gap=20.)
            loop._put_off, loop._late, loop._owed = {0}, {0}, [3, 0]
            loop._bare |= {0}
            loop._onward()
            with self.subTest(bare=bare):
                self.assertEqual(want, loop.run["index"])


class DropsTests(unittest.TestCase):
    """「尤尼」一天拿满了，左边就不再出那一行。"""

    def test_dry_after_a_few_fights_without_a_single_row(self):
        drops = play.Drops()
        for kills, dry in ((3, False), (3, False), (1, True)):
            drops.none(kills)
            self.assertIs(dry, drops.dry)
        drops.flows()
        self.assertFalse(drops.dry, "过了凌晨四点又有了")
        drops.none(9)
        self.assertFalse(drops.dry, "一场里数错了好几只，不能就当拿满了")
        with patch.object(play, "DRY_KILLS", math.inf):
            for _ in range(9):
                drops.none(9)
            self.assertFalse(drops.dry, "老样子")

    def fight(self, drops, *mobs, rows=lambda fallen: (), **more):
        """打一场，左边的掉落照 rows 说的。返回 (草地, 结果, 用了几秒, 记录)。"""
        field, notes = Meadow(*(mobs or (((0, 9), "嘟噜"), ((3, 12), "嘟噜")))), []
        field.names = heads.Names(KINDS, KINDS, anyone=True)
        reader = fights.Eyes()
        reader.spoils = lambda frame: rows([t for t, _ in field.fallen])
        with patch.object(fights, "Eyes", lambda: reader):
            one, port = field.play(run=False, count=len(field.mobs), minutes=1., exact=True, scouted=True, pet=True, clear=lambda way, metres: True, drops=drops, **more,
                                   diary=SimpleNamespace(row=lambda **row: notes.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.one = one
        return field, one.run(), port.t - port.start, notes

    def test_no_second_round_every_time_once_it_is_dry(self):
        """拿满了以后：打齐了的，左边一行都没有，以前每一处都当成多数了、改成没够再找一圈。现在头几场以后就不改了，打完就走，只数照血条的。"""
        drops, spent, cuts = play.Drops(), [], []
        for _ in range(5):
            field, end, seconds, notes = self.fight(drops)
            self.assertEqual((2, 2), (len(field.fallen), end.kills))
            spent.append(seconds)
            cuts.append(sum(row.get("loot", 0) < 0 for row in notes))
        self.assertTrue(drops.dry)
        self.assertEqual([0, 0], cuts[3:])
        with patch.object(play, "LOOT", False):
            _, _, plain, _ = self.fight(play.Drops())
        self.assertLessEqual(spent[-1], plain + .5, "和不看掉落一样快")
        self.assertGreater(spent[0], spent[-1] + 1., "头几场还是老样子")

    def test_a_row_again_and_it_counts_again(self):
        """又看到「尤尼」就接着用：过了凌晨四点。"""
        drops = play.Drops()
        for _ in range(3):
            drops.none(3)
        self.assertTrue(drops.dry)
        self.fight(drops, rows=lambda fallen: tuple(708. + 41 * k for k in range(len(fallen))))
        self.assertFalse(drops.dry)

    def test_an_elite_counts_by_its_bar_when_dry(self):
        """精英的血条不见了，平常先等左边那一行才算倒；拿满了就永远等不到，要照血条的算。读数忽高忽低时认它还是同一只的那一样照旧。"""
        for dry, kills in ((False, 0), (True, 1)):
            count = play.Tally()
            count.helped, count.dry = True, dry
            for k in range(30):
                count.take([fights.TallyTests.big(80. if k < 5 else 45., locked=True)], 100. + .1 * k, blow=101., hands=math.inf, since=100., coins=0)
            for k in range(30, 55):
                count.take([], 100. + .1 * k, blow=101., hands=math.inf, since=100., coins=0)
            with self.subTest(dry=dry):
                self.assertEqual((kills, []), (count.kills, count.rows))
        for dry in (False, True):
            drops = play.Drops()
            drops.dry = dry
            self.fight(drops)
            self.assertIs(dry, self.one.tally.dry)

    def test_the_keys_come_up_before_the_count_is_told(self):
        """收手的时候先停手、松开键，再记账：记录写不进去，也不能让键按着。"""
        drops = play.Drops()
        drops.none(5), drops.none(5)
        self.fight(drops)
        port = self.one.port
        port.down("attack")
        self.one.drops_told, self.one.diary = False, SimpleNamespace(row=lambda **row: (_ for _ in ()).throw(OSError("盘满了")))
        with self.assertRaises(OSError):
            self.one.release()
        self.assertEqual({}, port.held)

    def test_only_the_farming_port_remembers_across_fights(self):
        """打掉缠上来的（捡蛋、捡宝箱）、路上去抓的那两种端口不走 HuntPort.__init__：它们也要有这一样，空着的每一场自己一份。
        漏了的话，被缠上一动手就出错（2026-12-31 第二位审查）。"""
        for port in (ClearPort, RoutePort):
            self.assertIsNone(port.__new__(port).drops)

    def test_nothing_is_learnt_when_the_left_side_cannot_be_read(self):
        drops = play.Drops()
        for _ in range(4):
            self.fight(drops, rows=lambda fallen: None)
        self.assertEqual((0, False), (drops.kills, drops.dry))


if __name__ == "__main__":
    unittest.main()
