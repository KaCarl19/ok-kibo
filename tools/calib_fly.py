"""Claude 标定飞行助手（2026-12-08）：只通过 AI 操控通道（tools/kibo_ctl.py 的同一目录协议）发命令。
用法：
  python tools/calib_fly.py goto X Y [停止距离米=25]   飞到地图坐标附近后松开 W 悬停
  python tools/calib_fly.py egg                         OCR 画面里的「奇波蛋 Nm」并算高度
  python tools/calib_fly.py hold KEY SECONDS            按住某键若干秒（space/ctrl/w）后测高度
所有输出写 stdout；测量记录追加到 user_data/calibration/log.jsonl。
"""
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv/Scripts/python.exe")
CTL = str(ROOT / "tools/kibo_ctl.py")
PX_PER_DEG = 17.699
LOG = ROOT / "user_data/calibration/log.jsonl"


def ctl(*args, timeout=30):
    out = subprocess.run([PY, CTL, *map(str, args)], capture_output=True, text=True, encoding="utf8",
                         timeout=timeout, creationflags=0x08000000).stdout.strip().splitlines()
    return json.loads(out[-1]) if out else {}


def bearing(x, y, tx, ty):
    return math.degrees(math.atan2(tx - x, -(ty - y))) % 360


def angle_diff(a, b):
    return (a - b + 180) % 360 - 180


def record(**row):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    row["t"] = time.time()
    with LOG.open("a", encoding="utf8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False))


def state():
    s = ctl("state")
    return s if s.get("ok") else None


def goto(tx, ty, stop_m=25.0, limit=90):
    start = time.time()
    holding = False
    try:
        while time.time() - start < limit:
            s = state()
            if not s:
                if holding:
                    ctl("up", "key=w"); holding = False
                time.sleep(.5); continue
            d = math.dist((s["x"], s["y"]), (tx, ty)) * s["m_per_px"]
            if d <= stop_m:
                break
            if s.get("heading") is not None:
                diff = angle_diff(bearing(s["x"], s["y"], tx, ty), s["heading"])
                if abs(diff) > 8:
                    ctl("mouse", "dx=%d" % int(max(-90, min(90, diff)) * PX_PER_DEG))
            if not holding:
                ctl("down", "key=w"); holding = True
            time.sleep(.3)
    finally:
        ctl("up", "key=w")
    s = state() or {}
    print("到达", s.get("x"), s.get("y"), "距离", round(math.dist((s.get("x", 0), s.get("y", 0)), (tx, ty)) * s.get("m_per_px", 0), 1))


def egg():
    s = state()
    boxes = ctl("ocr", timeout=40).get("boxes", [])
    ds = []
    for b in boxes:
        m = re.search(r"蛋\s*(\d{1,3})\s*[m米]", b["text"])
        if m:
            ds.append((int(m.group(1)), b["region"]))
    if not s or not ds:
        print("没看到奇波蛋距离", [b["text"] for b in boxes][:30]); return None
    from src.kibo.sweep_store import region_index
    from src.kibo import susu
    eggs = [(p.x, p.y) for p in region_index(susu.load(), s["region"]).points if p.category == "奇波蛋"]
    here = (s["x"], s["y"])
    out = []
    for D, reg in ds:
        near = sorted(eggs, key=lambda p: math.dist(p, here))[:3]
        r = math.dist(near[0], here) * s["m_per_px"]
        h = math.sqrt(D * D - r * r) if D > r else None
        out.append(dict(D=D, r=round(r, 1), h=None if h is None else round(h, 1), egg=near[0], region_box=reg))
    record(kind="egg", x=s["x"], y=s["y"], readings=out)
    return out


def hold(key, seconds):
    before = egg()
    ctl("down", f"key={key}"); time.sleep(float(seconds)); ctl("up", f"key={key}")
    time.sleep(.8)
    after = egg()
    record(kind="hold", key=key, seconds=float(seconds), before=before, after=after)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    cmd = sys.argv[1]
    if cmd == "goto":
        goto(float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]) if len(sys.argv) > 4 else 25.)
    elif cmd == "egg":
        egg()
    elif cmd == "hold":
        hold(sys.argv[2], sys.argv[3])


def hint():
    boxes = ctl("ocr", "region=[0.84,0.54,1,0.62]", timeout=20).get("boxes", [])
    return "".join(b["text"] for b in boxes)


def land(key="ctrl", limit=40):
    """按住 key 直到右下提示出现「起飞」（落地），返回耗时秒数。"""
    t0 = time.time()
    ctl("down", f"key={key}")
    try:
        while time.time() - t0 < limit:
            if "起飞" in hint():
                break
            time.sleep(.1)
    finally:
        ctl("up", f"key={key}")
    t = time.time() - t0
    record(kind="land", key=key, seconds=round(t, 2), landed="起飞" in hint())
    return t


def climb_then_land(up_seconds):
    """地面起飞（双击空格），按空格 up_seconds 秒，再按 Ctrl 计时到落地。"""
    ctl("key", "key=space", "duration=0.05"); time.sleep(.1); ctl("key", "key=space", "duration=0.05")
    time.sleep(.6)
    ctl("down", "key=space"); time.sleep(up_seconds); ctl("up", "key=space")
    time.sleep(.5)
    t = land()
    record(kind="climb_land", up=up_seconds, down=round(t, 2))


if __name__ == "__main__" and sys.argv[1] in ("land", "climb_land", "hint"):
    if sys.argv[1] == "land":
        print(land())
    elif sys.argv[1] == "hint":
        print(hint())
    else:
        climb_then_land(float(sys.argv[2]))
