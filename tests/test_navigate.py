"""统一导航：假画面序列上走回大世界、处理打断。全程假时钟、假输入，不连接游戏。

假游戏只认登记过的动作：在哪一屏按了没登记的键、点了没登记的字，测试当场失败。
没核实过的边都写在 ASSUMED 里，表示「假设它们和我们想的一样」，不代表实机就是这样。
"""
import itertools
import unittest
from dataclasses import replace
from datetime import datetime, timedelta

from src.kibo.channel import navigate as n
from src.kibo.channel import scenes as s
from src.kibo.channel.pages import Look, Word, find, recognise
from tests.test_pages import FIGHT, FLY, MAP, PANEL, WALK, look, real, world



def odd(name):
    """没见过的整页。字多，散在各处；字少的会当成剧情，一下都不按（test_lost）。"""
    return look(*[(f"看不懂的字{name}{k}", .2 + .15 * (k % 4), .2 + .12 * (k // 4)) for k in range(8)])


BOX = (("确认", .60, .68), ("取消", .40, .68))
SCREENS = {
    "world_walk": world(*WALK), "world_ride": world(*FLY, mounted=True), "map": look(*MAP), "teleport": look(*PANEL),
    "home": look(("家园中枢", .93, .70), ("离开家园", .93, .74)), "home_build": look(("取消布置", .9, .6), ("收入仓库", .9, .64)),
    "home_exit": look(("是否要离开家园？", .5, .45), *BOX), "home_enter": look(("是否要进入家园？", .5, .45), *BOX),
    "menu": real("主菜单"), "bag": real("背包"), "hero": real("角色"), "team": real("编队"), "kibo_house": real("奇波小屋"),
    "dialogue": look(signs=frozenset(("对话",))), "cutscene": look(signs=frozenset(("过场",))),
    "battle_settle": look(("BATTLECLEAR", .87, .15), ("点击空白处关闭", .5, .9)), "reward": look(("获得", .5, .32), ("90", .41, .57), ("点击下方空白处关闭", .5, .746)),
    "monthly_card": look(("飞信订约·余吟", .5, .3), ("点击任意处领取今日订阅配送(29)", .5, .9)),
    "loading": look(("加载中", .9, .95)), "unknown": odd("一"), "unknown2": odd("二"), "unknown3": odd("三"), "unknown4": odd("四"),
    "paid": look(("商城", .06, .04), ("购买", .8, .9)),
    "pay_now": look(("微信支付", .5, .3), ("扫码", .5, .5)), "login": look(("请输入密码", .5, .5)), "update": look(("需要更新", .5, .4), ("确定", .5, .6)),
    "popup": look(("是否确认整理", .5, .45), *BOX), "dungeon": look(("退出副本", .1, .1)), "offline": look(window=""),
    "defeated": look(("BATTLEFAILED", .5, .37), ("复活", .5, .70)), "battle": world(*FIGHT), "boss_battle": world(*FIGHT, signs=frozenset(("首领血条",))),
    "territory": world(*FLY, ("已进入菜鸡的领地", .5, .14), mounted=True), "title": look(("开始旅程", .5, .82), ("AppVer", .06, .05), ("适龄提示", .05, .94)),
    "other_page": look(("任务", .06, .04)), "blank": look(), "launcher": look(("启动游戏", .5, .9), window="launcher"),
    # 下面这些是 2026-12-22 实机真图上的字，见 test_pages.REAL
    "difficulty": real("等级面板·现在"), "difficulty_other": real("等级面板·另一档"), "world_map": real("世界地图"),
    "map_filter": real("大地图·筛选"),
    "home_hub": real("家园中枢"), "home_manage": real("劳作管理"), "home_building": real("建筑管理"), "home_detail": real("一座建筑"),
    "kibo_filter": real("奇波小屋·筛选"), "kibo_release": real("奇波小屋·放生"), "kibo_basic": real("奇波小屋", ("体型:", .684, .703)),
    "real_home": real("家园"), "real_home_early": real("刚到家园"), "real_out": real("离开家园的框"), "real_in": real("进家园的框"),
    "capture": real("星结界面"), "capture_ride": real("星结界面·骑着"), "kibo_new": real("奇波介绍页"), "kibo_new_early": real("奇波介绍页·刚出来"),
    "real_loading": real("加载·回大世界"), "real_loading_home": real("加载·去家园"), "real_loading_early": real("加载·还没有字"), "real_ride": real("骑着"),
}
# 没核实过的边，测试里假设它们成立。每一条缺什么截图写在 scenes.py
ASSUMED = frozenset(("dialogue>world_walk/对话确认", "battle_settle>world_walk/空白处关闭", "reward>world_walk/空白处关闭",
                     "monthly_card>reward/任意处领取今日订阅", "defeated>loading/复活", "offline>launcher/重开游戏", "battle>world_walk/跑开脱战"))
# 都核实过、或者只用到 Esc 和「取消」的起点，不用负责人放行也走得回去
PLAIN = ("home", "home_build", "home_hub", "home_manage", "home_building", "home_detail", "home_enter", "home_exit", "menu", "bag", "hero", "team",
         "kibo_house", "kibo_filter", "kibo_release", "map", "map_filter", "world_map", "difficulty", "difficulty_other", "world_walk",
         "capture", "capture_ride", "kibo_new")
STARTS = (*PLAIN, "dialogue", "battle_settle", "reward")
MOVES = {("home", "h"): "home_exit", ("home_exit", "确认"): ("loading", 3., "world_walk"), ("home_build", "esc"): "home", ("map", "esc"): "world_walk",
         ("menu", "esc"): "world_walk", ("bag", "esc"): "world_walk", ("hero", "esc"): "world_walk", ("team", "esc"): "world_walk",
         ("kibo_house", "esc"): "world_walk", ("other_page", "esc"): "menu", ("battle_settle", "空白处关闭"): "world_walk",
         ("reward", "空白处关闭"): "world_walk", ("monthly_card", "任意处领取今日订阅"): "reward", ("world_walk", "t"): "world_ride",
         ("defeated", "复活"): ("loading", 3., "world_walk"), ("teleport", "esc"): "map", ("teleport", "传送"): ("loading", 5., "world_walk"),
         ("boss_battle", "retreat"): "world_walk", ("battle", "retreat"): "world_walk", ("offline", "restart"): ("loading", 5., "world_walk"),
         ("paid", "esc"): "world_walk", ("home_enter", "取消"): "world_walk", ("world_map", "esc"): "map", ("map_filter", "esc"): "map",
         ("difficulty", "esc"): "map",
         ("difficulty_other", "esc"): "map", ("home_hub", "esc"): "home", ("home_manage", "esc"): "home_hub", ("home_building", "esc"): "home_hub",
         ("home_detail", "esc"): "home_building", ("kibo_filter", "esc"): "world_walk", ("kibo_release", "esc"): "kibo_house",
         ("capture", "g"): "world_walk", ("capture_ride", "g"): "world_ride", ("kibo_new", "空白区域关闭"): "world_walk"}


class Game:
    """假游戏。moves：(哪一屏, 按键或按钮上的字或流程名) → 变成哪一屏，或者 (先变成, 过几秒, 再变成)，或者 [(变成, 几秒后), …]。"""

    def __init__(self, scene, moves=None, **more):
        self.scene, self.moves, self.at, self.sent, self.log, self.shots, self.released = scene, {**MOVES, **(moves or {})}, 0., [], [], [], 0
        self.later, self.looks, self.talks, self.script, self.lag = [], 0, 0, {}, .7
        self.day = datetime(2026, 12, 22, 12, 0)
        self.__dict__.update(more)

    def goto(self, scene, after=0.):
        self.later.append((self.at + after, scene))

    def look(self):
        self.looks += 1
        if (hook := self.script.get(self.looks)) is not None:
            hook()
        for when, scene in sorted(self.later):
            if when <= self.at:
                self.scene = scene
        self.later = [(when, scene) for when, scene in self.later if when > self.at]
        return SCREENS[self.scene] if isinstance(self.scene, str) else self.scene

    def act(self, what):
        self.sent.append((self.scene, what))
        if (self.scene, what) == ("dialogue", "f"):         # 一句一句按，按够五下才说完
            self.talks += 1
            if self.talks >= 5:
                self.goto("world_walk", self.lag)
            return True
        if (self.scene, what) not in self.moves:
            raise AssertionError(f"在「{self.scene}」发了没登记的「{what}」")
        target = self.moves[self.scene, what]
        if target is None:                                  # 按了没反应
            return True
        if isinstance(target, list):
            for then, after in target:
                self.goto(then, after)
            return True
        first, wait, then = target if isinstance(target, tuple) else (target, None, None)
        self.goto(first, self.lag)
        if then:
            self.goto(then, self.lag + wait)
        return True

    def sleep(self, seconds):
        assert seconds > 0
        self.at += seconds
        assert self.at < 5000, "模拟流程停不下来"

    def nav(self, trust=ASSUMED, gates=("launch", "talk", "daily"), consent=True, **options):
        def release():
            self.released += 1
        tools = n.Tools(look=self.look, key=lambda key, hold: self.act(key), spot=lambda x, y, word: self.act(word), job=self.act, release=release,
                        now=lambda: self.at, sleep=self.sleep, log=self.log.append, keep=lambda name: self.shots.append(name) or f"{name}.jpg",
                        beijing=lambda: self.day + timedelta(seconds=self.at))
        return n.Navigator(tools, n.Options(consent=consent, gates=frozenset(gates), trust=frozenset(trust), **options))

    @property
    def keys(self):
        return [what for _, what in self.sent]


class TwelveStartsTests(unittest.TestCase):
    def test_every_start_ends_up_riding_in_the_world(self):
        for start in STARTS:
            with self.subTest(start=start):
                game = Game(start)
                result = game.nav().ensure("world_ride")
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.scene, game.scene), ("world_ride", "world_ride"))
                self.assertLess(game.at, 60)

    def test_every_step_is_logged_with_its_evidence(self):
        for start in STARTS:
            game = Game(start)
            game.nav().ensure("world_ride")
            steps = [row for row in game.log if row["event"] == "edge"]
            with self.subTest(start=start):
                self.assertTrue(steps)
                self.assertTrue(steps[-1]["ok"])
                for row in steps:
                    self.assertIn(row["to"], s.SCENES)
                    self.assertEqual(bool(row["words"]), row["ok"], "不许按完就算：到了要有依据，没等到要记成没到")

    def test_already_there_sends_nothing(self):
        game = Game("world_ride")
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertTrue(game.nav().ensure("world").ok)
        self.assertEqual((game.sent, game.released), ([], 0))

    def test_home_from_the_very_beginning(self):
        # 主人的原话：「一进入到游戏发现在家园该怎么操作」
        game = Game("home")
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [("home", "h"), ("home_exit", "确认"), ("world_walk", "t")])


class RealHomeTests(unittest.TestCase):
    """家园和大世界之间，照 2026-12-22 实机真图的先后回放：文字、位置、隔几秒都是那天的。什么都没放行也要走得通。"""
    OUT = {("real_home", "h"): "real_out", ("real_home_early", "h"): "real_out",
           ("real_out", "确认"): [("real_loading_early", 2.), ("real_loading", 7.), ("blank", 27.), ("real_ride", 30.)]}
    IN = {("real_ride", "h"): "real_in",
          ("real_in", "确认"): [("real_loading_early", 2.), ("real_loading_home", 13.), ("real_home_early", 34.), ("real_home", 44.)]}

    def test_home_to_the_world(self):
        for start in ("real_home", "real_home_early"):
            with self.subTest(start=start):
                game = Game(start, self.OUT)
                result = game.nav(trust=()).ensure("world")
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.scene, game.keys), ("world_ride", ["h", "确认"]))                 # 还骑着坐骑，回到原地
                self.assertEqual(result.walked, ("home>home_exit/进出家园", "home_exit>loading/确认", "loading>world_walk/等"))
                steps = [row for row in game.log if row["event"] == "edge"]
                self.assertTrue(all(row["ok"] and row["words"] for row in steps))
                self.assertLess(game.at, 45)

    def test_the_world_to_home(self):
        game = Game("real_ride", self.IN)
        result = game.nav(trust=()).ensure("home")
        self.assertTrue(result.ok, result.message)
        self.assertEqual((game.keys, game.scene), (["h", "确认"], "real_home_early"))                       # 右侧提示还没出来也认得到了

    def test_loading_again_after_loading(self):
        # 「一进入到游戏发现在家园」：进游戏加载一次，离开家园又加载一次。第二次照样要等，不能说「刚处理过」就停在家园
        game = Game("real_loading", self.OUT)
        game.goto("real_home_early", 12.)
        result = game.nav(trust=()).ensure("world")
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.scene, game.keys), ("world_ride", ["h", "确认"]))

    def test_one_wrong_glance_while_loading(self):
        # 加载途中有一眼被认成付费画面：再看一眼不是，就接着等。只有等过了头才算用掉一次
        game = Game("loading")
        game.goto("world_walk", 20.)
        game.script = {6: lambda: setattr(game, "scene", "paid"), 7: lambda: setattr(game, "scene", "loading")}
        result = game.nav(trust=()).ensure("world")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(game.keys, [])

    def test_from_the_launcher_through_home(self):
        game = Game("launcher", {**self.OUT, ("launcher", "启动游戏"): [("loading", 2.), ("title", 60.)],
                                 ("title", "开始旅程"): [("real_loading_early", 2.), ("real_loading", 7.), ("real_home_early", 40.)]})
        result = game.nav(trust=()).ensure("world")
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.scene, game.keys), ("world_ride", ["启动游戏", "开始旅程", "h", "确认"]))

    def test_a_loading_picture_without_any_text(self):
        # 外面没接浅色纸底那项检查时，刚出来的加载画面什么都认不出。只能等，不能去按 Esc
        blind = {**self.OUT, ("real_out", "确认"): [("blank", 2.), ("real_loading", 14.), ("blank", 27.), ("real_ride", 30.)]}
        game = Game("real_home", blind)
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual(game.keys, ["h", "确认"])

    def test_the_box_for_going_in_is_cancelled(self):
        game = Game("real_in", {("real_in", "取消"): "real_ride", **self.IN})
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual(game.keys, ["取消"])

    def test_going_home_and_cancelling(self):
        game = Game("real_out", {("real_out", "取消"): "real_home"})
        self.assertTrue(game.nav(trust=()).do("home_exit>home/取消").ok)
        self.assertEqual(game.keys, ["取消"])


