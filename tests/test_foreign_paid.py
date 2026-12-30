"""外服的付费护栏和断线框：国服会拦的每一句，两个服的官方原文都要拦得住；不该拦的不拦；看不准的不许动手。

原文在 foreign_paid.json，按字段从游戏自己的文字表里对出来的，没有外服的真画面。约定见 docs/spec/servers.md。
"""
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo import ai_control as ai, kicked
from src.kibo.ai_control import COSTS, foreign_paid, foreign_stop, paid_screen
from src.kibo.channel import lost, pages
from src.kibo.game_locale import canonical
from src.kibo.servers import CN, JA, KO, MADE, NOT_MADE, TW

SIZE = 1920, 1080
DATA = json.loads(Path(__file__).with_name("foreign_paid.json").read_text("utf-8"))
SERVERS = TW, JA


def filled(text):
    return re.sub(r"\{\d+\}|%s", "3", text)


def box(text, x=.5, y=.5, name=None):
    return NS(name=text if name is None else name, raw_name=text, x=x * 1920 - 60, y=y * 1080 - 15, width=120, height=30)


class Words:
    """假的词表：给什么认什么。"""
    def __init__(self, **table):
        self.table = {text: (how, words) for text, (how, *words) in table.items()}

    def look(self, text, lang, kind=None):
        how, words = self.table.get("".join(text.split()), ("", ()))
        return NS(words=tuple(words), how=how)

    def known(self, text, lang):
        return bool(self.look(text, lang).words) or text.strip().isdigit() or len(text.strip()) == 1

    @property
    def both(self):
        return dict(look=self.look, known=self.known)


NOTHING = Words()
SHOWN = {TW: ("騎乘", "編隊", "傳送"), JA: ("騎乗", "編成", "ワープ")}          # 骑乘、编队、传送
PLAIN = Words(**{text: ("must", cn) for row in SHOWN.values() for text, cn in zip(row, ("骑乘", "编队", "传送"))})


def screen(lang, *more):
    ride, team, go = SHOWN[lang]
    return [box(ride, .9, .6), box(team, .9, .7), box(go, .87, .92), *more]


