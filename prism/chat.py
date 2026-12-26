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
    ContextManager, EmbeddingError, FakeCardWriter, GeminiCardWriter, GemmaEmbedder, KeywordRouter, KeywordSegmenter,
    L1, L1FullError, L2, LayaRouter, LayaSegmenter, PageTable, SearchRouter, SearchSegmenter, SessionManager,
    StoreError, TopicIndex, TopicTable)

HELP = """Type a message, or:
  /chats            list your chats
  /new [title]      start a new chat
  /open NUMBER      switch to a chat from the list
  /rename TITLE     name this chat
  /reset            empty this chat (keeps a backup)
  /delete           delete this chat (keeps a backup)
  /memory           show what is in L1 and L2
  /help, /quit"""


def offline_reply(messages) -> None:
    """Shows what a model would get. Returns nothing, so no fake reply ends up in memory."""
    print(f"  (no model connected; it would get these {len(messages)} messages)")
    for m in messages:
        print(f"  > {m.role}: {m.content[:100]}")


class GeminiReply:
    def __init__(self, writer: GeminiCardWriter):
        self.writer = writer

    def __call__(self, messages) -> str:
        prompt = "\n".join(f"{m.role}: {m.content}" for m in messages) + "\nassistant:"
        return self.writer._get_client().interactions.create(model=self.writer.model, input=prompt).output_text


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
        elif name == "/memory":
            print(self.sessions.current.snapshot())
        elif name == "/reset":
            if self.confirm("  This empties the chat. A backup is kept."):
                print(f"  Emptied. Backup: {self.sessions.current.reset()}")
        elif name == "/delete":
            if self.confirm("  This deletes the chat. A backup is kept."):
                print(f"  Deleted. Backup: {self.sessions.delete(self.sessions.current_id)}")
                self.shown = []
                self.start()
        else:
            print(HELP)
        return True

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
        while True:
            try:
                line = input("\nYou: ").strip()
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

    def build(store, l3):
        return ContextManager(l1=L1(args.l1), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                              card_writer=writer, l3=l3, store=store, **parts(store), **limits)

    sessions = SessionManager(build, use_l3=not args.no_l3, embedder=embedder)
    Chat(sessions, GeminiReply(writer) if args.gemini else offline_reply).run()


if __name__ == "__main__":
    main()
