import json,sys,glob,numpy as np
import os; S=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,S); import treemetrics as T
WORK=os.environ.get('TREE_WORK', os.path.join(S, 'work'))
from PIL import Image
from scipy import ndimage as nd
R=json.load(open(f'{S}/shape-ranges.json'))
def shape(p):
    a=np.asarray(Image.open(p).convert('RGB')).astype(float); m,_=T.tree_mask(a)
    m=nd.binary_opening(m); lab,n=nd.label(m); s=nd.sum(m,lab,range(1,n+1)); m=lab==(1+int(np.argmax(s)))
    ys=np.nonzero(m.any(1))[0]; top,base=ys.min(),ys.max(); w=m.sum(1); W=0
    rows=[y for y in range(top,base+1) if m[y].any()]
    spans={y:(np.nonzero(m[y])[0].max()-np.nonzero(m[y])[0].min()+1) for y in rows}; W=max(spans.values())
    cb=max(y for y in rows if spans[y]>=0.25*W)
    H=base-top+1; return (cb-top+1)/H, W/H
for pre in sys.argv[1].split(','):
  for k in sys.argv[2:]:
    v=[shape(f) for f in sorted(glob.glob(f'{WORK}/{pre}-{k}-*.png'))]
    d=float(np.median([x[0] for x in v])); wh=float(np.median([x[1] for x in v]))
    r=R[k]; f=lambda x,lo,hi: 'ok' if lo<=x<=hi else 'MISS'
    print(f"{pre} {k}: depth {d:.2f} {r['depth']} {f(d,*r['depth'])} | wh {wh:.2f} {r['wh']} {f(wh,*r['wh'])}")
