"""游戏资源版本检查（game_version）：只看文件名，不碰文件内容。"""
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
    def attach(self, seen):
        from tests.test_exact_ground import make
        ground = make()
        task = SimpleNamespace(log_info=Mock(), frame=None, _take_hold=None)
        nav = Mock(flight=SimpleNamespace(up=8., down=8.))           # 导航上接什么由 _attach_exact 定，这里不逐个列
        with patch("src.kibo.exact_ground.ground_for", return_value=ground), \
                patch("src.kibo.game_version.last_seen", return_value=seen):
            KiboRouteTask._attach_exact(task, nav, 15.)
            return task, nav, nav.exact_source("xysg"), ground

    def test_same_version_or_never_seen_uses_the_exact_terrain(self):
        for seen in (None, 1):                    # 假数据包的版本号是 "1"
            _, _, found, ground = self.attach(seen)
            self.assertIs(ground, found)

    def test_updated_game_still_uses_the_terrain_and_says_so_once(self):
        """主人 2026-12-24：「不要让游戏更新就用不了，这个改掉」。"""
        task, nav, found, ground = self.attach(35700001)
        self.assertIs(ground, found)
        nav.exact_source("xysg")
        notices = [c for c in task.log_info.call_args_list if "游戏更新过了" in c.args[0]]
        self.assertEqual(1, len(notices))
        self.assertTrue(notices[0].kwargs.get("notify"))


if __name__ == "__main__":
    unittest.main()
