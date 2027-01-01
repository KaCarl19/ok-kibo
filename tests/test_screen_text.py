"""外服的客户端，画面上却是简体的：自己打了翻译补丁（可能只翻了一半），或者把文字调成了简体（玩家 2026-12-30，日服）。

哪个服、照什么文字读，是两样。约定见 docs/spec/servers.md「服和文字分开」。没有玩家的截图，画面是照官方文字摆的。
"""
from contextlib import suppress
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import ai_control as ai_words, chest_look, game_locale as locale, game_settings, game_version, kicked, mounts, server_trial, server_words as words, servers, tested
from src.kibo.ai_control import foreign_paid, foreign_stop, paid_screen
from src.kibo.channel import pages
from src.kibo.game_launcher import LaunchPaused
from src.kibo.game_locale import canonical
from src.kibo.servers import CHEST, CN, EGG, HUNT, JA, MADE, RUN, TW, Proof
from src.tasks import AIControlTask as ai, KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask
from tests import test_foreign_hands as hands
from tests.test_foreign_hands import COLUMN, ROW_AT, SURE, box
from tests.test_server_words import BOOKS
from tests.test_tested_run import Start as Opening, TransferTests as Station

SIZE = 1920, 1080
HUD = "骑乘", "开启骑乘轮盘 长按", "召出奇波", "动作表情", "编队"
PAGES = {CN: HUD, TW: ("騎乘", "召喚出奇波", "動作表情", "編隊"), JA: ("キボに乗る", "マウント管理（長押し）", "エモート", "キボを召喚")}
VOTES = {text: CN for text in HUD}
FEW = "報酬", "強化", "難易度", "キボを召喚"


def said_in(book):
    """这个服的词表里，国服的全部叫法。"""
    return {cn for table in book["kinds"].values() for one in table.values() for cn in ([one] if isinstance(one, str) else one) if cn} | set(book["must"])


def block(text, x=.5, y=.5):
    return NS(name=text, raw_name=text, x=x * 1920 - 60, y=y * 1080 - 15, width=120, height=30)


class WordTests(unittest.TestCase):
    def test_a_word_already_in_simplified_is_itself(self):
        """人工核过的那些，国服写法也认得，和外文一样算数：手要按的、要认的全在里面。"""
        for lang in MADE:
            for cn in BOOKS[lang]["must"]:
                with self.subTest(lang=lang, cn=cn):
                    self.assertEqual(((cn,), "must"), words.look(cn, lang))
                    self.assertTrue(words.known(cn, lang))
            for text in ("神秘的蛋糕", "传送阵", "没见过的字"):
                self.assertNotEqual("must", words.look(text, lang).how, text)
            self.assertEqual((("设置",), True), (words.look("设置", lang).words, words.known("设置", lang)))

    def test_its_own_words_are_read_as_before(self):
        """词表里有的照词表：日文汉字和国服写得一样、意思不止一个的（「配置」「料理」「完成」），给的还是那几个。日文写得出、词表里又没有的，照旧不认。"""
        for lang in MADE:
            book = words.book(lang)
            for table in book.kinds.values():
                for key, cn in list(table.items())[::7]:
                    self.assertNotEqual("", words.look(key, lang).how)
        self.assertEqual({"放置", "布置"}, set(words.look("配置", JA).words))
        self.assertEqual({"料理", "烹饪"}, set(words.look("料理", JA).words))
        for text in ("防御", "切断"):               # 日服的官方原文，别的意思，词表里没有
            self.assertEqual(((), ""), words.look(text, JA))
        self.assertEqual("紊乱", canonical("混乱", JA), "日服的「混乱」是国服的「紊乱」，画面是简体的也照这样认")

    def test_a_page_in_simplified_reads_like_the_chinese_one(self):
        """国服的话放到外服的画面上，换完还是它自己（只许差标点）。旧做法日服有三十来句会改坏：「赐予」成了「赐豫」。"""
        flat = lambda text: words.fold(text, TW)
        for lang in MADE:
            for cn in {*said_in(BOOKS[lang]), "在星赐中赐予后，可获得以下提升"}:
                if any(locale.detect(piece) == TW for piece in cn):
                    continue
                got = canonical(cn, lang)
                if flat(cn) != flat(got):
                    self.fail((lang, cn, got))

    def test_riding_words_and_a_page_translated_halfway(self):
        def hud(*texts, lang):
            return mounts.flight_hud("".join(canonical(text, lang) for text in texts), allow_short=True)
        for lang in MADE:
            self.assertEqual("步行", hud(*HUD, lang=lang))
            self.assertEqual("地面", hud("起飞", "双击", "Space", "退出骑乘", lang=lang))
            self.assertEqual("空中", hud("提升高度", "Space", "降低高度", "Ctrl", lang=lang))
            for text in ("当前场景无法使用坐骑", "当前场景无法骑乘坐骑"):
                task = NS(ocr=lambda *_a, **_k: [NS(name=canonical(text, lang))], _game_lang=lang, log_info=Mock(), _feedback=Mock())
                self.assertTrue(KiboRouteTask._cannot_mount_here(task), text)
        self.assertEqual("空中", hud("提升高度", "Space", "高度ダウン", "Ctrl", lang=JA), "一半翻了，一半还是日文")
        self.assertEqual("地面", hud("離陸", "双击", "Space", "退出骑乘", lang=JA))
        self.assertEqual({"唤回奇波", "传送", "冒险地图"}, {canonical(text, JA) for text in ("キボを呼び戻す", "唤回奇波", "ワープ", "传送", "冒険マップ", "冒险地图")})

    def test_signed_out_and_dropped(self):
        """被顶下线、被查、维护、断线：简体的也说得出是哪一种。"""
        for lang in MADE:
            for case, _key, whole in kicked.REASONS:
                rows = [("退出登录", .309, .405), (whole, .499, .496)]
                look = lambda one: pages.Look(pages.read([block(text, x, y) for text, x, y in rows], *SIZE), lang=one)
                home, abroad = (pages.signed_out(look(one)) for one in (CN, lang))
                with self.subTest(lang=lang, whole=whole):
                    self.assertEqual(home and home.case, abroad and abroad.case)
            for text in ("当前连接失效，是否重试？", "重连失败，是否重试？", "网络连接失败"):
                look = pages.Look(pages.read([block(text), block("确认", .6, .68)], *SIZE), lang=lang)
                self.assertEqual("offline", pages.recognise(look).scene, text)


