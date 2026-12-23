"""地图回放、功能卡和支持页。坐标单独投影到两张地图的实际底图。"""
import math

import cv2
import numpy as np

from tools.video.edl import ROOT
from tools.video.promo_motion import (
    AA,INK,DEEP,WHITE,MINT,DIM,GRID,GOLD,cubic,expo,back,brackets,circle,
    line,path,progress_path,ripple,roll,stamp,txt,unit,
)
from tools.video.promo_scenes import base,symbol,topbar


class Atlas:
    def __init__(self,data,region):
        parts=data.night[region]
        xy=np.vstack([seg[:,1:] for seg in parts])
        w,h=1030,706
        mid=(xy.min(axis=0)+xy.max(axis=0))/2
        s=min((w-90)/max(1,np.ptp(xy[:,0])),(h-80)/max(1,np.ptp(xy[:,1])))
        offset=np.array([w/2,h/2])-mid*s
        image=data.maps[region]
        f=image.shape[1]/8192
        self.image=cv2.warpAffine(image,np.array([[s/f,0,offset[0]],[0,s/f,offset[1]]]),(w,h))
        self.image=cv2.addWeighted(self.image,.59,np.full_like(self.image,INK),.41,0)
        self.segments=[np.rint(seg[:,1:]*s+offset).astype(np.int32) for seg in parts]
        self.length=np.cumsum([len(seg) for seg in self.segments])
        self.cache=self.image.copy()
        self.done=0

    def frame(self,progress):
        n=round(unit(progress)*self.length[-1])
        i=min(len(self.segments)-1,np.searchsorted(self.length,n))
        if i<self.done:
            self.cache=self.image.copy()
            self.done=0
        for j in range(self.done,i):
            path(self.cache,self.segments[j],INK,5)
            path(self.cache,self.segments[j],MINT,3)
        self.done=i
        im=self.cache.copy()
        seg=self.segments[i][:max(1,n-(self.length[i-1] if i else 0))]
        path(im,seg,INK,6)
        path(im,seg,MINT,3)
        ripple(im,seg[-1],30,progress*5)
        circle(im,seg[-1],6,GOLD,-1)
        return im


def atlas(L,s,data,maps,t):
    im=base()
    topbar(im,L["name"],L["route"],t)
    reg=0 if t<4 else 1
    progress=unit((t%4)/3.65)
    tile=maps[reg].frame(progress)
    im[166:872,808:1838]=tile
    txt(im,808,900,L["regions"][reg],36,WHITE,bold=True)
    txt(im,1838,902,f"{reg+1:02d} / 02",28,DIM,mono=True,align="right")
    for i,(val,name,unit_name) in enumerate(zip(data.metrics,L["metrics"],L["units"])):
        y=192+i*147
        line(im,(84,y),(731,y),GRID,1)
        txt(im,84,y+25,name,33,DIM)
        num=roll(val,t/7.35,1 if i in (0,3) else 0)
        txt(im,729,y+11,num+(" "+unit_name if unit_name else ""),64,WHITE,mono=True,align="right")
    txt(im,84,758,L["scope"],24,DIM)
    txt(im,79,890,s["caption"],57,WHITE,bold=True,wipe=expo(t/.5))
    return im


def features(L,t):
    im=base()
    topbar(im,L["name"],L["tag"],t)
    for i,(value,icon) in enumerate(zip(L["features"],("desktop","repeat","mount","size"))):
        x=80+(i%2)*900
        y=174+(i//2)*295
        active=t>=i*2
        dt=t-i*2
        tint=MINT if active else GRID
        line(im,(x,y),(x+852,y),tint,2)
        if not active:
            continue
        k=back(dt/.48)
        circle(im,(x+55,y+91),max(1,round(41*k)),GRID,1)
        symbol(im,icon,(x+55,y+91),max(.01,k),MINT)
        txt(im,x+126+int((1-k)*54),y+55,value,51,WHITE,bold=True,wipe=expo(dt/.5))
        if dt<1:
            ripple(im,(x+55,y+91),63,dt)
        line(im,(x,y+178),(x+752,y+178),GRID,1)
        line(im,(x,y+178),(x+752*unit(dt/2),y+178),MINT,2)
    if t>=4:
        cv2.rectangle(im,(79,832),(1840,966),DEEP,-1)
        line(im,(80,832),(80,966),GOLD,4)
        txt(im,119,870,L["risk"],38,WHITE)
    return im


class EndCard:
    def __init__(self):
        asset=ROOT/"assets/ui/mascot/03_success.png"
        self.pet=cv2.imdecode(np.fromfile(asset,np.uint8),cv2.IMREAD_UNCHANGED)

    def render(self,L,t):
        im=base()
        topbar(im,L["name"],L["tag"],t)
        # 左侧品牌占位与右侧链接目录共用同一基线。
        cx,cy=388,415
        for i in range(3):
            circle(im,(cx,cy),165+42*i,GRID,1)
        for i in range(16):
            angle=(i/16+t/64)*math.tau
            a=np.array([math.cos(angle),math.sin(angle)])
            line(im,[cx,cy]+a*249,[cx,cy]+a*(263 if i%4==0 else 255),DIM,1)
        r=244
        angle=(t/8-.25)*math.tau
        circle(im,(cx+r*math.cos(angle),cy+r*math.sin(angle)),6,MINT,-1)
        k=max(.12,back(t/.65))
        scale=(1.28+.015*math.sin(t*math.pi))*k
        pet=cv2.resize(self.pet,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
        stamp(im,pet[:,:,:3],pet[:,:,3],cx-pet.shape[1]/2,cy-pet.shape[0]/2+5*math.sin(t*math.pi))
        txt(im,cx,702,L["name"],93,WHITE,bold=True,align="center",wipe=expo(t/.55))
        txt(im,cx,852,L["based"],33,DIM,align="center")
        line(im,(735,160),(735,954),GRID,1)
        txt(im,808,153,L["free"],83,WHITE,bold=True,wipe=expo(t/.55))
        for i,(name,url) in enumerate(L["links"]):
            y=343+148*i
            dt=t-.5*(i+1)
            line(im,(812,y),(1838,y),GRID,1)
            if dt>=0:
                txt(im,813,y+14,name,27,MINT,mono=name!="爱发电")
                txt(im,813,y+53,url,38,WHITE,mono=True,wipe=expo(dt/.48))
        line(im,(813,813),(1838,813),GRID,1)
        if t>=2:
            txt(im,812,857,L["vote"],42,WHITE,wipe=expo((t-2)/.55))
        return im

