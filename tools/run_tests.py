"""把整套测试分几份同时跑，一份测试一个进程：界面那些测试在同一个进程里会互相影响，一份一份排着跑又要一个多小时。

    python tools/run_tests.py                 主测试
    python tools/run_tests.py --root apmap    地图部分
    python tools/run_tests.py --only "test_hunt_*.py"
    python tools/run_tests.py --retry         没过的单独再跑一次，第二次过了算过，最后列出来是哪几份
    python tools/run_tests.py --idle          最低优先级，不跟正在用电脑的人抢（只在 Windows 上有用）

有没过的、没跑完的、一份都没有的，退出码是 1。没过的那几份的输出全文打在最后，--out 给了文件夹就各存一份。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

IDLE, HIDDEN = 0x40, 0x08000000         # 最低优先级；不弹黑窗
NONE = 5                                # 里面一条测试都没有（给别的测试用的零件），unittest 的退出码


def run_one(root, name, seconds, flags, env):
    """跑一份，返回 (过没过, 几条, 输出全文)。"""
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-p", name], cwd=root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=seconds, creationflags=flags)
        text, code = done.stdout.decode("utf-8", "replace"), done.returncode
    except subprocess.TimeoutExpired as late:
        text, code = (late.stdout or b"").decode("utf-8", "replace") + f"\n{seconds} 秒还没跑完，停掉了", 1
    ran = re.findall(r"^Ran (\d+) tests?", text, re.M)
    return code == 0 or code == NONE and ran == ["0"], int(ran[-1]) if ran else 0, text


def main(argv=None):
    ask = argparse.ArgumentParser(description="一份测试一个进程，几份同时跑")
    ask.add_argument("--root", default=Path(__file__).resolve().parents[1], type=Path, help="tests 文件夹在哪个目录下")
    ask.add_argument("--only", default="test_*.py", help="只跑名字对得上的，如 test_hunt_*.py")
    ask.add_argument("--many", type=int, default=max(2, (os.cpu_count() or 2) * 2 // 3), help="同时跑几份")
    ask.add_argument("--seconds", type=int, default=1500, help="一份最多跑多久")
    ask.add_argument("--retry", action="store_true", help="没过的单独再跑一次")
    ask.add_argument("--idle", action="store_true", help="最低优先级")
    ask.add_argument("--out", type=Path, help="没过的那几份，输出存到这个文件夹")
    want = ask.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PYTHONUTF8": "1"}
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["TEMP"] = env["TMP"] = str(Path(tempfile.gettempdir()).resolve())     # 打包机给的是 RUNNER~1 这种缩写，代码里 resolve() 出来是全名，两边比不上
    flags = (HIDDEN | IDLE * want.idle) if os.name == "nt" else 0
    todo = [path.name for path in sorted((want.root / "tests").glob(want.only), key=lambda path: path.stat().st_size)]       # 从大的开始，免得最后只剩一份在跑
    lock, bad, late, cases, began, total = threading.Lock(), {}, [], [0], time.monotonic(), len(todo)

    def work():
        while True:
            with lock:
                if not todo:
                    return
                name = todo.pop()
            start = time.monotonic()
            good, ran, text = run_one(want.root, name, want.seconds, flags, env)
            with lock:
                cases[0] += ran
                if not good:
                    bad[name] = text
                print(f"{time.monotonic() - began:6.0f} 秒  {'过  ' if good else '没过'}  {name}  {ran} 条，{time.monotonic() - start:.0f} 秒", flush=True)

    crew = [threading.Thread(target=work) for _ in range(max(1, want.many))]
    for one in crew:
        one.start()
    for one in crew:
        one.join()
    for name in sorted(bad) if want.retry else ():
        good, _, text = run_one(want.root, name, want.seconds, flags, env)
        print(f"{time.monotonic() - began:6.0f} 秒  {'第二次过了' if good else '还是没过'}  {name}", flush=True)
        if good:
            late.append(name)
            del bad[name]
        else:
            bad[name] = text
    for name, text in sorted(bad.items()):
        print(f"\n======== {name} ========\n{text}")
        if want.out:
            want.out.mkdir(parents=True, exist_ok=True)
            (want.out / f"{name}.txt").write_text(text, encoding="utf-8")
    names = lambda some: "、".join(name.removesuffix(".py") for name in sorted(some))
    print(f"\n一共 {total} 份 {cases[0]} 条，" + (f"没过的 {len(bad)} 份：{names(bad)}" if bad else "都过了" if total else "没有可跑的")
          + (f"；第二次才过的 {len(late)} 份：{names(late)}" if late else "") + f"。用时 {time.monotonic() - began:.0f} 秒")
    return int(bool(bad) or not total)


if __name__ == "__main__":
    sys.exit(main())
