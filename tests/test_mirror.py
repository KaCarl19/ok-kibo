"""从 Mirror酱 更新：问的网址对、每种答复说得清、CDK 和下载地址不进日志。不连网，不碰真的凭据管理器。"""
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from src.kibo import mirror

KEY = "abcd-1234-efgh-5678"


def said(code=0, **data):
    return lambda url: {"code": code, "msg": "whatever", "data": {"version_name": "v1.2.0", **data}}


class AskTests(unittest.TestCase):
    def test_what_is_sent(self):
        """安装程序的包和更新包是两份；安装程序一律要整份，现在这一版留空（MirrorChyan 的接入说明）。"""
        for package, arch, now in ((True, "", "v1.1.0"), (False, "x64", "")):
            urls = []
            mirror.ask(KEY, "v1.1.0", package=package, get=lambda url: (urls.append(url), said()(url))[1])
            one, = urls
            query = {name: value[0] for name, value in parse_qs(urlsplit(one).query, keep_blank_values=True).items()}
            self.assertEqual({"os": "win", "arch": arch, "channel": "stable", "user_agent": "ok-kibo", "current_version": now, "cdk": KEY}, query)
            self.assertTrue(one.startswith("https://mirrorchyan.com/api/resources/ok-kibo/latest?"))

    def test_newer_or_not(self):
        for version, newer in (("v1.2.0", True), ("v1.1.0", False), ("v1.0.8", False)):
            got = mirror.ask(KEY, "v1.1.0", package=False, get=said(version_name=version, url="https://cdn/x", cdk_expired_time=1893456000))
            self.assertEqual((True, version, newer, 1893456000.), (got.good, got.version, got.newer, got.until))
        self.assertEqual("https://cdn/x", got.url)
        self.assertNotIn("cdn", repr(got), "下载地址不能跟着打出来")
        self.assertIsNone(mirror.ask(KEY, "v1.1.0", package=False, get=said()).until)

    def test_odd_expiry_is_left_out(self):
        """毫秒的、「永不过期」的占位数算不出日子：当没说，不能因为它停在「正在问」。"""
        for odd in (1893456000000, 253402300800, float("inf"), 10 ** 400, True, "1893456000", 0, -1):
            with self.subTest(odd=str(odd)[:20]):
                got = mirror.ask(KEY, "v1.1.0", package=False, get=said(cdk_expired_time=odd))
                self.assertEqual((True, None), (got.good, got.until))

    def test_only_https_is_handed_to_the_system(self):
        """地址要交给系统去打开，软件又是管理员身份：回一个本机文件，就等于替它开程序。"""
        for bad in ("file:///C:/x.exe", "http://cdn/x", "ms-settings:about", "//share/x.exe", "C:/x.exe", None, 7):
            with self.subTest(bad):
                got = mirror.ask(KEY, "v1.1.0", package=False, get=said(url=bad))
                self.assertEqual((True, True, ""), (got.good, got.newer, got.url))

    def test_every_refusal_is_plain_and_says_what_to_do(self):
        for code, keep in ((7001, False), (7002, False), (7003, True), (7004, False), (7005, False), (8001, True), (8009, False), (1, True), (-1, True)):
            got = mirror.ask(KEY, "v1.1.0", package=False, get=said(code))
            with self.subTest(code):
                self.assertEqual((False, keep), (got.good, got.keep))
                self.assertRegex(got.text, r"[\u4e00-\u9fff].*。$")
                self.assertNotIn("whatever", got.text)

    def test_no_network_no_json_no_secret_in_the_log(self):
        def broken(error):
            def get(url):
                raise error(f"cannot open {url}")
            return get
        for get in (broken(OSError), broken(ValueError), broken(TimeoutError), lambda url: "<html>", lambda url: {}, lambda url: {"code": 0, "data": None}, lambda url: {"code": "x"}):
            with self.assertLogs("src.kibo.mirror", "WARNING") as log:
                got = mirror.ask(KEY, "v1.1.0", package=False, get=get)
            self.assertEqual((False, True), (got.good, got.keep))
            self.assertNotIn(KEY, "".join(log.output) + got.text)


