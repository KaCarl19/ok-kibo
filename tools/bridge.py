"""兼容旧脚本入口；两个目录都使用带令牌的新协议。"""
import sys
from pathlib import Path

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.kibo_ctl import Client, Offline, main
from src.kibo.ai_control import DEFAULT_DIR

BRIDGE = DEFAULT_DIR
LEGACY = DEFAULT_DIR.parents[1] / "ai" / "bridge"


def send(op, timeout=20, front=True, **args):
    for directory in (BRIDGE, LEGACY):
        try:
            return Client(directory, timeout).send(op, front=front, **args)
        except Offline:
            continue
        except (ValueError, OSError, TypeError) as error:
            return dict(ok=False, msg=str(error))
    return dict(ok=False, msg="通道未运行")


if __name__ == "__main__":
    sys.exit(main())
