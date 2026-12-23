"""拿实机整屏截图核对认屏幕：每张图认成哪一屏、把握多少，最后列出认错的。只读图片，不碰游戏和软件。

    .venv/Scripts/python.exe -X utf8 tools/check_scene_samples.py                 全部核对一遍
    .venv/Scripts/python.exe -X utf8 tools/check_scene_samples.py tier_ home_     只看名字这样开头的
    加 --fresh：识字重新做一遍，不用上次存下来的
    加 --why：连依据了哪些字一起打印（只有词表里的词，没有画面原文）

截图在 user_data/scene_samples/*.png，画面里有玩家名和 UID，只留本机；识字结果存在同一个文件夹的 words.json，也不能带出去。
第一次每张识字一到两秒，识一张存一张，中途停了下次接着来；之后只有新图、换过的图才重新识。
小地图、骑乘、加载这些像素检查，它们的代码（CHECKS）改过就自动重做，十几秒；什么都没变时不到一秒。
文件名就是内容，该认成哪一屏写在下面的 WANT，新加的图照着起名就行；对不上任何一行的照样认，只是单独列出来，不算对也不算错。
大地图和等级面板另外核对读出来的是第几档、哪几档锁着。有认错的，退出码是 1。
"""
from __future__ import annotations

import os

if __name__ == "__main__":      # 要赶在 numpy 载入之前，不然它会开满所有核
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"

import argparse
import json
import logging
import sys
import zlib
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from src.kibo.channel import scenes as s  # noqa: E402
from src.kibo.channel import tier  # noqa: E402
from src.kibo.channel.pages import Look, Word, paper, recognise  # noqa: E402

HOME = ROOT / "user_data" / "scene_samples"
# 像素检查写在这几个文件里，做哪几样写在这个工具里
CHECKS = ("src/kibo/channel/pages.py", "src/kibo/mounts.py", "src/tasks/KiboRouteTask.py", "apmap/bsm/calibrate.py", "apmap/bsm/locator.py",
          "apmap/bsm/mount.py", "tools/check_scene_samples.py")
# 文件名怎么开头 → 该认成哪一屏。从上往下，先对上的算
WANT = (("world_from_home1", "loading"), ("world_map", "world_map"), ("world_walk", "world_walk"), ("kibo_after_filter", "world_walk"),
        ("world_after", "world_ride"), ("world_flying", "world_ride"), ("world_from_home2", "world_ride"), ("ride_", "world_ride"),
        ("after_hero", "world_ride"), ("after_", "menu"), ("menu", "menu"),
        ("bag", "bag"), ("hero", "hero"), ("team", "team"),
        ("kibo_filter_closed", "kibo_house"), ("kibo_filter", "kibo_filter"), ("kibo_release", "kibo_release"), ("kibo_", "kibo_house"),
        ("tier_panel", "difficulty"), ("tier_", "map"), ("map_", "map"), ("k1_filter", "map_filter"), ("k1_", "map"),
        ("home_enter", "home_enter"), ("home_exit", "home_exit"), ("home_hub", "home_hub"), ("home_after_building", "home_hub"),
        ("home_after_manage", "home_hub"), ("home_kibo_manage", "home_manage"), ("home_building_detail", "home_detail"),
        ("home_building", "home_building"), ("home_after_detail", "home_building"), ("home_hud", "home"), ("home_idle", "home"),
        ("home_loading", "loading"), ("home_arrive", "loading"), ("home_leave", "loading"))
# 大地图上写的是第几档
TIERS = {"map_open": 5, "map_xysg_restored": 5, "map_fls_tier": 5, "tier_confirm": 4, "tier_confirm2": 4, "tier_back_v": 5, "tier_back_v2": 5}
# 等级面板：选中第几档，它是不是现在这一档，看得到的里面哪几档能选、哪几档锁着
PANELS = {"tier_panel": (5, tier.NOW, (3, 4, 5), (6, 7)), "tier_panel_iv": (4, tier.FREE, (2, 3, 4, 5), (6,)),
          "tier_panel_from_iv": (4, tier.NOW, (2, 3, 4, 5), (6,)), "tier_panel_v_again": (5, tier.FREE, (3, 4, 5), (6, 7))}


def step_aside():
    """降到最低优先级，只用最后几个核：游戏多半在同一台电脑上开着。"""
    try:
        import psutil
        me, cores = psutil.Process(), list(range(psutil.cpu_count()))
        me.nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)
        me.cpu_affinity(cores[-6:])
    except Exception as error:
        print(f"没能降低优先级：{error}")


