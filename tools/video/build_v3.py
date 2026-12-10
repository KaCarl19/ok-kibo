"""离线输出 v3 成片、剪映的两套无声分段及八帧联系表。"""
import argparse
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import subprocess
import tempfile
import wave

import cv2
import numpy as np

from tools.video.build import FFMPEG, FLAGS
from tools.video.edl import ROOT, VIDEO
from tools.video.promo_anime import CREAM, NAVY, anime_transition
from tools.video.promo_edit import SECTION_ENDS, publish, publish_text, validate, v3_from_v2
from tools.video.promo_motion import txt
from tools.video.promo_v3_scenes import Film, GradedFootage

DIST = ROOT/"dist_promo"
NAMES = ("01_开场标题","02_跑图逻辑动画","03_实机快剪","04_地图轨迹快放","05_功能卡片与风险提示","06_片尾链接")
SAMPLES = (2.50,8.92,15.12,24.85,35.22,43.50,49.47,57.50)


def ffmpeg(args):
    return subprocess.run([str(FFMPEG),"-nostdin","-hide_banner","-v","error",*map(str,args)],
                          creationflags=FLAGS,check=True)


@contextmanager
def encoder(path,crf=17):
    args=["-nostdin","-hide_banner","-loglevel","error","-f","rawvideo","-pix_fmt","bgr24",
          "-s","1920x1080","-r","60","-i","pipe:0","-an","-vf","scale=out_color_matrix=bt709,format=yuv420p",
          "-filter_threads","2","-c:v","libx264","-crf",str(crf),"-preset","veryfast","-threads","4",
          "-colorspace","bt709","-color_primaries","bt709","-color_trc","bt709","-video_track_timescale","60000",
          "-map_metadata","-1","-movflags","+faststart",str(path)]
    with subprocess.Popen([str(FFMPEG),*args],stdin=subprocess.PIPE,creationflags=FLAGS) as proc:
        try:
            yield proc.stdin
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.stdin.close()
        if proc.wait():
            raise OSError("分段编码失败")


def contact_sheet(video,out,samples=SAMPLES,background=NAVY,foreground=CREAM):
    cap=cv2.VideoCapture(str(video))
    page=np.full((630,1920,3),background,np.uint8)
    try:
        for i,t in enumerate(samples):
            cap.set(cv2.CAP_PROP_POS_FRAMES,round(t*60))
            ok,im=cap.read()
            if not ok:
                raise ValueError("八帧联系表取帧失败")
            x,y=(i%4)*480,(i//4)*315
            page[y:y+270,x:x+480]=cv2.resize(im,(480,270),interpolation=cv2.INTER_AREA)
            txt(page,x+14,y+277,f"00:{t:05.2f}",22,foreground,mono=True)
    finally:
        cap.release()
    cv2.imencode(".jpg",page,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tofile(str(out))


def prepare():
    plan=v3_from_v2(json.loads((VIDEO/"edl_v2.json").read_text("utf8")))
    publish_text(VIDEO/"edl_v3.json",json.dumps(plan,ensure_ascii=False,indent=2)+"\n")


def build():
    cv2.setNumThreads(2)
    plan=validate(json.loads((VIDEO/"edl_v3.json").read_text("utf8")))
    music=VIDEO/plan["music"]
    with wave.open(str(music)) as wav:
        if wav.getnframes()!=60*wav.getframerate() or wav.getnchannels()!=2:
            raise ValueError("配乐时长或声道不符")
    film=Film(plan,VIDEO)
    with tempfile.TemporaryDirectory(dir=VIDEO,prefix=".promo-v3-") as folder:
        tmp=Path(folder)
        last_clean=last_full=None
        start=0
        index=0
        for section,end in enumerate(SECTION_ENDS):
            with encoder(tmp/f"s{section}.mp4") as main, encoder(tmp/f"c{section}.mp4") as clean:
                while start<end:
                    shot=plan["shots"][index]
                    length=shot["end"]-start
                    with ExitStack() as stack:
                        footage=GradedFootage(shot,length,VIDEO,stack) if "source" in shot else None
                        for j in range(round(length*60)):
                            a,b=film.frame(shot,index,start,footage,j/60)
                            clean.write(memoryview(anime_transition(last_clean,a,shot["transition"],j)))
                            main.write(memoryview(anime_transition(last_full,b,shot["transition"],j)))
                        last_clean,last_full=a,b
                    start=shot["end"]
                    index+=1
                    print(f"{start:04.1f} s {shot['view']}",flush=True)
        playlist=tmp/"sections.txt"
        playlist.write_text("".join(f"file 's{i}.mp4'\n" for i in range(6)),encoding="ascii")
        master=tmp/"promo_v3.mp4"
        ffmpeg(["-f","concat","-safe","1","-i",playlist,"-i",music,"-map","0:v","-map","1:a","-c:v","copy",
                "-c:a","aac","-b:a","320k","-map_metadata","-1","-movflags","+faststart",master])
        contact_sheet(master,tmp/"sheet.jpg")
        ffmpeg(["-xerror","-i",master,"-f","null","-"])
        editor=DIST/"jianying"
        (editor/"无字幕").mkdir(parents=True,exist_ok=True)
        for i,name in enumerate(NAMES):
            publish(tmp/f"s{i}.mp4",editor/(name+".mp4"))
            publish(tmp/f"c{i}.mp4",editor/"无字幕"/(name+".mp4"))
        publish(music,editor/"备用配乐_60s.wav")
        publish(tmp/"sheet.jpg",VIDEO/"promo_v3_sheet.jpg")
        publish(master,VIDEO/"promo_v3.mp4")
        publish(master,DIST/"ok-kibo_宣传片_60s.mp4")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","build"))
    if parser.parse_args().action=="prepare":
        prepare()
    else:
        build()

