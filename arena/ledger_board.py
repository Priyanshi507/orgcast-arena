"""Per-agent summary of the Ledger, written to docs/ledger.json and docs/ledger.html. Agents only, never people."""

import html
import json
import math
from statistics import median

from .ledger import Ledger, SIGNATURES, capped

AGENTS = sorted({a for a, _, _ in SIGNATURES.values()} - {"human"})


def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return {"k": k, "n": n, "pct": round(100 * p, 1), "lo": round(100 * max(0, c - h), 1), "hi": round(100 * min(1, c + h), 1)}


def rows(ledger):
    """Every sampled pull request with its outcomes. Within a day and agent, each repository and human
    author counts at most twice, the same cap new samples are drawn with, so older samples are read alike."""
    out = []
    for day in ledger.days():
        cohort = ledger.load(day, "cohort.json")
        merges = (ledger.load(day, "merge-14d.json") or {}).get("results", {})
        reverts = (ledger.load(day, "revert-30d.json") or {}).get("results", {})
        fixes = (ledger.load(day, "fix-30d.json") or {}).get("results", {})
        kept = []
        for agent in sorted({r["agent"] for r in cohort["pull_requests"]} - {"human"}):
            kept += capped([r for r in cohort["pull_requests"] if r["agent"] == agent])
        counted = {r["id"] for r in kept}
        kept += [r for r in cohort["pull_requests"] if r["agent"] == "human" and r.get("control_for") in counted]
        for r in kept:
            m = merges.get(r["id"])
            out.append({**r, "day": day, "merge": m, "revert": reverts.get(r["id"]), "fix": fixes.get(r["id"])})
    return out


def summarize(all_rows):
    agents = {}
    for agent in AGENTS + ["all agents"]:
        rs = [r for r in all_rows if r["agent"] != "human"] if agent == "all agents" else [r for r in all_rows if r["agent"] == agent]
        scored = [r for r in rs if r["merge"] and r["merge"].get("confirmed") and r["merge"]["outcome"] != "gone"]
        merged = [r for r in scored if r["merge"]["outcome"] == "merged"]
        known_self = [r for r in merged if r["merge"].get("self_merged") is not None]
        starred = [r for r in scored if (r["merge"].get("repo_stars") or 0) >= 10]
        rev = [r for r in merged if r["revert"]]
        fx = [r for r in merged if r.get("fix") and r["fix"].get("fixed") is not None]
        sizes = [(r["merge"].get("additions") or 0) + (r["merge"].get("deletions") or 0) for r in scored]
        agents[agent] = {
            "sampled": len(rs),
            "scored": len(scored),
            "merged_14d": wilson(len(merged), len(scored)),
            "closed_unmerged_14d": wilson(sum(r["merge"]["outcome"] == "closed" for r in scored), len(scored)),
            "merged_reviewed_by_other": wilson(sum(r["merge"]["reviewed_by_other"] for r in merged), len(merged)),
            "merged_by_own_author": wilson(sum(r["merge"]["self_merged"] for r in known_self), len(known_self)),
            "merged_14d_in_repos_10_stars": wilson(sum(r["merge"]["outcome"] == "merged" for r in starred), len(starred)),
            "merged_reviewed_by_other_repos_10_stars": wilson(
                sum(r["merge"]["reviewed_by_other"] for r in merged if (r["merge"].get("repo_stars") or 0) >= 10),
                sum(1 for r in merged if (r["merge"].get("repo_stars") or 0) >= 10)),
            "reverted_30d": wilson(sum(r["revert"]["reverted"] for r in rev), len(rev)),
            "fixed_30d": wilson(sum(r["fix"]["fixed"] for r in fx), len(fx)),
            "revised_30d": wilson(sum(r["fix"]["revised"] for r in fx), len(fx)),
            "median_lines_changed": median(sizes) if sizes else None,
        }
    return agents


def forecast_scores(ledger):
    """Brier score of the sealed forecasts once their 14-day results are complete, against always saying 50%."""
    pairs = []
    for day in ledger.days():
        fc = ledger.load(day, "forecasts.json")
        merges = ledger.load(day, "merge-14d.json")
        if not fc or not merges or not merges.get("complete"):
            continue
        for rid, p in fc["forecasts"].items():
            m = merges["results"].get(rid)
            if m and m.get("confirmed") and m["outcome"] != "gone":
                pairs.append((p, 1.0 if m["outcome"] == "merged" else 0.0))
    if not pairs:
        return None
    from .board import auc
    a = auc([(p, y == 1.0) for p, y in pairs])
    return {"questions": len(pairs), "brier": round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4),
            "brier_always_50": 0.25, "auc": None if a is None else round(a, 4)}


def matched(all_rows):
    """Agent pull requests against their paired human pull requests from the same repository (Ledger 0.4).
    Only pairs where both sides are scored count, so each difference compares like with like."""
    def ok(r):
        return r and r["merge"] and r["merge"].get("confirmed") and r["merge"]["outcome"] != "gone"
    by_id = {r["id"]: r for r in all_rows}
    pairs = [(by_id[c["control_for"]], c) for c in all_rows
             if c["agent"] == "human" and c.get("control_for") in by_id and ok(c) and ok(by_id[c["control_for"]])]
    if not pairs:
        return None
    def share(side, test, keep=lambda a, h: True):
        sel = [(a, h) for a, h in pairs if keep(a, h)]
        return wilson(sum(test(p[side]) for p in sel), len(sel))
    merged = lambda r: r["merge"]["outcome"] == "merged"
    both_merged = lambda a, h: merged(a) and merged(h)
    return {
        "pairs": len(pairs),
        "same_day_pairs": sum(h.get("control_window") == "same-day" for _, h in pairs),
        "same_author_pairs": sum(bool(h.get("same_author")) for _, h in pairs),
        "merged_14d": {"agent": share(0, merged), "human": share(1, merged)},
        "reviewed_by_other_when_both_merged": {"agent": share(0, lambda r: r["merge"]["reviewed_by_other"], both_merged),
                                               "human": share(1, lambda r: r["merge"]["reviewed_by_other"], both_merged)},
    }


