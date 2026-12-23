"""发给 AI 的资料：只有白名单里的几样，名字一律取自游戏资料。账号、昵称、坐标、电脑名、路径塞进来都要抛错。

样本借别的测试里编的，不是游戏资料，也不是谁的真名字。
"""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.kibo.ai import profile as f
from src.kibo.channel import tools, work
from src.kibo.petbox import store
from tests import test_petbox_kit as kit
from tests.test_battle_roster import sample as battle_sample
from tests.test_growth_data import SAMPLE as GROWTH

NICK, OTHER_NICK = "煤球二号", "我家的宝"
NAMES = {"阿扇", "小旗", "石一", "布团", "硬壳", "红石一"}
GOOD = {"heroes": [{"name": "阿扇", "level": 60, "rank": 5, "skills": {"星鸣技": 6}, "spirit": 50, "gear": 10}],
        "kibo": [{"name": "石一", "count": 3, "level": 40, "grade": "S", "special": {"异色": 1}, "factors": ["硬壳"]}],
        "stock": {"红石一": 12}}


def room(root):
    """在一个空文件夹里摆好假的游戏资料，返回查资料要用的 Desk。"""
    packs = root / "packs" / "9"
    packs.mkdir(parents=True)
    for name, raw in (("battle.json", battle_sample()), ("petbox.json", kit.raw()), ("growth.json", GROWTH)):
        (packs / name).write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return tools.Desk(packs=root / "packs", roster=root / "roster.json", box=root / "box.sqlite", clock=lambda: kit.NOW)


class Case(unittest.TestCase):
    """一个临时文件夹里的全套假资料。"""

    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.desk = room(self.root)
        self.live_here()

    def live_here(self):
        self.enterContext(patch.object(work, "GROWTH_FILE", self.desk.box.with_name("bag.json")))
        self.enterContext(patch.object(f, "_machine", return_value={"shimizu-pc", "yamada", "山田太郎"}))

    def roster(self, *rows):
        self.desk.roster.write_text(json.dumps({"characters": list(rows)}, ensure_ascii=False), encoding="utf-8")

    def warehouse(self, *sights):
        with_box = store.Store(self.desk.box, kit.facts(), clock=lambda: kit.NOW)
        with_box.take({1: list(sights)}, len(sights))
        with_box.close()

    def full(self):
        """名单、仓库、背包都有。仓库里有两只起过名字的。"""
        self.roster({"id": 1, "name": "阿扇", "level": 60, "rank": 5, "skills": {"星鸣技": 6}, "spirit": 50, "gear": 10}, {"id": 2, "level": 55})
        self.warehouse(kit.sight(1, 1, level=40, grade=7, nickname=NICK, factors=[71, 72]), kit.sight(1, 2, special=1), kit.sight(1, 3, species=21, nickname=OTHER_NICK))
        self.desk.box.with_name("bag.json").write_text(json.dumps({"stock": {"3:11": 12, "蓝石一": 3}}, ensure_ascii=False), encoding="utf-8")
        return f.build(self.desk)


