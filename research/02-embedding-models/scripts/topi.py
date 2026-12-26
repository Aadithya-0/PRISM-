from common import *; import time
n=sys.argv[1]; f,q,d=models()[n]; t=time.time(); out={}
rows=[r for s,k in(("train",200),("valid",205)) for r in turns(s,k)]
last=lambda r:d("",f"{r['prev'][0]}? {r['prev'][1]}"); cur=lambda r:d(r["cur"],r["curtext"])
D=sorted({d(k,v) for r in rows for k,v in r["closed"].items()}|{last(r) for r in rows}|{cur(r) for r in rows}); Q=sorted({q(r["q"]) for r in rows})
V=dict(zip(D,f(D))); X=dict(zip(Q,f(Q)))
for r in rows:
    v=X[q(r["q"])]; out[r["id"]]=dict(want=r["want"],topic=r["topic"],split=r["split"],q=r["q"],closed={k:float(V[d(k,x)]@v) for k,x in r["closed"].items()},last=float(V[last(r)]@v),cur=float(V[cur(r)]@v))
json.dump(out,open(f".prism/tmp/topi_{n}.json","w")); print(n,"topiocqa",len(D)+len(Q),"texts",round(time.time()-t),"s")