class PaidTests(unittest.TestCase):
    def test_nothing_the_chinese_guard_stops_gets_through(self):
        """光靠原字和转成国服的字就要全拦住，不靠词表：词表认错了、没认出来，也漏不出去。"""
        for i, lang in enumerate(SERVERS, 1):
            self.assertTrue(all(row[i] for row in DATA["rows"]), "每一句都要有原文")
            for cn, *texts in DATA["rows"]:
                for text in map(filled, texts[i - 1]):
                    for near in (False, True):
                        for at in ((.5, .5), (.06, .04)):
                            if not paid_screen([box(filled(cn), *at)], near_entry=near, size=SIZE):
                                continue
                            for one in (lang, None):                    # 还没认出是哪个服的也要拦
                                with self.subTest(cn=cn, text=text, near=near, at=at, lang=one):
                                    self.assertTrue(foreign_paid([box(text, *at)], SIZE, one, near_entry=near, look=NOTHING.look))

    def test_the_list_itself_is_what_the_chinese_guard_stops(self):
        for cn, *_ in DATA["rows"]:
            with self.subTest(cn):
                self.assertTrue(paid_screen([box(filled(cn), .06, .04)], size=SIZE) or paid_screen([box(filled(cn))], size=SIZE))

    def test_words_that_only_look_like_it(self):
        for lang, texts in DATA["fine"].items():
            for text in map(filled, texts):
                with self.subTest(text):
                    self.assertEqual("", foreign_paid([box(text)], SIZE, lang, look=NOTHING.look))
        for lang, texts in ((JA, ("謎のタマゴ？？", "銀の宝箱", "獲得", "パーティ募集")), (TW, ("神秘的蛋？？", "銀質寶箱", "角色皮膚預覽"))):
            for text in texts:
                with self.subTest(text):
                    self.assertEqual("", foreign_paid([box(text)], SIZE, lang, look=NOTHING.look))

    def test_two_blocks_side_by_side_do_not_make_a_word(self):
        """两块挨着，中间碰巧拼出「観測」「購入」「訂閱」的不算。长的词拆成两块还是要认得。"""
        for lang, parts in ((JA, ("主観", "測定")), (JA, ("素材購", "入荷")), (TW, ("採購", "入口")), (TW, ("可預訂", "閱讀"))):
            self.assertEqual("", ai.own_paid(parts, lang), parts)
        self.assertEqual("", foreign_paid([box("主観"), box("測定")], SIZE, JA, look=NOTHING.look))
        for lang, parts in ((JA, ("プレミアム", "を解放")), (TW, ("NT$", "33"))):
            with self.subTest(parts):
                self.assertTrue(foreign_paid([box(part) for part in parts], SIZE, lang, look=NOTHING.look))

    def test_a_word_cut_in_pieces(self):
        """哪一块单看都不像，拼起来才是。短的词，只有切出单个字来的才拼。"""
        for lang, parts in ((JA, ("プレミ", "アム")), (JA, ("購", "入")), (JA, ("ガ", "チャ")), (TW, ("飛信", "訂約")), (TW, ("購", "買"))):
            boxes = [box(part) for part in parts]
            for one in (lang, None):
                with self.subTest(parts=parts, lang=one):
                    for part in boxes:
                        self.assertEqual("", foreign_paid([part], SIZE, one, look=NOTHING.look), "单看不像，这条才查得到拼起来的")
                    self.assertTrue(foreign_paid(boxes, SIZE, one, look=NOTHING.look))
                    self.assertTrue(foreign_stop(screen(lang, *boxes), SIZE, one, **PLAIN.both))

    def test_prices(self):
        for lang, texts in ((JA, ("¥120", "120円", "￥1,220")),
                            (TW, ("NT$33", "NT$ 1,090", "HK$38", "33元"))):
            for text in texts:
                with self.subTest(text):
                    self.assertTrue(foreign_paid([box(text)], SIZE, lang, near_entry=True, look=NOTHING.look))
        pay = {JA: (("お支払い方法を選択",), ("クレジットカード",), ("クレ", "ジットカード"), ("JPY 1200",)), TW: (("結帳",), ("結", "帳"), ("信用卡",), ("TWD 330",), ("TWD", "330"), ("HKD38",))}
        for lang, parts in ((lang, parts) for lang, rows in pay.items() for parts in rows):
            with self.subTest(parts):          # 另外弹出来的付款页上才有的，游戏自己的文字表里没有
                self.assertTrue(foreign_paid([box(part) for part in parts], SIZE, lang, near_entry=True, look=NOTHING.look))
        self.assertIsNone(paid_screen([box("信用卡"), box("JPY100")], size=SIZE), "国服一个字都没改")
        for text in ("Lv.10", "1/3", "1,500", "支援", "払い戻し不要", "カード", "信用", "帳號"):
            for lang in (TW, JA):
                self.assertEqual("", foreign_paid([box(text)], SIZE, lang, look=NOTHING.look), text)

    def test_any_meaning_in_the_word_list_counts(self):
        """分不清是哪个意思，有一个是付费就拦。"""
        both = Words(ひみつ=("whole", "升级", "游记等级提升"), 秘密=("part", "观测"))
        self.assertTrue(foreign_paid([box("ひみつ")], SIZE, JA, look=both.look))
        self.assertTrue(foreign_paid([box("秘密")], SIZE, TW, look=both.look))
        self.assertEqual("", foreign_paid([box("ひみつ")], SIZE, JA, look=Words(ひみつ=("whole", "升级")).look))

    def test_the_raw_text_is_used_not_what_the_framework_made_of_it(self):
        self.assertTrue(foreign_paid([box("購買", name="只丘")], SIZE, TW, look=NOTHING.look))
        self.assertTrue(foreign_paid([NS(name="購買", x=0, y=0, width=9, height=9)], SIZE, TW, look=NOTHING.look), "没有原字的看现在的字")

    def test_the_menu_entry_is_let_through_only_before_a_press(self):
        for lang, entries in ((TW, ("商城", "觀測", "遊記")), (JA, ("ショップ", "観測", "漫遊記", "ショッブ"))):
            for entry in entries:
                menu = [box(entry, .83, .07)]
                with self.subTest(entry):
                    self.assertEqual("", foreign_paid(menu, SIZE, lang, near_entry=True, look=NOTHING.look))
                    self.assertTrue(foreign_paid(menu, SIZE, lang, look=NOTHING.look))
                    self.assertTrue(foreign_paid([box(entry, .06, .04)], SIZE, lang, near_entry=True, look=NOTHING.look), "写在左上角就是那一页")
                    self.assertTrue(foreign_paid([*menu, box({TW: "購買", JA: "購入"}[lang])], SIZE, lang, near_entry=True, look=NOTHING.look))

    def test_without_the_word_list_it_is_not_sure(self):
        with patch.object(ai, "_words", return_value=None):
            self.assertTrue(foreign_paid([box("傳送")], SIZE, TW))
            self.assertTrue(foreign_stop(screen(TW), SIZE, TW))

    def test_what_is_said_is_plain(self):
        for said in (foreign_paid([box("購買")], SIZE, TW, look=NOTHING.look), *(foreign_stop(boxes, SIZE, TW, **PLAIN.both) for boxes in ([], [box("哪個")]))):
            self.assertRegex(said, "^[㐀-鿿，。]+$")

    def test_the_old_guard_knows_the_missing_japanese_and_the_rest(self):
        for text in ("決済失敗", "プレミアムを解放", "契約特典を受け取る", "契約", "3回の観測で", "期間限定：3", "星願家居", "角色造型", "星臨者造型", "首儲"):
            for near in (False, True):
                with self.subTest(text=text, near=near):
                    self.assertTrue(paid_screen([box(text)], near_entry=near, size=SIZE))
        for text in ("決済失敗", "契約特典を受け取る"):                      # 没有原字、只剩转过的
            self.assertTrue(paid_screen([NS(name=canonical(text, JA), x=0, y=0, width=9, height=9)], size=SIZE), text)

    def test_costs(self):
        for lang, texts in ((TW, ("消耗200點原初之流",)), (JA, ("スタミナ20を消費", "原初の潮 ×20"))):
            for text in texts:
                self.assertTrue(any(word in "".join(text.split()) for word in COSTS[lang]), text)
        self.assertEqual(set(MADE), set(COSTS))


