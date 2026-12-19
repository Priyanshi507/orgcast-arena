"""Each day, the full picture of a sample of fresh pull requests, saved at question time.

GitHub only shows a pull request as it is now: its description, size and labels can all change after a
question is asked, and some of those changes follow from the outcome. Saving them when the question opens
keeps every field honest, so later training data can use rich context without leaking the answer.
"""

import gzip
import hashlib
import json
from datetime import timedelta

from . import config
from .github import _gh
from .model import iso, question_id

PER_REPO_PER_DAY = 15
BODY_CHARS = 2000
TAIL_CHARS = 600  # disclosure sections usually close the description, past the first 2000 characters
FILES = 30

# Public signs that a coding agent wrote the change: branch prefixes the agents create and links or lines
# they add to descriptions. The raw branch and description are kept too, so the rule can be revised later.
AGENT_BRANCHES = {"copilot/": "copilot", "codex/": "codex", "cursor/": "cursor", "claude/": "claude-code"}
AGENT_MARKERS = {"generated with [claude code]": "claude-code", "generated with claude code": "claude-code",
                 "co-authored-by: claude": "claude-code", "chatgpt.com/codex": "codex", "app.devin.ai": "devin"}


def agent_signal(head_ref, body):
    ref = (head_ref or "").lower()
    for prefix, name in AGENT_BRANCHES.items():
        if ref.startswith(prefix):
            return name
    text = (body or "").lower()
    for marker, name in AGENT_MARKERS.items():
        if marker in text:
            return name
    return None


def fetch_context(repo, number):
    d = _gh([f"repos/{repo}/pulls/{number}"])
    files = _gh(["-X", "GET", f"repos/{repo}/pulls/{number}/files", "-f", f"per_page={FILES}"])
    head = d.get("head") or {}
    head_repo = head.get("repo") or {}
    body = d.get("body") or ""
    from .aihelp import classify
    return {
        "body": body[:BODY_CHARS],
        "body_tail": body[max(BODY_CHARS, len(body) - TAIL_CHARS):],
        "head_ref": head.get("ref"),
        "agent": agent_signal(head.get("ref"), body),
        "ai_help": classify(body, head.get("ref")),
        "draft": bool(d.get("draft")),
        "author_association": d.get("author_association"),
        "additions": d.get("additions"),
        "deletions": d.get("deletions"),
        "changed_files": d.get("changed_files"),
        "commits": d.get("commits"),
        "comments": d.get("comments"),
        "review_comments": d.get("review_comments"),
        "labels": [lb["name"] for lb in d.get("labels") or []],
        "requested_reviewers": len(d.get("requested_reviewers") or []),
        "requested_teams": len(d.get("requested_teams") or []),
        "base_ref": (d.get("base") or {}).get("ref"),
        "from_fork": head_repo.get("full_name") not in (None, repo),
        "files": [
            {"path": f["filename"], "status": f["status"], "additions": f["additions"], "deletions": f["deletions"]}
            for f in files
        ],
    }


def pick(store, repo, asked_at, per_repo):
    """The arena's question pool for this moment, in the arena's hash order, so the arena's own questions come first."""
    window = asked_at - timedelta(hours=24)
    fresh = [p for p in store.load(repo, window, asked_at) if not p.is_bot and p.open_at(asked_at)]
    fresh.sort(key=lambda p: hashlib.sha256(question_id(repo, p.number, asked_at).encode()).hexdigest())
    return fresh[:per_repo]


def capture(store, asked_at, out_dir, per_repo=PER_REPO_PER_DAY, fetch=fetch_context, log=print):
    """Writes data/context/<day>.jsonl.gz once per day; one project's failure skips only that project."""
    path = out_dir / f"{asked_at.strftime('%Y-%m-%d')}.jsonl.gz"
    if path.exists():
        return 0
    rows = []
    for repo in config.REPOS:
        for pr in pick(store, repo, asked_at, per_repo):
            try:
                ctx = fetch(repo, pr.number)
            except Exception as e:  # a deleted PR or an API hiccup must not stop the day
                log(f"{repo}#{pr.number}: context failed: {str(e)[:160]}")
                continue
            rows.append({"id": question_id(repo, pr.number, asked_at), "repo": repo, "number": pr.number,
                         "captured_at": iso(asked_at), **ctx})
    out_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    log(f"context: {len(rows)} pull requests saved")
    return len(rows)


def load(out_dir):
    out = {}
    for path in sorted(out_dir.glob("*.jsonl.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[r["id"]] = r
    return out


SEALED_FIELDS = ("ai_help", "agent", "author_association", "draft", "additions", "deletions", "changed_files")


def seal_round_context(day_dir, questions, saved, fetch=fetch_context, log=print):
    """A few context fields per arena question, written into the round before its checksums, so they are sealed too."""
    out = {}
    for q in questions:
        ctx = saved.get(q["id"])
        if ctx is None:
            try:
                ctx = fetch(q["repo"], q["number"])
            except Exception as e:
                log(f"{q['id']}: context failed: {str(e)[:160]}")
                continue
        out[q["id"]] = {k: ctx.get(k) for k in SEALED_FIELDS}
    (day_dir / "context.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return out