class PaidTests(unittest.TestCase):
    """认得的字多了，该停的仍然要停。"""
    ROWS = json.loads(Path(__file__).with_name("foreign_paid.json").read_text("utf-8"))["rows"]

    def test_everything_the_chinese_guard_stops(self):
        cases = {hands.canonical(row[0].replace("{0}", "3").replace("{1}", "3"), CN) for row in self.ROWS} | {cn for lang in MADE for cn in said_in(BOOKS[lang])}
        stopped = 0
        for cn in cases:
            for near in (False, True):
                if not paid_screen([block(cn)], near_entry=near, size=SIZE):
                    continue
                stopped += 1
                for lang in (*MADE, None):
                    self.assertTrue(foreign_paid([block(cn)], SIZE, lang, near_entry=near), (cn, lang, near))
        self.assertGreater(stopped, 150)

    def test_japanese_misread_into_simplified_is_still_paid(self):
        """日文自己的画面，一个词里只有几个字读岔成了简体（「観測」读成「観测」）：还是日文，照旧走日文转换。当成本来就是简体的，抽卡、月卡、付款就都看不出来了。"""
        for text in ("観测", "1回観测", "観测特典", "観测结果", "追忆観测", "伝书契约", "伝书契约・余韵", "决済失败"):
            for near in (False, True):
                self.assertTrue(foreign_paid([block(text)], SIZE, JA, near_entry=near), (text, near))
        self.assertEqual("重连失败", canonical("再接続失败", JA))
        for text in ("星臨者の衣装变更", "星临者の衣装变更"):          # 只有一个假名的，光数字数看不出是日文
            self.assertEqual("主角时装", canonical(text, JA))
            self.assertEqual("paid", pages.recognise(pages.Look(pages.read([block(text, .06, .04)], *SIZE), lang=JA)).scene, text)
        self.assertEqual("在星赐中赐予后，全体获得", canonical("在星赐中赐予后，全体获得", JA), "本来就是简体的不走：国、会、体两边都这么写，不算日文")

    def test_a_press_is_still_refused(self):
        plain = [block(text, .8, .6 + .05 * i) for i, text in enumerate(HUD)]
        egg = block("神秘的蛋？？", COLUMN, ROW_AT)
        at = COLUMN, ROW_AT
        for lang in MADE:
            self.assertEqual("", foreign_stop([*plain, egg], SIZE, lang, want="神秘的蛋？？", at=at))
            for more in ("购买", "充值优惠", "月卡", "抽卡", "¥120", "120円", "NT$33", "33元", "信用卡", "购买「启程行箧·轻装」礼包", "購買", "購入", "礼包", "单次观测"):
                self.assertTrue(foreign_stop([*plain, egg, block(more, .3, .3)], SIZE, lang, want="神秘的蛋？？", at=at), (lang, more))
            for rows, want in (([egg], "大半"), ([*plain, block("打开", *at)], "不是要按的字"), ([*plain, block("神秘的蛋糕", *at)], "不是要按的字"), ([block("没见过", .1, .1), block("也没见过", .2, .2)], "大半"), ([], "一个字都没")):
                self.assertIn(want, foreign_stop(rows, SIZE, lang, want="神秘的蛋？？", at=at))

    def test_what_a_box_costs(self):
        for lang in MADE:
            for text in ("消耗 20 体力", "原初之流 ×20"):
                self.assertTrue(chest_look.costs(["骑乘", text], lang))
            self.assertFalse(chest_look.costs([*HUD, "宝箱"], lang))


