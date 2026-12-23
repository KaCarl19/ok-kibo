"""拿奇波小屋动手要看的那几屏截图，看代码认成了什么：放生模式选了几只、哪几格变了样、名字后面那把锁、弹出来的框写着什么、会不会点。
只读图片，不碰游戏和软件，一下都不点。

    .venv/Scripts/python.exe -X utf8 tools/check_petbox_hands.py 图或文件夹 [更多]

按先后给同一间的几张，后一张会说和前一张比哪几格变了样：选中一只前后各一张，就看得出认不认得选中的记号。
截图只留本机：框上可能写着奇波的名字。约定见 docs/spec/petbox.md「动手」。
"""
from __future__ import annotations

import os

if __name__ == "__main__":      # 要赶在 numpy 载入之前，不然它会开满所有核
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")

import argparse
import logging
from pathlib import Path
import sys
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.petbox import data, hands, read  # noqa: E402

SLOTS = range(1, read.COLS * read.ROWS + 1)


def reader():
    """(认一小块, 认出一块一块的字)，和软件里 hands.read、hands.boxes 给的一样。"""
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
    logger = logging.getLogger("check_petbox_hands")
    logger.setLevel(logging.ERROR)
    engine = ONNXPaddleOcr(use_angle_cls=False, use_npu=False, use_openvino=True, logger=logger)

    def rows(part):
        return engine.ocr(part, cls=False)[0] or ()

    def boxes(part):
        found = [(text, *zip(*corners)) for corners, (text, _) in rows(part)]
        return [SimpleNamespace(name=text, x=min(xs), y=min(ys), width=max(xs) - min(xs), height=max(ys) - min(ys)) for text, xs, ys in found]
    return lambda part: "".join(text for _, (text, _) in sorted(rows(part), key=lambda row: row[0][0][0])), boxes


def asked(words):
    """弹出来的框，代码打算怎么办。"""
    if not words.asking:
        said = next((one for one in hands.REFUSED if one in words.text), "")
        return [f"没有弹框{f'，飘着一句「{said}」' if said else ''}"]
    known = next((one for one in hands.KNOWN if one in words.text), "")
    out = [f"框上写着「{words.said}」", f"「取消」在 {words.no or '没找到，或者不止一块'}，「确认」在 {words.yes or '没找到，或者不止一块'}"]
    if hands.FINAL in words.text:
        warned = "、".join(one for one in hands.WARNS if one in words.text)
        out.append(f"最后那张单子：看到 {len(words.levels)} 只，等级 {list(words.levels)}。{f'多了「{warned}」，不放' if warned else '没有多余的提醒'}")
    return [*out, f"认得（{known}），会点「取消」" if known and words.no else "没见过，一下都不点"]


def tell(image, ocr, boxes, facts, icons, before=None):
    """读到的一条一句。返回（几句话, 这一眼）。"""
    words = hands.read_words(image, boxes)
    shelf = None if words.asking else hands.read_shelf(image, ocr, SLOTS, facts, icons)
    if shelf is None:
        return [*asked(words), *([] if words.asking else ["不是奇波小屋，或者看不清第几间"])], None
    there = [slot for slot, cell in shelf.cells.items() if cell.taken.value]
    out = [f"第 {shelf.box} 间，{shelf.page}的样子，有 {len(there)} 只", *asked(words)]
    if shelf.page == read.RELEASE:
        out.append(f"已选 {'看不清' if shelf.count is None else shelf.count}")
        out += [f"第 {slot} 格底下写着「{cell.tag.value}」" for slot, cell in shelf.cells.items() if cell.tag.value]
    else:
        out.append(f"名字后面那把锁：{ {True: '锁着', False: '没锁', None: '认不出'}[hands.read_lock(image, icons).value] }")
    if before is not None and (before.page, before.box) == (shelf.page, shelf.box):
        moved = [slot for slot in SLOTS if hands.changed(shelf.looks[slot], before.looks[slot])]
        out.append(f"和上一张比，变了样的格子：{'、'.join(map(str, moved)) or '没有'}")
    return out, shelf


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("images", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        import psutil
        psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)       # 可能正在实飞，不抢电脑
    except (ImportError, OSError):
        pass
    facts, icons, before = data.load(), read.load_icons(), None
    if icons is None or not facts.version:
        print("这台电脑上没有认奇波用的资料或者小图，先跑 tools/build_petbox_data.py、tools/build_petbox_icons.py")
        return 1
    ocr, boxes = reader()
    for path in args.images:
        for one in sorted(path.iterdir()) if path.is_dir() else (path,):
            if one.suffix.lower() in (".jpg", ".png"):
                lines, before = tell(cv2.imdecode(np.fromfile(one, np.uint8), cv2.IMREAD_COLOR), ocr, boxes, facts, icons, before)
                print(f"\n{one.name}", *lines, sep="\n  ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
