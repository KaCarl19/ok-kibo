"""v4 离线合成。钴蓝掠光、机械镜环与实跑轨迹组成同一套视觉元素。"""
from functools import lru_cache
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from tools.video.build_v2 import Footage
from tools.video.edl import VIDEO, asset
from tools.video.promo_cards import Atlas
from tools.video.promo_data import Data, map_image
from tools.video.promo_motion import (W,H,brackets,camera,circle,cubic,expo,line,path,
                                      roll,stamp,unit)

ICE=(248,244,237)
BLUE=(248,189,56)
MUTED=(171,165,151)
GRAY=(78,69,54)
TOP=138
HEIGHT=804


@lru_cache(maxsize=100)
def font(size,latin,bold):
    name="bahnschrift.ttf" if latin else ("msyhbd.ttc" if bold else "msyh.ttc")
    f=ImageFont.truetype("C:/Windows/Fonts/"+name,size)
    if latin:
        f.set_variation_by_axes([700 if bold else 450,83 if bold else 94])
    return f


@lru_cache(maxsize=400)
def lettering(value,size,bold,tracking):
    # Distinguish lowercase L from the digit one in the repository owner name.
    f=(ImageFont.truetype("C:/Windows/Fonts/consola.ttf",size)
       if value.startswith("https://") else font(size,value.isascii(),bold))
    # Keep kerning in untracked text, including URLs.
    if tracking:
        widths=[f.getlength(ch)+tracking for ch in value]
        w=math.ceil(sum(widths))
    else:
        w=math.ceil(f.getlength(value))
    pic=Image.new("L",(max(1,w+14),round(size*1.65)+10))
    pen=ImageDraw.Draw(pic)
    if tracking:
        x=5.
        for ch,width in zip(value,widths):
            pen.text((x,2),ch,font=f,fill=255)
            x+=width
    else:
        pen.text((5,2),value,font=f,fill=255)
    return np.asarray(pic.crop(pic.getbbox())).copy()


def label(im,value,x,y,size,color=ICE,*,center=False,bold=True,track=0,reveal=1,scale=1,glow=False):
    mask=lettering(value,size,bold,track)
    if abs(scale-1)>.003:
        mask=cv2.resize(mask,None,fx=scale,fy=scale)
    h,w=mask.shape
    x=round(x-w/2) if center else round(x)
    y=round(y-h/2)
    mask=mask[:,:round(w*unit(reveal))]
    if mask.size:
        if glow:
            soft=cv2.GaussianBlur(cv2.copyMakeBorder(mask,7,7,7,7,cv2.BORDER_CONSTANT),(15,15),3)
            stamp(im,(105,95,76),soft,x-7,y-7)
        stamp(im,color,mask,x,y)


def optics(center,radius,seed):
    """Rasterize an obliquely lit ring at delivery resolution, including fine machining."""
    rng=np.random.default_rng(seed)
    y,x=np.ogrid[:H,:W]
    dx=(x-center[0])/radius
    dy=(y-center[1])/radius
    r=np.hypot(dx,dy)
    theta=np.arctan2(dy,dx)
    key=np.maximum(0,np.cos(theta+1.94))**7
    grain=rng.normal(0,1,(H,W)).astype(np.float32)
    haze=np.exp(-abs(r-1)*9)*(.17+key)
    bevel=(np.exp(-abs(r-1)*175)+.49*np.exp(-abs(r-1.016)*590)
           +.22*np.exp(-abs(r-.976)*450))
    grooves=np.maximum(0,np.sin(r*2040+.7*np.sin(theta*12)))**5
    grooves*=np.exp(-((r-1.041)/.039)**2)
    face=np.maximum(0,1-r**2)**.6*(.55+.45*np.cos(theta+.8))
    glint=bevel*(.16+key)+.23*grooves*(.19+key)
    out=np.stack([4+19*haze+5*face+207*glint,3+11*haze+4*face+174*glint,
                  3+5*haze+3*face+117*glint],axis=-1)
    return np.clip(out+grain[:,:,None]*1.45,0,255).astype(np.uint8)


