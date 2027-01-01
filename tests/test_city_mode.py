"""弗利斯城的单人、多人模式：看得出是哪一种、一步一步切成单人；切好了才飞进城，没切成就说清楚。图是 2026-12-30 实机截的那几小块拼的。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import cv2
import numpy as np

from src.kibo import no_go
from src.kibo.channel import crowd, scenes, work
from src.kibo.channel.pages import Look, Word, recognise
from src.kibo.channel.tier import Done, Rest, Tap

WORLD = [("骑乘", .94, .60), ("开启骑乘轮盘", .90, .635), ("星结奇波", .93, .67), ("动作表情", .93, .705), ("唤回奇波", .93, .74), ("编队", .93, .165)]
LINE = [("当前线路：8", .197, .044)]
PAGE = [("模式选择", .06, .05), ("当前线路：8", .60, .204), ("单人模式", .42, .695), ("多人模式", .70, .695), ("确认", .5, .84)]


def look(words, minimap=True, **more):
    return Look([Word(text, x, y) for text, x, y in words], minimap=minimap, lang="zh-CN", **more)


def blank():
    return np.full((1080, 1920, 3), 90, np.uint8)


def person():
    """单人模式：圆钮是那个小人。"""
    frame, icon = blank(), crowd._person()
    h, w = icon.shape
    frame[46 - h // 2:46 - h // 2 + h, 292 - w // 2:292 - w // 2 + w] = icon[..., None]
    return frame


def page(chosen):
    """选中的那张是彩色的，另一张是线稿。"""
    frame = np.full((1080, 1920, 3), 200, np.uint8)
    x, y, right, bottom = crowd.CARDS[0 if chosen == "alone" else 1]
    frame[round(y * 1080):round(bottom * 1080), round(x * 1920):round(right * 1920)] = (200, 150, 110)
    other = crowd.CARDS[1 if chosen == "alone" else 0]
    frame[round(other[1] * 1080):round(other[3] * 1080), round(other[0] * 1920):round(other[2] * 1920)] = (200, 190, 180)
    return frame


class Game:
    """假的游戏：点哪里变成什么样，和实机一样。"""

    def __init__(self, at="crowd", deaf=()):
        self.at, self.deaf, self.taps, self.now = at, set(deaf), [], 0.

    def see(self):
        return {"crowd": (look(WORLD + LINE), blank()), "alone": (look(WORLD), person()), "outside": (look(WORLD), blank()),
                "page:crowd": (look(PAGE, False), page("crowd")), "page:alone": (look(PAGE, False), page("alone"))}[self.at]

    def tap(self, move):
        self.taps.append((move.what, move.loose))
        if move.what in self.deaf:
            return
        self.at = {("crowd", crowd.OPEN): "page:crowd", ("page:crowd", crowd.PICK): "page:alone", ("page:alone", crowd.CONFIRM): "alone"}[self.at, move.what]

    def play(self, job, seconds=90.):
        while self.now < seconds:
            move = job.step(*self.see(), self.now)
            if isinstance(move, Done):
                return move
            if isinstance(move, Tap):
                self.tap(move)
            self.now += .35
        raise AssertionError("没完没了")


class Reading(unittest.TestCase):
    def test_which_mode_is_on(self):
        self.assertEqual(crowd.CROWD, crowd.mode(look(WORLD + LINE), blank()))
        self.assertEqual(crowd.ALONE, crowd.mode(look(WORLD), person()))
        self.assertEqual("", crowd.mode(look(WORLD), blank()), "出了城没有那个钮")
        self.assertEqual("", crowd.mode(look(WORLD), None))
        for size in ((1280, 720), (2560, 1440), (3840, 2160)):
            self.assertEqual(crowd.ALONE, crowd.mode(look(WORLD), cv2.resize(person(), size, interpolation=cv2.INTER_AREA)), size)

    def test_the_page_is_known_and_so_is_the_chosen_card(self):
        self.assertEqual("play_mode", recognise(look(PAGE, False)).scene)
        self.assertEqual("play_mode", recognise(look(PAGE, True)).scene, "左上角的花纹会被当成小地图")
        self.assertEqual((crowd.PICKED_CROWD, crowd.PICKED_ALONE, ""), (crowd.picked(page("crowd")), crowd.picked(page("alone")), crowd.picked(blank())))
        self.assertIn("play_mode", scenes.SCENES)


class Switching(unittest.TestCase):
    def test_from_crowd_to_alone(self):
        """先按住 Alt 点圆钮，再选单人，再确认；换好了以左上角变成小人为准。"""
        game = Game()
        done = game.play(crowd.Alone())
        self.assertEqual((True, True), (done.ok, done.value))
        self.assertEqual([(crowd.OPEN, True), (crowd.PICK, False), (crowd.CONFIRM, False)], game.taps)

    def test_already_alone_touches_nothing(self):
        game = Game("alone")
        done = game.play(crowd.Alone())
        self.assertEqual(((True, False), []), ((done.ok, done.value), game.taps))

    def test_a_deaf_button_is_tried_three_times(self):
        for step, at in ((crowd.OPEN, "crowd"), (crowd.PICK, "page:crowd"), (crowd.CONFIRM, "page:alone")):
            with self.subTest(step):
                game = Game(at, deaf=(step,))
                done = game.play(crowd.Alone())
                self.assertEqual((False, "stuck", crowd.TRIES), (done.ok, done.note, len(game.taps)))
                self.assertIn(step, done.message)

    def test_outside_the_city_it_gives_up_without_a_tap(self):
        game = Game("outside")
        done = game.play(crowd.Alone())
        self.assertEqual((False, "unseen", []), (done.ok, done.note, game.taps))
        self.assertLess(game.now, 15.)

    def test_never_on_a_foreign_server_or_another_page(self):
        abroad = look(WORLD + LINE)
        done = crowd.Alone().step(Look(abroad.words, minimap=True, lang="ja"), blank(), 0.)
        self.assertEqual((False, "foreign"), (done.ok, done.note))
        job, shop = crowd.Alone(), look([("商城", .06, .05), ("充值", .5, .5), ("￥648", .6, .6)], False)
        moves = [job.step(shop, blank(), k * .35) for k in range(8)]
        self.assertFalse([one for one in moves if isinstance(one, Tap)])
        self.assertFalse(moves[-1].ok)

    def test_no_picture_ends_it(self):
        job, now, move = crowd.Alone(), 0., Rest()
        while not isinstance(move, Done) and now < 200:
            move, now = job.step(None, None, now), now + 1.
        self.assertFalse(move.ok)

    def test_the_hand_holds_alt_only_where_the_cursor_is_locked(self):
        hands, moves = MagicMock(), iter((Tap(.1, .2, "圆钮", loose=True), Tap(.3, .4, "卡片"), Done(True)))
        hands.look.return_value = look(WORLD)
        work.drive(hands, SimpleNamespace(step=lambda *_a: next(moves), doing=""))
        hands.loose.assert_called_once_with(.1, .2, "圆钮")
        hands.spot.assert_called_once_with(.3, .4, "卡片")

    def test_the_last_look_goes_along(self):
        """认字要半秒多：点以前再看一眼，圆钮不在老地方的不点。"""
        hands, moves, still = MagicMock(), iter((Tap(.1, .2, "圆钮", loose=True, still=len), Done(True))), len
        hands.look.return_value = look(WORLD)
        work.drive(hands, SimpleNamespace(step=lambda *_a: next(moves), doing=""))
        hands.loose.assert_called_once_with(.1, .2, "圆钮", still)
        noise = np.random.default_rng(3)
        one, other = (noise.integers(0, 255, (1080, 1920, 3), np.uint8) for _ in range(2))
        self.assertEqual((True, True, False), (crowd._there(one, one), crowd._there(one, (one * .9 + 8).astype(np.uint8)), crowd._there(one, other)))

    def test_alt_and_the_click_are_one_command(self):
        """分成按下、点、松开三条的，点以前要认半秒多的字：后台的看守两秒没命令就把 Alt 松了，那一下成了挥一刀；自己的桌面上又把它当成是玩家按着的，不肯点。"""
        from src.tasks.AIControlTask import _Hands
        hands, sent = _Hands.__new__(_Hands), []
        hands._do = lambda op, **a: sent.append((op, a)) or {"late": "still" in a}
        self.assertIsNone(hands.loose(.1, .2))
        self.assertIs(False, hands.loose(.1, .2, "圆钮", len))
        self.assertEqual([("click", dict(x=.1, y=.2, alt=True)), ("click", dict(x=.1, y=.2, alt=True, still=len))], sent)

    def test_on_his_own_desktop_too(self):
        from src.tasks.AIControlTask import AIControlTask
        for front, broken in ((True, None), (False, None), (True, RuntimeError("点不了"))):
            sent, held = [], []
            task = SimpleNamespace(held=set(), hwnd=SimpleNamespace(is_foreground=lambda: front), _check_owner=lambda: None, _wheel_click_until=5.,
                                   send_key_down=lambda key: sent.append(("down", key)), _release=lambda key: sent.append(("up", key)),
                                   click=Mock(side_effect=broken or (lambda x, y, key: (held.append(task._alt_held), sent.append(("click", x, y))))))
            with patch("src.tasks.AIControlTask.time.sleep"), self.subTest(front=front, broken=broken):
                if front and not broken:
                    AIControlTask._alt_click(task, .1, .2, "left")
                    self.assertEqual([True], held, "按着 Alt 的那一下，点的那边认得出")
                else:
                    self.assertRaises((ValueError, RuntimeError), AIControlTask._alt_click, task, .1, .2, "left")
                self.assertEqual([("down", "alt"), *([("click", .1, .2)] if front and not broken else []), ("up", "alt")], sent)
                self.assertFalse(task._alt_held)

    def test_the_screen_is_not_read_while_alt_is_down(self):
        """补漏的时候点左上角：整屏的字按下去以前刚认过。点的那一下又认一遍，Alt 要多按一两秒。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        for held in (True, False):
            task = SimpleNamespace(_run_summary=Mock(deadline=9.), _alt_held=held, _verify_backfill_screen=Mock())
            KiboRouteTask._screen_before_click(task)
            self.assertEqual((1, 0) if held else (0, 1), (task._run_summary.check.call_count, task._verify_backfill_screen.call_count))

    def test_stopped_while_alt_is_down(self):
        """按着 Alt 的那半秒里点了停止：框架的松键先查「停了没有」，抛错，键就一直按着。要绕过它直接松。"""
        from ok.task.exceptions import TaskDisabledException
        from src.tasks.AIControlTask import AIControlTask
        stopped, forced = Mock(side_effect=TaskDisabledException), Mock()
        task = SimpleNamespace(held=set(), hwnd=SimpleNamespace(is_foreground=lambda: True), _check_owner=Mock(side_effect=ValueError("停了")), _wheel_click_until=5.,
                               send_key_down=Mock(), _release=stopped, _force_release=forced, _pressed={"alt"}, click=Mock())
        with patch("src.tasks.AIControlTask.time.sleep"):
            self.assertRaises(ValueError, AIControlTask._alt_click, task, .1, .2, "left")
        forced.assert_called_once_with("alt")
        self.assertEqual((set(), set()), (task.held, task._pressed))
        task.click.assert_not_called()


