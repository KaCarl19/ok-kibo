import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import game_locale as locale
from src.kibo import map_service  # noqa: F401  加 apmap 路径，测试里能 import bsm
from src.kibo.ai_control import paid_screen
from src.kibo.game_launcher import decision
from src.kibo.servers import Proof
from src.kibo.teleport import map_header
from src.tasks.AIControlTask import AIControlMixin

TW = [
    ("冒險地圖", "冒险地图"), ("世界地圖", "世界地图"), ("汐變圜影7層", "汐变圜影7层"),
    ("新芽山谷", "新芽山谷"), ("弗利斯城邦", "弗利斯城邦"), ("夏露露村", "夏露露村"),
    ("起飛 雙擊", "起飞 双击"), ("退出騎乘", "退出骑乘"), ("開啟騎乘輪盤 長按", "开启骑乘轮盘 长按"),
    ("星結奇波", "星结奇波"), ("動作表情", "动作表情"), ("騎乘", "骑乘"), ("編隊", "编队"),
    ("召喚出奇波", "召出奇波"), ("坐騎", "坐骑"), ("載具", "载具"), ("點擊編輯輪盤", "点击编辑轮盘"),
    ("幫助 心得 家園中樞 離開家園 背包 星臨圖志 星源之庭 成就", "帮助 心得 家园中枢 离开家园 背包 星临图志 星源之庭 成就"),
]
JA = [
    ("冒険マップ", "冒险地图"), ("ワールドマップ", "世界地图"), ("潮汐の円環0層", "汐变圜影0层"),
    ("芽吹の谷", "新芽山谷"), ("都市国家フリス", "弗利斯城邦"), ("シャルル村", "夏露露村"),
    ("キボに乗る", "骑乘"), ("マウント管理（長押し）", "开启骑乘轮盘 长按"), ("キボとスターリンク", "星结奇波"),
    ("エモート", "动作表情"), ("キボを呼び戻す", "唤回奇波"), ("編成", "编队"),
    ("マウント", "坐骑"), ("乗りもの", "载具"), ("タップしてホイールを編集", "点击编辑轮盘"),
    ("高度アップ", "提升高度"), ("高度ダウン", "降低高度"), ("キボから降りる", "退出骑乘"),
    ("ワープ", "传送"),
]


