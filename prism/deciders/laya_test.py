"""Laya integration tests for PRISM deciders.

Validates that LayaSegmenter and LayaRouter are correct drop-in replacements
for the keyword deciders — both against mock responses (fast, offline) and
optionally against the real Laya SDK (when ``laya`` is installed).

Run from the project root:
    python -B prism/deciders/laya_test.py            # offline mock tests only
    python -B prism/deciders/laya_test.py --live      # also run live SDK tests (requires `pip install laya`)

The mock layer patches `laya.Router.predict` so no model weights are needed
for the core logic tests.
"""
from __future__ import annotations

import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import sys
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

# ---------------------------------------------------------------------------
# Path bootstrap (so the file runs standalone)
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from prism.models import Message, Topic, TopicCard
from prism.deciders.interfaces import SegmentDecision
from prism.deciders.laya_decider import (
    LayaRouter,
    LayaSegmenter,
    _open_topic_text,
    _get_laya_router,
    format_topic_card,
    get_shared_router,
    reset_shared_router,
    router,
    shared_router,
)

# Also import PRISM wiring to test end-to-end with the ContextManager
from prism import ContextManager, FakeCardWriter, L1, L2, PageTable, TopicTable


# ═══════════════════════════════════════════════════════════════════ helpers

def _topic(tid: int, label: str, desc: str = "", closed: bool = False) -> Topic:
    """Quick Topic factory for tests."""
    return Topic(
        id=tid,
        card=TopicCard(label=label, description=desc),
        page_seqs=[],
        is_open=not closed,
    )


def _noul(p: float) -> dict[str, Any]:
    """One yes/no answer in the exact shape the real Laya model returns."""
    return {"type": "noul", "noul": p, "confidence": max(p, 1 - p),
            "answer_confidence": max(p, 1 - p), "action": {"act_probability": 1.0}}


def _mock_laya_predict_noul(scores: dict[str, float]):
    """Return a function that mimics laya.Router.predict for noul questions."""

    def _predict(state, questions, **kwargs):
        answers = {}
        for qid in questions:
            answers[qid] = _noul(scores.get(qid, 0.0))
        return {
            "answers": answers,
            "routing": {"model": "english", "repo": "convaiinnovations/laya"},
        }

    return _predict


# ═══════════════════════════════════════════════════════════════════ mock tests


class TestOpenTopicText(unittest.TestCase):
    """_open_topic_text describes the open topic by its card and latest exchange."""

    def test_uses_only_the_latest_exchange(self):
        recent = [Message("user", "old question"), Message("assistant", "old answer"),
                  Message("user", "hello"), Message("assistant", "hi"), Message("tool", "result")]
        self.assertEqual(_open_topic_text(_topic(1, "Greeting"), recent), "Greeting | hello | hi | result")

    def test_placeholder_label_is_not_repeated(self):
        first = "Help me plan a trip to Kerala"
        self.assertEqual(_open_topic_text(_topic(1, first[:20]), [Message("user", first)]), first)

    def test_empty_recent(self):
        self.assertEqual(_open_topic_text(_topic(1, "Greeting"), []), "Greeting")

    def test_long_messages_are_cut(self):
        text = _open_topic_text(_topic(1, "T"), [Message("user", "x" * 5000)])
        self.assertLess(len(text), 500)


