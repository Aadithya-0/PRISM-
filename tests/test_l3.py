"""L3 tests. They run offline with a word-count embedding.

    python -B -m unittest tests.test_l3
    PRISM_REAL_EMBEDDINGS=1 python -B -m unittest tests.test_l3     # also test real MiniLM
"""
import os
import random
import re
import unittest

from prism import ContextManager, FakeCardWriter, L1, L2, L3, Message, PageBlock, PageTable, TopicCard, TopicTable
from prism.context_manager import is_bare_followup
from prism.storage.l3 import _chunk_page
from tests.fulltest import ScriptedRouter, ScriptedSegmenter

FILLER = "The weather stayed calm while everybody walked along the quiet river path. "


_slots: dict[str, int] = {}


def words_embedder(texts):
    """Similar only when words are shared: each different word has its own slot."""
    out = []
    for text in texts:
        v = [0.0] * 2000
        v[0] = 0.01                                    # never all zero
        for w in re.findall(r"[a-z0-9]+", text.lower()):
            if w not in ("user", "assistant", "tool", "the", "is", "what", "a", "of", "zz"):    # zz is filler
                v[_slots.setdefault(w, len(_slots) + 1)] += 1.0
        out.append(v)
    return out


def page(seq, *messages, topic=1, is_open=False):
    data = [Message(role, text) for role, text in messages]
    return PageBlock(seq=seq, topic_id=topic, data=data, is_open=is_open)


