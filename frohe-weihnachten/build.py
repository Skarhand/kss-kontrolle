import sys, numpy as np
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.ttLib.removeOverlaps import removeOverlaps
from fontTools.pens.basePen import BasePen
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union
from shapely import affinity
import trimesh

F='/tmp/claude-0/s/715748493971/scratchpad/fonts/'
class Flat(BasePen):
    def __init__(s, gs): super().__init__(gs); s.cs=[]; s.c=[]
    def _moveTo(s,p): s.c=[p]
    def _lineTo(s,p): s.c.append(p)
    def _qCurveToOne(s,p1,p2):
        p0=s.c[-1]
        for t in np.linspace(0,1,12)[1:]:
            s.c.append(((1-t)**2*p0[0]+2*(1-t)*t*p1[0]+t*t*p2[0],(1-t)**2*p0[1]+2*(1-t)*t*p1[1]+t*t*p2[1]))
    def _curveToOne(s,p1,p2,p3):
        p0=s.c[-1]
        for t in np.linspace(0,1,14)[1:]:
            a=(1-t)**3;b=3*(1-t)**2*t;c=3*(1-t)*t*t;d=t**3
            s.c.append((a*p0[0]+b*p1[0]+c*p2[0]+d*p3[0],a*p0[1]+b*p1[1]+c*p2[1]+d*p3[1]))
    def _closePath(s):
        if len(s.c)>2: s.cs.append(s.c)
        s.c=[]
    _endPath=_closePath

def glyph_poly(font, gs, name):
    p=Flat(gs); gs[name].draw(p)
    geom=Polygon()
    # overlaps removed -> even-odd is correct
    for c in p.cs:
        pg=Polygon(c).buffer(0)
        geom=geom.symmetric_difference(pg)
    return geom

def text(font, s, size_mm, track=0):
    gs=font.getGlyphSet(); cmap=font.getBestCmap(); upm=font['head'].unitsPerEm
    hm=font['hmtx']; x=0; parts=[]
    kern={}
    for ch in s:
        g=cmap[ord(ch)]
        parts.append(affinity.translate(glyph_poly(font,gs,g),x,0))
        x+=hm[g][0]+track
    k=size_mm/upm
    return affinity.scale(unary_union(parts),k,k,origin=(0,0))

ab=TTFont(F+'ArchivoBlack.ttf')
ds=TTFont(F+'Dancing.ttf'); ds=instantiateVariableFont(ds,{'wght':700}); removeOverlaps(ds)

frohe=text(ab,'FROHE',78,track=20)
weih=text(ds,'Weihnachten',64,track=-15)
weih=weih.buffer(0.25,join_style=1)   # leicht kräftiger für sauberen Druck
fb=frohe.bounds; wb=weih.bounds
frohe=affinity.translate(frohe,-(fb[0]+fb[2])/2,-fb[1])
weih=affinity.rotate(weih,6,origin='centroid')
wb=weih.bounds
weih=affinity.translate(weih,-(wb[0]+wb[2])/2,-wb[1]-4)
print('FROHE bounds',frohe.bounds,'\nWeih bounds',weih.bounds)
print('Weih parts',len(getattr(weih,'geoms',[weih])),'FROHE parts',len(frohe.geoms))
# min stroke check
print('weih survives -0.8 erosion:', weih.buffer(-0.8).area/weih.area)

from shapely import affinity as A
tot=unary_union([frohe,weih]).bounds; sc=210/(tot[2]-tot[0])
frohe=A.scale(frohe,sc,sc,origin=(0,0)); weih=A.scale(weih,sc,sc,origin=(0,0))
print('scale',sc,'total',unary_union([frohe,weih]).bounds)
for i,p in enumerate(getattr(weih,'geoms',[weih])): print('weih part',i,'area',round(p.area),'overlap w FROHE',round(p.intersection(frohe).area,1))
for i,p in enumerate(frohe.geoms): print('FROHE letter',i,'overlap w weih',round(p.intersection(weih).area,1))
print('min stroke weih ok @0.6:', weih.buffer(-0.6).area/weih.area)

# Standflaeche: Grundlinie des F; O-Ueberhang abschneiden, Weihnachten darf nicht tiefer
from shapely.geometry import box
base=frohe.geoms[0].bounds[1]
frohe=A.translate(frohe,0,-base); weih=A.translate(weih,0,-base)
frohe=frohe.intersection(box(-1e3,0,1e3,1e3))
weih=A.translate(weih,0,-weih.bounds[1]+0.0)   # W setzt genau auf der Standflaeche auf
print('min y FROHE',round(frohe.bounds[1],3),'min y Weih',round(weih.bounds[1],3))
for i,p in enumerate(getattr(weih,'geoms',[weih])): print('weih part',i,'overlap w FROHE',round(p.intersection(frohe).area,1))
for i,p in enumerate(frohe.geoms): print('FROHE letter',i,'overlap',round(p.intersection(weih).area,1),'bottom width',round(p.intersection(box(-1e3,0,1e3,0.3)).area/0.3,1))
import pickle; pickle.dump((frohe,weih),open('/tmp/claude-0/s/715748493971/scratchpad/work/geo.pkl','wb'))
