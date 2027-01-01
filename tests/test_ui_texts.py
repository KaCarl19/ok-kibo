"""界面文字：编号写错当场报错，每个大括号都有人填，简易模式看不到一句行话。颜色在深浅两套里都看得清。"""
import ast
from pathlib import Path
import re
from string import Formatter
import unittest

from src.ui import look, texts

ROOT = Path(__file__).resolve().parents[1]
# 规格第十一节「怎么写」那一串，加上功能清单最后那张「行话换成大白话」表的左边一栏
JARGON = """子会话 ChildSession 自动巡图 整图 预检 试算 演练 群落 同源 补飞 跳点 待核 大世界 贴地飞行 巡航 净空 短线 小段路线 观察站 扫描位
    标定 受阻 顶住 脱困 误差 刷新区 网格 覆盖 未扫 寻踪 双图 WGC BitBlt Pynput PostMessage OCR MCP Bark Webhook Token 令牌 冒烟 旁路
    看门狗 灰度 脉冲 航点 像素 坐标 面板 组件 预览 截图方式 调试 氪金 高级 专家 编辑模式""".split() + ["AI 接入"]
OTHER_NAMES = "全部收回 收回到这里 变成小窗口 拖出去 弹出 停靠 独立窗口 浮窗 自动巡图".split()      # 同一个动作只留一个叫法
KEY = re.compile(r"[a-z_0-9]+(\.[a-z_0-9]+)+")


def slots(key):
    return {name for _text, name, _spec, _conv in Formatter().parse(texts.TEXTS[key]) if name is not None}


def asked():
    """src/ui 里每一处 t("…") 或 texts.t("…")：(哪个文件第几行, 写了哪些编号, 给了哪些数, 是不是把一整包数传进去的)。"""
    for path in sorted((ROOT / "src/ui").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args or path.name == "texts.py":
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name != "t" or isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", "") != "texts":
                continue
            keys = [n.value for n in ast.walk(node.args[0]) if isinstance(n, ast.Constant) and isinstance(n.value, str) and KEY.fullmatch(n.value)]
            if any(isinstance(n, ast.JoinedStr) for n in ast.walk(node.args[0])):
                keys = []                                   # 拼出来的编号在各自的测试里查
            given = {k.arg for k in node.keywords}
            yield f"{path.name}:{node.lineno}", keys, given - {None}, None in given


class LookupTests(unittest.TestCase):
    def test_fills_the_blanks(self):
        self.assertEqual("停止　F9", texts.t("strip.stop", key="F9"))
        self.assertEqual("首页", texts.t("nav.home"))
        self.assertEqual("停止　F9", texts.t("strip.stop", key="F9", n=1))       # 多给的数不碍事

    def test_unknown_key_says_which(self):
        with self.assertRaisesRegex(KeyError, "没有这句话：strip.stpo"):
            texts.t("strip.stpo")

    def test_missing_number_says_which(self):
        with self.assertRaisesRegex(KeyError, "strip.stop.*key"):
            texts.t("strip.stop")

    def test_every_call_in_the_interface_is_right(self):
        """「键不缺、大括号都有人填」：不用真的把每个页面都打开一遍。"""
        self.assertGreater(len(list(asked())), 50)
        for where, keys, given, packed in asked():
            for key in keys:
                with self.subTest(where=where, key=key):
                    self.assertTrue(key in texts.TEXTS, "没有这句话")
                    if not packed:
                        self.assertLessEqual(slots(key), given)


class SentenceTests(unittest.TestCase):
    def test_short_instructions_still_say_what_to_do_and_what_can_go_wrong(self):
        for key, required in (
                ("mods.coming_how", ("安装", "更新")),
                ("hunt.tiers_note", ("游戏里的大地图", "左上角", "等级")),
                ("phone.first", ("Windows", "专用网络", "允许")),
                ("phone.plain", ("家里", "没有加密", "Wi-Fi", "看到", "操作")),
                ("grab.need", ("跟前", "20 米", "站在地上", "普通")),
                ("tools.about", ("解谜", "地图", "自己")),
                ("ai.unchecked", ("还没有真的连过", "第 4 步"))):
            with self.subTest(key=key):
                words = texts.t(key)
                for term in required:
                    self.assertIn(term, words)
                self.assertLessEqual(len(words), 40)

    def test_no_key_written_twice(self):
        """字典里同一个编号写两遍，Python 不报错，前一句就悄悄没了。"""
        tree = ast.parse((ROOT / "src/ui/texts.py").read_text(encoding="utf-8"))
        keys = [k.value for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict) for k in node.value.keys]
        self.assertEqual(set(), {k for k in keys if keys.count(k) > 1})
        self.assertEqual(set(texts.TEXTS), set(keys))

    def test_well_formed(self):
        for key, text in texts.TEXTS.items():
            with self.subTest(key=key):
                self.assertRegex(key, f"^{KEY.pattern}$")
                self.assertTrue(text.strip())
                self.assertEqual(text, text.strip())
                self.assertTrue(all(name.isidentifier() for name in slots(key)))

    def test_simple_mode_has_no_jargon(self):
        for key, text in texts.SIMPLE.items():
            for word in JARGON:
                with self.subTest(key=key, word=word):
                    self.assertNotIn(word, text)
        for key in (key for key in texts.ADVANCED if key.startswith("auto.")):       # 自动跑图那一页只在进阶，也不写行话
            self.assertEqual([], [word for word in JARGON if word in texts.ADVANCED[key]], key)

    def test_one_name_for_one_action(self):
        for key, text in texts.TEXTS.items():
            for word in OTHER_NAMES:
                with self.subTest(key=key, word=word):
                    self.assertNotIn(word, text)

    def test_nothing_says_only_the_background_will_do(self):
        """主人 2026-12-25：每一样两种桌面都能用。留着一句「只能在后台跑」，用自己桌面的人就不去点了。只有让别的 AI 动手（door.desk）还只在后台。"""
        only = re.compile("只能在后台|只能这样跑|不能这样跑|只有在后台跑|要在后台跑[：，。]|只在后台跑的时候|奇波」?不行")
        self.assertEqual([], [key for key, words in texts.TEXTS.items() if only.search(words)])
        for key in ("start.where_none", "start.back_no", "child.none", "child.on_no", "trouble.pass.4", "trouble.login.9"):
            self.assertIn("打奇波", texts.t(key), key)

    def test_my_own_desktop_says_what_to_mind(self):
        """选「用我现在的桌面」的地方，写清切走了会怎样、等多久。"""
        for key in ("first.where_desk_note", "daily.desk_note", "tip.hunt_desk"):
            self.assertRegex(texts.t(key), "鼠标键盘.+3 分钟", key)

    def test_risk_box_is_word_for_word(self):
        """风险勾旁边的字一个都不改，和任务设置里的键一样。"""
        self.assertEqual("我已了解键鼠模拟的封号风险", texts.t("first.risk_box"))

    def test_every_kind_of_help_is_complete(self):
        from src.kibo.plain_words import HELP, PC
        for case in HELP:
            for part in ("short", "1", "2", "main") + (() if case == "pc" else ("line",)):
                with self.subTest(case=case, part=part):
                    self.assertIn(f"case.{case}.{part}", texts.SIMPLE)
        for which in PC:
            self.assertIn(f"case.pc.{which}", texts.SIMPLE)
            self.assertIn(f"case.pc.{which}_fix", texts.SIMPLE)


