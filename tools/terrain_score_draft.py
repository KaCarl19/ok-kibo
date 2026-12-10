"""地势打分初版（Claude 2026-12-09）：红=高山，蓝=平原。只读地图栅格。"""
import sys; sys.path.insert(0,'.')
import cv2, numpy as np
from src.kibo.obstacles import raster
from src.tasks.KiboRouteTask import _water_mask

def score(reg, k=101):
    img,valid=raster(reg)
    blur=cv2.medianBlur(img,5)
    hsv=cv2.cvtColor(blur,cv2.COLOR_BGR2HSV).astype(int); H,S,V=hsv[...,0],hsv[...,1],hsv[...,2]
    water=_water_mask(reg)
    green=(H>=40)&(H<=80)&(S>=60)&~water
    dark=green&(V<115); light=green&(V>=130)
    grey=(S<55)&(V>=80)&(V<=200)&~water
    v=valid.astype(np.float32)
    dens=lambda m: cv2.blur(m.astype(np.float32)*v,(k,k))/np.maximum(cv2.blur(v,(k,k)),1e-3)
    s=np.clip(dens(grey)+dens(light)-dens(dark)-dens(water),-1,1); s[~valid]=0
    return img,valid,s
