# OrgCast Ledger method, version 0.4.1

This file is hashed into every sealed daily sample. A change to it is a new version and applies only to samples sealed after the change; earlier samples are always scored by the version they were sealed with.

## Who counts as an agent

A public pull request counts when it carries one of these signatures, found through GitHub search:

| Signature | Agent | Search | Confirmed at scoring by |
|---|---|---|---|
| claude-code-line | Claude Code | `"Generated with Claude Code" in:body` | the line in the description at sealing |
| claude-code-branch | Claude Code | `head:claude/` | head branch starts with `claude/` |
| codex-branch | Codex | `head:codex/` | head branch starts with `codex/` |
| cursor-branch | Cursor | `head:cursor/` | head branch starts with `cursor/` |
| copilot-branch | Copilot coding agent | `head:copilot/` | head branch starts with `copilot/` |
| devin-app | Devin | `author:app/devin-ai-integration` | author is `devin-ai-integration[bot]` |
| opencode-branch | OpenCode | `head:opencode/` | head branch starts with `opencode/` |

Agents that leave no signature, and users who remove it, are not counted. Pull requests whose signature is not confirmed at scoring are dropped from every figure.

## Sampling

For day D (UTC), sealed after D ends:

1. Count the day's matches for each signature (`created:D`).
2. Choose up to 5 windows inside D, each sized to hold about 60 matches (at least 60 seconds), with start times from a random generator seeded by `sha256(D | signature | version)`. Anyone can recompute them.
3. Read each window, oldest first, up to 100 results per window, until 60 candidates are found or the windows run out.
4. Go through the candidates in order of `sha256(owner/repo#number)`, skipping any whose repository, or whose human author, already has 2 in that signature's sample, and keep the first 30. One busy account or repository therefore cannot stand in for everyone. A pull request found by two signatures is kept once, under the first in the table.

The sample, the day's totals and this file's hash are written to `ledger/cohorts/D/cohort.json`, hashed with the forecasts into `SHA256SUMS`, committed, and timestamped on Bitcoin with OpenTimestamps.

## Paired human pull requests (version 0.4)

From version 0.4 (first sample: day 24 December 2026, sealed 25 December), each sampled agent pull request, except bot-authored ones other than Devin, is paired, where one can be found, with one human pull request from the same public repository, sealed in the same sample under the signature `human-control` (agent `human`). Candidates come from a search of that repository for pull requests opened on day D, or, if there are none, in the six days before D, leaving out branches named `claude/`, `codex/`, `cursor/`, `copilot/` or `opencode/`, the Devin and Copilot agent accounts, bot accounts and descriptions with the Claude Code line. The pick is the candidate with the lowest `sha256(agent id|candidate number)`, and no human pull request is used twice in a day. Each pair records `control_for`, `control_window` (`same-day` or `week-before`) and whether both have the same author. Pairs are scored by the same rules as everything else; a human pull request counts as confirmed at scoring when its branch carries no agent prefix and its author is not a bot. Agent work without a signature can still be among the human pull requests, so differences are a lower bound. Paired figures compare only pairs where both sides were scored, and are reported beside the per-agent figures, never mixed into them. Samples sealed before 0.4 have no pairs.

Many agent pull requests have no pair: most are in small personal repositories where every pull request that week carries an agent's signature, so there is no human pull request to pair with. In the first paired sample (day 24 December 2026), 97 of 210 agent pull requests (46%) got a pair; 10 were left unpaired because their author is a bot, and the rest had no human pull request in their repository that week. 66 of the 97 pairs share the same author, which compares a person's agent work with their own work without an agent; same-author and other-author pairs are reported separately. Paired figures therefore describe repositories where people also open pull requests without an agent, not all agent pull requests.

Changes to this file: 0.4.1 (25 December 2026) only rewords the pairing paragraph to say that not every agent pull request gets a pair and why; sampling and scoring are unchanged.

## Forecasts sealed with each sample

From version 0.2, each sealed sample also carries `forecasts.json`: for every pull request still open at sealing, the probability that it is merged within 14 days of being opened. The baseline (`ledger-baseline`) uses only samples whose 14-day results were complete before the day sealed: the agent's merge rate for pull requests open at sealing, refined by the author's association with the repository and by draft state, each level shrunk toward the level above it (two pseudo-observations). Forecasts are hashed into `SHA256SUMS` with the sample and scored by Brier score once that day's 14-day results are complete.

## Scoring

**At 14 days** after D ends, each pull request is read from the GitHub REST API:

- `merged`: merged within 14 days of being opened; `closed`: closed unmerged within 14 days; `open`: neither; `gone`: no longer readable.
- `reviewed_by_other` (read for merged pull requests only): at least one submitted review by an account other than the author and not a bot.
- `self_merged`: for a human author, whether the merge was done by the author's own account.
- Size (additions, deletions, files) and the repository's star count and owner type, as they are when read.

**At 30 days** after each merge, it counts as `reverted` if, within those 30 days, the repository has a pull request whose description says `Reverts owner/repo#number` for exactly that number, or a commit other than the merge commit whose message says `This reverts commit <merge commit>`. Search is used only to find candidates; each candidate's own text is checked, because GitHub search also returns near matches and the merge commit itself.

**Fixed within 30 days** (added in version 0.3, 22 December 2026). Reverts are rare and miss most merges that needed repair, so each merged pull request is also checked for a later fix. The pull request's added lines are read from its file patches, ignoring lock, vendored, generated, minified and image files and lines with fewer than four characters or no letters or digits. For up to 10 of its files, the base branch's commits on that file in the 30 days after the merge are listed, and up to 15 of them are read with their diffs. Merge commits are skipped. A commit counts as a fix when the first line of its message reads as a fix (fix, bug, bugfix, hotfix, regression, broken, crash, repair; not a revert, and not a typo, lint, formatting, comment or docs change) and it either names the pull request (`#number`) or removes or rewrites at least 2 of the pull request's added lines, matched by their text, with those lines making up at least half of the meaningful lines the commit removed (so a large unrelated change that brushes the pull request does not count). The first fix's commit, title and number of matched lines are stored so each flag can be checked by hand. `revised` records whether any later commit, fix or not, rewrote at least 2 of those lines. Fixes whose message does not say fix, and fixes made outside the base branch, are missed, so this is a lower bound. Samples sealed before this version are checked too, and those figures are marked as added after sealing. Reverts written another way are missed, so this is a lower bound.

## Reporting

Figures are per agent, never per person, with 95% Wilson intervals. The same cap of 2 per repository and per human author, per agent and day, is applied when reading any sample, including retrospective ones drawn before the cap existed. Review shares are also shown for repositories with 10 or more stars, because most signed agent pull requests are in small personal repositories. Author accounts are stored only as a salted hash. Retrospective runs of this method on past days are reported separately and are not sealed.

## Limits

- GitHub search can lag and caps results; windows are read in order of creation.
- Merge rate is not quality: repositories differ, and authors often merge their own agent's work. The self-merge and review shares are shown so readers can see that.
- Star counts and sizes are read at scoring time, not at sealing.
