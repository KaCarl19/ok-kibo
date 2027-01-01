"""反复打奇波在繁中服、日服：先试一圈（2026-12-31 放开）。查手只按得出单子上的那几下、要花钱的一下都不碰、转完一圈先把世界等级调回去再停。
日服只有画面是简体中文的（打了翻译补丁）才动手，同一套用例拿简体的字再过一遍；日文原文的一下都不按。

画面是照官方文字摆的几块字，位置照国服的真图；没有一张外服打架的真画面。约定见 docs/spec/servers.md「反复打奇波在外服」。
"""
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import src.kibo.map_service  # noqa: F401  它会把 bsm 的位置加进搜索路径
from src.kibo import ai_control, consent, game_locale, game_version, hunt_loop, server_trial, server_words, servers
from src.kibo.channel import pages, scenes, tier, work
from src.kibo.channel.work import Halted
from src.kibo.run_summary import BackfillEnd
from src.kibo.servers import CHEST, CN, EGG, HUNT, JA, TW, Proof
from src.tasks import AIControlTask as ai, hunt_hands
from src.tasks.KiboRouteTask import KiboRouteTask
from src.tasks.hunt_hands import HuntPort, Land, Order
from tests.test_ai_control import QuickBench
from tests.test_foreign_hands import SURE, HandsCase, box
from tests.test_hunt_hands import LINES, Bench, Task, World

ROOT = Path(__file__).resolve().parents[1]
NODS = {("first_r2", "打群落"), ("new_server", "zh-TW:hunt"), ("new_server", "ja:hunt")}


class Page:
    """假画面上写的是哪个服、什么文字。用例里的字都照繁中服写；日服那一份换成国服的叫法，就是打了翻译补丁的样子。"""
    lang, turn = TW, staticmethod(str)


def simplified(case):
    """往后的假画面都是「日服的客户端、简体中文」。"""
    case.enterContext(patch.multiple(Page, lang=JA, turn=staticmethod(lambda text: game_locale.canonical(text, TW))))


def at(text, x, y, wide=.08):
    """正中在 (x, y) 的一块字。"""
    return box(Page.turn(text), Page.lang, x - wide / 2, y, wide)


NAMES = "初之星溯 啟之星泉 躍之星湧 瑩之星洄 靈之星流 幽之星洋 恆之星淵".split()
APPLY, NOW = "啟用該難度", "當前地圖等級"
BUY = "購買"


def world(*more):
    return [at("編隊", .925, .168), at("騎乘", .939, .603), at("開啟騎乘輪盤 長按", .908, .636, .12), at("星結奇波", .929, .672), at("動作表情", .929, .707),
            at("召喚出奇波", .929, .741), *more]


def riding(*more):
    return [at("退出騎乘", .939, .603), at("提升高度", .929, .672), at("降低高度", .929, .707), *more]


def big_map(*more, name=NAMES[4]):
    return [at("冒險地圖", .075, .043), at("新芽山谷", .499, .049), at(name, .081, .153), at("篩選", .964, .594, .04), at("世界地圖", .939, .956), *more]


def panel(level=4, state=APPLY, *more, name=""):
    return [at("敵人等級", .259, .414), at("野生奇波平均資質", .555, .413, .12), at("Lv.68 - Lv.98掉落獎勵", .413, .413, .12), at(name or NAMES[level - 1], .499, .341),
            at(state, .499, .811 if state == APPLY else .766, .1), *more]


PLAIN = {text: CN for text in ("骑乘", "编队", "动作表情", "开启骑乘轮盘", "召出奇波", "冒险地图")}          # 数票数的时候读到过的几块，都是国服才这么写的
ENTRIES = "商城", "觀測", "遊記"                              # 主菜单上本来就有的入口


