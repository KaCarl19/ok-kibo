"""给一张游戏画面，打印战斗界面读到了什么，并在图上画框。只读图片，不碰游戏和软件。

    .venv/Scripts/python.exe -X utf8 tools/check_battle_hud.py 图.png [更多图]       打印读数，画框图存到 user_data/battle_hud/框/
    加 --words：连等级、名字、冷却秒数、屏幕提示一起认（要载入识字模型，慢）
    加 --time：每张多看几十遍，报每帧用时
    .venv/Scripts/python.exe -X utf8 tools/check_battle_hud.py --labels               按标注逐项核对，出「读对、读错、没读、不该读」的表

标注在 user_data/battle_hud/labels.json，只留本机：[{"file": 图, "group": 分组, "expect": {"active": 2, "hp2": 61.8, …}}]。
首领写 "boss": {"hp", "stance", "elements", "broken"}，预警写 "flashes": ["黄"]，先后不论。
头顶血条写 "foes": [{…}]，锁定的排第一，其余从宽到窄；没有敌人写 []，小图上说不准有没有就写 null，那时读出敌人算读错。
"paste": [{"file": 切图, "part": [第几份（从 0 数）, 共几份], "at": [x, y], "scale": 缩放}] 把界面切图按 1920×1080 的位置贴到 file 上再看。
值写 null 表示「不该读出来」，比如骑着坐骑时的技能；真的没读，记在「不该读」那一列，不算读对。
"""
from __future__ import annotations

import os

if __name__ == "__main__":      # 要赶在 numpy 载入之前，不然它会开满所有核
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")

import argparse
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.battle import hud  # noqa: E402

HOME = ROOT / "user_data" / "battle_hud"
# 差这么多以内算读对。后一个给小图和头顶血条：小图上队员血条一个像素就是 3.4；头顶血条的总长是按圆标大小推的
CLOSE = {"hp": (1.5, 3.5), "stance": (2., 4.), "energy": (4., 6.), "left": (.08, .08)}
NAMES = {"hp": "血量", "stance": "架势", "broken": "架势破了", "elements": "属性", "kind": "种类", "locked": "锁定"}


