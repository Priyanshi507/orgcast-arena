import re
import json
import subprocess
import time

from .model import PullRequest, iso, parse_ts

SEARCH_CAP = 1000
PAUSE = 2.2  # authenticated search allows 30 requests a minute


class GitHubError(RuntimeError):
    pass


def _gh(args, retries=4):
    out = None
    for attempt in range(retries):
        out = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
        if out.returncode == 0:
            return json.loads(out.stdout)
        text = (out.stdout + out.stderr).lower()
        if "rate limit" in text or "secondary" in text or "502" in text or "503" in text:
            time.sleep(30 * (attempt + 1))
            continue
        break
    raise GitHubError(f"gh api {' '.join(args)}: {(out.stdout or out.stderr).strip()[:300]}")


def _search_page(query, page):
    data = _gh(["-X", "GET", "search/issues", "-f", f"q={query}",
                "-f", "per_page=100", "-f", f"page={page}"])
    time.sleep(PAUSE)
    return data


def to_pr(repo, item):
    return PullRequest(
        repo=repo,
        number=item["number"],
        title=item["title"][:300],
        author=item["user"]["login"],
        created_at=parse_ts(item["created_at"]),
        closed_at=parse_ts(item["closed_at"]),
        merged_at=parse_ts((item.get("pull_request") or {}).get("merged_at")),
    )


def search_prs(repo, field, start, end):
    """PRs whose `field` (created or updated) falls in [start, end]; halves the range when search would truncate."""
    query = f"repo:{repo} is:pr {field}:{iso(start)}..{iso(end)}"
    first = _search_page(query, 1)
    total = first["total_count"]
    if total > SEARCH_CAP and (end - start).total_seconds() > 60:
        mid = start + (end - start) / 2
        return search_prs(repo, field, start, mid) + search_prs(repo, field, mid, end)
    items = list(first["items"])
    page = 2
    while len(items) < min(total, SEARCH_CAP):
        batch = _search_page(query, page)["items"]
        if not batch:
            break
        items.extend(batch)
        page += 1
    if total > SEARCH_CAP:
        raise GitHubError(f"{query}: {total} results in under a minute, cannot split further")
    return only_pull_requests(repo, items)


def list_updated_prs(repo, since, max_pages=30):
    """Pull requests updated at or after `since`, newest first, from the pulls list (which holds only pull requests)."""
    out = []
    for page in range(1, max_pages + 1):
        batch = _gh(["-X", "GET", f"repos/{repo}/pulls", "-f", "state=all", "-f", "sort=updated",
                     "-f", "direction=desc", "-f", "per_page=100", "-f", f"page={page}"])
        for d in batch:
            if parse_ts(d["updated_at"]) < since:
                return out
            out.append(_pr(repo, d))
        if len(batch) < 100:
            return out
    raise GitHubError(f"{repo}: more than {max_pages * 100} pull requests updated since {iso(since)}")


class NotPullRequests(GitHubError):
    pass


def only_pull_requests(repo, items):
    """Search can hand back issues for an is:pr query (it did for this workflow's token from 20 Dec 2026), so check each item."""
    prs = [to_pr(repo, it) for it in items if it.get("pull_request")]
    if len(prs) < len(items):
        raise NotPullRequests(f"{repo}: search returned {len(items) - len(prs)} issues among {len(items)} results for an is:pr query")
    return prs


LANDED = re.compile(r"Landed (?:manually )?in\W*(?:https://github\.com/[^/\s]+/[^/\s]+/commit/)?[0-9a-f]{7,40}", re.IGNORECASE)


def landed_outside_github(body):
    """Node.js-style landings: the commit is pushed by a tool and the pull request is closed with a "Landed in <sha>" note."""
    return bool(LANDED.search(body or ""))


def fetch_pr_detail(repo, number):
    d = _gh([f"repos/{repo}/pulls/{number}"])
    return _pr(repo, d), d


def fetch_pr(repo, number):
    """Current state of one PR from the REST API, used to resolve questions."""
    return fetch_pr_detail(repo, number)[0]


def _pr(repo, d):
    return PullRequest(
        repo=repo,
        number=d["number"],
        title=d["title"][:300],
        author=d["user"]["login"],
        created_at=parse_ts(d["created_at"]),
        closed_at=parse_ts(d["closed_at"]),
        merged_at=parse_ts(d["merged_at"]),
    )
