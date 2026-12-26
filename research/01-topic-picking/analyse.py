"""Recalculates every table in this experiment from data/. Run: python research/01-topic-picking/analyse.py"""
import json, os
H = os.path.dirname(os.path.abspath(__file__))

# The rules that were compared. Copied from scripts/pick.py, which also chose the limits.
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

D = H + "/data"
lead_rows, situ = [
    [dict(r, closed={int(k): v for k, v in r["closed"].items()}, sim={int(k): v for k, v in r["sim"].items()})
     for r in json.load(open(f"{D}/{f}.json"))] for f in ("lead", "situ")]
best = json.load(open(D + "/best.json"))
F = {"lower limit": lower, "clear lead": lead, "second opinion": second, "second opinion + veto": veto,
     "search picks topic": alone, "search only, no Laya": nolaya, "combined score": comb}
rules = {"Laya now (0.4 / 0.06)": lower(.4, .06), **{n: F[n](*a) for n, a in best.items()}}
print("A. Rules. Limits chosen on set A (76), then applied to set B (48)")
for n, f in rules.items():
    a, b = score(f, lead_rows), score(f, situ)
    print(f"  {n:24} A {a[0]}/76  B {b[0]}/48  B by type return/new/same {b[2]}  limits {best.get(n)}")
R = json.load(open(D + "/scale.json"))
V = {"pages": lambda r: r["sim"], "card": lambda r: r["card"], "pages or card": lambda r: {k: max(r["sim"][k], r["card"][k]) for k in r["sim"]},
     "average": lambda r: {k: (r["sim"][k] + r["card"][k]) / 2 for k in r["sim"]}}
def pick(r, s, t):
    b = top(s)
    if b and s[b] >= t and s[b] > r["simopen"]: return "return", int(b)
    return ("continue", None) if r["follow"] >= .04 or r["simopen"] >= .35 else ("new", None)
cond = sorted({(r["big"], r["K"]) for r in R})
print("\nB. Scale, out of 124. Conditions (long pages, extra topics asked for):", cond)
for n, v in V.items():
    for t in (.2, .3, .4):
        x = [sum(pick(r, v(r), t) == (r["want"], r["wid"]) for r in R if (r["big"], r["K"]) == c) for c in cond]
        print(f"  {n:14} >= {t}  {x}  worst {min(x)}  mean {sum(x)/len(x):.0f}")
print("\nC. Card score limit, with the extra topics")
P = [r for r in R if r["big"] == 0 and r["K"] == 80]
print("  extra topics really added:", max(sum(int(k) >= 1000 for k in r["card"]) for r in P))
for t in (.2, .25, .3, .35, .4, .5):
    ret = [r["card"][str(r["wid"])] for r in P if r["want"] == "return"]; new = [max(r["card"].values()) for r in P if r["want"] == "new"]
    print(f"  {t}: right topic passes {sum(x >= t for x in ret)}/{len(ret)}, new message wrongly passes {sum(x >= t for x in new)}/{len(new)}")
print("\nD. All topics in one Laya question, set B")
exp = lambda w, i: {"return": f"topic_{i}", "new": "new", "continue": "current"}[w]
for n, X in json.load(open(D + "/once.json")).items():
    print(f"  {n:18} {sum(x[3] == exp(x[1], x[2]) for x in X)}/48")
Q = [r for r in situ if r["want"] == "return"]; names = {r["text"] for r in situ}
C = [r for r in R if r["big"] == 0 and r["K"] == 0 and r["text"] in names]; CQ = [r for r in C if r["want"] == "return"]
print("  card search + Laya follow-up", sum(pick(r, r["card"], .3) == (r["want"], r["wid"]) for r in C), "/", len(C))
print("  right topic first: Laya per topic", sum(top(r["closed"]) == r["wid"] for r in Q), "| cards", sum(int(top(r["card"])) == r["wid"] for r in CQ), "of", len(Q))
print("\nE. What each part adds, all 124 messages, topic cards at 0.3, no extra topics")
base = [r for r in R if r["big"] == 0 and r["K"] == 0]
laya_rows = {r["text"]: r for r in lead_rows + situ}
def no_laya(r, s):  # the same rule, but only similarity decides whether to stay on the topic
    g = pick(r, r["card"], .3)
    return g if g[0] == "return" else (("continue", None) if r["simopen"] >= s else ("new", None))
ways = {"Laya only": lambda r: lower(.4, .06)(laya_rows[r["text"]]), "cards + Laya follow-up": lambda r: pick(r, r["card"], .3)}
fit = max((sum(no_laya(r, s / 100) == (r["want"], r["wid"]) for r in base), -s) for s in range(0, 60, 1))
ways[f"cards only (best limit for this set, {-fit[1] / 100})"] = lambda r: no_laya(r, -fit[1] / 100)
right = {}
for n, f in ways.items():
    right[n] = {r["text"] for r in base if f(r) == (r["want"], r["wid"])}
    print(f"  {n:46} {len(right[n])}/124", {w: f"{sum(r['text'] in right[n] for r in base if r['want'] == w)}/{sum(r['want'] == w for r in base)}" for w in ("return", "new", "continue")})
_, both, only = right.values()
print("  fixed by adding Laya:", sorted(both - only)); print("  broken by adding Laya:", sorted(only - both))
