"""Long-paste storage, indexing, retrieval, and terminal input tests."""
from __future__ import annotations

import contextlib
import io
import tempfile
import threading
import unittest
from pathlib import Path

from prism import (
    ContextManager,
    FakeCardWriter,
    KeywordRouter,
    KeywordSegmenter,
    L1,
    L2,
    L3,
    PageTable,
    SessionManager,
    Store,
    TopicTable,
)
from prism.chat import Chat
from tests.test_l3 import words_embedder


class PasteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.store = Store("paste-test", self.data_dir)
        self.manager = self.make_manager(self.store, l1_tokens=400, reply_reserve=20)
        self.addCleanup(self.manager.close)

    @staticmethod
    def make_manager(store: Store, l1_tokens: int = 400, reply_reserve: int = 0):
        l3 = L3(
            embedder=words_embedder,
            path=store.l3_path,
            collection=store.l3_collection,
        )
        return ContextManager(
            l1=L1(l1_tokens),
            l2=L2(),
            topics=TopicTable(),
            page_table=PageTable(),
            segmenter=KeywordSegmenter(),
            router=KeywordRouter(),
            card_writer=FakeCardWriter(),
            reply_reserve=reply_reserve,
            l3=l3,
            store=store,
            enable_pastes=True,
            min_score=0.3,
        )

    def test_ten_times_l1_paste_is_stubbed_and_retrievable_with_reserve(self):
        middle = "emergency code " * 35
        text = (
            "opening notes\n"
            + "quiet river " * 1400
            + middle
            + "quiet river " * 1400
            + "\nclosing notes"
        )
        original_tokens = len(text) // 4
        self.assertGreater(original_tokens, self.manager.l1.max_tokens * 10)

        prompt = self.manager.prepare_context(text)
        self.manager.record_reply("paste received")
        self.assertTrue(
            any("only matching excerpts" in note for note in self.manager.last_paste_notes)
        )
        self.assertTrue(self.manager.pastes.wait_idle(timeout=15))
        page_text = "\n".join(
            message.content
            for page in self.manager.l1.pages() + self.manager.l2.pages()
            for message in page.data
        )
        self.assertIn("[pasted text ", page_text)
        self.assertNotIn(middle, page_text)
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM pastes").fetchone()[0], 1)
        self.assertEqual(self.store.list_pastes()[0].text, text)
        self.assertLessEqual(
            sum(message.tokens for message in prompt) + self.manager.reply_reserve,
            self.manager.l1.max_tokens,
        )

        retrieved = self.manager.prepare_context("emergency code")
        self.assertTrue(any("emergency code" in message.content for message in retrieved[:-1]))
        saved_page_text = "\n".join(
            message.content
            for page in self.manager.l1.pages() + self.manager.l2.pages()
            for message in page.data
        )
        self.assertNotIn("Reference excerpts from pasted text", saved_page_text)
        self.assertNotIn(middle, saved_page_text)
        self.assertLessEqual(
            sum(message.tokens for message in retrieved) + self.manager.reply_reserve,
            self.manager.l1.max_tokens,
        )

    def test_startup_requeues_paste_missing_from_rebuildable_index(self):
        text = "the rebuildable paste contains the phrase violet lantern " * 30
        self.store.add_paste("paste-restart", text, len(text) // 4)
        self.manager.close()

        reopened = Store("paste-test", self.data_dir)
        manager = self.make_manager(reopened)
        try:
            self.assertTrue(manager.pastes.wait_idle(timeout=15))
            self.assertTrue(manager.pastes.search("violet lantern"))
        finally:
            manager.close()
            reopened.close()

    def test_reset_during_gated_paste_index_delete_leaves_no_text(self):
        text = "gated paste secret that must disappear " * 100
        started = threading.Event()
        release = threading.Event()
        original_add = self.manager.pastes._index.add

        def gated_add(page, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("paste embed release timeout")
            return original_add(page, **kwargs)

        self.manager.pastes._index.add = gated_add
        self.manager.prepare_context(text)
        self.assertTrue(started.wait(timeout=5))
        self.manager.reset(backup=False)
        release.set()
        self.manager.pastes.wait_idle(timeout=10)

        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM pastes").fetchone()[0], 0)
        self.assertEqual(self.manager.pastes.search("gated paste secret"), [])

    def test_reset_clears_paste_rows_and_search_index(self):
        text = "UNIQUE_PASTE_CHROMA_SECRET " * 500
        self.manager.prepare_context(text)
        self.assertTrue(self.manager.pastes.wait_idle(timeout=15))
        from prism.storage.l3 import _client
        client = _client(self.manager.store.l3_path)
        collection = client.get_collection(self.manager.store.paste_collection)
        stored_documents = collection.get(include=["documents"])["documents"]
        self.assertFalse(any("UNIQUE_PASTE_CHROMA_SECRET" in document for document in stored_documents))
        self.manager.reset(backup=False)
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM pastes").fetchone()[0], 0)
        self.assertEqual(self.manager.pastes.search("UNIQUE_PASTE_CHROMA_SECRET"), [])


class PasteTerminalTests(unittest.TestCase):
    def test_multiline_mode_sends_one_message(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sessions = SessionManager(
                lambda store, l3: ContextManager(
                    l1=L1(300),
                    l2=L2(),
                    topics=TopicTable(),
                    page_table=PageTable(),
                    segmenter=KeywordSegmenter(),
                    router=KeywordRouter(),
                    card_writer=FakeCardWriter(),
                    l3=l3,
                    store=store,
                    enable_pastes=True,
                ),
                tmp,
                embedder=words_embedder,
            )
            try:
                output = io.StringIO()
                chat = Chat(sessions, lambda messages: "acknowledged")
                with patch_input(
                    ["/paste", "first pasted line", "second pasted line", "<<<END>>>", "/quit"]
                ), contextlib.redirect_stdout(output):
                    chat.run()
                manager = sessions.open(sessions.list()[0].id)
                pages = manager.l1.pages() + manager.l2.pages()
                user_messages = [
                    message.content
                    for page in pages
                    for message in page.data
                    if message.role == "user"
                ]
                self.assertEqual(
                    user_messages,
                    ["first pasted line\nsecond pasted line"],
                )
                self.assertIn("Paste text", output.getvalue())
            finally:
                sessions.close()

    def test_delete_chat_removes_paste_rows_and_chroma_collection(self):
        from prism.storage.l3 import _client

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sessions = SessionManager(
                lambda store, l3: ContextManager(
                    l1=L1(300),
                    l2=L2(),
                    topics=TopicTable(),
                    page_table=PageTable(),
                    segmenter=KeywordSegmenter(),
                    router=KeywordRouter(),
                    card_writer=FakeCardWriter(),
                    l3=l3,
                    store=store,
                    enable_pastes=True,
                ),
                tmp,
                embedder=words_embedder,
            )
            try:
                manager = sessions.create()
                chat_id = sessions.current_id
                text = "chat deletion removes paste indexes " * 400
                manager.prepare_context(text)
                self.assertTrue(manager.pastes.wait_idle(timeout=15))
                collection_name = manager.store.paste_collection
                chroma_path = manager.store.l3_path

                sessions.delete(chat_id, backup=False)

                self.assertFalse((Path(tmp) / f"chat-{chat_id}.db").exists())
                names = {
                    getattr(collection, "name", collection)
                    for collection in _client(chroma_path).list_collections()
                }
                self.assertNotIn(collection_name, names)
            finally:
                sessions.close()


@contextlib.contextmanager
def patch_input(lines):
    from unittest.mock import patch

    with patch("builtins.input", side_effect=[*lines, EOFError()]):
        yield


if __name__ == "__main__":
    unittest.main()
