"""Several separate chats, and the terminal chat. Offline.

    python -B -m unittest tests.test_sessions
"""
import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prism import (ContextManager, FakeCardWriter, KeywordRouter, KeywordSegmenter, L1, L2, PageTable,
                   SessionManager, Store, StoreError, TopicTable)
from prism.chat import Chat, GeminiReply, offline_reply
from tests.test_l3 import words_embedder
from tests.test_store import pages_of, text_of, topics_of


def build(store, l3):
    return ContextManager(l1=L1(300), l2=L2(), topics=TopicTable(), page_table=PageTable(), segmenter=KeywordSegmenter(),
                          router=KeywordRouter(), card_writer=FakeCardWriter(), l3=l3, store=store,
                          min_score=0.2, enable_pastes=True)


class SessionCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.s = self.sessions()

    def sessions(self, **kw):
        s = SessionManager(kw.pop("build", build), self.dir, embedder=kw.pop("embedder", words_embedder), **kw)
        self.addCleanup(s.close)
        return s

    def chat(self, *messages, title=None):
        m = self.s.create(title)
        for text in messages:
            m.prepare_context(text)
            m.record_reply(f"re: {text}")
        return self.s.current_id


class SessionTests(SessionCase):
    def test_switching_loads_each_chat_from_its_file(self):
        a = self.chat("mango apple orange", "debug login token auth", "kerala houseboat trip")
        first = self.s.current
        before = pages_of(first), topics_of(first), first.open_seq
        b = self.chat("violin strings")
        self.assertEqual(text_of(self.s.current), ["violin strings", "re: violin strings"])
        m = self.s.open(a)
        self.assertIsNot(m, first)
        self.assertEqual((pages_of(m), topics_of(m), m.open_seq), before)
        self.assertEqual(text_of(self.s.open(b)), ["violin strings", "re: violin strings"])
        self.assertIs(self.s.open(b), self.s.current, "opening the current chat changes nothing")

    def test_search_never_crosses_chats(self):
        a = self.chat("the locker code is walnut", "kerala houseboat trip")
        self.chat("guitar chords", "football scores")
        prompt = [m.content for m in self.s.current.prepare_context("locker code walnut")]
        self.assertEqual(prompt[-1], "locker code walnut")
        self.assertFalse(any("the locker code is" in t for t in prompt))
        self.assertEqual(self.s.current._last_hits, set())
        self.s.open(a).prepare_context("locker code walnut")
        self.assertTrue(self.s.current.l3.search("locker code walnut", 0.2))

    def test_switching_back_embeds_nothing_again(self):
        embedded = []

        def counting(texts):
            embedded.extend(texts)
            return words_embedder(texts)
        self.s = self.sessions(embedder=counting)
        a = self.chat("mango apple orange", "debug login token auth")
        self.chat("violin strings", "football scores")
        embedded.clear()
        self.assertTrue(self.s.open(a).l3.has(0))
        self.assertEqual(embedded, [])

    def test_late_reply_cannot_reach_a_closed_chat(self):
        a = self.chat("mango")
        old = self.s.current
        old.prepare_context("apple")
        self.chat("violin")
        with self.assertRaisesRegex(RuntimeError, "closed"):
            old.record_reply("too late")
        with self.assertRaisesRegex(RuntimeError, "closed"):
            old.prepare_context("too late")
        self.assertEqual(text_of(self.s.open(a)), ["mango", "re: mango", "apple"])

    def test_list_titles_and_order(self):
        a, b = self.chat("  first\n message " + "long " * 30), self.chat("second", title="My  name")
        c = self.chat()
        for cid, when in ((a, 3000), (b, 1000), (c, 2000)):
            os.utime(self.dir / f"chat-{cid}.db", (when, when))
        got = self.s.list()
        self.assertEqual([x.id for x in got], [a, c, b], "most recently used first")
        self.assertEqual([x.title for x in got][1:], ["New chat", "My name"])
        self.assertTrue(got[0].title.startswith("first message long") and got[0].title.endswith("..."))
        self.assertEqual(len(got[0].title), 50)
        self.assertEqual([x.is_current for x in got], [False, True, False])
        self.s.open(b)
        self.s.open(a)
        self.assertEqual([x.id for x in self.s.list()], [a, c, b], "looking at a chat is not using it")
        self.s.open(b).prepare_context("again")
        self.assertEqual(self.s.list()[0].id, b)

    def test_title_of_a_chat_disappears_with_its_text(self):
        a = self.chat("private words")
        self.assertEqual(self.s.list()[0].title, "private words")
        self.s.current.reset(backup=False)
        self.assertEqual(self.s.list()[0].title, "New chat")
        self.s.rename(a, "Kept name")
        self.s.current.reset()
        self.assertEqual(self.s.list()[0].title, "Kept name")
        with self.assertRaises(ValueError):
            self.s.rename(a, "  ")

    def test_delete(self):
        a, b = self.chat("violin secret", "drum kit loud", title="hidden name"), self.chat("other words")
        backup = self.s.delete(a)
        self.assertTrue(backup.exists())
        self.assertEqual([x.id for x in self.s.list()], [b])
        self.assertEqual(self.s.current_id, b, "deleting another chat keeps this one open")
        self.assertEqual(len(text_of(self.s.current)), 2)
        self.assertNotIn(b"violin secret", (self.dir / "l3_chroma/chroma.sqlite3").read_bytes())
        self.assertNotIn(b"hidden name", (self.dir / "titles.db").read_bytes())
        self.assertIsNone(self.s.delete(b, backup=False))
        self.assertEqual((self.s.current, self.s.current_id, self.s.list()), (None, None, []))
        for call in (self.s.open, self.s.delete, lambda c: self.s.rename(c, "x")):
            with self.assertRaises(KeyError):
                call(a)

    def test_delete_surfaces_library_detach_failure_before_unlink(self):
        cid = self.chat("detach before delete")
        class FailingFiles:
            def detach_all_for_chat(self, chat_id):
                raise sqlite3.OperationalError("library locked")
        self.s.files = FailingFiles()
        db_path = self.dir / f"chat-{cid}.db"
        with self.assertRaises(OSError):
            self.s.delete(cid)
        self.assertTrue(db_path.exists())

    def test_delete_stops_if_the_backup_fails(self):
        a = self.chat("mango")
        (self.dir / "backups").write_text("a file where the folder should be")
        with self.assertRaises(OSError):
            self.s.delete(a)
        self.assertEqual(text_of(self.s.open(a)), ["mango", "re: mango"])

    def test_failed_switch_keeps_the_current_chat(self):
        a, b = self.chat("mango"), self.chat("violin")
        with Store(a, self.dir):                         # open in another program
            with self.assertRaises(StoreError):
                self.s.open(a)
            self.assertIn("in use", next(x.title for x in self.s.list() if x.id == a))
        self.assertEqual(self.s.current_id, b)
        self.s.current.prepare_context("still works")
        self.assertIsNone(self.s.current.save_error)
        self.s._build = lambda **kw: 1 / 0
        with self.assertRaises(ZeroDivisionError):
            self.s.open(a)
        self.s._build = build
        self.assertEqual(text_of(self.s.open(a)), ["mango", "re: mango"], "the failed try let go of the file")

    def test_embedding_model_is_shared_and_l3_is_optional(self):
        made = []

        class Model:
            def __init__(self):
                made.append(1)

            def __call__(self, texts):
                return words_embedder(texts)
        with patch("chromadb.utils.embedding_functions.DefaultEmbeddingFunction", Model):
            self.s = self.sessions(embedder=None)
            self.chat("mango")
            self.chat("violin")
        self.assertEqual(len(made), 1)
        self.s.close()
        self.s = self.sessions(use_l3=False)
        self.chat("mango")
        self.assertIsNone(self.s.current.l3)