class ServerTests(unittest.TestCase):
    """哪个服听文件；画面上是什么文字，只管怎么读。"""

    def test_a_sure_file_is_not_doubted_for_the_text(self):
        for lang in MADE:
            for chosen in ("", lang):
                for screen in (None, CN, TW, JA):
                    self.assertEqual((lang, ""), servers.settle(chosen, SURE(lang), screen), (lang, chosen, screen))
        self.assertTrue(servers.settle("", Proof(TW, "猜的", False), CN)[1], "文件说不准的，照旧要三样一样")
        self.assertTrue(servers.settle("", SURE(CN), TW)[1], "国服的一点没动")

    def test_its_own_text_or_simplified_may_do_it(self):
        for lang, other in ((JA, TW), (TW, JA)):
            for screen in (lang, CN):
                self.assertEqual("", servers.may(lang, EGG, agreed=True, screen=screen))
                self.assertIn("要你先点头", servers.may(lang, EGG, agreed=False, screen=screen))
                with patch.dict(servers.CAN[lang], {HUNT: servers.SHUT}):
                    self.assertIn("还没做好", servers.may(lang, HUNT, agreed=True, screen=screen), "开没开放看服，不看文字")
            said = servers.may(lang, EGG, agreed=True, screen=other)
            for word in ("文字", servers.TEXTS[other], servers.TEXTS[lang], "简体"):
                self.assertIn(word, said, "说清楚是文字的缘故，不是没选对服")
            self.assertNotIn("画面上看着是", said)
            self.assertIn("还没认出", servers.may(lang, EGG, agreed=True, screen=None))

    def test_what_the_page_is_written_in(self):
        def look(*texts, proof=SURE(JA)):
            task = NS(_server_proof=proof)
            locale.observe(task, list(texts))
            return task, locale.written(task)
        cn = ("骑乘", "开启骑乘轮盘", "唤回奇波", "动作表情", "传送", "冒险地图")
        ja = ("キボに乗る", "マウント管理（長押し）", "キボを召喚", "エモート", "キボとスターリンク", "冒険マップ")
        for texts, want in ((cn, (CN,)), (ja, (JA,)), ((*cn, *ja), (JA, CN)), ((), ()), (("Lv.80", "Space"), ())):
            task, got = look(*texts)
            self.assertEqual((JA, want), (task._game_lang, got), "按哪个服读照文件")
        self.assertEqual((JA,), look(*ja, "获得", "强化")[1], "日文认岔成简体的零星几块，不算翻了一半")
        self.assertEqual((), look("公告", "背包", proof=SURE(TW))[1], "繁中服也这么写的几块字，还说不准是简体：设置的名字照它自己的写")
        self.assertEqual((CN,), look("公告", proof=SURE(CN))[1], "国服的照旧")
        self.assertEqual((JA,), look(*FEW)[1], "日服自己的画面，头一眼只读到几块字：汉字的词都像繁体，有一块假名就是日文")
        self.assertEqual((JA,), look(*FEW[:3])[1], "一块假名都没有的也是")
        self.assertEqual((TW,), look(*FEW, proof=SURE(TW))[1])


class SettingsTests(unittest.TestCase):
    def test_names_he_can_see(self):
        """开跑前请他对的设置：写他画面上看得到的那种文字。没认出来、是这个服自己文字的，一个字都不变。"""
        for lang in MADE:
            for text in ((), (lang,)):
                self.assertEqual(game_settings.abroad(lang), game_settings.abroad(lang, text))
                self.assertEqual(tested.sheet(lang), tested.sheet(lang, text))
            short, whole = game_settings.abroad(lang, (CN,))
            self.assertIn("空中骑乘快捷操作，选「长按跳跃」", short)
            for name in ("小地图锁定模式", "隐藏HUD右侧按键提示", "野外BOSS登场演出", "对比度"):
                self.assertIn(name, whole)
            for _tab, name, _want in tested.LOCAL[lang].values():
                if locale.detect(name) != CN:
                    self.assertNotIn(name, whole)
            self.assertEqual([row[:3] for row in tested.sheet(CN)], [row[:3] for row in tested.sheet(lang, (CN,))])
            self.assertIn("空中骑乘快捷操作", tested.stop_sheet(lang, (CN,)))
            self.assertIn(servers.NAMES[lang], tested.stop_sheet(lang, (CN,)))
            self.assertIn("空中骑乘快捷操作", tested.stop_mount(lang, None, (CN,)))
        both = tested.stop_sheet(JA, (JA, CN))
        for word in ("飛行騎乗ショートカット操作", "空中骑乘快捷操作", "長押しジャンプ", "长按跳跃"):
            self.assertIn(word, both, "翻了一半的，两样都写")
        from src.ui import ui_state
        for made in (ui_state.to_set, ui_state.set_words):
            self.assertEqual(made("日服"), made("日服", (JA,)))
            self.assertIn("长按跳跃" if made is ui_state.to_set else "奇波对决邀请", "".join(made("日服", (CN,))))
            self.assertNotRegex("".join(made("日服", (CN,))), "[ぁ-ヺ]")
        self.assertIn("选「長按跳躍」", tested.stop_sheet(JA, (TW,)), "日服的画面是繁体的，写繁体")
        for text in ((TW,), (JA,), (TW, CN)):          # 选国服的，多半就是因为好友的繁体名字让软件认错过服（玩家 2026-12-25）
            self.assertEqual(tested.sheet(CN), tested.sheet(CN, text), "国服的设置页只有简体")
            self.assertEqual(tested.stop_mount(CN, None), tested.stop_mount(CN, None, text))


def shown(text, lang, x, y):
    """识字读到的一块：原来的字，和软件照这个服换过的。"""
    return box(text, lang, x, y)


class RememberedTests(unittest.TestCase):
    def test_what_the_page_was_written_in_last_time(self):
        """界面没有画面可看：照上回看到的文字写设置的名字。换了服、重新选过，就不算数。"""
        from tempfile import TemporaryDirectory
        folder = Path(self.enterContext(TemporaryDirectory()))
        for name in ("SERVER", "CHOICE", "STORE"):
            self.enterContext(patch.object(game_version, name, folder / f"{name}.json"))
        game_version.note_text(JA, (CN,))
        self.assertEqual(((), False), (game_version.text(JA), game_version.SERVER.exists()), "还没认出是哪个服，不写")
        game_version.met(JA, "")
        self.assertEqual((), game_version.text(JA))
        game_version.note_text(JA, (CN,))
        self.assertEqual(((CN,), (), ()), (game_version.text(JA), game_version.text(TW), game_version.text(None)))
        stamp = game_version.SERVER.stat().st_mtime_ns
        game_version.note_text(JA, (CN,))
        game_version.note_text(JA, ())
        self.assertEqual(stamp, game_version.SERVER.stat().st_mtime_ns, "一样的不重写")
        with patch.object(game_version, "abroad_at", return_value=0.):
            game_version.met(JA, "")
        self.assertEqual((CN,), game_version.text(JA), "再认出来一回，不丢")
        game_version.met(TW, "")
        self.assertEqual(((), ()), (game_version.text(JA), game_version.text(TW)))


