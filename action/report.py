"""OrgCast report for one repository: how its AI-agent pull requests fared next to its other pull requests
and next to the OrgCast Ledger's sample of all public GitHub. Reads the repository it is pointed at and the
Ledger's public summary; writes nothing anywhere except the report files it is asked for."""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from statistics import median

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
LEDGER = "https://priyanshi507.github.io/orgcast-arena/ledger.json"
BRANCHES = {"claude/": "claude-code", "codex/": "codex", "cursor/": "cursor", "copilot/": "copilot", "opencode/": "opencode"}
MARKERS = ("generated with [claude code]", "generated with claude code")
BOTS = {"devin-ai-integration[bot]": "devin", "copilot-swe-agent[bot]": "copilot", "copilot": "copilot"}
REVERTS = re.compile(r"reverts\s+[\w.-]+/[\w.-]+#(\d+)", re.I)


def ts(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def get(path, token, params=""):
    req = urllib.request.Request(f"{API}{path}{params}", headers={
        "Accept": "application/vnd.github+json", "User-Agent": "orgcast-report",
        **({"Authorization": f"Bearer {token}"} if token else {})})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (403, 429, 502, 503) and attempt < 2:
                time.sleep(20 * (attempt + 1))
                continue
            raise


def agent_of(pr):
    ref = ((pr.get("head") or {}).get("ref") or "").lower()
    for prefix, name in BRANCHES.items():
        if ref.startswith(prefix):
            return name
    if any(m in (pr.get("body") or "").lower() for m in MARKERS):
        return "claude-code"
    return BOTS.get(((pr.get("user") or {}).get("login") or "").lower())


MAX_PAGES = 5


def pulls(repo, token, since, max_pages=MAX_PAGES):
    """Pull requests opened since `since`, newest first, and whether the page limit cut the window short."""
    out = []
    for page in range(1, max_pages + 1):
        batch = get(f"/repos/{repo}/pulls", token, f"?state=all&sort=created&direction=desc&per_page=100&page={page}")
        out += [p for p in batch if ts(p["created_at"]) >= since]
        if len(batch) < 100 or ts(batch[-1]["created_at"]) < since:
            return out, False
    return out, True


def check_merged(repo, pr, token):
    """Who merged it (the list endpoint leaves this out) and whether anyone but its author reviewed it."""
    detail = get(f"/repos/{repo}/pulls/{pr['number']}", token)
    pr["merged_by"] = detail.get("merged_by")
    return reviewed_by_other(repo, pr, token)


def reviewed_by_other(repo, pr, token):
    author = (pr.get("user") or {}).get("login")
    reviews = get(f"/repos/{repo}/pulls/{pr['number']}/reviews", token, "?per_page=100")
    return any((r.get("user") or {}).get("login") not in (None, author) and r.get("state") != "PENDING"
               and not ((r.get("user") or {}).get("login") or "").endswith("[bot]") for r in reviews)


def summarize(prs, now, reviews=None, reverted=frozenset()):
    """Figures for one group of pull requests. `reviews` maps a merged pull request's number to whether
    someone other than its author reviewed it; leave it out to skip that figure."""
    settled = [p for p in prs if p["merged_at"] or p["closed_at"] or now - ts(p["created_at"]) >= timedelta(days=14)]
    merged14 = [p for p in settled if p["merged_at"] and ts(p["merged_at"]) - ts(p["created_at"]) <= timedelta(days=14)]
    merged = [p for p in prs if p["merged_at"]]
    hours = sorted((ts(p["merged_at"]) - ts(p["created_at"])).total_seconds() / 3600 for p in merged)
    human = [p for p in merged if (p.get("user") or {}).get("type") != "Bot" and p.get("merged_by")]
    own = [p for p in human if (p["merged_by"] or {}).get("login") == p["user"]["login"]]
    out = {
        "pull_requests": len(prs),
        "settled": len(settled),
        "merged_14d": len(merged14),
        "merged": len(merged),
        "median_hours_to_merge": round(median(hours), 1) if hours else None,
        "merged_by_own_author": len(own),
        "merged_with_human_author": len(human),
        "reverted": sum(1 for p in merged if p["number"] in reverted),
    }
    if reviews is not None:
        known = [p for p in merged if p["number"] in reviews]
        out["reviewed_by_other"] = sum(1 for p in known if reviews[p["number"]])
        out["review_checked"] = len(known)
    return out


def pct(k, n):
    return f"{100 * k / n:.0f}% ({k} of {n})" if n else "–"


def markdown(repo, days, groups, world, oldest=None, capped=False):
    a, h = groups["agent"], groups["other"]
    w = (world or {}).get("all agents") or {}
    wcell = lambda key: f"{w[key]['pct']}%" if w.get(key) else "–"
    rows = [
        ("Pull requests opened", str(a["pull_requests"]), str(h["pull_requests"]), "–"),
        ("Merged within 14 days (of settled)", pct(a["merged_14d"], a["settled"]), pct(h["merged_14d"], h["settled"]), wcell("merged_14d")),
        ("Median time to merge", f"{a['median_hours_to_merge']} h" if a["median_hours_to_merge"] is not None else "–",
         f"{h['median_hours_to_merge']} h" if h["median_hours_to_merge"] is not None else "–", "–"),
        ("Merged by their own author", pct(a["merged_by_own_author"], a["merged_with_human_author"]),
         pct(h["merged_by_own_author"], h["merged_with_human_author"]), wcell("merged_by_own_author")),
        ("Merged with a review from someone else", pct(a.get("reviewed_by_other", 0), a.get("review_checked", 0)),
         pct(h.get("reviewed_by_other", 0), h.get("review_checked", 0)), wcell("merged_reviewed_by_other")),
        ("Merged, then reverted with GitHub's Revert button", pct(a["reverted"], a["merged"]), pct(h["reverted"], h["merged"]), "–"),
    ]
    lines = [f"## OrgCast report for {repo}", "",
             (f"The newest {groups['agent']['pull_requests'] + groups['other']['pull_requests']} pull requests, opened since "
              f"{oldest:%d %b %Y} (the report reads at most {MAX_PAGES * 100}). " if capped and oldest else
              f"Pull requests opened in the last {days} days. ") + "An agent pull request carries a coding agent's signature "
             "(Claude Code, Codex, Cursor, Copilot, Devin, OpenCode); agent work without one counts as other.", "",
             "| | Agent pull requests | Other pull requests | All public GitHub (OrgCast Ledger) |", "|---|---|---|---|"]
    lines += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} |" for r in rows]
    by = groups.get("by_agent", {})
    if by:
        lines += ["", "By agent: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items()))]
    lines += ["", "Who merged and who reviewed are read for the newest merged pull requests, up to `max-review-checks` "
              "(half for agent pull requests); the shares above count only those. "
              "Figures for all public GitHub come from the Ledger's sample of agent pull requests: "
              "https://priyanshi507.github.io/orgcast-arena/ledger.html"]
    return "\n".join(lines) + "\n"


def main():
    repo = os.environ.get("INPUT_REPOSITORY") or os.environ["GITHUB_REPOSITORY"]
    token = os.environ.get("INPUT_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    days = int(os.environ.get("INPUT_DAYS") or 90)
    max_checks = int(os.environ.get("INPUT_MAX_REVIEW_CHECKS") or 200)
    now = datetime.now(timezone.utc)
    prs, capped = pulls(repo, token, now - timedelta(days=days))
    reverted = {int(m.group(1)) for p in prs if (p.get("title") or "").lower().startswith("revert")
                for m in REVERTS.finditer(p.get("body") or "")}
    for p in prs:
        p["_agent"] = agent_of(p)
    agent = [p for p in prs if p["_agent"]]
    other = [p for p in prs if not p["_agent"]]
    merged_agent = [p for p in agent if p["merged_at"]]
    merged_other = [p for p in other if p["merged_at"]]
    first = merged_agent[:max_checks // 2]
    reviews = {}
    for p in first + merged_other[:max_checks - len(first)]:
        try:
            reviews[p["number"]] = check_merged(repo, p, token)
        except urllib.error.HTTPError as e:
            print(f"reviews for #{p['number']}: {e}", file=sys.stderr)
    groups = {"agent": summarize(agent, now, reviews, reverted), "other": summarize(other, now, reviews, reverted)}
    by = {}
    for p in agent:
        by[p["_agent"]] = by.get(p["_agent"], 0) + 1
    groups["by_agent"] = by
    world = None
    try:
        with urllib.request.urlopen(urllib.request.Request(LEDGER, headers={"User-Agent": "orgcast-report"}), timeout=30) as r:
            led = json.loads(r.read())
        world = (led["cohorts"]["agents"] if (led["cohorts"]["agents"].get("all agents") or {}).get("scored") else led["retro"]["agents"])
    except Exception as e:
        print(f"Ledger figures unavailable: {e}", file=sys.stderr)
    oldest = min((ts(p["created_at"]) for p in prs), default=None)
    text = markdown(repo, days, groups, world, oldest, capped)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    out = os.environ.get("INPUT_OUTPUT")
    if out:
        with open(out, "w") as f:
            json.dump({"repository": repo, "days": days, "generated": now.isoformat(), **groups}, f, indent=1)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"agent-pull-requests={groups['agent']['pull_requests']}\n")


if __name__ == "__main__":
    main()
