"""Pure/offline checks for the experiment 04 harness."""
from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "research"
    / "04-documents"
    / "experiment.py"
)
SPEC = importlib.util.spec_from_file_location("prism_experiment04", SCRIPT)
experiment = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = experiment
SPEC.loader.exec_module(experiment)


class PromptBudgetTests(unittest.TestCase):
    def test_selected_sections_stay_within_four_and_thirty_five_percent(self):
        example = experiment.Example(
            "test",
            "doc-1",
            tuple(f"section {index} " + "content " * 100 for index in range(8)),
            3,
            "query",
            "query",
        )
        selected = experiment._fit_sections(example, list(enumerate([1.0] * 8)))
        self.assertLessEqual(len(selected), 4)
        self.assertLessEqual(
            experiment._prompt_tokens(example, selected),
            int(experiment.L1_MAX_TOKENS * 0.35),
        )

    def test_train_and_test_markers_are_disjoint(self):
        train = experiment.make_examples("train", 2, 400, 17)
        test = experiment.make_examples("test", 2, 400, 17)
        train_text = "\n".join(section for row in train for section in row.section_texts)
        test_text = "\n".join(section for row in test for section in row.section_texts)
        self.assertIn("train marker", train_text)
        self.assertIn("test marker", test_text)
        self.assertNotIn("train marker", test_text)


class TopicLinkTests(unittest.TestCase):
    def test_intervening_step_uses_a_different_document(self):
        examples = [
            experiment.Example("test", "doc-a", ("a",), 0, "q", "r"),
            experiment.Example("test", "doc-b", ("b",), 0, "q", "r"),
        ]
        other_index = experiment._other_document_index(examples, 0)
        self.assertNotEqual(
            examples[other_index].document_id,
            examples[0].document_id,
        )

    def test_prior_topic_section_is_ranked_first_on_return(self):
        class FakeEmbedder:
            def __call__(self, texts):
                vectors = []
                for text in texts:
                    section = int(re.search(r"section (\d+)", text).group(1))
                    vectors.append(
                        [1.0, 0.0]
                        if section == 0
                        else [0.0, 1.0]
                        if section == 1
                        else [0.2, 0.2]
                    )
                return vectors

            def embed_query(self, texts):
                return [
                    [1.0, 0.0] if text.startswith("initial") else [0.0, 1.0]
                    for text in texts
                ]

        example = experiment.Example(
            "test",
            "doc-1",
            tuple(f"section {index} " + "content " * 100 for index in range(8)),
            0,
            "initial query",
            "return query",
        )
        model = FakeEmbedder()
        without_links = experiment.evaluate_strategy(
            [example], 400, 0.8, model, is_gemma=True, topic_links=False
        )
        with_links = experiment.evaluate_strategy(
            [example], 400, 0.8, model, is_gemma=True, topic_links=True
        )
        self.assertEqual(without_links["top1"], 0.0)
        self.assertEqual(with_links["top1"], 1.0)


if __name__ == "__main__":
    unittest.main()