def load(path):
    path = Path(path)
    image = cv2.imdecode(np.fromfile(path if path.is_absolute() else ROOT / path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"打不开 {path}")
    return image


def compose(row):
    """标注里的一条 → 画面。有切图就贴上去，画面先换成 1920×1080。"""
    image = load(row["file"])
    if row.get("paste") and image.shape[1] != 1920:
        image = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)
    for piece in row.get("paste") or ():
        cut = load(piece["file"])
        i, n = piece.get("part", (0, 1))
        cut = np.vsplit(cut, n)[i]
        if scale := piece.get("scale"):
            cut = cv2.resize(cut, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        x, y = piece["at"]
        image[y:y + cut.shape[0], x:x + cut.shape[1]] = cut
    if size := row.get("size"):
        image = cv2.resize(image, tuple(size), interpolation=cv2.INTER_AREA)
    return image


def plain(want):
    """标注里的写法换成读数的写法。"""
    return tuple(want) if isinstance(want, list) else {int(k): n for k, n in want.items()} if isinstance(want, dict) else want


def show(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        return "、".join(f"{hud.ELEMENTS[k]} {n} 枚" for k, n in value.items()) or "没有"
    if isinstance(value, tuple):
        return "".join(hud.ELEMENTS[e] if isinstance(e, int) else f"{e} " for e in value) or "没有"
    return "看不清" if value is None else str(value)


def report(seen, words=None):
    """一张图的读数，一行一项。把握不到线的写「没把握」，控制器那边会当成看不清。"""
    def line(label, item):
        doubt = "" if item.value is None or item.sure >= hud.TRUST else "，没把握"
        value = round(10 * item.value, 1) if item.value and label.endswith("几成") else item.value
        return f"  {label}：{show(value)}" + (f"（{item.sure:.2f}{doubt}）" if item.value is not None else "")
    rows = [line(label, seen[name]) for name, label in hud.ITEMS.items()]
    if not seen.foes:
        rows.append("  敌人：" + ("看不了" if seen.foes is None else "没有"))
    for foe in seen.foes or ():
        rows.append(f"  {foe.kind}{'（锁定）' if foe.locked else ''} 在 {foe.box}")
        rows += ["  " + line(NAMES[name], getattr(foe, name)) for name in ("hp", "stance", "broken", "elements")]
    rows.append("  预警：" + ("看不了" if seen.flashes is None else "、".join(f"{f.colour or '看不清颜色的'}光在 ({f.x:.0f}, {f.y:.0f})，{f.sure:.2f}" for f in seen.flashes) or "没有"))
    rows += [line(hud.WORDS[name], item) for name, item in (words or {}).items()]
    return "\n".join(rows)


def draw(image, seen):
    """把看的位置和读到的画上去。文字用英文字母和数字，框的颜色：绿有把握，黄没把握，灰没读到。"""
    image = image.copy()
    box = hud.frame_box(image)
    if box is None:
        return image
    k, thick = (box[2] - box[0]) / 1920, max(1, round(image.shape[1] / 1400))
    at = lambda x, y: (round(box[0] + x * k), round(box[1] + y * k))
    colour = lambda item: (150, 150, 150) if item.value is None else (90, 230, 90) if item.sure >= hud.TRUST else (0, 220, 255)

    def frame(area, item, text=""):
        cv2.rectangle(image, at(*area[:2]), at(*area[2:]), colour(item), thick)
        if text:
            cv2.putText(image, text, (at(*area[:2])[0], at(*area[:2])[1] - 4), 0, max(.35, .55 * k), colour(item), thick, cv2.LINE_AA)
    for i in range(3):
        frame((1685, 261 + 85 * i, 1772, 269 + 85 * i), seen[f"hp{i + 1}"], str(seen[f"hp{i + 1}"].value))
        frame((1845, 218 + 85 * i, 1874, 248 + 85 * i), seen["active"], "*" if seen["active"].value == i + 1 else "")
        cv2.circle(image, at(1859.4, 233 + 85 * i), round(19 * k), colour(seen[f"join{i + 1}"]), thick)
    for name, centre, r in (("dodge", hud.DODGE, 34), ("kibo", hud.KIBO, 41), ("skill", hud.SKILL, 40), ("ultimate", hud.ULTIMATE, 41)):
        item = seen[name]
        cv2.circle(image, at(*centre), round(r * k), colour(item), thick)
        text = "?" if item.value is None else str(item.value) if name == "dodge" else "Y" if item.value else "N"
        cv2.putText(image, text, at(centre[0] - 8, centre[1] - r - 6), 0, max(.35, .6 * k), colour(item), thick, cv2.LINE_AA)
    frame((1254, 28, 1884, 106), seen["in_battle"], {True: "battle", False: "peace"}.get(seen["in_battle"].value, "?"))
    if seen["coop"].value:
        frame((1016, 404, 1110, 526), seen["coop"], "F")
    for foe in seen.foes or ():
        x0, y0, x1, y1 = foe.box
        frame((x0 - 2, y0 - 3, x1 + 2, y1 + 3), foe.hp, f"hp {foe.hp.value} st {foe.stance.value} el {foe.elements.value}{' LOCK' if foe.locked else ''}")
    for flash in seen.flashes or ():
        cv2.circle(image, at(flash.x, flash.y), round(60 * k), (40, 40, 255) if flash.colour == "红" else (40, 200, 255), 2 * thick)
    return image


def reader():
    """现成的识字引擎，只用处理器。"""
    import logging
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
    logger = logging.getLogger("check_battle_hud")
    logger.setLevel(logging.ERROR)
    engine = ONNXPaddleOcr(use_angle_cls=False, use_npu=False, use_openvino=True, logger=logger)

    def read(image):
        rows = engine.ocr(image, cls=False)[0] or ()
        return "".join(text for _, (text, _) in sorted(rows, key=lambda row: row[0][0][0]))
    return read


# ---------------------------------------------------------------- 按标注核对

def compare(name, want, item, rough=False):
    """读对、读错、没读，还有「不该读」：标注说读不出来，果然没读。rough 放宽一点。"""
    if want is None:
        return "不该读" if item is None or item.value is None or item.sure < hud.TRUST else "读错"
    if item is None or item.value is None or item.sure < hud.TRUST:
        return "没读"
    got, want, near = item.value, plain(want), next((d[rough] for key, d in CLOSE.items() if name.startswith(key) or name.endswith(key)), None)
    same = got == want if near is None or isinstance(want, bool) else abs(got - want) <= near and (not name.startswith("hp") or (got == 0) == (want == 0))      # 0 是倒下，不能和剩一点点混
    return "读对" if same else "读错"


def check(row, seen, words, small=False):
    """一条标注 → [(项目, 结果, 应该, 读到)]。"""
    out = []

    def values(who, foe, wants):
        for key, want in wants.items():
            item = getattr(foe, key) if foe else hud.BLIND
            if key in ("kind", "locked") and foe:
                item = hud.Seen(item, 1.)
            out.append((who + NAMES[key], compare(key, want, item, small or who == "敌人") if foe else "没读", want, item.value))
    for name, want in row["expect"].items():
        if name == "boss":
            foe = next((f for f in seen.foes or () if f.kind == "首领"), None)
            if want is None:
                out.append(("首领血条", "读错" if foe else "读对", "没有", "有" if foe else "没有"))
            else:                           # 说「看不了」是没读，说「没有」是读错
                out.append(("首领血条", "读对" if foe else "没读" if seen.foes is None else "读错", "有", "有" if foe else "没有"))
                values("首领", foe, want)
        elif name == "foes":
            foes = [f for f in seen.foes or () if f.kind != "首领"]
            if want is None:
                out.append(("头顶血条", "读错" if foes else "不该读", "没有", f"{len(foes)} 条"))
                continue
            same = seen.foes is not None and len(foes) == len(want)
            out.append(("头顶血条", "读对" if same else "没读" if seen.foes is None or 0 < len(foes) < len(want) else "读错", f"{len(want)} 条", f"{len(foes)} 条"))
            for i, one in enumerate(want):          # 条数不一样时，说不清谁对谁，里面的数都算没读
                values("敌人", foes[i] if same else None, one)
        elif name == "flashes":
            got, wanted = Counter(f.colour or "看不清颜色" for f in seen.flashes or ()), Counter(want or ())
            extra = [colour for colour in got - wanted if colour != "看不清颜色"]
            if want is None:
                result = "读错" if got else "不该读"
            elif seen.flashes is None:
                result = "没读"
            else:
                result = "读对" if got == wanted else "读错" if extra or not got or not wanted else "没读"
            out.append(("预警", result, "、".join(want or ()) or "没有", "、".join(got.elements()) or "没有"))
        elif name in hud.WORDS:
            if words is not None:
                out.append((hud.WORDS[name], compare(name, want, words[name]), want, words[name].value))
        elif name not in hud.ITEMS:
            out.append((f"不认识的项目 {name}", "没读", want, None))
        else:
            label = "血量" if name[:2] == "hp" else "队员能量" if name[:-1] == "energy" else "星携技好了没有" if name[:4] == "join" else hud.ITEMS[name]
            out.append((label, compare(name, want, seen[name], small), want, seen[name].value))
    return out


def run_labels(path, ocr):
    rows = json.loads(path.read_text(encoding="utf-8"))
    table, wrong, done, skipped, left_out = defaultdict(lambda: defaultdict(Counter)), [], 0, 0, 0
    for row in rows:
        try:
            image = compose(row)
        except (OSError, ValueError, IndexError, cv2.error) as error:
            print(f"跳过 {row['file']}：{error}")
            skipped += 1
            continue
        done += 1
        left_out += 0 if ocr else sum(name in hud.WORDS for name in row["expect"])
        seen = hud.look(image, 0.)
        for item, result, want, got in check(row, seen, hud.words(image, ocr, seen) if ocr else None, image.shape[1] < 960):
            table[row.get("group", "")][item][result] += 1
            if result in ("读错", "没读"):
                where = Path(row["file"]).name + "".join(f" + {Path(p['file']).name}[{p.get('part', (0,))[0]}]" for p in row.get("paste") or ())
                doubt = "，没把握" if result == "没读" and got is not None and "血条" not in item and item != "预警" else ""
                wrong.append(f"  {result}  {item}：应该 {show(plain(want))}，读到 {show(got)}{doubt}  ←  {where}")
    total = Counter()
    for group, items in table.items():
        print(f"\n【{group}】\n  {'项目':<12}\t读对\t读错\t没读\t不该读")
        for item, tally in items.items():
            print(f"  {item:<12}\t{tally['读对']}\t{tally['读错']}\t{tally['没读']}\t{tally['不该读']}")
            total += tally
    print(f"\n合计：读对 {total['读对']}，读错 {total['读错']}，没读 {total['没读']}，不该读 {total['不该读']}（{done} 张）")
    notes = [f"{skipped} 张没比成"] * bool(skipped) + [f"{left_out} 项要识字，没比，要比请加 --words"] * bool(left_out)
    print("\n".join(wrong + notes) or ("没有读错或漏读的。" if total else ""))
    if not total:
        print("一张都没比。")


def timing(image, rounds=60):
    """每帧用时：最快一次和中位数。实飞占着处理器时，最快那次更能说明代码本身要多久。"""
    out = []
    for label, kind in (("只看预警", dict(slow=False)), ("只看其余", dict(fast=False)), ("全看", {})):
        spent = []
        for _ in range(rounds):
            began = time.perf_counter()
            hud.look(image, 0., **kind)
            spent.append(1000 * (time.perf_counter() - began))
        out.append(f"{label} 最快 {min(spent):.1f}、中位 {sorted(spent)[rounds // 2]:.1f} 毫秒")
    return "；".join(out)


def output(path):
    """画框图存哪。每趟记录里的图都叫 000120.jpg，名字后面跟上原路径的指纹，免得互相盖掉。"""
    path = Path(path).resolve()
    return HOME / "框" / f"{path.stem}_{hashlib.sha1(str(path).encode()).hexdigest()[:6]}.jpg"


def main():
    parser = argparse.ArgumentParser(description="看战斗界面读到了什么")
    parser.add_argument("images", nargs="*", help="画面文件")
    parser.add_argument("--labels", nargs="?", const=str(HOME / "labels.json"), help="按标注核对")
    parser.add_argument("--words", action="store_true", help="连识字的项一起")
    parser.add_argument("--time", action="store_true", help="量每帧用时")
    args = parser.parse_args()
    try:
        import psutil
        psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)
    except Exception as error:
        print(f"没能降低优先级：{error}")
    cv2.setNumThreads(1)
    ocr = reader() if args.words else None
    if args.labels:
        run_labels(Path(args.labels), ocr)
    for path in args.images:
        image = load(Path(path).resolve())
        seen = hud.look(image, 0.)
        print(f"{Path(path).name}  {image.shape[1]}×{image.shape[0]}\n{report(seen, hud.words(image, ocr, seen) if ocr else None)}")
        if args.time:
            print("  用时：" + timing(image))
        out = output(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imencode(".jpg", draw(image, seen), [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(out)
        print(f"  画框图：{out}")
    if not args.labels and not args.images:
        parser.print_help()


if __name__ == "__main__":
    main()