class KeepTests(unittest.TestCase):
    def test_what_looks_like_one(self):
        self.assertEqual(KEY, mirror.tidy(f"  {KEY}\n"))
        for text in ("", "  ", "我的", "ab cd efgh", "abc", "x" * 300):
            with self.assertRaises(ValueError):
                mirror.tidy(text)

    def test_the_updater_reads_the_same_two_names(self):
        from pyappify import package_update
        self.assertEqual((package_update.SOURCE_ENV, package_update.SOURCE_MIRRORCHYAN), (mirror.SOURCE, "mirrorchyan"))
        self.assertEqual(package_update.MIRRORCHYAN_API.format(rid="ok-kibo"), mirror.API)

    def test_armed_only_while_there_is_one(self):
        box = {}
        with patch.dict("os.environ"), patch.multiple(mirror.secret_store, load=box.get, save=lambda name, value: box.update({name: value}) is None, delete=lambda name: box.pop(name, None) is None or True):
            self.assertFalse(mirror.arm())
            self.assertNotIn(mirror.SOURCE, os.environ)
            self.assertTrue(mirror.keep(KEY))
            self.assertEqual((KEY, "mirrorchyan"), (self.pack._cdk("没有这个文件夹"), os.environ[mirror.SOURCE]))
            self.assertNotIn(KEY, "".join(os.environ.values()), "开游戏、开浏览器时会一起带过去")
            self.assertTrue(mirror.drop())
            self.assertEqual("", self.pack._cdk("没有这个文件夹"))
            self.assertNotIn(mirror.SOURCE, os.environ)

    def setUp(self):
        from pyappify import package_update
        self.pack = package_update
        for name in ("_cdk", "get_version_list"):               # arm() 会换掉这两个，跑完放回去
            self.enterContext(patch.object(package_update, name, getattr(package_update, name)))
        mirror.way.cache_clear()
        self.addCleanup(mirror.way.cache_clear)

    def test_which_way(self):
        """安装版、开发环境下安装程序；带着 Mirror酱 的便携版自己下包；老的 Global 便携版只认 GitHub，整块不摆出来。"""
        from pyappify import updates
        for launcher, package, sources, way in ((True, False, [], mirror.SETUP), (False, False, [], mirror.SETUP), (False, True, ["github", "mirrorchyan"], mirror.PACKAGE),
                                                (False, True, ["github"], mirror.NONE), (False, True, None, mirror.NONE)):
            mirror.way.cache_clear()
            asked = []
            with self.subTest(way), patch.object(updates, "uses_launcher", lambda: launcher), patch.object(self.pack, "is_package_install", lambda: package), \
                    patch.object(self.pack, "get_update_sources", lambda: (asked.append(1), {"sources": [*sources]})[1]):
                self.assertEqual([way] * 3, [mirror.way() for _ in range(3)])
                self.assertLessEqual(len(asked), 1, "清单有 2 MB，界面每一拍都来问")


