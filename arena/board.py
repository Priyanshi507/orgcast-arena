import html
import json
import math
import random
from pathlib import Path

REFERENCE = "author-history"


def brier(p, o):
    return (p - (1.0 if o else 0.0)) ** 2


def log_loss(p, o):
    p = min(1 - 1e-6, max(1e-6, p))
    return -math.log(p if o else 1 - p)


def auc(pairs):
    """Chance a merged pull request got a higher probability than an unmerged one; ties count half."""
    ranked = sorted(pairs, key=lambda t: t[0])
    pos = sum(1 for _, o in ranked if o)
    neg = len(ranked) - pos
    if not pos or not neg:
        return None
    rank_sum, i = 0.0, 0
    while i < len(ranked):
        j = i
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            j += 1
        mid = (i + 1 + j) / 2
        rank_sum += mid * sum(1 for _, o in ranked[i:j] if o)
        i = j
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg)


def _sealed_context(rounds, day):
    path = rounds.dir(day) / "context.json"
    return json.loads(path.read_text()) if path.exists() else {}


def collect(rounds):
    """Rows of (round, question, entrant, probability, outcome, AI-help label) for every resolved question."""
    rows = []
    for day in rounds.days():
        res = rounds.resolutions(day)
        if res is None:
            continue
        from .entries import entry_forecasts, voided
        round_ = rounds.questions(day)
        repo_of = {q["id"]: q["repo"] for q in round_["questions"]}
        ctx = _sealed_context(rounds, day)
        void = voided(round_, res)
        outside = {e: {q: p for q, p in fc.items() if q not in void} for e, fc in entry_forecasts(rounds, day).items()}
        for entrant, fc in {**rounds.forecasts(day), **outside}.items():
            for qid, p in fc.items():
                outcome = res.get(qid, {}).get("outcome")
                if outcome is not None:
                    rows.append({"day": day, "id": qid, "repo": repo_of[qid], "entrant": entrant, "p": p, "o": outcome,
                                 "ai_help": (ctx.get(qid) or {}).get("ai_help")})
    return rows


def by_ai_help(rows):
    """For questions labelled at question time: how often each side was merged, and each entrant's Brier on it."""
    from .aihelp import group
    labelled = [r for r in rows if r.get("ai_help")]
    out = []
    for side in ("AI help shown", "No sign of AI help"):
        mine = [r for r in labelled if group(r["ai_help"]) == side]
        if not mine:
            continue
        outcomes = {r["id"]: r["o"] for r in mine}
        scores = {}
        for e in sorted({r["entrant"] for r in mine}):
            es = [r for r in mine if r["entrant"] == e]
            scores[e] = sum(brier(r["p"], r["o"]) for r in es) / len(es)
        out.append({"side": side, "questions": len(outcomes),
                    "merged": sum(outcomes.values()) / len(outcomes), "brier": scores})
    return out


def paired_gain(rows, entrant, reference=REFERENCE, draws=2000, seed=0):
    """Mean Brier gain over the reference on questions both answered.

    The 95% interval resamples whole projects, not single questions: questions from one project move
    together (a release freeze, a busy maintainer), so treating them as independent makes the interval
    too narrow.
    """
    mine = {r["id"]: r for r in rows if r["entrant"] == entrant}
    ref = {r["id"]: r for r in rows if r["entrant"] == reference}
    common = sorted(set(mine) & set(ref))
    if len(common) < 20:
        return None
    by_repo = {}
    for i in common:
        repo = mine[i].get("repo") or i.split("#")[0]
        by_repo.setdefault(repo, []).append(brier(ref[i]["p"], ref[i]["o"]) - brier(mine[i]["p"], mine[i]["o"]))
    groups = list(by_repo.values())
    diffs = [d for g in groups for d in g]
    rng = random.Random(seed)
    means = []
    for _ in range(draws):
        pick = [rng.choice(groups) for _ in groups]
        means.append(sum(sum(g) for g in pick) / sum(len(g) for g in pick))
    means.sort()
    return {"n": len(common), "projects": len(groups), "gain": sum(diffs) / len(diffs),
            "lo": means[int(0.025 * draws)], "hi": means[int(0.975 * draws)]}


def calibration(rows, entrant, bins=10):
    """Mean forecast against the share merged, in equal-width probability bins."""
    out = []
    mine = [r for r in rows if r["entrant"] == entrant]
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        inside = [r for r in mine if lo <= r["p"] < hi or (b == bins - 1 and r["p"] == 1.0)]
        if inside:
            out.append({"from": lo, "to": hi, "n": len(inside), "forecast": sum(r["p"] for r in inside) / len(inside),
                        "merged": sum(r["o"] for r in inside) / len(inside)})
    return out


def leaderboard(rows):
    entrants = sorted({r["entrant"] for r in rows})
    table = []
    for e in entrants:
        mine = [r for r in rows if r["entrant"] == e]
        table.append({
            "entrant": e,
            "questions": len(mine),
            "brier": sum(brier(r["p"], r["o"]) for r in mine) / len(mine),
            "log_loss": sum(log_loss(r["p"], r["o"]) for r in mine) / len(mine),
            "auc": auc([(r["p"], r["o"]) for r in mine]),
            "vs_reference": paired_gain(rows, e) if e != REFERENCE else None,
            "calibration": calibration(rows, e),
        })
    return sorted(table, key=lambda t: t["brier"])


