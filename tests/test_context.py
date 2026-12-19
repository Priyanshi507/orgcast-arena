import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from arena import config, context
from arena.rounds import make_questions
from arena.store import Store
from tests.test_arena import REPO, T0, pr


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = Store(self.dir / "prs")
        prs = [pr(n, T0 - timedelta(hours=n % 20 + 1)) for n in range(1, 31)]
        prs += [pr(100, T0 - timedelta(hours=2), author="dependabot[bot]"),
                pr(101, T0 - timedelta(hours=2), closed=T0 - timedelta(hours=1)),
                pr(102, T0 - timedelta(hours=30))]
        self.store.upsert(prs)

    def test_pool_follows_the_arena_rules_and_order(self):
        picked = [p.number for p in context.pick(self.store, REPO, T0, 15)]
        self.assertEqual(len(picked), 15)
        self.assertFalse({100, 101, 102} & set(picked))
        arena = [q["number"] for q in make_questions(self.store, T0)["questions"] if q["repo"] == REPO]
        self.assertEqual(picked[:config.QUESTIONS_PER_REPO], arena)

    def test_capture_writes_once_and_skips_failures(self):
        def fetch(repo, number):
            if number == 3:
                raise RuntimeError("404")
            return {"body": "x", "additions": number}
        out = self.dir / "context"
        n = context.capture(self.store, T0, out, per_repo=30, fetch=fetch, log=lambda *_: None)
        self.assertEqual(n, 29)
        rows = context.load(out)
        self.assertEqual(rows[f"{REPO}#5@2026-12-19"]["additions"], 5)
        self.assertEqual(context.capture(self.store, T0, out, fetch=fetch, log=lambda *_: None), 0)


class AgentSignalTest(unittest.TestCase):
    def test_branch_and_description_signatures(self):
        self.assertEqual(context.agent_signal("copilot/fix-123", ""), "copilot")
        self.assertEqual(context.agent_signal("fix-x", "Done.\n\n🤖 Generated with [Claude Code](https://claude.com)"), "claude-code")
        self.assertEqual(context.agent_signal("main", "See https://chatgpt.com/codex/tasks/abc"), "codex")
        self.assertIsNone(context.agent_signal("feature/cursor-blink", "Moves the cursor."))


if __name__ == "__main__":
    unittest.main()
