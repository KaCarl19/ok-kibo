"""读世界等级、切世界等级。全程假时钟、假画面：小球、罗马数字、锁照真图的尺寸画出来，不含截图，不连接游戏。

有实机样本的电脑上另外拿真图核对面板，没有就跳过。
"""
import itertools
import math
import unittest
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from src.kibo import hunt_loop
from src.kibo.channel import navigate as n
from src.kibo.channel import scenes as s
from src.kibo.channel import tier as t
from src.kibo.channel.pages import Word, recognise
from tests.test_pages import FIGHT, ON_MAP, PANEL, RANGE, look, real, world

SAMPLES = Path(__file__).resolve().parents[1] / "user_data" / "scene_samples"
PLACES = {-2: 200, -1: 520, 1: 1400, 2: 1720}               # 真图上四个小球的横坐标（1920 宽）
WHITE = (250, 250, 250)
# 罗马数字的笔画，照真图量的：竖的横坐标、斜的两条线围成的 V 从哪到哪。中心是 0
STROKES = {1: ((0,), None), 2: ((-3, 4), None), 3: ((-7, 0, 7), None), 4: ((-9,), -4), 5: ((), -8), 6: ((10,), -13), 7: ((5, 12), -17)}


def draw(frame, x, y, what, now=False, fade=1.):
    """画一个小球：圆环，里面是罗马数字（1–7）或者锁。fade 是淡入淡出时的深浅。"""
    spot = frame[y - 50:y + 51, x - 50:x + 51]
    layer, x, y = spot.copy(), 50, 50
    cv2.circle(layer, (x, y), 43, (96, 52, 20), -1, cv2.LINE_AA)
    if now:                                                 # 现在这一档的小球里是亮蓝色的漩涡
        cv2.circle(layer, (x, y), 40, (235, 150, 60), 9, cv2.LINE_AA)
        cv2.circle(layer, (x, y), 22, (215, 130, 50), 7, cv2.LINE_AA)
    cv2.circle(layer, (x, y), 44, (238, 232, 226), 3, cv2.LINE_AA)
    if what == t.LOCK:
        hexagon = np.array([[0, -5], [9, 0], [9, 9], [0, 14], [-9, 9], [-9, 0]])
        cv2.ellipse(layer, (x, y - 6), (6, 7), 0, 180, 360, WHITE, 3, cv2.LINE_AA)
        cv2.fillPoly(layer, [hexagon + (x, y)], WHITE, cv2.LINE_AA)
        cv2.circle(layer, (x, y + 3), 2, (90, 60, 40), -1)
    elif what:
        bars, vee = STROKES[what]
        for bar in bars:
            cv2.rectangle(layer, (x + bar, y - 12), (x + bar + 1, y + 8), WHITE, -1)
        if vee is not None:
            for side in (0, 17):
                cv2.line(layer, (x + vee + side, y - 12), (x + vee + 8, y + 8), WHITE, 2, cv2.LINE_AA)
    spot[:] = cv2.addWeighted(layer, fade, spot, 1 - fade, 0)


@lru_cache(None)
def night():
    """面板的背景：深蓝色的夜空，小球后面有两条亮线。"""
    frame = np.full((1080, 1920, 3), (92, 62, 38), np.uint8)
    frame[:340] = np.clip(np.random.default_rng(3).normal((92, 62, 38), 6, (340, 1920, 3)), 0, 255).astype(np.uint8)
    for level in (212, 246):
        cv2.line(frame, (0, level), (1919, 458 - level), (255, 236, 214), 3, cv2.LINE_AA)
    return frame


@lru_cache(64)
def paint(balls, now, size, waves, fade, specks):
    frame = night().copy()
    for (seat, what), wave in zip(balls, waves):
        draw(frame, PLACES[seat], 229 + wave, what, seat == now, fade)
    for x, y in np.random.default_rng(5).integers((0, 150), (1920, 310), (specks, 2)):      # 飘过的星点
        frame[y:y + 2, x:x + 2] = 255
    return frame if size == (1920, 1080) else cv2.resize(frame, size, interpolation=cv2.INTER_AREA if size[0] < 1920 else cv2.INTER_CUBIC)


def picture(balls, now=0, size=(1920, 1080), wave=lambda seat: 0, fade=1., specks=0):
    """等级面板的截图。balls：第几个位置 → 画什么；now 是哪个位置上的小球是现在这一档；wave 是上下浮动了多少。"""
    return paint(tuple(balls.items()), now, size, tuple(map(wave, balls)), fade, specks)


BLANK = np.full((1080, 1920, 3), 70, np.uint8)              # 状态机在大世界和大地图上不看截图，给一张空的就行


def panel(middle, now, top=5, low=1, **more):
    """选中第 middle 档时的面板：（文字, 截图）。now 是现在第几档，top 是解锁到第几档，low 是这张图最低第几档。"""
    around = {seat: middle + seat for seat in PLACES if low <= middle + seat <= 7}
    balls = {seat: level if level <= top else t.LOCK for seat, level in around.items()}
    state = ("当前地图等级", .500, .766) if middle == now else ("启用该难度", .499, .811) if middle <= top else ("完成主线任务【某一章】后解锁", .5, .77)
    words = look(*RANGE, ("Lv.68 - Lv.98掉落奖励", .413, .413), (s.TIERS[middle - 1].name, .499, .341), state, minimap=True)
    return words, picture(balls, now=now - middle, **more)


class BallTests(unittest.TestCase):
    """小球上的罗马数字和锁。"""

    def test_every_numeral_and_the_lock(self):
        for size in ((1920, 1080), (1280, 720), (2560, 1440)):
            for up in (-32, 0, 32):
                for start in (1, 5):
                    whats = [start, start + 1, start + 2, t.LOCK if start == 5 else 4]
                    frame = picture(dict(zip(PLACES, whats)), size=size, wave=lambda seat: up)
                    with self.subTest(size=size, up=up):
                        self.assertEqual([t.ball(frame, seat) for seat in PLACES], whats)

    def test_the_current_tier_glows_and_stars_drift_by(self):
        for what in (*STROKES, t.LOCK):
            with self.subTest(what=what):
                self.assertEqual(t.ball(picture({1: what}, now=1), 1), what)
                frame = picture(dict.fromkeys(PLACES, what), now=1, specks=300)
                self.assertLessEqual({t.ball(frame, seat) for seat in PLACES}, {what, None}, "星点正好压在笔画上时可以说看不清，不能认成别的")
                self.assertIn(what, [t.ball(frame, seat) for seat in PLACES])

    def test_no_ball_and_not_clear(self):
        self.assertEqual({t.ball(picture({}), seat) for seat in PLACES}, {0})
        self.assertEqual({t.ball(picture(dict.fromkeys(PLACES, None)), seat) for seat in PLACES}, {None})       # 有球，里面看不出是什么
        self.assertNotIn(t.ball(picture({1: 4}, fade=.35), 1), (1, 2, 3, 4, 5, 6, 7, t.LOCK))                  # 淡入淡出的时候不猜
        self.assertEqual(t.ball(BLANK, 1), 0)

    def test_the_spot_to_press_is_always_inside_the_ball(self):
        # 小球一直在上下浮动，点它刚才在的地方可能已经不在了；点浮动范围的正中间，球心离得最远时也还在球里
        for y in (197, 262):                                # 真图 16 个小球量到的最高和最低
            self.assertLess(abs(t.SEAT_Y * 1080 - y), 44 - 8)


