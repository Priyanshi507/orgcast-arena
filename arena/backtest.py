"""Replays past rounds from the stored snapshots, to test baselines before live answers arrive."""

from datetime import timedelta

from . import config
from .board import leaderboard
from .rounds import baseline_forecasts, make_questions


def backtest(store, first_asked_at, days, now):
    rows = []
    horizon = timedelta(days=config.HORIZON_DAYS)
    for d in range(days):
        asked = first_asked_at + timedelta(days=d)
        if asked + horizon > now:
            break
        round_ = make_questions(store, asked)
        forecasts = baseline_forecasts(store, round_)
        for q in round_["questions"]:
            pr = next(p for p in store.load(q["repo"], asked - timedelta(days=1), asked) if p.number == q["number"])
            outcome = pr.merged_by(asked + horizon)
            for entrant, fc in forecasts.items():
                rows.append({"id": q["id"], "repo": q["repo"], "entrant": entrant, "p": fc[q["id"]], "o": outcome})
    return rows, leaderboard(rows)
