"""One-off repair of the 20-24 December 2026 sync fault, kept so the fix can be checked.

From 20 December the daily workflow's searches for `is:pr` came back with issues instead, and the
store saved them as pull requests. This drops every issue number that search lists for each project,
then reloads the pull requests updated since the fault began.
"""

from datetime import timedelta

from . import config
from .github import _search_page, search_prs
from .model import iso, parse_ts

FAULT_START = parse_ts("2026-12-20T15:00:00Z")


def issue_numbers(repo, start, end):
    query = f"repo:{repo} is:issue updated:{iso(start)}..{iso(end)}"
    first = _search_page(query, 1)
    if first["total_count"] > 1000 and (end - start) > timedelta(minutes=10):
        mid = start + (end - start) / 2
        return issue_numbers(repo, start, mid) | issue_numbers(repo, mid, end)
    items, page = list(first["items"]), 2
    while len(items) < min(first["total_count"], 1000):
        batch = _search_page(query, page)["items"]
        if not batch:
            break
        items.extend(batch)
        page += 1
    return {it["number"] for it in items if not it.get("pull_request")}


def repair(store, now, log=print):
    report = {}
    for repo in config.REPOS:
        issues = issue_numbers(repo, FAULT_START - timedelta(hours=2), now)
        removed = store.remove(repo, issues)
        floor = now - timedelta(days=config.STORE_DAYS)
        prs = [p for p in search_prs(repo, "updated", FAULT_START - timedelta(hours=2), now) if p.created_at >= floor]
        store.upsert(prs)
        store.set_mark(repo, now)
        report[repo] = {"issues_removed": removed, "pull_requests_reloaded": len(prs)}
        log(f"{repo}: removed {removed} issues, reloaded {len(prs)} pull requests")
    return report
