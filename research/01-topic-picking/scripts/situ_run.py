import sys,os,io,re,json; sys.path[:0]=[os.getcwd(),sys.argv[1]]; S=sys.argv[1]
import numpy as np
from situ_data import T,C
from tests import laya_eval as E
from prism.models import *
from prism.storage.l3 import _chunk_page
from prism.deciders.laya_decider import LayaSegmenter,_topic_scores,format_topic_card
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
ef=DefaultEmbeddingFunction()
def emb(t): v=np.array(ef([t])[0]); return v/np.linalg.norm(v)
def sims(Tt): 
    v={}
    for t in Tt.values(): v[t[0]]=[emb(c) for c in _chunk_page(PageBlock(t[0],t[0],[Message("user",t[1]),Message("assistant",t[2])],is_open=False),400,80)]
    return v
import time
while len(json.load(open(S+'/lead.json')))<76: time.sleep(2)
time.sleep(8)
rows=[]
def add(split,o,cl,rec,msg,want,wid,vec,seg):
    seg.return_threshold=9                      # so the follow-up question is always asked
    seg.decide(o,cl,rec,msg); s=seg.last_scores; q=emb(msg.content)
    rows.append(dict(split=split,text=msg.content,want=want,wid=wid,open=s["open"],follow=s["follow_up"],
      closed={t.id:s[f"topic_{t.id}"] for t in cl},sim={t.id:float(max(q@x for x in vec[t.id])) for t in cl},simopen=float(max(q@x for x in vec[o.id]))))
    json.dump(rows,open(S+"/situ.json","w"))
seg=LayaSegmenter()
v=sims(T)
for tag,o,cl,text,want,wid in C:
    t=T[o]; add(tag,Topic(t[0],TopicCard(t[1][:60])),[Topic(T[k][0],TopicCard(*T[k][3:7]),is_open=False) for k in cl],[Message("user",t[1]),Message("assistant",t[2])],Message("user",text),want,wid,v,seg)
