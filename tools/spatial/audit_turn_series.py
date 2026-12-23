"""从本机 AI 通道的已有画面复核一段连续定点转镜。只读文件，仅打印汇总。"""
import argparse
from datetime import datetime
from pathlib import Path
import cv2
import numpy as np

from tools.audit_basic_motion import load, numeric
from tools.spatial.motion_pair import fit_view, landmarks, overlap


def sequences(rows, dx, start, end):
    """不跨操作、缺图、超长时隙或反向脉冲。每个元素为相邻两帧之间的位移。"""
    series = []
    total = 0
    last = anchor = None
    for r in rows:
        result = (r.get("result") or {}) if isinstance(r,dict) else {}
        t = result.get("t")
        if numeric(t) and not start<=t<=end:
            continue
        op = r.get("op") if isinstance(r,dict) else None
        params = r.get("params",{}) if isinstance(r,dict) else {}
        if last is not None and numeric(t) and not 0 <= t-last <= 10:
            if len(series)>1:
                yield series
            series, total, anchor = [], 0, None
        legal = numeric(t) and result.get("ok") is True
        if legal and op=="mouse":
            step = params.get("dx")
            legal = numeric(step) and step*dx>0 and not params.get("dy",0)
            if legal:
                total += step
        elif legal and op=="shot":
            path = result.get("path")
            legal = isinstance(path,str) and bool(path)
            if legal and (total!=dx or anchor is None or t-anchor>12):
                if len(series)>1:
                    yield series
                series = []
            if legal:
                series.append(Path(path))
                total,anchor = 0,t
        elif op not in ("ocr","state","wait"):
            legal = False
        if not legal:
            if len(series)>1:
                yield series
            series, total, anchor = [], 0, None
        last = t if numeric(t) else None
    if len(series)>1:
        yield series


def evaluate(folder, series, dx):
    prev = None
    pairs = []
    consistent = 0
    for index,path in enumerate(series):
        current = None
        if (path.parent.resolve()==folder.resolve() and path.is_file()
                and path.suffix.lower()==".png" and path.stem.startswith("shot_")):
            buf = np.fromfile(path,np.uint8)
            image = cv2.imdecode(buf,1) if buf.size else None
            if image is not None and image.shape[1]*9==image.shape[0]*16:
                current = landmarks(image)
        if index:
            pair = overlap(prev,current) if prev is not None and current is not None else None
            if pair is not None:
                consistent += int(np.median(pair[1][:,0]-pair[0][:,0])*dx < 0)
            pairs.append(pair)
        prev = current
    return dict(steps=len(pairs), matched=sum(p is not None for p in pairs),
                direction_ok=consistent, estimate=fit_view(pairs))


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise argparse.ArgumentTypeError("请指定时区，例如 +08:00")
    return dt.timestamp()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--start",type=timestamp,required=True)
    parser.add_argument("--end",type=timestamp,required=True)
    parser.add_argument("--dx",type=int,default=200)
    args = parser.parse_args()
    if not args.dx or args.end<=args.start:
        parser.error("请检查时间范围和非零水平步长")
    cv2.setNumThreads(1)
    runs = sequences(load(args.folder/"log.jsonl"),args.dx,args.start,args.end)
    series = max(runs,key=len,default=[])
    print("最长等步长转镜序列",evaluate(args.folder,series,args.dx))
