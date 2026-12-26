"""Recalculates every table from data/. Run: python research/03-new-or-same-topic/analyse.py"""
import json
import os
import random

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
load = lambda f: json.load(open(f"{D}/{f}.json"))
M = load("messages")
S = {m: load("scores_" + m) for m in ("MiniLM", "Gemma")}
LAYA = {m: load("laya_" + m) for m in ("small", "large")}
RETURN = {"MiniLM": .06, "Gemma": .25}             # limits for going back to an old topic, from experiment 02 and PRISM
IDS = {(s, w): [i for i, r in M.items() if (r["split"], r["want"]) == (s, w)] for s in ("train", "valid") for w in ("same", "new", "related")}
RULE = {"no rule": lambda r: False, "no-subject rule": lambda r: r["no_subject"], "pointing-word rule": lambda r: r["points_back"]}


def current(m, i):
    """How close the message is to the current topic, the way PRISM measures it."""
    return max(S[m][i]["last"], S[m][i]["opening"])


def returns(m, i):
    c = S[m][i]["closed"]
    return bool(c) and max(c.values()) >= RETURN[m] and max(c.values()) > current(m, i)


def search(m, rule="no rule", ask=None):
    """Old topic first, then the rule, then the stay limit. `ask` is Laya's score, used only below the stay limit."""
    def f(i, stay, laya=9):
        if returns(m, i): return "old"
        if RULE[rule](M[i]) or current(m, i) >= stay: return "same"
        return "same" if ask and LAYA[ask][i] >= laya else "new"
    return f


def laya_only(size):
    return lambda i, limit: "same" if LAYA[size][i] >= limit else "new"


STAY = [x / 100 for x in range(-10, 71, 2)]
P = [0, .005, .01, .02, .03, .04, .06, .08, .1, .15, .2, .25, .3, .35, .4, .45, .5, .55, .6, .65, .7, .75, .8, .85, .9, .95]
WAYS = {}
for m in ("MiniLM", "Gemma"):
    for rule in RULE:
        WAYS[f"{m}, {rule}"] = (search(m, rule), [(s,) for s in STAY])
for size in ("small", "large"):
    WAYS[f"Gemma, then {size} Laya if unsure"] = (search("Gemma", ask=size), [(s, p) for s in STAY for p in P])
    WAYS[f"Gemma, pointing-word rule, then {size} Laya"] = (search("Gemma", "pointing-word rule", size), [(s, p) for s in STAY for p in P])
    WAYS[f"{size} Laya only"] = (laya_only(size), [(p,) for p in P])


def rate(f, a, split, want):
    return sum(f(i, *a) == want for i in IDS[split, want]) / len(IDS[split, want])