class PanelTests(unittest.TestCase):
    def test_what_is_there(self):
        for middle, now, top, low, opened, shut, state in (
                (5, 5, 5, 1, (3, 4, 5), (6, 7), t.NOW), (4, 5, 5, 1, (2, 3, 4, 5), (6,), t.FREE), (3, 5, 5, 1, (1, 2, 3, 4, 5), (), t.FREE),
                (2, 2, 4, 2, (2, 3, 4), (), t.NOW), (6, 5, 5, 1, (4, 5), (6, 7), t.SHUT), (7, 7, 7, 1, (5, 6, 7), (), t.NOW)):
            with self.subTest(middle=middle, top=top):
                got = t.read_panel(*panel(middle, now, top, low))
                self.assertEqual((got.middle, got.state), (middle, state))
                self.assertEqual(tuple(level for level, kind in got.kinds if kind == t.OPEN), opened)
                self.assertEqual(tuple(level for level, kind in got.kinds if kind == t.LOCK), shut)
        self.assertEqual(dict(t.read_panel(*panel(3, 3, 5, 2)).kinds)[1], t.NONE)            # 弗利斯城邦没有第 1 档，那个位置是空的

    def test_not_clear_is_not_guessed(self):
        words, frame = panel(4, 5)
        self.assertIsNone(t.read_panel(words, picture({})))                                  # 正在滑动，小球都不在位置上
        self.assertIsNone(t.read_panel(words, picture({-2: 2, -1: 3, 1: 6, 2: t.LOCK})))     # 数字和中间的名字对不上
        self.assertIsNone(t.read_panel(replace(words, words=words.words[:3]), frame))         # 没认出名字
        self.assertIsNone(t.read_panel(replace(words, words=words.words[:4]), frame))         # 没认出下面那一行
        self.assertIsNone(t.read_panel(words, None))
        self.assertIsNone(t.read_panel(words, picture(dict.fromkeys(PLACES, None))))         # 一个小球都看不清
        self.assertIsNone(t.read_panel(words, picture({-2: 2, -1: t.LOCK, 1: 5, 2: t.LOCK})))     # 第 4 档能选，第 3 档却锁着：不可能，再看一眼

    def test_one_ball_that_cannot_be_read(self):
        # 罗马数字 I、VI、VII 没有真图。有一个认不出，不该连累整块面板：左边的比中间低，中间能选它就能选；右边的记成看不清
        words, _ = panel(3, 3)
        got = dict(t.read_panel(words, picture({-2: None, -1: 2, 1: 4, 2: 5})).kinds)
        self.assertEqual(got, {1: t.OPEN, 2: t.OPEN, 3: t.OPEN, 4: t.OPEN, 5: t.OPEN})
        words, _ = panel(5, 5)
        got = dict(t.read_panel(words, picture({-2: 3, -1: 4, 1: None, 2: t.LOCK})).kinds)
        self.assertEqual((got[6], got[7]), (t.UNCLEAR, t.LOCK))

    @unittest.skipUnless((SAMPLES / "tier_panel.png").exists(), "这台电脑上没有实机样本")
    def test_real_pictures(self):
        for name, middle, now in (("tier_panel", 5, 5), ("tier_panel_iv", 4, 5), ("tier_panel_from_iv", 4, 4), ("tier_panel_v_again", 5, 4)):
            frame = cv2.imdecode(np.fromfile(SAMPLES / f"{name}.png", np.uint8), cv2.IMREAD_COLOR)
            words, _ = panel(middle, now)
            with self.subTest(name=name):
                for size in ((1920, 1080), (1280, 720)):
                    got, want = t.read_panel(words, cv2.resize(frame, size, interpolation=cv2.INTER_AREA)), t.read_panel(*panel(middle, now))
                    self.assertEqual((got.middle, got.state, got.kinds), (want.middle, want.state, want.kinds))


class Game:
    """假游戏：大世界、大地图、等级面板。输入晚 lag 秒才生效，滑动和淡入淡出时看不清，小球一直在浮动，点到球外面没有反应。"""

    def __init__(self, tier=5, top=5, low=1, place="world", **more):
        self.at, self.place, self.tier, self.top, self.low, self.middle = 0., place, tier, top, low, tier
        self.region, self.lag, self.blur, self.sent, self.log = "新芽山谷", .7, .6, [], []
        self.deaf = 0                                       # 前几次输入没有反应
        self.stubborn = False                               # 点了「启用该难度」，回到大地图还是原来那一档
        self.toast, self.later, self.cloudy = "", [], 0.
        self.cooling = False
        self.blind = False                                  # 面板上的小球一直看不清
        self.bare = False                                   # 大地图左上角没有等级按钮
        self.esc_to_world = False                           # 在面板上按 Esc 会不会一路关到大世界
        self.numb = self.changed = -math.inf                # 换完等级以后几秒里按 Esc 不算；什么时候换的
        self.script = {}                                    # 第几眼时变成什么画面
        self.looks = 0
        self.__dict__.update(more)

    def wave(self, seat):
        return 8 * round(4 * math.sin(self.at * 2.1 + seat))

    def soon(self, act, after=None):
        self.later.append((self.at + (self.lag if after is None else after), act))

    def go(self, place, blur=None):
        def act():
            self.place, self.cloudy = place, self.at + (self.blur if blur is None else blur)
            if place == "panel":
                self.middle = self.tier
        self.soon(act)

    def look(self):
        self.looks += 1
        due, self.later = [row for row in self.later if row[0] <= self.at], [row for row in self.later if row[0] > self.at]
        for _, act in sorted(due, key=lambda row: row[0]):
            act()
        if self.looks in self.script:
            self.place, self.later, self.cloudy = self.script[self.looks], [], 0.
        if not isinstance(self.place, str):
            return self.place, BLANK
        toast = ((self.toast, .499, .123),) if self.toast else ()
        if self.at < self.cloudy:
            return look(*toast), BLANK
        if self.place == "world":
            return real("骑着", *toast), BLANK
        if self.place == "map":
            return look(*ON_MAP, (self.region, .499, .049), *(() if self.bare else ((s.TIERS[self.tier - 1].name, .081, .153),)), *toast), BLANK
        if self.place == "panel":
            words, frame = panel(self.middle, self.tier, self.top, self.low, wave=self.wave, fade=.3 if self.blind else 1.)
            return replace(words, words=words.words + tuple(Word(*row) for row in toast)), frame
        return look((self.place, .5, .5)), BLANK

    def act(self, move):
        """照状态机说的做。在不该动手的地方动手、点到不该点的东西，测试当场失败。"""
        what = move.key if isinstance(move, t.Press) else move.what
        self.sent.append((self.place, what))
        if self.deaf:
            self.deaf -= 1
            return
        if isinstance(move, t.Press):
            closed = "world" if self.esc_to_world else "map"
            target = {("world", "m"): "map", ("map", "esc"): "world", ("panel", "esc"): closed}.get((self.place, what))
            if target is None:
                raise AssertionError(f"在「{self.place}」按了 {what}")
            if what == "esc" and self.at - self.changed < self.numb:
                return None
            return self.go(target)
        if self.place == "map":
            assert .015 < move.x < .17 and .135 < move.y < .18, "没点在等级按钮上"
            return self.go("panel")
        assert self.place == "panel", f"在「{self.place}」点了 {what}"
        if abs(move.x - .5) < .11 and abs(move.y - .811) < .03:
            assert self.middle != self.tier and self.middle <= self.top, "这时没有「启用该难度」这个按钮"
            if self.cooling:
                return self.soon(lambda: setattr(self, "toast", "难度切换冷却中"))
            self.changed = self.at
            if not self.stubborn:
                self.tier = self.middle
            return self.go("map", .3)
        seat = min(PLACES, key=lambda seat: abs(PLACES[seat] / 1920 - move.x))
        if math.hypot(PLACES[seat] - move.x * 1920, 229 + self.wave(seat) - move.y * 1080) > 44 or not self.low <= self.middle + seat <= 7:
            return None                                     # 点空了

        def slide():
            self.middle, self.cloudy = self.middle + seat, self.at + self.blur
        return self.soon(slide)

    def run(self, job, step=.5, limit=240.):
        """推到做完。返回结论。"""
        while self.at < limit:
            move = job.step(*self.look(), self.at)
            if isinstance(move, t.Done):
                return move
            if isinstance(move, (t.Press, t.Tap)):
                self.act(move)
                self.at += step
            else:
                assert isinstance(move, t.Rest)
                self.at += max(step, move.seconds)
        raise AssertionError(f"{limit:.0f} 秒还没停：{self.sent}")

    @property
    def keys(self):
        return [what for _, what in self.sent]


