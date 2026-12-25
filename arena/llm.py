"""An AI entrant: an LLM reads each question with the baseline's anchor and returns probabilities, one call per project."""

import json
import os
import re
import time
import urllib.error
import urllib.request

API = "https://openrouter.ai/api/v1/chat/completions"

PROMPT = """You forecast whether pull requests in {repo} will be merged by {resolve_at}.
Each PR was opened in the last 24 hours and is still open. For each one you get its title, its author,
the author's record in this project over the last weeks (merged in time / settled), and an anchor:
a statistical base rate built from that record. Start from the anchor and move it only for reasons you can
name from the title or author (for example: work in progress, a test or placeholder PR, a cherry-pick to a
release branch, a large feature from a first-time contributor, a trivial docs or typo fix by a regular).

Reply with JSON only, mapping each PR number to a probability between 0.02 and 0.98:
{{"12345": 0.71, "12346": 0.18}}

PRs:
{items}
"""


def _post(model, prompt, key, timeout=180):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
    }).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"].get("content") or ""


def parse_reply(text, numbers):
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {}
    try:
        raw = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    out = {}
    for k, v in raw.items():
        try:
            n, p = int(str(k).lstrip("#")), float(v)
        except (TypeError, ValueError):
            continue
        if n in numbers:
            out[n] = min(0.98, max(0.02, p))
    return out


def entrant_name(model):
    from .modeltest import provider
    return "llm-" + re.sub(r"[^a-z0-9.-]+", "-", provider(model)[1].split("/")[-1].lower()).strip("-")


RETRIES = 3
RATE_WAIT = 30
FREE_MODELS = "groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b,groq:qwen/qwen3.8-27b,gemini:gemini-3.1-flash-lite"


def _post_any(model, prompt, keys):
    from .modeltest import chat_post
    return chat_post(model, "You are a careful forecaster. Reply with JSON only.", prompt, keys, timeout=180)[0]


def forecast(round_, anchors, record, model, key, post=None, max_calls=25, log=print):
    """anchors: {qid: p}; record: {qid: (merged, settled)}. Returns {qid: p} for the projects that answered."""
    by_repo = {}
    for q in round_["questions"]:
        by_repo.setdefault(q["repo"], []).append(q)
    out, calls = {}, 0
    for repo, qs in by_repo.items():
        if calls >= max_calls:
            log(f"{model}: call limit reached, {repo} and later projects skipped")
            break
        items = "\n".join(
            f"- #{q['number']} \"{q['title']}\" by {q['author']}; record {record[q['id']][0]}/{record[q['id']][1]}; "
            f"anchor {anchors[q['id']]:.2f}"
            for q in qs
        )
        prompt = PROMPT.format(repo=repo, resolve_at=round_["resolve_at"], items=items)
        calls += 1
        reply = None
        for attempt in range(RETRIES + 1):
            try:
                reply = post(model, prompt, key) if post else (_post_any(model, prompt, key) if isinstance(key, dict) else _post(model, prompt, key))
                break
            except Exception as e:  # one project's failure must not cost the round
                name = type(e).__name__
                if name == "DailyCapReached":
                    log(f"{model}: daily limit reached at {repo}; later projects skipped")
                    return out
                if name == "RateLimited" and attempt < RETRIES:
                    # Free tiers limit tokens per minute; waiting out the minute lets the project through.
                    time.sleep(RATE_WAIT * (attempt + 1))
                    continue
                log(f"{model}: {repo} failed: {str(e)[:300]}")
                time.sleep(5)
                break
        if reply is None:
            continue
        got = parse_reply(reply, {q["number"] for q in qs})
        for q in qs:
            if q["number"] in got:
                out[q["id"]] = round(got[q["number"]], 4)
        time.sleep(4)  # free models allow 20 requests a minute
    return out


def configured():
    """Keys for every provider, and the models to run: ARENA_MODELS, or the free-tier models whose key is saved."""
    from .modeltest import keys_from, provider
    keys = keys_from(os.environ, log=lambda m: None)
    # An unset repository variable reaches the workflow as an empty string, not as a missing one.
    wanted = os.environ.get("ARENA_MODELS", "").strip() or FREE_MODELS
    models = [m.strip() for m in wanted.split(",") if m.strip() and keys.get(provider(m.strip())[0])]
    max_calls = int(os.environ.get("ARENA_MAX_CALLS") or "25")
    return keys, models, max_calls
