"""反复打奇波打到哪了（src/ui/hunting.py）。拿真的流程来读：那边改了名字、改了说法，这里会先知道。"""
import unittest

from src.ui import hunting
from tests.test_hunt_loop import World, drive, make_plan, start


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.plan = make_plan()
        self.world = World(self.plan)

    def working(self, **rules):
        """已经打了几只。"""
        loop = start(self.plan, self.world, rules)
        drive(loop, self.world, until=lambda: loop.meter.kills > 5)
        return loop

    def test_at_work(self):
        loop = start(self.plan, self.world)
        got = hunting.read(loop)
        self.assertEqual(((1, 4), "check", 0, 0, "", "", (), self.plan.region, 0), (got.at, got.phase, got.kills, got.minutes, got.tier, got.held, got.ask, got.region, got.found))
        loop.run["found"] = [0, None]
        self.assertEqual(2, hunting.read(loop).found, "说不准是哪一种的也算出过")
        got = hunting.read(self.working())
        self.assertGreater(got.kills, 5)
        self.assertEqual(("灵之星流", False, ""), (got.tier, got.closing, got.held), "原来是第 5 档，刷的时候调低了，结束时要调回去")
        self.assertRegex(got.mean, r"^\d")
        self.assertRegex(got.most, r"^\d")
        self.assertRegex(got.lap, r"^一圈 4 处 12 只，大约 .+，在 10 分钟以内$")

    def test_a_level_it_does_not_touch(self):
        """外服、单子上不动世界等级的：上回欠着的不说没调回去，可也得说还欠着，不能当成调回去了。没欠着的、照常调的都不算。"""
        got = hunting.read(self.working())
        self.assertEqual(("灵之星流", False), (got.tier, got.owes))
        for restore in ({"xysg": {"original": 5, "ours": [1]}}, {}):
            loop = start(self.plan, self.world, dict(tiers=False, hands_off=True), saved=dict(schema=1, run=None, ledger={"restore": restore}))
            got = hunting.read(loop)
            self.assertEqual(("", bool(restore)), (got.tier, got.owes))

    def test_what_it_is_really_doing_while_reading_the_tier(self):
        """玩家（1.1.2）：「在这看了 10 分钟了」。看等级时先要甩开旁边的奇波、掉线重进要好几分钟，不能一直写「正在看世界等级」。"""
        from src.ui.texts import TEXTS
        loop = start(self.plan, self.world)
        drive(loop, self.world, until=lambda: loop.phase == "read")
        self.world.fighting = True
        loop.step()
        self.assertEqual(("read", "chased"), (loop.phase, hunting.read(loop).phase))
        self.world.fighting, self.world.scene = False, "lost"
        loop.step()
        self.assertEqual(("read", "lost"), (loop.phase, hunting.read(loop).phase))
        for phase in ("chased", "lost", "down"):
            self.assertIn(f"state.hunting.{phase}", TEXTS)

    def test_question(self):
        self.world.answers["sweep"] = None
        loop = start(self.plan, self.world, {"swept": False})
        drive(loop, self.world, until=lambda: loop.question)
        key, text, options = hunting.read(loop).ask
        self.assertEqual(("sweep", ("先去扫图", "不扫了，直接刷")), (key, options))
        self.assertIn("扫", text)
        self.assertTrue(loop.reply(options[1], key))
        loop.step()
        self.assertEqual((), hunting.read(loop).ask)

    def test_trouble_while_it_waits(self):
        """等他来抓的时候，他的角色出了事，界面要看得到；答过了就没了。"""
        self.world.put(1)
        self.world.answers["yours"] = None
        loop = start(self.plan, self.world, {"raise_first": False})
        drive(loop, self.world, until=lambda: loop.question)
        self.assertEqual("", hunting.read(loop).alarm)
        loop.alarm = "角色倒下了，快去看一眼"
        self.assertEqual("角色倒下了，快去看一眼", hunting.read(loop).alarm)
        loop.reply("抓到了")
        self.assertEqual("", hunting.read(loop).alarm)

    def test_answered_for_him(self):
        """单子上写明照样开始的那几问，流程自己就答了，前后有一两秒那一问还挂着。当成在等人的话，人走开以后平白收到一条「停下来了，等你选一个」。"""
        from types import SimpleNamespace as NS
        from src.tasks.hunt_hands import ANYWAY
        self.world.answers["sweep"] = None
        loop = start(self.plan, self.world, {"swept": False})
        drive(loop, self.world, until=lambda: loop.question)
        self.assertEqual("sweep", hunting.read(loop).ask[0])
        self.assertTrue(loop.reply(ANYWAY["sweep"], "sweep"))
        self.assertEqual((), hunting.read(loop).ask, "已经答了，只是流程还没走到下一步")
        loop._answer = None
        for anyway, want in ((True, ()), (False, "sweep")):
            loop.port.order = NS(anyway=anyway)
            with self.subTest(anyway=anyway):
                self.assertEqual(want, hunting.read(loop).ask and hunting.read(loop).ask[0])

    def test_a_special_one_at_hand(self):
        """眼前真有一只，才说「停手了，等你来抓」。"""
        loop = self.working()
        self.assertFalse(hunting.read(loop).caught)
        loop.run["special"] = {"kind": "异色", "place": None}
        self.assertTrue(hunting.read(loop).caught)
        loop.phase = "done"
        self.assertFalse(hunting.read(loop).caught)

    def test_held_by_itself_or_by_the_user(self):
        loop = self.working()
        loop.pause()
        while loop.phase != "paused":
            loop.step()
        self.assertEqual("", hunting.read(loop).held, "用户自己按的，不用再问他怎么了")
        loop.resume()
        loop.step()
        loop._pause("有个窗口我不敢替你点，请你看一眼")
        self.assertEqual("有个窗口我不敢替你点，请你看一眼", hunting.read(loop).held)

    def test_closing_up(self):
        loop = self.working()
        loop.stop()
        loop.step()
        got = hunting.read(loop)
        self.assertEqual((True, "灵之星流"), (got.closing, got.tier))
        drive(loop, self.world)
        got = hunting.read(loop)
        self.assertEqual((False, "", "done"), (got.closing, got.tier, got.phase), "调回去了，就不再说要调")
        self.assertTrue(got.said.startswith("你按了停止。这次用了"), got.said)

    def test_nothing_to_wait_for(self):
        """照概率一只都出不了的，不能写「inf 天」。"""
        got = hunting.read(start(make_plan(rate=0.), self.world))
        self.assertEqual(("", ""), (got.mean, got.most))

    def test_names(self):
        from src.kibo.hunt_plan import pick
        for kinds, said in (([("水灵仔", False)], "水灵仔"), ([("水灵仔", True)], "水灵仔一系"), ([("水灵仔", True), ("目绒兔", True)], "水灵仔一系、目绒兔"),
                            ([("水灵仔", False), ("水灵偶", False), ("目绒兔", True)], "水灵仔等 3 种")):
            with self.subTest(said):
                self.assertEqual(said, hunting.called(pick(kinds)))

    def test_each_kind_has_its_own_line(self):
        """不止一种的，一种一句；只有一种的，总的就是它的，不说两遍。"""
        self.assertEqual((), hunting.read(self.working()).each)
        from tests.test_hunt_loop import shared_plan
        self.plan = shared_plan()
        self.world = World(self.plan, unsure=0., blink=0.)
        loop = self.working(hours=20.)
        got = hunting.read(loop)
        self.assertEqual("甲、乙", got.names)
        self.assertEqual(2, len(got.each))
        self.assertRegex(got.each[0], r"^甲：打了约 \d+ 只，出了 0 只。每小时约打 [\d.]+ 只、约 .+出一只。$")
        loop.meter.kills += 2
        self.assertEqual((*got.each, "另外顺手打了 2 只别的。"), hunting.read(loop).each, "旁边的别种也打，不说的话，上面的总数比下面几种加起来多")


class ReaderTests(unittest.TestCase):
    """从任务上读。流程走完，任务马上就把它丢开，总结却是最后一步才写上去的。"""

    def test_the_last_words_are_not_missed(self):
        from src.ui.ui_state import Reader
        read, plan = Reader(), make_plan()
        self.assertIsNone(read._hunt(None))
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.kills > 5)
        self.assertGreater(read._hunt(loop).kills, 5)
        loop.stop()
        drive(loop, world)
        self.assertTrue(read._hunt(None).said.startswith("你按了停止。这次用了"))

    def test_one_bad_look_keeps_the_last_good_one(self):
        from src.ui import ui_state
        read, plan = ui_state.Reader(), make_plan()
        loop = start(plan, World(plan))
        before = read._hunt(loop)
        loop.meter = None
        with self.assertLogs(ui_state.logger, "ERROR") as logged:
            self.assertEqual([before] * 3, [read._hunt(loop) for _ in range(3)])
        self.assertEqual(1, len(logged.output), "只记一次，不刷屏")


if __name__ == "__main__":
    unittest.main()
