"""原创插画的镜头运动、吉祥物表演和节拍动效。所有颜色均为 BGR。"""
from functools import lru_cache
import math

import cv2
import numpy as np

from tools.video.edl import ROOT
from tools.video.promo_motion import (
    AA, H, W, back, cubic, glyphs, line, stamp, unit,
)

AZURE = (248,189,56)
GOLD = (146,215,243)
CREAM = (235,248,255)
NAVY = (58,33,26)
PEACH = (195,191,252)
MUTED = (201,206,213)


def read_image(path, flags=cv2.IMREAD_COLOR):
    image = cv2.imdecode(np.fromfile(path, np.uint8), flags)
    if image is None:
        raise ValueError(f"图片解码失败 {path.name}")
    return image


def star(im, x, y, radius, color):
    pts = np.array([(0,-1),(.18,-.19),(.77,0),(.18,.18),(0,1),(-.18,.18),(-.77,0),(-.18,-.19)])
    cv2.fillPoly(im,[np.rint(pts*radius+(x,y)).astype(np.int32)],color,AA)


def trim_sprite(raw):
    x,y,w,h = cv2.boundingRect(cv2.findNonZero(raw[:,:,3]))
    return raw[y:y+h,x:x+w]


class Mascot:
    def __init__(self):
        self.frames = {}
        for path in (ROOT/"assets/ui/mascot").glob("*.png"):
            raw = trim_sprite(read_image(path,cv2.IMREAD_UNCHANGED))
            raw = cv2.copyMakeBorder(raw,16,16,16,16,cv2.BORDER_CONSTANT)
            self.frames[path.stem] = raw

    def draw(self, im, pose, center, height, age, clock):
        blink = clock%2 < .11
        if blink and age>.5 and pose in ("01_idle","03_success","07_scanning"):
            pose = "03_success" if pose=="01_idle" else "01_idle"
        sprite = self.frames[pose]
        pop = max(.012, back(age/.40))
        flap = .026*math.sin(clock*8*math.pi)
        bounce = 4.3*math.sin(clock*math.pi)
        sy = height/sprite.shape[0]*pop
        sx = sy*(1+flap+.22*(1-pop))
        pet = cv2.resize(sprite,(max(1,round(sprite.shape[1]*sx)),max(1,round(sprite.shape[0]*sy))),
                         interpolation=cv2.INTER_AREA if sy<1 else cv2.INTER_CUBIC)
        x,y = center[0]-pet.shape[1]/2, center[1]-pet.shape[0]/2+bounce
        alpha = pet[:,:,3]
        halo = cv2.GaussianBlur(cv2.dilate(alpha,np.ones((5,5),np.uint8)),(0,0),3)
        stamp(im,(255,224,161),halo,x,y)
        stamp(im,pet[:,:,:3],alpha,x,y)


