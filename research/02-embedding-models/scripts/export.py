"""Copies raw scores into data/ without any TopiOCQA text: topics become numbers, questions are dropped."""
import json, os
S, D = ".prism/tmp/", "research/02-embedding-models/data/"; num = lambda c: {str(i): round(v, 4) for i, v in enumerate(c.values(), 1)}
for m in ("MiniLM", "Gemma"):
    T = json.load(open(f"{S}topi_{m}.json")); out = {}
    for k, r in T.items():
        t = list(r["closed"]); out[k] = dict(split=r["split"], want=r["want"], topic=str(t.index(r["topic"]) + 1) if r["want"] == "return" else None, closed=num(r["closed"]), last=round(r["last"], 4), cur=round(r["cur"], 4))
    json.dump(out, open(f"{D}topi_{m}.json", "w"), separators=(",", ":")); json.dump(json.load(open(f"{S}lme_{m}.json")), open(f"{D}lme_{m}.json", "w"), separators=(",", ":"))
for f in ("laya_each", "laya_once"):
    if os.path.exists(f"{S}{f}.json"):
        X = json.load(open(f"{S}{f}.json"))
        assert all(list(r["closed"]) == list(T[k]["closed"]) for k, r in X.items()), f
        if len(X) == 606: json.dump({k: {**r, "closed": num(r["closed"])} for k, r in X.items()}, open(f"{D}{f}.json", "w"), separators=(",", ":"))
        else: print(f, "not complete:", len(X))