class ChunkTests(unittest.TestCase):
    def test_short_answer_keeps_its_question(self):
        chunks = _chunk_page(page(0, ("user", "Which port?"), ("assistant", "5432"), ("user", "Thanks")), 600, 100)
        self.assertEqual(chunks, ["user: Which port?\nassistant: 5432", "user: Thanks"])

    def test_long_text_is_covered_with_overlap_and_roles(self):
        words = [f"w{i}" for i in range(600)]
        chunks = _chunk_page(page(0, ("user", "Go"), ("tool", " ".join(words))), 600, 100)
        self.assertGreater(len(chunks), 3)
        self.assertTrue(all(len(c) <= 600 + len("assistant: ") for c in chunks))
        self.assertTrue(all(c.startswith("tool: ") for c in chunks[1:]))
        self.assertEqual(set(words) - set(" ".join(chunks).split()), set(), "no word was lost or cut in every chunk")
        for a, b in zip(chunks, chunks[1:]):
            self.assertIn(b[len("tool: "):][8:60], a, "neighbouring chunks overlap")

    def test_text_without_spaces_still_ends(self):
        chunks = _chunk_page(page(0, ("user", "x" * 3000)), 600, 100)
        self.assertGreater(len(chunks), 4)


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.l3 = L3(embedder=words_embedder)

    def test_empty_index(self):
        self.assertEqual(self.l3.search("anything", 0.0), [])
        self.assertEqual(self.l3.rank("anything", [1, 5, 3]), [5, 3, 1])

    def test_fact_at_the_end_of_a_long_page(self):
        self.l3.add(page(0, ("user", "Tell me a story"), ("assistant", FILLER * 60 + "The vault password is marzipan.")))
        for seq in range(1, 6):
            self.l3.add(page(seq, ("user", "Another story"), ("assistant", FILLER * 5)))
        hits = self.l3.search("vault password", 0.03)     # one fact in 600 characters of filler scores low
        self.assertEqual([seq for seq, _ in hits], [0])

    def test_one_long_page_does_not_hide_others(self):
        self.l3.add(page(0, ("user", " ".join(f"zebra zebra zebra n{i}" for i in range(1200)))))
        self.assertGreater(self.l3._collection.count(), 50)
        self.l3.add(page(1, ("user", "zebra crossing lights at night")))
        self.assertEqual({seq for seq, _ in self.l3.search("zebra", 0.1, limit=3)}, {0, 1})

    def test_search_is_exact_among_many_near_copies(self):
        """Chroma's own approximate search sometimes loses a few of these."""
        for seq in range(200):
            self.l3.add(page(seq, ("user", f"zebra zebra zebra n{seq}")))
        self.assertEqual({seq for seq, _ in self.l3.search("zebra", 0.1, limit=999)}, set(range(200)))

    def test_min_score_order_and_limit(self):
        self.l3.add(page(0, ("user", "alpha beta")))
        self.l3.add(page(1, ("user", "alpha beta gamma delta")))
        self.l3.add(page(2, ("user", "omega")))
        hits = self.l3.search("alpha beta", 0.3)
        self.assertEqual([s for s, _ in hits], [0, 1])
        self.assertAlmostEqual(hits[0][1], 1.0, places=2)
        self.assertEqual(len(self.l3.search("alpha beta", 0.3, limit=1)), 1)
        self.assertEqual([s for s, _ in self.l3.search("alpha beta", 0.9)], [0])

    def test_long_query_is_searched_in_pieces(self):
        seen = []
        l3 = L3(embedder=lambda texts: seen.append(list(texts)) or words_embedder(texts))
        l3.add(page(0, ("user", "alpha beta")))
        query = " ".join(f"n{i}" for i in range(350)) + " alpha beta"
        seen.clear()
        self.assertEqual([s for s, _ in l3.search(query, 0.15)], [0], "found although the match is at the very end")
        self.assertTrue(len(seen[0]) > 1 and max(map(len, seen[0])) <= 400)
        self.assertTrue(all(query[i:i + 80] in "|".join(seen[0]) for i in range(0, len(query) - 80, 40)))
        seen.clear()
        l3.search("omega " * 166, 0.1)
        self.assertEqual(len(seen[0]), 1, "996 characters is still one piece")

    def test_rank_only_uses_the_given_pages(self):
        for seq, text in enumerate(["alpha", "alpha beta", "alpha beta gamma", "beta gamma"]):
            self.l3.add(page(seq, ("user", text)))
        self.assertEqual(self.l3.rank("alpha", [3, 2, 1, 9]), [1, 2, 3, 9])

    def test_adding_again_is_harmless_and_open_pages_are_refused(self):
        p = page(4, ("user", "alpha beta"))
        self.l3.add(p)
        self.l3.add(p)
        self.assertEqual(self.l3._collection.count(), 1)
        self.l3.add(page(5))
        self.assertFalse(self.l3.has(5), "an empty page adds nothing")
        with self.assertRaises(ValueError):
            self.l3.add(page(6, ("user", "x"), is_open=True))

    def test_two_instances_do_not_share_pages(self):
        self.l3.add(page(0, ("user", "secret alpha")))
        self.assertEqual(L3(embedder=words_embedder).search("secret alpha", 0.0), [])

    @unittest.skipUnless(os.environ.get("PRISM_REAL_EMBEDDINGS"), "set PRISM_REAL_EMBEDDINGS=1 to use the real model")
    def test_real_model_finds_meaning_not_just_words(self):
        l3 = L3()
        l3.add(page(0, ("user", "Any food rules?"), ("assistant", FILLER * 20 + "Remember, cashews make me ill.")))
        l3.add(page(1, ("user", "Fix the login bug"), ("assistant", "The JWT expires after five minutes.")))
        l3.add(page(2, ("user", "Plan a trip"), ("assistant", "Two nights on a houseboat in Alleppey.")))
        self.assertEqual(l3.search("Do I have a nut allergy?", 0.0)[0][0], 0)
        self.assertEqual(l3.search("Why are users signed out so quickly?", 0.0)[0][0], 1)


def manager(l3, decisions, writer=None, max_tokens=500, scores=None, **kw):
    seg, rt = ScriptedSegmenter(decisions), ScriptedRouter(scores)
    m = ContextManager(l1=L1(max_tokens), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                       segmenter=seg, router=rt, card_writer=writer or FakeCardWriter(), l3=l3, **kw)

    def turn(user, reply=None):
        seg.turn += 1
        rt.turn += 1
        prompt = m.prepare_context(user)
        if reply is not None:
            m.record_reply(reply)
        return [x.content for x in prompt]
    return m, turn


