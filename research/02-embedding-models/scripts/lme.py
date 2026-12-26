from common import *; import time
n=sys.argv[1]; f,q,d=models()[n]; t=time.time(); out=[]
L=json.load(open(DS+"longmemeval_s_cleaned.json",encoding="utf-8")); random.Random(0).shuffle(L); L=[x for x in L if not x["question_id"].endswith("_abs") and x["question_type"]!="single-session-assistant"][:40]
C={}
for x in L:
    R=[(sid,d("",m["content"][:1000])) for sid,s in zip(x["haystack_session_ids"],x["haystack_sessions"]) for m in s if m["role"]=="user" and m["content"].strip()]
    todo=sorted({a for _,a in R}-set(C)); C.update(zip(todo,f(todo))); v=f([q(x["question"])])[0]; best={}
    for sid,a in R: best[sid]=max(best.get(sid,-1),float(C[a]@v))
    out.append(dict(id=x["question_id"],type=x["question_type"],answer=x["answer_session_ids"],order=sorted(best,key=best.get,reverse=True))); json.dump(out,open(f".prism/tmp/lme_{n}.json","w"))
print(n,"longmemeval",len(out),"questions",len(C),"messages",round(time.time()-t),"s")
