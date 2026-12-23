"""离线宣传片 EDL v1。end_beat 从片头累计，in/out 为各素材内的秒数。

图片的 in/out 是动画时域。视频的整个选段映射到镜头时长。telemetry
独立选取日志时间；同步实录应让两者的起点和跨度对应。转场占用入镜开头。
"""
import json
import math
from pathlib import Path

FPS, WIDTH, HEIGHT, BPM = 60, 1920, 1080, 128
SECTION_BEATS = (0, 32, 64, 96, 128, 171, 213, 256)
SAFETY = ("跑图功能使用键鼠模拟，需自行勾选风险提示后运行", "不触碰任何付费内容")
LINKS = (("GitHub", "https://github.com/KaCarl19/ok-kibo"),
         ("爱发电", "https://ifdian.net/a/kacarl"),
         ("GitHub Sponsors", "https://github.com/sponsors/KaCarl19"))
VOTE = "每月赞助者投票决定下一个功能"
ROOT = Path(__file__).resolve().parents[2]
VIDEO = ROOT / "user_data/video"


def obj(properties, optional=()):
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": [key for key in properties if key not in optional]}


def choice(*items):
    return {"type": "string", "enum": list(items)}


STRING = {"type": "string", "minLength": 1}
NUMBER = {"type": "number", "minimum": 0}
SOURCE = obj({"kind": choice("image", "clip", "map"), "path": STRING, "in": NUMBER, "out": NUMBER})
SCENE = obj({
    "end_beat": {"type": "integer", "minimum": 1}, "source": SOURCE, "right": SOURCE,
    "layout": choice("title", "flight", "split", "map", "safety", "end"),
    "telemetry": obj({"path": STRING, "region": STRING, "in": NUMBER, "out": NUMBER}),
    "overlays": {"type": "array", "items": choice("hud", "discovery", "trajectory")},
    "title": STRING, "caption": STRING, "transition": choice("cut", "crossfade", "whip"),
}, ("right", "telemetry"))
SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", **obj({
    "version": {"type": "integer", "enum": [1]}, "music": STRING,
    "scenes": {"type": "array", "items": SCENE},
})}


def _check(value, rule, name):
    kind = rule["type"]
    types = {"number": (float, int), "integer": (int,), "string": (str,),
             "array": (list,), "object": (dict,)}
    if type(value) not in types[kind] or ("enum" in rule and value not in rule["enum"]):
        raise ValueError(f"{name} 取值无效")
    if kind == "object":
        if set(rule["required"]) - value.keys() or value.keys() - rule["properties"].keys():
            raise ValueError(f"{name} 字段缺失或未知")
        for key, item in value.items():
            _check(item, rule["properties"][key], f"{name}.{key}")
    elif kind == "array":
        for i, item in enumerate(value):
            _check(item, rule["items"], f"{name}[{i}]")
    elif kind == "string" and not value.strip():
        raise ValueError(f"{name} 不能为空")
    elif kind in ("number", "integer") and (not math.isfinite(value) or value < rule.get("minimum", 0)):
        raise ValueError(f"{name} 数值越界")


def frame_at(beat):
    # 半帧向上取整；镜头只对累计边界取整，避免累积误差。
    return (beat * 60 * FPS * 2 + BPM) // (2 * BPM)


def validate(edl):
    _check(edl, SCHEMA, "EDL")
    previous = 0
    boundaries = {0}
    for scene in edl["scenes"]:
        end, layout = scene["end_beat"], scene["layout"]
        flags = set(scene["overlays"])
        if end <= previous or end > SECTION_BEATS[-1]:
            raise ValueError("镜头节拍必须递增且在 120 秒内")
        for key in ("source", "right", "telemetry"):
            if key in scene and scene[key]["out"] <= scene[key]["in"]:
                raise ValueError(f"{key} 出点必须晚于入点")
        if (layout == "split") != ("right" in scene) or scene.get("right", {}).get("kind") == "map":
            raise ValueError("分屏需要左右两份游戏素材")
        if (layout == "map") != (scene["source"]["kind"] == "map") or (layout == "map") != ("trajectory" in flags):
            raise ValueError("地图镜头需要底图和轨迹")
        if flags and "telemetry" not in scene or "discovery" in flags and "hud" not in flags:
            raise ValueError("遥测叠层缺少日志或发现事件缺少 HUD")
        for line in (scene["title"], scene["caption"]):
            if any(s in line for s in ("全网首个", "零封号风险", "\\", ":/", "\n", "\r")) or line.startswith("/"):
                raise ValueError("字幕含有路径、换行或禁用宣传词")
        if SECTION_BEATS[5] <= previous < SECTION_BEATS[6] and layout != "safety":
            raise ValueError("安全段必须显示风险说明")
        if previous >= SECTION_BEATS[6] and layout != "end":
            raise ValueError("片尾必须显示项目及赞助链接")
        previous = end
        boundaries.add(end)
    if not set(SECTION_BEATS) <= boundaries:
        raise ValueError("缺少配乐段落切点")
    return edl


def load(path):
    return validate(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def asset(base, name, kind):
    """仅打开本地白名单中的文件；禁止协议、符号链接逃逸和地图私有目录。"""
    limits = {"music": (VIDEO,), "telemetry": (ROOT / "user_data/runs", VIDEO),
              "map": (ROOT / "apmap/maps/cache", VIDEO),
              "image": (ROOT / "user_data/runs", ROOT / "logs/mcp/observations", VIDEO),
              "clip": (VIDEO,)}
    if Path(name).is_absolute() or ":" in name or name.startswith(("/", "\\")):
        raise ValueError("素材路径必须是相对本地路径")
    p = (base / name).resolve()
    if not any(p.is_relative_to(root) for root in limits[kind]) or not p.is_file():
        raise ValueError(f"找不到允许范围内的 {kind} 素材")
    suffixes = {"music": (".wav",), "telemetry": (".jsonl",), "map": (".png",),
                "image": (".png", ".jpg", ".jpeg"), "clip": (".mov", ".mp4", ".mkv", ".avi")}
    if p.suffix.lower() not in suffixes[kind]:
        raise ValueError(f"{kind} 素材扩展名无效")
    return p
