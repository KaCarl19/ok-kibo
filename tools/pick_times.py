"""捡蛋、捡宝箱的时间花在哪了：把一趟跑图记录拆成一处一处、一段一段，按总秒数排。只读，不写任何文件，也不打印位置和编号。
python tools/pick_times.py <跑图记录文件夹> [再一个……] [--each]

一处从「第几处宝箱／第几个蛋」那一行算到记完账，每一秒只算进一段：
  传送        开大地图到落地、认出位置（召唤不算在里面）
  叫坐骑      收奇波、长按空格、放平镜头。已经骑着的没有这一段
  起飞        骑上以后到升完。本来就骑着的，动身以前放平镜头也在这里
  路上        飞过去。路上卡住、传送脱困也算在这里
  停到上空    照定位挪到正上方、升降到该看的高度
  看有没有    低头看，换几面看。从旁边进的，是放平镜头、转过去、看旁边有没有特殊奇波
  看旁边      旁边有没有特殊奇波（只有宝箱有）。2026-12-30 起和对准叠着做，新的记录里几乎没有这一段，算在下降对准里
  下降对准    一段一段降、挪准、转半圈再看。从旁边进的，进去那一段也在这里
  下来到按完  下坐骑、站稳、认字、朝它走、按 F，宝箱还有按完看有没有要花东西的框。这中间记录里没有别的行，拆不开
  等结果      等掉落、等「获得」、关掉它
  记账        记完结果以前站着的：登记脚下的地面
  宝箱怪      跳出来以后走开、看它是不是特殊的
  没成重来    头一回没成以后的全部，连传送、再飞、再看
到没到上空，记录里没有写明，照「第一步减去等停稳的那一下」推，差不过一秒。"""
import argparse
import json
import re
import sys
from collections import Counter, namedtuple
from pathlib import Path
from statistics import median

SETTLE_S = .7            # 到了以后先等这么久才写第一步（egg_pick.CALM_S）
PHASES = ("传送", "叫坐骑", "起飞", "路上", "停到上空", "看有没有", "看旁边", "下降对准", "下来到按完", "等结果", "记账", "宝箱怪", "没成重来")
START = re.compile(r"(?:^|\s)((?:补 )?第 \d+/\d+ (?:处宝箱|个蛋))(，再试一次)?$")
DONE = re.compile(r"^捡(?:宝箱|蛋)：((?:补 )?第 \d+/\d+ [处个])，(.*)$")
STEPS = re.compile(r"^分步计时（秒）(?!独立)(\S+) (.*)$")
PRESSED = re.compile(r"^(?:chest|egg)_\w+_f\d+$")
SAID = ("开了", "捡到", "今天没有", "是宝箱怪", "没看清", "没开成", "没去开", "没捡成")

Spot = namedtuple("Spot", "label result spent tries transfers seen")         # spent：{哪一段: 秒}；transfers：[{开图: 秒, …}]；seen：低头看了几眼


def rows(path):
    """一趟的记录，一行一个。坏行、没写完的最后一行跳过。"""
    path = Path(path)
    with open(path / "log.jsonl" if path.is_dir() else path, encoding="utf8") as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("t"), (int, float)):
                yield row


class _One:
    """正在走的这一处。now 是现在算进哪一段，since 从什么时候起。"""

    def __init__(self, label, t):
        self.label, self.now, self.since = label, "叫坐骑", t
        self.spent, self.tries, self.transfers, self.seen = Counter(), 1, [], 0
        self.called = False                                                # 这一处叫过坐骑
        self.off = self.over = self.pressed = self.booked = False          # 起步了、到上空了、按过 F 了、记完账了
        self.tick = self.look = self.step = t                              # 最近一次报进度、低头看、挪一步

    def cut(self, phase, t):
        """到 t 为止算进现在这一段，往后算 phase。没成重来的一直算到底。"""
        t = max(t, self.since)
        if self.now == "叫坐骑" and not self.called:              # 本来就骑着，只放平了镜头
            self.now = "起飞"
        self.spent[self.now] += t - self.since
        self.since = t
        if self.now != "没成重来":
            self.now = phase

    def feed(self, row):
        t, event = row["t"], row.get("event") or ""
        if steps := STEPS.match(event):
            cost = {name: float(value) for name, value in re.findall(r"(\S+?)=(\d+(?:\.\d+)?)", steps[2])}
            self.transfers.append(cost)
            if not self.off and self.now == "叫坐骑":           # 传送完才写这一行：前面这一段其实是传送
                self.now, self.called = "传送", "召唤" in cost
                self.cut("叫坐骑", t - cost.get("召唤", 0.))
                self.cut("起飞", t)
                self.off = True
        elif event.startswith(("长按空格召唤坐骑", "连续跳跃 ")):
            self.called = True
        elif not self.over and event == "起飞爬升开始":
            if self.now == "路上" and t - self.since < 1.:       # 起飞以前先报了一次进度
                self.now = "起飞"
            self.cut("起飞", t)
            self.off = True
        elif not self.over and event == "起飞爬升结束":
            self.cut("路上", t)
        elif "frame" in row and "target" in row:                # 导航报进度：骑上了，在飞
            if not self.over:
                if self.now in ("叫坐骑", "起飞"):
                    self.cut("路上", t)
                self.off, self.tick = True, t
        elif "chest_step" in row or "egg_step" in row:
            if not self.over:
                self.cut("停到上空", max(self.tick, t - SETTLE_S))
                self.over = True
            self.step = t
        elif "chest_says" in row:
            self.seen += 1
            if self.now in ("停到上空", "路上"):
                self.cut("看有没有", self.step if self.over else t)
                self.over = True
            self.look = t
        elif "chest_foot" in row:
            self.cut("看旁边", self.look)
            self.cut("下降对准", t)
        elif "chest_side" in row or "egg_aim" in row:
            if self.now == "停到上空":
                self.cut("看有没有", self.step)
            if self.now != "下降对准":
                self.cut("下降对准", t)
            self.look = t
        elif "chest_aim" in row:
            self.look = t
        elif PRESSED.match(str(row.get("still") or "")):
            if not self.pressed:
                self.cut("下来到按完", self.look)
                self.pressed = True
            self.cut("等结果", t)
        elif row.get("ground_start") is True and self.over:
            self.cut("记账", t)
        elif "chest_done" in row or "egg_done" in row:
            self.cut("宝箱怪", t)
            self.booked = True

    def again(self, t):
        self.tries += 1
        self.cut("没成重来", t)

    def done(self, said, t):
        if self.booked and self.now == "宝箱怪" and "宝箱怪" not in said:
            self.now = "记账"
        self.cut("", t)
        result = next((word for word in SAID if said.startswith(word)), "没成")
        return Spot(self.label, result, {k: v for k, v in self.spent.items() if v > 0.}, self.tries, self.transfers, self.seen)


