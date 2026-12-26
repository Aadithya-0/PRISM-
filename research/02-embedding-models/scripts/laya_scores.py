from common import *; import time
from prism.models import *; from prism.deciders import laya_decider as ld
mode=sys.argv[1]; path=f".prism/tmp/laya_{mode}.json"; out=json.load(open(path)) if os.path.exists(path) else {}
seg=ld.LayaSegmenter(return_threshold=9); R=ld.get_shared_router(preload=False); t=time.time(); n0=len(out)
def each(r):
    rec=[Message("user",r["prev"][0]),Message("assistant",r["prev"][1])]
    cl=[Topic(i,TopicCard(k,v),is_open=False) for i,(k,v) in enumerate(r["closed"].items(),1)]
    seg.decide(Topic(99,TopicCard(r["cur"])),cl,rec,Message("user",r["q"])); s=seg.last_scores
    return dict(follow=s["follow_up"],open=s.get("open",0),closed={k:s[f"topic_{i}"] for i,k in enumerate(r["closed"],1)})
def once(r):
    ks=list(r["closed"]); crit={"current":f"the current topic: {r['cur']}",**{f"topic_{i}":ld.format_topic_card(TopicCard(k,r["closed"][k])) for i,k in enumerate(ks,1)},"new":"a new topic, unrelated to all the others"}
    p=R.predict({"last_exchange":f"user: {r['prev'][0]}\nassistant: {r['prev'][1]}","new_message":r["q"]},{"q":{"type":"choice","instructions":"Which topic does the new message belong to?","criteria":crit}},model="typed-decisions",max_len=1024,head_max_len=800)["answers"]["q"]["probabilities"]
    return dict(current=p["current"],new=p["new"],closed={k:p[f"topic_{i}"] for i,k in enumerate(ks,1)})
f={"each":each,"once":once}[mode]
import ctypes
class MS(ctypes.Structure): _fields_=[("n",ctypes.c_ulong),("load",ctypes.c_ulong)]+[(x,ctypes.c_ulonglong) for x in "abcdefg"]
def free():
    m=MS(); m.n=ctypes.sizeof(m); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)); return m.b/2**30
for r in sample():
    if len(out)%20==0 and free()<0.8: json.dump(out,open(path,"w")); print("stopped: low memory",len(out)); sys.exit(3)
    if r["id"] in out: continue
    out[r["id"]]=f(r); len(out)%20 or json.dump(out,open(path,"w"))
json.dump(out,open(path,"w")); print(mode,len(out),"turns",round((time.time()-t)/max(1,len(out)-n0),2),"s each")
