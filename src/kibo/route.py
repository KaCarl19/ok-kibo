"""路线模型与导航数学（纯逻辑，可离线测试）。

坐标系沿用 APbetterMap 的大地图像素坐标：x 向右、y 向下；
heading 按「0° = 地图正上方（北），顺时针增加」处理——接入真机前需用实测校准，见 docs/DESIGN.md。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Waypoint:
    x: float
    y: float
    scan: bool = True  # 到点后是否停下转一圈观察
    mount: bool = False  # 本段是否骑乘


@dataclass
class Route:
    name: str
    region: str
    waypoints: list[Waypoint] = field(default_factory=list)
    arrive_m: float = 6.0  # 到点判定半径（米）

    @classmethod
    def load(cls, path: str | Path) -> "Route":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(name=data["name"], region=data["region"],
                   waypoints=[Waypoint(**w) for w in data["waypoints"]],
                   arrive_m=float(data.get("arrive_m", 6.0)))

    def save(self, path: str | Path) -> None:
        data = {"name": self.name, "region": self.region, "arrive_m": self.arrive_m,
                "waypoints": [w.__dict__ for w in self.waypoints]}
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def bearing(x: float, y: float, tx: float, ty: float) -> float:
    """从 (x,y) 指向 (tx,ty) 的方位角，0° 朝上、顺时针。"""
    return math.degrees(math.atan2(tx - x, -(ty - y))) % 360


def angle_diff(target: float, current: float) -> float:
    """target - current，归一到 (-180, 180]；正数表示需要向右转。"""
    d = (target - current) % 360
    return d - 360 if d > 180 else d


def distance_m(x: float, y: float, tx: float, ty: float, m_per_px: float) -> float:
    return math.hypot(tx - x, ty - y) * m_per_px


@dataclass(frozen=True)
class Steer:
    turn_deg: float  # 需要转动的角度（右正）
    forward: bool  # 是否按住前进
    arrived: bool


def steer(x, y, heading, wp: Waypoint, m_per_px: float, arrive_m: float,
          align_deg: float = 25.0) -> Steer:
    """一步导航决策：先对准方向再前进，偏差过大时停下转向。"""
    if distance_m(x, y, wp.x, wp.y, m_per_px) <= arrive_m:
        return Steer(0.0, False, True)
    diff = angle_diff(bearing(x, y, wp.x, wp.y), heading)
    return Steer(diff, abs(diff) <= align_deg * 2, False)
