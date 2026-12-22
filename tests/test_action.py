import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location("report", Path(__file__).resolve().parent.parent / "action" / "report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


def pr(n, created, merged=None, closed=None, ref="feat", body="", login="dev", kind="User", merger="dev", title="x"):
    return {"number": n, "created_at": created, "merged_at": merged, "closed_at": closed or merged,
            "head": {"ref": ref}, "body": body, "title": title, "user": {"login": login, "type": kind},
            "merged_by": {"login": merger} if merged else None}


class ActionTest(unittest.TestCase):
    def test_agent_of(self):
        self.assertEqual(report.agent_of(pr(1, "2026-12-01T00:00:00Z", ref="codex/x")), "codex")
        self.assertEqual(report.agent_of(pr(1, "2026-12-01T00:00:00Z", body="Generated with [Claude Code](u)")), "claude-code")
        self.assertEqual(report.agent_of(pr(1, "2026-12-01T00:00:00Z", login="devin-ai-integration[bot]", kind="Bot")), "devin")
        self.assertIsNone(report.agent_of(pr(1, "2026-12-01T00:00:00Z")))

    def test_summarize(self):
        prs = [pr(1, "2026-12-01T00:00:00Z", merged="2026-12-01T02:00:00Z"),
               pr(2, "2026-12-01T00:00:00Z", merged="2026-12-20T00:00:00Z", merger="boss"),
               pr(3, "2026-12-01T00:00:00Z", closed="2026-12-02T00:00:00Z"),
               pr(4, "2026-12-21T00:00:00Z")]
        s = report.summarize(prs, NOW, reviews={1: False, 2: True}, reverted={1})
        self.assertEqual((s["pull_requests"], s["settled"], s["merged_14d"], s["merged"]), (4, 3, 1, 2))
        self.assertEqual((s["merged_by_own_author"], s["merged_with_human_author"]), (1, 2))
        self.assertEqual((s["reviewed_by_other"], s["review_checked"], s["reverted"]), (1, 2, 1))
        self.assertEqual(s["median_hours_to_merge"], 229.0)

    def test_markdown_has_world_column(self):
        g = {"agent": report.summarize([], NOW, {}), "other": report.summarize([], NOW, {}), "by_agent": {}}
        text = report.markdown("o/r", 90, g, {"all agents": {"merged_14d": {"pct": 83.9}}})
        self.assertIn("83.9%", text)
        self.assertIn("OrgCast report for o/r", text)


if __name__ == "__main__":
    unittest.main()
