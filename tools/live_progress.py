"""Windows 开发机专用。仅发布经校验的计数、方向编号及时间。"""
import argparse
import base64
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from public_progress import GROUPS, STAGES, totals


def snapshot(root):
    paths = (root / "PROGRESS.md", root / "docs/AI_HANDOFF.md")
    def stamps():
        return tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in paths)

    before = stamps()
    board, handoff = (p.read_text(encoding="utf-8-sig") for p in paths)
    if before != stamps():
        raise ValueError("写入中")
    groups = totals(board, handoff)
    section = board.split("## 看板任务清单\n", 1)[1].split("\n## ", 1)[0]
    recent = {}
    for line in section[section.index("| 编号 |"):].strip().splitlines():
        if not line.strip():
            continue
        if not line.startswith("| ") or not line.rstrip().endswith("|"):
            raise ValueError("任务表格式变化")
        cells = [s.strip() for s in line.split("|")[1:-1]]
        if cells[0] in ("编号", "---"):
            continue
        group, state, stamp = cells[1], cells[5], cells[6]
        if state in STAGES:
            when = datetime.strptime(stamp, "%Y-%m-%d %H:%M")
            i = GROUPS.index(group)
            recent.setdefault(i, []).append(when)
        elif state not in {"待核实", "专项暂停", "可选", "未开始", "开发中", "规划中", "未分派"}:
            raise ValueError("未知阶段")
    rows = list(groups.values())
    if sum(row[0] for row in rows) < 36:
        raise ValueError("任务表疑似截断")
    def priority(i):
        latest = max(recent[i])
        return latest, recent[i].count(latest)
    return {"rows": rows, "focus": sorted(recent, key=priority, reverse=True)[:2]}


def publish(folder, stats, now):
    import win32crypt
    from cryptography.hazmat.primitives import serialization, hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils

    protected = (folder / "sign.dpapi").read_bytes()
    key = serialization.load_der_private_key(
        win32crypt.CryptUnprotectData(protected, None, None, None, 1)[1], None)
    body = json.dumps({"at": now, **stats}, separators=(",", ":")).encode("ascii")
    pair = utils.decode_dss_signature(key.sign(b"ok-kibo-progress-v1\n" + body, ec.ECDSA(hashes.SHA256())))
    signature = base64.b64encode(b"".join(x.to_bytes(32, "big") for x in pair)).decode("ascii")
    conn = http.client.HTTPSConnection("ok-kibo-feedback.shimakazebz.workers.dev", timeout=8)
    try:
        conn.request("POST", "/v1/progress", body, {"Content-Type": "application/json",
                                                   "X-Progress-Signature": signature})
        return conn.getresponse().status
    finally:
        conn.close()


def run(root, folder, follow):
    import msvcrt
    lock = (folder / "live.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return 2
    last, sent, failures = None, 0, 0
    while True:
        try:
            data = snapshot(root)
            now = int(time.time())
            if data == last and 0 <= now - sent < 60:
                time.sleep(5)
                continue
            code = publish(folder, data, now)
            if code == 204:
                last, sent, failures = data, now, 0
            else:
                failures += 1
        except Exception as exc:
            code = type(exc).__name__
            failures += 1
        status = json.dumps({"pid": os.getpid(), "at": int(time.time()), "status": code, "sent": sent})
        try:
            tmp = folder / "status.tmp"
            tmp.write_text(status, encoding="ascii")
            tmp.replace(folder / "status.json")
        except OSError:
            pass
        if not follow:
            print(status)
            return int(code != 204)
        time.sleep(min(60, 5 * 2 ** max(0, min(failures, 5) - 1)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--follow", action="store_true")
    mode.add_argument("--once", action="store_true")
    args = parser.parse_args()
    sys.exit(run(args.root, Path(os.environ["LOCALAPPDATA"]) / "ok-kibo-progress", args.follow))
