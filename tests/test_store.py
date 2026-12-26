"""SQLite saving, crash recovery and reset. Offline.

    python -B -m unittest tests.test_store
"""
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from prism import (ContextManager, FakeCardWriter, L1, L2, L3, Message, PageTable, SegmentDecision, Store,
                   StoreError, TopicTable, conversations, reset_all)
from tests.fulltest import ScriptedRouter, ScriptedSegmenter
from tests.test_l3 import words_embedder

ROOT = Path(__file__).resolve().parents[1]

# Runs until it is killed. Prints a line only after the message was accepted.
CHILD = """
import sys, time
from prism import *
class Seg:
    n = 0
    def decide(self, open_topic, closed, recent, msg):
        self.n += 1
        if open_topic is None or self.n % 4 == 0: return SegmentDecision("new")
        if closed and self.n % 7 == 0: return SegmentDecision("return", closed[0].id)
        return SegmentDecision("continue")
class SlowCards(FakeCardWriter):
    def write(self, old, pages):
        time.sleep(0.01)
        return super().write(old, pages)
m = ContextManager(l1=L1(200), l2=L2(), topics=TopicTable(), page_table=PageTable(), segmenter=Seg(),
                   router=KeywordRouter(), card_writer=SlowCards(), max_page_tokens=30, store=Store("chat", sys.argv[1]))
for i in range(100000):
    m.prepare_context(f"question {i} " + "x" * 40); print(f"question {i} ", flush=True)
    m.record_reply(f"answer {i} " + "y" * 40); print(f"answer {i} ", flush=True)
"""


class StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)     # Chroma keeps files open on Windows
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.stores = []
        self.addCleanup(lambda: [s.close() for s in self.stores])

    def store(self, cid="chat"):
        self.stores.append(Store(cid, self.dir))
        return self.stores[-1]

    def crash(self):
        """Drop every open file without saving anything else, as when the program dies."""
        for s in self.stores:
            s.close()

    def manager(self, decisions=None, cid="chat", writer=None, l3=None, max_tokens=500, scores=None, **kw):
        seg, rt = ScriptedSegmenter(decisions), ScriptedRouter(scores)
        m = ContextManager(l1=L1(max_tokens), l2=L2(), topics=TopicTable(), page_table=PageTable(), segmenter=seg,
                           router=rt, card_writer=writer or FakeCardWriter(), l3=l3, store=self.store(cid), **kw)
        m.turn = 0
        return m

    def say(self, m, user, reply=None):
        m.turn += 1
        m.segmenter.turn = m.router.turn = m.turn
        prompt = m.prepare_context(user)
        if reply is not None:
            m.record_reply(reply)
        return [x.content for x in prompt]

    def disk_l3(self, cid="chat", embedder=words_embedder):
        return L3(embedder=embedder, path=str(self.dir / "l3_chroma"), collection=f"l3-{cid}")


def pages_of(m):
    return {p.seq: (p.topic_id, p.is_open, [(x.role, x.content) for x in p.data])
            for p in m.l1.pages() + m.l2.pages()}


def topics_of(m):
    return {t.id: (t.card, t.page_seqs, t.is_open) for t in m.topics.all()}


def text_of(m):
    return [c for _, (_, _, data) in sorted(pages_of(m).items()) for _, c in data]