class LocaleTests(unittest.TestCase):
    def test_phrases_and_mainland(self):
        for foreign, cn in TW + JA:
            with self.subTest(text=foreign):
                self.assertEqual(locale.canonical(foreign), cn)
                self.assertEqual(locale.canonical(cn), cn)
        for text in ("编成", "提升高度 / 降低高度", " 前往 石门  "):
            self.assertEqual(locale.canonical(text), text)
        # 软件语言是繁体时框架先转了简体，「召唤出奇波」只会来自繁中服，照样换成国服用词。Claude
        self.assertEqual(locale.canonical("召唤出奇波"), "召出奇波")
        for header, floor in [(TW[0][0], TW[2][0]), (JA[0][0], JA[2][0])]:
            self.assertTrue(map_header(locale.canonical(header), locale.canonical(floor)))

    def test_japanese_flight_hud(self):
        from src.kibo.mounts import flight_hud
        def hud(*boxes):
            return flight_hud("".join(locale.canonical(b, "ja") for b in boxes))
        self.assertEqual(hud("離陸", "Space", "を2回押す", "キボから降りる", "T"), "地面")
        self.assertEqual(hud("高度アップ", "Space", "高度ダウン", "Ctrl", "キボから降りる"), "空中")
        self.assertEqual(hud("キボから降りる", "T", "マウント管理（長押し）"), "上马中")

    def test_foreign_negative_hints(self):
        from src.kibo.mounts import flight_hud
        for lang, hints in (("ja", ["離陸できません", "を2回押す"]),
                            ("ja", ["離陸", "不可", "を２回押す"]),
                            ("zh-TW", ["不可", "起飛", "雙擊"]),
                            ("zh-TW", ["無法起飛", "雙擊"])):
            text = "".join(locale.canonical(t, lang) for t in hints)
            self.assertIsNone(flight_hud(text))
        self.assertEqual(flight_hud(locale.canonical("起飛 雙擊", "zh-TW")), "地面")

    def test_half_width_and_won(self):
        self.assertEqual(locale.canonical("ﾜｰﾌﾟ"), "传送")
        self.assertEqual(locale.canonical("高度ｱｯﾌﾟ Space"), "提升高度 Space")
        for text in ("ｼｮｯﾌﾟ", "₩1,200", "1,200원", "KRW 100", "100 KRW"):
            self.assertTrue(paid_screen([SimpleNamespace(name=text)]), text)
            self.assertEqual(decision([SimpleNamespace(name=text)], False)[0], "遇到氪金画面")
        self.assertFalse(locale.PRICE.search("10원소"))

    def test_misreads(self):
        for text in ("キポに乗る", "キ ボ に 乗 る", "キボに秉る"):
            self.assertEqual(locale.canonical(text), "骑乘")
        self.assertEqual(locale.canonical("キボを呼び戾す"), "唤回奇波")
        self.assertEqual(locale.canonical("マウント管理 ( 長押し )"), "开启骑乘轮盘 长按")
        self.assertEqual(locale.canonical("ここでひとやすみ"), "ここでひとやすみ")

    def test_detect(self):
        self.assertEqual([locale.detect(t) for t in ("开启地图", "開啟地圖", "あい", "キボ", "123", "能カ", "ロエ")],
                         ["zh-CN", "zh-TW", "ja", "ja", None, "zh-CN", None])
        task = SimpleNamespace()
        locale.observe(task, ["キボ", "キポ", "開啟"])
        locale.observe(task, ["地图", "编队", "骑乘", "开启骑乘轮盘", "星结奇波", "动作表情", "唤回奇波", "任务"])
        self.assertEqual(task._game_lang, "zh-CN")  # 两个日文框占比太低，不翻成日服
        locale.observe(task, ["キボに乗る", "エモート管理", "キボとスターリンク", "冒険マップ"])
        self.assertEqual(task._game_lang, "ja")
        locale.observe(task, ["地图"] * 4)
        self.assertEqual(task._game_lang, "ja")  # 认定外服后不被简体框拉回

    def test_mainland_misreads_stay_mainland(self):
        # Claude：国服画面偶发读出繁体字或形近片假名，不能把国服玩家判成外服（会关掉自动启动、AI 操控）。
        task = SimpleNamespace()
        for _ in range(20):
            locale.observe(task, ["编队", "骑乘", "开启骑乘轮盘 长按", "星结奇波", "动作表情", "唤回奇波"])
        locale.observe(task, ["體力", "能カ", "後"])
        self.assertEqual(task._game_lang, "zh-CN")

    def test_a_name_in_traditional_characters_is_one_vote(self):
        """玩家 2026-12-25：国服一直被说成繁中服。名字里带繁体字的，一直挂在画面上：看多少眼都只算一票。"""
        task = SimpleNamespace()
        for _ in range(30):
            locale.observe(task, ["淚之龍"])
        self.assertIsNone(getattr(task, "_game_lang", None))
        locale.observe(task, ["编队", "骑乘"])
        for _ in range(30):
            locale.observe(task, ["淚之龍"])
        self.assertEqual("zh-CN", task._game_lang)

    def test_a_wrong_guess_is_taken_back(self):
        """头几眼正好都是别人的繁体名字：先认成了繁中服，看到国服的菜单就改回来。真的繁中服、日服不会被带回去。"""
        home = ["编队", "骑乘", "开启骑乘轮盘 长按", "星结奇波", "动作表情", "唤回奇波", "任务", "设置", "图鉴", "传送点", "奇波小屋", "家园中枢", "战斗信息", "装备强化", "点击空白处关闭"]
        task = SimpleNamespace()
        locale.observe(task, ["淚之龍", "夢裡花開", "無憂"])
        self.assertEqual("zh-TW", task._game_lang)
        for name in home:
            locale.observe(task, [name])
        self.assertEqual("zh-CN", task._game_lang)
        abroad = SimpleNamespace()
        locale.observe(abroad, "幫助 心得 家園中樞 離開家園 背包 星臨圖志 星源之庭 成就 設定 編隊 騎乘 傳送點 戰鬥 裝備強化 點擊空白處關閉".split())
        for name in home:
            locale.observe(abroad, [name])
        self.assertEqual("zh-TW", abroad._game_lang, "外服的字一直在两成以上，不改")

    def test_a_sure_file_keeps_what_the_screen_said(self):
        """打久了，国服写法的字越攒越多，外服的字掉到两成以下。文件确凿说是繁中服、画面也认成过繁中服的，不再改；文件不确凿、没有文件的，照旧改回国服。"""
        from src.kibo.servers import Proof
        home = ["编队", "骑乘", "开启骑乘轮盘 长按", "星结奇波", "动作表情", "唤回奇波", "任务", "设置", "图鉴", "传送点", "奇波小屋", "家园中枢", "战斗信息", "装备强化", "点击空白处关闭"]
        for proof, after in ((Proof("zh-TW", "", True), "zh-TW"), (Proof("zh-TW", "", False), "zh-CN"), (None, "zh-CN"), (Proof("ja", "", True), "zh-CN"), (Proof("zh-CN", "", True), "zh-CN")):
            task = SimpleNamespace(_server_proof=proof)
            with self.subTest(proof=proof), patch("src.kibo.game_version.chosen", return_value=""):
                locale.observe(task, ["淚之龍", "夢裡花開", "無憂"])
                self.assertEqual("zh-TW", task._screen_lang)
                for name in home:
                    locale.observe(task, [name])
                self.assertEqual(after, task._screen_lang)

    def test_traditional_menu_flips(self):
        task = SimpleNamespace()
        locale.observe(task, "幫助 心得 家園中樞 離開家園 背包 星臨圖志 星源之庭 成就".split())
        self.assertEqual(task._game_lang, "zh-TW")

    def test_payment_and_hud(self):
        for text in ("商城", "儲值", "購買", "ショップ", "有償", "¥ 9", "￥ 60", "980 円", "NT$ 90",
                     "150 TWD", "500 JPY", "20 HKD"):
            with self.subTest(text=text):
                self.assertTrue(paid_screen([SimpleNamespace(name=text)]))
                self.assertEqual(decision([SimpleNamespace(name=text)], False)[0], "遇到氪金画面")
        for group in (TW[6:14], JA[6:12]):
            self.assertEqual(decision([SimpleNamespace(name=t) for t, _ in group], True), ("就绪", None))

    def test_ai_read_only(self):
        for lang in ("ja", "zh-TW", None):
            t = Mock(_game_lang=lang, _child_readonly=False, allow_paid=True)
            t._frame.return_value = np.zeros((32, 32, 3), np.uint8)
            t._boxes.return_value, t._may_act = [], lambda t=t: AIControlMixin._may_act(t)
            for op in ("click", "drag", "down", "key", "scroll", "move", "mouse", "up"):
                with self.subTest(lang=lang, op=op), self.assertRaisesRegex(ValueError, "这一样软件还不会做" if lang else "AI 操控只读"):
                    AIControlMixin._execute(t, op, {}, 1)
            AIControlMixin._execute(t, "shot", {}, 1)
            AIControlMixin._execute(t, "ocr", {}, 2)
            self.assertEqual(t._read_image.call_count, 2)
            t._input.assert_not_called()

    def test_launcher_permissions(self):
        for lang in ("ja", "zh-TW"):
            for text in ("点击进入", "获得 点击下方空白处关闭", "月卡 关闭"):
                state, target = decision([SimpleNamespace(name=text)], False, True, True, lang=lang)
                self.assertIsNone(target)
                self.assertNotEqual(state, "点击")
            self.assertEqual(decision([], True, lang=lang), ("就绪", None))

    def test_executables(self):
        for name in (*locale.GAME_EXES, "azurpromiliaEU2.exe"):
            self.assertTrue(locale.game_exe(name))
        for name in ("AzurPromiliaLauncher.exe", "AzurPromiliaTest.exe", "AzurPromilia.exe.bak"):
            self.assertFalse(locale.game_exe(name))

    def test_missing_opencc_preserves_text_and_read_only(self):
        with patch.object(locale, "_cc", return_value=None):
            self.assertIsNone(locale.detect("尚未適配"))
            self.assertEqual(locale.canonical("尚未適配"), "尚未適配")
        locale.detect.cache_clear()
        locale.canonical.cache_clear()

    def test_parent_simplification_preserves_language(self):
        class Parent:
            def fix_texts(self, boxes):
                for box in boxes:
                    box.name = "召唤出奇波"

        class Task(locale.LocaleOCR, Parent):
            pass

        task = Task()
        boxes = [SimpleNamespace(name=name) for name in ("召喚出奇波", "離開家園", "開啟地圖")]  # 至少 3 块不一样的繁体字才认定繁中服
        task.fix_texts(boxes)
        self.assertEqual((task._game_lang, boxes[0].name), ("zh-TW", "召出奇波"))

    def test_airborne_hud_uses_existing_keycaps(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        frame = np.zeros((360, 640, 3), np.uint8)
        task = Mock(_game_lang="zh-TW")
        task.next_frame.return_value = frame
        task.ocr.return_value = [SimpleNamespace(name="退出骑乘")]
        with patch("bsm.mount.detect_flight_keycaps", return_value=True):
            self.assertEqual(KiboRouteTask._wheel_hud(task), "空中")
        with patch("bsm.mount.detect_flight_keycaps", return_value=False):
            self.assertIsNone(KiboRouteTask._wheel_hud(task))
            task._feedback.assert_called_with("hint_unknown", frame)

    def test_task_reports_saved_shots_on_exit(self):
        from src.tasks.KiboRouteTask import KiboRouteTask

        for failure in (None, RuntimeError("合成异常"), InterruptedError("任务停止")):
            task = SimpleNamespace(config={"我已了解键鼠模拟的封号风险": True}, log_info=Mock())

            def run(instance):
                instance._feedback_sessions["ja"] = SimpleNamespace(saved=2)
                if failure:
                    raise failure

            with patch.object(KiboRouteTask, "_run_route", run):
                if failure:
                    with self.assertRaises(type(failure)):
                        KiboRouteTask.run(task)
                else:
                    KiboRouteTask.run(task)
            message, = task.log_info.call_args.args
            self.assertIn("日服", message)
            self.assertIn("user_data/server_feedback/ja/ 保存 2 张", message)
            self.assertTrue(task.log_info.call_args.kwargs["notify"])

    def test_feedback(self):
        frame = np.random.default_rng(5).integers(40, 255, (319, 537, 3), dtype=np.uint8)
        with TemporaryDirectory() as root:
            shots = locale.FeedbackShots(root, "ja")
            self.assertTrue(shots.save("hud", frame))
            path, = shots.folder.glob("*.jpg")
            self.assertEqual(path.parent, Path(root) / "ja")
            self.assertRegex(path.name, r"^hud_\d{8}_\d{6}\.jpg$")
            saved = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(saved.shape, frame.shape)
            self.assertFalse(saved[int(319*.955):, :int(537*.30)].any())
            self.assertTrue(frame.min() >= 40)
            self.assertFalse(locale.FeedbackShots(root, "ja").save("hud", frame))
            for n in range(2):
                old = path.with_name(f"hud_20000101_00000{n}.jpg")
                path.rename(old)
                os.utime(old, (100, 100))
                self.assertTrue(shots.save("hud", frame))
                # 保存时可能跨秒，重新定位这次生成的文件，不复用首次时间戳。
                path, = (p for p in shots.folder.glob("hud_*.jpg") if not p.name.startswith("hud_20000101_"))
            os.utime(path, (100, 100))
            self.assertFalse(shots.save("hud", frame))
            for i in range(37):
                (shots.folder / f"old_{i}.jpg").touch()
            self.assertFalse(shots.save("toast", frame))
            self.assertEqual(shots.saved, 3)


class WhichServerTests(unittest.TestCase):
    """文件、他选的、画面，三样怎么合起来。光数票的另记一份，给动手那块对一对。"""
    TW = ["傳送點", "世界地圖", "退出騎乘", "召喚出奇波"]
    HOME = ["编队", "骑乘", "开启骑乘轮盘 长按", "星结奇波", "动作表情", "唤回奇波"]

    def setUp(self):
        self.chosen = self.enterContext(patch("src.kibo.game_version.chosen", return_value=""))

    def look(self, names, task=None, **more):
        task = task or SimpleNamespace(**more)
        locale.observe(task, names)
        return task

    def test_korean_is_abroad_but_not_made(self):
        """韩服只从文件认，算外服；一个韩文字都不认。文件说是韩服的，他选了别的服也不听。"""
        self.assertEqual(("zh-CN", "zh-TW", "ja"), locale.LANGS)
        self.assertEqual("韩服", locale.SERVERS["ko"])
        for chosen in ("", "zh-CN", "ja"):
            self.chosen.return_value = chosen
            for sure in (True, False):
                self.assertEqual("ko", self.look(self.HOME, _server_proof=Proof("ko", "", sure))._game_lang)
        self.assertEqual("编队", locale.canonical("编队", "ko"), "没有词表也不出错")

    def test_the_files_come_before_the_screen(self):
        task = self.look(["Lv.80"], _server_proof=Proof("zh-TW", "", True))
        self.assertEqual(("zh-TW", None), (task._game_lang, task._screen_lang), "一个字都没认出来，文件先说了算")
        task = self.look(self.HOME, _server_proof=Proof("ja", "", True))
        self.assertEqual(("ja", "zh-CN"), (task._game_lang, task._screen_lang), "对不上的留着，动手那块会停")

    def test_files_that_are_not_certain_or_say_china_wait_for_the_screen(self):
        for proof in (Proof("zh-TW", "", False), Proof("zh-CN", "", True), Proof(None, "", False), None):
            self.assertIsNone(getattr(self.look(["Lv.80"], _server_proof=proof), "_game_lang", None), proof)
            self.assertEqual("zh-CN", self.look(self.HOME, _server_proof=proof)._game_lang)

    def test_what_he_chose_comes_first_and_the_votes_go_on(self):
        self.chosen.return_value = "ja"
        task = self.look(self.HOME)
        self.assertEqual(("ja", "zh-CN"), (task._game_lang, task._screen_lang))
        self.chosen.return_value = ""
        self.assertEqual("zh-CN", self.look(self.HOME[:1], task)._game_lang, "改回自动认，前面数的票还在")

    def test_a_new_run_counts_from_the_start(self):
        task = self.look(self.TW)
        self.assertEqual("zh-TW", task._game_lang)
        task._game_lang = None
        del task._server_votes
        self.look(["Lv.80"], task)
        self.assertEqual((None, None), (task._game_lang, task._screen_lang))
