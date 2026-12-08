"""进程内大地图服务：在 ok-kibo 进程里运行 apmap 的定位线程（LiveWorker），只读截屏。

- 界面线程定期调用 `poll()` 取事件；定位线程只往事件队列里放数据，不碰界面。
- `state()` 给跑图任务用，返回和 `/api/state` 同结构的 MapState。
"""

from __future__ import annotations

import importlib.util
import logging
import sys
import time
from pathlib import Path
from threading import Lock

from src.kibo.apmap_client import MapState

APMAP_DIR = Path(__file__).resolve().parents[2] / "apmap"
SPECIAL_KIBO_MESSAGE = "附近有特殊奇波"
NOTICE_SECONDS = 8

logger = logging.getLogger(__name__)


def load_apmap():
    """把 apmap/ 加入 sys.path 并以 apmap_app 名义加载 app.py（避免与其他 app 模块重名）。"""
    if "apmap_app" in sys.modules:
        return sys.modules["apmap_app"]
    if str(APMAP_DIR) not in sys.path:
        sys.path.insert(0, str(APMAP_DIR))
    spec = importlib.util.spec_from_file_location("apmap_app", APMAP_DIR / "app.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["apmap_app"] = module
    spec.loader.exec_module(module)
    return module


class MapService:
    _instance: "MapService | None" = None

    @classmethod
    def instance(cls) -> "MapService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def running(cls) -> "MapService | None":
        return cls._instance if cls._instance and cls._instance.worker else None

    def __init__(self):
        self.worker = None
        self.maps: dict = {}
        self.fix = None
        self.region: str | None = None
        self.heading: float | None = None
        self.status = "未启动"
        self.loading: str | None = None
        self.fps = 0.0
        self.special_kibo_at = 0.0
        self.listeners = []  # 回调 (event, payload)，在界面线程里调用
        self._lock = Lock()

    # ---- 生命周期 ----
    def start(self, hz: float = 8.0):
        if self.worker is not None:
            return
        app = load_apmap()
        import cv2
        cv2.setNumThreads(2)
        self.worker = app.LiveWorker(hz, None)
        self.worker.start()
        self.status = "正在加载地图"

    def stop(self):
        if self.worker is not None:
            self.worker.stop.set()
            self.worker = None

    # ---- 事件 ----
    def poll(self):
        if self.worker is None:
            return
        for event, payload in self.worker.drain():
            if event == "pois":
                continue
            self._apply(event, payload)
            for listener in list(self.listeners):
                try:
                    listener(event, payload)
                except Exception:
                    logger.exception("地图事件回调出错")

    def _apply(self, event, payload):
        with self._lock:
            if event == "maps":
                self.maps = payload
            elif event == "loading":
                self.loading = payload
            elif event in ("status", "worker_failed"):
                self.status = payload
            elif event == "frame":
                _generation, fix, state, _elapsed, fps, heading = payload
                self.status, self.fps = state, fps
                if fix is not None:
                    self.fix, self.region = fix, fix.region
                self.heading = heading if fix is not None and state == "已定位" else None
                if state != "已定位":
                    self.fix = None if fix is None else self.fix
            elif event == "special_kibo":
                self.special_kibo_at = time.time()

    def set_region(self, region: str | None):
        """None = 自动识别区域。"""
        if self.worker is not None:
            self._generation = getattr(self, "_generation", 0) + 1
            self.worker.selection.put((self._generation, region))

    # ---- 给跑图任务 ----
    def state(self) -> MapState:
        with self._lock:
            fix = self.fix
            located = fix is not None and self.status == "已定位"
            m_per_px = None
            if fix is not None:
                from bsm.render import METERS_PER_PIXEL
                m_per_px = METERS_PER_PIXEL.get(fix.region)
            notice = SPECIAL_KIBO_MESSAGE if time.time() - self.special_kibo_at < NOTICE_SECONDS else None
            return MapState(region=fix.region if fix else None,
                            x=float(fix.x) if fix else None, y=float(fix.y) if fix else None,
                            heading=self.heading, score=float(fix.score) if fix else None,
                            fix=located, m_per_px=m_per_px, notice=notice, t=time.time())
