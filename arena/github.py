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
    return [to_pr(repo, it) for it in items]


def fetch_pr(repo, number):
    """Current state of one PR from the REST API, used to resolve questions."""
    d = _gh([f"repos/{repo}/pulls/{number}"])
    return PullRequest(
        repo=repo,
        number=d["number"],
        title=d["title"][:300],
        author=d["user"]["login"],
        created_at=parse_ts(d["created_at"]),
        closed_at=parse_ts(d["closed_at"]),
        merged_at=parse_ts(d["merged_at"]),
    )
