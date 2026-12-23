"""离线比较同一录像帧在四档分辨率下的识别结果。只保存帧名和汇总数字。"""
import argparse
from collections import Counter, defaultdict
from contextlib import chdir
from dataclasses import dataclass, field
import json
import logging
import math
from pathlib import Path
import re
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from bsm import special_kibo
from bsm.calibrate import crop_roi, prior_circle, roi_bounds
from bsm.heading import estimate_heading
from bsm.imageio import atomic_write, imread_any
from bsm.locator import Matcher, SCALES, eligible, minimap_visible
from bsm.mapdata import MapData, REGIONS
from bsm.render import METERS_PER_PIXEL
from src.kibo import camera_check, susu, teleport
from src.kibo import screen_marker

RUNS = ROOT / "user_data/runs"
OUTPUT = ROOT / "user_data/eval_resolution"
BASE = (1920, 1080)
SIZES = (BASE, (1280, 720), (1600, 900), (2560, 1440))
# 冷启动全图搜索和三块 OCR 显著慢于其他项目，使用同一组均匀子样本。
SLOW_LIMIT = 36
LIMIT_SECONDS = 900


def dimensions(size):
    return "×".join(map(str, size))


def uniform(items, limit):
    n = min(len(items), limit)
    if n < 2:
        return [items[len(items)//2]] if n else []
    return [items[round(i*(len(items)-1)/(n-1))] for i in range(n)]


def select_frames(maximum):
    runs = {}
    for folder in sorted(RUNS.glob("*/frames"), reverse=True):
        if not re.fullmatch(r"\d{8}_\d{6}", folder.parent.name):
            continue
        files = sorted(p.name for p in folder.iterdir()
                       if re.fullmatch(r"\d+\.(?:jpg|jpeg|png)", p.name, re.I))
        if files:
            runs[folder.parent.name] = uniform(sorted(files, key=lambda s: int(Path(s).stem)), maximum)
        if len(runs) == 3:
            break
    return runs


def resize(frame, size):
    if frame.shape[1::-1] == size:
        return frame
    method = cv2.INTER_AREA if size[0] < frame.shape[1] else cv2.INTER_CUBIC
    return cv2.resize(frame, size, interpolation=method)


def local_atlases():
    # MapData 的常规构造器会在坏缓存时重建，回放只打开已有缓存。
    maps = {}
    cache = ROOT / "apmap/maps/cache"
    for region in REGIONS:
        if not (cache / f"{region}_z7_d2.png").is_file():
            continue
        atlas = MapData.__new__(MapData)
        atlas.region, atlas.cache = region, cache
        atlas.tiles = cache.parent / "tiles" / region
        atlas._load_cache()
        maps[region] = atlas
    if not maps:
        raise ValueError("没有可读的地图缓存")
    return maps


def load_ocr():
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
    logger = logging.getLogger("回放文字识别")
    logger.setLevel(logging.ERROR)
    # 推理库会在 cwd 写编译缓存，不与正在运行的 ok 共用。
    with chdir(OUTPUT):
        return ONNXPaddleOcr(use_openvino=True, use_npu=False, use_angle_cls=False, logger=logger)


def read_text(engine, frame, left, top, right, bottom):
    h, w = frame.shape[:2]
    x, y = round(left*w), round(top*h)
    roi = frame[y:y+round((bottom-top)*h), x:x+round((right-left)*w)]
    lines = engine.ocr(roi)[0]
    return "".join(word for _, (word, confidence) in lines if confidence >= .2)


class ReplayDeadline(Exception):
    """耗时配准中止时丢弃本帧的整组比较。"""


def transfer_icon(frame, maps, points, deadline=math.inf):
    # 单帧没有航线目的地，取配准中心最近的合法传送点，用点位 ID 核对同一图标。
    best = None
    for region, atlas in maps.items():
        if time.monotonic() >= deadline:
            raise ReplayDeadline
        match = teleport.register_global(frame, atlas)
        if match and (best is None or match[2] > best[0]):
            best = match[2], region, match[0], match[1]
    if best:
        _, region, scale, center = best
        point = teleport.nearest_transfer(points, region, *center, max_m=math.inf)
        if point:
            h, w = frame.shape[:2]
            x, y = teleport.world_to_screen((point.x, point.y), center, scale, (w, h))
            if .08 <= x/w <= .665 and .08 <= y/h <= .92:
                return point.sid, x/w*BASE[0], y/h*BASE[1]
    return None


def observe(frame, template, matcher, engine, slow):
    circle = prior_circle(*frame.shape[1::-1])
    mini = crop_roi(frame, roi_bounds(*circle))
    result = {
        "地平线": camera_check.horizon(frame).row,
        "视角偏航": camera_check.yaw_offset(frame),
        "画面特殊奇波": screen_marker.marker(frame, template, minimap_circle=circle) is not None,
        "小地图特殊奇波": bool(special_kibo.detect(mini, template)),
    }
    if slow:
        fix = matcher.global_search(mini, SCALES) if minimap_visible(mini) else None
        result["小地图定位"] = (fix.region, fix.x, fix.y) if eligible(fix) else None
        result["定位朝向"] = estimate_heading(mini) if result["小地图定位"] else None
        if engine is not None:
            title = read_text(engine, frame, 0, 0, .25, .085)
            result["地图标题"] = (teleport.map_header(title, "")
                              or teleport.map_header(title, read_text(engine, frame, .68, 0, 1, .17)))
            hint = read_text(engine, frame, .7, .5, 1, .85)
            result["起飞提示"] = "起飞" in hint and not any(k in hint for k in ("不能起飞", "无法起飞"))
    return result


# 布尔判定统计全帧；数值一致率的分母是至少一侧有值的帧。
TOLERANCES = {"小地图定位": (2., "米"), "定位朝向": (5., "度"),
              "传送点投影": (4., "1080p像素"), "传送点盲查": (4., "1080p像素"),
              "地平线": (.02, "屏高比例"), "视角偏航": (5., "度")}
METRICS = ("小地图定位", "定位朝向", "地图标题", "起飞提示", "传送点投影",
           "地平线", "视角偏航", "画面特殊奇波", "小地图特殊奇波")


def difference(name, a, b):
    if name in ("小地图定位", "传送点投影", "传送点盲查"):
        if a[0] != b[0]:
            return None
        factor = METERS_PER_PIXEL[a[0]] if name == "小地图定位" else 1.
        return math.dist(a[1:], b[1:]) * factor
    if name in ("定位朝向", "视角偏航"):
        return abs(math.remainder(a-b, 360))
    return abs(a-b)


@dataclass
class Counts:
    total: int = 0
    reference: int = 0
    present: int = 0
    both: int = 0
    agree: int = 0
    errors: list = field(default_factory=list)

    def add(self, name, a, b):
        self.total += 1
        numeric = name in TOLERANCES
        ref, hit = (a is not None, b is not None) if numeric else (bool(a), bool(b))
        self.reference += ref
        self.present += hit
        self.both += ref and hit
        if not numeric:
            self.agree += a == b
        elif ref and hit:
            error = difference(name, a, b)
            if error is not None:
                self.errors.append(error)
                self.agree += error <= TOLERANCES[name][0]

    def summary(self, name):
        denominator = self.reference + self.present - self.both if name in TOLERANCES else self.total
        return dict(n=self.total, reference_hits=self.reference, hits=self.present, both=self.both,
                    agreed=self.agree, denominator=denominator,
                    agreement=self.agree/denominator if denominator else None,
                    failure_rate=(1-self.present/self.total if name == "小地图定位" and self.total else None),
                    error_pairs=len(self.errors),
                    mean_error=float(np.mean(self.errors)) if self.errors else None,
                    p95_error=float(np.percentile(self.errors, 95)) if self.errors else None)


def blind_transfer_checks(report, maps, points, deadline):
    """独立抽查地图配准；即便标题文字全都读不到，也能测到配准器本身。"""
    cells = defaultdict(lambda: defaultdict(Counts))
    tested = defaultdict(list)
    selections = {run: uniform(names, 3) for run, names in report["processed"].items()}
    try:
        for index in range(3):
            for run, names in selections.items():
                if index >= len(names):
                    continue
                name = names[index]
                image = imread_any(RUNS / run / "frames" / name)
                if image is None:
                    continue
                source = dimensions(image.shape[1::-1])
                base = resize(image, BASE)
                hits = {size: transfer_icon(resize(base, size), maps, points, deadline) for size in SIZES}
                for size in SIZES:
                    cells[source][dimensions(size)].add("传送点盲查", hits[BASE], hits[size])
                tested[run].append(name)
    except ReplayDeadline:
        report["notes"].append("盲查已到时间预算，只汇总完成四档比较的帧")
    for source, sizes in report["tables"].items():
        for size, metrics in sizes.items():
            metrics["传送点盲查"] = cells[source][size].summary("传送点盲查")
    report["blind_transfer_frames"] = dict(tested)


def evaluate(runs, start):
    maps = local_atlases()
    points = susu.load()
    matcher = Matcher(maps)
    template = special_kibo.load_template()
    notes = []
    try:
        engine = load_ocr()
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        engine = None
        notes.append(f"文字识别初始化失败，跳过地图标题和起飞提示：{exc}")
    slow_frames = {run: set(uniform(names, SLOW_LIMIT)) for run, names in runs.items()}
    counts = defaultdict(lambda: defaultdict(lambda: defaultdict(Counts)))
    source_counts = Counter()
    processed = defaultdict(list)
    invalid = Counter()
    deadline = start + LIMIT_SECONDS-20
    # 逐 run 轮流处理，所有分辨率在同一帧上成组比较。
    for index in range(max(map(len, runs.values()))):
        for run, names in runs.items():
            if index >= len(names):
                continue
            if time.monotonic() >= deadline:
                notes.append("已到时间预算，表中只包含完成四档比较的帧")
                break
            name = names[index]
            image = imread_any(RUNS / run / "frames" / name)
            if image is None:
                invalid["解码失败"] += 1
                continue
            h, w = image.shape[:2]
            if w*9 != h*16:
                invalid["非16:9"] += 1
                continue
            source = dimensions((w, h))
            baseline = resize(image, BASE)
            slow = name in slow_frames[run]
            results = {}
            for size in SIZES:
                frame = resize(baseline, size)
                results[size] = observe(frame, template, matcher, engine, slow)
            # 任意一档识别到地图都对四档跑配准。独立盲查覆盖标题全部漏读的情况。
            if slow and any(r.get("地图标题") for r in results.values()):
                try:
                    for size, result in results.items():
                        result["传送点投影"] = transfer_icon(resize(baseline, size), maps, points, deadline)
                except ReplayDeadline:
                    notes.append("地图配准已到时间预算，舍弃未完成的四档比较")
                    break
            for size, result in results.items():
                cells = counts[source][dimensions(size)]
                for metric, value in result.items():
                    cells[metric].add(metric, results[BASE][metric], value)
            processed[run].append(name)
            source_counts[source] += 1
        else:
            continue
        break
    tables = {src: {size: {name: cells[name].summary(name) for name in METRICS}
                    for size, cells in sizes.items()} for src, sizes in counts.items()}
    report = dict(selected=runs, processed=processed, source_counts=source_counts, skipped=invalid,
                slow_limit_per_run=SLOW_LIMIT, thresholds=TOLERANCES, notes=notes,
                baseline="原图为1920×1080时直接使用；其他16:9来源先重采样为1080p代理，按源尺寸分别统计",
                comparison="布尔项按全帧计一致；数值项以至少一档有值为分母，只在同区或同点位的有效对计算误差。",
                locator="默认桌面 HUD 圆，检查可见性后对已有地图作独立单帧全局搜索，按 eligible 接受，成功后读朝向。",
                ocr="本地 ONNX OCR，按任务相对 ROI 检查地图标题及起飞关键词；命中数是语义判定为真的帧数。",
                kibo="画面标记按模板和内置距离数字检测，小地图按特殊图标模板检测；未使用时序报警。",
                teleport="任一档识别到地图时对四档配准；另对每次录像均匀抽最多三帧独立盲查。比较同一传送点的投影。",
                tables=tables)
    before_blind = time.monotonic()
    blind_transfer_checks(report, maps, points, start + LIMIT_SECONDS-20)
    report["elapsed_seconds"] = round(time.monotonic()-start, 2)
    report["timing"] = {"主回放秒": round(before_blind-start, 2),
                        "补充盲查秒": round(time.monotonic()-before_blind, 2)}
    return report


def display(report):
    for source, sizes in report["tables"].items():
        kind = "原生" if source == dimensions(BASE) else "代理"
        print(f"源图 {source}，1080p {kind}基线，共 {report['source_counts'][source]} 帧")
        print("分辨率 | 项目 | 样本 | 基线/本档命中 | 一致/分母 | 一致率 | 定位失败率 | 平均误差 / P95")
        for size, metrics in sizes.items():
            for name, v in metrics.items():
                rate = "—" if v["agreement"] is None else f"{v['agreement']:.1%}"
                fail = "—" if v["failure_rate"] is None else f"{v['failure_rate']:.1%}"
                error = "—" if not v["error_pairs"] else (
                    f"{v['mean_error']:.4f} / {v['p95_error']:.4f} {TOLERANCES[name][1]}")
                print(f"{size} | {name} | {v['n']} | {v['reference_hits']}/{v['hits']} | "
                      f"{v['agreed']}/{v['denominator']} | {rate} | {fail} | {error}")
    for note in report["notes"]:
        print(note)
    print(f"耗时 {report['elapsed_seconds']} 秒。报告 {OUTPUT / 'report.json'}")


def marker_paths(previous):
    """只看图片文件头选取原尺寸帧；先冻结文件清单，不追随运行中的录像。"""
    from PIL import Image
    paths = {RUNS / run / "frames" / name for run, names in previous["processed"].items()
             for name in names if re.fullmatch(r"\d{8}_\d{6}", run)
             and re.fullmatch(r"\d+\.(?:png|jpe?g)", name, re.I)}
    candidates = set(RUNS.glob("*/probe_*.jpg"))
    for run in RUNS.glob("2026121*"):
        candidates.update(p for p in run.rglob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
    for path in candidates:
        with Image.open(path) as image:
            if image.size == BASE:
                paths.add(path)
    return sorted(paths)


def marker_eval(paths, labels=None):
    template = special_kibo.load_template()
    rows = defaultdict(lambda: [[0, 0, 0, 0] for _ in SIZES])
    for path in paths:
        frame = imread_any(path)
        if frame is None:
            raise ValueError("清单中有不可读帧")
        source = dimensions(frame.shape[1::-1])
        base = resize(frame, BASE)
        reference = screen_marker.marker(base, template, minimap_circle=prior_circle(*BASE))
        if labels is not None:
            labels.append({"frame": path.relative_to(RUNS).as_posix(), "source": source,
                           "positive_1080p": reference is not None, "compared": {}})
        for i, size in enumerate(SIZES):
            result = screen_marker.marker(resize(base, size), template, minimap_circle=prior_circle(*size))
            if size == BASE and reference != result:
                raise AssertionError("1080p 检测结果变化")
            if labels is not None:
                near = bool(reference and result and abs(reference[0] - result[0])*BASE[0] <= 20)
                labels[-1]["compared"][str(size[1])] = {
                    "hit": result is not None, "same_column": near,
                    "same_column_and_meters": near and reference[1] == result[1]}
            cell = rows[source][i]
            for j, value in enumerate((True, reference is not None, reference is not None and result is not None,
                                       reference is None and result is not None)):
                cell[j] += value
    return dict(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--marker-only", action="store_true", help="仅核对奇波标记，使用第 61 次回放清单和原尺寸图")
    parser.add_argument("--manifest", type=Path, help="本地复验用的帧名清单；不存在时创建")
    parser.add_argument("--labels", type=Path, help="输出本地 1080p 基线标签；不包含图像")
    parser.add_argument("--max-frames", type=int, default=150, help="每次录像最多采样帧数（1–150）")
    parser.add_argument("--replay-report", type=Path, help="复用已有报告中的帧名，包括正在增长的录像")
    args = parser.parse_args()
    if not 1 <= args.max_frames <= 150:
        parser.error("--max-frames 必须在 1 到 150 之间")
    start = time.monotonic()
    cv2.setNumThreads(1)
    if args.marker_only:
        if args.manifest and args.manifest.exists():
            entries = json.loads(args.manifest.read_text(encoding="utf8"))
            if not isinstance(entries, list) or any(not isinstance(s, str) or
                    Path(s).is_absolute() or ".." in Path(s).parts or
                    not re.fullmatch(r"\d{8}_\d{6}", Path(s).parts[0] if Path(s).parts else "") or
                    Path(s).suffix.lower() not in {".png", ".jpg", ".jpeg"} for s in entries):
                parser.error("帧清单必须只含录像目录下的相对图片路径")
            paths = sorted({RUNS / s for s in entries})
        else:
            prior = args.replay_report or OUTPUT / "report.json"
            paths = marker_paths(json.loads(prior.read_text(encoding="utf8")))
            if args.manifest:
                args.manifest.write_text(json.dumps([p.relative_to(RUNS).as_posix() for p in paths]), encoding="utf8")
        labels = [] if args.labels else None
        rows = marker_eval(paths, labels)
        if labels is not None:
            args.labels.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf8")
        print("按源尺寸分别统计，依次为 1080p、720p、900p、1440p；每列为总帧、基线阳性、保留、新增。")
        print(json.dumps(rows, ensure_ascii=False))
        totals = np.sum(list(rows.values()), axis=0) if rows else []
        return 0 if len(totals) and all(p and retained >= .9*p and new <= n/100
                                       for n, p, retained, new in totals) else 1
    if args.replay_report:
        runs = json.loads(args.replay_report.read_text(encoding="utf8"))["selected"]
        if (not 1 <= len(runs) <= 3 or any(not re.fullmatch(r"\d{8}_\d{6}", run)
                or not 1 <= len(names) <= 150 or not all(re.fullmatch(r"\d+\.(jpg|jpeg|png)", n, re.I)
                for n in names) for run, names in runs.items())):
            parser.error("报告中的录像或帧名无效")
    else:
        runs = select_frames(args.max_frames)
    if not runs:
        parser.error("没有找到录像帧")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print(f"离线回放 {len(runs)} 次录像，共选 {sum(map(len, runs.values()))} 帧。"
          f"每次最多 {SLOW_LIMIT} 帧做全图定位和 OCR。", flush=True)
    report = evaluate(runs, start)
    atomic_write(OUTPUT / "report.json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf8"))
    display(report)
    return 0 if report["tables"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
