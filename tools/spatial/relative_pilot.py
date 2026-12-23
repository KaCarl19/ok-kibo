"""从已有手飞资料生成互相独立的局部稀疏点云。单位为两相机间距，禁止用于飞行控制。"""
import argparse
from collections import Counter
import json
from pathlib import Path

import cv2
import numpy as np

from tools.spatial.atlas_geometry import adjacent, angle, distance, features, match, recordings


def triplets(seq):
    stop = {}
    for a in seq:
        track = id(a["seq"])
        if a["i"] <= stop.get(track,-1) or a["heading"] is None:
            continue
        b = adjacent(a)
        c = adjacent(b) if b else None
        if not c or distance(a,c) < 8 or angle(a["heading"],c["heading"]) > 8:
            continue
        group = a["seq"][a["i"]:c["i"]+1]
        if (c["sample_index"] - a["sample_index"] != len(group)-1
                or any(v["flags"].get("mounted") is not True or v["flags"].get("landed") is True
                       for v in group)
                or any(start <= c["t"] and end >= a["t"] for start,end in a["spans"])):
            continue
        stop[track] = c["i"]
        yield a,b,c


def correspondences(triple):
    images = [features(v["path"]) for v in triple]
    if any(im is None for im in images):
        return None
    (a,d),(b,e),(c,f) = images
    ab,ba,ac,ca = match(d,e),match(e,d),match(d,f),match(f,d)
    seen = [set(),set(),set()]
    pts = []
    for i,j in ab.items():
        k = ac.get(i)
        if k is None or ba.get(j)!=i or ca.get(k)!=i:
            continue
        p = (a[i],b[j],c[k])
        keys = [tuple(x.round()) for x in p]
        if any(k in used for k,used in zip(keys,seen)):
            continue
        for key,used in zip(keys,seen):
            used.add(key)
        pts.append(p)
    if len(pts) >= 36:
        return tuple(np.ascontiguousarray(x) for x in np.asarray(pts).transpose(1,0,2))


def intrinsics(fov):
    f = 320/np.tan(np.deg2rad(fov/2))
    return np.array([[f,0,320],[0,f,180],[0,0,1.]])


def cloud(a,b,c,fov):
    """前两帧估位姿并三角化。第三帧仅用部分地标定姿，其余专门验证。"""
    k = intrinsics(fov)
    e,mask = cv2.findEssentialMat(a,b,k,method=cv2.RANSAC,prob=.999,threshold=1.)
    if e is None or e.shape != (3,3) or mask is None:
        return None
    n,r,t,mask = cv2.recoverPose(e,a,b,k,mask=mask)
    if n < 28:
        return None
    ids = np.flatnonzero(mask.ravel())
    p = cv2.triangulatePoints(k @ np.eye(3,4), k @ np.hstack((r,t)), a[ids].T, b[ids].T).T
    valid = (abs(p[:,3]) > 1e-9) & np.isfinite(p).all(axis=1)
    ids = ids[valid]
    xyz = p[valid,:3]/p[valid,3:]
    second = xyz @ r.T + t.ravel()
    ray = second @ r
    cosine = (xyz*ray).sum(axis=1)/np.maximum(1e-9,np.linalg.norm(xyz,axis=1)*np.linalg.norm(ray,axis=1))
    good = (xyz[:,2] > 0) & (second[:,2] > 0) & (cosine < np.cos(np.deg2rad(1.2)))
    ids, xyz = ids[good],xyz[good]
    if len(ids) < 28:
        return None
    _,plane = cv2.findHomography(a[ids],b[ids],cv2.RANSAC,2.)
    if plane is None or plane.mean() >= .85:
        return None
    order = np.random.default_rng(54).permutation(len(ids))
    test,train = order[::3],np.delete(order,np.s_[::3])
    ok,rv,tv,inliers = cv2.solvePnPRansac(xyz[train],c[ids[train]],k,None,
                                         iterationsCount=200,reprojectionError=2.,confidence=.999)
    if not ok or inliers is None or len(inliers) < .7*len(train):
        return None
    projected = cv2.projectPoints(xyz,rv,tv,k,None)[0].reshape(-1,2)
    error = np.linalg.norm(projected-c[ids],axis=1)
    visible = (xyz @ cv2.Rodrigues(rv)[0].T + tv.ravel())[:,2] > 0
    keep = (error < 2.) & visible
    held = a[ids[test[keep[test]]]]
    if (keep[test].mean() < .75 or min((held[:,0]<240).sum(),(held[:,0]>400).sum()) < 3
            or np.ptp(held[:,1]) < 60):
        return None
    return ids[keep], xyz[keep], round(float(np.median(error[test])),3)