INSIDE, OUTSIDE = (3150., 3400.), (2600., 3482.)


class Zones(unittest.TestCase):
    def setUp(self):
        self.addCleanup(no_go.solo, no_go.solo())
        no_go.solo(False)
        self.enterContext(patch.object(no_go, "CONFIG", Path("没有这一份.json")))
        self.enterContext(patch.object(no_go, "_known", lambda region, key, which=None: True))
        self.enterContext(patch("src.kibo.game_version.server", return_value="zh-CN"))

    def closed(self, at, *more):
        return any(zone.contains(at) for zone in no_go.zones("fls", .3634, *more))

    def test_the_city_opens_once_it_is_known_to_be_alone(self):
        self.assertEqual((True, True, False), (self.closed(INSIDE), self.closed(INSIDE, True), self.closed(INSIDE, True, True)))
        self.assertFalse(self.closed(OUTSIDE, True))
        no_go.solo(True)
        self.assertEqual((True, False), (self.closed(INSIDE), self.closed(INSIDE, True)), "不照真实地形飞的照旧不进")
        with patch.object(no_go, "CITY_OPEN", False):
            self.assertEqual((True, True), (self.closed(INSIDE, True), self.closed(INSIDE, True, True)))

    def test_without_the_terrain_or_abroad_it_stays_shut(self):
        no_go.solo(True)
        with patch.object(no_go, "_known", lambda region, key, which=None: False):
            self.assertTrue(self.closed(INSIDE, True, True))
        with patch("src.kibo.game_version.server", return_value="ja"):
            self.assertTrue(self.closed(INSIDE, True, True))

    def test_only_the_city_opens(self):
        """空气墙、留着的那几个圈照旧。"""
        was = no_go.definitions("fls", True)
        no_go.solo(True)
        gone = [row for row in was if row not in no_go.definitions("fls", True)]
        self.assertEqual(["弗利斯城邦城区"], [row["name"] for row in gone])
        self.assertEqual(no_go.definitions("xysg", True), no_go.definitions("xysg", True, True))

    def test_the_map_only_draws_what_cannot_be_entered(self):
        """有真实地形的，手画的圈一个都不画，空气墙、他自己画的照旧画；没有地形的，手画的都还管用，照旧画。"""
        mine = {"name": "我自己画的", "polygon": [[10, 10], [20, 10], [20, 20]], "margin_m": 5}
        rows = no_go._rows
        with patch.object(no_go, "_rows", lambda region: [*rows(region), mine]):
            for region in ("xysg", "fls"):
                names = [row["name"] for row in no_go.drawn(region)]
                self.assertEqual(["我自己画的"], [name for name in names if "空气墙" not in name], region)
                self.assertTrue([name for name in names if "空气墙" in name], region)
                with patch.object(no_go, "_known", lambda region, key, which=None: False):
                    self.assertEqual(no_go.definitions(region), no_go.drawn(region))

    def test_where_the_city_is(self):
        self.assertEqual((True, False, False), (no_go.in_city("fls", *INSIDE), no_go.in_city("fls", *OUTSIDE), no_go.in_city("xysg", *INSIDE)))


