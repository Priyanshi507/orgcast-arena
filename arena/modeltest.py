"""Score chat models on the software-futures test split, resumably, within a daily request budget.

The prompt, the answer parser and the reward are the environment's own, so these scores are what
`vf-run software-futures` would give. Results are appended per model so a run cut short by a rate
limit or the job's time limit picks up where it stopped.
"""

import hashlib
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .board import brier, paired_gain

PROVIDERS = {
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY"),
}
START = "<!-- model-test:start -->"
END = "<!-- model-test:end -->"


class DailyCapReached(Exception):
    pass


class RateLimited(Exception):
    pass


class Refused(Exception):
    """The provider refused the key or the client; every later call would fail the same way."""


def provider(model):
    """`groq:openai/gpt-oss-120b` runs on Groq, `gemini:gemini-3.1-flash-lite` on Google; no prefix runs on OpenRouter."""
    name, _, rest = model.partition(":")
    if name in PROVIDERS and rest:
        return name, rest
    return "openrouter", model


def keys_from(environ, log=print):
    """A key saved with extra text around it (say, a copied example command) is refused with a clear message."""
    keys = {}
    for name, (_, var) in PROVIDERS.items():
        value = environ.get(var, "").strip()
        if value and len(value.split()) > 1:
            log(f"{var} holds more than one word; save only the key itself (a Groq key starts with gsk_). Skipping {name}.")
            value = ""
        keys[name] = value
    return keys


def slug(model):
    return re.sub(r"[^a-z0-9.-]+", "-", model.lower()).strip("-")


def sample(rows, n):
    """The same n questions for every model and every run: the first n by a hash of the question id."""
    return sorted(rows, key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())[:n]


def load_results(path):
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["id"]] = r
    return out


