"""v2 动画与字体。OpenCV / NumPy 合成，Windows GDI 仅负责将系统字体栅格化。"""
from ctypes import POINTER, Structure, byref, c_int, c_long, c_uint, c_void_p, c_wchar_p, sizeof, windll
from functools import lru_cache
import math

import cv2
import numpy as np

W, H = 1920, 1080
AA = cv2.LINE_AA
# BGR
INK, DEEP = (34, 28, 16), (49, 39, 23)
WHITE, MINT, DIM = (232, 245, 241), (181, 247, 134), (168, 188, 174)
GRID, RED, GOLD = (64, 68, 47), (108, 126, 244), (99, 204, 250)


def unit(v):
    return max(0., min(1., v))


def cubic(v):
    v = unit(v)
    return v * v * (3 - 2 * v)


def expo(v):
    v = unit(v)
    return 1 - (2 ** (-9*v) if v < 1 else 0)


def back(v):
    u = unit(v) - 1
    return 1 + 2.5*u**3 + 1.5*u**2


def typeline(value, progress):
    return value[:int(unit(progress)*len(value))]


def roll(value, progress, decimals=0):
    return f"{value * cubic(progress):.{decimals}f}"


def pt(p):
    return tuple(int(round(n)) for n in p)


def line(im, a, b, c=MINT, w=2):
    cv2.line(im, pt(a), pt(b), c, w, AA)


def circle(im, p, r, c=MINT, w=2):
    cv2.circle(im, pt(p), max(0, round(r)), c, w, AA)


def path(im, pts, c=MINT, w=2, closed=False):
    if len(pts) >= 2:
        cv2.polylines(im, [np.rint(pts).astype(np.int32)], closed, c, w, AA)


