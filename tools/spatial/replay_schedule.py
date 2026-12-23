"""单工作线程、最新待处理帧单槽的离线时序模拟。运行 python -m tools.spatial.replay_schedule。"""
import json
from collections import Counter
from pathlib import Path

from tools.spatial.replay_gate import Frame, PublishedGate, ReplayGate


def replay(durations, capture_period, poll_period, ttl, phase=0):
    """整数时间单位一致。采集→完成→启动下一次→消费。末次完成时停止，不补空闲尾巴。"""
    durations = tuple(durations)
    if not durations or any(type(x) is not int or x <= 0
                            for x in (capture_period, poll_period, ttl, *durations)):
        raise ValueError("时间间隔必须为正整数")
    if type(phase) is not int or not 0 <= phase < poll_period:
        raise ValueError("消费相位越界")
    current, published = ReplayGate(ttl), PublishedGate(ttl)
    for gate in (current, published):
        gate.reset(0)
    stats = [Counter(), Counter()]
    poll = phase

    def consume_before(stop):
        nonlocal poll
        while poll < stop:
            for gate, counts in zip((current, published), stats):
                counts[gate.check(poll)] += 1
            poll += poll_period

    start = 0
    for i, duration in enumerate(durations):
        seq = start // capture_period
        frame = Frame(0, seq, seq * capture_period)
        current.submit(frame)
        published.submit(frame)
        finish = start + duration
        consume_before(finish)
        current.complete(frame, finish, reliable=True)
        published.complete(frame, finish, reliable=True)
        start = max(finish, (seq+1)*capture_period)
        consume_before(start if i+1 < len(durations) else finish+1)
    return stats


def main():
    root = Path(__file__).resolve().parents[2] / "user_data/spatial/bench"
    for name in ("dav2_s", "da3_base", "da3_metric_large"):
        data = json.loads((root / (name+".json")).read_text(encoding="utf8"))
        durations = [round(row["ms"]*1_000_000) for row in data["rows"][3:]]
        for ttl in (100, 150, 200):
            totals = [Counter(), Counter()]
            for phase in range(0, 50, 5):
                for total, result in zip(totals, replay(durations, 33_333_333, 50_000_000,
                                                        ttl*1_000_000, phase*1_000_000)):
                    total.update(result)
            print(name, len(durations), ttl, sum(totals[0].values()),
                  [round(100*c["有效"]/sum(c.values()), 2) for c in totals])


if __name__ == "__main__":
    main()
