"""认是哪个服（servers）：四个服的假文件夹、假注册表。不看真的安装，不读真的注册表。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo import servers as S
from src.kibo.servers import CHEST, CN, EGG, HUNT, JA, KO, RUN, TW

PACK = "raw_streaming_package"


class Games(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def game(self, folder, front="00", version=35614636, name="AzurPromilia.exe", nexon=False, hot=True):
        exe = self.root / folder / name
        data = exe.with_name(exe.stem + "_Data")
        files = data / (f".res/{PACK}/ManifestFiles" if hot else f"StreamingAssets/.res/{PACK}")
        files.mkdir(parents=True)
        exe.write_bytes(b"")
        if front:
            (files / f"{front}_{PACK}_{version}.bytes").write_bytes(b"")
        if nexon:
            (data / "Plugins/x86_64").mkdir(parents=True)
            (data / "Plugins/x86_64/NexonAnalytics64.dll").write_bytes(b"")
        return exe


class WhichServer(Games):
    def of(self, exe, **registry):
        proof = S.of_game(exe, registry={{"cn": CN, "tw": TW, "ko": KO}[key]: [str(path) for path in paths] for key, paths in registry.items()})
        self.assertTrue(proof.why)
        return proof.lang, proof.sure

    def test_each_server(self):
        for hot in (True, False):
            with self.subTest(hot=hot):
                cn, tw = self.game(f"cn{hot}", hot=hot), self.game(f"tw{hot}", "0release", 36053139, hot=hot)
                jp = self.game(f"jp{hot}", "0release", 36073714, "AzurPromiliaJP.exe", hot=hot)
                kr = self.game(f"kr{hot}", "0release", 3122967, nexon=True, hot=hot)
                self.assertEqual((CN, True), self.of(cn, cn=[cn.parent], tw=[tw.parent]))
                self.assertEqual((TW, True), self.of(tw, tw=[tw.parent], cn=[cn.parent]))
                self.assertEqual((JA, True), self.of(jp, cn=[cn.parent]))
                self.assertEqual((KO, True), self.of(kr))
                self.assertEqual((TW, False), self.of(tw), "注册表里没有，照资源文件的名字认，是排除出来的")
                self.assertEqual((CN, False), self.of(cn), "注册表里没有的国服，可能是没看过的 WeGame 版")

    def test_nexon_registry_alone(self):
        exe = self.game("kr", "0release", 3122967)
        self.assertEqual((KO, True), self.of(exe, ko=[exe.parent]))

    def test_unknown_is_not_guessed(self):
        for exe in (self.game("empty", ""), self.game("odd", "abc"), self.game("other", "00", name="AzurPromiliaTW.exe"), self.game("other2", "0release", name="AzurPromiliaTW.exe"),
                    "AzurPromilia.exe", "", None, "C:/没有/AzurPromilia.exe"):
            with self.subTest(exe=exe):
                self.assertEqual((None, False), self.of(exe))
        self.assertEqual((JA, True), self.of("AzurPromiliaJP.exe"), "拿不到路径的，日服的名字照样认得")
        both = self.game("both")
        (both.with_name("AzurPromilia_Data") / f".res/{PACK}/ManifestFiles" / f"0release_{PACK}_36053139.bytes").write_bytes(b"")
        self.assertEqual((None, False), self.of(both), "两种写法都有，说不准")

    def test_two_things_that_disagree_are_not_sure(self):
        """每一样都照先后认，可是有一样对不上，就不算确凿。"""
        cn, tw = self.game("cn"), self.game("tw", "0release", 36053139)
        self.assertEqual((CN, False), self.of(tw, cn=[tw.parent]))
        self.assertEqual((TW, False), self.of(cn, tw=[cn.parent]))
        self.assertEqual((TW, False), self.of(tw, cn=[tw.parent], tw=[tw.parent]), "两边都说是自己的，不听注册表")
        kr = self.game("kr", "0release", 3122967, nexon=True)
        self.assertEqual((KO, False), self.of(kr, cn=[kr.parent]))

    def test_the_closest_folder_wins(self):
        """一个装在另一个的文件夹里面，先装后装都一样：听离得最近的那一条。整个盘不算。"""
        cn, tw = self.game("a"), self.game("a/tc", "0release", 36053139)
        self.assertEqual((CN, True), self.of(cn, cn=[cn.parent], tw=[tw.parent]))
        self.assertEqual((TW, True), self.of(tw, cn=[cn.parent], tw=[tw.parent]))
        self.assertEqual((TW, False), self.of(tw, cn=[tw.anchor, "", "相对的"]))
        self.assertEqual((CN, True), self.of(str(cn).upper(), cn=[str(cn.parent).replace("\\", "/") + "/"]), "大小写、斜杠不同也是同一个")
        self.assertEqual((CN, False), self.of(cn, cn=[str(cn.parent)[:-1] + "b"]))

    def test_no_file_is_opened(self):
        exe = self.game("kr", "0release", 3122967, nexon=True)
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            self.assertEqual((KO, True), self.of(exe))


class Registry(unittest.TestCase):
    """假的注册表：{(根, 路径, 哪一半): {名字: 值}}。"""

    def reg(self, rows):
        class Key(NS):
            __enter__ = lambda self: self
            __exit__ = lambda self, *_: None

        def open_key(root, path, _zero=0, access=0):
            root, base = (root.root, root.path + "\\") if isinstance(root, Key) else (root, "")
            view = access & ~1
            names = [at for at in rows if at[0] == root and at[2] in (view, None) and (at[1] == base + path or at[1].startswith(base + path + "\\"))]
            if not names:
                raise FileNotFoundError(path)
            return Key(root=root, path=base + path, view=view)

        def sub(key):
            return sorted({at[1][len(key.path) + 1:].split("\\")[0] for at in rows if at[0] == key.root and at[2] in (key.view, None) and at[1].startswith(key.path + "\\")})

        def value(key, name):
            for at, values in rows.items():
                if at[:2] == (key.root, key.path) and name in values:
                    return values[name], 1
            raise FileNotFoundError(name)
        fake = NS(HKEY_CURRENT_USER="user", HKEY_LOCAL_MACHINE="machine", KEY_READ=1, KEY_WOW64_32KEY=512, KEY_WOW64_64KEY=256, OpenKey=open_key, QueryValueEx=value,
                  QueryInfoKey=lambda key: (len(sub(key)), 0, 0), EnumKey=lambda key, i: sub(key)[i])
        return patch.dict(sys.modules, winreg=fake)

    def test_where_each_one_was_installed(self):
        nexon = "SOFTWARE\\Nexon\\"
        rows = {("user", "SOFTWARE\\AzurPromilia\\35_C000", None): {"Path": "D:\\a\\game", "Exe": "AzurPromilia.exe"},
                ("user", "SOFTWARE\\Azurpromilia_TC\\43_C500", None): {"Path": '"D:\\tc\\game"'},
                ("machine", nexon + "Mjg4N18x", 512): {"RootPath": "C:\\Nexon\\AzurPromilia", "Executable": "AzurPromilia.exe"},
                ("machine", nexon + "Mjg4N18y", 512): {"Executable": "E:\\kr\\AzurPromilia.exe"},
                ("machine", nexon + "别的游戏", 512): {"RootPath": "C:\\Nexon\\MapleStory", "Executable": "MapleStory.exe"},
                ("machine", nexon + "空的", 512): {}}
        with self.reg(rows):
            got = {lang: sorted(map(str, paths)) for lang, paths in S.installs().items()}
        self.assertEqual({CN: ["D:\\a\\game"], TW: ["D:\\tc\\game"], KO: ["C:\\Nexon\\AzurPromilia", "E:\\kr"]}, got)

    def test_nothing_installed_or_unreadable(self):
        with self.reg({}):
            self.assertEqual({CN: [], TW: [], KO: []}, S.installs())
        with patch.dict(sys.modules, winreg=None):
            self.assertEqual({CN: [], TW: [], KO: []}, S.installs())


class Settle(unittest.TestCase):
    def test_all_three(self):
        sure, weak, none = (lambda lang: S.Proof(lang, "x", True)), (lambda lang: S.Proof(lang, "x", False)), S.Proof(None, "x", False)
        for chosen, proof, screen, lang, fits in (
                ("", sure(CN), CN, CN, True), ("", sure(CN), None, CN, True), ("", weak(CN), None, CN, True), ("", none, CN, CN, True), ("", none, None, None, True),
                (CN, none, None, CN, True), ("", weak(CN), CN, CN, True),
                ("", sure(JA), JA, JA, True), ("", sure(JA), None, JA, True), (JA, sure(JA), JA, JA, True),
                (CN, sure(JA), CN, CN, False), (JA, sure(TW), None, JA, False), ("", sure(CN), TW, CN, False),
                ("", sure(KO), None, KO, False), (CN, sure(KO), CN, KO, False), (TW, weak(KO), TW, KO, False),          # 文件像韩服的，他选什么、画面像什么都一样
                ("", weak(CN), TW, TW, False), ("", none, JA, JA, False), (TW, none, None, TW, False), ("", weak(TW), TW, TW, False)):
            with self.subTest(chosen=chosen, proof=proof, screen=screen):
                got, why = S.settle(chosen, proof, screen)
                self.assertEqual((lang, fits), (got, not why), why)
        self.assertEqual("你选的是国服，游戏文件是日服", S.settle(CN, sure(JA), None)[1])
        self.assertEqual(S.NOT_MADE, S.settle("", sure(KO), None)[1])


class May(unittest.TestCase):
    def test_home_server_is_never_held_back(self):
        for job in (RUN, EGG, CHEST, HUNT, "以后新加的"):
            for agreed in (True, False):
                self.assertEqual(["", "", ""], [S.may(lang, job, agreed=agreed, screen=screen) for lang, screen in ((CN, CN), (CN, None), (None, CN))])

    def test_the_table_today(self):
        """跑图日服、繁中服开着；捡蛋、宝箱、反复打奇波先试一个；别的全关。放开一格，要在 docs/spec/servers.md 写上凭什么。"""
        self.assertEqual((TW, JA), S.MADE)
        self.assertEqual({(S.TW, RUN): S.OPEN, (S.JA, RUN): S.OPEN, (S.TW, S.EGG): S.TRY, (S.TW, S.CHEST): S.TRY, (S.JA, S.EGG): S.TRY, (S.JA, S.CHEST): S.TRY,
                          (S.TW, S.HUNT): S.TRY, (S.JA, S.HUNT): S.TRY},
                         {(lang, job): gate for lang, jobs in S.CAN.items() for job, gate in jobs.items() if gate != S.SHUT})
        self.assertEqual(["", ""], [S.may(lang, RUN, agreed=False, screen=lang) for lang in S.MADE])
        for lang in S.MADE:
            for job in (EGG, CHEST, HUNT):
                text = S.READS.get((lang, job), (lang,))[0]
                said = S.may(lang, job, agreed=True, screen=text)
                if S.gate(lang, job) == S.TRY:
                    self.assertEqual("", said)
                    self.assertIn("要你先点头", S.may(lang, job, agreed=False, screen=text))
                else:
                    self.assertIn(f"{S.NAMES[lang]}现在还不能{S.JOBS[job]}", said)

    def test_what_is_only_read_in_simplified(self):
        """日服反复打奇波只认简体的画面，日文原文的还有两处字没核对到。别的格子没有这一条；关着的时候说的还是没做好。"""
        self.assertEqual({(JA, HUNT): (CN,)}, S.READS)
        self.assertEqual("", S.may(JA, HUNT, agreed=True, screen=CN))
        for screen in (JA, TW, None):
            self.assertIn("先不", S.may(JA, HUNT, agreed=True, screen=screen))
        with patch.dict(S.CAN[JA], {HUNT: S.SHUT}):
            self.assertIn("还没做好", S.may(JA, HUNT, agreed=True, screen=JA))
        with patch.dict(S.CAN[JA], {HUNT: S.OPEN}):
            self.assertIn("只认得简体中文的画面", S.may(JA, HUNT, agreed=True, screen=JA), "门全开了，认不全的文字照旧不动")

    def test_korean_is_only_recognised(self):
        """韩服软件没有做：算外服，什么都不许，说的都是同一句。"""
        self.assertIn(KO, S.NAMES)
        self.assertNotIn(KO, S.MADE)
        self.assertEqual("这是韩服，软件没有做韩服", S.NOT_MADE)
        for job in (RUN, EGG, CHEST, HUNT, "以后新加的"):
            self.assertEqual(S.SHUT, S.gate(KO, job))
            for screen in (None, CN, TW, JA):
                self.assertEqual(S.NOT_MADE, S.may(KO, job, agreed=True, screen=screen))

    def test_not_in_the_table_is_shut(self):
        with patch.dict(S.CAN, {JA: {}}):
            self.assertEqual([S.SHUT] * 2, [S.gate(JA, RUN), S.gate(JA, "以后新加的")])
            self.assertTrue(S.may(JA, RUN, agreed=True, screen=JA))
        self.assertEqual([S.SHUT, S.SHUT, S.OPEN], [S.gate("en", RUN), S.gate(None, EGG), S.gate(CN, HUNT)])
        self.assertTrue(S.may("en", RUN, agreed=True, screen=None))

    def test_every_cell(self):
        """一格一格数：外服要碰东西，开着、点过头、画面上是它自己的文字或者简体，三样缺一样都不行。"""
        for lang in S.MADE:
            for gate in (S.OPEN, S.TRY, S.SHUT):
                with patch.dict(S.CAN, {lang: {RUN: gate, EGG: gate}}):
                    for agreed in (True, False):
                        for screen in (None, CN, TW, JA):
                            with self.subTest(lang=lang, gate=gate, agreed=agreed, screen=screen):
                                self.assertEqual(gate != S.SHUT and screen in (lang, CN) and (agreed or gate == S.OPEN), not S.may(lang, EGG, agreed=agreed, screen=screen))
                                self.assertEqual(gate == S.OPEN, not S.may(lang, RUN, agreed=agreed, screen=screen))

    def test_not_known_yet(self):
        self.assertEqual("", S.may(None, RUN, agreed=False, screen=None), "没认出来照旧能跑")
        for screen in (None, JA):
            self.assertIn("还没认出", S.may(None, EGG, agreed=True, screen=screen))
        for screen in (TW, JA):
            self.assertTrue(S.may(CN, EGG, agreed=True, screen=screen), "说是国服，画面上不像")

    def test_words_are_for_people(self):
        said = {S.may(lang, job, agreed=agreed, screen=screen) for lang in (None, *S.NAMES) for job in (RUN, EGG, CHEST, HUNT)
                for agreed in (True, False) for screen in (None, lang)} - {""}
        for words in said:
            self.assertNotRegex(words, r"[A-Za-z]{2}|\d")


if __name__ == "__main__":
    unittest.main()