class PlainHands(hands.HandsCase):
    """文件确凿是外服，画面整屏简体（或者只翻了一半）：先试的那一个照样按得出去，该停的照样停。"""
    ROW = {EGG: "神秘的蛋？？", CHEST: "宝箱"}

    def plain(self, lang, job=EGG, row="", hud=HUD, **more):
        self.make(lang, job, **dict(_screen_lang=CN) | more)
        self.screen = [*(shown(text, lang, .8, .6 + .05 * i) for i, text in enumerate(hud)), shown(row or self.ROW[job], lang, COLUMN, ROW_AT)]

    def test_the_first_one_is_pressed(self):
        for lang in MADE:
            for job in (EGG, CHEST):
                for hud in (HUD, hands.HUD[lang]):              # 后一种是只翻了一半
                    with self.subTest(lang=lang, job=job, hud=hud):
                        server_trial.STORE.unlink(missing_ok=True)
                        self.plain(lang, job, hud=hud)
                        self.press()
                        self.assertEqual((["f"], 0), (self.hand.sent, server_trial.left(lang, job)))

    def test_not_pressed_when_one_thing_is_wrong(self):
        for lang in MADE:
            for name, spoil in {"要花钱的字": lambda: self.screen.append(shown("购买", lang, .1, .4)), "价钱": lambda: self.screen.append(shown("120円", lang, .4, .4)),
                                "第一行是别的": lambda: setattr(self, "screen", [*self.screen[:-1], shown("神秘的蛋糕", lang, COLUMN, ROW_AT)]),
                                **({"画面上是别的外服的文字": lambda: vars(self.task).update(_screen_lang=JA)} if lang == TW else {}),          # 确凿的日服，像繁体的就是日文
                                "什么都没认出来": lambda: setattr(self, "screen", []),
                                "没点过头": lambda: self.agreed.discard(("new_server", f"{lang}:{EGG}"))}.items():
                with self.subTest(lang=lang, name=name):
                    server_trial.STORE.unlink(missing_ok=True)
                    self.plain(lang)
                    spoil()
                    try:
                        self.press()
                    except hands.BackfillEnd:
                        pass
                    self.assertEqual(([], 1), (self.hand.sent, server_trial.left(lang, EGG)))

    def test_all_paid_words_are_looked_for_when_it_looks_traditional(self):
        """确凿的日服、票数像繁体：蛋和宝箱照做，可三种文字的付费字、价钱，有一样就一下都不按。"""
        for job in (EGG, CHEST):
            for paid in ("", "购买", "充值", "儲值", "購買", "結帳", "購入", "課金", "決済", "クレジットカード", "¥120", "120円", "NT$30"):
                server_trial.STORE.unlink(missing_ok=True)
                self.make(JA, job, _screen_lang=TW, _server_votes=dict.fromkeys(("報酬", "強化", "難易度"), TW))
                self.screen += [shown(paid, JA, .5, .5)] * bool(paid)
                with self.subTest(job=job, paid=paid):
                    try:
                        self.press()
                    except hands.BackfillEnd:
                        pass
                    self.assertEqual([] if paid else ["f"], self.hand.sent)

    def test_what_was_given(self):
        self.plain(JA)
        self.task._world_hud = lambda frame: True
        self.screen += [shown("获得", JA, .47, .3), shown("风属性奇波蛋", JA, .47, .5)]
        self.assertEqual("风属性奇波蛋", self.eyes.reward())
        self.screen = [*self.screen[:-3], shown("红果", JA, COLUMN, ROW_AT), shown("神秘的蛋？？", JA, COLUMN, ROW_AT + .04)]
        self.assertEqual(["红果", "神秘的蛋？？"], self.eyes.offers())

    def test_the_teleport_button(self):
        """玩家 2026-12-30：按钮写着「传送」，软件只照日文词表读，读不到。"""
        for lang in MADE:
            self.plain(lang)
            self.task._feedback, self.task.log_info = Mock(), Mock()
            for text, unlit in (("传送", False), ("追踪", True), ("取消追踪", True)):
                self.screen = [shown(text, lang, .83, .926)]
                self.assertIs(unlit, KiboRouteTask._not_lit(self.task, self.task.next_frame()), text)
            self.task._feedback.assert_not_called()
            self.task.log_info.assert_not_called()
            for text in ("购买", "¥120", "充值", "NT$33"):
                self.screen = [shown(text, lang, .83, .926)]
                with self.assertRaisesRegex(RuntimeError, "没有点"):
                    KiboRouteTask._not_lit(self.task, self.task.next_frame())

    def test_the_map_is_not_touched_while_money_is_on_it(self):
        for lang in MADE:
            self.plain(lang)
            KiboRouteTask._guard_foreign_map_input(self.task)
            for text in ("购买", "充值优惠", "月卡", "¥120", {JA: "観測結果", TW: "儲值"}[lang]):
                self.screen = [shown("骑乘", lang, .8, .6), shown(text, lang, .4, .4)]
                with self.subTest(lang=lang, text=text), self.assertRaises(LaunchPaused):
                    KiboRouteTask._guard_foreign_map_input(self.task)


FORCE = "force_server"


