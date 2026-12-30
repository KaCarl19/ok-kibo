"""游戏资源版本检查（game_version）：只看文件名，不碰文件内容。"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo import game_version
from src.tasks.KiboRouteTask import KiboRouteTask


class VersionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.exe = self.root / "Game" / "AzurPromilia.exe"
        self.data = self.root / "Game" / "AzurPromilia_Data"
        self.store = self.root / "user_data" / "game_version.json"

    def put(self, place, *names):
        folder = self.data / place
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            (folder / name).write_bytes(b"")

    def built_in(self):
        self.put("StreamingAssets/.res/raw_streaming_package", "00_raw_streaming_package_2868078.bytes",
                 "00_raw_streaming_package_2868078.hash", "abc.r")

    def test_downloaded_update_wins_over_what_came_with_the_installer(self):
        self.built_in()
        self.assertEqual(2868078, game_version.installed(self.exe))
        self.put(".res/raw_streaming_package/ManifestFiles", "00_raw_streaming_package_35614636.bytes",
                 "00_raw_streaming_package_35614636.hash")
        self.assertEqual(35614636, game_version.installed(self.exe))
        self.put(".res/raw_streaming_package/ManifestFiles", "00_raw_streaming_package_35700001.bytes")
        self.assertEqual(35700001, game_version.installed(self.exe))

    def test_he_says_which_server_it_is(self):
        """主人 2026-12-25：允许玩家自己换。选了就不看画面认；改回自动，上回认错的也不算数。"""
        from src.kibo import game_locale
        for name, file in (("STORE", "game_version.json"), ("SERVER", "game_server.json"), ("CHOICE", "game_server_choice.json")):
            self.enterContext(patch.object(game_version, name, self.root / "user_data" / file))
        self.assertEqual(("", None), (game_version.chosen(), game_version.server()))
        game_version.met("zh-TW", self.exe)
        self.assertEqual("zh-TW", game_version.server())
        game_version.choose("zh-CN")
        self.assertEqual(("zh-CN", "zh-CN", False), (game_version.chosen(), game_version.server(), game_version.foreign(self.exe)))
        task = SimpleNamespace(_game_lang="zh-TW")
        game_locale.observe(task, ["幫助", "心得", "家園中樞", "離開家園"])
        self.assertEqual("zh-CN", task._game_lang)
        game_version.choose("ja")
        game_locale.observe(task, [])
        self.assertEqual("ja", task._game_lang)
        game_version.choose("")
        self.assertEqual(("", None), (game_version.chosen(), game_version.server()))
        game_version.CHOICE.write_text('{"lang": "别的"}', encoding="utf-8")
        self.assertEqual("", game_version.chosen(), "写坏了的当自动认")

    def test_a_file_back_in_the_same_instant_is_read_again(self):
        """改回自动以后，同一瞬间又冒出一份，文件时间和删掉的那份一样（云端打包机上碰到过）：照新的，不照删掉的。"""
        for name, file in (("SERVER", "game_server.json"), ("CHOICE", "game_server_choice.json")):
            self.enterContext(patch.object(game_version, name, self.root / "user_data" / file))
        for gone in (lambda: game_version.choose(""), lambda: game_version.CHOICE.unlink()):
            game_version.choose("ja")
            at = game_version.CHOICE.stat()
            self.assertEqual("ja", game_version.chosen())
            gone()
            self.assertEqual("", game_version.chosen())
            game_version.CHOICE.write_text('{"lang": "别的"}', encoding="utf-8")
            os.utime(game_version.CHOICE, ns=(at.st_atime_ns, at.st_mtime_ns))
            self.assertEqual("", game_version.chosen())

    def test_two_choices_in_the_same_instant(self):
        """连着换两次，文件时间一样（云端打包机上碰到过）：也照后一次的，不能还是前一次读的。"""
        for name, file in (("SERVER", "game_server.json"), ("CHOICE", "game_server_choice.json")):
            self.enterContext(patch.object(game_version, name, self.root / "user_data" / file))
        game_version.choose("zh-CN")
        at = game_version.CHOICE.stat()
        self.assertEqual("zh-CN", game_version.chosen())
        game_version.choose("zh-TW")
        os.utime(game_version.CHOICE, ns=(at.st_atime_ns, at.st_mtime_ns))
        self.assertEqual("zh-TW", game_version.chosen())

    def test_unknown_layout_is_not_guessed(self):
        self.assertIsNone(game_version.installed(self.exe))
        self.put(".res/raw_streaming_package/ManifestFiles", "readme.txt", "00_other_package_1.bytes")
        self.assertIsNone(game_version.installed(self.exe))
        self.assertIsNone(game_version.note(self.exe, self.store))
        self.assertFalse(self.store.exists())

    def test_game_files_are_never_opened(self):
        self.built_in()
        opened = []
        real = open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real(path, *args, **kwargs)
        with patch("builtins.open", spy), patch("io.open", spy):
            game_version.note(self.exe, self.store)
        self.assertFalse([p for p in opened if "AzurPromilia_Data" in p])

    def test_noted_version_is_compared_with_the_package(self):
        self.assertIsNone(game_version.outdated("35614636", self.store))      # 没看过：不下结论
        self.built_in()
        game_version.note(self.exe, self.store)
        self.assertEqual(2868078, game_version.outdated("35614636", self.store))
        self.assertIsNone(game_version.outdated("2868078", self.store))
        self.store.write_text("坏掉", encoding="utf-8")
        self.assertIsNone(game_version.outdated("35614636", self.store))

    def test_small_update_that_left_the_maps_alone_keeps_the_terrain(self):
        self.put(".res/raw_streaming_package/ManifestFiles", "00_raw_streaming_package_36013498.bytes")
        self.assertEqual(36013498, game_version.note(self.exe, self.store))
        self.assertEqual(35614636, game_version.last_seen(self.store))
        self.assertIsNone(game_version.outdated("35614636", self.store))
        self.assertIsNone(game_version.outdated("36013498", self.store), "以后换上照新版做的资料，也不能说成对不上")
        self.store.write_text('{"version": 36013499}', encoding="utf-8")
        self.assertEqual(36013499, game_version.outdated("35614636", self.store))

    def test_failure_never_stops_the_launch(self):
        self.built_in()
        with patch("src.kibo.game_version.os.replace", side_effect=PermissionError("占用")):
            self.assertIsNone(game_version.note(self.exe, self.store))

    def manifest(self, name):
        self.put(".res/raw_streaming_package/ManifestFiles", name)

    def server(self, folder, front, version, name="AzurPromilia.exe", nexon=False):
        exe = self.root / folder / name
        data = exe.with_name(exe.stem + "_Data")
        (files := data / ".res/raw_streaming_package/ManifestFiles").mkdir(parents=True)
        (files / f"{front}_raw_streaming_package_{version}.bytes").write_bytes(b"")
        if nexon:
            (data / "Plugins/x86_64").mkdir(parents=True)
            (data / "Plugins/x86_64/NexonAnalytics64.dll").write_bytes(b"")
        return exe

    def test_foreign_names_are_told_apart(self):
        """外服的清单叫 0release_。installed 照旧只认国服的写法。"""
        for name, seen, home in (("00_raw_streaming_package_36013498.bytes", ("00", 36013498), 36013498), ("0release_raw_streaming_package_36073714.bytes", ("0release", 36073714), None)):
            exe = self.server(name[:3], *name.removesuffix(".bytes").split("_raw_streaming_package_"))
            self.assertEqual((seen, home), (game_version.manifest(exe), game_version.installed(exe)))
        self.assertIsNone(game_version.manifest(self.exe))

    def test_each_server_keeps_its_own(self):
        with patch("src.kibo.servers.installs", return_value={}), patch.object(game_version, "SERVER", self.root / "game_server.json"):
            for exe, version in ((self.server("cn", "00", 36013498), 36013498), (self.server("tw", "0release", 36053139), 36053139),
                                 (self.server("jp", "0release", 36073714, "AzurPromiliaJP.exe"), 36073714), (self.server("kr", "0release", 3122967, nexon=True), 3122967)):
                self.assertEqual(version, game_version.note(exe, self.store))
            seen = lambda: [game_version.last_seen(self.store, lang) for lang in ("zh-CN", "zh-TW", "ja", "ko")]
            self.assertEqual([35614636, 36053139, 36073714, 3122967], seen())
            self.assertIsNone(game_version.outdated("35614636", self.store), "外服的号不当成国服更新过")
            self.assertEqual(["same", "same", "same", "unknown"], [game_version.ground(lang, self.store) for lang in ("zh-CN", "zh-TW", "ja", "ko")])
            game_version.note(self.server("jp2", "0release", 36999999, "AzurPromiliaJP.exe"), self.store)
            self.assertEqual(["same", "unknown", "unknown", "unknown"], [game_version.ground(lang, self.store) for lang in ("zh-CN", "ja", "en", None)])
            before = self.store.read_bytes()
            for exe in (self.server("odd", "0release", 36053139, "AzurPromiliaHK.exe"), self.server("jp3", "00", 36013499, "AzurPromiliaJP.exe")):
                self.assertIsNone(game_version.note(exe, self.store), "认不出是哪个服，或者名字和资源对不上，不写")
            self.assertEqual(before, self.store.read_bytes())

    def test_the_old_file_is_the_chinese_server(self):
        self.store.parent.mkdir(parents=True)
        self.store.write_text('{"version": 36013498, "seen_at": 1}', encoding="utf-8")
        self.assertEqual((35614636, None), (game_version.last_seen(self.store), game_version.last_seen(self.store, "ja")))
        with patch("src.kibo.servers.installs", return_value={}):
            game_version.note(self.server("jp", "0release", 36073714, "AzurPromiliaJP.exe"), self.store)
        self.assertEqual((35614636, 36073714), (game_version.last_seen(self.store), game_version.last_seen(self.store, "ja")), "记外服的时候，旧格式的那份带过来")
        for bad in ('{"v": 2, "servers": []}', '{"v": 2, "servers": {"ja": 5, "zh-CN": {"version": "1"}}}', "[]", '{"version": true}'):
            self.store.write_text(bad, encoding="utf-8")
            self.assertEqual([None, None], [game_version.last_seen(self.store, lang) for lang in ("zh-CN", "ja")], bad)

    def test_korean_leaves_nothing_behind(self):
        """韩服软件没有做：不能选，也不当成「上回玩的服」。界面上就不会冒出来。"""
        for name, file in (("STORE", "game_version.json"), ("SERVER", "game_server.json"), ("CHOICE", "game_server_choice.json")):
            self.enterContext(patch.object(game_version, name, self.root / "user_data" / file))
        game_version.choose("ko")
        self.assertEqual(("", None), (game_version.chosen(), game_version.server()), "软件没有做韩服，不能选")
        game_version.choose("")
        game_version.met("ko", self.exe)
        self.assertFalse(game_version.SERVER.exists())
        game_version.met("ja", "")
        game_version.met("ko", self.exe)
        self.assertEqual("ja", game_version.server(), "上回玩的还是日服")


class LaunchTests(unittest.TestCase):
    def test_version_is_noted_right_before_the_launcher_starts(self):
        from src.kibo import game_launcher
        order = []
        agent = SimpleNamespace(call=lambda *a, **k: {"exists": False})
        with patch.object(game_launcher, "game_path", return_value="AzurPromilia.exe"), \
                patch.object(game_launcher, "_window_state"), \
                patch("src.kibo.game_version.note", side_effect=lambda exe: order.append(("记版本", exe))), \
                patch.object(game_launcher, "start_via_launcher", side_effect=lambda *a, **k: order.append(("启动", a[1]))
                             or (_ for _ in ()).throw(RuntimeError("到这里就够了"))):
            with self.assertRaises(RuntimeError):
                game_launcher.prepare(None, 1, lambda: None, None, None, read_text=Mock(), bound_agent=agent)
        self.assertEqual([("记版本", "AzurPromilia.exe"), ("启动", "AzurPromilia.exe")], order)


class FallBackTests(unittest.TestCase):
    def attach(self, seen, clearance=15., **task):
        from tests.test_exact_ground import make
        made = {}
        self.enterContext(patch("src.kibo.exact_ground.ground_for", side_effect=lambda region, high: made.setdefault(high, make(high))))
        self.enterContext(patch("src.kibo.game_version.last_seen", return_value=seen))
        task = SimpleNamespace(log_info=Mock(), frame=None, _take_hold=None, **task)
        nav = Mock(flight=SimpleNamespace(up=8., down=8.), floor_follow=True)           # 导航上接什么由 _attach_exact 定，这里不逐个列
        KiboRouteTask._attach_exact(task, nav, clearance)
        return task, nav, nav.exact_source("xysg"), made[clearance]

    def test_same_version_or_never_seen_uses_the_exact_terrain(self):
        for seen in (None, 1):                    # 假数据包的版本号是 "1"
            _, _, found, ground = self.attach(seen)
            self.assertIs(ground, found)

    def test_updated_game_still_flies_low_only_a_bit_higher(self):
        """游戏更新以后照样贴着上一版的地形飞，离地至少 20 米（主人 2026-12-24：「不要让游戏更新就用不了，这个改掉」）。
        跑图、补漏、捡蛋、捡宝箱、打群落、去一个地方、路上抓问的都是这两处，不分哪一样。"""
        for seen in (35700001, 0):
            for asked, high in ((15., 20.), (30., 30.)):
                with self.subTest(seen=seen, asked=asked):
                    _, nav, found, _ = self.attach(seen, asked)
                    self.assertEqual(high, found.clearance)
                    self.assertTrue(KiboRouteTask._exact_ready(nav, "xysg"))

    def test_same_version_is_flown_as_asked(self):
        _, nav, found, _ = self.attach(1)
        self.assertEqual(15., found.clearance)
        self.assertTrue(KiboRouteTask._exact_ready(nav, "xysg"))

    def test_abroad_flies_a_bit_higher_too(self):
        _, nav, found, _ = self.attach(35700001, _game_lang="ja")
        self.assertEqual(20., found.clearance)
        self.assertTrue(KiboRouteTask._exact_ready(nav, "xysg"))

    def test_ground_that_really_changed_is_flown_higher_never_the_old_way(self):
        """量出来真的对不上：再高 10 米，接着贴着飞。自动排好的线不看地形飞，正好一路顶山往上升。"""
        task, nav, _, _ = self.attach(35700001)
        nav.exact_raise()
        self.assertEqual(30., nav.exact_source("xysg").clearance)
        KiboRouteTask._attach_exact(task, nav, 15.)            # 下一趟从头来
        self.assertEqual(20., nav.exact_source("xysg").clearance)

    def test_updated_game_says_so_once(self):
        task, nav, _, _ = self.attach(35700001)
        nav.exact_source("xysg")
        notices = [c for c in task.log_info.call_args_list if "游戏更新过了" in c.args[0]]
        self.assertEqual(1, len(notices))
        self.assertTrue(notices[0].kwargs.get("notify"))

    def test_no_room_for_a_higher_copy_keeps_the_one_at_hand(self):
        """内存不够、正在重装，飞高一点的那份做不出来：用手上这份，不当成没有地形、不报错。"""
        from tests.test_exact_ground import make
        _, nav, _, _ = self.attach(35700001)
        with patch("src.kibo.exact_ground.ground_for", side_effect=lambda region, high: make(high) if high == 15. else None):
            self.assertEqual(15., nav.exact_source("xysg").clearance)
        with patch("src.kibo.exact_ground.ground_for", return_value=None):
            self.assertIsNone(nav.exact_source("xysg"))


if __name__ == "__main__":
    unittest.main()
