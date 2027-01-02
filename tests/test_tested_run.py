"""开跑这一头照「测过的样子」做：画面不对先说画面，坐骑格、骑乘方式、高度、段数自己适应，该问的问一次，没点亮的传送点不点。约定见 docs/spec/start.md、tested.md。

_run_route、_take_over、_restore_game、_teleport 都走真的，假的只有画面、认字、键鼠和后台桌面那头。
"""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import catch_skips, chest_book, flight_motion, flight_rates, game_settings as gs, mounts, pc_look, run_index, servers, tested as td
from src.kibo.channel import work
from src.kibo.game_launcher import ENTER, LaunchPaused, SignedOut
from src.kibo.route import MOUNT_DENIED, Route, Waypoint
from src.kibo.run_index import Run
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import AUTO_PLAN, CHESTS, EGGS, FOLLOW_SWITCH, FULL_MAP, GOTO, HUNT, MESH_ROUTE, MY_REPLAY, KiboRouteTask
from tests.test_pages import WALK as ON_FOOT, real

RIDE, HOLD, HOP, WALK, CRUISE, SLOT = "骑乘方式", "长按空格", "连续跳跃", "不骑乘", "巡航离地高度(米)", mounts.USE
RISK, SOURCE, MINE, PRIOR = "我已了解键鼠模拟的封号风险", "路线来源", "路线文件", "传送先验重定位"
WHO = "aaaa1111"
DEFAULT = dict(KiboRouteTask(Mock(), Mock()).default_config)


class Started(Exception):
    """认准大世界、接管好了，往下就要起飞。看到这里就够。"""


class Task(KiboRouteTask):
    """真的跑图任务，只是没有框架。"""
    hwnd = NS(is_foreground=lambda: True)
    executor = None

    def __init__(self, **config):
        self.config, self.default_config = {**DEFAULT, RISK: True, **config}, DEFAULT
        self.pressed, self.info, self.said, self.frame_now, self.words = [], {}, [], None, []
        vars(self).update(_child=None, _holding=False, _pressed=set(), _ai_on=False, _took_over=False, _state=None, _game_lang=None,
                          _stall=NS(fired=False, stopped=False, beat=Mock(), rest=Mock()), logger=Mock())
        for name in ("send_key", "send_key_down", "send_key_up", "click", "_tap", "swipe_relative"):
            setattr(self, name, lambda *args, _name=name, **more: self.pressed.append((_name, *args)))
        self._start_child, self._stop_child, self._force_release, self._migrate_defaults = lambda: setattr(self, "_child", Mock()), Mock(), Mock(), Mock()
        self.sleep = lambda seconds: None
        self.executor = NS(_last_frame=None, _last_frame_time=0., next_frame=lambda time_out=6: self.next_frame())

    enabled = True

    def info_set(self, key, value):
        self.info[key] = value

    def log_info(self, text, *args, notify=False, **more):
        self.said.append((text, notify))

    def next_frame(self):
        return self.frame_now

    def ocr(self, *part, frame=None, **more):
        return self.words

    def _require_front(self):
        return None

    @property
    def loud(self):
        return [text for text, notify in self.said if notify]

    @property
    def everything(self):
        return "\n".join(text for text, _notify in self.said)


def word(text, x=100, y=100):
    return NS(name=text, x=x, y=y, width=60, height=20, confidence=.99)


def placed(rows):
    """[(字, 横, 竖)]，位置 0–1，换成 1920×1080 上认出来的字。"""
    return [word(text, x * 1920 - 30, y * 1080 - 10) for text, x, y in rows]


def picture(w=1920, h=1080):
    return np.full((h, w, 3), 90, np.uint8)