def load(path):
    """打不开返回 None。"""
    data = np.fromfile(path, np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


class Eyes:
    """和软件里一样的眼睛：同一个识字引擎，同样的像素检查。用到了才载入。"""
    engine = None

    def __init__(self):
        import src.kibo.map_service  # noqa: F401  它会把 bsm 的位置加进搜索路径
        from bsm.calibrate import detect_minimap
        from bsm.mount import detect_mount_state
        from src.kibo.mounts import wheel_open
        from src.tasks.KiboRouteTask import KiboRouteTask as task
        self.minimap, self.mount = detect_minimap, detect_mount_state
        self.signs = {"加载": lambda frame: task._loading_screen(frame) or paper(frame), "传送面板": task._panel_visible, "首领血条": task._boss_bar,
                      "轮盘": wheel_open}

    def words(self, frame):
        """识字：[(文字, 中心 x, 中心 y)]，0–1。"""
        if self.engine is None:
            from onnxocr.onnx_paddleocr import ONNXPaddleOcr
            quiet = logging.getLogger("check_scene_samples")
            quiet.setLevel(logging.ERROR)
            self.engine = ONNXPaddleOcr(use_angle_cls=False, use_npu=False, use_openvino=True, logger=quiet)
        h, w = frame.shape[:2]
        rows = [(at, text.strip()) for at, (text, sure) in self.engine.ocr(frame, cls=False)[0] or () if sure >= .2]
        return [(text, round((at[0][0] + at[2][0]) / 2 / w, 4), round((at[0][1] + at[2][1]) / 2 / h, 4)) for at, text in rows if text]

    def checks(self, frame):
        """像素检查。"""
        mount = self.mount(frame)
        return {"minimap": self.minimap(frame) is not None, "mounted": None if mount is None else bool(mount.mounted),
                "signs": [name for name, check in self.signs.items() if check(frame)]}


def looks(paths, fresh=False, read=True):
    """每张图的观察：(文件名, Look)，图打不开时是 None。没变过的直接用存下来的；read 为假时只用存下来的，没识过的跳过。"""
    store, eyes, code = HOME / "words.json", None, zlib.crc32(b"".join((ROOT / name).read_bytes() for name in CHECKS))
    try:
        saved = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    for path in paths:
        stamp = f"{path.stat().st_size}-{path.stat().st_mtime_ns}"
        row = saved.get(path.stem)
        known = row is not None and row["stamp"] == stamp and not fresh
        if not known and not read:
            continue
        if read and not (known and row.get("code") == code):
            frame = load(path)
            if frame is None:
                yield path.stem, None
                continue
            eyes = eyes or Eyes()
            row = saved[path.stem] = {"stamp": stamp, "code": code, "words": row["words"] if known else eyes.words(frame), **eyes.checks(frame)}
            store.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8", newline="\n")
        yield path.stem, Look(tuple(Word(*word) for word in row["words"]), row["minimap"], row["mounted"], signs=frozenset(row["signs"]))


def check(name, look):
    """（认成了什么, 另外读到的, 哪里不对）。认对了是空串，没写该认成什么的是 None。"""
    seen, more = recognise(look), ""
    want = next((scene for start, scene in WANT if name.startswith(start)), None)
    wrong = None if want is None else "" if seen.scene == want else f"该是「{s.SCENES[want].name}」"
    if name in TIERS and seen.scene == "map":
        more = f"，第 {seen.tier} 档" if seen.tier else "，读不出第几档"
        wrong = wrong or ("" if seen.tier == TIERS[name] else f"该是第 {TIERS[name]} 档")
    if name in PANELS and seen.scene == "difficulty":
        panel = tier.read_panel(look, load(HOME / f"{name}.png"))
        got = panel and (panel.middle, panel.state, *(tuple(level for level, kind in panel.kinds if kind == want) for want in (tier.OPEN, tier.LOCK)))
        more = f"，选中第 {got[0]} 档，{got[1]}，能选 {got[2]}，锁着 {got[3]}" if got else "，看不清小球"
        wrong = wrong or ("" if got == PANELS[name] else f"该是 {PANELS[name]}")
    return seen, more, wrong


def main():
    parser = argparse.ArgumentParser(description="拿实机整屏截图核对认屏幕")
    parser.add_argument("names", nargs="*", help="只看名字这样开头的")
    parser.add_argument("--fresh", action="store_true", help="识字重新做一遍")
    parser.add_argument("--why", action="store_true", help="打印依据")
    args = parser.parse_args()
    paths = sorted(path for path in HOME.glob("*.png") if not args.names or path.stem.startswith(tuple(args.names)))
    if not paths:
        print(f"{HOME} 里没有对得上的截图")
        return 1
    step_aside()
    bad, open_ = [], []
    for name, look in looks(paths, args.fresh):
        if look is None:
            print(f"{name:22} → 打不开")
            bad.append(f"{name}：打不开，图坏了")
            continue
        seen, more, wrong = check(name, look)
        print(f"{name:22} → {seen.name}（{seen.scene}），把握 {seen.sure:.1f}{more}{'  ← ' + wrong if wrong else ''}", flush=True)
        if args.why:
            print(f"{'':25}依据：{'、'.join(seen.words) or '没有'}")
        if wrong is None:
            open_.append(name)
        elif wrong:
            bad.append(f"{name}：认成「{seen.name}」，{wrong}")
    print(f"\n一共 {len(paths)} 张，认对 {len(paths) - len(bad) - len(open_)} 张，认错 {len(bad)} 张。", *bad, sep="\n")
    if open_:
        print(f"另有 {len(open_)} 张没写该认成哪一屏：{'、'.join(open_)}")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
