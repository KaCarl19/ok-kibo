"""独立的 120 BPM、60 秒 EDL。仅 prepare 写默认剪辑表，build 保留用户改动。"""
import copy
import json
import re
import shutil
import tempfile
from pathlib import Path

from tools.video.edl import VIDEO

BANNED = re.compile(r"飞|空中|天上|飞行|FLY|FLIGHT|唯一|首个|最|全网|零风险", re.I)
RUN = "../runs/20261210_070045/"
RISK = "跑图使用键鼠模拟，需自行勾选风险提示后运行 · 不触碰任何付费内容"
NIGHTS = ("001941","004500","010714","012429","014037","051954","062017","065103","070045")


def default():
    shots = []
    def shot(end, view, caption="", transition="cut", **fields):
        shots.append(dict(end=end, view=view, caption=caption, transition=transition, **fields))

    shot(2, "clock")
    shot(8, "hook", source=RUN+"probe_0026.jpg")
    for end,view in zip(range(10,21,2),("route","mount","rise","touch","scan","found")):
        shot(end, view, transition="glitch" if view=="found" else "cut")
    # 素材起点（秒）与游戏日志时间独立。替换 source 后按原速取片。
    montage = [
        (22,"probe_0001.jpg",92,100,"它会自己上坐骑。","whip"),
        (24,"probe_0004.jpg",338,346,"我让它沿路线走。","cut"),
        (26,"probe_0009.jpg",565,573,"看地形，调高度。","cut"),
        (28,"probe_0010.jpg",628,634,"落地，校准，继续。","whip"),
        (30,"probe_0011.jpg",637,645,"接着走下一段。","cut"),
        (32,"probe_0002.jpg",250,263,"扫过这片群落。","whip"),
        (34,"probe_0003.jpg",263,271,"然后——","cut"),
        (36,"frames/000089.jpg",271.03,271.03,"找到了。","zoom"),
    ]
    for end,src,a,b,cap,tr in montage:
        shot(end,"find_game" if end==36 else "game",cap,tr,source=RUN+src,
             clip_in=0,telemetry=[a,b])
    shot(44,"atlas","一整晚，两张地图。")
    shot(52,"features")
    shot(60,"end")
    return dict(version=2, fps=60, bpm=120, music="bgm2.wav", shots=shots,
        data=dict(run=RUN+"log.jsonl", region="fls", route="../routes/full-fls-05.json",
                  night_logs=["../runs/20261210_"+s+"/log.jsonl" for s in NIGHTS],
                  profile=[605,629],touch=635.41,event=271.03,
                  maps={r:f"../../apmap/maps/cache/{r}_z7_d2.png" for r in ("xysg","fls")}),
        labels=dict(clock="04:00 AM", tag="AUTO ROUTE", name="ok-kibo",
          sub="蓝色星原：旅谣 · 自动跑图", steps=["ROUTE","TELEPORT","TERRAIN","AGL","SCAN","FOUND"],
          mount="MOUNT", slope="TERRAIN ↑", goal="AGL 50 m", agl="AGL", meter="m",
          route="ROUTE", scan="SCAN", found="FOUND", units=["km","","","h"],
          metrics=["路线距离","覆盖群落","特殊奇波","无人值守"], scope="按任务运行时长计",
          regions=["新芽山谷","弗利斯城邦"], risk=RISK,
          features=["后台运行，不占键鼠","跑完自动补跑，出总结","自动识别坐骑","720p–2K"],
          free="免费，开源。", based="基于 ok-script", vote="下一个功能，由赞助者投票决定。",
          links=[["GitHub","https://github.com/KaCarl19/ok-kibo"],
                 ["爱发电","https://ifdian.net/a/kacarl"],
                 ["GitHub Sponsors","https://github.com/sponsors/KaCarl19"]]))


def strings(obj):
    if isinstance(obj,str):
        yield obj
    elif isinstance(obj,list):
        for item in obj:
            yield from strings(item)
    elif isinstance(obj,dict):
        for item in obj.values():
            yield from strings(item)


SECTION_ENDS = (8,20,36,44,52,60)


def v3_from_v2(original):
    plan = copy.deepcopy(validate(original))
    plan.update(version=3, music="bgm3.wav")
    shots = plan["shots"]
    shots[0].update(end=4, art="hook_sleepy")
    next(s for s in shots if s["view"]=="route")["art"] = "logic_map"
    next(s for s in shots if s["view"]=="find_game")["art"] = "found"
    shots[-1]["art"] = "end_wave"
    transitions = {4:"petals",8:"iris",10:"zoom",20:"speed",26:"slash",
                   34:"burst",36:"iris",44:"petals",52:"slash"}
    start = 0
    for shot in shots:
        shot["transition"] = transitions.get(start,"cut")
        start = shot["end"]
    return validate(plan)


def validate(plan):
    for value in strings([plan["labels"],[s["caption"] for s in plan["shots"]]]):
        if BANNED.search(value):
            raise ValueError("字幕或仪表文字含禁用词")
    if plan["version"] not in (2,3) or (plan["fps"],plan["bpm"]) != (60,120):
        raise ValueError("格式或节拍不符")
    if plan["version"]==3:
        ends = [s["end"] for s in plan["shots"]]
        if any(end not in ends for end in SECTION_ENDS) or any(BANNED.search(v) for v in strings(plan)):
            raise ValueError("v3 六段边界或文案错误")
    start = 0
    for s in plan["shots"]:
        end = s["end"]
        if end <= start or end*2 != int(end*2):
            raise ValueError("剪辑边界必须递增并落在整拍")
        if s["view"] in ("game","find_game") and (end-start>2 or len(s["caption"])>10):
            raise ValueError("游戏蒙太奇时长或字数不符")
        start = end
    if start != 60:
        raise ValueError("成片应为 60 秒")
    return plan


def publish(src, dst):
    """用目标目录继承的 ACL 创建交付文件，并完整回读比对。"""
    import hashlib
    shutil.copyfile(src,dst)
    with Path(src).open("rb") as original, Path(dst).open("rb") as saved:
        if hashlib.file_digest(original,"sha256").digest() != hashlib.file_digest(saved,"sha256").digest():
            raise IOError("交付文件回读失败")


def publish_text(path, body):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)/path.name
        src.write_text(body,encoding="utf8")
        publish(src,path)


def prepare():
    publish_text(VIDEO/"edl_v2.json",json.dumps(validate(default()),ensure_ascii=False,indent=2)+"\n")