class TestLayaSegmenterMocked(unittest.TestCase):
    """LayaSegmenter with patched Laya SDK — exercises decision logic only."""

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def _run(self, scores, closed=(), open_topic=True):
        recent = [Message("user", "earlier question"), Message("assistant", "earlier answer")]
        mock_router = MagicMock()
        mock_router.predict = _mock_laya_predict_noul(scores)
        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            return LayaSegmenter(return_threshold=0.5, continue_threshold=0.2).decide(
                _topic(1, "Current") if open_topic else None, list(closed), recent, Message("user", "test"))

    def test_no_open_topic_returns_new(self):
        self.assertEqual(self._run({}, open_topic=False).action, "new")

    def test_continue(self):
        result = self._run({"open": 0.1, "follow_up": 0.7})
        self.assertEqual((result.action, result.confidence), ("continue", 0.7))

    def test_long_message_is_not_given_to_laya(self):
        open_t, closed = _topic(1, "open one"), [_topic(2, "closed one", closed=True)]
        recent = [Message("user", "earlier question")]
        for chars, calls in ((1200, 2), (1204, 0)):        # 300 tokens is asked, 301 is not
            reset_shared_router()
            mock = MagicMock()
            mock.predict = MagicMock(side_effect=_mock_laya_predict_noul({"open": 0.0, "topic_2": 0.3, "follow_up": 0.0}))
            msg = Message("user", "x" * chars)
            with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock):
                action = LayaSegmenter().decide(open_t, closed, recent, msg).action
                scores = LayaRouter().score(closed, recent, msg)
                first = LayaSegmenter().decide(None, closed, recent, msg).action
            self.assertEqual(mock.predict.call_count, calls)
            self.assertEqual((action, scores), ("new", {2: 0.3}) if calls else ("continue", {2: 0.0}))
            self.assertEqual(first, "new")

    def test_last_scores_are_kept_for_logs(self):
        recent = [Message("user", "earlier question")]
        for scores, expected in (
            ({"open": 0.1, "topic_2": 0.2, "follow_up": 0.7}, {"open": 0.1, "topic_2": 0.2, "follow_up": 0.7}),
            ({"open": 0.1, "topic_2": 0.9, "follow_up": 0.7}, {"open": 0.1, "topic_2": 0.9}),   # follow-up not asked
        ):
            reset_shared_router()
            seg, mock = LayaSegmenter(), MagicMock()
            mock.predict = _mock_laya_predict_noul(scores)
            with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock):
                seg.decide(_topic(1, "open one"), [_topic(2, "closed one", closed=True)], recent, Message("user", "test"))
            self.assertEqual(seg.last_scores, expected)

    def test_new_when_nothing_matches(self):
        result = self._run({"open": 0.1, "topic_2": 0.4, "follow_up": 0.1}, [_topic(2, "Old", closed=True)])
        self.assertEqual(result.action, "new")
        self.assertAlmostEqual(result.confidence, 0.9)

    def test_return_to_best_closed_topic(self):
        closed = [_topic(i, f"Old {i}", closed=True) for i in (2, 3, 4)]
        result = self._run({"open": 0.1, "topic_2": 0.6, "topic_3": 0.9, "topic_4": 0.7}, closed)
        self.assertEqual((result.action, result.topic_id, result.confidence), ("return", 3, 0.9))


class TestLayaRouterMocked(unittest.TestCase):
    """LayaRouter with patched Laya SDK — exercises noul scoring logic."""

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def _run(self, mock_predict, topics, msg_text="test"):
        mock_router = MagicMock()
        mock_router.predict = mock_predict

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            router = LayaRouter()
            return router.score(topics, [], Message("user", msg_text))

    def test_empty_topics_returns_empty(self):
        result = self._run(None, [])
        self.assertEqual(result, {})

    def test_single_topic_score(self):
        t = _topic(5, "Billing", closed=True)
        result = self._run(
            _mock_laya_predict_noul({"topic_5": 0.87}),
            [t],
            msg_text="refund my payment",
        )
        self.assertIn(5, result)
        self.assertAlmostEqual(result[5], 0.87)

    def test_multiple_topics_scored(self):
        topics = [
            _topic(1, "Billing", closed=True),
            _topic(2, "Tech support", closed=True),
            _topic(3, "Kerala trip", closed=True),
        ]
        scores_map = {"topic_1": 0.92, "topic_2": 0.15, "topic_3": 0.03}
        result = self._run(_mock_laya_predict_noul(scores_map), topics)
        self.assertEqual(set(result.keys()), {1, 2, 3})
        self.assertAlmostEqual(result[1], 0.92)
        self.assertAlmostEqual(result[2], 0.15)
        self.assertAlmostEqual(result[3], 0.03)

    def test_all_questions_sent_in_one_call(self):
        """All noul questions must be batched into a single predict() call."""
        topics = [_topic(i, f"T{i}", closed=True) for i in range(1, 8)]
        call_count = 0

        def _counting_predict(state, questions, **kw):
            nonlocal call_count
            call_count += 1
            answers = {qid: _noul(0.5) for qid in questions}
            return {"answers": answers, "routing": {"model": "english"}}

        mock_router = MagicMock()
        mock_router.predict = _counting_predict

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            router = LayaRouter()
            router.score(topics, [], Message("user", "test"))

        self.assertEqual(call_count, 1, "All noul questions should be sent in ONE predict call")

    def test_question_shape_is_noul(self):
        """Each question sent to Laya must be type=noul with instructions."""
        topics = [_topic(10, "Debug auth.py", closed=True)]
        captured: list[dict] = []

        def _capture(state, questions, **kw):
            captured.append(questions)
            return {"answers": {"topic_10": _noul(0.5)}, "routing": {"model": "english"}}

        mock_router = MagicMock()
        mock_router.predict = _capture

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            LayaRouter().score(topics, [], Message("user", "fix the token expiry"))

        self.assertEqual(len(captured), 1)
        q = captured[0]["topic_10"]
        self.assertEqual(q["type"], "noul")
        self.assertIn("instructions", q)
        self.assertIn("Debug auth.py", q["instructions"])


