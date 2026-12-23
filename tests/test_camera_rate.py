"""量镜头转速（camera_rate）。画面全是假游戏画的（tools/check_camera_rate.py），真的是多少一清二楚。"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from statistics import median
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo import camera_rate
from src.kibo.camera_rate import PUSH_MAX, Rates, Turn, TurnWatch, follow, load, measure, save, see, stays, still, turned
from tools import check_camera_rate as fake

SMALL = 640, 360        # 假画面画小一点，测试快些；量之前反正会缩放到一样高


def Game(**options):
    return fake.Game(size=SMALL, **options)


def pair(game, yaw=0., pitch=0.):
    """同一个地方，镜头转之前和转之后各一张。"""
    first = game.grab()
    game.now = [game.now[0] + yaw, game.now[1] + pitch]
    game.want = list(game.now)
    game.sleep(.3)
    return see(first), see(game.grab())


class TwoFramesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game = Game(seed=1)

    def test_small_turns(self):
        """近处的东西转得比远处少，所以单看两张只能准到一成左右；方向一定要对。翅膀一直在扇，不能把它当成景物。"""
        for yaw, pitch, way in ((1.2, 0., "左右"), (-4., 0., "左右"), (9., 0., "左右"), (0., 3., "上下"), (0., -7., "上下"), (3., 0., "左右"), (0., 6., "上下")):
            with self.subTest(yaw=yaw, pitch=pitch):
                got = turned(*pair(self.game, yaw, pitch), way)
                self.assertIsNotNone(got)
                off = .25 + .15 * math.hypot(yaw, pitch)
                self.assertAlmostEqual(yaw, got.yaw, delta=off)
                self.assertAlmostEqual(pitch, got.pitch, delta=off)
                self.assertGreater(got.sure, .3)

    def test_back_to_the_same_view_is_zero(self):
        got = turned(*pair(self.game))
        self.assertLess(abs(got.yaw) + abs(got.pitch), .08)

    def test_camera_that_has_not_moved(self):
        """放平时靠它知道镜头推到底了：翅膀还在扇、画面有噪声，也要认得出没动；转了一度就不算。"""
        same, moved = pair(self.game), pair(self.game, 0., 1.)
        self.assertTrue(still(*same))
        self.assertFalse(still(*moved))
        self.assertFalse(still(None, same[1]) or still(same[0], None))
        self.assertFalse(still(*pair(Game(seed=1, scene="海上"))))

    def test_whether_it_moved_without_asking_how_far(self):
        """放平时推一小截，只问动没动。人贴着地、镜头朝下时，近处的地面跟着镜头挪，算不出转了几度：2026-12-23 实飞 053010 开跑那次，
        五遍都没算出来，白花了 5 秒。景物还在不在原处看得出来：真画面没动的 47% 到 79% 还在，转了 0.3 度以上一个都不在。"""
        same, stirred = pair(self.game), pair(self.game, 0., 1.)
        self.assertIs(True, stays(*same))
        self.assertIs(False, stays(*stirred))
        self.assertIs(False, stays(*pair(self.game, 0., -10.)))
        a = self.game.grab()
        high, wide = a.shape[:2]
        near = cv2.warpPerspective(a, cv2.getPerspectiveTransform(np.float32([[0, 0], [wide, 0], [wide, high], [0, high]]), np.float32(
            [[-.3 * wide, -.1 * high], [1.3 * wide, -.1 * high], [1.05 * wide, 1.2 * high], [-.05 * wide, 1.2 * high]])), (wide, high))      # 近处的地面：越近挪得越多
        self.assertIs(False, stays(see(a), see(near)))
        self.assertIsNone(stays(None, same[1]))
        self.assertIsNone(stays(*pair(Game(seed=1, scene="海上"))))

    def test_big_wings_flapping_over_most_of_the_picture(self):
        """贴着地骑上大翅膀的坐骑、镜头朝下：翅膀占了两侧一大半，一眼一个样。2026-12-23 弗利斯实飞，四次放平有两次因为「没动的不到两成半」
        白试五遍、花 9 到 10 秒，镜头其实是平的。只在两张都认得出的那些里数：真画面回到原处是 82% 到 99%，抬过十度的一个都没有。"""
        rng = np.random.default_rng(5)

        def wings(frame):
            out = frame.copy()
            high, wide = out.shape[:2]
            for left in (0, round(.62 * wide)):                   # 两侧各一大片，每张都不一样
                patch = cv2.resize(rng.integers(68, 188, (50, 34, 3), np.uint8), (round(.38 * wide), round(.6 * high)), interpolation=cv2.INTER_CUBIC)
                out[round(.1 * high):round(.1 * high) + patch.shape[0], left:left + patch.shape[1]] = patch
            return out
        ground = self.game.grab()
        self.game.now = [self.game.now[0], self.game.now[1] - 10.]
        self.game.want = list(self.game.now)
        self.game.sleep(.3)
        lifted = self.game.grab()
        bottom = see(wings(ground))
        self.assertIs(False, stays(bottom, see(wings(lifted))))
        self.assertIs(True, stays(bottom, see(wings(ground))))

    def test_a_few_points_that_shifted_do_not_outvote_hundreds_in_place(self):
        """真画面（放平_123312 第 6、7 张）：767 处还在原处，只因为 19 处说转了半度，就判成镜头挪了。
        游戏不理鼠标时，头一步会误说「挪开了」，接着又「回到原处」，当成看准了，镜头又去看天。"""
        ground = self.game.grab()
        high, wide = ground.shape[:2]
        later, shifted = ground.copy(), np.roll(ground, round(.022 * high), axis=0)
        for x, y in ((.03, .45), (.13, .62), (.25, .75), (.27, .14), (.66, .18), (.74, .45), (.67, .7)):       # 几小块挪了一度多，别处一动没动
            part = slice(round(y * high), round((y + .09) * high)), slice(round(x * wide), round((x + .07) * wide))
            later[part] = shifted[part]
        first, second = see(ground), see(later)
        self.assertGreaterEqual(abs(turned(first, second, "上下").pitch), .5, "这几小块自己是说得出「转了」的")
        self.assertIs(True, stays(first, second))

    def test_nothing_to_see(self):
        for scene in ("海上", "浓雾"):
            with self.subTest(scene):
                a, b = pair(Game(seed=1, scene=scene), 5.)
                self.assertIsNone(turned(a, b, "左右"))
        self.assertIsNone(turned(see(np.zeros((540, 960, 3), np.uint8)), see(np.zeros((540, 960, 3), np.uint8))))
        self.assertIsNone(see(None))

    def test_other_picture_sizes(self):
        """画面多大都行：量之前先缩成一样高。"""
        import cv2
        first = self.game.grab()
        self.game.now = self.game.want = [self.game.now[0] + 6., self.game.now[1]]
        second = self.game.grab()
        for size in ((1920, 1080), (1280, 720)):
            a, b = (see(cv2.resize(image, size, interpolation=cv2.INTER_CUBIC)) for image in (first, second))
            self.assertAlmostEqual(6., turned(a, b, "左右").yaw, delta=1.1)


class PictureTest(unittest.TestCase):
    """从头量到尾，看真的画出来的画面。"""

    def check(self, *, yaw_off=.005, pitch_off=.01, game=None, **options):
        game = game or Game(seed=1, **options)
        rates, why = follow(game.push, game.sleep, game.grab, game.clock)
        self.assertEqual("", why)
        self.assertLess(abs(rates.yaw / game.rate[0] - 1), yaw_off, f"左右 {rates.yaw:.2f}，真的是 {game.rate[0]}")
        self.assertLess(abs(rates.pitch / game.rate[1] - 1), pitch_off, f"上下 {rates.pitch:.2f}，真的是 {game.rate[1]}")
        self.assertLess(away(game), 3., "左右要转回原来的方向")
        return game

    def test_from_slow_to_fast(self):
        for rate in (5., 12.6, 60.):
            with self.subTest(rate):
                self.assertLess(self.check(yaw=rate, pitch=rate).t, 12.)

    def test_up_and_down_differ_from_left_and_right(self):
        self.check(yaw=13., pitch=15.5)

    def test_every_push_turns_a_little_more_or_less(self):
        """实机就是这样，见 StepsTest 里同名的那条。"""
        self.check(yaw=12.6, pitch=12.6, shaky=.09, luck=3, yaw_off=.025, pitch_off=.025)

    def test_soft_camera(self):
        """「柔和镜头」开着，镜头慢半拍才跟上。"""
        self.check(yaw=13., pitch=13., lag=.25, yaw_off=.01, pitch_off=.015)

    def test_starts_facing_the_sea(self):
        """一开始那个方向什么都没有：自己转过去找有景物的地方，量完再转回来。"""
        game, blank = Game(yaw=13., pitch=13., seed=1), Game(seed=1, scene="海上")
        plain = game.draw

        def draw(yaw, pitch):
            blank.t = game.t
            return blank.draw(yaw, pitch) if abs((yaw + 180) % 360 - 180) < 12 else plain(yaw, pitch)
        game.draw = draw
        self.check(game=game)

    def test_says_why_when_there_is_nothing_to_see(self):
        for scene in ("海上", "浓雾"):
            with self.subTest(scene):
                game = Game(seed=1, scene=scene)
                rates, why = follow(game.push, game.sleep, game.grab, game.clock)
                self.assertIsNone(rates)
                self.assertIn("景物", why)
                self.assertLess(away(game), 1.)
                self.assertLess(game.t, 7.)


def away(game):
    """镜头离出发时的方向还差几度。"""
    return abs((game.want[0] + 180) % 360 - 180)


class Angles(fake.Camera):
    """不画画面，只报镜头现在转到几度。short：小步看到的转角是真的几倍（近处景物多就小，焦距估错也会差）。"""

    def draw(self, yaw, pitch):
        return np.array([[[yaw, pitch, self.t]]])


def angles_turns(short, noise=.04, reach=12.):
    def turns(a, b, pushed=False):
        """离得太远就认不出。人和翅膀那一伙总说没转；转过的那一伙按 short 打折。"""
        if a is None or b is None:
            return []
        off = (b[0] - a[0] + 180) % 360 - 180, b[1] - a[1]
        ways = [] if max(map(abs, off)) > reach else [Turn(*(v * short + noise * math.sin(99 * a[2] + 7 * b[2]) for v in off), 90, .8)]
        return ways + ([] if pushed else [Turn(0., 0., 60, .7)])
    return turns


class StepsTest(unittest.TestCase):
    """只试步骤：画面换成角度，几毫秒一遍，每一下、每一张都能试到。"""

    def go(self, short=.93, home=3., since=math.inf, forget=0., **options):
        """人在挨打、被撞来撞去：从第 since 秒起，隔了 forget 秒以上的两张就认不出是同一个地方了。"""
        game, plain = Angles(**options), angles_turns(short)
        with (patch.object(camera_rate, "see", lambda frame: None if frame is None else frame[0, 0]),
              patch.object(camera_rate, "turns", lambda a, b, pushed=False: [] if game.t > since and b[2] - a[2] > forget else plain(a, b, pushed)),
              patch.object(camera_rate, "_without_fixed", lambda seen, later: seen)):
            rates, why = follow(game.push, game.sleep, game.grab, game.clock)
        self.assertLess(away(game), home if rates else 12., "左右要转回原来的方向")
        self.assertLessEqual(max((max(abs(dx), abs(dy)) for dx, dy in game.pushes), default=0), PUSH_MAX)
        self.assertNotEqual(rates is None, why == "")
        return rates, why, game

    def right(self, rates, game, yaw_off=.005, pitch_off=.01):
        self.assertLess(abs(rates.yaw / game.rate[0] - 1), yaw_off, (rates, game.rate))
        self.assertLess(abs(rates.pitch / game.rate[1] - 1), pitch_off, (rates, game.rate))

    def test_every_sensitivity_within_fifteen_seconds(self):
        """近处的东西多、焦距和想的不一样，小步看到的能差一两成，最后的数不受影响。"""
        for rate in (3., 5., 8., 12.6, 20., 37., 60., 78.):
            for short in (.77, .85, .95, 1.05):
                with self.subTest(rate=rate, short=short):
                    rates, why, game = self.go(short, yaw=rate, pitch=rate)
                    self.assertEqual("", why)
                    self.right(rates, game)
                    self.assertLess(game.t, 15.)

    def test_every_push_turns_a_little_more_or_less(self):
        """实机同样推 90 像素，这一下转 6.6 度，下一下转 8.6 度。来回多量几趟平均掉，不能说「对不上」。"""
        off, slow = [], []
        for luck in range(60):
            with self.subTest(luck=luck):
                rates, why, game = self.go((.88, .93, .98)[luck % 3], shaky=.09, luck=luck, yaw=12.6, pitch=12.6)
                self.assertEqual("", why)
                self.right(rates, game, .03, .035)
                off += [abs(rates.yaw / 12.6 - 1), abs(rates.pitch / 12.6 - 1)]
                slow.append(game.t)
        self.assertLess(median(off), .009)
        self.assertLess(median(slow), 15.)
        self.assertLess(max(slow), 30.)

    def test_one_push_that_turns_far_too_much(self):
        """游戏顿一下，那一下多转好几倍：别的几趟对得上，不受它影响。"""
        whole = len(self.go()[2].pushes)
        for k in range(0, whole, 3):
            with self.subTest(第几下=k):
                rates, why, game = self.go(leap={k: 4.}, home=99.)       # 多转的那一下看不出来，回来会差这么多
                self.assertEqual("", why)
                self.right(rates, game, .02, .025)

    def test_up_and_down_can_differ(self):
        for yaw, pitch in ((13., 9.), (13., 19.), (40., 30.), (8., 11.)):
            with self.subTest(yaw=yaw, pitch=pitch):
                rates, why, game = self.go(yaw=yaw, pitch=pitch)
                self.assertEqual("", why)
                self.right(rates, game)

    def test_any_lost_push_never_gives_a_wrong_number(self):
        """游戏忙的时候会丢掉几下鼠标：丢一小下不要紧，要么量得差不多对，要么说没量成，不能给错的数。"""
        for rate in (6., 13., 55.):
            whole, good = len(self.go(yaw=rate, pitch=rate)[2].pushes), 0
            for k in range(whole):
                with self.subTest(rate=rate, 第几下=k):
                    rates, why, game = self.go(yaw=rate, pitch=rate, lose=(k,), home=8.)
                    if rates is not None:
                        good += 1
                        self.right(rates, game, .01, .02)
            self.assertGreater(good, .95 * whole)

    def test_machine_stops_for_a_while(self):
        """硬盘卡住，整台电脑停十秒，画面还是旧的：这一次不算，从头再量。"""
        frames = self.go()[2].frames
        for number in range(frames):
            with self.subTest(第几张=number):
                rates, why, game = self.go(stuck={number: 10.})
                self.assertEqual("", why)
                self.right(rates, game)
        with self.subTest("本来就慢的通道，每一步都多花两秒"):
            game = Angles(busy=2.)
            with patch.object(camera_rate, "see", lambda frame: frame[0, 0]), patch.object(camera_rate, "turns", angles_turns(.93)), patch.object(camera_rate, "_without_fixed", lambda seen, later: seen):
                self.right(follow(game.push, game.sleep, game.grab, game.clock, late=4.)[0], game)
        rates, why, _ = self.go(stuck={n: 9. for n in range(2, 60, 2)})
        self.assertIsNone(rates)
        self.assertIn("卡", why)

    def test_picture_that_did_not_change_is_taken_again(self):
        """画面没更新：再等等重取，不能当成镜头没动。"""
        for number in range(1, self.go()[2].frames):
            with self.subTest(第几张=number):
                rates, why, game = self.go(stale=(number, number + 2))
                self.assertEqual("", why)
                self.right(rates, game)

    def test_soft_camera(self):
        for lag in (.05, .1, .2, .3):
            with self.subTest(lag):
                rates, why, game = self.go(lag=lag)
                self.assertEqual("", why)
                self.right(rates, game, .01, .015)
        rates, why, _ = self.go(lag=.9)
        self.assertIsNone(rates)
        self.assertIn("柔和镜头", why)

    def test_any_starting_pitch(self):
        for tilt in (-30., 0., 45., 70.):
            with self.subTest(tilt):
                rates, why, game = self.go(tilt=tilt)
                self.assertEqual("", why)
                self.right(rates, game)

    def test_gives_up_soon_when_it_cannot_tell_where_it_is(self):
        """2026-12-22 实机：正量着，一只精英奇波冲过来打人，前前后后试了 42 秒才说量不出来。认不出就早点说，过一会儿换个地方再量。"""
        for since in (0., 1., 2., 4., 6., 9.):
            for forget in (0., 1.):
                with self.subTest(since=since, forget=forget):
                    rates, why, game = self.go(since=since, forget=forget, home=99.)
                    self.assertIsNone(rates)
                    self.assertIn("一直在动", why)
                    self.assertLess(game.t, 14.)

    def test_no_picture(self):
        moves = []
        rates, why = follow(lambda dx, dy: moves.append(dx), lambda s: None, lambda: None, lambda: 0.)
        self.assertIsNone(rates)
        self.assertIn("画面", why)
        self.assertEqual(0, sum(moves))

    def test_mouse_direction_reversed(self):
        for yaw, pitch in ((13., -13.), (-13., 13.)):
            with self.subTest(yaw=yaw, pitch=pitch):
                rates, why, _ = self.go(yaw=yaw, pitch=pitch)
                self.assertIsNone(rates)
                self.assertIn("反", why)

    def test_steps_can_be_followed_by_hand(self):
        """不用 follow 也行：next 拿一步，照着做，把 (画面, 实际花了几秒) 交回去。"""
        step = next(measure())
        self.assertTrue(hasattr(step, "dx") and hasattr(step, "dy") and step.wait >= 0 and step.look in (True, False))


class TurnWatchTest(unittest.TestCase):
    """飞着的时候核对：量的数对的，几百次转弯不能误报；灵敏度变了，几次大转弯就看得出来。"""

    def fly(self, factor, turns=400, seed=0, limp=0.):
        """每次转几度到九十几度，飞稳了才看得到航迹，航迹有两三度误差；limp：这么多成的转弯贴着山坡，航迹不准。"""
        dice, watch, heading = np.random.default_rng(seed), TurnWatch(), 0.
        for k in range(turns):
            ask = float(dice.normal(0, 40))
            watch.sent(ask)
            heading += ask * factor * (1 + dice.normal(0, .01))
            self.assertIsNone(watch.feed(None))
            slip = dice.uniform(-40, 40) if dice.random() < limp else 0.
            if found := watch.feed((heading + slip + dice.normal(0, 2.5)) % 360):
                return k, found
        return None

    def test_right_rate_is_never_doubted(self):
        for seed in range(40):
            with self.subTest(seed=seed):
                self.assertIsNone(self.fly(1., seed=seed, limp=.05))

    def test_wrong_rate_is_noticed(self):
        for factor in (.5, .7, 1.3, 1.5, 2.):
            for seed in range(8):
                with self.subTest(factor=factor, seed=seed):
                    k, (asked, real) = self.fly(factor, seed=seed)
                    self.assertLess(k, 60)
                    self.assertAlmostEqual(factor, real / asked, delta=.2)

    def test_teleport_starts_over(self):
        watch = TurnWatch()
        watch.feed(0.)
        for _ in range(6):
            watch.sent(60.)
            watch.lost()                    # 传送以后镜头是游戏摆的，和之前接不上
            self.assertIsNone(watch.feed(200.))


class StoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "deep" / "camera_rates.json"

    def test_saved_and_read_back(self):
        self.assertIsNone(load(path=self.path))
        save(Rates(12.6, 12.4, .003, 5, .87), path=self.path)
        self.assertEqual(Rates(12.6, 12.4, .003, 5, .87), load(path=self.path))
        kept = json.loads(self.path.read_text(encoding="utf-8"))[""]
        self.assertRegex(kept["at"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")

    def test_each_account_has_its_own(self):
        save(Rates(12.6, 12.4, .003, 5), who="aa", path=self.path)
        save(Rates(30., 31., .003, 5), who="bb", path=self.path)
        self.assertEqual(12.6, load("aa", path=self.path).yaw)
        self.assertEqual(30., load("bb", path=self.path).yaw)
        self.assertIsNone(load("cc", path=self.path))
        self.assertIsNone(load(path=self.path))

    def test_measured_again_when_the_game_setting_changed(self):
        """游戏里的「镜头灵敏度」从 5 改成了 8：以前量的不能用。读不到设置时，照旧用量过的。
        帧数改了照旧用：2026-12-22 实机，30 帧量到 12.504，60 帧 12.521。以前存下的那些还记着帧数，也照旧认。"""
        save(Rates(12.6, 12.4, .003, 5), about={"镜头灵敏度": 5, "帧数": "60"}, path=self.path)
        self.assertIsNotNone(load(path=self.path))
        for seen, same in (({}, True), ({"镜头灵敏度": 5}, True), ({"镜头灵敏度": 5, "帧数": "30"}, True), ({"镜头灵敏度": 8, "帧数": "60"}, False)):
            with self.subTest(seen):
                about = {name: seen[name] for name in camera_rate.ABOUT if name in seen}
                self.assertEqual(same, load(about=about, path=self.path) is not None)
        save(Rates(12.6, 12.4, .003, 5), path=self.path)
        self.assertEqual(12.6, load(about={"镜头灵敏度": 8}, path=self.path).yaw)

    def test_broken_or_silly_numbers_count_as_never_measured(self):
        self.path.parent.mkdir(parents=True)
        good = dict(yaw=12.6, pitch=12.4, spread=.003, times=5, at="2026-12-22 21:00:00")
        for text in ("", "{", "[]", "null", '{"": 5}', *(json.dumps({"": good | bad}) for bad in (
                dict(yaw=1.9), dict(yaw=80.5), dict(pitch=0), dict(pitch=-12), dict(yaw=None), dict(yaw="13"), dict(yaw=True), dict(pitch=math.nan), dict(pitch=math.inf)))):
            with self.subTest(text):
                self.path.write_text(text, encoding="utf-8")
                self.assertIsNone(load(path=self.path))
        self.path.write_text(json.dumps({"": good}), encoding="utf-8")
        self.assertEqual(12.6, load(path=self.path).yaw)
        self.path.write_text("{坏了", encoding="utf-8")
        save(Rates(13., 13., .001, 4), path=self.path)          # 坏文件不挡路，直接换成新的
        self.assertEqual(13., load(path=self.path).yaw)

    def test_silly_numbers_are_not_saved(self):
        for bad in (Rates(1., 13., 0., 3), Rates(13., 200., 0., 3), Rates(math.nan, 13., 0., 3)):
            save(bad, path=self.path)
        self.assertIsNone(load(path=self.path))


class ReadOnlyTest(unittest.TestCase):
    def test_module_never_touches_mouse_or_screen(self):
        text = Path(camera_rate.__file__).read_text(encoding="utf-8")
        for word in ("ctypes", "move_relative", "SendInput", "next_frame", "camera_agent"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
