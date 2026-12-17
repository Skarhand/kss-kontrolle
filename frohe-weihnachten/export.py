import pickle, trimesh
from shapely.geometry import MultiPolygon
frohe,weih=pickle.load(open('geo.pkl','rb'))
H_F, H_W = 6.0, 9.0
fcut=frohe.difference(weih)
def ext(g,h):
    ms=[trimesh.creation.extrude_polygon(p,h) for p in getattr(g,'geoms',[g]) if p.area>0.5]
    return trimesh.util.concatenate(ms)
mF=ext(fcut,H_F); mW=ext(weih,H_W)
for n,m in [('FROHE',mF),('Weihnachten',mW)]:
    print(n,'watertight',m.is_watertight,'vol cm3',round(m.volume/1000,1),'extent',m.extents.round(1))
out='/home/user/kss-kontrolle/frohe-weihnachten/'
import os; os.makedirs(out,exist_ok=True)
mF.export(out+'FROHE_rot.stl'); mW.export(out+'Weihnachten_gold.stl')
sc=trimesh.Scene(); sc.add_geometry(mF,node_name='FROHE',geom_name='FROHE'); sc.add_geometry(mW,node_name='Weihnachten',geom_name='Weihnachten')
open(out+'Frohe_Weihnachten_2farbig.3mf','wb').write(trimesh.exchange.threemf.export_3MF(sc))
# 3D preview
import numpy as np
mF.visual.face_colors=[179,0,0,255]; mW.visual.face_colors=[232,197,71,255]