def progress_path(im, pts, frac, c=MINT, w=4):
    pts = np.asarray(pts, dtype=float)
    dist = np.r_[0., np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    cursor = unit(frac)*dist[-1]
    tip = [np.interp(cursor, dist, pts[:,i]) for i in range(2)]
    path(im, np.vstack((pts[dist < cursor], tip)), c, w)
    return pt(tip)


def ripple(im, center, r, phase, color=MINT):
    phase %= 1
    tint = tuple(round(a + (b-a)*(1-phase)) for a,b in zip(GRID,color))
    circle(im, center, 3+r*phase, tint, 2)


def glow(im, center, r, color=MINT):
    x,y = pt(center)
    r = max(2,round(r))
    x0,y0,x1,y1 = max(0,x-r),max(0,y-r),min(im.shape[1],x+r+1),min(im.shape[0],y+r+1)
    if x1 <= x0 or y1 <= y0:
        return
    yy,xx = np.ogrid[y0-y:y1-y,x0-x:x1-x]
    light = np.exp(-4*(xx*xx+yy*yy)/(r*r))[:,:,None]
    roi = im[y0:y1,x0:x1]
    cv2.add(roi,(light*np.array(color)*.43).astype(np.uint8),dst=roi)


def brackets(im, center, size, frac, color=GOLD):
    x,y = center
    a = size + 68*(1-expo(frac))
    b = max(11,size*.35)
    for sx in (-1,1):
        for sy in (-1,1):
            p = (x+sx*a,y+sy*a)
            line(im,p,(p[0]-sx*b,p[1]),color,3)
            line(im,p,(p[0],p[1]-sy*b),color,3)


def scan(im, center, r, phase):
    deg = phase*360
    for offset in range(0,22,3):
        ang = math.radians(deg-offset)
        color = tuple(round(a+(b-a)*(1-offset/24)) for a,b in zip(GRID,MINT))
        line(im,center,(center[0]+r*math.cos(ang),center[1]+r*math.sin(ang)),color,1)
    circle(im,center,r,GRID,1)


def camera(im, zoom, center, size=(W,H)):
    h,w = im.shape[:2]
    dw,dh = size
    s = max(dw/w,dh/h)*zoom
    cw,ch = max(1,round(dw/s)),max(1,round(dh/s))
    x = round(max(0,min(w-cw,center[0]*w-cw/2)))
    y = round(max(0,min(h-ch,center[1]*h-ch/2)))
    return cv2.resize(im[y:y+ch,x:x+cw],size,interpolation=cv2.INTER_LINEAR)


def transition(old, im, mode, frame):
    if old is None or mode == 'cut' or frame >= 15:
        return im
    u = cubic((frame+1)/15)
    if mode == 'whip':
        shift = min(W,max(1,round(u*W)))
        out = np.concatenate([old[:,shift:],im[:,:shift]],axis=1)
        return cv2.blur(out,(1+int(36*math.sin(math.pi*u))*2,1))
    if mode == 'zoom':
        merged = cv2.addWeighted(old,1-u,im,u,0)
        blur = 0.12*math.sin(u*math.pi)
        return cv2.addWeighted(camera(merged,1+blur,(.5,.5)),.5,camera(merged,1+.3*blur,(.5,.5)),.5,0)
    if mode == 'glitch':
        out = im.copy()
        for i in (1,4,7):
            y = (i*107+17*frame) % (H-30)
            out[y:y+24] = np.roll(old[y:y+24],round((1-u)*62),axis=1)
        return out
    raise ValueError(mode)


class BitmapInfo(Structure):
    _fields_ = [('header', c_uint), ('width', c_int), ('height', c_int),
                ('planes_bits', c_uint), ('compression', c_uint), ('size', c_uint),
                ('xpels', c_int), ('ypels', c_int), ('colors', c_uint), ('needed', c_uint)]


class Size(Structure):
    _fields_ = [('cx',c_long),('cy',c_long)]


def gdi(name, result, *args):
    fn = getattr(windll.gdi32,name)
    fn.argtypes,fn.restype = args,result
    return fn


DC = gdi('CreateCompatibleDC', c_void_p, c_void_p)
FONT = gdi('CreateFontW', c_void_p, *([c_int]*5), *([c_uint]*8), c_wchar_p)
SELECT = gdi('SelectObject', c_void_p, c_void_p, c_void_p)
DELETE = gdi('DeleteObject', c_int, c_void_p)
DROP = gdi('DeleteDC', c_int, c_void_p)
MEASURE = gdi('GetTextExtentPoint32W', c_int,c_void_p,c_wchar_p,c_int,POINTER(Size))
DIB = gdi('CreateDIBSection', c_void_p,c_void_p,POINTER(BitmapInfo),c_uint,POINTER(c_void_p),c_void_p,c_uint)
COLOR = gdi('SetTextColor', c_uint,c_void_p,c_uint)
DRAW = gdi('TextOutW', c_int,c_void_p,c_int,c_int,c_wchar_p,c_int)


@lru_cache(maxsize=600)
def glyphs(value, size, mono, bold):
    dc = DC(None)
    font = FONT(-size,0,0,0,700 if bold else 400,0,0,0,1,0,0,4,0,
                'Consolas' if mono else 'Microsoft YaHei UI')
    prev = SELECT(dc,font)
    extent = Size()
    MEASURE(dc,value,len(value),byref(extent))
    w,h = max(1,extent.cx+4),max(1,extent.cy+2)
    info = BitmapInfo(sizeof(BitmapInfo),w,-h,1+(32<<16),0,0,0,0,0,0)
    ptr = c_void_p()
    bitmap = DIB(dc,byref(info),0,byref(ptr),None,0)
    if not bitmap or not ptr.value:
        raise OSError("文字位图分配失败")
    old = SELECT(dc,bitmap)
    windll.gdi32.SetBkColor.argtypes = [c_void_p,c_uint]
    windll.gdi32.SetBkColor(dc,0)
    COLOR(dc,0xffffff)
    DRAW(dc,0,0,value,len(value))
    windll.gdi32.GdiFlush()
    from ctypes import c_ubyte
    mask = np.ctypeslib.as_array((c_ubyte*(w*h*4)).from_address(ptr.value)).reshape(h,w,4)[:,:,1].copy()
    SELECT(dc,old)
    SELECT(dc,prev)
    DELETE(bitmap)
    DELETE(font)
    DROP(dc)
    return mask


def stamp(im, img, mask, x, y):
    x,y = round(x),round(y)
    h,w = mask.shape
    left,top,right,bottom = max(x,0),max(y,0),min(x+w,im.shape[1]),min(y+h,im.shape[0])
    if right <= left or bottom <= top:
        return
    s = np.s_[top-y:bottom-y,left-x:right-x]
    roi = im[top:bottom,left:right]
    a = mask[s].astype(np.float32)/255.
    fg = np.empty_like(roi)
    if isinstance(img,tuple):
        fg[:] = img
    else:
        fg = np.ascontiguousarray(img[s])
    cv2.blendLinear(roi,fg,1-a,a,dst=roi)


def txt(im, x, y, value, size, color=WHITE, *, mono=False, bold=False, align='left', wipe=1):
    if not value:
        return
    mask = glyphs(str(value),size,mono,bold)
    w = mask.shape[1]
    if align == 'center':
        x -= w/2
    elif align == 'right':
        x -= w
    mask = mask[:,:round(w*unit(wipe))]
    if mask.size:
        stamp(im,color,mask,x,y)

