"""在独立的本机只读网页回放跑图录像。"""
import argparse
from collections import deque
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.map_service import APMAP_DIR
from bsm.lan import LanServer
from bsm.render import METERS_PER_PIXEL
from src.kibo.coverage import Coverage
from src.kibo.live_debug import DebugImages, Snapshot, SnapshotStore, metrics
from src.kibo.route import flight_zone, flight_zones
from src.kibo.terrain import approved


def recording(folder):
    return (folder / "log.jsonl").is_file() and next((folder / "frames").glob("*.jpg"), None) is not None


def rows(folder):
    # 限定到打开文件时的末尾，允许读取仍在写入的录像。
    with (folder / "log.jsonl").open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < end:
            line = stream.readline(end-stream.tell())
            if not line.endswith(b"\n"):
                break
            yield json.loads(line)


def snapshots(folder):
    tracks = {}
    coverage_path = folder / "coverage.json"
    if coverage_path.exists():
        for region, book in json.loads(coverage_path.read_text(encoding="utf8")).items():
            # 只取目标坐标。录像末尾的覆盖结论不能提前显示。
            tracks[region] = Coverage(SimpleNamespace(**p) for p in book["targets"])
    recent = deque(maxlen=5)
    flight, detour, segment = {}, None, None
    for row in rows(folder):
        if "event" in row:
            recent.append(row["event"])
        if "detour" in row:
            if row["detour"] == "选点":
                detour = row.get("detour_xy")
            elif row["detour"] in ("到达","超时","绕行受阻","无可行侧"):
                detour = None
        if row.get("type") == "flight":
            if "located_fix" in row:
                flight = row.copy()
                region = row.get("region")
                if region in tracks and region in METERS_PER_PIXEL:
                    xy = (row["x"],row["y"]) if row["located_fix"] else None
                    tracks[region].observe_bound(row["t"], xy, METERS_PER_PIXEL[region],
                        row.get("height_bound"),row.get("height"),region,approved(region),flight_zones(region))
            elif row.get("probe"):
                flight.update(probe=row.get("ctrl",False),height=row.get("height"))
        if type(row.get("frame")) is not int:
            continue
        file = folder / "frames" / f"{row['frame']:06d}.jpg"
        if not file.exists():
            continue
        frame = cv2.imdecode(np.fromfile(file,np.uint8),cv2.IMREAD_COLOR)
        if frame is None:
            continue
        region = row.get("region")
        if region != flight.get("region"):
            flight = {}
        scale = METERS_PER_PIXEL.get(region)
        xy = (row["x"],row["y"]) if row.get("located") else None
        book = tracks.get(region)
        if segment != (region,row.get("seg")):
            segment = region,row.get("seg")
            detour = None
            if book:
                book.segment_scanned.clear()
        edge = tuple(map(tuple, flight.get("edge") or ()))
        action = ("下探" if flight.get("probe") else "脱困" if detour else
                  "爬升" if flight.get("space") else "巡航" if xy else "定位中")
        progress = row.get("seg") or ""
        if row.get("target") is not None:
            progress += f" · 点 {row['target']+1}"
        yield row["t"], Snapshot(frame=frame, region=region, xy=xy, heading=row.get("heading"), scale=scale,
            action=action, progress=progress, height=flight.get("height"), bound=flight.get("height_bound"),
            trusted=flight.get("height_trusted"), zone=flight_zone(flight_zones(region),*xy) if xy else 0,
            eta=flight.get("eta_vmg"), nominal=flight.get("v_nom"), route=edge, index=1 if edge else None,
            targets=tuple(book.targets.items()) if book else (),
            scanned=frozenset(book.scanned) if book else frozenset(),
            estimated=frozenset(book.estimate.scanned) if book else frozenset(),
            segment_scanned=frozenset(book.segment_scanned) if book else frozenset(),
            taboo=tuple(((z["x"],z["y"]),z["radius_m"]) for z in flight.get("active_taboo_zones",())),
            detour=detour, logs=tuple(recent))


@lru_cache(maxsize=2)
def replay_map(region):
    if region not in METERS_PER_PIXEL:
        return None
    # 只读已有缓存。MapData 构造器会在缓存缺失时重建。
    file = APMAP_DIR / "maps" / "cache" / f"{region}_z7_d2.png"
    if file.is_file():
        image = cv2.imdecode(np.fromfile(file,np.uint8),cv2.IMREAD_COLOR)
        if image is not None:
            return SimpleNamespace(display={2:image})
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, help="录像目录，默认最近一次有画面的录像")
    parser.add_argument("--port", default=0, type=int, help="本机端口，默认自动选择")
    args = parser.parse_args()
    runs = ROOT / "user_data/runs"
    folder = args.folder or next((p for p in sorted(runs.glob("*"),reverse=True) if recording(p)), None)
    if not folder or not recording(folder):
        parser.error("找不到同时包含 log.jsonl 和 frames/*.jpg 的录像目录")
    store = SnapshotStore()
    with tempfile.TemporaryDirectory() as temp:
        server = LanServer(token_path=Path(temp)/"token.json")
        server.read_only = True
        server.debug_state = lambda: dict(metrics(store.read()), replay=True)
        server.debug_image = DebugImages(store, replay_map).get
        server.publish_state({"live_debug": True})
        server.start(args.port, "127.0.0.1")
        try:
            url = server.urls()[0].replace("/?","/recognition?")
            print(f"在本机浏览器打开 {url}\n按 Ctrl+C 结束回放", flush=True)
            while True:
                previous = None
                for t,snap in snapshots(folder):
                    if previous is not None:
                        time.sleep(max(.5,min(2.,t-previous)))
                    previous = t
                    store.publish(lambda: replace(snap,frame_time=time.time()))
                if previous is None:
                    parser.error("录像没有可解码的帧")
                time.sleep(1.)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()


if __name__ == "__main__":
    main()
