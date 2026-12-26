"""Recalculates every benchmark table from data/. Run: python research/02-embedding-models/analyse.py"""
import json, os, random
from collections import Counter
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"); load = lambda f: json.load(open(f"{D}/{f}.json"))
M = ("MiniLM", "Gemma"); T = {m: load("topi_" + m) for m in M}
laya, once = (load(f) if os.path.exists(f"{D}/{f}.json") else {} for f in ("laya_each", "laya_once"))
top = lambda d: max(d, key=d.get, default=None)
W = ("return", "same", "new"); G = [(t / 100, s / 100) for t in range(-10, 90, 3) for s in range(-10, 80, 3)]
def pick(r, t, s, how="max", follow=None):
    b, o = top(r["closed"]), r["last"] if how == "last" else max(r["last"], r["cur"])
    if b and r["closed"][b] >= t and r["closed"][b] > o: return "return", b
    return ("same", None) if o >= s or (follow is not None and follow >= .04) else ("new", None)
ok = lambda r, g: g == (r["want"], r["topic"] if r["want"] == "return" else None)
SHARE = None  # how common each type is in the full test set, used when the types were sampled equally
def table(R, dec):
    by = {w: [ok(r, dec(r)) for r in R if r["want"] == w] for w in W}
    pc = {w: 100 * sum(v) / len(v) for w, v in by.items()}
    overall = sum(SHARE[w] * pc[w] for w in W) if SHARE else sum(map(sum, by.values())) * 100 / len(R)
    return overall, sum(pc.values()) / 3, pc
show = lambda x: f"overall {x[0]:.1f}%  average of types {x[1]:.1f}%  " + " ".join(f"{k} {v:.0f}%" for k, v in x[2].items())
def boot(pairs, n=2000):
    """95% range for the gap between two methods (second minus first). Whole conversations are resampled.
    Pairs are (conversation, first right, second right) and, optionally, the type: then the three types count equally."""
    by = {}
    for c, a, b, *w in pairs: by.setdefault(c, []).append((b - a, w[0] if w else ""))
    k, rnd, o, kinds = list(by), random.Random(0), [], {w for v in by.values() for _, w in v}
    for _ in range(n):
        g = {w: [] for w in kinds}
        for c in rnd.choices(k, k=len(k)):
            for x, w in by[c]: g[w].append(x)
        o.append(sum(100 * sum(v) / max(1, len(v)) for v in g.values()) / len(kinds))
    o.sort(); return f"{o[int(.025*n)]:+.1f} to {o[int(.975*n)]:+.1f} points"
conv = lambda i: i.rsplit("-", 1)[0]
test = {m: {i: r for i, r in T[m].items() if r["split"] == "valid"} for m in M}
print("TopiOCQA test messages", len(test["Gemma"]), Counter(r["want"] for r in test["Gemma"].values()))
print("always 'same':", show(table(list(test["Gemma"].values()), lambda r: ("same", None))))
best = {}
for m in M:
    tr = [r for r in T[m].values() if r["split"] == "train"]
    best[m] = max(((table(tr, lambda r: pick(r, t, s))[1], t, s) for t, s in G))[1:]
    R = list(test[m].values()); ret = [r for r in R if r["want"] == "return"]
    print(f"\n{m}: limits from {len(tr)} training messages {best[m]}\n  no Laya: {show(table(R, lambda r: pick(r, *best[m])))}")
    multi = [r for r in ret if len(r["closed"]) > 1]
    print(f"  right old topic ranked first {sum(top(r['closed']) == r['topic'] for r in ret)}/{len(ret)}; when there were 2+ to choose from {sum(top(r['closed']) == r['topic'] for r in multi)}/{len(multi)}")
    right = [r["closed"][r["topic"]] for r in ret]; wrong = [max(r["closed"].values()) for r in R if r["want"] != "return" and r["closed"]]
    print(f"  separation {sum((a > b) + .5 * (a == b) for a in right for b in wrong) / len(right) / len(wrong):.3f} (1 perfect, 0.5 guessing)")
    print(f"  the small-test limits (0.3 / 0.35, latest exchange): {show(table(R, lambda r: pick(r, .3, .35, 'last')))}")
