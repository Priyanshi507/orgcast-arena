# OrgCast Arena

A live forecasting benchmark on real software work. Every day the arena asks whether fresh pull requests in 20 large open-source projects will be merged within 14 days, saves every entrant's forecast in this repository before the answer exists, and scores the forecasts once GitHub records the outcome.

Because each question is about something that has not happened yet, no model can have seen the answer in its training data. Benchmarks built from past data cannot offer that.

## How a round works

1. **Sync.** The daily workflow pulls the latest state of every pull request opened in the last 80 days in each project (`data/prs/`).
2. **Ask.** It takes pull requests opened since the previous round (at most 24 hours back) that are still open and not written by a bot. A hash of each question's id picks up to 8 per project, so nobody chooses which pull requests are asked about.
3. **Forecast.** Each entrant gives a probability that the pull request is merged by the resolution time, 14 days after the round opens. Entrants see only what was public when the round opened.
4. **Seal.** `rounds/<day>/SHA256SUMS` records the hash of the questions and every forecast. It is written once and timestamped on Bitcoin with [OpenTimestamps](https://opentimestamps.org/), so a later edit to a forecast would show even if git history were rewritten.
5. **Resolve.** Fourteen days later the workflow reads each pull request from the GitHub API and records whether it merged in time.
6. **Score.** `docs/index.html` and `docs/leaderboard.json` rank entrants by Brier score and log loss, and show each entrant's gain over the author-history baseline on the questions both answered, with a 95% bootstrap interval.

## OrgCast Ledger: what happens to AI-agent pull requests

The arena forecasts 20 projects. The Ledger watches the whole of public GitHub. Every day it takes a sample of the previous day's pull requests that carry a coding agent's signature (Claude Code, Codex, Cursor, Copilot, Devin, OpenCode), and seals it with the hash of its scoring method before anyone knows what will happen to them. Fourteen days later each one is scored: merged or not, reviewed by someone other than its author, merged by its own author. Thirty days after each merge it is checked for a revert. From the sample of 24 December 2026 (method 0.4) each sampled agent pull request is sealed with a paired human pull request from the same repository where one exists, opened the same day where possible, so agents are compared with people working in the same place rather than with GitHub as a whole. Most agent pull requests are in personal repositories with no human pull requests, so about half get a pair (97 of 210 in the first sample, 66 of them by the same author).

Studies of agent code so far are one-off snapshots, and one of them showed that a single measurement choice can flip the verdict. Fixing the sample and the method first, and timestamping both on Bitcoin, removes that freedom.

- Method: [`ledger/METHOD.md`](ledger/METHOD.md)
- Sealed samples: `ledger/cohorts/<day>/` (`cohort.json`, `SHA256SUMS`, `.ots`); outcomes in `merge-14d.json` and `revert-30d.json`
- Page: [priyanshi507.github.io/orgcast-arena/ledger.html](https://priyanshi507.github.io/orgcast-arena/ledger.html)
- Dataset mirror: [ZenithByte/orgcast-ledger](https://huggingface.co/datasets/ZenithByte/orgcast-ledger) on Hugging Face
- Report card for your own repository: [card.html](https://priyanshi507.github.io/orgcast-arena/card.html), or every week inside GitHub with the [OrgCast report action](https://github.com/Priyanshi507/orgcast-report)

It reads public data only, within GitHub's API limits, writes nothing to any other repository, stores author accounts only as a salted hash, and reports per agent, never per person. The hash hides names in the files, but each row names a public pull request, so its author can still be looked up on GitHub.

## Enter the arena

Anyone can forecast, with any method: a model, a triage tool, a market or your own judgement.

1. When a round opens, its questions are in `rounds/<day>/questions.json`. The entry deadline is 3 hours after its `asked_at`.
2. Open an issue with the **Enter a round** form, titled `Entry: <day>`, holding a JSON object of question id to probability.
3. Your entry counts if the issue was opened and last edited before the deadline. GitHub records both times, and neither can be set by the author. One entry per person per round; a later one replaces an earlier one.
4. After the deadline the daily job copies accepted entries into `rounds/<day>/entries/`, lists every entry and why any was turned down in `rounds/<day>/entries.json`, and seals them in `ENTRIES.SHA256SUMS`, timestamped on Bitcoin like the rest.
5. Questions whose pull request merged or closed before the deadline are left out of every outside entrant's score, so waiting gains nothing. You appear on the leaderboard as `entry-<your GitHub name>`.

## AI-assisted or not

From the round of 20 December 2026, each question also carries a label sealed with the round (`rounds/<day>/context.json`), read from the pull request's description and branch at question time:

| Label | Meaning |
|---|---|
| `agent` | A coding agent's own signature: a branch named the way Copilot, Codex, Cursor or Claude Code name theirs, or the line or link those tools add to a description. |
| `ai-disclosed` | The author says AI helped, as Kubernetes, Airflow, LLVM, llama.cpp and other projects now ask contributors to do. |
| `no-ai-disclosed` | The author says no AI was used. |
| `unstated` | Nothing either way. |

The page compares how often pull requests with AI help shown are merged against the rest, and how well each entrant forecasts each side. On the first day's sample at least 39 of 256 pull requests (15%) showed AI help; descriptions were cut at 2,000 characters that day, so the true share is likely higher. The label only reads what the description and branch say; undisclosed AI use counts as no sign of it.

## Entrants

| Entrant | What it does |
|---|---|
| `always-50` | Says 50% every time. The floor. |
| `repo-rate` | The share of the project's recent pull requests that merged in time. |
| `author-history` | The author's own recent record in the project, pulled toward the rate of authors like them (returning or new). The bar to beat. |
| `llm-<model>` | A language model that reads the title and author with the author-history anchor and adjusts it, one call per project. From 25 December 2026 the free-tier models gpt-oss-120b, gpt-oss-20b and Qwen 3.8 27B (on Groq) and Gemini 3.1 Flash-Lite run every day when their keys are saved; `ARENA_MODELS` can name others. |

## The never-seen benchmark

Because every model's forecast is sealed before its answer exists, the rounds double as a benchmark no model can have trained on. [benchmark.html](https://priyanshi507.github.io/orgcast-arena/benchmark.html) scores every entrant month by month (Brier, AUC, and gain over author history with project-level intervals), and `data/benchmark/YYYY-MM.jsonl.gz` holds each month's answered questions in the training environment's format, so other models can be scored on them with `--taskset.data_path`. That later scoring is fair only for a model whose training data ends before the month.

Baselines learn only from earlier pull requests whose outcome was settled before the round opened, each asked at the same age (12 hours) as a typical live question.

## Backtest before the first live answers

Replaying 34 past daily rounds (asked 1 Nov to 4 Dec 2026, resolved by 18 Dec) from the stored snapshots, across all 20 projects:

| Entrant | Questions | Brier | Log loss | AUC |
|---|---|---|---|---|
| author-history | 4,946 | 0.204 | 0.591 | 0.744 |
| repo-rate | 4,946 | 0.227 | 0.645 | 0.658 |
| always-50 | 4,946 | 0.250 | 0.693 | 0.500 |

Author history beats the project rate by 0.023 (95% interval 0.016 to 0.032, resampling whole projects). An AI entrant has to beat 0.204 to show it reads something the author's record does not. Rerun on 24 December 2026 after the store repair; the first run on 19 December gave 0.203 and 0.228 on the same 4,946 questions. Reproduce with `python3 -m arena backtest --from 2026-11-01T08:51:00Z --days 34`.

## Training environment

[`environments/software_futures`](environments/software_futures/README.md) turns past rounds into a training and evaluation environment for Prime Intellect's `verifiers` library: 26,165 answered questions (10,842 train and 8,426 test, split by date with a 14-day gap so no training answer comes from inside the test period), rewarded with 1 minus the Brier score. A model has to beat the author-history baseline's 0.196 Brier on the test split. Rebuild it with `python3 -m arena export`. The "Model test" workflow scores free-tier models on a fixed 300-question sample of the test split and posts the table in the environment's README; every reply is kept in `model-test/`.

## Projects

kubernetes/kubernetes, vllm-project/vllm, huggingface/transformers, microsoft/vscode, rust-lang/rust, nodejs/node, home-assistant/core, llvm/llvm-project, langchain-ai/langchain, ollama/ollama, grafana/grafana, apache/airflow, elastic/kibana, ray-project/ray, sgl-project/sglang, astral-sh/ruff, microsoft/TypeScript, ggml-org/llama.cpp, meshery/meshery and Project-HAMi/HAMi. Projects that land changes outside GitHub's merge button (PyTorch, Deno) are left out, because GitHub would record their merged pull requests as closed.

## Layout

```
arena/            the code (standard library only)
environments/     software_futures, the training environment
model-test/       model replies from the "Model test" workflow
data/prs/         pull request snapshots, one file per project per opening day
data/context/     each day, the full picture of up to 15 fresh pull requests per project (with its AI-help label), saved at question time
rounds/<day>/     questions.json, forecasts/<entrant>.json, context.json, SHA256SUMS(.ots), resolutions.json,
                  entries/<entrant>.json, entries.json, ENTRIES.SHA256SUMS(.ots)
docs/             the public leaderboard page
```

## Run it yourself

    python3 -m unittest discover -s tests -t .
    GH_TOKEN=... python3 -m arena daily     # sync, resolve due rounds, open today's round, rebuild the page

The GitHub CLI (`gh`) must be installed; it reads `GH_TOKEN`.

## Known limits

- A title edited after the round opens is stored as it was when the round opened, but an edit made in the hours before the round opened is what entrants see.
- Search returns each pull request's current state, so the round's "still open" check uses the state at sync time, which runs minutes before the round opens.
- Merges done outside GitHub's merge button (a maintainer pushing the commit by hand and closing the pull request) count as not merged, as each sealed round's question says. Node.js does this with its own landing tool: in a GitHub search of pull requests opened from 1 to 20 November 2026, 212 were merged and at least 21 more were closed with a "Landed in" note and a commit instead. Resolution flags such pull requests (`landed_outside_github`) without changing their score, so the effect can be measured.

## Opting out

Every question and sample is public GitHub metadata, and the arena's questions name each pull request's author. Anyone who would rather not appear can [open an opt-out issue](https://github.com/Priyanshi507/orgcast-arena/issues/new?template=opt-out.yml) or ask the maintainer; their account is added to [`optout.txt`](optout.txt) and left out of every later question, Ledger sample and training-data export. Files sealed before that cannot change without breaking their seal, so they stay as they are.

## Changes and incidents

Sealed files are never edited. Every change that touches what a round asks or how it is scored is listed here.

- **20 to 24 December 2026: issues saved as pull requests.** From the afternoon of 20 December the daily workflow's GitHub searches for `is:pr` returned issues, and the store saved them as pull requests. The round of 21 December is partly affected and the rounds of 22, 23 and 24 December ask only about issues. Issues cannot be merged, so these questions resolve to no answer and are left out of every entrant's score; [`rounds/void.json`](rounds/void.json) lists each one. Fixed on 24 December: updates now read GitHub's pull request list, any search result that is an issue is refused, and the saved issues were removed with `arena/repair.py`. Found by checking why the AI-help labels of those rounds were empty.
- **AI-help rules.** Rounds of 20 and 21 December were labelled with rules 1. From 24 December, rules 2 also read plain sentences such as "AI assistance was used" or "Codex assisted with the tests", and plain denials. Each sealed label carries its rules number (`ai_help_rules`; missing means 1). Relabelled with rules 2, the round of 20 December would show AI help on 52 of 141 pull requests instead of 37.
- **25 December 2026: model entrants.** On the round of 25 December, Groq's free per-minute limit stopped gpt-oss-120b and Qwen 3.8 27B on 5 projects and gpt-oss-20b on 6, so they forecast 105, 105 and 104 of 139 questions (Gemini 3.1 Flash-Lite answered all 139). Calls that hit the limit are now retried after a wait. The never-seen benchmark ranks every entrant on the questions all of them answered and shows each one's coverage, so skipped projects cannot flatter a model. The sealed forecasts are unchanged.
- **Scheduled runs.** GitHub starts scheduled workflows late on busy days or skips them: the 00:41 UTC run did not start on 23, 24 or 25 December, and rounds opened between 06:28 and 06:54 UTC. Each round's 3-hour window for outside entries counts from the moment the round actually opens, so a late start does not shorten it.
- **24 December 2026: score page.** Intervals now resample whole projects instead of single questions, and AUC and calibration are reported. No round had been scored before this change.

## License

Code: Apache-2.0. Data in `data/`, `rounds/` and `docs/`: CC BY 4.0.
