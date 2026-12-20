"""Outside entrants: anyone can forecast a round by opening an issue titled "Entry: YYYY-MM-DD".

GitHub records when an issue was opened and when its text was last edited, and neither can be set by the
author. An entry counts when it was opened and last edited before the round's entry deadline, ENTRY_HOURS
after the round opened. Questions whose pull request merged or closed before that deadline are left out of
every outside entrant's score, so nobody gains from having waited. Once a round's deadline has passed, the
accepted entries are copied into the round and sealed with their own checksum file, timestamped like the rest.
"""

import hashlib
import json
import os
import re
import subprocess
from datetime import timedelta

from .model import iso, parse_ts

ENTRY_HOURS = 3
TITLE = re.compile(r"^\s*entry:\s*(\d{4}-\d{2}-\d{2})\s*$", re.I)
NAME = re.compile(r"[^a-z0-9-]+")

QUERY = """query($owner:String!, $name:String!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    issues(first:100, after:$cursor, orderBy:{field:CREATED_AT, direction:DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { number title body createdAt lastEditedAt author { login } }
    }
  }
}"""


def deadline(round_):
    return parse_ts(round_["asked_at"]) + timedelta(hours=ENTRY_HOURS)


def entrant_name(login):
    return "entry-" + NAME.sub("-", login.lower()).strip("-")


def parse_forecasts(body, question_ids):
    """The first JSON object in the issue body, keeping known question ids with probabilities in [0, 1]."""
    start = (body or "").find("{")
    if start < 0:
        return None, "no JSON object found"
    try:
        raw, _ = json.JSONDecoder().raw_decode(body[start:])
    except json.JSONDecodeError as e:
        return None, f"JSON could not be read: {e.msg}"
    if not isinstance(raw, dict):
        return None, "the JSON must be an object of question id to probability"
    out = {}
    for qid, p in raw.items():
        if qid in question_ids and isinstance(p, (int, float)) and not isinstance(p, bool) and 0.0 <= p <= 1.0:
            out[qid] = round(float(p), 4)
    if not out:
        return None, "no forecast matched a question id of this round"
    return out, None


def fetch_issues(repo=None, since_days=30):
    """Issues of this repository from the GitHub GraphQL API, newest first, using the workflow's token."""
    from .model import utcnow
    owner, name = (repo or os.environ["GITHUB_REPOSITORY"]).split("/")
    floor = utcnow() - timedelta(days=since_days)
    nodes, cursor = [], None
    while True:
        args = ["gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={name}"]
        if cursor:
            args += ["-f", f"cursor={cursor}"]
        out = subprocess.run(args, capture_output=True, text=True, check=True)
        page = json.loads(out.stdout)["data"]["repository"]["issues"]
        nodes.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"] or not page["nodes"] or parse_ts(page["nodes"][-1]["createdAt"]) < floor:
            return nodes
        cursor = page["pageInfo"]["endCursor"]


def seal_entries(rounds, now, issues, log=print):
    """For every round whose entry deadline has passed and whose entries are not sealed yet, accept and seal them."""
    sealed = []
    for day in rounds.days():
        folder = rounds.dir(day)
        if (folder / "ENTRIES.SHA256SUMS").exists():
            continue
        round_ = rounds.questions(day)
        due = deadline(round_)
        if now < due:
            continue
        ids = {q["id"] for q in round_["questions"]}
        record, chosen = [], {}
        for issue in issues:
            m = TITLE.match(issue.get("title") or "")
            if not m or m.group(1) != day:
                continue
            login = (issue.get("author") or {}).get("login")
            created = parse_ts(issue["createdAt"])
            edited = parse_ts(issue.get("lastEditedAt"))
            row = {"issue": issue["number"], "login": login, "created_at": issue["createdAt"],
                   "last_edited_at": issue.get("lastEditedAt")}
            if not login:
                row["rejected"] = "no author"
            elif created > due:
                row["rejected"] = "opened after the entry deadline"
            elif edited and edited > due:
                row["rejected"] = "edited after the entry deadline"
            else:
                forecasts, why = parse_forecasts(issue.get("body"), ids)
                if why:
                    row["rejected"] = why
                else:
                    row["entrant"] = entrant_name(login)
                    row["questions"] = len(forecasts)
                    # One entry per person: the last one opened before the deadline.
                    prev = chosen.get(row["entrant"])
                    if prev is None or created > parse_ts(prev[0]["created_at"]):
                        if prev:
                            prev[0]["rejected"] = "replaced by a later entry"
                            prev[0].pop("entrant", None)
                        chosen[row["entrant"]] = (row, forecasts)
                    else:
                        row["rejected"] = "replaced by a later entry"
                        row.pop("entrant", None)
            record.append(row)
        entries = folder / "entries"
        entries.mkdir(exist_ok=True)
        for name, (_, forecasts) in chosen.items():
            (entries / f"{name}.json").write_text(json.dumps(dict(sorted(forecasts.items())), indent=1) + "\n")
        (folder / "entries.json").write_text(json.dumps(
            {"deadline": iso(due), "entries": sorted(record, key=lambda r: r["issue"])}, indent=1) + "\n")
        lines = []
        for path in sorted([folder / "entries.json", *entries.glob("*.json")]):
            lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(folder).as_posix()}")
        (folder / "ENTRIES.SHA256SUMS").write_text("\n".join(lines) + "\n")
        log(f"round {day}: {len(chosen)} outside entries sealed")
        sealed.append(day)
    return sealed


def entry_forecasts(rounds, day):
    folder = rounds.dir(day) / "entries"
    return {p.stem: json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))} if folder.exists() else {}


def voided(round_, resolutions):
    """Questions settled before the entry deadline, which no outside entrant is scored on."""
    due = deadline(round_)
    out = set()
    for qid, r in (resolutions or {}).items():
        for key in ("merged_at", "closed_at"):
            t = parse_ts(r.get(key))
            if t and t <= due:
                out.add(qid)
    return out