class SealingTests(unittest.TestCase):
    def setUp(self):
        self.l3 = L3(embedder=words_embedder)

    def test_pages_are_indexed_when_a_topic_closes_or_a_page_splits(self):
        m, turn = manager(self.l3, {1: "new", 3: "new"}, max_page_tokens=20)
        turn("alpha " * 8, "beta " * 8)
        self.assertFalse(self.l3.has(0), "the open page is not indexed")
        turn("gamma " * 8, "delta")
        self.assertTrue(self.l3.has(0), "indexed at the size split")
        turn("omega")
        self.assertTrue(self.l3.has(1), "indexed when the topic closed")
        self.assertFalse(self.l3.has(2))

    def test_page_split_by_a_big_reply_is_indexed(self):
        m, turn = manager(self.l3, {1: "new"}, max_tokens=100, protect_recent_pages=1)
        turn("alpha " * 40, "beta " * 20)
        turn("gamma", "delta " * 30)
        self.assertEqual(m.topics.get(1).page_seqs, [0, 1])
        self.assertTrue(self.l3.has(0))

    def test_page_is_indexed_even_if_the_card_writer_fails(self):
        class Broken:
            def write(self, old_card, pages):
                raise RuntimeError("no network")
        m, turn = manager(self.l3, {1: "new", 2: "new"}, writer=Broken())
        turn("alpha", "beta")
        with self.assertRaises(RuntimeError):
            turn("gamma")
        self.assertTrue(self.l3.has(0))

    def test_an_l3_error_is_logged_and_the_turn_goes_on(self):
        def broken(texts):
            raise RuntimeError("model missing")
        m, turn = manager(L3(embedder=broken), {1: "new", 2: "new"})
        turn("alpha", "beta")
        self.assertIn("gamma", turn("gamma"))
        self.assertTrue(any("L3 could not index page 0" in e for e in m.events), m.events)


class NoCards:
    """Card writer that records nothing useful, so only L3 can find old details."""

    def write(self, old_card, pages):
        return TopicCard(label="Something")


def pad(text, tokens):
    """text followed by neutral filler, exactly `tokens` long."""
    return (text + " " + "zz " * tokens * 2)[: tokens * 4]


class ConversationCase(unittest.TestCase):
    """Helpers. Each closed page is one topic of its own unless the test says otherwise."""

    def setUp(self):
        self.l3 = L3(embedder=words_embedder)

    def build(self, pages, max_tokens=1000, **kw):
        """pages: [(topic, text, tokens)]. Creates them as closed pages in L2, then opens a new topic."""
        decisions, first, turns = {}, {}, 0
        for topic, _, _ in pages:
            turns += 1
            decisions[turns] = ("return", topic) if topic in first else "new"
            first.setdefault(topic, True)
        decisions[turns + 1] = "new"
        kw.setdefault("protect_recent_pages", 1)
        kw.setdefault("min_score", 0.05)
        self.m, self.turn = manager(self.l3, decisions, writer=NoCards(), max_tokens=max_tokens, **kw)
        for _, text, tokens in pages:
            self.turn(pad(text, tokens))
        self.turn("fresh start")
        for seq in self.m.l1.seqs():
            if seq != self.m.open_seq:
                self.m.move(seq, self.m.l1, self.m.l2)
        self.m.drain_events()

    def in_l1(self):
        return [s for s in self.m.l1.seqs() if s != self.m.open_seq]


