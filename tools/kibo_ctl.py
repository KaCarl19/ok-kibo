"""本机 AI 操控通道客户端。"""
import argparse
import ctypes
import json
import math
import secrets
import sys
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from threading import current_thread

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import ai_control as protocol
from src.kibo.camera_agent import VERSION as INPUT_HELPER_VERSION

HELP = """用法：python tools/kibo_ctl.py [--dir 通道目录] [--timeout 秒] 命令 [参数=值 ...]
shot [region] [w] 截图；ocr [region] 识字；state 读取定位
click x y [key] 点击；move x y 移动；drag x1 y1 x2 y2 [duration] 拖动
scroll x y count 滚动；mouse dx [dy] 相对转向；key key [duration] 按键
down key 按住；up key 松开；release_all 全部松开；wait seconds 等待；stop 关闭通道
示例：python tools/kibo_ctl.py click x=0.5 y=0.5
区域示例：region=[0,0,1,0.5]（左、上、右、下）。"""


class Offline(Exception):
    pass


_UNSET = object()


def _front(session):
    from src.kibo.window import bring_to_front
    hwnd = session.get("hwnd")
    if hwnd and ctypes.windll.user32.IsWindow(hwnd):
        if ctypes.windll.user32.GetForegroundWindow() != hwnd:
            bring_to_front(hwnd)
            time.sleep(.3)


def session_info(directory):
    try:
        session = json.loads(protocol.retry_busy((directory / "session.json").read_bytes))
        if not isinstance(session, dict) or not session.get("token"):
            raise Offline("通道会话无效")
    except (FileNotFoundError, ValueError):
        raise Offline("通道未运行") from None
    try:
        with protocol.lock(directory / "server.lock"):
            raise Offline("通道未运行")
    except BlockingIOError:
        return session


def _child_session(directory):
    session = session_info(directory)
    if (not isinstance(session.get("token"), str) or not session["token"]
            or type(session.get("hwnd")) is not int or session["hwnd"] != 0
            or session.get("supports_ttl") is not True or session.get("child_guard_v1") is not True
            or session.get("allow_paid") is not False):
        raise Offline("需要支持单次核验且未允许付费的原生子会话")
    return session


def _require_empty(directory):
    if (directory / "cmd.json").exists() or (directory / "cmd.claim").exists():
        raise BlockingIOError("通道有待处理命令，已停止独占核验")