# ═══════════════════════════════════════════════════════════════════ protocol conformance


class TestProtocolConformance(unittest.TestCase):
    """LayaSegmenter and LayaRouter satisfy the Segmenter / Router protocols."""

    def test_segmenter_has_decide(self):
        seg = LayaSegmenter()
        self.assertTrue(callable(getattr(seg, "decide", None)))

    def test_router_has_score(self):
        router = LayaRouter()
        self.assertTrue(callable(getattr(router, "score", None)))

    def test_segmenter_decide_signature(self):
        """decide(open_topic, closed_topics, recent, new_msg) → SegmentDecision."""
        import inspect
        sig = inspect.signature(LayaSegmenter.decide)
        params = list(sig.parameters.keys())
        self.assertEqual(params, ["self", "open_topic", "closed_topics", "recent", "new_msg"])

    def test_router_score_signature(self):
        """score(topics, recent, new_msg) → dict[int, float]."""
        import inspect
        sig = inspect.signature(LayaRouter.score)
        params = list(sig.parameters.keys())
        self.assertEqual(params, ["self", "topics", "recent", "new_msg"])


# ═══════════════════════════════════════════════════════════════════ end-to-end with ContextManager


class TestLayaContextManagerIntegration(unittest.TestCase):
    """Plug LayaSegmenter + LayaRouter into the real ContextManager and run a
    scripted multi-turn conversation with mocked Laya predictions.

    This validates the full pipeline: segmentation → routing → L1/L2 memory
    management — exactly what will happen in production.
    """

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def _build_manager(self, segmenter, router):
        return ContextManager(
            l1=L1(max_tokens=200, high_water=0.85, low_water=0.70),
            l2=L2(),
            topics=TopicTable(),
            page_table=PageTable(),
            segmenter=segmenter,
            router=router,
            card_writer=FakeCardWriter(),
            needed_threshold=0.5,
            protect_recent_pages=1,
        )

    def test_conversation_with_topic_switch_and_return(self):
        """billing -> follow-up -> login bug -> trip -> back to billing."""
        # Which subject each message is about; a topic scores high only for its own subject.
        subject = {"charged": "charged", "invoice": "charged", "login": "login", "Kerala": "Kerala", "refund": "charged"}

        def _predict(state, questions, **kw):
            message = state["new_message"] if isinstance(state, dict) else state
            asked = next(v for k, v in subject.items() if k in message)

            def score(qid, question):
                text = state["current_conversation"] if qid == "follow_up" else question["instructions"]
                return _noul(0.9 if asked in text else 0.02)
            return {"answers": {q: score(q, v) for q, v in questions.items()},
                    "routing": {"model": "english"}}

        mock_router = MagicMock()
        mock_router.predict = _predict
        open_ids = []
        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            mgr = self._build_manager(LayaSegmenter(), LayaRouter())
            for user, reply in [
                ("I was charged twice for March.", "Let me look into that."),
                ("It's invoice #4411.", "You were charged twice, yes."),
                ("Help me debug the login bug in auth.py.", "Let's check the token expiry."),
                ("Plan a trip to Kerala.", "December is great for Kerala."),
                ("Did my refund go through?", "Yes, it was processed."),
            ]:
                mgr.prepare_context(user)
                mgr.record_reply(reply)
                open_ids.append(mgr.open_topic_id)
        self.assertEqual(open_ids, [1, 1, 2, 3, 1])
        self.assertEqual(len(mgr.topics.all()), 3)