def rebuild(points):
    if points is None:
        return "三帧匹配不足",None
    a,b,c = points
    if (min(len(a),len(b),len(c)) < 36 or not (a.shape == b.shape == c.shape)
            or any(not np.isfinite(x).all() for x in points)):
        return "三帧匹配不足",None
    _,plane = cv2.findHomography(a,b,cv2.RANSAC,2.)
    if plane is None or plane.mean() >= .85:
        return "平面或转镜",None
    results = [cloud(a,b,c,fov) for fov in (82,92)]
    if any(res is None for res in results):
        return "姿态或第三帧未通过",None
    (i,x,err1),(j,y,err2) = results
    _,u,v = np.intersect1d(i,j,return_indices=True)
    if len(u) < 24:
        return "共同点不足",None
    ratio = x[u,2]/y[v,2]
    if np.percentile(abs(ratio/np.median(ratio)-1),90) > .2:
        return "深度对视场假设敏感",None
    return "局部候选", dict(xyz=x[u].round(5).tolist(), median_px=[err1,err2])


def write_view(data, path):
    """只导出相对坐标与误差，不把游戏坐标、图像路径和原始记录嵌入页面。"""
    groups = []
    for region,name in (("xysg","新芽山谷"),("fls","弗利斯城邦")):
        result = data["regions"][region]
        patches = [dict(xyz=np.asarray(item["xyz"],float).tolist(),
                        median_px=list(map(float,item["median_px"]))) for item in result["patches"]]
        groups.append(dict(name=name, samples=sum(result["counts"].values()), patches=patches))
    template = Path(__file__).with_name("relative_view.html").read_text(encoding="utf8")
    payload = json.dumps(groups,ensure_ascii=False,allow_nan=False)
    path.write_text(template.replace("__PILOT_DATA__", payload),encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", type=Path, default=Path(__file__).resolve().parents[3]/
                        "ok-kibo-record/user_data/recorded_routes")
    parser.add_argument("--limit",type=int,default=36,help="每图最多均匀抽取组数")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("抽样上限必须大于零")
    cv2.setNumThreads(1)
    index = recordings(args.owner,{"xysg","fls"})
    if not all(index.get(k) for k in ("xysg","fls")):
        parser.error("缺少两图手飞参考")
    data = dict(units="首两帧相机基线，独立局部坐标，非米制",fov_deg=82,check_fov_deg=92,regions={})
    for region,seq in sorted(index.items()):
        groups = list(triplets(seq))
        counts, patches = Counter(),[]
        for i in np.linspace(0,len(groups)-1,min(args.limit,len(groups)),dtype=int):
            group = groups[i]
            status, item = rebuild(correspondences(group))
            counts[status] += 1
            if item:
                anchor = group[0]
                patches.append(dict(map_anchor=[anchor["x"],anchor["y"]],**item))
        data["regions"][region] = dict(counts=counts,patches=patches)
        print(region,"可抽取",len(groups),"筛查",dict(counts),"相对点数",sum(len(x["xyz"]) for x in patches))
    out = Path(__file__).resolve().parents[2]/"user_data/spatial/relative_pilot.json"
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding="utf8")
    write_view(data,out.with_suffix(".html"))


if __name__ == "__main__":
    main()