class DefaultCautionTests(unittest.TestCase):
    """什么都没放行时：只走核实过的边、Esc、「取消」和等待。"""

    def test_closing_a_page_is_not_a_way_to_get_off(self):
        # 从大世界打开的页面，关掉以后还是原来那样，骑着的还骑着。不会自己下坐骑时就直说，别把大地图开开关关
        for goal, said in (("team", "编队"), ("world_walk", "从坐骑上下来")):
            game = Game("world_ride")
            nav = game.nav(trust=())
            nav.tools = replace(nav.tools, job=None)
            result = nav.ensure(goal)
            with self.subTest(goal=goal):
                self.assertEqual((result.ok, game.keys), (False, []))
                self.assertIn(said, result.message)

    def test_out_of_the_capture_screen(self):
        """星结界面按 G 退出来，正打着也一样。头一次抓到的介绍页，等「点击空白区域关闭」出来了，点左边没有字的地方。"""
        for start, moves, need, sent in (
                ("capture", {}, "world", ["g"]), ("capture_ride", {}, "world", ["g"]), ("capture", {("capture", "g"): "battle"}, (*s.WORLD, "battle"), ["g"]),
                ("kibo_new", {}, "world", ["空白区域关闭"]), ("kibo_new", {("kibo_new", "空白区域关闭"): "capture"}, "world", ["空白区域关闭", "g"])):
            game = Game(start, moves)
            with self.subTest(start, moves=moves):
                self.assertTrue(game.nav(trust=()).ensure(need).ok)
                self.assertEqual(sent, game.keys)
                self.assertLess(game.at, 6. * len(sent), "到了哪都认得，不用干等到时限")
        game = Game("kibo_new_early")
        game.goto("kibo_new", 3.)
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual([("kibo_new", "空白区域关闭")], game.sent)

    def test_only_steps_that_were_really_pressed(self):
        # 骑着时按 P 没有记录，在主菜单里按过：就先开主菜单
        game = Game("world_ride", {("world_ride", "esc"): "menu", ("menu", "p"): "kibo_house"})
        self.assertTrue(game.nav(trust=()).ensure("kibo_house").ok)
        self.assertEqual(game.keys, ["esc", "p"])

    def test_the_map_that_opens_must_be_the_one_asked_for(self):
        # 假游戏里点哪个都开出弗利斯城邦那张。只看到「大地图」不算到了，图名要对
        moves = {("world_map", name): "map" for name in s.REGIONS}
        self.assertTrue(Game("world_map", moves).nav(trust=()).do("world_map>map/弗利斯城邦").ok)
        self.assertFalse(Game("world_map", moves).nav(trust=()).do("world_map>map/新芽山谷").ok)
        game = Game("world_map", moves)
        self.assertFalse(game.nav(trust=()).do("world_map>map/夏露露村").ok)
        self.assertEqual(game.keys, [], "没点过的不点")

    def test_unverified_steps_are_not_taken(self):
        for start in ("dialogue", "reward", "defeated", "offline"):
            with self.subTest(start=start):
                game = Game(start)
                result = game.nav(trust=()).ensure("world_ride")
                self.assertFalse(result.ok)
                self.assertEqual(game.sent, [])
                self.assertIn(s.SCENES[start].head, result.message)
                self.assertIn(s.SCENES[start].ask, result.message)

    def test_escape_and_waiting_are_always_allowed(self):
        for start in (*PLAIN, "other_page", "teleport"):
            with self.subTest(start=start):
                self.assertTrue(Game(start).nav(trust=()).ensure("world_ride").ok)
        game = Game("loading")
        game.goto("world_walk", 40)
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual(game.sent, [])

    def test_the_startup_flow_can_pass_its_own_list(self):
        self.assertFalse(Game("reward").nav(trust=()).ensure("world").ok)
        self.assertTrue(Game("reward").nav(trust=s.IN_USE).ensure("world").ok)

    def test_no_consent_means_no_input_at_all(self):
        for start in STARTS:
            game = Game(start)
            result = game.nav(consent=False).ensure("world_ride")
            with self.subTest(start=start):
                self.assertFalse(result.ok)
                self.assertEqual(game.sent, [])
        self.assertIn("封号风险", result.message)

    def test_foreign_clients_only_get_keys(self):
        # 外服的按钮文字没有样本：键照样能按，按钮不点
        title = replace(SCREENS["title"], lang="ja")
        game = Game("title", script={i: lambda: setattr(game, "scene", title) for i in range(1, 9)})
        self.assertFalse(game.nav(trust=()).ensure("world").ok)
        self.assertEqual(game.sent, [])

    def test_waits_until_the_server_is_known(self):
        # 还没认出是哪个服：接着看，认出是国服再点，不会早早停下
        blank = replace(SCREENS["title"], lang="")
        game = Game("title", {("title", "开始旅程"): ("loading", 5., "world_walk")}, script={i: lambda i=i: setattr(game, "scene", blank if i < 8 else "title") for i in range(1, 9)})
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual([("title", "开始旅程")], game.sent)
        self.assertGreater(game.at, 7 * n.STEP)