class Start(unittest.TestCase):
    """从点了开始走到起飞之前。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        self.notes = td.Notes(self.folder / "tested.json")
        self.window = NS(hwnd=5, scaling=1., exe_full_path="", width=1920, height=1080, exists=True)
        self.back, self.world, self.lang, self.stuck, self.runs, self.higher = True, True, "zh-CN", None, [], False
        self.manager = NS(uses_child_session=lambda: self.back, hwnd_window=self.window)
        self.recorder, self.fit = Mock(), Mock(return_value=True)
        self.recorder.return_value.folder = self.folder
        for one in (patch("ok.og", NS(device_manager=self.manager)), patch.object(td, "notes", lambda: self.notes),
                    patch.object(module.account, "at", lambda: NS(now="甲", tag=WHO)), patch("src.kibo.map_service.uses_child_session", lambda: self.back),
                    patch("src.kibo.map_service.MapService"), patch("src.kibo.run_recorder.RunRecorder", self.recorder), patch.object(module, "live"),
                    patch("src.kibo.camera.enter_world", self.enter), patch("ok.child_session.win_api.child_session_id", return_value=2),
                    patch("src.kibo.camera_agent.ChildInputClient"), patch("bsm.mount.detect_mount_state", lambda frame: "foot" if self.world else None),
                    patch.object(pc_look, "_screen", lambda hwnd: (self.window.width, self.window.height)), patch.object(pc_look, "_higher", lambda hwnd: self.higher),
                    patch.object(pc_look, "_auto_hdr", lambda path: False), patch.object(module.kicked, "why", return_value=""), patch.object(module.kicked, "entered"),
                    patch.object(run_index, "RunIndex", lambda *a: NS(recent=lambda count: self.runs)), patch.object(gs, "FILE", self.folder / "game_settings.json"),
                    patch.multiple(KiboRouteTask, _rates_begin=Mock(), _swept_start=Mock(), _swept_end=Mock(), _recheck_marks=Mock(), _count_eggs=Mock(),
                                   _settings_fit=self.fit, _meet_account=lambda task, order: order, _close_map_ui=Mock(side_effect=Started))):
            stack.enter_context(one)

    def enter(self, task, *args, **more):
        """后台桌面那头：开游戏、回大世界，认出是哪个服。"""
        task._game_lang = self.lang
        if self.stuck:
            raise self.stuck

    def go(self, task=None, size=(1920, 1080), seen=True, **config):
        """(有没有走到起飞那一步, 任务)。"""
        self.window.hwnd = 0 if self.back else 5
        task = task or Task(**config)
        self.window.width, self.window.height = size
        task.frame_now = picture(*size) if seen else None
        task.words = task.words or [word("新芽山谷")]
        task._game_lang = None if self.back else self.lang
        with patch.object(task, "_out", None, create=True):
            try:
                task._run_route()
                return False, task
            except Started:
                return True, task

    def why(self, task):
        return task.info.get("游戏准备", "")


class ScreenTests(Start):
    """比例不对的时候技能栏对不上，只会说「请回大世界」，他照着做永远没用。"""

    def test_the_shape_is_said_before_the_world(self):
        for self.back in (True, False):
            for self.world in (True, False):
                self.stuck = LaunchPaused("等待游戏进入大世界超时，请在小地图可见后再点开始") if self.back and not self.world else None
                with self.subTest(back=self.back, world=self.world):
                    on, task = self.go(size=(1920, 1200))
                    self.assertFalse(on)
                    self.assertEqual(td.stop_shape((1920, 1200), None if self.back else (1920, 1200)), self.why(task))
                    self.assertEqual([], task.pressed)

    def test_a_good_or_missing_picture_does_not_stop_it(self):
        for self.back in (True, False):
            for size in ((1920, 1080), (2560, 1440), (1366, 768)):
                self.assertTrue(self.go(size=size)[0], (self.back, size))
        self.back = True
        on, task = self.go(size=(1920, 1200), seen=False)
        self.assertTrue(on, f"取不到画面不拦：{task.said}")

    def test_a_corner_of_the_game(self):
        for self.back in (True, False):
            real = Task()
            with patch.object(pc_look, "_pair", lambda w, h: (1536, 864) if w == 1920 and not getattr(self, "whole", False) and self.flip() else (int(w), int(h))):
                self.turn = 0
                on, task = self.go(real)
            self.assertFalse(on)
            self.assertEqual(td.STOPS["p.cut"], self.why(task))

    def flip(self):
        """第一回问的是截到的画面，第二回是游戏该有多大。"""
        self.turn += 1
        return self.turn % 2 == 1

    def test_only_what_the_list_says(self):
        """实机证明 16:10 能跑图，清单改成提醒，这里就跟着不拦了。"""
        more = tuple(item._replace(act=td.WARN) if item.id == "p.shape" else item for item in td.ITEMS)
        with patch.object(td, "ITEMS", more):
            self.assertTrue(self.go(size=(1920, 1200))[0])

    def test_the_game_is_higher_than_the_software(self):
        self.back, self.higher = False, True
        on, task = self.go()
        self.assertEqual((False, td.STOPS["p.admin"]), (on, self.why(task)))

    def test_a_line_that_opens_the_wheel_is_looked_at_too(self):
        """飞自己画的线、选了某一格坐骑的，接管时不点画面、不认大世界，画面照样要看。"""
        self.back = False
        with patch.object(module, "_check_route_active"):
            on, task = self.go(size=(1920, 1200), **{SOURCE: MINE, MINE: "线.json", SLOT: "上"})
        self.assertEqual((False, td.stop_shape((1920, 1200), (1920, 1200)), []), (on, self.why(task), task.pressed))

    def test_a_reason_that_is_not_the_picture_is_kept(self):
        """要登录、号被退出来、游戏没开：说的还是那一件，别叫他去改分辨率。"""
        for said in ("游戏要手动登录。请到后台桌面里登录，再点「开始旅程」，进到大世界后再点开始", "请在游戏中处理资源更新，再回到大世界。",
                     "已关闭自动进入大世界，请手动点击「开始旅程」后重新开始", "没找到游戏：请先用官方启动器打开一次游戏并进入大世界，再开跑"):
            self.stuck = LaunchPaused(said)
            on, task = self.go(size=(1920, 1200))
            self.assertEqual((False, said), (on, self.why(task)))
        self.stuck = SignedOut("你的账号在别的设备上登录了。")
        self.assertEqual("你的账号在别的设备上登录了。", self.why(self.go(size=(1920, 1200))[1]))
        self.stuck, self.window.exists = LaunchPaused("等待游戏进入大世界超时，请在小地图可见后再点开始"), False
        self.assertIn("超时", self.why(self.go(size=(1920, 1200))[1]), "游戏都不在了，手上那张是别的画面")


class WorldTests(Start):
    """自己的桌面，接管时认是不是站在大世界里。以前坐骑格默认「自动」的不经过这里，换了默认以后人人都要过。"""

    def setUp(self):
        super().setUp()
        self.back = False

    def glance(self, *answers):
        """技能栏一眼一眼认出来的，用完了就一直认不出。"""
        left = list(answers)
        return patch("bsm.mount.detect_mount_state", lambda frame: NS(mounted=False) if left and left.pop(0) else None)

    def words(self, rows):
        task = Task()
        task.words = placed(rows)
        return task

    def test_one_bad_glance_is_not_enough_to_stop(self):
        """背景一亮、特效一盖，技能栏就会认漏一眼。"""
        # 开跑前等标题页的那几眼不在这里看（test_own_title），关掉
        for seen in ((True,), (False, True), (False, False, True)):
            with self.glance(*seen):
                on, task = self.go(**{ENTER: False})
            self.assertTrue(on, (seen, task.said))
            self.assertEqual([("click", .5, .5)], task.pressed, "认准了才点一下画面正中，把输入接过来")

    def test_the_keys_are_never_read_but_the_rest_is_the_world(self):
        with self.glance(), patch("bsm.calibrate.detect_minimap", return_value=object()):
            on, task = self.go(self.words(ON_FOOT))
        self.assertTrue(on, task.said)

    def test_a_little_map_alone_is_not_the_world(self):
        """家园里也有小地图，角色页的头像也常被当成它：只凭这个放过，就会在家园里起飞。"""
        home = [(one.text, one.x, one.y) for one in real("家园").words]
        for rows, says in ((home, "家园"), ([("新芽山谷", .5, .5)], "请")):
            with self.glance(), patch("bsm.calibrate.detect_minimap", return_value=object()):
                on, task = self.go(self.words(rows))
            self.assertEqual((False, []), (on, task.pressed))
            self.assertIn(says, self.why(task))

    def test_a_paid_page_on_the_second_glance(self):
        """再看的那两眼和头一眼一样严：冒出来的是付费画面，不许点。"""
        task, looks = Task(), []

        def ocr(*part, frame=None, **more):
            looks.append(1)
            return [word("新芽山谷" if len(looks) == 1 or part else "充值")]
        task.ocr = ocr
        with self.glance(False, True, True):
            on, _ = self.go(task)
        self.assertEqual((False, []), (on, task.pressed))


class SlotTests(Start):
    def test_the_world_is_checked_before_a_whole_map(self):
        """「自动」是 1.1.1 以前的默认：以前因此跳过「在不在能走动的画面」那一眼，直接就去起飞。"""
        self.back, self.world = False, False
        for slot in (mounts.AUTOMATIC, "上", mounts.NONE):
            on, task = self.go(**{SLOT: slot, ENTER: False})         # 开着的，看着像还在加载，会先等（test_own_title）
            self.assertFalse(on, slot)
            self.assertEqual([], task.pressed)
            self.assertTrue(self.why(task))
        self.world = True
        self.assertTrue(self.go(**{SLOT: mounts.AUTOMATIC})[0])

    def test_when_the_wheel_is_opened(self):
        for source, slot, opens in ((FULL_MAP, "上", False), (FULL_MAP, mounts.AUTOMATIC, False), (MINE, "上", True), (MINE, mounts.AUTOMATIC, True), (MINE, mounts.NONE, False),
                                    (MY_REPLAY, mounts.AUTOMATIC, False), (MY_REPLAY, "上", True), (EGGS, mounts.NONE, False)):
            self.assertIs(opens, Task(**{SOURCE: source, SLOT: slot})._wheel_requested(), (source, slot))
            self.assertIs(True, Task(**{SOURCE: source, SLOT: slot, mounts.BATCH: True})._wheel_requested(), "逐只标定不管这些")

    def test_the_old_defaults_change_once(self):
        first, second = self.folder / "one", self.folder / "two"
        task = Task(**{SLOT: mounts.AUTOMATIC, PRIOR: False})
        swap = lambda: KiboRouteTask._migrate_defaults(task, first, second)
        self.assertEqual({SLOT, PRIOR}, set(swap()))
        self.assertEqual((mounts.NONE, True), (task.config[SLOT], task.config[PRIOR]))
        task.config.update({SLOT: mounts.AUTOMATIC, PRIOR: False})
        self.assertEqual([], swap(), "以后自己又选的，不动")
        self.assertEqual((mounts.AUTOMATIC, False), (task.config[SLOT], task.config[PRIOR]))
        second.unlink()
        task.config[SLOT] = "上"
        swap()
        self.assertEqual("上", task.config[SLOT])
        self.assertEqual("defaults_v1.1.2", KiboRouteTask.NEWER_MARK.name)

    def test_which_mount_to_ride_is_still_said(self):
        """默认不换坐骑以后，「这趟该骑哪只」那句话没人说了。"""
        task = Task()
        with patch.object(KiboRouteTask, "_will_fly_exact", return_value=False):
            task._say_mount()
        self.assertIn("请骑录制时用的蝴蝶坐骑", task.everything)
        self.assertEqual([], task.loud)
        for slot in (mounts.NONE, mounts.AUTOMATIC):
            task = Task(**{SOURCE: MY_REPLAY, SLOT: slot})
            task._say_mount()
            self.assertIn("录制时的同一只", task.everything)
        for quiet in ({SOURCE: MINE}, {SOURCE: MY_REPLAY, SLOT: "上"}, {"仅校准转向": True}):
            task = Task(**quiet)
            task._say_mount()
            self.assertEqual("", task.everything)

    def test_a_run_really_says_it(self):
        with patch.object(KiboRouteTask, "_close_map_ui"), patch.object(KiboRouteTask, "_ensure_located", side_effect=Started), patch.object(KiboRouteTask, "_will_fly_exact", return_value=False):
            on, task = self.go()
        self.assertTrue(on)
        self.assertIn("请骑录制时用的蝴蝶坐骑", task.everything)

    def test_the_kind_it_rode_is_remembered(self):
        task = Task()
        vars(task).update(_recorder=Mock(), _sight_next=0., _mount_told=False, _likely_told=set(), _flight_rates=NS(sure=True, kind=flight_motion.FIXED, model=flight_motion.FIXED))
        task._note_sights(NS(located=False), Mock())
        self.assertEqual(flight_motion.FIXED, self.notes.kind(WHO))

    def ride(self, task, level, seconds, flying=True):
        rates = vars(task).setdefault("_flight_rates", NS(sure=True, model=flight_motion.HANG, level=None, seen=0, starts=0))
        rates.level = level
        for _ in range(seconds):
            rates.seen += flying
            task._sight_next = 0.
            task._note_sights(NS(located=False), Mock())

    def test_the_speed_it_settles_at_is_remembered(self):
        """一档一档加速的那一段不算，停着不动的也不算。"""
        task = Task()
        vars(task).update(_recorder=Mock(), _mount_told=False, _likely_told=set(), _pace=flight_rates.Pace())
        for level in (8.91, 9.35, 9.8):
            self.ride(task, level, 10)
        self.assertEqual(0., self.notes.speed(WHO))
        self.ride(task, 9.8, 60, flying=False)
        self.assertEqual(0., self.notes.speed(WHO))
        self.ride(task, 10.24, 20)
        self.assertEqual(10.24, self.notes.speed(WHO))
        self.ride(task, 9.35, 40)
        self.assertEqual(10.24, self.notes.speed(WHO), "这一趟里只记最快的那一档")

    def test_short_flights_do_not_add_up(self):
        """每次重新骑上都从最低一档起步：几段各飞 8 秒的不能加在一起，当成它只飞得了那么快。"""
        task, rates = Task(), flight_rates.FlightRates()
        rates.kind, rates.sure = flight_motion.HANG, True
        vars(task).update(_recorder=Mock(), _mount_told=False, _likely_told=set(), _pace=flight_rates.Pace(), _flight_rates=rates)
        for _ in range(5):
            rates.fresh_start()
            self.ride(task, 8.91, 8)
        self.assertEqual(0., self.notes.speed(WHO))
        self.ride(task, 8.91, 8)
        self.assertEqual(8.91, self.notes.speed(WHO), "一段里连着飞这么久，就是它的速度")

    def test_only_a_whole_map_tells_how_fast_it_is(self):
        """捡蛋、捡宝箱、打奇波飞得短，常常没到头就落地了。"""
        task = Task(**{SOURCE: EGGS})
        vars(task).update(_recorder=Mock(), _mount_told=False, _likely_told=set(), _pace=flight_rates.Pace())
        self.ride(task, 8.91, 40)
        self.assertEqual(0., self.notes.speed(WHO))

    def test_picking_up_after_the_map_does_not_tell_either(self):
        """整图飞完接着捡宝箱、捡蛋：路线来源还写着整图，飞的可都是短的。"""
        for flown, want in ((False, 8.91), (True, 0.)):
            with self.subTest(flown=flown), patch.object(self.notes, "rode") as rode:
                task = Task()
                vars(task).update(_recorder=Mock(), _mount_told=True, _likely_told=set(), _pace=flight_rates.Pace(), _run_summary=NS(flown=flown))
                self.ride(task, 8.91, 40)
                self.assertEqual([want] if want else [], [call.args[2] for call in rode.call_args_list])

    def test_what_is_left_of_a_map_has_no_minutes(self):
        """从中间某一段接着跑的，那张图多几分钟说不准，只说慢多少；后面那张从头跑的照说。"""
        self.notes.rode(WHO, flight_motion.HANG, 7.57)
        for region, says in (("弗利斯城邦", ()), (module.BOTH_MAPS, ("弗利斯城邦大约多 5 分钟",))):
            task = Task(**{"整图地图": region, "从第几段开始": 10})
            task._map_order = ("xysg", "fls")
            with patch.object(KiboRouteTask, "_will_fly_exact", return_value=True):
                task._say_mount()
            with self.subTest(region):
                self.assertIn("慢两成多", task.everything)
                self.assertEqual(len(says), task.everything.count("分钟"), task.everything)
                for one in says:
                    self.assertIn(one, task.everything)

    def test_a_slow_one_is_said_before_the_first_flight(self):
        for speed, loud in ((8.04, 1), (10.24, 0)):
            self.notes.rode(WHO, flight_motion.HANG, speed)
            for again in range(2):
                task = Task(**{"整图地图": "弗利斯城邦"})
                with patch.object(KiboRouteTask, "_will_fly_exact", return_value=True):
                    task._say_mount()
                with self.subTest(speed=speed, again=again):
                    self.assertEqual(bool(loud), "弗利斯城邦大约多 4 分钟" in task.everything)
                    self.assertEqual(loud and not again, len(task.loud), "弹一次就够，以后只写进日志")


class RideTests(Start):
    def test_double_jump_is_always_put_back(self):
        """没有一趟实机，高度账从这里起算。不管什么路线、是不是只量不跑。"""
        for source in (FULL_MAP, MINE, MY_REPLAY, AUTO_PLAN, EGGS, HUNT, GOTO, CHESTS, MESH_ROUTE):
            for measure in ({}, {"仅校准转向": True}, {mounts.BATCH: True}):
                task = Task(**{SOURCE: source, RIDE: HOP, **measure})
                with self.subTest(source=source, **measure):
                    self.assertTrue(task._ride_to_fly())
                    self.assertEqual((HOLD, True), (task.config[RIDE], task.ride_put_back))
                    self.assertIn(HOP, task.loud[0])
                    self.assertNotIn(WALK, task.loud[0])

    def test_walking_on_a_line_of_his_own_is_kept(self):
        for more in ({SOURCE: MINE}, {SOURCE: FULL_MAP, "仅校准转向": True}):
            task = Task(**{RIDE: WALK, **more})
            self.assertFalse(task._ride_to_fly())
            self.assertEqual(WALK, task.config[RIDE])


class NumberTests(Start):
    def test_the_cruise_height_always_fits(self):
        from src.kibo.route import FlightHeight
        for source in (FULL_MAP, EGGS, CHESTS, HUNT, GOTO):
            for asked in (60., 5., 45., 50.):
                task = Task(**{SOURCE: source, CRUISE: asked})
                self.assertEqual(50., FlightHeight(task._cruise_height()).target)
                self.assertEqual((asked, asked != 50.), (task.config[CRUISE], bool(task.said)), "只管这一趟，不写回设置；换过的说一声")
        for source in (MINE, AUTO_PLAN, MY_REPLAY):
            for asked, used in ((60., 55.), (5., 10.), (45., 45.)):
                task = Task(**{SOURCE: source, CRUISE: asked})
                self.assertEqual(used, FlightHeight(task._cruise_height()).target)
                self.assertEqual(asked, task.config[CRUISE])

    def run_from(self, first, count=8, task=None):
        task, flown = task or Task(), []
        task.config["从第几段开始"] = first
        task._full_segments = lambda region: [Path(f"{region}-{k}") for k in range(1, count + 1)]
        task._note_skip = Mock()
        done = task._run_full(["xysg", "fls"], lambda region, k, total, path: flown.append((region, k)) or True, Mock(apply=lambda region: False, busy=lambda region: False))
        return done, flown, task

    def test_a_segment_that_is_not_there(self):
        """1.0.x 存着的旧数。新芽只有 8 段，从第 22 段开始会一开头就报错。"""
        done, flown, task = self.run_from(22)
        self.assertTrue(done)
        self.assertEqual([(region, k) for region in ("xysg", "fls") for k in range(1, 9)], flown)
        self.assertIn("只有 8 段", task.everything)
        self.assertEqual((22, 1), (task.config["从第几段开始"], task._first_seg()), "设置不动，这一趟别处问起来也是从头")
        self.assertEqual(("xysg", 8), self.run_from(8)[1][0])
        self.assertEqual(("xysg", 3), self.run_from(3)[1][0])
        self.assertEqual(("xysg", 3), self.run_from(3, task=task)[1][0], "上一趟从头跑的，不留给下一趟")

    def test_no_route_at_all_is_still_an_error(self):
        with self.assertRaises(ValueError):
            self.run_from(1, 0)


class AskTests(Start):
    """首页点开始时已经问过一遍；旧界面的任务页不经过那里，靠这里兜底。"""

    def test_a_route_the_software_plans(self):
        """整趟飞完过一回以后（2026-12-30），开跑前不再先问。"""
        with patch("src.kibo.sweep_store.SweepStore"):
            self.assertTrue(self.go(Task(**{SOURCE: AUTO_PLAN}))[0])

    def test_answered_on_the_front_page(self):
        (row,) = (row for row in td.compare(td.soft({**DEFAULT, FOLLOW_SWITCH: False}.get, DEFAULT.get, kind=flight_motion.FIXED), (td.RUN,)) if row.act == td.ASK)
        self.notes.rode(WHO, flight_motion.FIXED)
        self.notes.add("asked", [row])
        self.assertTrue(self.go(**{FOLLOW_SWITCH: False})[0])

    def test_nothing_is_opened_before_he_answers(self):
        seen = []
        self.notes.rode(WHO, flight_motion.FIXED)
        self.enter = lambda *a, **k: seen.append(1)
        with patch("src.kibo.camera.enter_world", lambda *a, **k: seen.append(1)):
            self.go(**{FOLLOW_SWITCH: False})
        self.assertEqual([], seen)

    def test_a_mount_that_climbs_slowly_on_a_recording(self):
        self.notes.rode(WHO, flight_motion.FIXED)
        on, task = self.go(**{FOLLOW_SWITCH: False})
        self.assertEqual((False, td.STOPS["s.kind"]), (on, self.why(task)))
        self.assertTrue(self.go(**{FOLLOW_SWITCH: False})[0])

    def test_only_asked_about_a_run(self):
        """捡蛋、去一处的路线是软件自己借好的，只量不跑的不飞路线。"""
        self.notes.rode(WHO, flight_motion.FIXED)
        flat = {FOLLOW_SWITCH: False}
        with patch("src.kibo.consent.given", return_value=True), patch("src.tasks.goto_hands.begin", return_value=NS(region="xysg")):
            for more in ({SOURCE: EGGS}, {SOURCE: GOTO}, {"仅校准转向": True}, {SOURCE: AUTO_PLAN, "仅校准转向": True}):
                self.assertTrue(self.go(**{**flat, **more})[0], more)

    def test_what_would_only_break_is_stopped_every_time(self):
        for change, which in (({"切人键": "1"}, "s.keys"), ({"切人间隔(秒)": 0.}, "s.scan")):
            for _ in range(2):
                on, task = self.go(**change)
                self.assertEqual((False, td.STOPS[which], []), (on, self.why(task), task.pressed))
        self.assertTrue(self.go(**{"切人键": "1", "跑图时循环扫描": False})[0])
        self.assertTrue(self.go(**{"切人键": "1", "仅校准转向": True})[0])

    def test_a_fight_needs_w(self):
        with patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)), \
                patch("src.tasks.hunt_hands.begin", return_value=NS(region="xysg", special="remind")):
            on, task = self.go(**{SOURCE: HUNT, "前进键": "e"})
            self.assertEqual((False, td.STOPS["s.go"]), (on, self.why(task)))
            self.assertTrue(self.go(**{SOURCE: HUNT})[0])
        self.assertTrue(self.go(**{"前进键": "e"})[0], "跑图用不着是 W")


class SheetTests(Start):
    """外服：软件看不到游戏里的设置，头一次请他自己对过三样再跑。"""

    def test_stopped_once(self):
        for self.lang in ("ja", "zh-TW"):
            for self.back in (True, False):
                self.notes = td.Notes(self.folder / f"{self.lang}{self.back}.json")
                with self.subTest(self.lang, back=self.back):
                    on, task = self.go()
                    self.assertEqual((False, td.stop_sheet(self.lang)), (on, self.why(task)))
                    self.assertFalse([key for key in task.pressed if key[0] != "click"], "接管时点一下游戏画面，别的一个键都没有")
                    on, task = self.go()
                    self.assertEqual((True, ""), (on, self.why(task)))

    def test_the_chinese_server_is_not_stopped(self):
        for self.lang in ("zh-CN", None):
            for self.back in (True, False):
                self.assertTrue(self.go()[0], (self.lang, self.back))

    def test_a_server_that_takes_a_few_looks(self):
        """头一眼没认出是外服的，多看几眼再放行：不然飞起来以后才弹「请先点停止」。"""
        self.back, self.lang = False, None
        task, looks = Task(), []

        def ocr(*part, frame=None, **more):
            looks.append(1)
            if len(looks) == 3:
                task._game_lang = "ja"
            return [word("新芽山谷")]
        task.ocr = ocr
        on, _ = self.go(task)
        self.assertEqual((False, td.stop_sheet("ja")), (on, self.why(task)))

    def test_whoever_flew_a_whole_map_is_not_asked(self):
        """跑完过一整张图的，他那边已经证明是对的。"""
        self.lang, self.runs = "ja", [Run("a", "2026-12-24", "", ended="done", minutes={"xysg": 40.})]
        self.assertTrue(self.go()[0])
        self.assertTrue(self.notes.checked(WHO))

    def test_measuring_is_not_stopped(self):
        self.lang = "ja"
        self.assertTrue(self.go(**{"仅校准转向": True})[0])

    def test_eggs_hear_the_real_reason_first(self):
        """哪个服还不能捡蛋（现在两个服都放开先试一个，这里假装关着）：别先叫他去改设置，改完了再说做不了。"""
        self.lang = "ja"
        shut = {**servers.CAN, "ja": {**servers.CAN["ja"], servers.EGG: servers.SHUT}}
        with patch("src.kibo.consent.given", return_value=True), patch.object(servers, "CAN", shut):
            for self.back in (True, False):
                on, task = self.go(**{SOURCE: EGGS})
                self.assertFalse(on)
                self.assertIn("还不能捡蛋", self.why(task))

    def test_the_warning_that_says_press_stop(self):
        """对过单子的，不再弹「请先点停止，改好再开始」。地形没核对过那半句照说。"""
        def told():
            task = Task()
            task._feedback_sessions = {}
            with patch.object(module, "_met"):
                task._feedback_session("ja")
            (text,) = task.loud
            return text, task.everything
        self.assertIn("请先点停止", told()[0])
        self.notes.check(WHO)
        text, everything = told()
        self.assertNotIn("请先点停止", text)
        self.assertNotIn("ジャンプ", text)
        self.assertIn("没在这个服核对过", text)
        self.assertIn("飛行騎乗ショートカット操作", everything, "日志里照样写着")


class SettingsTests(unittest.TestCase):
    """开跑前核对游戏设置：提醒过的不再弹。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.notes = td.Notes(Path(stack.enter_context(TemporaryDirectory())) / "tested.json")
        self.seen, self.did, self.ok = {}, [], True
        for one in (patch("ok.og", NS(device_manager=NS(hwnd_window=NS(info=lambda refresh=False: {"session": 3, "hwnd": 111})))), patch.object(td, "notes", lambda: self.notes),
                    patch.object(module.account, "at", lambda: NS(tag=WHO)), patch.object(work, "Shots", lambda name: NS(add=Mock())), patch.object(work, "begin", self.begin)):
            stack.enter_context(one)

    def begin(self, name, hands, options):
        self.did.append(name)
        return work.Report(name == "world" or self.ok, "", self.seen)

    def fit(self, doing=(td.RUN,), task=None):
        task = task or Task()
        vars(task).update(_child="助手", _child_readonly=True, _game_lang="zh-CN")
        self.task = task
        return task._settings_fit(doing)

    def test_a_reminder_pops_up_once_per_value(self):
        self.seen = {"奇波对决邀请": "开启"}
        self.assertTrue(self.fit())
        self.assertEqual(1, len(self.task.loud))
        self.assertTrue(self.fit())                                   # 软件重开过：重新看一遍，还是那个值
        self.assertEqual([], self.task.loud)
        self.assertIn("奇波对决邀请", self.task.everything, "日志里照写")
        self.seen = {"奇波对决邀请": "开启", "柔和镜头": 3}
        self.fit()
        (text,) = self.task.loud
        self.assertIn("柔和镜头", text)
        self.assertNotIn("奇波对决邀请", text)
        self.seen = {"奇波对决邀请": "开启", "柔和镜头": 4}
        self.fit()
        self.assertIn("现在是 4", self.task.loud[0], "换了一个值要再说")

    def test_what_was_read_for_this_run(self):
        self.seen = {"奇波对决邀请": "开启"}
        self.fit()
        self.assertEqual(self.seen, self.task._settings_now)
        task = self.task
        task._settings_now = {}
        self.fit(task=task)
        self.assertEqual((1, self.seen), (self.did.count("settings"), task._settings_now), "同一次开游戏不重看，用的是刚才读到的")

    def test_what_stops_it_is_said_every_time(self):
        self.seen = {"小地图锁定模式": "镜头朝向", "奇波对决邀请": "开启"}
        for _ in range(2):
            self.assertFalse(self.fit())
            self.assertIn("小地图锁定模式", self.task.loud[0])

    def test_look_again_after_he_opened_the_list(self):
        """他点开首页那张清单看过要在游戏里改的，多半去改了：下次开始重看一遍，看完就不再重看。"""
        task = Task()
        self.fit(task=task)
        self.fit(task=task)
        self.assertEqual(["settings"], self.did)
        self.notes.look_again(True)
        self.ok = False
        self.fit(task=task)
        self.assertTrue(self.notes.again, "没看成的不算")
        self.ok = True
        self.fit(task=task)
        self.assertFalse(self.notes.again)
        self.fit(task=task)
        self.assertEqual(3, self.did.count("settings"))

    def test_double_jump_in_the_software_no_longer_changes_the_answer(self):
        """软件那边一律改回「长按空格」了，游戏里还是要选「长按跳跃」。"""
        for ride in (HOLD, HOP):
            (one,) = gs.problems({gs.MOUNT: HOP}, (td.RUN,), {RIDE: ride})
            self.assertEqual((True, "长按跳跃"), (one.stop, one.want))
            self.assertEqual([], gs.problems({gs.MOUNT: "长按跳跃"}, (td.RUN,), {RIDE: ride}))


