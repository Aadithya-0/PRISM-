"""Check L3 retrieval with the real MiniLM model.

    python -B tests/l3_eval.py

Cards say nothing and the router scores every topic 0, so only L3 can find the answers.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prism import (ContextManager, L1, L2, L3, PageTable, SegmentDecision, TopicCard, TopicTable)  # noqa: E402

# (user message, reply). Each becomes its own closed page, in this order.
PAGES = [
    ("Any food rules for the dinner?", "Noted: cashews make you ill, and Meera does not eat eggs."),
    ("The login bug is back", "auth.py sets the token to expire after five minutes; raise it to an hour."),
    ("Plan the Kerala trip", "Two nights on a houseboat in Alleppey, then one night in Munnar."),
    ("We are moving the database", "Use pgloader to copy MySQL into Postgres on Sunday at 2 am."),
    ("Book my flight to Delhi", "Booked AI 302, leaving at 6:40 in the morning from gate 12."),
    ("Help with my thesis", "The viva is on 14 May and Professor Nair is the external examiner."),
    ("My bike is making a noise", "The chain is worn. A new one costs about 900 rupees."),
    ("Set up the staging server", "Staging runs on port 8443 and the certificate renews every ninety days."),
]
# (question, index of the page with the answer)
QUESTIONS = [
    ("Do I have a nut allergy?", 0), ("What can't Meera eat?", 0),
    ("Why do users get signed out so quickly?", 1), ("Where are we sleeping in Kerala?", 2),
    ("When does the Postgres migration happen?", 3), ("What time does my plane leave?", 4),
    ("Who is examining my thesis?", 5), ("How much is a new bicycle chain?", 6),
    ("Which port does staging use?", 7), ("How often is the certificate renewed?", 7),
]
UNRELATED = ["Tell me a joke about penguins", "What is the capital of France?",
             "Write a haiku about rain", "Explain how photosynthesis works", "Thanks, that helps a lot"]


class NewTopicEachTime:
    def decide(self, open_topic, closed, recent, new_msg):
        return SegmentDecision("new")


class NoScores:
    def score(self, closed, recent, new_msg):
        return {t.id: 0.0 for t in closed}


class NoCards:
    def write(self, old_card, pages):
        return TopicCard(label="Something")


def ask(question: str, l3: L3) -> list[int]:
    """Pages L3 selected for one question, in a fresh conversation."""
    m = ContextManager(l1=L1(2000), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                       segmenter=NewTopicEachTime(), router=NoScores(), card_writer=NoCards(), l3=l3,
                       protect_recent_pages=0)
    for user, reply in PAGES:
        m.prepare_context(user)
        m.record_reply(reply)
    m.prepare_context(question)
    return m._last_needed


def main() -> int:
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

    model, cache = DefaultEmbeddingFunction(), {}

    def embedder(texts):                       # the same pages are indexed for every question
        for t in texts:
            if t not in cache:
                cache[t] = model([t])[0]
        return [cache[t] for t in texts]

    found = first = extra = wrong = 0
    for question, want in QUESTIONS:
        got = ask(question, L3(embedder=embedder))
        found, first, extra = found + (want in got), first + (got[:1] == [want]), extra + len(set(got) - {want})
        print(f"{'ok   ' if want in got else 'MISS '} want {want} got {got} | {question}")
    for message in UNRELATED:
        got = ask(message, L3(embedder=embedder))
        wrong += bool(got)
        print(f"{'WRONG' if got else 'ok   '} want nothing got {got} | {message}")
    print(f"answer page found {found}/{len(QUESTIONS)}, ranked first {first}/{len(QUESTIONS)}, extra pages {extra} | "
          f"unrelated messages that brought pages in {wrong}/{len(UNRELATED)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