class BuildTests(Case):
    def test_what_the_other_side_gets(self):
        made = self.full()
        self.assertEqual({"heroes", "kibo", "stock"}, set(made.data))
        self.assertEqual({"name": "阿扇", "level": 60, "rank": 5, "skills": {"星鸣技": 6}, "spirit": 50, "gear": 10}, made.data["heroes"][0])
        self.assertEqual({"name": "小旗", "level": 55}, made.data["heroes"][1])
        self.assertEqual({"name": "石一", "count": 2, "level": 40, "grade": "S", "special": {"异色": 1}, "factors": ["硬壳", "快手"]}, made.data["kibo"][0])
        self.assertEqual({"红石一": 12, "蓝石一": 3}, made.data["stock"])
        for word in ("阿扇", "60 级", "星鸣技 6", "石一", "2 只", "异色 1 只", "硬壳", "红石一 12"):
            self.assertIn(word, made.text)
        json.dumps(made.data)

    def test_names_given_by_the_user_never_appear(self):
        made = self.full()
        for nick in (NICK, OTHER_NICK):
            self.assertNotIn(nick, made.text + json.dumps(made.data, ensure_ascii=False))
        self.assertNotRegex(made.text, r"第 \d+ 屋|坐标")

    def test_stored_names_are_not_trusted(self):
        """名单文件里的名字可能是用户自己改的。只认编号，名字从游戏资料里取。"""
        self.roster({"id": 1, "name": NICK, "level": 60})
        made = f.build(self.desk)
        self.assertEqual("阿扇", made.data["heroes"][0]["name"])
        self.assertNotIn(NICK, made.text)

    def test_bag_given_by_the_page(self):
        self.assertEqual({"红石一": 7}, f.build(self.desk, {"红石一": 7}).data["stock"])
        with self.assertRaises(f.Leak):
            f.build(self.desk, {NICK: 7})
        with self.assertRaises(f.Leak):
            f.build(self.desk, {"红石一": 7.5})

    def test_nothing_read_yet(self):
        made = f.build(self.desk)
        self.assertEqual({}, made.data)
        for word in ("角色", "仓库", "背包"):
            self.assertIn(word, made.text)
        self.assertFalse(self.desk.box.exists(), "只是看一眼，不该建文件")

    def test_no_game_data_means_no_names_at_all(self):
        """没有游戏资料就核对不了名字，宁可不发，并且说一声。"""
        self.full()
        made = f.build(replace(self.desk, packs=self.root / "没有"))
        self.assertEqual({}, made.data)
        for word in ("阿扇", NICK, "红石一"):
            self.assertNotIn(word, made.text)
        self.assertIn("核对不了", made.text)

    def test_hand_filled_kibo_are_used_until_the_warehouse_is_read(self):
        self.desk.roster.write_text(json.dumps({"characters": [], "kibo": [{"id": 901, "name": NICK, "level": 30}]}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual([{"name": "风团子", "count": 1, "level": 30}], f.build(self.desk).data["kibo"])

    def test_unclear_ones_are_left_out(self):
        self.warehouse(kit.sight(1, 1), kit.sight(1, 2, sure=.5))
        made = f.build(self.desk)
        self.assertEqual(1, sum(row["count"] for row in made.data["kibo"]))
        self.assertIn("1 只没认清", made.text)

    def test_long_lists_are_cut_and_said(self):
        self.warehouse(*(kit.sight(1, n + 1, species=100 + n) for n in range(20)))
        with patch.object(f, "ROWS", 5):
            made = f.build(self.desk)
        self.assertEqual(5, len(made.data["kibo"]))
        self.assertIn("还有 15 种", made.text)

    def test_reads_without_touching_the_files(self):
        self.full()
        before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.iterdir() if p.is_file()}
        f.build(self.desk)
        self.assertEqual(before, {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.iterdir() if p.is_file()})

    def test_broken_files_are_no_reason_to_stop(self):
        self.desk.roster.write_text("{坏的", "utf-8")
        self.desk.box.write_bytes(b"not a database" * 100)
        (self.root / "bag.json").write_text("[]", "utf-8")
        self.assertEqual({}, f.build(self.desk).data)


class LeakTests(unittest.TestCase):
    """多出一个字段、多一个不认识的词，都要抛错。"""

    def refused(self, data):
        with self.assertRaises(f.Leak) as caught, self.assertLogs(f.logger, "WARNING") as logs:
            f.check(data, NAMES)
        said = str(caught.exception) + "\n".join(logs.output)
        for word in ("123456789", NICK, "小明的家", "山田", "DESKTOP", "C:\\", "35.6"):
            self.assertNotIn(word, said, "报错的话里也不能带出来")

    def test_good_one_passes(self):
        f.check(GOOD, NAMES)
        f.check({}, NAMES)

    def test_one_field_too_many(self):
        for key, value in (("uid", "123456789"), ("UID", 123456789), ("nickname", NICK), ("昵称", NICK), ("player", "山田"), ("home", "小明的家"), ("x", 35.6), ("坐标", [1, 2]),
                           ("where", "第 3 屋第 4 格"), ("server", "国服一区"), ("path", "C:\\Users\\山田"), ("computer", "DESKTOP-ABC"), ("photo", "data:image/png;base64,AAAA"), (NICK, 1)):
            with self.subTest(key):
                self.refused(GOOD | {key: value})
                self.refused({"heroes": [GOOD["heroes"][0] | {key: value}]})
                self.refused({"kibo": [GOOD["kibo"][0] | {key: value}]})
                if key != "UID":
                    self.refused({"heroes": [GOOD["heroes"][0] | {"skills": {key: value}}]})

    def test_a_known_field_with_something_else_inside(self):
        for part, change in (("heroes", {"name": NICK}), ("heroes", {"name": "C:\\Users\\山田"}), ("heroes", {"level": "123456789"}), ("heroes", {"level": 123456789}),
                             ("heroes", {"level": 35.6}), ("heroes", {"level": True}), ("heroes", {"skills": [NICK]}), ("heroes", {"skills": {"星鸣技": 123456789}}),
                             ("kibo", {"name": NICK}), ("kibo", {"name": f"石一（{NICK}）"}), ("kibo", {"grade": NICK}), ("kibo", {"factors": [NICK]}), ("kibo", {"factors": NICK}),
                             ("kibo", {"special": {NICK: 1}}), ("kibo", {"special": NICK}), ("kibo", {"count": 0})):
            with self.subTest(part=part, change=change):
                self.refused({part: [GOOD[part][0] | change]})

    def test_bag(self):
        for stock in ({NICK: 1}, {"红石一": NICK}, {"红石一": 1.5}, {"红石一": -1}, {"红石一": True}, [NICK], NICK, {("红石一",): 1}):
            with self.subTest(stock):
                self.refused({"stock": stock})

    def test_rows_that_are_not_rows(self):
        for data in ({"heroes": NICK}, {"heroes": [NICK]}, {"kibo": {"name": "石一"}}, {"heroes": [{"level": 60}]}):
            with self.subTest(data):
                self.refused(data)

    def test_a_field_added_to_the_builder_by_mistake(self):
        """以后谁在 build 里顺手多带一样，这里就要红。"""
        with TemporaryDirectory() as folder:
            desk = tools.Desk(packs=Path(folder) / "9", roster=Path(folder) / "x", box=Path(folder) / "y")
            with patch.object(f, "_heroes", return_value=[{"name": "阿扇", "uid": "123456789"}]), patch.object(f, "_names", return_value=NAMES), \
                    self.assertLogs(f.logger, "WARNING"), self.assertRaises(f.Leak):
                f.build(desk)


class ScanTests(Case):
    """往外发的每一段话（问题、软件算好的、工具查到的）都要过这一关。"""

    def setUp(self):
        super().setUp()
        self.made = self.full()

    def refused(self, text):
        with self.assertRaises(f.Leak) as caught:
            self.made.scan(text, "你问的话")
        self.assertIn("你问的话", str(caught.exception))
        for word in (NICK, "shimizu", "yamada", "山田", "123456789", "secret", "35.6"):
            self.assertNotIn(word, str(caught.exception).lower())

    def test_private_things(self):
        for text in (f"我的{NICK}该给谁", f"{OTHER_NICK}好不好", "日志在 C:\\Users\\yamada\\secret.txt", "见 d:/games/secret", r"\\nas\secret", "/Users/secret/x", "%APPDATA%\\x", "我的 UID 是 123456789",
                     "uid:123456789", "账号 123456789", "坐标 35.6, 12", "我在坐标（35.6，12）", "SHIMIZU-PC 上跑的", "yamada 的角色", "山田太郎的奇波", "%USERPROFILE%",
                     "file:///C:/secret", "我的账号是secret.me@example.com，读不全", "写信给 secret@example.com"):
            with self.subTest(text):
                self.refused(text)

    def test_ordinary_talk_passes(self):
        for text in ("周常暗焰兽带谁去打？", "阿扇 60 级，差 19620 个铜板", "石一在哪能抓到", "怪 79–100 级，潜能最高 SSS", "星决技 164%→344%", "1/3 的几率", "12-22 10:31 读的",
                     "一天 240 体力，1/2/3 队都行", "第 3 屋第 4 格", "yamadada 不是名字", "",
                     "造成180%攻击力的沙属性伤害与120%攻击力的雾属性伤害", "暴击60%爆伤150%够吗", "攻击 100%50% 两档", "https://example.com/post/1 里说的配队行吗", "@所有人 是什么意思"):
            with self.subTest(text):
                self.made.scan(text, "你问的话")

    def test_nicknames_that_are_also_game_words_do_not_block_everything(self):
        """给奇波起的名字正好是「石一」「石」，这些词还得能说。"""
        self.desk.box.unlink()
        self.warehouse(kit.sight(1, 1, nickname="石一"), kit.sight(1, 2, nickname="石"), kit.sight(1, 3, nickname="布"), kit.sight(1, 4, nickname=NICK))
        made = f.build(self.desk)
        made.scan("石一和布团谁好", "你问的话")
        with self.assertRaises(f.Leak):
            made.scan(f"{NICK}呢", "你问的话")

    def nicknamed(self, *names):
        self.desk.box.unlink()
        self.warehouse(*(kit.sight(1, n, nickname=name) for n, name in enumerate(names, 1)))
        return f.build(self.desk)

    def test_nicknames_anybody_could_say(self):
        """名字起成数字、评分、天天要说的词的，照着拦就问不了话了。"""
        made = self.nicknamed("60", "2026", "SS", "奇波", "角色", "主力")
        for text in ("怪 60 级", "2026 年", "评分 SS 的奇波", "哪个角色当主力"):
            with self.subTest(text):
                made.scan(text, "你问的话")

    def test_the_ones_no_longer_in_the_warehouse(self):
        """没找到的、放走的，名字也还是用户起的：「煤球二号怎么不见了」正是会问的话。"""
        self.nicknamed(NICK)
        self.warehouse()
        with self.assertRaises(f.Leak):
            f.build(self.desk).scan(f"{NICK}怎么不见了", "你问的话")

    def test_what_a_tool_found(self):
        """工具查到的：能给就原样给；有不能发的，整段不给，不能让整个问题跟着黄掉。"""
        for text in ("阿扇当主力：克制木桩", "造成180%攻击力的沙属性伤害与120%攻击力的雾属性伤害", ""):
            self.assertEqual(text, self.made.safe(text))
        for text in (f"第 3 屋：{NICK}，60 级", "读不出 D:\\x\\home.json", "yamada 的家园"):
            self.assertIsNone(self.made.safe(text), text)
        made = self.nicknamed("主力", "小白")
        for text in ("阿扇当主力：克制木桩", "小白花 3 个"):
            self.assertEqual(text, made.safe(text), "两个字的太容易撞上，工具又不会念昵称，不拦")

    def test_names_the_user_mistyped_in_the_list(self):
        """主角在游戏里显示的是玩家自己的名字，手填名单时会照着写。工具会念出「没认出角色「某某」」。"""
        self.roster({"id": 1, "level": 60}, {"name": "清水小号", "level": 60}, {"id": 2, "level": "满级了吧"})
        made = f.build(self.desk)
        said = made.safe("没认出角色「清水小号」，先跳过；小旗的等级要填 1 到 100 的整数，你填的是「满级了吧」，先当没填。阿扇「扇风」")
        self.assertNotIn("清水小号", said)
        self.assertNotIn("满级了吧", said)
        self.assertIn("没认出角色「某某」", said)
        self.assertIn("「扇风」", said)

    def test_a_nickname_not_read_clearly_still_counts(self):
        self.desk.box.unlink()
        self.warehouse(kit.sight(1, 1, sure=.4, nickname=NICK))
        with self.assertRaises(f.Leak):
            f.build(self.desk).scan(f"{NICK}呢", "你问的话")


class MachineTests(unittest.TestCase):
    def names(self, user, node, home):
        with patch.object(f.getpass, "getuser", return_value=user), patch.object(f.platform, "node", return_value=node), patch.object(f.Path, "home", return_value=Path(home)), \
                patch.dict(f.os.environ, {"USERDOMAIN": node}):
            return f._machine()

    def test_takes_the_names_of_this_computer(self):
        self.assertEqual({"yamada", "shimizu-pc", "yamad"}, self.names("Yamada", "SHIMIZU-PC", r"C:\Users\yamad"))
        self.assertEqual({"山田"}, self.names("山田", "PC", r"C:\Users\山田"))

    def test_words_anybody_could_say_do_not_count(self):
        """用户名叫 admin、电脑名只有一个字母的，照着拦就什么话都说不出去了。"""
        self.assertEqual(set(), self.names("admin", "S", r"C:\Users\user"))
        self.assertEqual(set(), self.names("boss", "PC", r"C:\Users\boss"))
        self.assertEqual(set(), self.names("用户", "电脑", r"C:\Users\玩家"))

    def test_when_windows_will_not_say(self):
        with patch.object(f.getpass, "getuser", side_effect=OSError), patch.object(f.Path, "home", side_effect=RuntimeError), patch.object(f.platform, "node", return_value=""), \
                patch.dict(f.os.environ, {"USERDOMAIN": ""}):
            self.assertEqual(set(), f._machine())


if __name__ == "__main__":
    unittest.main()
