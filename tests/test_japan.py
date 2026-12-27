"""日服：付费画面一条都不能漏，跑图路上会碰到的字认得，还没认出是哪个服的时候不动手，话说得清楚。

日文取自日服公开的文字表；认错的写法是拿软件自带的识字读真的日服画面裁图读出来的（图不在仓库里）。国服的行为一点都不能变，这里也盯着。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import game_launcher as launch
from src.kibo import game_locale as locale
from src.kibo import game_settings, game_version, mounts, nest_gauge, screen_marker, speed_gauge, tested
from src.kibo.ai_control import paid_entry, paid_screen
from src.kibo.channel import guard, pages, scenes, tier
from src.kibo.flight_rates import ClimbProof, FlightRates, HoldWatch
from src.kibo.speed_gauge import TEXT_BGR, read_speed
from src.tasks.KiboRouteTask import KiboRouteTask
from tests.test_pages import REAL
from tests.test_speed_reading import REAL as REAL_SPEED, frame_with

SIZE = 1920, 1080
# 日服真画面上的速度 613，笔画浓度 0–9，写法和 test_speed_reading.REAL 一样（玩家 2026-12-27，只取这几个数字）
ROUND_613 = """
0000014541000000000330000000014530000
0000599999500000000980000000699999300
0003982139930000006980000005961049910
0009910003970001479980000009900006940
0029700000420007999980000009700003960
0059500000000000002980000001000004950
0069416874000000002980000000000009910
0089699899700000002980000000005799100
0089940019940000002980000000006899600
0089700004980000002980000000000006960
0079400002990000002980000000000000990
0069400001990000002980000037200000991
0039600003980000002980000059500000990
0009900006950000002980000029800004980
0004984369900000002980000007984369930
0000499998100000002980000000699999400
0000003310000000000310000000002310000
0000000000000000000000000000000000000
"""
# 国服会拦的付费界面文字和日服同一条（两服公开表 words、ui_top_bar，去掉重样的）
PAID = (
    ("观测", "観測"), ("普罗米利亚游记", "プロミリア漫遊記"), ("商城", "ショップ"),
    ("购买「启程行箧·轻装」礼包后，即可立即获得以下全部奖励", "パック「旅立ちのトランク・軽装」を購入後すぐに"),
    ("累计订阅剩余：{0}天", "契約の残り日数（累計）：{0}日"), ("累计订阅剩余：", "契約の残り日数（累計）："), ("签订后立即获得：", "契約後に即時獲得："),
    ("是否确认购买此商品？", "この商品を購入しますか？"), ("充值优惠", "チャージ特典"), ("已购买游记拾遗，游记等级已提升", "漫遊記追憶を購入し、漫遊記レベルが上がりました。"),
    ("飞信订约权益生效中", "伝書契約特典有効中"), ("购买成功，请前往邮件查看奖励", "購入に成功しました。メールにて報酬をご確認ください。"), ("游记拾遗", "漫遊記追憶"),
    ("本期普罗米利亚游记加速", "今シーズンのプロミリア漫遊記レベルアップ"), ("当前为IOS渠道，无法充值。", "現在iOSプラットフォームのため、チャージできません。"),
    ("选择一件灵子进行定向观测", "ピックアップに指定するアニマを1つ選ぶ"), ("本期限购：{0}/{1}", "今期の購入制限：{0}/{1}"),
    ("本期游记暂时无法重新购买", "今シーズンの漫遊記は現在再購入できません。"), ("当前礼包界面已打开", "パック画面が開いています。"),
    ("{0}不足，无法购买", "{0}が不足しているため、購入できません。"), ("开启本期游记", "今シーズンの漫遊記を解放"), ("观测结果", "観測結果"),
    ("解锁游记拾遗", "漫遊記追憶を解放"), ("游记", "漫遊記"), ("您当前的星虹为负，请前往商城进行充值", "現在所持している星虹がマイナスです。ショップでチャージしてください。"),
    ("立即购买{0}", "今すぐ購入{0}"), ("观测一次", "1回観測"), ("定向观测进度", "観測特典進捗"), ("购买后获得以下道具", "購入後、以下のアイテムを獲得"),
    ("游记等级", "漫遊記レベル"), ("当前暂未拥有使用该装扮的奇波，是否确认购买？", "この衣装を使用できるキボを所持していません。購入しますか？"),
    ("已经超过购买时间", "購入期間を過ぎています。"), ("购买", "購入"), ("{0}不足，是否商城充值", "{0}が不足しています。ショップでチャージしますか？"),
    ("前往购买", "購入へ"), ("飞信订约存续期间，在【交易站】处提交订单", "伝書契約の期間中、【取引所】で注文を納品すると"), ("游记等级提升", "レベルアップ"),
    ("已达最大可购买天数", "購入可能日数の上限に達しました。"), ("是否购买？", "購入しますか？"), ("购买礼包所需道具不足", "パック購入に必要なアイテムが不足しています。"),
    ("定向观测", "観測特典"), ("已购买", "購入済み"), ("未拥有对应礼包", "対応するパックを所持していません。"), ("本期游记开启", "新しいシーズンが開催されました。"),
    ("已达到每日购买上限", "1日の購入上限に達しました。"),
    # 不在那五十条里的：抽十次、页面标题「定向映照」、凭证
    ("星光商店", "星灯り交換所"), ("星愿家私", "星願家具"), ("星沙通路", "星砂の通路"), ("角色装扮", "キャラクタースキン"), ("奇波装扮", "キボスキン"),
    ("奇波装扮", "キボの衣替え"), ("星临者装扮", "星臨者スキン"), ("主角时装", "星臨者の衣装変更"), ("本周限购：{0}", "今週残り：{0}"), ("本月限购：{0}", "今月残り：{0}"),
    ("观测十次", "10回観測"), ("定向映照", "ピックアップ"), ("豪华游记凭证 购买", "プレミアム漫遊記 購入"), ("请先完成一次单次观测", "先に単発観測を1回行ってください。"))
# 任务里的「契约」：两个服都不许当成付费
TASKS = ("结缘的契机已然来到，用星结卡与苗鸡缔结契约吧！", "为了组建更强大的冒险队伍，去和更多奇波缔结星结契约吧。", "与小芽狐缔结星结契约", "契约之钥",
         "より強力な冒険チームを作るため、さらに多くのキボとスターリンクの契約を結ぼう。", "契約を結んだばかりの仲間は、自分の実力を証明したくて待ちきれないようだ。",
         "契約の鍵", "絆を結ぶときが来た。ステラカードでキャベッコとスターリンクしよう！")


def box(text, x=.06, y=.04):
    return NS(name=text, x=x * 1920 - 60, y=y * 1080 - 15, width=120, height=30)


def seen(*rows, lang="ja"):
    """框架按软件语言先转不转简体都有，两种都要认得。"""
    return [box(locale.canonical(text, lang), *at) for text, *at in rows]


def read(*texts, lang="ja"):
    return "".join(locale.canonical(text, lang) for text in texts)


class PaidTests(unittest.TestCase):
    def test_nothing_the_chinese_guard_stops_gets_through_in_japanese(self):
        for cn, jp in PAID:
            for near in (False, True):
                if not paid_screen([box(cn)], near_entry=near, size=SIZE):
                    continue
                for lang in ("ja", None):                   # 还没认出是日服的头一眼也要拦
                    for raw in (jp, locale._convert(jp)):
                        with self.subTest(jp=raw, near=near, lang=lang):
                            self.assertTrue(paid_screen([box(locale.canonical(raw, lang))], near_entry=near, size=SIZE))

    def test_the_scene_table_stops_them_too(self):
        for cn, jp in PAID:
            if jp == "レベルアップ":                          # 和角色升级一个字不差，只在动手之前拦
                continue
            with self.subTest(jp=jp):
                self.assertEqual("paid", pages.recognise(pages.Look(pages.read(seen((jp, .06, .04)), *SIZE), lang="ja")).scene)

    def test_tasks_about_a_contract_are_not_paid(self):
        for text in TASKS:
            for lang in (None, "zh-CN", "ja"):
                for near in (False, True):
                    with self.subTest(text=text, lang=lang, near=near):
                        self.assertIsNone(paid_screen(seen((text, .13, .35), lang=lang), near_entry=near, size=SIZE))
                        self.assertIsNone(paid_entry(locale.canonical(text, lang)))
        self.assertFalse([word for word in (*locale.PAID_WORDS, *scenes.PAID) if word in ("契约", "契約")])

    def test_the_menu_entry_is_not_a_paid_page(self):
        """主菜单上的「漫遊記」「観測」是入口，和国服一样：动手之前放过，点它才拦；写在左上角就是页面标题。"""
        menu = (("漫遊記", .801, .073), ("観測", .834, .073), ("クエスト", .668, .073), ("バッグ", .597, .932))
        self.assertIsNone(paid_screen(seen(*menu), near_entry=True, size=SIZE))
        self.assertEqual("游记", paid_screen(seen(("漫遊記", .06, .04)), near_entry=True, size=SIZE))
        self.assertTrue(paid_entry(locale.canonical("漫遊記", "ja")))

    def test_misread_kana_still_count(self):
        """头两个是真的日服画面上读出来的。"""
        for text in ("街のショッフ", "行商ショッフ", "ショッブ", "シヨップ", "シヨツプ", "ガチヤ", "チャ一ジ特典", "チヤージ", "マンスリ一", "月バス"):
            with self.subTest(text=text):
                self.assertTrue(paid_screen(seen((text,)), near_entry=True, size=SIZE))
        for text in ("フィードバック", "チャーシュー", "ショック", "ジャンプ", "ファイト開始", "キボスキル"):
            with self.subTest(text=text):
                self.assertIsNone(paid_screen(seen((text,)), size=SIZE))


class WordTests(unittest.TestCase):
    def test_what_a_run_meets(self):
        for jp, cn in (
                ("キボを召喚", "召出奇波"), ("ジャンプ", "跳跃"), ("ワ一プ", "传送"), ("ワーフ", "传送"), ("キホに乗る", "骑乘"), ("冒険マツプ", "冒险地图"),
                ("現在のマップでは騎乗できません。", "无法骑乘"), ("このシーンではマウントに騎乗できません。", "无法使用坐骑"),
                ("現在のエリアではマウントを使用できません。", "无法使用坐骑"), ("この騎乗キボは水場では活動できません", "此坐骑无法在水域活动"),
                ("騎乗はクールタイム中です。", "骑乘冷却中"), ("この挑戦では飛行できません。", "无法飞行"), ("現在の状態ではワープできません。", "无法传送"),
                ("ワープポイントが未解放です。", "传送点が未解锁"), ("このエリアではマップを開けません。", "无法打开地图"),
                ("戦闘中はマップの難易度を切り替えできません。", "无法切换地图难度"), ("星脈活躍度の切り替えはまだクールタイム中です。", "等级还在冷却"),
                ("現在のマップでは農園に入れません。", "无法进入家园"), ("戦闘中は編成を調整できません。", "不可调整编队"),
                ("接続が切れました。再試行しますか？", "当前连接失效"), ("再接続", "重新连接"), ("再接続に失敗しました。", "重连失败"),
                ("ネットワーク接続に失敗しました。サーバーに接続できません。", "网络连接失败"), ("サーバーに接続できません。", "无法连接服务器"),
                ("現在のネットワーク状態が不安定です。", "网络状态不佳"), ("ネットワークタイムアウト", "网络超时"),
                ("下の空白部分をタップして閉じる", "空白处关闭"), ("空白部分をタップ", "空白处关闭"), ("任意の場所をタップして閉じる", "任意位置关闭"),
                ("原点の星溯", "初之星溯"), ("智慧の星泉", "启之星泉"), ("躍動の星湧", "跃之星涌"), ("瑩明の星洄", "莹之星洄"), ("霊妙の星流", "灵之星流"),
                ("幽玄の星洋", "幽之星洋"), ("恒久の星淵", "恒之星渊")):
            with self.subTest(jp=jp):
                self.assertIn(cn, read(jp))
        for jp, cn in (("沈黙", "沉寂"), ("平穏", "平静"), ("活発", "活跃"), ("異変", "异动"), ("混乱", "紊乱"), ("狂騒", "狂躁"), ("暴走", "暴走")):
            self.assertEqual(cn, read(jp))
        self.assertEqual(("混乱", "平稳"), (locale.canonical("混乱"), locale.canonical("平稳", "zh-CN")), "国服也有叫「混乱」的状态")

    def test_all_seven_levels_are_read_from_the_map(self):
        for level, name in enumerate(("原点の星溯", "智慧の星泉", "躍動の星湧", "瑩明の星洄", "霊妙の星流", "幽玄の星洋", "恒久の星淵"), 1):
            look = pages.Look(pages.read(seen(("冒険マップ", .06, .04), (name, .08, .15), ("ワールドマップ", .94, .96)), *SIZE), lang="ja")
            with self.subTest(name=name):
                self.assertEqual(("map", level), (pages.recognise(look).scene, pages.tier(look)))

    def test_riding(self):
        def hud(*texts):
            return mounts.flight_hud(read(*texts), allow_short=True)
        self.assertEqual("陆行", hud("ジャンプ", "Space", "キボから降りる", "T"))         # 没有真图，见 docs/spec/scenes.md
        self.assertEqual("地面", hud("離陸", "Space", "2回押す", "キボから降りる"))        # 「を」常常单独丢掉
        self.assertEqual("上马中", hud("キボから降りる", "T"))
        self.assertEqual("步行", hud("キボに乗る", "マウント管理（長押し）", "キボを召喚"))
        for denied in ("離陸できません", "この挑戦では飛行できません。"):
            self.assertIsNone(hud(denied))

    def test_told_that_riding_is_not_possible_here(self):
        def denied(text, lang):
            task = NS(ocr=lambda *_a, **_k: [box(locale.canonical(text, lang))], _game_lang=lang, log_info=Mock(), _feedback=Mock())
            return KiboRouteTask._cannot_mount_here(task)
        for text in ("現在のマップでは騎乗できません。", "このシーンではマウントに騎乗できません。", "この騎乗キボは水場では活動できません"):
            self.assertTrue(denied(text, "ja"), text)
        self.assertFalse(denied("ワープポイントが未解放です。", "ja"))
        self.assertTrue(denied("体型过大，无法在此上坐骑", "zh-CN"))
        self.assertFalse(denied("当前场景无法骑乘", "zh-CN"), "国服原来怎么认的不动")

    def test_dropped_line_is_a_dropped_line(self):
        for text in ("接続が切れました。再試行しますか？", "再接続に失敗しました。再試行しますか？", "ネットワーク接続に失敗しました。"):
            look = pages.Look(pages.read(seen((text, .5, .5), ("確認", .6, .68)), *SIZE), lang="ja")
            with self.subTest(text=text):
                self.assertEqual("offline", pages.recognise(look).scene)


class LanguageTests(unittest.TestCase):
    # 软件自带的识字不认识谚文，把韩服的词读成了这些（2026-12-24 用韩文字体画的图读的）
    KOREAN = ["只丘", "皆合", "昏", "卒仝", "0|昙", "卫合", "引早 仝塾", "引旦仝", "号", "星ユ", "7叫", "5,500", "Lv.80", "Space"]

    def lang(self, *looks):
        task = NS()
        for names in looks:
            locale.observe(task, list(names))
        return getattr(task, "_game_lang", None)

    def test_every_chinese_page_is_known_at_the_first_look(self):
        for name, (_, _, words) in REAL.items():
            with self.subTest(name=name):
                names = [text for text, *_ in words]
                self.assertEqual("zh-CN" if any(map(locale.detect, names)) else None, self.lang(names))     # 只有英文和数字的，原来也认不出
        for words in (["加载中"], ["开始旅程"], ["适龄提示", "AppVer"], ["编队"], ["骑乘"], ["确认"], ["启动游戏"], ["传送"], ["点击空白处关闭"],
                      ["通常情况下，星结时目标奇波的生命值越低，成功率就越高"], ["退出登录", "您已断开连接"], ["商城"], ["背包"], ["公告", "×"], ["小玉相信终有一天"]):
            with self.subTest(words=words):
                self.assertEqual("zh-CN", self.lang(words))

    def test_a_stray_character_is_not_the_chinese_server(self):
        for looks in ([self.KOREAN] * 30, [["Shop", "Purchase", "Top Up", "$4.99", "口"]] * 30, [["上", "口品"]] * 5, [["2026", "OK"]]):
            with self.subTest(looks=looks[0]):
                self.assertIsNone(self.lang(*looks))

    def test_once_known_it_stays(self):
        self.assertEqual("zh-CN", self.lang(["编队", "骑乘"], [], ["昏"], ["Loading"], ["體力"]))
        self.assertEqual("ja", self.lang(["キボに乗る", "マウント管理", "冒険マップ"], ["地图"] * 4))

    def test_a_japanese_page_never_passes_for_chinese(self):
        """认成国服，哪怕只有一眼，AI 操控就放行了。"""
        for text in ("猪突猛進絶対禁止", "岩石連続叩きつけ", "最終出征日機上里親后妃", "机上遊戯一式", "郷里之后継者", "千里眼之采配師"):       # 「机」「里」「后」「猪」日文也这么写
            with self.subTest(text=text):
                self.assertFalse(locale.mainland(text))
                self.assertIsNone(self.lang([text]))
        self.assertTrue(locale.mainland("星结时目标奇波的生命值"))
        self.assertIsNone(self.lang(["ショップ", "依頼"]))
        self.assertEqual("ja", self.lang(["依頼", "報酬", "使用", "キボに乗る", "マウント管理", "強化", "獲得"], ["バッグ"]))

    def test_looking_twice_at_the_same_boxes_does_not_flip_it(self):
        """作业、AI 操控拿换成国服用词以后的字又认一遍：日文换得越全，越像国服。"""
        class Parent:
            def fix_texts(self, boxes):
                return boxes

        class Task(locale.LocaleOCR, Parent):
            pass
        task = Task()
        for _ in range(20):
            boxes = [box(text) for text in ("冒険マップ", "ワールドマップ", "ワープ", "設定", "依頼", "報酬", "使用", "強化", "地域", "探索", "宝箱", "戦闘", "鉱石", "食材")]
            task.fix_texts(boxes)
            self.assertEqual("冒险地图", boxes[0].name)
            locale.observe_boxes(task, boxes)
            self.assertEqual("ja", task._game_lang)

    def test_not_known_yet_is_said_so_and_nothing_is_pressed(self):
        look = pages.Look(lang="")
        now = NS(consent=True, playing=False, look=look, paid_ok=False)
        said = guard._user(now)
        self.assertIn("还没认出", said)
        self.assertNotIn("别的客户端", said)
        self.assertIn("国服", guard._user(NS(consent=True, playing=False, look=pages.Look(lang="ja"), paid_ok=False)))

    def test_look_at_does_not_call_it_chinese(self):
        import numpy as np
        from src.tasks.AIControlTask import look_at
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for lang, want in ((None, ""), ("zh-CN", "zh-CN"), ("ja", "ja")):
            self.assertEqual(want, look_at(NS(_game_lang=lang), frame, ()).lang)

    def test_reading_the_level_waits_for_the_language(self):
        from src.kibo.channel.navigate import UNKNOWN_S
        blank = pages.Look(pages.read([box("昏", .5, .5)], *SIZE), lang="")
        job = tier.ReadTier(consent=True)
        self.assertIsInstance(job.step(blank, None, 0.), tier.Rest)
        self.assertIsInstance(job.step(blank, None, UNKNOWN_S - 1), tier.Rest)
        done = job.step(blank, None, UNKNOWN_S + 1)
        self.assertFalse(done.ok)
        self.assertNotIn("外服", done.message)
        self.assertIn("还没认出", done.message)


class SayingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(tested, "notes", Mock(return_value=tested.Notes(self.root / "tested.json"))))
        self.enterContext(patch.object(game_version, "STORE", self.root / "game_version.json"))
        self.enterContext(patch.object(game_version, "SERVER", self.root / "game_server.json"))

    def test_every_setting_that_stops_a_run_has_its_japanese_name(self):
        self.assertFalse([rule.name for rule in game_settings.RULES if rule.stop and rule.name not in game_settings.JAPANESE])

    def told(self, lang):
        task = NS(_feedback_sessions={}, log_info=Mock())
        KiboRouteTask._feedback_session(task, lang)
        KiboRouteTask._feedback_session(task, lang)
        return [(call.args[0], call.kwargs.get("notify")) for call in task.log_info.call_args_list]

    def test_says_which_settings_to_check_and_that_the_terrain_is_not_checked(self):
        (said, notify), (whole, quiet) = self.told("ja")
        self.assertEqual((True, None), (notify, quiet))
        for word in ("日服", "操作 → 飛行騎乗ショートカット操作，选「長押しジャンプ」", "その他 → ミニマップの回転，选「方向固定」", "软件不会替", "没在这个服核对过", "在旁边看着",
                     "没有实机试过", "没改过的请先点停止，改好再开始"):
            self.assertIn(word, said)
        self.assertNotIn("支持", said + whole)
        for word in ("フィールドボスの登場演出", "キボファイトの招待", "只看不动", "捡蛋、打群落", "按键"):
            self.assertIn(word, whole)
        (said, _), _ = self.told("zh-TW")
        self.assertIn("空中骑乘快捷操作", said)
        self.assertNotIn("ミニマップ", said)

    def test_the_chinese_server_hears_nothing(self):
        self.assertEqual([("", "")] * 2, [game_settings.abroad(lang) for lang in ("zh-CN", None)])
        task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_feedback_sessions={}, _game_lang="zh-CN", log_info=Mock())
        with patch("src.kibo.game_locale.LocaleOCR.fix_texts", return_value=None):
            task.fix_texts([])
            task.fix_texts([])
        task.log_info.assert_not_called()
        self.assertEqual({}, task._feedback_sessions)
        self.assertFalse(game_version.SERVER.exists())


class OnlyRunsTests(unittest.TestCase):
    """外服只能跑图：捡蛋、打群落在起飞、传送之前就停，一下都不按。以前照样飞过去、下坐骑，到按 F 才被拦，一个蛋都捡不到。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        notes = tested.Notes(self.root / "tested.json")
        self.enterContext(patch.object(tested, "notes", lambda: notes))
        self.enterContext(patch.object(notes, "checked", return_value=True))          # 游戏里那三样自己对过了：没对过的先停一次，在 test_tested_run
        for name, file in (("STORE", "game_version.json"), ("SERVER", "game_server.json")):
            self.enterContext(patch.object(game_version, name, self.root / file))

    def start(self, source, lang, child, later=False):
        """走一遍 _run_route，接管游戏以后才认出是哪个服。返回 (有没有接着往下走, 用户看到的话, 看了几眼)。"""
        import numpy as np
        from src.tasks import KiboRouteTask as module
        task, looks = KiboRouteTask.__new__(KiboRouteTask), []
        vars(task).update(config={"路线来源": source, "前进键": "w", "整图地图": "新芽山谷"}, _stall=Mock(fired=False), _ai_on=False, _child=None, _holding=False, _game_lang=None)
        for name in ("log_info", "info_set", "sleep", "_tap", "send_key", "send_key_down", "send_key_up", "click", "_migrate_defaults", "_default_route_source", "_restore_game",
                     "_start_child", "_stop_child", "_force_release", "_require_front", "_diagnostic"):
            setattr(task, name, Mock())
        task._meet_account = lambda order: order
        task.next_frame = lambda: np.zeros((108, 192, 3), np.uint8)

        def ocr(*_, **__):
            looks.append(1)
            task._game_lang = lang
            return []

        def over():
            task._game_lang, task._took_over = None if later else lang, True
        task.ocr, task._take_over, task._close_map_ui = ocr, over, Mock(side_effect=InterruptedError)
        service = Mock()
        with patch("src.kibo.map_service.uses_child_session", return_value=child), patch("src.kibo.map_service.MapService", service), patch("src.kibo.consent.given", return_value=True), \
                patch("src.tasks.hunt_hands.begin", return_value=NS(region="xysg")), patch("src.kibo.run_recorder.RunRecorder"), patch.object(module, "live"), \
                patch.multiple(KiboRouteTask, _rates_begin=Mock(), _swept_start=Mock(), _swept_end=Mock(), _recheck_marks=Mock(), _count_eggs=Mock(), _settings_fit=Mock(return_value=True)):
            try:
                task._run_route()
                on = False
            except InterruptedError:
                on = True
        for name in ("_tap", "send_key", "send_key_down", "click"):
            getattr(task, name).assert_not_called()
        return on, [call.args[0] for call in task.log_info.call_args_list if call.kwargs.get("notify")], len(looks), task

    def test_eggs_and_hunts_stop_before_anything_is_pressed(self):
        from src.tasks.KiboRouteTask import EGGS, HUNT
        for source in (EGGS, HUNT):
            for lang, server in (("ja", "日服"), ("zh-TW", "繁中服")):
                for child in (True, False):
                    for later in (True, False):
                        with self.subTest(source=source, lang=lang, child=child, later=later):
                            on, said, _, task = self.start(source, lang, child, later)
                            self.assertFalse(on)
                            self.assertEqual(1, len(said))
                            for word in (server, "只能跑图", "捡蛋", "打群落", "没有开始"):
                                self.assertIn(word, said[0])
                            task.info_set.assert_any_call("游戏准备", said[0])

    def test_everything_else_goes_on_as_before(self):
        from src.tasks.KiboRouteTask import EGGS, FULL_MAP, HUNT
        for source, lang, most in ((FULL_MAP, "ja", 0), (FULL_MAP, None, 0), (EGGS, "zh-CN", 0), (HUNT, "zh-CN", 0), (EGGS, None, 3), (HUNT, None, 3)):
            with self.subTest(source=source, lang=lang):
                on, said, looks, _ = self.start(source, lang, True)
                self.assertEqual((True, [], most), (on, said, looks), "认出是国服的一眼都不多看；认不出的看几眼，照旧往下走")

    def test_the_words(self):
        self.assertEqual(["", ""], [locale.only_runs(lang) for lang in ("zh-CN", None)])
        self.assertIn("日服", locale.only_runs("ja"))


