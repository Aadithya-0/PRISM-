import json,sys
S=sys.argv[1] if len(sys.argv)>1 else ""; L=lambda n:[dict(r,closed={int(k):v for k,v in r["closed"].items()},sim={int(k):v for k,v in r["sim"].items()}) for r in json.load(open(S+n))]
def top(d): return max(d,key=d.get,default=None)
def cont(r,ct,st):  # follow-up by Laya, or the message matches the open topic's text
    return r["follow"]>=ct or r["simopen"]>=st
def laya(r,t):
    b=top(r["closed"]); return b if b and r["closed"][b]>=t and r["closed"][b]>r["open"] else None
def lower(t,ct): return lambda r:("return",laya(r,t)) if laya(r,t) else (("continue",None) if r["follow"]>=ct else ("new",None))
def lead(m,q,ct):
    def f(r):
        x=lower(.4,ct)(r)
        if x[0]=="new" and r["closed"]:
            c=sorted(r["closed"].items(),key=lambda k:-k[1])
            if c[0][1]>=m and c[0][1]>r["open"] and c[0][1]>=q*(c[1][1] if len(c)>1 else 0): return("return",c[0][0])
        return x
    return f
def second(t,ct,st):
    def f(r):
        b=laya(r,.4)
        if b: return("return",b)
        if cont(r,ct,9): return("continue",None)
        b=top(r["sim"])
        if b and r["sim"][b]>=t and r["sim"][b]>r["simopen"]: return("return",b)
        return("continue",None) if r["simopen"]>=st else ("new",None)
    return f
def veto(t,v,ct,st):   # second opinion + a Laya return needs some search support
    def f(r):
        b=laya(r,.4)
        if b and r["sim"][b]>=v and r["sim"][b]>r["simopen"]-.0: return("return",b)
        b=top(r["sim"])
        if b and r["sim"][b]>=t and r["sim"][b]>r["simopen"] : return("return",b)
        return("continue",None) if cont(r,ct,st) else ("new",None)
    return f
def comb(w,t,ct,st):   # laya + w*search
    def f(r):
        c={k:r["closed"][k]+w*max(0,r["sim"][k]) for k in r["closed"]}; o=r["open"]+w*max(0,r["simopen"]); b=top(c)
        if b and c[b]>=t and c[b]>o: return("return",b)
        return("continue",None) if cont(r,ct,st) else ("new",None)
    return f
def alone(t,ct,st):    # search picks the old topic; Laya only judges follow-ups
    def f(r):
        b=top(r["sim"])
        if b and r["sim"][b]>=t and r["sim"][b]>r["simopen"]: return("return",b)
        return("continue",None) if cont(r,ct,st) else ("new",None)
    return f
def nolaya(t,st):
    def f(r):
        b=top(r["sim"])
        if b and r["sim"][b]>=t and r["sim"][b]>r["simopen"]: return("return",b)
        return("continue",None) if r["simopen"]>=st else ("new",None)
    return f
def score(f,P):
    g=lambda w:(sum(f(r)==(r["want"],r["wid"]) for r in P if r["want"]==w),sum(r["want"]==w for r in P)); k=[g(w) for w in("return","new","continue")]
    return sum(a for a,_ in k),min(a/b for a,b in k if b),k
CT=[.04,.06,.08,.1]; ST=[.25,.3,.35,.4,9]; SI=[.15,.2,.25,.3,.35,.4]
G={"lower limit":[(lower,(t,c)) for t in(.1,.15,.2,.25,.3,.35,.4) for c in CT],
"clear lead":[(lead,(m,q,c)) for m in(.05,.1,.15,.2,.25) for q in(1.5,2,3,5) for c in CT],
"second opinion":[(second,(t,c,s)) for t in SI for c in CT for s in ST],
"second opinion + veto":[(veto,(t,v,c,s)) for t in SI for v in(0,.1,.15,.2) for c in CT for s in ST],
"search picks topic":[(alone,(t,c,s)) for t in SI for c in CT for s in ST],
"search only, no Laya":[(nolaya,(t,s)) for t in SI for s in (.05,.1,.15,.2,.25,.3)],
"combined score":[(comb,(w,t,c,s)) for w in(.5,1,1.5,2,3) for t in(.3,.4,.5,.6,.7,.8,.9,1,1.2) for c in CT for s in ST]}
if __name__=="__main__":
    R=L("/lead.json"); half=[[r for r in R if r["split"]==s] for s in("old","new")]
    print("now",score(lower(.4,.06),R)); best={}
    for n,g in G.items():
        sc=[(score(f(*a),R),a,f) for f,a in g]; m=max(s[0][0] for s in sc); tie=[x for x in sc if x[0][0]==m]
        # cross-check: choose on one half, score on the other
        cv=0
        for tr,te in(half,half[::-1]):
            s2=[(score(f(*a),tr)[:2],i) for i,(f,a) in enumerate(g)]; mm=max(s2)[0]; ids=[i for s,i in s2 if s==mm]; f,a=g[ids[len(ids)//2]]; cv+=score(f(*a),te)[0]
        x=max(tie,key=lambda x:x[0][1]); eq=[t for t in tie if t[0][1]==x[0][1]]; x=eq[len(eq)//2]; best[n]=x[1]
        print(f"{n:22} best {m}/76 cross-checked {cv}/76 worst group {x[0][1]:.2f} {x[0][2]} settings {x[1]} ties {len(tie)}")
    json.dump(best,open(S+"/best.json","w"))
