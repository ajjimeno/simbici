import json,sys,glob,numpy as np
import os; S=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,S); import treemetrics as T
WORK=os.environ.get('TREE_WORK', os.path.join(S, 'work'))
from PIL import Image
prefix=sys.argv[1]; kinds=sys.argv[2:]
R=json.load(open(f'{S}/photo-metrics.json')); M=['porosity','solidity','rough','lumcv']
ok_all=True
for k in kinds:
    vals=[T.metrics(f) for f in sorted(glob.glob(f'{WORK}/{prefix}-{k}-*.png'))]
    ph={m:[v[m] for v in R[k].values() if v] for m in M}
    line=[]
    for m in M:
        a=[v[m] for v in vals if v]; med=float(np.median(a)); lo,hi=min(ph[m]),max(ph[m]); pm=float(np.median(ph[m]))
        ok=lo<=med<=hi; ok_all&=ok
        line.append(f"{m} {med:.3f} [{lo:.3f}..{pm:.3f}..{hi:.3f}] {'ok' if ok else 'MISS'}")
    print(f'{prefix} {k}: '+' | '.join(line))
