"""Past rounds rebuilt from the stored snapshots, with their outcomes, as training data.

Each day gets a round at the live arena's time of day. Questions follow the arena's rules (fresh, open,
human-authored pull requests), and every field an entrant sees was known when that round opened.
"""

import gzip
import hashlib
import json
from datetime import timedelta

from . import config
from .baselines import BASELINES, author_record, context, is_returning
from .model import iso, question_id

PER_REPO_PER_DAY = 40


def rows_for_round(store, asked_at, per_repo=PER_REPO_PER_DAY):
    horizon = timedelta(days=config.HORIZON_DAYS)
    floor = asked_at - timedelta(days=config.STORE_DAYS)
    window = asked_at - timedelta(hours=24)
    rows = []
    for repo in config.REPOS:
        prs = store.load(repo, floor, asked_at)
        skip = config.opted_out()
        fresh = [p for p in prs if p.created_at >= window and not p.is_bot and p.open_at(asked_at) and p.author.lower() not in skip]
        if not fresh:
            continue
        fresh.sort(key=lambda p: hashlib.sha256(question_id(repo, p.number, asked_at).encode()).hexdigest())
        ctx = context(prs, asked_at)
        for pr in fresh[:per_repo]:
            q = {"author": pr.author}
            merged, settled = author_record(q, ctx)
            forecasts = {m.name: round(m.predict(q, ctx), 4) for m in BASELINES}
            rows.append({
                "id": question_id(repo, pr.number, asked_at),
                "repo": repo,
                "number": pr.number,
                "title": pr.title,
                "author": pr.author,
                "asked_at": iso(asked_at),
                "resolve_at": iso(asked_at + horizon),
                "author_merged": merged,
                "author_settled": settled,
                "author_returning": is_returning(pr.author, asked_at, ctx["first"]),
                "repo_rate": forecasts["repo-rate"],
                "anchor": forecasts["author-history"],
                "outcome": pr.merged_by(asked_at + horizon),
            })
    return rows


def export(store, first_asked_at, last_asked_at, path):
    """Writes one JSON object per question, newest round last, gzipped."""
    n, day = 0, first_asked_at
    with gzip.open(path, "wt", encoding="utf-8") as out:
        while day <= last_asked_at:
            for row in rows_for_round(store, day):
                out.write(json.dumps(row, sort_keys=True) + "\n")
                n += 1
            day += timedelta(days=1)
    return n
