import numpy as np, trimesh, manifold3d as mf, zipfile, pickle
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
d='/home/user/kss-kontrolle/frohe-weihnachten/'
frohe,weih=pickle.load(open('geo.pkl','rb'))
def polys(g):
    if g.geom_type=='Polygon': return [g]
    return [q for p in getattr(g,'geoms',[]) for q in polys(p)]
def ext(g,z0,z1):
    c=[]
    for p in polys(g):
        if p.area<0.3: continue
        p=orient(p,1.0); c+= [np.array(p.exterior.coords[:-1])]+[np.array(i.coords[:-1]) for i in p.interiors]
    return mf.CrossSection(c).extrude(z1-z0).translate((0,0,z0)).as_original()
ZF,ZW=6.0,9.0
A=ext(frohe,0,ZF)                                   # FROHE rot
B=ext(weih.difference(frohe).buffer(0),0,ZF)        # Schreibschrift ausserhalb FROHE, gold
C=ext(weih,ZF,ZW)                                   # Schreibschrift erhaben, gold
red={A.original_id()}
U=A+B+C
print('status',U.status(),'| Komponenten',len(U.decompose()))
m=U.to_mesh()
V=np.array(m.vert_properties)[:,:3].astype(float); T=np.array(m.tri_verts)
ri=np.array(m.run_index); rid=np.array(m.run_original_id)
col=np.zeros(len(T),int)
for k in range(len(rid)): col[ri[k]//3:ri[k+1]//3]=1 if rid[k] in red else 2
u=trimesh.Trimesh(V,T,process=False); u.merge_vertices()
assert len(u.faces)==len(col)
e,c=np.unique(u.edges_sorted,axis=0,return_counts=True)
print('Teile',len(u.split(only_watertight=False)),'| wasserdicht',u.is_watertight,'| Problemkanten',(c!=2).sum(),'| Volumen cm3',round(u.volume/1000,2),'| Masse',u.extents.round(1),'| Dreiecke rot/gold',(col==1).sum(),(col==2).sum())
V=u.vertices; T=u.faces
u.export(d+'Frohe_Weihnachten_vereint.stl')
code={1:'4',2:'8'}
vx='\n'.join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c_:.5f}"/>' for a,b,c_ in V)
tr='\n'.join(f'<triangle v1="{a}" v2="{b}" v3="{c_}" paint_color="{code[k]}" slic3rpe:mmu_segmentation="{code[k]}"/>' for (a,b,c_),k in zip(T,col))
model=f'''<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">
<metadata name="Title">Frohe Weihnachten</metadata>
<resources><object id="1" type="model" name="Frohe Weihnachten"><mesh><vertices>
{vx}
</vertices><triangles>
{tr}
</triangles></mesh></object></resources>
<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 120 120 0"/></build></model>'''
ct='<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
rels='<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
with zipfile.ZipFile(d+'Frohe_Weihnachten_vereint_bemalt.3mf','w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('[Content_Types].xml',ct); z.writestr('_rels/.rels',rels); z.writestr('3D/3dmodel.model',model)
print('3MF Objekte:',len(trimesh.load(d+'Frohe_Weihnachten_vereint_bemalt.3mf').geometry))
pickle.dump((V,T,col),open('painted.pkl','wb'))
