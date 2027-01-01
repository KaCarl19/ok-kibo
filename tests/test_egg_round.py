"""自动跑图里的捡蛋：一个一个飞过去，捡到的记下来，捡不成的换下一个；按 F、Esc 走 AI 操控任务的出口。不碰游戏。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import egg_pick, egg_sightings, side_way
from src.kibo.egg_sightings import HAS, Nest
from src.kibo.run_summary import RunSummary
from src.kibo.route import Route, Waypoint
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import EGGS, KiboRouteTask, _EggHands


def fix(x=1000., y=1000., region="xysg", located=True, mounted=True):
    return NS(located=located, region=region, x=x, y=y, mounted=mounted, m_per_px=.2563, heading=90.)


def bare(**more):
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {"前进键": "w"}
    vars(task).update(more)
    for name in ("log_info", "info_set", "sleep"):
        setattr(task, name, Mock())
    return task


class GuardedKeyTests(unittest.TestCase):
    def test_goes_through_the_guarded_exit_and_puts_everything_back(self):
        """跑图时 AI 通道在后台桌面里是只读的；捡蛋这两下借用它的出口，用完原样还回去。"""
        task = bare(_child="助手", _child_readonly=True, cache="旧画面")
        seen = {}
        task._execute = lambda op, args, cid: seen.update(op=op, args=args, child=task._ai_child, readonly=task._child_readonly,
                                                          paid=task.allow_paid, held=task.held)
        task._guarded_key("f")
        self.assertEqual(dict(op="key", args={"key": "f", "duration": .05}, child="助手", readonly=False, paid=False, held=set()), seen)
        self.assertEqual((True, "旧画面"), (task._child_readonly, task.cache))
        self.assertNotIn("_ai_child", vars(task))
        self.assertNotIn("allow_paid", vars(task))
        task._execute = Mock(side_effect=ValueError("氪金界面"))
        with self.assertRaises(ValueError):
            task._guarded_key("f")
        self.assertTrue(task._child_readonly)


class HandsTests(unittest.TestCase):
    def setUp(self):
        self.task, self.nav, self.at = bare(), Mock(), fix()
        self.task.next_frame = Mock(return_value="画面")
        self.hands = _EggHands(self.task, self.nav, lambda: self.at, "xysg")

    def test_a_position_on_another_map_does_not_count(self):
        self.assertEqual((1000., 1000.), self.hands.where())
        self.nav.direction = NS(yaw=12.)
        self.assertEqual(12., self.hands.yaw())                          # 飞过来的航迹
        self.nav.direction = NS(yaw=None)
        self.assertEqual(90., self.hands.yaw())                          # 没有就看小地图箭头
        for self.at in (fix(region="fls"), fix(located=False)):
            self.assertIsNone(self.hands.where())
            self.assertIsNone(self.hands.yaw())

    def test_height_needs_real_terrain(self):
        self.nav._exact_book.return_value = NS(value=123.)
        self.assertEqual(123., self.hands.height())
        self.nav._exact.return_value = None
        self.assertIsNone(self.hands.height())

    def test_touching_something_on_the_way_down_settles_the_height(self):
        self.nav._exact_hold = NS(blocked=True)
        self.assertTrue(self.hands.lift(-1, .5))
        self.nav._exact_press.assert_called_once_with(-1, .5, True, resume=False)
        ground, x, y, move = self.nav._exact_blocked.call_args.args
        self.assertEqual((1000., 1000., -1, True), (x, y, move.direction, move.hover))
        self.nav._exact_blocked.reset_mock()
        for hold in (NS(blocked=False), None):
            self.nav._exact_hold = hold
            self.assertFalse(self.hands.lift(1, .5))
        self.nav._exact_blocked.assert_not_called()

    def read(self, *rows):
        self.task._executor = NS(method=NS(width=1920, height=1080))      # 那几行字都从 1184 开始
        self.task.ocr = Mock(return_value=[NS(name=name, y=y, x=x[0] if x else 1184) for name, y, *x in rows])

    def test_icons_are_measured_from_the_middle_of_the_picture(self):
        self.task.next_frame = Mock(return_value=np.zeros((1080, 1920, 3), np.uint8))
        with patch("src.kibo.nest_gauge.marks", return_value=[(np.float32(960.), np.float32(810.), 12), (420., 540., None)]):
            got = self.hands.marks()
        self.assertEqual([(0., .25, 12), (-.5, 0., None)], got)
        json.dumps(got)                                                   # 要写进跑图记录：识图给的是 numpy 的数，直接写会让整趟停下
        self.task.next_frame = Mock(return_value=None)
        self.assertIsNone(self.hands.marks())                             # 没有画面和画面上没有图标是两回事

    def test_presses_are_timed_from_a_standstill(self):
        """悬着按 0.35 秒只降 2.2 米（2026-12-22 实机），平飞中那个算法会说 4 米多。飞龙升降的快慢是固定的。"""
        self.nav.flight_rates = NS(model="吊挂", cap=9.8)
        self.assertAlmostEqual(.35, self.hands.seconds(-1, 2.4), delta=.02)
        self.nav.flight_rates = NS(model="固定", cap=9.8)
        self.assertAlmostEqual(1., self.hands.seconds(1, 5.5), places=6)

    def test_looking_down_means_the_camera_has_to_be_levelled_again(self):
        """镜头压到底时按前进是往下扎。不捡了接着飞下一个之前，得知道镜头已经不是飞行时的样子。"""
        self.task._pitch, self.task._look_px, self.task._camera_leveled = Mock(), 104, True
        self.hands.look_down()
        self.assertGreaterEqual(self.task._pitch.call_args.args[0], 1200)
        self.assertFalse(self.task._look_px or self.task._camera_leveled)

    def test_the_camera_is_levelled_and_its_tilt_is_known(self):
        self.task._level_camera, self.task._look_px = Mock(), 125
        self.hands.level()
        self.task._level_camera.assert_called_once_with()
        self.assertAlmostEqual(10.8, self.hands.pitch(), places=3)

    def test_changing_hands_goes_round_the_team(self):
        """换到场上这个人的号没有用，不会扫：一下一下轮着按。"""
        self.task._tap = Mock()
        for keys in ("1, 2,3", None):
            self.task.config["切人键"], self.hands.swaps = keys, 0
            for _ in range(3):
                self.hands.scan()
        self.assertEqual([*"231231"], [call.args[0] for call in self.task._tap.call_args_list])

    def test_reads_what_can_be_taken_from_top_to_bottom(self):
        self.read(("灌木", 90), ("神秘的蛋？？", 40))
        self.assertEqual(["神秘的蛋？？", "灌木"], self.hands.offers())
        self.read(("F", 55), ("20", 57), ("神秘的蛋？？", 58))               # 2026-12-22 实机：按键的字母、前面的小图标单独认成一行，排在了前面，就没敢按
        self.assertEqual(["神秘的蛋？？"], self.hands.offers())

    def test_a_name_floating_over_another_kibo_is_not_something_to_take(self):
        """实飞（2026-12-23）：蛋就在第一行，旁边一只 21 级奇波头上的名字正好飘在它上面，被当成了第一行，没敢按。"""
        self.read(("Lv.21", 545, 1254), ("奇波名", 548, 1258), ("神秘的蛋？？", 554))
        self.assertEqual(["神秘的蛋？？"], self.hands.offers())
        self.assertGreaterEqual(self.hands.OFFERS[1], .497)               # 那几行从 0.5 往下；名字多半飘在这上面，不去认
        self.assertLessEqual(self.hands.OFFERS[1], .505)
        self.read(("飞燕花", 554), ("飞燕花", 609, 1190), ("神秘的蛋？？", 664, 1172))
        self.assertEqual(["飞燕花", "飞燕花", "神秘的蛋？？"], self.hands.offers())

    def test_reads_what_was_given(self):
        self.read(("获得！", 40), ("普通奇波蛋·风", 500))
        self.assertEqual("普通奇波蛋·风", self.hands.reward())
        self.read(("获得！", 40))
        self.assertEqual("", self.hands.reward())
        self.read(("神秘的蛋？？", 40))
        self.assertIsNone(self.hands.reward())

    def test_closes_the_reward_only_while_it_is_there(self):
        """没有「获得」的时候再按 Esc 会打开主菜单。"""
        self.task._guarded_key, self.task._world_hud = Mock(), Mock(return_value=True)
        self.hands.reward = Mock(side_effect=["蛋"] * 8 + [None] * 9)
        self.hands.close()
        self.assertEqual(["esc", "esc"], [call.args[0] for call in self.task._guarded_key.call_args_list])
        self.task._guarded_key.reset_mock()
        self.hands.reward = Mock(return_value=None)
        self.hands.close()
        self.task._guarded_key.assert_called_once()

    def test_a_refused_key_is_not_an_accident(self):
        """出口说不能按（有付费的字、认不出）：记一笔，后面看「获得」有没有弹出来就知道成没成。"""
        self.task._guarded_key = Mock(side_effect=ValueError("氪金界面，命中「购买」"))
        self.hands.take()
        self.assertIn("购买", self.task.log_info.call_args.args[0])

    def test_turns_to_each_side_of_the_camera_with_a_tap(self):
        self.task._tap = Mock()
        for way, key in ((0, "w"), (90, "d"), (180, "s"), (270, "a")):
            self.hands.face(way)
            self.assertEqual(key, self.task._tap.call_args.args[0])
            self.assertLess(self.task._tap.call_args.args[1], .2)         # 按久了会走出蛋巢

    def test_still_by_the_nest_unless_the_icon_says_it_is_far(self):
        """没捡成的时候人在哪：站在蛋旁边画面上没有图标；从石头上掉下去了，图标又出来，写着离多远。"""
        for icons, near in (([], True), ([(.1, .1, 86)], True), ([(.1, .1, 14)], False), ([(.1, .1, None)], False)):
            self.hands.marks, self.nav.exact_source = lambda: icons, lambda region: None
            self.assertEqual(near, self.hands.by_the_nest(Nest(1, "随机蛋巢", 1000., 1000., 100.)), icons)

    def test_the_deeper_the_drop_the_larger_the_number_that_still_means_fallen(self):
        """巢在四十米高的石头顶上，掉到底以后图标写着 40 多米：不是别的巢，是自己掉下去了，高度不能按蛋巢算。"""
        foot = NS(scale=.2563, surface=lambda x, y: 60.)
        self.nav.exact_source = lambda region: foot
        for metres, near in ((44, False), (86, True)):
            self.hands.marks = lambda: [(.1, .1, metres)]
            self.assertEqual(near, self.hands.by_the_nest(Nest(1, "随机蛋巢", 1000., 1000., 100.)), metres)

    def test_gets_off_before_walking(self):
        self.task._in_navigation, self.task._tap = True, Mock()
        states = iter([fix(), fix(), fix(mounted=False)])
        self.hands.state, self.hands._lines = lambda: next(states), lambda part: []
        self.hands.dismount()
        self.task._tap.assert_called_once_with("t", .08)
        self.assertFalse(self.task._in_navigation)

    def test_the_hints_on_the_right_tell_riding_from_standing(self):
        """弗利斯实飞：人已经站在窝里、「神秘的蛋」都排在第一行了，定位那边还说骑着，当成下不了坐骑，白白飞走重来一趟。"""
        riding = ("提升高度", 10), ("降低高度", 20), ("退出骑乘", 30), ("开启骑乘轮盘长按", 40)
        for rows, state, mounted in ((riding, False, True), ((("骑乘", 10), ("开启骑乘轮盘长按", 20), ("召出奇波", 30)), True, False),
                                     ((("提升高度", 10), ("骑乘", 20), ("开启骑乘轮盘长按", 30)), True, False),       # 刚下来，前两行还没收走
                                     ((), True, True), ((), None, None)):
            self.read(*rows)
            self.at = fix(mounted=state)
            self.assertIs(mounted, self.hands.mounted(), rows)
        self.task._tap, looks = Mock(), iter([riding, riding, (("开启骑乘轮盘长按", 10),)])
        self.hands._lines = lambda part: [name for name, _ in next(looks)]
        self.hands.dismount()
        self.assertEqual(3, self.hands.sleep.call_count)


    def test_knows_its_feet_are_on_the_ground(self):
        for hint in (True, False, None):                # 认不出的不能当成还在天上
            self.task._landed = Mock(return_value=hint)
            self.assertIs(hint, self.hands.touched())

    def test_asks_before_pressing_again(self):
        """按了停止、暂停：不能再补按一下 T。"""
        asked = []

        def going():
            asked.append(1)
            if len(asked) > 1:
                raise RuntimeError("你按了停止")
        self.task._tap, self.hands.sleep = Mock(), Mock()
        self.hands._lines = lambda part: ["退出骑乘", "开启骑乘轮盘长按"]
        with self.assertRaises(RuntimeError):
            self.hands.dismount(going)
        self.assertEqual(1, self.task._tap.call_count)

    def _off(self, *looks):
        """按下 T 以后右边的提示一眼一眼是什么；到头以后一直是最后那样。返回按了几下 T、看了几眼。"""
        self.task._tap, looks, seen = Mock(), list(looks), []
        self.hands._lines = lambda part: seen.append(1) or list(looks.pop(0) if len(looks) > 1 else looks[0])
        self.hands.sleep = Mock()
        self.hands.dismount()
        return self.task._tap.call_count, len(seen)

    def test_presses_again_only_while_it_plainly_says_riding(self):
        """12-23 群落 93：T 按了没反应，看六眼就放弃，来回白飞两分钟。站着再按一下 T 会骑回去，所以认不出的时候绝不补按。"""
        riding, off = ("提升高度", "退出骑乘", "开启骑乘轮盘长按"), ("骑乘", "开启骑乘轮盘长按", "召出奇波")
        self.assertEqual((1, 2), self._off(riding, off))
        self.assertEqual(2, self._off(*[riding] * 14, off)[0], "一直写着「退出骑乘」：那一下没按进去")
        self.assertEqual(2, self._off(riding)[0], "补一下还不行就算了，不一直按")
        with patch.object(self.hands, "brisk", True):                    # 打群落的
            self.assertEqual((2, 8), self._off(*[riding] * 7, off), "看五眼就补，不在半空白挂四秒")
            self.assertEqual(3, self._off(riding)[0], "补两下还不行就算了")
        self.at = fix(mounted=True)
        for blur in ((), ("提升高度",)):
            self.assertEqual(1, self._off(blur)[0], "提示认不出：可能已经下来了")
            self.assertEqual(1, self._off(*[riding] * 11, blur)[0], "最后几眼没看清：同上")


class RoundTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(egg_sightings, "FILE", folder / "eggs.json"))
        self.nests = [Nest(1, "随机蛋巢", 1000., 1000., 100., HAS), Nest(2, "随机蛋巢", 1200., 1000., 100., HAS), Nest(3, "随机蛋巢", 5000., 5000., 100., HAS)]
        self.enterContext(patch.object(egg_sightings, "todo", lambda region: self.nests))
        self.marks = {}
        for name in ("picked", "gone"):
            self.enterContext(patch.object(egg_sightings, name, lambda region, nest, _n=name: self.marks.__setitem__(nest, _n)))
        self.enterContext(patch.object(KiboRouteTask, "_exact_ready", return_value=True))
        self.closed = self.enterContext(patch.object(egg_pick, "closed", return_value=""))
        self.near = self.enterContext(patch.object(_EggHands, "by_the_nest", return_value=False))
        self.enterContext(patch("src.kibo.no_go.zones", return_value=()))
        self.enterContext(patch("src.kibo.consent.given", return_value=True))
        door = lambda name, x, y, sub="transfer": NS(name=name, x=x, y=y, region="xysg", category="transfer", sub=sub)
        self.doors = [door("甲站", 900., 1000.), door("乙站", 4800., 5000.), door("边界", 9000., 9000., "sceneBorderTransfer")]
        self.enterContext(patch.object(module, "_transfer_data", lambda *a: (NS(points=self.doors),) * 2))
        self.task = bare(_run_summary=RunSummary(), _recorder=Mock())
        self.task._boss_points = lambda region: []
        self.task._mark_teleport_ground, self.task._still, self.task.next_frame = Mock(), Mock(), Mock()
        self.nav, self.at, self.flown = Mock(exact_stood=None), fix(1010., 1000.), []

    def go(self, *results, fly=(True, "已到达")):
        """results：每一次捡的结果，蛋名或者 Miss。"""
        return self.go_on(iter(results), fly)

    def go_on(self, results, fly=(True, "已到达")):
        def pick(port, nest, scale):
            got = next(results)
            self.at = fix(nest.x, nest.y, mounted=isinstance(got, egg_pick.Miss) and "挡" in str(got))
            if isinstance(got, Exception):
                raise got
            return got

        def flying(region, point, label, direct):
            self.at = fix(point.x, point.y)
            self.flown.append((point.x, direct))
            return fly
        with patch.object(egg_pick, "pick", pick):
            self.task._egg_round("xysg", self.nav, lambda: self.at, flying)
        return [(nest.id, egg, why) for _, nest, egg, why in self.task._run_summary.eggs]

    def test_a_book_that_cannot_be_written_does_not_end_the_round(self):
        """盘满了、被占着：这一个蛋没记下来，后面的照样去捡。"""
        with patch.object(egg_sightings, "picked", side_effect=PermissionError("被占着")):
            self.assertEqual([(1, "蛋·风", ""), (2, "蛋·火", ""), (3, "蛋·水", "")], self.go("蛋·风", "蛋·火", "蛋·水"))
        self.assertEqual([1, 2, 3], [call.kwargs["egg_done"] for call in self.task._recorder.flight.call_args_list])

    def test_picks_them_one_after_another_and_remembers(self):
        self.assertEqual([(1, "蛋·风", ""), (2, "蛋·火", ""), (3, "蛋·水", "")], self.go("蛋·风", "蛋·火", "蛋·水"))
        self.assertEqual([(1000., True), (1200., True), (5000., False)], self.flown)      # 近的直接飞，远的先传送
        self.assertEqual({1: "picked", 2: "picked", 3: "picked"}, self.marks)
        self.assertEqual([1, 2, 3], [call.kwargs["egg_done"] for call in self.task._recorder.flight.call_args_list])
        self.assertEqual((5000., 5000., 100.), self.nav.exact_stood)                      # 下一程从石头顶上起飞，高度是准的
        self.assertEqual([dict(scan=False)] * 3, [call.kwargs for call in self.task._mark_teleport_ground.call_args_list], "捡完就走，不在原地多站一秒半记扫图账")

    def test_the_edge_of_the_map_is_not_a_teleport(self):
        self.nests, self.doors = [Nest(4, "随机蛋巢", 9000., 9000., 100., HAS)], self.doors[2:]
        self.go("蛋·风")
        self.assertEqual([(9000., True)], self.flown)

    def test_after_a_miss_the_height_of_the_nest_is_not_trusted(self):
        """落在巢外面，可能从石头上滑下去了：下一程按脚下的地面算，宁可多升一点，不能当自己还在石头顶上。"""
        self.nests = self.nests[:1]
        self.go(*(egg_pick.Miss("落在蛋巢外面了，够不着蛋") for _ in range(3)))
        self.assertIsNone(self.nav.exact_stood)
        self.assertEqual(3, self.task._mark_teleport_ground.call_count)
        self.assertEqual({}, self.marks)

    def test_a_miss_right_beside_the_egg_starts_from_the_nest(self):
        """2026-12-22 实机：人还站在屋顶、石头顶上，按底下的地面算，下一次一路往上爬了二三十米。"""
        self.nests, self.near.return_value = self.nests[:1], True
        self.go(egg_pick.Miss("落在蛋巢外面了，够不着蛋"), "蛋·风")
        self.assertEqual((1000., 1000., 100.), self.nav.exact_stood)

    def test_empty_nest_is_crossed_off(self):
        gone = lambda: egg_pick.Miss("飞到上面看过了，没有蛋，挡", gone=True)
        self.nests = self.nests[:1]
        self.assertEqual([(1, "", "飞到上面看过了，没有蛋，挡")], self.go(gone()))
        self.assertFalse(vars(self.task).get("_backfill_relocate"), "骑着好好的，下一个近就直接飞")
        self.assertEqual({1: "gone"}, self.marks)
        self.assertEqual(1, len(self.flown))                                              # 看清了没有，不用再去一回

    def test_a_nest_whose_icon_was_there_on_the_way_is_not_crossed_off(self):
        """2026-12-22 弗利斯：飞过来一路读着「17m」，到了上面画面停了二十多秒，再看图标没了，蛋明明还在窝里，却记成没有，这一轮再也不去。"""
        gone = lambda: egg_pick.Miss("飞到上面看过了，没有蛋", gone=True)
        self.nests = self.nests[:1]
        looks = [(t, 1000. - 40 * t, 1000., 116., [20 + 10 * t]) for t in range(4)]
        self.task._egg_looks = [("xysg", (0., 0., 0., 0., [5]))]            # 上一个巢那一路看到的，不算这个的
        real = self.task._fetch_egg

        def fetch(*args, **more):
            fly = args[-1]
            return real(*args[:-1], lambda *a: (self.task._egg_looks.extend(("xysg", row) for row in looks), fly(*a))[1], **more)
        self.task._fetch_egg = fetch
        with patch.object(egg_sightings, "glimpsed", side_effect=lambda region, nest, rows: list(rows)[:4] == looks) as asked:
            got = self.go(gone(), gone(), gone())
        self.assertEqual({}, self.marks)
        self.assertEqual(3, len(self.flown))
        self.assertIn("到了上面就没了", got[0][2])
        self.assertEqual(("xysg", 1), asked.call_args_list[0].args[:2])

    def test_second_try_can_still_get_it(self):
        self.nests = self.nests[:1]
        self.task._still = Mock()
        self.assertEqual([(1, "蛋·风", "")], self.go(egg_pick.Miss("前面有东西挡着，过不去"), "蛋·风"))
        self.task._still.assert_called_once()                                             # 没捡成时的画面留一张，好查为什么
        self.assertTrue(self.task._backfill_relocate, "卡在那里骑着没下来：下一次先传送走再飞过去")
        self.assertEqual({1: "picked"}, self.marks)

    def test_he_switched_away_while_it_was_at_a_nest(self):
        """自己的桌面：切走过的，这一个从头再来，不占回数，也不当成「看清了没有蛋」。总有个头：有的程序会一直抢焦点。"""
        self.nests = self.nests[:1]
        for own, tries in ((True, 5), (False, 1)):
            self.task._took_over, self.task._child, self.task._aways, self.marks = True, None if own else Mock(), 0, {}
            self.flown.clear()

            def looks():
                for _ in range(4):
                    self.task._aways += 1
                    yield egg_pick.Miss("飞到上面看过了，没有蛋", gone=True)
                yield "蛋·风"
            with self.subTest(own=own):
                self.go_on(looks())
                self.assertEqual((tries, {1: "picked" if own else "gone"}), (len(self.flown), self.marks))
        self.task._child, self.flown[:] = None, []

        def always():
            while True:
                self.task._aways += 1
                yield egg_pick.Miss("挡")
        self.go_on(always())
        self.assertLess(len(self.flown), 30)

    def test_a_hiccup_beside_one_nest_does_not_end_the_round(self):
        """取不到画面、找不到窗口之类的小毛病只算这个没捡成。用户叫停要当场停下。"""
        from ok.task.exceptions import CaptureException, TaskDisabledException
        from src.kibo.game_launcher import LaunchPaused
        self.nests, self.task._still = self.nests[:2], Mock()
        got = self.go(CaptureException("没有画面"), RuntimeError("请将游戏切到前台后重试"), "蛋·火", RuntimeError("还是不行"))
        self.assertEqual([(1, "", "还是不行"), (2, "蛋·火", "")], got)
        self.assertEqual({2: "picked"}, self.marks)
        for stop in (TaskDisabledException, LaunchPaused):
            with self.assertRaises(stop):
                self.go(stop("停"))
            self.assertFalse(self.task._in_navigation)

    def test_one_that_cannot_be_reached_does_not_stop_the_rest(self):
        self.assertEqual([(1, "", "补飞受阻"), (2, "", "补飞受阻"), (3, "", "补飞受阻")], self.go(fly=(False, "补飞受阻")))
        self.assertEqual({}, self.marks)                                                  # 没到跟前，不能说它没有
        self.assertEqual(6, len(self.flown))                                              # 一圈完了各再去一次

    def test_the_ones_missed_get_another_chance_at_the_end(self):
        """2026-12-22 弗利斯：两个巢只因为传送点压在缩放条底下没点开就再也没去。一圈捡完，没捡成的各再去一次，只一次。"""
        lost = lambda: egg_pick.Miss("按了 F，没看到「获得」")
        self.task._backfill_blocked = [("xysg", (1000., 1000.))]
        self.assertEqual([(1, "蛋·风", ""), (2, "蛋·火", ""), (3, "蛋·水", "")], self.go(lost(), lost(), "蛋·火", "蛋·水", "蛋·风"))
        self.assertEqual([1000., 1000., 1200., 5000., 1000.], [x for x, _ in self.flown])
        self.assertEqual([], self.task._backfill_blocked)                                 # 刚才没飞到的那一带，这回重新试
        self.assertEqual({1: "picked", 2: "picked", 3: "picked"}, self.marks)
        self.nests, self.flown[:], self.task._run_summary = self.nests[:1], [], RunSummary()
        self.assertEqual([(1, "", "按了 F，没看到「获得」")], self.go(lost(), lost(), lost()))
        self.assertEqual(3, len(self.flown))

    def test_a_guarded_nest_is_left_and_tried_once_more_at_the_end(self):
        """打不得、没打掉的：不在原地再试，别的都捡过了再来一次；再不行就说清楚。"""
        from src.tasks.clear_hands import BESET, Beset
        self.nests = self.nests[:2]
        self.assertEqual([(1, "蛋·风", ""), (2, "蛋·火", "")], self.go(Beset(BESET), "蛋·火", "蛋·风"))
        self.assertEqual([1000., 1200., 1000.], [x for x, _ in self.flown])
        self.flown[:], self.task._run_summary = [], RunSummary()
        self.assertEqual([(1, "", BESET), (2, "蛋·火", "")], self.go(Beset(BESET), "蛋·火", Beset(BESET)))
        self.assertEqual(3, len(self.flown))

    def test_beaten_but_away_from_the_nest_gets_one_more_flight(self):
        """打掉了、人回不到原来站的地方：多飞一回，不占试两回的名额，也只多一回。"""
        from src.tasks.clear_hands import Beset
        away = lambda: Beset(egg_pick.STRAYED, again=True)
        self.nests = self.nests[:1]
        self.assertEqual([(1, "蛋·风", "")], self.go(away(), away(), "蛋·风"))
        self.flown[:], self.task._run_summary = [], RunSummary()
        self.assertEqual([(1, "", egg_pick.STRAYED)], self.go(*(away() for _ in range(5))))
        self.assertEqual(5, len(self.flown), "头一趟三回，补的那一趟两回")

    def test_a_special_one_beside_the_nest_is_written_down_and_left(self):
        from src.tasks import chest_hands
        from src.tasks.clear_hands import Beset
        self.nests = self.nests[:2]
        with patch.object(chest_hands, "_tell_special") as told:
            got = self.go(Beset(egg_pick.SPECIAL), "蛋·火")
        self.assertEqual([(1, "", egg_pick.SPECIAL), (2, "蛋·火", "")], got)
        self.assertEqual("捡蛋", told.call_args.args[2])
        self.assertEqual(2, len(self.flown), "这一趟不再来")

    def test_a_full_bag_does_not_fly_to_every_nest(self):
        """蛋背包满了，按 F 没有反应，以前会把剩下的巢一个个都飞一遍，再补一轮，要一两个小时。"""
        from src.kibo.run_summary import BackfillEnd
        silent = [lambda: egg_pick.Miss(why) for why in egg_pick.SILENT for _ in range(4)]
        self.assertEqual(8, len(silent))
        self.nests = [Nest(n, "随机蛋巢", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 6)]
        with self.assertRaisesRegex(BackfillEnd, "蛋的背包满了"):
            self.go(*(one() for one in silent))
        self.assertEqual([1, 2, 3], [nest.id for _, nest, *_ in self.task._run_summary.eggs])
        self.assertEqual(6, len(self.flown), "每个巢两回，第四个不去")

    def test_a_full_bag_after_the_whole_map_is_told_and_stops_only_the_eggs(self):
        """整图跑完顺便捡的：弹一句出来，总结里也有；路上看准、点过头要去抓的那几只和背包没关系，照样去。"""
        from src.kibo.plain_words import classify
        self.nests = [Nest(n, "随机蛋巢", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 6)]
        self.task.config[module.EGGS_AFTER], self.task._count_eggs, self.nav.floor_follow = True, Mock(), True
        flying = lambda region, point, label, direct: (setattr(self, "at", fix(point.x, point.y)), (True, "已到达"))[1]
        with patch.object(egg_pick, "pick", side_effect=lambda *_: (_ for _ in ()).throw(egg_pick.Miss(egg_pick.SILENT[1]))), \
                patch.object(KiboRouteTask, "_leave_replay_for_backfill"):
            why = self.task._picks_after(["xysg"], self.nav, lambda: self.at, flying)
        summary = self.task._run_summary
        self.assertEqual(3, len(summary.eggs))
        self.assertIsNone(summary.cancelled)
        self.assertTrue(any("蛋的背包满了" in call.args[0] and call.kwargs.get("notify") for call in self.task.log_info.call_args_list))
        self.assertEqual("other", classify(why), "不能当成出了事要他来救")
        summary.maps["xysg"].segments["第 1 段"] = "到段尾"
        self.assertRegex(summary.headline({}, why), "^跑完了：.*捡蛋半路停下了（.*蛋的背包满了")

    def test_a_bag_that_still_takes_one_is_not_full(self):
        lost = lambda why=egg_pick.SILENT[0]: egg_pick.Miss(why)
        self.nests = [Nest(n, "随机蛋巢", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 6)]
        got = self.go(lost(), lost(), lost(), lost(), "蛋·风", lost(), lost(), lost(), lost(),          # 两个没反应、捡到一个、又两个没反应
                      "蛋·火", "蛋·水", "蛋·雷", "蛋·冰")
        self.assertEqual(5, sum(bool(egg) for _, egg, _ in got))
        self.nests, self.task._run_summary = self.nests[:2], RunSummary()
        self.go(*(lost() for _ in range(6)))                                                    # 只有两个巢，补的那一回还是它们：不能数成三个
        self.assertEqual(2, len(self.task._run_summary.eggs))

    def test_other_reasons_neither_count_nor_start_over(self):
        from src.kibo.run_summary import BackfillEnd
        lost, off = lambda: egg_pick.Miss(egg_pick.SILENT[1]), lambda: egg_pick.Miss("落在蛋巢外面了，够不着蛋")
        self.nests = [Nest(n, "随机蛋巢", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 6)]
        with self.assertRaises(BackfillEnd):
            self.go(lost(), lost(), off(), off(), lost(), lost(), lost(), lost())
        self.assertEqual(4, len(self.task._run_summary.eggs))

    def test_guarded_nests_say_nothing_about_the_bag(self):
        """固定的大巢有奇波守着，捡的动作本来就常被打断。"""
        self.nests = [Nest(n, "固定蛋点", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 5)]
        self.assertTrue(all(nest.fixed for nest in self.nests))
        self.assertEqual(4, len(self.go(*(egg_pick.Miss(egg_pick.SILENT[0]) for _ in range(12)))))

    def test_taking_the_yes_back_stops_before_the_next_nest(self):
        from src.kibo.run_summary import BackfillEnd
        with patch("src.kibo.consent.given", side_effect=[True, False, False]), self.assertRaises(BackfillEnd) as end:
            self.go("普通奇波蛋·风", "普通奇波蛋·火", "普通奇波蛋·水")
        self.assertIn("收回", str(end.exception))
        self.assertEqual(1, len(self.task._run_summary.eggs))

    def test_another_server_stops_before_the_next_nest(self):
        """开头没认出是哪个服、飞到半路才认出是日服的：按 F 那一步过不去，不再一个个白飞。"""
        real = self.task._fetch_egg

        def fetch(*args, **more):
            self.task._game_lang = "ja"
            return real(*args, **more)
        self.task._fetch_egg = fetch
        with patch.object(egg_pick, "pick", return_value="普通奇波蛋·风"), patch.dict(module.servers.CAN["ja"], {"egg": module.servers.SHUT}):
            why = self.task._egg_trip(["xysg"], self.nav, lambda: self.at, lambda *a: self.flown.append(a) or (True, ""))
        self.assertIn("日服现在还不能捡蛋", why)
        self.assertEqual(1, len(self.flown))

    def test_a_new_round_tries_the_ones_missed_last_time(self):
        """上一轮传送没成的巢，再点一次「去捡蛋」要重新试，不能记着「附近受阻」一直跳过。"""
        self.task._backfill_blocked, self.task._egg_round = [("xysg", (1000., 1000.))], Mock()
        self.task._egg_trip(["xysg"], self.nav, lambda: self.at, None)
        self.assertEqual([], self.task._backfill_blocked)

    def test_a_map_already_picked_clean_is_not_mentioned(self):
        """两张图一起捡，头一张捡完了才停的，再点「接着捡剩下的」：头一张已经没有了，不能弹「还不知道哪个蛋巢有蛋」。"""
        left = {"fls": self.nests[:1]}
        with patch.object(egg_sightings, "todo", lambda region: left.get(region, [])):
            self.task._egg_round = Mock()
            self.assertEqual("", self.task._egg_trip(["xysg", "fls"], self.nav, lambda: self.at, None))
            self.assertEqual(["fls"], [call.args[0] for call in self.task._egg_round.call_args_list])
            left.clear()
            del self.task._egg_round
            self.task._egg_trip(["xysg", "fls"], self.nav, lambda: self.at, None)       # 哪张都没有：照样说为什么没去，不能一声不响
            self.assertEqual(2, sum("还不知道哪个蛋巢有蛋" in call.args[0] for call in self.task.log_info.call_args_list))

    def test_stops_with_a_reason_when_the_run_must_end(self):
        from src.kibo.run_summary import BackfillEnd
        self.nests = self.nests[:2]
        self.task._egg_round = Mock(side_effect=[None, BackfillEnd("发现付费相关画面，结束补飞")])
        self.assertIn("付费", self.task._egg_trip(["xysg", "fls", "xll"], self.nav, lambda: self.at, None))
        self.assertEqual(2, self.task._egg_round.call_count)
        self.task._egg_round = Mock()
        self.assertEqual("", self.task._egg_trip(["xysg", "fls"], self.nav, lambda: self.at, None))
        self.task._mark_teleport_ground.assert_not_called()

    def test_a_find_that_ends_the_round_also_ends_the_flying(self):
        """发现了就停：松键那一下没取消游戏的自动前进，坐骑会自己一直往前飞，离开刚找到的那只。"""
        from src.kibo.run_summary import FOUND, BackfillEnd
        for why, times in ((FOUND, 1), ("发现付费相关画面，结束补飞", 0)):
            self.task._egg_round, self.task._release_forward_hard = Mock(side_effect=BackfillEnd(why)), Mock()
            self.assertEqual(why, self.task._egg_trip(["xysg"], self.nav, lambda: self.at, None))
            self.assertEqual(times, self.task._release_forward_hard.call_count, why)

    def test_the_first_nest_is_reached_by_teleport_when_flying_there_is_no_good(self):
        """补漏的时间正好在传送途中用完：旧高度不能用。停在空气墙围住的首领洞里：飞不出去。都先传送走。"""
        self.task._egg_round = Mock()
        for pending, at, away in ((False, self.at, False), (True, self.at, True), (False, fix(x=1298., y=3360.), True)):
            self.task._backfill_relocate, self.task._transfer_pending = False, pending
            self.task._egg_trip(["xysg"], self.nav, lambda at=at: at, None)
            self.assertIs(away, self.task._backfill_relocate, (pending, at))

    def test_setting_off_on_foot_knows_how_high_it_stands(self):
        """开始时人站在地上、第一个巢就在旁边不用传送：从脚下的地面算起，不然到了那里不知道多高。刚开始那几拍看不出骑没骑，等一等。"""
        foot, unsure = fix(mounted=False), fix(mounted=None)
        self.task._egg_round, seen = Mock(), iter([unsure, unsure, foot])
        self.task._egg_trip(["xysg"], self.nav, lambda: next(seen), None)
        self.task._mark_teleport_ground.assert_called_once_with(foot)
        self.task._mark_teleport_ground.reset_mock()
        self.task._egg_trip(["xysg"], self.nav, lambda: unsure, None)                     # 一直看不出来：不能当成站在地上
        self.task._mark_teleport_ground.assert_not_called()

    def test_nests_that_are_covered_are_left_out_with_a_reason(self):
        self.closed.side_effect = lambda ground, nest, *a: "在山洞里" if nest.id == 2 else ""
        self.assertEqual({(1, "蛋·风", ""), (3, "蛋·水", ""), (2, "", "在山洞里")}, set(self.go("蛋·风", "蛋·水")))

    def test_one_with_a_lid_is_flown_to_from_outside_and_left_by_teleport(self):
        """从旁边进的先飞到那一面外头，不飞到它头上；捡没捡到都不在盖子底下召坐骑，下一程先传送走。"""
        side = side_way.Side(90., 20., 0., 0., 0., 2.)
        for got in ("蛋·风", egg_pick.Miss("旁边有东西挡着，进不去")):
            self.nests, self.flown, self.task._run_summary.eggs = [Nest(1, "随机蛋巢", 1000., 1000., 100., HAS, side=side)], [], []
            self.task._backfill_relocate = False
            self.go(*[got] * 3)
            self.assertAlmostEqual(1000. + 20. / METERS_PER_PIXEL["xysg"], self.flown[0][0], places=3)
            self.assertTrue(self.task._backfill_relocate)

    def test_shut_from_the_side_is_not_gone_back_to(self):
        """从旁边进不去的，里头已经退出来再试过一回：一圈捡完不再去，也不算没有蛋。认不出自己在哪的，传送走就好了，照旧再去。"""
        for miss, times in ((side_way.Shut(side_way.UNSEEN), 1), (egg_pick.Miss("认不出自己在哪"), 3)):
            self.nests, self.flown, self.task._run_summary.eggs = [Nest(1, "随机蛋巢", 1000., 1000., 100., HAS, side=side_way.Side(90., 20., 0., 0., 0., 2.))], [], []
            self.assertEqual([(1, "", str(miss))], self.go(*[miss] * 3))
            self.assertEqual((times, {}), (len(self.flown), self.marks))

    def test_says_what_to_do_when_nothing_is_known(self):
        self.nests = []
        self.assertEqual([], self.go())
        self.assertIn("先跑一趟", self.task.log_info.call_args.args[0])


class StartTests(unittest.TestCase):
    def test_first_time_needs_a_yes(self):
        """主人选的 D06：捡蛋第一次用要用户确认。没点过头就不动手，连游戏都不开。"""
        from src.kibo import consent
        task = bare()
        task.config["路线来源"] = EGGS
        for name in ("_migrate_defaults", "_default_route_source", "_start_child"):
            setattr(task, name, Mock())
        task._restore_game = Mock(side_effect=InterruptedError)
        with patch("src.kibo.map_service.uses_child_session", return_value=True), \
                patch.object(consent, "given", side_effect=lambda kind, who="": yes and (kind, who) == ("first_r2", "捡蛋")):
            yes = False
            task._run_route()
            self.assertIn("点头", task.log_info.call_args.args[0])
            task._restore_game.assert_not_called()
            yes = True
            with self.assertRaises(InterruptedError):                    # 点过头：往下走，去开游戏
                task._run_route()

    def test_flies_straight_there_without_a_teleport(self):
        me = Mock(_run_summary=Mock(), _transfer_failures=0)
        me._backfill_blocked, me._backfill_relocate = [], False
        nav = NS(flight=NS(target=50., height=0.), touch_probe=None, on_skip=None, walk=Mock(), floor_follow=True, exact_source=lambda region: "地面")
        route = Route("捡蛋", "xysg", [Waypoint(1000., 1000.)])
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            self.assertEqual((True, "已到达"), KiboRouteTask._backfill_point(me, nav, route, lambda: fix(900., 1000.), Mock(), True, direct=True))
            me._transfer.assert_not_called()
            me._backfill_relocate = True                                                  # 刚才卡住过：还是先传送走
            KiboRouteTask._backfill_point(me, nav, route, lambda: fix(900., 1000.), Mock(), True, direct=True)
        self.assertTrue(me._transfer.call_args.kwargs["force"])


class SummaryTests(unittest.TestCase):
    def test_one_line_for_the_user(self):
        clock = [0.]
        summary = RunSummary(clock=lambda: clock[0])
        nest = Nest(1, "随机蛋巢", 1., 2., 3.)
        summary.eggs += [("xysg", nest, "普通奇波蛋·风", ""), ("xysg", nest, "普通奇波蛋·风", ""), ("xysg", nest, "普通奇波蛋·火", ""), ("xysg", nest, "", "在山洞里")]
        clock[0] = 600.
        self.assertEqual("捡蛋结束：新芽山谷，用时 10 分钟，捡到 3 个（普通奇波蛋·风 2、普通奇波蛋·火 1），1 个没捡成。", summary.headline({"xysg": "新芽山谷"}))
        self.assertIn("没捡完（中途停止了）", summary.headline({"xysg": "新芽山谷"}, "中途停止了"))
        text = "\n".join(summary.lines({}, {"xysg": "新芽山谷"}))
        self.assertIn("在山洞里", text)
        self.assertIn("普通奇波蛋·火", text)

    def test_an_ordinary_run_says_nothing_about_eggs(self):
        summary = RunSummary()
        summary.maps["xysg"].segments["第 1 段"] = "到段尾"
        self.assertNotIn("蛋", summary.headline({"xysg": "新芽山谷"}))
        summary.eggs = [("xysg", Nest(1, "随机蛋巢", 1., 2., 3.), "普通奇波蛋·风", ""), ("xysg", Nest(2, "随机蛋巢", 1., 2., 3.), "", "在山洞里")]
        line = summary.headline({"xysg": "新芽山谷"})                                     # 跑完顺便捡的：还是那句跑图总结，后面带一句
        self.assertIn("跑完了：新芽山谷", line)
        self.assertIn("顺便捡到 1 个蛋", line)


class AfterRunTests(unittest.TestCase):
    """跑完整图顺便捡蛋：先把这一趟看到的记下来，再去捡。"""

    def setUp(self):
        from src.kibo import consent
        self.order = []
        self.task = bare(_recorder=NS(folder="这一趟"), _count_eggs=lambda folder: self.order.append(("记", folder)),
                         _egg_trip=lambda regions, *a: self.order.append(("捡", regions)) or "")
        self.task.config[module.EGGS_AFTER] = True
        self.agreed = self.enterContext(patch.object(consent, "given", return_value=True))
        self.enterContext(patch.object(egg_sightings, "todo", lambda region: ["巢"] if region == "fls" else []))
        self.leave = self.enterContext(patch.object(KiboRouteTask, "_leave_replay_for_backfill"))

    def go(self):
        self.task._picks_after(["xysg", "fls"], NS(floor_follow=True), "定位", "飞")
        return self.order

    def test_counts_what_it_saw_then_goes(self):
        self.assertEqual([("记", "这一趟"), ("捡", ["fls"])], self.go())                    # 没有蛋的图不用去
        self.leave.assert_called_once()                                                  # 先清掉回放专用的状态，和补飞一样

    def test_only_when_the_user_turned_it_on(self):
        self.task.config[module.EGGS_AFTER] = False
        self.assertEqual([], self.go())

    def test_not_on_another_server(self):
        for lang in ("ja", "zh-TW"):
            self.task._game_lang = lang
            self.assertEqual([], self.go())
            self.assertIn({"ja": "画面上还没认出是日服", "zh-TW": "画面上还没认出是繁中服"}[lang], self.task.log_info.call_args.args[0])
        self.task._game_lang = "zh-CN"
        self.assertEqual([("记", "这一趟"), ("捡", ["fls"])], self.go())

    def test_replays_and_drawn_lines_are_not_whole_map_runs(self):
        self.task._replay_plan = "xysg", "一条线"
        self.assertEqual([], self.go())

    def test_a_run_told_to_stop_stays_stopped(self):
        """「发现后」设成记录并停止，补飞时找到了一只：不能又飞走去捡几十分钟的蛋。"""
        self.task._run_summary = NS(cancelled="已按发现特殊奇波后的设置停下", flown=False)
        self.assertEqual([], self.go())
        self.assertIn("发现特殊奇波", self.task.log_info.call_args.args[0])
        self.assertFalse(self.task._run_summary.flown)

    def test_marks_the_routes_as_flown_before_going(self):
        self.task._run_summary = NS(cancelled=None, flown=False)
        self.go()
        self.assertTrue(self.task._run_summary.flown)
        self.assertIn("整图全部跑完", self.task.log_info.call_args_list[0].args[0])

    def test_says_what_is_really_missing(self):
        """贴地没开的时候捡不了。原来说成「没有这张图的游戏地形数据」，用户会去查一个不存在的问题。"""
        self.task._picks_after(["xysg", "fls"], NS(floor_follow=False), "定位", "飞")
        self.assertEqual([], self.order)
        self.assertIn(module.FOLLOW_SWITCH, self.task.log_info.call_args.args[0])

    def test_first_time_still_needs_a_yes(self):
        self.agreed.return_value = False
        self.assertEqual([], self.go())
        self.assertIn("点头", self.task.log_info.call_args.args[0])

    def test_trouble_with_eggs_does_not_spoil_a_finished_run(self):
        def broken(*_):
            raise RuntimeError("连着传送失败")
        self.task._egg_trip = broken
        self.go()
        self.assertIn("连着传送失败", self.task.log_info.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