class ForcedTests(hands.HandsCase):
    """主人 2026-12-30：「允许玩家强制切换服务器，玩家打了补丁」。只管认字和飞，不松别的。"""

    def forced(self, chosen=CN, lang=JA, job=EGG, nod=True, **more):
        self.enterContext(patch.object(game_version, "chosen", return_value=chosen))
        self.agreed.discard((FORCE, f"{chosen}:{lang}"))
        if nod:
            self.agreed.add((FORCE, f"{chosen}:{lang}"))
        self.make(lang, job, **dict(_game_lang=chosen, _screen_lang=CN, _server_proof=SURE(lang)) | more)

    def wrong(self):
        self.task.log_info.reset_mock()
        return KiboRouteTask._wrong_server(self.task), [call.args[0] for call in self.task.log_info.call_args_list]

    def test_stops_and_says_there_is_another_way(self):
        for chosen, lang in ((CN, JA), (TW, JA), (CN, TW), (JA, TW)):
            self.forced(chosen, lang, nod=False)
            stops, (said,) = self.wrong()
            self.assertTrue(stops)
            for word in (f"你选的是{servers.NAMES.get(chosen, '国服')}", f"开着的游戏是{servers.NAMES[lang]}", "是哪个服", "我知道，就按我选的跑", "再点开始"):
                self.assertIn(word, said)

    def test_he_said_he_knows(self):
        """点过的记住这一对：换了选的、换了游戏，都重新问。"""
        self.forced()
        stops, (said,) = self.wrong()
        self.assertFalse(stops)
        self.assertEqual("玩家强制按国服跑，游戏文件认出是日服", said)
        self.assertEqual(CN, game_version.forced(JA))
        for chosen, lang in ((TW, JA), (CN, TW)):
            with patch.object(game_version, "chosen", return_value=chosen):
                self.assertEqual("", game_version.forced(lang))
                self.task._server_proof = SURE(lang)
                self.assertTrue(self.wrong()[0], (chosen, lang))
        with patch.object(game_version, "chosen", return_value=""):
            self.assertEqual("", game_version.forced(JA))

    def test_only_the_window_may_say_so(self):
        """手机、外面的 AI、定时开跑都不在界面那条线上：替不了他点。"""
        import threading
        from src.kibo import consent
        caught = []

        def agree():
            try:
                consent.agree(FORCE, "zh-CN:ja")
            except PermissionError as error:
                caught.append(error)
        line = threading.Thread(target=agree)
        line.start()
        line.join()
        self.assertEqual(1, len(caught))

    def test_reading_goes_his_way_and_the_page_still_counts(self):
        """照他选的读；画面上真冒出来的日文、繁体那几块，照文件说的服读。"""
        class Parent:
            def fix_texts(self, boxes):
                return boxes

        class Task(locale.LocaleOCR, Parent):
            pass
        for chosen in (CN, TW):
            task = Task()
            vars(task).update(_server_proof=SURE(JA))
            with patch.object(game_version, "chosen", return_value=chosen):
                rows = [NS(name=text) for text in ("骑乘", "传送", "謎のタマゴ？？", "銀の宝箱", "ワープ", "漫遊記", "傳送")]
                task.fix_texts(rows)
            self.assertEqual((chosen, ["骑乘", "传送", "神秘的蛋？？", "银质宝箱", "传送", "游记", "传送"]), (task._game_lang, [row.name for row in rows]))

    def test_a_dropped_line_is_still_read_when_he_picked_the_other_one(self):
        """选的日服、文件是繁中服，画面也是繁体的：断线那几句照繁中服读。照日文转一遍，「重新連接」成了「重新联接」，断线认成别的弹窗。"""
        class Parent:
            def fix_texts(self, boxes):
                return boxes

        class Task(locale.LocaleOCR, Parent):
            pass
        for text in ("目前連接失效，是否重試？", "網路連接失敗", "重新連接", "重連失敗"):
            task = Task()
            vars(task).update(_server_proof=SURE(TW))
            with patch.object(game_version, "chosen", return_value=JA):
                task.fix_texts([NS(name=one) for one in ("騎乘", "編隊", "召喚出奇波", "傳送")])
                rows = [block(text), block("確認", .6, .68)]
                task.fix_texts(rows)
            self.assertEqual("offline", pages.recognise(pages.Look(pages.read(rows, *SIZE), lang=TW)).scene, text)

    def test_paid_words_are_never_looser(self):
        """文件说是外服的，不管他选了什么：日文、繁体、简体的付费字，三种钱，都拦；认不出就不动的几处照外服。"""
        for chosen, lang in ((CN, JA), (TW, JA), (CN, TW), (JA, TW)):
            self.forced(chosen, lang)
            for text in ("購入", "チャージ特典", "漫遊記追憶", "プレミアム", "購買", "儲值", "訂閱", "結帳", "购买", "充值", "¥120", "120円", "NT$33", "33元", "TWD 330", "クレジットカード", "信用卡"):
                self.screen = self.world(shown(text, CN, .5, .5))
                with self.subTest(chosen=chosen, lang=lang, text=text), self.assertRaises(LaunchPaused):
                    KiboRouteTask._guard_foreign_map_input(self.task)
                self.assertTrue(foreign_paid([shown(text, CN, .5, .5)], SIZE, server_trial.paid_in(self.task)), text)
            self.screen = []
            with self.assertRaises(LaunchPaused):
                KiboRouteTask._guard_foreign_map_input(self.task)
            self.assertIsNone(server_trial.paid_in(self.task), "两个服的付费字都查")
            self.assertFalse(KiboRouteTask._wants_catch(self.task))
            self.assertFalse(hands.clear_hands.allowed(self.task))
            with self.task._lent_hands(), self.assertRaises(ValueError):
                self.task._execute("key", {"key": "f"}, None)
            self.assertEqual([], self.hand.sent)

    def test_nothing_is_pressed_with_any_of_these_up(self):
        """强制以后，要按的那一行明明白白认得，画面上又冒出商城、充值、月卡、抽卡、价钱、要消耗东西、被顶下线，或者只认出一块、一块都没有：简体、它自己的文字、混着的，一下都不按。"""
        self.enterContext(patch.multiple(kicked, _held=None, _told=None, _said=kicked._said, _left=None, _going=None))          # 见过被顶下线会一直拦着，不能带到别的测试里
        bad = {"商城": ("礼包",), "充值": ("充值优惠",), "月卡": ("签订后立即获得：",), "抽卡": ("观测一次",), "价钱": ("120円",), "付款": ("支付失败",),
               "要消耗": ("今日原初之流购买次数已用完",), "被顶": ("退出登录", "重复登录")}
        places = {"退出登录": (.309, .405), "重复登录": (.499, .496)}
        for chosen, lang in ((CN, JA), (TW, JA), (CN, TW), (JA, TW)):
            own = lambda cn: BOOKS[lang]["must"].get(cn, [cn])[0]
            for write in (lambda cn, i: cn, lambda cn, i: own(cn), lambda cn, i: cn if i % 2 else own(cn)):
                world = [shown(write(cn, i), lang, .8, .6 + .05 * i) for i, cn in enumerate(("骑乘", "召出奇波", "编队"))]
                row = shown(write("神秘的蛋？？", 1), lang, COLUMN, ROW_AT)
                for name, rows in {**{name: [*world, row, *(shown(write(cn, i), lang, *places.get(cn, (.45, .3))) for i, cn in enumerate(words))] for name, words in bad.items()},
                                   "只认出一块": [row], "一块都没有": [], "平常": [*world, row]}.items():
                    with self.subTest(chosen=chosen, lang=lang, name=name, row=row.raw_name, rows=[one.raw_name for one in rows]):
                        server_trial.STORE.unlink(missing_ok=True)
                        self.forced(chosen, lang)
                        self.screen = rows
                        with suppress(hands.BackfillEnd, LaunchPaused):
                            self.eyes.take()
                        self.assertEqual((["f"], 0) if name == "平常" else ([], 1), (self.hand.sent, server_trial.left(lang, EGG)))

    def test_the_title_page_is_left_to_him(self):
        """强制按国服跑，画面又是简体的「开始旅程」：文件说是外服的，照旧不替他点，不替他进游戏。"""
        from src.kibo.game_launcher import refusal
        for lang in MADE:
            self.forced(CN, lang)
            self.assertEqual((None, False), KiboRouteTask._title_entry(self.task, self.task.next_frame(), [shown("开始旅程", CN, .5, .87)]))
            self.assertIn("不会替你点", refusal(SURE(lang), CN, CN, opened=True))

    def test_what_is_open_goes_by_the_file(self):
        """捡蛋这些开没开放看游戏文件：关着的，强制按国服跑也不开，说清楚为什么；能先试一个的照样只试一个。"""
        self.forced(CN, JA, HUNT)
        with patch.dict(servers.CAN[JA], {HUNT: servers.SHUT}):
            said = server_trial.why(self.task, HUNT)
        for word in ("日服现在还不能反复打奇波", "照国服跑", "游戏文件"):
            self.assertIn(word, said)
        self.assertEqual([], self.hand.sent)
        for chosen in (CN, TW):
            server_trial.STORE.unlink(missing_ok=True)
            self.forced(chosen, JA)
            self.screen = [*(shown(text, CN, .8, .6 + .05 * i) for i, text in enumerate(HUD)), shown("神秘的蛋？？", CN, COLUMN, ROW_AT)]
            self.agreed.discard(("new_server", "ja:egg"))
            self.assertIn("要你先点头", server_trial.why(self.task, EGG))
            self.agreed.add(("new_server", "ja:egg"))
            self.assertEqual("", server_trial.why(self.task, EGG))
            self.eyes.take()
            self.assertEqual((["f"], 0), (self.hand.sent, server_trial.left(JA, EGG)))
            self.assertIn("做完了", server_trial.rest(self.task, EGG))
            self.eyes.take()
            self.assertEqual(["f"], self.hand.sent, "先试的那一个用掉了")
        self.forced(CN, JA, nod=False)
        self.assertIn("你选的是国服，游戏文件是日服", server_trial.why(self.task, EGG), "没点过的照旧不动")

    def test_ground_goes_by_the_file(self):
        """地形、点位、城里能不能进，照游戏文件是哪个版本挑，不照他选的。"""
        for name in ("CHOICE", "SERVER"):
            getattr(game_version, name).unlink(missing_ok=True)
        game_version.choose(CN)
        game_version.met(JA, "")
        self.assertEqual((CN, CN, (CN, JA)), (game_version.chosen(), game_version.server(), game_version.clash()), "没点过的照旧")
        self.agreed.add((FORCE, "zh-CN:ja"))
        self.assertEqual((CN, JA), (game_version.chosen(), game_version.server()))
        game_version.choose("")
        self.assertEqual(((), None), (game_version.clash(), game_version.server()))
        self.forced()
        self.assertEqual(JA, KiboRouteTask._foreign(self.task))
        with patch.object(game_version, "ground", return_value="unknown") as ground, patch("src.kibo.exact_ground.ground_for", return_value=NS(data=NS(version="1"))):
            self.assertEqual("abroad", KiboRouteTask._ground_by_age(self.task, "xysg", 15.)[1])
        ground.assert_called_with(JA)

    def test_the_file_is_not_forgotten(self):
        """按国服读着，不能把「玩的是国服」记下来：地形、统计都看那一条。"""
        self.forced()
        game_version.met(JA, "")
        self.task._met_home = False
        with patch("ok.BaseTask.fix_texts", lambda task, boxes: boxes), patch.object(ai, "_met") as met:
            self.task.fix_texts([shown("骑乘", CN, .5, .5)])
        self.assertNotIn(CN, [call.args[0] for call in met.call_args_list])