class DoingTests(Start):
    def test_catching_looks_at_the_card_keys_too(self):
        def doing(**config):
            self.fit.reset_mock()
            self.go(**config)
            return self.fit.call_args.args[-1]
        for special, catches in (("capture", True), ("remind", False)):
            with patch("src.tasks.hunt_hands.begin", return_value=NS(region="xysg", special=special)):
                self.assertEqual((td.HUNT, td.CATCH) if catches else (td.HUNT,), doing(**{SOURCE: HUNT}))
        self.assertEqual((td.RUN,), doing(**{"发现后": "记录并去抓"}))
        with patch.object(catch_skips, "READY", True), patch("src.tasks.route_catch.not_agreed", return_value=""), patch.object(KiboRouteTask, "_will_fly_exact", return_value=True):
            self.assertEqual((td.RUN, td.CATCH), doing(**{"发现后": "记录并去抓"}))
            self.assertEqual((td.RUN,), doing())


class RecordTests(Start):
    def test_what_this_run_was_like(self):
        self.back = False
        on, task = self.go(size=(1600, 900), **{MINE: "C:/Users/someone/线.json", "APbetterMap 令牌": "secret", "录制文件": "D:/b.json"})
        self.assertTrue(on)
        (seen,) = [call.kwargs["conditions"] for call in self.recorder.return_value.flight.call_args_list if "conditions" in call.kwargs]
        self.assertEqual((FULL_MAP, "zh-CN", td.DESKTOP), (seen["s.route"], seen["p.server"], seen["p.where"]))
        text = json.dumps(seen, ensure_ascii=False)
        for private in ("someone", "secret", ".json", "甲", WHO):
            self.assertNotIn(private, text)

    def noted(self):
        (seen,) = [call.kwargs["conditions"] for call in self.recorder.return_value.flight.call_args_list if "conditions" in call.kwargs]
        self.recorder.return_value.flight.reset_mock()
        return seen

    def test_the_game_settings_just_read(self):
        def read(task, doing):
            task._settings_now = {"柔和镜头": 3}
            return True
        with patch.object(KiboRouteTask, "_settings_fit", read):
            self.go()
        seen = self.noted()
        self.assertEqual((3, td.BACK), (seen["g.smooth"], seen["p.where"]))

    def test_settings_read_on_his_own_desktop_are_written_down_too(self):
        """自己的桌面接管以后才看设置，比写记录晚：看完要再写一回，不然玩家发来的包里没有。"""
        def read(task, doing):
            task._settings_now = {"柔和镜头": 3}
            return True
        with patch.object(KiboRouteTask, "_own_settings", read), patch("src.kibo.map_service.uses_child_session", return_value=False):
            self.go()
        first, seen = [call.kwargs["conditions"] for call in self.recorder.return_value.flight.call_args_list if "conditions" in call.kwargs]
        self.assertEqual((False, 3), ("g.smooth" in first, seen["g.smooth"]))

    def test_a_run_that_follows_swapped_keys_says_so(self):
        """清单上不算不对，记录里要看得出来：对调过的号没实机打过，玩家说打不着的时候先看这里。"""
        task = Task()
        from src.kibo import game_settings as gs
        task._settings_now = {**{name: key for name, (key, _jobs) in gs.KEYS.items()}, **dict(zip(gs.SWAPS, "123")), "普攻": "mouse_right", "反制技": "mouse_left"}
        for doing, said in (((td.HUNT,), "照着按：普攻是鼠标右键、反制技是鼠标左键"), ((td.RUN,), td.NO_KEY_CHANGED)):
            task._recorder = Mock()
            KiboRouteTask._note_conditions(task, doing)
            self.assertEqual(said, task._recorder.flight.call_args.kwargs["conditions"]["g.keys"])
        task._settings_now, task._settings_old = {"柔和镜头": 3, "移动方向视角辅助": "开启"}, frozenset({"移动方向视角辅助"})
        task._recorder = Mock()
        KiboRouteTask._note_conditions(task, (td.RUN,))
        seen = task._recorder.flight.call_args.kwargs["conditions"]
        self.assertEqual((3, False), (seen["g.smooth"], "g.assist" in seen), "这回没看清的不能写成这一趟的")
        task._settings_now, task._settings_old = {"地图": "m", "反制技": "mouse_left"}, frozenset({"反制技"})
        KiboRouteTask._note_conditions(task, (td.HUNT,))
        self.assertNotIn("g.keys", task._recorder.flight.call_args.kwargs["conditions"], "有键没看清，不能说都是默认的")

    def test_settings_read_for_an_earlier_run_are_not_this_ones(self):
        """上一趟核对过，这一趟没去看（关了核对、外服、自己的桌面）：那时读到的不能写成这一趟的。"""
        for self.back in (True, False):
            task = Task()
            task._settings_seen, task._settings_now = ("上一次", {"柔和镜头": 3}), {"柔和镜头": 3}
            self.assertTrue(self.go(task)[0])
            self.assertNotIn("g.smooth", self.noted(), self.back)

    def test_a_question_that_fails_does_not_stop_the_run(self):
        with patch.object(pc_look, "look", side_effect=OSError("坏了")):
            self.back = True
            task = Task()
            task._recorder = Mock()
            task._note_conditions((td.RUN,))
        task._recorder.flight.assert_not_called()