def menu(*more):
    return [at(text, .6 + .05 * (i % 4), .3 + .1 * (i // 4), .04) for i, text in enumerate((*ENTRIES, "背包", "心得", "成就", "幫助", "星源之庭"))] + [*more]


class DoorTests(unittest.TestCase):
    def test_the_door_is_open_a_crack(self):
        """两个服都是先试一圈，手也都认。退回：那一格写回 SHUT，就到不了任何一下。"""
        self.assertEqual([servers.TRY] * 2, [servers.gate(lang, HUNT) for lang in (TW, JA)])
        self.assertEqual((TW, JA), servers.HUNTED)
        for lang in servers.HUNTED:
            with patch.dict(servers.CAN[lang], {HUNT: servers.SHUT}):
                self.assertIn("还不能反复打奇波", servers.may(lang, HUNT, agreed=True, screen=CN))

    def test_the_traditional_client(self):
        for screen in (TW, CN):
            self.assertEqual("", servers.may(TW, HUNT, agreed=True, screen=screen), "文字调成简体的也一样：开没开看服")
            self.assertIn("要你先点头", servers.may(TW, HUNT, agreed=False, screen=screen))
        for screen in (None, JA):
            self.assertTrue(servers.may(TW, HUNT, agreed=True, screen=screen))

    def test_the_japanese_client_only_in_simplified(self):
        """日文原文的等级面板有两处没核对到：说清楚是哪种文字才能用。别的几样照旧两种都行。"""
        self.assertEqual("", servers.may(JA, HUNT, agreed=True, screen=CN))
        self.assertIn("要你先点头", servers.may(JA, HUNT, agreed=False, screen=CN))
        for agreed in (True, False):
            said = servers.may(JA, HUNT, agreed=agreed, screen=JA)
            for text in ("游戏里有日文，先不反复打奇波", "只认得简体中文的画面", "怕按错", "走到没人的地方", "捡蛋、捡宝箱不受影响"):
                self.assertIn(text, said)
            self.assertIn("画面上还没认出是简体中文", servers.may(JA, HUNT, agreed=agreed, screen=None))
            self.assertIn("繁体中文", servers.may(JA, HUNT, agreed=agreed, screen=TW))
        self.assertEqual("", servers.may(JA, EGG, agreed=True, screen=JA))

    def test_what_counts_as_simplified(self):
        """日服：要读到三块国服才这么写的字。只翻了一半的算；头一眼只有「背包」这些的、几块认错的，不算。认出过的这一趟一直算，换一趟重新认。"""
        seen = lambda screen, votes: server_trial.shown(NS(_game_lang=JA, _screen_lang=screen, _server_votes=votes, _server_proof=SURE(JA)), JA, HUNT)
        kana = {f"キボを召喚{n}": JA for n in range(6)}
        self.assertEqual(CN, seen(CN, PLAIN))
        self.assertEqual(CN, seen(JA, {**PLAIN, **kana}), "补丁只翻了一半")
        self.assertEqual(CN, seen(CN, {"背包": CN, "公告": CN, "骑乘": CN}), "大世界里字少：一块日文都没有也算")
        self.assertIsNone(seen(CN, {"背包": CN, "公告": CN, "骑乘": CN, "キボを召喚": JA}), "说不准的多看几眼")
        self.assertIsNone(seen(None, {}))
        self.assertEqual(JA, seen(JA, {**kana, "骑乘": CN, "编队": CN}), "日文原文里认错了两块")
        for votes in ({"報酬": TW, "強化": TW, "確認": TW, "キボを召喚": JA}, {"報酬": TW, "強化": TW, "確認": TW}):
            self.assertEqual(JA, seen(TW, votes), "确凿的日服，票数像繁体的就是日文")
        task = NS(_game_lang=JA, _screen_lang=CN, _server_votes=dict(PLAIN), _server_proof=SURE(JA))
        server_trial.keep_text(task, HUNT)
        self.assertEqual(CN, server_trial.shown(task, JA, HUNT))
        task._server_votes.update({f"名前テスト{n}": JA for n in range(900)})
        task._screen_lang = JA
        self.assertEqual(CN, server_trial.shown(task, JA, HUNT), "打久了认错的字越来越多，不能打到一半停在低的那一档")
        self.assertEqual(JA, server_trial.shown(task, JA, EGG), "别的几样照旧看数票数出来的")
        task._server_votes = kana
        self.assertEqual(JA, server_trial.shown(task, JA, HUNT), "换了一趟的重新认")


class KanjiTests(unittest.TestCase):
    """确凿的日服、日文原文的画面，头几眼只读到汉字：不说成繁体。捡蛋、宝箱照做，反复打奇波说「游戏里有日文」。"""

    def test_eggs_and_chests_go_on(self):
        looks = [["報酬", "強化", "設定", "編成", "図鑑"], ["アイテム", "マップ"]]
        for job in (EGG, CHEST, HUNT):
            left, task = [*looks], NS(_server_proof=SURE(JA), sleep=lambda seconds: None)
            with patch.object(KiboRouteTask, "_read_all", lambda task: game_locale.observe(task, left.pop(0) if left else [])), patch.object(consent, "given", lambda *who: True), \
                    patch.object(game_version, "chosen", lambda: ""), patch.object(server_trial, "left", lambda *who: 1), patch.object(server_trial, "agreed", lambda *who: True):
                said = KiboRouteTask._job_why(task, job)
            with self.subTest(job):
                self.assertNotIn("繁体", said)
                self.assertEqual(job == HUNT, said.startswith("游戏里有日文，先不反复打奇波"))
                self.assertEqual(job != HUNT, said == "")

    def test_the_text_is_settled_before_taking_off(self):
        """起飞以前认准了是简体的，当场记下：路上碰到一群名字是假名、汉字的玩家，也不能又变成「游戏里有日文」。"""
        task = NS(_game_lang=JA, _screen_lang=CN, _server_votes=dict(PLAIN), _server_proof=SURE(JA), sleep=lambda seconds: None)
        with patch.object(KiboRouteTask, "_read_all", lambda task: None), patch.object(KiboRouteTask, "_which_server", lambda task: None), patch.object(consent, "given", lambda *who: True), \
                patch.object(game_version, "chosen", lambda: ""), patch.object(server_trial, "left", lambda *who: 1), patch.object(server_trial, "agreed", lambda *who: True):
            self.assertEqual("", KiboRouteTask._job_why(task, HUNT))
            task._server_votes.update({f"なまえ{n}": JA for n in range(900)})
            task._screen_lang = JA
            self.assertEqual("", server_trial.why(task, HUNT))

    def test_never_sent_round_in_circles(self):
        """光看文件说不准的，他已经选对了也还是说不准：不再叫他去选。韩服的只说没有做。真选岔了的才叫他去改。"""
        def why(lang, proof, chosen, job):
            task = NS(_game_lang=lang, _screen_lang=lang, _server_votes={}, _server_proof=proof)
            with patch.object(game_version, "chosen", lambda: chosen), patch.object(consent, "given", lambda *who: True):
                return server_trial.why(task, job)
        for job in (EGG, HUNT):
            for chosen in ("", TW):
                said = why(TW, Proof(TW, "猜的", False), chosen, job)
                self.assertNotIn("设置", said)
                self.assertIn("说不准是不是繁中服。跑图照旧能用", said)
            self.assertEqual(servers.NOT_MADE, why(servers.KO, Proof(servers.KO, "试的", True), "", job))
            self.assertIn("请到「设置」里「是哪个服」选", why(TW, Proof(TW, "猜的", False), JA, job))

    def test_called_by_the_name_on_the_page(self):
        task = NS(_game_lang=TW, _screen_lang=TW, _server_votes={}, _server_proof=SURE(TW))
        with patch.object(game_version, "chosen", lambda: ""), patch.object(consent, "given", lambda *who: False), patch.object(server_trial, "agreed", lambda *who: True):
            self.assertEqual("你收回了「反复打奇波」的同意", server_trial.why(task, HUNT))
            self.assertEqual("你收回了「捡蛋」的同意", server_trial.why(task, EGG))

    def test_said_where_to_change_it(self):
        """选错了服的、还没点头的、还没说做对没有的：都写明接着该做什么。"""
        task = NS(_game_lang=CN, _screen_lang=CN, _server_votes=dict(PLAIN), _server_proof=SURE(JA))
        with patch.object(game_version, "chosen", lambda: CN), patch.object(consent, "given", lambda *who: False):
            self.assertIn("请到「设置」里「是哪个服」选", server_trial.why(task, EGG))
        task._game_lang = JA
        with patch.object(game_version, "chosen", lambda: ""), patch.object(server_trial, "agreed", lambda *who: False):
            self.assertIn("请再点一次开始", server_trial.why(task, EGG))
        with patch.object(game_version, "chosen", lambda: ""), patch.object(consent, "given", lambda *who: True), patch.object(server_trial, "agreed", lambda *who: True), \
                patch.object(server_trial, "left", lambda *who: 0), patch.object(server_trial, "wrong", lambda *who: False):
            self.assertIn("请到「每天刷新」那一页说一声", server_trial.why(task, EGG))
            self.assertIn("请到「反复打奇波」那一页说一声", server_trial.why(task, HUNT))


class PressTests(HandsCase):
    """换世界等级、关页面的那几下：借的是跑图任务的出口，按以前、按以后都看整屏。"""
    me, other, name = TW, JA, "繁中服"
    facts = {}

    def setUp(self):
        super().setUp()
        self.agreed |= NODS
        self.ground, self.up = True, False                  # 小地图在不在；骑没骑着
        self.enterContext(patch("bsm.calibrate.detect_minimap", lambda frame: (1, 2, 3) if self.ground else None))
        self.enterContext(patch("bsm.mount.detect_mount_state", lambda frame: NS(mounted=True) if self.up else None))

    def hunting(self, screen, job=HUNT, lang="", **more):
        server_trial.STORE.unlink(missing_ok=True)
        self.make(lang or self.me, HUNT, **({} if lang else {name: value() if callable(value) else value for name, value in self.facts.items()}) | more)
        self.show(screen)
        hands = hunt_hands.RouteHands(self.task, None)
        hands.job = job
        return hands

    def show(self, screen):
        self.screen = screen
        self.about(screen)

    def about(self, screen):
        """小地图、骑乘图标跟着画面上的字走。"""
        self.up = any(one.raw_name == Page.turn("退出騎乘") for one in screen)
        self.ground = self.up or any(one.raw_name == Page.turn("編隊") for one in screen)

    def one_by_one(self, *screens):
        """往后每认一遍整屏就换一张，最后那张一直在。"""
        left = [*screens]

        def shown():
            now = left.pop(0) if len(left) > 1 else left[0]
            self.about(now)
            return now
        self.screen = shown

    def test_the_pages_are_what_they_should_be(self):
        for screen, scene in ((world(), "world_walk"), (riding(), "world_ride"), (big_map(), "map"), (panel(), "difficulty"), (panel(5, NOW), "difficulty"), (menu(), "menu")):
            hands = self.hunting(screen)
            with self.subTest(scene=scene):
                self.assertEqual(scene, pages.recognise(hands.look()).scene)

    def test_what_may_be_pressed(self):
        """大世界里按 M；大地图、等级面板上按 Esc；点等级按钮、四个小球、「启用该难度」。发出去的就是那一下。"""
        rows = [("m", world(), big_map(), lambda hands: hands.key("m")), ("esc", big_map(), world(), lambda hands: hands.key("esc")),
                ("esc", panel(), big_map(), lambda hands: hands.key("esc")), ("click", big_map(), panel(), lambda hands: hands.spot(*tier.BUTTON)),
                ("click", panel(), big_map(), lambda hands: hands.spot(*tier.ENABLE)),
                *(("click", panel(), panel(3), lambda hands, x=x: hands.spot(x, tier.SEAT_Y)) for x in tier.SEATS.values())]
        for sent, before, after, press in rows:
            with self.subTest(sent=sent, before=before[0].raw_name):
                hands = self.hunting(before)
                self.hand.after = lambda key, after=after: self.show(after)
                press(hands)
                self.assertEqual([sent], self.hand.sent)
        self.assertEqual(1, server_trial.left(self.me, HUNT), "这几下自己不算试过，由反复打奇波的端口记")

    def test_nothing_else_goes_out(self):
        strange = [at("奇怪的東西", .5, .3), at("看不懂的字", .5, .6)]
        rows = {"大世界里乱点": (world(), lambda hands: hands.spot(.5, .5)), "大世界里点等级按钮的地方": (world(), lambda hands: hands.spot(*tier.BUTTON)),
                "按住 Alt 点": (big_map(), lambda hands: hands.loose(*tier.BUTTON)), "大地图上点别处": (big_map(), lambda hands: hands.spot(.5, .5)),
                "等级按钮差一点": (big_map(), lambda hands: hands.spot(tier.BUTTON[0] + .03, tier.BUTTON[1])),
                "大地图上没认出是哪一档": (big_map(name="看不清"), lambda hands: hands.spot(*tier.BUTTON)), "面板上没认出是哪一档": (panel(name="看不清"), lambda hands: hands.spot(tier.SEATS[1], tier.SEAT_Y)),
                "面板上点别处": (panel(), lambda hands: hands.spot(.5, .5)),
                "大地图上又按 M": (big_map(), lambda hands: hands.key("m")), "大世界里按 Esc": (world(), lambda hands: hands.key("esc")),
                "认不出的画面按 Esc": (strange, lambda hands: hands.key("esc")), "认不出的画面乱点": (strange, lambda hands: hands.spot(*tier.ENABLE)),
                "一个字都没有": ([], lambda hands: hands.key("esc")), "提示框": ([at("提示", .5, .35), at("確認", .6, .65), at("取消", .4, .65)], lambda hands: hands.key("esc")),
                "那里写的不是启用": (panel(5, NOW), lambda hands: hands.spot(*tier.ENABLE)), "拖": (big_map(), lambda hands: hands.pull((.4, .5), (.6, .5))),
                **{f"大世界里按 {key}": (world(), lambda hands, key=key: hands.key(key)) for key in ("l", "f", "b", "c", "p", "g", "h", "t", "f2", "f3", "f6")}}
        for name, (screen, press) in rows.items():
            hands = self.hunting(screen)
            with self.subTest(name), self.assertRaises(Halted):
                press(hands)
            self.assertEqual([], self.hand.sent, name)

    def test_one_thing_wrong_and_nothing_is_pressed(self):
        """不是反复打奇波借的手、没点头、画面文件对不上、日服、门关着：一下都不发。"""
        cases = {"没写在做哪件事": dict(job=""), "捡蛋借的手": dict(job=EGG), "宝箱借的手": dict(job=CHEST), "画面是另一个外服的文字": dict(_screen_lang=self.other, _server_votes={}), "日文原文": dict(_screen_lang=JA, _server_votes={"キボを召喚": JA, "マップレベル": JA, "ワープ": JA}), "画面还没认出来": dict(_screen_lang=None),
                 "文件说不准": dict(_server_proof=Proof(self.me, "猜的", False))}
        for name, more in cases.items():
            hands = self.hunting(world(), **more)
            with self.subTest(name), self.assertRaises(Halted):
                hands.key("m")
            self.assertEqual([], self.hand.sent, name)
        for nod in NODS - {("new_server", f"{self.other}:hunt")}:
            hands = self.hunting(world())
            self.agreed.discard(nod)
            with self.subTest(nod=nod), self.assertRaises(Halted):
                hands.key("m")
            self.agreed.add(nod)
            self.assertEqual([], self.hand.sent)
        with patch.object(game_version, "chosen", return_value=self.me):
            hands = self.hunting(world(), _server_proof=SURE(self.other))
            with self.assertRaises(Halted):
                hands.key("m")
            self.assertEqual([], self.hand.sent, "他选了这个服，文件却是另一个服的")
        with patch.object(game_version, "chosen", return_value=CN):
            hands = self.hunting(world(), _game_lang=CN, _screen_lang=CN)
            with self.assertRaises(Halted):
                hands.key("m")
            self.assertEqual([], self.hand.sent, "他选了国服，文件却是外服的")
        with patch.object(servers, "HUNTED", ()):
            hands = self.hunting(world())
            with self.assertRaises(Halted):
                hands.key("m")
            self.assertEqual([], self.hand.sent, "手不认的服，表里开了也不动")
        with patch.dict(servers.CAN[self.me], {HUNT: servers.SHUT}):
            hands = self.hunting(world())
            with self.assertRaisesRegex(Halted, "还不能反复打奇波"):
                hands.key("m")
            self.assertEqual([], self.hand.sent)

    def test_paid_words_end_the_whole_trip(self):
        """要花钱的字在哪一页都一样：一下都不按，Esc 也不按，整趟停。按完才冒出来的，也只有那一下。"""
        for word in (BUY, "信用卡", "TWD 170", "儲值", "星願家居"):
            for screen, press in ((world, "m"), (big_map, "esc"), (panel, "esc")):
                hands = self.hunting(screen() + [at(word, .5, .55)])
                with self.subTest(word=word, page=screen.__name__), self.assertRaisesRegex(BackfillEnd, "花钱"):
                    hands.key(press)
                self.assertEqual([], self.hand.sent)
            hands = self.hunting(world())
            self.hand.after = lambda key, word=word: self.show(big_map(at(word, .5, .55)))
            with self.subTest(word=word), self.assertRaisesRegex(BackfillEnd, "花钱"):
                hands.key("m")
            self.assertEqual(["m"], self.hand.sent)

    def test_buying_in_the_list_of_quests(self):
        """左边任务那一栏写着购买、「2元素」只认出半截：认准了人在大世界的不管它，骑着的也算。
        旧约定只有战斗界面还在才不管，这条用例也是那样写的。改了：骑着坐骑没有战斗界面，大地图按不开、整趟停，调低了的世界等级就留在那一档。
        别的画面上，同一个地方写着的照旧停。"""
        for text in (f"前往雜貨店{BUY}種子", "進行1次2元"):
            quest = at(text, .1, .4)
            for screen in (riding, world):
                hands = self.hunting(screen(quest))
                self.hand.after = lambda key: self.show(big_map())
                with self.subTest(text=text, screen=screen.__name__):
                    hands.key("m")
                self.assertEqual(["m"], self.hand.sent)
            for screen in (big_map(quest), panel(4, APPLY, quest)):
                hands = self.hunting(screen)
                with self.subTest(text=text, screen=screen[0].raw_name), self.assertRaises(BackfillEnd):
                    hands.key("esc")
                self.assertEqual([], self.hand.sent)

    def test_the_list_of_quests_is_drawn_before_the_rest(self):
        """刚关掉大地图，任务那一栏先画出来：多看几眼，认出回到大世界了就接着做；一直没有别的才停。"""
        half = [at("主線任務", .1, .3), at(BUY, .1, .4)]
        for whole in (riding(*half), world(*half), None):
            hands = self.hunting(big_map())
            self.hand.after = lambda key, whole=whole: self.one_by_one(half, half, half, *([whole] if whole else []))
            with self.subTest(whole=bool(whole)), patch.object(ai, "SETTLE", 5. if whole else .05):
                if whole:
                    hands.key("esc")
                else:
                    with self.assertRaises(BackfillEnd):
                        hands.key("esc")
            self.assertEqual(["esc"], self.hand.sent)

    def test_the_main_menu_fades_away(self):
        """主菜单上按 Esc：按完头几眼它还在、只剩那几个入口，都是按以前就有的，不算。新冒出来的当场停；入口一直不消失的、按以前不是主菜单的，也停。"""
        half = menu()[:4]                                   # 入口还在，已经认不出是主菜单了
        for screens in ((menu(), world()), (half, half, riding()), (menu(), half, world(at(BUY, .1, .4)))):
            hands = self.hunting(menu())
            self.hand.after = lambda key, screens=screens: self.one_by_one(*screens)
            with self.subTest(fine=[len(one) for one in screens]), patch.object(ai, "SETTLE", 5.):
                hands.key("esc")
            self.assertEqual(["esc"], self.hand.sent)
        # 游戏卡了一下，关大地图的 Esc 多按了一回：地图关了，主菜单又冒出来，头一张只画出入口。慢电脑认一张就过了时限，也要再看一张
        for before, screens, settle in ((big_map(), (half, menu()), 5.), (menu(), (half, world()), 0.)):
            hands = self.hunting(before)
            self.hand.after = lambda key, screens=screens: self.one_by_one(*screens)
            with self.subTest(slow=settle), patch.object(ai, "SETTLE", settle):
                hands.key("esc")
            self.assertEqual(["esc"], self.hand.sent)
        for before, screens, settle in ((menu, (menu(at(BUY, .5, .55)),), 5.), (menu, (half + [at("NT$ 150", .5, .55)],), 5.), (menu, (half,), .05), (big_map, (half,), .05)):
            hands = self.hunting(before())
            self.hand.after = lambda key, screens=screens: self.one_by_one(*screens)
            with self.subTest(before=before.__name__, bad=[one.raw_name for one in screens[0]]), patch.object(ai, "SETTLE", settle), self.assertRaisesRegex(BackfillEnd, "花钱"):
                hands.key("esc")
            self.assertEqual(["esc"], self.hand.sent, "按过那一下以后，Esc 也不再按")

    def levels(self, now, quest=(), misread=lambda name: name):
        """骑着坐骑，照真的那一套（tier.SetTier）从第 now 档换回第 5 档：手每按一下，假画面跟着换。返回 (它怎么说, 真在第几档)。"""
        hands, game = self.hunting(riding(*quest)), NS(page="world", tier=now, middle=now, at=None, clock=0.)
        spot, name = hands.spot, lambda level: misread(NAMES[level - 1])

        def click(x, y, *more):
            game.at = x, y
            return spot(x, y, *more)

        def turn(key):
            if key == "m":
                game.page = "map"
            elif key == "esc":
                game.page = {"panel": "map", "map": "world"}[game.page]
            elif game.page == "map":
                game.page, game.middle = "panel", game.tier
            elif game.at == tier.ENABLE:
                game.page, game.tier = "map", game.middle
            else:
                game.middle += next(seat for seat, x in tier.SEATS.items() if x == game.at[0])
            self.show(riding(*quest) if game.page == "world" else big_map(name=name(game.tier)) if game.page == "map" else
                      panel(game.middle, NOW if game.middle == game.tier else APPLY, name=name(game.middle)))
        self.hand.after, hands.spot = turn, click
        hands.now, hands.sleep = lambda: game.clock, lambda seconds: setattr(game, "clock", game.clock + seconds)
        with patch.object(tier, "ball", lambda frame, seat: game.middle + seat if game.middle + seat <= 5 else tier.LOCK):          # 小球上的数字看像素，这里没有画
            done = work.drive(hands, tier.SetTier(5, "xysg", consent=True, langs=(CN, *servers.HUNTED)))
        return done, game.tier

    def test_the_level_goes_back_with_buying_in_the_list_of_quests(self):
        """收尾那一回：骑着、任务里写着购买，从第 1 档调回第 5 档，一步都不许卡住。"""
        done, now = self.levels(1, (at(f"前往雜貨店{BUY}種子", .1, .4),))
        self.assertEqual((True, 5, 5), (done.ok, done.value, now), done.message)
        self.assertEqual(["m", "click", "click", "click", "click", "esc"], self.hand.sent)

    def test_the_level_goes_back_with_one_wrong_character(self):
        """名字里有生僻字，常认错一个。调等级的那一套认得，按下去以前的这一关也得认：以前要一字不差，调低了就再也调不回去。"""
        done, now = self.levels(1, misread=lambda name: name.replace("星", "皇"))
        self.assertEqual((True, 5, 5), (done.ok, done.value, now), done.message)

    def test_a_command_from_outside_borrows_nothing(self):
        """手正借着，等窗口的时候顺带处理外面 AI 的一条命令：它不是反复打奇波，一下都不许按。处理完了，借着的都还在。"""
        hands, said = self.hunting(world()), []

        def serve():
            try:
                self.task._execute("key", {"key": "m"}, None)
            except ValueError as error:
                said.append(str(error))
                raise
            return "key"
        self.task._ai_on, self.task.ai_serve = True, serve
        with hands.lent():
            self.task._serve_ai()
            self.assertEqual(HUNT, vars(self.task)["_job"])
        with self.task._lent_hands(HUNT, ("传送",), (.5, .5), True):
            self.task._serve_ai()
            self.assertEqual((HUNT, (("传送",), (.5, .5)), True), tuple(vars(self.task)[name] for name in ("_job", "_want", "_counts")))
        self.assertEqual(2, len(said))
        self.assertTrue(all("这一样软件还不会做" in one for one in said), said)
        self.assertEqual([], self.hand.sent)
        self.assertNotIn("_job", vars(self.task))
        self.hand.after = lambda key: self.show(big_map())
        hands.key("m")
        self.assertEqual(["m"], self.hand.sent, "软件自己的照旧按得出去")

    def test_once_the_door_is_open_nobody_has_to_nod_first(self):
        """门开着以后没人再问「没人试过」那一条：没点过的照样打，不当成收回。原来那样功能的点头收回了，照旧只许把等级调回去。"""
        self.agreed.discard(("new_server", f"{self.me}:hunt"))
        self.hunting(world())
        self.assertTrue(server_trial.ending(self.task, HUNT), "还在先试的，没点过就是收回了")
        with patch.dict(servers.CAN[self.me], {HUNT: servers.OPEN}):
            hands = self.hunting(world())
            self.hand.after = lambda key: self.show(big_map())
            self.assertEqual((False, ""), (server_trial.ending(self.task, HUNT), server_trial.why(self.task, HUNT)))
            hands.key("m")
            self.assertEqual(["m"], self.hand.sent)
            self.agreed.discard(("first_r2", "打群落"))
            self.assertIn("收回", server_trial.why(self.task, HUNT))
            self.assertTrue(server_trial.ending(self.task, HUNT))
            self.assertEqual("", server_trial.why(self.task, HUNT))

    def test_the_level_still_goes_back_after_he_takes_it_back(self):
        """半路收回点头：不让再打，可调低了的世界等级还调得回去。"""
        for nod in NODS - {("new_server", f"{self.other}:hunt")}:
            hands = self.hunting(big_map())
            self.hand.after = lambda key: self.show(world())
            self.agreed.discard(nod)
            self.assertTrue(server_trial.why(self.task, HUNT))
            self.assertTrue(server_trial.ending(self.task, HUNT))
            self.assertEqual("", server_trial.why(self.task, HUNT))
            hands.key("esc")
            self.assertEqual(["esc"], self.hand.sent)
            self.agreed.add(nod)
        self.make(self.me, EGG)
        self.agreed.discard(("first_r2", "捡蛋"))
        self.task._trial_ending = HUNT
        self.assertTrue(server_trial.why(self.task, EGG), "别的几样不跟着放过")


class PlainPressTests(PressTests):
    """日服的客户端、简体的画面：同一套全部再过一遍。"""
    me, other, name = JA, TW, "日服"
    facts = dict(_screen_lang=CN, _server_votes=lambda: dict(PLAIN))

    def setUp(self):
        super().setUp()
        simplified(self)

    def test_forced_to_the_mainland_server(self):
        """设置里选了国服、点过「就按我选的跑」的（玩家 2026-12-31）：能不能打看游戏文件，照样先试一圈，要花钱的照样停。没点过的不动。"""
        self.agreed.add(("force_server", "zh-CN:ja"))
        self.enterContext(patch.object(game_version, "chosen", return_value=CN))
        hands = self.hunting(world(), _game_lang=CN)
        self.assertEqual(("", 1), (server_trial.why(self.task, HUNT), server_trial.left(JA, HUNT)))
        self.hand.after = lambda key: self.show(big_map())
        hands.key("m")
        self.assertEqual(["m"], self.hand.sent)
        for text in ("购买", "購入", "購買", "儲值", "信用卡", "JPY 170"):
            hands = self.hunting(world(), _game_lang=CN)
            self.screen = [*world(), box(text, CN, .5, .55)]
            with self.subTest(text), self.assertRaisesRegex(BackfillEnd, "花钱"):
                hands.key("m")
            self.assertEqual([], self.hand.sent)
        self.agreed.discard(("force_server", "zh-CN:ja"))
        self.assertIn("你选的是国服，游戏文件是日服", server_trial.why(self.task, HUNT))

    def test_the_map_is_looked_over_for_both_servers_too(self):
        """打奇波的一趟里传送，点地图以前那一眼也查两个外服的付费原文。别的几趟照旧只查那个服的。"""
        self.hunting(world())
        frame = self.task.next_frame()
        self.screen = [*world(), box("首儲", JA, .5, .55)]
        for hunt, bad in ((object(), True), (None, False)):
            self.task.hunt = hunt
            with self.subTest(hunt=bool(hunt)):
                self.assertEqual(None if hunt else JA, server_trial.paid_in(self.task, HUNT if hunt else ""))
                self.assertEqual(bad, bool(KiboRouteTask._route_screen_warning(self.task, frame, strict=True)))

    def test_a_nod_given_at_home_catches_no_chest_monster_here(self):
        """在国服点过「特殊的宝箱怪就抓」、又强制按国服跑的：外服照旧只跑开。"""
        from src.kibo import chest_book
        from src.tasks import chest_hands
        self.hunting(world(), _game_lang=CN)
        self.task.config[chest_hands.ON_MIMIC] = chest_hands.MIMICS["catch"]
        self.agreed.add(chest_hands.CATCHING)
        with patch.object(chest_book, "can_catch", lambda: True):
            self.assertEqual("leave", chest_hands.mimic(self.task))
            vars(self.task).update(_server_proof=SURE(CN))
            self.assertEqual("catch", chest_hands.mimic(self.task))

    def test_paid_words_of_all_three_servers(self):
        """国服、日服、繁中服的付费原文，一句一句放到日服的简体画面上：按以前、按以后都停。主菜单上本来就有的那几个入口，按以前照旧放过，和国服、繁中服一样。"""
        self.hunting(world())
        self.task._job = HUNT
        lang = server_trial.paid_in(self.task)
        self.assertIsNone(lang, "两个外服的都查")
        for row in json.loads((ROOT / "tests/foreign_paid.json").read_text("utf-8"))["rows"]:
            for text in (row[0], *row[1], *([row[2]] if isinstance(row[2], str) else row[2])):
                text = re.sub(r"%s|\{\d\}", "3", text)
                with self.subTest(text):
                    shown, size = [*world(), box(text, JA, .5, .55)], (1920, 1080)
                    self.assertEqual(ai_control.PAYING, ai_control.foreign_paid(shown, size, lang))
                    if not ai_control._entry(shown[-1], size):
                        self.assertEqual(ai_control.PAYING, ai_control.foreign_stop(shown, size, lang))


class QuickTests(QuickBench):
    """打架的快手：真线程，画面是国服战斗的假图，字是外服的。"""
    me, other = TW, JA
    screen_, votes = TW, {}

    def setUp(self):
        super().setUp()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("STORE", "SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, folder / f"{name}.json"))
        self.enterContext(patch.object(server_trial, "STORE", folder / "trial.json"))
        self.agreed = {*NODS}
        self.enterContext(patch.object(consent, "given", lambda kind, who="": (kind, who) in self.agreed))
        self.hand = QuickBench.errand.__globals__["Task"].run_errand.__globals__["_Hands"]          # 考的那一份：框架装任务时另外载入过一回，和 ai 里的不是同一个
        self.enterContext(patch.object(self.hand, "job", HUNT))
        self.go_abroad()
        self.task.ocr.return_value = world()

    def go_abroad(self, lang="", **more):
        vars(self.task).update((dict(_game_lang=lang, _screen_lang=lang, _server_votes={}, _server_proof=SURE(lang)) if lang else
                                dict(_game_lang=self.me, _screen_lang=self.screen_, _server_votes=dict(self.votes), _server_proof=SURE(self.me))) | more)

    def refused(self, says="", **more):
        report = self.quick(lambda port: self.fail("不该开打"), **more)
        self.assertFalse(report.ok)
        self.assertIn(says, report.text)
        self.assertEqual([], [row for row in self.helper.rows() if row[0] != "release_all"])

    def test_opens_for_hunting(self):
        self.assertTrue(self.quick(lambda port: self.assertTrue(port.down("attack"))).ok)

    def test_for_nothing_else(self):
        """捡东西时还手、路上去抓的手上没写着；投卡的换了键表：都拿不起来。"""
        for job in ("", EGG, CHEST):
            with self.subTest(job=job), patch.object(self.hand, "job", job):
                self.refused("这一样软件还不会做")
        self.refused("这一样软件还不会做", table={"throw": ("mouse_left", "投卡")})
        self.refused("这一样软件还不会做", screen=lambda frame: True)

    def test_one_thing_wrong_and_it_never_starts(self):
        for name, more in (("画面是日文原文", dict(_screen_lang=JA, _server_votes={})), ("选的和文件不是一个服", dict(_game_lang=self.me, _server_proof=SURE(self.other))), ("文件说不准", dict(_server_proof=Proof(self.me, "猜的", False))),
                           ("选了国服", dict(_game_lang=CN, _screen_lang=CN)), ("还没认出来", dict(_game_lang=None))):
            with self.subTest(name), patch.object(game_version, "chosen", return_value=more.get("_game_lang") or ""), \
                    patch("src.kibo.game_launcher.playing", return_value=CN):          # 作业那道门在外服本来就先拦，这里考的是快手自己那一道
                self.go_abroad(**more)
                self.refused()
        self.go_abroad()
        for nod in NODS - {("new_server", f"{self.other}:hunt")}:
            self.agreed.discard(nod)
            with self.subTest(nod=nod):
                self.refused()
            self.agreed.add(nod)
        with patch.object(servers, "HUNTED", ()):
            self.refused("这一样软件还不会做")
        self.go_abroad(JA)
        self.refused("只认得简体中文的画面")
        self.go_abroad()
        with patch.dict(servers.CAN[self.me], {HUNT: servers.SHUT}):
            self.refused("还不能反复打奇波")

    def test_taken_back_in_the_middle(self):
        def run(port):
            self.assertTrue(port.down("forward"))
            self.agreed.discard(("first_r2", "打群落"))
            self.until(port.stopped)
            self.assertIn("收回", port.stopped())
            self.assertEqual(set(), self.helper.down)
        self.quick(run)

    def test_paid_words_let_go_and_no_esc(self):
        """国服那一份里没有信用卡、外币的价钱：外服照外服查。全松开，不按 Esc。"""
        for word in (BUY, "信用卡", "TWD 170"):
            self.task.ocr.return_value = world()

            def run(port, word=word):
                self.assertTrue(port.down("forward"))
                self.task.ocr.return_value = world(at(word, .5, .55))
                self.until(port.stopped)
                self.assertTrue(port.stopped().startswith(ai_control.PAYING), port.stopped())
                self.assertEqual(set(), self.helper.down)
                self.assertFalse(port.down("attack"))
            with self.subTest(word):
                self.quick(run)
        self.assertNotIn("esc", [row[-1] for row in self.helper.rows()])

    def words(self, boxes, frame):
        """一屏字交给看付费的那一道，返回给用户的话。"""
        hands = NS(task=self.task, job=HUNT)
        self.task.ocr.return_value = boxes
        return self.Quick(hands)._wrong(frame)[0]

    def test_every_paid_line_of_the_client(self):
        rows = json.loads((ROOT / "tests/foreign_paid.json").read_text("utf-8"))["rows"]
        for _cn, texts, _ja in rows:
            for text in texts:
                text = text.replace("%s", "3")
                for i in range(4):
                    text = text.replace(f"{{{i}}}", "3")
                with self.subTest(text):
                    self.assertTrue(self.words([at(text, .06, .04)], self.page).startswith(ai_control.PAYING))

    def test_what_is_on_the_screen_while_hunting_is_fine(self):
        fine = [*NAMES, APPLY, NOW, "野生奇波平均資質", "敵人等級", "掉落獎勵", "復活", "戰鬥中無法切換地圖難度", "戰鬥中無法調整星脈等級", "難度切換冷卻中", "召喚出奇波", "喚回奇波", "星結奇波",
                "動作表情", "編隊", "騎乘", "進行反制", "進行合擊", "無法星結", "異色", "閃光", "星彩", "升級成功"]
        for text in fine:
            with self.subTest(text):
                self.assertEqual("", self.words(world(at(text, .5, .3)), self.battle))

    def test_buying_in_the_list_of_quests(self):
        """战斗界面还在：左边任务那一栏写什么都不停。战斗界面不在了：一样停。"""
        quest = at(f"前往雜貨店{BUY}種子", .1, .4)
        self.assertEqual("", self.words(world(quest), self.battle))
        self.assertTrue(self.words(world(quest), self.page).startswith(ai_control.PAYING))
        self.assertTrue(self.words(world(at(BUY, .5, .5)), self.battle).startswith(ai_control.PAYING), "不在那一栏里的照停")


class PlainQuickTests(QuickTests):
    """日服的客户端、简体的画面。"""
    me, other, screen_, votes = JA, TW, CN, PLAIN

    def setUp(self):
        simplified(self)
        super().setUp()

    def named(self, *says):
        """快手上写着「先看懂名字」：一块名牌读一回，照 says 一个一个答。"""
        left = [*says]
        self.enterContext(patch.object(self.hand, "raw", lambda hands, part: ["Lv.9", "?"], create=True))
        return lambda rows: left.pop(0) if left else None

    def test_nothing_that_hurts_before_a_name_is_read(self):
        """还没读到奇波的名字：走、躲都行，会打到东西的一下都不发，奇波技也算。读懂了就和平常一样。"""
        from src.kibo.battle import play

        def run(port):
            port.asks = self.named(None, True)
            port.read_name(None)
            self.assertEqual([False] * (len(play.HURTS) + 1), [port.down(name) for name in (*play.HURTS, "command_kibo")])
            self.assertTrue(port.down("forward") and port.down("dodge"))
            self.assertEqual("", port.stopped())
            port.read_name(None)
            self.assertTrue(port.down("attack"))
        self.assertTrue(self.quick(run).ok)

    def test_every_name_after_the_first_is_asked_about_too(self):
        """读懂过一个以后，后面每一块照样问。看不懂的那一只由打法放过，键照发；攒够几只才停。"""
        told = []

        def run(port):
            port.asks, port.strange = self.named(True, False, None), lambda odd: told.append(odd) or len(told) >= 2
            for says in (True, False, None):
                port.read_name(None)
                self.assertIs(says, port.plain)
                self.assertTrue(port.down("attack"))
                port.up("attack")
            port.odd_name(True)
            self.assertEqual("", port.stopped())
            port.odd_name(False)
            self.assertIn("名字都看不懂", port.stopped())
            self.assertFalse(port.down("attack"))
        self.quick(run)
        self.assertEqual([True, False], told)

    def test_a_japanese_name_stops_it_before_the_first_blow(self):
        def run(port):
            port.asks = self.named(None, False)
            self.assertTrue(port.down("forward"))
            port.read_name(None)
            port.read_name(None)
            self.assertIn("名字是日文的，一下都没打", port.stopped())
            self.assertFalse(port.down("attack"))
            self.assertEqual(set(), self.helper.down)
        self.quick(run)
        self.assertNotIn("mouse_left", str(self.helper.rows()))

    def test_no_name_for_long_and_it_says_so(self):
        def run(port):
            port.asks = self.named()
            with patch.object(self.Quick, "ASK_S", .05):
                self.assertFalse(port.down("attack"))
                self.until(lambda: port.down("attack") or port.stopped())
            self.assertIn("没看清奇波的名字是不是简体中文", port.stopped())
        self.quick(run)
        self.assertNotIn("mouse_left", str(self.helper.rows()))


class Abroad(Task):
    """在外服的那个假任务。"""
    lang, screen, votes = TW, TW, {}

    def __init__(self, world, folder):
        super().__init__(world, folder)
        self._game_lang, self._screen_lang, self._server_votes = self.lang, self.screen, dict(self.votes)
        self._server_proof = SURE(self.lang)


class AbroadPlain(Abroad):
    """日服的客户端、简体的画面。"""
    lang, screen, votes = JA, CN, PLAIN


class TrialTests(Bench):
    """先试一圈：几时记、几时停、世界等级几时调回去。飞和打是假世界，流程是真的。"""
    make, me, name = Abroad, TW, "繁中服"

    def setUp(self):
        super().setUp()
        for name in ("STORE", "SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, self.folder / f"{name}.json"))
        self.enterContext(patch.object(server_trial, "STORE", self.folder / "trial.json"))
        self.drives = []

    def order(self, **more):
        return Order("xysg", LINES, **{"hours": 1., "low": 1, "anyway": True, "after": "stop", **more})

    def run_it(self, world, order=None):
        """hunt_hands.run：任务线程上那一圈。"""
        order = order or self.order()
        self.begin(world, order)
        self.port.undressed = 0                             # 换编队另有用例
        drive, made = world.drive, []

        def watched(hands, job):
            self.drives.append((type(job).__name__, getattr(job, "target", None), job.langs, server_trial.using(self.task, self.me, HUNT), server_trial.pending(self.me, HUNT)))
            return drive(hands, job)

        def port(*args, order, **more):
            made.append(order)
            return self.port
        with patch.object(hunt_hands.work, "drive", watched), patch.object(hunt_hands, "plan_for", lambda *a: (world.plan, Land(world.data))), \
                patch.object(hunt_hands, "HuntPort", port), patch.object(hunt_hands, "loop_for", lambda *a: self.loop), \
                patch.object(hunt_hands, "Record", lambda folder: self.record), patch.object(hunt_hands, "team_level", lambda: None):
            why = hunt_hands.run(self.task, order, world.nav, world.state, world.fly)
        self.assertEqual("", self.loop.trouble)
        self.made = made[0]
        return why

    def test_one_lap_and_the_level_goes_back_first(self):
        world = World(n=2)
        self.assertEqual("", self.run_it(world))
        self.assertEqual((1, 5, "done"), (self.loop.run["rounds"], world.tier, self.loop.phase))
        self.assertIn("先试的 1 圈打完了", self.loop.message)
        self.assertEqual(4, self.loop.meter.kills)
        self.assertEqual([("ReadTier", None), ("SetTier", 1), ("SetTier", 5)], [row[:2] for row in self.drives])
        self.assertTrue(all((CN, TW, JA) == tuple(row[2]) for row in self.drives))
        self.assertEqual([(False, False), (True, True), (True, True)], [row[3:] for row in self.drives], "只看等级的不算试过；调回去的时候，手上那一个还没放下")
        self.assertEqual((0, True, None), (server_trial.left(self.me, HUNT), server_trial.pending(self.me, HUNT), vars(self.task)["_trial"]))
        said, loud = self.task.said[-1]
        self.assertTrue(loud)
        for word in (self.name, "到「反复打奇波」", "做对了没有"):
            self.assertIn(word, said)
        self.assertNotIn("每天刷新", said)

    def test_stopping_in_the_middle_counts_too(self):
        world = World(n=2)
        world.on_tick = lambda: world.fought and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertIn("你按了停止", self.loop.message)
        self.assertEqual((5, True), (world.tier, server_trial.pending(self.me, HUNT)))
        self.assertIn("做对了没有", self.said())

    def said_right(self):
        """他点了「做对了」以后，还许做几圈。"""
        with patch.object(consent, "_only_the_interface", lambda: None):
            server_trial.answer(self.me, HUNT, True)
        return server_trial.left(self.me, HUNT)

    def test_only_a_whole_lap_opens_the_door(self):
        """一圈打完了、打到过的，他说做对了才不限。半路停的、转完了一只都没打着的，再试一圈；没做对的一直关着。"""
        self.run_it(World(n=2))
        self.assertIsNone(self.said_right())
        for name in ("半路停的", "一只都没打着的"):
            server_trial.STORE.unlink()
            (self.folder / "state.json").unlink(missing_ok=True)
            world = World(n=2)
            if name == "半路停的":
                world.on_tick = lambda: world.fought and not self.loop.held and self.loop.stop()
            else:
                world.on_tick = lambda: setattr(self.loop.meter, "kills", 0)
            self.run_it(world)
            with self.subTest(name):
                self.assertTrue(server_trial.pending(self.me, HUNT))
                self.assertEqual(1, self.said_right())
                self.assertFalse(server_trial.pending(self.me, HUNT))
        server_trial._write(f"{self.me}:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
        with patch.object(consent, "_only_the_interface", lambda: None):
            server_trial.answer(self.me, HUNT, False)
        self.assertTrue(server_trial.wrong(self.me, HUNT))

    def test_said_right_means_no_limit(self):
        server_trial._write(f"{self.me}:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": True})
        world = World(n=1, each=1)
        world.on_tick = lambda: self.loop.meter.visits == 2 and not self.loop.held and self.loop.stop()
        self.run_it(world)
        self.assertEqual((2, 5), (self.loop.run["rounds"], world.tier))
        self.assertIn("你按了停止", self.loop.message)
        self.assertNotIn("先试", self.said())
        self.assertIsNone(server_trial.left(self.me, HUNT))

    def test_taken_back_in_the_middle(self):
        """半路收回点头：马上停，世界等级照样调回去。"""
        world = World(n=2)
        world.on_tick = lambda: setattr(self, "agreed", self.agreed and not world.fought)
        self.run_it(world)
        self.assertIn(hunt_hands.TAKEN_BACK, self.loop.message)
        self.assertEqual(5, world.tier)

    def test_at_home_nothing_of_this_happens(self):
        self.make = Task
        world = World(n=1, each=1)
        world.on_tick = lambda: self.loop.meter.visits == 2 and not self.loop.held and self.loop.stop()
        self.run_it(world, self.order(dress=True, squads=True))
        self.assertEqual((2, 5, False), (self.loop.run["rounds"], world.tier, server_trial.STORE.exists()))
        self.assertEqual((True, True), (self.made.dress, self.made.squads))
        self.assertNotIn("先试", self.said())

    def test_only_reminds_and_never_dresses(self):
        """单子上写了让软件抓、换编队的，在外服都不做，说一声。编队页也不去开。"""
        world = World(n=1, each=1)
        self.run_it(world, self.order(special="capture", ticket="试的", dress=True, squads=True))
        self.assertEqual(("remind", False, False), (self.made.special, self.made.dress, self.made.squads))
        self.assertIn("外服还不会替你抓", self.said())
        for who in (hunt_hands.AUTO, 2):
            port, _ = self.begin(World(n=1), self.order(who=who))
            self.assertEqual((0, 0, 0, HUNT), (port.picks, port.peeks, port.undressed, port.hands.job))
        self.make = Task
        port, _ = self.begin(World(n=1), self.order())
        self.assertEqual(2, port.picks, "国服照旧自己挑")

    def test_written_down_once_before_the_first_move(self):
        port, _loop = self.begin(World(n=1))
        port._run("read_tier")
        self.assertFalse(server_trial.STORE.exists(), "只看不算")
        with patch.object(server_trial, "_write", side_effect=OSError("满了")):
            got = port._run("set_tier", tier=1)
            self.assertEqual((False, 5), (got.ok, self.world.tier))
            self.assertIn("没记下来", got.note)
            self.world.mounted = False
            self.assertIn("没记下来", port._grab())
            self.assertIsNone(port.quick)
            self.assertTrue(all(hand.opened is False for hand in self.world.hands_up))
        self.assertTrue(port._run("set_tier", tier=1).ok)
        first = server_trial.STORE.read_text("utf-8")
        with patch.object(server_trial, "_write", side_effect=AssertionError("记过了，不再记")):
            self.assertTrue(port._run("set_tier", tier=2).ok)
            self.assertEqual("", port._grab())
        self.assertEqual(first, server_trial.STORE.read_text("utf-8"))

    def test_paid_words_in_a_fight_end_the_trip(self):
        """打着的时候看到要花钱的字：键已经松了，整趟停。不去调等级，不等他点继续，说清楚原来是哪一档。"""
        port, loop = self.begin(World(n=1, each=3))
        self.go(lambda: self.world.fought)
        port.quick.why, drives, blows = f"{ai_control.PAYING}，已经停手，请你自己看一眼。", len(self.world.drives), len(self.world.fought)
        self.go()
        self.assertEqual(("done", drives, blows, False), (loop.phase, len(self.world.drives), len(self.world.fought), self.world.keys_held()))
        self.assertIsInstance(port.fatal, BackfillEnd)
        self.assertIn(ai_control.PAYING, loop.message)
        self.assertIn("没调回「灵之星流」", loop.message)
        self.assertEqual({"xysg": 5}, hunt_loop.owed(hunt_hands.STATE), "账留着：问他做对了没有、关着的时候，都照它说原来是哪一档")

    def test_a_map_that_never_opens_is_not_knocked_at(self):
        """大地图一眼都没见过的：国服自己把地图键再按满一轮，外服一下都不多按，照没读成说。那几下不过按键以前看整屏的那一关。"""
        port, _loop = self.begin(World(n=1))
        tries = []

        def shut(hands, job):
            tries.append(1)
            job.shut_out = True
            return tier.Done(False, None, "", "按 M 打开大地图试了 3 次都不行")
        with patch.object(hunt_hands.work, "drive", shut), patch.object(hunt_hands.deaf_hands, "_press_again", side_effect=AssertionError("外服不许多按")):
            got = port._run("read_tier")
        self.assertEqual((1, False, []), (len(tries), got.ok, self.task.taps))
        self.assertIn("打开大地图试了 3 次", got.note)

    def test_neither_the_level_nor_the_team_is_known(self):
        """世界等级不动、队伍几级也不知道：先问一句，没答以前不飞也不打。国服的照旧不问。"""
        asking = lambda: loop.question is not None and loop.question.key not in hunt_hands.ANYWAY          # 单子上写了照样开始的那几句，下一拍自己就答了
        for choice, fights in (("先不打", False), ("打得过，开始", True)):
            (self.folder / "state.json").unlink(missing_ok=True)
            _port, loop = self.begin(World(n=1), self.order(tiers=False))
            self.go(asking)
            with self.subTest(choice):
                self.assertEqual(("level", [], []), (loop.question.key, self.world.flown, self.world.fought))
                self.assertIn(choice, loop.question.options)
                self.assertTrue(loop.reply(choice))
                self.go(lambda: self.world.fought)
                self.assertEqual(fights, bool(self.world.fought))
                self.assertEqual([], self.world.drives)
        self.make = Task
        (self.folder / "state.json").unlink(missing_ok=True)
        _port, loop = self.begin(World(n=1), self.order(tiers=False))
        self.go(lambda: asking() or self.world.fought)
        self.assertIsNone(loop.question)

    def test_the_real_port_hands_the_job_over(self):
        """真的端口、真的那双手：借出去的时候写着在反复打奇波，还回来就没有了。别处造的手一直空着。"""
        from src.kibo.kibo_marks import KiboMarks
        self.begin(World(n=1))
        with patch.object(KiboMarks, "shared", return_value=self.world):
            port = HuntPort(self.task, self.world.nav, self.world.state, self.world.fly, self.world.plan, self.port.land, order=self.order(), record=self.record)
        with port.hands.lent():
            self.assertEqual(HUNT, vars(self.task)["_job"])
        self.assertNotIn("_job", vars(self.task))
        with hunt_hands.RouteHands(self.task, None).lent():
            self.assertNotIn("_job", vars(self.task))


class PlainTrialTests(TrialTests):
    make, me, name = AbroadPlain, JA, "日服"

    def test_japanese_names_put_the_level_back_and_say_so(self):
        """打以前认出名字是日文的：不等他点继续，世界等级先调回去，结束那句说清楚。这一圈不算试过。"""
        world = World(n=2)
        world.on_tick = lambda: world.drives and setattr(self.task, "_foreign_names", hunt_hands.FOREIGN_NAMES)
        self.run_it(world)
        self.assertEqual((5, "done"), (world.tier, self.loop.phase))
        self.assertIn("奇波的名字是日文的", self.loop.message)
        self.assertEqual(1, self.said_right())

    def test_which_names_can_be_read(self):
        """简体的要像得上一种奇波；认错的、只有等级的不算；读懂过以后，日文的只说这一只不是。别的服不问。"""
        port, _loop = self.begin(World(n=1))
        for rows, says in ((["Lv.9"], None), (["Lv.9", "口口"], None), (["Lv.9", "小浮蝶"], True), (["Lv.9小浮蝴"], True), (["Lv.9", "ミズタマ"], False), (["蒜鳥"], False)):
            with self.subTest(rows):
                self.assertIs(says, port._name_text(rows))
        self.assertTrue(self.task._plain_names)
        self.assertIsNone(vars(self.task).get("_foreign_names"), "读懂过以后，一只看不懂的不停整趟")
        self.world.mounted = False
        for lang, plain, asked in ((JA, False, True), (JA, True, True), (TW, False, False)):
            vars(self.task).update(_game_lang=lang, _server_proof=SURE(lang), _plain_names=plain)
            port.quick = None
            with self.subTest(lang, plain=plain), patch.object(port, "_first_try", lambda: ""):
                self.assertEqual("", port._grab())
                self.assertEqual(asked, vars(port.quick).get("asks") is not None)
                self.assertEqual(asked and plain, vars(port.quick).get("knows", False))

    def test_a_japanese_name_before_any_other_ends_the_trip(self):
        port, _loop = self.begin(World(n=1))
        self.assertEqual([None, False], [port._name_text(["Lv.9", "ミズタマ"]) for _ in range(2)])
        self.assertEqual(hunt_hands.FOREIGN_NAMES, self.task._foreign_names)

    def test_how_many_unread_names_end_the_trip(self):
        """日文的数总数；说不准的要接连几只，中间读懂一只就从头数。"""
        port, _loop = self.begin(World(n=1))
        self.assertTrue(port._name_text(["小浮蝶"]))
        self.assertEqual([False] * 4, [port._strange_name(False) for _ in range(4)])
        port._name_text(["小浮蝶"])
        self.assertEqual([False] * 4 + [True], [port._strange_name(False) for _ in range(5)])
        self.assertIn("好几只奇波的名字看不懂", self.task._foreign_names)
        self.task._foreign_names = None
        port._name_text(["小浮蝶"])
        self.assertEqual([False, False], [port._strange_name(True) for _ in range(2)])
        port._name_text(["小浮蝶"])
        self.assertTrue(port._strange_name(True))
        self.assertEqual(hunt_hands.LOST_NAMES, self.task._foreign_names)

    def test_its_own_kibo_stays_in_until_a_name_is_read(self):
        """自己的奇波在外面会自己去打：还一个名字都没读懂的先收着，打着的时候也不召。读懂了、别的服，照平常。"""
        port, _loop = self.begin(World(n=1))
        port.scouted = True
        for lang, plain, kept in ((JA, False, True), (JA, True, False), (TW, False, False)):
            vars(self.task).update(_game_lang=lang, _server_proof=SURE(lang), _plain_names=plain)
            port.fight = NS(pet=False, says="没有", stowed_at=-99., call=Mock())
            port.called_at, port.loop.phase = -99., "fight"
            with self.subTest(lang, plain=plain), patch.object(hunt_hands, "ALONG", True), patch.object(type(port), "_bare_of_specials", lambda port: True), patch.object(type(port), "_near", lambda port, *more: None), \
                    patch.object(type(port), "_bring") as bring, patch.object(type(port), "_kibo_in", return_value=True) as stow, patch.object(type(port), "_pet_words", lambda port, frame: "召出奇波"):
                self.assertTrue(port._pet_ready())
                port._call_out(None, 100.)
                self.assertEqual((not kept, kept, not kept), (bring.called, stow.called, port.fight.call.called))


class WordTests(unittest.TestCase):
    """随包的词表（2026-12-31 重做）。换出来的国服字，正好是认画面、读面板要的那几个。"""

    def test_the_panel_reads_as_the_mainland_one(self):
        for text, want in ((APPLY, "启用该难度"), (NOW, "当前地图等级"), ("目前地圖等級", "目前地图等级"), ("野生奇波平均資質", "平均资质"), ("掉落獎勵", "掉落奖励"), ("完成主線任務後解鎖", "后解锁"),
                           ("復活", "复活"), ("戰鬥中無法切換地圖難度", "无法切换地图难度"), *zip(NAMES, scenes.TIER_NAMES)):
            with self.subTest(text):
                self.assertIn(want, pages.clean(text, TW))
        self.assertEqual("must", server_words.look(APPLY, TW).how)

    def test_simplified_on_the_japanese_client(self):
        """打了翻译补丁的日服：按钮、面板、等级的名字、按键提示，国服怎么写就怎么认；要按的那个是核过的。"""
        for text in ("启用该难度", "当前地图等级", "野生奇波平均资质", "敌人等级", "Lv.68 - Lv.98掉落奖励", "完成主线任务【浮光】后解锁", "战斗中无法切换地图难度", "战斗中无法调整星脉等级", "难度切换冷却中",
                     "复活", "进行反制", "进行合击", "召出奇波", "唤回奇波", "星结奇波", "退出骑乘", "冒险地图", "世界地图", "新芽山谷", "弗利斯城邦", *scenes.TIER_NAMES):
            with self.subTest(text):
                self.assertEqual("".join(text.split()), pages.clean(text, JA))
        self.assertEqual((("启用该难度",), "must"), tuple(server_words.look("启用该难度", JA)))

    def test_the_japanese_words_are_there_for_later(self):
        """日文原文也收进了小表，都来自官方文字；画面是日文的照旧不动手（servers.READS）。"""
        for text, want in (("この難易度を有効にする", "启用该难度"), ("野生のキボの平均資質", "野生奇波平均资质"), ("戦闘中はマップの難易度を切り替えできません。", "战斗中无法切换地图难度"), ("復活", "复活")):
            with self.subTest(text):
                self.assertEqual(((want,), "must"), tuple(server_words.look(text, JA)))


if __name__ == "__main__":
    unittest.main()
