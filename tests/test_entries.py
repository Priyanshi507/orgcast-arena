import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from arena import board, entries
from arena.model import iso
from arena.rounds import Rounds
from tests.test_arena import T0

DAY = T0.strftime("%Y-%m-%d")
Q1, Q2 = f"o/r#1@{DAY}", f"o/r#2@{DAY}"


def issue(n, login, created, body, edited=None, title=f"Entry: {DAY}"):
    return {"number": n, "title": title, "body": body, "createdAt": iso(created),
            "lastEditedAt": iso(edited) if edited else None, "author": {"login": login} if login else None}


class EntriesTest(unittest.TestCase):
    def setUp(self):
        self.rounds = Rounds(Path(tempfile.mkdtemp()))
        self.rounds.write_questions({
            "asked_at": iso(T0), "resolve_at": iso(T0 + timedelta(days=14)), "question": "?",
            "questions": [{"id": Q1, "repo": "o/r", "number": 1}, {"id": Q2, "repo": "o/r", "number": 2}]})
        self.due = T0 + timedelta(hours=entries.ENTRY_HOURS)

    def test_parse(self):
        got, why = entries.parse_forecasts(f'### Forecasts\n\n```json\n{{"{Q1}": 0.7, "x": 0.5, "{Q2}": 1.5}}\n```', {Q1, Q2})
        self.assertEqual((got, why), ({Q1: 0.7}, None))
        self.assertIsNotNone(entries.parse_forecasts("no json", {Q1})[1])

    def test_only_entries_opened_and_edited_in_time_are_sealed(self):
        body = json.dumps({Q1: 0.8, Q2: 0.1})
        issues = [
            issue(1, "Alice", T0 + timedelta(hours=1), body),
            issue(2, "bob", T0 + timedelta(hours=1), body, edited=self.due + timedelta(minutes=1)),
            issue(3, "carol", self.due + timedelta(minutes=1), body),
            issue(4, "dave", T0 + timedelta(hours=1), body, title="Entry: 2026-01-01"),
            issue(5, "alice", T0 + timedelta(hours=2), json.dumps({Q1: 0.6})),
        ]
        self.assertEqual(entries.seal_entries(self.rounds, self.due - timedelta(minutes=1), issues, log=lambda *_: None), [])
        self.assertEqual(entries.seal_entries(self.rounds, self.due, issues, log=lambda *_: None), [DAY])
        got = entries.entry_forecasts(self.rounds, DAY)
        self.assertEqual(got, {"entry-alice": {Q1: 0.6}})
        record = json.loads((self.rounds.dir(DAY) / "entries.json").read_text())["entries"]
        reasons = {r["issue"]: r.get("rejected") for r in record}
        self.assertEqual(reasons[1], "replaced by a later entry")
        self.assertEqual(reasons[2], "edited after the entry deadline")
        self.assertEqual(reasons[3], "opened after the entry deadline")
        self.assertNotIn(4, reasons)
        self.assertTrue((self.rounds.dir(DAY) / "ENTRIES.SHA256SUMS").exists())
        self.assertEqual(entries.seal_entries(self.rounds, self.due, issues, log=lambda *_: None), [])

    def test_questions_settled_before_the_deadline_are_not_scored(self):
        entries.seal_entries(self.rounds, self.due, [issue(1, "alice", T0, json.dumps({Q1: 0.9, Q2: 0.9}))], log=lambda *_: None)
        self.rounds.write_resolutions(DAY, {
            Q1: {"outcome": True, "merged_at": iso(T0 + timedelta(hours=1)), "closed_at": iso(T0 + timedelta(hours=1))},
            Q2: {"outcome": True, "merged_at": iso(T0 + timedelta(days=2)), "closed_at": None}})
        rows = [r for r in board.collect(self.rounds) if r["entrant"] == "entry-alice"]
        self.assertEqual([r["id"] for r in rows], [Q2])


if __name__ == "__main__":
    unittest.main()
