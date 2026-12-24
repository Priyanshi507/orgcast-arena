import json
import tempfile
import unittest
from pathlib import Path

from arena import aihelp, board, context


class ClassifyTest(unittest.TestCase):
    def test_labels(self):
        c = aihelp.classify
        self.assertEqual(c("Fix.", "copilot/fix-1"), "agent")
        self.assertEqual(c("#### AI usage disclosure\n\nYES. AI assisted with the tests."), "ai-disclosed")
        self.assertEqual(c("Fixes #1\n\nAssisted-by: Claude Opus"), "ai-disclosed")
        self.assertEqual(c("Was generative AI tooling used to co-author this PR?\n\n- [X] Yes (Claude)"), "ai-disclosed")
        self.assertEqual(c("#### AI usage disclosure\n\nNO."), "no-ai-disclosed")
        self.assertEqual(c("Moves the cursor one column."), "unstated")

    def test_templates_and_unrelated_checkboxes_do_not_count(self):
        c = aihelp.classify
        self.assertEqual(c("<!-- Add Assisted-by: <tool> if AI helped -->\nFix the parser."), "unstated")
        self.assertEqual(c("- [x] Yes, I signed my commits."), "unstated")
        self.assertEqual(c("Generated-by: [Tool Name] following the guidelines"), "unstated")


class SealTest(unittest.TestCase):
    def test_round_context_is_written_and_missing_ones_fetched(self):
        d = Path(tempfile.mkdtemp())
        qs = [{"id": "o/r#1@2026-12-20", "repo": "o/r", "number": 1}, {"id": "o/r#2@2026-12-20", "repo": "o/r", "number": 2}]
        saved = {"o/r#1@2026-12-20": {"ai_help": "agent", "body": "long text"}}
        out = context.seal_round_context(d, qs, saved, fetch=lambda r, n: {"ai_help": "unstated"}, log=lambda *_: None)
        self.assertEqual(out["o/r#1@2026-12-20"]["ai_help"], "agent")
        self.assertNotIn("body", out["o/r#1@2026-12-20"])
        self.assertEqual(json.loads((d / "context.json").read_text())["o/r#2@2026-12-20"]["ai_help"], "unstated")


class SidesTest(unittest.TestCase):
    def test_merge_share_and_brier_per_side(self):
        rows = [
            {"id": "a", "entrant": "x", "p": 0.9, "o": True, "ai_help": "agent"},
            {"id": "b", "entrant": "x", "p": 0.5, "o": False, "ai_help": "ai-disclosed"},
            {"id": "c", "entrant": "x", "p": 0.2, "o": False, "ai_help": "unstated"},
            {"id": "d", "entrant": "x", "p": 0.2, "o": True, "ai_help": None},
        ]
        sides = {s["side"]: s for s in board.by_ai_help(rows)}
        self.assertEqual(sides["AI help shown"]["questions"], 2)
        self.assertAlmostEqual(sides["AI help shown"]["merged"], 0.5)
        self.assertAlmostEqual(sides["No sign of AI help"]["brier"]["x"], 0.04)
        self.assertIn("AI-assisted or not", board.render([], 1, 0, "now", board.by_ai_help(rows)))


if __name__ == "__main__":
    unittest.main()


def test_rules_two_reads_plain_disclosures_and_denials():
    from arena.aihelp import classify
    yes = ["AI assistance was used for investigation, implementation and testing.",
           "OpenAI Codex assisted with implementation and verification.",
           "This PR was written in part with the assistance of generative AI.",
           "found by llm, implemented by me"]
    for body in yes:
        assert classify(body, rules=2) == "ai-disclosed", body
        assert classify(body, rules=1) == "unstated", body
    assert classify("No LLM was used for this PR.", rules=2) == "no-ai-disclosed"
    for body in ["In a Copilot agent session, wait for a suggested reply.", "No AI assistance was used.",
                 "The parser silently emits {\"cursor\": 12345}.", "Ray Serve LLM forwarded client-supplied params."]:
        assert classify(body, rules=2) != "ai-disclosed", body
