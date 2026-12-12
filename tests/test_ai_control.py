import contextlib
import io
import json
import runpy
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import ai_control as p
from tools import bridge, kibo_ctl


def box(text):
    return SimpleNamespace(name=text, x=100, y=200, width=30, height=20)


class FakeBaseTask:
    def __init__(self):
        self.default_config = {}
        self.config_description = {}

    def validate_key(self, key):
        return key

    def exit_is_set(self):
        return False


with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=FakeBaseTask)}):
    Task = runpy.run_path(str(Path(__file__).resolve().parents[1] / "src/tasks/AIControlTask.py"))["AIControlTask"]


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.task = t = Task()
        t.hwnd = Mock(hwnd=0)
        t.hwnd.is_foreground.return_value = True
        t.enabled = True
        t.config = {"我已了解键鼠模拟的封号风险": True, "允许操作氪金内容": False,
                    "无命令自动结束(分钟)": 1, "通道目录": str(self.directory)}
        t.next_frame = Mock(return_value=np.zeros((400, 800, 3), np.uint8))
        t.ocr = Mock(return_value=[box("地图")])
        for name in ("click", "send_key", "send_key_down", "send_key_up", "mouse_up", "mouse_down", "log_info"):
            setattr(t, name, Mock())
        t.held, t.cache, t.allow_paid = set(), None, False

    def test_protocol(self):
        cmd = dict(id=4, token="token", op="click", x=.25, y=50)
        with self.assertRaisesRegex(ValueError, "令牌"):
            p.validate(cmd, "old")
        with self.assertRaisesRegex(ValueError, "参数"):
            p.validate(dict(cmd, allow_paid=True), "token")
        self.assertEqual(p.pixel(1, 800), 799)
        self.assertEqual(p.pixel(.25, 800), 200)
        self.assertEqual(p.pixel(70, 400), 70)
        with self.assertRaises(ValueError):
            p.pixel(900, 800)

    def test_guard(self):
        for word in p.WORDS:
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, word):
                p.guard("drag", {}, [box(word)], 1280, (40, 200))
        p.guard("click", {}, [box("商城")], 1280, (39, 200))
        for text in ("确认购买", "充 值", "支付", "￥ 6.00", "¥12", "元30", "98元"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                p.guard("key", {"key": "enter"}, [box(text)], 800)
            p.guard("key", {"key": "esc"}, [box(text)], 800)
        with self.assertRaises(ValueError):
            p.guard("click", {}, [], 800)

    def test_post_escape_and_allow_paid(self):
        t = self.task
        t.ocr.side_effect = [[box("地图")], [box("确认购买")]]
        msg, _ = t._execute("click", dict(x=.5, y=55), 1)
        self.assertIn("Esc", msg)
        t.click.assert_called_once_with(400, 55, key="left")
        t.send_key.assert_called_once_with("esc", down_time=.05)
        t.allow_paid = True
        t._execute("key", {"key": "enter"}, 2)
        self.assertEqual(t.ocr.call_count, 2)

    def test_cache_and_fail_closed(self):
        t = self.task
        t.ocr.return_value = [box("商城")]
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "商城"):
                t._execute("click", dict(x=100, y=200), 4)
        t.click.assert_not_called()
        self.assertEqual(t.ocr.call_count, 1)
        t.ocr.side_effect = RuntimeError("识别失败")
        t.next_frame.return_value[0, 0] = 5
        with self.assertRaises(RuntimeError):
            t._execute("click", dict(x=100, y=200), 5)
        t.click.assert_not_called()

    def test_risk_required(self):
        self.task.config["我已了解键鼠模拟的封号风险"] = False
        self.task.run()
        self.assertFalse(list(self.directory.iterdir()))

    def test_child_ocr_and_input_never_access_host_focus(self):
        self.task._child_readonly = True
        with patch.object(self.task, "_front", side_effect=AssertionError):
            result = self.task._execute("ocr", {}, 1)
            self.assertIn("boxes", result[1])
            with self.assertRaisesRegex(ValueError, "仅读|仅支持读取"):
                self.task._execute("key", {"key": "w"}, 2)
        self.task.send_key.assert_not_called()

    def test_state_and_ocr_regions(self):
        service = Mock()
        service.state.return_value = SimpleNamespace(fix=True, region="模拟", x=4, y=5, heading=6, m_per_px=.25)
        provider = Mock()
        provider.running.return_value = service
        with patch.dict("sys.modules", {"src.kibo.map_service": SimpleNamespace(MapService=provider)}):
            self.assertEqual(self.task._execute("state", {}, 1)[1]["heading"], 6)
            provider.running.return_value = None
            with self.assertRaisesRegex(ValueError, "未运行"):
                self.task._execute("state", {}, 2)
        result = self.task._execute("ocr", {"region": [.5, 0, 1, 1]}, 3)[1]
        self.assertEqual(result["boxes"][0]["region"], [500/800, .5, 530/800, .55])

    def test_finally_releases_on_unexpected_exit(self):
        t = self.task
        def interrupted(*args):
            t.held.update({"w", "mouse_right"})
            raise RuntimeError("模拟中断")
        t.ai_serve = interrupted
        with self.assertRaisesRegex(RuntimeError, "模拟中断"):
            t.run()
        t.send_key_up.assert_called_once_with("w")
        t.mouse_up.assert_called_once_with(key="right")
        self.assertFalse((self.directory / "session.json").exists())

    def test_auto_open_yields_to_other_task(self):
        # 真实 BaseTask 的 executor 是属性（存在 _executor 里），不在 vars(self) 里；2026-12-12 实测曾因此从不让出。
        class Real(Task):
            executor = property(lambda self: self._executor)
        t = Real()
        t.__dict__.update({k: v for k, v in vars(self.task).items()})
        t.config["程序打开时自动打开 AI 通道"] = True
        route = SimpleNamespace(enabled=True)
        t._executor = SimpleNamespace(onetime_tasks=[t, route])
        t.ai_serve = Mock(return_value=None)
        with patch("src.kibo.map_service.uses_child_session", return_value=False):
            t.run()
        t.ai_serve.assert_not_called()
        self.assertTrue(any("让出" in str(c) for c in t.log_info.call_args_list))

    def test_session_and_cli(self):
        def cli(*argv):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = kibo_ctl.main(["--dir", str(self.directory), *argv])
            return code, output.getvalue()

        self.assertEqual(cli("shot")[0], 2)
        self.assertEqual(cli("click", "x=2")[0], 1)
        self.assertIn("截图", cli("help")[1])
        self.task.config["允许操作氪金内容"] = True
        thread = threading.Thread(target=self.task.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(setattr, self.task, "enabled", False)
        for _ in range(100):
            if (self.directory / "session.json").exists():
                break
            time.sleep(.01)
        client = kibo_ctl.Client(self.directory, 3)
        code, output = cli("shot", "region=[0,0,0.5,1]", "w=80")
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)["height"], 80)
        self.assertIn("已允许氪金", output)
        self.task.config["允许操作氪金内容"] = False
        with patch.object(bridge, "BRIDGE", self.directory / "missing"), patch.object(bridge, "LEGACY", self.directory):
            self.assertTrue(bridge.send("down", key="w", front=False)["ok"])
        self.assertTrue(client.down("mouse_left")["ok"])
        self.assertTrue(client.release_all()["ok"])
        self.task.mouse_up.assert_called_once_with(key="left")
        self.task.send_key_up.assert_called_once_with("w")
        self.assertTrue(client.down("a")["ok"])
        self.assertTrue(client.stop()["ok"])
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.task.send_key_up.assert_called_with("a")
        self.assertEqual(cli("shot")[0], 2)
        rows = [json.loads(row) for row in (self.directory / "log.jsonl").read_text(encoding="utf8").splitlines()]
        self.assertEqual(rows[-1]["op"], "stop")
        self.assertTrue(rows[-1]["time"].endswith("+08:00"))
        self.assertNotIn("token", str(rows))


class MenuBannerTest(unittest.TestCase):
    def test_banner_blocked_on_main_menu(self):
        from types import SimpleNamespace as B
        from src.kibo import ai_control as protocol
        boxes = [B(name="商城", x=1880, y=1130, width=80, height=40), B(name="委托", x=2180, y=1130, width=80, height=40)]
        with self.assertRaisesRegex(ValueError, "横幅"):
            protocol.guard("click", {"x": 2210, "y": 1025}, boxes, 2560, (2210, 1025), 1440)
        protocol.guard("click", {"x": 300, "y": 1300}, boxes + [B(name="帮助", x=280, y=1290, width=60, height=30)],
                       2560, (300, 1300), 1440)
