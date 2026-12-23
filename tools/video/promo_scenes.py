"""各段美术与运动设计，BGR 1080p 原尺寸绘制。"""
import math

import cv2
import numpy as np

from tools.video.promo_data import contour_tile
from tools.video.promo_motion import (
    H,W,AA,INK,DEEP,WHITE,MINT,DIM,GRID,RED,GOLD,back,brackets,camera,circle,cubic,
    expo,glow,line,path,progress_path,pt,ripple,roll,scan,stamp,txt,typeline,unit,
)

FOLIO = (45,39,26)
LIGHT = (196,210,189)


def base(color=INK):
    im = np.empty((H,W,3),np.uint8)
    im[:] = color
    return im


def symbol(im, kind, center, scale=1, color=MINT):
    x,y = center
    def poly(points,w=3,closed=False):
        path(im,[(x+i*scale,y+j*scale) for i,j in points],color,max(1,round(w*scale)),closed)
    if kind=='mount':
        poly([(-27,-8),(-18,-3),(5,-5),(15,-20),(22,-17),(23,-9),(32,-4),(25,0),(17,-1),(10,12),(-12,12),(-21,7)])
        poly([(-25,-8),(-32,4),(-38,2)])
        poly([(-14,11),(-18,25),(-23,25)])
        poly([(6,12),(12,24),(18,24)])
        poly([(-7,-6),(-5,-13),(4,-13),(5,-6)])
    elif kind=='desktop':
        poly([(-27,-20),(27,-20),(27,15),(-27,15)],3,True)
        poly([(0,15),(0,23),(-15,23),(15,23)])
    elif kind=='repeat':
        poly([(-25,1),(-25,-13),(-14,-22),(17,-22),(26,-12),(26,-5)])
        poly([(17,-12),(26,-4),(33,-13)])
        poly([(25,4),(25,15),(14,23),(-16,23),(-25,14),(-25,6)])
        poly([(-32,13),(-25,5),(-17,13)])
    elif kind=='size':
        poly([(-26,-4),(-26,-18),(-9,-18)])
        poly([(26,4),(26,18),(9,18)])
        poly([(-22,14),(20,-13)])
    else:
        poly([(-18,-16),(18,0),(-18,16),(-10,0)],3,True)


def topbar(im, label, mark, t):
    x = 80
    circle(im,(x+7,66),6,MINT,-1)
    txt(im,x+28,47,label,29,WHITE,mono=True,bold=True)
    line(im,(x,104),(1840,104),GRID,1)
    txt(im,1838,47,mark,25,DIM,mono=True,align="right")
    line(im,(x,104),(x+90+60*(t%2)/2,104),MINT,2)


