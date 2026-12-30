"""外服的字在国服叫什么：词表对不对、国服一个字都不变、繁中服不再被改坏、花钱的字换不没。

词表是照官方文件做的，随包。没有一条在外服的真画面上见过。
"""
import csv
import gzip
import json
import re
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace as NS

from src.kibo import game_locale as locale, server_words as words
from src.kibo.ai_control import paid_screen
from src.kibo.mounts import flight_hud
from src.kibo.servers import CN, JA, KO, MADE, NAMES, TW

ROOT = Path(__file__).resolve().parents[1]
MUST = list(csv.DictReader((ROOT / "tools/server_must.tsv").open(encoding="utf-8", newline=""), delimiter="\t"))
BOOKS = {lang: json.loads(gzip.decompress((ROOT / f"assets/servers/{lang}.json.gz").read_bytes())) for lang in MADE}


def paid(text):
    return bool(paid_screen([NS(name=text)]))


def listed(lang):
    """小表里这个服的每一条：(国服, 外文, 是不是只有一截)。"""
    for row in MUST:
        for one in filter(None, row[NAMES[lang]].split(" | ")):
            yield row["国服"], one.lstrip("…"), one.startswith("…")


class MustTests(unittest.TestCase):
    def test_every_checked_word_turns_into_the_chinese_one(self):
        """认字、换字都从这里过：小表里写什么，画面上就得换成什么。"""
        for lang in MADE:
            whole = {(cn, words.fold(one, lang)) for cn, one, part in listed(lang) if not part}
            for cn, one, part in listed(lang):
                with self.subTest(lang=lang, one=one):
                    found = words.look(one, lang)
                    if part:
                        self.assertTrue(found.words)
                        self.assertIn(cn, locale.canonical(f"ZQ {one} ZQ", lang), "夹在句子里也要换进去")
                    else:
                        self.assertEqual(((cn,), "must"), found)
                        self.assertEqual(cn, locale.canonical(one, lang))
                    self.assertTrue(words.known(one, lang))
            self.assertEqual(len({one for _, one in whole}), len(whole), "一块外文不许有两个意思")

    def test_the_words_hands_will_ask_for_are_there(self):
        need = ("神秘的蛋？？ 宝箱 银质宝箱 获得 传送 追踪 世界地图 冒险地图 退出登录 重复登录 商城 购买 礼包 观测 游记 飞信订约 "
                "起飞 双击 提升高度 降低高度 退出骑乘 骑乘").split()
        for lang in MADE:
            self.assertEqual([], [cn for cn in need if cn not in BOOKS[lang]["must"]])

    def test_korean_has_no_book(self):
        """韩服软件没有做：没有词表，问什么都不认得。"""
        self.assertEqual((((), ""), False, False), (words.look("寶箱", KO), words.known("45", KO), words.ready(KO)))