class StopTests(unittest.TestCase):
    def stop(self, boxes, lang=TW, words=PLAIN, **more):
        return foreign_stop(boxes, SIZE, lang, **words.both, **more)

    def test_an_ordinary_screen_goes_through(self):
        for lang in SERVERS:
            with self.subTest(lang):
                self.assertEqual("", self.stop(screen(lang), lang))
                self.assertEqual("", self.stop(screen(lang), lang, want=("传送",), at=(.87, .92)))
                self.assertEqual("", self.stop(screen(lang), lang, want="传送", at=(.87, .92)))
                self.assertEqual("", self.stop(screen(lang), lang, want=("传送", "追踪")))
                self.assertEqual("", self.stop(screen(lang), None), "没认出是哪个服，画面没有不对的")

    def test_korean_is_never_touched(self):
        self.assertEqual(NOT_MADE, self.stop(screen(TW), KO))
        self.assertEqual(NOT_MADE, self.stop(screen(TW), KO, want=("传送",), at=(.87, .92)))

    def test_nothing_read(self):
        for boxes in ([], [box("")], [box("  ")]):
            self.assertTrue(self.stop(boxes))

    def test_paid(self):
        for lang, text in ((JA, "購入"), (TW, "購買")):
            self.assertTrue(self.stop(screen(lang, box(text)), lang))

    def test_the_shop_entry_of_the_menu_does_not_stop_it(self):
        for lang, entry in ((TW, "商城"), (JA, "ショップ")):
            self.assertEqual("", self.stop(screen(lang, box(entry, .83, .07)), lang))
            self.assertTrue(self.stop(screen(lang, box(entry, .87, .90)), lang, want=("传送",), at=(.87, .92)), "离入口太近不按")

    def test_a_screen_it_cannot_read(self):
        self.assertTrue(self.stop([box("傳送"), box("哪個"), box("這個")]), "只认得一块")
        self.assertTrue(self.stop([box("12"), box("F"), box("哪個")]), "光有数字和键帽，不算认得")
        self.assertEqual("", self.stop([box("傳送"), box("F"), box("哪個")]))

    def test_the_place_to_press(self):
        for at in ((.5, .5), (.9, .6)):                                     # 没有字；是别的字
            self.assertTrue(self.stop(screen(TW), want=("传送",), at=at), at)
        self.assertTrue(self.stop(screen(TW), want=(), at=(.87, .92)), "没说要对什么字")
        self.assertTrue(self.stop(screen(TW), want=("宝箱",)), "整屏没有要认的字")
        for how, *cn in (("part", "传送"), ("whole", "传送"), ("must", "传送", "发送")):         # 没人工核过的、分不清的，都不按
            words = Words(**{**{t: (h, *c) for t, (h, c) in PLAIN.table.items()}, "傳送": (how, *cn)})
            with self.subTest(how=how, cn=cn):
                self.assertTrue(self.stop(screen(TW), words=words, want=("传送",), at=(.87, .92)))

    def test_two_blocks_where_it_presses(self):
        """要按的地方压着两块字，有一块不是要按的就不按。"""
        for other in ("騎乘", "哪個"):
            self.assertTrue(self.stop(screen(TW, box(other, .87, .92)), want=("传送",), at=(.87, .92)), other)
        self.assertEqual("", self.stop(screen(TW, box("傳送", .87, .92)), want=("传送",), at=(.87, .92)))

    def test_the_servers_do_not_agree_on_what_it_says(self):
        """没认出是哪个服，同一块字几个服说的不是一回事，不按。"""
        def look(text, lang, kind=None):
            return NS(words=("发送",), how="must") if text == "傳送" and lang == JA else PLAIN.look(text, lang)
        ask = dict(want=("传送",), at=(.87, .92), look=look, known=PLAIN.known)
        self.assertTrue(foreign_stop(screen(TW), SIZE, None, **ask))
        self.assertEqual("", foreign_stop(screen(TW), SIZE, TW, **ask))
        self.assertEqual("", foreign_stop(screen(TW), SIZE, None, **{**ask, "want": ("传送", "发送")}))


