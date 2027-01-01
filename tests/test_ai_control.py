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

import cv2
import numpy as np

from src.kibo import ai_control as p
from tools import bridge, kibo_ctl


def box(text):
    return SimpleNamespace(name=text, x=100, y=200, width=30, height=20)


def sent_out(*lines, size=(800, 400)):
    """游戏自己把号退出来的那个框：标题，和正中间一行一行的缘故。"""
    rows = [("退出登录", .309, .405), *((line, .5, .48 + .04 * i) for i, line in enumerate(lines))]
    return [SimpleNamespace(name=text, x=x * size[0] - 20, y=y * size[1] - 5, width=40, height=10) for text, x, y in rows]


IN_WORLD = [SimpleNamespace(name=text, x=744, y=y, width=40, height=10) for text, y in (("编队", 60), ("骑乘", 236), ("动作表情", 280))]


@contextlib.contextmanager
def nothing_held():
    """拦没拦着记在模块里，别带到别的测试去。"""
    from src.kibo import kicked
    from tests.test_child_prepare import UNHELD
    with patch.multiple(kicked, **UNHELD):
        yield kicked


class Clock:
    """自己拨的钟：睡了才往前走。电脑再忙、一眼认得再慢，过了几秒、看了几眼都不变。"""

    def __init__(self):
        self.now = time.monotonic()

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def __getattr__(self, name):            # 没换的照用真的
        return getattr(time, name)


class FakeBaseTask:
    def __init__(self):
        self.default_config = {}
        self.config_description = {}

    def validate_key(self, key):
        return key

    def exit_is_set(self):
        return False

    def disable(self):
        self.enabled = False


with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=FakeBaseTask)}):
    Task = runpy.run_path(str(Path(__file__).resolve().parents[1] / "src/tasks/AIControlTask.py"))["AIControlTask"]


class FakeTask(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.enterContext(patch("src.kibo.channel.work.SHOTS", self.directory / "shots"))          # 手一拿起来就先清掉上一次的图：别清掉用户那里的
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


class ControlTest(FakeTask):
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
        t.ocr.side_effect = lambda **_: [box("确认购买" if t.click.called else "地图")]
        with patch.dict(Task._execute.__globals__, SETTLE=.3):
            msg, _ = t._execute("click", dict(x=.5, y=55), 1)
        self.assertIn("Esc", msg)
        t.click.assert_called_once_with(400, 55, key="left")
        t.send_key.assert_called_once_with("esc", down_time=.05)
        t.allow_paid, looks = True, t.ocr.call_count
        t._execute("key", {"key": "enter"}, 2)
        self.assertEqual(looks, t.ocr.call_count)

    def test_cache_and_fail_closed(self):
        t, clock = self.task, Clock()
        self.enterContext(patch.dict(Task._execute.__globals__, time=clock))
        t.ocr.return_value = [box("商城")]
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "商城"):
                t._execute("click", dict(x=100, y=200), 4)
        t.click.assert_not_called()
        self.assertEqual(t.ocr.call_count, 1)
        clock.now += .6                                 # 画面没变也只记半秒
        with self.assertRaisesRegex(ValueError, "商城"):
            t._execute("click", dict(x=100, y=200), 4)
        self.assertEqual(t.ocr.call_count, 2)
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

    def test_result_locked_does_not_resend(self):
        client = kibo_ctl.Client(self.directory, 3)
        with patch.object(kibo_ctl, "session_info", return_value={"token":"local"}), \
                patch.object(kibo_ctl.secrets, "randbits", return_value=71), \
                patch.object(p, "write_json") as write, \
                patch.object(Path, "read_text", side_effect=[
                    *[PermissionError() for _ in range(5)], BlockingIOError(),
                    '{"id":70}', '{"id":71,"ok":true}']):
            self.assertTrue(client.send("state")["ok"])
            write.assert_called_once()
            self.assertNotIn("ttl_s", write.call_args.args[1])
            self.assertNotIn("deadline", write.call_args.args[1])  # 旧服务拒绝额外字段

    def open_mock_channel(self):
        t = self.task
        t.ai_open(str(self.directory))
        self.addCleanup(t.ai_close)
        t._execute = Mock(side_effect=lambda op, args, cid: ("完成", {"echo": cid}))
        return t

    def test_concurrent_result_polling(self):
        t = self.open_mock_channel()
        result = self.directory / "result.json"
        p.write_json(result, dict(id=0, echo=0))
        stop, ready = threading.Event(), threading.Event()
        seen, failures = [], []

        def poll():
            try:
                while not stop.is_set():
                    try:
                        with result.open("rb") as handle:
                            row = json.load(handle)
                            self.assertEqual(row["id"], row["echo"])
                            seen.append(row["id"])
                            ready.set()
                    except PermissionError:
                        pass
                    time.sleep(.001)
            except Exception as error:
                failures.append(error)

        reader = threading.Thread(target=poll)
        reader.start()
        try:
            self.assertTrue(ready.wait(2))
            for cid in range(1, 101):
                p.write_json(self.directory / "cmd.json", dict(id=cid, token=t._ai_token, op="state"))
                self.assertEqual(t.ai_serve(), "state")
                self.assertEqual(json.loads(result.read_bytes())["id"], cid)
                self.assertIsNone(t.ai_serve())
        finally:
            stop.set()
            reader.join(2)
        self.assertFalse(reader.is_alive())
        self.assertFalse(failures)
        self.assertGreater(len(seen), 1)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual([c.args[2] for c in t._execute.call_args_list], list(range(1, 101)))

    def test_claim_busy_then_new_command(self):
        t = self.open_mock_channel()
        cmd = self.directory / "cmd.json"
        claim = self.directory / "cmd.claim"
        p.write_json(cmd, dict(id=1, token=t._ai_token, op="state"))
        with patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertIsNone(t.ai_serve())
        self.assertTrue(claim.exists())
        p.write_json(cmd, dict(id=2, token=t._ai_token, op="state"))
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertIsNone(t.ai_serve())
        t._execute.assert_not_called()
        for cid in (1, 2):
            self.assertEqual(t.ai_serve(), "state")
            self.assertEqual(json.loads((self.directory / "result.json").read_bytes())["id"], cid)
        self.assertEqual([c.args[2] for c in t._execute.call_args_list], [1, 2])

    def test_claim_expires_during_delete_and_retry_only_runs_once(self):
        t = self.open_mock_channel()
        cmd = self.directory / "cmd.json"
        client = kibo_ctl.Client(self.directory, .05)
        clock = 100.

        def poll(dt):
            nonlocal clock
            with patch.object(Path, "unlink", side_effect=PermissionError):
                self.assertIsNone(t.ai_serve())
            clock += dt

        with patch.object(p.time, "monotonic", side_effect=lambda: clock), patch.object(p.time, "sleep", poll):
            result = client.send("state", front=False)
            self.assertTrue((self.directory / "cmd.claim").exists())
            with patch.object(p.time, "time", return_value=time.time() + .1):
                self.assertEqual(t.ai_serve(), "invalid")
        self.assertFalse(result["ok"])
        reply = json.loads((self.directory / "result.json").read_bytes())
        self.assertEqual(reply["id"], result["id"])
        self.assertIn("过期", reply["msg"])
        t._execute.assert_not_called()
        p.write_json(cmd, dict(id=42, token=t._ai_token, op="state"))
        self.assertEqual(t.ai_serve(), "state")
        t._execute.assert_called_once_with("state", {}, 42)

    def test_client_server_clocks_and_reply_margin(self):
        t = self.open_mock_channel()
        session = json.loads((self.directory / "session.json").read_bytes())
        self.assertNotIn("supports_deadline", session)
        client = kibo_ctl.Client(self.directory, 10)
        for client_now, server_now, age in ((12., 1e6, 1.), (1e6, 12., 1.), (1e6, 12., 9.6)):
            with self.subTest(client=client_now, age=age):
                t._execute.reset_mock()
                elapsed = 0.
                def serve(dt):
                    nonlocal elapsed
                    elapsed += dt
                    path = self.directory / "cmd.json"
                    cmd = json.loads(path.read_bytes())
                    self.assertNotIn("deadline", cmd)
                    self.assertEqual(cmd["ttl_s"], 9.5)
                    with patch.object(time, "monotonic", return_value=server_now), \
                            patch.object(time, "time", return_value=path.stat().st_mtime + age):
                        t.ai_serve()
                fake = SimpleNamespace(monotonic=lambda: client_now + elapsed, sleep=serve)
                with patch.object(kibo_ctl, "time", fake):
                    result = client.send("state")
                self.assertEqual(result["ok"], age < 9.5)
                self.assertEqual(t._execute.call_count, int(age < 9.5))

    def test_ttl_deducts_pre_delivery_delay(self):
        client = kibo_ctl.Client(self.directory, 5)
        fake = Mock()
        fake.monotonic.side_effect = [10., 10., 13., 15.]
        with patch.object(kibo_ctl, "session_info", return_value=dict(token="local", supports_ttl=True)), \
                patch.object(kibo_ctl, "time", fake), patch.object(p, "write_json") as write:
            client.send("state")
        self.assertEqual(write.call_args.args[1]["ttl_s"], 1.5)

    def test_expired_release_commands_still_release_only_authorized_keys(self):
        t = self.task
        t.ai_open(str(self.directory))
        self.addCleanup(t.ai_close)
        t._game_lang = "zh-CN"
        for cid, op in enumerate(("up", "release_all", "stop"), 1):
            t.held.update({"w", "a"})
            args = {"key": "w"} if op == "up" else {}
            cmd = dict(id=cid, token=t._ai_token, op=op, ttl_s=0., **args)
            p.write_json(self.directory / "cmd.claim", cmd)
            self.assertEqual(t.ai_serve(), op)
            self.assertEqual(t.held, {"a"} if op == "up" else set())
            self.assertTrue(json.loads((self.directory / "result.json").read_bytes())["ok"])
        self.assertEqual(t.send_key_up.call_count, 5)
        t.held.add("w")
        for rejected in (cmd, dict(cmd, token="old", id=4)):
            p.write_json(self.directory / "cmd.json", rejected)
            self.assertEqual(t.ai_serve(), "invalid")
            self.assertEqual(t.held, {"w"})

    def test_legacy_claim_has_no_implicit_timeout(self):
        t = self.open_mock_channel()
        for cid, op in enumerate(("state", "stop"), 1):
            p.write_json(self.directory / "cmd.claim", dict(id=cid, token=t._ai_token, op=op))
            with patch.object(time, "time", return_value=time.time() + 61):
                self.assertEqual(t.ai_serve(), op)
            t._execute.assert_called_with(op, {}, cid)

    def test_input_rechecks_local_deadline_after_ocr(self):
        t = self.task
        t.ai_open(str(self.directory))
        self.addCleanup(t.ai_close)
        p.write_json(self.directory / "cmd.json", dict(id=1, token=t._ai_token, op="down", key="w", ttl_s=5))
        now = 42.
        def slow(**kw):
            nonlocal now
            now += 6
            return [box("地图")]
        t.ocr.side_effect = slow
        with patch.object(time, "monotonic", side_effect=lambda: now):
            t.ai_serve()
        self.assertIn("过期", json.loads((self.directory / "result.json").read_bytes())["msg"])
        t.send_key_down.assert_not_called()

    def test_result_and_release_failure_does_not_end_service(self):
        t = self.open_mock_channel()
        cmd = self.directory / "cmd.json"
        p.write_json(cmd, dict(id=1, token=t._ai_token, op="state"))
        with patch.object(p, "write_json", side_effect=PermissionError), \
                patch.object(t, "_release_all", side_effect=RuntimeError("模拟失败")):
            self.assertEqual(t.ai_serve(), "state")
        self.assertIn("松键失败", str(t.log_info.call_args))
        p.write_json(cmd, dict(id=2, token=t._ai_token, op="state"))
        self.assertEqual(t.ai_serve(), "state")
        self.assertEqual(t._execute.call_count, 2)

    def test_republish_retires_old_token_before_retry(self):
        p.write_json(self.directory / "session.json", dict(token="old"))
        with patch.object(Path, "replace", side_effect=PermissionError), patch.object(p.time, "sleep"):
            t = self.open_mock_channel()
        with self.assertRaises(kibo_ctl.Offline):
            kibo_ctl.session_info(self.directory)
        p.write_json(self.directory / "cmd.json", dict(id=31, token="old", op="state"))
        t._ai_publish_after = 0.
        t.ai_serve()
        result = json.loads((self.directory / "result.json").read_bytes())
        self.assertEqual(result["id"], 31)
        self.assertFalse(result["ok"])
        self.assertIn("会话", result["msg"])
        t._execute.assert_not_called()

    def test_result_retry_and_exhaustion_keep_channel(self):
        t = self.open_mock_channel()
        cmd, result = self.directory / "cmd.json", self.directory / "result.json"
        original = Path.replace
        attempts = []

        def busy(tmp, target):
            attempts.append(tmp)
            if len(attempts) < 4:
                raise PermissionError(5, "模拟占用")
            return original(tmp, target)

        p.write_json(cmd, dict(id=1, token=t._ai_token, op="state"))
        with patch.object(Path, "replace", busy):
            self.assertEqual(t.ai_serve(), "state")
        self.assertEqual(len(set(attempts)), 1)
        self.assertEqual(json.loads(result.read_bytes())["id"], 1)
        t.held.add("w")
        p.write_json(cmd, dict(id=2, token=t._ai_token, op="state"))
        with patch.object(Path, "replace", side_effect=PermissionError), patch.object(p.time, "sleep") as pause:
            self.assertEqual(t.ai_serve(), "state")
            self.assertLessEqual(sum(c.args[0] for c in pause.call_args_list), 1)
            self.assertGreater(pause.call_count, 0)
        t.send_key_up.assert_called_once_with("w")
        self.assertIn("结果写入失败", str(t.log_info.call_args))
        self.assertEqual(json.loads(result.read_bytes())["id"], 1)
        for cid in (2, 3):
            p.write_json(cmd, dict(id=cid, token=t._ai_token, op="state"))
            t.ai_serve()
            self.assertEqual(json.loads(result.read_bytes())["ok"], cid == 3)
        self.assertEqual([c.args[2] for c in t._execute.call_args_list], [1, 2, 3])

    def test_windows_open_handle_blocks_replace_until_closed(self):
        t = self.open_mock_channel()
        result = self.directory / "result.json"
        p.write_json(result, dict(id=0))
        p.write_json(self.directory / "cmd.json", dict(id=1, token=t._ai_token, op="state"))
        with result.open("rb") as handle:
            with self.assertRaises(PermissionError):
                pth = self.directory / "probe"
                pth.write_bytes(b"{}")
                pth.replace(result)
            closer = threading.Timer(.04, handle.close)
            closer.start()
            try:
                self.assertEqual(t.ai_serve(), "state")
            finally:
                closer.join()
        self.assertEqual(json.loads(result.read_bytes())["id"], 1)
        t._execute.assert_called_once()

    def test_close_releases_server_lock_even_if_session_busy(self):
        t = self.open_mock_channel()
        with patch.object(Path, "unlink", side_effect=PermissionError), patch.object(p.time, "sleep"):
            t.ai_close()
        self.assertIn("清理失败", str(t.log_info.call_args))
        with self.assertRaises(kibo_ctl.Offline):
            kibo_ctl.session_info(self.directory)

    def test_session_replace_and_old_claim_on_reopen(self):
        t = self.open_mock_channel()
        old = t._ai_token
        p.write_json(self.directory / "cmd.claim", dict(id=4, token=old, op="state"))
        t.ai_close()
        replace = Path.replace
        attempts = []

        def busy(tmp, target):
            if target.name == "session.json":
                attempts.append(tmp)
                if len(attempts) == 1:
                    raise PermissionError
            return replace(tmp, target)

        with patch.object(Path, "replace", busy):
            t.ai_open(str(self.directory))
        self.assertEqual(len(attempts), 2)
        old_result = json.loads((self.directory / "result.json").read_bytes())
        self.assertEqual(old_result["id"], 4)
        self.assertFalse(old_result["ok"])
        self.assertNotEqual(kibo_ctl.session_info(self.directory)["token"], old)
        self.assertIsNone(t.ai_serve())
        t._execute.assert_not_called()

    def test_busy_session_keeps_lock_but_accepts_nothing_until_published(self):
        with patch.object(Path, "replace", side_effect=PermissionError), patch.object(p.time, "sleep"):
            t = self.open_mock_channel()
        self.assertIn("暂不接收", str(t.log_info.call_args))
        with self.assertRaises(BlockingIOError), p.lock(self.directory / "server.lock"):
            self.fail("等待发布时不应让出服务锁")
        p.write_json(self.directory / "cmd.json", dict(id=1, token=t._ai_token, op="state"))
        self.assertIsNone(t.ai_serve())
        t._ai_publish_after = 0.
        self.assertIsNone(t.ai_serve())
        self.assertEqual(kibo_ctl.session_info(self.directory)["token"], t._ai_token)
        self.assertIsNone(t.ai_serve())
        t._execute.assert_not_called()
        p.write_json(self.directory / "cmd.json", dict(id=2, token=t._ai_token, op="state"))
        self.assertEqual(t.ai_serve(), "state")
        t._execute.assert_called_once_with("state", {}, 2)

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


