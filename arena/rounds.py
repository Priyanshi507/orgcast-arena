"""A round is one day's questions, every entrant's forecasts on them, and later their resolutions."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

from . import config
from .baselines import BASELINES, context
from .model import iso, parse_ts, question_id


def _pick_key(qid):
    return hashlib.sha256(qid.encode()).hexdigest()


def make_questions(store, asked_at, since=None):
    """PRs opened in the 24 hours before `asked_at` (or since the last round, if later) and still open then."""
    window_start = max(asked_at - timedelta(hours=24), since) if since else asked_at - timedelta(hours=24)
    questions = []
    skip = config.opted_out()
    for repo in config.REPOS:
        fresh = [p for p in store.load(repo, window_start, asked_at)
                 if not p.is_bot and p.open_at(asked_at) and p.author.lower() not in skip]
        # A hash of the id picks the sample, so nobody (us included) chooses which PRs get asked about.
        fresh.sort(key=lambda p: _pick_key(question_id(repo, p.number, asked_at)))
        for pr in fresh[:config.QUESTIONS_PER_REPO]:
            questions.append({
                "id": question_id(repo, pr.number, asked_at),
                "repo": repo,
                "number": pr.number,
                "url": f"https://github.com/{repo}/pull/{pr.number}",
                "title": pr.title,
                "author": pr.author,
                "created_at": iso(pr.created_at),
            })
    resolve_at = asked_at + timedelta(days=config.HORIZON_DAYS)
    return {
        "asked_at": iso(asked_at),
        "resolve_at": iso(resolve_at),
        "question": f"Will this pull request be merged by {iso(resolve_at)}?",
        "questions": questions,
    }


def baseline_forecasts(store, round_):
    asked_at = parse_ts(round_["asked_at"])
    floor = asked_at - timedelta(days=config.STORE_DAYS)
    ctx = {repo: context(store.load(repo, floor, asked_at), asked_at) for repo in config.REPOS}
    out = {}
    for model in BASELINES:
        out[model.name] = {q["id"]: round(model.predict(q, ctx[q["repo"]]), 4) for q in round_["questions"]}
    return out


class Rounds:
    def __init__(self, root):
        self.root = Path(root)

    def dir(self, day):
        return self.root / day

    def days(self):
        return sorted(p.name for p in self.root.glob("*") if (p / "questions.json").exists())

    def last_asked_at(self):
        days = self.days()
        return parse_ts(self.questions(days[-1])["asked_at"]) if days else None

    def write_questions(self, round_):
        day = round_["asked_at"][:10]
        path = self.dir(day) / "questions.json"
        if path.exists():
            raise FileExistsError(f"round {day} already has questions")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(round_, indent=1) + "\n")
        return day

    def questions(self, day):
        return json.loads((self.dir(day) / "questions.json").read_text())

    def write_forecasts(self, day, entrant, forecasts):
        ids = {q["id"] for q in self.questions(day)["questions"]}
        unknown = set(forecasts) - ids
        if unknown:
            raise ValueError(f"forecasts for unknown questions: {sorted(unknown)[:3]}")
        bad = [k for k, p in forecasts.items() if not 0.0 <= p <= 1.0]
        if bad:
            raise ValueError(f"probabilities outside 0-1: {bad[:3]}")
        path = self.dir(day) / "forecasts" / f"{entrant}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(sorted(forecasts.items())), indent=1) + "\n")

    def forecasts(self, day):
        folder = self.dir(day) / "forecasts"
        return {p.stem: json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))}

    def resolutions(self, day):
        path = self.dir(day) / "resolutions.json"
        return json.loads(path.read_text()) if path.exists() else None

    def write_resolutions(self, day, resolutions):
        (self.dir(day) / "resolutions.json").write_text(json.dumps(resolutions, indent=1, sort_keys=True) + "\n")

    def write_checksums(self, day):
        """SHA-256 of the questions and forecasts when the round opens; written once and timestamped, so a later edit shows."""
        folder = self.dir(day)
        if (folder / "SHA256SUMS").exists():
            raise FileExistsError(f"round {day} checksums already written")
        lines = []
        for path in sorted(folder.rglob("*.json")):
            rel = path.relative_to(folder).as_posix()
            lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {rel}")
        (folder / "SHA256SUMS").write_text("\n".join(lines) + "\n")