class PageTests(unittest.TestCase):
    """认画面那一套（pages、lost）也要拦得住，用没转过的原字。"""

    def look(self, *rows, lang=TW):
        return pages.Look(pages.read([box(text, x, y, name) for text, x, y, name in rows], *SIZE), lang=lang)

    def test_paid_page(self):
        for i, lang in enumerate(SERVERS, 1):
            for cn, *texts in DATA["rows"]:
                for text in map(filled, texts[i - 1]):
                    for one in (lang, ""):
                        with self.subTest(text=text, lang=one):
                            seen = self.look((text, .06, .04, canonical(text, lang)), lang=one)
                            if "paid" != pages.recognise(pages.Look((pages.Word(filled(cn), .06, .04),))).scene:
                                continue                                    # 国服自己也不当成付费画面：领月卡的那一屏
                            self.assertEqual("paid", pages.recognise(seen).scene)

    def test_the_log_shows_which_words(self):
        for lang in (TW, "", KO):                                           # 韩服的没有自己的字，两个服的都查，也不出错
            self.assertEqual("首儲", lost.paid_words(self.look(("首儲", .06, .04, "只丘"), lang=lang))[0][0])
        self.assertEqual([], lost.paid_words(self.look(("騎乘", .5, .5, "骑乘"))))

    def test_words_that_only_look_like_it(self):
        for lang, texts in DATA["fine"].items():
            for text in map(filled, texts):
                with self.subTest(text):
                    self.assertNotEqual("paid", pages.recognise(self.look((text, .5, .5, canonical(text, lang)), lang=lang)).scene)

    def test_the_chinese_server_never_looks_at_foreign_words(self):
        for text in ("首儲", "決済失敗"):
            self.assertNotEqual("paid", pages.recognise(self.look((text, .5, .5, "骑乘"), lang=CN)).scene)

    def test_the_main_menu_is_not_a_paid_page(self):
        """主菜单上本来就有商城入口。日文那几个字要等词表才换得成，这里直接给换好的。"""
        for lang, rows in ((TW, (("商城", "商城"), ("觀測", "观测"), ("遊記", "游记"), ("背包", "背包"), ("心得", "心得"), ("成就", "成就"), ("幫助", "帮助"), ("星源之庭", "星源之庭"))),
                           (JA, (("ショップ", "商城"), ("観測", "观测"), ("漫遊記", "游记"), ("バッグ", "背包"), ("心得", "心得"), ("実績", "成就"), ("ヘルプ", "帮助"), ("星源の庭", "星源之庭")))):
            menu = [(text, .6 + .05 * (i % 4), .3 + .1 * (i // 4), cn) for i, (text, cn) in enumerate(rows)]
            for one in (lang, ""):
                with self.subTest(lang=one or lang):
                    self.assertEqual("menu", pages.recognise(self.look(*menu, lang=one)).scene)
                    self.assertEqual("paid", pages.recognise(self.look(*menu, (*{TW: ("購買",), JA: ("購入",)}[lang], .5, .5, "只丘"), lang=one)).scene)

    def test_the_daily_claim_is_not_a_purchase(self):
        for text in ("累計訂閱剩餘：151天",):
            for lang in (TW, ""):
                with self.subTest(text=text, lang=lang):
                    seen = pages.recognise(self.look((text, .5, .7, canonical(text, TW)), lang=lang))
                    self.assertEqual(pages.recognise(pages.Look((pages.Word("累计订阅剩余：151天", .5, .7),))).scene, seen.scene)
                    self.assertNotEqual("paid", seen.scene)


TAIWAN = (
    (kicked.KICKED, "重複登入"), (kicked.KICKED, "該帳號已在其他裝置上登入"), (kicked.BARRED, "已被封鎖"), (kicked.BARRED, "用戶端加速異常"),
    (kicked.BARRED, "偵測到用戶端作弊行為"), (kicked.BARRED, "速度範圍偵測異常"), (kicked.BARRED, "您的帳號已被封禁，如有問題請聯絡客服。"),
    (kicked.UPDATE, "偵測到遊戲更新，請重新啟動遊戲以完成更新"), (kicked.UPDATE, "檔案需要更新"), (kicked.UPDATE, "伺服器版本號碼已過期"),
    (kicked.UPKEEP, "伺服器正在維護中，請星臨者耐心等待"), (kicked.UPKEEP, "暫時無法登入，請稍後再試"), (kicked.DROPPED, "連線心跳逾時"),
    (kicked.DROPPED, "無法恢復上一次連接"), (kicked.DROPPED, "系統維護更新完成，請重新登入"))
HEAD = "退出登入"


class SignedOutTests(unittest.TestCase):
    def look(self, *lines, lang=TW, head=None, more=()):
        rows = [*((HEAD, .309, .405) for _ in range(head is not False)), *((line, .5, .49 + .04 * i) for i, line in enumerate(lines)), *more]
        return pages.Look(pages.read([box(text, x, y, canonical(text, lang)) for text, x, y in rows], *SIZE), lang=lang)

    def test_every_reason(self):
        for kind, text in TAIWAN:
            with self.subTest(text):
                look = self.look(text)
                self.assertEqual(kind, getattr(pages.signed_out(look), "kind", None))
                self.assertEqual(kind, pages.signed_out(pages.Look(look.words, lang="")).kind, "还没认出是哪个服的也要认得")
                self.assertTrue(kicked.likely([canonical(text, TW), canonical(HEAD, TW)]))
                if kind == kicked.KICKED:
                    self.assertTrue(kicked.likely([canonical(text, TW)]), "标题没读到也要细看")
                self.assertNotRegex(pages.signed_out(look).said, "\\d")

    def test_a_reason_cut_in_two(self):
        """一句话认成左右两块，或者换了行，还是要说得清。标题没读到的也一样。"""
        for one, two, kind in (("該帳號已在其他", "裝置上登入", kicked.KICKED), ("偵測到用戶端", "作弊行為", kicked.BARRED), ("連線心跳", "逾時", kicked.DROPPED)):
            beside = [(one, .43, .49), (two, .57, .49)]
            for name, look in (("两行", self.look(one, two)), ("两块", self.look(more=beside))):
                for server in (TW, ""):
                    with self.subTest(one=one, how=name, lang=server):
                        self.assertEqual(kind, getattr(pages.signed_out(pages.Look(look.words, lang=server)), "kind", None))
        one, two = "該帳號已在其他", "裝置上登入"
        self.assertEqual(kicked.KICKED, getattr(pages.signed_out(self.look(one, two, head=False)), "kind", None))
        self.assertTrue(kicked.likely([canonical(one, TW), canonical(two, TW)]))

    def test_cut_off_with_a_reason(self):
        for cut, reason, kind in (("您已中斷連線", "原因：網路連接失敗", kicked.DROPPED), ("您已中斷連線", "原因：已被封鎖", kicked.BARRED), ("您已中斷連線", "原因：10053", kicked.OTHER)):
            with self.subTest(reason):
                self.assertEqual(kind, pages.signed_out(self.look(cut, reason)).kind)

    def test_a_button_in_the_settings_is_not_the_box(self):
        self.assertIsNone(pages.signed_out(self.look("退出登入", more=(("設定", .06, .04),))))

    def test_the_chinese_server_is_read_as_before(self):
        rows = pages.read([box(text, x, y, canonical(text, CN)) for text, x, y in ((HEAD, .309, .405), ("已被封鎖", .5, .49))], *SIZE)
        self.assertEqual(kicked.OTHER, pages.signed_out(pages.Look(rows, lang=CN)).kind)
        self.assertFalse(kicked.likely(["编队", "骑乘", "前往商城", "活动已过期"]))


class RealWords(unittest.TestCase):
    """拿真的词表再过一遍。"""
    ROWS = {"神秘的蛋？？": ("神秘的蛋？？", "謎のタマゴ？？"), "银质宝箱": ("銀質寶箱", "銀の宝箱"),
            "宝箱": ("寶箱", "宝箱"), "获得": ("獲得", "獲得"), "传送": ("傳送", "ワープ"), "追踪": ("追蹤", "追跡")}

    def test_an_ordinary_screen(self):
        for lang in SERVERS:
            with self.subTest(lang):
                self.assertEqual("", foreign_stop(screen(lang), SIZE, lang))

    def test_every_word_before_a_press(self):
        for cn, texts in self.ROWS.items():
            for lang, text in zip(SERVERS, texts):
                with self.subTest(text):
                    said = foreign_stop(screen(lang, box(text, .7, .5)), SIZE, lang, want=(cn, "宝箱") if "宝箱" in cn else (cn,), at=(.7, .5))
                    self.assertEqual("", said)
                    self.assertTrue(foreign_stop(screen(lang, box(text, .7, .5)), SIZE, lang, want=("世界地图",), at=(.7, .5)))

    def test_paid_and_prices(self):
        for i, lang in enumerate(SERVERS, 1):
            for _, *texts in DATA["rows"]:
                for text in map(filled, texts[i - 1]):
                    with self.subTest(text):
                        self.assertTrue(foreign_stop(screen(lang, box(text, .06, .04)), SIZE, lang))

    def test_words_that_only_look_like_it(self):
        for lang, texts in DATA["fine"].items():
            for text in map(filled, texts):
                with self.subTest(text):
                    self.assertEqual("", foreign_paid([box(text)], SIZE, lang))


if __name__ == "__main__":
    unittest.main()