class TerminalChatTests(SessionCase):
    def run_chat(self, *lines, reply=None):
        out = io.StringIO()
        chat = Chat(self.s, reply or (lambda messages: f"answer {len(messages)}"))
        with patch("builtins.input", side_effect=[*lines, EOFError()]), contextlib.redirect_stdout(out):
            chat.run()
        return out.getvalue()

    def test_two_chats_and_back(self):
        out = self.run_chat("mango apple", "/new Trip", "kerala houseboat", "/chats", "/open 2", "mango juice", "/quit")
        self.assertIn("1. Trip", out)
        self.assertIn("2. mango apple", out)
        self.assertIn("2 messages loaded.", out)
        chats = {x.title: x.id for x in self.s.list()}
        self.assertEqual(text_of(self.s.open(chats["mango apple"])), ["mango apple", "answer 1", "mango juice", "answer 3"])
        self.assertEqual(text_of(self.s.open(chats["Trip"])), ["kerala houseboat", "answer 1"])

    def test_continues_the_last_chat(self):
        self.run_chat("mango apple")
        self.assertIn("user: mango apple", self.run_chat())
        self.assertEqual(len(self.s.list()), 1)

    def test_reset_and_delete_ask_first(self):
        self.run_chat("mango", "/reset", "no", "/delete", "no")
        self.assertEqual(self.s.list()[0].title, "mango")
        self.run_chat("/reset", "yes")
        self.assertEqual([x.title for x in self.s.list()], ["New chat"])
        self.run_chat("violin", "/new", "drum", "/delete", "yes", "violin again")
        self.assertEqual([x.title for x in self.s.list()], ["violin"])

    def test_problems_do_not_end_the_chat(self):
        def broken(messages):
            raise RuntimeError("no network")
        out = self.run_chat("/open 9", "/open x", "/nonsense", "x" * 5000, "mango", reply=broken)
        self.assertEqual(out.count("Use a number from /chats"), 2)
        self.assertNotIn("That message is too long", out)
        self.assertIn("Your message is saved, but there is no reply: no network", out)
        current = self.s.open(self.s.list()[0].id)
        self.assertEqual(current.store._db.execute("SELECT COUNT(*) FROM pastes").fetchone()[0], 1)
        self.run_chat("apple")
        saved = text_of(self.s.open(self.s.list()[0].id))
        self.assertTrue(saved[0].startswith("[pasted text "))
        self.assertEqual(saved[1:3], ["mango", "apple"])

    def test_offline_mode_saves_no_fake_reply(self):
        out = self.run_chat("mango", "apple mango", reply=offline_reply)
        self.assertIn("> user: apple mango", out)
        self.assertEqual(text_of(self.s.open(self.s.list()[0].id)), ["mango", "apple mango"])

    def test_gemini_gets_the_prepared_messages(self):
        class Client:
            def create(self, model, input):
                self.seen = model, input
                return type("R", (), {"output_text": "hello"})
        client = Client()
        client.interactions = client
        writer = type("W", (), {"model": "m", "_get_client": lambda self: client})()
        self.assertIn("PRISM: hello", self.run_chat("mango", reply=GeminiReply(writer)))
        self.assertEqual(client.seen, ("m", "user: mango\nassistant:"))


if __name__ == "__main__":
    unittest.main()