class UnknownTests(unittest.TestCase):
    def test_wait_then_one_escape_then_stop(self):
        game = Game("unknown", {("unknown", "esc"): None})
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual(game.keys, ["esc"])
        self.assertGreater(game.at, 2 * n.UNKNOWN_S)
        self.assertEqual((result.scene, game.shots, result.shot), ("unknown", ["unknown"], "unknown.jpg"))
        self.assertIn("认不出", result.message)
        self.assertIn("按了 Esc", result.message)

    def test_nothing_is_sent_before_ten_seconds(self):
        game = Game("unknown")
        game.goto("world_ride", 9.)
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [])

    def test_escape_can_bring_it_back(self):
        game = Game("unknown", {("unknown", "esc"): "menu"})
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [("unknown", "esc"), ("menu", "esc"), ("world_walk", "t")])

    def test_only_one_blind_escape_even_if_it_gets_lost_again(self):
        game = Game("unknown", {("unknown", "esc"): "menu", ("menu", "esc"): "unknown"})
        self.assertFalse(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [("unknown", "esc"), ("menu", "esc")])

    def test_two_or_three_tries_when_the_start_of_a_run_asks_for_it(self):
        """开跑前走回大世界时最多按三下：每一下都换了一页，就接着按；连着两下都没反应就不按了。"""
        moves = {("unknown", "esc"): "unknown2", ("unknown2", "esc"): "unknown3", ("unknown3", "esc"): "world_walk"}
        game = Game("unknown", moves)
        self.assertTrue(game.nav(escapes=3).ensure("world").ok)
        self.assertEqual(["esc"] * 3, game.keys)
        game = Game("unknown", {**moves, ("unknown3", "esc"): "unknown4"})
        result = game.nav(escapes=3).ensure("world")
        self.assertEqual((False, ["esc"] * 3), (result.ok, game.keys))
        self.assertIn("按了 3 次 Esc，还是认不出", result.message)
        self.assertLess(game.at, 70)
        game = Game("unknown", {("unknown", "esc"): None})
        result = game.nav(escapes=3).ensure("world")
        self.assertEqual((False, ["esc"] * 2), (result.ok, game.keys))
        self.assertIn("按了 2 次 Esc 都没有反应", result.message)

    def test_nothing_is_pressed_where_it_might_do_harm(self):
        """像在放剧情、有收不回来的按钮、一个字都没有、只是小地图没认出来：一下都不按，说清楚请用户做什么。"""
        rows = [(word.text, word.x, word.y) for word in SCREENS["unknown"].words]
        for name, seen, said in (("剧情", look(("某某", .5, .78), ("你终于来了。", .5, .85)), "看完这段剧情"),
                                 ("危险的按钮", look(*rows, ("脱离卡死", .2, .8)), "脱离卡死"), ("没有字", look(), "没有字"),
                                 ("小地图", look(*WALK), "小地图")):
            for escapes in (1, 3):
                game = Game(seen)
                result = game.nav(escapes=escapes).ensure("world")
                with self.subTest(name=name, escapes=escapes):
                    self.assertEqual((False, "unknown", []), (result.ok, result.scene, game.sent))
                    self.assertIn(said, result.message)
                    self.assertTrue(result.message.endswith("再点继续。"))

    def test_what_shows_up_after_the_first_key_is_looked_at_again(self):
        """按了一下 Esc，冒出来的画面上有「切换账号」：不再按第二下。"""
        rows = [(word.text, word.x, word.y) for word in SCREENS["unknown2"].words]
        after = look(*rows, ("恢复默认设置", .8, .8))
        game = Game("unknown", {("unknown", "esc"): "unknown2"})
        game.goto = lambda scene, wait=0.: Game.goto(game, after, wait)
        result = game.nav(escapes=3).ensure("world")
        self.assertEqual((False, ["esc"]), (result.ok, game.keys))
        self.assertIn("恢复默认", result.message)

    def test_one_odd_frame_does_not_count(self):
        # 连续三帧一致才算数：中间混进一帧别的，不会按那一帧去做
        game = Game("world_ride")
        for i in (2, 5):
            game.script[i] = lambda: setattr(game, "scene", "bag")
            game.script[i + 1] = lambda: setattr(game, "scene", "world_ride")
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [])

    def test_two_odd_frames_do_not_count_either(self):
        game = Game("bag")
        game.script = {3: lambda: setattr(game, "scene", "world_ride")}
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.sent, [])

    def test_picture_that_never_settles_stops(self):
        game = Game("bag")
        flip = itertools.cycle(("bag", "hero"))
        game.script = {i: lambda: setattr(game, "scene", next(flip)) for i in range(1, 400)}
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertLessEqual(len(game.sent), 1)


