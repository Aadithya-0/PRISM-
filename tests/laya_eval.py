"""Labelled messages for checking topic detection and routing against the REAL Laya model.

Run from the project root (needs the cached Laya checkpoint, no network):
    python -B tests/laya_eval.py                  # accuracy of LayaSegmenter and LayaRouter
    python -B tests/laya_eval.py --raw out.json   # also save raw model answers for tuning

Every topic's probability for every message is printed and saved to
test_reports/laya_probabilities.md, with a table of what each threshold would do.

Each case: (split, open topic, closed topics, message, expected action, topics needed).
"tune" cases are for choosing thresholds; "test" cases are only for reporting.
The open topic's card is just its first message, because PRISM writes the full card on close.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from prism.models import Message, Topic, TopicCard

# key: (id, first message, assistant reply, label, description, key facts, entities)
TOPICS = {
    "billing": (1, "I was billed twice for March. Please refund one of them.", "I see the duplicate charge on invoice #4411. The refund has started.",
                "Duplicate March billing refund", "The user was charged twice for March and a refund of $120 is in progress.",
                ["invoice #4411", "refund amount $120"], ["invoice #4411", "March"]),
    "auth": (2, "Help me debug the login bug in auth.py", "The JWT access token expires after 5 minutes and refresh returns 401.",
             "Login bug in auth.py", "Users are logged out because the JWT expires after 5 minutes and the refresh endpoint fails.",
             ["token lifetime 5 minutes", "/refresh returns 401"], ["auth.py", "JWT", "/refresh"]),
    "kerala": (3, "Plan a four day trip to Kerala in December", "Two nights on an Alleppey houseboat, then Munnar tea gardens.",
               "Kerala trip in December", "A four day trip with an Alleppey houseboat and Munnar tea gardens.",
               ["dates December 12-15", "houseboat booked in Alleppey"], ["Kerala", "Alleppey", "Munnar"]),
    "diet": (4, "Suggest a weekly dinner plan, I am allergic to nuts", "Here is a nut free plan with lentils, fish and rice.",
             "Nut free dinner plan", "A weekly dinner plan for a user who is allergic to nuts.",
             ["allergic to nuts", "likes mangoes"], ["lentils", "fish"]),
    "database": (5, "We need to migrate our database from MySQL to Postgres", "Use pgloader, then switch the connection string on port 5432.",
                 "MySQL to Postgres migration", "The team is moving the orders database to Postgres using pgloader.",
                 ["port 5432", "cutover on Friday night"], ["Postgres", "pgloader", "MySQL"]),
}

CASES = [
    # ---- tune
    ("tune", "billing", [], "Great, how long will the refund take?", "continue", []),
    ("tune", "billing", ["kerala"], "Can you send me the refund receipt?", "continue", []),
    ("tune", "auth", ["billing"], "Should I make the token last an hour instead?", "continue", []),
    ("tune", "kerala", ["billing", "auth"], "What should we pack for Munnar?", "continue", []),
    ("tune", "diet", ["kerala"], "Swap the fish on Tuesday for chicken", "continue", []),
    ("tune", "database", ["auth", "diet"], "Will there be any downtime?", "continue", []),
    ("tune", "auth", ["kerala"], "ok do that", "continue", []),
    ("tune", "billing", [], "What's the weather like in Tokyo tomorrow?", "new", []),
    ("tune", "billing", ["kerala"], "Write a Python function to sort a list", "new", []),
    ("tune", "auth", ["billing", "diet"], "Who won the 2018 football world cup?", "new", []),
    ("tune", "kerala", ["auth"], "Explain how photosynthesis works", "new", []),
    ("tune", "database", ["kerala", "billing"], "Help me write a birthday message for my sister", "new", []),
    ("tune", "diet", ["database"], "What is a good beginner guitar?", "new", []),
    ("tune", "auth", ["billing", "kerala"], "Did the refund for invoice 4411 go through?", "return", ["billing"]),
    ("tune", "billing", ["auth", "kerala"], "Why does the login token expire so fast?", "return", ["auth"]),
    ("tune", "database", ["kerala", "diet"], "Which houseboat did we pick in Kerala?", "return", ["kerala"]),
    ("tune", "kerala", ["database", "billing"], "Which port does the new Postgres server use?", "return", ["database"]),
    ("tune", "auth", ["diet", "kerala"], "Remind me what is in my dinner plan", "return", ["diet"]),
    ("tune", "kerala", ["diet", "auth"], "Which Kerala dishes are safe for my nut allergy?", "continue", ["diet"]),
    ("tune", "billing", ["auth", "database"], "Back to the Postgres migration, when is the cutover?", "return", ["database"]),
    # ---- test
    ("test", "kerala", [], "How far is Munnar from Alleppey?", "continue", []),
    ("test", "auth", ["database"], "Where is the refresh endpoint defined?", "continue", []),
    ("test", "diet", ["billing", "auth"], "Add a vegetarian option for Friday", "continue", []),
    ("test", "database", ["billing"], "Does pgloader copy the indexes too?", "continue", []),
    ("test", "billing", ["diet", "database"], "Will it go back to the same card?", "continue", []),
    ("test", "kerala", ["billing"], "yes please book it", "continue", []),
    ("test", "auth", [], "Recommend a science fiction novel", "new", []),
    ("test", "diet", ["kerala", "auth"], "How do I change a flat tyre?", "new", []),
    ("test", "billing", ["auth", "database"], "What is the capital of Australia?", "new", []),
    ("test", "kerala", ["diet"], "Draft a cover letter for a marketing job", "new", []),
    ("test", "database", ["auth", "billing", "kerala"], "Teach me the rules of chess", "new", []),
    ("test", "auth", ["database", "diet"], "How much does a used car cost?", "new", []),
    ("test", "diet", ["billing", "database"], "Has my $120 come back yet?", "return", ["billing"]),
    ("test", "kerala", ["auth", "billing"], "I am still getting a 401 from /refresh", "return", ["auth"]),
    ("test", "auth", ["kerala", "database"], "What dates are we travelling to Munnar?", "return", ["kerala"]),
    ("test", "billing", ["diet", "kerala"], "Can I put mango in the Wednesday dinner?", "return", ["diet"]),
    ("test", "diet", ["database", "auth"], "Did we decide to use pgloader for MySQL?", "return", ["database"]),
    ("test", "database", ["billing", "auth"], "Let's go back to the auth.py login problem", "return", ["auth"]),
    ("test", "database", ["auth", "kerala"], "Will the login code in auth.py still work with Postgres?", "continue", ["auth"]),
    ("test", "auth", ["kerala", "diet", "billing"], "Return to the trip, how many nights on the houseboat?", "return", ["kerala"]),
]


def build(case):
    """Turn one CASES row into the arguments the deciders take."""
    split, open_key, closed_keys, text, action, needed = case
    tid, first, reply = TOPICS[open_key][:3]
    open_topic = Topic(id=tid, card=TopicCard(label=first[:60]), page_seqs=[tid])
    closed = [Topic(id=t[0], card=TopicCard(t[3], t[4], list(t[5]), list(t[6])), page_seqs=[t[0]], is_open=False)
              for t in (TOPICS[k] for k in closed_keys)]
    recent = [Message("user", first), Message("assistant", reply)]
    want_id = TOPICS[needed[0]][0] if action == "return" else None
    return open_topic, closed, recent, Message("user", text), action, want_id, {TOPICS[k][0] for k in needed}


THRESHOLDS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7)


def probability_lines(row, threshold):
    """One line per topic, highest probability first."""
    names = {t[0]: t[3] for t in TOPICS.values()}
    items = [(row["open_score"], f"{names[row['open']]} (open)", None)]
    items += [(p, names[tid], tid) for tid, p in row["scores"].items()]
    lines = []
    for p, name, tid in sorted(items, key=lambda x: -x[0]):
        note = "" if tid is None else ("bring in" if p >= threshold else "leave out")
        if tid in row["needed"]:
            note += ", needed"
        lines.append(f"{p:.3f} {'#' * round(p * 20):<20} {name}{'  <- ' + note if note else ''}")
    f = row["follow_up"]
    lines.append("follow-up: " + ("not asked (a closed topic won)" if f is None else f"{f:.3f}"))
    return lines


def threshold_table(rows):
    """What each needed_threshold would do to the closed topics."""
    pairs = [(p, tid in r["needed"]) for r in rows for tid, p in r["scores"].items()]
    lines = ["| threshold | needed topics found | unneeded topics brought in |", "|---|---|---|"]
    for t in THRESHOLDS:
        lines.append(f"| {t} | {sum(p >= t and n for p, n in pairs)}/{sum(n for _, n in pairs)} "
                     f"| {sum(p >= t and not n for p, n in pairs)}/{sum(not n for _, n in pairs)} |")
    return lines


def main():
    from prism.deciders.laya_decider import LayaRouter, LayaSegmenter

    ap = argparse.ArgumentParser(description="Accuracy of the Laya deciders on labelled messages")
    ap.add_argument("--needed", type=float, default=0.4, help="needed_threshold used to judge the router")
    ap.add_argument("--raw", help="also save every decision and score to this JSON file")
    ap.add_argument("--out", default=str(ROOT_DIR / "test_reports" / "laya_probabilities.md"),
                    help="where to save the probability report")
    args = ap.parse_args()
    report = ["# Laya probabilities", "", f"needed_threshold {args.needed}", ""]

    segmenter, router, rows = LayaSegmenter(), LayaRouter(), []
    for case in CASES:
        open_topic, closed, recent, msg, action, want_id, needed = build(case)
        d = segmenter.decide(open_topic, closed, recent, msg)
        scores = router.score(closed, recent, msg)
        ok = d.action == action and d.topic_id == want_id
        rows.append(dict(split=case[0], text=msg.content, want=[action, want_id], got=[d.action, d.topic_id], ok=ok,
                         needed=sorted(needed), scores=scores, open=open_topic.id,
                         open_score=segmenter.last_scores["open"], follow_up=segmenter.last_scores.get("follow_up")))
        head = f"{'ok   ' if ok else 'WRONG'} want {action} {want_id or ''} got {d.action} {d.topic_id or ''} | {msg.content}"
        body = probability_lines(rows[-1], args.needed)
        print(head, *("      " + line for line in body), sep="\n", flush=True)
        report += [f"**{head}**", "```", *body, "```", ""]
    for split in ("tune", "test"):
        part = [r for r in rows if r["split"] == split]
        pairs = [(p >= args.needed, tid in r["needed"]) for r in part for tid, p in r["scores"].items()]
        print(f"[{split}] topic decisions {sum(r['ok'] for r in part)}/{len(part)} | "
              f"needed topics found {sum(a and b for a, b in pairs)}/{sum(b for _, b in pairs)} | "
              f"unneeded topics brought in {sum(a and not b for a, b in pairs)}/{sum(not b for _, b in pairs)}")
    table = threshold_table(rows)
    print("", *table, sep="\n")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(report + ["## What each threshold would do", "", *table, ""]), encoding="utf-8")
    print(f"\nsaved to {args.out}")
    if args.raw:
        Path(args.raw).write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
