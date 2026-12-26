"""Run a scripted conversation and watch pages move between layers.

Can be run as:
    python demo.py
    python -m prism.demo
    python prism/demo.py

Options:
    --laya          use the Laya deciders
    --l3            search old pages with L3
    --save ID       save the conversation and continue it next time
    --reset ID      start that conversation fresh (asks first, keeps a backup)
    --reset-all     clear every saved conversation (asks first, keeps backups)
"""
import sys
import argparse
from pathlib import Path

# Prevent Python from creating __pycache__ folders
sys.dont_write_bytecode = True

# Ensure root directory is in sys.path for direct execution
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from prism import (
    ContextManager,
    FakeCardWriter,
    KeywordRouter,
    KeywordSegmenter,
    L1,
    L2,
    L3,
    LayaRouter,
    LayaSegmenter,
    PageTable,
    Store,
    TopicTable,
    conversations,
    reset_all,
)

SCRIPT = [
    ("I like mango, orange and red apples",
     "Noted, you like mango, orange and red apples."),
    ("I dont like vegetables and I am allergic to nuts",
     "Got it: no vegetables, and a nuts allergy."),
    ("Help me debug the login bug in auth.py, the token expires too early",
     "Let's look at how auth.py sets the token expiry."),
    ("The token refresh code is also in auth.py",
     "Then the refresh token logic in auth.py may be resetting the expiry."),
    ("Plan a trip to the Kerala backwaters in December",
     "December is a great time for the Kerala backwaters."),
    ("Which mango dishes should I avoid with my nuts allergy",
     "Avoid mango desserts made with cashews or almonds because of the nuts allergy."),
]


def confirm(question: str) -> bool:
    try:
        return input(f"{question} Type yes to continue: ").strip().lower() == "yes"
    except EOFError:
        return False


def reset(ids: list[str]) -> None:
    """Clear the given saved conversations after asking."""
    if not ids:
        print("No saved conversation to clear.")
    elif confirm(f"This clears {', '.join(ids)}. A backup is kept."):
        for path in reset_all(skip=set(conversations()) - set(ids)):
            print(f"Backup: {path}")
        print("Cleared.")
    else:
        print("Nothing was cleared.")


def main() -> None:
    parser = argparse.ArgumentParser(description="PRISM demo conversation")
    parser.add_argument("--laya", action="store_true", help="Use Laya deciders (LayaSegmenter + LayaRouter)")
    parser.add_argument("--l3", action="store_true", help="Search old pages with L3")
    parser.add_argument("--save", metavar="ID", help="Save the conversation and continue it next time")
    parser.add_argument("--reset", metavar="ID", help="Start a saved conversation fresh")
    parser.add_argument("--reset-all", action="store_true", help="Clear every saved conversation")
    args = parser.parse_args()

    if args.reset or args.reset_all:
        reset(conversations() if args.reset_all else [c for c in conversations() if c == args.reset])
        return

    store = Store(args.save) if args.save else None
    l3 = None
    if args.l3:
        l3 = L3(path=store.l3_path, collection=store.l3_collection) if store else L3()

    if args.laya:
        print("[PRISM demo] Using Laya deciders (LayaSegmenter + LayaRouter)...")
        segmenter = LayaSegmenter()
        router = LayaRouter()
    else:
        print("[PRISM demo] Using Keyword deciders (fast, offline)...")
        segmenter = KeywordSegmenter()
        router = KeywordRouter()

    manager = ContextManager(
        l1=L1(max_tokens=120, high_water=0.85, low_water=0.70),
        l2=L2(),
        topics=TopicTable(),
        page_table=PageTable(),
        segmenter=segmenter,
        router=router,
        card_writer=FakeCardWriter(),
        needed_threshold=0.4,
        protect_recent_pages=1,
        l3=l3,
        store=store,
    )
    for event in manager.drain_events():
        print(f"  - {event}")

    for turn, (user, reply) in enumerate(SCRIPT, 1):
        messages = manager.prepare_context(user)
        # >>> here your app would call the model with `messages` and get a reply <<<
        print(f"\n=== Turn {turn}: {user}")
        for event in manager.drain_events():
            print(f"  - {event}")
        manager.record_reply(reply)
        print(manager.snapshot())

    print("\n=== Topic cards")
    for t in manager.topics.all():
        print(f"  topic {t.id}: pages {t.page_seqs} | {t.card.label}")

    print("\n=== What the model would see on the last turn (before the reply)")
    for m in messages:
        print(f"  {m.role}: {m.content}")


if __name__ == "__main__":
    main()