def split(log):
    """(走完的每一处 [Spot], 全程几秒)。走到一半停下的那一处不算。"""
    spots, one, end = [], None, 0.
    for row in log:
        t, event = row["t"], row.get("event") or ""
        end = max(end, t)
        if start := START.search(event):
            if one is not None and one.label == start[1]:       # 没飞到、没看清、没开成，再来一回
                one.again(t)
            else:
                one = _One(start[1], t)
        elif one is None:
            continue
        elif (said := DONE.match(event)) and one.label.startswith(said[1]):
            spots.append(one.done(said[2], t))
            one = None
        else:
            one.feed(row)
    return spots, end


def table(spots, whole):
    """[(哪一段, 几处有, 中位秒, 总秒, 占全程)]，总秒多的在前。最后一行是一处一处以外的。"""
    if not whole:
        return []
    lines = []
    for phase in PHASES:
        values = [spot.spent[phase] for spot in spots if phase in spot.spent]
        if values:
            lines.append((phase, len(values), median(values), sum(values), sum(values) / whole))
    lines.sort(key=lambda line: -line[3])
    rest = whole - sum(line[3] for line in lines)
    return [*lines, ("别的", len(spots), 0., rest, rest / whole)]


def show(name, spots, whole, each=False):
    print(f"\n== {name}：{len(spots)} 处，{whole:.0f} 秒")
    if not spots:
        return
    print("  段\t几处\t中位\t总秒\t占比")
    for phase, count, mid, total, share in table(spots, whole):
        print(f"  {phase}\t{count}\t{mid:.1f}\t{total:.1f}\t{share:.1%}")
    print("  结果\t几处\t中位\t总秒")
    for result, _ in Counter(spot.result for spot in spots).most_common():
        values = [sum(spot.spent.values()) for spot in spots if spot.result == result]
        print(f"  {result}\t{len(values)}\t{median(values):.1f}\t{sum(values):.1f}")
    again = [spot for spot in spots if spot.tries > 1]
    print(f"  再来过的 {len(again)} 处，后来成了的 {sum(spot.result in ('开了', '捡到', '是宝箱怪') for spot in again)} 处，看清今天没有的 {sum(spot.result == '今天没有' for spot in again)} 处")
    costs = [cost for spot in spots for cost in spot.transfers]
    if costs:
        parts = [(part, [cost[part] for cost in costs if part in cost]) for part in dict.fromkeys(part for cost in costs for part in cost)]
        print(f"  传送 {len(costs)} 次，每次中位（总）：" + "，".join(f"{part} {median(v):.1f}（{sum(v):.0f}）" for part, v in parts))
    if each:
        for spot in spots:
            print(f"  {spot.label}\t{spot.result}\t{sum(spot.spent.values()):.0f} 秒，看 {spot.seen} 眼：" + "，".join(f"{p} {spot.spent[p]:.1f}" for p in PHASES if p in spot.spent))


def main(argv=None):
    parser = argparse.ArgumentParser(description="捡蛋、捡宝箱的时间花在哪了")
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--each", action="store_true", help="一处一行也列出来")
    args = parser.parse_args(argv)
    every, length = [], 0.
    for run in args.runs:
        spots, whole = split(rows(run))
        show(run.name, spots, whole, args.each)
        every, length = every + spots, length + whole
    if len(args.runs) > 1:
        show("合起来", every, length)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    main()
