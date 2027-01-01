"""只读本机的 hunt.jsonl 或单场 log.jsonl。输出只有序号、固定分类和数量。"""
import json
import sys
from collections import Counter
from pathlib import Path

SOURCES = {"normal": "普通", "companion": "叫随行", "defense": "还手", "unknown": "来源未知"}
PARTS = {"before": "首点前", "first": "首点到首杀", "without_click": "首杀前未点",
         "between": "首杀到末杀", "tail": "末杀后", "no_kill": "首点后无击杀",
         "empty": "无点击无击杀", "undated": "补数时刻不明"}
REASONS = {"sweep": "扫视", "probe": "试锁", "under_attack": "仍在交战", "spawn": "等刷新",
           "engaged": "技能栏还在战斗", "bitten": "自己掉血", "wounded": "敌人受伤未倒",
           "corner": "查角落", "return": "回站位", "post": "换站位", "loot": "核对掉落",
           "chase": "追踪", "high": "查高处", "back": "后退", "blocked": "受阻",
           "move": "走位", "combat": "继续打", "confirm": "确认目标", "unclear": "看不清",
           "blind": "缺画面", "unknown": "未记录或不明"}


def count(value):
    return type(value) is int and value >= 0


class Fight:
    def __init__(self, start):
        self.start = self.stop = start
        self.origin = None
        self.closed = self.complete = self.undated = False
        self.pending = self.first_click = None
        self.clicks, self.far = Counter(), Counter()
        self.inferred = self.idle = self.heavy = self.commands = self.measured = 0
        self.falls, self.changes = [], []

    def take(self, t, row, phase):
        if self.closed:
            return
        self.start, self.stop = min(self.start, t), max(self.stop, t)
        if row.get("fight_trace") == 1:
            self.origin = t
        if "want" in row:
            self.pending = (row, phase) if row["want"] == "attack" else None
        if any(k in row for k in ("late", "refused", "cancel")):
            self.pending = None
        press = row.get("press")
        if press == "attack":
            self._click(t, row)
        elif press == "heavy_attack":
            self.heavy += 1
        elif press == "command_kibo":
            self.commands += 1
        if press and press != "pet":  # 召回走另一条路，不经过出手队列
            self.pending = None

        if count(row.get("fell")):
            self._fell(t, row["fell"])
        if "tail_reason" in row:
            why = row["tail_reason"]
            self.changes.append((t, why if isinstance(why, str) and why in REASONS else "unknown"))
        if "end" in row or row.get("trace_stop"):
            self.complete, self.closed = "end" in row, True
            if count(row.get("kills")):
                if row["kills"] > self.kills:
                    self.undated = True
                else:
                    self._fell(t, row["kills"])

    def _click(self, t, row):
        source = row.get("source")
        if source is None and self.pending:
            want, phase = self.pending
            if want.get("action_id") == row.get("action_id"):
                source = want.get("source")
                if source is None:
                    if want.get("why") == "让自己的奇波去打它":
                        source = "companion"
                    elif phase == "guard":
                        source = "defense"
                    elif want.get("why") == "没有别的可放":
                        source = "normal"
                    self.inferred += source is not None
        if not isinstance(source, str) or source not in SOURCES:
            source = "unknown"
        self.clicks[source] += 1
        self.idle += row.get("idle") is True
        if self.first_click is None:
            down = row.get("down_t")
            if self.origin is not None and type(down) in (int, float) and 0 <= down <= (t - self.origin) / 1000:
                self.first_click = self.origin + round(down * 1000)
            else:
                self.first_click = t
        metres = row.get("distance_m")
        if type(metres) in (int, float) and 0 <= metres < float("inf"):
            self.measured += 1
            if metres > 12:
                self.far[source] += 1

    @property
    def kills(self):
        return self.falls[-1][1] if self.falls else 0

    def _fell(self, t, n):
        # 累计数可升可降。一次增多只，撤销其中一只时保留原时刻。
        if n > self.kills:
            self.falls.append((t, n))
        while self.kills > n:
            when, _ = self.falls.pop()
            if self.kills < n:
                self.falls.append((when, n))

    def split(self):
        """按毫秒分摊，零击杀和先倒下再点的场次也算足。"""
        start, stop, click = self.start, self.stop, self.first_click
        parts, reasons = Counter(), Counter()
        if self.undated:
            parts["undated"] = stop - start
        elif not self.falls:
            if click is None:
                parts["empty"] = stop - start
            else:
                parts["before"], parts["no_kill"] = click - start, stop - click
        else:
            first, last = self.falls[0][0], self.falls[-1][0]
            if click is None or click > first:
                parts["without_click"] = first - start
            else:
                parts["before"], parts["first"] = click - start, first - click
            parts["between"], parts["tail"] = last - first, stop - last
            # 转镜头后才写出的理由，其时间戳可早于上一行。末杀前已生效的理由也延续。
            at, why = last, "unknown"
            for change, new in sorted(self.changes, key=lambda pair: pair[0]):
                if change > at:
                    reasons[why] += change - at
                    at = change
                why = new
            reasons[why] += stop - at
        return parts, reasons


