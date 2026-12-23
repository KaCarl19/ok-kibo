"""只读核对地面参考附近的普通传送点与地图面板。不发送输入。"""
from math import dist, isfinite

from src.kibo.game_locale import PAID_WORDS, PRICE
from src.kibo.teleport import nearest_transfer, normalized_title, world_to_screen
from tools.spatial.landing_references import METERS_PER_PIXEL, terrain_reason


def candidate(data, region, origin, refs, layers):
    """仅考虑带邻帧的跨趟候选，同区、非边界、落点和传送点都做地形初筛。"""
    scale = METERS_PER_PIXEL[region]
    points = [p for p in data.points if p.region == region and p.category == "transfer"]
    same = [r for r in refs if r.region == region]
    for ref in sorted(same, key=lambda r: dist(r.xy, origin)):
        point = nearest_transfer(data, region, *ref.xy, max_m=20)
        if point is None or not point.name.strip():
            continue
        xy = point.x, point.y
        if (terrain_reason(xy, scale, *layers) != "待现场核对"
                or terrain_reason(ref.xy, scale, *layers) != "待现场核对"):
            continue
        if any(p is not point and (p.name == point.name or dist(xy,(p.x,p.y))*scale < 30)
               for p in points):
            continue
        support = {r.run for r in same if dist(r.xy, ref.xy)*scale <= 3
                   and nearest_transfer(data, region, *r.xy, max_m=20) is point
                   and terrain_reason(r.xy, scale, *layers) == "待现场核对"}
        if len(support) >= 2:
            return point, ref, len(support)
    return None


def projection(matches, target, size):
    """连续两帧应有相同缩放和相近目标位置。允许投影落在屏幕外供判断方向。"""
    if len(matches) != 2 or not all(matches):
        return None
    positions = []
    for scale, center, score in matches:
        if not all(isfinite(v) for v in (scale, score, *center)) or scale <= 0 or score < .55:
            return None
        positions.append(world_to_screen(target,center,scale,size))
    if abs(matches[0][0]/matches[1][0]-1) > .01 or dist(*positions) > .004*size[0]:
        return None
    return tuple(a/b for a,b in zip(positions[-1],size))


def clean(boxes):
    text = "".join("".join(b["text"].split()) for b in boxes)
    return bool(text) and not PRICE.search(text) and not any(w in text for w in (
        *PAID_WORDS, "消耗", "花费", "支付", "余额", "不足", "确认", "未解锁", "激活", "重连",
        "无法传送", "不可传送", "暂不可", "无法使用", "未开启"))


def panel(boxes, expected):
    """地图标题另行检查。详情标题和底部按钮必须唯一且完整匹配，不用坐标兜底。"""
    if not expected or not clean(boxes):
        return None
    titles, buttons = [], []
    for box in boxes:
        x1,y1,x2,y2 = box["region"]
        if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
            return None
        x, y = (x1+x2)/2, (y1+y2)/2
        text = normalized_title(box["text"])
        if .75 <= x <= .98 and .035 <= y <= .105:
            titles.append(text)
        if .77 <= x <= .97 and .88 <= y <= .97:
            buttons.append((text,x,y))
    if (titles == [normalized_title(expected)] and len(buttons) == 1
            and buttons[0][0] == "传送"):
        return buttons[0][1:]
    return None