class Hands:
    """city_hands 自己的那双手，看到什么由测试给。"""
    keys, pages, clock = [], [], 0.

    def __init__(self, task, record):
        self.task = task

    def now(self):
        return Hands.clock

    def _mind(self):
        pass

    def look(self):
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    def key(self, name):
        self.keys.append(name)

    def sleep(self, seconds):
        Hands.clock += seconds


class Going(unittest.TestCase):
    """要进城的那一程：先传送进城，换好了才飞。"""

    def setUp(self):
        from src.tasks import city_hands
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.city = city_hands
        self.addCleanup(no_go.solo, no_go.solo())
        no_go.solo(False)
        self.task = MagicMock(_backfill_relocate=True, hunt=None, paused=False)
        self.task.executor.blocked_by_pause.return_value = False
        vars(self.task).update(hunt=None)
        self.node = SimpleNamespace(region="fls", category="transfer", name=city_hands.NODE, x=2919., y=3402.)
        self.enterContext(patch.object(city_hands, "_node", lambda: self.node))
        self.transfer = self.enterContext(patch.object(KiboRouteTask, "_transfer"))
        self.enterContext(patch.object(KiboRouteTask, "_finish_transfer_timing"))
        self.hands = self.enterContext(patch("src.tasks.hunt_hands.RouteHands", Hands))
        Hands.keys, Hands.pages = [], [look(WORLD)]
        self.at = SimpleNamespace(located=True, region="fls", x=OUTSIDE[0], y=OUTSIDE[1])
        self.where = lambda: self.at
        self.drive = self.enterContext(patch.object(work, "drive", return_value=Done(True, True)))

    def test_once_a_run(self):
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.assertTrue(no_go.solo())
        self.assertIs(False, self.task._backfill_relocate, "刚传送过来，从这里起飞")
        self.assertEqual(self.node, self.transfer.call_args.kwargs["station"].point)
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.assertEqual(1, self.transfer.call_count)

    def test_says_why_when_it_did_not_work(self):
        for done, said in ((Done(False, None, "stuck", "点「确认」试了 3 次都不行"), self.city.STILL), (Done(False, None, "unseen", "左上角没看到按钮。"), "左上角没看到按钮")):
            self.drive.return_value = done
            self.assertEqual(said, self.city.solo(self.task, Mock()))
            self.assertFalse(no_go.solo())
            self.assertIs(True, self.task._backfill_relocate, "站在城里召不出坐骑，下一处先传送走")
            self.city.afresh(self.task)
        self.drive.return_value, self.drive.side_effect = None, work.Halted("后台桌面的助手断了一下。")
        self.assertEqual("后台桌面的助手断了一下", self.city.solo(self.task, Mock()))

    def test_a_pause_is_waited_out(self):
        """暂停、切走都不是没换成：等他继续、切回来，从头再看。"""
        for halt in (work.Halted("你按了暂停"), work.Away(work.AWAY)):
            self.city.afresh(self.task)
            self.drive.side_effect = [halt, halt, Done(True, True)]
            self.task._require_front.reset_mock()
            self.assertEqual("", self.city.solo(self.task, Mock()))
            self.assertEqual(2, self.task._require_front.call_count)
        self.city.afresh(self.task)
        self.drive.side_effect = work.SignedOut("号在别处登录了")
        self.assertRaises(work.SignedOut, self.city.solo, self.task, Mock())
        self.assertFalse(no_go.solo())

    def test_a_pause_of_the_whole_software_is_waited_out(self):
        """旧界面运行栏的暂停停的是整个软件，任务自己不算暂停：以前马上从头再看，几下就把次数用完，说成别的程序抢了前面。"""
        self.drive.side_effect = [work.Halted("你按了暂停")] * 2 + [Done(True, True)]
        self.task.executor.blocked_by_pause.side_effect = [True, True, True, False, True, False]
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.assertGreaterEqual(self.task.sleep.call_count, 2)

    def test_farming_lets_go_at_once(self):
        """打群落的时候，暂停、叫停归流程管：马上放手，不在这里等。"""
        vars(self.task).update(hunt=SimpleNamespace(held=False))
        self.drive.side_effect = work.Away(work.AWAY)
        self.assertEqual("你按了暂停", self.city.solo(self.task, Mock()))
        self.task._require_front.assert_not_called()
        self.assertEqual(0, self.city._failed(self.task)[0], "不算没换成")

    def test_given_up_after_two(self):
        """换不成的，不一处一处地传送进城再试。"""
        self.drive.return_value = Done(False, None, "stuck", "点「确认」试了 3 次都不行")
        for _ in range(5):
            self.assertEqual(self.city.STILL, self.city.solo(self.task, Mock()))
        self.assertEqual((self.city.TRIES, True), (self.transfer.call_count, self.city.given_up(self.task)))
        self.city.afresh(self.task)
        self.drive.return_value = Done(True, True)
        self.assertEqual("", self.city.solo(self.task, Mock()))
        for _ in range(self.city.TRIES):                    # 说是单人了，坐骑还是召不出来：也有个头
            self.city.refused(self.task)
        self.assertEqual(self.city.STILL, self.city.solo(self.task, Mock()))

    def test_already_alone_is_not_the_mode_s_fault(self):
        """换好了、有一处召不出坐骑，重新看还是单人：那一处不怪模式。以前一趟里凑够两回，就说成「还是多人模式」，城里全不去了。"""
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.drive.return_value = Done(True, False)
        for _ in range(4):
            self.city.refused(self.task)
            self.assertEqual("", self.city.solo(self.task, Mock()))
        self.drive.return_value = Done(True, True)                  # 真的一回一回变回多人的，还是到两回为止
        self.city.refused(self.task)
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.city.refused(self.task)
        self.assertEqual(self.city.STILL, self.city.solo(self.task, Mock()))

    def test_a_broken_helper_is_not_a_failure(self):
        """看到一半助手断了，外面会等它接上、从头再做：不算没换成。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.drive.return_value = Done(False, None, "", "和子会话输入助手的连接断开了")
        with patch.object(KiboRouteTask, "_helpers_back", return_value=True):
            self.assertTrue(self.city.solo(self.task, Mock()))
        self.assertEqual(0, self.city._failed(self.task)[0])
        self.assertTrue(self.city.solo(self.task, Mock()))
        self.assertEqual(1, self.city._failed(self.task)[0])

    def test_looked_at_again_after_a_pause(self):
        """中间暂停过、切走过的，他可能自己换回多人了。"""
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.task._pauses = vars(self.task).get("_pauses", 0) + 1
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.assertEqual(2, self.transfer.call_count)

    def test_the_page_is_not_left_open(self):
        """没换成的，「模式选择」还开着：后面的传送一回都打不开大地图。"""
        self.opened(Done(False, None, "unseen", "看不清选中的是哪一张。"))
        Hands.pages = [look(PAGE, False), None, look(PAGE, False), look(WORLD)]
        self.city.solo(self.task, Mock())
        self.assertEqual(["esc"] * 2, Hands.keys, "没有新画面的那一眼不按：页面也许已经关了，再按会叫出主菜单")
        self.assertFalse(self.task._city_page)
        self.opened(Done(False, None, "unseen", "看不清选中的是哪一张。"))
        Hands.keys, Hands.pages = [], [None] * 12 + [look(PAGE, False), look(WORLD)]
        self.city.afresh(self.task)
        self.city.solo(self.task, Mock())
        self.assertEqual((["esc"], False), (Hands.keys, self.task._city_page), "一动不动的那一页，十来秒才有一张新的：等得到")
        self.opened(Done(False, None, "unseen", "看不清选中的是哪一张。"))
        Hands.keys, Hands.pages = [], [look(PAGE, False)]
        self.city.afresh(self.task)
        self.city.solo(self.task, Mock())
        self.assertEqual((3, True), (len(Hands.keys), self.task._city_page), "按不动的也有个头，记着下回再关")

    def opened(self, *ends):
        """点开过「模式选择」以后，一回一回怎么收场的。"""
        ends = list(ends)

        def drive(hands, job):
            job.log(dict(event="city_mode", step=crowd.OPEN, nth=1))
            if isinstance(end := ends.pop(0), Exception):
                raise end
            return end
        self.drive.side_effect = drive

    def test_what_was_left_open_is_closed_before_the_next_leg(self):
        """助手断了、取不到画面的时候那一页关不掉：记着，接上以后、下一程开头先关掉。不管下一程去不去城里。"""
        from ok.task.exceptions import CaptureException
        self.opened(CaptureException("取不到画面"))
        with patch.object(Hands, "look", side_effect=work.Halted("和子会话输入助手的连接断开了")):
            self.assertRaises(CaptureException, self.city.solo, self.task, Mock())
        self.assertEqual((True, []), (self.task._city_page, Hands.keys))
        Hands.pages = [look(PAGE, False), look(WORLD)]
        self.city.tidy(self.task, self.where)
        self.assertEqual((False, ["esc"]), (self.task._city_page, Hands.keys))
        self.city.tidy(self.task, self.where)
        self.assertEqual(["esc"], Hands.keys, "关好了就不再看")

    def test_outside_the_city_a_pause_counts_too(self):
        """暂停的时候他可能换回多人了。下一程不进城、只是从上面飞过的，也不能再当城开着。"""
        self.assertEqual("", self.city.solo(self.task, Mock()))
        self.city.tidy(self.task, self.where)
        self.assertTrue(no_go.solo())
        self.task._pauses = vars(self.task).get("_pauses", 0) + 1
        self.task._backfill_relocate = False
        self.city.tidy(self.task, self.where)
        self.assertEqual((False, False), (no_go.solo(), self.task._backfill_relocate))
        no_go.solo(True)
        self.at.x, self.at.y = INSIDE
        self.city.tidy(self.task, self.where)
        self.assertTrue(self.task._backfill_relocate, "人就在城里的，下一程先传送走，不一步一步走出城")

    def test_paused_right_after_confirm(self):
        """点了「确认」他正好暂停：再看已经是单人了。是软件换的，照样告诉他怎么换回去。"""
        ends = [work.Halted("你按了暂停"), Done(True, False)]

        def drive(hands, job):
            if len(ends) == 2:
                job.log(dict(event="city_mode", step=crowd.CONFIRM, nth=1))
            if isinstance(end := ends.pop(0), Exception):
                raise end
            return end
        self.drive.side_effect = drive
        self.assertEqual("", self.city.solo(self.task, Mock()))
        said = self.task.log_info.call_args
        self.assertIn("已经换成单人模式", said.args[0])
        self.assertTrue(said.kwargs["notify"])

    def test_the_node_in_town_is_not_lit(self):
        """城里的传送点还没点亮：一处就够了，剩下的不再一处一处地打开地图。"""
        from src.tasks.KiboRouteTask import NoStation
        self.transfer.side_effect = NoStation("路线起点 3000 米内没有可用传送点")
        with self.assertRaisesRegex(NoStation, "还没点亮"):
            self.city.solo(self.task, Mock())
        self.assertIn("还没点亮", self.city.solo(self.task, Mock()))
        self.assertEqual(1, self.transfer.call_count)

    def test_the_way_out_of_town_is_forgotten(self):
        """召坐骑以前「先走出城区」记着城关着；换成单人以后还照它，就会刚换好又一路走出城去。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.enterContext(patch.object(no_go, "CONFIG", Path("没有这一份.json")))
        self.enterContext(patch.object(no_go, "_known", lambda region, key, which=None: True))
        self.enterContext(patch("src.kibo.game_version.server", return_value="zh-CN"))
        task = SimpleNamespace(config={"地形提前爬升": True, "贴着真实地形飞": True}, log_info=Mock(), _hold_forward=Mock(side_effect=RuntimeError("走起来了")))
        task.config = MagicMock(get=lambda key, default=None: True)
        inside = SimpleNamespace(located=True, m_per_px=.3634, region="fls", x=INSIDE[0], y=INSIDE[1])
        self.assertRaises(RuntimeError, KiboRouteTask._leave_city, task, inside)
        no_go.solo(True)
        self.assertFalse(KiboRouteTask._leave_city(task, inside))

    def test_switched_off_goes_nowhere(self):
        with patch.object(no_go, "CITY_OPEN", False):
            self.assertTrue(self.city.solo(self.task, Mock()))
        self.transfer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
