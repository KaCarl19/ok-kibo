"""离线制作 60 秒样片。python -m tools.video.build_v2 prepare 或 build。"""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path
import subprocess
import tempfile
import wave

import cv2
import numpy as np

from tools.video import edl
from tools.video.build import FFMPEG, FLAGS, cover_uid
from tools.video.promo_cards import Atlas, EndCard, atlas, features
from tools.video.promo_data import Data, map_image
from tools.video.promo_edit import prepare, publish, validate
from tools.video.promo_motion import H,W,INK,WHITE,DIM,camera,cubic,expo,transition,txt
from tools.video.promo_scenes import Board,base,clock_frame,gameplay,logic

STEPS=("route","mount","rise","touch","scan","found")
SHEET_TIMES=(6,15,35.25,43,51.25,57.5)


class Footage:
    def __init__(self,s,duration,base_dir,stack):
        ref=s["source"]
        self.cap=None
        self.frame_index=-1
        self.view=s["view"]
        self.offset=s.get("clip_in",0)
        if Path(ref).suffix.lower() in {".mp4",".avi",".mov",".mkv"}:
            p=edl.asset(base_dir,ref,"clip")
            self.cap=cv2.VideoCapture(str(p))
            stack.callback(self.cap.release)
            self.fps=self.cap.get(cv2.CAP_PROP_FPS)
            if not self.cap.isOpened() or self.fps<=0 or self.cap.get(cv2.CAP_PROP_FRAME_COUNT)/self.fps+1e-6<self.offset+duration:
                raise ValueError("替换片段解码失败或长于素材")
        else:
            raw=map_image(edl.asset(base_dir,ref,"image"))
            self.image=self.safe_view(raw)
        # 低端渐变保证字幕对比度，保留中部游戏颜色。
        ramp=np.interp(np.arange(H),[0,100,530,760,1000,H],[.75,.91,.96,.85,.38,.33])
        self.grade=np.broadcast_to(ramp[:,None,None],(H,W,3)).astype(np.float32)
        self.grade=np.round(self.grade*255).astype(np.uint8)

    @staticmethod
    def safe_view(raw):
        # 先在原始像素抹除 UID，再裁出干净的游戏视口。截图与实录使用同一路径。
        cover_uid(raw)
        h,w=raw.shape[:2]
        return np.ascontiguousarray(raw[round(h*.18):round(h*.80),round(w*.20):round(w*.82)])

    def at(self,t,duration,shot_number):
        if self.cap is not None:
            sec=min(t,.5) if self.view=="find_game" else t
            frame=int((self.offset+sec)*self.fps)
            if frame!=self.frame_index:
                if frame!=self.frame_index+1:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES,frame)
                ok,raw=self.cap.read()
                if not ok:
                    raise ValueError("替换片段读取失败")
                self.image=self.safe_view(raw)
                self.frame_index=frame
        f=t/duration
        sign=1 if shot_number%2 else -1
        zoom=1.04+(.075 if self.view=="hook" else .14)*f
        if self.view=="find_game":
            zoom=1.07+.19*expo(t/.75)
        center=[.5+sign*(f-.5)*.071,.51-.036*f]
        if self.cap is not None and self.view!="find_game":
            zoom=1
            center=[.5,.5]
        if self.view=="game" and shot_number==10 and t<.25:
            center[0]+=.012*math.sin(85*t)*(1-t/.25)
            center[1]+=.009*math.cos(73*t)*(1-t/.25)
        frame=camera(self.image,zoom,center)
        cv2.multiply(frame,self.grade,dst=frame,scale=1/255)
        return frame