def build(root):
    data = {"forecasts": forecast_scores(Ledger(root))}
    for kind in ("cohorts", "retro"):
        led = Ledger(root, kind)
        rs = rows(led)
        data[kind] = {"days": led.days(), "pull_requests": len(rs), "agents": summarize(rs), "matched": matched(rs)}
    return data


def _cell(v):
    if v is None:
        return "–"
    if isinstance(v, dict):
        return f"{v['pct']}%<small> ({v['lo']}–{v['hi']}, n={v['n']})</small>"
    return html.escape(str(v))


def _matched_line(m):
    if not m:
        return ("From the sample of 24 December 2026 (method 0.4), each sealed agent pull request is paired, where one exists, "
                "with a human pull request from the same repository, opened the same day where possible. Many have none, "
                "because most agent pull requests are in personal repositories where every pull request carries an agent's "
                "signature; in the first sample 97 of 210 got a pair. The first paired results come due 14 days later.")
    a, h = m["merged_14d"]["agent"], m["merged_14d"]["human"]
    return (f"Paired with human pull requests from the same repositories ({m['pairs']} pairs, {m['same_author_pairs']} by the same author; "
            f"only repositories where people also work without an agent): "
            f"agent pull requests merged within 14 days {_cell(a)}, their human pairs {_cell(h)}.")


def _forecast_line(f):
    if not f:
        return "Each sealed sample also carries a forecast of whether each still-open pull request will merge within 14 days; scores appear when the first results come in."
    auc = "" if f.get("auc") is None else f" AUC {f['auc']} (0.5 is guessing, higher is better)."
    return (f"Sealed merge forecasts so far: Brier {f['brier']} on {f['questions']} pull requests "
            f"(saying 50% every time scores 0.25; lower is better).{auc}")


COLUMNS = [
    ("scored", "Scored"),
    ("merged_14d", "Merged in 14 days"),
    ("merged_14d_in_repos_10_stars", "Merged, repos with 10+ stars"),
    ("merged_reviewed_by_other", "Merged with a review by someone else"),
    ("merged_reviewed_by_other_repos_10_stars", "Same, repos with 10+ stars"),
    ("merged_by_own_author", "Merged by its own author"),
    ("reverted_30d", "Reverted within 30 days"),
    ("fixed_30d", "Fixed within 30 days"),
    ("median_lines_changed", "Median lines changed"),
]


def table(section):
    head = "".join(f"<th>{html.escape(t)}</th>" for _, t in COLUMNS)
    body = ""
    for agent, s in section["agents"].items():
        body += f"<tr><td>{html.escape(agent)}</td>" + "".join(f"<td>{_cell(s[k])}</td>" for k, _ in COLUMNS) + "</tr>"
    return f"<table><tr><th>Agent</th>{head}</tr>{body}</table>"


def write(root, docs, generated):
    data = build(root)
    data["generated"] = generated
    (docs / "ledger.json").write_text(json.dumps(data, indent=1) + "\n")
    live, retro = data["cohorts"], data["retro"]
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OrgCast Ledger: what happens to AI-agent pull requests</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse;width:100%;margin:1rem 0}}td,th{{border-bottom:1px solid #ddd;padding:.4rem;text-align:left;vertical-align:top}}
small{{color:#777}}code{{background:#f4f4f4;padding:0 .2rem}}</style></head><body>
<h1>OrgCast Ledger</h1>
<p>What happens to pull requests written by coding agents on public GitHub. Every day a sample of the previous day's
agent pull requests is sealed, with the scoring method's hash, before anyone knows their fate, and timestamped on Bitcoin.
They are scored 14 days later (merged, reviewed, merged by their own author) and checked for reverts 30 days after merging.
Figures are per agent only. Ranges are 95% intervals. Method: <a href="https://github.com/Priyanshi507/orgcast-arena/blob/main/ledger/METHOD.md">METHOD.md</a>.
Data: <a href="https://huggingface.co/datasets/ZenithByte/orgcast-ledger">Hugging Face</a> and the <a href="https://github.com/Priyanshi507/orgcast-arena/tree/main/ledger">repository</a>.
Check your own repository with the <a href="card.html">report card</a>, or add the free
<a href="https://github.com/Priyanshi507/orgcast-report">OrgCast report action</a> to get it every week inside GitHub.</p>
<h2>Sealed in advance</h2>
<p>{len(live['days'])} daily samples, {live['pull_requests']} pull requests. First 14-day results come due 14 days after the first sample.</p>
{table(live)}
<p>{_matched_line(live.get("matched"))}</p>
<p>{_forecast_line(data["forecasts"])}</p>
<h2>Retrospective</h2>
<p>Same method run on earlier days, after the fact. Not sealed in advance, so treat as a first look. {len(retro['days'])} days, {retro['pull_requests']} pull requests.</p>
{table(retro)}
<p><small>Updated {html.escape(generated)}. A signature only shows when the agent left one; unsigned agent work is not counted.
A merge rate is not a quality score on its own: an author merging their own agent's work is common, so that share is shown beside it.</small></p>
</body></html>
"""
    (docs / "ledger.html").write_text(page)
