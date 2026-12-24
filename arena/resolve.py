from .github import GitHubError, fetch_pr_detail, landed_outside_github
from .model import iso, parse_ts


def _void(rounds):
    import json
    path = rounds.root / "void.json"
    return {q for ids in json.loads(path.read_text())["rounds"].values() for q in ids} if path.exists() else set()


def resolve_due(rounds, now, fetch=fetch_pr_detail, log=print):
    done = []
    void = _void(rounds)
    for day in rounds.days():
        if rounds.resolutions(day) is not None:
            continue
        round_ = rounds.questions(day)
        resolve_at = parse_ts(round_["resolve_at"])
        if resolve_at > now:
            continue
        out = {}
        for q in round_["questions"]:
            if q["id"] in void:
                out[q["id"]] = {"outcome": None, "note": "not a pull request (rounds/void.json)"}
                continue
            try:
                pr, detail = fetch(q["repo"], q["number"])
            except GitHubError as e:
                # A deleted or hidden PR has no answer; it is left out of every entrant's score.
                out[q["id"]] = {"outcome": None, "note": str(e)[:200]}
                continue
            out[q["id"]] = {"outcome": pr.merged_by(resolve_at), "merged_at": iso(pr.merged_at),
                            "closed_at": iso(pr.closed_at)}
            # Scored as the sealed rule says (not merged on GitHub); flagged so the score page can show the effect.
            if pr.merged_at is None and pr.closed_at and pr.closed_at <= resolve_at and landed_outside_github(detail.get("body")):
                out[q["id"]]["landed_outside_github"] = True
        rounds.write_resolutions(day, out)
        log(f"round {day}: resolved {sum(v['outcome'] is not None for v in out.values())} of {len(out)}")
        done.append(day)
    return done