class NoNewPictureTests(unittest.TestCase):
    """界面静止时截图接口没有新画面，look() 返回 None：当作没变，不当成认不出。"""

    def still(self, game, every=99):
        """只有画面变了、或者每隔 every 眼，才给一张新的。"""
        real, state = game.look, {"last": None, "count": 0}

        def glance():
            screen = real()
            state["count"] += 1
            fresh = screen is not state["last"] or state["count"] % every == 0
            state["last"] = screen
            return screen if fresh else None
        nav = game.nav()
        nav.tools = replace(nav.tools, look=glance)
        return nav

    def test_static_menus_are_walked_through(self):
        for start in STARTS:
            with self.subTest(start=start):
                self.assertTrue(self.still(Game(start)).ensure("world_ride").ok)

    def test_no_picture_at_all(self):
        game = Game("bag")
        nav = game.nav()
        nav.tools = replace(nav.tools, look=lambda: None)
        result = nav.ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual((game.sent, game.shots), ([], []))
        self.assertIn("截不到", result.message)
        self.assertIsNone(nav.interrupted(n.Work("跑图")))          # 没有新画面不算被打断

    def test_old_picture_is_not_trusted_for_long(self):
        # 截图断了：不能靠很久以前的那张画面继续按键
        game = Game("bag", {("bag", "esc"): None})
        nav = self.still(game)
        result = nav.ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertLessEqual(len(game.sent), 3)
        self.assertLess(game.at, 40)


    def test_a_box_that_pops_up_and_stays_still(self):
        # 提示框弹出来就不动了，只有一张新画面。打断处理看完这一张，后面都是「没有新画面」，不能退回去用更早的大世界
        game = Game("world_ride")
        nav = self.still(game)
        self.assertTrue(nav.ensure("world_ride").ok)
        game.scene = "popup"
        outcome = nav.interrupted(n.Work("跑图"))
        self.assertEqual((outcome.rule, outcome.verdict), ("弹窗", n.STOP))

    def test_pictures_from_an_earlier_call_are_not_used(self):
        # 两次导航之间作业自己取走了新画面。这时「没有新画面」说的是作业看到的那一张，不是导航手里的旧图
        game = Game("world_ride")
        nav = self.still(game, every=20)
        self.assertTrue(nav.ensure("world").ok)
        game.scene = "map"
        nav.tools.look()
        self.assertTrue(nav.ensure("world").ok)
        self.assertEqual((game.keys, game.scene), (["esc"], "world_walk"))
        game.scene = "teleport"
        nav.tools.look()
        self.assertTrue(nav.do("teleport>loading/传送").ok)

    def test_pictures_from_before_a_job_are_not_used(self):
        valley = world(*FLY, ("新芽山谷", .5, .1), mounted=True)
        game, done = Game("world_ride"), []
        nav = self.still(game, every=20)

        def fly(name):
            done.append(name)
            game.scene = valley
            nav.tools.look()
        nav.tools = replace(nav.tools, job=fly)
        there = n.Condition("在新芽山谷", lambda seen_look, seen: any(word.text == "新芽山谷" for word in seen_look.words), "go:xysg")
        self.assertTrue(nav.ensure("world_ride", (there,)).ok)
        self.assertEqual(done, ["go:xysg"])


class RetryTests(unittest.TestCase):
    def test_a_lost_key_is_sent_again(self):
        game = Game("bag", {("bag", "esc"): None})
        game.script[12] = lambda: game.moves.update({("bag", "esc"): "world_walk"})
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertGreater(game.keys.count("esc"), 1)

    def test_three_times_is_enough(self):
        for start, key in (("bag", "esc"), ("home", "h"), ("world_walk", "t")):
            with self.subTest(start=start):
                game = Game(start, {(start, key): None})
                result = game.nav().ensure("world_ride")
                self.assertFalse(result.ok)
                self.assertEqual(game.keys, [key] * 3)
                self.assertIn("3 次", result.message)
                failed = [row for row in game.log if row["event"] == "edge"]
                self.assertEqual([row["ok"] for row in failed], [False] * 3)

    def test_buttons_that_may_only_be_pressed_once(self):
        # SPEC 4.6：「开始旅程」只点一次；每层奖励最多关一次
        for start, word in (("title", "开始旅程"), ("reward", "空白处关闭"), ("defeated", "复活")):
            with self.subTest(start=start):
                game = Game(start, {(start, word): None})
                self.assertFalse(game.nav().ensure("world_ride").ok)
                self.assertEqual(game.keys, [word])

    def test_landing_somewhere_else_is_planned_again(self):
        # 从主菜单打开的背包，按 Esc 回到的是主菜单
        game = Game("bag", {("bag", "esc"): "menu"})
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.keys, ["esc", "esc", "t"])

    def test_a_step_that_failed_three_times_is_not_worked_around(self):
        # 「取消」点不动时停下说明，不能改点「确认」走进家园再绕出来
        game = Game("home_enter", {("home_enter", "取消"): None, ("home_enter", "确认"): "home"})
        result = game.nav(trust=s.EDGES).ensure("world")
        self.assertFalse(result.ok)
        self.assertEqual(game.keys, ["取消"] * 3)

    def test_going_round_in_circles_stops(self):
        game = Game("bag", {("bag", "esc"): "menu", ("menu", "esc"): "bag"})
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertLessEqual(len(game.sent), 6)

    def test_a_moving_button_is_not_pressed(self):
        game = Game("home_exit")
        spots = itertools.count()
        shaky = {i: lambda: setattr(game, "scene", look(("是否要离开家园？", .5, .45), ("确认", .55 + .02 * (next(spots) % 5), .68), BOX[1]))
                 for i in range(1, 9)}
        game.script = {**shaky, 9: lambda: setattr(game, "scene", "home_exit")}
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertGreaterEqual(game.looks, 11)
        self.assertEqual(game.keys, ["确认", "t"])

    def test_a_button_that_never_shows_up(self):
        game = Game(look(("BATTLECLEAR", .87, .15)))
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual(game.sent, [])
        self.assertIn("空白处关闭", result.message)

    def test_refused_by_the_game(self):
        game = Game("world_walk", {("world_walk", "t"): None})
        game.script[7] = lambda: setattr(game, "scene", world(*WALK, ("目前无法骑乘", .5, .12)))
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual(game.keys, ["t"])
        self.assertIn("上不了坐骑", result.message)

    def test_a_refusal_left_over_from_before_is_ignored(self):
        game = Game("world_walk", {("world_walk", "t"): "world_ride"})
        old = world(*WALK, ("目前无法骑乘", .5, .12))
        game.scene, game.moves[old, "t"] = old, "world_ride"
        self.assertTrue(game.nav().ensure("world_ride").ok)
        self.assertEqual(game.keys, ["t"])

    def test_a_second_layer_is_not_called_no_reaction(self):
        # 第一层关掉了，又来一层一样的：只许关一次，停下时别说「没有反应」
        other = look(("获得", .5, .3), ("点击空白处关闭", .5, .89))
        game = Game("reward", {("reward", "空白处关闭"): "world_walk", ("world_walk", "t"): other})
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual(game.keys.count("空白处关闭"), 1)
        self.assertNotIn("没有反应", result.message)
        self.assertIn("又", result.message)


