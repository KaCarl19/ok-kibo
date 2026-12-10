"""离线输出发布预告。先用 synth launch-v4 生成配乐。"""
import json
from pathlib import Path
import tempfile
import wave

import cv2

from tools.video.build_v3 import contact_sheet, encoder, ffmpeg
from tools.video.edl import ROOT, VIDEO
from tools.video.launch_edit import SECTIONS, edit
from tools.video.launch_picture import Film, ICE
from tools.video.promo_edit import publish, publish_text
from tools.video.promo_motion import transition


def build():
    cv2.setNumThreads(2)
    plan=edit()
    film=Film(plan)
    music=VIDEO/"bgm4.wav"
    with wave.open(str(music)) as audio:
        if audio.getnframes()!=60*audio.getframerate() or audio.getnchannels()!=2:
            raise ValueError("发布预告配乐无效")
    shots=plan["shots"]
    dst=ROOT/"dist_promo"
    editor=dst/"jianying"
    (editor/"无字幕").mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=VIDEO,prefix=".launch-") as tmp:
        tmp=Path(tmp)
        i=0
        previous=None
        for section,(end,name) in enumerate(SECTIONS):
            with encoder(tmp/f"p{section}.mp4",18) as main, encoder(tmp/f"c{section}.mp4",18) as clean:
                while i<len(shots) and shots[i]["frame"]<end*60:
                    shot=shots[i]
                    finish=shots[i+1]["frame"] if i+1<len(shots) else plan["frames"]
                    n=finish-shot["frame"]
                    for j in range(n):
                        a,b=film.frame(shot,j/60,n/60,i)
                        if previous and j<12 and shot["frame"] in (1620,1800,2232,2520):
                            a=transition(previous[0],a,"whip",round(j*15/12))
                            b=transition(previous[1],b,"whip",round(j*15/12))
                        main.write(memoryview(b))
                        clean.write(memoryview(a))
                    previous=(a,b)
                    i+=1
            print(f"{end:.1f} s",flush=True)
        playlist=tmp/"list.txt"
        playlist.write_text("".join(f"file 'p{i}.mp4'\n" for i in range(len(SECTIONS))),"ascii")
        final=tmp/"release.mp4"
        ffmpeg(["-f","concat","-safe","1","-i",playlist,"-i",music,"-map","0:v:0","-map","1:a:0",
                "-c:v","copy","-c:a","aac","-b:a","192k","-map_metadata","-1","-movflags","+faststart",final])
        ffmpeg(["-xerror","-i",final,"-f","null","-"])
        contact_sheet(final,tmp/"sheet.jpg",(1.2,10.85,17.95,25.05,35.48,40.15,46.8,56.6),(10,8,7),ICE)
        for i,(_,name) in enumerate(SECTIONS):
            publish(tmp/f"p{i}.mp4",editor/(name+".mp4"))
            publish(tmp/f"c{i}.mp4",editor/"无字幕"/(name+".mp4"))
        publish(music,editor/"bgm4.wav")
        publish(tmp/"sheet.jpg",VIDEO/"promo_v4_sheet.jpg")
        publish(final,VIDEO/"promo_v4.mp4")
        publish(final,dst/"ok-kibo_发布预告_60s.mp4")
        publish_text(VIDEO/"edl_v4.json",json.dumps(plan,ensure_ascii=False,indent=2)+"\n")


if __name__=="__main__":
    build()
