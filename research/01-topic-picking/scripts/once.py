import sys,os,json,time; sys.path[:0]=[os.getcwd(),sys.argv[1]]; S=sys.argv[1]
from situ_data import T,C
from prism.models import TopicCard; from prism.deciders import laya_decider as ld
r=ld.get_shared_router(); sit={x["text"]:x for x in json.load(open(S+"/situ.json"))}
card=lambda k: ld.format_topic_card(TopicCard(*T[k][3:7]))
conf={"laya english, 512":("english",512,400),"laya large, 1024":("typed-decisions",1024,800)}
res={n:[] for n in conf}; tm={n:0 for n in conf}
for tag,o,cl,text,want,wid in C:
    crit={"current":f"the current topic: {T[o][1]}",**{f"topic_{T[k][0]}":card(k) for k in cl},"new":"a new topic, unrelated to all the others"}
    st={"last_exchange":f"user: {T[o][1]}\nassistant: {T[o][2]}","new_message":text}
    for n,(m,ml,h) in conf.items():
        t=time.time()
        try: a=r.predict(st,{"q":{"type":"choice","instructions":"Which topic does the new message belong to?","criteria":crit}},model=m,max_len=ml,head_max_len=h)["answers"]["q"]
        except Exception as e: print(n,repr(e)[:300]); sys.exit()
        tm[n]+=time.time()-t
        if not res[n]: print(n,json.dumps(a)[:400],flush=True)
        p=a.get("scores") or a.get("probabilities") or a.get("probs") or {}
        res[n].append((tag,want,wid,a.get("choice") or a.get("answer") or a.get("label"),p if isinstance(p,dict) else {}))
        json.dump(res,open(S+"/once.json","w"))
exp=lambda w,i:{"return":f"topic_{i}","new":"new","continue":"current"}[w]
for n,R in res.items():
    g={w:(sum(x[3]==exp(x[1],x[2]) for x in R if x[1]==w),sum(x[1]==w for x in R)) for w in("return","new","continue")}
    rk=[x for x in R if x[1]=="return" and x[4]]; ok=sum(max((k for k in x[4] if k.startswith("topic_")),key=x[4].get)==f"topic_{x[2]}" for x in rk)
    print(n,"right",sum(a for a,_ in g.values()),"/48",g,"| right old topic ranked first",ok,"/",len(rk),"|",round(tm[n]/48,1),"s each")
P=[x for x in sit.values() if x["want"]=="return"]
print("per-topic yes/no: right old topic ranked first",sum(max(x["closed"],key=x["closed"].get)==str(x["wid"]) for x in P),"/",len(P)); print("search: ranked first",sum(max(x["sim"],key=x["sim"].get)==str(x["wid"]) for x in P),"/",len(P))