class Board:
    def __init__(self,data):
        self.rect = (590,141,1250,700)
        _,_,w,h = self.rect
        points = data.waypoints
        low,high = points.min(axis=0),points.max(axis=0)
        self.scale = min((w-195)/(high[0]-low[0]),(h-128)/(high[1]-low[1]))
        self.center = (high+low)*.5
        factor = data.maps[data.region].shape[1]/8192
        matrix = np.float64([[factor/self.scale,0,factor*(self.center[0]-w/2/self.scale)],
                             [0,factor/self.scale,factor*(self.center[1]-h/2/self.scale)]])
        tile = cv2.warpAffine(data.maps[data.region],matrix,(w,h),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
        self.tile = contour_tile(tile)
        for x in range(26,w,76):
            for y in range(20,h,76):
                circle(self.tile,(x,y),1,(104,109,82),-1)
        for poly in data.zones:
            v = np.rint(self.project(poly)).astype(np.int32)
            cv2.fillPoly(self.tile,[v],(49,48,82),AA)
            cv2.polylines(self.tile,[v],True,RED,2,AA)
            cv2.polylines(self.tile,[v],True,(78,69,119),9,AA)
            cv2.polylines(self.tile,[v],True,RED,2,AA)
        self.route = self.project(points)
        self.find = self.project(np.array(data.found))
        dots = self.project(data.habitats)
        keep = (dots[:,0]>15)&(dots[:,0]<w-15)&(dots[:,1]>15)&(dots[:,1]<h-15)
        self.dots = dots[keep]

    def project(self,points):
        return (points-self.center)*self.scale+np.array(self.rect[2:])/2

    def draw(self, scene, t):
        im = self.tile.copy()
        route,found = self.route,self.find
        for i,p in enumerate(self.dots):
            amount = back((t-.5*(i%3))/.45) if scene=="route" else 1
            if amount<=0:
                continue
            color = DIM
            if scene in ("found","scan") and (scene=="found" or np.linalg.norm(p-found)<=t*740):
                color = MINT
            circle(im,p,3.4*amount,color,-1)
        path(im,route,(85,94,64),2)
        f = cubic((t-.25)/1.45) if scene=="route" else 1.
        tip = progress_path(im,route,f,MINT,4)
        for p in route:
            circle(im,p,3,MINT,-1)
        if scene=="route":
            glow(im,tip,28)
            circle(im,tip,7,WHITE,-1)
        elif scene=="mount":
            target = route[0]
            depart = target+np.array([105.,-40.])
            jump = cubic(t/.5)
            pos = depart+(target-depart)*jump
            pos[1] -= 50*math.sin(jump*math.pi)
            ripple(im,target,88,t)
            if t>=.5:
                symbol(im,'mount',pos+np.array([0.,-26]),1.05*back((t-.5)/.45))
            circle(im,pos,8,WHITE,-1)
        elif scene=="scan":
            radius = int(t*740)+2
            circle(im,found,radius,(110,190,135),2)
            scan(im,found,127,t/2)
            ripple(im,found,105,t)
        else:
            glow(im,found,62,GOLD)
            ripple(im,found,88,t,GOLD)
            circle(im,found,9,GOLD,-1)
            brackets(im,found,26,t/.5)
        return im


def profile(im, data, labels, t):
    # 4 秒连续镜头。水平位置沿重采样的实跑时间段推进。
    x,y,w,h = 590,141,1250,700
    panel = im[y:y+h,x:x+w]
    panel[:] = DEEP
    for j in range(55,h,80):
        line(panel,(0,j),(w,j),GRID,1)
    for j in range(round(60-(125*t)%76),w,76):
        line(panel,(j,h-72),(j,h-62),DIM,1)
    values = data.profile
    # 将山脊与沟底对齐 2 秒和 2.5 秒的乐拍；曲线本身仍来自原记录。
    cursor = np.interp(t,[0,.5,1,1.5,2,2.5,3,4],[.27,.38,.46,.59,.76,.91,.94,1.])
    xx = np.arange(-5,w+5,4)
    def surface(xcoords):
        v = np.interp(cursor+(xcoords-520)/2250,np.linspace(0,1,len(values)),values)
        return 458-57*v
    heights = surface(xx)
    pts = np.column_stack((xx,heights))
    filled = np.vstack((pts,[w,h],[0,h])).astype(np.int32)
    cv2.fillPoly(panel,[filled],(59,66,43),AA)
    for dy in (17,41,75):
        path(panel,pts+[0,dy],(71,80,49),1)
    path(panel,pts,MINT,3)
    for i in range(0,len(xx)-5,8):
        path(panel,pts[i:i+5]-[0,95],LIGHT,2)
    yy = float(surface(np.array([520]))[0])
    # 先探地，再回到目标高度继续；51 m 是本次探地的测量结果。
    dip = cubic((t-2.0)/.5)*(1-cubic((t-3.0)/.5))
    mount_y = yy-95+95*dip
    line(panel,(520,yy),(520,mount_y),GOLD,2)
    circle(panel,(520,mount_y),5,GOLD,-1)
    symbol(panel,"mount",(520,mount_y-28),1.13,WHITE)
    if 2.5<=t<3.3:
        ripple(panel,(520,yy),73,(t-2.5)*1.3,GOLD)
    txt(panel,550,mount_y-88,labels["goal"] if t<2.5 else
        f'{labels["agl"]} {data.touch:.0f} {labels["meter"]}',29,GOLD if t>=2.5 else DIM,mono=True)
    if .5<=t<2:
        txt(panel,550,70,labels["slope"],28,MINT)
    path(panel,[(0,h-1),(w-1,h-1),(w-1,0)],GRID,1)


def logic(im,board,data,L,view,i,t):
    topbar(im,L["name"],L["tag"],t)
    txt(im,80,200,f"{i+1:02d}",186,WHITE,mono=True,bold=True,wipe=expo(t/.4))
    line(im,(84,443),(460,443),GRID,1)
    txt(im,84,478,L["steps"][i],63,MINT,mono=True,bold=True,wipe=expo(t/.45))
    if view=="mount" and t>=.5:
        txt(im,88,575,L["mount"],39,WHITE,mono=True,wipe=expo((t-.5)/.42))
    if view=="touch" and t>=.5:
        txt(im,88,571,f'{data.touch:.0f} {L["meter"]}',66,WHITE,mono=True)
    if view=="found":
        txt(im,87,576,typeline(" / ".join(f"{n:.0f}" for n in data.found),t/.8),35,GOLD,mono=True)
    if view in ("rise","touch"):
        profile(im,data,L,t+(2 if view=="touch" else 0))
    else:
        x,y,w,h = board.rect
        im[y:y+h,x:x+w] = board.draw(view,t)
    line(im,(80,886),(1840,886),GRID,1)
    for j,name in enumerate(L['steps']):
        x = 80+299*j
        line(im,(x,915),(x+258,915),GRID,3)
        if j<=i:
            line(im,(x,915),(x+258*(unit(t/2) if j==i else 1),915),MINT,3)
        txt(im,x,948,name,24,WHITE if j==i else DIM,mono=True)
    return im


def clock_frame(L,t):
    im = base((9,8,6))
    txt(im,960,429,typeline(L["clock"],(t+.01)/1.45),100,WHITE,mono=True,align="center")
    if int(t*2)%2==0:
        line(im,(950,595),(970,595),MINT,4)
    return im


def gameplay(im,L,data,s,t,absolute):
    view=s["view"]
    if view=="hook":
        # 钟面位置匹配前一镜。第二小节由时刻切换到片名。
        if t<2:
            txt(im,960,429,L['clock'],100,WHITE,mono=True,align="center")
        else:
            reveal=expo((t-2)/.75)
            txt(im,112,545,L["tag"],31,MINT,mono=True,bold=True,wipe=reveal)
            txt(im,104,568,L["name"],152,WHITE,bold=True,wipe=reveal)
            txt(im,115,790,L["sub"],46,WHITE,wipe=expo((t-2.5)/.65))
            line(im,(116,895),(116+int(460*reveal),895),MINT,3)
        return im

    a,b=s["telemetry"]
    sampled=a+(b-a)*unit(t/2)
    height=np.interp(sampled,data.heights[:,0],data.heights[:,1])
    # 前景 HUD 以独立速度轻移；真实底图的运动由镜头取景决定。
    dx=round(7*math.sin(absolute*math.pi/4))
    x,y=106+dx,116
    cv2.rectangle(im,(x-21,y-12),(x+189,y+139),INK,-1)
    txt(im,x,y,L["agl"],26,MINT,mono=True)
    txt(im,x,y+36,f"{height:04.1f}",50,WHITE,mono=True,bold=True)
    txt(im,x+150,y+57,L["meter"],25,DIM,mono=True)
    for n in range(max(0,int(height)-12),int(height)+13):
        if n%2==0:
            yy=round(400+(height-n)*9)
            line(im,(x-16,yy),(x+16 if n%10==0 else x,yy),WHITE,2)
            if n%10==0:
                txt(im,x+24,yy-15,str(n),25,WHITE,mono=True)
    radar(im,L,data,sampled,view=="find_game",t,dx)
    txt(im,109,855,s["caption"],65,WHITE,bold=True,wipe=expo(t/.25))
    line(im,(116,969),(116+168*unit(t/2),969),MINT,4)
    return im


def radar(im,L,data,t,found,local_t,dx):
    # 雷达中心取同一时刻的定位点，发现标点使用日志事件自己的坐标。
    recent=[]
    for seg in data.tracks:
        if seg[0,0]<=t and seg[-1,0]>=t-50:
            end=np.searchsorted(seg[:,0],t,side='right')
            begin=np.searchsorted(seg[:,0],t-50)
            if end>begin:
                recent.append(seg[begin:end,1:])
    last=recent[-1][-1] if recent else data.found
    side=326 if found else 223
    x,y=W-82-side-dx,111
    pane=im[y:y+side,x:x+side]
    pane[:]=INK
    center=np.array([side/2,side/2])
    for i in range(25,side,42):
        line(pane,(i,0),(i,side),GRID,1)
        line(pane,(0,i),(side,i),GRID,1)
    scale=min(.85,.34*side/max(1,np.linalg.norm(np.array(data.found)-last))) if found else .55
    for pts in recent:
        path(pane,(pts-last)*scale+center,MINT,3)
    scan(pane,center,side*.38,local_t*.5)
    circle(pane,center,5,WHITE,-1)
    if found:
        target=(np.array(data.found)-last)*scale+center
        glow(pane,target,32,GOLD)
        circle(pane,target,6,GOLD,-1)
        brackets(pane,target,18,local_t/.5)
    txt(pane,12,8,L["found"] if found else L["scan"],20,GOLD if found else MINT,mono=True)
    if found:
        txt(pane,12,side-42,typeline(" / ".join(f"{v:.0f}" for v in data.found),local_t/.75),25,WHITE,mono=True)

