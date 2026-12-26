"""Asks Laya whether each message follows on: laya_scores.py small | large. Continues where it stopped.

small  the follow-up question PRISM asks today, English model
large  the larger model, choosing between the current topic and a new one
"""
import ctypes
import json
import os
import sys
import time

from build import OUT, rows
from prism.deciders import laya_decider as ld
from prism.models import Message

mode = sys.argv[1]
path = f"{OUT}laya_{mode}.json"
out = json.load(open(path)) if os.path.exists(path) else {}
router = ld.get_shared_router(preload=False)       # load only the model in use
seg = ld.LayaSegmenter()


class Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in "abcdefg"]


def free_gb():
    m = Memory()
    m.length = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.b / 2 ** 30


def small(r):
    return seg._follow_up_score([Message("user", r["last"][0]), Message("assistant", r["last"][1])], Message("user", r["q"]))


def large(r):
    p = router.predict(
        {"last_exchange": f"user: {r['last'][0]}\nassistant: {r['last'][1]}", "new_message": r["q"]},
        {"q": {"type": "choice", "instructions": "Which topic does the new message belong to?",
               "criteria": {"current": f"the current topic: {r['curtext'][:150]}", "new": "a new topic, unrelated to the current one"}}},
        model="typed-decisions", max_len=1024, head_max_len=800)["answers"]["q"]["probabilities"]
    return p["current"]


ask, start, before = {"small": small, "large": large}[mode], time.time(), len(out)
for r in rows():
    if r["id"] in out:
        continue
    if len(out) % 20 == 0:
        json.dump(out, open(path, "w"), separators=(",", ":"))
        if free_gb() < 0.8:
            sys.exit(f"stopped at {len(out)}: low memory")
    out[r["id"]] = round(ask(r), 4)
json.dump(out, open(path, "w"), separators=(",", ":"))
print(mode, len(out), "messages", round((time.time() - start) / max(1, len(out) - before), 2), "s each")