a, b = test["MiniLM"], test["Gemma"]
print("\nGemma minus MiniLM, average of types:", boot([(conv(i), ok(a[i], pick(a[i], *best["MiniLM"])), ok(b[i], pick(b[i], *best["Gemma"])), a[i]["want"]) for i in a]))
rt = [i for i in a if a[i]["want"] == "return"]
print("Gemma minus MiniLM, right topic first:", boot([(conv(i), top(a[i]["closed"]) == a[i]["topic"], top(b[i]["closed"]) == b[i]["topic"]) for i in rt]))
print("\nReturn limit sweep (the stay limit is kept at the one chosen in training): average of the three types")
for m in M:
    for t in (.1, .15, .2, .25, .3, .35, .4, .45, .5, .55, .6):
        o = [table([r for r in T[m].values() if r["split"] == k], lambda r: pick(r, t, best[m][1])) for k in ("train", "valid")]
        print(f"  {m:7} {t:.2f}  training {o[0][1]:.1f}%  test {o[1][1]:.1f}%  (test: return {o[1][2]['return']:.0f}% same {o[1][2]['same']:.0f}% new {o[1][2]['new']:.0f}%)")
if laya and once:
    # Types were sampled equally for Laya, so "overall" is weighted back to how common each type really is.
    SHARE = {w: sum(r["want"] == w for r in test["Gemma"].values()) / len(test["Gemma"]) for w in W}
    # Every method below picks its limits on the same training messages and is scored on the same test messages.
    ids = [i for i in laya if i in once and i in T["Gemma"]]; rows = {k: [i for i in ids if T["Gemma"][i]["split"] == k] for k in ("train", "valid")}
    def by_laya(i, t, f):
        c = laya[i]["closed"]; k = top(c)
        if k and c[k] >= t and c[k] > laya[i]["open"]: return "return", k
        return ("same", None) if laya[i]["follow"] >= f else ("new", None)
    def by_once(i, a, b):  # a and b weigh "same" and "new" against the old topics
        c = {("return", k): v for k, v in once[i]["closed"].items()}; c["same", None] = a * once[i]["current"]; c["new", None] = b * once[i]["new"]; return top(c)
    def by_search(m): return lambda i, t, s: pick(T[m][i], t, s)
    def by_both(m):
        def f(i, t, s, fo):
            g = pick(T[m][i], t, s); return ("same", None) if g[0] == "new" and laya[i]["follow"] >= fo else g
        return f
    FO = (.02, .04, .06, .1, .15, .2, .3, .5, 9); B3 = [(t / 100, s / 100, f) for t in range(-8, 64, 4) for s in range(-10, 80, 5) for f in FO]
    ways = {"Laya, limits used in PRISM now": (by_laya, [(.4, .06)]),
            "Laya, limits chosen in training": (by_laya, [(t / 100, f) for t in range(2, 98, 3) for f in FO]),
            "Laya large, all topics at once": (by_once, [(1, 1)]),
            "Laya large, all at once, weights chosen": (by_once, [(a, b) for a in (.25, .5, .75, 1, 1.5, 2, 3, 4) for b in (.1, .25, .5, .75, 1, 1.5, 2, 3)])}
    for m in M: ways[f"{m} search only"] = (by_search(m), G); ways[f"{m} search + Laya follow-up"] = (by_both(m), B3)
    print(f"\nIs Laya needed? {len(rows['train'])} training and {len(rows['valid'])} test messages", Counter(T["Gemma"][i]["want"] for i in rows["valid"])); res = {}
    for n, (f, grid) in ways.items():
        sc = lambda k, a: table([{**T["Gemma"][i], "i": i} for i in rows[k]], lambda r: f(r["i"], *a))
        a = max(grid, key=lambda a: sc("train", a)[1]); res[n] = {i: ok(T["Gemma"][i], f(i, *a)) for i in rows["valid"]}
        print(f"  {n:42} {show(sc('valid', a))}  limits {a}")
    print("  Laya limit sweeps, average of the three types")
    lb = lambda k, t, f: table([{**T["Gemma"][i], "i": i} for i in rows[k]], lambda r: by_laya(r["i"], t, f))
    bt, bf = max(ways["Laya, limits chosen in training"][1], key=lambda a: lb("train", *a)[1])
    for t in (.05, .1, .2, .3, .4, .5, .6, .7, .8, .9):
        x, y = lb("train", t, bf), lb("valid", t, bf)
        print(f"    return limit {t:.2f} (follow-up {bf})  training {x[1]:.1f}%  test {y[1]:.1f}%  (test: " + " ".join(f"{k} {v:.0f}%" for k, v in y[2].items()) + ")")
    for f in FO[:-1]:
        x, y = lb("train", bt, f), lb("valid", bt, f)
        print(f"    follow-up limit {f:.2f} (return {bt})  training {x[1]:.1f}%  test {y[1]:.1f}%  (test: " + " ".join(f"{k} {v:.0f}%" for k, v in y[2].items()) + ")")
    ret = [i for i in rows["valid"] if T["Gemma"][i]["want"] == "return"]; first = lambda c: sum(top(c(i)) == T["Gemma"][i]["topic"] for i in ret)
    print(f"  right old topic first, of {len(ret)}: Laya {first(lambda i: laya[i]['closed'])}, Laya all at once {first(lambda i: once[i]['closed'])}, " + ", ".join(f"{m} {first(lambda i: T[m][i]['closed'])}" for m in M))
    gap = lambda x, y: boot([(conv(i), res[x][i], res[y][i], T["Gemma"][i]["want"]) for i in rows["valid"]])
    for m in M:
        print(f"  change in average of types, {m} search instead of tuned Laya: {gap('Laya, limits chosen in training', m + ' search only')}")
        print(f"  change in average of types, adding Laya's follow-up check to {m}: {gap(m + ' search only', m + ' search + Laya follow-up')}")
