import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from arena import baselines, board, config, llm
from arena.model import PullRequest, iso
from arena.resolve import resolve_due
from arena.rounds import Rounds, baseline_forecasts, make_questions
from arena.store import Store

T0 = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)
REPO = config.REPOS[0]


def pr(n, created, author="alice", closed=None, merged=None, repo=REPO, title="Fix a bug"):
    return PullRequest(repo, n, title, author, created, closed, merged)


class StoreTest(unittest.TestCase):
    def test_upsert_replaces_by_number_and_loads_by_window(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            s.upsert([pr(1, T0 - timedelta(days=2)), pr(2, T0 - timedelta(hours=3))])
            s.upsert([pr(1, T0 - timedelta(days=2), merged=T0, closed=T0)])
            got = s.load(REPO, T0 - timedelta(days=3), T0)
            self.assertEqual([p.number for p in got], [1, 2])
            self.assertEqual(got[0].merged_at, T0)
            self.assertEqual(s.load(REPO, T0 - timedelta(days=1), T0)[0].number, 2)

    def test_prune_and_mark(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            s.upsert([pr(1, T0 - timedelta(days=90)), pr(2, T0)])
            s.prune(REPO, T0 - timedelta(days=80))
            self.assertEqual([p.number for p in s.load(REPO, T0 - timedelta(days=100), T0 + timedelta(days=1))], [2])
            self.assertIsNone(s.mark(REPO))
            s.set_mark(REPO, T0)
            self.assertEqual(s.mark(REPO), T0)


class BaselineTest(unittest.TestCase):
    def test_history_uses_only_answers_known_when_asked(self):
        old = T0 - timedelta(days=20)
        recent = T0 - timedelta(days=5)  # its 14-day window has not closed yet
        prs = [
            pr(1, old, merged=old + timedelta(days=2), closed=old + timedelta(days=2)),
            pr(2, recent, merged=recent + timedelta(days=1), closed=recent + timedelta(days=1)),
            pr(3, old, closed=old + timedelta(hours=1)),  # closed before the 12 h ask, so never a question
            pr(4, old, author="dependabot[bot]", merged=old + timedelta(days=1), closed=old + timedelta(days=1)),
        ]
        known = baselines.history_outcomes(prs, T0)
        self.assertEqual([(p.number, o) for p, o in known], [(1, True)])

    def test_merge_after_the_ask_does_not_leak(self):
        created = T0 - timedelta(days=16)
        late = pr(1, created, merged=T0 + timedelta(days=1), closed=T0 + timedelta(days=1))
        known = baselines.history_outcomes([late], T0)
        self.assertEqual([o for _, o in known], [False])

    def test_author_history_moves_toward_author_record(self):
        base = T0 - timedelta(days=30)
        prs = [pr(50, base - timedelta(days=10), author="alice", merged=base - timedelta(days=9),
                  closed=base - timedelta(days=9))]
        prs += [pr(i, base + timedelta(hours=i), author="alice", merged=base + timedelta(hours=i, days=1),
                   closed=base + timedelta(hours=i, days=1)) for i in range(10)]
        prs += [pr(100 + i, base + timedelta(hours=i), author=f"new{i}", closed=base + timedelta(hours=i, days=2))
                for i in range(10)]
        ctx = baselines.context(prs, T0)
        alice = baselines.AuthorHistory().predict({"author": "alice"}, ctx)
        stranger = baselines.AuthorHistory().predict({"author": "zed"}, ctx)
        repo = baselines.RepoRate().predict({"author": "zed"}, ctx)
        self.assertGreater(alice, 0.75)
        self.assertLess(stranger, repo)
        self.assertEqual(baselines.author_record({"author": "alice"}, ctx), (11, 11))

    def test_returning_is_judged_at_each_pr_time(self):
        first = {"bob": T0 - timedelta(days=5)}
        self.assertFalse(baselines.is_returning("bob", T0 - timedelta(days=6), first))
        self.assertTrue(baselines.is_returning("bob", T0, first))
        self.assertFalse(baselines.is_returning("carol", T0, first))


class RoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "prs")
        self.rounds = Rounds(Path(self.tmp.name) / "rounds")

    def tearDown(self):
        self.tmp.cleanup()

    def test_questions_are_fresh_open_human_prs_and_capped(self):
        fresh = [pr(i, T0 - timedelta(hours=1 + i % 20)) for i in range(20)]
        others = [
            pr(900, T0 - timedelta(hours=2), closed=T0 - timedelta(hours=1)),
            pr(901, T0 - timedelta(hours=30)),
            pr(902, T0 - timedelta(hours=2), author="renovate[bot]"),
            pr(903, T0 - timedelta(hours=2), closed=T0 + timedelta(minutes=5)),  # closed after the ask: still open then
        ]
        self.store.upsert(fresh + others)
        r = make_questions(self.store, T0)
        numbers = {q["number"] for q in r["questions"]}
        self.assertEqual(len(numbers), config.QUESTIONS_PER_REPO)
        self.assertFalse(numbers & {900, 901, 902})
        self.assertEqual(r["resolve_at"], iso(T0 + timedelta(days=config.HORIZON_DAYS)))
        self.assertEqual(make_questions(self.store, T0)["questions"], r["questions"])

    def test_since_avoids_asking_twice(self):
        self.store.upsert([pr(1, T0 - timedelta(hours=10)), pr(2, T0 - timedelta(hours=2))])
        r = make_questions(self.store, T0, since=T0 - timedelta(hours=5))
        self.assertEqual([q["number"] for q in r["questions"]], [2])

    def test_full_round_resolves_and_scores(self):
        self.store.upsert([pr(i, T0 - timedelta(hours=2), author=f"a{i}") for i in range(5)])
        r = make_questions(self.store, T0)
        day = self.rounds.write_questions(r)
        with self.assertRaises(FileExistsError):
            self.rounds.write_questions(r)
        for name, fc in baseline_forecasts(self.store, r).items():
            self.rounds.write_forecasts(day, name, fc)
        with self.assertRaises(ValueError):
            self.rounds.write_forecasts(day, "bad", {"nope": 0.5})
        self.rounds.write_checksums(day)

        merged = {q["number"]: q["number"] % 2 == 0 for q in r["questions"]}
        landed = next(n for n, m in merged.items() if not m)

        def fake_fetch(repo, n):
            when = T0 + timedelta(days=3) if merged[n] else None
            body = "Landed in 1a2b3c4d" if n == landed else ""
            closed = T0 + timedelta(days=2) if n == landed else when
            return pr(n, T0 - timedelta(hours=2), merged=when, closed=closed), {"body": body}

        self.assertEqual(resolve_due(self.rounds, T0 + timedelta(days=13), fetch=fake_fetch, log=lambda m: None), [])
        done = resolve_due(self.rounds, T0 + timedelta(days=15), fetch=fake_fetch, log=lambda m: None)
        self.assertEqual(done, [day])
        res = self.rounds.resolutions(day)
        self.assertEqual(sorted(v["outcome"] for v in res.values()), sorted(merged.values()))
        flagged = [k for k, v in res.items() if v.get("landed_outside_github")]
        self.assertEqual(len(flagged), 1)
        self.assertFalse(res[flagged[0]]["outcome"])
        rows = board.collect(self.rounds)
        self.assertEqual(len(rows), 5 * 3)
        table = board.leaderboard(rows)
        const = next(t for t in table if t["entrant"] == "always-50")
        self.assertAlmostEqual(const["brier"], 0.25)
        board.write_site(self.rounds, Path(self.tmp.name) / "docs", "now")
        page = (Path(self.tmp.name) / "docs" / "index.html").read_text()
        self.assertIn("always-50", page)
        sums = (self.rounds.dir(day) / "SHA256SUMS").read_text()
        self.assertIn("forecasts/author-history.json", sums)
        self.assertNotIn("resolutions.json", sums)
        with self.assertRaises(FileExistsError):
            self.rounds.write_checksums(day)


class BoardTest(unittest.TestCase):
    def test_paired_gain_needs_enough_questions_and_has_an_interval(self):
        rows = []
        for i in range(40):
            o = i % 2 == 0
            qid = f"o/r{i % 5}#{i}@2026-12-19"
            rows.append({"id": qid, "entrant": "author-history", "p": 0.5, "o": o})
            rows.append({"id": qid, "entrant": "sharp", "p": 0.8 if o else 0.2, "o": o})
        g = board.paired_gain(rows, "sharp")
        self.assertAlmostEqual(g["gain"], 0.25 - 0.04)
        self.assertLessEqual(g["lo"], g["gain"])
        self.assertEqual(g["projects"], 5)
        self.assertIsNone(board.paired_gain(rows[:10], "sharp"))
        cal = board.calibration(rows, "sharp")
        self.assertEqual([(c["n"], c["merged"]) for c in cal], [(20, 0.0), (20, 1.0)])


class LlmTest(unittest.TestCase):
    def test_parse_reply_clips_and_ignores_unknown(self):
        got = llm.parse_reply('Sure.\n{"12": 0.99, "#13": "0.4", "99": 0.5, "x": 1}', {12, 13})
        self.assertEqual(got, {12: 0.98, 13: 0.4})
        self.assertEqual(llm.parse_reply("no json", {1}), {})

    def test_forecast_batches_by_project_and_survives_failures(self):
        rnd = {"resolve_at": "2027-01-02T00:00:00Z", "questions": [
            {"id": "a#1@d", "repo": "a", "number": 1, "title": "t", "author": "x"},
            {"id": "b#2@d", "repo": "b", "number": 2, "title": "t", "author": "y"},
        ]}
        calls = []

        def post(model, prompt, key):
            calls.append(prompt)
            if "in b" in prompt:
                raise TimeoutError("slow")
            return json.dumps({"1": 0.7})

        import arena.llm as m
        sleep = m.time.sleep
        m.time.sleep = lambda s: None
        try:
            out = llm.forecast(rnd, {"a#1@d": 0.5, "b#2@d": 0.5}, {"a#1@d": (1, 2), "b#2@d": (0, 0)},
                               "z/model:free", "k", post=post, log=lambda m: None)
        finally:
            m.time.sleep = sleep
        self.assertEqual(out, {"a#1@d": 0.7})
        self.assertEqual(len(calls), 2)
        self.assertEqual(llm.entrant_name("openrouter/z-ai/glm-5.3:free"), "llm-glm-5.3-free")


if __name__ == "__main__":
    unittest.main()


class ExportTest(unittest.TestCase):
    def test_rows_use_only_the_past_and_label_with_the_future(self):
        from arena.export import rows_for_round
        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            old = T0 - timedelta(days=30)
            s.upsert([
                pr(1, old, author="bob", merged=old + timedelta(days=1), closed=old + timedelta(days=1)),
                pr(2, T0 - timedelta(days=2), author="bob", merged=T0 + timedelta(days=1), closed=T0 + timedelta(days=1)),
                pr(3, T0 - timedelta(hours=3), author="bob", merged=T0 + timedelta(days=3), closed=T0 + timedelta(days=3)),
            ])
            rows = rows_for_round(s, T0)
            self.assertEqual([r["number"] for r in rows], [3])
            row = rows[0]
            self.assertTrue(row["outcome"])
            self.assertEqual((row["author_merged"], row["author_settled"]), (1, 1))  # PR 2's later merge is unknown
            self.assertTrue(row["author_returning"])


class ConfiguredTest(unittest.TestCase):
    def test_empty_variables_mean_defaults(self):
        import os
        from unittest import mock
        blank = {"OPENROUTER_API_KEY": "", "GROQ_API_KEY": "", "GEMINI_API_KEY": "", "ARENA_MODELS": "", "ARENA_MAX_CALLS": ""}
        with mock.patch.dict(os.environ, blank):
            keys, models, calls = llm.configured()
            self.assertEqual((models, calls), ([], 25))
        with mock.patch.dict(os.environ, {**blank, "GROQ_API_KEY": "gsk_x"}):
            keys, models, calls = llm.configured()
            self.assertEqual(models, ["groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-20b", "groq:qwen/qwen3.8-27b"])
            self.assertEqual(llm.entrant_name(models[0]), "llm-gpt-oss-120b")


def test_auc_matches_pairwise_count_with_ties():
    import itertools
    from arena.board import auc
    pairs = [(0.9, True), (0.8, False), (0.8, True), (0.4, True), (0.3, False), (0.1, False), (0.4, False)]
    pos = [p for p, o in pairs if o]
    neg = [p for p, o in pairs if not o]
    expect = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a, b in itertools.product(pos, neg)) / (len(pos) * len(neg))
    assert abs(auc(pairs) - expect) < 1e-12
    assert auc([(0.2, True), (0.7, True)]) is None
    assert auc([(0.1, False), (0.9, True)]) == 1.0