class ErrandTest(FakeTask):
    """叫通道做一件作业：和外面 AI 的命令走同一个出口，付费画面一律不碰，怎么结束都有交代。"""

    def setUp(self):
        super().setUp()
        t = self.task
        t.start, t.info_set, t.executor = Mock(), Mock(), SimpleNamespace(onetime_tasks=[t], next_frame=t.next_frame, exclusive_owner=None)
        t.ocr = Mock(return_value=[box("编队"), box("骑乘"), box("动作表情")])
        t._game_lang = "zh-CN"
        self.kinds = self.enterContext(patch.dict("src.kibo.channel.work.KINDS"))
        self.shots = self.directory / "shots"
        self.enterContext(patch("src.kibo.channel.work.SHOTS", self.shots))

    def errand(self, run, **options):
        from src.kibo.channel import work
        self.kinds["x"] = work.Kind("试一试", run, 1, tuple(options))
        self.assertEqual("", self.task.run_errand("x", **options))
        return self.task.errand

    def test_taken_only_when_allowed_and_free(self):
        from src.kibo.channel import work
        self.kinds["x"] = work.Kind("试一试", lambda hands: None, 1)
        t = self.task
        t.config["我已了解键鼠模拟的封号风险"] = False
        self.assertEqual("risk", t.run_errand("x"))
        t.config["我已了解键鼠模拟的封号风险"] = True
        t.executor.onetime_tasks.append(SimpleNamespace(enabled=True))
        self.assertEqual("busy", t.run_errand("x"))                       # 正在跑图
        t.executor.onetime_tasks.pop()
        t.enabled = False
        self.assertEqual("", t.run_errand("x"))
        t.start.assert_called_once_with()                                 # 没开着就自己开起来，只为这一件
        self.assertEqual("busy", t.run_errand("x"))                       # 上一件还没做完
        with self.assertRaises(ValueError):
            t.run_errand("没有这个")

    def test_nothing_is_done_on_another_server(self):
        """看家园、换奇波、整理仓库、放生：外服一件都不收，AI 交代的也一样。现在开着的是国服，或者只是回到大世界的，照收。"""
        from src.kibo import game_launcher, game_version, servers
        from src.kibo.channel import work
        t = self.task
        for lang, here, want in (("ja", None, "abroad"), ("zh-TW", "zh-TW", "abroad"), ("ja", None, "abroad"), ("ja", "zh-CN", ""), ("zh-CN", "zh-TW", "abroad"), (None, None, "")):
            proof = here and servers.Proof(here, "试的", True)
            for name in ("home_crew", "home_swap", "home_dispatch", "warehouse_do", "world"):
                for give in (t.run_errand, t.offer_errand):
                    t.errand = None
                    with self.subTest(lang=lang, here=here, name=name), patch.object(game_version, "server", return_value=lang), patch.multiple(game_launcher, here=lambda: proof, _heard=(float("-inf"), None)):
                        self.assertEqual("" if name == "world" else want, give(name))
                        self.assertEqual(name == "world" or not want, t.errand is not None)
        t.errand = None

    def test_stopped_before_its_turn(self):
        """刚交代下来、框架还在等第一张画面就停了：run() 不会再进来，也要说没做，下一件接得了。已经在做的归 run() 收尾，这里不插嘴。"""
        from src.kibo.channel import work
        t = self.task
        t.enabled = False
        errand = self.errand(lambda hands: None)
        errand.halt = True
        t.disable()
        self.assertEqual((False, False), (errand.report.ok, t._errand_alone))
        self.assertIn("没做", errand.report.text)
        errand = self.errand(lambda hands: (t.disable(), self.assertIsNone(errand.report), work.Report(True, "做完了。"))[2])
        t._do_errand()
        self.assertEqual("做完了。", errand.report.text)

    def test_a_lost_helper_ends_the_errand_with_the_real_reason(self):
        """下坐骑、走路用的是慢手。助手断了要照实告诉用户，不能写成「别的任务要用游戏」，也不能把通道一起带倒。"""
        from src.kibo.camera_agent import ChildInputError
        self.errand(lambda hands: hands.key("t"))
        with patch.object(self.task, "_execute", side_effect=ChildInputError("输入回执丢失，执行情况未知，禁止重放")):
            self.assertTrue(self.task._do_errand())
        self.assertFalse(self.task.errand.report.ok)
        self.assertIn("输入回执丢失", self.task.errand.report.text)

    def test_taking_back_the_paid_permission_during_an_errand_sticks(self):
        """作业做到一半，用户把「允许操作氪金内容」关了：做完不能又写回允许。没动过的照旧还回去。"""
        from src.kibo.channel import work
        paid = "允许操作氪金内容"
        for taken_back in (True, False):
            self.task.allow_paid = self.task.config[paid] = True

            def run(hands):
                self.assertFalse(self.task.allow_paid)                    # 做作业的时候一律当没允许
                self.task.config[paid] = not taken_back
                return work.Report(True, "做完了。")
            self.errand(run)
            self.task._do_errand()
            self.assertIs(not taken_back, self.task.allow_paid)

    def test_the_next_errand_is_not_closed_with_the_last_one(self):
        """上一件刚有结果、还没收尾，界面就交代了下一件：下一件不能被当成「没做」收掉。"""
        from src.kibo.channel import work
        first = self.errand(lambda hands: work.Report(True, "第一件做完了。"))
        self.task.info_set = Mock()
        with patch.object(work.Shots, "add", side_effect=lambda *a: self.task.run_errand("x")):     # 结果有了，正在存最后一张图
            self.task._do_errand()
        self.assertIsNot(first, self.task.errand)
        self.assertIsNone(self.task.errand.report)
        self.task.info_set.assert_any_call("作业结果", "第一件做完了。")
        self.assertTrue(self.task._do_errand())

    def test_where_he_was_left_is_told_however_it_ends(self):
        """换等级时飞开过一段，人停在半空。做完、停下、用户点了停止（框架自己的异常），都要说出来。"""
        from src.kibo.channel import work

        class Disabled(Exception):
            pass

        def run(hands, how):
            hands.tail("人停在半空。")
            if how == "停下":
                raise work.Halted("已经停下了。")
            if how == "点了停止":
                raise Disabled
            if how == "没飞成":
                hands.tail("")
            return work.Report(True, "做完了。")
        for how, said in (("做完", "做完了。人停在半空。"), ("停下", "已经停下了。人停在半空。"), ("没飞成", "做完了。"),
                          ("点了停止", "「试一试」没做：任务停了，或者别的任务要用游戏。人停在半空。")):
            errand = self.errand(run, how=how)
            with self.subTest(how):
                try:
                    self.task._do_errand()
                except Disabled:
                    pass
                self.assertEqual(said, errand.report.text)
                self.task.info_set.assert_any_call("作业结果", said)

    def test_hands_go_through_the_same_guarded_exit(self):
        from src.kibo.channel import work

        def run(hands, level):
            self.assertEqual(3, level)
            look = hands.look()
            self.assertEqual(["编队", "骑乘", "动作表情"], [word.text for word in look.words])
            hands.say("正在试")
            hands.key("m")
            hands.spot(.5, .25)
            hands.pull((.1, .1), (.1, .5))
            return work.Report(True, "做完了。")
        self.task.swipe = Mock()
        errand = self.errand(run, level=3)
        self.assertTrue(self.task._do_errand())
        self.assertEqual("做完了。", errand.report.text)
        self.assertEqual("正在试", errand.said)
        self.task.send_key.assert_called_once_with("m", down_time=.05)
        self.task.click.assert_called_once_with(400, 100, key="left")
        self.assertEqual((80, 40, 80, 200), self.task.swipe.call_args.args)
        self.assertFalse(self.task._do_errand())                          # 做过的不再做第二遍

    def test_a_picture_of_every_finished_step_is_kept_for_the_latest_run_only(self):
        """读错了要对着图找原因。每件作业只留最近一次的；存不下也不耽误做事。"""
        from src.kibo.channel import work

        def run(hands):
            for step in ("打开背包", "点「材料」", "往上拖"):
                hands.say(step)
                hands.picture()
            return work.Report(True, "做完了。")
        for _ in range(2):
            self.errand(run)
            self.task._do_errand()
        kept = sorted(path.name for path in (self.shots / "x").iterdir())
        self.assertEqual(["001.jpg", "002.jpg", "003.jpg", "做了什么.txt"], kept)
        lines = (self.shots / "x" / "做了什么.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(["001 打开背包", "002 点「材料」", "003 往上拖"], [line[:4] + line[13:] for line in lines])
        self.assertEqual(self.task.next_frame().shape, cv2.imread(str(self.shots / "x" / "001.jpg")).shape)
        with patch.object(Path, "write_bytes", side_effect=OSError("磁盘满了")):
            errand = self.errand(run)
            self.task._do_errand()
        self.assertTrue(errand.report.ok)

    def test_paid_screen_stops_the_errand_even_when_the_switch_is_on(self):
        self.task.allow_paid = True
        self.task.ocr.return_value = [box("观测一次")]
        errand = self.errand(lambda hands: hands.key("m"))
        self.task._do_errand()
        self.assertFalse(errand.report.ok)
        self.assertIn("观测一次", errand.report.text)
        self.task.send_key.assert_not_called()
        self.assertTrue(self.task.allow_paid)                             # 做完还是用户原来设的

    def test_quest_words_beside_the_map_do_not_block_the_open_world(self):
        """游戏里 6126 条任务有 45 条带「购买」这类字，一直写在左侧。认准了是大世界就不算，写在别处照样拦。"""
        import src.kibo.map_service  # noqa: F401  把 bsm 加进搜索路径
        def at(text, x, y):
            return SimpleNamespace(name=text, x=x * 800 - 20, y=y * 400 - 5, width=40, height=10)
        hints = [at("退出骑乘", .9, .9), at("提升高度", .93, .8), at("降低高度", .93, .85), at("动作表情", .8, .95)]
        quest, elsewhere = at("购买药剂并交给他", .12, .35), at("购买药剂并交给他", .5, .5)
        for word, circle, fine in ((quest, object(), True), (elsewhere, object(), False), (quest, None, False)):
            self.task.send_key.reset_mock()
            self.task.cache = None                                        # 三次用的是同一张空画面，不清掉会拿上一次认的字
            self.task.ocr = Mock(return_value=[*hints, word])
            with self.subTest(x=word.x, circle=bool(circle)), patch("bsm.calibrate.detect_minimap", return_value=circle), \
                    patch("bsm.mount.detect_mount_state", return_value=SimpleNamespace(mounted=True)):
                errand = self.errand(lambda hands: hands.key("m"))
                self.task._do_errand()
                self.assertEqual(fine, "购买" not in errand.report.text, errand.report.text)
                self.assertEqual(int(fine), self.task.send_key.call_count)

    def test_pages_that_always_show_a_paid_word_are_fine(self):
        """2026-12-22 实机：背包有「礼包」这一类，刚打开背包就当成付费画面退出来了。主菜单一直写着「商城」，也是一样。"""
        import src.kibo.map_service  # noqa: F401
        from src.kibo.channel import work
        def at(text, x, y):
            return SimpleNamespace(name=text, x=x * 800 - 20, y=y * 400 - 5, width=40, height=10)
        bag = [at("背包", .06, .04), at("材料", .1, .15), at("装备", .1, .25), at("礼包", .1, .35), at("整理", .9, .95)]
        shop = [at("商城", .06, .04), at("材料", .1, .15), at("礼包", .1, .35)]
        for rows, spot, clicked, fine in ((bag, (.5, .5), 1, True), (bag, (.1, .35), 0, False), (shop, (.5, .5), 0, False)):
            self.task.click.reset_mock()
            self.task.send_key.reset_mock()
            self.task.cache, self.task.ocr = None, Mock(return_value=rows)
            with self.subTest(page=rows[0].name, spot=spot), patch("bsm.calibrate.detect_minimap", return_value=None), \
                    patch("bsm.mount.detect_mount_state", return_value=None):
                errand = self.errand(lambda hands: hands.spot(*spot) or work.Report(True, "点过了"))
                self.task._do_errand()
                self.assertEqual((clicked, fine), (self.task.click.call_count, errand.report.ok), errand.report.text)
                self.task.send_key.assert_not_called()                    # 没有把背包当成付费画面退出去

    def test_paid_screen_after_a_press_also_stops_it(self):
        def ocr(frame=None, **_):
            return [box("地图")] if not self.task.send_key.called else [box("确认购买")]
        self.task.ocr = Mock(side_effect=ocr)
        then = Mock()

        def run(hands):
            hands.spot(.5, .5)
            hands.key("m")
            then()
        errand = self.errand(run)
        self.task._do_errand()
        self.assertFalse(errand.report.ok)
        then.assert_not_called()

    def test_the_pointer_is_moved_to_the_corner_without_a_click(self):
        """2026-12-22 实机：鼠标停在小屋第 18 格上，那一格放大了一圈，认了半分钟都没认出来。"""
        from src.kibo.channel import work
        moves = []
        with patch.dict(Task._execute.__globals__["push_view"].__globals__, move_mouse_relative=lambda dx, dy=0: moves.append((dx, dy))), patch("time.sleep"):
            self.errand(lambda hands: hands.aside() or work.Report(True, "挪开了"))
            self.task._do_errand()
        self.assertEqual("挪开了", self.task.errand.report.text)
        self.assertGreater(sum(dx for dx, _ in moves), 2560)
        self.assertGreater(sum(dy for _, dy in moves), 1440)
        self.task.click.assert_not_called()

    def test_the_pointer_rests_on_a_spot_without_a_click(self):
        """看家园里奇波的卡，鼠标要停上去。"""
        from src.kibo.channel import work
        self.task.move = Mock()
        with patch("time.sleep"):
            self.errand(lambda hands: hands.hover(.25, .5) or work.Report(True, "停过去了"))
            self.task._do_errand()
        self.assertEqual("停过去了", self.task.errand.report.text)
        self.task.move.assert_called_once()
        self.task.click.assert_not_called()

    def test_a_page_still_opening_is_not_taken_for_the_shop(self):
        """2026-12-22 实机：按 Esc 打开主菜单，头一眼只显出「商城」两个字，当成付费画面退了出来，看仓库刚开始就停了。
        关菜单也一样：头一眼只剩左侧任务里的「购买」。这时什么都不按，再看几眼。"""
        import src.kibo.map_service  # noqa: F401
        from src.kibo.channel import work
        def at(text, x, y):
            return SimpleNamespace(name=text, x=x * 800 - 20, y=y * 400 - 5, width=40, height=10)
        menu = [at(name, .8, .1 * row) for row, name in enumerate(("商城", "背包", "心得", "成就", "帮助", "家园"), 1)]
        world = [at("购买药剂并交给他", .12, .35), at("退出骑乘", .9, .9), at("提升高度", .93, .8), at("降低高度", .93, .85)]
        for name, opening, circle, riding in (("开菜单", (menu[:1], menu[:2], menu), None, None),
                                              ("关菜单", (world[:1], world), object(), SimpleNamespace(mounted=True))):
            looks = iter([[box("地图")], *opening])
            self.task.send_key.reset_mock()
            self.task.cache, self.task.ocr = None, Mock(side_effect=lambda **_: next(looks))
            with self.subTest(name), patch("bsm.calibrate.detect_minimap", side_effect=lambda frame: circle if len(self.task.ocr.mock_calls) > 2 else None), \
                    patch("bsm.mount.detect_mount_state", return_value=riding):
                errand = self.errand(lambda hands: hands.key("esc") or work.Report(True, "打开了"))
                self.task._do_errand()
                self.assertEqual("打开了", errand.report.text)
                self.task.send_key.assert_called_once_with("esc", down_time=.05)

    def test_no_words_for_a_moment_after_a_key_is_looked_at_again(self):
        """按完那一瞬间一个字都没有（页面正在淡出）：再看几眼，不再按。看够了还是没字，照旧停手。"""
        for words, fine in ((["地图", None, None, "任务"], True), (["地图"] + [None] * 99, False)):
            left = iter(words)
            self.task.send_key.reset_mock()
            self.task.cache, self.task.ocr = None, Mock(side_effect=lambda **_: [box(word)] if (word := next(left)) else [])
            with self.subTest(fine=fine), patch.dict(Task._execute.__globals__, SETTLE=.3, time=Clock()):
                if fine:
                    self.assertEqual("完成", self.task._execute("key", {"key": "esc"}, 9)[0])
                else:
                    with self.assertRaisesRegex(ValueError, "随后未识别到文字"):
                        self.task._execute("key", {"key": "esc"}, 9)
                self.task.send_key.assert_called_once_with("esc", down_time=.05)

    def test_a_shop_that_stays_is_left_and_its_picture_kept(self):
        """一直是付费画面，看够了就按 Esc 退出、停下，把那一眼的图留着好对原因。正在付钱的画面一眼就够，不等。"""
        dark, bright = np.zeros((400, 800, 3), np.uint8), np.full((400, 800, 3), 200, np.uint8)
        for word, looks in (("商城", 3), ("确认支付", 1)):
            self.task.send_key.reset_mock()
            self.task.cache = None
            self.task.next_frame.side_effect = lambda **_: bright if self.task.send_key.called else dark
            self.task.ocr = Mock(side_effect=lambda **_: [box(word if self.task.send_key.called else "地图")])

            def run(hands):
                hands.say("打开主菜单")
                hands.key("m")
                raise AssertionError("停了还在往下做")
            with self.subTest(word), patch.dict(Task._execute.__globals__, SETTLE=.3, time=Clock()):
                errand = self.errand(run)
                self.task._do_errand()
                self.assertFalse(errand.report.ok)
                self.assertIn("检测到「", errand.report.text)
                self.assertEqual(["m", "esc"], [call.args[0] for call in self.task.send_key.mock_calls])
                (self.assertGreaterEqual if looks > 1 else self.assertEqual)(self.task.ocr.call_count - 1, looks)
                self.assertGreater(cv2.imread(str(sorted((self.shots / "x").glob("*.jpg"))[-1])).mean(), 150)
                logged = [call.args[0] for call in self.task.log_info.call_args_list if "像付费画面" in call.args[0]]
                self.assertIn(f"['{word}', ", logged[-1])                       # 是哪几块字、在画面哪里，认错了查得出来

    def test_stop_button_and_other_ai_can_both_halt_it(self):
        for stop in (lambda: setattr(self.task, "enabled", False), lambda: setattr(self.task.errand, "halt", True)):
            with self.subTest(stop=stop):
                self.task.enabled = True

                def run(hands):
                    stop()
                    hands.sleep(60.)
                    raise AssertionError("停了还在往下做")
                errand = self.errand(run)
                began = time.monotonic()
                self.task._do_errand()
                self.assertLess(time.monotonic() - began, 5.)
                self.assertFalse(errand.report.ok)

    def test_opened_only_for_the_errand_takes_no_commands_and_closes(self):
        from src.kibo.channel import work
        self.task.enabled = False
        errand = self.errand(lambda hands: work.Report(True, "做完了。"))
        self.task.enabled = True
        self.task.ai_open = Mock(side_effect=AssertionError("不该开给外面的 AI"))
        with patch("src.kibo.map_service.uses_child_session", return_value=False):
            self.task.run()
        self.assertEqual("做完了。", errand.report.text)

    def opening(self, enter, *, route=None, own_desktop=False, run=lambda hands: hands.open(), circle=None):
        """在作业里叫一次 hands.open()，返回这件作业。enter 顶替 camera.enter_world；circle 是画面上认出来的小地图。"""
        import src.kibo.map_service  # noqa: F401  把 bsm 加进搜索路径
        self.task.info_set, self.task._ai_child = Mock(), None if own_desktop else Mock(name="输入助手")
        self.task.executor.check_enabled = Mock()
        self.task.executor.get_task_by_class_name = lambda name: SimpleNamespace(config=route or {}) if name == "KiboRouteTask" else None
        errand = self.errand(run)
        with patch("src.kibo.camera.enter_world", enter), patch("ok.og.device_manager", "设备", create=True), \
                patch("ok.child_session.win_api.child_session_id", return_value=7), patch("bsm.calibrate.detect_minimap", return_value=circle):
            self.task._do_errand()
        return errand

    def test_opening_the_game_is_the_same_way_as_a_run(self):
        enter = Mock()
        self.opening(enter)
        args, more = enter.call_args
        self.assertEqual((self.task, "设备", 7, self.task._ai_child), (*args[:3], args[4]))
        self.assertEqual((True, False), (more["entry"], more["monthly"]))
        self.opening(enter, route={"自动启动并进入大世界": False, "自动关掉每日月卡和奖励画面": True})      # 用户在跑图设置里定的，这里照办
        self.assertEqual((False, True), (enter.call_args.kwargs["entry"], enter.call_args.kwargs["monthly"]))

    def test_reason_for_not_getting_in_is_said_in_words_that_fit(self):
        from src.kibo.camera_agent import ChildInputError
        from src.kibo.game_launcher import LaunchPaused
        for error, said in ((LaunchPaused("需要手动登录"), "需要手动登录。请到后台桌面里弄好，再试一次。"),
                            (LaunchPaused("请手动把游戏开到大世界后再开始跑图"), "请手动把游戏开到大世界后再试一次。"),
                            (LaunchPaused("启动助手连接已中断，请检查子会话"), "启动助手连接已中断，请检查后台桌面。"),
                            (LaunchPaused("游戏像是还在放剧情。请看完这段剧情，再点继续。"), "游戏像是还在放剧情。请看完这段剧情，再试一次。"),
                            (ChildInputError("请重试"), "请重试。")):
            errand = self.opening(Mock(side_effect=error))
            self.assertEqual((False, said), (errand.report.ok, errand.report.text))

    def test_the_blank_on_the_page_after_a_first_catch_can_still_be_clicked(self):
        """「一键放生」是不许碰的按钮，认不出的画面上有它就一下都不按。可抓完奇波要点左边的空白关掉那一页，这一下得点得出去。"""
        rows = (("该奇波图鉴已解锁", .071, .251), ("一键放生", .344, .862), ("选择小屋", .502, .862), ("查看详情", .662, .862), ("点击空白区域关闭", .498, .929))
        page = [SimpleNamespace(name=text, x=x * 800 - 20, y=y * 400 - 5, width=40, height=10) for text, x, y in rows]
        for more in ([], [SimpleNamespace(name="￥", x=490, y=236, width=10, height=10)]):
            self.task.click.reset_mock()
            self.task.cache, self.task.ocr.return_value = None, page + more
            self.errand(lambda hands: hands.spot(.12, .60, "介绍页的空白处"))
            self.task._do_errand()
            self.task.click.assert_called_once()
            self.assertEqual((96, 240), tuple(int(at) for at in self.task.click.call_args.args[:2]))

    # ---- 号被退出来（src/kibo/kicked.py） ----

    def test_signed_out_in_the_middle_nothing_more_is_pressed(self):
        """在别处登录了：框一出来就一下都不按。认的是哪一种、怎么说，和进游戏那条路一样；作业旁边的按钮叫「再试一次」。"""
        for lines, said in ((("重复登录",), "这个号在别的设备上登录了.*再试一次"), (("客户端行为检测异常", "断开连接"), "『客户端行为检测异常 断开连接』"),
                            (("玩家已下线",), "『玩家已下线』.*再试一次"), (("服务器维护中",), "服务器在维护.*再试一次")):
            for touch in (lambda hands: hands.key("m"), lambda hands: hands.spot(.5, .5), lambda hands: hands.pull((.1, .1), (.1, .5)), lambda hands: hands.look()):
                with nothing_held() as kicked:
                    self.task.cache, self.task.ocr.return_value = None, sent_out(*lines)
                    errand = self.errand(touch)
                    with self.subTest(lines):
                        self.task._do_errand()
                        self.assertFalse(errand.report.ok)
                        self.assertRegex(errand.report.text, said)
                        self.assertNotIn("再点一次开始", errand.report.text)
                        self.assertEqual("服务器维护中" not in lines, kicked.held() is not None)
        for press in (self.task.send_key, self.task.click):
            press.assert_not_called()

    def test_errand_that_stopped_for_another_reason_is_looked_at_once_more(self):
        """只截图、不看整屏的作业，只会说「没认出来」。再看一眼，说出真正的缘故；手里那张图没有更新的，就看手里那张。"""
        from src.kibo.channel import work

        def fails(hands):
            hands.picture()
            raise work.Halted("一项都没认出来。")
        for still in (False, True):
            frames = iter([self.task.next_frame()] + [None] * 9)
            self.task.executor.next_frame = lambda time_out=0: next(frames) if still else self.task.next_frame()
            for words, said in ((sent_out("重复登录"), "在别的设备上登录了"), ([box("编队"), box("骑乘"), box("动作表情")], "一项都没认出来。")):
                with nothing_held(), self.subTest(still=still, said=said), \
                        patch("ok.og.device_manager", SimpleNamespace(hwnd_window=SimpleNamespace(exists=True)), create=True):
                    self.task.cache, self.task.ocr.return_value = None, words
                    frames = iter([self.task.next_frame()] + [None] * 9)
                    errand = self.errand(fails)
                    self.task._do_errand()
                    self.assertIn(said, errand.report.text)

    def test_only_what_he_asks_for_himself_counts_as_starting_again(self):
        """用户点「看一遍」算他又点了开始；软件自己、外面的 AI 交代的不收，拦着的照样拦着。没收下的也不算。"""
        from src.kibo.channel import work
        self.kinds["x"] = work.Kind("试一试", lambda hands: None, 1)
        with nothing_held() as kicked:
            kicked.stop(kicked.Out(kicked.KICKED))
            self.assertEqual("held", self.task.offer_errand("x"))
            self.assertIsNone(self.task.errand)
            self.task.config["我已了解键鼠模拟的封号风险"] = False
            self.assertEqual("risk", self.task.run_errand("x"))
            self.assertIsNotNone(kicked.held())
            self.task.config["我已了解键鼠模拟的封号风险"] = True
            self.assertEqual("", self.task.run_errand("x"))
            self.assertIsNone(kicked.held())
            self.task._do_errand()
            self.assertEqual("held", self.task.offer_errand("x"), "这一件做完了，没进到游戏里：接着拦")
            self.task.run_errand("x")
            self.task.disable()
            self.assertEqual("held", self.task.offer_errand("x"), "还没轮到就叫停的，也一样")
            self.task.enabled = True
            kicked.go_on()
            kicked.entered()
            self.assertEqual("", self.task.offer_errand("x"))               # 没拦着，谁交代的都收

    def test_the_box_left_from_last_time_is_handed_to_the_way_in(self):
        """他听过了又点一次：框还挂着，这时不能一看见就又停下，要交给进游戏那条路去关。用自己的桌面玩的，软件不替他关，告诉他自己关。"""
        from src.kibo.channel import work
        self.task.ocr.return_value = sent_out("重复登录")
        for own in (False, True):
            with nothing_held() as kicked:
                kicked.stop(kicked.Out(kicked.KICKED))
                seen = []
                errand = self.errand(lambda hands: seen.append(work.outside(hands.look())))
                self.task._ai_child = None if own else Mock()
                self.task._do_errand()
                self.task._ai_child = None
                self.assertEqual([] if own else [True], seen)
                if own:
                    self.assertIn("请点它右上角的 ×，自己进到大世界，再试一次。", errand.report.text)

    def test_a_new_box_after_he_is_back_in_the_world(self):
        """他自己关掉框、进了大世界，才点的「看一遍」。这以后再弹的是那边又登回来了：要停、要重新拦着，不能当成上次留下的去关掉再登。"""
        import src.kibo.map_service  # noqa: F401  把 bsm 加进搜索路径

        def run(hands):
            hands.look()
            self.task.cache, self.task.ocr.return_value = None, sent_out("重复登录")
            hands.look()
        with nothing_held() as kicked, patch("bsm.calibrate.detect_minimap", return_value=object()):
            kicked.stop(kicked.Out(kicked.KICKED))
            self.task._ai_child, self.task.ocr.return_value = Mock(), IN_WORLD
            errand = self.errand(run)
            self.task._do_errand()
            self.task._ai_child = None
            self.assertIn("在别的设备上登录了", errand.report.text)
            self.assertIsNotNone(kicked.held())

    def test_a_new_box_after_another_page(self):
        """作业从背包、标题页开始的，整件事没见过大世界。那一页认出来了，上次那个框就是没了：再弹的要停、要拦，不能又当成上次留下的。"""
        from tests.test_pages import look, real
        for name, page in (("背包", real("背包")), ("标题页", look(("适龄提示", .05, .9), ("开始旅程", .5, .82)))):
            words = [SimpleNamespace(name=word.text, x=word.x * 800 - 20, y=word.y * 400 - 5, width=40, height=10) for word in page.words]

            def run(hands):
                hands.look()
                self.assertEqual((False, name == "背包"), (kicked.waiting(kicked.Out(kicked.KICKED)), kicked.pending() is None))
                self.task.cache, self.task.ocr.return_value = None, sent_out("重复登录")
                hands.look()
            with nothing_held() as kicked, self.subTest(name):
                kicked.stop(kicked.Out(kicked.KICKED))
                self.task._ai_child, self.task.cache, self.task.ocr.return_value = Mock(), None, words
                errand = self.errand(run)
                self.task._do_errand()
                self.task._ai_child = None
                self.assertIn("在别的设备上登录了", errand.report.text)
                self.assertEqual(kicked.KICKED, kicked.held().kind)

    def test_told_to_close_the_box_himself_however_often_he_tries(self):
        """他听过、又点了一次，框还在、软件又不关或者关不掉的：请他自己点 ×。没做成以后还要再看一眼，看到的还是它，不能又换回头一次那句，不然点多少次都一样。"""
        from src.kibo import game_launcher as launch
        look, go_in = lambda hands: hands.look(), lambda hands: hands.open()
        for name, lines, run, said, told in (
                ("说不清的", ("玩家已下线",), look, "", "请到后台桌面里点它右上角的 ×，自己进到大世界，再试一次。"),
                ("被查的", ("客户端作弊",), look, "", "请到后台桌面里点它右上角的 ×，自己进到大世界，再试一次。"),
                ("关着自动进入的", ("重复登录",), go_in, "", "请到后台桌面里点它右上角的 ×，自己进到大世界，再试一次。"),
                ("× 点了没反应的", ("重复登录",), go_in, launch.STILL_THERE, "软件没能关掉。请到后台桌面里点它右上角的 ×，再试一次。")):
            with nothing_held() as kicked, self.subTest(name):
                def way_in(*_, **__):
                    raise launch._sent_out(out, said=said)
                self.task.ocr.return_value, self.task.cache = sent_out(*lines), None
                self.assertNotIn("右上角", self.opening(way_in, run=look).report.text, "头一次先说缘故")
                out = kicked.held()
                for _ in range(2):
                    self.task.cache = None
                    self.assertIn(told, self.opening(way_in, run=run).report.text)
                    self.assertEqual(out, kicked.held())

    def test_the_picture_from_before_going_in_is_not_looked_at_again(self):
        """旧框关掉、又往里走了，停在别的上面（要更新、又碰上维护）。画面一动不动、没有新图时，不能拿进去之前那张旧框当现在的，把刚说对的缘故又换回「被顶」。"""
        from src.kibo import game_launcher as launch
        for name, stop, told in (("要更新", lambda: launch.UpdateRequired(), "资源更新"), ("又碰上维护", lambda: launch._sent_out(kicked.Out(kicked.UPKEEP)), "在维护"),
                                 ("别的小框", lambda: launch.LaunchPaused("需要人工确认弹窗"), "需要人工确认弹窗")):
            with nothing_held() as kicked, self.subTest(name):
                kicked.stop(kicked.Out(kicked.KICKED))
                fresh = [np.zeros((400, 800, 3), np.uint8)]
                self.task.executor.next_frame = lambda time_out=0: fresh.pop() if fresh else None

                def way_in(*_, **__):
                    kicked.settled()                                        # 旧框是它关掉的
                    raise stop()
                self.task.ocr.return_value, self.task.cache = sent_out("重复登录"), None
                with patch("ok.og.device_manager", SimpleNamespace(hwnd_window=SimpleNamespace(exists=True)), create=True):
                    report = self.opening(way_in, run=lambda hands: hands.look() and hands.open()).report
                self.assertIn(told, report.text)
                self.assertEqual(kicked.UPKEEP if name == "又碰上维护" else kicked.KICKED, kicked.held().kind)

    def test_commands_from_outside_do_not_close_the_old_box(self):
        """留在画面上的框归软件自己的作业去关。外面的 AI 发来的原始点击照样拦：它会接着去点「开始旅程」。"""
        from src.kibo.channel import work
        with nothing_held() as kicked:
            kicked.stop(kicked.Out(kicked.KICKED))
            kicked.go_on()
            self.task._ai_child, self.task.ocr.return_value = Mock(), sent_out("重复登录")
            with self.assertRaises(work.SignedOut):
                self.task._execute("click", dict(x=.74, y=.39), 1)
            self.assertIsNotNone(kicked.held())
            self.task._ai_child = None

    def test_opened_by_hand_after_he_was_told(self):
        """他听过缘故、亲手打开通道：先把人带回大世界（那个框由它去关），再收外面的命令。没有这回事的、用自己桌面玩的，照旧直接收。"""
        from src.kibo.channel import work
        t, did = self.task, []
        self.kinds["world"] = work.Kind("回到大世界", lambda hands: did.append("回大世界") or work.Report(True, "到了。"), 1)
        t.ai_open, t.ai_close, t.ai_serve = Mock(), Mock(), Mock(side_effect=lambda: did.append("收命令") or "stop")
        for told, back, on in ((False, True, True), (True, True, True), (True, False, True), (True, True, False)):
            with nothing_held() as kicked, patch("src.kibo.map_service.uses_child_session", return_value=back), \
                    patch("src.kibo.camera_agent.ChildInputClient", return_value=Mock(lost=False)), self.subTest(told=told, back=back, on=on):
                still = [on]
                if told:
                    kicked.stop(kicked.Out(kicked.KICKED))
                    kicked.go_on(lambda: still[0])
                did.clear()
                t.errand, t._ai_last = None, time.monotonic()
                self.assertEqual("" if on else "held", t.offer_errand("world") if not on else "")
                t.run()
                self.assertEqual((["回大世界"] * (told and back) + ["收命令"]) * on, did, "他点了开始又点了停止的，通道自己打开也不许动")
                still[0] = False
                self.assertEqual(told and back, kicked.held() is not None, "用自己桌面玩的，软件不替他登，打开了就算数")

    def test_half_a_reason_is_read_again(self):
        """框正淡出来的那一眼，缘故只认得一半：当场停手，再看一眼把缘故说对，不然他听到的是账号有问题。"""
        with nothing_held() as kicked:
            first = [sent_out("重复登")]
            self.task.ocr.side_effect = lambda **_: first.pop() if first else sent_out("重复登录")
            errand = self.errand(lambda hands: hands.key("m"))
            self.task._do_errand()
            self.task.ocr.side_effect = None
            self.assertIn("在别的设备上登录了", errand.report.text)
            self.assertEqual(kicked.KICKED, kicked.held().kind)
            self.task.send_key.assert_not_called()

    def test_the_reason_from_the_way_in_is_not_added_to(self):
        from src.kibo.game_launcher import SignedOut
        with nothing_held() as kicked:
            errand = self.opening(Mock(side_effect=SignedOut(kicked.stop(kicked.Out(kicked.KICKED)))))
            self.assertEqual("这个号在别的设备上登录了，软件已经停下，不会自己登回去，免得把那边挤下线。要接着用，先在那边退出，再试一次。", errand.report.text)

    def test_the_way_in_is_told_when_it_comes_from_the_middle_of_things(self):
        """已经在大世界里做着事，忽然到了标题页：和刚开始时停在标题页不一样，不能自己点进去。"""
        enter = Mock()
        self.opening(enter)
        self.assertIs(False, enter.call_args.kwargs["midway"])
        self.opening(enter, run=lambda hands: hands.look() and hands.open(), circle=object())
        self.assertIs(False, enter.call_args.kwargs["midway"], "头像、小球也会当成小地图：要认准是大世界才算")
        self.task.cache, self.task.ocr.return_value = None, IN_WORLD
        self.opening(enter, run=lambda hands: hands.look() and hands.open(), circle=object())
        self.assertIs(True, enter.call_args.kwargs["midway"])
        self.opening(enter, run=lambda hands: hands.open() or hands.open())
        self.assertEqual([False, True], [one.kwargs["midway"] for one in enter.call_args_list[-2:]])

    def test_the_channel_closes_and_takes_no_more_commands(self):
        """外面的 AI 拿着原始的键鼠命令，也不许把那个框关掉、把号登回去。"""
        t = self.task
        t.ai_open, t.ai_close, t.ai_serve = Mock(), Mock(), Mock(side_effect=lambda: t._execute("click", dict(x=.74, y=.39), 1) and "click")
        t._ai_last, t.ocr.return_value = time.monotonic(), sent_out("重复登录")

        def serve():
            try:
                return t._execute("click", dict(x=.74, y=.39), 1) and "click"
            except Exception as error:
                said.append(str(error))
                return "click"
        said, t.ai_serve = [], Mock(side_effect=serve)
        with nothing_held() as kicked, patch("src.kibo.map_service.uses_child_session", return_value=False):
            t.run()
            self.assertEqual([kicked.why()], said)
            t.ai_serve.assert_called_once()
            t.ai_close.assert_called_once()
            t.click.assert_not_called()
            self.assertIn("在别的设备上登录了", t.log_info.call_args.args[0])
            t.run()                                                       # 又被自己打开了一回
            t.ai_serve.assert_called_once()

    def test_stop_while_the_game_is_opening_takes_effect_at_once(self):
        """等加载时一睡就是几秒，点了停止不能等它睡醒。"""
        def enter(task, manager, session, check, client, *, sleep, **_):
            check()
            stop()
            sleep(60.)
            raise AssertionError("停了还在往下做")
        for stop in (lambda: setattr(self.task, "enabled", False), lambda: setattr(self.task.errand, "halt", True)):
            self.task.enabled, began = True, time.monotonic()
            errand = self.opening(enter)
            self.assertLess(time.monotonic() - began, 5.)
            self.assertFalse(errand.report.ok)
            self.assertIn("停", errand.report.text)

    def test_own_desktop_is_never_opened_for_the_user(self):
        enter = Mock()
        errand = self.opening(enter, own_desktop=True)
        self.assertFalse(errand.report.ok)
        self.assertIn("自己", errand.report.text)
        enter.assert_not_called()

    def test_a_yes_that_was_missed_is_looked_for_next_to_the_no(self):
        """2026-12-23 实机：「是否要进入家园」的框上读得到「取消」，旁边的「确认」连着三次都漏掉，作业停在那儿不敢点。"""
        self.task.next_frame = self.task.executor.next_frame = Mock(return_value=np.zeros((1080, 1920, 3), np.uint8))
        word = lambda name, x: SimpleNamespace(name=name, x=x, y=640, width=50, height=26)
        for seen, asked in (([word("取消", 930)], 1), ([word("取消", 930), word("确认", 1234)], 0), ([word("骑乘", 930)], 0)):
            looks, parts = [], []

            def closer(part):
                parts.append(part.shape[:2])
                return [SimpleNamespace(name="确认", x=457, y=48, width=84, height=44)]

            def run(hands):
                hands.boxes = closer
                looks.append(hands.look())
            self.errand(run)
            with self.subTest(seen=[b.name for b in seen]), patch.object(type(self.task), "_boxes", return_value=seen):
                self.task._do_errand()
                self.assertEqual(asked, len(parts))
                yes = [w for w in looks[0].words if w.text == "确认"]
                self.assertEqual(1 if asked or len(seen) > 1 else 0, len(yes))
                if yes:
                    self.assertAlmostEqual(1259 / 1920, yes[0].x, delta=.005)
                    self.assertAlmostEqual(653 / 1080, yes[0].y, delta=.01)

    def test_a_missed_takeoff_hint_is_looked_for_above_the_dismount_one(self):
        """2026-12-23 实机：骑着龙站在地上，旁边飘着「60m」的标记，整屏识字老漏掉「起飞」，软件当成坐骑还在出场，等了半分钟说看不清。"""
        from src.kibo.channel import work
        self.task.next_frame = self.task.executor.next_frame = Mock(return_value=np.zeros((1080, 1920, 3), np.uint8))
        word = lambda name, y, x=1745: SimpleNamespace(name=name, x=x, y=y, width=76, height=22)
        off, wheel = word("退出骑乘", 640), word("开启骑乘轮盘长按", 677, 1667)
        for name, seen, asked, where in (("漏了起飞", [word("双击", 606), off, wheel], 1, "地面"), ("读全了", [word("起飞双击", 606, 1690), off, wheel], 0, "地面"),
                                         ("在天上", [word("提升高度", 566), word("降低高度", 603), off, wheel], 0, "空中"), ("步行", [word("骑乘", 640), wheel], 0, "步行")):
            looks, parts = [], []

            def closer(part):
                parts.append(part.shape[:2])
                return [SimpleNamespace(name="起飞双击", x=50, y=110, width=170, height=44)]

            def run(hands):
                hands.boxes = closer
                looks.append(hands.look())
            self.errand(run)
            with self.subTest(name), patch.object(type(self.task), "_boxes", return_value=seen), \
                    patch("bsm.mount.detect_mount_state", return_value=SimpleNamespace(mounted=name != "步行")):
                self.task._do_errand()
                self.assertEqual((asked, where), (len(parts), work.riding(looks[0])))

    def test_look_tells_a_closed_game_from_a_still_picture(self):
        """画面不动时截图接口也不给新的，那不是没开；后台桌面的助手一时没回话也不是。自己桌面上的窗口，框架记的是系统回的 1 和 0。"""
        self.task.next_frame = self.task.executor.next_frame = Mock(return_value=None)

        def back(**info):
            return SimpleNamespace(is_child_session=True, exists=bool(info.get("exists")), info=lambda: info)
        for window, closed in ((SimpleNamespace(exists=True), False), (SimpleNamespace(exists=False), True), (None, False),
                               (SimpleNamespace(exists=1), False), (SimpleNamespace(exists=0), True), (SimpleNamespace(exists=None), False),
                               (back(exists=True), False), (back(exists=False), True), (back(), False)):
            looks = []
            self.errand(lambda hands: looks.append(hands.look()))
            with self.subTest(window=window), patch("ok.og.device_manager", SimpleNamespace(hwnd_window=window), create=True):
                self.task._do_errand()
                self.assertEqual([""] if closed else [None], [look and look.window for look in looks])

    def test_channel_opened_by_hand_without_a_game_brings_it_in_first(self):
        t = self.task
        t.world_first()
        self.assertEqual(("world", None), (t.errand.name, t.errand.report))
        waiting = t.errand
        t.world_first()
        self.assertIs(waiting, t.errand)                                  # 已经交代了的不换
        t.ai_open, t.ai_serve, t.ai_close = Mock(), Mock(return_value="stop"), Mock()
        done = Mock(return_value=SimpleNamespace(ok=True, text="做完了。"))
        t._ai_last = time.monotonic()
        with patch("src.kibo.map_service.uses_child_session", return_value=False), patch("src.kibo.channel.work.begin", done):
            t.run()
        self.assertEqual("world", done.call_args.args[0])
        t.ai_open.assert_called_once()                                    # 做完接着收外面的命令
        t.ai_serve.assert_called_once()

    def test_giving_way_before_it_began_still_leaves_an_answer(self):
        self.task.enabled = False
        errand = self.errand(Mock(side_effect=AssertionError("让出了就不该开始")))
        self.task.enabled = True
        self.task.executor.onetime_tasks.append(SimpleNamespace(enabled=True))
        with patch("src.kibo.map_service.uses_child_session", return_value=False):
            self.task.run()
        self.assertFalse(errand.report.ok)


class Helper:
    """假的后台输入助手：记下收到过什么、什么时候。"""

    def __init__(self, buttons=True):
        self.buttons, self.sent, self.fails, self.why = buttons, [], (), "和子会话输入助手的连接断开了"

    def call(self, cmd, **more):
        from src.kibo.camera_agent import ChildInputError
        self.sent.append((time.perf_counter(), cmd, *(more.get(name) for name in ("key", "dx") if name in more)))
        if cmd in self.fails:
            raise ChildInputError(self.why)
        return {"ok": True, **({"mouse_buttons_v1": True} if self.buttons else {})} if cmd == "ping" else {"ok": True}

    def rows(self, skip=("ping",)):
        return [row[1:] for row in self.sent if row[1] not in skip]

    @property
    def down(self):
        """现在还按着哪些键。"""
        held = set()
        for _, cmd, *rest in self.sent:
            held = set() if cmd == "release_all" else held | {rest[0]} if cmd == "key_down" else held - {rest[0]} if cmd == "key_up" else held
        return held


class QuickBench(FakeTask):
    """战斗用的快手：真线程、真的看画面，只有画面和助手是假的。"""
    errand = ErrandTest.errand

    def setUp(self):
        super().setUp()
        from tests.test_battle_hud import Screen
        t = self.task
        t.start, t.info_set, t._game_lang = Mock(), Mock(), "zh-CN"
        t.executor = SimpleNamespace(onetime_tasks=[t], exclusive_owner=None)
        self.kinds = self.enterContext(patch.dict("src.kibo.channel.work.KINDS"))
        self.enterContext(patch("src.kibo.channel.work.SHOTS", self.directory / "shots"))
        self.Quick = Task.run_errand.__globals__["_Quick"]
        self.enterContext(patch.object(self.Quick, "PAID_EVERY", .05))
        self.enterContext(patch.object(self.Quick, "DOUBT", .15))
        self.battle, self.page = Screen(3).menu().team().skills().img, Screen(back=60).word("BUY", 960, 540, 2.).img
        self.shown = self.battle
        self.helper = self.task._ai_child = Helper()

        def frame(busy_wait=0):
            time.sleep(.01)
            return self.shown
        self.task.executor.method = SimpleNamespace(get_frame=frame)
        self.task.executor.get_task_by_class_name = lambda name: None
        self.task.ocr = Mock(return_value=[box("编队"), box("骑乘"), box("动作表情")])

    def quick(self, run, **more):
        """在作业里打开快手，run(快手) 做完就关。返回这件作业的结果。"""
        from src.kibo.channel import work

        def errand(hands):
            with hands.quick(**more) as port:
                self.port = port
                self.until(lambda: port.shot(-1., .5) is not None)
                run(port)
            return work.Report(True, "做完了。")
        self.errand(errand)
        self.task._do_errand()
        self.assertEqual(set(), self.helper.down, "怎么结束都要松开")
        return self.task.errand.report

    def until(self, good, seconds=2.):
        until = time.perf_counter() + seconds
        while not good():
            self.assertLess(time.perf_counter(), until, "等太久了")
            time.sleep(.005)


class QuickHandTest(QuickBench):
    """后台桌面：键鼠从输入助手出去。"""

    def test_keys_go_out_only_by_the_names_it_knows(self):
        def run(port):
            for name in ("skill", "dodge", "swap2", "forward"):
                self.assertTrue(port.down(name))
                port.up(name)
            for name in ("m", "f3", "esc", "e", "shop"):
                with self.assertRaises(ValueError):
                    port.down(name)
        self.assertTrue(self.quick(run).ok)
        self.assertEqual([("key_down", "e"), ("key_up", "e"), ("key_down", "shift"), ("key_up", "shift"), ("key_down", "2"), ("key_up", "2"),
                          ("key_down", "w"), ("key_up", "w")], self.helper.rows()[:8])

    def test_keys_the_player_changed(self):
        self.quick(lambda port: port.down("counter"), keys={"counter": "x"})
        self.assertIn(("key_down", "x"), self.helper.rows())
        self.helper.sent.clear()
        with patch("logging.Logger.exception"):
            report = self.quick(lambda port: port.down("skill"), keys={"skill": "F3"})
        self.assertFalse(report.ok)
        for twice in ({"counter": "e"}, {"heavy_attack": "x", "counter": "e"}, {"attack": "mouse_right"}, {"heavy_attack": "e"}):
            with self.subTest(twice), patch("logging.Logger.exception"):
                self.assertFalse(self.quick(lambda port: port.down("skill"), keys=twice).ok, "两个动作同一个键，按出去的不知道是哪个")
        self.assertEqual([], [row for row in self.helper.rows() if row[0] == "key_down"])

    def test_mouse_buttons(self):
        def run(port):
            for name in ("attack", "counter", "target"):
                self.assertTrue(port.down(name))
                port.up(name)
        self.quick(run)
        self.assertEqual(["mouse_left", "mouse_right", "mouse_middle"], [row[1] for row in self.helper.rows() if row[0] == "key_down"])

    def test_an_older_helper_is_turned_down(self):
        """旧的输入助手不会按鼠标键。普攻都按不出来，就别开打。"""
        self.helper.buttons = False
        report = self.quick(Mock(side_effect=AssertionError("旧助手不该开打")))
        self.assertFalse(report.ok)
        self.assertIn("重新打开", report.text)

    def test_a_press_the_helper_refuses_is_not_a_press(self):
        """指针不在画面里、前台不是游戏时助手回 error，没有按：不能当成按下去了，停手，把它的话告诉用户。"""
        self.helper.fails, self.helper.why = ("key_down",), "鼠标不在游戏画面里，没有按"

        def run(port):
            self.assertFalse(port.down("attack"))
            self.assertIn("鼠标不在游戏画面里", port.stopped())
            self.helper.fails = ()
            self.assertFalse(port.down("attack"), "不再试第二下")
        with patch("logging.Logger.warning"):
            self.quick(run)
        self.assertEqual([("key_down", "mouse_left"), ("release_all",)], self.helper.rows()[:2])

    def test_without_the_helper_it_never_starts(self):
        """该走后台、助手没连上：绝不能退到他自己的桌面上按。问不出来该走哪边的，也一样。"""
        self.task._ai_child = None
        for asked in (dict(return_value=True), dict(side_effect=RuntimeError("问不出来"))):
            with self.subTest(asked), patch("src.kibo.map_service.uses_child_session", **asked), patch.dict(self.Quick.__init__.__globals__, OwnInput=Mock(side_effect=AssertionError("不许造"))):
                report = self.quick(Mock(side_effect=AssertionError("没有助手不该开打")))
                self.assertFalse(report.ok)
                self.assertIn("后台桌面", report.text)

    def test_only_on_the_mainland_client(self):
        for lang in (None, "ja", "zh-TW"):
            self.task._game_lang = lang
            with self.subTest(lang=lang):
                self.assertFalse(self.quick(Mock(side_effect=AssertionError("外服不该开打"))).ok)

    def test_the_game_file_is_heard_as_well(self):
        """他选了国服，开着的游戏文件却像外服的，不确凿也一样：快手不走 _execute，自己也要问。国服的文件照打。"""
        from src.kibo.servers import Proof
        for proof in (Proof("zh-TW", "", True), Proof("zh-TW", "", False), Proof("ja", "", True)):
            self.task._server_proof = proof
            with self.subTest(proof=proof):
                self.assertFalse(self.quick(Mock(side_effect=AssertionError("外服不该开打"))).ok)
        self.task._server_proof = Proof("zh-CN", "", False)
        self.assertTrue(self.quick(lambda port: self.assertTrue(port.down("forward"))).ok)

    def test_a_page_closes_the_gate_by_itself(self):
        """菜单、付费页上没有队伍栏和技能栏：不用认字，自然一个键都发不出去。"""
        def run(port):
            self.assertTrue(port.down("forward"))
            self.shown = self.page
            self.until(lambda: not port.shot(-1., .1).ui)
            before = len(self.helper.sent)                  # 页面的画面一到手就不许发，不等上一张过期
            for name in ("attack", "skill", "forward"):
                self.assertFalse(port.down(name))
            port.turn(30)
            self.assertEqual([], [row for row in self.helper.sent[before:] if row[1] != "ping"])
        self.quick(run)
        self.assertEqual([], [row for row in self.helper.rows() if row[0] == "move_relative"])

    def test_a_picture_that_stopped_coming_closes_it_too(self):
        def run(port):
            self.assertTrue(port.down("skill"))
            self.task.executor.method.get_frame = lambda busy_wait=0: time.sleep(.01)
            time.sleep(port.FRESH + .1)
            self.assertFalse(port.down("skill"))
        self.quick(run)

    def test_paid_words_let_go_at_once(self):
        """看着像战斗，字却是付费的：另一条线程认出来就松手，以后什么都不发。"""
        def run(port):
            self.assertTrue(port.down("forward"))
            self.task.ocr.return_value = [box("确认购买")]
            self.until(port.stopped)
            self.assertIn("购买", port.stopped())
            self.assertEqual(set(), self.helper.down)
            self.assertFalse(port.down("attack"))
        self.quick(run)

    def test_words_nobody_can_read_or_another_client_stop_it_too(self):
        """认字坏了，就不知道有没有付费画面：停手，不能当没事。外服的付费画面认不准，也一样。"""
        def broken():
            self.task.ocr.side_effect = RuntimeError("认字坏了")

        def abroad():
            self.task._game_lang = "ja"

        def another():
            self.task._server_proof = SimpleNamespace(lang="zh-TW")
        for change in (broken, abroad, another):
            def run(port):
                self.assertTrue(port.down("forward"))
                change()
                self.until(port.stopped)
                self.until(lambda: not self.helper.down)
                self.assertFalse(port.down("attack"))
            self.task.ocr.side_effect, self.task._game_lang = None, "zh-CN"
            with self.subTest(change=change), patch("logging.Logger.warning"):
                self.quick(run)

    def test_signed_out_during_a_fight(self):
        """打着打着被顶：当场松手，整件到此为止，说的是缘故，不是「看不到战斗画面」。"""
        def run(port):
            self.assertTrue(port.down("forward"))
            self.task.ocr = Mock(return_value=sent_out("重复登录", size=(1920, 1080)))
            self.until(lambda: port.stopped())
            self.assertEqual(set(), self.helper.down)
            self.assertFalse(port.down("skill"))
            port.shot(-1., .1)
            self.fail("该到此为止了")
        with nothing_held() as kicked:
            report = self.quick(run)
            self.assertIn("在别的设备上登录了", report.text)
            self.assertIsNotNone(kicked.held())

    def test_signed_out_while_waiting_for_a_new_picture(self):
        """框一动不动，没有新的一张。等着的时候才认出来的也算：漏过去的话，会说成「你按了暂停」那一类等人的停。"""
        from src.kibo.channel.work import SignedOut

        def run(port):
            def soon():
                time.sleep(.1)
                port.out = SignedOut("某一句")
            threading.Thread(target=soon).start()
            with self.assertRaises(SignedOut):
                port.shot(time.perf_counter() + 99, .4)
            port.out = None
        self.quick(run)

    def test_a_doubtful_look_only_pauses_it(self):
        """左边任务写着「购买」，特效又盖住小地图，那一眼会认不准：先松手，再看清楚了就接着打，别把整场停了。"""
        def run(port):
            self.assertTrue(port.down("forward"))
            self.task.ocr.return_value = [box("购买药剂并交给他")]
            self.until(lambda: port.wary)
            self.assertEqual((set(), False), (self.helper.down, port.down("attack")))
            self.task.ocr.return_value = [box("编队")]
            self.until(lambda: not port.wary)
            self.assertEqual("", port.stopped())
            self.assertTrue(port.down("forward"))
            self.assertEqual({"w"}, self.helper.down, "松过了，再叫一次就重新按下")
            before = len(self.helper.rows())
            self.assertTrue(port.down("forward"))
            self.assertEqual(before, len(self.helper.rows()), "已经按着的不重复发")
        with patch.object(self.Quick, "DOUBT", 5.):
            self.quick(run)

    def test_slow_reading_still_gets_a_second_look(self):
        """认一遍整屏的字慢的时候要一两秒，比「再看多久」还长：也得真的再看一眼新的，不能一眼看花就停。"""
        said = [[box("购买药剂并交给他")], [box("编队")]]

        def slowly(frame=None):
            time.sleep(.12)
            return said.pop(0) if len(said) > 1 else said[0]

        def run(port):
            self.until(lambda: len(said) == 1)
            time.sleep(.3)
            self.assertEqual("", port.stopped())
        self.task.ocr.side_effect = slowly
        with patch.object(self.Quick, "DOUBT", .1):
            self.quick(run)

    def test_the_quest_list_is_not_a_price(self):
        """左边任务写着「进行1次元素微粒转化」，让自己的奇波挡住半截认成了「2元」：战斗界面还在，不算付费画面。别处的照样停。"""
        h, w = self.shown.shape[:2]
        for x, y, stops in ((.1, .33, False), (.5, .5, True)):
            def run(port):
                text = box("2元")
                text.x, text.y, text.width, text.height = x * w, y * h, 10, 10
                self.task.ocr.return_value = [text]
                time.sleep(.5)
                self.assertEqual(stops, bool(port.stopped()))
            with self.subTest(x=x), patch.object(self.Quick, "DOUBT", .1), patch.object(self.task, "_known", lambda *_: False, create=True):
                self.quick(run)

    def test_paid_words_on_a_page_do_not_get_a_second_look(self):
        def run(port):
            self.shown, self.task.ocr.return_value = self.page, [box("确认购买")]
            self.until(port.stopped, 1.)
            self.assertIn("购买", port.stopped())
        with patch.object(self.Quick, "DOUBT", 5.):
            self.quick(run)

    def test_the_flying_letters_after_a_catch(self):
        """抓到以后飞过去的花体字「STARLINK」会认成孤零零一个「￥」：放完就没了，不算付费画面（12-31 实机，抓到了却停手说没看清）。
        一直在的、后面有数字的，照样停；看着的时候一下都不按。"""
        for words, lasts, stops in (("￥", .4, False), ("￥", 9., True), ("￥6", .4, True)):
            def run(port):
                self.task.ocr.return_value = [box(words)]
                self.until(lambda: port.wary or port.stopped())
                self.assertFalse(port.down("attack"))
                time.sleep(lasts if lasts < 1. else 0.)
                if lasts < 1.:
                    self.task.ocr.return_value = [box("编队")]
                time.sleep(1.1)
                self.assertEqual(stops, bool(port.stopped()))
            with self.subTest(words=words, lasts=lasts), patch.object(self.Quick, "DOUBT", .05), patch.object(self.Quick, "FAINT", .9), patch.object(self.task, "_known", lambda *_: False, create=True):
                self.quick(run, tilt=True)

    def test_not_a_single_word_is_not_safe_either(self):
        """战斗画面上一直有字。一个都认不出来，是认字坏了，不是没有付费画面。"""
        def run(port):
            self.task.ocr.return_value = []
            self.until(port.stopped)
            self.assertIn("一个字都认不出来", port.stopped())
        self.quick(run)
        self.task.ocr.return_value = []
        self.shown = np.full_like(self.battle, 250)         # 闪白、过场里本来就没有字
        self.assertTrue(self.quick(lambda port: (time.sleep(.4), self.assertEqual("", port.stopped()))).ok)

    def test_another_window_in_front_stops_it(self):
        """截图是按窗口抓的，游戏被盖住也照样有画面，按键却打给了前面那个窗口。"""
        front = self.task.hwnd.info
        front.return_value = {"foreground": False}
        report = self.quick(Mock(side_effect=AssertionError("游戏不在前面不该开打")))
        self.assertIn("最前面", report.text)
        front.return_value = {"foreground": True}

        def run(port):
            self.assertTrue(port.down("forward"))
            front.return_value = {}                          # 助手一时没回话不算
            time.sleep(.1)
            self.assertEqual("", port.stopped())
            front.return_value = {"foreground": False}
            self.until(port.stopped)
            self.assertEqual(set(), self.helper.down)
        with patch.object(self.Quick, "FRONT_EVERY", .02):
            self.quick(run)

    def test_a_stop_in_the_middle_of_a_press_still_lets_go(self):
        """另一条线程叫停的那一刻，主循环正发着「按下」：松键要排在它后面，不然这个键就一直按着了。"""
        def run(port):
            real, begun = self.helper.call, threading.Event()

            def slow(cmd, **more):
                if cmd == "key_down":
                    begun.set()
                    time.sleep(.1)
                return real(cmd, **more)
            self.helper.call = slow
            other = threading.Thread(target=lambda: (begun.wait(1.), port._stop("停")))
            other.start()
            port.down("forward")
            other.join()
            self.assertEqual(set(), self.helper.down)
        self.quick(run)

    def test_nothing_is_sent_once_it_is_over(self):
        """整屏的字要认一秒左右，认完时这一场可能早就结束了：不能再去松键，那会松掉下一件作业正按着的。"""
        def slowly(frame=None):
            time.sleep(.2)
            return [box("确认购买")]
        self.quick(lambda port: setattr(self.task.ocr, "side_effect", slowly) or time.sleep(.08))
        sent = len(self.helper.sent)
        time.sleep(.4)
        self.assertEqual(sent, len(self.helper.sent))

    def test_a_helper_that_is_gone_is_not_called_again_and_again(self):
        """助手没了，每连一次都要一两秒才报错。松键试过一次就够了：断开时它自己会全部松开。"""
        def run(port):
            self.helper.fails = ("key_down", "key_up", "release_all", "move_relative", "ping")
            self.helper.sent.clear()
            self.assertFalse(port.down("forward"))
            port.up("forward")
            port.release()
        with patch("logging.Logger.warning"):
            self.quick(run)
        self.assertEqual([("key_down", "w"), ("release_all",)], self.helper.rows())

    def test_quest_words_do_not_stop_a_fight(self):
        self.task._known = Mock(return_value=True)          # 认准了是大世界，左侧任务写着「购买」
        self.task.ocr.return_value = [box("购买药剂并交给他")]
        self.quick(lambda port: (time.sleep(.3), self.assertEqual("", port.stopped())))

    def test_every_kind_of_stop_lets_go_within_a_fifth_of_a_second(self):
        def halt():
            self.task.errand.halt = True

        def other():
            self.task.executor.onetime_tasks.append(SimpleNamespace(enabled=True))

        def paused():
            self.task.executor.blocked_by_pause = lambda: True

        def task_paused():                              # 任务页上的「暂停」只改任务自己的，执行器不知道
            self.task.paused = True

        def lost():
            self.helper.fails = ("key_down", "key_up", "move_relative", "ping")
        for stop in (halt, lambda: setattr(self.task, "enabled", False), other, paused, task_paused, lost):
            self.task.enabled, self.task.paused, self.task.executor.onetime_tasks, self.helper = True, False, [self.task], Helper()
            self.task._ai_child, self.task.executor.blocked_by_pause = self.helper, lambda: False
            asked = []

            def run(port):
                from src.kibo.battle import play
                timer = threading.Timer(.4, lambda: (asked.append(time.perf_counter()), stop()))
                timer.start()
                foe = Mock(side_effect=lambda *_: port._send("ping"))           # 断线要发点什么才知道
                one = play.Play(port, seed=1, lookout=Mock(glance=lambda frame, t: (foe(), play.NONE)[1], clear_for=lambda t: 9.))
                one._think = lambda *_: one._go("forward")
                self.ended = one.run()
                timer.join()
            with self.subTest(stop=stop), patch("logging.Logger.warning"):
                self.quick(run)
                self.assertEqual("halted", self.ended.why)
                self.assertTrue(self.ended.text.endswith("。"), self.ended.text)
                self.assertTrue(any(row[1:] == ("key_down", "w") for row in self.helper.sent))
                freed = max(t for t, cmd, *_ in self.helper.sent if cmd in ("key_up", "release_all"))
                self.assertLess(min(t for t, cmd, *_ in self.helper.sent if cmd in ("key_up", "release_all") and t >= asked[0]) - asked[0], .2)
                self.assertGreaterEqual(freed, asked[0])

    def test_a_pause_from_last_time_does_not_stop_the_next_one(self):
        """任务页的「暂停」记在任务自己身上，任务结束了也不清。下一次单独开起来做，不能一开打就说「你按了暂停」。"""
        self.enterContext(patch.object(type(self.task), "paused", property(lambda task: task._paused), create=True))
        self.task._paused, self.task.enabled = True, False
        self.task.start.side_effect = lambda: setattr(self.task, "enabled", True)
        self.assertTrue(self.quick(lambda port: self.assertEqual("", port.stopped())).ok)

    def test_holding_a_key_keeps_the_helper_awake(self):
        """助手两秒没消息就自己松键，走路时要一直打招呼。"""
        def run(port):
            port.down("forward")
            until = time.perf_counter() + 1.3
            while time.perf_counter() < until:
                port.stopped()
                time.sleep(.02)
        self.quick(run)
        self.assertGreaterEqual(sum(row[1] == "ping" for row in self.helper.sent), 3)

    def test_turning_uses_the_players_own_sensitivity(self):
        self.task.executor.get_task_by_class_name = lambda name: SimpleNamespace(config={"转向灵敏度(像素/度)": 10.})
        with patch.object(Task.run_errand.__globals__["camera_rate"], "load", return_value=None):       # 这台电脑上真量过的不算
            self.quick(lambda port: port.turn(-30))
        steps = [row[1] for row in self.helper.rows() if row[0] == "move_relative"]
        self.assertEqual(-300, sum(steps))
        self.assertLessEqual(max(map(abs, steps)), 25)              # 拆成小下推，每一下真转多少的出入才平均得掉

    def test_side_jobs_get_the_latest_picture_and_may_fail(self):
        got = []

        def run(port):
            port.aside(.02, lambda frame, t: got.append(t))
            port.aside(.02, Mock(side_effect=ValueError("出错了")))
            self.until(lambda: len(got) > 3)
            self.assertEqual("", port.stopped())
            self.assertEqual(sorted(set(got)), got, "同一张不看两遍")
        with patch("logging.Logger.log"):
            self.quick(run)

    def test_saying_what_it_does_is_cheap(self):
        """告诉用户正在做什么，不能顺便存一张大图：那要几十毫秒，会卡住循环。"""
        def run(port):
            port.say("正在打")
            self.assertEqual("正在打", self.task.errand.said)
        with patch("src.kibo.channel.work.Shots.add") as kept:
            self.quick(run)
        kept.assert_called_once()                           # 只有作业做完那一次


class OwnDeskTest(QuickBench):
    """游戏开在用户自己的桌面上：同一只快手，键鼠从软件自己的输入口出去。输入口是真的，Windows 是假的。"""

    def setUp(self):
        super().setUp()
        from tests.test_camera_agent import Windows, own_door
        t, self.os, self.made = self.task, Windows(), []
        t._ai_child, t.paused = None, False
        t.hwnd.hwnd = Windows.GAME
        t.hwnd.is_foreground.side_effect = lambda: self.os.front == Windows.GAME

        def door(hwnd, may):
            self.assertEqual(Windows.GAME, hwnd)
            self.made.append(own_door(self.os, may))
            return self.made[-1]
        self.enterContext(patch.dict(self.Quick.__init__.__globals__, OwnInput=door))
        self.desk = self.enterContext(patch("src.kibo.map_service.uses_child_session", return_value=False))
        self.higher = self.enterContext(patch("src.kibo.pc_look.higher", return_value=False))
        self.enterContext(patch("src.kibo.camera.move_mouse_relative", lambda dx, dy: self.os.sent.append(("view", dx, self.os.front))))

    def presses(self):
        return [row[0] for row in self.os.sent if row[0] == "view" or row[1]]

    def quick(self, run, **more):
        report = super().quick(run, **more)
        self.assertEqual(set(), self.os.down, "怎么结束都要松开")
        for own in self.made:
            if own.thread is not None:
                own.thread.join(1.)
                self.assertFalse(own.thread.is_alive(), "看守的那条线要收掉")
        return report

    def test_it_plays_on_his_own_desktop(self):
        def run(port):
            self.assertIsNone(self.task._ai_child, "名义上还是没有后台的助手：别处照它认是哪种桌面")
            for name in ("skill", "attack", "forward"):
                self.assertTrue(port.down(name))
                port.up(name)
            self.assertEqual(1., port.turn(10))
        self.assertTrue(self.quick(run).ok, self.task.errand.report.text)
        self.assertEqual([0x45, 1, 0x57], self.presses()[:3])
        self.assertIn("view", self.presses())

    def test_a_key_while_he_holds_alt(self):
        """他正按着 Alt 要切走，游戏还在最前面：这时候发 Esc 就是 Alt 加 Esc。不发，算切走过一回；松开了照发。后台桌面、别的任务不查。"""
        t = self.task
        t._took_over, t._aways, sent, held = True, 0, [], [True]
        with patch.object(t, "_input", side_effect=lambda op, a: sent.append(op)), patch.dict(t._execute.__func__.__globals__, his_keys=lambda: held[0]):
            with self.assertRaisesRegex(ValueError, "Alt"):
                t._execute("key", {"key": "esc"}, None)
            self.assertEqual(([], 1), (sent, t._aways))
            held[0] = False
            t._execute("key", {"key": "esc"}, None)
            self.assertEqual((["key"], 1), (sent, t._aways))
            held[0], t._took_over = True, False
            t._execute("key", {"key": "esc"}, None)
            self.assertEqual(["key"] * 2, sent)

    def test_never_made_when_it_must_not(self):
        """该走后台的、没勾风险的、身份不够的、没有窗口的：输入口都不造，说清为什么。"""
        t = self.task
        for change, back, said in ((lambda: setattr(self.desk, "return_value", True), lambda: setattr(self.desk, "return_value", False), "后台桌面"),
                                   (lambda: setattr(self.higher, "return_value", True), lambda: setattr(self.higher, "return_value", False), "管理员"),
                                   (lambda: setattr(t.hwnd, "hwnd", 0), lambda: setattr(t.hwnd, "hwnd", 7), "没有找到游戏窗口")):
            change()
            with self.subTest(said):
                report = self.quick(Mock(side_effect=AssertionError("不该开打")))
                self.assertFalse(report.ok)
                self.assertIn(said, report.text)
                self.assertEqual([], self.made)
            back()
        own_input = self.Quick.__init__.__globals__["own_input"]
        t.config["我已了解键鼠模拟的封号风险"] = False
        with self.assertRaisesRegex(Exception, "封号风险"):
            own_input(t)
        t.config["我已了解键鼠模拟的封号风险"] = True
        self.higher.side_effect = OSError("问不出来")
        own_input(t)
        self.assertEqual(1, len(self.made), "身份问不出来的放行")

    def test_he_switches_away_and_this_hand_is_done(self):
        """切走：当场松开，说切走，不动「说不准」「助手没了」。他回来，这只也不活过来。"""
        def run(port):
            self.assertTrue(port.down("forward"))
            self.os.front = 9
            self.until(lambda: not self.os.down, .3)
            self.assertEqual("你切到别的窗口去了，已经停手", port.stopped())
            self.assertTrue(port.away)
            before = len(self.presses())
            for _ in range(2):
                for name in ("attack", "skill"):
                    self.assertFalse(port.down(name))
                port.turn(20)
                self.os.front = 7                                # 他回来了
            self.assertEqual(before, len(self.presses()))
            self.assertEqual((False, False), (port.unsure, port.lost))
            self.assertEqual("你切到别的窗口去了，已经停手", port.stopped())
        self.quick(run)
        self.assertEqual([], [row for row in self.os.sent if (row[0] == "view" or row[1]) and row[2] != 7], "一下都没按进别的程序")

    def test_he_switches_away_at_the_very_press(self):
        def run(port):
            stopped = port.stopped
            port.stopped = lambda: (stopped(), setattr(self.os, "front", 9))[0]       # 问的时候还在，按的时候不在了
            self.assertFalse(port.down("attack"))
            del port.stopped
            self.assertEqual((True, False), (port.away, port.unsure))
            self.assertEqual([], self.presses())
        self.quick(run)

    def test_minimised_is_away_not_paused(self):
        """最小化、有一截出了屏幕，框架会把整个软件停掉：说切走，不说「你按了暂停」。"""
        ex = self.task.executor
        ex.paused, ex.blocked_by_pause = False, lambda: ex.paused

        def run(port):
            self.assertTrue(port.down("forward"))
            self.task._frame_paused, ex.paused = time.monotonic(), True
            self.assertIn("切到别的窗口", port.stopped())
            self.assertTrue(port.away)
        self.quick(run)
        self.task._frame_paused, ex.paused = None, False

        def run(port):
            ex.paused = True                                    # 这回是他自己在旧界面上按的
            self.assertIn("你按了暂停", port.stopped())
            self.assertFalse(port.away)
        self.quick(run)
        ex.paused = False

    def test_pause_stop_and_error_leave_nothing_down(self):
        """主循环卡着、谁也没来问：按了暂停、点了停止，看守的那条线自己松。"""
        ex = self.task.executor
        for name, stop in dict(pause=lambda: setattr(self.task, "paused", True), stop=lambda: setattr(self.task, "enabled", False),
                               all=lambda: setattr(ex, "paused", True), risk=lambda: self.task.config.update({"我已了解键鼠模拟的封号风险": False})).items():
            self.task.paused, self.task.enabled, ex.paused = False, True, False
            self.task.config["我已了解键鼠模拟的封号风险"] = True

            def run(port):
                self.assertTrue(port.down("forward"))
                stop()
                self.until(lambda: not self.os.down, .3)
            with self.subTest(name):
                self.quick(run)

        def run(port):
            self.task.paused, self.task.enabled = False, True
            port.down("forward")
            raise RuntimeError("半路出错")
        self.task.paused, self.task.enabled, self.task.config["我已了解键鼠模拟的封号风险"] = False, True, True
        with patch("logging.Logger.exception"):
            self.quick(run)

    def test_before_it_starts(self):
        """跑图按着的前进先松开。接管过的不去拽窗口，等他回来；他刚点的作业，切过去一次。"""
        t, start = self.task, Mock(side_effect=AssertionError("不该开打"))
        t._holding, t._hold_forward = True, Mock(side_effect=lambda on: setattr(t, "_holding", on))
        self.quick(lambda port: self.assertFalse(t._holding))
        t._hold_forward.assert_called_once_with(False)
        self.os.front, t._took_over = 9, True
        self.assertIn("切到别的窗口", self.quick(start).text)
        t.hwnd.bring_to_front.assert_not_called()
        t._took_over = False
        with patch("time.sleep"):
            self.assertIn("没有开打", self.quick(start).text)
        t.hwnd.bring_to_front.side_effect = lambda: setattr(self.os, "front", 7)
        self.assertTrue(self.quick(lambda port: self.assertTrue(port.down("skill"))).ok)

    def test_other_clients_and_no_picture_leave_no_thread(self):
        self.task._game_lang = "ja"
        self.assertFalse(self.quick(Mock(side_effect=AssertionError("外服不该开打"))).ok)
        self.assertIsNone(self.made[-1].thread)

    def test_the_word_reader_does_not_fall_asleep_with_him(self):
        """他切走的时候去认字，框架会让那条线一直睡到他回来。"""
        def run(port):
            self.os.front, self.task.ocr = 9, Mock(side_effect=AssertionError("这时候不该认字"))
            self.assertEqual(("", False), port._wrong(self.shown))
        self.quick(run)

    def test_losing_the_front_after_the_last_look(self):
        """点之前最后再看一眼要半秒，他就在这中间切走：没按成，不能写成「完成」。"""
        def still(frame):
            self.os.front = 9
            return True
        self.task.next_frame = Mock(return_value=np.zeros((400, 800, 3), np.uint8))
        with patch.object(self.task, "_new_frame", return_value=np.zeros((400, 800, 3), np.uint8)), self.assertRaisesRegex(ValueError, "失去焦点"):
            self.task._execute("click", dict(x=.5, y=.5), None, still=still)
        self.task.click.assert_not_called()

    def test_a_click_that_came_too_late(self):
        """真要点下去的那一刻过了时限、弹出了月卡：没有点，回执要说得出来。"""
        self.enterContext(patch("src.kibo.pc_look.covering", return_value=""))
        seen = []
        self.task.click = Mock(side_effect=lambda *a, **k: seen.append(self.task._wheel_click_until) or False)
        self.task._wheel_click_until = 1e12
        self.assertEqual({"late": True}, self.task._input("click", dict(x=5, y=5, expires=time.monotonic() + 5.)))
        self.assertLess(seen[0], 1e12)
        self.assertEqual((1e12, set()), (self.task._wheel_click_until, self.task.held), "用完还回去，也没有记成按着")
        self.task.click = Mock(return_value=True)
        self.assertIsNone(self.task._input("click", dict(x=5, y=5)))


class PaidNamesTest(unittest.TestCase):
    """抽卡在游戏里叫「观测」，通行证叫「普罗米利亚游记」，月卡叫「飞信订约」。2026-12-22 以前旧词表一个都不认识。"""

    @staticmethod
    def at(text, x, y):
        return SimpleNamespace(name=text, x=x, y=y, width=80, height=30)

    def test_in_game_names_count_as_paid(self):
        for text in ("观测一次", "观测十次", "观测10次", "观测 1 次", "定向观测进度", "普罗米利亚游记", "购买游记等级", "解锁游记拾遗",
                     "飞信订约·余吟", "签订", "概率公示", "本月限购：1/3", "付费", "扣款金额"):
            with self.subTest(text=text):
                self.assertTrue(p.paid_screen([box(text)]))
                self.assertTrue(p.paid_screen([box(text)], near_entry=True))        # 点之前也要拦
                for op, args in (("click", {}), ("key", {"key": "enter"}), ("down", {"key": "w"})):
                    with self.assertRaises(ValueError):
                        p.guard(op, args, [box(text)], 1920, (900, 900), 1080)
                p.guard("key", {"key": "esc"}, [box(text)], 1920)

    def test_a_count_next_to_a_game_word_is_not_a_price(self):
        """2026-12-22 实机：家园的建筑管理里，上一块写着 16，下一块是「元素石炉」，连起来成了「16元」，看到一半停了。"""
        for words in (("16", "元素石炉"), ("×16", "元素药材"), ("第3层", "2", "元气鼓舞"),
                      ("38", "4", "6", "圆滚滚的外表下，藏着一点不服输的小脾气。"), ("3", "圆月破碎之时"), ("2", "圆腹纳元"), ("5", "円満の果実")):        # 2026-12-23 实机：背包里翻到一半停了
            self.assertIsNone(p.paid_screen([box(text) for text in words]), words)
        for words in (("6", "元"), ("6元",), ("￥6",), ("98元", "首充礼包"), ("6", "圆"), ("6圆", "确认"), ("120円",), ("120", "円", "購入")):
            self.assertTrue(p.paid_screen([box(text) for text in words]), words)

    def test_page_titles_count_only_as_a_whole(self):
        for title in ("观测", "游记", "商城", "星沙通路", "星光商店", "角色装扮"):
            self.assertTrue(p.paid_screen([box(title)]), title)
            with self.assertRaises(ValueError):
                p.guard("click", {}, [self.at(title, 80, 30)], 1920, (900, 900), 1080)     # 左上角的标题
        for text in ("地区观测", "自由观测点", "雅塔·海尔温亲自写的游记。", "角色", "装扮"):   # 大地图的探索进度就叫「地区观测」
            self.assertIsNone(p.paid_screen([box(text)]), text)

    def test_menu_entries_are_guarded_by_position(self):
        menu = [self.at(text, x, 700) for text, x in (("商城", 200), ("观测", 600), ("游记", 1000), ("委托", 1700))] + [self.at("背包", 1400, 300)]
        for x in (240, 640, 1040):
            with self.assertRaisesRegex(ValueError, "靠近"):
                p.guard("click", {}, menu, 1920, (x, 715), 1080)
        p.guard("click", {}, menu, 1920, (1440, 315), 1080)
        with self.assertRaisesRegex(ValueError, "靠近"):
            p.guard("click", {}, [self.at("前往观测", 600, 700)], 1920, (640, 715), 1080)
        with self.assertRaises(ValueError):
            p.guard("down", {"key": "mouse_left"}, [self.at("观测", 600, 700)], 1920, None, 1080)

    def test_shortcut_keys(self):
        self.assertEqual({"f2", "f3", "f6"}, p.PAID_KEYS)
        for key in ("f2", "f3", "f6"):
            for op in ("key", "down"):
                with self.assertRaisesRegex(ValueError, "快捷键"):
                    p.guard(op, {"key": key}, [box("地图")], 1920)
        for key in ("f1", "f4", "f5", "w"):
            p.guard("key", {"key": key}, [box("地图")], 1920)

    def test_channel_refuses_the_shortcut_before_pressing(self):
        case = ControlTest("test_guard")
        case.setUp()
        self.addCleanup(case.doCleanups)
        with self.assertRaisesRegex(ValueError, "快捷键"):
            case.task._execute("key", {"key": "f3"}, 1)
        case.task.send_key.assert_not_called()


class MenuBannerTest(unittest.TestCase):
    def test_banner_blocked_on_main_menu(self):
        from types import SimpleNamespace as B
        from src.kibo import ai_control as protocol
        boxes = [B(name="商城", x=1880, y=1130, width=80, height=40), B(name="委托", x=2180, y=1130, width=80, height=40)]
        with self.assertRaisesRegex(ValueError, "横幅"):
            protocol.guard("click", {"x": 2210, "y": 1025}, boxes, 2560, (2210, 1025), 1440)
        protocol.guard("click", {"x": 300, "y": 1300}, boxes + [B(name="帮助", x=280, y=1290, width=60, height=30)],
                       2560, (300, 1300), 1440)
