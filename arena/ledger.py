"""OrgCast Ledger: what happens to AI-agent pull requests after they are opened, tracked live.

Each day a sample of the previous day's public pull requests that carry a coding agent's signature is
written down and sealed before anyone knows what will happen to them, together with the hash of the
method that will score them (ledger/METHOD.md). Fourteen days later each one is scored: merged or not,
reviewed by anyone other than its author, merged by its own author. Thirty days later every merged one is
checked for a revert. Because the sample and the method are fixed first, nobody can pick the pull requests
or the measurement after seeing the results.

Only public data is read, through GitHub's search and REST APIs, within their rate limits. Nothing is
written to any other repository. Author names are kept only as a salted hash.
"""

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import opted_out
from .github import GitHubError, _gh
from .model import iso, parse_ts

METHOD_VERSION = "0.4.1"
TARGET = 30
MAX_WINDOWS = 5
PER_SOURCE = 2  # at most this many per repository, and per human author, for each signature and day
MIN_WINDOW = 60
MERGE_DAYS = 14
REVERT_DAYS = 30
SCORE_LIMIT = 220

# signature -> (agent, search qualifier, how the signature is confirmed)
SIGNATURES = {
    "claude-code-line": ("claude-code", '"Generated with Claude Code" in:body', "body"),
    "claude-code-branch": ("claude-code", "head:claude/", "branch:claude/"),
    "codex-branch": ("codex", "head:codex/", "branch:codex/"),
    "cursor-branch": ("cursor", "head:cursor/", "branch:cursor/"),
    "copilot-branch": ("copilot", "head:copilot/", "branch:copilot/"),
    "devin-app": ("devin", "author:app/devin-ai-integration", "author:devin-ai-integration[bot]"),
    "opencode-branch": ("opencode", "head:opencode/", "branch:opencode/"),
}
BODY_MARKERS = ("generated with [claude code]", "generated with claude code")
AGENT_SIGNATURES = list(SIGNATURES)
AGENT_BRANCH_PREFIXES = ("claude/", "codex/", "cursor/", "copilot/", "opencode/")
# Version 0.4: each sampled agent pull request is paired with a human pull request from the same repository.
SIGNATURES["human-control"] = ("human", "", "control")
_NOT_AGENT = " ".join(f"-head:{p}" for p in AGENT_BRANCH_PREFIXES) + " -author:app/devin-ai-integration -author:app/copilot-swe-agent"


def _salt():
    return "orgcast-ledger-v0"


def author_hash(login):
    return hashlib.sha256(f"{_salt()}|{login.lower()}".encode()).hexdigest()[:16]


def search(query, per_page=100, page=1):
    from .github import PAUSE
    import time
    data = _gh(["-X", "GET", "search/issues", "-f", f"q={query}", "-f", f"per_page={per_page}",
                "-f", f"page={page}", "-f", "sort=created", "-f", "order=asc"])
    time.sleep(PAUSE)
    return data


def _seed(day, signature):
    return int(hashlib.sha256(f"{day}|{signature}|{METHOD_VERSION}".encode()).hexdigest()[:16], 16)


def windows(day, signature, total, start):
    """Random windows inside the day, sized so each holds about twice the target; seeded, so anyone can redo them."""
    length = max(MIN_WINDOW, min(86400, int(86400 * TARGET * 2 / max(total, 1))))
    rng = random.Random(_seed(day, signature))
    out = []
    for _ in range(MAX_WINDOWS):
        offset = rng.randrange(0, 86400 - length + 1) if length < 86400 else 0
        a = start + timedelta(seconds=offset)
        out.append((a, a + timedelta(seconds=length - 1)))
        if length >= 86400:
            break
    return out


def _repo(item):
    return item["repository_url"].split("/repos/", 1)[1]


