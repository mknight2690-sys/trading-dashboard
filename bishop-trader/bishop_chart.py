#!/usr/bin/env python3
# BISHOP KNIGHT violet chart PNG renderer (the operator Dec17 charts). stdin JSON:
# {file,coin,side,method,alignment,id,entry,stop,tp,invalidation,confluences,stamp,bars:[[o,h,l,c],...]}
import sys, json
from PIL import Image, ImageDraw, ImageFont
d=json.load(sys.stdin)
W,H=1200,700
img=Image.new('RGB',(W,H),(18,8,31)); dr=ImageDraw.Draw(img)
def font(sz,bold=False):
    for p in [r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf","/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]:
        try: return ImageFont.truetype(p,sz)
        except Exception: pass
    return ImageFont.load_default()
bars=d['bars'][-48:]
padL,padR,padT,padB=70,190,100,130
prices=[x for b in bars for x in (b[1],b[2])]+[d['entry'],d['stop'],d['tp']]
hi,lo=max(prices),min(prices); rng=(hi-lo) or hi*0.01; hi+=rng*0.08; lo-=rng*0.08
X=lambda i: padL+(W-padL-padR)*(i+0.5)/len(bars)
Y=lambda v: padT+(H-padT-padB)*(hi-v)/(hi-lo)
dr.text((40,28),"BISHOP KNIGHT",font=font(36,True),fill=(192,132,252))
dr.text((40,72),f"{d['id']} {d['coin']} {d['side']} {d['method']} alignment {d['alignment']}/4",font=font(21),fill=(233,213,255))
# ellipse fully in frame
cx,cy=X(len(bars)*0.78),Y(d['entry']); rx,ry=(W-padL-padR)*0.16,(H-padT-padB)*0.22
dr.ellipse([cx-rx,cy-ry,cx+rx,cy+ry],outline=(168,85,247),width=3)
# arc below bullish / above bearish to TP
import math
x0,y0=X(len(bars)*0.5),(H-padB+18 if d['side']=='LONG' else padT-14)
x1,y1=X(len(bars)-1),Y(d['tp']); mx,my=(x0+x1)/2,(H-padB-80 if d['side']=='LONG' else padT+80)
pts=[]
for i in range(41):
    t=i/40; pts.append(((1-t)**2*x0+2*(1-t)*t*mx+t*t*x1,(1-t)**2*y0+2*(1-t)*t*my+t*t*y1))
dr.line(pts,fill=(192,132,252),width=4)
dr.polygon([(x1,y1),(x1-16,y1-7),(x1-16,y1+7)],fill=(192,132,252))
cw=max(3,(W-padL-padR)/len(bars)*0.6)
for i,b in enumerate(bars):
    o,h,l,c=b; col=(168,85,247) if c>=o else (240,171,252)
    dr.line([X(i),Y(h),X(i),Y(l)],fill=col,width=2)
    dr.rectangle([X(i)-cw/2,Y(max(o,c)),X(i)+cw/2,max(Y(min(o,c)),Y(max(o,c))+2)],fill=col)
for v,label,col in [(d['entry'],'ENTRY',(255,255,255)),(d['stop'],'SL',(248,113,113)),(d['tp'],'TP 2R',(74,222,128))]:
    y=Y(v)
    for x in range(padL,W-padR+10,16): dr.line([x,y,min(x+9,W-padR+10),y],fill=col,width=2)
    dr.text((W-padR+16,y-10),f"{label} {v:g}",font=font(17),fill=col)
conf=(d.get('confluences') or [])[:3]
for i,c in enumerate(conf):
    dr.text((40,H-104+i*27),"\u2022 "+str(c)[:92],font=font(17),fill=(233,213,255))
dr.text((40,H-24),"Invalidation: "+str(d.get('invalidation') or '')[:105],font=font(15),fill=(167,139,250))
if d.get('stamp'):
    stamp=Image.new('RGBA',(W,H),(0,0,0,0)); sd=ImageDraw.Draw(stamp)
    sd.text((W//2,H//2),d['stamp'],font=font(96,True),fill=(74,222,128,190),anchor='mm')
    stamp=stamp.rotate(14,center=(W//2,H//2),resample=Image.BICUBIC)
    img.paste(stamp,(0,0),stamp)
img.save(d['file'])
print(d['file'])
