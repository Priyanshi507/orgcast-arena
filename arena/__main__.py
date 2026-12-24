import argparse
import sys
from pathlib import Path

from . import config, llm
from .baselines import author_record, context
from .board import write_site
from .model import iso, parse_ts, utcnow
from .resolve import resolve_due
from .rounds import Rounds, baseline_forecasts, make_questions
from .store import Store
from .sync import sync_repo

ROOT = Path(__file__).resolve().parent.parent


def open_round(store, rounds, asked_at, skip_repos=(), saved_context=None):
    round_ = make_questions(store, asked_at, since=rounds.last_asked_at())
    round_["questions"] = [q for q in round_["questions"] if q["repo"] not in skip_repos]
    day = rounds.write_questions(round_)
    if saved_context is not None:
        from .context import seal_round_context
        seal_round_context(rounds.dir(day), round_["questions"], saved_context)
    for name, fc in baseline_forecasts(store, round_).items():
        rounds.write_forecasts(day, name, fc)
    try:
        key, models, max_calls = llm.configured()
        if models:
            from datetime import timedelta
            floor = asked_at - timedelta(days=config.STORE_DAYS)
            ctx = {r: context(store.load(r, floor, asked_at), asked_at) for r in config.REPOS}
            anchors = rounds.forecasts(day)["author-history"]
            record = {q["id"]: author_record(q, ctx[q["repo"]]) for q in round_["questions"]}
            for model in models:
                fc = llm.forecast(round_, anchors, record, model, key, max_calls=max_calls)
                if fc:
                    rounds.write_forecasts(day, llm.entrant_name(model), fc)
                print(f"round {day}: {llm.entrant_name(model)} forecast {len(fc)} questions")
    except Exception as e:  # model entrants are extra; the round must still be sealed
        print(f"model entrants failed: {str(e)[:200]}", file=sys.stderr)
    rounds.write_checksums(day)
    print(f"round {day}: {len(round_['questions'])} questions")
    return day


def main(argv=None):
    ap = argparse.ArgumentParser(prog="arena")
    ap.add_argument("command", choices=["daily", "open", "resolve", "site", "backtest", "export", "modeltest", "ledger"])
    ap.add_argument("--asked-at", help="ISO time for `open`; defaults to now")
    ap.add_argument("--from", dest="first", help="first ask time for `backtest` (ISO)")
    ap.add_argument("--days", type=int, default=30, help="rounds to replay in `backtest`")
    ap.add_argument("--to", dest="last", help="last ask time for `export` (ISO)")
    ap.add_argument("--out", help="output file for `export` (.jsonl.gz)")
    ap.add_argument("--models", default="", help="comma-separated model ids for `modeltest`; prefix `groq:` for Groq, `gemini:` for Google, none for OpenRouter")
    ap.add_argument("--n", type=int, default=300, help="test-split questions for `modeltest`")
    ap.add_argument("--budget", type=int, default=250, help="most requests one `modeltest` run may send")
    ap.add_argument("--minutes", type=int, default=270, help="stop starting new requests after this long")
    ap.add_argument("--retro-days", type=int, default=0, help="for `ledger`: also sample this many past days, unsealed")
    ap.add_argument("--retro-end", help="for `ledger`: last retrospective day (YYYY-MM-DD)")
    ap.add_argument("--limit", type=int, default=220, help="for `ledger`: most pull requests scored in one run")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args(argv)
    root = Path(args.root)
    store, rounds = Store(root / "data" / "prs"), Rounds(root / "rounds")
    now = utcnow().replace(second=0, microsecond=0)

    if args.command == "daily":
        failed = []
        for repo in config.REPOS:
            try:
                sync_repo(store, repo, now)
            except Exception as e:  # one project's outage must not stop the round
                print(f"{repo}: sync failed: {str(e)[:200]}", file=sys.stderr)
                failed.append(repo)
        if len(failed) == len(config.REPOS):
            sys.exit("every project failed to sync; no round opened")
        resolve_due(rounds, now)
        try:
            from .entries import fetch_issues, seal_entries
            seal_entries(rounds, now, fetch_issues())
        except Exception as e:  # outside entries must never cost a round
            print(f"entry sealing failed: {str(e)[:200]}", file=sys.stderr)
        saved = None
        try:
            from . import context
            context.capture(store, now, root / "data" / "context")
            saved = context.load(root / "data" / "context")
        except Exception as e:  # richer context is extra; it must never cost a round
            print(f"context capture failed: {str(e)[:200]}", file=sys.stderr)
        if not (rounds.dir(now.date().isoformat()) / "questions.json").exists():
            open_round(store, rounds, now, skip_repos=failed, saved_context=saved)
    elif args.command == "open":
        open_round(store, rounds, parse_ts(args.asked_at) if args.asked_at else now)
    elif args.command == "resolve":
        resolve_due(rounds, now)
    elif args.command == "modeltest":
        import os
        from .modeltest import main as modeltest
        models = [m.strip() for m in args.models.split(",") if m.strip()]
        from .modeltest import keys_from
        modeltest(models, args.n, args.budget, args.minutes, keys_from(os.environ), root, now.date().isoformat())
        return
    elif args.command == "ledger":
        from datetime import timedelta
        from .ledger import Ledger, score_due
        from .ledger_board import write
        live = Ledger(root)
        yesterday = (now - timedelta(days=1)).date().isoformat()
        if live.seal(yesterday, now):
            print(f"ledger: sealed {yesterday}")
        retro = Ledger(root, "retro")
        if args.retro_days:
            from datetime import date
            last = date.fromisoformat(args.retro_end)
            for i in range(args.retro_days):
                day = (last - timedelta(days=i)).isoformat()
                if retro.seal(day, now):
                    print(f"ledger: retrospective sample {day}")
        limit = args.limit
        try:
            from .github import _gh
            core = _gh(["rate_limit"])["resources"]["core"]
            limit = min(limit, max(0, (core["remaining"] - 50) // 2))
            print(f"ledger: {core['remaining']} API requests left this hour, scoring at most {limit}")
        except Exception as e:  # the budget check is a courtesy; never let it stop the run
            print(f"ledger: rate check failed: {str(e)[:120]}")
        import time
        stop_at = time.monotonic() + 60 * args.minutes
        n = score_due(live, now, limit=limit, stop_at=stop_at)
        n += score_due(retro, now, limit=max(0, limit - n), stop_at=stop_at)
        print(f"ledger: scored {n}")
        write(root, root / "docs", iso(now))
        return
    elif args.command == "export":
        from .export import export
        print(f"{export(store, parse_ts(args.first), parse_ts(args.last), args.out)} questions written to {args.out}")
        return
    elif args.command == "backtest":
        from .backtest import backtest
        rows, table = backtest(store, parse_ts(args.first), args.days, now)
        for t in table:
            g = t["vs_reference"]
            gain = f"  gain {g['gain']:+.4f} ({g['lo']:+.4f} to {g['hi']:+.4f})" if g else ""
            print(f"{t['entrant']:<16} n={t['questions']:<6} Brier {t['brier']:.4f}  log loss {t['log_loss']:.4f}  AUC {t['auc'] if t['auc'] is None else round(t['auc'], 4)}{gain}")
        return
    write_site(rounds, root / "docs", iso(now))
    try:
        from . import benchmark
        benchmark.write(rounds, store, root, root / "docs", iso(now))
    except Exception as e:  # the monthly page is extra; it must never cost a round
        print(f"benchmark page failed: {str(e)[:200]}", file=sys.stderr)


if __name__ == "__main__":
    main()
