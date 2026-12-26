"""Scores every message with one embedding model: search_scores.py MiniLM | Gemma

Unlike experiment 02, the current topic has no title here, because PRISM has no finished card for it.
Also scores experiment 01's 124 hand-written messages, as a second check.
"""
import json
import sys
import time

from build import OUT, rows
from common import models

name = sys.argv[1]
embed, q, d = models()[name]
start = time.time()


def run(R):
    """R: dicts with id, q, closed {name: text}, current {part: text}. -> {id: closed scores and a score per part}"""
    docs = sorted({d(k, v) for r in R for k, v in r["closed"].items()} | {d("", t) for r in R for t in r["current"].values()})
    asks = sorted({q(r["q"]) for r in R})
    D, Q = dict(zip(docs, embed(docs))), dict(zip(asks, embed(asks)))
    return {r["id"]: dict(closed={str(i): round(float(D[d(k, v)] @ Q[q(r["q"])]), 4) for i, (k, v) in enumerate(r["closed"].items(), 1)},
                          **{k: round(float(D[d("", t)] @ Q[q(r["q"])]), 4) for k, t in r["current"].items()}) for r in R}


R = [dict(id=r["id"], q=r["q"], closed=r["closed"], current=dict(last=f"user: {r['last'][0]}\nassistant: {r['last'][1]}", opening=r["opening"], topic=r["curtext"])) for r in rows()]
json.dump(run(R), open(f"{OUT}scores_{name}.json", "w"), separators=(",", ":"))

sys.path.insert(0, "research/01-topic-picking/scripts")
import lead_data  # noqa: E402
import situ_data  # noqa: E402
from prism.deciders.laya_decider import format_topic_card  # noqa: E402
from prism.models import TopicCard  # noqa: E402
from tests import laya_eval as E  # noqa: E402

label = {r["text"]: r for f in ("lead", "situ") for r in json.load(open(f"research/01-topic-picking/data/{f}.json"))}
own = []
for T, cases in ((lead_data.T, [x[:3] for x in lead_data.C]), (E.TOPICS, [x[1:4] for x in E.CASES]), (situ_data.T, [x[1:4] for x in situ_data.C])):
    for opened, closed, text in cases:
        own.append(dict(id=text, q=text, current=dict(last=f"user: {T[opened][1]}\nassistant: {T[opened][2]}", opening=T[opened][1][:60]), ids=[T[k][0] for k in closed],
                        closed={T[k][3]: format_topic_card(TopicCard(T[k][3], T[k][4], list(T[k][5]), list(T[k][6]))) for k in closed}))
scores = run(own)
json.dump([dict(text=r["id"], want=label[r["id"]]["want"], wid=label[r["id"]]["wid"], follow=label[r["id"]]["follow"], last=scores[r["id"]]["last"], opening=scores[r["id"]]["opening"],
                closed=dict(zip(map(str, r["ids"]), scores[r["id"]]["closed"].values()))) for r in own],
          open(f"{OUT}own_{name}.json", "w"), separators=(",", ":"))
print(name, len(R), "+", len(own), "messages", round(time.time() - start), "s")
