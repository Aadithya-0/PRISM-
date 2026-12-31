"""Chat in the terminal, with several separate chats.

    python chat.py             offline: no model, shows what PRISM would send to one
    python chat.py --gemini    replies and topic cards from Gemini (uses GEMINI_API_KEY)
    python chat.py --keywords  without the embedding model: topics by shared words, search by MiniLM
    python chat.py --laya      Laya decides the topics, search by MiniLM (kept for comparison)
    python chat.py --no-l3     without L3 search

EmbeddingGemma picks the topics and searches old pages. Download it once first:
    python -m prism.embedding
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from prism import (  # noqa: E402
    ContextManager, EmbeddingError, FakeCardWriter, FileCardError, FileManager, FileRetryError,
    GeminiCardWriter, GemmaEmbedder,
    KeywordRouter, KeywordSegmenter, L1, L1FullError, L2, LayaRouter, LayaSegmenter, PageTable, ReaderError,
    SearchRouter, SearchSegmenter, SessionManager, StoreError, TopicIndex, TopicTable)
from prism.readers import format_card_text  # noqa: E402
from prism.storage.store import DEFAULT_DATA_DIR  # noqa: E402
from prism.files import REFERENCE_HEADER  # noqa: E402
from prism.pastes import PASTE_REFERENCE_HEADER  # noqa: E402

HELP = """Type a message, or:
  /chats            list your chats
  /new [title]      start a new chat
  /open NUMBER      switch to a chat from the list
  /rename TITLE     name this chat
  /upload PATH      add a document to the library and attach it to this chat
  /files            list documents attached to this chat
  /library          list all documents in the shared library
  /attach NAME      attach a library document to this chat
  /detach NAME      detach a document from this chat (keeps it in library)
  /retry NAME       retry indexing a failed library document
  /forget NAME      delete a document from the library (asks first)
  /paste            enter multi-line paste mode; finish with a line containing <<<END>>>
  /reset            empty this chat (keeps a backup; keeps files attached)
  /delete           delete this chat (keeps a backup; keeps library files)
  /memory           show what is in L1 and L2
  /help, /quit"""


def offline_reply(messages) -> None:
    """Shows what a model would get. Returns nothing, so no fake reply ends up in memory."""
    print(f"  (no model connected; it would get these {len(messages)} messages)")
    for m in messages:
        if REFERENCE_HEADER in m.content or PASTE_REFERENCE_HEADER in m.content:
            print(f"  > {m.role} reference:")
            for line in m.content.splitlines():
                print(f"      {line}")
        else:
            print(f"  > {m.role}: {m.content[:100]}")


class GeminiReply:
    def __init__(self, writer: GeminiCardWriter):
        self.writer = writer

    def __call__(self, messages) -> str:
        prompt = "\n".join(f"{m.role}: {m.content}" for m in messages) + "\nassistant:"
        return self.writer._get_client().interactions.create(model=self.writer.model, input=prompt).output_text


class GeminiFileCardWriter:
    provider_name = "Google"

    def __init__(self, writer: GeminiCardWriter):
        self.writer = writer

    def write(self, card: dict) -> str:
        prompt = (
            "Write a concise 1-2 sentence summary for a document card. Use only its title, "
            "outline, and opening preview; do not infer facts from unseen pages.\n\n"
            + format_card_text(card)
        )
        return self.writer._get_client().interactions.create(
            model=self.writer.model,
            input=prompt,
        ).output_text


class Chat:
    def __init__(self, sessions: SessionManager, reply=offline_reply):
        self.sessions, self.reply = sessions, reply
        self.shown: list[str] = []                 # chat IDs in the order last listed

    def confirm(self, question: str) -> bool:
        return input(f"{question} Type yes to continue: ").strip().lower() == "yes"

    def show_chats(self) -> None:
        chats = self.sessions.list()
        self.shown = [c.id for c in chats]
        for i, c in enumerate(chats, 1):
            print(f"  {'*' if c.is_current else ' '} {i}. {c.title}  ({c.updated:%d %b %H:%M})")

    def show_recent(self) -> None:
        """The last few messages, so the user can see where the chat stopped."""
        m = self.sessions.current
        pages = sorted(m.l1.pages() + m.l2.pages(), key=lambda p: p.seq)
        messages = [x for p in pages for x in p.data]
        print(f"  {len(messages)} messages loaded.")
        for x in messages[-4:]:
            print(f"  {x.role}: {x.content[:200]}")

    def say(self, text: str) -> None:
        m = self.sessions.current
        m.drain_events()
        try:
            messages = m.prepare_context(text)
        except L1FullError as exc:
            print(f"  That message is too long: {exc}")
            return
        except Exception as exc:
            print(f"  Something went wrong, please send it again: {exc}")
            return
        try:
            answer = self.reply(messages)
        except Exception as exc:
            print(f"  Your message is saved, but there is no reply: {exc}")
            return
        if answer is not None:
            m.record_reply(answer)
            print(f"PRISM: {answer}")
        for event in m.drain_events():
            print(f"    - {event}")
        for note in m.last_file_notes:
            print(f"    [files] {note}")
        for note in m.last_paste_notes:
            print(f"    [pastes] {note}")
        print(f"    topic {m.open_topic_id} | L1 {m.l1.used_tokens}/{m.l1.max_tokens} tokens | {len(m.l2)} pages in L2")

    def command(self, line: str) -> bool:
        """Run one /command. False means quit."""
        name, _, rest = line.partition(" ")
        rest = rest.strip()
        if name == "/quit":
            return False
        if name == "/chats":
            self.show_chats()
        elif name == "/new":
            self.sessions.create(rest or None)
            print("  New chat.")
        elif name == "/open":
            if not self.shown:
                self.show_chats()
            if rest.isdigit() and 1 <= int(rest) <= len(self.shown):
                self.sessions.open(self.shown[int(rest) - 1])
                self.show_recent()
            else:
                print("  Use a number from /chats, for example /open 2")
        elif name == "/rename" and rest:
            self.sessions.rename(self.sessions.current_id, rest)
        elif name == "/upload":
            self._cmd_upload(rest)
        elif name == "/files":
            self._cmd_files()
        elif name == "/library":
            self._cmd_library()
        elif name == "/attach":
            self._cmd_attach(rest)
        elif name == "/detach":
            self._cmd_detach(rest)
        elif name == "/retry":
            self._cmd_retry(rest)
        elif name == "/forget":
            self._cmd_forget(rest)
        elif name == "/memory":
            print(self.sessions.current.snapshot())
        elif name == "/reset":
            if self.confirm("  This empties the chat. A backup is kept. Library files stay attached."):
                print(f"  Emptied. Backup: {self.sessions.current.reset()}")
        elif name == "/delete":
            if self.confirm("  This deletes the chat. A backup is kept. Library files stay in the library."):
                print(f"  Deleted. Backup: {self.sessions.delete(self.sessions.current_id)}")
                self.shown = []
                self.start()
        else:
            print(HELP)
        return True

    def _require_files(self) -> FileManager | None:
        if self.sessions.files is None:
            print("  File library is not enabled in this session.")
            return None
        return self.sessions.files

    @staticmethod
    def _status_label(record) -> str:
        if record.status == "ready":
            return f"ready ({record.total_sections} sections)"
        if record.status in ("pending", "embedding"):
            if record.ocr_pages_total and record.ocr_pages_done < record.ocr_pages_total:
                return (
                    f"OCR pages {record.ocr_pages_done}/{record.ocr_pages_total}; "
                    f"indexed {record.embedded_sections}/{record.total_sections} sections "
                    f"({record.status})"
                )
            return f"indexed {record.embedded_sections}/{record.total_sections} sections ({record.status})"
        return f"failed ({record.error or 'unknown error'})"

    def _cmd_upload(self, raw_path: str) -> None:
        files = self._require_files()
        if files is None:
            return
        cleaned = raw_path.strip().strip('"').strip("'")
        if not cleaned:
            print("  Usage: /upload PATH")
            return
        if (
            self.sessions.files is not None
            and getattr(self.sessions.files.card_writer, "provider_name", "").lower() == "google"
        ):
            print("  Note: the file title, outline, and opening preview will be sent to Google for a card summary.")
        try:
            record, created = files.upload(cleaned, chat_id=self.sessions.current_id)
        except (FileCardError, ReaderError, OSError) as exc:
            print(f"  Could not upload: {exc}")
            return
        verb = "Uploaded" if created else "Already in library; attached"
        print(f"  {verb}: {record.name} — {self._status_label(record)}")

    def _cmd_files(self) -> None:
        files = self._require_files()
        if files is None:
            return
        attached = files.list_files(chat_id=self.sessions.current_id)
        if not attached:
            print("  No files attached to this chat.")
            return
        for rec in attached:
            print(f"  - {rec.name} [{rec.file_id[:8]}] — {self._status_label(rec)}")

    def _cmd_library(self) -> None:
        files = self._require_files()
        if files is None:
            return
        all_files = files.list_files()
        if not all_files:
            print("  Library is empty.")
            return
        attached_ids = {f.file_id for f in files.list_files(chat_id=self.sessions.current_id)}
        for rec in all_files:
            mark = "*" if rec.file_id in attached_ids else " "
            print(f"  {mark} {rec.name} [{rec.file_id[:8]}] — {self._status_label(rec)}")

    def _cmd_attach(self, ref: str) -> None:
        files = self._require_files()
        if files is None:
            return
        if not ref:
            print("  Usage: /attach NAME")
            return
        try:
            rec = files.attach(ref, self.sessions.current_id)
        except KeyError as exc:
            print(f"  {exc}")
            return
        print(f"  Attached: {rec.name} — {self._status_label(rec)}")

    def _cmd_detach(self, ref: str) -> None:
        files = self._require_files()
        if files is None:
            return
        if not ref:
            print("  Usage: /detach NAME")
            return
        try:
            rec = files.detach(ref, self.sessions.current_id)
        except KeyError as exc:
            print(f"  {exc}")
            return
        print(f"  Detached: {rec.name} (kept in library)")

    def _cmd_retry(self, ref: str) -> None:
        files = self._require_files()
        if files is None:
            return
        if not ref:
            print("  Usage: /retry NAME")
            return
        try:
            rec = files.retry(ref)
        except (KeyError, FileRetryError) as exc:
            print(f"  {exc}")
            return
        print(f"  Retry queued: {rec.name}")

    def _cmd_forget(self, ref: str) -> None:
        files = self._require_files()
        if files is None:
            return
        if not ref:
            print("  Usage: /forget NAME")
            return
        try:
            rec, users = files.chats_using(ref)
        except KeyError as exc:
            print(f"  {exc}")
            return
        if users:
            msg = f"  {rec.name} is attached to {len(users)} chat(s): {', '.join(users)}. Delete from library?"
        else:
            msg = f"  Delete {rec.name} from the library?"
        if self.confirm(msg):
            files.forget(rec.file_id)
            print(f"  Deleted from library: {rec.name}")

    def start(self) -> None:
        """Continue the most recent chat, or start the first one."""
        for c in self.sessions.list():
            try:
                self.sessions.open(c.id)
            except StoreError:                     # open in another window
                continue
            print(f"Chat: {c.title}")
            self.show_recent()
            return
        self.sessions.create()
        print("New chat.")

    def run(self) -> None:
        print(HELP)
        self.start()
        paste_mode = False
        paste_lines: list[str] = []
        while True:
            try:
                raw_line = input("\nYou: ")
                if paste_mode:
                    if raw_line.strip() == "<<<END>>>":
                        paste_mode = False
                        paste_text = "\n".join(paste_lines)
                        paste_lines = []
                        if paste_text:
                            self.say(paste_text)
                        else:
                            print("  Empty paste ignored.")
                    else:
                        paste_lines.append(raw_line)
                    continue
                line = raw_line.strip()
                if line == "/paste":
                    paste_mode = True
                    paste_lines = []
                    print("  Paste text; finish with a line containing <<<END>>>.")
                    continue
                if line.startswith("/"):
                    if not self.command(line):
                        break
                elif line:
                    self.say(line)
            except (EOFError, KeyboardInterrupt):
                break
            except (StoreError, KeyError, OSError) as exc:
                print(f"  {exc}")
        self.sessions.close()
        if self.sessions.files is not None:
            self.sessions.files.close()
        print("\nSaved. Bye!")


def deciders(kind: str) -> tuple:
    """(embedder for L3, function that makes the parts of one chat, limits). The limits belong to the model."""
    if kind == "laya":
        return None, lambda store: {"segmenter": LayaSegmenter(), "router": LayaRouter()}, {"needed_threshold": 0.4}
    if kind == "keywords":
        return None, lambda store: {"segmenter": KeywordSegmenter(), "router": KeywordRouter()}, {"needed_threshold": 0.4}
    gemma = GemmaEmbedder()
    try:
        gemma.embed_query(["ready?"])              # load it now, so a missing model is noticed at the start
    except EmbeddingError as exc:
        raise SystemExit(f"{exc}\nOr start without it: python chat.py --keywords")

    def parts(store) -> dict:
        index = TopicIndex(gemma, path=store.l3_path, collection=store.topics_collection)
        return {"segmenter": SearchSegmenter(index), "router": SearchRouter(index), "topic_index": index}

    return gemma, parts, {"needed_threshold": 0.25, "min_score": 0.3}


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with PRISM in the terminal")
    parser.add_argument("--gemini", action="store_true", help="Replies and topic cards from Gemini")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--keywords", action="store_true", help="Pick topics by shared words, without EmbeddingGemma")
    how.add_argument("--laya", action="store_true", help="Pick topics with Laya, without EmbeddingGemma")
    parser.add_argument("--no-l3", action="store_true", help="Do not search old pages")
    parser.add_argument("--l1", type=int, default=1000, help="Size of L1 in tokens (default 1000)")
    args = parser.parse_args()

    writer = GeminiCardWriter() if args.gemini else FakeCardWriter()
    embedder, parts, limits = deciders("laya" if args.laya else "keywords" if args.keywords else "gemma")

    card_writer = GeminiFileCardWriter(writer) if args.gemini else None
    files = FileManager(
        DEFAULT_DATA_DIR,
        embedder=embedder,
        card_writer=card_writer,
        auto_start_worker=embedder is not None,
    )

    def build(store, l3, files=None):
        return ContextManager(l1=L1(args.l1), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                              card_writer=writer, l3=l3, store=store, files=files,
                              enable_pastes=True, **parts(store), **limits)

    sessions = SessionManager(build, use_l3=not args.no_l3, embedder=embedder, files=files)
    Chat(sessions, GeminiReply(writer) if args.gemini else offline_reply).run()


if __name__ == "__main__":
    main()