# ═══════════════════════════════════════════════════════════════════ model kwarg forwarding


class TestModelSelection(unittest.TestCase):
    """Verify that the model= kwarg is forwarded to laya.Router.predict."""

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def test_segmenter_forwards_model(self):
        captured_kwargs: list[dict] = []

        def _capture(state, questions, **kw):
            captured_kwargs.append(kw)
            return {
                "answers": {q: _noul(0.9) for q in questions},
                "routing": {"model": "multilingual"},
            }

        mock_router = MagicMock()
        mock_router.predict = _capture

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            seg = LayaSegmenter(model="multilingual")
            seg.decide(
                _topic(1, "Test"),
                [],
                [Message("user", "hola")],
                Message("user", "prueba de texto en español"),
            )

        self.assertEqual([kw.get("model") for kw in captured_kwargs], ["multilingual"] * 2)

    def test_router_forwards_model(self):
        captured_kwargs: list[dict] = []

        def _capture(state, questions, **kw):
            captured_kwargs.append(kw)
            answers = {qid: _noul(0.5) for qid in questions}
            return {"answers": answers, "routing": {"model": "multilingual"}}

        mock_router = MagicMock()
        mock_router.predict = _capture

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            rtr = LayaRouter(model="multilingual")
            rtr.score(
                [_topic(1, "Facturación", closed=True)],
                [],
                Message("user", "¿Qué pasó con mi reembolso?"),
            )

        self.assertEqual(len(captured_kwargs), 1)
        self.assertEqual(captured_kwargs[0].get("model"), "multilingual")


# ═══════════════════════════════════════════════════════════════════ edge cases


class TestEdgeCases(unittest.TestCase):
    """Edge cases and robustness checks."""

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def test_many_closed_topics(self):
        """Segmenter handles 30+ closed topics without crashing."""
        open_t = _topic(0, "Current")
        closed = [_topic(i, f"Old topic {i}", closed=True) for i in range(1, 35)]

        def _predict(state, questions, **kw):
            self.assertEqual(len(questions), 35)      # 34 closed topics + the open one
            answers = {qid: _noul(0.02) for qid in questions}
            answers["topic_30"] = _noul(0.85)
            return {"answers": answers, "routing": {"model": "english"}}

        mock_router = MagicMock()
        mock_router.predict = _predict

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            seg = LayaSegmenter()
            result = seg.decide(open_t, closed, [], Message("user", "continue please"))

        self.assertEqual((result.action, result.topic_id), ("return", 30))

    def test_router_handles_many_topics(self):
        """Router batches 50 noul questions into a single call."""
        topics = [_topic(i, f"Topic {i}", closed=True) for i in range(50)]

        def _predict(state, questions, **kw):
            self.assertEqual(len(questions), 50)
            answers = {qid: _noul(0.5) for qid in questions}
            return {"answers": answers, "routing": {"model": "english"}}

        mock_router = MagicMock()
        mock_router.predict = _predict

        with patch("prism.deciders.laya_decider._get_laya_router", return_value=mock_router):
            rtr = LayaRouter()
            result = rtr.score(topics, [], Message("user", "test"))

        self.assertEqual(len(result), 50)

    def test_import_error_when_laya_not_installed(self):
        """_get_laya_router raises ImportError with a helpful message."""
        reset_shared_router()
        with patch.dict("sys.modules", {"laya": None}):
            with self.assertRaises(ImportError) as ctx:
                _get_laya_router()
            self.assertIn("pip install laya", str(ctx.exception))

    def test_reset_shared_router(self):
        """reset_shared_router clears the global singleton."""
        import prism.deciders.laya_decider as mod
        mod._laya_router = MagicMock()
        self.assertIsNotNone(mod._laya_router)
        reset_shared_router()
        self.assertIsNone(mod._laya_router)


