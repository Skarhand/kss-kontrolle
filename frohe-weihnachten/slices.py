import trimesh, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
d='/home/user/kss-kontrolle/frohe-weihnachten/'
F=trimesh.load(d+'FROHE_rot.stl'); W=trimesh.load(d+'Weihnachten_gold.stl')
zs=[(1.5,'Schicht 0–3 mm: Grundplatte'),(3.75,'Schicht 3–4,5 mm: Klemmrand (gold unter rot)'),(5.25,'Schicht 4,5–6 mm: rot deckt Klemmrand ab'),(7.5,'Schicht 6–9 mm: nur Schreibschrift')]
fig,axs=plt.subplots(4,1,figsize=(11,13))
for ax,(z,t) in zip(axs,zs):
    for m,c in [(F,'#b30000'),(W,'#e8c547')]:
        s=m.section(plane_origin=[0,0,z],plane_normal=[0,0,1])
        if s is None: continue
        import numpy as np; Tz=np.eye(4); Tz[2,3]=-z; p,T=s.to_2D(to_2D=Tz)
        for poly in p.polygons_full:
            ax.fill(*poly.exterior.xy,color=c,lw=0)
            for i in poly.interiors: ax.fill(*i.xy,color='white',lw=0)
    ax.set_title(t); ax.set_aspect('equal'); ax.axis('off'); ax.set_xlim(-105,105); ax.set_ylim(-2,52)
plt.tight_layout(); plt.savefig(d+'schichten.png',dpi=90)