class _Exclusive:
    """整个核验过程共用一把文件锁。投递结果不确定时不再接收后续动作。"""

    def __init__(self, client, directory):
        self.client = client
        self.owner = current_thread()
        self.directory = directory
        _require_empty(directory)
        self.session = deepcopy(_child_session(directory))
        self.ready = True
        self.binding = None
        self.transfer_sent = False
        self.card_step = None

    def check_session(self):
        if _child_session(self.directory) != self.session:
            raise Offline("子会话已变化，已停止核验")

    def check_receipt(self, result, guarded):
        if type(result.get("ok")) is not bool or "error" in result:
            raise Offline("独占命令回执不明确，执行状态未知")
        if result["ok"] and guarded and (
                result.get("child_guard_v1") is not True or result.get("idle") is not True
                or type(result.get("helper_version")) is not int
                or result["helper_version"] != INPUT_HELPER_VERSION):
            raise Offline(f"缺少子会话 v{INPUT_HELPER_VERSION} 核验回执，执行状态未知")
        self.ready = result["ok"]
        return result

    def send(self, op, front, guard, args):
        if current_thread() is not self.owner:
            raise BlockingIOError("仅允许独占线程使用本通道")
        if not self.ready:
            raise Offline("独占核验已停止或命令尚未结束")
        if front is not False:
            raise ValueError("独占核验必须显式指定 front=False")
        previous, self.card_step = self.card_step, None
        if op in ("key", "click", "drag", "card_page"):
            if type(guard) is not dict or not guard:
                raise ValueError("输入必须带有非空 child_guard 证明")
        elif op not in ("state", "ocr") or guard is not _UNSET:
            raise ValueError("独占核验仅支持带证明的输入及不带证明的定位、识字")

        timeout = self.client.timeout
        until = time.monotonic() + timeout
        cid = secrets.randbits(96) or 1
        cmd = dict(args, op=op, id=cid, token=self.session["token"])
        if op == "card_page":
            from src.kibo import mesh_station
            self.ready = False
            intent = mesh_station.validate(guard, op, args, time.monotonic())
            if not previous or intent != previous[0] or not previous[1] < guard["stamp"] <= previous[1]+24.:
                raise Offline("没有本次左栏核对许可")
            protocol.validate(cmd, self.session["token"], guarded=True)
        else:
            protocol.validate(cmd, self.session["token"])

        # 只有读到本命令的明确成功回执，才允许在本段继续。此处不进入常规重试循环。
        self.ready = False
        transfer_stamp = None
        if guard is not _UNSET:
            # 证明的格式和画面由服务端验证。客户端额外禁止一组动作跨代理或换窗。
            proof = deepcopy(guard)
            binding = tuple(proof.get(field) for field in ("session", "source", "window"))
            if self.binding is not None and self.binding != binding:
                raise Offline("单次核验的子会话、代理或窗口发生变化")
            self.binding = binding
            if proof.get("intent") == "transfer":
                if self.transfer_sent:
                    raise Offline("本次核验已投递传送，禁止再次传送")
                transfer_stamp = protocol.number(proof.get("stamp"), 0., time.monotonic())
                if transfer_stamp <= self.client._last_transfer_stamp:
                    raise Offline("传送证据已使用或已过期")
            cmd["child_guard"] = proof
        _require_empty(self.directory)
        self.check_session()
        ttl = until - time.monotonic() - min(.5, timeout * .1)
        if ttl <= 0:
            raise TimeoutError("独占命令已过期，未投递")
        cmd["ttl_s"] = ttl
        if transfer_stamp is not None:
            # 重开独占段也不能重用旧采样。投递可能成功后才报错，不能撤销占用。
            self.client._last_transfer_stamp = transfer_stamp
            self.transfer_sent = True
        protocol.write_json(self.directory / "cmd.json", cmd)
        while time.monotonic() < until:
            try:
                result = json.loads((self.directory / "result.json").read_text(encoding="utf8"))
            except FileNotFoundError:
                # 首次投递可能还没有结果文件。已有的上一条回执也需按编号跳过。
                result = None
            else:
                if not isinstance(result, dict) or type(result.get("id")) is not int:
                    raise Offline("独占命令回执格式异常，执行状态未知")
            self.check_session()
            if time.monotonic() >= until:
                break
            if result is not None and result["id"] == cid:
                answer = self.check_receipt(result, guard is not _UNSET)
                if answer["ok"] and guard is not _UNSET:
                    intent = proof.get("intent")
                    if op == "card_page":
                        effects = {"card_hover": ("same",), "card_down": ("down","same","forward","backward","up"),
                                   "card_back": ("up",)}
                        if (answer.get("card_page_v1") is not True or answer.get("action") != intent
                                or answer.get("msg") != "完成" or answer.get("effect") not in effects[intent]):
                            self.ready = False
                            raise Offline("左栏核对回执不明确，禁止重试")
                    if answer.get("card_page_v1") is True and answer.get("msg") == "完成":
                        from src.kibo.mesh_station import CARD_STEPS
                        if intent in CARD_STEPS and (intent != "card_down" or answer.get("effect") == "down"):
                            self.card_step = (CARD_STEPS[intent], proof["stamp"])
                return answer
            time.sleep(min(.05, max(0., until - time.monotonic())))
        raise TimeoutError("独占命令等待超时，执行状态未知，禁止重发")


