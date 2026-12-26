
import sys,json; sys.path.insert(0,sys.argv[1]); S=sys.argv[1]
from pick import *
from collections import defaultdict
R=L("/situ.json"); B=json.load(open(S+"/best.json")); F=dict(zip(["lower limit","clear lead","second opinion","second opinion + veto","search picks topic","search only, no Laya","combined score"],[lower,lead,second,veto,alone,nolaya,comb]))
fs={"now":lower(.4,.06),**{n:F[n](*a) for n,a in B.items()}}
tags=list(dict.fromkeys(r["split"] for r in R)); print(len(R),"messages\n"+" "*28," ".join(f"{i+1:>5}" for i in range(len(fs)))); 
for i,n in enumerate(fs): print(i+1,n,B.get(n))
for t in tags+["TOTAL"]:
    P=[r for r in R if t in(r["split"],"TOTAL")]; print(f"{t:28}"," ".join(f"{score(f,P)[0]:>2}/{len(P):<2}" for f in fs.values()))
print("groups",{n:score(f,R)[2] for n,f in fs.items()})
for n in("second opinion + veto","search picks topic"):
    print("\nmistakes:",n)
    for r in R:
        g=fs[n](r)
        if g!=(r["want"],r["wid"]): print(" want",r["want"],r["wid"],"got",g,"| fu",round(r["follow"],3),"sim",{k:round(v,2) for k,v in r["sim"].items()},"open",round(r["simopen"],2),"|",r["text"])
