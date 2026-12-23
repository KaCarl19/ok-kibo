"""开始菜单和桌面的图标：从源码开的不碰；安装版只建一次，用户删了不再建回来；便携版只在用户自己打开开关时建。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.ui import app_icons

MENU, DESK = app_icons.MENU, app_icons.DESK


class KindTests(unittest.TestCase):
    def copy(self, top, *files):
        root = Path(top, "data/apps/ok-kibo/working")
        root.mkdir(parents=True)
        (root.parent / "python").mkdir()
        for name in files:
            Path(top, name).touch()
        return root

    def test_where_this_copy_came_from(self):
        for file, want in (("ok-kibo.exe", "setup"), ("ok-kibo.cmd", "portable")):
            with self.subTest(file), TemporaryDirectory() as top:
                self.assertEqual(want, app_icons.look(self.copy(top, file)))

    def test_source_checkout_is_neither(self):
        self.assertEqual("", app_icons.look(app_icons.ROOT))
        with TemporaryDirectory() as top:
            Path(top, "ok-kibo.exe").touch()
            self.assertEqual("", app_icons.look(Path(top)))


class IconTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.menu, self.desk = Path(folder, "menu"), Path(folder, "desk")
        self.menu.mkdir()
        self.desk.mkdir()
        self.config = {MENU: True, DESK: False}
        self.made, self.said, self.admin = [], [], True
        for name, value in (("ROOT", Path(folder, "data/apps/ok-kibo/working")), ("PATH", Path(folder, "configs/app_icons.json")), ("folder", {MENU: self.menu, DESK: self.desk}.get),
                            ("_admin", lambda: self.admin), ("_create", self.create), ("_say", self.said.extend),
                            ("_later", lambda job, *args: job(*args))):                  # 平常在另一条线上做，这里当场做完
            self.enterContext(patch.object(app_icons, name, value))
        self.come_from("setup")

    def come_from(self, way):
        self.enterContext(patch.object(app_icons, "kind", lambda: way))

    def create(self, folder):
        self.made.append(folder)
        file = folder / ("ok-kibo (Admin).lnk" if self.admin else "ok-kibo.lnk")
        file.touch()
        return [str(file)]

    def icons(self, folder):
        return [file.name for file in folder.iterdir()]

    def test_source_checkout_never_touches_an_icon(self):
        """12-23：从开发目录开过一次，桌面和开始菜单里正式版的图标就都指到开发目录去了。"""
        self.come_from("")
        (self.menu / "ok-kibo (Admin).lnk").touch()
        self.config[DESK] = True
        app_icons.at_start(self.config)
        app_icons.put(DESK)
        self.assertEqual(([], {MENU: True, DESK: True}), (self.made, self.config))

    def test_setup_makes_it_once_and_leaves_it_deleted(self):
        app_icons.at_start(self.config)
        self.assertEqual((["ok-kibo (Admin).lnk"], [], 1), (self.icons(self.menu), self.icons(self.desk), len(self.said)))
        (self.menu / "ok-kibo (Admin).lnk").unlink()
        for _ in range(3):
            app_icons.at_start(self.config)
        self.assertEqual([], self.icons(self.menu))
        self.assertIs(False, self.config[MENU], "图标没了，设置里的开关也要跟着关上")

    def test_icon_from_an_older_version_counts_as_made(self):
        (self.menu / "ok-kibo (Admin).lnk").touch()
        app_icons.at_start(self.config)
        (self.menu / "ok-kibo (Admin).lnk").unlink()
        app_icons.at_start(self.config)
        self.assertEqual([], self.icons(self.menu))

    def test_the_one_that_is_there_follows_this_copy(self):
        """软件换了地方以后图标还要打得开。没变的由 pyappify 自己跳过。"""
        for _ in range(2):
            app_icons.at_start(self.config)
        self.assertEqual([self.menu, self.menu], self.made)

    def test_no_second_icon_when_opened_the_other_way(self):
        """管理员身份开的和平常开的，图标名字不一样。已经有一个就不再添一个。"""
        app_icons.at_start(self.config)
        self.admin = False
        app_icons.at_start(self.config)
        self.assertEqual(["ok-kibo (Admin).lnk"], self.icons(self.menu))
        self.assertIs(True, self.config[MENU])

    def test_turned_on_again_makes_it_again(self):
        app_icons.at_start(self.config)
        (self.menu / "ok-kibo (Admin).lnk").unlink()
        app_icons.at_start(self.config)
        with self.subTest("在新界面里打开，当场就建"):
            self.config[MENU] = True
            app_icons.put(MENU)
            self.assertEqual(1, len(self.icons(self.menu)))
            app_icons.at_start(self.config)
            self.assertIs(True, self.config[MENU])
        with self.subTest("在旧界面里打开，下次开软件时建"):
            self.config[DESK] = True
            app_icons.at_start(self.config)
            self.assertEqual(1, len(self.icons(self.desk)))

    def test_turned_off_leaves_the_icon_alone(self):
        app_icons.at_start(self.config)
        self.config[MENU] = False
        app_icons.at_start(self.config)
        self.assertEqual((1, 1), (len(self.made), len(self.icons(self.menu))))

    def test_failing_once_is_not_the_user_deleting_it(self):
        with patch.object(app_icons, "_create", side_effect=OSError("PowerShell 被拦了")):
            app_icons.at_start(self.config)
        self.assertIs(True, self.config[MENU])
        app_icons.at_start(self.config)
        self.assertEqual(1, len(self.icons(self.menu)))

    def test_portable_waits_to_be_asked(self):
        self.come_from("portable")
        app_icons.at_start(self.config)
        self.assertEqual(([], False), (self.made, self.config[MENU]))
        app_icons.put(DESK)
        self.assertEqual([self.desk], self.made)
        self.config[DESK] = True
        app_icons.at_start(self.config)
        self.assertEqual(([self.desk], True), (self.made, self.config[DESK]), "平常打开时不改，免得盖掉安装版的")

    def test_the_framework_goes_through_here(self):
        from ok.ui.qt import MainWindow as window
        from ok.util import shortcut
        with patch.object(window, "create_app_shortcut"), patch.object(shortcut, "create_app_shortcut"):
            app_icons.install()
            self.assertIs(app_icons.at_start, window.create_app_shortcut)
            self.assertIs(app_icons.at_start, shortcut.create_app_shortcut)


if __name__ == "__main__":
    unittest.main()