class WholeWayTests(unittest.TestCase):
    """日服、画面简体：开大地图 → 选点 → 点「传送」→ 落地 → 收奇波 → 上坐骑，一步一步走真的代码；假的只有画面、认字、键鼠（玩家 2026-12-30 停在「传送」那一步，两趟一段都没飞成）。"""
    rest, centre, state = Station.rest, Station.centre, Station.state

    def setUp(self):
        Station.setUp(self)
        del vars(self.task)["_map_title_visible"]
        vars(self.task).update(_game_lang=JA, _screen_lang=CN, _server_votes={}, _server_proof=SURE(JA), _mount_fail_streak=0, _in_combat=lambda: False, _mounted=lambda: self.up,
                               _align_mount_camera=Mock(return_value=0.), _level_camera=Mock(), _tap=self.tap, _flight_rates=NS(model="吊挂"), _known=lambda boxes, frame: False)
        self.enterContext(patch.object(game_version, "SERVER", Path("没有这个文件")))
        self.shows = lambda at: at                      # 面板上写的名字
        self.up, self.out, self.taps, self.paid, self.words = False, True, [], (), ("冒险地图", "世界地图", "传送", "唤回奇波", "退出骑乘")

    key = Station.key

    def tap(self, name, *_args, **_more):
        self.taps.append(name)
        self.out = self.out and name != "z"
        self.up = self.up or name == "space"

    def click(self, x, y, **more):
        KiboRouteTask._guard_foreign_map_input(self.task)           # 真的点以前要看整屏
        Station.click(self, x, y, **more)

    def read(self, *part, frame=None, **more):
        """画面上的字，照位置放好，读哪一块给哪一块。"""
        title, world, go, back, off = self.words
        rows = [("骑乘", .9, .62), ("开启骑乘轮盘 长按", .9, .66), (back if self.out else "召出奇波", .9, .7), ("编队", .9, .74)]
        if self.up:
            rows = [("提升高度", .9, .62), ("Space", .95, .62), ("降低高度", .9, .66), (off, .9, .7)]
        if self.open:
            rows = [(title, .1, .04), (world, .92, .95)]
        if self.at:
            rows += [(self.shows(self.at), .87, .06), (go, .87, .926)]
        left, top, right, low = part or (0., 0., 1., 1.)
        got = []
        for text, x, y in (*rows, *self.paid):
            if left <= x <= right and top <= y <= low:
                got.append(NS(name=canonical(text, JA), raw_name=text, x=x * 200 - 4, y=y * 100 - 1, width=8, height=2, confidence=.99))
        return got

    def fly(self):
        with patch.object(module, "FAR_TRANSFER_M", 3000):
            self.assertTrue(self.task._transfer(self.route, self.state, force=True))
        self.assertTrue(self.task._mount())

    def test_all_the_way(self):
        self.fly()
        self.assertEqual(["站0"], self.clicked)
        self.assertEqual(["z", "space"], self.taps, "先把奇波收回来，再召坐骑，一回就骑上")
        self.assertNotIn("没认出来", self.task.everything)
        self.assertEqual("空中", self.task._wheel_hud())

    def test_translated_halfway(self):
        self.words = "冒険マップ", "世界地图", "ワープ", "キボを呼び戻す", "退出骑乘"
        self.test_all_the_way()

    def test_another_name_in_simplified_is_not_pressed(self):
        """画面是简体的，面板上的名字也是简体、却不是要去的那一处：不点「传送」，和国服一样。旧约定外服一律靠位置认。"""
        self.shows = lambda at: "别处的驿站"
        with self.assertRaisesRegex(Exception, "别处的驿站"):
            self.fly()
        self.assertEqual(([], []), (self.clicked, self.taps))

    def test_a_name_still_in_japanese_goes_by_the_place(self):
        """汉化没翻到的名字：对不了字，照位置认。只有一个假名的也算外文。"""
        for name in ("芽吹の谷", "ワープポイント"):
            self.shows = lambda at, name=name: name
            with self.subTest(name):
                self.fly()
                self.assertEqual(["站0"], self.clicked)
            self.doCleanups()
            self.setUp()

    def test_a_dark_station_is_not_pressed(self):
        self.words = "冒险地图", "世界地图", "追踪", "唤回奇波", "退出骑乘"
        with self.assertRaises(module.NoStation):
            self.fly()
        self.assertEqual(([], []), (self.clicked, self.taps))

    def test_money_anywhere_stops_it(self):
        for text in ("购买", "¥120", "充值优惠", "観測結果", "120円"):
            self.paid = ((text, .5, .5),)
            with self.subTest(text), self.assertRaises(LaunchPaused):
                self.fly()
            self.assertEqual([], self.clicked)
            self.doCleanups()
            self.setUp()