def hit_flash(im,age):
    if age>=.24:
        return im
    u=1-age/.24
    dx=round(11*u*u*math.cos(age*93))
    dy=round(6*u*u*math.sin(age*112))
    im=cv2.warpAffine(im,np.float32([[1,0,dx],[0,1,dy]]),(W,H),borderMode=cv2.BORDER_REPLICATE)
    d=round(5*u*u)
    if d:
        im[:,:,0]=np.roll(im[:,:,0],d,axis=1)
        im[:,:,2]=np.roll(im[:,:,2],-d,axis=1)
    return cv2.addWeighted(im,1,flare(),u*u,0)


@lru_cache(maxsize=1)
def flare():
    y,x=np.ogrid[-1:1:270j,-1:1:480j]
    a=np.exp(-((x-.58)/.62)**2-((y+.12)/.032)**2)
    b=np.exp(-((x-.64)/.45)**2-((y+.12)/.46)**2)
    return cv2.resize(np.stack([90*a+45*b,77*a+26*b,65*a+10*b],2).astype(np.uint8),(W,H))


def apparatus(im,index,t):
    """Four camera views of the same wireframe instrument: globe, gate, relief, planes."""
    cx,cy=1395,512
    blue=(200,143,57)
    dim=(82,62,32)
    if index==0:
        def globe(lon,lat):
            a=lon+.26*t
            x=np.cos(lat)*np.sin(a)
            y=np.sin(lat)
            z=np.cos(lat)*np.cos(a)
            return np.column_stack((cx+308*x,cy+288*(.88*y-.35*z)))
        angle=np.linspace(-math.pi/2,math.pi/2,96)
        for q in np.linspace(-1.42,1.42,15):
            path(im,globe(angle,q*np.ones_like(angle)),dim,1)
        for q in np.linspace(-1.55,1.55,21):
            path(im,globe(q*np.ones_like(angle),angle),dim,1)
        u=np.linspace(-1.25,min(1.26,-1.25+2.51*expo((t+.08)/1.85)),96)
        route=globe(u,.5*np.sin(2.5*u)-.13*np.cos(5*u))
        path(im,route,blue,4)
        for p in route[::17]:
            circle(im,p,5,ICE,-1)
    elif index==1:
        for k in range(16):
            depth=(k+1.1-(t*.9)%1)
            r=580/(1+.31*depth)
            x=cx+147-42*depth/4
            y=cy-83+21*depth/4
            cv2.ellipse(im,(round(x),round(y)),(round(r*.51),round(r)),26,0,360,
                        blue if k%5==0 else dim,3 if k%5==0 else 1,cv2.LINE_AA)
    else:
        for k in range(42 if index==2 else 29):
            u=np.linspace(-1,1,116)
            v=k/(41 if index==2 else 28)
            x=cx+303*u+121*(v-.5)
            y=cy+282*(v-.5)-u*81
            if index==2:
                z=200*np.exp(-((u+.25-.32*v)/.40)**2-((v-.60)/.38)**2)
                z+=95*np.exp(-((u-.57)/.26)**2-((v-.31)/.42)**2)
                z*=.87+.13*np.sin(9*u+7*v)
                y-=z
            else:
                y+=74*np.tanh(5*(u-.15+.11*np.sin(t)))+22*np.cos(u*3+v)
                y+=42*(k//10)
            active=(k-int(t*14))%27 in (0,1)
            path(im,np.column_stack((x,y)),blue if active else dim,3 if active else 1)


class Film:
    def __init__(self,plan):
        self.l=plan["labels"]
        self.data=Data(plan["data"])
        self.atlas=[Atlas(self.data,r) for r in ("xysg","fls")]
        self.plates=[optics((1420,806),666,1),optics((970,1435),985,2),
                     optics((1480,535),473,3)]
        self.images={}
        self.vignette=None
        self.map_base=[]
        for a in self.atlas:
            gray=cv2.cvtColor(a.image,cv2.COLOR_BGR2GRAY)
            edge=cv2.Canny(cv2.GaussianBlur(gray,(7,7),0),17,39)
            self.map_base.append(np.stack([gray*.40+edge*.14+12,gray*.29+edge*.09+9,
                                           gray*.16+edge*.04+5],2).astype(np.uint8))

    def plate(self,k,t):
        return camera(self.plates[k],1+.014*t,(.5+.003*t,.5))

    def footage(self,shot,t,duration,i):
        p=shot["source"]
        if p not in self.images:
            raw=Footage.safe_view(map_image(asset(VIDEO,p,"image")))
            val=np.arange(256,dtype=float)
            # Cool shadows, warm shoulder, preserve luminance detail in bright skies.
            lut=np.stack([np.interp(val,[0,48,142,230,255],v) for v in
                         ([6,46,134,211,239],[5,42,139,225,246],[4,33,132,234,252])],1)
            raw=cv2.LUT(raw,lut[None].astype(np.uint8))
            grain=np.random.default_rng(i+14).normal(0,1.35,raw.shape[:2]).astype(np.int16)
            self.images[p]=np.clip(raw.astype(np.int16)+grain[:,:,None],0,255).astype(np.uint8)
        found=shot["view"]=="found"
        u=unit(t/duration)
        motion=expo(t/.29) if found else .28*u+.72*u**2.7
        zoom=1.04+(.23 if found else .29)*motion
        sgn=1 if i%2 else -1
        pic=camera(self.images[p],zoom,(.5+sgn*(motion-.4)*.11,.49+.045*motion),(W,HEIGHT))
        if self.vignette is None:
            yy,xx=np.ogrid[-1:1:complex(HEIGHT),-1:1:complex(W)]
            shade=np.clip(1.04-.24*xx**2-.15*yy**2-.17*np.maximum(yy,0),.48,1)
            self.vignette=cv2.merge([(255*shade).astype(np.uint8)]*3)
        cv2.multiply(pic,self.vignette,dst=pic,scale=1/255)
        im=np.zeros((H,W,3),np.uint8)
        im[TOP:TOP+HEIGHT]=pic
        return im

    def hud(self,im,shot,t,duration):
        a,b=shot["telemetry"]
        when=a+(b-a)*unit(t/duration)
        height=np.interp(when,self.data.heights[:,0],self.data.heights[:,1])
        label(im,self.l["agl"],96,78,25,BLUE,track=3)
        label(im,f'{height:04.1f} '+self.l["meter"],179,76,43)
        found=shot["view"]=="found"
        side=159 if found else 107
        cx,cy=1780-side,190+side
        radar=im[cy-side:cy+side+1,cx-side:cx+side+1]
        black=np.zeros_like(radar)
        center=np.array([side,side])
        ring=np.zeros(radar.shape[:2],np.uint8)
        cv2.circle(ring,(side,side),side-6,255,-1)
        recent=[part[(part[:,0]<=when)&(part[:,0]>=when-48),1:] for part in self.data.tracks
                if part[0,0]<=when and part[-1,0]>=when-48]
        recent=[p for p in recent if len(p)]
        last=recent[-1][-1] if recent else np.asarray(self.data.found)
        factor=min(.9,(side-32)/max(1,np.linalg.norm(self.data.found-last))) if found else .7
        for p in recent:
            path(black,(p-last)*factor+center,BLUE,3)
        for r in (side*.33,side*.62,side-8):
            circle(black,center,r,GRAY,1)
        theta=t*2-.8
        line(black,center,center+(side-10)*np.array([math.cos(theta),math.sin(theta)]),MUTED)
        circle(black,center,4,ICE,-1)
        if found:
            target=(self.data.found-last)*factor+center
            brackets(black,target,23,t/.46,BLUE)
            circle(black,target,3,ICE,-1)
        cv2.copyTo(cv2.addWeighted(radar,.21,black,1,0),ring,radar)

    def map_shot(self,index,t):
        im=self.plate(0,t*.34)
        a=self.atlas[index]
        tile=self.map_base[index].copy()
        limit=max(1,round(unit(t/2.10)*a.length[-1]))
        for seg in a.segments:
            visible=seg[:limit]
            path(tile,visible,BLUE,3)
            limit-=len(visible)
            if limit<=0:
                circle(tile,visible[-1],7,ICE,-1)
                break
        im[140:846,768:1798]=tile
        line(im,(768,140),(1798,140),GRAY,1)
        return im

    def frame(self,s,t,duration,i):
        kind=s["view"]
        L=self.l
        idx=s.get("index",0)
        if kind in ("game","found"):
            base=self.footage(s,t,duration,i)
            self.hud(base,s,t,duration)
        elif kind=="map":
            base=self.map_shot(idx,t)
        elif kind=="feature":
            base=self.plate(2,t*.55)
            apparatus(base,idx,t)
        elif kind=="gap":
            base=np.zeros((H,W,3),np.uint8)
            if t>.88:
                strength=cubic((t-.88)/1.12)
                line(base,(960-600*strength,540),(960+600*strength,540),BLUE,1+round(3*strength))
        else:
            k=1 if kind in ("title","end","build") else 0
            base=self.plate(k,t*.58)
            if kind=="intro":
                base=cv2.convertScaleAbs(base,alpha=.25+.24*math.sin(math.pi*unit(t/duration)))
                if idx==2:
                    base=cv2.convertScaleAbs(base,alpha=1-cubic((t-2.25)/.65))
            if kind=="safety":
                base=cv2.convertScaleAbs(base,alpha=.40)
            if kind=="build":
                base=camera(base,1.03+.40*cubic(t/3),(.50,.55))
        full=base.copy()
        if kind=="intro":
            strength=cubic((t+.01)/.43)*(1-cubic((t-duration+.91)/.55))
            color=tuple(round(v*strength) for v in ICE)
            label(full,L["intro"][idx],960,540,53+idx*7,color,center=True,track=3+round(12*(1-expo(t/.85))),
                  reveal=expo(t/.65))
        elif kind in ("title","end"):
            factor=1+.31*math.exp(-t*13)
            y=443 if kind=="title" else 320
            label(full,L["name"],960,y,259 if kind=="title" else 206,center=True,scale=factor,glow=True)
            if kind=="title":
                label(full,L["subtitle"],960,634,50,center=True,track=3,reveal=expo((t-.15)/.65))
            else:
                label(full,L["free"],960,485,47,BLUE,center=True,track=5)
                label(full,L["release"],960,575,56,center=True,reveal=expo((t-.08)/.42))
                for j,(name,url) in enumerate(L["links"]):
                    x=(375,960,1545)[j]
                    label(full,name,x,793,30,BLUE,center=True)
                    label(full,url,x,849,28,center=True,bold=False)
                line(full,(105,725),(1815,725),GRAY,1)
                label(full,L["based"],960,979,29,MUTED,center=True,bold=False)
        elif kind=="feature":
            title,sub=L["cards"][idx]
            line(full,(124,415),(124+124*expo(t/.45),415),BLUE,4)
            label(full,title,118,531,103 if len(title)>7 else 118,
                  scale=1+.09*math.exp(-t*12),reveal=expo((t+.025)/.36))
            label(full,sub,125,680,37,MUTED,bold=False,reveal=expo((t-.10)/.53))
        elif kind=="map":
            label(full,L["regions"][idx],776,904,37,BLUE)
            label(full,L["pair"],120,201,51)
            progress=(idx*2.4+t)/2.98
            for j,val in enumerate(self.data.metrics):
                y=337+139*j
                label(full,L["metrics"][j],126,y,29,MUTED)
                num=roll(val,progress,1 if j in (0,3) else 0)
                label(full,(num+" "+L["units"][j]).strip(),378,y,65)
                line(full,(126,y+58),(674,y+58),GRAY,1)
            label(full,L["scope"],126,892,28,MUTED,bold=False)
        elif kind=="found":
            label(full,L["found"],107,1003,56,reveal=expo((t+.01)/.5))
            label(full," / ".join(f"{v:.0f}" for v in self.data.found),1420,1004,41,BLUE)
        elif kind=="safety":
            line(full,(168,391),(295,391),BLUE,4)
            label(full,L["safety"][0],164,514,64)
            label(full,L["safety"][1],167,655,51,MUTED)
        elif kind=="build":
            label(full,L["free"],960,541,90,center=True,track=round(4+14*cubic(t/3)),reveal=expo(t/.8))
        if kind in ("title","feature","game","found","map","end"):
            return hit_flash(base,t),hit_flash(full,t)
        return base,full