class Movie:
    def __init__(self,plan,base_dir):
        self.plan=plan
        self.base=base_dir
        self.data=Data(plan["data"],base_dir)
        self.board=Board(self.data)
        self.atlases=[Atlas(self.data,r) for r in ("xysg","fls")]
        self.end=EndCard()

    def section(self,s,index,start,footage,t):
        L=self.plan["labels"]
        v=s["view"]
        if v=="clock":
            return clock_frame(L,t)
        if footage:
            bg=footage.at(t,s["end"]-start,index)
            return gameplay(bg,L,self.data,s,t,start+t)
        if v in STEPS:
            return logic(base(),self.board,self.data,L,v,STEPS.index(v),t)
        if v=="atlas":
            return atlas(L,s,self.data,self.atlases,t)
        if v=="features":
            return features(L,t)
        if v=="end":
            return self.end.render(L,t)
        raise ValueError(v)


def contact_sheet(mp4,destination):
    cap=cv2.VideoCapture(str(mp4))
    page=np.full((816,1920,3),INK,np.uint8)
    try:
        for i,t in enumerate(SHEET_TIMES):
            cap.set(cv2.CAP_PROP_POS_FRAMES,round(t*60))
            ok,im=cap.read()
            if not ok:
                raise ValueError("无法从交付版本解码联系表")
            x,y=i%3*640,i//3*408
            page[y:y+360,x:x+640]=cv2.resize(im,(640,360),interpolation=cv2.INTER_AREA)
            txt(page,x+16,y+367,f"00:{t:05.2f}",23,DIM,mono=True)
    finally:
        cap.release()
    cv2.imencode(".jpg",page,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tofile(str(destination))


def build(edit):
    plan=validate(json.loads(edit.read_text("utf8")))
    music=edl.asset(edit.parent,plan["music"],"music")
    with wave.open(str(music),"rb") as wav:
        if wav.getnframes()!=60*wav.getframerate():
            raise ValueError("配乐长度错误")
    cv2.setNumThreads(1)
    movie=Movie(plan,edit.parent)
    out=edl.VIDEO/"promo_v2.mp4"
    if any(s.get("source") and (edit.parent/s["source"]).resolve()==out for s in plan["shots"]):
        raise ValueError("成片与输入路径相同")
    with tempfile.TemporaryDirectory(dir=edl.VIDEO,prefix=".promo-v2-") as temp:
        tmp=Path(temp)
        mp4=tmp/out.name
        cmd=[str(FFMPEG),"-nostdin","-hide_banner","-loglevel","error","-f","rawvideo","-pix_fmt","bgr24",
             "-s","1920x1080","-r","60","-i","pipe:0","-i",str(music),"-map","0:v","-map","1:a",
             "-vf","scale=out_color_matrix=bt709,format=yuv420p","-filter_threads","2","-c:v","libx264",
             "-crf","18","-preset","veryfast","-threads","4","-colorspace","bt709","-color_primaries","bt709",
             "-color_trc","bt709","-c:a","aac","-b:a","192k","-map_metadata","-1","-movflags","+faststart",str(mp4)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE,creationflags=FLAGS) as enc:
            try:
                last=None
                start=0
                for index,s in enumerate(plan["shots"]):
                    duration=s["end"]-start
                    with ExitStack() as stack:
                        footage=Footage(s,duration,edit.parent,stack) if "source" in s else None
                        for j in range(round(duration*60)):
                            im=movie.section(s,index,start,footage,j/60)
                            frame=transition(last,im,s["transition"],j)
                            enc.stdin.write(memoryview(frame))
                    last=im
                    start=s["end"]
                    print(f"{start:04.1f} s  {s['view']}",flush=True)
            except BaseException:
                enc.kill()
                raise
            finally:
                enc.stdin.close()
            if enc.wait():
                raise RuntimeError("编码失败")
        contact_sheet(mp4,tmp/"sheet.jpg")
        publish(mp4,out)
        publish(tmp/"sheet.jpg",edl.VIDEO/"promo_v2_sheet.jpg")
    print("metrics",movie.data.metrics,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","build"))
    parser.add_argument("--edl",type=Path,default=edl.VIDEO/"edl_v2.json")
    args=parser.parse_args()
    if args.action=="prepare":
        prepare()
    else:
        build(args.edl.resolve())

