import pickle, os, trimesh, manifold3d
from shapely.ops import unary_union
frohe,weih=pickle.load(open('geo.pkl','rb'))
def clean(g,r=0.25): return g.buffer(-r,join_style=2).buffer(r,join_style=2).intersection(g).buffer(0)
Z1,Z2,ZF,ZW = 3.0, 4.5, 6.0, 9.0   # Grundplatte, Klemmrand, FROHE-Oberkante, Weihnachten-Oberkante
FL=1.6                              # Breite des verborgenen Klemmrands
flange=weih.buffer(FL)
up_F = clean(frohe.difference(weih))
mid_F = clean(frohe.difference(flange))
# Inseln der oberen FROHE-Schicht ohne Verbindung nach unten -> dort kein Klemmrand
extra=[p for p in getattr(up_F,'geoms',[up_F]) if p.intersection(mid_F).area<1.0]
mid_F = unary_union([mid_F]+extra)
mid_W = weih.union(flange.intersection(frohe).difference(mid_F))
mid_W = unary_union([p for p in getattr(mid_W,'geoms',[mid_W]) if p.intersects(weih) and p.intersection(weih).area>1])
print('Inseln repariert:',len(extra))
layers = {
 'FROHE':[ (frohe,0,Z1), (mid_F,Z1,Z2), (up_F,Z2,ZF) ],
 'Weihnachten':[ (clean(weih.difference(frohe)),0,Z1), (mid_W,Z1,Z2), (weih,Z2,ZW) ]}
def polys(g):
    if g.geom_type=='Polygon': return [g]
    return [q for p in getattr(g,'geoms',[]) for q in polys(p)]
import numpy as np
from manifold3d import CrossSection, Manifold
def slab(g,z0,z1):
    cs=[]
    for p in polys(g):
        if p.area<0.3: continue
        from shapely.geometry.polygon import orient
        p=orient(p,1.0)
        cs.append(CrossSection([np.array(p.exterior.coords[:-1])]+[np.array(i.coords[:-1]) for i in p.interiors]))
    c=cs[0]
    for x in cs[1:]: c=c+x
    return c.extrude(z1-z0).translate((0,0,z0))
def tomesh(M):
    m=M.to_mesh(); return trimesh.Trimesh(np.array(m.vert_properties)[:,:3],np.array(m.tri_verts))
out='/home/user/kss-kontrolle/frohe-weihnachten/'; os.makedirs(out,exist_ok=True)
res={}
for n,L in layers.items():
    M=slab(*L[0])
    for l in L[1:]: M=M+slab(*l)
    m=tomesh(M)
    res[n]=m; print(n,'watertight',m.is_watertight,'bodies',len(m.split()),'vol cm3',round(m.volume/1000,2),'extent',m.extents.round(1))
i=trimesh.boolean.intersection([res['FROHE'],res['Weihnachten']],engine='manifold')
print('Ueberschneidung der Koerper (soll ~0):',round(i.volume,3),'mm3')
import networkx as nx
parts=[('F',p) for p in res['FROHE'].split()]+[('W',p) for p in res['Weihnachten'].split()]
G=nx.Graph(); G.add_nodes_from(range(len(parts)))
for i in range(len(parts)):
    for j in range(i+1,len(parts)):
        a=parts[i][1].copy(); a.apply_translation(-a.centroid); a.apply_scale(1.01); a.apply_translation(parts[i][1].centroid)
        if trimesh.boolean.intersection([a,parts[j][1]],engine='manifold').volume>1: G.add_edge(i,j)
print('Teile',len(parts),'- alles verbunden:',nx.is_connected(G))
# Kontaktflaechen: horizontal vs. vorher nur senkrecht
print('horiz. Kontakt Grundplatte mm2',round(weih.intersection(frohe).area),' Klemmrand oben mm2',round(flange.intersection(frohe).difference(weih).area))
res['FROHE'].export(out+'FROHE_rot.stl'); res['Weihnachten'].export(out+'Weihnachten_gold.stl')
sc=trimesh.Scene(); [sc.add_geometry(m,node_name=n,geom_name=n) for n,m in res.items()]
open(out+'Frohe_Weihnachten_2farbig.3mf','wb').write(trimesh.exchange.threemf.export_3MF(sc))
