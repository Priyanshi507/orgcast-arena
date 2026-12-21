"""Mirror the Ledger to a Hugging Face dataset, so it can be found and loaded where people look for data."""

import os
from pathlib import Path

CARD = """---
license: apache-2.0
pretty_name: OrgCast Ledger
tags: [software-engineering, ai-agents, pull-requests, github, forecasting]
---
# OrgCast Ledger

Daily samples of public GitHub pull requests signed by coding agents (Claude Code, Codex, Cursor, Copilot, Devin, OpenCode),
each sealed with its scoring method before any outcome is known and timestamped on Bitcoin, then scored at 14 days
(merged, reviewed by someone other than its author, merged by its own author) and checked for reverts 30 days after merging.

- `cohorts/<day>/`: sealed samples (`cohort.json`, `forecasts.json`, `SHA256SUMS`, `.ots`) and their outcomes
- `retro/<day>/`: the same method run on earlier days after the fact, not sealed
- `METHOD.md`: the method each sample was sealed with

Source, code and live page: https://github.com/Priyanshi507/orgcast-arena. Author accounts appear only as a salted hash.
"""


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
    try:
        api.upload_folder(folder_path=str(folder), repo_id=repo, repo_type="dataset",
                          commit_message="Update from orgcast-arena")
    finally:
        (folder / "README.md").unlink()
    print(f"hf: pushed to {repo}")


if __name__ == "__main__":
    push(Path(__file__).resolve().parent.parent)
