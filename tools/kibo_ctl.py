"""本机 AI 操控通道客户端。"""
import argparse
import ctypes
import json
import math
import secrets
import sys
import time
from pathlib import Path

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import ai_control as protocol

HELP = """用法：python tools/kibo_ctl.py [--dir 通道目录] [--timeout 秒] 命令 [参数=值 ...]
shot [region] [w] 截图；ocr [region] 识字；state 读取定位
click x y [key] 点击；move x y 移动；drag x1 y1 x2 y2 [duration] 拖动
scroll x y count 滚动；mouse dx [dy] 相对转向；key key [duration] 按键
down key 按住；up key 松开；release_all 全部松开；wait seconds 等待；stop 关闭通道
示例：python tools/kibo_ctl.py click x=0.5 y=0.5
区域示例：region=[0,0,1,0.5]（左、上、右、下）。"""


class Offline(Exception):
    pass


def _front(session):
    from src.kibo.window import bring_to_front
    hwnd = session.get("hwnd")
    if hwnd and ctypes.windll.user32.IsWindow(hwnd):
        if ctypes.windll.user32.GetForegroundWindow() != hwnd:
            bring_to_front(hwnd)
            time.sleep(.3)


def session_info(directory):
    try:
        session = json.loads((directory / "session.json").read_text(encoding="utf8"))
        if not isinstance(session, dict) or not session.get("token"):
            raise Offline("通道会话无效")
        with protocol.lock(directory / "server.lock"):
            raise Offline("通道未运行")
    except BlockingIOError:
        return session
    except (FileNotFoundError, ValueError):
        raise Offline("通道未运行") from None


class Client:
    def __init__(self, directory=None, timeout=20):
        self.directory = Path(directory) if directory is not None else protocol.DEFAULT_DIR
        self.timeout = float(timeout)
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("超时必须为正数")

    def send(self, op, *, front=True, **args):
        session = session_info(self.directory)
        cid = secrets.randbits(96) or 1
        cmd = dict(args, op=op, id=cid, token=session["token"])
        protocol.validate(cmd, session["token"])
        until = time.monotonic() + self.timeout
        while time.monotonic() < until:
            try:
                with protocol.lock(self.directory / "client.lock"):
                    if session_info(self.directory)["token"] != session["token"]:
                        raise Offline("通道会话已结束")
                    path = self.directory / "cmd.json"
                    if path.exists():
                        time.sleep(.05)
                        continue
                    if front and op in protocol.INPUT | {"shot", "ocr", "up"}:
                        _front(session)
                    protocol.write_json(path, cmd)
                    while time.monotonic() < until:
                        try:
                            result = json.loads((self.directory / "result.json").read_text(encoding="utf8"))
                            if result.get("id") == cid:
                                return result
                        except FileNotFoundError:
                            pass
                        time.sleep(.05)
                    break
            except BlockingIOError:
                time.sleep(.05)
        return dict(id=cid, ok=False, msg="等待超时，执行状态未知，请先核对游戏画面")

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
    parser.add_argument("--timeout", default=20, type=float)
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