class RetrievalTests(ConversationCase):
    def test_detail_missing_from_every_card_is_found(self):
        self.build([(1, "the locker code is walnut", 40), (2, "pasta recipe", 40), (3, "guitar chords", 40)])
        self.assertFalse(any("walnut" in t.card.as_text() for t in self.m.topics.all()))
        prompt = self.turn("what is the locker code")
        self.assertTrue(any("walnut" in text for text in prompt))
        self.assertEqual(self.in_l1(), [0], "unrelated pages stay out even though L1 has space")

    def test_at_most_three_pages_from_search(self):
        self.build([(i, f"budget report number{i}", 30) for i in range(1, 6)])
        self.turn("show the budget report please now")
        self.assertEqual(len(self.in_l1()), 3)

    def test_every_page_of_the_top_topic_comes_in_whatever_its_score(self):
        self.build([(1, f"chapter{i}", 100) for i in range(6)] + [(2, "b", 100)], scores={9: {1: 0.05, 2: 0.04}})
        self.turn("completely different words")
        self.assertEqual(self.in_l1(), [0, 1, 2, 3, 4, 5], "600 tokens is over the 350 budget; topic 2 is not wanted")

    def test_top_topic_still_leaves_room_for_the_message(self):
        self.build([(1, f"chapter{i}", 100) for i in range(12)], scores={14: {1: 0.9}})
        self.turn(pad("completely different words", 100))
        self.assertEqual(len(self.in_l1()), 7, "7 pages, the message and the open page fill the 850 tokens")
        self.assertTrue(any("no room for page" in e for e in self.m.events))

    def test_other_topics_need_the_threshold_and_the_budget(self):
        self.build([(1, "a", 100), (2, "b", 300), (3, "c", 100), (4, "d", 100)],
                   scores={6: {1: 0.9, 2: 0.8, 3: 0.7, 4: 0.49}})
        self.turn("completely different words")
        self.assertEqual(self.m._last_needed, [0, 1], "topic 3 is over the 350 budget, topic 4 below the threshold")

    def test_a_score_of_zero_is_not_a_similar_topic(self):
        self.build([(1, "a", 100), (2, "b", 100)])
        self.turn("completely different words")
        self.assertEqual(self.in_l1(), [])

    def test_after_a_return_the_reopened_topic_is_the_top_topic(self):
        self.build([(1, "a", 200), (1, "aa", 200), (2, "b", 100)], scores={5: {2: 0.3}})
        self.m.segmenter.decisions[5] = ("return", 1)
        self.turn("completely different words")
        self.assertEqual(self.m._last_needed, [1, 0], "all 400 tokens of topic 1; topic 2 is below the threshold")

    def test_top_topic_first_then_others_above_the_threshold(self):
        scores = {5: {1: 0.6, 2: 0.9, 3: 0.49, 4: 0.0}}
        self.build([(1, "a", 100), (2, "b", 100), (3, "c", 100)], scores=scores)
        self.turn("completely different words")
        self.assertEqual(self.m._last_needed, [1, 0], "topic 2 (0.9), topic 1 (0.6); topic 3 (0.49) is left out")
        self.assertEqual(self.in_l1(), [0, 1])

    def test_when_space_is_short_the_top_topic_wins(self):
        self.build([(1, "a", 550), (2, "b", 340)], scores={4: {1: 0.9, 2: 0.6}})
        self.turn("completely different words")
        self.assertEqual(self.in_l1(), [0])

    def test_best_matching_page_of_a_topic_comes_before_the_newest(self):
        self.build([(1, "violin strings", 500), (1, "drum kit", 500)], scores={4: {1: 0.9}}, min_score=0.99)
        self.turn("which violin strings")
        self.assertEqual(self.in_l1(), [0])

    def test_top_topic_then_search_hits_then_other_topics(self):
        self.build([(1, "violin strings", 100), (2, "drum kit", 100), (3, "flute", 100)], scores={5: {2: 0.9, 3: 0.8}})
        self.turn("which violin strings")
        self.assertEqual(self.m._last_needed, [1, 0, 2])

    def test_best_hit_may_exceed_the_budget_after_the_top_topic(self):
        self.build([(1, "violin strings", 400), (2, "drum kit", 100)], scores={4: {2: 0.9}})
        self.turn("which violin strings")
        self.assertEqual(self.m._last_needed, [1, 0])

    def test_best_hit_may_exceed_the_budget_but_not_the_ceiling(self):
        self.build([(1, "violin strings", 600), (2, "drum kit", 100)])
        self.turn("which violin strings")
        self.assertEqual(self.in_l1(), [0], "600 tokens is over the 350 budget but fits under 850")
        self.l3 = L3(embedder=words_embedder)
        self.build([(1, "violin strings", 900), (2, "drum kit", 100)])
        self.assertIn("which violin strings", self.turn("which violin strings"))
        self.assertEqual(self.in_l1(), [])
        self.assertTrue(any("no room for page 0" in e for e in self.m.events))

    def test_only_the_best_hit_may_exceed_the_budget(self):
        self.build([(1, "violin strings", 380), (2, "violin strings case", 380)])
        self.turn("which violin strings")
        self.assertEqual(len(self.in_l1()), 1)

    def test_a_page_of_another_topic_may_not_exceed_the_budget(self):
        self.build([(1, "a", 400), (2, "b", 100)], scores={4: {1: 0.8, 2: 0.9}})
        self.turn("completely different words")
        self.assertEqual(self.in_l1(), [1], "400 tokens is over the 350 budget")

    def test_a_selected_page_is_kept_before_one_that_was_not_selected(self):
        self.build([(1, "a", 400), (2, "violin", 100), (3, "c", 100)], scores={5: {1: 0.8, 2: 0.1, 3: 0.9}})
        for seq in (0, 1, 2):                              # page 0 is over the budget, so never selected
            self.m.move(seq, self.m.l2, self.m.l1)
        self.turn("which violin")
        self.assertEqual((self.m._last_needed, self.in_l1()), ([2, 1], [0, 1, 2]))
        self.m._last_hits = set()                          # judge page 1 by its topic score alone
        self.m.record_reply("yy " * 700)                   # 525 tokens: one page has to go
        self.assertEqual(self.in_l1(), [1, 2], "page 0 goes, although its topic scores higher than page 1's")

    def test_room_is_left_for_the_message_and_reply(self):
        self.build([(1, "violin strings", 600)], reply_reserve=200)
        self.turn(pad("which violin strings", 100))
        self.assertEqual(self.in_l1(), [], "600 + 100 + 200 is over 850")
        self.assertGreaterEqual(self.m.l1.free_tokens, 200)

    def test_a_hit_is_not_pushed_out_while_the_message_is_added(self):
        self.build([(1, "violin strings", 200), (2, "drum kit", 300), (3, "flute", 300)], protect_recent_pages=0)
        for seq in (0, 1, 2):
            self.m.move(seq, self.m.l2, self.m.l1)
        prompt = self.turn(pad("which violin strings", 250))
        self.assertTrue(any("violin strings" in t for t in prompt[:-1]))
        self.assertIn(0, self.in_l1())
        self.assertNotIn(1, self.in_l1(), "the unneeded page made way instead")

    def test_a_hit_from_a_low_scoring_topic_outlives_a_wanted_page(self):
        self.build([(1, "violin strings", 150), (2, "drum kit", 150)], scores={4: {1: 0.0, 2: 0.6}}, max_tokens=1000)
        self.turn("which violin strings")
        self.assertEqual(self.in_l1(), [0, 1])
        self.m.record_reply("yy " * 1000)                 # 750 tokens: one needed page has to go
        self.assertIn(0, self.in_l1())
        self.assertNotIn(1, self.in_l1())

    def test_short_message_borrows_the_previous_one_only_if_needed(self):
        self.build([(1, "violin strings", 60), (2, "flight number is AI302", 60)])
        self.turn("which violin strings were good for beginners")
        self.turn("and the second one")
        self.assertIn(0, self.m._last_hits, "nothing matched alone, so the previous message was added")
        self.turn("my flight number")
        self.assertEqual(self.m._last_hits, {1}, "matched alone, so the violin page is not dragged in")
        self.turn("completely different words that match absolutely nothing here")
        self.assertEqual(self.m._last_hits, set(), "a long message never borrows")

    def test_a_topic_change_never_borrows_the_previous_message(self):
        self.build([(1, "violin strings", 60)])
        self.m.segmenter.decisions[4] = "new"
        self.turn("which violin strings were good for beginners")
        self.turn("explain photosynthesis")
        self.assertEqual(self.m._last_hits, set())

    def test_older_pages_of_the_open_topic_come_last(self):
        self.build([(1, "a", 100), (2, "b", 100)], scores={5: {1: 0.9}}, protect_recent_pages=0)
        open_page = self.m.open_seq
        self.m.max_page_tokens = 1                          # the next message splits the open page
        self.turn("completely different words")
        self.turn("nothing in this message was shared before today")
        self.assertEqual(self.m._last_needed[0], 0)
        self.assertIn(open_page, self.m._last_needed[1:])

    def test_failed_search_falls_back_to_topic_scores(self):
        self.build([(1, "a", 100), (1, "b", 100)], scores={4: {1: 0.9}})
        self.l3.search = self.l3.rank = lambda *a: 1 / 0
        self.assertIn("hello there", self.turn("hello there"))
        self.assertEqual(self.m._last_needed, [1, 0], "newest first")
        self.assertTrue(any(e.startswith("L3 search failed") for e in self.m.events))