def light(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= .03928 else ((p + .055) / 1.055) ** 2.4 for p in parts)
    return .2126 * r + .7152 * g + .0722 * b


def contrast(one, two):
    low, high = sorted((light(one), light(two)))
    return (high + .05) / (low + .05)


class LookTests(unittest.TestCase):
    # 字压在什么底上，要多清楚：正文 4.5，图案和边 3
    PAIRS = (("text", "surface", 4.5), ("text", "window", 4.5), ("text", "sidebar", 4.5), ("text", "soft", 4.5), ("text2", "surface", 4.5),
             ("text2", "soft", 4.5), ("text2", "sidebar", 4.5), ("text3", "surface", 4.5), ("text3", "sidebar", 4.5), ("accent_text", "surface", 4.5),
             ("accent_text", "soft", 4.5), ("on_accent", "accent", 4.5), ("on_stop", "stop", 4.5), ("bad", "surface", 4.5), ("bad", "sidebar", 4.5),
             ("text", "bad_soft", 4.5), ("bad", "bad_soft", 3), ("text", "found_soft", 4.5), ("found", "found_soft", 3), ("found", "surface", 4.5),
             ("good", "surface", 4.5), ("warn", "warn_soft", 4.5), ("accent", "window", 3), ("line", "soft", 1.2), ("accent", "soft", 3))

    def test_readable_in_both_themes(self):
        for ink, paper, need in self.PAIRS:
            for dark in (True, False):
                with self.subTest(ink=ink, paper=paper, dark=dark):
                    self.assertGreaterEqual(contrast(look.color(ink, dark), look.color(paper, dark)), need)

    def test_colours_are_six_digits(self):
        for name, pair in look.COLORS.items():
            for value in pair:
                self.assertRegex(value, "^#[0-9A-F]{6}$", name)

    def test_unknown_colour_is_an_error(self):
        with self.assertRaises(KeyError):
            look.color("pink", True)

    def test_nothing_smaller_than_twelve(self):
        self.assertEqual(12, min(size for size, _weight in look.FONTS.values()))

    def test_every_dot_has_its_own_shape_and_a_real_colour(self):
        """不靠颜色分：每种状态一个图案，9 种。"""
        self.assertEqual({"ring", "dot", "check", "spin", "eye", "star", "alert", "pause", "link"}, set(look.DOTS))
        self.assertLessEqual(set(look.DOTS.values()), set(look.COLORS))


if __name__ == "__main__":
    unittest.main()
