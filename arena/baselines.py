"""Baseline forecasters. Each sees only outcomes that were settled before the question was asked."""

from datetime import timedelta

from . import config


def _rate(hits, n, prior_p, prior_n):
    return (hits + prior_p * prior_n) / (n + prior_n)


def history_outcomes(prs, asked_at):
    """Earlier PRs turned into the same question, asked at age HISTORY_AGE_HOURS, keeping only answers known by `asked_at`."""
    age = timedelta(hours=config.HISTORY_AGE_HOURS)
    horizon = timedelta(days=config.HORIZON_DAYS)
    earliest = asked_at - horizon - age - timedelta(days=config.LOOKBACK_DAYS)
    out = []
    for pr in prs:
        t = pr.created_at + age
        if pr.is_bot or pr.created_at < earliest or t + horizon > asked_at:
            continue
        if pr.open_at(t):
            out.append((pr, pr.merged_by(t + horizon)))
    return out


def returning_authors(prs, asked_at):
    return {p.author for p in prs if p.merged_at is not None and p.merged_at < asked_at}


class Constant:
    name = "always-50"

    def predict(self, question, ctx):
        return 0.5


class RepoRate:
    name = "repo-rate"

    def predict(self, question, ctx):
        known = ctx["known"]
        return _rate(sum(o for _, o in known), len(known), 0.5, 4)


class AuthorHistory:
    """The author's own record in the project, pulled toward the rate of authors like them (returning or new)."""

    name = "author-history"

    def predict(self, question, ctx):
        known, returning = ctx["known"], ctx["returning"]
        repo_p = RepoRate().predict(question, ctx)
        is_returning = question["author"] in returning
        group = [o for pr, o in known if (pr.author in returning) == is_returning]
        group_p = _rate(sum(group), len(group), repo_p, 8)
        mine = [o for pr, o in known if pr.author == question["author"]]
        return _rate(sum(mine), len(mine), group_p, 4)


BASELINES = [Constant(), RepoRate(), AuthorHistory()]


def author_record(question, ctx):
    mine = [o for pr, o in ctx["known"] if pr.author == question["author"]]
    return sum(mine), len(mine)


def context(prs, asked_at):
    return {"known": history_outcomes(prs, asked_at), "returning": returning_authors(prs, asked_at)}
