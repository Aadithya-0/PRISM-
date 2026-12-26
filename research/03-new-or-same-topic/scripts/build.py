"""Builds the test messages from TopiOCQA. Everything is picked at random with fixed seeds.

new      the first question of another, unrelated conversation, joined on at a random point
same     a message about the same article as the message before it
related  a message that moves to a new, usually connected article (reported, not graded)

Run from the project root. The dataset must be in .prism/datasets/.
"""
import collections
import json
import os
import random
import sys

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../02-embedding-models/scripts"), os.getcwd()]
from common import convs  # noqa: E402

SIZES = {"train": 150, "valid": 205}
OUT = "research/03-new-or-same-topic/data/"


def state(history):
    """What PRISM would know after these turns: the current topic, the closed ones and the last exchange."""
    text, cur = collections.OrderedDict(), None
    for r in history:
        t = r["Topic"].strip()
        if t:
            text.setdefault(t, []).append(f"{r['Question']}? {r['Answer']}.")
            cur = t
    last = history[-1]
    return dict(last=(last["Question"], last["Answer"]), opening=next(r["Question"] for r in history if r["Topic"].strip() == cur)[:60], curtext=" ".join(text[cur])[:600], cur=cur,
                closed={k: " ".join(v)[:600] for k, v in text.items() if k != cur})


def rows():
    out = []
    for split, n in SIZES.items():
        C = convs(split, n)
        names = {c: {r["Topic"].strip() for r in T} - {""} for c, T in C}
        rnd = random.Random(3)
        for c, T in C:
            # a certain new topic: cut this conversation and join the start of an unrelated one
            cuts = [k for k in range(2, len(T) + 1) if T[k - 1]["Topic"].strip()]
            others = [(d, U) for d, U in C if d != c and not names[c] & names[d] and U[0]["Topic"].strip()]
            k, (d, U) = rnd.choice(cuts), rnd.choice(others)
            out.append(dict(id=f"{split}-{c}-{k}-join-{d}", conv=f"{split}-{c}", split=split, want="new",
                            q=U[0]["Question"], to=U[0]["Topic"].strip(), **state(T[:k])))
            same, related = [], []
            for i in range(1, len(T)):
                now, before = T[i]["Topic"].strip(), T[i - 1]["Topic"].strip()
                if now and now == before:
                    same.append(i)
                elif now and before and now not in {r["Topic"].strip() for r in T[:i]}:
                    related.append(i)
            for kind, found in (("same", same), ("related", related)):
                if found and (kind == "same" or split == "valid"):
                    i = rnd.choice(found)
                    out.append(dict(id=f"{split}-{c}-{i}-{kind}", conv=f"{split}-{c}", split=split, want=kind,
                                    q=T[i]["Question"], to=T[i]["Topic"].strip(), **state(T[:i])))
    return out


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../data"))
from rules import names_no_subject, points_back  # noqa: E402


if __name__ == "__main__":
    R = rows()
    print(collections.Counter((r["split"], r["want"]) for r in R), "| ids unique:", len({r["id"] for r in R}) == len(R))
    for f in (names_no_subject, points_back):
        print(f.__name__, {k: f"{sum(f(r['q']) for r in R if (r['split'], r['want']) == k)}/{sum((r['split'], r['want']) == k for r in R)}"
                           for k in (("train", "same"), ("train", "new"))})
    print("a random sample of joins, to check that they are unrelated:")
    for r in random.Random(9).sample([r for r in R if r["want"] == "new"], 40):
        print("  ", r["cur"], "->", r["to"])
    json.dump({r["id"]: dict(split=r["split"], want=r["want"], conv=r["conv"], no_subject=names_no_subject(r["q"]),
                             points_back=points_back(r["q"]), first=r["id"].split("-")[2] == "1") for r in R},
              open(OUT + "messages.json", "w"), separators=(",", ":"))