def choose(f, grid, most_splits=None):
    """Limits with the best average of same and new on the training messages. With most_splits: only among limits
    that keep at least that share of "same" messages together."""
    ok = [a for a in grid if most_splits is None or rate(f, a, "train", "same") >= 1 - most_splits] or [max(grid, key=lambda a: rate(f, a, "train", "same"))]
    best = max(rate(f, a, "train", "same") + rate(f, a, "train", "new") for a in ok)
    tie = [a for a in ok if rate(f, a, "train", "same") + rate(f, a, "train", "new") == best]
    return tie[len(tie) // 2]


def auc(a, b):
    return sum((x > y) + .5 * (x == y) for x in a for y in b) / len(a) / len(b)


def gap(f, a, g, b, n=2000):
    """95% range for g minus f, in points of the same/new average. Whole conversations are resampled."""
    by = {}
    for w in ("same", "new"):
        for i in IDS["valid", w]:
            by.setdefault(M[i]["conv"], []).append((w, (g(i, *b) == w) - (f(i, *a) == w)))
    k, rnd, out = list(by), random.Random(0), []
    for _ in range(n):
        x = {"same": [], "new": []}
        for c in rnd.choices(k, k=len(k)):
            for w, d in by[c]: x[w].append(d)
        out.append(50 * sum(sum(v) / len(v) for v in x.values()))
    out.sort()
    return f"{out[int(.025 * n)]:+.1f} to {out[int(.975 * n)]:+.1f}"


if __name__ == "__main__":
    print("Messages", {f"{s} {w}": len(v) for (s, w), v in IDS.items() if v})
    print("\nTelling same from new, whatever limit is used (0.5 is guessing, 1 is perfect), test messages")
    parts = {"last": "last exchange", "opening": "first words of the topic", "topic": "whole topic text"}
    for m in S:
        for k, n in parts.items():
            print(f"  {m}, {n:26} {auc([S[m][i][k] for i in IDS['valid', 'same']], [S[m][i][k] for i in IDS['valid', 'new']]):.3f}")
        print(f"  {m}, as PRISM uses it        {auc([current(m, i) for i in IDS['valid', 'same']], [current(m, i) for i in IDS['valid', 'new']]):.3f}")
    for s in LAYA:
        print(f"  {s} Laya                     {auc([LAYA[s][i] for i in IDS['valid', 'same']], [LAYA[s][i] for i in IDS['valid', 'new']]):.3f}")
    chosen = {}
    for most in (None, .1):
        print("\n" + ("Limits with the best average in training" if most is None else "Limits that split at most 10% of same-topic messages in training"))
        print(f"  {'':44} same   new   avg | related: stays, new, old | limits")
        for n, (f, grid) in WAYS.items():
            a = choose(f, grid, most); chosen[n, most] = a
            s, w = rate(f, a, "valid", "same"), rate(f, a, "valid", "new")
            rel = [f(i, *a) for i in IDS["valid", "related"]]
            print(f"  {n:44} {s:4.0%}  {w:4.0%}  {50 * (s + w):5.1f} | " + " ".join(f"{rel.count(x) / len(rel):4.0%}" for x in ("same", "new", "old")) + f" | {a}")
    print("\nGaps in the average, best limits from training, 95% ranges")
    for x, y in (("small Laya only", "Gemma, no rule"), ("large Laya only", "Gemma, no rule"), ("MiniLM, no rule", "Gemma, no rule"), ("Gemma, no rule", "Gemma, pointing-word rule"),
                 ("Gemma, no rule", "Gemma, then small Laya if unsure"), ("Gemma, no rule", "Gemma, then large Laya if unsure"),
                 ("Gemma, pointing-word rule", "Gemma, pointing-word rule, then small Laya"), ("Gemma, pointing-word rule", "Gemma, pointing-word rule, then large Laya")):
        print(f"  {y} minus {x}: {gap(WAYS[x][0], chosen[x, None], WAYS[y][0], chosen[y, None])}")
    print("\nGemma at each stay limit, test messages (same, new, wrongly went back to an old topic)")
    for rule in ("no rule", "pointing-word rule"):
        for s in (0, .05, .1, .15, .2, .25, .3, .35, .4, .5):
            f = search("Gemma", rule); both = [f(i, s) for w in ("same", "new") for i in IDS["valid", w]]
            print(f"  {rule:20} {s:.2f}  {rate(f, (s,), 'valid', 'same'):4.0%} {rate(f, (s,), 'valid', 'new'):4.0%}   {both.count('old')} of {len(both)}")
    print("\nSpotting new topics, best limits from training: precision, recall, F1; wrong returns to an old topic")
    for n in ("MiniLM, no rule", "Gemma, no rule", "Gemma, pointing-word rule", "small Laya only", "large Laya only"):
        f = WAYS[n][0]; got = {w: [f(i, *chosen[n, None]) for i in IDS["valid", w]] for w in ("same", "new")}
        tp, fp = got["new"].count("new"), got["same"].count("new"); p, r = tp / (tp + fp), tp / len(got["new"])
        print(f"  {n:28} {p:.3f} {r:.3f} {2 * p * r / (p + r):.3f}; {got['same'].count('old')} of same, {got['new'].count('old')} of new")
    print("\nThe other methods at each limit, test messages (same, new)")
    for n, limits in (("MiniLM, no rule", (.05, .1, .14, .2, .3, .4)), ("Gemma, no rule", (.12, .14, .16, .18)), ("small Laya only", (.02, .04, .06, .1, .2, .3, .5)), ("large Laya only", (.1, .2, .3, .4, .5, .7))):
        print(f"  {n:16} " + "  ".join(f"{x:.2f}: {rate(WAYS[n][0], (x,), 'valid', 'same'):.0%}/{rate(WAYS[n][0], (x,), 'valid', 'new'):.0%}" for x in limits))
    print("\nAdded after seeing the results: only messages without a pointing word, so that wording gives less away")
    plain = {w: [i for i in IDS["valid", w] if not M[i]["points_back"]] for w in ("same", "new")}
    print("  messages:", {w: len(v) for w, v in plain.items()})
    for n, score in (("Gemma", lambda i: current("Gemma", i)), ("MiniLM", lambda i: current("MiniLM", i)), ("small Laya", lambda i: LAYA["small"][i]), ("large Laya", lambda i: LAYA["large"][i])):
        print(f"  {n:11} separation {auc([score(i) for i in plain['same']], [score(i) for i in plain['new']]):.3f}")
    for s in (.10, .14, .16, .20):
        f = search("Gemma"); print(f"  Gemma at {s:.2f}: " + ", ".join(f"{w} {sum(f(i, s) == w for i in v) / len(v):.0%}" for w, v in plain.items()))
    print("\nExperiment 01's 124 hand-written messages, scored again (return to the right old topic / new / same)")
    from importlib.util import module_from_spec, spec_from_file_location
    b = spec_from_file_location("build_rules", os.path.join(D, "rules.py")); R = module_from_spec(b); b.loader.exec_module(R)
    own = load("own_Gemma")
    for n, stay, rule in (("no rule", .1, None), ("no rule", .14, None), ("no rule", .16, None), ("pointing-word rule", .1, R.points_back), ("both rules", .1, lambda t: R.points_back(t) or R.names_no_subject(t)), ("no rule", .2, None), ("pointing-word rule", .2, R.points_back),
                          ("both rules", .2, lambda t: R.points_back(t) or R.names_no_subject(t))):
        got = {"return": 0, "new": 0, "continue": 0}
        for r in own:
            c, cur = r["closed"], max(r["last"], r["opening"]); top = max(c, key=c.get, default=None)
            g = ("return", int(top)) if top and c[top] >= .25 and c[top] > cur else ("continue", None) if cur >= stay or (rule and rule(r["text"])) else ("new", None)
            got[r["want"]] += g == (r["want"], r["wid"])
        print(f"  Gemma, {n:20} stay {stay:.2f}: " + " / ".join(f"{got[w]} of {sum(r['want'] == w for r in own)}" for w in got) + f"  total {sum(got.values())} of {len(own)}")
