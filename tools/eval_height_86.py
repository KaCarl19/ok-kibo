"""GPT 86：固定历史起探积分，逐对预测、筛查、更新；不模拟新按键轨迹。"""
from collections import Counter
from statistics import mean, median

from src.kibo.route import FlightHeight
from tools.eval_cruise_bias import ROOT, RUN_B, TRUTH, snapshot


def evaluate(run):
    old, new = FlightHeight(), FlightHeight()
    scores = []
    probe = None
    rows = snapshot(ROOT / "user_data/runs" / run / "log.jsonl", float("inf"), Counter())
    for row in rows:
        event = row.get("event", "")
        t = row["t"]
        if "段结束" in event:
            new.visual_window = ()
        if "terrain_level" in row:
            last = row
            age = row.get("ground_time_age")
            if age is not None:
                ground = t - age
                if new.ground_time is None or abs(ground - new.ground_time) > 2:
                    new.ground_time = ground
        if "visual_height" in row:
            new.note_visual_height(t, row["visual_height"])
        if event.startswith("开始按需点地下探"):
            key = last["region"], "水面" in event
            raw = last.get("height_integral", last["height"])
            probe = key, raw, new.recent_median(t, 8, 30)
        if "probe_result" in row:
            if row["probe_result"] != "下探已触地":
                probe = None
            else:
                truth = max(0., (row["held_seconds"] - 1.3) * 8.)
        if match := TRUTH.fullmatch(event):
            key, raw, visual = probe
            for flight in (old, new):
                flight.height, flight.bias_context = raw, key
            assert abs(truth - float(match[1])) <= .501
            if run != RUN_B:
                assert abs(old.cruise_height - float(match[2])) <= .501
            suspect = new.suspect_touch(truth, visual)
            if suspect:
                print(run, "可疑计时与视觉中位", round(truth, 1), round(visual, 1))
            scores.append((old.cruise_height - truth, new.cruise_height - truth, suspect))
            old.learn_cruise_bias(key, raw, truth)
            if not suspect:
                new.learn_cruise_bias(key, raw, truth)
            probe = None
    for label, pairs in (("全部", scores), ("保留", [s for s in scores if not s[2]])):
        print(run, label, len(pairs), [(round(median(e), 2), round(mean(map(abs, e)), 2))
                                      for e in list(zip(*pairs))[:2]])


if __name__ == "__main__":
    for name in (RUN_B, "20261210_195758"):
        evaluate(name)