class AwakeTests(unittest.TestCase):
    """跑的时候不让电脑自己睡，结束时还成框架那时候的样子。"""

    def test_every_way_a_run_ends(self):
        from ok.task.exceptions import TaskDisabledException
        for end in (None, RuntimeError("出错"), LaunchPaused("停"), TaskDisabledException()):
            told, during = [], []

            def fly(task):
                during.extend(told)
                if end:
                    raise end
            with self.subTest(end), patch.object(KiboRouteTask, "_run_route", fly), patch("src.kibo.stall_watch.StallWatch"), patch.object(module, "_stay_up", told.append):
                try:
                    Task()._run_watched()
                except Exception as error:
                    self.assertIs(end, error)
            self.assertEqual(([0x80000003], [0x80000003, 0x80000002]), (during, told))

    def test_windows_is_really_asked(self):
        with patch("ctypes.windll") as windll:
            module._stay_up(0x80000003)
        windll.kernel32.SetThreadExecutionState.assert_called_once_with(0x80000003)

    def test_a_windows_that_refuses_does_not_stop_the_run(self):
        with patch("ctypes.windll") as windll:
            windll.kernel32.SetThreadExecutionState.side_effect = OSError("不行")
            module._stay_up(0x80000003)


class TransferTests(unittest.TestCase):
    """传送点没点亮的，右下那个按钮写着「追踪」：点了只会挂上追踪，人哪也没去。"""

    def setUp(self):
        self.task = task = Task(**{SOURCE: FULL_MAP})
        vars(task).update(_transfer_pending=False, _box_next=float("inf"), _transfer_failures=0, _diagnostic=Mock(), _feedback=Mock(), _game_front=lambda: True, _await_world_after_transfer=Mock())
        self.clock, self.lit, self.at, self.open = 0., {}, None, False
        task.sleep = self.rest
        points = [NS(region="xysg", category="transfer", sub="transfer", x=2000. + 100 * i, y=2000., name=f"站{i}") for i in range(6)]
        self.points = {point.name: point for point in points}
        panel = np.zeros((100, 200, 3), np.uint8)
        panel[:, 150:], panel[91:95, 156:192] = 235, 50
        self.panel, self.map, self.game = panel, np.zeros_like(panel), np.random.default_rng(0).integers(0, 255, panel.shape, np.uint8)
        task.next_frame = lambda: self.panel if self.at else self.map if self.open else self.game
        task.send_key, task.click, task.ocr = self.key, self.click, self.read
        task._map_title_visible = lambda frame=None: self.open
        task._mark_teleport_ground, task._grid_landing_allows_ground = Mock(), lambda *a: True
        self.route = Route("段", "xysg", [Waypoint(1990., 2000.)])
        self.clicked, self.keys, self.late = [], [], None           # late：点了没反应，再看才写着「追踪」的那个
        for one in (patch("src.kibo.susu.load", return_value=NS(points=points)), patch("apmap.bsm.mapdata.MapData"), patch("bsm.calibrate.detect_minimap", return_value=None),
                    patch.object(module.time, "monotonic", lambda: self.clock), patch.object(KiboRouteTask, "_world_hud", staticmethod(lambda frame: frame is self.game)),
                    patch("src.kibo.teleport.register", lambda frame, atlas, at, scales: (1, self.centre(), .8)), patch("src.kibo.planner.flight_edge_check", lambda *a, **k: lambda *b: True)):
            self.enterContext(one)

    def rest(self, seconds):
        self.clock += seconds

    def centre(self):
        """大地图正好停在要去的那个点上。"""
        return self.task._last_transfer[1:]

    def key(self, name, **more):
        self.keys.append(name)
        if name == "m":
            self.open = True
        elif self.at:
            self.at = None
        else:
            self.open = False

    def click(self, x, y, **more):
        if (x, y) == (.871, .926):
            self.clicked.append(self.at)
            if self.at == self.late:
                self.lit[self.at] = "追踪"
            elif self.lit.get(self.at, "传送") != "追踪":
                self.gone, self.at, self.open = self.at, None, False
        else:
            self.at = next(name for name, point in self.points.items() if (point.x, point.y) == tuple(self.centre()))

    def read(self, *part, frame=None, **more):
        if part and part[0] == .77 and part[1] < .1:
            return [word(self.at or "")]
        if part and part[1] > .8:
            text = self.lit.get(self.at, "传送")
            return [word(text)] if text else []
        return []

    def state(self):
        at = self.points[self.gone] if getattr(self, "gone", None) else NS(x=1400., y=2000.)
        return NS(located=True, region="xysg", x=at.x, y=at.y, m_per_px=1., provisional=False)

    def go(self, **more):
        with patch.object(module, "FAR_TRANSFER_M", 3000):
            return self.task._transfer(self.route, self.state, force=True, **more)

    def test_a_lit_one_is_used(self):
        self.assertTrue(self.go())
        self.assertEqual(["站0"], self.clicked)

    def test_a_dark_one_is_never_pressed(self):
        self.lit["站0"] = "追踪"
        self.assertTrue(self.go())
        self.assertEqual(["站1"], self.clicked, "一下都没点，换到第二个点去了")
        self.assertEqual(["m", "esc", "esc", "m"], self.keys, "收起面板、关掉地图，再重新开")
        self.assertEqual((0, False), (self.task._transfer_failures, self.task._transfer_pending))
        self.assertIn("站0", self.task.everything)

    def read_in_turn(self, *texts):
        """「站0」右下那个按钮，一眼一眼读到什么，最后一样一直是它。"""
        read, left = self.task.ocr, list(texts)

        def ocr(*part, **more):
            if self.at == "站0" and part and part[1] > .8:
                return [word(text)] if (text := left.pop(0) if len(left) > 1 else left[0]) else []
            return read(*part, **more)
        self.task.ocr = ocr

    def test_a_button_whose_word_comes_late(self):
        """面板先出来，按钮上的字头一眼还写着「追踪」：凭一眼就当没点亮，这一趟都不再用它了。"""
        self.read_in_turn("追踪", "传送")
        self.assertTrue(self.go())
        self.assertEqual(["站0"], self.clicked)

    def test_a_dark_one_misread_once_is_still_dark(self):
        self.read_in_turn("追踪", "", "追踪")
        self.assertTrue(self.go())
        self.assertEqual(["站1"], self.clicked)

    def test_a_panel_that_comes_late(self):
        """面板第九眼才出来：等得到，中间只在原处补点一下。"""
        looks, spots, click = [], [], self.task.click

        def frame():
            if self.at:
                looks.append(1)
                return self.panel if len(looks) > 8 else self.map
            return self.map if self.open else self.game

        def press(x, y, **more):
            spots.append((x, y))
            click(x, y, **more)
        self.task.next_frame, self.task.click = frame, press
        self.assertTrue(self.go())
        self.assertEqual((["站0"], 3), (self.clicked, len(spots)))

    def test_three_dark_ones_are_no_station(self):
        self.lit = dict.fromkeys(self.points, "追踪")
        with self.assertRaises(module.NoStation):
            self.go()
        self.assertEqual(([], 0, False), (self.clicked, self.task._transfer_failures, self.open))
        self.assertEqual(3, self.keys.count("m"))

    def test_dark_only_after_the_first_press(self):
        """头一下没反应，再看按钮写着「追踪」：面板和地图还开着，照样要关掉才换。"""
        self.late = "站0"
        self.assertTrue(self.go())
        self.assertEqual((["站0", "站1"], ["m", "esc", "esc", "m"]), (self.clicked, self.keys))

    def test_the_second_press_opens_it(self):
        """头一下按键被游戏吞了，第二下开得慢，画面上正好有那行字：地图开了就照常传送。以前先认字，整趟就停在这里。"""
        read, key, opens = self.task.ocr, self.task.send_key, []

        def slow(name, **more):
            if name == "m":
                self.keys.append(name)
                opens.append(self.clock + 2.)
            else:
                key(name, **more)

        def rest(seconds):
            self.clock += seconds
            if len(opens) == 2 and self.clock >= opens[1]:
                self.open, opens[:] = True, ()
        self.task.send_key, self.task.sleep = slow, rest
        self.task.ocr = lambda *part, **more: read(*part, **more) if part else [word("请继续推进主线任务")]
        self.assertTrue(self.go())
        self.assertEqual((["站0"], ["m", "m"]), (self.clicked, self.keys[:2]))
        self.assertIsNone(self.task.info.get("游戏准备"))

    def test_a_word_that_was_not_read_changes_nothing(self):
        """识字漏一次，好端端的传送不能就全废了。"""
        for text in ("", "传送", "前往", "传送 追踪"):
            self.setUp()
            self.lit["站0"] = text
            self.assertTrue(self.go(), text)
            self.assertEqual(["站0"], self.clicked, text)

    def test_reading_that_fails_changes_nothing(self):
        read = self.task.ocr

        def broken(*part, **more):
            if part and part[1] > .8:
                raise ValueError("认字坏了")
            return read(*part, **more)
        self.task.ocr = broken
        self.assertTrue(self.go())

    def test_the_other_station_after_a_lost_landing(self):
        """指定了去哪一站，那一站却没点亮：去掉它，照平常那样挑。"""
        self.lit["站3"] = "追踪"
        self.assertTrue(self.go(station=module._AlternateStation(self.points["站3"], self.route.waypoints[0])))
        self.assertEqual(["站0"], self.clicked)

    def test_a_boss_that_cannot_be_reached_is_not_swapped(self):
        """去首领旁边看一眼的，换一站就不是看那里了。"""
        port = NS(**vars(self.points["站3"]), land=(2300., 2000.))
        self.lit["站3"] = "追踪"
        with self.assertRaises(module.NoStation):
            self.go(station=NS(point=port, waypoint=Waypoint(2300., 2000.)))
        self.assertEqual([], self.clicked)