def _item(n, pr=True, updated="2026-12-24T10:00:00Z"):
    d = {"number": n, "title": "t", "user": {"login": "a"}, "created_at": "2026-12-24T09:00:00Z",
         "closed_at": None, "merged_at": None, "updated_at": updated}
    if pr:
        d["pull_request"] = {"merged_at": None}
    return d


def test_search_results_with_issues_are_refused():
    import pytest
    from arena import github
    assert len(github.only_pull_requests("o/r", [_item(1), _item(2)])) == 2
    with pytest.raises(github.NotPullRequests):
        github.only_pull_requests("o/r", [_item(1), _item(2, pr=False)])


def test_pull_list_stops_at_the_last_sync(monkeypatch):
    from arena import github
    from arena.model import parse_ts
    pages = [[_item(5, updated="2026-12-24T12:00:00Z"), _item(4, updated="2026-12-24T08:00:00Z"), _item(3, updated="2026-12-23T00:00:00Z")]]
    monkeypatch.setattr(github, "_gh", lambda args: pages[0])
    got = github.list_updated_prs("o/r", parse_ts("2026-12-24T07:00:00Z"))
    assert [p.number for p in got] == [5, 4]


class BenchmarkTest(unittest.TestCase):
    def test_month_table_and_export_use_only_resolved_non_void_questions(self):
        from arena import benchmark
        rows = []
        for i in range(30):
            for e, p in (("author-history", 0.6), ("llm-x", 0.7 if i % 2 == 0 else 0.3)):
                rows.append({"day": "2027-01-0" + str(1 + i % 3), "id": f"o/r{i % 4}#{i}@d", "repo": f"o/r{i % 4}",
                             "entrant": e, "p": p, "o": i % 2 == 0})
        t = benchmark.month_table(rows, "2027-01")
        self.assertEqual((t["rounds"], t["questions"], t["shared_questions"]), (3, 30, 30))
        self.assertEqual(t["entrants"][0]["entrant"], "llm-x")
        partial = [r for r in rows if not (r["entrant"] == "llm-x" and r["repo"] == "o/r0")]
        t2 = benchmark.month_table(partial, "2027-01")
        self.assertEqual(t2["shared_questions"], 22)
        x = next(e for e in t2["entrants"] if e["entrant"] == "llm-x")
        self.assertEqual((x["answered"], x["questions"]), (22, 22))
        self.assertIsNone(benchmark.month_table(rows, "2027-02"))
        page = benchmark.render([t], {"2027-01": 30}, "now")
        self.assertIn("llm-x", page)
        self.assertIn("2027-01.jsonl.gz", page)


def test_rate_limited_projects_are_retried_not_dropped(monkeypatch):
    import json as _json
    from arena import llm
    from arena.modeltest import RateLimited
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    rnd = {"resolve_at": "2027-01-02T00:00:00Z", "questions": [{"id": "a#1@d", "repo": "a", "number": 1, "title": "t", "author": "x"}]}
    tries = []

    def post(model, prompt, key):
        tries.append(1)
        if len(tries) < 3:
            raise RateLimited("tokens per minute")
        return _json.dumps({"1": 0.6})
    assert llm.forecast(rnd, {"a#1@d": 0.5}, {"a#1@d": (1, 2)}, "groq:m", {"groq": "k"}, post=post, log=lambda m: None) == {"a#1@d": 0.6}
    assert len(tries) == 3
