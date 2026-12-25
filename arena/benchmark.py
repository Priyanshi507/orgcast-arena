"""The monthly never-seen benchmark: every forecast in a month's rounds was sealed before its answer existed.

Each month gets a leaderboard of every entrant (free AI models and baselines) on the questions asked that
month, and an export of those questions in the training environment's format, so any model can be scored
on them later. Only models whose training data ends before the month can be scored fairly on the export;
the sealed live forecasts need no such caveat.
"""

import gzip
import html
import json
from datetime import timedelta
from pathlib import Path

from . import config
from .baselines import author_record, context, is_returning
from .board import collect, leaderboard, _auc_cell, _gain_cell
from .model import parse_ts


def months(rows):
    return sorted({r["day"][:7] for r in rows})


def month_table(rows, month):
    """Ranked on the questions every entrant answered, so a model that skipped hard projects gains nothing;
    each entrant's coverage and score on all its own answers are shown beside it."""
    mine = [r for r in rows if r["day"].startswith(month)]
    if not mine:
        return None
    total = {r["id"] for r in mine}
    entrants = sorted({r["entrant"] for r in mine})
    shared = set(total)
    for e in entrants:
        shared &= {r["id"] for r in mine if r["entrant"] == e}
    table = leaderboard([r for r in mine if r["id"] in shared]) if shared else []
    own = {t["entrant"]: t for t in leaderboard(mine)}
    for t in table:
        t["answered"] = own[t["entrant"]]["questions"]
        t["brier_all_answered"] = own[t["entrant"]]["brier"]
    return {"month": month, "rounds": len({r["day"] for r in mine}), "questions": len(total),
            "shared_questions": len(shared), "entrants": table}


def export_month(rounds, store, month, out_dir):
    """Resolved, non-void questions asked in `month`, with the fields the environment's prompt uses."""
    from .resolve import _void
    void = _void(rounds)
    rows = []
    for day in rounds.days():
        if not day.startswith(month):
            continue
        res = rounds.resolutions(day)
        if res is None:
            continue
        q = rounds.questions(day)
        asked = parse_ts(q["asked_at"])
        fc = rounds.forecasts(day)
        floor = asked - timedelta(days=config.STORE_DAYS)
        ctx = {}
        for x in q["questions"]:
            out = (res.get(x["id"]) or {}).get("outcome")
            if x["id"] in void or out is None:
                continue
            if x["repo"] not in ctx:
                ctx[x["repo"]] = context(store.load(x["repo"], floor, asked), asked)
            c = ctx[x["repo"]]
            merged, settled = author_record({"author": x["author"]}, c)
            rows.append({"id": x["id"], "repo": x["repo"], "number": x["number"], "title": x["title"],
                         "author": x["author"], "asked_at": q["asked_at"], "resolve_at": q["resolve_at"],
                         "author_merged": merged, "author_settled": settled,
                         "author_returning": is_returning(x["author"], asked, c["first"]),
                         "repo_rate": fc["repo-rate"][x["id"]], "anchor": fc["author-history"][x["id"]],
                         "outcome": out, "landed_outside_github": bool(res[x["id"]].get("landed_outside_github"))})
    if not rows:
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_dir / f"{month}.jsonl.gz", "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    return len(rows)


def write(rounds, store, root, docs, now_iso):
    rows = collect(rounds)
    tables = [t for t in (month_table(rows, m) for m in months(rows)) if t]
    exported = {m: export_month(rounds, store, m, root / "data" / "benchmark") for m in months(rows)}
    (docs / "benchmark.json").write_text(json.dumps({"updated": now_iso, "months": tables, "exported": exported}, indent=1) + "\n")
    (docs / "benchmark.html").write_text(render(tables, exported, now_iso))


def _table(t):
    body = "\n".join(
        f"<tr><td>{i}</td><td>{html.escape(e['entrant'])}</td><td>{e['answered']} of {t['questions']}</td><td>{e['brier']:.3f}</td>"
        f"<td>{_auc_cell(e['auc'])}</td><td>{_gain_cell(e['vs_reference'])}</td></tr>"
        for i, e in enumerate(t["entrants"], 1))
    return (f"<h2>{html.escape(t['month'])}</h2><p class=\"muted\">{t['rounds']} rounds, {t['questions']} questions. "
            f"Ranked on the {t['shared_questions']} questions every entrant answered.</p>"
            "<table><thead><tr><th>#</th><th>Entrant</th><th>Answered</th><th>Brier (shared)</th><th>AUC (shared)</th>"
            "<th>Gain over author history (95% interval)</th></tr></thead><tbody>\n" + body + "\n</tbody></table>")


def render(tables, exported, now_iso):
    months_html = "\n".join(_table(t) for t in reversed(tables)) or (
        "<p>The first month fills once the first rounds are answered, 14 days after they open "
        "(the round of 19 December 2026 is answered on 2 January 2027).</p>")
    files = ", ".join(f'<a href="https://github.com/Priyanshi507/orgcast-arena/blob/main/data/benchmark/{m}.jsonl.gz">{m}</a>'
                      for m, n in sorted(exported.items()) if n)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OrgCast never-seen benchmark: AI models forecasting real software outcomes</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #ddd}} .muted{{color:#666;font-size:.9rem}}
@media (prefers-color-scheme:dark){{body{{background:#111;color:#eee}}th,td{{border-color:#333}}.muted{{color:#aaa}}}}
</style></head><body>
<h1>The never-seen benchmark</h1>
<p>Every day, free AI models forecast whether fresh pull requests in 20 large open-source projects will be merged within
14 days. Their forecasts are saved and timestamped on Bitcoin before any answer exists, so no model can have seen an
answer in training. Each month's questions are scored here once answered, beside the author-history and project-rate
baselines. Lower Brier is better; AUC is the chance a merged pull request got a higher forecast than an unmerged one;
gain intervals resample whole projects.</p>
{months_html}
<p class="muted">Each month's answered questions, in the format of the <a href="https://github.com/Priyanshi507/orgcast-arena/tree/main/environments/software_futures">software-futures</a> environment: {files or "none yet"}.
Scoring a model on them later is fair only if its training data ends before that month. Updated {html.escape(now_iso)}.
Back to the <a href="index.html">arena</a>.</p>
</body></html>
"""
