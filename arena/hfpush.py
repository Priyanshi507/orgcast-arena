"""Mirror the Ledger to a Hugging Face dataset, so it can be found and loaded where people look for data."""

import os
from pathlib import Path

CARD = """---
license: cc-by-4.0
pretty_name: OrgCast Ledger
tags: [software-engineering, ai-agents, pull-requests, github, forecasting]
configs:
- config_name: default
  data_files: data/pull_requests.jsonl
---
# OrgCast Ledger

Daily samples of public GitHub pull requests signed by coding agents (Claude Code, Codex, Cursor, Copilot, Devin, OpenCode),
each sealed with its scoring method before any outcome is known and timestamped on Bitcoin, then scored at 14 days
(merged, reviewed by someone other than its author, merged by its own author) and checked for reverts and later fixes 30 days after merging.

- `data/pull_requests.jsonl`: one row per sampled pull request with its outcomes so far, for `load_dataset("ZenithByte/orgcast-ledger")`. `counted` marks the rows the published figures use (at most 2 per repository and per human author, per agent and day)
- `cohorts/<day>/`: sealed samples (`cohort.json`, `forecasts.json`, `SHA256SUMS`, `.ots`) and their outcomes
- `retro/<day>/`: the same method run on earlier days after the fact, not sealed
- `METHOD.md`: the method each sample was sealed with

Source, code and live page: https://github.com/Priyanshi507/orgcast-arena. Code is Apache-2.0; the data is CC BY 4.0, derived from public GitHub metadata.

Author names are not stored: each author appears only as a salted hash, used to cap how many pull requests one person adds. Each row does name a public repository and pull request, so the author can still be found on GitHub; figures are reported per agent, never per person. To be left out of future samples, open an issue at https://github.com/Priyanshi507/orgcast-arena/issues/new?template=opt-out.yml.
"""


FIELDS = ("outcome", "confirmed", "merged_at", "self_merged", "reviewed_by_other", "additions", "deletions",
          "changed_files", "repo_stars", "repo_owner_type")


def flat(root):
    """Every sampled pull request as one row with a fixed set of columns, so the dataset viewer can read it."""
    import json
    from .ledger import Ledger, capped
    out = []
    for kind in ("cohorts", "retro"):
        led = Ledger(root, kind)
        for day in led.days():
            merges = (led.load(day, "merge-14d.json") or {}).get("results", {})
            reverts = (led.load(day, "revert-30d.json") or {}).get("results", {})
            fixes = (led.load(day, "fix-30d.json") or {}).get("results", {})
            prs = led.load(day, "cohort.json")["pull_requests"]
            kept = {x["id"] for a in {p["agent"] for p in prs} - {"human"} for x in capped([p for p in prs if p["agent"] == a])}
            kept |= {p["id"] for p in prs if p["agent"] == "human" and p.get("control_for") in kept}
            for r in prs:
                m, v = merges.get(r["id"]) or {}, reverts.get(r["id"]) or {}
                row = {"day": day, "sealed_in_advance": kind == "cohorts", "id": r["id"], "repo": r["repo"],
                       "number": r["number"], "agent": r["agent"], "signature": r["signature"],
                       "created_at": r["created_at"], "author_hash": r["author"], "author_is_bot": r["author_is_bot"],
                       "author_association": r.get("author_association"), "draft": r.get("draft"),
                       "state_at_seal": r["state_at_seal"], "scored_14d": bool(m),
                       "counted": r["id"] in kept, "control_for": r.get("control_for"),
                       "control_window": r.get("control_window"), "same_author": r.get("same_author")}
                row.update({k: m.get(k) for k in FIELDS})
                row["reverted_30d"] = v.get("reverted")
                fx = fixes.get(r["id"]) or {}
                row["fixed_30d"] = fx.get("fixed")
                row["revised_30d"] = fx.get("revised")
                out.append(json.dumps(row, sort_keys=True))
    return "\n".join(out) + "\n"


def push(root):
    token = os.environ.get("HF_TOKEN")
    if not token:
        print("hf: no HF_TOKEN, skipped")
        return
    from huggingface_hub import HfApi
    api = HfApi(token=token)
    repo = f"{api.whoami()['name']}/orgcast-ledger"
    api.create_repo(repo, repo_type="dataset", exist_ok=True)
    folder = Path(root) / "ledger"
    (folder / "README.md").write_text(CARD)
    (folder / "data").mkdir(exist_ok=True)
    (folder / "data" / "pull_requests.jsonl").write_text(flat(root))
    try:
        api.upload_folder(folder_path=str(folder), repo_id=repo, repo_type="dataset",
                          commit_message="Update from orgcast-arena",
                          delete_patterns=["cohorts/**", "retro/**", "data/**"])
    finally:
        (folder / "README.md").unlink()
        (folder / "data" / "pull_requests.jsonl").unlink()
        (folder / "data").rmdir()
    print(f"hf: pushed to {repo}")


if __name__ == "__main__":
    push(Path(__file__).resolve().parent.parent)