class OpeningTests(unittest.TestCase):
    """从点开始走到起飞以前，_run_route 走真的。"""
    go, why, setUp_ = Opening.go, Opening.why, Opening.setUp

    def setUp(self):
        self.setUp_()
        self.chosen, self.text, self.agreed = "", CN, set()
        from src.kibo import consent
        for one in (patch.object(game_version, "chosen", lambda: self.chosen), patch.object(game_version, "SERVER", self.folder / "game_server.json"), patch.object(module, "own_running", lambda: SURE(JA)),
                    patch.object(module, "korean_here", return_value=""), patch.object(KiboRouteTask, "_leave_title", lambda task: True), patch.object(ai, "_met", lambda lang: game_version.met(lang, "")),
                    patch.object(consent, "given", lambda kind, who="": (kind, who) in self.agreed)):
            self.enterContext(one)

    def enter(self, task, *args, **more):
        ai.know_server(task, SURE(JA))
        locale.observe(task, list(PAGES[self.text]))

    def task(self, **config):
        from tests.test_tested_run import Task
        task = Task(**config)
        if not self.back:
            task.ocr = lambda *_a, **_k: [NS(name=text, x=1, y=1, width=60, height=20, confidence=.99) for text in PAGES[self.text]]
            read = task.ocr
            task.ocr = lambda *a, **k: (locale.observe(task, [one.name for one in read()]), read())[1]
        return task

    def test_the_first_lines_and_the_sheet_he_can_read(self):
        """日服、画面简体：请他对的三样写简体的名字；日志开头写着哪个服、什么文字；首页以后也照这个写。"""
        for self.back in (True, False):
            self.notes = tested.Notes(self.folder / f"{self.back}.json")
            on, task = self.go(self.task())
            self.assertFalse(on)
            self.assertEqual(tested.stop_sheet(JA, (CN,)), self.why(task))
            self.assertNotIn("ミニマップ", self.why(task))
            on, task = self.go(self.task())
            self.assertEqual((True, ""), (on, self.why(task)))
            self.assertIn("玩的是哪个服：日服（游戏文件：试的）。画面上的文字：简体中文（照画面上的字数出来的）", task.everything)
            self.assertEqual((CN,), game_version.text(JA))

    def test_the_names_wait_for_the_text(self):
        """头一眼只有英文、数字的：先不说要改哪几项，等看出画面上是什么文字再说，免得写一串他看不到的日文。最晚到开头那一行。"""
        self.notes.check("aaaa1111")
        task = self.task()
        vars(task).update(_feedback_sessions={}, _game_lang=JA, _server_proof=SURE(JA), _server_votes={}, _screen_lang=None)
        with patch("ok.BaseTask.fix_texts", lambda task, boxes: boxes), patch.object(ai, "use_digits"):
            task.fix_texts([NS(name="Loading")])
            self.assertEqual("", task.everything)
            task.fix_texts([NS(name=text) for text in HUD])
        self.assertIn("空中骑乘快捷操作", task.everything)
        self.assertNotRegex(task.everything, "[ぁ-ヺ]")
        task = self.task()
        vars(task).update(_feedback_sessions={}, _game_lang=JA, _server_proof=SURE(JA), _server_votes={}, _screen_lang=None)
        task.words = []
        KiboRouteTask._say_server(task)
        self.assertIn("飛行騎乗ショートカット操作", task.everything, "一直没看出来的，照这个服自己的写")

    def test_text_it_cannot_read_is_said_to_be_the_text(self):
        """繁中服、画面是日文的：说清楚是文字的缘故。日服像繁体的当日文，不说这句。"""
        self.assertIn("游戏里的文字是日文", servers.unread(TW, JA))
        self.text = TW
        self.notes.check("aaaa1111")
        for self.back in (True, False):
            on, task = self.go(self.task())
            self.assertTrue(on, "跑图照旧，能认多少认多少")
            self.assertEqual([], [text for text in task.loud if "这是文字的缘故" in text])

    def test_a_few_words_at_first_are_not_another_text(self):
        """日服自己的文字，头一眼只读到几块、多半是汉字：不许弹「游戏里的文字是繁体中文」。"""
        self.text = "头几块"
        self.notes.check("aaaa1111")
        with patch.dict(PAGES, {self.text: FEW}):
            for self.back in (True, False):
                on, task = self.go(self.task())
                self.assertTrue(on)
                self.assertEqual([], [text for text in task.loud if "这是文字的缘故" in text])
                self.assertIn("画面上的文字：日文", task.everything)
                self.assertEqual((JA,), game_version.text(JA))

    def test_his_choice_against_the_file(self):
        """没点过「就按我选的跑」：停下说清楚，一个键都不按。点过的往下走，日志写明白。"""
        self.chosen = CN
        self.notes.check("aaaa1111")
        for self.back in (True, False):
            self.agreed = set()
            on, task = self.go(self.task())
            self.assertFalse(on)
            self.assertIn("就按我选的跑", self.why(task))
            self.assertIsNone(vars(task)["_child"], "助手都没叫")
            self.agreed = {(FORCE, "zh-CN:ja")}
            on, task = self.go(self.task())
            self.assertEqual((True, "", CN), (on, self.why(task), task._game_lang))
            self.assertIn("玩家强制按国服跑，游戏文件认出是日服", task.everything)
            self.assertIn("玩的是哪个服：日服（游戏文件：试的，设置里选的是国服）", task.everything)


class LineTests(hands.HandsCase):
    def test_first_line_of_the_log(self):
        """日志开头一行：哪个服、画面是什么文字、各是怎么认出来的。"""
        for facts, words_ in ((dict(_game_lang=JA, _screen_lang=CN, _server_votes=VOTES), ("日服", "试的", "简体中文")), (dict(_game_lang=JA, _screen_lang=JA), ("日服", "日文")),
                              (dict(_game_lang=JA, _screen_lang=None), ("日服", "还没认出来")), (dict(_game_lang=CN, _screen_lang=CN, _server_proof=None), ("国服", "简体中文")),
                              (dict(_game_lang=None, _screen_lang=None, _server_proof=None), ("还没认出来",))):
            self.make(JA, RUN, **facts)
            said = server_trial.line(self.task)
            for word in words_:
                self.assertIn(word, said)
        with patch.object(game_version, "chosen", return_value=JA):
            self.make(JA, RUN)
            self.assertIn("设置里选的", server_trial.line(self.task))


if __name__ == "__main__":
    unittest.main()
