"""共建报告只接收界面上的定位状态，不读磁盘或主动请求画面。"""
from dataclasses import asdict, dataclass
import json
import re
import time

SERVERS = ("不提供", "国服", "日服", "繁中服", "其他")
SIZES = ("不提供", "720p", "900p", "1080p", "1440p", "2160p", "其他")
REGIONS = {"xysg": "新芽山谷", "fls": "弗利斯城邦"}
GAP_SECONDS = 3


def is_beta(version):
    return isinstance(version, str) and bool(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-beta\.[1-9][0-9]*", version))


@dataclass
class Totals:
    事件数: int = 0
    已定位: int = 0
    丢失次数: int = 0
    同区恢复次数: int = 0
    恢复总毫秒: int = 0
    最长恢复毫秒: int = 0


class Session:
    """仅在玩家本次同意期间存在。断流和跨区不算同区恢复。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.groups = {}
        self.last = self.lost = self.region = self.generation = None
        self.breaks = 0

    def interrupt(self):
        if self.last is not None:
            self.breaks += 1
        self.last = self.lost = self.region = self.generation = None

    def observe(self, generation, region, fixed):
        now = self.clock()
        if self.last is not None and (generation != self.generation or not 0 <= now - self.last <= GAP_SECONDS):
            self.interrupt()
        self.generation, self.last = generation, now
        if fixed:
            current = REGIONS.get(region, "其他区域")
            if self.lost is not None and current == self.region and current != "其他区域":
                row = self.groups[current]
                duration = round((now - self.lost) * 1000)
                row.同区恢复次数 += 1
                row.恢复总毫秒 += duration
                row.最长恢复毫秒 = max(row.最长恢复毫秒, duration)
            self.region, self.lost = current, None
        row = self.groups.setdefault(self.region or "首次定位前", Totals())
        row.事件数 += 1
        if fixed:
            row.已定位 += 1
        elif self.region and self.lost is None:
            self.lost = now
            row.丢失次数 += 1

    def report(self, version, server, size):
        if not is_beta(version) or server not in SERVERS or size not in SIZES:
            raise ValueError("报告选项无效")
        if not self.groups:
            raise ValueError("尚无定位事件")
        return json.dumps({
            "格式": "ok-kibo-map-v1", "版本": version, "区服": server,
            "分辨率档位": size, "观测中断次数": self.breaks,
            "区域统计": {key: asdict(row) for key, row in self.groups.items()},
        }, ensure_ascii=False, indent=2)
