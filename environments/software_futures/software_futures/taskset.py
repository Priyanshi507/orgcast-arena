"""software-futures: forecast whether a real open-source pull request gets merged within 14 days.

Questions come from the OrgCast Arena's rounds on 20 large projects. Every field in the prompt
was public when the question was asked, and the label is what GitHub later recorded, so the
future itself is the training signal. The reward is one minus the Brier score of the stated
probability: proper, bounded in [0, 1], and highest for honest, calibrated forecasts.
"""

import gzip
import json
import re
from collections.abc import Iterator
from importlib import resources
from typing import Literal

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness

SYSTEM = (
    "You forecast real open-source work. Each question is about a pull request that was opened "
    "in the 24 hours before the question was asked and was still open then. Estimate the "
    "probability that it is merged by the resolution time. Reason briefly from the evidence "
    "given, then end with <probability>P</probability>, where P is a number between 0 and 1."
)
_PROB = re.compile(r"<probability>\s*([0-9]*\.?[0-9]+)\s*</probability>", re.IGNORECASE)
# Questions asked from this date on are held out. Training keeps only questions whose answer was
# already known by then, so no training label comes from inside the test period.
SPLIT_AT = "2026-11-20"


def split_of(row: dict) -> str | None:
    if row["asked_at"] >= SPLIT_AT:
        return "test"
    return "train" if row["resolve_at"] <= SPLIT_AT else None


def parse_probability(text: str) -> float | None:
    matches = _PROB.findall(text or "")
    if not matches:
        return None
    p = float(matches[-1])
    return p if 0.0 <= p <= 1.0 else None


def brier_reward(p: float | None, outcome: bool) -> float:
    if p is None:
        return 0.0
    return 1.0 - (p - (1.0 if outcome else 0.0)) ** 2


def build_prompt(row: dict, show_anchor: bool) -> str:
    returning = (
        "has had pull requests merged in this project before"
        if row["author_returning"]
        else "has no merged pull request in this project in the records"
    )
    lines = [
        f"Project: {row['repo']}",
        f"Pull request title: \"{row['title']}\"",
        f"Author: {row['author']}, who {returning}.",
        f"Author's recent record: {row['author_merged']} of {row['author_settled']} comparable pull requests "
        f"were merged within 14 days.",
        f"Project's recent rate: about {row['repo_rate']:.0%} of comparable pull requests were merged within 14 days.",
    ]
    if show_anchor:
        lines.append(f"A statistical estimate from the author's record: {row['anchor']:.2f}.")
    lines += [
        f"Asked at: {row['asked_at']}. Resolves at: {row['resolve_at']}.",
        f"Question: will this pull request be merged by {row['resolve_at']}?",
    ]
    return "\n".join(lines)


def load_rows(data_path: str = "") -> list[dict]:
    path = resources.files("software_futures") / "data" / "questions.jsonl.gz" if not data_path else None
    with (path.open("rb") if path else open(data_path, "rb")) as raw, gzip.open(raw, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class SoftwareFuturesData(vf.TaskData):
    outcome: bool
    """Whether GitHub recorded the merge by the resolution time."""
    anchor: float
    """The author-history baseline's forecast, kept for the skill metric."""


class SoftwareFuturesTask(vf.Task[SoftwareFuturesData]):
    @vf.stop
    async def single_turn(self, trace: vf.Trace) -> bool:
        return trace.num_turns >= 1

    @vf.reward(weight=1.0)
    async def brier(self, trace: vf.Trace) -> float:
        return brier_reward(parse_probability(trace.last_reply), self.data.outcome)

    @vf.metric
    async def skill_over_baseline(self, trace: vf.Trace) -> float:
        """Positive when the forecast beats the author-history baseline on this question."""
        p = parse_probability(trace.last_reply)
        if p is None:
            return 0.0
        return brier_reward(p, self.data.outcome) - brier_reward(self.data.anchor, self.data.outcome)

    async def validate(self, runtime: vf.Runtime) -> bool:
        gold = f"<probability>{1.0 if self.data.outcome else 0.0}</probability>"
        return brier_reward(parse_probability(gold), self.data.outcome) == 1.0


class SoftwareFuturesConfig(vf.TasksetConfig):
    split: Literal["train", "test", "all"] = "test"
    show_anchor: bool = True
    """Give the model the baseline's estimate. Turn off for a harder task."""
    data_path: str = ""
    """A month of the arena's never-seen benchmark (data/benchmark/YYYY-MM.jsonl.gz); every row is a test question."""


class SoftwareFuturesTaskset(vf.Taskset[SoftwareFuturesTask, SoftwareFuturesConfig]):
    def load(self) -> Iterator[SoftwareFuturesTask]:
        for row in load_rows(self.config.data_path):
            split = "test" if self.config.data_path else split_of(row)
            if split is None or (self.config.split != "all" and self.config.split != split):
                continue
            yield SoftwareFuturesTask(
                SoftwareFuturesData(
                    id=row["id"],
                    prompt=build_prompt(row, self.config.show_anchor),
                    system_prompt=SYSTEM,
                    outcome=row["outcome"],
                    anchor=row["anchor"],
                ),
                self.config.task,
            )


class SoftwareFuturesHarness(NullHarness):
    """Plain chat with no shell tools, the default for this taskset: the model answers from the prompt alone."""