class Client:
    def __init__(self, directory=None, timeout=protocol.DEFAULT_TIMEOUT):
        self.directory = Path(directory) if directory is not None else protocol.DEFAULT_DIR
        self.timeout = float(timeout)
        self._exclusive = None
        self._last_transfer_stamp = 0.
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("超时必须为正数")

    @contextmanager
    def exclusive(self):
        """整段持有 client.lock，返回原始会话的副本。仅当前线程可用。

        所有命令显式传 front=False。state、ocr 不带证明，key、click、drag、card_page
        必须带 child_guard 字典。投递后失败或超时即停止，不自动重发。
        """
        if self._exclusive is not None:
            raise BlockingIOError("客户端已在独占核验中")
        directory = self.directory.resolve()
        with protocol.lock(directory / "client.lock"):
            scope = _Exclusive(self, directory)
            self._exclusive = scope
            try:
                yield deepcopy(scope.session)
            finally:
                self._exclusive = None

    def send(self, op, *, front=True, child_guard=_UNSET, **args):
        scope = self._exclusive
        if scope is not None:
            return scope.send(op, front, child_guard, args)
        if child_guard is not _UNSET:
            raise ValueError("child_guard 只能在独占核验中使用")
        session = session_info(self.directory)
        cid = secrets.randbits(96) or 1
        cmd = dict(args, op=op, id=cid, token=session["token"])
        protocol.validate(cmd, session["token"])
        until = time.monotonic() + self.timeout
        sent = False
        denied = 0
        while time.monotonic() < until:
            try:
                with protocol.lock(self.directory / "client.lock"):
                    if session_info(self.directory)["token"] != session["token"]:
                        raise Offline("通道会话已结束")
                    path = self.directory / "cmd.json"
                    if path.exists() or (self.directory / "cmd.claim").exists():
                        time.sleep(.05)
                        continue
                    if front and op in protocol.INPUT | {"shot", "ocr", "up"}:
                        _front(session)
                    remaining = until - time.monotonic()
                    if remaining <= 0:
                        break
                    if session.get("supports_ttl") is True and op not in protocol.RELEASE_OPS:
                        # 等锁、切前台已计时。留回执余量，短超时也能正常投递。
                        cmd["ttl_s"] = max(0., remaining - min(.5, self.timeout * .1))
                    protocol.write_json(path, cmd)
                    sent = True
                    while time.monotonic() < until:
                        try:
                            result = json.loads((self.directory / "result.json").read_text(encoding="utf8"))
                            if result.get("id") == cid:
                                return result
                        except FileNotFoundError:
                            pass
                        except (PermissionError, BlockingIOError):
                            # 已投递。持锁等同一 ID 到截止时间，不能回到外层重发。
                            denied += 1
                        time.sleep(.05)
                    break
            except BlockingIOError:
                if sent:
                    break  # 即使退出锁失败，也绝不能重新投递。
                time.sleep(.05)
        detail = f"（结果文件拒读 {denied} 次）" if denied else ""
        return dict(id=cid, ok=False, msg="等待超时，执行状态未知，请先核对游戏画面" + detail)

    def __getattr__(self, op):
        if op not in protocol.FIELDS:
            raise AttributeError(op)

        def command(*values, **kwargs):
            names = [field.rstrip("?") for field in protocol.FIELDS[op]]
            if len(values) > len(names) or kwargs.keys() & set(names[:len(values)]):
                raise ValueError("参数重复或过多")
            return self.send(op, **dict(zip(names, values)), **kwargs)
        return command


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    parser.add_argument("--dir")
    parser.add_argument("--timeout", default=protocol.DEFAULT_TIMEOUT, type=float)
    parser.add_argument("op", nargs="?", default="help")
    parser.add_argument("args", nargs="*")
    try:
        ns, extra = parser.parse_known_intermixed_args(argv)
        if ns.op == "help" or extra == ["--help"]:
            print(HELP)
            return 0
        if extra:
            raise ValueError("未知选项")
        args = {}
        for item in ns.args:
            k, v = item.split("=", 1)
            if k in args:
                raise ValueError("参数重复")
            if k == "key":
                args[k] = v
                continue
            try:
                args[k] = json.loads(v)
            except ValueError:
                args[k] = v
        protocol.validate(dict(args, op=ns.op, id=1, token="cli"), "cli")
        result = Client(ns.dir, ns.timeout).send(ns.op, **args)
        code = 0 if result["ok"] else 1
    except Offline as error:
        result, code = dict(ok=False, msg=str(error)), 2
    except (ValueError, OSError, TypeError, argparse.ArgumentError) as error:
        result, code = dict(ok=False, msg=str(error)), 1
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