class PaidTests(unittest.TestCase):
    def test_paid_at_any_moment_only_leads_to_leaving_or_stopping(self):
        # 在每个起点的每一眼上都插进一次付费画面：能离开的继续走完，离不开的停下。期间除了 Esc 什么都不发
        for start in ("home", "bag", "dialogue", "reward", "world_walk", "loading"):
            for moment in range(1, 24):
                for leaves in (True, False):
                    game = Game(start, {("paid", "esc"): "world_walk" if leaves else None})
                    if start == "loading":
                        game.goto("world_walk", 4.)

                    def shop():
                        game.later.clear()
                        game.scene = "paid"
                    game.script[moment] = shop
                    result = game.nav().ensure("world_ride")
                    with self.subTest(start=start, moment=moment, leaves=leaves):
                        self.assertLessEqual({what for scene, what in game.sent if scene == "paid"}, {"esc"})
                        if game.looks > moment:
                            self.assertEqual(result.ok, leaves, result.message)
                        if not result.ok:
                            self.assertEqual((result.scene, game.keys[-3:]), ("paid", ["esc"] * 3))
                            self.assertIn("付费画面", result.message)

    def test_someone_paying_is_left_alone(self):
        game = Game("pay_now")
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual((game.sent, game.shots), ([], []))         # 付款画面上有二维码，也不存图
        self.assertIn("付款", result.message)

    def test_paying_that_starts_right_before_leaving_is_left_alone(self):
        # 决定按 Esc 之后、按下去之前，用户点了付款。发之前的那一眼也要认得出来
        game = Game("paid")
        game.script = {2: lambda: setattr(game, "scene", "pay_now")}
        result = game.nav().ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertEqual((game.sent, game.shots), ([], []))
        self.assertIn("付款", result.message)
        game = Game("pay_now")
        self.assertFalse(game.nav().do("paid>world_walk/返回").ok)
        self.assertEqual((game.sent, game.shots), ([], []))

    def test_one_false_alarm_does_not_press_anything(self):
        """画面切换的那一两眼常常认成付费的、甚至正在付款。连着三眼都是才算数，这期间一下都不按；接着认出是别的，就接着做。"""
        for wrong in ("paid", "pay_now"):
            for many in (1, 2):
                game = Game("world_ride")
                game.script = {2: lambda: setattr(game, "scene", wrong), 2 + many: lambda: setattr(game, "scene", "world_ride")}
                with self.subTest(wrong=wrong, many=many):
                    self.assertTrue(game.nav().ensure("world_ride").ok)
                    self.assertEqual(game.sent, [])
                game = Game("bag")                              # 走到一半冒出来的也一样
                game.script = {6: lambda: setattr(game, "scene", wrong), 6 + many: lambda: setattr(game, "scene", "world_walk")}
                self.assertTrue(game.nav().ensure("world").ok)
                self.assertEqual({"bag"}, {scene for scene, _ in game.sent})

    def test_the_words_that_gave_it_away_are_written_down(self):
        """认错了要查得出来：是哪几块字、在画面哪里。一直停着不动的只记一次。"""
        game = Game("paid", {("paid", "esc"): None})
        self.assertFalse(game.nav().ensure("world").ok)
        self.assertEqual([[["商城", .06, .04], ["购买", .8, .9]]], [row["words"] for row in game.log if row["event"] == "paid"])

    def test_the_start_of_a_run_never_presses_there(self):
        """开跑前走回大世界时，付费画面上连 Esc 都不按，停下来告诉用户。"""
        game = Game("paid")
        result = game.nav(leave_paid=False).ensure("world")
        self.assertEqual((False, "paid", []), (result.ok, result.scene, game.sent))
        self.assertIn("没有碰它", result.message)