X = {m: {x["id"]: x for x in load("lme_" + m)} for m in M}; ids = [i for i in X["MiniLM"] if i in X["Gemma"]]
print(f"\nLongMemEval, {len(ids)} questions", Counter(X["Gemma"][i]["type"] for i in ids))
hit = lambda x, k: any(s in x["answer"] for s in x["order"][:k]); full = lambda x, k: set(x["answer"]) <= set(x["order"][:k])
for m in M:
    x = [X[m][i] for i in ids]; print(f"  {m:7}", "  ".join(f"top {k}: any {sum(hit(q, k) for q in x)} all {sum(full(q, k) for q in x)}" for k in (1, 3, 5, 10)))
print("  Gemma minus MiniLM, any in top 5:", boot([(i, hit(X["MiniLM"][i], 5), hit(X["Gemma"][i], 5)) for i in ids]))
for k in (3, 5, 10): print(f"  Gemma minus MiniLM, all evidence in top {k}:", boot([(i, full(X["MiniLM"][i], k), full(X["Gemma"][i], k)) for i in ids]))
# Can each score tell the types apart, whatever limit is used? 0.5 is guessing, 1 is perfect.
def auc(a, b): return sum((x > y) + .5 * (x == y) for x in a for y in b) / len(a) / len(b)
if laya and once:
    V = rows["valid"]; w = lambda i: T["Gemma"][i]["want"]; none = lambda c: max(c.values(), default=0)
    stay = {"MiniLM, current topic": lambda i: max(T["MiniLM"][i]["last"], T["MiniLM"][i]["cur"]), "Gemma, current topic": lambda i: max(T["Gemma"][i]["last"], T["Gemma"][i]["cur"]),
            "Laya follow-up": lambda i: laya[i]["follow"], "Laya large, current minus new": lambda i: once[i]["current"] - once[i]["new"]}
    back = {"MiniLM, best old minus current": lambda i: none(T["MiniLM"][i]["closed"]) - max(T["MiniLM"][i]["last"], T["MiniLM"][i]["cur"]),
            "Gemma, best old minus current": lambda i: none(T["Gemma"][i]["closed"]) - max(T["Gemma"][i]["last"], T["Gemma"][i]["cur"]),
            "Laya, best old minus current": lambda i: none(laya[i]["closed"]) - laya[i]["open"], "Laya large, best old minus current": lambda i: none(once[i]["closed"]) - once[i]["current"]}
    print("\nTelling types apart (0.5 is guessing)")
    for n, f in stay.items(): print(f"  same or new:    {n:36} {auc([f(i) for i in V if w(i) == 'same'], [f(i) for i in V if w(i) == 'new']):.3f}")
    old = [i for i in V if T["Gemma"][i]["closed"]]
    for n, f in back.items(): print(f"  return or not:  {n:36} {auc([f(i) for i in old if w(i) == 'return'], [f(i) for i in old if w(i) != 'return']):.3f}")
