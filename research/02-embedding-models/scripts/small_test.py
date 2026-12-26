import sys,os,re,io,json,time,warnings; warnings.filterwarnings("ignore"); sys.path[:0]=[os.getcwd(),sys.argv[1]]; S=sys.argv[1]
import numpy as np, onnxruntime as ort
from huggingface_hub import hf_hub_download
REPO="onnx-community/embeddinggemma-300m-ONNX"; REV="5090578d9565bb06545b4552f76e6bc2c93e4a66"
g=lambda f:hf_hub_download(REPO,f,revision=REV,token=False)
t=time.time(); readme=open(g("README.md"),encoding="utf-8").read(); i=readme.find("task: "); print(readme[max(0,i-1500):i+900]); print("-----")
m=g("onnx/model_quantized.onnx"); g("onnx/model_quantized.onnx_data"); tok=g("tokenizer.json"); print("download",round(time.time()-t),"s",flush=True)
from tokenizers import Tokenizer
T=Tokenizer.from_file(tok); T.enable_truncation(2048); T.enable_padding(pad_id=0,pad_token="<pad>")
t=time.time(); so=ort.SessionOptions(); so.intra_op_num_threads=4; se=ort.InferenceSession(m,so,providers=["CPUExecutionProvider"]); print("load",round(time.time()-t,1),"s inputs",[x.name for x in se.get_inputs()],"outputs",[x.name for x in se.get_outputs()],flush=True)
def gemma(ts):
    o=[]
    for i in range(0,len(ts),16):
        e=T.encode_batch(ts[i:i+16]); o.append(se.run(["sentence_embedding"],{"input_ids":np.array([x.ids for x in e],dtype=np.int64),"attention_mask":np.array([x.attention_mask for x in e],dtype=np.int64)})[0])
    a=np.concatenate(o); return a/np.linalg.norm(a,axis=1,keepdims=True)
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
ef=DefaultEmbeddingFunction()
def mini(ts):
    a=np.concatenate([np.array(ef(ts[i:i+64])) for i in range(0,len(ts),64)]); return a/np.linalg.norm(a,axis=1,keepdims=True)
import lead_data,situ_data
from tests import laya_eval as E
from prism.models import TopicCard; from prism.deciders.laya_decider import format_topic_card
D=re.search(r'D="""(.*?)"""',io.open(S+"/scale.py",encoding="utf-8").read(),re.S)[1].split("|"); D=[(D[i],D[i+1]) for i in range(0,len(D),2)][:80]
card={}
for TT in(lead_data.T,E.TOPICS,situ_data.T):
    for x in TT.values(): card[x[0]]=(x[3],format_topic_card(TopicCard(x[3],x[4],list(x[5]),list(x[6]))),f"user: {x[1]}\nassistant: {x[2]}")
extra={1000+i:(a.capitalize(),f"{a.capitalize()} | Summary: The user asked for help with {a}. | Key facts: {b}") for i,(a,b) in enumerate(D) if a.split()[0] not in("chess","scuba","used","goat")}
cs=[(TT[o][0],[TT[k][0] for k in c],txt) for TT,L in((lead_data.T,[(x[0],x[1],x[2]) for x in lead_data.C]),(E.TOPICS,[(x[1],x[2],x[3]) for x in E.CASES]),(situ_data.T,[(x[1],x[2],x[3]) for x in situ_data.C])) for o,c,txt in L]
lab={}
for f in("lead","situ"):
    for r in json.load(open(f"{S}/{f}.json")): lab[r["text"]]=dict(r,final=f=="situ")
ids=list(card)+list(extra); docs=[(card.get(i) or extra[i])[:2] for i in ids]
V={"MiniLM":(mini,lambda q:q,lambda t,d:d),
"Gemma, search prompt":(gemma,lambda q:"task: search result | query: "+q,lambda t,d:f"title: {t} | text: {d}"),
"Gemma, similarity prompt":(gemma,lambda q:"task: sentence similarity | query: "+q,lambda t,d:"task: sentence similarity | query: "+d)}
def dec(s,op,fu,t,st):
    b=max(s,key=s.get,default=None)
    if b and s[b]>=t and s[b]>op: return("return",b)
    return("continue",None) if fu>=.04 or op>=st else("new",None)
for n,(f,q,d) in V.items():
    t0=time.time(); Cv=dict(zip(ids,f([d(a,b) for a,b in docs]))); Ov=dict(zip(card,f([d(v[0] if 0 else "none",v[2]) for v in card.values()]))); Qv=f([q(x[2]) for x in cs]); total=time.time()-t0
    t0=time.time(); [f([q(cs[i][2])]) for i in range(10)]; one=(time.time()-t0)*100
    rows=[]
    for K in(0,80):
        for (o,c,txt),v in zip(cs,Qv):
            L=lab[txt]; rows.append((K,L["final"],L["want"],L["wid"],{i:float(Cv[i]@v) for i in c+(list(extra) if K else [])},float(Ov[o]@v),L["follow"],txt))
    G=[(t/100,st/100) for t in range(10,90,2) for st in list(range(20,90,5))]
    ok=lambda R,t,st:sum(dec(r[4],r[5],r[6],t,st)==(r[2],r[3]) for r in R)
    def best(R):
        z=[(ok(R,*g),g) for g in G]; m=max(z)[0]; tie=[g for a,g in z if a==m]; return tie[len(tie)//2]
    A=[r for r in rows if not r[1]]; B=[r for r in rows if r[1]]; ga,gb=best(A),best(B)
    print(f"\n{n}: one message {one:.0f} ms, all {total:.0f} s")
    for K in(0,80):
        kb=[r for r in B if r[0]==K]; ka=[r for r in A if r[0]==K]; ret=[r for r in kb+ka if r[2]=="return"]; new=[r for r in kb+ka if r[2]=="new" and r[4]]
        right=sorted(r[4][r[3]] for r in ret); wrong=sorted(max(r[4].values()) for r in new)
        auc=np.mean([[a>b for b in wrong] for a in right])
        print(f"  +{K:2} topics: cross-checked {ok(kb,*ga)}/{len(kb)} + {ok(ka,*gb)}/{len(ka)} = {ok(kb,*ga)+ok(ka,*gb)}/124 | right topic first {sum(max(r[4],key=r[4].get)==r[3] for r in ret)}/{len(ret)} | right median {right[len(right)//2]:.2f} low10% {right[len(right)//10]:.2f} | new-msg best median {wrong[len(wrong)//2]:.2f} high10% {wrong[9*len(wrong)//10]:.2f} | separation {auc:.3f}")
    g=best(rows); print("  limits",ga,gb,"best on all",g,{K:[sum(dec(r[4],r[5],r[6],*g)==(r[2],r[3]) for r in rows if r[0]==K and r[2]==w) for w in("return","new","continue")] for K in(0,80)})
    print("  mistakes +80:",[r[7] for r in rows if r[0]==80 and dec(r[4],r[5],r[6],*g)!=(r[2],r[3])])