class LeftToTheUserTests(unittest.TestCase):
    def test_login_update_popup_and_dungeon_are_never_touched(self):
        for start in ("login", "update", "popup", "dungeon"):
            with self.subTest(start=start):
                game = Game(start)
                result = game.nav(trust=s.EDGES).ensure("world_ride")
                self.assertFalse(result.ok)
                self.assertEqual(game.sent, [])
                self.assertIn(s.SCENES[start].ask, result.message)
                self.assertEqual(game.shots, [] if start == "login" else [start])     # 登录画面不存图

    def test_daily_layers_follow_the_switch(self):
        closed = Game("monthly_card")
        result = closed.nav(gates=("launch", "talk")).ensure("world")
        self.assertFalse(result.ok)
        self.assertEqual(closed.sent, [])
        self.assertIn("自动关掉每日月卡和奖励画面", result.message)
        opened = Game("monthly_card")
        self.assertTrue(opened.nav().ensure("world").ok)
        self.assertEqual(opened.keys, ["任意处领取今日订阅", "空白处关闭"])

    def test_the_reward_is_closed_on_the_blank_below_the_words(self):
        """主人 2026-12-24 的截图：「点击下方空白处关闭」写在竖向 0.746，要点的是它下面空着的地方。那里有字就不点。"""
        edge = next(edge for edge in s.SCENES["reward"].edges if isinstance(edge.send, s.Button))
        x, y, _ = find(SCREENS["reward"], edge.send, "")
        self.assertTrue(.4 < x < .6 and .82 < y < .97, (x, y))
        self.assertFalse(find(look(("获得", .5, .32), ("点击下方空白处关闭", .5, .746), ("前往", .5, .9)), edge.send, ""))

    def test_the_claim_page_is_waited_out_without_a_touch(self):
        """月卡那一屏自己会倒数过去。开关关着的，等它过去，停在要他关的那张奖励上；开着的只关奖励，那一屏不去点。"""
        shut = Game("monthly_card")
        shut.goto("reward", 6)
        result = shut.nav(gates=("launch", "talk")).ensure("world")
        self.assertEqual((False, []), (result.ok, shut.sent))
        self.assertIn(s.SCENES["reward"].ask, result.message)
        on = Game("monthly_card")
        on.goto("reward", 6)
        self.assertTrue(on.nav(trust=frozenset(s.IN_USE)).ensure("world").ok)
        self.assertEqual(["空白处关闭"], on.keys)

    def test_auto_start_switch(self):
        game = Game("title")
        self.assertFalse(game.nav(gates=()).ensure("world").ok)
        self.assertEqual(game.sent, [])
        game = Game("title", {("title", "开始旅程"): ("loading", 60., "world_walk")})
        self.assertTrue(game.nav(gates=("launch",)).ensure("world").ok)
        self.assertEqual(game.keys, ["开始旅程"])

    def test_the_user_can_take_over_at_any_time(self):
        for moment in range(1, 14):
            game = Game("home")

            def sit_down():
                game.later.clear()
                game.scene = replace(SCREENS["home"], user=True)
            game.script[moment] = sit_down
            result = game.nav().ensure("world_ride")
            with self.subTest(moment=moment):
                self.assertFalse(result.ok)
                self.assertIn("你正在用", result.message)
                self.assertEqual(result.shot, "")
                self.assertGreaterEqual(game.released, 1)

    def test_loading_that_never_ends(self):
        game = Game("loading")
        result = game.nav().ensure("world")
        self.assertFalse(result.ok)
        self.assertEqual(game.sent, [])
        self.assertIn("等了 300 秒", result.message)

    def test_a_picture_that_cannot_be_saved_does_not_matter(self):
        def broken(scene):
            raise OSError("磁盘满了")
        nav = Game("popup").nav()
        nav.tools = replace(nav.tools, keep=broken)
        result = nav.ensure("world")
        self.assertEqual((result.ok, result.shot), (False, ""))

    def test_messages_reach_the_user_unchanged(self):
        # 界面会把停下的话过一遍 plain_words.plain，里面有「窗口」「子会话」会被整句换掉
        from src.kibo.plain_words import plain
        said = []
        for start in SCREENS:
            for trust in ((), ASSUMED):
                if start == "team":
                    continue
                # 哪一步都没反应：每一种停下的理由都要说到
                deaf = ("esc", "g", "空白区域关闭", "h", "t", "l", "确认", "取消", "复活", "空白处关闭", "任意处领取今日订阅", "启动游戏", "开始旅程", "retreat", "restart", "dismount", "×", "f")
                game = Game(start, {("world_walk", "l"): None, **{(start, key): None for key in deaf}})
                result = game.nav(trust=trust).ensure("team")
                said.append(result.message)
                with self.subTest(start=start):
                    self.assertFalse(result.ok)
                    self.assertEqual(plain(result.message), result.message)
                    self.assertTrue(result.message.endswith("。"))
                    self.assertNotIn("。。", result.message)
                    self.assertLess(len(result.message), 110)
        for why in (n.MANUAL, "都没有反应", "秒还没变"):
            self.assertTrue([text for text in said if why in text], f"「{why}」这一句没有查到")


class ConditionTests(unittest.TestCase):
    def test_conditions_are_checked_after_arriving(self):
        game, done = Game("bag"), []
        there = n.Condition("在新芽山谷", lambda look, seen: bool(done), "go:xysg")
        nav = game.nav()
        nav.tools = replace(nav.tools, job=lambda name: done.append(name) or True)
        self.assertTrue(nav.ensure("world_ride", (there,)).ok)
        self.assertEqual(done, ["go:xysg"])

    def test_long_jobs_do_not_eat_the_waiting_time(self):
        # 重开游戏要好几分钟，做完以后还要留够时间等画面
        game = Game("offline")

        def restart(name):
            game.at += 900.
            return game.act(name)
        nav = game.nav()
        nav.tools = replace(nav.tools, job=restart)
        self.assertTrue(nav.ensure("world_ride").ok)
        self.assertEqual(game.keys, ["restart", "t"])
        self.assertTrue(next(row for row in game.log if row["event"] == "edge")["ok"])

    def test_job_that_says_it_failed(self):
        game = Game("boss_battle")
        nav = game.nav()
        nav.tools = replace(nav.tools, job=lambda name: False)
        result = nav.ensure("world_ride")
        self.assertFalse(result.ok)
        self.assertLess(game.at, 10)
        self.assertIn("脱战", result.message)

    def test_going_home_on_purpose(self):
        game = Game("world_ride", {("world_ride", "h"): "home_enter", ("home_enter", "确认"): ("loading", 3., "home"), ("home", "g"): "home_hub",
                                   ("home_hub", "奇波管理"): "home_manage"})
        nav = game.nav(trust=())
        self.assertTrue(nav.ensure("home").ok)
        self.assertEqual(game.keys, ["h", "确认"])                    # 骑着在空中也能进，不用先下来
        self.assertTrue(nav.ensure("home_manage").ok)
        self.assertEqual(game.keys[2:], ["g", "奇波管理"])

    def test_only_steps_really_sent_are_reported(self):
        game = Game("world_ride")
        game.script = {2: lambda: setattr(game, "scene", "paid"), 3: lambda: setattr(game, "scene", "world_ride")}
        self.assertEqual(game.nav().ensure("world_ride").walked, ())
        self.assertEqual(Game("map").nav().ensure("world_ride").walked, ("map>world_walk/返回", "world_walk>world_ride/坐骑"))

    def test_unmet_condition_stops_and_says_so(self):
        for job, runs in (("", 0), ("go:xysg", 2)):
            game, done = Game("world_ride"), []
            nav = game.nav()
            nav.tools = replace(nav.tools, job=lambda name: done.append(name) or True)
            result = nav.ensure("world_ride", (n.Condition("在新芽山谷", lambda look, seen: False, job),))
            self.assertFalse(result.ok)
            self.assertIn("在新芽山谷", result.message)
            self.assertEqual(len(done), runs)

    def test_unmet_condition_does_not_ask_for_something_else(self):
        # 人已经骑着坐骑了，不能再叫用户「骑上坐骑」「从坐骑上下来」或者「回到大世界」
        for need in ("world", "world_ride"):
            result = Game("world_ride").nav().ensure(need, (n.Condition("在新芽山谷", lambda look, seen: False),))
            self.assertEqual(result.message, "游戏停在「大世界，骑着坐骑」，还差一样：在新芽山谷。弄好以后再点继续。")

    def test_unknown_targets_are_refused(self):
        for need in ("paid", "unknown", "没有这一屏"):
            with self.assertRaises(ValueError):
                Game("world_walk").nav().ensure(need)


