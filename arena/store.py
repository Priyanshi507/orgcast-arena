"""PR snapshots kept in the repo, one file per project per opening day, so a daily update touches only recent files."""

import json
from datetime import timedelta
from pathlib import Path

from .model import PullRequest, iso, parse_ts


class Store:
    def __init__(self, root):
        self.root = Path(root)

    def _dir(self, repo):
        return self.root / repo.replace("/", "__")

    def _file(self, repo, day):
        return self._dir(repo) / f"{day.isoformat()}.jsonl"

    def _read(self, path):
        if not path.exists():
            return {}
        rows = (json.loads(line) for line in path.read_text().splitlines() if line.strip())
        return {r["number"]: PullRequest.from_json(r) for r in rows}

    def upsert(self, prs):
        by_file = {}
        for pr in prs:
            by_file.setdefault(self._file(pr.repo, pr.created_at.date()), []).append(pr)
        for path, batch in by_file.items():
            current = self._read(path)
            for pr in batch:
                current[pr.number] = pr
            path.parent.mkdir(parents=True, exist_ok=True)
            ordered = sorted(current.values(), key=lambda p: (p.created_at, p.number))
            path.write_text("".join(json.dumps(p.to_json(), sort_keys=True) + "\n" for p in ordered))

    def load(self, repo, start, end):
        """PRs opened in [start, end)."""
        out = []
        day = start.date()
        while day <= end.date():
            out.extend(p for p in self._read(self._file(repo, day)).values() if start <= p.created_at < end)
            day += timedelta(days=1)
        return sorted(out, key=lambda p: (p.created_at, p.number))

    def remove(self, repo, numbers):
        """Drops the given numbers from every file of the repo; returns how many were removed."""
        numbers, n = set(numbers), 0
        for path in sorted(self._dir(repo).glob("*.jsonl")):
            current = self._read(path)
            keep = {k: v for k, v in current.items() if k not in numbers}
            if len(keep) < len(current):
                n += len(current) - len(keep)
                ordered = sorted(keep.values(), key=lambda p: (p.created_at, p.number))
                path.write_text("".join(json.dumps(p.to_json(), sort_keys=True) + "\n" for p in ordered))
        return n

    def prune(self, repo, before):
        for path in self._dir(repo).glob("*.jsonl"):
            if path.stem < before.date().isoformat():
                path.unlink()

    def mark(self, repo):
        path = self._dir(repo) / "_synced.json"
        return parse_ts(json.loads(path.read_text())["until"]) if path.exists() else None

    def set_mark(self, repo, until):
        path = self._dir(repo) / "_synced.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"until": iso(until)}) + "\n")
