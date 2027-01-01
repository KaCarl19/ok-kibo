"""转完一圈，下一圈去哪几处（hunt_loop._lap）：看每小时打得最多，不是看一圈在不在十分钟以内。约定见 docs/spec/hunt.md「哪几处先不去」。
玩家 1.2.8 反馈越挂越少（2026-12-31）：一圈 17 处减到 5 处，每小时从 186 只掉到 63 只。"""
import copy
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import tests._lap_replay as replay
import tests.test_hunt_loop as loops                      # 只借里面的假世界；测试类直接引进来会再跑一遍
from src.kibo import hunt_loop
from src.kibo import hunt_plan as hp


class PlaceTests(unittest.TestCase):
    """一圈一圈手工走：每处花几秒、打倒几只都写死。"""

    def begin(self, n=17, members=None, later=0, saved=None):
        plan = loops.make_plan(n=1)
        spots = tuple(replace(plan.spots[0], key=f"xysg:{i}", name=f"演示群{i}", site=f"群落{i}", x=60. * i, members=(("900001", (members or {}).get(i, 3)),)) for i in range(n + later))
        plan = replace(plan, spots=spots, lap=600., most=24, later=tuple(s.key for s in spots[n:]))
        self.world = loops.World(plan, unsure=0., blink=0.)
        self.loop = loops.start(plan, self.world, dict(hours=20., after="continue"), saved=saved)
        return self.loop

    def lap(self, seconds=40., slow=None, none=(), wait=0., redo=0.):
        """转完一圈：每处 seconds 秒，slow {第几处: 几秒}；none 那几处一只都没打到；圈末站着等了 wait 秒；第一处回来补打又花了 redo 秒。返回下一圈去第几处。"""
        loop, run, was = self.loop, self.loop.run, self.loop.run["rounds"]
        if "wait" in run:
            run["wait"] += wait
        while run["rounds"] == was:
            k = int(loop.spot.key.split(":")[1])
            run["here"], loop._got = (slow or {}).get(k, seconds), 0 if k in none else 3
            run["lap"] = (run["lap"] or 0.) + run["here"]
            loop._skips = loop._weak = loop._blocked = 0
            if redo and k == int(loop.tour.spots[-1].key.split(":")[1]):          # 圈末回到第一处补打
                loop._making, loop._back_to = False, None
                loop._owed = [next(i for i, s in enumerate(loop.plan.spots) if s.key == loop.tour.spots[0].key)]
                self.world.makes_up = True
                run["due"].clear()
                room, loop._room_for = loop._room_for, lambda *a: True
                loop._onward()
                loop._room_for = room
                self.assertTrue(loop._making)
                run["here"], loop._got = redo, 0
            loop._onward()
        self.world.makes_up = False
        return sorted(int(s.key.split(":")[1]) for s in loop.tour.spots)

    def test_a_few_minutes_over_is_no_reason_to_leave_any_out(self):
        """一圈 12 分钟、处处一样快：少去一处，打的少一处、花的也少一处，每小时没有更多。以前每圈都减。"""
        loop = self.begin()
        for lap in range(6):
            self.assertEqual(17, len(self.lap(42.)), lap)
        self.assertGreater(loop.run["last"], 700.)
        self.assertFalse([text for text in self.world.told if "先不去" in text or "超过了" in text], self.world.told)
        self.assertNotIn("超过了", loop.lap_text())
        self.assertRegex(loop.lap_text(), r"^一圈 17 处 51 只，上一圈实测 1\d 分")

    def test_a_dear_place_is_left_out_after_two_slow_laps_then_tried_again(self):
        """有一处两圈都要三分多钟、只打得到两只：先不去它，说清楚为什么。过几圈再去试一次，好了就一直去。"""
        loop = self.begin(members={5: 2})
        self.assertEqual(17, len(self.lap(42., {5: 200.})), "只慢了一圈的不减")
        going = self.lap(42., {5: 200.})
        self.assertEqual([k for k in range(17) if k != 5], going)
        said = [text for text in self.world.told if "先不去" in text]
        self.assertEqual(1, len(said))
        self.assertIn("先不去群落5「演示群5」：来回一趟要", said[0])
        self.assertIn("只打得到 2 只左右，这点时间去别处打得更多", said[0])
        self.assertNotIn("超过了", said[0])
        laps = 0
        while 5 not in going:
            going, laps = self.lap(42.), laps + 1
            self.assertLessEqual(laps, 8, "减掉的过几圈要回来试")
        self.assertGreaterEqual(laps, 2)
        for _ in range(4):
            self.assertIn(5, self.lap(42.), "好了就一直去")

    def test_one_slow_lap_does_not_count(self):
        """偶然慢的不算：每圈换一处慢。"""
        self.begin(members={k: 1 for k in range(17)})
        for lap in range(8):
            self.assertEqual(17, len(self.lap(42., {lap: 250.})), lap)

    def test_never_more_than_three_fewer(self):
        """主人 2026-12-30：最多减 3 处。有八处又慢又少，也一圈只减一处，减到差 3 处为止；换着回来试的时候也不多减。"""
        self.begin(members={k: 1 for k in range(8)})
        sizes, going, back = [17], set(range(17)), set()
        for _ in range(30):
            was, going = going, set(self.lap(40., {k: 170. for k in range(8)}))
            sizes.append(len(going))
            back |= going - was
        self.assertEqual(14, min(sizes), sizes)
        self.assertTrue(all(before - after <= 1 for before, after in zip(sizes, sizes[1:])), sizes)
        self.assertGreaterEqual(len(back), 2, "减掉的要回来试")

    def test_a_place_tried_again_does_not_hold_up_the_others(self):
        """三处老是慢的，轮着回来试：试过还是慢的，转完马上又放下，不等别处也试完。以前后面那处一回来，前面那处就多去一圈。"""
        self.begin(members={k: 1 for k in (3, 8, 12)})
        going = [self.lap(42., {k: 200. for k in (3, 8, 12)}) for _ in range(20)][5:]
        self.assertLessEqual(max(map(len, going)), 15, "一圈最多多去一处慢的")
        self.assertTrue(all(any(k in row for row in going) for k in (3, 8, 12)), going)

    def test_the_place_that_makes_every_lap_wait(self):
        """十三处，有一处一待就两分多钟：从它那里走开满十分钟才重生，一圈就被它拖成十二分多。先不去它，一圈短得多，也不会因为圈末站着等就又把它加回来。"""
        self.begin(13, members={5: 2})
        self.assertEqual(13, len(self.lap(40., {5: 170.}, wait=110.)), "头一圈不减")
        self.assertNotIn(5, self.lap(40., {5: 170.}, wait=110.))
        for lap in range(3):
            self.assertNotIn(5, self.lap(40., wait=140.), lap)
        self.assertIn(5, self.lap(40., wait=140.) + self.lap(40., wait=140.), "过几圈照样回来试")

    def test_waiting_when_no_place_takes_long(self):
        """圈末站着等、没有哪一处特别久的：少去哪处都不会快，一处不减。"""
        self.begin(13)
        self.assertEqual([13] * 6, [len(self.lap(40., wait=110.)) for _ in range(6)])

    def test_short_tours(self):
        """八处、四处的，一圈忙不满十分钟：减了只会更少，一处都不减，慢的也不减。真忙得过了头、减了真的更多的，也最多减 3 处。"""
        for n in (4, 8):
            self.begin(n, members={0: 1, 1: 1})
            for lap in range(8):
                self.assertEqual(n, len(self.lap(30., {0: 120., 1: 120.}, wait=60.)), (n, lap))
        self.begin(8, members={k: 1 for k in range(5)})
        self.assertEqual(5, min(len(self.lap(60., {k: 400. for k in range(5)})) for _ in range(20)))

    def test_waiting_at_the_end_takes_one_more(self):
        """圈末站着等的，下一圈就加，加到不用等为止；放下的那一处就算还没到回来试的时候也加。"""
        self.begin(14, later=3)
        self.assertEqual(17, len(self.lap(30., wait=150.)), "14 处忙 7 分钟，再加三处也才 8 分半")
        self.assertTrue(any("加上" in text for text in self.world.told), self.world.told)
        loop = self.begin(members={5: 1})
        self.lap(42., {5: 200.})
        self.assertNotIn(5, self.lap(42., {5: 200.}))
        loop.run["plain"]["xysg:5"] = [45., 45.]
        self.assertIn(5, self.lap(28., wait=140.))

    def test_going_back_for_the_rest_is_counted_apart(self):
        """回来补打的几分钟不算在那一处头上：不会因为补打就不去它了。"""
        loop = self.begin(members={0: 1})
        for lap in range(5):
            self.assertIn(0, self.lap(42., redo=300.), lap)
        self.assertGreater(loop.run["last"], 900., "真忙了多久照旧说真的")

    @patch.object(hunt_loop, "MAKE_UP_S", 30.)               # 这几处隔着 60 米，飞一程十几秒：当成顺路的
    def test_goes_back_for_the_rest_only_when_there_is_time(self):
        """打掉过几只、没打够的，顺路也要这一圈赶得回第一处接上重生才回去：玩家那两晚这样回去 47 回，31 回一只没有，54 秒才多打一只，去下一处 20 秒就一只。一只都没打着的照旧一定回去。"""
        for n, seconds, got, back in ((17, 42., 2, False), (17, 42., 0, True), (8, 30., 2, True)):
            loop = self.begin(n)
            self.lap(seconds)
            self.world.makes_up = True
            for k in range(3):
                self.assertEqual(k, loop.run["index"])
                self.world.t += seconds
                loop.run["here"], loop._got = seconds, got if k == 1 else 3
                loop.run["lap"] += seconds
                loop._down_at(loop.spot.key, self.world.t)
                loop._onward()
                if loop._making:
                    break
            with self.subTest(n=n, got=got):
                self.assertEqual((back, 1 if back else 3), (loop._making, loop.run["index"]))
                self.assertEqual([] if back else [1], loop._owed, "没去的还记着，圈末有工夫再去")

    def test_nothing_there_three_laps_running(self):
        """连着三圈一只都没打到的先不去，过几圈再去看一次；还是没有，马上又放下。反正要站着等的，照样去看。"""
        self.begin()
        sizes = [5 in self.lap(42., none=(5,)) for _ in range(12)]
        self.assertEqual([True, True, False], sizes[:3])
        self.assertIn(True, sizes[3:])
        back = sizes.index(True, 3)
        self.assertGreaterEqual(back, 5)
        self.assertFalse(sizes[back + 1], "去看过一回还是没有")
        self.assertTrue(any("连着 3 圈一只都没打到" in text for text in self.world.told), self.world.told)
        self.begin(8)
        self.assertEqual([8] * 6, [len(self.lap(30., none=(5,), wait=300.)) for _ in range(6)])

    def test_more_specials_but_fewer_kills_is_no_reason(self):
        """特殊奇波、打倒几只都得更多才减：那一处不出特殊奇波、可是打得又快又多，不减。"""
        self.begin(3)
        plan = self.loop.plan
        rates = hp.Rates({"900001": .01, "900003": 0.}, {}, "测试")
        plan = replace(plan, rates=rates, lap=60., spots=(replace(plan.spots[0], members=(("900003", 9),)), *plan.spots[1:]))
        self.loop.plan = self.loop.tour = plan
        for _ in range(4):
            self.assertEqual(3, len(self.lap(60.)))

    def test_says_only_what_is_true_about_the_ones_left_out(self):
        """放下了一处以后，一圈不到十分钟：不说「10 分钟里带不进去」（带得进去，是不划算）；今天有几处去不了、拿放下的凑数的，不说「每小时打得更多」。"""
        loop = self.begin(13, members={5: 2})
        for _ in range(2):
            going = self.lap(40., {5: 170.}, wait=110.)
        self.assertNotIn(5, going)
        for seconds in (40., 50.):                           # 一圈八分钟、十分钟
            self.assertRegex(loop.lap_text(), r"。另外 1 处先不去：群落5「演示群5」$")
            self.assertNotIn("带不进去", loop.lap_text())
            self.lap(seconds, wait=140.)
        self.world.told.clear()
        with patch.object(loop, "_shut", lambda spot: spot.key in ("xysg:0", "xysg:1", "xysg:2")):
            self.assertIn(5, self.lap(50.))
        said = [text for text in self.world.told if "加上" in text]
        self.assertEqual(["下一圈加上群落5「演示群5」"], said)

    def test_a_dropped_line_is_not_waiting_for_them(self):
        """站着等重生的时候掉了线，重新进游戏那几分钟不算等过。"""
        loop = self.begin(8)
        loop.run["lap"], loop.phase = 0., "rest"
        loop._spend(5.)
        loop._fixing = "lost"
        loop._spend(200.)
        self.assertEqual(5., loop.run["wait"])

    def test_a_run_that_had_left_out_more_gets_them_back(self):
        """以前的检查点（1.2.8）里减到只剩 6 处的，接着做就补回到 14 处；没记过的几样从头记，减掉的过几圈照样回来试。"""
        loop = self.begin()
        self.lap(42.)
        saved = copy.deepcopy(self.world.saved)
        gone = [f"xysg:{k}" for k in range(1, 12)]
        saved["run"]["out"], saved["run"]["usual"] = gone, {"xysg:1": 90.}
        for key in ("plain", "wait", "whole", "blank", "away"):
            saved["run"].pop(key, None)
        saved["run"]["spot"] = "xysg:0"
        kills = loop.meter.kills
        loop = self.begin(saved=json.loads(json.dumps(saved)))
        self.assertEqual((1, kills), (loop.run["rounds"], loop.meter.kills), "接着做的，不是从头来")
        self.assertEqual((14, 14), (len(loop.tour.spots), loop.at[1]))
        self.assertEqual(3, len(loop.run["out"]))
        self.assertGreater(max(len(self.lap(42.)) for _ in range(8)), 14)