class Illustration:
    def __init__(self, path):
        self.name = path.stem
        image = cv2.resize(read_image(path),(W,H),interpolation=cv2.INTER_LANCZOS4)
        self.image = cv2.addWeighted(image,1.16,cv2.GaussianBlur(image,(0,0),1.25),-.16,0)
        # 低分辨率位移场平滑插值，避免剪纸边缘接缝。外围与角色分别移动。
        y,x = np.mgrid[0:H:69j,0:W:121j].astype(np.float32)
        self.x,self.y = x,y
        self.body = np.exp(-((x-W*.49)/(W*.21))**2-((y-H*.57)/(H*.42))**2)
        self.bokeh = cv2.GaussianBlur(cv2.resize(image,(240,135)),(0,0),3)
        self.bokeh = cv2.resize(self.bokeh,(W,H))
        if self.name=="end_wave":
            alpha = np.interp(np.arange(W),[0,690,900,1110,W],[0,0,.49,.93,.95]).astype(np.float32)
            self.panel = cv2.addWeighted(self.bokeh,.22,np.full_like(image,NAVY),.78,0)
            self.mask = np.broadcast_to(alpha,(H,W)).copy()

    def frame(self,t,duration):
        u = unit(t/duration)
        wave = math.sin(t*math.pi)
        zoom = 1.032 + .082*cubic(u)
        cx,cy = W*.5,H*.50
        if self.name=="logic_map":
            push = cubic((t-1.16)/.84)
            zoom += .90*push
            cx += W*.197*push
            cy += H*.12*push
        if self.name=="end_wave":
            cx += 400/zoom
        x = (self.x-W/2)/zoom+cx + 7*math.sin(t*.65)*self.body
        y = (self.y-H/2)/zoom+cy - 4.3*wave*self.body
        if self.name=="end_wave":
            # 将挥手局部位移锚定在原画的手腕。
            hand = np.exp(-((x-W*.365)/94)**2-((y-H*.48)/100)**2)
            x += 8.5*math.sin(5.2*t)*hand
            y += 5*math.cos(5.2*t)*hand
        # 精确填充两端采样点，让小网格与像素中心一致。
        field = np.dstack((x,y))
        field = cv2.warpAffine(field,np.float32([[(W-1)/120,0,0],[0,(H-1)/68,0]]),(W,H),
                               flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        im = cv2.remap(self.image,field,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
        band = (self.x+.40*self.y)/(W+.40*H)
        sweep = np.exp(-((band-(1.65*u-.27))/.065)**2)
        light = (sweep*(4+4*math.cos(t*math.tau*2)) + 1.6*(1+math.cos(t*math.tau*2))*self.body)
        light = cv2.resize(light.astype(np.uint8),(W,H))
        cv2.add(im,cv2.merge((light,light,light)),dst=im)
        if self.name=="end_wave":
            im = cv2.blendLinear(im,self.panel,1-self.mask,self.mask)
        return im


@lru_cache(maxsize=900)
def letter(character,size,ink):
    mask = cv2.copyMakeBorder(glyphs(character,size,False,True),6,9,6,9,cv2.BORDER_CONSTANT)
    h,w = mask.shape
    rgba = np.zeros((h,w,4),np.uint8)
    outline = cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5)))
    shadow = cv2.GaussianBlur(np.roll(cv2.dilate(outline,np.ones((3,3),np.uint8)),(3,2),(0,1)),(7,7),1.5)
    # Premultiply and then convert back to straight alpha for reuse over any shot.
    alpha = np.zeros((h,w),np.float32)
    rgb = np.zeros((h,w,3),np.float32)
    for shape,color,opacity in ((shadow,NAVY,.96),(outline,CREAM,.78),(mask,ink,1)):
        a = shape.astype(np.float32)/255*opacity
        rgb = rgb*(1-a[:,:,None])+a[:,:,None]*color
        alpha = alpha*(1-a)+a
    rgba[:,:,:3] = np.clip(rgb/np.maximum(alpha[:,:,None],1e-6),0,255)
    rgba[:,:,3] = np.rint(alpha*255)
    return rgba


def caption(im,x,y,message,size,t,keyword="",accent=AZURE):
    index = message.find(keyword) if keyword else -1
    for i,ch in enumerate(message):
        age = t-i*.033
        if age<0:
            break
        color = accent if index>=0 and index<=i<index+len(keyword) else (222,238,246)
        glyph = letter(ch,size,color)
        u = unit(age/.23)
        dy = (1-u)*11 - 10*math.sin(u*math.pi)
        mask = glyph[:,:,3] if age>.085 else (glyph[:,:,3]*unit(age/.085)).astype(np.uint8)
        stamp(im,glyph[:,:,:3],mask,x-6,y-6+dy)
        x += glyph.shape[1]-19