class StoryTests(unittest.TestCase):
    """主线没做到能用大地图、坐骑的地方，再试多少次都一样。"""
    SAYS = "请继续推进主线任务"
    ASIDE = dict(x=200, y=400)              # 左边任务追踪那一块，什么字都可能有

    def test_the_map_does_not_open(self):
        for text, at, more, stops in ((self.SAYS, {}, {}, True), ("新芽山谷", {}, {}, False), (self.SAYS, self.ASIDE, {}, False), ("主线：推进主线剧情", {}, {}, False),
                                      (self.SAYS, {}, {"_map_opened": True}, False), (self.SAYS, {}, {"_rode": True}, False)):
            task = Task()
            vars(task).update(_transfer_pending=False, _box_next=float("inf"), _diagnostic=Mock(), _feedback=Mock(), _game_front=lambda: True, _await_world_after_transfer=Mock(), words=[word(text, **at)], **more)
            task.frame_now = picture()
            task._map_title_visible, task._world_hud = lambda frame=None: False, lambda frame: True
            route, here = Route("段", "xysg", [Waypoint(2000., 2000.)]), NS(located=True, region="xysg", x=1400., y=2000., m_per_px=1.)
            with patch("src.kibo.susu.load", return_value=NS(points=[NS(region="xysg", category="transfer", sub="transfer", x=2000., y=2000., name="站")])), \
                    patch("apmap.bsm.mapdata.MapData"), self.assertRaises(LaunchPaused if stops else RuntimeError):
                task._teleport_to_start(route, lambda: here, force=True)
            self.assertEqual(td.STOPS["story"] if stops else None, task.info.get("游戏准备"))

    def mount(self, says, times, rides=(), denied="", at={}, hud=None, known=None, lang=None, more=None, **config):
        """按住空格召坐骑，第 rides 几回骑上了，别的没有。says(第几回, 松手以后几秒) 是那时整屏上的字，denied 是顶上那一条。返回 (任务, 每回的结果)。"""
        task, now, results = Task(**config), [0, 0.], []
        vars(task).update(_transfer_pending=False, _in_combat=lambda: False, _recall_kibo=Mock(), _mounted=lambda: now[0] in rides, _wheel_hud=lambda: hud[now[0]] if isinstance(hud, tuple) else hud, _flight_rates=NS(model="吊挂"),
                          _mount_fail_streak=0, _feedback=Mock(), _align_mount_camera=Mock(return_value=0.), _level_camera=Mock(), _game_lang=lang)
        if known:
            task._settings_now = {"空中骑乘快捷操作": known}
        vars(task).update(more or {})
        task.frame_now = picture()
        task.ocr = lambda *part, frame=None, **more: [word(denied)] if part else [word(says(*now), **at)]
        task._tap = lambda *args: now.__setitem__(1, 0.)
        task.sleep = lambda seconds: now.__setitem__(1, now[1] + seconds)
        for now[0] in range(times):
            results.append(task._mount())
        return task, results

    def test_the_mount_does_not_come(self):
        self.mount(lambda k, after: self.SAYS, 1)                                 # 头一回不算，可能只是没站稳
        with self.assertRaises(LaunchPaused) as got:
            self.mount(lambda k, after: self.SAYS, 2)
        self.assertEqual(td.STOPS["story"], str(got.exception))
        self.mount(lambda k, after: "新芽山谷", 3)

    def test_the_line_is_gone_a_few_seconds_later(self):
        """那一句只亮两三秒，等到断定没骑上再看，已经没有了：松手以后就要看一眼。"""
        with self.assertRaises(LaunchPaused):
            self.mount(lambda k, after: self.SAYS if after < 2 else "新芽山谷", 2)

    def test_whoever_rode_this_run_is_past_that(self):
        """飞到一半接连两次没骑上（窄缝里会有），画面上正好有那行字：他的主线早就做到了，整趟不能停。打群落停了连等级都调不回去。"""
        for source in (FULL_MAP, HUNT):
            _, results = self.mount(lambda k, after: self.SAYS, 4, rides=(0,), **{SOURCE: source})
            self.assertEqual([True, *[module.MOUNT_FAILED] * 3], results)

    def test_words_that_do_not_count(self):
        for text, more in ((self.SAYS, dict(at=self.ASIDE)), ("主线：推进主线剧情", {})):
            self.assertEqual([module.MOUNT_FAILED] * 3, self.mount(lambda k, after: text, 3, **more)[1], text)

    def test_a_place_where_nobody_may_ride(self):
        """游戏说了这里不能骑：缘故就是那一句，不是主线。那一条只亮两三秒，要先看它。"""
        self.assertEqual([MOUNT_DENIED] * 3, self.mount(lambda k, after: self.SAYS, 3, denied="此处无法使用坐骑")[1])

    def test_three_times_and_never_a_mount(self):
        """玩家 2026-12-25：「去这里」飞不过去，只说路上有东西挡着。没改过设置的都是「连续跳跃」，按住空格召不出坐骑：这一趟一次都没骑上过的，三回就停，说去改哪一项。"""
        quiet = lambda k, after: "新芽山谷"
        self.assertEqual([module.MOUNT_FAILED] * 2, self.mount(quiet, 2, hud="步行")[1])
        for known, lang, words, never in ((None, None, ("控制", "空中骑乘快捷操作", "长按跳跃", "轮盘"), ()), ("长按跳跃", None, ("轮盘", "空旷"), ("空中骑乘快捷操作",)),
                                          ("连续跳跃", None, ("空中骑乘快捷操作",), ()), (None, "ja", ("操作", "飛行騎乗ショートカット操作", "長押しジャンプ"), ("空中骑乘快捷操作",))):
            with self.subTest(known=known, lang=lang), self.assertRaises(LaunchPaused) as got:
                self.mount(quiet, 3, hud="步行", known=known, lang=lang)
            for word in words:
                self.assertIn(word, str(got.exception))
            for word in never:
                self.assertNotIn(word, str(got.exception))

    def test_what_an_earlier_trip_saw_does_not_count(self):
        """上一趟在后台桌面看过、是对的，这一趟换了号、用自己的桌面，没再看过：照样要说去改哪一项。这一趟没看清、拿以前的补上的也一样。"""
        right = {"空中骑乘快捷操作": "长按跳跃"}
        for more in (dict(_settings_seen=(1, right), _settings_now={}), dict(_settings_seen=(1, right), _settings_now=right, _settings_old={"空中骑乘快捷操作"})):
            with self.subTest(more), self.assertRaises(LaunchPaused) as got:
                self.mount(lambda k, after: "新芽山谷", 3, hud="步行", more=more)
            self.assertIn("空中骑乘快捷操作", str(got.exception))

    def test_when_three_times_is_not_enough(self):
        """骑上过的，设置就是对的，照旧；游戏说这里不能骑、右下的提示没看清（可能已经骑着、只是没认出来），也不照这一条停。"""
        quiet = lambda k, after: "新芽山谷"
        self.assertEqual([True, *[module.MOUNT_FAILED] * 4], self.mount(quiet, 5, rides=(0,), hud="步行")[1])
        self.assertEqual([module.MOUNT_FAILED] * 4, self.mount(quiet, 4)[1])
        self.assertEqual([module.MOUNT_FAILED] * 4, self.mount(quiet, 4, hud="地面")[1])
        self.assertEqual([module.MOUNT_FAILED] * 4, self.mount(quiet, 4, hud=(None, None, "步行", "步行"))[1])
        self.assertEqual([MOUNT_DENIED] * 4, self.mount(quiet, 4, hud="步行", denied="此处无法使用坐骑")[1])


class EveryRunTests(Start):
    def test_what_the_last_run_learned_is_dropped(self):
        """下一趟可能换了号：骑上过没有、哪个传送点没点亮，都从头认。"""
        task = Task()
        vars(task).update(_rode=True, _map_opened=True, _no_mount=2, _walking=2, _panel_fail={("xysg", 1, 2): 2})
        self.assertTrue(self.go(task)[0])
        self.assertEqual((False, False, 0, 0, {}), (task._rode, task._map_opened, task._no_mount, task._walking, task._panel_fail))


if __name__ == "__main__":
    unittest.main()
