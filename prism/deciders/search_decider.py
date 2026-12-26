"""Topic picking by similarity: how close is the message to each topic?

Old topics are compared through their cards, whose embeddings are kept in a TopicIndex. The
current topic is compared through its latest exchange, because its card is only written when
it closes. The thresholds belong to EmbeddingGemma;
another embedding model needs its own. Where they come from: research/why-gemma-search.md
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..models import Message, Topic
from .interfaces import SegmentDecision
from .laya_decider import _latest_exchange, format_topic_card

if TYPE_CHECKING:
    from ..storage.topic_index import TopicIndex

RETURN_THRESHOLD = 0.25
STAY_THRESHOLD = 0.14
# A longer message is usually pasted text. Its score says little about what the user wants.
MAX_MESSAGE_CHARS = 1000


class SearchSegmenter:
    """Decide continue / return / new.

    1. The best old topic reaches return_threshold and beats the current topic: return to it.
    2. The message is close to the current topic (stay_threshold): continue.
    3. Otherwise: new topic.
    A message longer than MAX_MESSAGE_CHARS always continues.
    """

    def __init__(self, index: TopicIndex, return_threshold: float = RETURN_THRESHOLD, stay_threshold: float = STAY_THRESHOLD):
        self.index = index
        self.return_threshold, self.stay_threshold = return_threshold, stay_threshold
        self.last_scores: dict[str, float] = {}    # behind the last decision, for logs: "open", "topic_<id>"

    def decide(self, open_topic: Topic | None, closed_topics: list[Topic], recent: list[Message],
               new_msg: Message) -> SegmentDecision:
        self.last_scores = {}
        if open_topic is None:
            return SegmentDecision("new")
        if len(new_msg.content) > MAX_MESSAGE_CHARS:
            return SegmentDecision("continue", confidence=0.0)
        closed = self.index.search(new_msg.content, closed_topics)
        current = self._current_similarity(open_topic, recent, new_msg.content)
        self.last_scores = {"open": current, **{f"topic_{tid}": s for tid, s in closed.items()}}

        best = max(closed, key=closed.get, default=None)
        if best is not None and closed[best] >= self.return_threshold and closed[best] > current:
            return SegmentDecision("return", best, closed[best])
        if current >= self.stay_threshold:
            return SegmentDecision("continue", confidence=current)
        return SegmentDecision("new", confidence=1.0 - max(0.0, current))

    def _current_similarity(self, topic: Topic, recent: list[Message], message: str) -> float:
        """The better of the latest exchange and the card. Until the topic first closes, the
        card holds only the start of its first message."""
        texts = [format_topic_card(topic.card)]
        latest = _latest_exchange(recent)
        if latest:
            texts.append("\n".join(f"{m.role}: {m.content}" for m in latest))
        return self.index.closest(message, texts)


class SearchRouter:
    """Score every closed topic by similarity. Use needed_threshold=0.25 on ContextManager.

    Scores are always above 0, so the most similar topic is brought in however low it scores.
    """

    def __init__(self, index: TopicIndex):
        self.index = index

    def score(self, topics: list[Topic], recent: list[Message], new_msg: Message) -> dict[int, float]:
        found = self.index.search(new_msg.content, topics)
        lowest = min(found.values(), default=0.0)
        # Keep the order of scores at or below 0, which are possible but mean "unrelated".
        return {tid: s if s > 0 else 1e-6 * (1 + s - lowest) for tid, s in found.items()}


__all__ = ["RETURN_THRESHOLD", "STAY_THRESHOLD", "SearchRouter", "SearchSegmenter"]