class PackTests(unittest.TestCase):
    def test_small_and_without_goods_or_prices(self):
        self.assertLess(sum(path.stat().st_size for path in (ROOT / "assets/servers").glob("*.json.gz")), 1 << 20)
        for lang, book in BOOKS.items():
            self.assertEqual((1, lang), (book["v"], book["lang"]))
            text = json.dumps(book, ensure_ascii=False)
            self.assertIsNone(locale.PRICE.search(text), lang)
            self.assertFalse([word for word in ("行箧", "畅玩卡", "http", "api_key", "secret") if word in text])
            self.assertFalse(re.findall(r"「[^」]*」礼包", text))
            self.assertNotIn("goods", book["kinds"])

    def test_folding_makes_nothing_mean_two_things(self):
        """日文把样子像的字并成一个再比。并了以后撞在一起的，要么意思一样，要么在词表里明写着几个。"""
        seen = {}
        for cn, one, part in listed(JA):
            if not part:
                self.assertEqual(cn, seen.setdefault(words.fold(one, JA), cn), one)
        for text, same in (("マ一カー", "マーカー"), ("カード", "力ード"), ("クエスト", "クエス卜"), ("ワーブ", "ワープ"), ("デイリ-", "デイリー"), ("ボイス", "ポイス"), ("クエスト報酬シーズン", "クエスト報酬レーズン")):
            self.assertEqual(words.fold(same, JA), words.fold(text, JA))
        self.assertEqual("1.5", words.fold("1.5", JA))
        self.assertNotEqual(words.fold("1.5", TW), words.fold("15", TW))

    def test_only_foreign_servers_use_it(self):
        for lang in (CN, None, "en", ""):
            self.assertEqual(((), ""), words.look("寶箱", lang))
            self.assertFalse(words.known("寶箱", lang))

    def test_numbers_and_names_in_a_sentence(self):
        for text, lang, want in (("等級 45", TW, "等级45"), ("星不足，是否前往儲值？", TW, "不足，是否前往充值？")):
            found = words.look(text, lang)
            self.assertEqual("pattern", found.how)
            self.assertIn(want, found.words[0])

    def test_a_word_with_several_meanings_is_not_picked(self):
        found = words.look("お気に入り", JA)
        self.assertGreater(len(found.words), 1)
        self.assertNotIn(locale.canonical("お気に入り", JA), found.words)
        self.assertIn("角色装扮", words.look("角色造型", TW).words)
        self.assertTrue(paid(locale.canonical("角色造型", TW)), "里面有一个是花钱的，就当花钱的")

        with unittest.mock.patch.object(words, "look", return_value=words.Found(("外观", "角色装扮"), "whole")):
            for lang in MADE:
                self.assertEqual("角色装扮", locale.canonical(f"没见过的字{lang}", lang))

    def test_a_dash_or_a_plus_beside_the_number(self):
        for text, cn in (("請輸入1-5", "请输入1-5"), ("請輸入線路編號1~5", "请输入线路编号1~5"), ("5購買+2贈送", "5购买+2赠送")):
            self.assertEqual(cn, locale.canonical(text, TW))
        for lang in MADE:
            for piece, rule, _ in words.book(lang).patterns:
                self.assertIn(piece, re.sub(r"\\(.)", r"\1", rule))
                self.assertNotIn("\\", piece, "拿它去找原句，不能还带着式子的写法")

    def test_known(self):
        for text in ("F", "Esc", "Space", "45", "3/5", "UID:123456789", "Lv.80", "M"):
            for lang in MADE:
                self.assertTrue(words.known(text, lang), (text, lang))
        for text in ("没见过的字", ""):
            self.assertFalse(words.known(text, JA), text)

    def test_missing_book_falls_back(self):
        with unittest.mock.patch.object(words, "FOLDER", ROOT / "没有"):
            words.book.cache_clear()
            with self.assertLogs(words.__name__, "WARNING"):
                self.assertFalse(words.ready(JA))
        words.book.cache_clear()
        self.assertTrue(words.ready(JA))


class ChineseTests(unittest.TestCase):
    def test_not_one_chinese_word_changes(self):
        """词表里有一万多句国服的话，照国服、照没认出来，换完都是它自己。整三万六千句的对比见 docs/spec/servers.md。"""
        said = {cn for book in BOOKS.values() for table in book["kinds"].values() for one in table.values() for cn in ([one] if isinstance(one, str) else one) if cn}
        self.assertGreater(len(said), 6000)
        for cn in said:
            if any(locale.detect(piece) == TW for piece in cn):         # 夹着一两个繁体写法的，原来就会转
                continue
            for lang in (CN, None):
                self.assertEqual(cn, locale.canonical(cn, lang))

    def test_converting_twice_is_the_same(self):
        for lang in MADE:
            for cn, one, part in listed(lang):
                if not part:
                    self.assertEqual(cn, locale.canonical(locale.canonical(one, lang), lang), (lang, one))