class UpdaterTests(unittest.TestCase):
    """真的 pyappify，装成便携版，只把上网那两下换掉：填了 CDK 以后查新版、下载各问了谁。"""

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path
        from pyappify import package_update
        self.pack, self.box, self.asked, self.github, self.mirrored = package_update, {mirror.NAME: KEY}, [], "v1.2.0", "v1.1.0"
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / package_update.PACKAGE_FILE).write_text(json.dumps({"version": "v1.1.0", "profile": "China", "update": {"sources": [
            {"type": "github", "repo": "KaCarl19/ok-kibo"}, {"type": "mirrorchyan", "rid": "ok-kibo", "os": "win"}]}}), "utf-8")
        self.enterContext(patch.dict("os.environ", {package_update.PACKAGE_DIR_ENV: str(folder)}))
        self.enterContext(patch.object(mirror.secret_store, "load", self.box.get))
        for name, put in (("_cdk", package_update._cdk), ("get_version_list", package_update.get_version_list), ("_github_versions", self.at_github), ("_mirrorchyan_query", self.at_mirror),
                          ("_index_location", lambda source, package, version: ("https://github/index", "https://github/")), ("_get_json", self.index)):
            self.enterContext(patch.object(package_update, name, put))

    def at_github(self, *_args):
        self.asked.append("GitHub")
        if self.github is None:
            raise OSError("连不上")
        return {self.github: []}

    def at_mirror(self, source, package, current, cdk, timeout):
        self.asked.append(f"Mirror {cdk or '没带'}")
        if self.mirrored is None:
            raise self.pack.PackageUpdateError("连不上")
        return {"version_name": self.mirrored, "url": "https://mirror/one", "sha256": "0"} if cdk else {"version_name": self.mirrored}

    def index(self, url, timeout):
        self.asked.append("GitHub 清单")
        if self.github is None:
            raise OSError("连不上")
        return {"version": self.github, "full": {"file": "full.zip", "sha256": "0"}}

    def look(self):
        self.asked.clear()
        return [one["version"] for one in self.pack.get_version_list() if one["relation"] == "newer"]

    def test_mirror_has_not_got_it_yet(self):
        """刚发新版，Mirror酱 还没传到：填了 CDK 的人也要看得到，不能说已经是最新的。"""
        self.assertTrue(mirror.arm())
        self.assertEqual((["v1.2.0"], ["Mirror 没带", "GitHub"]), (self.look(), self.asked))
        self.assertEqual("mirrorchyan", os.environ[mirror.SOURCE], "次序要放回去")
        plan, _notes = self.pack._package_plan(self.pack.find_app_dir(), self.pack.read_package(), "v1.2.0", 1)
        self.assertEqual(["github"], [one[3] for one in plan])

    def test_looking_never_spends_a_download(self):
        """带着 CDK 问，有新版就扣当天的一次：查新版不带，下载才带。Mirror酱 有的，就不再等 GitHub。"""
        self.mirrored = "v1.2.0"
        mirror.arm()
        self.assertEqual((["v1.2.0"], ["Mirror 没带"]), (self.look(), self.asked))
        self.asked.clear()
        plan, _notes = self.pack._package_plan(self.pack.find_app_dir(), self.pack.read_package(), "v1.2.0", 1)
        self.assertEqual((["mirrorchyan", "github"], ["Mirror " + KEY, "GitHub 清单"]), ([one[3] for one in plan], self.asked))

    def test_one_of_them_is_down(self):
        mirror.arm()
        self.github = None
        with self.assertLogs(self.pack.get_logger(), "WARNING") as log:
            self.assertEqual([], self.look())                   # GitHub 连不上：听 Mirror酱 的，不报错
        self.assertNotIn(KEY, "".join(log.output))
        self.github, self.mirrored = "v1.2.0", None
        self.assertEqual(["v1.2.0"], self.look())
        self.github = None
        self.assertRaises(self.pack.PackageUpdateError, self.look)
        self.assertEqual("mirrorchyan", os.environ[mirror.SOURCE])

    def test_without_one_nothing_changes(self):
        """没填的、删掉了的，还是先问 GitHub，一次就完。"""
        for keep_it in (False, True):
            self.box.clear()
            if keep_it:
                self.box[mirror.NAME] = KEY
                mirror.arm()
                self.box.clear()
            self.assertFalse(mirror.arm())
            self.assertEqual((["v1.2.0"], ["GitHub"]), (self.look(), self.asked))

    def test_armed_twice_asks_once(self):
        mirror.arm()
        mirror.arm()
        self.mirrored = "v1.2.0"
        self.look()
        self.assertEqual(1, len(self.asked))


if __name__ == "__main__":
    unittest.main()
