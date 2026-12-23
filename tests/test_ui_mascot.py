"""只用离屏窗口、临时设置和模拟的跑图事件。"""
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from src.ui.mascot import ART, MapButton, Mascot, STATES, decorate_button, mascot_state
from src.ui.ok_patches import install_theme_defaults


class MascotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_states(self):
        cases = [
            (False, {}, "", 600, "idle"),
            (False, {}, "整图全部跑完", 601, "afk_sleep"),
            (True, {}, "起飞爬升开始", 900, "running"),
            (True, {}, "规划起点附近没有传送点，从当前位置直接飞行", 0, "running"),
            (True, {}, "传送至确认骑乘耗时 3 秒", 0, "running"),
            (True, {}, "开始标定下探", 0, "scanning"),
            (True, {}, "落地后认不出位置：开关地图、往前挪几步再试", 0, "scanning"),
            (True, {}, "传送加载中，等加载完再确认落点", 0, "scanning"),
            (True, {}, "定位恢复中", 0, "scanning"),
            (True, {"跑图状态": "扫描"}, "", 0, "scanning"),
            (True, {}, "断点重试后仍被困", 0, "error"),
            (True, {}, "出错", 0, "error"),
            (False, {"游戏准备": "等待游戏进入大世界超时"}, "", 0, "error"),
            (True, {"跑图状态": "已暂停"}, "传送加载中", 0, "error"),
            (False, {"错误": "定位失败"}, "整图全部跑完", 0, "error"),
            (False, {"Error": "定位失败"}, "", 0, "error"),
            (False, {}, "连续五次传送失败，暂停跑图", 0, "error"),
            (False, {}, "整图全部跑完", 0, "success"),
            (True, {}, "整图已跑到末段，部分点段已跳过", 0, "success"),
            (False, {}, "开始标定下探", 0, "idle"),
        ]
        for running, info, event, idle, expected in cases:
            with self.subTest(event=event, info=info, running=running):
                self.assertEqual(mascot_state(running, info, event, idle), expected)

    def widget(self, root=ART):
        canvas = QWidget()
        canvas.resize(360, 260)
        tab = SimpleNamespace(executor=None)
        pet = Mascot(canvas, tab, root)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(canvas.deleteLater)
        self.addCleanup(canvas.close)
        return canvas, tab, pet

    def test_art_and_mouse_passthrough(self):
        canvas, _, pet = self.widget()
        canvas.show()
        self.app.processEvents()
        for state, (_, title, color) in STATES.items():
            with self.subTest(state=state):
                pet.set_state(state)
                self.assertTrue(pet.isVisible())
                self.assertEqual(pet.picture.pixmap().height(), 104)
                self.assertEqual(pet.caption.text(), title)
                self.assertIn(color, pet.caption.styleSheet())
                self.assertTrue(canvas.rect().contains(pet.geometry()))
        canvas.resize(280, 220)
        self.assertEqual(pet.geometry().bottomRight(), QPoint(267, 207))
        self.assertTrue(pet.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertIsNone(canvas.childAt(pet.geometry().center()))

    def test_missing_images_keep_controls_usable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            canvas, _, pet = self.widget(root)
            canvas.show()
            button = QPushButton("刷新", canvas)
            pix = QPixmap(16, 16)
            pix.fill(QColor("blue"))
            button.setIcon(QIcon(pix))
            original = button.icon().cacheKey()
            called = Mock()
            button.clicked.connect(called)
            decorate_button(button, "refresh", root)
            button.click()
            called.assert_called_once()
            self.assertEqual(original, button.icon().cacheKey())
            for state in STATES:
                pet.set_state(state)
                self.assertTrue(pet.isHidden())

    def test_map_button_keeps_original_dimensions_with_dynamic_text(self):
        from ok.ui.qt.kit import Button
        old = Button("今日特殊奇波 0 只")
        decorated = MapButton(old.text(), "kibo_butterfly")
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(old.deleteLater)
        self.addCleanup(decorated.deleteLater)
        for label in (old.text(), "今日特殊奇波 12 只（另有 2 处疑似未显示）"):
            old.setText(label)
            decorated.setText(label)
            self.assertEqual(decorated.sizeHint(), old.sizeHint())

    def test_poll_keeps_completion_across_cleanup_and_expires_it_on_restart(self):
        import time
        _, tab, pet = self.widget()
        task = SimpleNamespace(running=False, paused=False, start_time=time.time() - 1,
                               info={"Log": "本轮跳过：无"})
        tab.executor = SimpleNamespace(get_task_by_class_name=lambda name: task,
                                       paused=False, current_task=None)
        tab.service = Mock()
        tab.service.route_snapshot.return_value = {"last_scan_t": 0, "pause_notice": ""}
        # 这两条日志可以在同一秒发出，两次轮询之间任务已经结束。
        logger = logging.getLogger("ok")
        logger.warning("KiboRouteTask:整图全部跑完")
        logger.warning("KiboRouteTask:本轮跳过：无")
        logger.warning("OtherTask:跑图停止")
        pet.poll()
        self.assertEqual(pet.caption.text(), "已跑完")
        task.start_time = time.time() + 1
        task.running = True
        task.info = {}
        pet.poll()
        self.assertEqual(pet.caption.text(), "跑图中")
        tab.service.route_snapshot.return_value["last_scan_t"] = time.time()
        pet.poll()
        self.assertEqual(pet.caption.text(), "识别中")
        task.paused = True
        pet.poll()
        self.assertEqual(pet.caption.text(), "需要你处理")

    def test_theme_defaults_and_saved_preferences(self):
        from ok.ui.qt.common.config import UiConfig
        with TemporaryDirectory() as tmp:
            for saved, mode in [(None, "dark"), ('{"language":"Auto"}', "dark"),
                                ('{"theme":"light"}', "light"), ('{"theme":"auto"}', "auto"),
                                ('{"QFluentWidgets":{"ThemeMode":"Light"}}', "light")]:
                with self.subTest(saved=saved):
                    class Window:
                        def _system_accent(self, name="Accent"):
                            return QColor("red")
                    file = Path(tmp) / "ui.json"
                    file.unlink(missing_ok=True)
                    if saved:
                        file.write_text(saved, "utf-8")
                    cfg = UiConfig(str(file))
                    install_theme_defaults(Window, cfg)
                    self.assertEqual(cfg.theme_mode, mode)
                    self.assertEqual(file.read_text("utf-8") if file.exists() else None, saved)
                    self.assertEqual(Window()._system_accent().name(),
                                     "#38bdf8" if mode == "dark" else "#ff0000")
                    cfg.set_theme_mode("light")
                    self.assertEqual(Window()._system_accent(), QColor("red"))