def chat_post(model, system, prompt, keys, timeout=300):
    """One chat completion on any OpenAI-compatible provider in PROVIDERS."""
    name, model_id = provider(model)
    url = PROVIDERS[name][0]
    body = json.dumps({
        "model": model_id,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": f"Bearer {keys[name]}",
        "Content-Type": "application/json",
        # Groq's firewall turns away Python's default user agent with "error code: 1010".
        "User-Agent": "orgcast-arena-model-test/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")[:500]
        if e.code == 429:
            low = text.replace("_", "-").lower()
            # Gemini names its daily quota "...PerDayPerProjectPerModel-FreeTier".
            if "per-day" in low or "per day" in low or "perday" in low:
                raise DailyCapReached(text) from e
            raise RateLimited(text) from e
        if e.code in (401, 403):
            raise Refused(f"HTTP {e.code}: {text}") from e
        raise RuntimeError(f"HTTP {e.code}: {text}") from e
    if "error" in data:
        raise RuntimeError(str(data["error"])[:300])
    choice = data["choices"][0]
    return choice["message"].get("content") or "", choice.get("finish_reason")


class Limiter:
    """At most `per_minute` request starts in any 60 seconds, across threads."""

    def __init__(self, per_minute, clock=time.monotonic, sleep=time.sleep):
        self.gap, self.clock, self.sleep = 60.0 / per_minute, clock, sleep
        self.lock, self.next_at = threading.Lock(), 0.0

    def wait(self):
        with self.lock:
            now = self.clock()
            start = max(now, self.next_at)
            self.next_at = start + self.gap
        if start > now:
            self.sleep(start - now)


def run(rows, models, keys, out_dir, build_prompt, system, parse, budget, minutes,
        post=chat_post, workers=3, per_minute=15, log=print, clock=time.monotonic, sleep=time.sleep):
    """Ask each model every sampled question it has not answered yet, until the budget, the time or that model's daily cap runs out."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for m in [m for m in models if not keys.get(provider(m)[0])]:
        log(f"{m}: no {PROVIDERS[provider(m)[0]][1]} saved, skipping this model")
    models = [m for m in models if keys.get(provider(m)[0])]
    done = {m: load_results(out_dir / f"{slug(m)}.jsonl") for m in models}
    jobs = [(m, r) for r in rows for m in models if r["id"] not in done[m]]
    log(f"{len(jobs)} answers still missing; budget {budget} requests")
    jobs = jobs[:budget]
    deadline = clock() + minutes * 60
    capped = set()
    write_lock = threading.Lock()
    limiter = Limiter(per_minute)
    counts = {"saved": 0, "failed": 0}

    def one(job):
        model, row = job
        for attempt in range(3):
            if model in capped or clock() > deadline:
                return
            limiter.wait()
            try:
                reply, finish = post(model, system, build_prompt(row), keys)
                break
            except RateLimited:
                sleep(30 * (attempt + 1))
            except DailyCapReached as e:
                if model not in capped:
                    log(f"{model}: daily cap reached, done for today: {str(e)[:160]}")
                capped.add(model)
                return
            except Refused as e:
                if model not in capped:
                    log(f"{model}: refused, stopping this model for the run: {str(e)[:200]}")
                capped.add(model)
                return
            except Exception as e:  # a provider hiccup: leave the question for the next run
                with write_lock:
                    counts["failed"] += 1
                log(f"{model}: {row['id']} failed: {str(e)[:160]}")
                return
        else:
            with write_lock:
                counts["failed"] += 1
            return
        rec = {
            "id": row["id"], "p": parse(reply), "outcome": row["outcome"], "anchor": row["anchor"],
            "repo_rate": row["repo_rate"], "finish": finish, "reply": reply,
        }
        with write_lock:
            with (out_dir / f"{slug(model)}.jsonl").open("a") as f:
                f.write(json.dumps(rec) + "\n")
            counts["saved"] += 1

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, jobs))
    log(f"saved {counts['saved']}, failed {counts['failed']}")
    return counts


def summarize(models, out_dir, n_sample):
    """One row per model, scored as the environment scores it: no parsable probability counts as Brier 1."""
    table = []
    for m in models:
        res = list(load_results(out_dir / f"{slug(m)}.jsonl").values())
        if not res:
            continue
        answered = [r for r in res if r["p"] is not None]
        rows = [{"id": r["id"], "entrant": "model", "p": r["p"], "o": r["outcome"]} for r in answered]
        rows += [{"id": r["id"], "entrant": "author-history", "p": r["anchor"], "o": r["outcome"]} for r in answered]
        table.append({
            "model": m,
            "asked": len(res),
            "of": n_sample,
            "no_probability": len(res) - len(answered),
            "brier_env": sum(brier(r["p"], r["outcome"]) if r["p"] is not None else 1.0 for r in res) / len(res),
            "brier_answered": sum(brier(r["p"], r["outcome"]) for r in answered) / len(answered) if answered else None,
            "anchor_answered": sum(brier(r["anchor"], r["outcome"]) for r in answered) / len(answered) if answered else None,
            "repo_rate_answered": sum(brier(r["repo_rate"], r["outcome"]) for r in answered) / len(answered) if answered else None,
            "gain": paired_gain(rows, "model"),
        })
    return table


def _f(x):
    return "n/a" if x is None else f"{x:.3f}"


def render(table, n_sample, today):
    lines = [
        f"Free-tier models on a fixed sample of {n_sample} test-split questions, with the default prompt (anchor shown). "
        f"Updated {today}.",
        "",
        "| Model | Asked | No probability | Brier, environment scoring | Brier on answered | Anchor on the same questions | Gain over anchor (95% interval) |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in table:
        g = t["gain"]
        gain = f"{g['gain']:+.3f} ({g['lo']:+.3f} to {g['hi']:+.3f})" if g else "n/a"
        lines.append(
            f"| `{t['model']}` | {t['asked']} of {t['of']} | {t['no_probability']} | {_f(t['brier_env'])} | "
            f"{_f(t['brier_answered'])} | {_f(t['anchor_answered'])} | {gain} |"
        )
    lines += [
        "",
        "Lower Brier is better. The environment scores a reply with no parsable probability as Brier 1. "
        "A positive gain means the model beat the author-history anchor it was shown; its interval resamples whole projects. "
        "Every reply is kept in [`model-test/`](https://github.com/Priyanshi507/orgcast-arena/tree/main/model-test).",
    ]
    return "\n".join(lines)


def write_section(readme, body):
    text = readme.read_text()
    block = f"{START}\n{body}\n{END}"
    if START in text and END in text:
        text = text[: text.index(START)] + block + text[text.index(END) + len(END):]
    else:
        text = text.rstrip() + "\n\n## Model results\n\n" + block + "\n"
    readme.write_text(text)


def main(models, n, budget, minutes, keys, root, today):
    from software_futures.taskset import SPLIT_AT, SYSTEM, build_prompt, load_rows, parse_probability

    rows = sample([r for r in load_rows() if r["asked_at"] >= SPLIT_AT], n)
    env_dir = root / "environments" / "software_futures"
    out_dir = root / "model-test"
    ready = [m for m in models if keys.get(provider(m)[0])]
    for m in models:
        if m not in ready:
            print(f"{m}: no {PROVIDERS[provider(m)[0]][1]} set, skipped; its table row is rebuilt from saved replies", file=sys.stderr)
    saved = 0
    if ready:
        saved = run(rows, ready, keys, out_dir, lambda r: build_prompt(r, True), SYSTEM, parse_probability, budget, minutes)["saved"]
    table = summarize(models, out_dir, len(rows))
    readme = env_dir / "README.md"
    # Rewrite only when there is news, so idle runs don't commit a new date.
    if table and (saved or "No model has been scored yet" in readme.read_text()):
        write_section(readme, render(table, len(rows), today))
    for t in table:
        print(f"{t['model']}: {t['asked']}/{t['of']} asked, Brier {_f(t['brier_env'])}, anchor {_f(t['anchor_answered'])}")