def unreadable(what):
    """假装有一个数字在真图上认不出来。"""
    ball = t.ball
    return mock.patch.object(t, "ball", lambda frame, seat: None if (got := ball(frame, seat)) == what else got)


def read(region="新芽山谷", **more):
    return t.ReadTier(region, **{"consent": True, **more})


def switch(target, region="新芽山谷", **more):
    return t.SetTier(target, region, **{"consent": True, **more})


def abroad(game, lang="zh-TW", current="當前地圖等級"):
    """同一个假游戏，字换成繁中服的写法。"""
    from opencc import OpenCC
    seen, turn = game.look, OpenCC("s2t").convert

    def glance():
        view, frame = seen()
        words = tuple(replace(word, text=turn(word.text).replace("啓", "啟").replace("當前地圖等級", current)) for word in view.words)
        return replace(view, lang=lang, words=words), frame
    game.look = glance
    return game


class NameTests(unittest.TestCase):
    def test_a_level_can_be_said_in_several_ways(self):
        for text, level in (("5", 5), (5, 5), ("第 5 档", 5), ("第三档", 3), ("灵之星流", 5), ("换成幽之星洋", 6), ("暴走", 7),
                            ("活跃等级 6", 6), ("星脉活跃等级第六档", 6), ("活跃", 3), ("第 3 档活跃", 3), ("把等级调一下，换成紊乱", 5), ("世界等级 2", 2),
                            ("60", None), ("第 8 档", None), ("0", None), ("", None), ("高一点", None), ("灵之星流还是幽之星洋", None),
                            ("从紊乱调到第 3 档", None), ("2 档或者 3 档", None), ("活跃等级", None), ("一", 1), ("一样就行", None)):
            self.assertEqual(level, t.level_of(text), text)

    def test_one_level_lower_is_not_level_one(self):
        """「低一档」里的「一档」说的是差多少，不是第几档：原来想从 5 降到 4 的，直接掉到了第 1 档。"""
        for text in ("低一档", "高一档", "调低一档", "再高 1 档", "降 1 档", "降低两档", "升 2 档", "上一档", "下一档", "加一档", "减 1 档", "最高那一档", "最低的一档",
                     "最高", "那一档", "比现在低一档", "简单一档", "帮我调简单一档", "难一档", "难 2 档", "容易一档", "换一档", "退一档", "再难 1 档", "这一档", "哪一档",
                     "第 5 档简单一档"):
            self.assertIsNone(t.level_of(text), text)
        for text, level in (("降到第 3 档", 3), ("调低到 3", 3), ("升到第五档", 5), ("最低的第 1 档", 1), ("降成灵之星流", 5), ("换一下，要第三档", 3), ("调高到紊乱", 5),
                            ("世界等级 4", 4), ("难度 3", 3), ("等级调到 3", 3), ("选 2", 2), ("要 4 档", 4), ("一档", 1), ("换成 3 档", 3), ("改为五档", 5)):
            self.assertEqual(level, t.level_of(text), text)

    def test_a_level_with_something_more_to_say(self):
        """说了第几档，后面还有别的要求：不是要换到那一档。「选一档低一点的」原来会直接掉到第 1 档。"""
        for text in ("选一档低一点的", "要一档低点的", "选一档", "要一档", "5 档太难了，调低点", "第 5 档太难了", "灵之星流太难了，低一点", "平静一点", "第 5 档以下", "有没有第 3 档",
                     "现在是第 5 档，想简单点", "第 3 档还是第 4 档", "第几档", "调回一档", "世界等级调高一点，一级就行", "调高一点（1 档）", "调低一点，2 档就行",
                     "调高一级，现在是第四级", "太难了，一档吧"):
            self.assertIsNone(t.level_of(text), text)
        for text, level in (("太难了，换成第 3 档", 3), ("第 3 档就行", 3), ("第 3 档吧，谢谢", 3), ("5（灵之星流）", 5), ("灵之星流（第 5 档）", 5), ("第 5 档「灵之星流」", 5), ("一档吧", 1),
                            ("难度调低一点，调到第 2 档", 2), ("5 紊乱", 5), ("第一档。", 1), ("世界等级换到第 4 档好了", 4), ("调回 5 档", 5), ("大世界难度 5", 5), (5.0, 5)):
            self.assertEqual(level, t.level_of(text), text)