class Particles:
    def __init__(self):
        rng = np.random.default_rng(79)
        self.seeds = rng.uniform(size=(66,6))
        hy,hx=np.mgrid[-16:17,-16:17]
        self.aura=np.rint(66*np.exp(-(hx*hx+hy*hy)/63)).astype(np.uint8)
        theta = np.linspace(0,2*math.pi,26)
        # A narrow tip and a small notch on the rounded edge of the peach petal.
        self.petal = np.column_stack((np.cos(theta)*(1+.35*np.sin(theta)),
                                     1.65*np.sin(theta)-.40*np.exp(-((theta-math.pi/2)/.23)**2)))

    def draw(self, im, t, dense=False, margins=False):
        for i,(a,b,c,d,e,f) in enumerate(self.seeds[:56 if dense else 30]):
            depth = .45+1.05*c
            x = (a*(W+80)+t*(19+30*d)*depth+24*math.sin(t*.72+9*f))%(W+80)-40
            y = (b*(H+70)+t*(10+23*e)*depth+11*math.cos(t*.91+8*d))%(H+70)-35
            if margins and (76<x<W-72 and 112<y<H-100):
                continue
            radius = (2.8+3.8*d)*depth
            if i%6 in (0,1):
                phi = t*(.65+d)+9*f
                rot = np.array([[math.cos(phi),math.sin(phi)],[-math.sin(phi),math.cos(phi)]])
                shape = self.petal*[.36+.64*abs(math.cos(t+6*a)),1]
                pts = shape@rot*radius+[x,y]
                color = (175+int(30*c),162+int(36*c),208+int(40*c))
                cv2.fillPoly(im,[np.rint(pts).astype(np.int32)],color,AA)
                line(im,(x,y),pts[6],(193,184,241),1)
            elif i%6==2:
                wing = abs(math.sin(t*7+a*15))
                stamp(im,(255,209,115),self.aura,x-16,y-16)
                for direction in (-1,1):
                    cx = round(x+direction*(2+wing*radius*.48))
                    cy = round(y-radius*.16)
                    cv2.ellipse(im,(cx,cy),(max(1,round(radius*.45*wing)),max(2,round(radius))),
                                direction*39,0,360,(238,187,92),-1,AA)
                    cv2.circle(im,(cx,round(y+radius*.48)),max(1,round(radius*.35)),(233,205,121),-1,AA)
                line(im,(x,y-radius*.45),(x,y+radius*.65),(255,242,194),1)
            else:
                gleam = max(0, math.sin(3.0*t+13*f))
                star(im,x,y,radius*(.22+gleam),GOLD if c>.4 else CREAM)

    def glints(self,im,name,t):
        # Sweeping light travels between painted details, avoiding faces.
        positions = {"hook_sleepy":[(.13,.38),(.84,.14),(.92,.28),(.21,.81)],
                     "logic_map":[(.68,.61),(.77,.49),(.86,.56),(.76,.75)],
                     "found":[(.63,.46),(.79,.33),(.88,.59),(.66,.70)],
                     "end_wave":[(.075,.32),(.31,.16),(.40,.23),(.30,.68)]}
        for i,(x,y) in enumerate(positions[name]):
            pulse = max(0,math.cos((t*2-i*.36)*math.pi))**5
            if pulse>.02:
                radius = 4+16*pulse
                star(im,W*x,H*y,radius,(223,238,255))
                star(im,W*x,H*y,radius*.45,CREAM)


def anime_transition(old, im, mode, frame):
    count = 24
    if old is None or mode=="cut" or frame>=count:
        return im
    u = cubic((frame+1)/count)
    if mode in ("petals","slash"):
        out = old.copy()
        y = np.arange(H)
        edge = -370+(W+740)*u+(H/2-y)*.48
        if mode=="petals":
            edge += 68*np.sin(y/114+u*5)+27*np.sin(y/42-u*3)
        boundary = np.column_stack((edge,y)).astype(np.int32)
        poly = np.vstack(([[-1000,0]],boundary,[[-1000,H]]))
        mask = np.zeros((H,W),np.uint8)
        cv2.fillPoly(mask,[poly],255)
        cv2.copyTo(im,mask,out)
        cv2.polylines(out,[boundary],False,PEACH if mode=="petals" else GOLD,12,AA)
        cv2.polylines(out,[boundary],False,CREAM,4,AA)
        if mode=="petals":
            for i in range(26):
                py=(i*97+frame*5)%H
                px=round(edge[py]+64*math.sin(i*2.4+u*4))
                cv2.ellipse(out,(px,py),(5+i%6,14+i%7),i*59+frame*3,0,360,PEACH,-1,AA)
        return out
    if mode=="iris":
        r=round(1230*u)
        mask=np.zeros((H,W),np.uint8)
        cv2.circle(mask,(960,540),r,255,-1,AA)
        out=old.copy()
        cv2.copyTo(im,mask,out)
        cv2.circle(out,(960,540),r,GOLD,5,AA)
        return out
    if mode in ("speed","zoom"):
        # Orient streaks around the vanishing point during the match zoom.
        mat=cv2.getRotationMatrix2D((W*.61,H*.48),0,1+.14*(1-u))
        moved=cv2.warpAffine(im,mat,(W,H),borderMode=cv2.BORDER_REPLICATE)
        out=cv2.addWeighted(old,1-u,moved,u,0)
        if mode=="speed":
            for i in range(32):
                a=math.tau*i/32
                v=np.array([math.cos(a)*1250,math.sin(a)*740])
                center=np.array([960,540])
                line(out,center+v,center+v*(1-.29*math.sin(math.pi*u)),CREAM,2)
        return out
    if mode!="burst":
        raise ValueError(mode)
    out=cv2.addWeighted(old,1-u,im,u,0)
    peak=math.sin(math.pi*u)**4
    out=cv2.addWeighted(out,1-.44*peak,np.full_like(out,CREAM),.44*peak,0)
    for i in range(17):
        a=i*2.4
        r=(80+22*i)*u
        star(out,W*.67+r*math.cos(a),H*.45+r*math.sin(a),18*(1-u),GOLD)
    return out