class SingleStepTests(unittest.TestCase):
    """传送、换难度这类会改变游戏状态的边，自动找路不走，由专门的动作调 do()。"""

    def test_teleport(self):
        game = Game("teleport")
        self.assertTrue(game.nav(trust=()).do("teleport>loading/传送").ok)
        self.assertEqual(game.keys, ["传送"])
        game = Game("teleport")
        self.assertTrue(game.nav().ensure("world").ok)
        self.assertEqual(game.keys, ["esc", "esc"])                 # 只是要回大世界时不会传送

    def test_teleport_is_blocked_by_words_on_the_panel(self):
        for word in ("未解锁", "战斗中", "消耗"):
            game = Game(replace(SCREENS["teleport"], words=(*SCREENS["teleport"].words, Word(word, .87, .5))))
            result = game.nav().do("teleport>loading/传送")
            with self.subTest(word=word):
                self.assertFalse(result.ok)
                self.assertEqual(game.sent, [])

    def test_wrong_place(self):
        game = Game("bag")
        result = game.nav().do("teleport>loading/传送")
        self.assertFalse(result.ok)
        self.assertEqual(game.sent, [])
        self.assertIn("传送点面板", result.message)

    def test_what_the_user_is_asked_to_do_makes_sense(self):
        blocked = look(*PANEL, ("未激活", .87, .80))
        for scene, step, moves, asked in (
                ("world_walk", "world_walk>world_ride/坐骑", {("world_walk", "t"): None}, "请自己骑上坐骑"),
                ("teleport", "teleport>loading/传送", {("teleport", "传送"): None}, s.SCENES["teleport"].ask),      # 已经在这一屏，不能叫人再打开它
                (blocked, "teleport>loading/传送", {}, s.SCENES["teleport"].ask),
                ("world_walk", "teleport>loading/传送", {}, "请自己打开「传送点面板」")):
            with self.subTest(step=step, asked=asked):
                result = Game(scene, moves).nav().do(step)
                self.assertFalse(result.ok)
                self.assertIn(asked, result.message)

    def test_difficulty_is_only_changed_on_purpose(self):
        for start, step, word, then in (("map", "map>difficulty/难度名", "莹之星洄", "difficulty"),
                                        ("difficulty_other", "difficulty>map/启用该难度", "启用该难度", "map")):
            with self.subTest(step=step):
                game = Game(start, {(start, word): then})
                self.assertTrue(game.nav(trust=()).do(step).ok)
                self.assertEqual(game.keys, [word])
        for goal in ("world", "map", "bag"):                        # 自动找路只会按 Esc 离开面板，不会顺手点「启用该难度」
            game = Game("difficulty_other", {("world_walk", "t"): "world_ride", ("world_ride", "b"): "bag"})
            self.assertTrue(game.nav(trust=()).ensure(goal).ok)
            self.assertNotIn("启用该难度", game.keys)

    def test_tabs_are_told_apart_by_other_words(self):
        # 换页签前后是同一屏，要靠别的字证明换过去了
        step = "kibo_house>kibo_house/基础信息"
        game = Game("kibo_house", {("kibo_house", "基础信息"): "kibo_basic"})
        self.assertTrue(game.nav(trust=()).do(step).ok)
        self.assertEqual(game.keys, ["基础信息"])
        self.assertFalse(Game("kibo_house", {("kibo_house", "基础信息"): None}).nav().do(step).ok)
        game = Game("kibo_basic")                                   # 证据本来就在画面上，点了也证明不了什么，不点
        self.assertFalse(game.nav().do(step).ok)
        self.assertEqual(game.sent, [])

    def test_steps_that_need_the_user(self):
        game = Game("dungeon", {("dungeon", "退出副本"): ("loading", 3., "world_walk")})
        step = "dungeon>loading/退出副本"
        self.assertFalse(game.nav(trust=(step,)).do(step).ok)
        self.assertEqual(game.sent, [])
        self.assertTrue(game.nav(trust=(step,)).do(step, confirmed=True).ok)

    def test_rebound_keys(self):
        game = Game("world_walk", {("world_walk", "n"): "map"})
        self.assertTrue(game.nav(keys={"map": "n"}).do("world_walk>map/地图").ok)
        for bad in ("f2", "f3", "f6"):
            with self.assertRaises(ValueError):
                game.nav(keys={"map": bad})


