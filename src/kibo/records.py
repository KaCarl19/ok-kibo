"""特殊奇波发现记录：user_data/kibo_records.jsonl（只存本地，不提交）。"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING = timezone(timedelta(hours=8))
DEFAULT_PATH = Path("user_data") / "kibo_records.jsonl"
# 同一位置短时间内的重复提示只记一次
DEDUP_SECONDS = 60
DEDUP_PX = 40


@dataclass
class KiboRecord:
    time_bj: str
    region: str | None
    x: float | None
    y: float | None
    route: str | None
    source: str  # "apmap_notice" / "screen" 等
    note: str = ""
    screenshot: str = ""


class RecordBook:
    def __init__(self, path: str | Path = DEFAULT_PATH):
        self.path = Path(path)
        self._recent: list[tuple[float, float | None, float | None]] = []

    def is_duplicate(self, x, y, now: float) -> bool:
        self._recent = [r for r in self._recent if now - r[0] < DEDUP_SECONDS]
        for _, rx, ry in self._recent:
            if x is None or rx is None or (abs(rx - x) <= DEDUP_PX and abs(ry - y) <= DEDUP_PX):
                return True
        return False

    def add(self, region, x, y, route, source, note="", screenshot="", now: float | None = None):
        now = time.time() if now is None else now
        if self.is_duplicate(x, y, now):
            return None
        self._recent.append((now, x, y))
        record = KiboRecord(datetime.fromtimestamp(now, BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                            region, x, y, route, source, note, screenshot)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
        return record

    def all(self) -> list[KiboRecord]:
        if not self.path.exists():
            return []
        return [KiboRecord(**json.loads(line)) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