class ReadTests(unittest.TestCase):
    def test_from_the_world_and_back(self):
        game = Game()
        done = game.run(read())
        self.assertEqual((done.ok, done.value), (True, (5, (1, 2, 3, 4, 5))))
        self.assertEqual(game.place, "world")
        self.assertEqual((game.tier, game.keys), (5, ["m", "等级按钮", "第 3 档", "esc", "esc"]))       # 再往左看一眼，才知道还有第 1、2 档
        self.assertLess(game.at, 22)

    def test_every_kind_of_account(self):
        for tier in range(1, 8):
            for top in range(tier, 8):
                for low in {1, min(2, tier)}:
                    with self.subTest(tier=tier, top=top, low=low):
                        game = Game(tier, top, low)
                        done = game.run(read())
                        self.assertEqual((done.ok, done.value), (True, (tier, tuple(range(low, top + 1)))))
                        self.assertEqual((game.place, game.tier), ("world", tier))

    def test_only_the_current_one(self):
        game = Game()
        self.assertEqual(game.run(read(options=False)).value, (5, None))
        self.assertEqual(game.keys, ["m", "esc"])

    def test_read_but_stuck_on_the_map(self):
        # 读到了，大地图却关不掉：档位是真的，照样交回去，另外说清停在哪
        game = Game()
        act = game.act
        game.act = lambda move: game.sent.append((game.place, "esc")) if game.place == "map" and isinstance(move, t.Press) else act(move)
        done = game.run(read(options=False))
        self.assertEqual((done.ok, done.value, game.place), (True, (5, None), "map"))
        self.assertIn("大地图", done.message)
        self.assertEqual(game.keys, ["m", "esc", "esc", "esc"])

    def test_picked_up_halfway(self):
        # 上一次超时，群落循环会重新开始一件，这时画面可能停在大地图或面板上
        for place in ("map", "panel"):
            with self.subTest(place=place):
                game = Game(4, place=place)
                self.assertEqual(game.run(read()).value, (4, (1, 2, 3, 4, 5)))
                self.assertEqual(game.place, "world")

    def test_two_maps_are_never_mixed(self):
        # 开始时开着的是弗利斯的面板，按 Esc 一路关到大世界；人在新芽，再开出来的是新芽的地图。能选哪几档不能拿弗利斯的来凑
        for region in ("新芽山谷", ""):
            game = Game(3, top=3, low=2, place="panel", region="弗利斯城邦", esc_to_world=True)

            def go(place, blur=None, go=game.go, game=game):
                if place == "world":
                    game.soon(lambda: game.__dict__.update(region="新芽山谷", tier=5, top=5, low=1))
                go(place, blur)
            game.go = go
            with self.subTest(region=region):
                self.assertEqual(game.run(read(region)).value, (5, (1, 2, 3, 4, 5)))

    def test_a_boss_drawn_over_the_name_of_the_map(self):
        """12-23 实机：站在新芽山谷西边开大地图，首领的头像正好压在「新芽山谷」上，整屏认字时只剩「新芽山」，或者一个字也没有。以前开了关、关了开，读不出来。"""
        def covered(game, left):
            seen = game.look

            def look():
                view, frame = seen()
                return replace(view, words=tuple(replace(word, text=left) if word.text == "新芽山谷" else word for word in view.words)), frame
            game.look = look
            return game
        self.assertTrue(covered(Game(), "新芽山").run(read()).ok)
        self.assertFalse(covered(Game(), "怯影").run(read()).ok, "定位没说人在哪，就不能当成是这张")
        self.assertTrue(covered(Game(), "怯影").run(read(standing=True)).ok)
        self.assertTrue(covered(Game(), "怯影").run(switch(4, standing=True)).ok)
        other = Game()
        other.region = "弗利斯城邦"
        self.assertFalse(other.run(read(standing=True)).ok, "写得出是别的图的，照写着的算")
        for text, name in (("新芽山", "新芽山谷"), ("利斯城", "弗利斯城邦"), ("新芽", ""), ("怯影之翼", "")):
            self.assertEqual(name, t.region_in(text))
        for standing in (True, False):
            rows = []
            Game().run(read(standing=standing, log=rows.append))
            self.assertEqual({standing}, {row["standing"] for row in rows}, "定位当时说了没有，写进记录")

    def test_the_panel_of_a_waypoint_popping_up_on_its_own_map(self):
        """20261225_194221 收尾：点小球的时候冒出了传送点那一栏，整件停下，回到大世界从头再来。自己开的大地图上，按 Esc 收起来接着做，那一栏上的按钮一个都不点。"""
        def popping(game, when, stuck=False):
            act, left = game.act, [when]

            def pop(move):
                what = getattr(move, "what", None) or move.key
                if game.place == POPUP:
                    game.sent.append(("popup", what))
                    self.assertEqual("esc", what)
                    return None if stuck else game.go("map")
                if what == left[0]:
                    left[0] = None
                    game.sent.append((game.place, what))
                    return game.go(POPUP)
                return act(move)
            game.act = pop
            return game
        POPUP = look(*PANEL)
        for job, when, tier in ((read(), "第 3 档", 5), (switch(3), "等级按钮", 3), (switch(4), "启用该难度", 4), (switch(4), "esc", 4)):
            game = popping(Game(), when)
            done = game.run(job)
            with self.subTest(when):
                self.assertEqual((True, "", "world", tier), (done.ok, done.message, game.place, game.tier))
                self.assertEqual(1, sum(row[0] == "popup" for row in game.sent))
                self.assertLess(game.at, 45.)
        game = popping(Game(), "等级按钮", stuck=True)
        done = game.run(switch(3))
        self.assertEqual((False, 3, 5), (done.ok, sum(row[0] == "popup" for row in game.sent), game.tier), "收不起来也有个头")
        game = Game(place=POPUP)                                # 一开始就停在那里的，不是自己开的地图：不动
        self.assertEqual((False, []), (game.run(switch(3)).ok, game.sent))

    def test_an_account_without_the_button(self):
        """玩家（1.1.2）：「卡在看等级」。大地图左上角没有等级按钮的，以前停在大地图上不关，群落循环当成走错了画面，关掉、清零、从头再读。
        自己开的地图自己关，说清是没看到，不是图没认出来。"""
        game = Game(bare=True)
        done = game.run(read())
        self.assertEqual((False, None, "unseen", "world", ["m", "esc"]), (done.ok, done.value, done.note, game.place, game.keys))
        self.assertIn("没看到世界等级", done.message)
        self.assertLess(game.at, 20)
        game = Game(bare=True, place="map")                    # 地图是别人开着的，不替他关
        self.assertEqual((False, []), (game.run(read()).ok, game.sent))
        game = Game(bare=True)                                 # 关不掉的也有个头，两样都说
        act = game.act
        game.act = lambda move: game.sent.append((game.place, "esc")) if game.place == "map" else act(move)
        done = game.run(read())
        self.assertEqual((False, "unseen"), (done.ok, done.note))
        self.assertIn("大地图", done.message)
        self.assertLess(game.at, 60)

    def test_the_tier_read_before_the_words_went_away_still_counts(self):
        """先看清了是第 5 档，点了按钮以后那行字没了：现在是第几档照样报，不能说成这个号没有等级按钮。"""
        game = Game()
        act = game.act

        def gone(move):
            if getattr(move, "what", "") == "等级按钮":
                game.bare = True
                return None
            return act(move)
        game.act = gone
        done = game.run(read())
        self.assertEqual((True, (5, None), "", "world"), (done.ok, done.value, done.note, game.place))

    def test_a_map_whose_name_stays_covered_is_closed_too(self):
        game = Game(region="怯影")
        done = game.run(read())
        self.assertEqual((False, "", "world"), (done.ok, done.note, game.place), "认不出是哪张图的，不能说成没有按钮")
        self.assertIn("哪张图", done.message)

    def test_balls_that_cannot_be_read_only_cost_the_list(self):
        game = Game(blind=True)
        done = game.run(read())
        self.assertEqual((done.ok, done.value, game.place), (True, (5, None), "world"))

    def test_a_panel_that_does_not_open_only_costs_the_list(self):
        game = Game()
        job = read()
        real_go = game.go
        game.go = lambda place, blur=None: None if place == "panel" else real_go(place, blur)
        done = game.run(job)
        self.assertEqual((done.ok, done.value, game.keys.count("等级按钮")), (True, (5, None), 3))

    def test_a_numeral_without_a_real_sample(self):
        # 有一个数字怎么看都认不出：点到中间，看名字和状态就知道能不能选。从哪一档开始读，结果都一样，也不用干等
        for blind in STROKES:
            for start, top in ((1, 5), (4, 5), (5, 5), (5, 6), (2, 7), (4, 7), (6, 7), (7, 7)):
                with self.subTest(blind=blind, start=start, top=top), unreadable(blind):
                    game = Game(start, top)
                    done = game.run(read())
                    self.assertEqual((done.ok, done.value, done.message, game.place), (True, (start, tuple(range(1, top + 1))), "", "world"))
                    self.assertEqual(game.tier, start)
                    self.assertLess(game.at, 30)

    def test_what_stays_unknown_counts_as_locked(self):
        # 点到中间，下面那句「…后解锁」也没认出来（没有真图）：那一档当没解锁，别的照报
        with unreadable(t.LOCK), mock.patch.object(t, "STATES", t.STATES[:2]):
            game = Game(5, 5)
            done = game.run(read())
        self.assertEqual((done.ok, done.value, game.place), (True, (5, (1, 2, 3, 4, 5)), "world"))

    def test_refused_at_the_button(self):
        # 点等级按钮时弹出「战斗中无法切换地图难度」。一会儿就打完的，再点一次；一直不行，把读到的档位交回去，说明为什么没有单子
        for fights, value, said in ((1, (5, (1, 2, 3, 4, 5)), ""), (9, (5, None), "战斗中")):
            game, refused = Game(), []

            def refuse(move, act=game.act, game=game, refused=refused, fights=fights):
                if getattr(move, "what", "") != "等级按钮" or len(refused) >= fights:
                    return act(move)
                refused.append(1)
                game.sent.append((game.place, move.what))
                game.toast = "战斗中无法切换地图难度"
                game.soon(lambda: setattr(game, "toast", ""), 3.)
            game.act = refuse
            done = game.run(read())
            with self.subTest(fights=fights):
                self.assertEqual((done.ok, done.value, game.place), (True, value, "world"))
                self.assertLessEqual(game.keys.count("等级按钮"), 3)
                self.assertIn(said, done.message)
                self.assertEqual(bool(done.message), bool(said))

    def test_a_panel_that_cannot_be_read_is_simply_closed(self):
        # 只要退到大地图就能接着做的，别停在看不清的面板上
        done = Game(blind=True, place="panel").run(read(options=False))
        self.assertEqual((done.ok, done.value, done.message), (True, (5, None), ""))
        done = Game(blind=True, place="panel").run(read())
        self.assertEqual((done.ok, done.value), (True, (5, None)))
        self.assertIn("能选哪几档没看到", done.message)
        with mock.patch.object(t, "STATES", t.STATES[:2]):      # 别人把没解锁的一档留在中间，下面那句话又没认出来
            game = Game(place="panel")
            game.middle = 7
            self.assertTrue(game.run(switch(4)).ok)
            self.assertEqual(game.tier, 4)

    def test_what_was_read_is_not_lost_when_it_stops(self):
        # 读到了，后来停在认不出的画面、付费画面，或者用户接管：档位照样交回去，另外说清为什么停
        for screen, said in ((look(("看不懂的字", .5, .5)), "认不出"), (look(("商城", .06, .04), ("购买", .8, .9)), "付费"),
                             (replace(real("骑着"), user=True), "你正在用")):
            game = Game()
            game.go = lambda place, blur=None, go=game.go, game=game, screen=screen: go(screen if place == "panel" else place, blur)
            done = game.run(read())
            with self.subTest(said=said):
                self.assertEqual((done.ok, done.value, game.keys), (True, (5, None), ["m", "等级按钮"]))
                self.assertIn(said, done.message)

    def test_escape_may_close_the_map_too(self):
        # 在面板上按 Esc 没有实机样本：可能只关面板，也可能一路关到大世界，两种都要能走完
        game = Game(esc_to_world=True)
        self.assertEqual(game.run(read()).value, (5, (1, 2, 3, 4, 5)))
        self.assertEqual(game.keys[-1], "esc")

    def test_no_new_picture_means_nothing_changed(self):
        # 界面静止时截图接口没有新画面
        game, job, last = Game(), read(), [None]
        fresh = game.look

        def glance():
            words, frame = fresh()
            if words == last[0]:
                return None, None
            last[0] = words
            return words, frame
        game.look = glance
        self.assertEqual(game.run(job).value, (5, (1, 2, 3, 4, 5)))


