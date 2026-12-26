"""Laya-based deciders for fast System One decisions (convaiinnovations/laya).

Both deciders use one yes/no probability per topic. On a CPU this takes roughly a
second per topic for each message; a GPU is much faster.

Install:  pip install laya
Docs:     https://nandhakishorm.github.io/laya/
"""
from __future__ import annotations

import logging
import os
from typing import Any

from ..models import Message, Topic, TopicCard
from .interfaces import SegmentDecision

logger = logging.getLogger(__name__)

MAX_EXCHANGE_CHARS = 400     # per message, when describing the open topic

# Laya reads 512 tokens in total, and up to 192 of them hold the topic card. Longer messages are
# cut, and their scores are unreliable: plain server logs scored 0.98 for a billing topic.
MAX_MESSAGE_TOKENS = 300

# Ensure Hugging Face Hub uses cached checkpoints offline without re-checking commits
os.environ.setdefault("HF_HUB_OFFLINE", "1")

# ---------------------------------------------------------------------------
# Recycled singleton router: avoid reloading checkpoints on every instantiation
# ---------------------------------------------------------------------------
_laya_router = None


def get_shared_router(preload: bool = True, **kwargs: Any) -> Any:
    """Return the shared, recycled laya.Router instance.

    Reuses model weights across all PRISM decider calls and tests,
    avoiding checkpoint reload latency on every turn or instantiation.
    """
    global _laya_router
    if _laya_router is None:
        try:
            from laya import Router as LayaSDKRouter
        except ImportError as exc:
            raise ImportError(
                "The 'laya' package is required for LayaSegmenter / LayaRouter. "
                "Install it with:  pip install laya"
            ) from exc
        _laya_router = LayaSDKRouter(preload=preload, **kwargs)
        logger.info("Laya Router initialised (recycled singleton instance)")
    return _laya_router


# Backward-compatible internal alias for tests and existing callers
_get_laya_router = get_shared_router


def reset_shared_router() -> None:
    """Tear down the shared router (useful in tests)."""
    global _laya_router, _score_cache
    _score_cache = (None, {})
    if _laya_router is not None:
        try:
            _laya_router.unload()
        except Exception:
            pass
    _laya_router = None


def __getattr__(name: str) -> Any:
    """Allow convenient imports: from prism.deciders.laya_decider import router, shared_router."""
    if name in ("router", "shared_router"):
        return get_shared_router()
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")


# ---------------------------------------------------------------------------
# Helpers for effective context formatting
# ---------------------------------------------------------------------------

def format_topic_card(card: TopicCard) -> str:
    """Build an effective natural summary of a topic card for Laya.

    Presents the topic label, description/summary, key facts, and named entities
    cleanly so the Laya classification head attends to specific context.
    """
    parts: list[str] = [card.label]
    if card.description:
        parts.append(f"Summary: {card.description}")
    if card.key_facts:
        parts.append("Key facts: " + "; ".join(card.key_facts))
    if card.entities:
        parts.append("Entities: " + ", ".join(card.entities))
    return " | ".join(parts)


def _too_long(msg: Message) -> bool:
    return msg.tokens > MAX_MESSAGE_TOKENS


def _latest_exchange(recent: list[Message]) -> list[Message]:
    """The last user message and what followed it. Older messages in the window are left
    out, because they may belong to the previous topic."""
    start = max((i for i, m in enumerate(recent) if m.role == "user"), default=0)
    return [Message(m.role, m.content[:MAX_EXCHANGE_CHARS]) for m in recent[start:]]


def _open_topic_text(topic: Topic, recent: list[Message]) -> str:
    """Describe the open topic: its card plus its latest exchange.

    The card alone is not enough, because it is only a placeholder until the topic closes.
    """
    latest = [m.content for m in _latest_exchange(recent)]
    card = format_topic_card(topic.card)
    if latest and latest[0].startswith(card):
        return " | ".join(latest)          # new topic: the placeholder label is this very message
    return " | ".join([card, *latest])


# Scores for the newest message only: (model, message) and {topic text: probability}.
_score_cache: tuple[Any, dict[str, float]] = (None, {})


def _topic_scores(
    texts: dict[str, str], new_msg: Message, model: str | None, router_kwargs: dict
) -> dict[str, float]:
    """Ask Laya how likely the new message is to need each topic. {question id: probability}.

    All topics go in one predict() call. The segmenter and the router ask about the same
    topics in the same turn, so answers are remembered until the message changes.
    Laya sees only the new message: on the labelled messages in tests/laya_eval.py, adding
    the recent conversation made it favour the open topic whatever the user said.
    """
    global _score_cache
    key = (model, new_msg.content)
    if _score_cache[0] != key:
        _score_cache = (key, {})
    known = _score_cache[1]
    missing = {qid: text for qid, text in texts.items() if text not in known}
    if missing:
        questions = {
            qid: {
                "type": "noul",
                "instructions": f"The newest user message needs information from this earlier topic: {text}",
            }
            for qid, text in missing.items()
        }
        predict_kwargs = {"model": model} if model is not None else {}
        router_inst = _get_laya_router(**router_kwargs)
        answers = router_inst.predict(f"user: {new_msg.content}", questions, **predict_kwargs)["answers"]
        for qid, text in missing.items():
            known[text] = answers[qid]["noul"]
    return {qid: known[text] for qid, text in texts.items()}


