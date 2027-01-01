# software-futures

A training and evaluation environment where the future is the label. Each task asks a model whether a real pull request in a large open-source project will be merged within 14 days. The answer is what GitHub later recorded, so the reward comes from the world, not from a grader or a human label.

The questions are past rounds of the [OrgCast Arena](https://github.com/Priyanshi507/orgcast-arena), rebuilt from stored pull request snapshots under the arena's rules: pull requests opened in the 24 hours before the question, still open, not written by a bot, and only facts known when the question was asked.

## Why it is useful

- **Fresh data every day.** The twenty projects opened about 1,470 pull requests a day between them in November 2026. Each day's questions can be added once their 14 days have passed, and no question can be in a model's training data before its answer exists. This release is a fixed snapshot; rebuild it as below for newer questions.
- **A proper reward.** The reward is 1 minus the Brier score of the stated probability. It is bounded in [0, 1] and highest for honest, calibrated forecasts, so a model cannot game it by being overconfident.
- **A skill coding agents need.** Predicting whether maintainers will accept a change is the judgement a coding agent needs before it opens a pull request.

## Data

| Split | Questions asked | Questions | Share merged |
|---|---|---|---|
| train | 15 Oct to 5 Nov 2026 | 10,842 | 48.4% |
| test | 20 Nov to 5 Dec 2026 | 8,426 | 46.0% |

The 6,897 questions asked from 6 to 19 November are left out of both splits. Their answers only became known inside the test period, so training on them would let a model learn what happened after the test questions were asked. Every training answer was settled by 20 November.

Each row of `software_futures/data/questions.jsonl.gz` holds: `id`, `repo`, `number`, `title`, `author`, `asked_at`, `resolve_at`, `author_merged` and `author_settled` (the author's recent record), `author_returning`, `repo_rate`, `anchor` (the author-history baseline), `outcome` and `landed_outside_github`. At most 40 questions per project per day, picked by a hash of the question id.

## Scores to beat on the test split

| Forecaster | Brier | Reward (1 − Brier) |
|---|---|---|
| Author history (the `anchor` field) | 0.196 | 0.804 |
| Project rate | 0.229 | 0.771 |
| Always 50% | 0.250 | 0.750 |

The `skill_over_baseline` metric records, per question, how far the model's reward is above the anchor's.

## Use

    uv pip install -e environments/software_futures
    uv run vf-validate software-futures -n 5 --runtime.type subprocess
    uv run vf-run software-futures -n 20 -r 1

Options: `--taskset.split train|test|all` (default `test`), `--taskset.show_anchor false` to hide the baseline's estimate for a harder task, and `--taskset.data_path FILE` to score on one month of the arena's [never-seen benchmark](https://priyanshi507.github.io/orgcast-arena/benchmark.html) (`data/benchmark/YYYY-MM.jsonl.gz` in the arena repository). A month is a fair test only for a model whose training data ends before it.

The taskset ships a plain chat harness with no tools, and it is the default. Use it, or any harness without web access, because each pull request's outcome is public on GitHub and a model that can browse could look it up.

## Changes

- 0.2.1: pins `renderers` below 0.5. Its 0.5.0 release on 31 December 2026 removed a name that `verifiers` 0.5.1 and 0.5.2 import, so installing the environment failed. Tasks and data are the same as 0.2.0.
- 0.2.0: training questions answered inside the test period are left out; Node.js pull requests landed outside GitHub's merge button count as merged. The test split's questions are unchanged.

## Model results

<!-- model-test:start -->
Free-tier models on a fixed sample of 300 test-split questions, with the default prompt (anchor shown). Updated 2026-12-24.

| Model | Asked | No probability | Brier, environment scoring | Brier on answered | Anchor on the same questions | Gain over anchor (95% interval) |
|---|---|---|---|---|---|---|
| `groq:openai/gpt-oss-120b` | 300 of 300 | 0 | 0.184 | 0.184 | 0.178 | -0.006 (-0.011 to +0.000) |
| `groq:openai/gpt-oss-20b` | 300 of 300 | 0 | 0.182 | 0.182 | 0.178 | -0.003 (-0.012 to +0.003) |
| `groq:qwen/qwen3.8-27b` | 300 of 300 | 1 | 0.177 | 0.174 | 0.179 | +0.005 (-0.002 to +0.012) |
| `gemini:gemini-3.1-flash-lite` | 300 of 300 | 0 | 0.190 | 0.190 | 0.178 | -0.012 (-0.020 to -0.002) |

Lower Brier is better. The environment scores a reply with no parsable probability as Brier 1. A positive gain means the model beat the author-history anchor it was shown; its interval resamples whole projects. Every reply is kept in [`model-test/`](https://github.com/Priyanshi507/orgcast-arena/tree/main/model-test).
<!-- model-test:end -->

## Rebuild the data

From the repository root, after the daily workflow has synced `data/prs/`:

    python3 -m arena export --from 2026-10-15T09:51:00Z --to 2026-12-05T09:51:00Z \
        --out environments/software_futures/software_futures/data/questions.jsonl.gz

The last question must be asked at least 14 days before the snapshots were synced.

## Limits

- Node.js lands some pull requests with its own tool and then closes them, so GitHub shows them as closed rather than merged. In 0.2.0, 41 Node questions whose pull request has a "Landed in" note with a commit, closed before the resolution time, count as merged and carry `landed_outside_github: true`. They were found with GitHub's search, so a landing noted some other way may be missed.

- Titles are stored as they stand at sync time; a title edited after the question was asked is read in its edited form.
- Author records start on 30 Sep 2026, so early questions see a shorter history and long-time contributors can look new.
- The prompt has the title and the author's record, not the description or the diff. Since 19 Dec 2026 the arena saves each sampled pull request's description, size, files, labels, draft state and the author's role at question time, before any outcome exists; a later release will use them.

## License

Code: Apache-2.0. Data: CC BY 4.0, derived from public GitHub pull request metadata.