class SwitchTests(unittest.TestCase):
    def test_one_step_and_two_steps(self):
        for start, target, picks in ((5, 4, ["第 4 档"]), (5, 3, ["第 3 档"]), (5, 2, ["第 3 档", "第 2 档"]), (5, 1, ["第 3 档", "第 1 档"]),
                                     (1, 5, ["第 3 档", "第 5 档"]), (2, 5, ["第 4 档", "第 5 档"])):
            with self.subTest(start=start, target=target):
                game = Game(start)
                done = game.run(switch(target))
                self.assertEqual((done.ok, done.value, game.tier, game.place), (True, target, target, "world"))
                self.assertEqual(game.keys, ["m", "等级按钮", *picks, "启用该难度", "esc"])
                self.assertLess(game.at, 30)

    def test_a_panel_somebody_else_opened(self):
        # 面板上不写是哪张图。不是自己点开的，先退回大地图核对图名，别把另一张图的档位切了
        game = Game(place="panel", region="弗利斯城邦")
        done = game.run(switch(4))
        self.assertEqual((done.ok, game.tier, game.keys), (False, 5, ["esc", "esc"]))
        self.assertIn("弗利斯城邦", done.message)
        done = Game(place="panel", region="弗利斯城邦").run(switch(6))
        self.assertEqual((done.ok, done.note), (False, ""), "那边锁着，不等于要的这张图锁着")
        self.assertIn("弗利斯城邦", done.message)
        game = Game(place="panel")
        self.assertTrue(game.run(switch(4)).ok)
        self.assertEqual(game.keys, ["esc", "等级按钮", "第 4 档", "启用该难度", "esc"])
        game = Game(place="panel")
        self.assertTrue(game.run(switch(4, "")).ok)             # 没说是哪张图，就在这块面板上接着做
        self.assertEqual(game.keys, ["第 4 档", "启用该难度", "esc"])

    def test_a_ball_that_cannot_be_read_does_not_stop_the_switch(self):
        # 切换靠中间的名字、下面的状态和固定的位置，有一个数字认不出也切得成
        for blind, start, target in ((1, 1, 5), (1, 5, 1), (6, 5, 6), (7, 5, 7), (6, 7, 3)):
            with self.subTest(blind=blind, target=target), unreadable(blind):
                game = Game(start, top=7)
                self.assertTrue(game.run(switch(target)).ok)
                self.assertLess(game.at, 30)

    def test_a_ball_that_comes_and_goes(self):
        # 星点来回飘过，同一个小球一眼看得清、一眼看不清：切换不受影响，读也不能没完没了地等
        real_ball, glance = t.ball, itertools.count()

        def flicker(frame, seat):
            got = real_ball(frame, seat)
            return None if seat == 1 and next(glance) % 2 else got
        with mock.patch.object(t, "ball", flicker):
            game = Game()
            self.assertTrue(game.run(switch(4)).ok)
            self.assertLess(game.at, 25)
            game = Game()
            self.assertEqual(game.run(read()).value[0], 5)
            self.assertLess(game.at, 60)

    def test_no_old_value_after_the_button_was_pressed(self):
        # 点了「启用该难度」、还没读回来就停下：不能把切之前的档位当成现在的
        game = Game()
        act = game.act

        def busy(move):
            act(move)
            if getattr(move, "what", "") == "启用该难度":
                game.later.append((game.at + 1.5, lambda: setattr(game, "place", replace(real("骑着"), user=True))))
        game.act = busy
        done = game.run(switch(4))
        self.assertEqual((done.ok, done.value, game.tier), (False, None, 4))

    def test_already_there(self):
        game = Game(4)
        self.assertEqual(game.run(switch(4)).value, 4)
        self.assertEqual(game.keys, ["m", "esc"])

    def test_every_pair(self):
        for start, target in itertools.permutations(range(1, 8), 2):
            game = Game(start, top=7)
            with self.subTest(start=start, target=target):
                self.assertTrue(game.run(switch(target)).ok)
                self.assertEqual((game.tier, game.keys.count("启用该难度")), (target, 1))

    def test_the_animation_is_over_before_it_is_read_back(self):
        game, stamps = Game(), []
        act = game.act
        game.act = lambda move: stamps.append((game.at, getattr(move, "what", None) or move.key)) or act(move)
        game.run(switch(4))
        when = dict((what, at) for at, what in stamps)
        self.assertGreaterEqual(when["esc"] - when["启用该难度"], t.FX_S)

    def test_escape_right_after_the_switch_is_not_heard(self):
        """实机两次都是：左上角读得出新的一档了，这时候按的 Esc 却不算。早点再按，不白等八秒；动画放得再久也关得掉。"""
        for numb, most in ((0., 9.), (7., 12.), (12., 17.)):
            game = Game(numb=numb)
            done = game.run(switch(4))
            with self.subTest(numb):
                self.assertEqual((True, "world", 4), (done.ok, game.place, game.tier))
                self.assertLess(game.at - game.changed, most)

    def test_waits_until_escape_is_heard(self):
        """12-24、25 的记录：换成以后 4.0 到 4.3 秒按的 Esc，16 回里 13 回没反应，各白等四五秒；4.4 秒以后按的 16 回全都关掉了。"""
        for step in (.3, .5, .6):
            game = Game(numb=4.4)
            with self.subTest(step):
                self.assertTrue(game.run(switch(4), step=step).ok)
                self.assertEqual(1, game.keys.count("esc"))
                self.assertLess(game.at - game.changed, 8.)

    def test_locked(self):
        for target in (6, 7):
            game = Game()
            done = game.run(switch(target))
            with self.subTest(target=target):
                self.assertEqual((done.ok, done.note, game.tier, game.place), (False, "locked", 5, "world"))
                self.assertNotIn("启用该难度", game.keys)
                self.assertIn("没解锁", done.message)

    def test_no_such_tier_on_this_map(self):
        game = Game(3, low=2)
        done = game.run(switch(1))
        self.assertEqual((done.ok, game.tier, game.place), (False, 3, "world"))
        self.assertIn("没有", done.message)

    def test_cooling(self):
        game = Game(cooling=True)
        done = game.run(switch(4))
        self.assertEqual((done.ok, done.note, game.tier, game.place), (False, "cooling", 5, "world"))
        self.assertEqual(game.keys.count("启用该难度"), 1)

    def test_what_is_read_back_decides(self):
        # 点了、也回到大地图了，可左上角写的还是原来那一档：不能算成功，最多点三次
        game = Game(stubborn=True)
        done = game.run(switch(4))
        self.assertEqual((done.ok, done.value, game.keys.count("启用该难度"), game.place), (False, 5, 3, "world"))
        self.assertIn("灵之星流", done.message)

    def test_a_button_that_does_nothing_is_not_left_open(self):
        """「战斗中不能换」那句提示一闪就过，没看到时只当按钮没反应。面板和地图自己关掉，别让他挨着打一层层关，话里也提一句。"""
        for dead in ("启用该难度", "等级按钮", "第 4 档"):
            game = Game()
            act = game.act
            game.act = lambda move: game.sent.append((game.place, move.what)) if getattr(move, "what", "") == dead else act(move)
            done = game.run(switch(4))
            with self.subTest(dead):
                self.assertEqual((False, 3, "world"), (done.ok, game.keys.count(dead), game.place))
                self.assertIn("3 次", done.message)
                self.assertIn("先脱战", done.message)

    def test_lost_input_is_sent_again_but_not_forever(self):
        game = Game(deaf=2)
        self.assertTrue(game.run(switch(4)).ok)
        self.assertEqual(game.keys[:3], ["m", "m", "m"])
        game = Game(deaf=99)
        done = game.run(switch(4))
        self.assertEqual((done.ok, game.keys), (False, ["m"] * 3))
        self.assertIn("3 次", done.message)

    def test_a_map_that_never_showed_is_told_apart(self):
        """大地图一眼都没见过、人还在大世界里的，可能是游戏一下按键都不理了，外面要再查。打开过的、停在别的页面的、没点头的不算。"""
        for job, more, want in ((switch(4), dict(deaf=99), True), (read(), dict(deaf=99), True), (switch(6), {}, False), (switch(4), dict(stubborn=True), False),
                                (t.SetTier(4, "新芽山谷", consent=False), {}, False)):
            with self.subTest(job=type(job).__name__, more=more):
                self.assertFalse(Game(**more).run(job).ok)
                self.assertIs(want, job.shut_out)

    def test_the_answer_is_still_told_when_it_gets_stuck(self):
        # 有了结论、却关不掉面板：没解锁、冷却这句话和停在哪，两样都要说
        for target, more, note, said in ((6, {}, "locked", "没解锁"), (4, {"cooling": True}, "cooling", "冷却")):
            game = Game(**more)
            act = game.act
            game.act = lambda move: game.sent.append((game.place, "esc")) if isinstance(move, t.Press) and move.key == "esc" else act(move)
            done = game.run(switch(target))
            with self.subTest(note=note):
                self.assertEqual((done.ok, done.note, game.place, game.keys.count("esc")), (False, note, "panel", 3))
                self.assertIn(said, done.message)
                self.assertIn("世界等级面板", done.message)

    def test_wrong_numbers_are_refused(self):
        for target in (0, 8, None, "V"):
            with self.assertRaises(ValueError):
                t.SetTier(target)