def record(item, signature, sealed_at):
    agent, _, confirm = SIGNATURES[signature]
    repo = _repo(item)
    pr = item.get("pull_request") or {}
    user = item.get("user") or {}
    body = (item.get("body") or "").lower()
    merged_at = parse_ts(pr.get("merged_at"))
    closed_at = parse_ts(item.get("closed_at"))
    state = "merged" if merged_at else ("closed" if closed_at else "open")
    if user.get("login", "").lower() in opted_out():
        return None
    return {
        "id": f"{repo}#{item['number']}",
        "repo": repo,
        "number": item["number"],
        "agent": agent,
        "signature": signature,
        "created_at": item["created_at"],
        "author": author_hash(user.get("login", "")),
        "author_is_bot": user.get("type") == "Bot",
        "author_association": item.get("author_association"),
        "draft": bool(item.get("draft")),
        "body_marker": any(m in body for m in BODY_MARKERS),
        "state_at_seal": state,
        "sealed_at": iso(sealed_at),
    }


def _hash_order(items):
    return sorted(items, key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())


def capped(items, cap=PER_SOURCE):
    """Items in hash order, keeping at most `cap` per repository and per human author, so one busy
    account or repository cannot stand in for everyone."""
    repos, authors, out = {}, {}, []
    for r in _hash_order(items):
        if repos.get(r["repo"], 0) >= cap:
            continue
        if not r.get("author_is_bot") and authors.get(r["author"], 0) >= cap:
            continue
        repos[r["repo"]] = repos.get(r["repo"], 0) + 1
        if not r.get("author_is_bot"):
            authors[r["author"]] = authors.get(r["author"], 0) + 1
        out.append(r)
    return out


def _pick(items, n):
    return capped(items)[:n]


def sample_signature(day, signature, sealed_at, search_fn=search):
    _, qualifier, confirm = SIGNATURES[signature]
    start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    base = f"is:pr is:public {qualifier}"
    total = search_fn(f"{base} created:{day}", per_page=1)["total_count"]
    seen = {}
    for a, b in windows(day, signature, total, start):
        res = search_fn(f"{base} created:{iso(a)}..{iso(b)}")
        for it in res["items"]:
            if not it.get("pull_request"):
                raise GitHubError(f"search returned an issue for an is:pr query: {it.get('html_url')}")
            r = record(it, signature, sealed_at)
            if r is None or (confirm == "body" and not r["body_marker"]):
                continue
            seen[r["id"]] = r
        if len(seen) >= TARGET * 2:
            break
    return total, _pick(list(seen.values()), TARGET)


def _control_candidates(repo, start, end, search_fn):
    query = f"repo:{repo} is:pr is:public created:{start}..{end} {_NOT_AGENT}"
    items = search_fn(query)["items"]
    out = []
    for it in items:
        user = it.get("user") or {}
        body = (it.get("body") or "").lower()
        if not it.get("pull_request") or user.get("type") == "Bot" or any(m in body for m in BODY_MARKERS):
            continue
        out.append(it)
    return out


def pair_controls(day, agent_rows, sealed_at, search_fn=search):
    """For each sampled agent pull request, one human pull request from the same repository: opened the same
    day if there is one, otherwise in the six days before. The pick is fixed by a hash, so nobody chooses it."""
    start = datetime.fromisoformat(day).date()
    week = (start - timedelta(days=6)).isoformat(), (start - timedelta(days=1)).isoformat()
    taken, out = set(), []
    for r in sorted(agent_rows, key=lambda r: r["id"]):
        if r.get("author_is_bot") and r["agent"] != "devin":
            continue
        try:
            for window, (a, b) in (("same-day", (day, day)), ("week-before", week)):
                pool = [it for it in _control_candidates(r["repo"], a, b, search_fn)
                        if f"{r['repo']}#{it['number']}" not in taken and it["number"] != r["number"]]
                if pool:
                    break
        except GitHubError as e:
            print(f"ledger control for {r['id']}: {str(e)[:160]}")
            continue
        if not pool:
            continue
        pick = min(pool, key=lambda it: hashlib.sha256(f"{r['id']}|{it['number']}".encode()).hexdigest())
        c = record(pick, "human-control", sealed_at)
        if c is None:
            continue
        c.update({"control_for": r["id"], "control_window": window, "same_author": c["author"] == r["author"]})
        taken.add(c["id"])
        out.append(c)
    return out


def method_hash(root):
    return hashlib.sha256((Path(root) / "ledger" / "METHOD.md").read_bytes()).hexdigest()


