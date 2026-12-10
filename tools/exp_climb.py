"""高度实验（Claude 2026-12-10）：比较原地爬升、前进中爬升、爬升后巡航的实际离地高度。只用 AI 操控通道。"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.kibo_ctl import Client

c = Client(timeout=20)
def send(op, **a): return c.send(op, **a)
def hud():
    r = send("ocr", region=[.7, .5, 1., .85])
    return "".join(b.get("text", "") for b in r.get("boxes", []))
def landed(t): return "起飞" in t
def air(t): return "提升高度" in t or "降低高度" in t

def probe(limit=30):
    send("down", key="ctrl"); t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < limit:
            if landed(hud()): return time.monotonic() - t0
    finally:
        send("up", key="ctrl")
    return None

def takeoff():
    for _ in range(3):
        t = hud()
        if air(t): return True
        if landed(t):
            send("key", key="space", duration=.06); time.sleep(.35); send("key", key="space", duration=.06); time.sleep(1.5)
        else:
            time.sleep(1)
    return air(hud())

def hold(keys, seconds):
    for k in keys: send("down", key=k)
    time.sleep(seconds)
    for k in reversed(keys): send("up", key=k)

out = []
for name, climb_keys, cruise in [("原地爬升", ["space"], 0), ("前进中爬升", ["w", "space"], 0),
                                  ("原地爬升后前飞15秒", ["space"], 15)] * 2:
    s = send("state")
    if not takeoff():
        print("起飞失败", name); break
    hold(climb_keys, 5.)
    if cruise: hold(["w"], cruise)
    time.sleep(1.2)
    held = probe()
    e = send("state")
    row = dict(name=name, held=held, start=[s.get("x"), s.get("y")], end=[e.get("x"), e.get("y")], region=e.get("region"))
    print(json.dumps(row, ensure_ascii=False), flush=True); out.append(row)
    time.sleep(1.5)
send("release_all")
Path("user_data/exp_climb.jsonl").open("a", encoding="utf-8").write("".join(json.dumps(r, ensure_ascii=False)+"\n" for r in out))
