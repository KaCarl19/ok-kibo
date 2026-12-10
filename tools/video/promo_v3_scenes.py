"""v3 六段分镜。先合成干净画面，再在单独的副本上排标题、字幕与说明。"""
import math

import cv2
import numpy as np

from tools.video.build_v2 import Footage, STEPS
from tools.video.promo_anime import (
    AZURE, CREAM, GOLD, MUTED, NAVY, Illustration, Mascot, Particles, caption, star,
)
from tools.video.promo_cards import Atlas
from tools.video.promo_data import Data
from tools.video.promo_motion import (
    H,W,back,circle,cubic,expo,line,path,progress_path,roll,txt,unit,
)
from tools.video.promo_scenes import Board, gameplay, profile, symbol


def rule(im,x,y,w):
    star(im,x,y,7,GOLD)
    line(im,(x+14,y),(x+w,y),GOLD,1)


class GradedFootage(Footage):
    @staticmethod
    def safe_view(raw):
        im = Footage.safe_view(raw)
        glow = cv2.resize(im,(max(1,im.shape[1]//6),max(1,im.shape[0]//6)),interpolation=cv2.INTER_AREA)
        glow = cv2.GaussianBlur(cv2.subtract(glow,(144.,144.,144.,0)),(0,0),2)
        glow = cv2.resize(glow,(im.shape[1],im.shape[0]))
        lifted = np.arange(256,dtype=float)
        table = np.clip(np.column_stack([lifted*1.025+3,lifted*1.052+4,lifted*1.075+5]),0,255)
        return cv2.addWeighted(cv2.LUT(im,table.astype(np.uint8)[None,:,:]),1,glow,.16,0)


def outline(im,x,y,w,h):
    bevel=20
    pts=[(x+bevel,y),(x+w-bevel,y),(x+w,y+bevel),(x+w,y+h-bevel),
         (x+w-bevel,y+h),(x+bevel,y+h),(x,y+h-bevel),(x,y+bevel)]
    path(im,pts,(153,141,124),1,True)
    for sx,sy in ((1,1),(-1,-1)):
        px=x if sx==1 else x+w
        py=y if sy==1 else y+h
        path(im,[(px+sx*78,py),(px+sx*bevel,py),(px,py+sy*bevel),(px,py+sy*46)],GOLD,2)


def night_ground(art):
    bg=cv2.resize(art.bokeh,(W,H))
    bg=cv2.addWeighted(bg,.16,np.full_like(bg,(56,36,28)),.84,0)
    # A fine double border and a constellation carry the celestial motif into the diagrams.
    outline(bg,46,36,W-92,H-72)
    stars=[(72,735),(135,677),(206,716),(284,634),(355,648)]
    path(bg,stars,(85,75,64),1)
    for x,y in stars:
        star(bg,x,y,5,(142,140,137))
    return bg


def banner(im,labels,title):
    rule(im,91,104,95)
    txt(im,205,84,labels["name"],27,CREAM,mono=True,bold=True)
    txt(im,1824,84,title,26,MUTED,mono=True,align="right")


def header(im,x,y,value,size,t,accent=GOLD):
    rule(im,x,y-17,155)
    caption(im,x,y,value,size,t,value,accent)


class Film:
    def __init__(self,plan,base):
        self.plan=plan
        self.L=plan["labels"]
        self.data=Data(plan["data"],base)
        self.board=Board(self.data)
        self.atlases=[Atlas(self.data,r) for r in ("xysg","fls")]
        self.art={s["art"]:Illustration(base/"art"/(s["art"]+".png"))
                  for s in plan["shots"] if "art" in s}
        self.ground=night_ground(self.art["end_wave"])
        self.pet=Mascot()
        self.dust=Particles()

    def illustration(self,name,t,length,dense=False):
        im=self.art[name].frame(t,length)
        self.dust.draw(im,t,dense)
        self.dust.glints(im,name,t)
        return im

    def logic(self,view,t):
        L=self.L
        i=STEPS.index(view)
        clean=self.ground.copy()
        self.dust.draw(clean,t+i*2,margins=True)
        outline(clean,578,139,1272,716)
        if view in ("rise","touch"):
            profile(clean,self.data,L,t+(2 if view=="touch" else 0))
        else:
            x,y,w,h=self.board.rect
            clean[y:y+h,x:x+w]=self.board.draw(view,t)
        self.pet.draw(clean,"03_success" if view=="found" else "07_scanning",
                      (296,672),290,t+.06,i*2+t)
        for j in range(6):
            x=92+294*j
            line(clean,(x,929),(x+252,929),(114,101,91),2)
            if j<=i:
                line(clean,(x,929),(x+252*(unit(t/2) if j==i else 1),929),GOLD,3)
        full=clean.copy()
        banner(full,L,L["tag"])
        txt(full,88,167,f"{i+1:02d}",118,CREAM,mono=True,bold=True,wipe=expo(t/.25))
        rule(full,95,342,325)
        txt(full,91,373,L["steps"][i],66,AZURE,mono=True,bold=True,wipe=expo(t/.30))
        if view=="mount":
            txt(full,94,475,L["mount"],33,MUTED,mono=True)
        if view=="touch":
            txt(full,94,475,f'{self.data.touch:.0f} {L["meter"]}',33,GOLD,mono=True)
        if view=="found":
            txt(full,94,475," / ".join(f"{v:.0f}" for v in self.data.found),33,GOLD,mono=True)
        for j,name in enumerate(L["steps"]):
            txt(full,92+294*j,956,name,24,CREAM if i==j else MUTED,mono=True)
        return clean,full

    def atlas(self,shot,t):
        L=self.L
        clean=self.ground.copy()
        self.dust.draw(clean,t+36,True,margins=True)
        reg=int(t>=4)
        tile=self.atlases[reg].frame(unit((t%4)/3.65))
        clean[170:876,794:1824]=tile
        outline(clean,782,158,1054,730)
        # These are map interface readouts, retained as such in the editorial clean plate.
        for i,(value,label,suffix) in enumerate(zip(self.data.metrics,L["metrics"],L["units"])):
            y=172+140*i
            line(clean,(92,y),(725,y),(118,104,90),1)
            txt(clean,94,y+32,label,34,MUTED)
            number=roll(value,t/7.30,1 if i in (0,3) else 0)
            txt(clean,720,y+16,number+(" "+suffix if suffix else ""),61,CREAM,mono=True,align="right")
        txt(clean,94,746,L["scope"],26,MUTED)
        txt(clean,800,919,L["regions"][reg],39,CREAM,bold=True)
        txt(clean,1822,924,f"{reg+1:02d} / 02",28,GOLD,mono=True,align="right")
        full=clean.copy()
        banner(full,L,L["route"])
        header(full,94,897,shot["caption"],58,t)
        return clean,full

    def features(self,t):
        L=self.L
        clean=self.ground.copy()
        self.dust.draw(clean,t+44,margins=True)
        for i,icon in enumerate(("desktop","repeat","mount","size")):
            x=91+i%2*887
            y=176+i//2*284
            age=t-i*2
            if age<0:
                continue
            outline(clean,x,y,845,227)
            ring=max(1,round(47*max(.02,back(age/.4))))
            circle(clean,(x+92,y+111),ring,GOLD,2)
            symbol(clean,icon,(x+92,y+111),max(.02,back(age/.4)),AZURE)
            line(clean,(x+168,y+165),(x+168+round(490*unit(age/1.6)),y+165),(151,136,109),1)
        full=clean.copy()
        banner(full,L,L["tag"])
        for i,value in enumerate(L["features"]):
            age=t-i*2
            if age>=0:
                caption(full,257+i%2*887,252+i//2*284,value,46,age,value[:2],GOLD)
        if t>=4:
            cv2.rectangle(full,(90,814),(1830,971),(69,47,37),-1)
            rule(full,116,851,121)
            txt(full,132,874,L["risk"],41,CREAM,bold=True)
        return clean,full

    def end(self,t):
        L=self.L
        clean=self.illustration("end_wave",t,8)
        if t>=6:
            # 尾奏最后一小节，小向导回到落款旁。
            age=t-6
            wave=math.sin(age*math.tau*1.5)*min(1,age/.25)
            self.pet.draw(clean,"03_success",(1754+7*wave,890-3*abs(wave)),157,age,t)
        full=clean.copy()
        txt(full,969,94,L["name"],41,GOLD,mono=True,bold=True)
        txt(full,1828,99,L["based"],31,CREAM,align="right")
        header(full,971,202,L["free"],76,t)
        for i,(label,url) in enumerate(L["links"]):
            y=359+i*143
            line(full,(972,y),(1830,y),(149,132,116),1)
            age=t-.25*(i+1)
            if age>=0:
                star(full,982,y+40,8,GOLD)
                txt(full,1005,y+20,label,31,AZURE,bold=True,wipe=expo(age/.28))
                txt(full,1003,y+65,url,36,CREAM,mono=True,wipe=expo(age/.45))
        if t>=1.5:
            rule(full,973,827,174)
            caption(full,970,859,L["vote"],39,t-1.5,"赞助者",GOLD)
        return clean,full

    def frame(self,s,index,start,footage,t):
        view=s["view"]
        L=self.L
        length=s["end"]-start
        if view=="clock":
            clean=self.illustration(s["art"],t,length)
            self.pet.draw(clean,"08_afk_sleep",(197,848),152,t-.12,t)
            full=clean.copy()
            # Clock set into the left lower third, clear of the illustrated face.
            panel=full[897:1019,76:562]
            cv2.addWeighted(panel,.18,np.full_like(panel,NAVY),.82,0,dst=panel)
            outline(full,76,897,486,122)
            rule(full,99,923,74)
            txt(full,115,933,L["clock"],62,CREAM,mono=True,bold=True,wipe=expo((t+.05)/.8))
            return clean,full
        if view in STEPS:
            if view=="route":
                clean=self.illustration(s["art"],t,length)
                # Draw the opening route on the illustrated hologram, preserving
                # the route reveal while the camera moves into the vector board.
                route=self.board.route
                norm=(route-route.min(axis=0))/np.maximum(np.ptp(route,axis=0),1)
                push=cubic((t-1.16)/.84)
                zoom=1.032+.082*cubic(t/length)+.90*push
                center=np.array([W*(.5+.197*push),H*(.5+.12*push)])
                points=((norm*[325,150]+[1300,506]-center)*zoom+[W/2,H/2])
                tip=progress_path(clean,points,cubic(t/1.55),GOLD,3)
                star(clean,*tip,10,GOLD)
                full=clean.copy()
                txt(full,93,833,"01",51,CREAM,mono=True,bold=True)
                header(full,94,923,L["steps"][0],62,t,AZURE)
                if t>=1.60:
                    a,b=self.logic(view,1.4+(t-1.6))
                    f=cubic((t-1.60)/.40)
                    clean=cv2.addWeighted(clean,1-f,a,f,0)
                    full=cv2.addWeighted(full,1-f,b,f,0)
                return clean,full
            return self.logic(view,t)
        if view=="atlas":
            return self.atlas(s,t)
        if view=="features":
            return self.features(t)
        if view=="end":
            return self.end(t)
        if view=="find_game" and t>=.5:
            clean=self.illustration(s["art"],t-.5,length-.5,True)
            if t<.80:
                white=unit(1-(t-.5)/.3)**2
                clean=cv2.addWeighted(clean,1-.62*white,np.full_like(clean,CREAM),.62*white,0)
        else:
            clean=footage.at(t,length,index)
            self.dust.draw(clean,start+t,view!="hook")
            if view!="hook":
                gameplay(clean,L,self.data,dict(s,caption=""),t,start+t)
        if view=="find_game":
            self.pet.draw(clean,"03_success",(231,740),189,t,t)
        if view=="hook":
            self.pet.draw(clean,"01_idle",(1560,780),278,t,t)
        full=clean.copy()
        if view=="hook":
            rule(full,110,548,142)
            txt(full,113,568,L["tag"],32,GOLD,mono=True,bold=True)
            txt(full,97,599,L["name"],139,CREAM,bold=True,wipe=expo(t/.52))
            caption(full,113,804,L["sub"],52,t-.20,"自动跑图")
        else:
            value=s["caption"]
            keyword=next((part for part in ("坐骑","路线","高度","校准","下一段","群落","找到") if part in value),value)
            caption(full,111,856,value,67,t,keyword,GOLD if view=="find_game" else AZURE)
        return clean,full