class Ledger:
    def __init__(self, root, kind="cohorts"):
        self.root = Path(root)
        self.base = self.root / "ledger" / kind
        self.retro = kind == "retro"

    def dir(self, day):
        return self.base / day

    def days(self):
        return sorted(p.name for p in self.base.iterdir() if p.is_dir()) if self.base.exists() else []

    def load(self, day, name):
        p = self.dir(day) / name
        return json.loads(p.read_text()) if p.exists() else None

    def save(self, day, name, data):
        p = self.dir(day) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")

    def seal(self, day, now, search_fn=search):
        """Write a day's sample once. Sealed cohorts also get SHA256SUMS, later timestamped on Bitcoin."""
        if self.load(day, "cohort.json") is not None:
            return False
        rows, totals = [], {}
        for sig in AGENT_SIGNATURES:
            try:
                totals[sig], picked = sample_signature(day, sig, now, search_fn)
            except GitHubError as e:
                totals[sig] = None
                print(f"ledger {day} {sig}: {str(e)[:200]}")
                continue
            rows.extend(picked)
        by_id = {}
        for r in rows:
            by_id.setdefault(r["id"], r)
        if not self.retro:
            for r in pair_controls(day, list(by_id.values()), now, search_fn):
                by_id.setdefault(r["id"], r)
        cohort = {
            "day": day,
            "sealed_at": iso(now),
            "retrospective": self.retro,
            "method_version": METHOD_VERSION,
            "method_sha256": method_hash(self.root),
            "target_per_signature": TARGET,
            "daily_totals": totals,
            "pull_requests": sorted(by_id.values(), key=lambda r: r["id"]),
        }
        self.save(day, "cohort.json", cohort)
        if not self.retro:
            self.save(day, "forecasts.json", baseline_forecasts(self.root, cohort))
            folder = self.dir(day)
            lines = [f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}"
                     for name in ("cohort.json", "forecasts.json")]
            lines.append(f"{cohort['method_sha256']}  ../../METHOD.md")
            (folder / "SHA256SUMS").write_text("\n".join(lines) + "\n")
        return True


def _bucket(r):
    return (r["agent"], r.get("author_association") or "NONE", r.get("draft", False))


def history(root, before):
    """Fourteen-day outcomes of pull requests still open at sealing, from samples whose results are complete."""
    out = []
    for kind in ("cohorts", "retro"):
        led = Ledger(root, kind)
        for day in led.days():
            if day >= before:
                continue
            merges = led.load(day, "merge-14d.json")
            if not merges or not merges.get("complete"):
                continue
            for r in led.load(day, "cohort.json")["pull_requests"]:
                m = merges["results"].get(r["id"])
                if r["state_at_seal"] == "open" and m and m.get("confirmed") and m["outcome"] != "gone":
                    out.append((r, m["outcome"] == "merged"))
    return out


def baseline_forecasts(root, cohort, prior=2.0):
    """P(merged within 14 days) for each pull request still open at sealing: its agent's rate, refined by
    author association and draft state, each level shrunk toward the one above it. Sealed with the sample."""
    past = history(root, cohort["day"])
    total = sum(y for _, y in past), len(past)
    overall = (total[0] + 1) / (total[1] + 2)

    def rate(keyfn, key, parent):
        ys = [y for r, y in past if keyfn(r) == key]
        return (sum(ys) + prior * parent) / (len(ys) + prior)

    out = {}
    for r in cohort["pull_requests"]:
        if r["state_at_seal"] != "open":
            continue
        p = rate(lambda x: x["agent"], r["agent"], overall)
        p = rate(lambda x: x["agent"] + "|" + (x.get("author_association") or "NONE"),
                 r["agent"] + "|" + (r.get("author_association") or "NONE"), p)
        p = rate(_bucket, _bucket(r), p)
        out[r["id"]] = round(min(0.99, max(0.01, p)), 4)
    return {"entrant": "ledger-baseline", "trained_on": len(past), "forecasts": out}