# ---------------------------------------------------------------------------
# LayaSegmenter
# ---------------------------------------------------------------------------

class LayaSegmenter:
    """Decide continue / return / new from yes/no probabilities.

    1. The best closed topic reaches return_threshold and beats the open topic: return to it.
    2. The message looks like a follow-up (continue_threshold): continue.
    3. Otherwise: new topic.

    Step 2 is a second, smaller question, asked only when step 1 does not decide.
    A message longer than MAX_MESSAGE_TOKENS always continues, without asking Laya.

    The default thresholds were chosen on the "tune" messages in tests/laya_eval.py.
    """

    def __init__(
        self,
        return_threshold: float = 0.4,
        continue_threshold: float = 0.06,
        model: str | None = None,
        router_kwargs: dict | None = None,
    ):
        self.return_threshold = return_threshold
        self.continue_threshold = continue_threshold
        self.model = model                         # e.g. "english", "multilingual"
        self._router_kwargs = router_kwargs or {}
        # Probabilities behind the last decision, for logs: {"open": p, "topic_<id>": p, "follow_up": p}.
        # "follow_up" is missing when that question was not needed.
        self.last_scores: dict[str, float] = {}

    # -- public interface (matches Segmenter protocol) -----------------------

    def decide(
        self,
        open_topic: Topic | None,
        closed_topics: list[Topic],
        recent: list[Message],
        new_msg: Message,
    ) -> SegmentDecision:
        self.last_scores = {}
        if open_topic is None:
            return SegmentDecision("new")
        if _too_long(new_msg):
            logger.info("message of %d tokens is too long for Laya: staying on the topic", new_msg.tokens)
            return SegmentDecision("continue", confidence=0.0)

        texts = {"open": _open_topic_text(open_topic, recent)}
        texts.update({f"topic_{t.id}": format_topic_card(t.card) for t in closed_topics})
        scores = _topic_scores(texts, new_msg, self.model, self._router_kwargs)
        self.last_scores = dict(scores)

        open_score = scores["open"]
        best = max(closed_topics, key=lambda t: scores[f"topic_{t.id}"], default=None)
        best_score = scores[f"topic_{best.id}"] if best is not None else 0.0

        if best is not None and best_score >= self.return_threshold and best_score > open_score:
            return SegmentDecision("return", best.id, best_score)
        follow_up = self._follow_up_score(recent, new_msg)
        self.last_scores["follow_up"] = follow_up
        if follow_up >= self.continue_threshold:
            return SegmentDecision("continue", confidence=follow_up)
        return SegmentDecision("new", confidence=1.0 - follow_up)

    def _follow_up_score(self, recent: list[Message], new_msg: Message) -> float:
        """How likely the new message is to follow on from the open topic's latest exchange."""
        latest = _latest_exchange(recent)
        if not latest:
            return 1.0                             # nothing to compare with: stay on the topic
        state = {
            "current_conversation": "\n".join(f"{m.role}: {m.content}" for m in latest),
            "new_message": new_msg.content,
        }
        question = {"follow_up": {
            "type": "noul",
            "instructions": "The new message is a follow-up to the current conversation.",
        }}
        predict_kwargs = {"model": self.model} if self.model is not None else {}
        result = _get_laya_router(**self._router_kwargs).predict(state, question, **predict_kwargs)
        return result["answers"]["follow_up"]["noul"]


# ---------------------------------------------------------------------------
# LayaRouter
# ---------------------------------------------------------------------------

class LayaRouter:
    """Score each closed topic: how likely is the newest message to need it?

    Use needed_threshold=0.4 on ContextManager with this router (see tests/laya_eval.py).
    """

    def __init__(
        self,
        model: str | None = None,
        router_kwargs: dict | None = None,
    ):
        self.model = model
        self._router_kwargs = router_kwargs or {}

    # -- public interface (matches Router protocol) --------------------------

    def score(
        self,
        topics: list[Topic],
        recent: list[Message],
        new_msg: Message,
    ) -> dict[int, float]:
        if not topics:
            return {}
        if _too_long(new_msg):
            return {t.id: 0.0 for t in topics}     # no reliable answer; L3 search still runs
        texts = {f"topic_{t.id}": format_topic_card(t.card) for t in topics}
        scores = _topic_scores(texts, new_msg, self.model, self._router_kwargs)
        return {t.id: scores[f"topic_{t.id}"] for t in topics}


__all__ = [
    "LayaSegmenter",
    "LayaRouter",
    "SegmentDecision",
    "format_topic_card",
    "get_shared_router",
    "reset_shared_router",
    "router",
    "shared_router",
]