def read_run(lines):
    fights, single, phase, bad = {}, None, None, 0
    standalone = False
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            bad += 1
            continue
        if not isinstance(row, dict):
            bad += 1
            continue
        if isinstance(row.get("look"), dict):
            phase = row["look"].get("phase")
        stamp = row.get("t")
        if type(stamp) not in (int, float) or not 0 <= stamp < 10 ** 10:
            bad += 1
            continue
        t = round(stamp * 1000)
        if "fight" in row:
            number = row["fight"]
            if not count(number):
                bad += 1
                continue
            if number not in fights:
                fights[number] = Fight(t)
            fights[number].take(t, row, phase)
        elif not fights:
            standalone |= any(k in row for k in ("fight_trace", "hp", "want", "press", "fell", "end"))
            if single is None:
                single = Fight(t)
            single.take(t, row, phase)
    if fights:
        return list(fights.values()), bad
    return ([single] if standalone else []), bad


def show(labels, totals, *, seconds=False):
    return " ".join(f"{name}={totals[key] / 1000:.3f}" if seconds else f"{name}={totals[key]}"
                    for key, name in labels.items() if totals[key] or not seconds)


def report(fights, bad):
    parts, reasons, clicks, far = Counter(), Counter(), Counter(), Counter()
    for i, fight in enumerate(fights, 1):
        split, tail = fight.split()
        parts.update(split)
        reasons.update(tail)
        clicks.update(fight.clicks)
        far.update(fight.far)
        status = "" if fight.complete else " 未写完"
        print(f"第{i}场{status} 秒={(fight.stop - fight.start) / 1000:.3f} 左键={fight.clicks.total()}",
              show(PARTS, split, seconds=True))
    span = sum(f.stop - f.start for f in fights)
    print(f"共{len(fights)}场 未写完={sum(not f.complete for f in fights)} 坏行={bad}",
          f"无左键={sum(not f.clicks for f in fights)} 无击杀记录={sum(not f.falls and not f.undated for f in fights)}",
          f"补数时刻不明={sum(f.undated for f in fights)}")
    print(f"左键={clicks.total()}", show(SOURCES, clicks), f"其中推断={sum(f.inferred for f in fights)}",
          f"其中估计空按={sum(f.idle for f in fights)} 重击={sum(f.heavy for f in fights)} 奇波技={sum(f.commands for f in fights)}")
    print(f"左键有锁定估距={sum(f.measured for f in fights)} 其中超过12米", show(SOURCES, far))
    print(f"各场跨度秒={span / 1000:.3f} 分段合计秒={parts.total() / 1000:.3f} 差额毫秒={span - parts.total()}",
          show(PARTS, parts, seconds=True))
    print(f"末杀后合计秒={reasons.total() / 1000:.3f} 差额毫秒={parts['tail'] - reasons.total()}",
          show(REASONS, reasons, seconds=True))


def main(paths):
    if not paths:
        print("用法　fight_time.py 记录文件或目录 [更多文件或目录]")
        return 2
    failed = False
    for i, name in enumerate(paths, 1):
        print(f"第{i}趟")
        try:
            path = Path(name)
            if path.is_dir():
                path /= "hunt.jsonl" if (path / "hunt.jsonl").is_file() else "log.jsonl"
            with path.open("rb") as lines:
                fights, bad = read_run(lines)
        except (OSError, ValueError):
            print("无法读取记录")
            failed = True
            continue
        report(fights, bad)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