SHARE = None
print("\nReturn or carry on (same and new counted together), full test set")
for m in M:
    tr = [r for r in T[m].values() if r["split"] == "train"]; R = list(test[m].values()); go = lambda r, t: pick(r, t, 0)[0] == "return"
    def two(R, t):
        y = [ok(r, pick(r, t, 0)) for r in R if r["want"] == "return"]; n = [not go(r, t) for r in R if r["want"] != "return"]; return sum(y) / len(y), sum(n) / len(n), sum(y), sum(go(r, t) for r in R)
    for name, t in (("chosen in training", max((sum(two(tr, t / 100)[:2]), t / 100) for t in range(0, 60))[1]), ("0.30", .3)):
        a = two(R, t); print(f"  {m:7} limit {t:.2f} ({name}): right returns {100*a[0]:.0f}%, correctly carries on {100*a[1]:.0f}%, of {a[3]} returns made {a[2]} were right")
if laya and once:
    print("\nIs the needed old topic among the top k? All 126 returns, then those with 2+ and 3+ old topics")
    ret = [i for i in rows["valid"] if T["Gemma"][i]["want"] == "return"]; S = {"MiniLM": lambda i: T["MiniLM"][i]["closed"], "Gemma": lambda i: T["Gemma"][i]["closed"], "Laya one at a time": lambda i: laya[i]["closed"], "Laya large, all at once": lambda i: once[i]["closed"]}
    for n, f in S.items():
        o = []
        for least in (1, 2, 3):
            I = [i for i in ret if len(f(i)) >= least]
            o.append(f"{least}+ old: " + " ".join(f"top{k} {sum(T['Gemma'][i]['topic'] in sorted(f(i), key=f(i).get, reverse=True)[:k] for i in I)}/{len(I)}" for k in (1, 2, 3)))
        print(f"  {n:24}", " | ".join(o))
    for a, b in (("Laya one at a time", "Gemma"), ("Laya large, all at once", "Gemma"), ("MiniLM", "Gemma")):
        print(f"  {b} minus {a}, ranked first:", boot([(conv(i), top(S[a](i)) == T["Gemma"][i]["topic"], top(S[b](i)) == T["Gemma"][i]["topic"]) for i in ret]))
if laya and once:
    print("\nWhat each method decided, 366 test messages (rows: the truth; 'wrong old' is a return to the wrong old topic)")
    for n, (f, grid) in ways.items():
        a = max(grid, key=lambda a: table([{**T["Gemma"][i], "i": i} for i in rows["train"]], lambda r: f(r["i"], *a))[1]); print(f"  {n}  limits {a}")
        for w in W:
            c = Counter()
            for i in rows["valid"]:
                r = T["Gemma"][i]
                if r["want"] == w: g = f(i, *a); c["right old" if ok(r, g) and w == "return" else "wrong old" if g[0] == "return" and w == "return" else "old" if g[0] == "return" else g[0]] += 1
            print(f"    {w:7} {dict(c)}")
print("\nStay limit sweep, all 2,135 test messages, return limit from training")
for m in M:
    for s in (0, .1, .2, .25, .3, .35, .4, .5, .6):
        x = table(list(test[m].values()), lambda r: pick(r, best[m][0], s)); print(f"  {m:7} stay limit {s:.2f}: {show(x)}")