def write_site(rounds, out_dir, now_iso):
    rows = collect(rounds)
    table = leaderboard(rows)
    sides = by_ai_help(rows)
    days = rounds.days()
    latest = None
    if days:
        from .entries import deadline
        q = rounds.questions(days[-1])
        latest = {"day": days[-1], "questions": len(q["questions"]), "deadline": deadline(q).strftime("%Y-%m-%d %H:%M UTC")}
    from .resolve import _void
    void = _void(rounds)
    pending = sum(1 for d in days if rounds.resolutions(d) is None for q in rounds.questions(d)["questions"] if q["id"] not in void)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "leaderboard.json").write_text(json.dumps(
        {"updated": now_iso, "rounds": len(days), "pending_questions": pending, "void_questions": len(void), "entrants": table,
         "ai_help": sides}, indent=1) + "\n")
    (out / "index.html").write_text(render(table, len(days), pending, now_iso, sides, latest, len(void)))


def _gain_cell(g):
    if g is None:
        return "–"
    return f"{g['gain']:+.3f} ({g['lo']:+.3f} to {g['hi']:+.3f}, n={g['n']}, {g['projects']} projects)"


def _auc_cell(a):
    return "–" if a is None else f"{a:.3f}"


def _void_note(n):
    if not n:
        return ""
    return (f" {n} questions from 21 to 24 December 2026 turned out to be about issues, not pull requests, and count for nobody "
            "(<a href=\"https://github.com/Priyanshi507/orgcast-arena#changes-and-incidents\">what happened</a>).")


def _count(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def render_ai_help(sides):
    if not sides:
        return ("<p class=\"muted\">Labels start with the round of 20 December 2026, so this table fills once "
                "those questions are answered.</p>")
    entrants = sorted({e for s in sides for e in s["brier"]})
    head = "".join(f"<th>{html.escape(e)} Brier</th>" for e in entrants)
    rows = "\n".join(
        f"<tr><td>{html.escape(s['side'])}</td><td>{s['questions']}</td><td>{s['merged']:.0%}</td>"
        + "".join(f"<td>{s['brier'][e]:.3f}</td>" if e in s["brier"] else "<td>–</td>" for e in entrants)
        + "</tr>"
        for s in sides
    )
    return f"<table><thead><tr><th>Pull requests</th><th>Questions</th><th>Merged</th>{head}</tr></thead><tbody>\n{rows}\n</tbody></table>"


def render_entry(latest):
    from . import config
    if not latest:
        return ""
    day = html.escape(latest["day"])
    return (f"<h2>Enter the arena</h2>\n<p>Anyone can forecast. The newest round, {day}, has {latest['questions']} questions "
            f"(<a href=\"{config.REPO_URL}/blob/main/rounds/{day}/questions.json\">questions.json</a>). "
            f"<a href=\"{config.REPO_URL}/issues/new?template=entry.yml\">Open an entry</a> titled "
            f"<code>Entry: {day}</code> with your probabilities before {html.escape(latest['deadline'])}. "
            "GitHub's own record of when the issue was opened and last edited decides whether it counts, "
            "and questions settled before the deadline are left out of your score.</p>")


def render(table, n_rounds, pending, now_iso, sides=(), latest=None, n_void=0):
    body_rows = "\n".join(
        f"<tr><td>{i}</td><td>{html.escape(t['entrant'])}</td><td>{t['questions']}</td>"
        f"<td>{t['brier']:.3f}</td><td>{t['log_loss']:.3f}</td><td>{_auc_cell(t['auc'])}</td><td>{_gain_cell(t['vs_reference'])}</td></tr>"
        for i, t in enumerate(table, 1)
    ) or '<tr><td colspan="7">No round has resolved yet. The first answers arrive 14 days after the first round.</td></tr>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OrgCast Arena: live forecasting on open-source software</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #ddd}}
th{{font-weight:600}} .muted{{color:#666;font-size:.9rem}}
@media (prefers-color-scheme:dark){{body{{background:#111;color:#eee}}th,td{{border-color:#333}}.muted{{color:#aaa}}}}
</style></head><body>
<h1>OrgCast Arena</h1>
<p>Every day the arena asks whether fresh pull requests in 20 large open-source projects will be merged within 14 days.
Each entrant's forecasts are saved in this repository before the answer exists, then scored when GitHub records it.
Nothing about the answers can be in any model's training data.</p>
<p>Also here: the <a href="benchmark.html">never-seen benchmark</a>, free AI models scored month by month on these sealed rounds; the <a href="ledger.html">OrgCast Ledger</a>, what happens to AI-agent pull requests across public GitHub,
and a free <a href="card.html">report card</a> for your own repository.</p>
<p class="muted">{_count(n_rounds, "round")} so far, {_count(pending, "question")} waiting for their answer. Updated {html.escape(now_iso)}.{_void_note(n_void)}</p>
<table><thead><tr><th>#</th><th>Entrant</th><th>Questions</th><th>Brier</th><th>Log loss</th><th>AUC</th><th>Gain over author history (95% interval)</th></tr></thead>
<tbody>
{body_rows}
</tbody></table>
<p class="muted">Lower Brier and log loss are better. AUC is the chance that a merged pull request got a higher forecast than an unmerged one: 0.5 is guessing, 1 is perfect, higher is better. Gain is measured on the questions both forecasters answered; a positive gain means fewer errors than the author-history baseline. Its interval resamples whole projects, because questions from one project are not independent. Each entrant's calibration (forecast against share merged, in tenths) is in <a href="leaderboard.json">leaderboard.json</a>.</p>
<h2>AI-assisted or not</h2>
<p>When each question opens, the arena reads the pull request's description and branch and seals a label with the round:
AI help shown (a coding agent's signature, or the author says AI helped) or no sign of it. Does AI-assisted work get merged as often,
and can forecasters tell which will be?</p>
{render_ai_help(sides)}
{render_entry(latest)}
</body></html>
"""