class RestoreTests(StoreCase):
    def test_everything_comes_back(self):
        m = self.manager({1: "new", 3: "new", 4: ("return", 1)})
        self.say(m, "alpha one", "beta one")
        self.say(m, "alpha two", "beta two")
        self.say(m, "gamma", "delta")
        self.say(m, "alpha three")                       # killed before the reply
        self.crash()
        again = self.manager()
        self.assertEqual((pages_of(again), topics_of(again)), (pages_of(m), topics_of(m)))
        self.assertEqual((again.open_seq, again.open_topic_id, again.topics.next_id, again._next_seq),
                         (m.open_seq, 1, 3, m._next_seq))
        self.assertEqual(list(again._tail), list(m._tail))
        self.assertEqual(again._last_real_message, "alpha three")
        again.record_reply("beta three")
        self.assertEqual(self.say(again, "next")[-3:], ["alpha three", "beta three", "next"])

    def test_text_is_saved_exactly(self):
        odd = "quotes ' \" ; DROP TABLE pages; \n tab\t emoji 😀 தமிழ் \\ null-ish \x00 end"
        m = self.manager({1: "new"})
        self.say(m, odd, odd)
        self.crash()
        self.assertEqual(text_of(self.manager()), [odd, odd])

    def test_newest_pages_go_to_l1_and_the_rest_to_l2(self):
        m = self.manager({i: "new" for i in range(1, 8)}, max_tokens=400)
        for _ in range(7):
            self.say(m, "x" * 400)                       # 100 tokens each
        self.crash()
        again = self.manager(max_tokens=400)
        self.assertEqual((again.l1.seqs(), [p.seq for p in again.l2.pages()]), ([4, 5, 6], [0, 1, 2, 3]))
        self.assertEqual((again.page_table.pages_in("L1"), again.page_table.pages_in("L2")), ([4, 5, 6], [0, 1, 2, 3]))

    def test_smaller_l1_than_last_time(self):
        m = self.manager({1: "new"})
        self.say(m, "x" * 800, "y" * 400)
        self.crash()
        again = self.manager(max_tokens=200)
        self.assertEqual((again.open_topic_id, again.open_seq, again.page_table.where(0)), (1, 1, "L2"))
        self.say(again, "still works", "yes")
        self.assertEqual(len(text_of(again)), 4)

    def test_card_that_was_never_written_is_written_on_restart(self):
        class Broken:
            def write(self, old, pages):
                raise RuntimeError("no network")
        m = self.manager({1: "new", 2: "new"}, writer=Broken())
        self.say(m, "alpha", "beta")
        with self.assertRaises(RuntimeError):
            self.say(m, "gamma")
        self.crash()
        still = self.manager(writer=Broken())
        self.assertTrue(any("still outdated" in e for e in still.events))
        self.assertEqual(text_of(still), ["alpha", "beta"])
        self.crash()
        self.assertEqual(self.manager().topics.get(1).card.covered_through, 0)
        self.crash()
        calls = []

        class Counting(FakeCardWriter):
            def write(self, old, pages):
                calls.append(1)
                return super().write(old, pages)
        self.manager(writer=Counting())
        self.assertEqual(calls, [], "a card that is up to date is not written again")

    def test_random_conversations_with_restarts(self):
        restarts = 0
        for seed in range(4):
            rng, said = random.Random(seed), []

            class Seg:
                def decide(self, open_topic, closed, recent, msg):
                    r = rng.random()
                    if open_topic is None or r > 0.8:
                        return SegmentDecision("new")
                    if closed and r > 0.6:
                        return SegmentDecision("return", rng.choice(closed).id)
                    return SegmentDecision("continue")
            opts = dict(cid=f"seed{seed}", max_tokens=160, max_page_tokens=40, protect_recent_pages=1)
            m = self.manager(**opts)
            m.segmenter = Seg()
            for i in range(60):
                self.say(m, f"user {i} " + "x" * rng.randint(0, 80))
                said.append(f"user {i} ")
                if rng.random() < 0.8:
                    m.record_reply(f"reply {i} " + "y" * rng.randint(0, 80))
                    said.append(f"reply {i} ")
                if rng.random() < 0.2:
                    self.crash()
                    old, m = m, self.manager(**opts)
                    m.segmenter, restarts = Seg(), restarts + 1
                    self.assertEqual((pages_of(m), topics_of(m)), (pages_of(old), topics_of(old)))
                    self.assertEqual(sorted(m.page_table.pages_in("L1") + m.page_table.pages_in("L2")), sorted(pages_of(m)))
                    self.assertLessEqual(m.l1.used_tokens, 160)
            got = text_of(m)
            self.assertEqual([g[:len(s)] for g, s in zip(got, said)], said)
            self.assertEqual(len(got), len(said))
        self.assertGreater(restarts, 20)

    def test_killed_program_loses_no_accepted_message(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        running = [(self.dir / f"kill{i}", subprocess.Popen(
            [sys.executable, "-c", CHILD, str(self.dir / f"kill{i}")], env=env, stdout=subprocess.PIPE, text=True))
            for i in range(3)]
        for i, (folder, child) in enumerate(running):
            accepted = [child.stdout.readline().rstrip("\n") for _ in range(25 + 14 * i)]
            time.sleep(0.013 * i)
            child.kill()                                 # no chance to clean up
            accepted += [line for line in child.stdout.read().split("\n") if line.endswith(" ")]
            child.stdout.close()
            child.wait()
            self.assertTrue(all(accepted), "the child stopped early")
            with Store("chat", folder) as store:
                pages, topics, meta = store.load()
            saved = [m.content for p in pages for m in p.data]
            self.assertEqual([s[:len(a)] for s, a in zip(saved, accepted)], accepted)
            self.assertIn(len(saved) - len(accepted), (0, 1), "at most the message being accepted when it died")
            self.assertEqual(sorted(s for t in topics for s in t.page_seqs), [p.seq for p in pages])
            self.assertEqual(meta["next_seq"], len(pages))


class SaveTests(StoreCase):
    def test_a_failed_save_changes_nothing_and_is_retried(self):
        m = self.manager({1: "new", 2: "new"})           # page 0 closes while saving fails
        self.say(m, "alpha", "beta")
        real = m.store._db

        class FailsOnTopics:
            def __getattr__(self, name):
                return getattr(real, name)

            def executemany(self, sql, rows):
                if "topics" in sql:
                    raise sqlite3.OperationalError("disk full")
                return real.executemany(sql, rows)
        m.store._db = FailsOnTopics()
        with self.assertLogs("prism.context_manager", "WARNING"):
            self.assertEqual(self.say(m, "gamma")[-1], "gamma", "the chat goes on")
        self.assertIn("disk full", m.save_error)
        m.store._db = real
        self.assertEqual([x.content for x in m.store.load()[0][0].data], ["alpha", "beta"], "no half-written save")
        m.record_reply("delta")
        self.assertIsNone(m.save_error)
        self.crash()
        again = self.manager()
        self.assertEqual(text_of(again), ["alpha", "beta", "gamma", "delta"])
        self.assertEqual((pages_of(again), topics_of(again)), (pages_of(m), topics_of(m)))

    def test_sqlite_is_written_before_l3(self):
        m = self.manager({1: "new", 3: "new"}, l3=L3(embedder=words_embedder), max_page_tokens=5)
        closed_on_disk = []
        m.l3.add = lambda page: closed_on_disk.append(
            (page.seq, [p.is_open for p in m.store.load()[0] if p.seq == page.seq]))
        self.say(m, "alpha " * 5, "beta")
        self.say(m, "gamma")                             # page split
        self.say(m, "delta")                             # topic closed
        self.assertEqual(closed_on_disk, [(0, [False]), (1, [False])])

    def test_conversations_do_not_mix(self):
        a, b = self.manager({1: "new"}, cid="a"), self.manager({1: "new"}, cid="b")
        self.say(a, "from a")
        self.say(b, "from b")
        self.crash()
        self.assertEqual((text_of(self.manager(cid="a")), text_of(self.manager(cid="b"))), (["from a"], ["from b"]))
        self.assertEqual(conversations(self.dir), ["a", "b"])

    def test_bad_ids_and_second_program(self):
        for bad in ("", "../x", "a/b", "A", "a b", "-a", "a.", "x" * 51):
            with self.assertRaises(ValueError, msg=bad):
                Store(bad, self.dir)
        self.store()
        with self.assertRaisesRegex(StoreError, "open in another program"):
            Store("chat", self.dir)

    def test_damaged_and_newer_files_are_refused_and_left_alone(self):
        (self.dir / "chat-bad.db").write_bytes(b"this is not a database" * 100)
        with self.assertRaises(StoreError):
            Store("bad", self.dir)
        self.assertTrue((self.dir / "chat-bad.db").read_bytes().startswith(b"this is not"))
        db = sqlite3.connect(self.dir / "chat-new.db")
        db.execute("PRAGMA user_version = 99")
        db.close()
        with self.assertRaisesRegex(StoreError, "different version"):
            Store("new", self.dir)


class L3SyncTests(StoreCase):
    def test_restart_embeds_only_missing_pages(self):
        m = self.manager({1: "new", 2: "new", 3: "new"}, l3=self.disk_l3())
        for text in ("violin strings", "drum kit", "flute"):
            self.say(m, text)
        m.l3._collection.delete(where={"seq": 1})        # as if it died before indexing page 1
        self.crash()
        seen = []

        def counting(texts):
            seen.extend(texts)
            return words_embedder(texts)
        counting.__name__ = "words_embedder"
        again = self.manager(l3=self.disk_l3(embedder=counting))
        self.assertEqual(seen, ["user: drum kit"])
        self.assertEqual([s for s, _ in again.l3.search("violin strings", 0.5)], [0])
        self.assertFalse(again.l3.has(2), "the open page is not indexed")

    def test_entries_that_do_not_match_sqlite_are_rebuilt(self):
        m = self.manager({1: "new", 2: "new"}, l3=self.disk_l3())
        self.say(m, "secret old text")
        self.say(m, "other")
        m.store.clear()                                  # died halfway through a reset
        self.crash()
        m = self.manager({1: "new", 2: "new"}, l3=self.disk_l3())
        self.assertEqual(m.l3._collection.count(), 0)
        # and if the old entries had survived next to a new page with the same number:
        self.say(m, "brand new text")
        self.say(m, "other")
        m.l3._collection.update(ids=["0-0"], metadatas=[{"seq": 0, "topic_id": 1, "print": "stale"}])
        self.crash()
        again = self.manager(l3=self.disk_l3())
        self.assertEqual(again.l3._collection.get()["documents"], ["user: brand new text"])


class ResetTests(StoreCase):
    def filled(self, cid="chat"):
        m = self.manager({1: "new", 2: "new"}, cid=cid, l3=self.disk_l3(cid), min_score=0.05)
        self.say(m, "violin secret", "strings")
        self.say(m, "drum", "kit")
        return m

    def assert_fresh(self, m):
        self.assertEqual((pages_of(m), topics_of(m), m.open_seq, m._next_seq, m.topics.next_id), ({}, {}, None, 0, 1))
        self.assertEqual((list(m._tail), m._last_needed, m._last_scores, m._last_real_message), ([], [], {}, None))
        self.assertEqual(m.page_table.pages_in("L1") + m.page_table.pages_in("L2"), [])
        self.assertEqual(m.l3._collection.count(), 0)

    def test_reset_starts_fresh_and_stays_empty_after_restart(self):
        m = self.filled()
        backup = m.reset()
        self.assert_fresh(m)
        self.crash()
        m = self.manager({1: "new", 2: "new"}, l3=self.disk_l3(), min_score=0.05)
        self.assert_fresh(m)
        self.assertEqual(self.say(m, "violin secret"), ["violin secret"])
        self.assertEqual((m.open_topic_id, m.open_seq), (1, 0))
        self.assertEqual(m._last_hits, set())
        db = sqlite3.connect(backup)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM pages").fetchone(), (2,))

    def test_new_messages_after_a_reset_are_saved(self):
        """The new pages have the same numbers and lengths as the old ones."""
        m = self.filled()
        m.reset()
        m.turn = 0
        self.say(m, "new one", "reply one")
        self.say(m, "new two", "reply two")
        self.crash()
        self.assertEqual(text_of(self.manager()), ["new one", "reply one", "new two", "reply two"])

    def test_one_message_after_resetting_one_message_is_saved(self):
        m = self.manager({1: "new"})
        self.say(m, "old")
        m.reset()
        m.turn = 0
        self.say(m, "new")
        self.crash()
        self.assertEqual(text_of(self.manager()), ["new"])

    def test_a_backup_can_be_put_back(self):
        m = self.filled()
        before = pages_of(m), topics_of(m)
        backup = m.reset()
        self.crash()
        (self.dir / "chat-chat.db").write_bytes(backup.read_bytes())
        again = self.manager(l3=self.disk_l3())
        self.assertEqual((pages_of(again), topics_of(again)), before)
        self.assertTrue(again.l3.has(0))

    def test_cleared_text_is_gone_from_the_file(self):
        m = self.filled()
        self.assertIsNone(m.reset(backup=False))
        self.crash()
        for name in ("chat-chat.db", "l3_chroma/chroma.sqlite3"):
            self.assertNotIn(b"violin secret", (self.dir / name).read_bytes(), name)
        self.assertFalse((self.dir / "backups").exists())

    def test_nothing_is_cleared_if_the_backup_fails(self):
        m = self.filled()
        before = pages_of(m)
        (self.dir / "backups").write_text("a file where the folder should be")
        with self.assertRaises(OSError):
            m.reset()
        self.assertEqual(pages_of(m), before)
        self.assertEqual(len(m.store.load()[0]), 2)
        self.assertTrue(m.l3.has(0))

    def test_reset_when_l3_fails_does_not_bring_old_pages_back(self):
        m = self.filled()
        m.l3.clear = lambda: 1 / 0
        m.reset()
        self.assertIsNone(m.l3)
        self.say(m, "brand new")
        self.say(m, "topic two")
        self.crash()
        again = self.manager(l3=self.disk_l3())
        self.assertEqual(text_of(again), ["brand new", "topic two"])
        self.assertFalse(any("violin" in d for d in again.l3._collection.get()["documents"]))

    def test_reset_without_a_store(self):
        m = self.filled()
        m.store = None
        self.assertIsNone(m.reset())
        self.assert_fresh(m)
        with self.assertRaises(RuntimeError):
            m.reset_all()

    def test_reset_leaves_other_conversations_and_l4_alone(self):
        l4 = self.dir / "l4_chroma"
        l4.mkdir()
        (l4 / "file.bin").write_text("document")
        a, b = self.filled("a"), self.filled("b")
        a.reset()
        self.assertEqual(len(pages_of(b)), 2)
        self.assertTrue(b.l3.has(0))
        b.store.close()
        backups = a.reset_all()
        self.assertEqual(len(backups), 1, "a was already empty")
        self.crash()
        self.assertNotIn(b"violin secret", (self.dir / "l3_chroma/chroma.sqlite3").read_bytes())
        self.assert_fresh(self.manager(cid="b", l3=self.disk_l3("b")))
        self.assertEqual((l4 / "file.bin").read_text(), "document")

    def test_reset_all_clears_nothing_if_one_is_in_use(self):
        a = self.filled("a")
        a.store.close()
        self.filled("b")                                 # still open
        with self.assertRaises(StoreError):
            reset_all(self.dir)
        with Store("a", self.dir) as store:
            self.assertEqual(len(store.load()[0]), 2)


if __name__ == "__main__":
    unittest.main()