class VersionTests(unittest.TestCase):
    """外服的版本号不记进国服那份；台服的程序名可能和国服一样，只看名字分不开。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(game_version, "STORE", self.root / "game_version.json"))
        self.enterContext(patch.object(game_version, "SERVER", self.root / "game_server.json"))

    def game(self, folder, name="AzurPromilia.exe", version=35700000):
        exe = self.root / folder / name
        files = exe.parent / f"{exe.stem}_Data/.res/raw_streaming_package/ManifestFiles"
        files.mkdir(parents=True)
        exe.write_bytes(b"")
        (files / f"00_raw_streaming_package_{version}.bytes").write_bytes(b"")
        return exe

    def test_same_name_on_another_server(self):
        exe = self.game("tw")
        self.assertEqual(35700000, launch.note_version(exe))        # 还没在画面上见过，只能先当国服
        game_version.met("zh-TW", exe)
        self.assertIsNone(game_version.last_seen(), "认出是繁中服，刚才记错的那份要去掉")
        self.assertIsNone(launch.note_version(exe))
        self.assertIsNone(game_version.last_seen())
        home = self.game("cn", version=35700001)
        self.assertEqual(35700001, launch.note_version(home), "国服装在别处的，照记")
        game_version.met("zh-CN", exe)                               # 那个文件夹后来换成了国服
        self.assertEqual(35700000, launch.note_version(exe))

    def test_the_ai_door_puts_it_right_too(self):
        """国服被认岔成过繁中服的：只用 AI 操控、不跑图的人，认出国服以后也要改回来。"""
        from src.tasks.AIControlTask import IDLE, AIControlTask
        exe = self.game("cn")
        game_version.met("zh-TW", exe)
        task = AIControlTask.__new__(AIControlTask)
        with patch("src.kibo.map_service.uses_child_session", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            vars(task).update(config={IDLE: 5}, _executor=NS(config={}, text_fix={}, ocr_po_translation=None), log_info=Mock(), ai_close=Mock())
            task._serve_channel()
        manager = NS(hwnd_window=NS(exe_full_path=str(exe)), config={})
        with patch("ok.og", NS(device_manager=manager)), patch.object(game_version, "met", side_effect=game_version.met) as met:
            for words in (["昏"], ["骑乘"], ["编队"]):
                task.fix_texts([box(text) for text in words])
        self.assertEqual(1, met.call_count, "一趟只记一回，还没认出来的不记")
        self.assertEqual(("zh-CN", False), (game_version.server(), game_version.foreign(exe)))
        self.assertEqual(35700000, launch.note_version(exe))

    def test_only_the_wrong_one_is_dropped(self):
        launch.note_version(self.game("cn"))
        game_version.met("ja", self.game("jp", "AzurPromiliaJP.exe"))
        self.assertEqual(35700000, game_version.last_seen())
        self.assertEqual("ja", game_version.server())
        cn = self.root / "cn/AzurPromilia.exe"                      # 后台桌面里拿不到窗口是哪个程序，给的是另外装着的国服
        game_version.met("ja", cn)
        self.assertEqual((35700000, False), (game_version.last_seen(), game_version.foreign(cn)))

    def test_only_written_when_it_changes(self):
        game_version.met("zh-CN", "C:/a/AzurPromilia.exe")
        self.assertFalse(game_version.SERVER.exists(), "一直是国服的，多一个文件都不写")
        game_version.met("ja", "")
        stamp = game_version.SERVER.stat().st_mtime_ns
        game_version.met("ja", "")
        self.assertEqual(stamp, game_version.SERVER.stat().st_mtime_ns)
        game_version.met("zh-CN", "")
        self.assertEqual("zh-CN", game_version.server())
        game_version.SERVER.write_text("坏的", encoding="utf-8")
        self.assertIsNone(game_version.server())

    def test_the_page_says_it_was_not_checked_on_this_server(self):
        from src.kibo import data_pack
        with patch.object(data_pack.game_data, "packages", return_value=[(300, None)]), patch.object(game_version, "last_seen", return_value=400):
            self.assertEqual("old", data_pack.state().kind)
            game_version.met("ja", "")
            told = data_pack.state()
            self.assertEqual("abroad", told.kind, "国服更新没更新，和日服没有关系")
            for word in ("日服", "照国服做的", "没在这个服核对过", "在旁边看着"):
                self.assertIn(word, told.words)
            game_version.met("zh-CN", "")
            self.assertEqual("old", data_pack.state().kind)
        with patch.object(data_pack.game_data, "packages", return_value=[]):
            game_version.met("ja", "")
            self.assertEqual("none", data_pack.state().kind)

    def test_foreign_flies_with_the_terrain_anyway(self):
        """地形照用：和国服装的是哪一版没有关系。国服自己照旧要对得上。"""
        ground = NS(data=NS(version="35614636"))
        for lang, age in (("ja", "abroad"), ("zh-TW", "abroad"), ("zh-CN", "old"), (None, "old")):
            task = NS(config={}, _game_lang=lang, log_info=Mock())
            with self.subTest(lang=lang), patch.object(game_version, "last_seen", return_value=35700000), \
                    patch("src.kibo.exact_ground.ground_for", return_value=ground):
                self.assertEqual((ground, age), KiboRouteTask._ground_by_age(task, "xysg", 15.))


class DigitTests(unittest.TestCase):
    """2026-12-27 日服玩家：三趟都停在「坐骑不会往上飞」，人明明飞得起来。日服的数字是圆体，拿国服的样子去认，923 读成 28，按了一秒多的升降一半当成了没动。"""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("STORE", "SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, root / f"{name}.json"))

    def test_the_speed_is_read_with_its_own_glyphs(self):
        """真画面上的 613 读得对；拿错了字体的读不出，不许读成别的数。换回国服照旧。"""
        with patch.dict(REAL_SPEED, {"613": ROUND_613}):
            for lang, home, japan in ((None, 1024, None), ("ja", None, 613), ("zh-TW", 1024, None), ("zh-CN", 1024, None)):
                if lang:
                    game_version.met(lang, "")
                for height in (720, 900, 1080, 1440):
                    for shade in (0, 60, 140):
                        with self.subTest(lang=lang, height=height, shade=shade):
                            self.assertIn(read_speed(frame_with("1024", plain=shade, height=height)), (1024, None))
                            self.assertIn(read_speed(frame_with("613", plain=shade, height=height)), (613, None))
                self.assertEqual((home, japan), tuple(read_speed(frame_with(text, plain=60)) for text in ("1024", "613")))
            game_version.choose("ja")                          # 他自己在设置里选的也算
            self.assertEqual(613, read_speed(frame_with("613", plain=60)))

    def test_a_faint_four_is_not_a_one(self):
        """42 的 4 左半边快没了，以前读成 12。"""
        faint = """
            00000011000000121211100
            00000134200001233332210
            00000356310002444333310
            00001466410013532223421
            00001346400014420123431
            00002235400012210113441
            00012135400001101113431
            00011125400000001123421
            01121135410000001233310
            12222236510000012332210
            12333346620011233321110
            12333357620013343211110
            01122346520024543221110
            00011235410025653222110
            00000123200013544433211
            00000111100002322222211""".split()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for y, row in enumerate(faint, 788):
            for x, deep in enumerate(row, 1128):
                if deep != "0":
                    frame[y, x] = np.array(TEXT_BGR) - 90 * (9 - int(deep)) // 9
        game_version.met("ja", "")
        self.assertIsNone(read_speed(frame))

    def drawn(self, text):
        """照样板画一个数，每个数字占一样宽，「1」两边空着。"""
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for n, c in enumerate(text):
            wide = max(5, round(speed_gauge._ROUND[c][0] * 16))
            ink = np.array([int(v) for v in speed_gauge._ROUND[c][1]], np.float32).reshape(14, 10) / 9
            for y, row in enumerate(cv2.resize(ink, (wide, 16), interpolation=cv2.INTER_LINEAR), 787):
                for x, deep in enumerate(row, 1128 + 12 * n + (11 - wide) // 2):
                    frame[y, x] = np.round(np.maximum(np.array(TEXT_BGR) - 90 * (1 - deep), 0))
        return frame

    def test_the_numbers_a_flight_goes_through(self):
        """飞起来常见的几档，还有「1」多的：不许只读出前面一位。"""
        game_version.met("ja", "")
        for text in ("550", "804", "891", "923", "935", "980", "1024", "1171"):
            with self.subTest(text=text):
                self.assertEqual(int(text), read_speed(self.drawn(text)))
        self.assertIsNone(read_speed(self.drawn("11")), "淡的时候 1189 只剩头一竖")

    def test_the_server_is_written_down_even_while_it_is_being_read(self):
        """每一眼都在读这份文件，正读着的时候换不了：等一下再换，不能就这样算了。"""
        real, tries = os.replace, []

        def busy(source, target):
            tries.append(target)
            if len(tries) < 3:
                raise PermissionError
            real(source, target)
        with patch.object(game_version.os, "replace", busy), patch.object(game_version.time, "sleep"):
            game_version.met("ja", "")
        self.assertEqual("ja", game_version.server())
        with patch.object(game_version.os, "replace", side_effect=PermissionError), patch.object(game_version.time, "sleep"):
            game_version.met("zh-TW", "")                      # 一直换不了的，不报错
        self.assertEqual("ja", game_version.server())

    def test_back_from_a_wrong_guess(self):
        """半路当成过国服，又认回日服：重新记下，后半趟不能拿国服的字去认。"""
        task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_feedback_sessions={"ja": Mock()}, _game_lang="ja", _met_home=True)
        with patch("ok.BaseTask.fix_texts", lambda task, boxes: boxes), patch.object(locale, "observe"), patch("src.tasks.KiboRouteTask._met") as met:
            task.fix_texts([])
            task.fix_texts([])
        met.assert_called_once_with("ja")

    def test_eggs_are_not_called_gone(self):
        """米数读不出来，图标对不上哪个巢：不能记成没有蛋。"""
        from src.kibo import egg_sightings
        with patch.object(egg_sightings, "started", side_effect=AssertionError("还是去看了")):
            game_version.met("zh-TW", "")
            self.assertRaises(AssertionError, egg_sightings.update, "20261227_000000")
            game_version.met("ja", "")
            self.assertRaises(AssertionError, egg_sightings.started, "x")
            self.assertEqual({}, egg_sightings.update("20261227_000000"))

    def test_what_we_have_no_picture_of_is_not_guessed(self):
        """蛋、特殊奇波离多远：没有日服的真画面可核，不拿国服的字去认。"""
        frame, seen = frame_with("1024", plain=60), screen_marker.Seen(100, 100, .9, (-24, 17))
        for lang, odd in (("ja", True), ("zh-TW", False), ("zh-CN", False)):
            game_version.met(lang, "")
            with self.subTest(lang=lang), patch.object(screen_marker, "DIGITS", Mock(exists=Mock(side_effect=AssertionError))), \
                    patch.object(nest_gauge, "_words", side_effect=AssertionError):
                for read in (lambda: nest_gauge._metres(frame, 900, 500, 1.), lambda: screen_marker._metres(frame, seen)):
                    if odd:
                        self.assertIsNone(read())
                    else:
                        self.assertRaises(AssertionError, read)

    def test_a_press_with_no_reading_is_not_called_stuck(self):
        """读不出数的一按照样算升了，也不会说坐骑不会飞；以前读成 28 的那种，就是当成没动。"""
        for reading, idle in ((None, False), (28, True)):
            proof, gave_up, rates = ClimbProof(), False, FlightRates()
            for k in range(6):
                watch = HoldWatch(rates, 1, False, roof=False)
                watch.sample(reading, 0.)
                t = next((n * .1 for n in range(1, 25) if watch.sample(reading, n * .1)), 2.5)
                hold = watch.finish(t)
                self.assertIs(idle, hold.idle)
                self.assertEqual(idle, hold.metres == 0)
                gave_up = proof.feed(hold, 100. * (k // 2), 0.) or gave_up
            self.assertIs(idle, gave_up)


class InstalledTests(unittest.TestCase):
    """找得到日服装在哪，只用来认服和说话。写法来自第三方资料，没有实机看过。"""

    def layout(self, root):
        game = Path(root) / "YostarGames" / "AZUPRO_JP"
        (game / "AZUPRO_JP_Gamelauncher").mkdir(parents=True)
        exe = game / "AzurPromiliaJP.exe"
        exe.write_bytes(b"")
        boss = game / "AZUPRO_JP_Gamelauncher" / "AZUPRO_JP_Gamelauncher.exe"
        boss.write_bytes(b"")
        return exe, boss, [("アズールプロミリア", str(game), str(boss), f'"{game / "uninstall.exe"}"'), ("アズールプロミリア", "", str(boss) + ",0", ""),
                           ("AZUPRO", "", "", f'"{boss.parent / "uninstall.exe"}" /S')]

    def test_found_but_never_opened(self):
        with tempfile.TemporaryDirectory() as root:
            exe, boss, rows = self.layout(root)
            for row in rows:
                with self.subTest(row=row):
                    self.assertEqual([(exe, "ja")], launch.foreign_games(lambda: [("别的软件", "", "", ""), row]))
                    self.assertEqual([], launch.installed_games(lambda: [row]), "不能当成国服或 WeGame 的")
            manager = NS(device_dict={}, config={"pc_full_path": ""})
            with self.assertRaises(launch.LaunchPaused) as said:
                launch.game_path(manager, lambda: [], lambda: [(exe, "ja")])
            for word in ("日服", "Yostar公式ランチャー", "进到大世界", "不会替你开"):
                self.assertIn(word, str(said.exception))
            from src.kibo.plain_words import classify, plain
            self.assertEqual(("manual", str(said.exception)), (classify(said.exception), plain(said.exception)), "首页也要照原话说")
            manager.config["pc_full_path"] = str(exe)
            agent = Mock()
            with self.assertRaises(launch.LaunchPaused) as said:
                launch.start_via_launcher(agent, exe, None, lambda: None, Mock(), session=2)
            self.assertIn("请手动把游戏开到大世界后再开始跑图", str(said.exception))
            agent.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