class StopTests(unittest.TestCase):
    """认不出、不该动的时候：一个键都不多发，说清停在哪。"""

    def test_screens_it_does_not_know(self):
        boxes = {"离开家园的框": "退出家园的确认框", "背包": "背包", "家园": "家园"}
        for name, said in boxes.items():
            for start in (1, 4, 8, 11, 14):
                game = Game(script={start: real(name)})
                done = game.run(switch(4))
                with self.subTest(name=name, start=start):
                    self.assertFalse(done.ok)
                    self.assertIn(said, done.message)
                    self.assertFalse([row for row in game.sent if not isinstance(row[0], str)], "停在那一屏以后什么都不发")

    SHOPS = (look(("商城", .06, .04), ("购买", .8, .9)), look(("微信支付", .5, .3), ("扫码", .5, .5)))

    def test_paid_and_taken_over_stop_at_once(self):
        """停手是马上的：头一眼起一下都不再按。付费画面要连着三眼都是才下结论，用户自己在用的一眼就算。"""
        for screen, said, more in (*((shop, "付费", 2) for shop in self.SHOPS), (replace(real("骑着"), user=True), "你正在用", 0)):
            for start in range(1, 20):
                game = Game(script={start: screen})
                sent = []
                act = game.act
                game.act = lambda move: (sent.append(game.looks), act(move))
                done = game.run(switch(4))
                with self.subTest(said=said, start=start):
                    self.assertFalse(done.ok)
                    self.assertIn(said, done.message)
                    self.assertEqual(game.looks, start + more)
                    self.assertTrue(all(when < start for when in sent))

    def test_one_or_two_wrong_glances_are_only_a_change_of_picture(self):
        """2026-12-22 实机：点了「启用该难度」约一秒，普通的大地图有一眼被认成付费画面，作业停了，其实已经换好了。
        每一眼都试着认错一两次：照样换成、照样回到大世界，认错的那几眼一下都不按。"""
        for shop in self.SHOPS:
            for many in (1, 2):
                for start in range(1, 24):
                    game, rows = Game(), []
                    seen, wrong = game.look, range(start, start + many)
                    game.look = lambda: (shop, BLANK) if (view := seen()) and game.looks in wrong else view
                    act = game.act

                    def press(move):
                        self.assertNotIn(game.looks, wrong, "认成付费画面的那一眼还在按")
                        act(move)
                    game.act = press
                    done = game.run(switch(4, log=rows.append))
                    with self.subTest(many=many, start=start):
                        self.assertEqual((True, 4, "world", ""), (done.ok, done.value, game.place, done.message))
                        if game.looks >= start:
                            self.assertEqual(1, sum(row["event"] == "paid" for row in rows))

    def test_the_words_taken_for_a_shop_are_logged(self):
        rows = []
        self.assertFalse(Game(script={5: self.SHOPS[0]}).run(switch(4, log=rows.append)).ok)
        self.assertEqual([[["商城", .06, .04], ["购买", .8, .9]]], [row["words"] for row in rows if row["event"] == "paid"])

    def test_a_refusal_on_some_other_screen(self):
        # 拒绝提示和没登记过的画面一起出现：照样好好停下，不能出错
        for name in ("背包", "离开家园的框"):
            for start in range(2, 9):
                game = Game(script={start: real(name, ("无法打开地图", .5, .12))})
                done = game.run(read())
                with self.subTest(name=name, start=start):
                    self.assertTrue(done.message)
                    self.assertFalse([row for row in game.sent if not isinstance(row[0], str)])

    def test_flickering_between_screens(self):
        game, flip = Game(), itertools.cycle((real("背包"), real("家园"), look(("看不懂的字", .5, .5))))
        game.look = lambda: (next(flip), BLANK)
        done = game.run(read())
        self.assertEqual((done.ok, game.sent), (False, []))
        self.assertTrue(done.message.endswith("。"))

    def test_unknown_waits_then_stops(self):
        game = Game(place="看不懂的字")
        done = game.run(read())
        self.assertEqual((done.ok, game.sent), (False, []))
        self.assertIn("认不出", done.message)
        self.assertGreaterEqual(game.at, n.UNKNOWN_S)

    def test_no_picture_at_all(self):
        game = Game()
        game.look = lambda: (None, None)
        done = game.run(read())
        self.assertEqual((done.ok, done.message, game.sent), (False, n.NO_PICTURE, []))

    def test_the_wrong_map(self):
        # 两张图各调各的，大地图开着的是另一张时不能动手
        game = Game(region="弗利斯城邦")
        done = game.run(switch(4))
        self.assertEqual((done.ok, game.keys, game.tier, game.place), (False, ["m", "esc"], 5, "world"))        # 地图是它自己打开的，自己关掉再说
        self.assertEqual("大地图上是「弗利斯城邦」，不是「新芽山谷」。请先去「新芽山谷」，再点继续。", done.message)
        for start in range(1, 9):                                                      # 图名认岔一眼的不算：两张图的名字不像，可弹出来的提示盖住过
            game = Game()
            seen = game.look
            game.look = lambda: (replace(view := seen()[0], words=tuple(replace(word, text="弗利斯城邦") if word.text == "新芽山谷" and game.looks == start else word
                                                                         for word in view.words)), BLANK) if game.place == "map" else seen()
            self.assertTrue(game.run(switch(4)).ok, start)
        self.assertTrue(Game(region="弗利斯城邦").run(switch(4, "fls")).ok)                 # 群落循环里用的是编号
        self.assertTrue(Game(region="弗利斯城邦").run(switch(4, "")).ok)                    # 没说是哪张图就不核对

    def test_the_user_is_told_something_that_helps(self):
        # 人就在大世界，别叫他「回到大世界」；图不对，关掉地图再来还是不对
        done = Game(deaf=99).run(switch(4))
        self.assertIn("请在游戏的 设置 → 按键 里看看「地图」是不是 M", done.message)          # 叫他自己打开地图没有用：作业会先关掉它再打开，又是没反应
        self.assertNotIn("回到大世界", done.message)
        self.assertIn("是不是 J", Game(deaf=99).run(switch(4, keys={"map": "j"})).message)
        done = Game(region="弗利斯城邦").run(switch(4))
        self.assertIn("请先去「新芽山谷」", done.message)
        self.assertNotIn("回到大世界", done.message)
        game = Game()
        game.act = lambda move: setattr(game, "toast", "当前区域无法打开地图")
        done = game.run(switch(4))
        self.assertIn("打不开地图", done.message)
        self.assertNotIn("请自己打开", done.message)

    def test_in_a_fight_the_map_opens_all_the_same(self):
        """正在打的时候也打得开地图，只是不让换。认成战斗画面就停下的话，后面那一步「先飞开再试」永远轮不到。"""
        game = self.fighting(world(*FIGHT))
        done = game.run(job := switch(4))
        self.assertEqual((False, True, t.CHASED, "world"), (done.ok, job.chased, done.message, game.place))

    def fighting(self, fight):
        """人在大世界时画面是 fight 这一张，点「启用该难度」就说战斗中不能换。"""
        game = Game()
        seen, act = game.look, game.act
        game.look = lambda: (fight, BLANK) if (view := seen()) and game.place == "world" and not game.later and game.at >= game.cloudy else view
        game.act = lambda move: setattr(game, "toast", "战斗中无法切换地图难度") if getattr(move, "what", "") == "启用该难度" else act(move)
        return game

    def test_in_a_fight_only_changing_is_tried(self):
        """打首领时一定换不成，也飞不开，别站在它面前翻地图。只是看等级的，打着的时候只看得到一半（能选哪几档看不到），也先停下说一声：
        打群落照着这一半去打，会一直在原来的高档刷。"""
        for job, fight, said in ((switch(4), world(*FIGHT, signs=frozenset(("首领血条",))), "首领的领地"), (read(), world(*FIGHT), "脱战后再点继续"),
                                 (read(), world(*FIGHT, signs=frozenset(("首领血条",))), "首领的领地")):
            game = self.fighting(fight)
            done = game.run(job)
            self.assertEqual((False, []), (done.ok, game.sent))
            self.assertIn(said, done.message)

    def test_a_world_that_comes_and_goes(self):
        game, flip = Game(), itertools.cycle((look(("看不懂的字", .5, .5)), real("骑着")))
        game.look = lambda: (next(flip), BLANK)
        done = game.run(switch(4))
        self.assertEqual((done.ok, game.sent), (False, []))
        self.assertNotIn("回到大世界，", done.message)

    def test_foreign_clients_are_left_alone(self):
        # 外服的按钮没核实过，导航和护栏都不点，这里也不点
        for lang in ("zh-TW", "ja"):
            for job in (switch(4), read()):
                game = Game()
                seen = game.look
                game.look = lambda: (replace((view := seen())[0], lang=lang), view[1])
                done = game.run(job)
                self.assertEqual((done.ok, game.sent), (False, []))
                self.assertIn("外服", done.message)

    def test_the_traditional_client_when_it_is_allowed(self):
        """反复打奇波给了繁中服才做，从头走得通：读、换、调回来。「目前地圖等級」是那边可能的写法，也认。日服给了繁中服也不做。"""
        for current in ("當前地圖等級", "目前地圖等級"):
            for start, job, done in ((5, read(langs=("zh-CN", "zh-TW")), (True, (5, (1, 2, 3, 4, 5)))), (5, switch(1, langs=("zh-CN", "zh-TW")), (True, 1)),
                                     (1, switch(5, langs=("zh-CN", "zh-TW")), (True, 5))):
                game = abroad(Game(start), current=current)
                with self.subTest(current=current, start=start, job=type(job).__name__):
                    got = game.run(job)
                    self.assertEqual(done, (got.ok, got.value), got.message)
                    self.assertEqual("world", game.place)
                    self.assertTrue(game.sent)
        for job in (switch(4, langs=("zh-CN", "zh-TW")), read(langs=("zh-CN", "zh-TW"))):
            game = abroad(Game(), "ja")
            done = game.run(job)
            self.assertEqual((False, []), (done.ok, game.sent))

    def test_a_map_without_a_tier(self):
        game = Game(place="map")
        words = look(*ON_MAP, ("新芽山谷", .499, .049))
        game.look = lambda: (words, BLANK)
        done = game.run(read())
        self.assertEqual((done.ok, game.sent), (False, []))
        self.assertIn("大地图", done.message)

    def test_a_map_without_a_name(self):
        # 档位读得出、顶上的图名读不出：不能当成是对的那张图，也不能说成档位读不出
        words = look(*ON_MAP, ("灵之星流", .081, .153))
        game = Game(place="map")
        game.look = lambda: (words, BLANK)
        done = game.run(read())
        self.assertEqual((done.ok, done.value, game.sent), (False, None, []))
        self.assertIn("哪张图", done.message)
        halves = look(*ON_MAP, ("新芽", .482, .049), ("山谷", .517, .049), ("灵之星流", .081, .153))      # 图名被拆成两个框，合起来认
        game.look = lambda: (halves, BLANK)
        self.assertEqual(game.run(read(options=False)).value, (5, None))

    def test_the_game_says_no(self):
        game = Game(tier=5)
        job, act = switch(4), game.act

        def refuse(move):
            if getattr(move, "what", "") == "启用该难度":
                game.sent.append((game.place, move.what))
                game.toast = "战斗中无法切换地图难度"
            else:
                act(move)
        game.act = refuse
        done = game.run(job)
        self.assertEqual((done.ok, game.tier, game.keys.count("启用该难度")), (False, 5, 1))
        self.assertIn("战斗中", done.message)
        self.assertEqual((True, "world", ["esc", "esc"]), (job.chased, game.place, game.keys[-2:]))         # 面板和地图自己关掉，不留给用户
        self.assertIn("先脱战再换", done.message)
        self.assertNotIn("Esc", done.message)

    def test_any_other_refusal_also_closes_what_it_opened(self):
        for toast, said, where in (("变身状态下不可切换星脉活跃等级", "变身", "启用该难度"), ("战斗中无法切换地图难度", "先脱战再换", "等级按钮")):
            game, job = Game(tier=5), switch(4)
            act = game.act

            def refuse(move):
                if getattr(move, "what", "") == where:
                    game.sent.append((game.place, move.what))
                    game.toast = toast
                else:
                    act(move)
            game.act = refuse
            done = game.run(job)
            with self.subTest(toast):
                self.assertEqual((False, "world", 1), (done.ok, game.place, game.keys.count(where)))
                self.assertIn(said, done.message)

    def test_an_old_toast_is_not_an_answer(self):
        game = Game(toast="难度切换冷却中")
        self.assertTrue(game.run(switch(4)).ok)

    def test_no_consent_means_no_input(self):
        for job in (t.ReadTier("新芽山谷"), t.SetTier(4, "新芽山谷")):
            game = Game()
            done = game.run(job)
            self.assertEqual((done.ok, game.sent), (False, []))
            self.assertIn("封号风险", done.message)

    def test_messages_reach_the_user_unchanged(self):
        from src.kibo.plain_words import plain
        games = [Game(deaf=99), Game(place="看不懂的字"), Game(region="弗利斯城邦"), Game(stubborn=True), Game(top=5, cooling=True), Game(place=real("背包")),
                 Game(place=real("离开家园的框"))]
        for target, game in zip((4, 4, 4, 4, 4, 4, 4), games):
            message = game.run(switch(target)).message
            with self.subTest(message=message):
                self.assertEqual(plain(message), message)
                self.assertTrue(message.endswith("。"))
                self.assertNotIn("。。", message)
                self.assertLess(len(message), 110)
        self.assertTrue(Game().run(switch(7)).message.endswith("。"))

    def test_a_finished_job_stays_finished(self):
        game, job = Game(4), switch(4)
        done = game.run(job)
        self.assertIs(job.step(*game.look(), game.at + 100), done)

    def test_every_send_is_logged(self):
        rows = []
        game = Game()
        game.run(switch(4, log=rows.append))
        self.assertEqual([row["step"] for row in rows], ["按 M 打开大地图", "点等级按钮", "点第 4 档", "点「启用该难度」", "关掉大地图"])
        job, game, doing = switch(4), Game(), []
        act = game.act
        game.act = lambda move: (doing.append(job.doing), act(move))
        game.run(job)
        self.assertEqual([row["step"] for row in rows], doing)                 # 每一步在做什么，界面照着说、照着存图
        self.assertTrue(all(row["ok"] and row["seconds"] > 0 and not row["said"] for row in rows))
        rows = []
        Game(cooling=True).run(switch(4, log=rows.append))
        self.assertEqual([(row["step"], row["ok"]) for row in rows if row["said"]], [("点「启用该难度」", False)])


