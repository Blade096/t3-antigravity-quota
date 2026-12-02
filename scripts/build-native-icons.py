"""Build the small icon fonts used by the native-look theme (Lucide pace icons, ISC licence; reset label).

Run: uv run --no-project --with fonttools python scripts/build-native-icons.py
Writes scripts/native-icons.json, which build-themes.mjs embeds.
"""
import base64
import io
import json
import math
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.svgLib.path import parse_path
from fontTools.misc.bezierTools import cubicPointAtT
ICONS={}
def lines(d):
    rec=RecordingPen(); parse_path(d,rec); out=[];cur=None
    for op,a in rec.value:
        if op=='moveTo': cur=[a[0]]; out.append(cur)
        elif op=='lineTo': cur.append(a[0])
        elif op=='curveTo':
            p0=cur[-1]; cur+= [cubicPointAtT(p0,*a,i/10) for i in range(1,11)]
        elif op=='qCurveTo': raise SystemExit('quad')
    return out
def icon(paths,size,x0,cy,stroke):
    k=size/24; f=lambda p:(x0+p[0]*k, cy+(12-p[1])*k); h=stroke*k/2; pen=TTGlyphPen(None)
    def poly(ps):
        if sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ps,ps[1:]+ps[:1]))>0: ps=ps[::-1]
        pen.moveTo(tuple(map(round,ps[0])))
        for q in ps[1:]: pen.lineTo(tuple(map(round,q)))
        pen.closePath()
    for d in paths:
        for l in lines(d):
            l=[f(p) for p in l]
            for p in l: poly([(p[0]+h*math.cos(i*math.pi/4),p[1]+h*math.sin(i*math.pi/4)) for i in range(8)])
            for a,b in zip(l,l[1:]):
                dx,dy=b[0]-a[0],b[1]-a[1]; n=math.hypot(dx,dy)
                if n<1: continue
                ox,oy=-dy/n*h,dx/n*h; poly([(a[0]+ox,a[1]+oy),(b[0]+ox,b[1]+oy),(b[0]-ox,b[1]-oy),(a[0]-ox,a[1]-oy)])
    return pen.glyph()
def font(fam,glyphs,cmap,adv,color,out):
    fb=FontBuilder(1000,isTTF=True); e=TTGlyphPen(None).glyph(); g={'.notdef':e,'blank':e,**glyphs}
    if color: g.update({n+'.c':e for n in glyphs})
    fb.setupGlyphOrder(list(g)); fb.setupCharacterMap({c:(n+'.c' if color and n!='blank' else n) for c,n in cmap.items()}); fb.setupGlyf(g)
    gl=fb.font['glyf']; fb.setupHorizontalMetrics({n:(adv if n in glyphs else 0,getattr(gl[n],'xMin',0) or 0) for n in g})
    fb.setupHorizontalHeader(ascent=900,descent=-200); fb.setupNameTable({'familyName':fam,'styleName':'Regular'}); fb.setupOS2(); fb.setupPost()
    if color: fb.setupCPAL([[tuple(v/255 for v in color)+(1,)]]); fb.setupCOLR({n+'.c':[(n,0)] for n in glyphs},version=0)
    fb.font.flavor='woff'; b=io.BytesIO(); fb.font.save(b); ICONS[out]=base64.b64encode(b.getvalue()).decode()
def poly(pen,ps):
    if sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ps,ps[1:]+ps[:1]))>0: ps=ps[::-1]
    pen.moveTo(tuple(map(round,ps[0])))
    for q in ps[1:]: pen.lineTo(tuple(map(round,q)))
    pen.closePath()
# Reset label: T3 shows a clockwise arrow on a box of 85% background, 20px high with 4px corners, at 11px text.
PX=1000/11; OX=781; CY=364
def arrow():
    pen=TTGlyphPen(None); cx,cy,r,h=OX+398,322,290,54
    A=[math.radians(48-i*(287/48)) for i in range(49)]
    poly(pen,[(cx+(r+h)*math.cos(a),cy+(r+h)*math.sin(a)) for a in A]+[(cx+(r-h)*math.cos(a),cy+(r-h)*math.sin(a)) for a in A[::-1]])
    poly(pen,[(OX+x,y) for x,y in [(10,655),(310,655),(335,630),(335,360),(250,360),(235,520),(180,565),(10,565)]])
    return pen.glyph()
def box():
    pen=TTGlyphPen(None); l=OX-6*PX; t,b=CY+10*PX,CY-10*PX; r=4*PX
    c=lambda x,y,s:[(x+r*math.cos(math.radians(a)),y+r*math.sin(math.radians(a))) for a in range(s,s+91,10)]
    poly(pen,c(l+r,t-r,90)+c(l+r,b+r,180)+[(l+9000,b),(l+9000,t)]); return pen.glyph()
def words(rgb,out):
    fb=FontBuilder(1000,isTTF=True); e=TTGlyphPen(None).glyph
    g={'.notdef':e(),'blank':e(),'reset':box(),'box':box(),'arrow':arrow()}
    fb.setupGlyphOrder(list(g)); fb.setupCharacterMap({**{ord(c):'blank' for c in 'efilnrst'},0xB7:'reset'}); fb.setupGlyf(g)
    gl=fb.font['glyf']; fb.setupHorizontalMetrics({n:(1000 if n in('reset','box','arrow') else 0,getattr(gl[n],'xMin',0) or 0) for n in g})
    fb.setupHorizontalHeader(ascent=900,descent=-200); fb.setupNameTable({'familyName':'T3QW','styleName':'Regular'}); fb.setupOS2(); fb.setupPost()
    fb.setupCPAL([[tuple(v/255 for v in rgb)+(.85,)]]); fb.setupCOLR({'reset':[('box',0),('arrow',0xFFFF)]},version=0)
    fb.font.flavor='woff'; b=io.BytesIO(); fb.font.save(b); ICONS[out]=base64.b64encode(b.getvalue()).decode()
words((0,0,0),'resetDark'); words((252,252,252),'resetLight')
P=dict(size=437.5,x0=1230,cy=165,stroke=2)
font('T3QP',{'ahead':icon(["M16 7h6v6","m22 7-8.5 8.5-5-5L2 17"],**P),'under':icon(["M16 17h6v-6","m22 17-8.5-8.5-5 5L2 7"],**P),'on':icon(["m12 14 4-4","M3.34 19a10 10 0 1 1 17.32 0"],**P)},{0x2197:'ahead',0x2198:'under',0x2192:'on'},0,(0x8f,0x8f,0x94),'pace')
Path(__file__).with_name('native-icons.json').write_text(json.dumps(ICONS,indent=2)+'\n',encoding='utf-8',newline='\n')
