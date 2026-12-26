"""Topic picking by similarity, and EmbeddingGemma. Offline, with a word-count embedding.

    python -B -m unittest tests.test_search_decider
    PRISM_REAL_EMBEDDINGS=1 python -B -m unittest tests.test_search_decider     # also the real model
"""
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from prism import (ContextManager, EmbeddingError, FakeCardWriter, GemmaEmbedder, L1, L2, L3, Message, PageTable,
                   SearchRouter, SearchSegmenter, SessionManager, Store, Topic, TopicCard, TopicIndex, TopicTable, reset_all)
from prism import chat, embedding
from tests.test_l3 import page, words_embedder


class WordsModel:
    """Counts words, with the same methods as GemmaEmbedder. Remembers what it was asked."""

    def __init__(self):
        self.queries, self.documents = [], []

    def __call__(self, texts):
        return self.embed_documents(texts)

    def embed_documents(self, texts, titles=None):
        self.documents += list(texts)
        return words_embedder(texts)

    def embed_query(self, texts):
        self.queries += list(texts)
        return words_embedder(texts)


class Fixed:
    """The message is [1, 0]. Every text has the similarity given for it."""

    def __init__(self, **scores):
        self.scores = scores

    def embed_query(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def embed_documents(self, texts, titles=None):
        found = [next(s for key, s in self.scores.items() if key in t) for t in texts]
        return [[s, (1 - s * s) ** 0.5] for s in found]


def topic(tid, label, is_open=False):
    return Topic(tid, TopicCard(label), is_open=is_open)


def decide(scores, closed=("dinner", "trip"), text="hello", recent=None):
    seg = SearchSegmenter(TopicIndex(Fixed(**scores)))
    recent = [Message("user", "latest question")] if recent is None else recent
    d = seg.decide(topic(9, "opening"), [topic(i, name) for i, name in enumerate(closed, 1)], recent, Message("user", text))
    return (d.action, d.topic_id), seg


class SegmenterTests(unittest.TestCase):
    def test_every_threshold_on_both_sides(self):
        cases = [  # dinner, trip, latest exchange, opening -> decision
            (0.26, 0.10, 0.05, 0.05, ("return", 1)),
            (0.24, 0.10, 0.05, 0.05, ("new", None)),
            (0.30, 0.50, 0.05, 0.05, ("return", 2)),
            (0.50, 0.10, 0.60, 0.05, ("continue", None)),       # the current topic is closer
            (0.50, 0.10, 0.05, 0.60, ("continue", None)),       # also through its opening message
            (0.24, 0.10, 0.15, 0.05, ("continue", None)),
            (0.24, 0.10, 0.13, 0.05, ("new", None)),
            (0.05, 0.05, 0.05, 0.15, ("continue", None)),
        ]
        for dinner, trip, latest, opening, want in cases:
            with self.subTest(dinner=dinner, trip=trip, latest=latest, opening=opening):
                self.assertEqual(decide(dict(dinner=dinner, trip=trip, latest=latest, opening=opening))[0], want)

    def test_first_message_and_no_old_topics(self):
        self.assertEqual(SearchSegmenter(TopicIndex(Fixed())).decide(None, [], [], Message("user", "hi")).action, "new")
        self.assertEqual(decide(dict(latest=0.2, opening=0.0), closed=())[0], ("continue", None))
        self.assertEqual(decide(dict(latest=0.0, opening=0.0), closed=())[0], ("new", None))

    def test_pasted_text_stays_on_the_topic(self):
        scores = dict(dinner=0.9, trip=0.1, latest=0.0, opening=0.0)
        self.assertEqual(decide(scores, text="x" * 1001)[0], ("continue", None))
        self.assertEqual(decide(scores, text="x" * 1000)[0], ("return", 1))

    def test_scores_are_kept_for_logs(self):
        _, seg = decide(dict(dinner=0.4, trip=0.1, latest=0.2, opening=0.0))
        self.assertEqual({k: round(v, 3) for k, v in seg.last_scores.items()}, {"open": 0.2, "topic_1": 0.4, "topic_2": 0.1})

    def test_only_the_latest_exchange_counts_as_current(self):
        model = WordsModel()
        recent = [Message("user", "old tent"), Message("assistant", "old reply"), Message("user", "new boat"), Message("assistant", "yes")]
        SearchSegmenter(TopicIndex(model)).decide(topic(1, "boats"), [], recent, Message("user", "tent"))
        self.assertIn("user: new boat\nassistant: yes", model.documents)
        self.assertNotIn("tent", " ".join(model.documents))


class RouterTests(unittest.TestCase):
    def score(self, **scores):
        return SearchRouter(TopicIndex(Fixed(**scores))).score([topic(i, name) for i, name in enumerate(scores, 1)], [], Message("user", "q"))

    def test_scores_are_similarities(self):
        self.assertEqual({k: round(v, 3) for k, v in self.score(dinner=0.4, trip=0.1).items()}, {1: 0.4, 2: 0.1})
        self.assertEqual(SearchRouter(TopicIndex(Fixed())).score([], [], Message("user", "q")), {})

    def test_even_unrelated_topics_keep_their_order_above_zero(self):
        s = self.score(dinner=-0.3, trip=-0.1, bike=-0.2, boat=0.01)
        self.assertEqual(sorted(s, key=s.get, reverse=True), [4, 2, 3, 1])
        self.assertGreater(min(s.values()), 0)
        self.assertLess(max(s[1], s[2], s[3]), 0.001)


class ManagerCase(unittest.TestCase):
    def manager(self, model=None, l1=2000, store=None, **kw):
        model = model or WordsModel()
        kw.setdefault("protect_recent_pages", 0)
        kw.setdefault("card_writer", FakeCardWriter())
        index = TopicIndex(model, store and store.l3_path, store and store.topics_collection)
        m = ContextManager(l1=L1(l1), l2=L2(), topics=TopicTable(), page_table=PageTable(), segmenter=SearchSegmenter(index),
                           router=SearchRouter(index), l3=L3(embedder=model), needed_threshold=0.25, topic_index=index,
                           store=store, **kw)
        return m, model

    def talk(self, m, *texts, reply="noted"):
        for t in texts:
            m.prepare_context(t)
            m.record_reply(reply)


class ManagerTests(ManagerCase):
    """The whole path: cards, old pages, no duplicates, original order."""

    def test_topics_open_continue_and_return(self):
        m, _ = self.manager()
        self.talk(m, "mango apple dinner", "mango dinner spicy", "kerala houseboat trip")
        self.assertEqual(m.open_topic_id, 2)
        self.talk(m, "mango dinner")
        self.assertEqual(m.open_topic_id, 1)
        self.assertIn("return to topic 1", " ".join(m.events))

    def test_top_topic_and_page_search_meet_without_duplicates_in_order(self):
        m, _ = self.manager(max_page_tokens=8)
        self.talk(m, "mango dinner plan one", "mango dinner plan two", "mango dinner plan three",      # topic 1
                  "kerala houseboat trip walnut code", "guitar chords lesson")                         # topics 2 and 3
        for seq in [s for s in m.l1.seqs() if s != m.open_seq]:
            m.move(seq, m.l1, m.l2)
        out = m.prepare_context("mango dinner plan walnut code")
        self.assertEqual(m.open_topic_id, 1)
        self.assertTrue(set(m.topics.get(1).page_seqs) <= set(m.l1.seqs()), "every page of the topic is in")
        self.assertIn(m.topics.get(2).page_seqs[0], m.l1.seqs(), "the page found by search is in")
        self.assertEqual(len(m._last_needed), len(set(m._last_needed)))
        said = [x.content for x in out if x.role == "user"]
        self.assertEqual(said, sorted(set(said), key=said.index), "nothing twice")
        self.assertEqual([t for t in said if t in ("mango dinner plan one", "mango dinner plan two", "mango dinner plan three",
                                                   "kerala houseboat trip walnut code", "mango dinner plan walnut code")],
                         ["mango dinner plan one", "mango dinner plan two", "mango dinner plan three",
                          "kerala houseboat trip walnut code", "mango dinner plan walnut code"], "original order")

    def test_the_closest_topic_comes_in_below_the_limit(self):
        m, _ = self.manager(min_score=0.99)
        self.talk(m, "mango dinner with nine other little words here today", "kerala houseboat trip")
        m.move(0, m.l1, m.l2)
        m.prepare_context("kerala houseboat trip again with mango")
        self.assertLess(m.last_scores[1], 0.25)
        self.assertEqual((m.open_topic_id, m.page_table.where(0)), (2, "L1"))

    def test_l3_asks_with_the_question_prompt(self):
        model = WordsModel()
        l3 = L3(embedder=model)
        l3.add(page(0, ("user", "walnut code")))
        self.assertEqual([s for s, _ in l3.search("walnut", 0.1)], [0])
        self.assertEqual(model.queries, ["walnut"])
        self.assertNotIn("walnut", model.documents)

    def test_changing_the_model_rebuilds_a_saved_index(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with Store("a", tmp) as store:
                old = L3(embedder=words_embedder, path=store.l3_path, collection=store.l3_collection)
                pages = [page(0, ("user", "walnut code")), page(1, ("user", "guitar"))]
                self.assertEqual((old.sync(pages), old.sync(pages)), (2, 0))

                class Wider(WordsModel):
                    def embed_documents(self, texts, titles=None):
                        return [v + [0.0] * 7 for v in words_embedder(texts)]

                    def embed_query(self, texts):
                        return self.embed_documents(texts)

                new = L3(embedder=Wider(), path=store.l3_path, collection=store.l3_collection)
                self.assertEqual((new.sync(pages), new.sync(pages)), (2, 0))
                self.assertEqual([s for s, _ in new.search("walnut", 0.1)], [0])


class TopicIndexTests(unittest.TestCase):
    def setUp(self):
        self.model = WordsModel()
        self.index = TopicIndex(self.model)

    def test_any_change_to_a_card_embeds_it_again(self):
        t = Topic(4, TopicCard("Dinner", "A plan", ["for four"], ["Meera"]))
        self.assertEqual((self.index.update([t]), self.index.update([t])), (1, 0))
        changes = [("label", "Supper"), ("description", "A nut free plan"), ("key_facts", ["for four", "no walnut"]), ("entities", ["Meera", "Ravi"])]
        for field, value in changes:
            with self.subTest(field=field):
                setattr(t.card, field, value)
                self.assertEqual((self.index.update([t]), self.index.update([t])), (1, 0))
        t.card.covered_through = 9
        self.assertEqual(self.index.update([t]), 0, "the page counter is not part of the text")
        self.assertEqual(len(self.index), 1, "replaced, not added")
        self.assertIn("no walnut", self.model.documents[-1])
        self.assertIn("Ravi", self.model.documents[-1])

    def test_the_search_never_uses_an_outdated_card(self):
        t = Topic(1, TopicCard("Dinner"))
        self.index.update([t])
        self.assertLess(self.index.search("walnut", [t])[1], 0.1)
        t.card.key_facts = ["walnut"]                  # changed, and nobody told the index
        self.assertGreater(self.index.search("walnut", [t])[1], 0.5)

    def test_only_changed_topics_are_embedded(self):
        topics = [Topic(i, TopicCard(f"subject{i}")) for i in range(1, 6)]
        self.index.update(topics)
        done = len(self.model.documents)
        topics[2].card.key_facts = ["new fact"]
        self.assertEqual(self.index.update(topics), 1)
        self.assertEqual(len(self.model.documents), done + 1)
        scores = self.index.search("subject2", topics)
        self.assertEqual(max(scores, key=scores.get), 2)

    def test_sync_drops_topics_that_are_gone(self):
        a, b = Topic(1, TopicCard("dinner")), Topic(2, TopicCard("trip"))
        self.index.update([a, b])
        self.assertEqual((self.index.sync([b]), len(self.index)), (0, 1))
        self.assertEqual(self.index._collection.count(), 1)

    def test_a_failed_save_keeps_the_search_working(self):
        t = Topic(1, TopicCard("walnut"))
        with patch.object(self.index._collection.__class__, "upsert", side_effect=OSError("disk full")), self.assertLogs(level="WARNING"):
            self.assertGreater(self.index.search("walnut", [t])[1], 0.5)


class SavedTopicIndexTests(ManagerCase):
    """The index follows the conversation: summaries, restarts, reset and delete."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def open(self, cid="a", model=None, **kw):
        store = Store(cid, self.dir)
        self.addCleanup(store.close)
        return self.manager(model, store=store, **kw)

    def stored(self, cid="a"):
        with Store(cid, self.dir) as s:
            return len(TopicIndex(WordsModel(), s.l3_path, s.topics_collection))

    def test_a_new_summary_is_embedded_and_found(self):
        m, model = self.open()
        self.talk(m, "mango dinner", "kerala houseboat trip", "mango dinner")
        old = m.topic_index._known[1]
        self.talk(m, "mango dinner walnut", "guitar chords")       # topic 1 closes again with a new fact
        self.assertNotEqual(m.topic_index._known[1][0], old[0])
        self.assertGreater(m.topic_index.search("walnut", [m.topics.get(1)])[1], 0.1)
        self.assertEqual(sum("walnut" in d and "Key facts" in d for d in model.documents), 1, "embedded once, when it was written")
        self.assertIn("embedded 1 topic card", m.drain_events())

    def test_a_restart_embeds_nothing_again(self):
        m, _ = self.open()
        self.talk(m, "mango dinner", "kerala houseboat trip", "guitar chords")
        before = m.topic_index.search("mango", m.topics.closed_topics())
        m.close()
        again, model = self.open()
        self.assertEqual([d for d in model.documents if "Key facts" in d], [])
        after = again.topic_index.search("mango", again.topics.closed_topics())
        self.assertEqual([d for d in model.documents if "Key facts" in d], [])
        self.assertEqual({k: round(v, 5) for k, v in before.items()}, {k: round(v, 5) for k, v in after.items()})

    def test_a_card_that_changed_while_closed_is_embedded_on_restart(self):
        m, _ = self.open()
        self.talk(m, "mango dinner", "kerala houseboat trip", "guitar chords")
        m.topics.get(1).card.key_facts.append("walnut")
        m._save()                                      # as if the program stopped before embedding it
        m.close()
        again, model = self.open()
        self.assertEqual(sum("walnut" in d for d in model.documents if "Key facts" in d), 1)
        self.assertEqual(sum("Key facts" in d for d in model.documents), 1, "and only that one")

    def test_another_model_rebuilds_the_index(self):
        m, _ = self.open()
        self.talk(m, "mango dinner", "kerala houseboat trip")
        m.close()

        class Wider(WordsModel):
            def embed_documents(self, texts, titles=None):
                return [v + [0.0] * 7 for v in super().embed_documents(texts)]

            def embed_query(self, texts):
                return [v + [0.0] * 7 for v in words_embedder(texts)]
        again, model = self.open(model=Wider())
        self.assertEqual(sum("Key facts" in d for d in model.documents), 1)
        self.assertGreater(again.topic_index.search("mango", again.topics.closed_topics())[1], 0.2)

    def test_reset_and_delete_leave_nothing(self):
        m, _ = self.open()
        self.talk(m, "mango dinner", "kerala houseboat trip")
        m.reset()
        self.assertEqual((len(m.topic_index), m.topic_index._collection.count()), (0, 0), "memory and disk")
        self.talk(m, "guitar chords", "football scores")
        self.assertEqual(set(m.topic_index._known), {1})
        m.close()
        self.assertEqual(self.stored(), 1)
        reset_all(self.dir)
        self.assertEqual(self.stored(), 0)

        m, _ = self.open("b")
        self.talk(m, "mango dinner", "kerala houseboat trip")
        m.close()
        self.assertEqual(self.stored("b"), 1)
        SessionManager(None, self.dir).delete("b")
        self.assertEqual(self.stored("b"), 0)

    def test_a_broken_index_never_fails_the_turn(self):
        m, _ = self.open()
        self.talk(m, "mango dinner")
        real, fail = m.topic_index.update, [RuntimeError("broken")]

        def update(topics):                            # fails once, when the card is written
            if fail:
                raise fail.pop()
            return real(topics)
        with patch.object(m.topic_index, "update", update):
            m.prepare_context("kerala houseboat trip")
        self.assertIn("topic cards could not be embedded: broken", m.drain_events())
        self.assertIn(1, m.topic_index._known, "embedded when it was needed")


class EmbedderTests(unittest.TestCase):
    def embedder(self):
        e, self.batches = GemmaEmbedder(), []

        def run(prompts):
            self.batches.append(list(prompts))
            return np.array([[len(p), 1.0] for p in prompts])
        e._run = run
        return e

    def test_prompts_order_and_memory(self):
        e = self.embedder()
        texts = ["a much longer text", "short", "a much longer text", "medium one"]
        self.assertEqual([v[0] for v in e(texts)], [len(f"title: none | text: {t}") for t in texts])
        self.assertEqual(self.batches, [[f"title: none | text: {t}" for t in ("short", "medium one", "a much longer text")]])
        e.embed_query(["short"])
        self.assertEqual(self.batches[-1], ["task: search result | query: short"])
        e.embed_documents(["short"], ["Dinner"])
        self.assertEqual(self.batches[-1], ["title: Dinner | text: short"])
        done = len(self.batches)
        e(["short"]), e.embed_query(["short"])
        self.assertEqual(len(self.batches), done, "known texts are not calculated again")
        self.assertEqual(e([]), [])

    def test_batches_and_forgetting(self):
        e = self.embedder()
        with patch.object(embedding, "REMEMBER", 20):
            texts = [f"text {i:03}" for i in range(50)]
            self.assertEqual(len(e(texts)), 50)
            self.assertEqual([len(b) for b in self.batches], [16, 16, 16, 2])
            self.assertEqual(len(e._known), 20)
            e(texts[-1:])
            self.assertEqual(len(self.batches), 4, "the newest are kept")
            e(texts[:1])
            self.assertEqual(len(self.batches), 5, "the oldest are forgotten")

    def test_a_missing_model_says_what_to_do(self):
        with patch("huggingface_hub.hf_hub_download", side_effect=OSError("not cached")) as hub:
            with self.assertRaisesRegex(EmbeddingError, "python -m prism.embedding"):
                GemmaEmbedder().embed_query(["x"])
            self.assertTrue(hub.call_args.kwargs["local_files_only"], "never downloads by itself")
            with self.assertRaisesRegex(SystemExit, "--keywords"):
                chat.deciders("gemma")

    def test_chat_limits_belong_to_the_model(self):
        with patch.object(chat, "GemmaEmbedder", WordsModel):
            model, parts, limits = chat.deciders("gemma")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, Store("a", tmp) as store:
            made = parts(store)
        seg = made["segmenter"]
        self.assertIs(made["topic_index"].embedder, model)
        self.assertTrue(seg.index is made["router"].index is made["topic_index"], "one index for the whole chat")
        self.assertEqual((seg.return_threshold, seg.stay_threshold, limits["needed_threshold"]), (0.25, 0.14, 0.25))
        self.assertIsNone(chat.deciders("keywords")[0])

    @unittest.skipUnless(os.environ.get("PRISM_REAL_EMBEDDINGS"), "set PRISM_REAL_EMBEDDINGS=1 to load EmbeddingGemma")
    def test_real_model(self):
        e = GemmaEmbedder()
        cards = ["Nut free dinner plan | Key facts: allergic to nuts; likes mangoes", "Kerala trip | Key facts: houseboat in Alleppey"]
        q = np.array(e.embed_query(["What can I cook tonight?", "Where do we sleep on the boat?"]))
        s = q @ np.array(e.embed_documents(cards)).T
        self.assertEqual(s.argmax(axis=1).tolist(), [0, 1])
        self.assertEqual(q.shape, (2, 768))
        alone, together = e.embed_query(["hi"])[0], GemmaEmbedder().embed_query(["hi", "a far longer question about many things"])[0]
        self.assertGreater(float(alone @ together), 0.99, "padding barely changes a vector")


if __name__ == "__main__":
    unittest.main()
