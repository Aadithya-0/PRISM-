import sys,os,json,re,io; sys.path[:0]=[os.getcwd(),sys.argv[1]]; S=sys.argv[1]
import numpy as np, lead_data, situ_data
from tests import laya_eval as E
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from prism.models import TopicCard; from prism.deciders.laya_decider import format_topic_card
ef=DefaultEmbeddingFunction()
def emb(ts):
    o=[]
    for i in range(0,len(ts),64): o+=[np.asarray(v,dtype=float) for v in ef(ts[i:i+64])]
    a=np.array(o); return a/np.linalg.norm(a,axis=1,keepdims=True)
D=re.search(r'D="""(.*?)"""',io.open(S+"/scale.py",encoding="utf-8").read(),re.S)[1].split("|"); D=[(D[i],D[i+1]) for i in range(0,len(D),2)][:80]
drop={1000+i for i,(a,b) in enumerate(D) if a.split()[0] in("chess","scuba","used","goat")}; print("dropped",len(drop))
R=json.load(open(S+"/scale.json")); 
C={}
for T in(lead_data.T,E.TOPICS,situ_data.T):
    for t in T.values(): C[t[0]]=[format_topic_card(TopicCard(t[3],t[4],list(t[5]),list(t[6]))),t[3]]
for i,(a,b) in enumerate(D): C[1000+i]=[f"{a.capitalize()} | Summary: The user asked for help with {a}. | Key facts: {b}",a.capitalize()]
ids=list(C); full=dict(zip(ids,emb([C[i][0] for i in ids]))); lab=dict(zip(ids,emb([C[i][1] for i in ids])))
qs=sorted({r["text"] for r in R}); Q=dict(zip(qs,emb(qs)))
opn={r["text"]:r["simopen"] for r in R if not r["big"]}      # latest exchange, which is short
for r in R:
    r["simopen"]=opn[r["text"]]; r["sim"]={int(k):v for k,v in r["sim"].items() if int(k) not in drop}; q=Q[r["text"]]
    r["card"]={k:float(full[k]@q) for k in r["sim"]}; r["label"]={k:float(lab[k]@q) for k in r["sim"]}
json.dump(R,open(S+"/card.json","w"))
K=sorted({(r["big"],r["K"]) for r in R})
V={"pages":lambda r:r["sim"],"card":lambda r:r["card"],"pages or card":lambda r:{k:max(r["sim"][k],r["card"][k]) for k in r["sim"]},
"card or label":lambda r:{k:max(r["label"][k],r["card"][k]) for k in r["sim"]},"average":lambda r:{k:(r["sim"][k]+r["card"][k])/2 for k in r["sim"]}}
def f(r,s,t,ct=.04,st=.35):
    b=max(s,key=s.get,default=None)
    if b and s[b]>=t and s[b]>r["simopen"]: return("return",b)
    return("continue",None) if r["follow"]>=ct or r["simopen"]>=st else("new",None)
print("rule".ljust(20)," ".join(f"{'long' if b else 'short'}+{k}".rjust(14) for b,k in K),"  worst  mean   (return/new/continue of 49/42/33)")
for n,v in V.items():
    for t in(.2,.25,.3,.35,.4):
        o=[];tot=[]
        for b,k in K:
            P=[r for r in R if (r["big"],r["K"])==(b,k)]; g=[sum(f(r,v(r),t)==(r["want"],r["wid"]) for r in P if r["want"]==w) for w in("return","new","continue")]; tot.append(sum(g)); o.append(f"{sum(g)}({'/'.join(map(str,g))})".rjust(14))
        print(f"{n} {t}".ljust(20)," ".join(o),f"  {min(tot)}  {sum(tot)/len(tot):.0f}")
