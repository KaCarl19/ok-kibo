"""只读定位并打印静态步行候选线。"""
from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

GO_DISABLED = "--go 已停用。请在「奇波栖息地」先点「核对现场」，再点「试走往返」。"


def main(argv: Sequence[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else list(argv)
    # 旧脚本即使缺参数或同时传入 --help，也要在加载通道前拒绝试走。
    if any(arg.partition("=")[0] == "--go" for arg in args_in):
        print(GO_DISABLED, file=sys.stderr)
        return 2

    parser = argparse.ArgumentParser(description=__doc__, epilog=GO_DISABLED)
    parser.add_argument("--dir", required=True, help="AI 通道目录")
    parser.add_argument("--terrain", required=True, help="本机地形目录")
    parser.add_argument("--region", default="xysg")
    parser.add_argument("--log", help="兼容旧参数，仅读检查不写入记录")
    args = parser.parse_args(args_in)

    from tools.kibo_ctl import Client

    reply = Client(args.dir, 15).send("state", front=False)
    if reply.get("ok") is not True or reply.get("region") != args.region:
        print("未定位或不在指定地图，未发送任何输入")
        return 2
    origin = (float(reply["x"]), float(reply["y"]))

    from src.kibo import foot_approach, susu
    from src.kibo.foot_walk import bearing, target_offset
    from src.kibo.patrol_mesh import apc_remote

    catalog = susu.load()
    terrain, volumes = apc_remote.load_local(Path(args.terrain), args.region, catalog)
    prepared = foot_approach.prepare(terrain, volumes, catalog, stopped=lambda: False)
    report = foot_approach.diagnose(prepared, args.region, origin, stopped=lambda: False,
                                    deadline=time.monotonic() + 60, paired=True)
    print("定位", origin, "诊断", report.code, report.summary())
    if report.code != "candidate" or report.line is None:
        return 3
    east, north = target_offset(report.line)
    print(f"终点 东 {east:.2f} 北 {north:.2f} 米，方位 {bearing(east, north):.1f}°")
    return 0


if __name__ == "__main__":
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
