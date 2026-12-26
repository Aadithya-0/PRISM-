import json,collections,random,os,sys,re,warnings; warnings.filterwarnings("ignore"); sys.path.insert(0,os.getcwd())
import numpy as np
DS=".prism/datasets/"
def convs(split,n,seed=0):
    by=collections.defaultdict(list)
    for l in open(f"{DS}topiocqa_{split}.jsonl",encoding="utf-8"): r=json.loads(l); by[r["Conversation_no"]].append(r)
    k=sorted(by,key=int); random.Random(seed).shuffle(k); return [(c,sorted(by[c],key=lambda r:int(r["Turn_no"]))) for c in k[:n]]
def turns(split,n):
    """One row per turn after the first, using the true history. Unanswerable turns have no topic label, so they are never
    scored and never become a topic, but they still count as the last exchange."""
    for c,T in convs(split,n):
        text=collections.OrderedDict(); cur=None
        for i,r in enumerate(T):
            t=r["Topic"].strip()
            if not t: continue
            if cur is not None:
                p=T[i-1]; want="same" if t==cur else "return" if t in text else "new"
                yield dict(id=f"{split}-{c}-{r['Turn_no']}",split=split,q=r["Question"],want=want,topic=t,cur=cur,prev=(p["Question"],p["Answer"]),closed={k:" ".join(v)[:600] for k,v in text.items() if k!=cur},curtext=" ".join(text[cur])[:600])
            text.setdefault(t,[]).append(f"{r['Question']}? {r['Answer']}."); cur=t
def sample():
    """Messages for Laya: equal numbers of each type for choosing limits; every return plus 120 of each other type for the test."""
    out=[]
    for s,k,q in(("train",200,dict(same=80,new=80,**{"return":80})),("valid",205,dict(same=120,new=120,**{"return":999}))):
        R=list(turns(s,k))
        for w,m in q.items(): X=[r for r in R if r["want"]==w]; random.Random(1).shuffle(X); out+=X[:m]
    return out
def models():
    import onnxruntime as ort; from huggingface_hub import hf_hub_download; from tokenizers import Tokenizer
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
    R="onnx-community/embeddinggemma-300m-ONNX"; g=lambda f:hf_hub_download(R,f,revision="5090578d9565bb06545b4552f76e6bc2c93e4a66",token=False,local_files_only=True)
    T=Tokenizer.from_file(g("tokenizer.json")); T.enable_truncation(512); T.enable_padding(pad_id=0,pad_token="<pad>"); o=ort.SessionOptions(); o.intra_op_num_threads=4
    se=ort.InferenceSession(g("onnx/model_quantized.onnx"),o,providers=["CPUExecutionProvider"]); ef=DefaultEmbeddingFunction()
    def batched(f,n):
        def run(ts):
            order=sorted(range(len(ts)),key=lambda i:len(ts[i])); out=[None]*len(ts)
            for i in range(0,len(ts),n):
                ix=order[i:i+n]
                for j,v in zip(ix,f([ts[j] for j in ix])): v=np.asarray(v,dtype=np.float32); out[j]=v/np.linalg.norm(v)
            return np.array(out)
        return run
    def gem(ts):
        e=T.encode_batch(ts); return se.run(["sentence_embedding"],{"input_ids":np.array([x.ids for x in e],dtype=np.int64),"attention_mask":np.array([x.attention_mask for x in e],dtype=np.int64)})[0]
    return {"MiniLM":(batched(ef,64),lambda q:q,lambda t,d:f"{t} | {d}" if t else d),"Gemma":(batched(gem,16),lambda q:"task: search result | query: "+q,lambda t,d:f"title: {t or 'none'} | text: {d}")}
