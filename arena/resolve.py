from .github import GitHubError, fetch_pr
from .model import iso, parse_ts


def resolve_due(rounds, now, fetch=fetch_pr, log=print):
    done = []
    for day in rounds.days():
        if rounds.resolutions(day) is not None:
            continue
        round_ = rounds.questions(day)
        resolve_at = parse_ts(round_["resolve_at"])
        if resolve_at > now:
            continue
        out = {}
        for q in round_["questions"]:
            try:
                pr = fetch(q["repo"], q["number"])
            except GitHubError as e:
                # A deleted or hidden PR has no answer; it is left out of every entrant's score.
                out[q["id"]] = {"outcome": None, "note": str(e)[:200]}
                continue
            out[q["id"]] = {"outcome": pr.merged_by(resolve_at), "merged_at": iso(pr.merged_at),
                            "closed_at": iso(pr.closed_at)}
        rounds.write_resolutions(day, out)
        log(f"round {day}: resolved {sum(v['outcome'] is not None for v in out.values())} of {len(out)}")
        done.append(day)
    return done