class TestExportedRecycledRouter(unittest.TestCase):
    """Test the exported recycled router singleton and format_topic_card helper."""

    def setUp(self):
        reset_shared_router()

    def tearDown(self):
        reset_shared_router()

    def test_format_topic_card(self):
        card = TopicCard(
            label="Billing & Duplicate Charge",
            description="User was billed twice for March on invoice #4411",
            key_facts=["Charged twice on March 3 ($120)", "Customer requested refund"],
            entities=["invoice #4411", "$120", "March"],
        )
        text = format_topic_card(card)
        self.assertIn("Billing & Duplicate Charge", text)
        self.assertIn("Summary: User was billed twice for March on invoice #4411", text)
        self.assertIn("Key facts: Charged twice on March 3 ($120); Customer requested refund", text)
        self.assertIn("Entities: invoice #4411, $120, March", text)

    def test_shared_router_caching(self):
        mock_inst = MagicMock()
        with patch("laya.Router", return_value=mock_inst):
            r1 = get_shared_router()
            r2 = get_shared_router()
            self.assertIs(r1, r2, "get_shared_router must return the same recycled instance")
            self.assertIs(r1, mock_inst)


# ═══════════════════════════════════════════════════════════════════ live SDK tests (optional)


class TestLayaLiveSDK(unittest.TestCase):
    """Real Laya SDK tests — skipped if `laya` is not installed.

    These actually download the checkpoint (once) and run inference. They
    validate that the PRISM decider wrappers produce the right decision
    shapes against the real model.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import laya  # noqa: F401
            cls._has_laya = True
        except ImportError:
            cls._has_laya = False

    def setUp(self):
        reset_shared_router()
        if not self._has_laya:
            self.skipTest("laya package not installed — run `pip install laya` for live tests")

    def tearDown(self):
        reset_shared_router()

    @staticmethod
    def _log(title: str, scores: dict) -> None:
        """Print each probability, highest first."""
        print(f"\n  {title}")
        for name, p in sorted(scores.items(), key=lambda kv: -kv[1]):
            print(f"    {p:.3f}  {name}")

    def test_live_segmenter_continue(self):
        """A clear follow-up message should be classified as 'continue'."""
        seg = LayaSegmenter()
        open_t = _topic(1, "Billing and refund inquiry")
        recent = [
            Message("user", "I was billed twice for March. Please refund."),
            Message("assistant", "I see the duplicate charge. Let me process the refund."),
        ]
        result = seg.decide(
            open_t, [], recent,
            Message("user", "Great, how long will the refund take?"),
        )
        self._log("Great, how long will the refund take?", seg.last_scores)
        self.assertEqual(result.action, "continue")

    def test_live_segmenter_new_topic(self):
        """A completely unrelated message should be 'new'."""
        seg = LayaSegmenter()
        open_t = _topic(1, "Billing and refund inquiry")
        recent = [
            Message("user", "I was billed twice for March. Please refund."),
            Message("assistant", "Refund processed."),
        ]
        result = seg.decide(
            open_t, [], recent,
            Message("user", "What's the weather like in Tokyo tomorrow?"),
        )
        self._log("What's the weather like in Tokyo tomorrow?", seg.last_scores)
        self.assertEqual(result.action, "new")

    def test_live_router_scores(self):
        """Router returns float scores for each topic."""
        rtr = LayaRouter()
        topics = [
            _topic(1, "Billing refund for March invoice", closed=True),
            _topic(2, "Debug login bug in auth.py", closed=True),
        ]
        scores = rtr.score(
            topics, [],
            Message("user", "Did the refund go through for invoice 4411?"),
        )
        self._log("Did the refund go through for invoice 4411?", {t.card.label: scores[t.id] for t in topics})
        self.assertEqual(set(scores.keys()), {1, 2})
        for tid, val in scores.items():
            self.assertIsInstance(val, float)
            self.assertGreaterEqual(val, 0.0)
            self.assertLessEqual(val, 1.0)

    def test_live_router_billing_beats_debug(self):
        """A billing question should score higher for the billing topic."""
        rtr = LayaRouter()
        topics = [
            _topic(1, "Billing refund for March invoice #4411", closed=True),
            _topic(2, "Debugging authentication token expiry in auth.py", closed=True),
        ]
        scores = rtr.score(
            topics, [],
            Message("user", "What happened with the refund for that duplicate charge on invoice 4411?"),
        )
        self._log("What happened with the refund for that duplicate charge on invoice 4411?",
                  {t.card.label: scores[t.id] for t in topics})
        # Billing topic should score higher than debugging topic for a billing question
        self.assertGreater(
            scores[1], scores[2],
            f"Expected billing topic to score higher: billing={scores[1]:.3f}, debug={scores[2]:.3f}",
        )

    def test_live_full_pipeline(self):
        """Full ContextManager pipeline with real Laya SDK predictions."""
        seg = LayaSegmenter()
        rtr = LayaRouter()
        mgr = ContextManager(
            l1=L1(max_tokens=300, high_water=0.85, low_water=0.70),
            l2=L2(),
            topics=TopicTable(),
            page_table=PageTable(),
            segmenter=seg,
            router=rtr,
            card_writer=FakeCardWriter(),
            needed_threshold=0.5,
            protect_recent_pages=1,
        )

        msgs = mgr.prepare_context("I was charged twice for March. Please refund the duplicate.")
        self.assertTrue(len(msgs) > 0)
        mgr.record_reply("I see the duplicate charge. Processing the refund now.")

        msgs = mgr.prepare_context("Thanks, also the payment portal is showing an error.")
        self.assertTrue(len(msgs) > 0)
        mgr.record_reply("Let me check the payment portal for you.")

        # The system should not crash and should produce valid messages
        for m in msgs:
            self.assertIsInstance(m, Message)
            self.assertIn(m.role, ("user", "assistant", "system"))


# ═══════════════════════════════════════════════════════════════════ visual showcase & console demo


def print_topic_card_box(card: TopicCard, topic_id: int, status: str = "Closed") -> None:
    """Print an ASCII box showcasing a fetched TopicCard."""
    border = "-" * 76
    print(f"+{border}+")
    print(f"| [TOPIC CARD] ID: #{topic_id:<3}  Status: {status:<47}|")
    print(f"+{border}+")
    print(f"| Label       : {card.label:<60}|")
    if card.description:
        desc = card.description if len(card.description) <= 60 else card.description[:57] + "..."
        print(f"| Summary     : {desc:<60}|")
    if card.key_facts:
        facts_str = "; ".join(card.key_facts)
        facts_str = facts_str if len(facts_str) <= 60 else facts_str[:57] + "..."
        print(f"| Key Facts   : {facts_str:<60}|")
    if card.entities:
        ent_str = ", ".join(card.entities)
        ent_str = ent_str if len(ent_str) <= 60 else ent_str[:57] + "..."
        print(f"| Entities    : {ent_str:<60}|")
    formatted = format_topic_card(card)
    fmt_str = formatted if len(formatted) <= 60 else formatted[:57] + "..."
    print(f"| Formatted   : {fmt_str:<60}|")
    print(f"+{border}+")


def run_laya_showcase() -> None:
    """Run an interactive demonstration of Laya in PRISM.

    Shows queries going into Laya, tests choice / score / noul capabilities,
    prints fetched topic cards, and logs all inputs/outputs to the console.
    """
    print("\n" + "=" * 80)
    print("  PRISM + LAYA SYSTEM-ONE DECIDER DEMONSTRATION (convaiinnovations/laya)")
    print("=" * 80)

    try:
        import laya  # noqa: F401
    except ImportError:
        print("[INFO] Laya package not installed; skipping live showcase.")
        print("=" * 80 + "\n")
        return

    # 1. Fetching topic cards from context
    print("\n[STEP 1] Fetching Topic Cards & Summaries from PRISM Context:")
    topic1 = Topic(
        id=1,
        card=TopicCard(
            label="Billing & Duplicate Charge",
            description="User was billed twice for March on invoice #4411 ($120)",
            key_facts=["Charged twice on March 3", "Invoice #4411", "Refund requested"],
            entities=["invoice #4411", "$120", "March"],
            covered_through=2,
        ),
        page_seqs=[0, 1, 2],
        is_open=False,
    )
    topic2 = Topic(
        id=2,
        card=TopicCard(
            label="Authentication Token Expiry",
            description="JWT access token expiry and refresh failure in auth.py",
            key_facts=["Tokens expire after 5 minutes", "Refresh endpoint returns 401"],
            entities=["auth.py", "JWT", "/refresh"],
            covered_through=4,
        ),
        page_seqs=[3, 4],
        is_open=False,
    )
    open_topic = Topic(
        id=3,
        card=TopicCard(
            label="Vacation Itinerary Planning",
            description="Planning travel itinerary for Kerala backwaters",
            key_facts=["Decided on Alleppey houseboat and Munnar tea gardens"],
            entities=["Kerala", "Alleppey", "Munnar"],
            covered_through=5,
        ),
        page_seqs=[5],
        is_open=True,
    )

    print_topic_card_box(topic1.card, topic_id=topic1.id, status="Closed")
    print_topic_card_box(topic2.card, topic_id=topic2.id, status="Closed")
    print_topic_card_box(open_topic.card, topic_id=open_topic.id, status="Open (Current)")

    # 2. Reusing exported recycled router
    print("\n[STEP 2] Obtaining Exported Recycled Laya Router:")
    t_start = time.perf_counter()
    shared_r = get_shared_router(preload=True)
    t_router = (time.perf_counter() - t_start) * 1000
    print(f"  [OK] Shared Router Instance: {shared_r}")
    print(f"  [OK] Obtained / Verified in {t_router:.2f} ms (no checkpoint re-download or file reload)")

    # 3. Formulating conversation state & multi-capability questions
    print("\n[STEP 3] Formulating State & Multi-Capability Questions (choice, score, noul):")
    recent = [
        Message("user", "We are planning our trip to Kerala in December."),
        Message("assistant", "December is great! You can do Alleppey and Munnar."),
    ]
    new_msg = Message(
        "user",
        "Wait, before that, did you process the refund for that duplicate charge on invoice #4411? "
        "If not, I have to dispute it with my bank immediately."
    )

    state = {
        "history": "\n".join(f"{m.role}: {m.content}" for m in recent),
        "newest_user_message": new_msg.content,
    }
    print("  * Dialogue History :")
    for m in recent:
        print(f"      {m.role}: {m.content}")
    print(f"  * New Incoming Msg : \"{new_msg.content}\"")

    # Questions showcasing all Laya capabilities: choice, score, noul
    questions = {
        "segment": {
            "type": "choice",
            "instructions": "Which topic does the newest user message belong to?",
            "criteria": {
                "continue": f"Continues the current topic: {format_topic_card(open_topic.card)}",
                "new": "Starts a completely new, unrelated conversation topic",
                f"return:{topic1.id}": f"Returns to earlier topic: {format_topic_card(topic1.card)}",
                f"return:{topic2.id}": f"Returns to earlier topic: {format_topic_card(topic2.card)}",
            },
        },
        "urgency": {
            "type": "score",
            "instructions": "How urgent is this user request?",
            "criteria": ["not urgent", "soon", "critical deadline or blocking issue"],
        },
        "refund_inquiry": {
            "type": "noul",
            "instructions": "Does the user explicitly request or ask about a refund?",
        },
        "dispute_risk": {
            "type": "noul",
            "instructions": "Does the user threaten a chargeback, bank dispute, or cancellation?",
        },
        f"topic_{topic1.id}_needed": {
            "type": "noul",
            "instructions": (
                "The newest user message needs information from this earlier "
                f"topic: {format_topic_card(topic1.card)}"
            ),
        },
        f"topic_{topic2.id}_needed": {
            "type": "noul",
            "instructions": (
                "The newest user message needs information from this earlier "
                f"topic: {format_topic_card(topic2.card)}"
            ),
        },
    }

    # 4. Running inference in a single forward pass
    print("\n[STEP 4] Dispatching All Questions to Laya in a SINGLE Forward Pass:")
    t0 = time.perf_counter()
    response = shared_r.predict(state, questions)
    elapsed_ms = (time.perf_counter() - t0) * 1000

    routing_info = response.get("routing", {})
    answers = response.get("answers", {})

    print(f"  [OK] Routing Checkpoint : {routing_info.get('model', 'english')} ({routing_info.get('repo', 'convaiinnovations/laya')})")
    print(f"  [OK] Inference Latency  : {elapsed_ms:.1f} ms\n")

    print("  --- System-One Decider Outputs -----------------------------------------")
    seg_ans = answers.get("segment", {})
    print(f"  [CHOICE] Segmentation Decision:")
    print(f"    Selected Option : {seg_ans.get('choice')}")
    print(f"    Confidence      : {seg_ans.get('confidence', 0.0):.4f}")
    print(f"    Probabilities   : {seg_ans.get('probabilities', {})}")

    urg_ans = answers.get("urgency", {})
    print(f"\n  [SCORE] Request Urgency:")
    urg_score = urg_ans.get("score")
    if urg_score is not None:
        criteria_list = questions["urgency"]["criteria"]
        idx = min(max(int(round(urg_score)), 0), len(criteria_list) - 1)
        print(f"    Continuous Score : {urg_score:.4f} (mapped: '{criteria_list[idx]}')")
    else:
        print(f"    Choice          : {urg_ans.get('choice')}")

    ref_ans = answers.get("refund_inquiry", {})
    disp_ans = answers.get("dispute_risk", {})
    t1_ans = answers.get(f"topic_{topic1.id}_needed", {})
    t2_ans = answers.get(f"topic_{topic2.id}_needed", {})

    print(f"\n  [NOUL] Calibrated Probability Queries:")
    print(f"    * Refund inquiry requested?    : {ref_ans.get('noul', 0.0):.4f}  (confidence: {ref_ans.get('confidence', 0.0):.4f})")
    print(f"    * Dispute / chargeback risk?   : {disp_ans.get('noul', 0.0):.4f}  (confidence: {disp_ans.get('confidence', 0.0):.4f})")
    print(f"    * Topic #1 (Billing) needed?   : {t1_ans.get('noul', 0.0):.4f}  (calibrated prob)")
    print(f"    * Topic #2 (Auth Bug) needed?  : {t2_ans.get('noul', 0.0):.4f}  (calibrated prob)")

    # 5. Segmenter & Router direct verification
    print("\n[STEP 5] Validating Integrated PRISM Deciders (LayaSegmenter & LayaRouter):")
    segmenter = LayaSegmenter()
    decision = segmenter.decide(open_topic, [topic1, topic2], recent, new_msg)
    print(f"  * LayaSegmenter.decide() -> action: '{decision.action}', target_topic_id: {decision.topic_id}, confidence: {decision.confidence:.4f}")

    router_decider = LayaRouter()
    scores = router_decider.score([topic1, topic2], recent, new_msg)
    print(f"  * LayaRouter.score()     -> Topic scores: {scores}")
    print("=" * 80 + "\n")
    sys.stdout.flush()


# ═══════════════════════════════════════════════════════════════════ runner

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Laya decider tests for PRISM")
    parser.add_argument("--live", action="store_true", help="Also run live SDK tests (requires `pip install laya`)")
    parser.add_argument("--showcase-only", action="store_true", help="Run the showcase demonstration and exit")
    parser.add_argument("--no-showcase", action="store_true", help="Skip the showcase demonstration and run tests only")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    args, remaining = parser.parse_known_args()

    # Run the interactive showcase demonstration unless suppressed
    if not args.no_showcase:
        run_laya_showcase()
        sys.stdout.flush()

    if args.showcase_only:
        sys.exit(0)

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    # Always run mock tests
    for cls in (
        TestOpenTopicText,
        TestLayaSegmenterMocked,
        TestLayaRouterMocked,
        TestProtocolConformance,
        TestLayaContextManagerIntegration,
        TestModelSelection,
        TestExportedRecycledRouter,
        TestEdgeCases,
    ):
        suite.addTests(loader.loadTestsFromTestCase(cls))

    # Conditionally add live tests
    if args.live:
        suite.addTests(loader.loadTestsFromTestCase(TestLayaLiveSDK))
    else:
        print("[INFO] Skipping live SDK unit tests. Run with --live to include them.\n")

    verbosity = 2 if args.verbose else 1
    runner = unittest.TextTestRunner(verbosity=verbosity)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
