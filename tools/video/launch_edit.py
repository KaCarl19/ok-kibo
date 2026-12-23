"""发布预告剪辑表。音乐重音、画面和交付分段共用累计帧边界。"""
from tools.video.promo_edit import BANNED, RUN, default, strings

SECTIONS = ((10, "01_序幕"), (22, "02_标题与功能"), (24, "03_蓄势"),
            (44, "04_实景与轨迹"), (50, "05_运行提示"), (60, "06_发布"))
CARDS = (12.4, 14.8, 17.2, 19.6)
CUTS = (24, 25.8, 27, 28.2, 29.4, 30, 31.2, 33.6, 36, 37.2, 38.4, 42, 43.2)
SLAM = 53


def edit():
    old = default()
    labels = dict(intro=["凌晨四点。","游戏还开着。","人已经睡了。"],
                  name="ok-kibo", subtitle="蓝色星原：旅谣 · 全自动跑图",
                  cards=[["自动规划路线","沿群落分布，连成一条路线。"],["自动传送","切换锚点，接续下一段。"],
                         ["看地形，调高度","沿途探测地形变化。"],["后台运行，不占键鼠","把前台留给自己。"]],
                  pair="两张地图，一次跑完。", found="发现特殊奇波，自动记录坐标。",
                  safety=["跑图使用键鼠模拟，需自行勾选风险提示后运行","不触碰任何付费内容"],
                  free="免费 · 开源", release="1.0 现已发布", scope=old["labels"]["scope"],
                  metrics=old["labels"]["metrics"], units=old["labels"]["units"], regions=old["labels"]["regions"],
                  links=old["labels"]["links"], based="基于 ok-script", agl="AGL", meter="m")
    shots=[]
    def cue(start, view, **fields):
        shots.append(dict(frame=round(start*60), view=view, **fields))
    for i,s in enumerate((0,3.15,6.30)):
        cue(s,"intro",index=i)
    cue(10,"title")
    for i,s in enumerate(CARDS):
        cue(s,"feature",index=i)
    cue(22,"gap")
    sources={1:(92,100),2:(250,263),3:(263,271),4:(338,346),9:(565,573),10:(628,634),11:(637,645)}
    sequence=(1,4,9,11,2,3,"map","map",10,2,"found",9,11)
    for s,which in zip(CUTS,sequence,strict=True):
        if which=="map":
            cue(s,"map",index=int(s==33.6))
        elif which=="found":
            cue(s,"found",source=RUN+"frames/000089.jpg",telemetry=[271.03,271.03])
        else:
            cue(s,"game",source=RUN+f"probe_{which:04}.jpg",telemetry=list(sources[which]))
    cue(44,"safety")
    cue(50,"build")
    cue(SLAM,"end")
    return validate(dict(version=4,fps=60,bpm=100,frames=3600,labels=labels,shots=shots,data=old["data"]))


def validate(plan):
    if any(BANNED.search(s) for s in strings(plan["labels"])):
        raise ValueError("发布预告文字含禁用词")
    frames=[s["frame"] for s in plan["shots"]]
    if frames!=sorted(set(frames)) or frames[0]!=0 or frames[-1]>=3600 or plan["frames"]!=3600:
        raise ValueError("发布预告剪辑边界错误")
    return plan
