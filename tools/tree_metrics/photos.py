import json,sys
import os; S=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,S); import treemetrics as T
WORK=os.environ.get('TREE_WORK', os.path.join(S, 'work'))
import numpy as np
from PIL import Image
B=json.load(open(f'{S}/boxes.json')); res={}; tiles=[]
for k,d in B.items():
    for f,b in d.items():
        p=f'{WORK}/photos/{f}.jpg'; res.setdefault(k,{})[f]=T.metrics(p,b)
        im=Image.open(p).convert('RGB'); w,h=im.size; im=im.crop((int(b[0]*w),int(b[1]*h),int(b[2]*w),int(b[3]*h)))
        m,_=T.tree_mask(np.asarray(im).astype(float)); ov=np.asarray(im).copy(); ov[~m]=[255,0,255]
        t=Image.fromarray(ov); t.thumbnail((200,150)); tiles.append(t)
json.dump(res,open(f'{S}/photo-metrics.json','w'),indent=1)
o=Image.new('RGB',(200*8,150*((len(tiles)+7)//8)),'white')
for i,t in enumerate(tiles): o.paste(t,((i%8)*200,(i//8)*150))
o.save(f'{WORK}/masks.jpg',quality=85)
for k,d in res.items():
    arr={m:[v[m] for v in d.values() if v] for m in ['porosity','solidity','rough','lumcv']}
    print(k, {m:(round(min(a),3),round(float(np.median(a)),3),round(max(a),3)) for m,a in arr.items()})