class FollowUpTests(ConversationCase):
    """Messages such as "continue"."""

    def test_which_messages_are_bare_followups(self):
        for text in ("continue", "ok go on", "OK, go on!", "Yes please.", "got it, thanks", "next?"):
            self.assertTrue(is_bare_followup(text), text)
        for text in ("continue the auth work", "???", "", "  ", "no", "go on 2", "it's"):
            self.assertFalse(is_bare_followup(text), text)

    def spy(self):
        """Count calls to the segmenter, router and L3 search."""
        calls = []
        for obj, name in ((self.m.segmenter, "decide"), (self.m.router, "score"), (self.l3, "search")):
            def wrapped(*a, real=getattr(obj, name), name=name, **kw):
                calls.append(name)
                return real(*a, **kw)
            setattr(obj, name, wrapped)
        return calls

    def test_followup_brings_in_nothing_and_keeps_the_last_pages(self):
        self.build([(1, "violin strings", 60), (2, "please continue ok go on", 60)])
        self.turn("which violin strings")
        calls = self.spy()
        for text in ("continue", "ok go on"):
            prompt = self.turn(text)
            self.assertEqual((calls, self.in_l1(), self.m._last_needed), ([], [0], [0]))
            self.assertEqual(prompt[-1], text)
        self.assertEqual(self.m._last_hits, {0})

    def test_followup_keeps_a_large_top_topic(self):
        self.build([(1, f"chapter{i}", 100) for i in range(6)], scores={8: {1: 0.1}})
        self.turn("completely different words")
        self.turn("continue")
        self.assertEqual(sorted(self.m._last_needed), [0, 1, 2, 3, 4, 5])

    def test_followup_with_a_subject_searches_normally(self):
        self.build([(1, "auth work", 60)])
        calls = self.spy()
        self.turn("continue the auth work")
        self.assertEqual(calls, ["decide", "score", "search"])
        self.assertEqual(self.in_l1(), [0])

    def test_followup_does_not_bring_back_a_page_that_left(self):
        self.build([(1, "violin strings", 60)])
        self.turn("which violin strings")
        self.m.move(0, self.m.l1, self.m.l2)
        self.turn("continue")
        self.assertEqual((self.in_l1(), self.m._last_needed), ([], []))

    def test_kept_pages_make_way_when_the_open_page_grows(self):
        self.build([(1, "violin strings", 300)], reply_reserve=200, max_page_tokens=900)
        self.turn("which violin strings", "yy " * 700)      # 525 tokens: 300 + 525 + 200 is over 1000
        self.turn("continue")
        self.assertEqual(self.in_l1(), [])
        self.assertGreaterEqual(self.m.l1.free_tokens, 200)

    def test_followup_still_splits_a_large_page(self):
        self.build([(1, "violin strings", 60)], max_page_tokens=50)
        self.turn("which violin strings", "yy " * 100)
        before = self.m.open_seq
        self.turn("continue")
        self.assertNotEqual(self.m.open_seq, before)
        self.assertTrue(self.l3.has(before))

    def test_first_message_and_no_l3_work_as_usual(self):
        m, turn = manager(self.l3, {1: "new"})
        turn("continue")
        self.assertEqual((m.topics.open_topic_id, len(m.segmenter.calls)), (1, 1))
        m, turn = manager(None, {1: "new"})
        turn("hello")
        turn("continue")
        self.assertEqual(len(m.segmenter.calls), 2, "without L3 nothing is skipped")

    def test_short_query_borrows_past_the_followups(self):
        self.build([(1, "violin strings", 60)])
        self.turn("which violin strings were good for beginners", "fine")
        for _ in range(8):                                  # enough to push it out of the recent messages
            self.turn("continue", "fine")
        self.turn("and the second one")
        self.assertEqual(self.m._last_hits, {0})

    def test_random_conversations_with_followups(self):
        words = "violin drum flute pasta login token travel boat".split()
        followups = 0
        for seed in range(6):
            rng = random.Random(seed)
            decisions = {i: "new" for i in range(1, 80) if i == 1 or rng.random() < 0.2}
            m, turn = manager(L3(embedder=words_embedder), decisions, writer=NoCards(), max_tokens=400,
                              reply_reserve=40, max_page_tokens=80, min_score=0.05, protect_recent_pages=1)
            for _ in range(79):
                bare = rng.random() < 0.4
                text = rng.choice(["continue", "ok go on"]) if bare else pad(rng.choice(words), rng.randint(4, 60))
                had_topic, before = m.topics.open_topic_id is not None, set(m.l1.seqs())
                prompt = turn(text)
                self.assertEqual(prompt[-1], text)
                self.assertGreaterEqual(m.l1.free_tokens, 40)
                self.assertFalse(set(m.l1.seqs()) & set(m.l2.seqs() if hasattr(m.l2, "seqs") else
                                                        [p.seq for p in m.l2.pages()]))
                if bare and had_topic:
                    followups += 1
                    self.assertLessEqual(set(m.l1.seqs()) - before, {m.open_seq}, "only a new open page may appear")
                m.record_reply(pad("reply", rng.randint(4, 60)))
                self.assertLessEqual(m.l1.used_tokens if hasattr(m.l1, "used_tokens") else
                                     sum(p.tokens for p in m.l1.pages()), 400)
            self.assertFalse([e for e in m.events if e.startswith("L3 ")])
        self.assertGreater(followups, 100)


if __name__ == "__main__":
    unittest.main()