class NightTests(unittest.TestCase):
    """玩家那两晚每一处每一回的用时、只数（tests/_lap_replay.py），照现在的规则再转六小时。"""

    def night(self, night, seed, keep=None, **more):
        plan = replay.tour(night, keep)
        world = loops.World(plan, unsure=0., blink=0.)
        loop = loops.start(plan, world, dict(hours=20., after="continue"))
        return replay.play(loop, world, night, seed, **more)

    def test_no_fewer_as_the_hours_go_by(self):
        """旧规则：一圈减到 9 到 13 处，六小时下来越来越少。现在后三个小时不比头三个小时少，一圈不少于 14 处。"""
        for night in (0, 1):
            early, late, least = 0, 0, 17
            for seed in range(4):
                kills, sizes = self.night(night, seed)
                early, late, least = early + sum(kills[:3]), late + sum(kills[3:]), min(least, *sizes)
            with self.subTest(night=night):
                self.assertGreater(late, .93 * early)
                self.assertGreaterEqual(least, 14)

    def test_more_than_the_places_it_used_to_end_up_with(self):
        """减到最后剩的那几处，每小时少一半。"""
        whole, few = (sum(sum(self.night(1, seed, keep)[0]) for seed in range(2)) for keep in (None, range(0, 17, 3)))
        self.assertGreater(whole, 1.8 * few)


if __name__ == "__main__":
    unittest.main()
