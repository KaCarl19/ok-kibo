"""实机单动作前后对照。只读画面，不向游戏发送输入。"""
from math import hypot

import cv2
import numpy as np

from tools.audit_basic_motion import numeric, METERS_PER_PIXEL


def displacement(a, b, *, rounded=True):
    """展示默认取整。判断定位与朝向是否越界时使用原始精度。"""
    region = a.get("region")
    if (region not in METERS_PER_PIXEL or b.get("region") != region or
            not all(r.get("ok") is True and all(numeric(r.get(k)) for k in ("x","y"))
                    for r in (a,b))):
        return None
    dx, dy = b["x"]-a["x"], b["y"]-a["y"]
    yaw = None
    if all(numeric(r.get("heading")) for r in (a,b)):
        yaw = (b["heading"]-a["heading"]+180)%360-180
    distance = hypot(dx,dy)*METERS_PER_PIXEL[region]
    if not rounded:
        return dict(metres=distance, yaw=yaw)
    return dict(metres=round(distance,2), yaw=round(yaw,1) if yaw is not None else None)


def background(a, b):
    """两侧背景双向跟踪，输出折合 640×360 的像素变化，位移不解释为离地高度。"""
    if a is None or b is None or a.shape != b.shape or not a.size:
        return None
    def gray(im):
        small = cv2.resize(im, (640,360), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small,cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    a,b = gray(a),gray(b)
    mask = np.zeros_like(a)
    mask[100:270,64:226] = mask[100:270,414:576] = 255
    p = cv2.goodFeaturesToTrack(a, 500, .012, 6, mask=mask)
    if p is None:
        return None
    q, ok, _ = cv2.calcOpticalFlowPyrLK(a,b,p,None)
    rev, valid, _ = cv2.calcOpticalFlowPyrLK(b,a,q,None)
    keep = (ok & valid).ravel().astype(bool) & (np.linalg.norm((rev-p)[:,0],axis=1) <= 1)
    p, q = p[keep,0], q[keep,0]
    keep = ((q[:,0] >= 0) & (q[:,0]<640) & (q[:,1]>=0) & (q[:,1]<360))
    p,q = p[keep], q[keep]
    keep = mask[q[:,1].astype(int),q[:,0].astype(int)] != 0
    p,q = p[keep],q[keep]
    sides = []
    for side in (p[:,0] < 320, p[:,0] > 320):
        if side.sum() < 12:
            return None
        v = (q-p)[side]
        median = np.median(v,axis=0)
        mad = np.median(np.linalg.norm(v-median,axis=1))
        if mad > max(2, .35*np.linalg.norm(median)):
            return None
        sides.append(median)
    left,right = sides
    dx,dy = (left+right)/2
    return dict(dx=round(float(dx),2), dy=round(float(dy),2),
                spread=round(float(right[0]-left[0]),2),
                vertical_disagreement=round(float(abs(left[1]-right[1])),2))


def landmarks(image):
    """大角度转镜用两侧与上方背景，排除角色和固定界面。"""
    gray = cv2.resize(image,(960,540),interpolation=cv2.INTER_AREA)
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray,cv2.COLOR_BGR2GRAY)
    mask = np.zeros_like(gray)
    mask[94:414,100:840] = 255
    mask[:165,:205] = mask[175:,360:600] = 0
    pts, desc = cv2.SIFT_create(contrastThreshold=.025).detectAndCompute(gray,mask)
    return np.array([k.pt for k in pts]), desc


def overlap(a,b):
    """分散的双向匹配点。最多用一个旋转模型，动态主体或缺纹理时拒判。"""
    x,d = a
    y,e = b
    if min(len(x),len(y)) < 24:
        return None
    def good(l,r):
        return {p.queryIdx:p.trainIdx for p,q in cv2.BFMatcher().knnMatch(l,r,k=2)
                if p.distance < .74*q.distance}
    rev = good(e,d)
    pairs = {}
    for i,j in good(d,e).items():
        if rev.get(j)==i:
            pairs[tuple(x[i].round())] = (i,j)
    if len(pairs)<24:
        return None
    i,j = np.array(list(pairs.values())).T
    a,b = x[i],y[j]
    h,ok = cv2.findHomography(a,b,cv2.RANSAC,3)
    if h is None or ok.sum()<20 or ok.mean()<.50:
        return None
    keep = ok.ravel()==1
    a,b = a[keep],b[keep]
    if any(np.ptp(pts[:,0]) < 240 or np.ptp(pts[:,1]) < 95 for pts in (a,b)):
        return None
    return a,b


def rotation(x,y,focal):
    """假设光心固定、方形像素。留出一半同名点计算像素误差，不能视为相机真值。"""
    order = np.random.default_rng(40).permutation(len(x))
    train,test = order[::2],order[1::2]
    def rays(p):
        u = np.column_stack((p-[480,270],np.full(len(p),focal)))
        return u/np.linalg.norm(u,axis=1,keepdims=True)
    a,b = rays(x),rays(y)
    u,_,vh = np.linalg.svd(a[train].T@b[train])
    rot = u @ np.diag([1,1,np.linalg.det(u@vh)]) @ vh
    p = a[test] @ rot
    if np.any(p[:,2] <= 0):
        return None
    error = np.linalg.norm(p[:,:2]*focal/p[:,2:] + [480,270] - y[test],axis=1)
    degrees = float(np.degrees(np.arccos(np.clip((np.trace(rot)-1)/2,-1,1))))
    return degrees,float(np.median(error)),float(np.percentile(error,90))


def fit_view(pairs):
    """仅适用定点连续同向等步长实验。分隔训练、测试边界，避免相邻对在边界共用一帧。"""
    if len(pairs) < 11:
        return None
    mid = len(pairs)//2
    train = [p for p in pairs[:mid] if p is not None]
    test = [p for p in pairs[mid+1:] if p is not None]
    if min(len(train),len(test)) < 5:
        return None
    shifts = [np.median(b[:,0]-a[:,0]) for a,b in train+test]
    if min(abs(v) for v in shifts)<5 or min(shifts)*max(shifts)<=0:
        return None

    def estimate(group, fov):
        f = 480/np.tan(np.deg2rad(fov/2))
        values = [rotation(a,b,f) for a,b in group]
        if any(v is None for v in values):
            return None
        return np.asarray(values)

    options = np.arange(65,108,.5)
    scores = []
    for fov in options:
        v = estimate(train,fov)
        scores.append(np.inf if v is None else np.median(v[:,1]))
    best = int(np.argmin(scores))
    if best in (0,len(options)-1):
        return None
    v = estimate(test,options[best])
    if v is None:
        return None
    return dict(fov=float(options[best]), train=len(train), test=len(test),
                qualified=int(((v[:,1]<2)&(v[:,2]<5)).sum()),
                step_degrees=round(float(np.median(v[:,0])),2),
                p10_p90=np.round(np.percentile(v[:,0],[10,90]),2).tolist(),
                median_error_px=round(float(np.median(v[:,1])),2))
