"""倒计时从去过那一处算起，不管有没有漏（主人 2026-12-31）；断了接着跑，放着没抓的那只还认得出来。"""
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_hunt_hands as hands
from src.kibo import hunt_loop
from src.kibo.battle import play
from src.tasks import hunt_hands
from test_hunt_loop import World, drive, make_plan, start


class CountTests(unittest.TestCase):
    def begin(self, n=4, **more):
        self.world = World(make_plan(n=n), unsure=0., blink=0., **more)
        self.loop = start(self.world.plan, self.world, dict(hours=20., after="continue"))
        return self.loop

    def fell(self, *steps):
        """steps：(过几秒, 打倒几只)，负的是数错了往回改。"""
        for wait, n in steps:
            self.world.advance(wait)
            self.loop._killed(n)

    def test_the_last_one_to_fall_decides(self):
        """照记着的末一只倒下、再加三秒算，走开以前转圈找漏掉的那几秒不算进去。照头一只算不行：后几只会在打着的时候冒出来，正好是特殊的就会打到。"""
        for way in ("打完了", "漏了一只"):
            loop = self.begin()
            key, began = loop.spot.key, self.world.t
            self.fell((0., 1), (9., 1), (3., 1), (1., -1))
            self.world.advance(20.)
            with self.subTest(way), patch.object(loop, "_onward", return_value=0.):
                loop._visited(self.world.t) if way == "打完了" else loop._skip("够得着的都打完了")
                self.assertAlmostEqual(began + 9. + hunt_loop.LAST_S + loop.spot.respawn_s, loop.run["due"][key], delta=.1)

    def test_the_next_run_knows_what_was_just_cleared(self):
        """刚打完一趟马上再开一趟（循环的单子就是这样）：不去刚打空的几处，从最早重生的那一处接着转。以前连着三处都空着，就收工了。"""
        loop = self.begin(n=8)
        drive(loop, self.world, until=lambda: loop.meter.kills and loop.run["index"] == 3 and loop.phase == "travel")
        loop.stop()
        drive(loop, self.world, until=lambda: loop.phase == "done")
        self.assertEqual("done", loop.phase)
        killed, due = self.world.killed, dict(self.world.saved["ledger"]["due"])
        self.assertEqual(3, len(due), due)
        again = start(self.world.plan, self.world, dict(hours=20., after="continue"), saved=self.world.saved)
        self.assertEqual((3, due), (again.run["index"], again.run["due"]))
        drive(again, self.world, until=lambda: again.meter.visits >= 12 or again.phase == "done")
        self.assertNotEqual("done", again.phase, again.message)
        self.assertGreater(self.world.killed, killed)
        self.assertEqual(0, again._skips)

    def test_all_just_cleared_waits_for_the_first_to_come_back(self):
        loop = self.begin(n=4)
        now = self.world.t
        keys = [spot.key for spot in self.world.plan.spots]
        saved = {"schema": hunt_loop.SCHEMA, "run": None, "ledger": {"due": {keys[0]: now + 500., keys[1]: now + 300., keys[2]: now + 90., keys[3]: now + 400., "别处": now + 50., keys[0] + "坏": "x"}}}
        again = start(self.world.plan, self.world, dict(hours=20., after="continue"), saved=saved)
        self.assertEqual((2, keys[2]), (again.run["index"], again.run["spot"]))
        self.assertEqual({key: at for key, at in again.run["due"].items()}, {key: at for key, at in saved["ledger"]["due"].items() if key in keys})
        for bad in (None, [], {"x": None}, {keys[0]: now - 5.}, {keys[0]: now + 86400.}):
            with self.subTest(bad=bad):
                fresh = start(self.world.plan, self.world, dict(hours=20.), saved={**saved, "ledger": {"due": bad}})
                self.assertEqual((0, {}), (fresh.run["index"], fresh.run["due"]))

    def test_the_old_way_is_one_switch_away(self):
        loop = self.begin()
        self.fell((0., 1))
        self.world.advance(20.)
        with patch.object(hunt_loop, "FROM_VISIT", False), patch.object(loop, "_onward", return_value=0.):
            loop._visited(self.world.t)
        self.assertAlmostEqual(self.world.t + loop.spot.respawn_s, loop.run["due"][loop.plan.spots[0].key], delta=.1)

    def test_nothing_struck_counts_from_getting_there(self):
        """一只都没打着就走开的，也从到那里算满十分钟（以前五分钟后就再来）。没去成的不算去过，照旧隔一会儿再试。"""
        for there in (True, False):
            loop = self.begin()
            drive(loop, self.world, until=lambda: loop.phase == "watch")
            key, came = loop.spot.key, self.world.t
            loop._here_at = loop._here_at if there else None
            self.world.advance(40.)
            with self.subTest(there=there), patch.object(loop, "_onward", return_value=0.):
                loop._skip("转了几圈，一只都没看到")
                self.assertAlmostEqual(came + loop.spot.respawn_s if there else self.world.t + loop.limits.retry, loop.run["due"][key], delta=3.)

    def test_looking_again_at_the_end_of_the_lap_does_not_push_it_back(self):
        """圈末又去看了一眼、还是没有的：照头一回去的时候算，不往后推。推了下一圈要在那里干等。"""
        loop = self.begin()
        drive(loop, self.world, until=lambda: loop.phase == "watch")
        with patch.object(loop, "_onward", return_value=0.):
            loop._skip("转了几圈，一只都没看到")
            due = loop.run["due"][loop.spot.key]
            self.world.advance(300.)
            loop._here_at, loop._making = self.world.t, True
            loop._skip("转了几圈，一只都没看到")
        self.assertEqual(due, loop.run["due"][loop.spot.key])

    def test_those_still_standing_are_struck_at_once(self):
        """上回就在眼前、没打成的，下一圈到了直接打，不站着等满十分钟；才过了一会儿的（只有一两处、一圈很短）不马上又走进去。"""
        for later, phase in ((400., "watch"), (100., "rest")):
            loop = self.begin(n=2)
            drive(loop, self.world, until=lambda: loop.phase == "watch")
            key = loop.spot.key
            with patch.object(loop, "_leave", side_effect=lambda after, reason="": loop._skip(reason)):
                loop._beaten("和别的奇波挤在一起")
            self.world.advance(later)
            loop.run["index"], loop.phase = 0, "travel"
            drive(loop, self.world, until=lambda: loop.phase != "travel")
            with self.subTest(later=later):
                self.assertEqual((key, phase), (loop.spot.key, loop.phase))

    def test_those_still_standing_wait_when_the_next_batch_is_due(self):
        """上回打掉两只、剩一只没打成：剩下的隔够了就直接打，可打掉的那两只马上要出来的时候（四十五秒以内）不进去，等都出来了再打。"""
        for before, phase in ((200., "watch"), (20., "rest")):
            loop = self.begin(n=2)
            drive(loop, self.world, until=lambda: loop.phase == "watch")
            self.fell((0., 2))
            with patch.object(loop, "_leave", side_effect=lambda after, reason="": loop._skip(reason)):
                loop._beaten("和别的奇波挤在一起")
            due = loop.run["due"][loop.plan.spots[0].key]
            loop.run["index"], loop.phase = 0, "travel"
            self.world.advance(due - before - self.world.t)
            with self.subTest(before=before), patch.object(loop, "_do", return_value=hunt_loop.Result(True)):
                loop._p_travel(None, self.world.t)
                self.assertEqual(phase, loop.phase)

    def test_does_not_go_back_right_when_the_next_batch_comes_out(self):
        """圈末回去补剩下的那只，正好赶上打掉的那几只重生：不去，边打边冒；反正下一圈头几处就轮到它。离重生还早的、上回一只都没打着的照去。"""
        for left, unstruck, went in ((20., False, False), (200., False, True), (20., True, True)):
            loop = self.begin(n=4)
            self.world.makes_up, now = True, self.world.t
            loop.run["index"], loop._owed, loop._bare = 3, [1], {1}
            loop.run["due"] = {spot.key: now + 500. for spot in loop.plan.spots}
            loop.run["due"][loop.plan.spots[1].key] = now + hunt_loop.leg(loop.plan.spots[3], loop.plan.spots[1], loop.plan.pace) + left
            loop._unstruck, loop._got = {loop.plan.spots[1].key} if unstruck else set(), 99
            loop._onward()
            with self.subTest(left=left, unstruck=unstruck):
                self.assertIs(went, loop._redo)

    def test_the_first_ones_out_wait_for_the_rest(self):
        """站着等重生的时候先冒出来两只：后几只几十秒里就到，等它们都出来再打，不边打边冒。还早着就看到的是上回留下的，照旧去打；上回一只都没打着的，也没有谁要等。"""
        for left, unstruck, phase in ((20., False, "rest"), (200., False, "watch"), (20., True, "watch")):
            loop = self.begin()
            drive(loop, self.world, until=lambda: loop.phase == "watch")
            key, look = loop.spot.key, self.world.look
            loop.run["due"][key] = self.world.t + left
            loop._unstruck |= {key} if unstruck else set()
            loop._go("rest")
            with self.subTest(left=left, unstruck=unstruck):
                loop._p_rest(replace(look(), targets=2, fighting=False), self.world.t)
                self.assertEqual(phase, loop.phase)

    def test_what_hatches_soon_is_told_to_the_hands(self):
        loop = self.begin()
        key, now = loop.spot.key, self.world.t
        for ahead, told in ((-2., True), (20., True), (hunt_loop.BACK_S + 5., False)):
            loop.run["due"][key] = now + ahead
            with self.subTest(ahead=ahead):
                self.assertEqual(now + ahead if told else -float("inf"), loop.soon_at())
        self.assertFalse(play.FROM_FIRST, "打到一半在跟前等后几只的不能开：打着的时候小地图不画图标")


    def at_watch(self, n=4):
        loop = self.begin(n=n)
        drive(loop, self.world, until=lambda: loop.phase == "watch")
        return loop, loop.spot.key

    def empty_again(self, loop):
        with patch.object(loop, "_onward", return_value=0.):
            loop._skip("转了几圈，一只都没看到")

    def test_those_struck_on_the_way_out_count_from_then(self):
        """找不到、正要走的时候被咬，还手打倒两只：它们从倒下算十分钟，不从到那里算（早四十秒）；下回照样等后几只。圈末回去补时打倒的也一样。"""
        for redo in (False, True):
            loop, key = self.at_watch()
            if redo:
                self.empty_again(loop)
                self.assertIn(key, loop._unstruck)
            loop._making = redo
            self.world.advance(40.)
            loop._warded = 2
            self.empty_again(loop)
            with self.subTest(redo=redo):
                self.assertGreaterEqual(loop.run["due"][key], self.world.t + loop.spot.respawn_s - .1)
                self.assertNotIn(key, loop._unstruck)

    def test_struck_after_it_was_all_done_counts_from_then_too(self):
        """打完了正要走，还手又打倒一只这一处的：照它倒下的时候算。"""
        loop, key = self.at_watch()
        self.fell((0., 3))
        with patch.object(loop, "_onward", return_value=0.):
            loop._visited(self.world.t)
        self.world.advance(30.)
        loop.phase, loop._after, loop._back = "leave", ("done", ""), None
        loop._hold_on(self.world.t)
        self.world.whereabouts = lambda: loop.spot.where
        loop._tell_fended(replace(self.world.look(), counted=(99, 1, 1)))
        self.assertGreaterEqual(loop.run["due"][key], self.world.t + loop.spot.respawn_s - .1)

    def test_some_struck_while_waiting_are_not_forgotten(self):
        """等着的时候先打倒两只，后来再没看到别的：这一处不算「一只都没打着」，下回照样等后几只。没打成又回去等的也一样。"""
        for way in ("打完了", "没打成"):
            loop, key = self.at_watch()
            loop.run["due"][key] = loop._early = self.world.t + 20.
            loop.phase, loop.run["trialed"] = "fight", 2
            self.fell((0., 2))
            loop._visited(self.world.t) if way == "打完了" else loop._beaten("和别的奇波挤在一起")
            self.world.advance(25.)
            loop._here_at = self.world.t
            loop._go("watch")
            self.empty_again(loop)
            with self.subTest(way):
                self.assertNotIn(key, loop._unstruck)

    def test_one_left_standing_does_not_hold_up_a_new_batch(self):
        """圈末回去补没打成，下一圈到的时候这一批早重生了：马上打，不为「隔五分钟」在它们跟前再站几分钟。"""
        loop, key = self.at_watch()
        self.fell((0., 2))
        self.empty_again(loop)
        due = loop.run["due"][key]
        self.world.advance(due - 60. - self.world.t)
        loop._making, loop._got, loop._falls = True, 0, []
        with patch.object(loop, "_leave", side_effect=lambda after, reason="": self.empty_again(loop)):
            loop._beaten("打了太久还没打完")
        loop._making = False
        self.world.advance(due + 20. - self.world.t)
        loop.run["index"], loop.phase, loop._doing = 0, "travel", None
        with patch.object(loop, "_do", return_value=hunt_loop.Result(True)):
            loop._p_travel(None, self.world.t)
        self.assertEqual("watch", loop.phase)

    def test_empty_last_time_is_not_waited_for(self):
        """上回一只都没有的那一处：十分钟是从到那里算的，不是真的重生，转一圈还没有就走，不当成刚到点再站一分钟。"""
        for empty, stays in ((True, False), (False, True)):
            loop, key = self.at_watch()
            loop.run["due"][key] = self.world.t - 5.
            loop._unstruck = {key} if empty else set()
            loop._since, look = self.world.t - 5., self.world.look
            self.world.look = lambda: replace(look(), targets=0, fighting=False, counted=(1, 0, 0))
            drive(loop, self.world, until=lambda: loop.run["bare"])
            with self.subTest(empty=empty):
                self.assertIs(stays, loop.phase == "watch")


