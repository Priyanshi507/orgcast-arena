import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from arena import ledger, ledger_board

NOW = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)


def item(n, created="2026-12-20T10:00:00Z", body="", merged=None, login="dev", kind="User"):
    return {"repository_url": "https://api.github.com/repos/o/r", "number": n, "created_at": created,
            "closed_at": merged, "pull_request": {"merged_at": merged}, "user": {"login": login, "type": kind},
            "body": body, "author_association": "OWNER", "draft": False}


def fake_search(per_window=3):
    calls = []

    def search(query, per_page=100, page=1):
        calls.append(query)
        if per_page == 1:
            return {"total_count": 500, "items": []}
        base = len(calls) * 100
        body = "🤖 Generated with [Claude Code](https://claude.com/claude-code)" if "in:body" in query else ""
        return {"total_count": per_window, "items": [item(base + i, body=body) for i in range(per_window)]}
    return search, calls


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "ledger").mkdir()
        (self.root / "ledger" / "METHOD.md").write_text("method\n")

    def test_windows_are_reproducible_and_inside_the_day(self):
        start = datetime(2026, 12, 20, tzinfo=timezone.utc)
        a = ledger.windows("2026-12-20", "codex-branch", 50000, start)
        self.assertEqual(a, ledger.windows("2026-12-20", "codex-branch", 50000, start))
        self.assertNotEqual(a, ledger.windows("2026-12-19", "codex-branch", 50000, start))
        for x, y in a:
            self.assertTrue(start <= x <= y < start + timedelta(days=1))
        self.assertEqual(len(ledger.windows("2026-12-20", "opencode-branch", 10, start)), 1)

    def test_seal_writes_once_with_method_hash(self):
        search, calls = fake_search()
        L = ledger.Ledger(self.root)
        self.assertTrue(L.seal("2026-12-20", NOW, search))
        self.assertFalse(L.seal("2026-12-20", NOW, search))
        c = L.load("2026-12-20", "cohort.json")
        self.assertEqual(c["method_sha256"], ledger.method_hash(self.root))
        sums = (self.root / "ledger" / "cohorts" / "2026-12-20" / "SHA256SUMS").read_text()
        self.assertIn("cohort.json", sums)
        self.assertTrue(all(len(r["author"]) == 16 and r["author"] != "dev" for r in c["pull_requests"]))
        self.assertLessEqual(len([r for r in c["pull_requests"] if r["signature"] == "codex-branch"]), ledger.TARGET)

    def test_retro_is_not_sealed(self):
        search, _ = fake_search()
        L = ledger.Ledger(self.root, "retro")
        L.seal("2026-11-01", NOW, search)
        self.assertFalse((self.root / "ledger" / "retro" / "2026-11-01" / "SHA256SUMS").exists())
        self.assertTrue(L.load("2026-11-01", "cohort.json")["retrospective"])

    def test_body_signature_needs_the_line(self):
        r = ledger.record(item(1, body="nothing here"), "claude-code-line", NOW)
        self.assertFalse(r["body_marker"])
        r = ledger.record(item(1, body="Generated with Claude Code"), "claude-code-line", NOW)
        self.assertTrue(r["body_marker"])

    def pull(self, merged="2026-12-21T10:00:00Z", head="codex/fix", merger="dev", author="dev"):
        return {"merged_at": merged, "closed_at": merged, "user": {"login": author, "type": "User"},
                "head": {"ref": head}, "merged_by": {"login": merger} if merger else None,
                "additions": 10, "deletions": 2, "changed_files": 1, "merge_commit_sha": "abc",
                "base": {"repo": {"stargazers_count": 12, "owner": {"type": "Organization"}}}}

    def test_score_merge(self):
        r = ledger.record(item(1), "codex-branch", NOW)
        m = ledger.score_merge(r, self.pull(), [{"user": {"login": "maint"}, "state": "APPROVED"}])
        self.assertEqual((m["outcome"], m["confirmed"], m["self_merged"], m["reviewed_by_other"]), ("merged", True, True, True))
        m = ledger.score_merge(r, self.pull(head="feature/x", merger="maint"), [{"user": {"login": "dev"}, "state": "COMMENTED"}])
        self.assertEqual((m["confirmed"], m["self_merged"], m["reviewed_by_other"]), (False, False, False))
        late = ledger.score_merge(r, self.pull(merged="2027-01-20T00:00:00Z"), [])
        self.assertEqual(late["outcome"], "open")
        self.assertIsNone(late["merge_commit_sha"])

    def test_score_revert_window(self):
        m = {"merged_at": "2026-12-21T10:00:00Z", "merge_commit_sha": "abc123"}
        r = {"id": "o/r#1"}
        pr = lambda body, when: {"body": body, "created_at": when}
        self.assertTrue(ledger.score_revert(r, m, [pr("Reverts o/r#1", "2026-12-25T00:00:00Z")], [])["reverted"])
        self.assertFalse(ledger.score_revert(r, m, [pr("Reverts o/r#1", "2027-02-25T00:00:00Z")], [])["reverted"])
        self.assertFalse(ledger.score_revert(r, m, [pr("Reverts o/r#12", "2026-12-25T00:00:00Z")], [])["reverted"])
        self.assertFalse(ledger.score_revert(r, m, [pr("Reverts o/r#7", "2026-12-25T00:00:00Z")], [])["reverted"])
        good = {"sha": "def", "commit": {"message": "Revert x\n\nThis reverts commit abc123.", "committer": {"date": "2026-12-22T00:00:00Z"}}}
        self.assertTrue(ledger.score_revert(r, m, [], [good])["reverted"])
        merge_itself = {"sha": "abc123", "commit": {"message": "Merge pull request #1", "committer": {"date": "2026-12-21T10:00:00Z"}}}
        self.assertFalse(ledger.score_revert(r, m, [], [merge_itself])["reverted"])

    def test_score_fix(self):
        m = {"merged_at": "2026-12-01T10:00:00Z", "merge_commit_sha": "m1"}
        r = {"id": "o/r#5", "number": 5}
        pr_files = [{"filename": "a.py", "patch": "@@ -0,0 +3 @@\n+def area(w, h):\n+    return w * h\n+x = 1"},
                    {"filename": "package-lock.json", "patch": "+    \"lodash\": \"4\""}]
        def commit(msg, when, patch, sha="c1", name="a.py"):
            return {"sha": sha, "commit": {"message": msg, "committer": {"date": when}},
                    "files": [{"filename": name, "patch": patch}]}
        both = "-def area(w, h):\n-    return w * h\n+def area(w, h):\n+    return abs(w * h)"
        one = "-    return w * h\n+    return abs(w * h)"
        f = ledger.score_fix(r, m, pr_files, [commit("fix: negative area", "2026-12-05T00:00:00Z", both)])
        self.assertEqual((f["fixed"], f["revised"]), (True, True))
        f = ledger.score_fix(r, m, pr_files, [commit("refactor area", "2026-12-05T00:00:00Z", both)])
        self.assertEqual((f["fixed"], f["revised"]), (False, True))
        f = ledger.score_fix(r, m, pr_files, [commit("fix typo", "2026-12-05T00:00:00Z", one)])
        self.assertFalse(f["fixed"])
        f = ledger.score_fix(r, m, pr_files, [commit("Fix crash from #5", "2026-12-05T00:00:00Z", one)])
        self.assertTrue(f["fixed"])
        f = ledger.score_fix(r, m, pr_files, [commit("Fix crash from #55", "2026-12-05T00:00:00Z", one)])
        self.assertFalse(f["fixed"])
        f = ledger.score_fix(r, m, pr_files, [commit("fix: area", "2027-01-15T00:00:00Z", both)])
        self.assertFalse(f["fixed"])
        f = ledger.score_fix(r, m, pr_files, [commit("Revert \"fix\"", "2026-12-05T00:00:00Z", both)])
        self.assertFalse(f["fixed"])
        f = ledger.score_fix(r, m, pr_files, [commit("fix: deps", "2026-12-05T00:00:00Z",
                                                     '-    "lodash": "4"\n-x = 1', name="package-lock.json")])
        self.assertFalse(f["fixed"])
        big = commit("fix: rework module", "2026-12-05T00:00:00Z",
                     "-def area(w, h):\n-    return w * h\n" + "".join(f"-other_line_{i} = {i}\n" for i in range(10)))
        f = ledger.score_fix(r, m, pr_files, [big])
        self.assertEqual((f["fixed"], f["revised"]), (False, True))
        f = ledger.score_fix(r, m, pr_files, [commit("fix: negative area", "2026-12-05T00:00:00Z", both, sha="abc")])
        self.assertEqual((f["fix_sha"], f["fix_lines_matched"], f["fix_names_pr"]), ("abc", 2, False))
        merge_c = commit("Merge remote-tracking branch 'origin/main' into fix/x", "2026-12-05T00:00:00Z", both)
        self.assertFalse(ledger.score_fix(r, m, pr_files, [merge_c])["fixed"])
        merge_c = {**commit("fix: area", "2026-12-05T00:00:00Z", both), "parents": [{}, {}]}
        self.assertFalse(ledger.score_fix(r, m, pr_files, [merge_c])["fixed"])
        self.assertTrue(ledger.is_fix_message("Fixes #12"))
        self.assertFalse(ledger.is_fix_message("Prefix handling"))
        self.assertFalse(ledger.is_fix_message("Add debugger panel"))
        self.assertFalse(ledger.is_fix_message("fix typo in README"))
        self.assertFalse(ledger.is_fix_message("fix lint"))

    def test_score_due_resumes_and_summarizes(self):
        search, _ = fake_search()
        L = ledger.Ledger(self.root)
        L.seal("2026-12-20", NOW, search)
        n = len(L.load("2026-12-20", "cohort.json")["pull_requests"])

        def merge_fn(r):
            head = {"codex-branch": "codex/x", "cursor-branch": "cursor/x", "copilot-branch": "copilot/x",
                    "claude-code-branch": "claude/x", "opencode-branch": "opencode/x"}.get(r["signature"], "x")
            return self.pull(head=head), []
        later = NOW + timedelta(days=15)
        self.assertEqual(ledger.score_due(L, later, limit=5, merge_fn=merge_fn), 5)
        self.assertFalse(L.load("2026-12-20", "merge-14d.json")["complete"])
        ledger.score_due(L, later, limit=1000, merge_fn=merge_fn)
        self.assertTrue(L.load("2026-12-20", "merge-14d.json")["complete"])
        much_later = NOW + timedelta(days=60)
        ledger.score_due(L, much_later, limit=1000, merge_fn=merge_fn, revert_fn=lambda r, m: ([], []),
                         fix_fn=lambda r, m: ([], []))
        rev = L.load("2026-12-20", "revert-30d.json")
        self.assertTrue(rev["complete"])
        s = ledger_board.summarize(ledger_board.rows(L))
        self.assertEqual(s["codex"]["merged_14d"]["pct"], 100.0)
        self.assertEqual(s["codex"]["reverted_30d"]["pct"], 0.0)
        self.assertEqual(s["codex"]["fixed_30d"]["pct"], 0.0)
        docs = self.root / "docs"
        docs.mkdir()
        ledger_board.write(self.root, docs, "now")
        self.assertIn("OrgCast Ledger", (docs / "ledger.html").read_text())
        published = json.loads((docs / "ledger.json").read_text())["cohorts"]
        self.assertEqual(published["pull_requests"], len(ledger_board.rows(L)))
        self.assertLess(published["pull_requests"], n)
        self.assertNotIn("human", published["agents"])
        self.assertIsNotNone(published["matched"])
        self.assertGreater(published["matched"]["pairs"], 0)

    def test_forecasts_are_sealed_and_learn_from_past(self):
        search, _ = fake_search()
        L = ledger.Ledger(self.root)
        L.seal("2026-12-20", NOW, search)
        fc = L.load("2026-12-20", "forecasts.json")
        self.assertIn("forecasts.json", (self.root / "ledger" / "cohorts" / "2026-12-20" / "SHA256SUMS").read_text())
        self.assertEqual(fc["trained_on"], 0)
        self.assertTrue(all(abs(p - 0.5) < 1e-9 for p in fc["forecasts"].values()))
        c = L.load("2026-12-20", "cohort.json")
        L.save("2026-12-20", "merge-14d.json", {"complete": True, "results": {
            r["id"]: {"confirmed": True, "outcome": "merged" if r["agent"] == "codex" else "closed"} for r in c["pull_requests"]}})
        L.seal("2026-12-21", NOW, search)
        fc = L.load("2026-12-21", "forecasts.json")["forecasts"]
        c2 = {r["id"]: r for r in L.load("2026-12-21", "cohort.json")["pull_requests"]}
        codex = [p for rid, p in fc.items() if c2[rid]["agent"] == "codex"]
        devin = [p for rid, p in fc.items() if c2[rid]["agent"] == "devin"]
        self.assertGreater(min(codex), 0.8)
        self.assertLess(max(devin), 0.2)
        L.save("2026-12-21", "merge-14d.json", {"complete": True, "results": {
            rid: {"confirmed": True, "outcome": "merged" if c2[rid]["agent"] == "codex" else "closed"} for rid in c2}})
        self.assertLess(ledger_board.forecast_scores(L)["brier"], 0.25)

    def test_cap_per_repo_and_author(self):
        rs = [{"id": f"o/r{i % 3}#{i}", "repo": f"o/r{i % 3}", "author": "a" if i < 10 else f"u{i}", "author_is_bot": False}
              for i in range(30)]
        kept = ledger.capped(rs)
        from collections import Counter
        self.assertLessEqual(max(Counter(r["repo"] for r in kept).values()), 2)
        self.assertLessEqual(Counter(r["author"] for r in kept)["a"], 2)
        bots = [{"id": f"o/r{i}#1", "repo": f"o/r{i}", "author": "bot", "author_is_bot": True} for i in range(10)]
        self.assertEqual(len(ledger.capped(bots)), 10)

    def test_wilson(self):
        w = ledger_board.wilson(5, 10)
        self.assertEqual(w["pct"], 50.0)
        self.assertLess(w["lo"], 50)
        self.assertIsNone(ledger_board.wilson(0, 0))


if __name__ == "__main__":
    unittest.main()


class ControlTest(unittest.TestCase):
    def test_each_agent_pull_request_gets_one_human_pair_from_its_repository(self):
        def search(query, per_page=100, page=1):
            assert "-head:claude/" in query and "repo:o/r" in query
            if "created:2026-12-20..2026-12-20" in query:
                return {"items": [item(7), item(8, kind="Bot"), item(9, body="Generated with Claude Code")]}
            return {"items": [item(3)]}
        agents = [{"id": "o/r#1", "repo": "o/r", "number": 1, "agent": "codex", "author": "x", "author_is_bot": False},
                  {"id": "o/r#2", "repo": "o/r", "number": 2, "agent": "codex", "author": "y", "author_is_bot": False}]
        got = ledger.pair_controls("2026-12-20", agents, NOW, search)
        self.assertEqual([(c["control_for"], c["number"], c["control_window"]) for c in got],
                         [("o/r#1", 7, "same-day"), ("o/r#2", 3, "week-before")])
        self.assertTrue(all(c["agent"] == "human" and c["signature"] == "human-control" for c in got))
