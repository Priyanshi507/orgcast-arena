# software-futures

A training and evaluation environment where the future is the label. Each task asks a model whether a real pull request in a large open-source project will be merged within 14 days. The answer is what GitHub later recorded, so the reward comes from the world, not from a grader or a human label.

The questions are past rounds of the [OrgCast Arena](https://github.com/Priyanshi507/orgcast-arena), rebuilt from stored pull request snapshots under the arena's rules: pull requests opened in the 24 hours before the question, still open, not written by a bot, and only facts known when the question was asked.

## Why it is useful

- **Unlimited fresh data.** Twenty projects open about 1,500 pull requests a day between them. The arena keeps adding answered questions every day, and none of them can be in a model's training data before their answer exists.
- **A proper reward.** The reward is 1 minus the Brier score of the stated probability. It is bounded in [0, 1] and highest for honest, calibrated forecasts, so a model cannot game it by being overconfident.
- **A skill coding agents need.** Predicting whether maintainers will accept a change is the judgement a coding agent needs before it opens a pull request.

## Data

| Split | Questions asked | Questions | Share merged |
|---|---|---|---|
| train | 15 Oct to 19 Nov 2026 | 17,739 | 48.2% |
| test | 20 Nov to 5 Dec 2026 | 8,426 | 45.8% |

Each row of `software_futures/data/questions.jsonl.gz` holds: `id`, `repo`, `number`, `title`, `author`, `asked_at`, `resolve_at`, `author_merged` and `author_settled` (the author's recent record), `author_returning`, `repo_rate`, `anchor` (the author-history baseline) and `outcome`. At most 40 questions per project per day, picked by a hash of the question id.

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

Options: `--taskset.split train|test|all` (default `test`) and `--taskset.show_anchor false` to hide the baseline's estimate for a harder task.

The taskset ships a plain chat harness with no tools, and it is the default. Use it, or any harness without web access, because each pull request's outcome is public on GitHub and a model that can browse could look it up.

## Model results

<!-- model-test:start -->
Free-tier models on a fixed sample of 300 test-split questions, with the default prompt (anchor shown). Updated 2026-12-22.

| Model | Asked | No probability | Brier, environment scoring | Brier on answered | Anchor on the same questions | Gain over anchor (95% interval) |
|---|---|---|---|---|---|---|
| `groq:openai/gpt-oss-120b` | 300 of 300 | 0 | 0.184 | 0.184 | 0.178 | -0.006 (-0.011 to -0.000) |
| `groq:openai/gpt-oss-20b` | 300 of 300 | 0 | 0.182 | 0.182 | 0.178 | -0.003 (-0.009 to +0.003) |
| `groq:qwen/qwen3.8-27b` | 296 of 300 | 1 | 0.178 | 0.175 | 0.180 | +0.005 (-0.002 to +0.013) |
| `gemini:gemini-3.1-flash-lite` | 300 of 300 | 0 | 0.190 | 0.190 | 0.178 | -0.012 (-0.024 to +0.001) |

Lower Brier is better. The environment scores a reply with no parsable probability as Brier 1. A positive gain means the model beat the author-history anchor it was shown. Every reply is kept in [`model-test/`](https://github.com/Priyanshi507/orgcast-arena/tree/main/model-test).
<!-- model-test:end -->

## Rebuild the data

From the repository root, after the daily workflow has synced `data/prs/`:

    python3 -m arena export --from 2026-10-15T09:51:00Z --to 2026-12-05T09:51:00Z \
        --out environments/software_futures/software_futures/data/questions.jsonl.gz

The last question must be asked at least 14 days before the snapshots were synced.

## Limits

- Titles are stored as they stand at sync time; a title edited after the question was asked is read in its edited form.
- Author records start on 30 Sep 2026, so early questions see a shorter history and long-time contributors can look new.
- The prompt has the title and the author's record, not the description or the diff. Since 19 Dec 2026 the arena saves each sampled pull request's description, size, files, labels, draft state and the author's role at question time, before any outcome exists; a later release will use them.

## License

Code: Apache-2.0. Data: CC BY 4.0, derived from public GitHub pull request metadata.