class LeftTests(unittest.TestCase):
    def begin(self):
        world = World(make_plan(n=2), unsure=0., blink=0.)
        loop = start(world.plan, world, dict(hours=20., after="continue"))
        drive(loop, world, until=lambda: loop.phase == "watch")
        return world, loop

    def test_handled_means_a_new_one_there_is_new(self):
        """他说处理完了、过了凌晨四点换了一批、又问起来他说抓到了：放着的那只不记了，不然新出的一只被当成它，悄悄放过。离得远的那只照记。"""
        for way in ("处理完了", "凌晨四点", "抓到了"):
            world, loop = self.begin()
            at, far = [loop.spot.x, loop.spot.z], [9999., 9999.]
            loop.run.update(left=[at, far], placed=[at, far])
            loop._bar(at)
            if way == "处理完了":
                loop.phase = "ask"
                loop._on_off("处理完了，那里照打")
                self.assertFalse(loop._off(loop.spot))
            elif way == "凌晨四点":
                loop.run["day"], loop.phase, loop._doing = "昨天", "travel", None
                loop._p_travel(world.look(), world.t)
            else:
                loop.run["special"] = {**loop._fresh_marks(), "place": tuple(at), "kind": "异色", "guess": False}
                loop._resolved("caught")
            want = [] if way == "凌晨四点" else [far]
            with self.subTest(way):
                self.assertEqual((want, want), (loop.run["left"], loop.run["placed"]))

    def test_broken_places_are_dropped(self):
        """进度坏了一两条，好的照留，别带着坏的跑：后面拿它算距离会出错停下。"""
        world, loop = self.begin()
        bad = [None, "x", 3, [1.], [1., 2., 3.], ["x", 2], [True, 2.], [float("nan"), 0.], [float("inf"), 0.], [1., 2.]]
        got = loop._resume(dict(loop.run, left=bad, placed=bad), loop.run["day"])[0]
        self.assertEqual(([[1., 2.]], [[1., 2.]]), (got["left"], got["placed"]))

    def test_not_crossed_off_when_it_is_unknown_where_he_stands(self):
        world, loop = self.begin()
        world.soon, world.whereabouts = True, lambda: None
        loop.run["left"] = [[loop.spot.where[0], loop.spot.where[1] + 5.]]
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual(1, len(loop.run["left"]))

    def test_only_one_looked_at_from_close_by_is_crossed_off(self):
        """离落点不到五十米、小地图照不到的那只，看清了眼前没有也不算它走了；真走近看满了没有的才划掉，只看了两秒的不划。"""
        for far, soon, kept in ((45., True, True), (20., True, False), (20., False, True)):
            world = World(make_plan(n=2), unsure=0., blink=0.)
            loop = start(world.plan, world, dict(hours=20., after="continue"))
            drive(loop, world, until=lambda: loop.phase == "watch")
            world.soon, x = soon, loop.spot.where
            loop.run["left"] = [[x[0], x[1] + far]]
            drive(loop, world, until=lambda: loop.phase == "fight")
            with self.subTest(far=far, soon=soon):
                self.assertIs(kept, bool(loop.run["left"]))


class AgainTests(hands.Bench):
    def test_the_one_he_left_is_known_after_a_restart(self):
        """放着一只，进度留着，换一个新的端口接着跑：还认得出是它，不停、不问。以前端口记的那几句断了就没了，又当成新的一只。"""
        port, loop = self.begin(hands.World(n=2, gap=80.), after="continue", raise_first=False)
        world, place = self.world, [-50., 40.]
        loop.run["special"] = {**loop._fresh_marks(), "place": tuple(place), "kind": "异色", "guess": False}
        with patch.object(loop, "_say"):
            loop._resolved("left")
        self.assertEqual([place], [list(at) for at in loop.run["placed"]])
        run = loop.run
        port.said.clear()                               # 新的端口什么都不记得
        self.assertEqual([place], [list(at) for at in port._ours()])
        run["placed"] = []
        self.assertEqual([], port._ours(), "位置没看准过的不认")
        self.assertIn("placed", loop._resume(None, run["day"])[0])


if __name__ == "__main__":
    unittest.main()
