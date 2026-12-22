# OrgCast report

The maintained copy now lives at [Priyanshi507/orgcast-report](https://github.com/Priyanshi507/orgcast-report); use that one.

A GitHub Action that shows how your repository's AI-agent pull requests fare: how often and how fast they are merged, who merges them, whether anyone else reviewed them, and how many were reverted, next to your other pull requests and to the [OrgCast Ledger](https://priyanshi507.github.io/orgcast-arena/ledger.html)'s sample of all public GitHub.

It only reads your repository's pull requests with the workflow's own token, and writes the report to the run's summary page. It posts no comments and changes nothing.

## Use

Add `.github/workflows/orgcast-report.yml`:

```yaml
name: OrgCast report
on:
  schedule:
    - cron: "0 6 * * 1"   # every Monday
  workflow_dispatch:
permissions:
  pull-requests: read
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - uses: Priyanshi507/orgcast-arena/action@main
```

Open the run in the Actions tab to read the report.

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `days` | 90 | Pull requests opened in this many days |
| `max-review-checks` | 200 | Most merged pull requests checked for reviews, one API request each |
| `output` | none | Path to also write the figures as JSON |
| `repository` | this repository | Another public repository to report on |

## What counts as an agent pull request

A branch named the way Claude Code, Codex, Cursor, Copilot or OpenCode name theirs, the Claude Code line in the description, or the Devin or Copilot coding agent as author. Agent work with no signature counts as other. Merge rate is not a quality score.