class PortTests(unittest.TestCase):
    """接到群落循环上：read_tier、set_tier 两件事交给这里，别的照旧用模拟端口。"""
    PATIENT = {"read_tier": (60., 2), "set_tier": (60., 3)}       # 建议的限时。现在的 25 秒、40 秒看得慢时不够

    def world(self, plan, game, **more):
        from tests.test_hunt_loop import World
        from src.kibo.hunt_loop import Result

        class Wired(World):
            job = tierjob = None

            def look(self):
                """正在读档、调档时，大地图、面板、滑动和加载都是自己打开的，要报 page。报成 other 的话，流程会当成被打断。"""
                view = super().look()
                if self.tierjob is None:
                    return view
                scene = recognise(game.look()[0]).scene
                ours = scene in ("map", "difficulty", "unknown", "loading")
                return replace(view, scene="world" if scene in s.WORLD else "page" if ours else "other")

            def start(self, name, **args):
                if name not in ("read_tier", "set_tier"):
                    self.tierjob = None
                    return super().start(name, **args)
                self.log.append((name, *args.values()))
                self.job, self.tierjob = None, (switch(args["tier"], plan.region) if name == "set_tier" else read(plan.region))

            def poll(self):
                if self.tierjob is None:
                    return super().poll()
                game.at = max(game.at, self.t)
                move = self.tierjob.step(*game.look(), game.at)
                if isinstance(move, (t.Press, t.Tap)):
                    game.act(move)
                self.tier = game.tier
                return Result(move.ok, move.value, move.note or move.message) if isinstance(move, t.Done) else None         # 和 HuntPort._drive 一样包一层
        return Wired(plan, **more)

    def test_the_loop_reads_lowers_and_restores(self):
        from tests.test_hunt_loop import OK, drive, make_plan
        plan, game = make_plan(), Game(5)
        world = self.world(plan, game, tier=5)
        loop = hunt_loop.HuntLoop(plan, world, hunt_loop.Rules(**OK))
        drive(loop, world, until=lambda: world.killed >= 2)
        self.assertEqual((game.tier, game.place, loop.tier, loop.low), (1, "world", 1, 1))
        self.assertEqual([row for row in world.log if row[0] in ("read_tier", "set_tier")], [("read_tier",), ("set_tier", 1)])       # 都是一次做成
        loop.stop()
        drive(loop, world)
        self.assertEqual((loop.phase, game.tier, game.place), ("done", 5, "world"))

    def test_with_more_time_nothing_is_read_twice(self):
        # 面板打不开，或者两秒才看得完一眼：限时放到 60 秒，一次就能交回来。能选哪几档没看到的，流程自己再读两次（hunt_loop.Limits.halves）：旁边有奇波在打的时候面板点不开，跑开了就行
        from tests.test_hunt_loop import OK, drive, make_plan
        for slow, shut in ((1., True), (2., False)):
            plan, game = make_plan(), Game(5)
            go = game.go
            game.go = lambda place, blur=None, go=go, shut=shut: None if shut and place == "panel" else go(place, blur)
            world = self.world(plan, game, tier=5)
            with self.subTest(slow=slow, shut=shut), mock.patch.dict(hunt_loop.JOBS, self.PATIENT):
                loop = hunt_loop.HuntLoop(plan, world, hunt_loop.Rules(**OK), limits=replace(hunt_loop.Limits(), beat_go=slow))
                drive(loop, world, until=lambda: loop.phase != "read" and loop.tier)
                self.assertEqual((loop.tier, [row for row in world.log if row[0] == "read_tier"]), (5, [("read_tier",)] * (3 if shut else 1)))


if __name__ == "__main__":
    unittest.main()
