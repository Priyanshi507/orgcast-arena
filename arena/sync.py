from datetime import timedelta

from . import config
from .github import list_updated_prs, search_prs

OVERLAP = timedelta(hours=2)


def sync_repo(store, repo, now, log=print):
    """Bring the repo's snapshots up to `now`: a full backfill the first time, then PRs updated since the last sync.

    Updates read the pulls list rather than search: from 20 December 2026 search returned issues for this
    workflow's `is:pr` queries, and the pulls list cannot.
    """
    floor = now - timedelta(days=config.STORE_DAYS)
    mark = store.mark(repo)
    if mark is None:
        prs, cursor = [], floor
        while cursor < now:
            step = min(cursor + timedelta(days=7), now)
            prs.extend(search_prs(repo, "created", cursor, step))
            cursor = step
        how = "backfill"
    else:
        prs = list_updated_prs(repo, mark - OVERLAP)
        how = "update"
    kept = [p for p in prs if p.created_at >= floor]
    store.upsert(kept)
    store.prune(repo, floor)
    store.set_mark(repo, now)
    log(f"{repo}: {how}, {len(kept)} PRs saved")
    return kept