def _day_end(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(days=1)


def score_merge(r, pull, reviews):
    """Fourteen-day outcome of one pull request, from its REST record and its reviews."""
    created = parse_ts(r["created_at"])
    merged = parse_ts(pull.get("merged_at"))
    closed = parse_ts(pull.get("closed_at"))
    deadline = created + timedelta(days=MERGE_DAYS)
    author = (pull.get("user") or {}).get("login", "")
    head = ((pull.get("head") or {}).get("ref") or "")
    confirm = SIGNATURES[r["signature"]][2]
    if confirm == "control":
        confirmed = not head.lower().startswith(AGENT_BRANCH_PREFIXES) and not r["body_marker"] and (pull.get("user") or {}).get("type") != "Bot"
    elif confirm.startswith("branch:"):
        confirmed = head.lower().startswith(confirm.split(":", 1)[1])
    elif confirm.startswith("author:"):
        confirmed = author.lower() == confirm.split(":", 1)[1]
    else:
        confirmed = r["body_marker"]
    if merged and merged <= deadline:
        outcome = "merged"
    elif closed and closed <= deadline:
        outcome = "closed"
    else:
        outcome = "open"
    merger = (pull.get("merged_by") or {}).get("login")
    human_author = (pull.get("user") or {}).get("type") != "Bot"
    reviewers = {(x.get("user") or {}).get("login") for x in reviews if x.get("state") != "PENDING"}
    reviewers = {x for x in reviewers if x and x != author and not x.endswith("[bot]")}
    base = (pull.get("base") or {}).get("repo") or {}
    return {
        "confirmed": confirmed,
        "outcome": outcome,
        "merged_at": iso(merged) if merged and merged <= deadline else None,
        "self_merged": (merger == author) if (outcome == "merged" and human_author and merger) else None,
        "reviewed_by_other": bool(reviewers),
        "additions": pull.get("additions"),
        "deletions": pull.get("deletions"),
        "changed_files": pull.get("changed_files"),
        "repo_stars": base.get("stargazers_count"),
        "repo_owner_type": (base.get("owner") or {}).get("type"),
        "merge_commit_sha": pull.get("merge_commit_sha") if outcome == "merged" else None,
    }


def score_revert(r, merge, pr_hits, commit_hits):
    """Thirty-day revert check. Search only narrows the candidates: a pull request counts only if its own
    description says `Reverts owner/repo#number` for this number, and a commit only if its message says
    `This reverts commit <merge sha>` and it is not the merge commit itself."""
    import re
    merged = parse_ts(merge["merged_at"])
    deadline = merged + timedelta(days=REVERT_DAYS)
    sha = (merge.get("merge_commit_sha") or "").lower()
    says = re.compile(r"reverts\s+" + re.escape(r["id"].lower()) + r"(?!\d)")
    dates = [parse_ts(h.get("created_at")) for h in pr_hits if says.search((h.get("body") or "").lower())]
    for h in commit_hits:
        msg = ((h.get("commit") or {}).get("message") or "").lower()
        if sha and h.get("sha", "").lower() != sha and f"this reverts commit {sha}" in msg:
            dates.append(parse_ts(((h.get("commit") or {}).get("committer") or {}).get("date")))
    dates = [d for d in dates if d and merged <= d <= deadline]
    return {"reverted": bool(dates), "reverted_at": iso(min(dates)) if dates else None}


FIX_DAYS = 30
FIX_FILES = 10
FIX_CANDIDATES = 15
_FIX_WORDS = __import__("re").compile(r"(^|[^a-z])(fix(es|ed|ing)?|bug(fix)?|hotfix|regression|broken|crash(es|ed)?|repair(s|ed)?)([^a-z]|$)")
_SKIP_FILES = __import__("re").compile(r"(^|/)(vendor|node_modules|dist|build)/|\.(lock|min\.js|min\.css|map|svg|png|jpg|gif|pdf)$|(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|cargo\.lock|go\.sum)$", __import__("re").I)


def _meaningful(line):
    t = line.strip()
    return len(t) >= 4 and any(c.isalnum() for c in t)


def added_lines(files):
    """Per file, the set of non-trivial lines a pull request added, from its patches."""
    out = {}
    for f in files:
        if _SKIP_FILES.search(f.get("filename", "")):
            continue
        lines = {ln[1:].strip() for ln in (f.get("patch") or "").splitlines()
                 if ln.startswith("+") and not ln.startswith("+++") and _meaningful(ln[1:])}
        if lines:
            out[f["filename"]] = lines
    return out


_TRIVIAL = __import__("re").compile(r"typo|spelling|lint|format|whitespace|indent|comment|docs?\b|readme|style")


def is_fix_message(message):
    """A fix in the first line of the message, not a revert, and not a typo, lint or formatting touch-up."""
    first = (message or "").splitlines()[0].lower() if message else ""
    return bool(_FIX_WORDS.search(first)) and not first.startswith("revert") and not _TRIVIAL.search(first)


def score_fix(r, merge, pr_files, commits):
    """Thirty-day fix check. A later commit on the base branch counts as a fix when the first line of its
    message reads as a fix and either names this pull request, or removes or rewrites at least 2 of the lines
    the pull request added (matched by text) with those lines making up at least half of the meaningful lines
    the commit removed. The second test keeps a large unrelated change that brushes a pull request from
    counting. `revised` records whether any later commit rewrote 2 or more of those lines, fix or not.
    The first fix's commit, title and matched-line count are kept so each flag can be checked by hand."""
    import re
    merged = parse_ts(merge["merged_at"])
    deadline = merged + timedelta(days=FIX_DAYS)
    mine = added_lines(pr_files)
    names = re.compile(r"(#|/pull/)" + str(r["number"]) + r"(?!\d)")
    fixes, revised = [], False
    for c in commits:
        when = parse_ts(((c.get("commit") or {}).get("committer") or {}).get("date"))
        if not when or not (merged < when <= deadline) or c.get("sha") == merge.get("merge_commit_sha"):
            continue
        msg = (c.get("commit") or {}).get("message") or ""
        if len(c.get("parents") or []) > 1 or msg.startswith("Merge "):
            continue  # a merge carries other people's changes and branch names, not a fix of its own
        touched, removed = set(), 0
        for f in c.get("files") or []:
            if _SKIP_FILES.search(f.get("filename", "")):
                continue
            ours = mine.get(f.get("filename"), set())
            for ln in (f.get("patch") or "").splitlines():
                if ln.startswith("-") and not ln.startswith("---") and _meaningful(ln[1:]):
                    removed += 1
                    if ln[1:].strip() in ours:
                        touched.add((f["filename"], ln[1:].strip()))
        if len(touched) >= 2:
            revised = True
        named = bool(names.search(msg))
        overlap = len(touched) >= 2 and len(touched) >= 0.5 * removed
        if is_fix_message(msg) and (named or overlap):
            fixes.append((when, c.get("sha"), msg.splitlines()[0][:120], len(touched), named))
    first = min(fixes) if fixes else None
    return {"fixed": bool(fixes), "fixed_at": iso(first[0]) if first else None,
            "fix_sha": first[1] if first else None, "fix_title": first[2] if first else None,
            "fix_lines_matched": first[3] if first else None, "fix_names_pr": first[4] if first else None,
            "revised": revised, "lines_tracked": sum(len(v) for v in mine.values()),
            "commits_checked": len(commits)}


def fetch_fix(r, merge):
    """The pull request's files, then the base branch's commits on up to 10 of those files in the 30 days
    after the merge, each read with its diff (at most 15)."""
    pull = _gh([f"repos/{r['repo']}/pulls/{r['number']}"])
    base = (pull.get("base") or {}).get("ref")
    files = _gh(["-X", "GET", f"repos/{r['repo']}/pulls/{r['number']}/files", "-f", "per_page=100"])
    merged = parse_ts(merge["merged_at"])
    tracked = [f["filename"] for f in files if f["filename"] in added_lines([f])][:FIX_FILES]
    shas = []
    for path in tracked:
        listed = _gh(["-X", "GET", f"repos/{r['repo']}/commits", "-f", f"sha={base}", "-f", f"path={path}",
                      "-f", f"since={iso(merged + timedelta(seconds=1))}",
                      "-f", f"until={iso(merged + timedelta(days=FIX_DAYS))}", "-f", "per_page=30"])
        for c in listed:
            if c["sha"] not in shas and c["sha"] != merge.get("merge_commit_sha"):
                shas.append(c["sha"])
    commits = [_gh([f"repos/{r['repo']}/commits/{sha}"]) for sha in shas[:FIX_CANDIDATES]]
    return files, commits


def fetch_merge(r):
    pull = _gh([f"repos/{r['repo']}/pulls/{r['number']}"])
    if not pull.get("merged_at"):
        return pull, []
    reviews = _gh(["-X", "GET", f"repos/{r['repo']}/pulls/{r['number']}/reviews", "-f", "per_page=100"])
    return pull, reviews


def fetch_revert(r, merge):
    prs = search(f'repo:{r["repo"]} is:pr "Reverts {r["repo"]}#{r["number"]}"', per_page=20)["items"]
    commits = []
    sha = merge.get("merge_commit_sha")
    if sha:
        from .github import PAUSE
        import time
        commits = _gh(["-X", "GET", "search/commits", "-f", f'q=repo:{r["repo"]} "This reverts commit {sha}"',
                       "-f", "per_page=20"]).get("items", [])
        time.sleep(PAUSE)
    return prs, commits


def score_due(ledger, now, limit=SCORE_LIMIT, merge_fn=fetch_merge, revert_fn=fetch_revert, stop_at=None,
              fix_fn=fetch_fix):
    """Score whatever has come due, at most `limit` pull requests a run and nothing new after `stop_at`
    (a time.monotonic() value), resuming where the last run stopped."""
    import time
    if stop_at is not None and time.monotonic() >= stop_at:
        return 0
    if stop_at is not None:
        limit = limit if time.monotonic() < stop_at else 0
    done = 0
    for day in ledger.days():
        cohort = ledger.load(day, "cohort.json")
        if not cohort:
            continue
        end = _day_end(day)
        if now >= end + timedelta(days=MERGE_DAYS):
            res = ledger.load(day, "merge-14d.json") or {"complete": False, "results": {}}
            if not res["complete"]:
                for r in cohort["pull_requests"]:
                    if r["id"] in res["results"]:
                        continue
                    if done >= limit or (stop_at is not None and time.monotonic() >= stop_at):
                        break
                    try:
                        res["results"][r["id"]] = score_merge(r, *merge_fn(r))
                    except GitHubError as e:
                        if "404" in str(e) or "Not Found" in str(e):
                            res["results"][r["id"]] = {"confirmed": False, "outcome": "gone"}
                        else:
                            print(f"ledger {r['id']}: {str(e)[:160]}")
                            continue
                    done += 1
                res["complete"] = all(r["id"] in res["results"] for r in cohort["pull_requests"])
                if res["complete"]:
                    res["scored_at"] = iso(now)
                ledger.save(day, "merge-14d.json", res)
        merges = ledger.load(day, "merge-14d.json")
        if merges and merges["complete"]:
            due = [(rid, m) for rid, m in merges["results"].items()
                   if m.get("outcome") == "merged" and parse_ts(m["merged_at"]) + timedelta(days=REVERT_DAYS) <= now]
            if due:
                res = ledger.load(day, "revert-30d.json") or {"results": {}}
                rows = {r["id"]: r for r in cohort["pull_requests"]}
                for rid, m in due:
                    if rid in res["results"]:
                        continue
                    if done >= limit or (stop_at is not None and time.monotonic() >= stop_at):
                        break
                    try:
                        res["results"][rid] = score_revert(rows[rid], m, *revert_fn(rows[rid], m))
                    except GitHubError as e:
                        print(f"ledger revert {rid}: {str(e)[:160]}")
                        continue
                    done += 1
                res["complete"] = len(res["results"]) == sum(1 for _, m in merges["results"].items()
                                                              if m.get("outcome") == "merged")
                ledger.save(day, "revert-30d.json", res)
                fixes = ledger.load(day, "fix-30d.json") or {"results": {}}
                for rid, m in due:
                    if rid in fixes["results"]:
                        continue
                    if done >= limit or (stop_at is not None and time.monotonic() >= stop_at):
                        break
                    try:
                        fixes["results"][rid] = score_fix(rows[rid], m, *fix_fn(rows[rid], m))
                    except GitHubError as e:
                        if "404" in str(e) or "Not Found" in str(e):
                            fixes["results"][rid] = {"fixed": None, "error": "gone"}
                        else:
                            print(f"ledger fix {rid}: {str(e)[:160]}")
                            continue
                    done += 1
                fixes["complete"] = len(fixes["results"]) == sum(1 for _, m in merges["results"].items()
                                                                 if m.get("outcome") == "merged")
                ledger.save(day, "fix-30d.json", fixes)
    return done