class InterruptTests(unittest.TestCase):
    """规划 3.5 节打断表，一行至少一条。"""

    def work(self, **more):
        return n.Work("跑图", checkpoint=n.Checkpoint.at("跑图", 段=3, 航点=12), **more)

    def check(self, scene, rule, verdict, trust=ASSUMED, moves=None, work=None, **options):
        game = Game(scene, moves)
        outcome = game.nav(trust=trust, **options).interrupted(work or self.work())
        self.assertEqual((outcome.rule, outcome.verdict), (rule, verdict), outcome.message)
        self.assertGreaterEqual(game.released, 1, "先全松键")
        if verdict == n.RESUME:
            self.assertEqual(outcome.checkpoint, self.work().checkpoint)
            self.assertEqual(game.scene, "world_ride")
        if verdict == n.STOP:
            self.assertTrue(outcome.message)
        return game, outcome

    def test_the_table_has_every_row(self):
        self.assertEqual({rule.name for rule in n.RULES}, {
            "进了普通战斗", "进了首领领地或首领战", "弹窗", "剧情对话", "过场动画、加载", "倒下", "掉线或闪退", "每天 4 点刷新", "进了家园、副本等别的场景",
            "付费页面", "用户接管"})

    def test_nothing_wrong(self):
        game = Game("world_ride")
        self.assertIsNone(game.nav().interrupted(self.work()))
        self.assertEqual((game.sent, game.released), ([], 0))
        game = Game("map")
        self.assertIsNone(game.nav().interrupted(self.work(expects=("map", "teleport", "loading"))))     # 作业自己打开的
        self.assertEqual((game.sent, game.released), ([], 0))

    def test_one_odd_frame_while_working(self):
        # 不急的认错一帧，作业照常；像付费的当帧松键，看清是虚惊再让作业接着做，都不发输入
        for scene, released in (("bag", 0), ("paid", 1)):
            game = Game("world_ride")
            game.script = {1: lambda: setattr(game, "scene", scene), 2: lambda: setattr(game, "scene", "world_ride")}
            outcome = game.nav().interrupted(self.work())
            with self.subTest(scene=scene):
                self.assertEqual((game.sent, game.released), ([], released))
                self.assertEqual(outcome and outcome.verdict, n.RESUME if released else None)

    def test_fight(self):
        game, _ = self.check("battle", "进了普通战斗", n.RESUME)
        self.assertEqual(game.keys, ["retreat", "t"])
        self.assertIsNone(Game("battle").nav().interrupted(self.work(fights=True)))                      # 群落循环本来就要打

    def test_boss(self):
        for work in (None, self.work(fights=True)):
            game, _ = self.check("boss_battle", "进了首领领地或首领战", n.RESUME, work=work)
            self.assertEqual(game.keys[0], "retreat")
        game = Game("territory", {("territory", "retreat"): "world_ride"})
        outcome = game.nav().interrupted(self.work())
        self.assertEqual((outcome.rule, outcome.verdict, game.keys), ("进了首领领地或首领战", n.RESUME, ["retreat"]))

    def test_territory_that_cannot_be_left(self):
        game = Game("territory")
        nav = game.nav()
        nav.tools = replace(nav.tools, job=lambda name: False)      # 没跑开。不能说处理好了，不然会一直来回
        outcome = nav.interrupted(self.work())
        self.assertEqual(outcome.verdict, n.STOP)
        self.assertIn("领地", outcome.message)

    def test_popups(self):
        self.check("reward", "弹窗", n.RESUME)
        self.check("reward", "弹窗", n.STOP, gates=("talk",))
        game, _ = self.check("popup", "弹窗", n.STOP)
        self.assertEqual(game.sent, [])

    def test_dialogue(self):
        game, _ = self.check("dialogue", "剧情对话", n.RESUME)
        self.assertEqual(game.keys.count("f"), 5)
        game, outcome = self.check("dialogue", "剧情对话", n.STOP, gates=("daily",))
        self.assertEqual(game.sent, [])
        self.assertIn("遇到剧情就停下", outcome.message)

    def test_cutscene_and_loading_wait_with_a_limit(self):
        for scene in ("cutscene", "loading"):
            game, _ = self.check(scene, "过场动画、加载", n.WAIT)
            nav = game.nav()
            verdicts = []
            while not verdicts or verdicts[-1] == n.WAIT:
                verdicts.append(nav.interrupted(self.work()).verdict)
                game.sleep(5.)
            self.assertEqual(verdicts[-1], n.STOP)
            self.assertGreater(len(verdicts), 10)
            self.assertEqual(game.sent, [])
            game.scene = "world_walk"
            self.assertEqual(nav.interrupted(self.work()).verdict, n.RESUME)

    def test_separate_loadings_are_not_added_up(self):
        for asked in (True, False):                                 # 中间那段好好的，作业来问过、没来问过，都不能接着上一次数
            game = Game("loading")
            nav = game.nav()
            for _ in range(20):
                game.scene = "loading"
                self.assertEqual(nav.interrupted(self.work()).verdict, n.WAIT)
                game.sleep(5.)
                game.scene = "world_ride"
                if asked:
                    self.assertIsNone(nav.interrupted(self.work()))
                game.sleep(20. if asked else 60.)

    def test_fallen(self):
        game, outcome = self.check("defeated", "倒下", n.RESUME)
        self.assertTrue(outcome.replan, "位置变了，要重新规划")
        self.assertEqual(game.keys, ["复活", "t"])
        game = Game("defeated")
        nav = game.nav()
        nav.interrupted(self.work())
        game.scene = "defeated"
        outcome = nav.interrupted(self.work())
        self.assertEqual((outcome.verdict, game.keys.count("复活")), (n.STOP, 1))
        self.assertIn("2 次", outcome.message)
        # 中间有进展就不算连着倒下
        game = Game("defeated")
        nav = game.nav()
        nav.interrupted(self.work())
        game.scene = "defeated"
        further = n.Work("跑图", checkpoint=n.Checkpoint.at("跑图", 段=3, 航点=20))
        self.assertEqual(nav.interrupted(further).verdict, n.RESUME)

    def test_lost_connection(self):
        game, outcome = self.check("offline", "掉线或闪退", n.RESUME)
        self.assertTrue(outcome.replan)
        self.assertEqual(game.keys, ["restart", "t"])
        nav = game.nav()
        for turn in range(3):
            game.scene = "offline"
            outcome = nav.interrupted(self.work())
        self.assertEqual(outcome.verdict, n.STOP)                   # 每趟最多自动重开两次
        self.assertEqual(game.keys.count("restart"), 3)             # 上面先走过一次，这个导航两次
        self.assertIn("2 次", outcome.message)
        self.check("login", "掉线或闪退", n.STOP)

    def test_four_o_clock(self):
        for scene, keys in (("reward", ["空白处关闭", "t"]), ("world_ride", [])):
            game = Game(scene, day=datetime(2026, 12, 23, 3, 59, 58))
            nav = game.nav()
            game.at += 10
            outcome = nav.interrupted(self.work())
            self.assertEqual((outcome.rule, outcome.verdict, outcome.new_day, game.keys), ("每天 4 点刷新", n.RESUME, True, keys))
            self.assertIsNone(nav.interrupted(self.work()))         # 同一天只说一次
        game = Game("reward", day=datetime(2026, 12, 23, 3, 59, 58))
        nav = game.nav(gates=())
        game.at += 10
        outcome = nav.interrupted(self.work())
        self.assertEqual((outcome.verdict, outcome.new_day), (n.STOP, True))

    def test_game_day(self):
        self.assertEqual(n.game_day(datetime(2026, 12, 23, 3, 59)).day, 22)
        self.assertEqual(n.game_day(datetime(2026, 12, 23, 4, 0)).day, 23)

    def test_somewhere_else(self):
        self.check("home", "进了家园、副本等别的场景", n.RESUME)
        self.check("bag", "进了家园、副本等别的场景", n.RESUME)
        self.check("dungeon", "进了家园、副本等别的场景", n.STOP)
        self.check("unknown", "进了家园、副本等别的场景", n.STOP, moves={("unknown", "esc"): None})

    def test_paid(self):
        game, _ = self.check("paid", "付费页面", n.RESUME)
        self.assertEqual(game.keys, ["esc", "t"])
        self.check("paid", "付费页面", n.STOP, moves={("paid", "esc"): None})
        game, _ = self.check("pay_now", "付费页面", n.STOP)
        self.assertEqual(game.sent, [])

    def test_user_takes_over(self):
        game = Game(replace(SCREENS["world_ride"], user=True))
        outcome = game.nav().interrupted(self.work())
        self.assertEqual((outcome.rule, outcome.verdict, game.sent, game.released), ("用户接管", n.STOP, [], 1))
        self.assertIn("继续", outcome.message)

    def test_every_interrupt_is_logged(self):
        game, _ = self.check("battle", "进了普通战斗", n.RESUME)
        row = next(row for row in game.log if row["event"] == "interrupt")
        self.assertEqual((row["rule"], row["verdict"], row["work"]), ("进了普通战斗", n.RESUME, "跑图"))


class CheckpointTests(unittest.TestCase):
    def test_every_kind_of_work_has_one(self):
        self.assertEqual(n.CHECKPOINTS, {"跑图": ("段", "航点"), "拾蛋": ("巢位",), "群落循环": ("群落",), "读仓库": ("箱", "页")})
        point = n.Checkpoint.at("跑图", 段=3, 航点=12)
        self.assertEqual(str(point), "跑图，第 3 段，第 12 个航点")
        self.assertEqual(n.Checkpoint.load(point.save()), point)

    def test_bad_ones_are_refused(self):
        for job, where in (("跑图", {"段": 1}), ("跑图", {"段": 1, "航点": 2, "页": 3}), ("没有这种活", {})):
            with self.assertRaises(ValueError):
                n.Checkpoint.at(job, **where)
        for data in (None, {}, {"job": "跑图"}, {"job": "跑图", "where": {"段": 1}}, {"job": 3, "where": []}, "坏了"):
            self.assertIsNone(n.Checkpoint.load(data))


class FakeScreensTests(unittest.TestCase):
    def test_the_fake_screens_are_what_they_claim(self):
        names = {"pay_now": "paid", "territory": "world_ride", "difficulty_other": "difficulty", "kibo_basic": "kibo_house", "blank": "unknown",
                 "real_home": "home", "real_home_early": "home", "real_out": "home_exit", "real_in": "home_enter", "real_ride": "world_ride",
                 "real_loading": "loading", "real_loading_home": "loading", "real_loading_early": "loading",
                 "unknown2": "unknown", "unknown3": "unknown", "unknown4": "unknown", "capture_ride": "capture", "kibo_new_early": "kibo_new"}
        for name, screen in SCREENS.items():
            with self.subTest(name=name):
                self.assertIsInstance(screen, Look)
                self.assertEqual(recognise(screen).scene, names.get(name, name))


if __name__ == "__main__":
    unittest.main()