class TraditionalTests(unittest.TestCase):
    # 先走日文转换会改坏的（連→聯、予→豫、放棄→抛棄），取自官方文字
    BROKEN = (("重新連接", "重新连接"), ("連續跳躍", "连续跳跃"), ("無法恢復上一次連接", "无法恢复上一次连接"), ("放棄", "放弃"), ("賦予", "赋予"),
              ("麻痺", "麻痹"), ("取消追蹤", "取消追踪"))

    def test_words_are_no_longer_broken(self):
        for text, cn in self.BROKEN:
            with self.subTest(text=text):
                self.assertEqual(cn, locale.canonical(text, TW))
        self.assertEqual("重新连接", locale.canonical("重新連接"), "还没认出是哪个服也不改坏")
        for line in (ROOT / "tests/data_tw_broken.jsonl").read_text("utf-8").splitlines():      # 以前会改坏的里面，短的二百句
            text, cn = json.loads(line)
            with self.subTest(text=text):
                self.assertEqual(cn, locale.canonical(text, TW))

    def test_one_character_read_as_simplified(self):
        """认字常把「鍵、級、暫」读成简体。整块碰巧一个繁体字都不剩，也要照查，不然花钱的就漏了。"""
        for text, cn in (("星愿家居", "星愿家私"), ("星临者造型", "星临者装扮"), ("已被封锁", "已被封禁"), ("用户端加速", "客户端加速"), ("心跳逾时", "心跳超时")):
            with self.subTest(text=text):
                self.assertEqual(cn, locale.canonical(text, TW))
        for text in ("星愿家居", "星临者造型"):
            self.assertTrue(paid(locale.canonical(text, TW)))

    def test_japanese_without_kana_still_goes_the_japanese_way(self):
        for text, cn in (("観測", "观测"), ("観測結果", "观测结果"), ("漫遊記", "游记"), ("購入", "购入")):
            self.assertEqual(cn, locale.canonical(text))

    def test_a_computer_in_traditional_chinese_gives_the_same(self):
        """电脑是繁体的，框架在我们以前就先走过一遍日文转换。"""
        from ok.task.task import OCR

        class Task(locale.LocaleOCR, OCR):
            executor = property(lambda self: self._executor)

            def __init__(self, name, lang):
                self._executor = NS(config={"ocr": {"auto_simplify": True}}, locale=NS(name=lambda: name), ocr_po_translation=None, text_fix={})
                self._game_lang = lang

        texts = [text for text, _ in self.BROKEN] + ["騎乘", "召喚出奇波", "進行合擊", "預覽", "商城", "世界地圖"]
        for lang in (TW, None):
            out = {}
            for name in ("zh_CN", "zh_TW"):
                boxes = [NS(name=text, x=1, y=1, width=9, height=9) for text in texts]
                with unittest.mock.patch("src.kibo.game_version.chosen", return_value=lang or ""):
                    Task(name, lang).fix_texts(boxes)
                out[name] = [box.name for box in boxes]
                self.assertEqual(texts, [box.raw_name for box in boxes])
            self.assertEqual(out["zh_CN"], out["zh_TW"])
        self.assertEqual([cn for _, cn in self.BROKEN], out["zh_TW"][:len(self.BROKEN)][:5] + [cn for _, cn in self.BROKEN[5:]], "前五个不靠词表也对")


class RidingTests(unittest.TestCase):
    """右下角的键帽提示，两个服都有官方原文（pc_button_hint）。键帽是图，两边的字分成两块。"""
    HINTS = {TW: (("起飛", "雙擊", "退出騎乘"), ("提升高度", "降低高度"), ("退出騎乘",), ("騎乘", "開啟騎乘輪盤", "長按", "召喚出奇波")),
             JA: (("離陸", "を2回押す", "キボから降りる"), ("高度アップ", "高度ダウン"), ("キボから降りる",), ("キボに乗る", "マウント管理（長押し）", "キボを召喚"))}

    def test_on_the_ground_in_the_air_and_on_foot(self):
        for lang, rows in self.HINTS.items():
            for want, texts in zip(("地面", "空中", "上马中", "步行"), rows, strict=True):
                with self.subTest(lang=lang, want=want):
                    self.assertEqual(want, flight_hud("".join(locale.canonical(text, lang) for text in texts)))

    def test_told_no(self):
        for lang, text in ((TW, "目前挑戰無法飛行"), (JA, "この挑戦では飛行できません。")):
            hints = [locale.canonical(one, lang) for one in (*self.HINTS[lang][0], text)]
            self.assertIsNone(flight_hud("".join(hints)), (lang, text))


class CutTests(unittest.TestCase):
    def test_a_piece_of_a_sentence(self):
        """长句子分成两行，只剩一截。夹着空格、标点、读混的字也要换进去。"""
        for text, lang, cn in (("ログイン画面に戻り、もう一度お試しください", JA, "返回登录、"), ("口グイン 画面に戻り", JA, "返回登录"),
                               ("您的用戶端加速，請重試", TW, "您的客户端加速，")):
            with self.subTest(text=text):
                self.assertTrue(locale.canonical(text, lang).startswith(cn), locale.canonical(text, lang))


class PaidTests(unittest.TestCase):
    def test_no_paid_word_is_lost_in_translation(self):
        for lang in MADE:
            for row in MUST:
                if row["类"] != "付费" or not paid(row["国服"]):
                    continue
                for one in filter(None, row[NAMES[lang]].split(" | ")):
                    with self.subTest(lang=lang, one=one):
                        self.assertTrue(paid(locale.canonical(one, lang)))


if __name__ == "__main__":
    unittest.main()
