"""镜头转速接进跑图：什么时候量、存给谁、量不成怎么办、飞着飞着对不上了怎么办。镜头是假的（tools/check_camera_rate.py）。"""
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo import camera_rate, game_settings
from src.kibo.camera_pitch import RATE
from src.kibo.camera_rate import Rates, TurnWatch, load, save
from src.kibo.flight_rates import ClimbProof, Hold
from src.kibo.game_launcher import LaunchPaused
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import RATES_AGAIN_S, SENSITIVITY, KiboRouteTask
from tests.test_camera_rate import Angles, angles_turns, away

WHO = "0123456789abcdef"


class Wired(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "camera_rates.json"
        self.said = []

    def task(self, game=None, **more):
        """悬在空中、画面和鼠标都接到假镜头上的任务。"""
        game = game or Angles(yaw=25., pitch=25.)
        state = dict(config={SENSITIVITY: 13.}, _child=Mock(call=lambda name, dx, dy: game.push(dx, dy)), sleep=game.sleep, next_frame=game.grab,
                     log_info=self.said.append, _require_front=Mock(), _hold_forward=Mock(), _in_navigation=False, _in_combat=lambda: False,
                     _mounted=lambda: True, _wheel_hud=lambda: "空中", _recorder=Mock(), _route_direction=Mock(), _debug=SimpleNamespace(nav=SimpleNamespace(pixels_per_degree=RATE)))
        return SimpleNamespace(**state | more), game

    def begin(self, task):
        with (patch("src.kibo.account.at", return_value=SimpleNamespace(now=WHO)), patch.object(camera_rate, "STORE", self.path), self.stored(),
              patch.object(game_settings, "FILE", self.path.with_name("game_settings.json"))):
            KiboRouteTask._rates_begin(task)

    def stored(self):
        """存取都用临时文件夹里的那份。"""
        stack = ExitStack()
        for name in ("load", "save"):
            real = getattr(camera_rate, name)
            stack.enter_context(patch.object(camera_rate, name, lambda *args, _real=real, **more: _real(*args, path=self.path, **more)))
        return stack

    def learn(self, task, game, short=.93):
        with (patch.object(camera_rate, "see", lambda frame: None if frame is None else frame[0, 0]), patch.object(camera_rate, "turns", angles_turns(short)),
              patch.object(camera_rate, "_without_fixed", lambda seen, later: seen), patch.object(module, "time", Mock(monotonic=game.clock)),
              patch.object(camera_rate.time, "monotonic", game.clock), patch.object(camera_rate, "follow", self.follow(game)), self.stored()):
            return KiboRouteTask._learn_rates(task)

    @staticmethod
    def follow(game, real=camera_rate.follow):
        return lambda push, sleep, grab: real(push, sleep, grab, game.clock)


class LearnTest(Wired):
    def test_new_account_is_measured_once_and_remembered(self):
        """灵敏度是主人的一半：每度 25 像素。第一次骑上去量一下，以后开跑直接用。"""
        task, game = self.task()
        self.begin(task)
        self.assertEqual(RATE, KiboRouteTask._view(task).yaw)          # 还没量：照 12.5
        self.assertTrue(self.learn(task, game))
        self.assertAlmostEqual(25., KiboRouteTask._view(task).yaw, delta=.3)
        self.assertAlmostEqual(25., task._debug.nav.pixels_per_degree, delta=.3)
        self.assertLess(away(game), 3.)
        self.assertEqual(["第一次用这个号，先花十来秒量一下镜头转得多快", "量好了，以后直接用"], self.said)
        self.assertNotIn("_refresh_paused", vars(task))                # 试骑坐骑时靠它看有没有被打断，不能动
        task._hold_forward.assert_called_with(False)
        task._route_direction.interrupt.assert_called()
        self.assertFalse(self.learn(task, game))                       # 量过了，不再量
        again, _ = self.task()
        self.begin(again)
        self.assertEqual("", again._rates_due)
        self.assertAlmostEqual(25., KiboRouteTask._view(again).yaw, delta=.3)
        self.assertNotIn(WHO[:8], "".join(self.said))

    def test_only_when_hovering_and_nothing_else_is_going_on(self):
        for more in (dict(_holding=True), dict(_in_combat=lambda: True), dict(_mounted=lambda: False), dict(_mounted=lambda: None),
                     dict(_wheel_hud=lambda: "地面"), dict(_wheel_hud=lambda: None)):
            with self.subTest(list(more)):
                task, game = self.task(**more)
                self.begin(task)
                self.assertFalse(self.learn(task, game))
                self.assertEqual([], game.pushes)
        for more in (dict(), dict(_holding=True, _taking_off=True)):    # 传送完没下坐骑，还没往前飞；能跑能飞的坐骑，刚从地上飞起来
            with self.subTest(list(more)):
                self.path.unlink(missing_ok=True)
                task, game = self.task(_in_navigation=True, **more)
                self.begin(task)
                self.assertTrue(self.learn(task, game))
                self.assertGreater(task._refresh_paused, 8.)           # 导航的钟不走这十来秒

    def test_not_measured_goes_on_with_the_old_number_and_tries_later(self):
        task, game = self.task(game=Angles(yaw=25., pitch=25.))
        self.begin(task)
        game.grab = task.next_frame = lambda: game.sleep(.1)           # 一直没有画面
        self.assertFalse(self.learn(task, game))
        self.assertIn("先照现在的数飞", self.said[-1])
        self.assertEqual(RATE, KiboRouteTask._view(task).yaw)
        pushed = len(game.pushes)
        self.assertFalse(self.learn(task, game))                       # 刚试过，不马上再来
        self.assertEqual(pushed, len(game.pushes))
        game.t += RATES_AGAIN_S
        task.next_frame = lambda: Angles.grab(game)
        self.assertTrue(self.learn(task, game))
        self.assertFalse(load(WHO, path=self.path) is None)

    def test_changed_game_setting_is_measured_again(self):
        save(Rates(12.5, 12.5, .01, 4), WHO, {"镜头灵敏度": 5}, path=self.path)
        for aim, due in ((5, False), (None, False), (8, True)):
            with self.subTest(aim=aim):
                task, _ = self.task(_settings_seen=("那一次", {} if aim is None else {"镜头灵敏度": aim}))
                self.begin(task)
                self.assertEqual(due, bool(task._rates_due))
        self.assertIn("不一样", task._rates_due)                       # 不是「第一次用这个号」
        self.assertEqual({WHO}, set(json.loads(self.path.read_text(encoding="utf-8"))))

    def test_settings_the_user_checked_by_hand_count_too(self):
        """开跑前核对过一次之后，用户改了灵敏度，自己点了「核对设置」：那一次只写进文件，跑图也得知道。"""
        save(Rates(12.5, 12.5, .01, 4), WHO, {"镜头灵敏度": 5}, path=self.path)
        file = self.path.with_name("game_settings.json")
        for aim, due in ((8, True), (5, False)):
            with self.subTest(aim=aim):
                file.write_text(json.dumps({"at": "", "settings": {"镜头灵敏度": aim}}, ensure_ascii=False), encoding="utf-8")
                task, _ = self.task(_settings_seen=("那一次", {"镜头灵敏度": 13 - aim}))
                self.begin(task)
                self.assertEqual((due, {"镜头灵敏度": aim}), (bool(task._rates_due), task._rates_about))

    def test_old_built_in_number_is_replaced(self):
        """以前写死的 13 转 90 度会多转 3.6 度。自己填过别的数的不动。"""
        for old, new in ((13., RATE), (20., 20.)):
            task, _ = self.task(config={SENSITIVITY: old})
            self.begin(task)
            self.assertEqual(new, task.config[SENSITIVITY])


class OnlyTest(Wired):
    """「仅校准转向」：骑得上会飞的就停在空中量，骑不上照老办法在地上量。"""

    def only(self, mounted, hint="空中", works=True, tried=True, **more):
        ride, steps = [mounted], []
        task, _ = self.task(_wheel_hud=lambda: hint, **more)
        task._camera_rates, task._rates_next = None, -float("inf")

        def level():
            steps.append("量")
            if tried:
                task._rates_next = 0.
            if works and tried:
                task._rates_due, task._camera_rates = "", Rates(25., 25., .01, 4)
        task._level_camera, task._wheel_takeoff = level, lambda hint, _: steps.append("起飞")
        task._mount_up = lambda: (steps.append("上坐骑"), ride.__setitem__(0, "骑上" in more.get("mount", "骑上")), level() if hint == "空中" and ride[0] else None)
        task._pixels = None
        with patch.object(KiboRouteTask, "_mount_up", lambda task: task._mount_up()), \
                patch.object(module, "calibrate_turn", lambda *args: steps.append("在地上量") or 26.):
            return KiboRouteTask._calibrate_only(task, lambda: SimpleNamespace(mounted=ride[0])), steps

    def test_in_the_air_when_it_can(self):
        self.assertEqual((25., ["量"]), self.only(True))
        self.assertEqual((25., ["上坐骑", "量"]), self.only(False))
        self.assertEqual((25., ["上坐骑", "起飞", "量"]), self.only(False, hint="地面"))
        self.assertEqual((None, ["量"]), self.only(True, works=False))
        self.assertEqual([], self.said)                                # 为什么没量成，量的那一步已经说过了
        self.assertEqual((None, ["起飞", "量"]), self.only(True, hint="地面", tried=False))
        self.assertIn("没有停在空中", self.said[-1])
        self.assertEqual((26., ["上坐骑", "在地上量"]), self.only(False, mount="没有"))


class DoubtTest(Wired):
    def flying(self, factor):
        """量的数是 12.5，真的转角是它的 factor 倍；一段一段直飞，每段转 60 度。"""
        task, _ = self.task(_camera_rates=Rates(12.5, 12.5, .01, 4), _rates_due="", _turn_watch=TurnWatch())
        task._route_direction = SimpleNamespace(stale=False, track=0., turn=Mock())
        task._child = Mock()
        with patch.object(module, "time", Mock(monotonic=lambda: 5.)):
            for _ in range(8):
                KiboRouteTask._watch_turns(task)
                KiboRouteTask._pixels(task, 60 * 12.5, navigation=True)
                task._route_direction.stale = True                      # 刚转完，还没飞稳
                KiboRouteTask._watch_turns(task)
                task._route_direction.stale, task._route_direction.track = False, (task._route_direction.track + 60 * factor) % 360
        return task

    def test_turns_that_do_not_add_up_are_measured_again_next_leg(self):
        task = self.flying(1.3)
        self.assertIn("重新量", task._rates_due)
        self.assertEqual(["叫镜头转 60 度，人其实转了 78 度，连着几次都这样：下一段开头重新量"], self.said)
        self.assertEqual("", self.flying(1.05)._rates_due)

    def test_camera_still_off_after_levelling_three_times(self):
        """放平了三次，画面量到的俯角还是偏四五度：不是丢了几下鼠标，是量的数不对了。"""
        task, _ = self.task(_camera_rates=Rates(12.5, 12.5, .01, 4), _rates_due="", _pitch_off=0, _camera_pitch=Mock(off=lambda n: True, now=lambda n: 14.),
                            _holding=True, _owner_replay=True, _owner_pitch_px=104, _look_px=104, _level_camera=Mock())
        with patch.object(module, "_flight_settings", return_value={"视角放平(像素)": 1040}), patch.object(module, "time", Mock(monotonic=lambda: 1000.)):
            for n in range(3):
                self.assertEqual("", task._rates_due)
                task._last_full_level = 900.
                KiboRouteTask._cruise_camera(task)
        self.assertIn("重新量", task._rates_due)


class GliderTest(unittest.TestCase):
    def test_run_stops_and_says_which_mount_to_use(self):
        """换了两处都升不动：说清楚、停下，不一段一段接着试。"""
        said, spots = [], iter((0., 2., 40., 41.))
        task = SimpleNamespace(_climb_proof=ClimbProof(), _recorder=None, log_info=lambda text, **more: said.append((text, more)),
                               _state=lambda: SimpleNamespace(located=True, x=next(spots), y=0., m_per_px=1.))
        watch = SimpleNamespace(finish=lambda held: Hold(0., False, None, idle=True), log=[])
        for _ in range(3):
            KiboRouteTask._finish_watch(task, watch, "space", 1.3)
        KiboRouteTask._finish_watch(task, watch, "ctrl", 1.3)           # 下降不算
        with self.assertRaises(LaunchPaused):
            KiboRouteTask._finish_watch(task, watch, "space", 1.3)
        self.assertEqual(1, len(said))
        self.assertIn("换一只会飞的", said[0][0])
        self.assertEqual({"notify": True}, said[0][1])

    def test_position_is_asked_only_until_it_has_been_seen_climbing(self):
        """问位置的时候键还按着：多问一次就多升一截。"""
        asked = []
        task = SimpleNamespace(_climb_proof=ClimbProof(), _recorder=None, _state=lambda: asked.append(1) or SimpleNamespace(located=True, x=0., y=0., m_per_px=1.))
        watch = SimpleNamespace(finish=lambda held: hold, log=[])
        for hold, key, times in ((Hold(20., False, 550, True), "space", 0), (Hold(-20., False, 550), "ctrl", 0), (Hold(20., False, 550), "space", 1), (Hold(20., False, 550), "space", 1)):
            KiboRouteTask._finish_watch(task, watch, key, 3.)
            self.assertEqual(times, len(asked))


if __name__ == "__main__":
    unittest.main()
