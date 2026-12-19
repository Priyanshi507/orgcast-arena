"""Whether a pull request shows AI help, read from what it said when the question was asked.

Many projects now ask contributors to disclose AI use in the description (Kubernetes, Airflow, LLVM and
others), and coding agents sign their own work with a branch name or a closing line. The label is one of:

  agent           a coding agent's own signature (branch prefix or the line or link the tool adds)
  ai-disclosed    the author says AI helped
  no-ai-disclosed the author says no AI was used
  unstated        nothing either way

Template instructions inside HTML comments are dropped first, so an unfilled template never counts.
"""

import re

from .context import agent_signal

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TOOLS = r"(claude|codex|copilot|cursor|chatgpt|gemini|gpt|llm|an? (ai|llm|assistant))"
_YES = [
    re.compile(r"assisted-by:\s*(?![\[<(]|none\b|n/?a\b|no\b)\w"),
    re.compile(r"generated-by:\s*(?![\[<(]|none\b|n/?a\b|no\b)\w"),
    re.compile(r"ai[- ](usage )?disclosure:?[\s#*|:]*yes\b"),
    re.compile(r"(generative ai|ai tool|ai[- ]assist|\bllm|ai usage|co-author this)[\s\S]{0,200}?\[x\]\s*yes\b"),
    re.compile(r"ai disclosure:\s*(model|i used|used)\b"),
    re.compile(r"\b(written|generated|created|drafted|made) (with|using|by) (the help of )?" + _TOOLS),
    re.compile(r"\bi used " + _TOOLS),
]
_NO = [
    re.compile(r"ai[- ](usage )?disclosure:?[\s#*|:]*no\b"),
    re.compile(r"(generative ai|ai tool|ai[- ]assist|\bllm|ai usage|co-author this)[\s\S]{0,200}?\[x\]\s*no\b"),
]

LABELS = ("agent", "ai-disclosed", "no-ai-disclosed", "unstated")


def classify(body, head_ref=None):
    if agent_signal(head_ref, body):
        return "agent"
    text = _COMMENT.sub(" ", body or "").lower()
    if any(p.search(text) for p in _YES):
        return "ai-disclosed"
    if any(p.search(text) for p in _NO):
        return "no-ai-disclosed"
    return "unstated"


def group(label):
    """Two sides for the leaderboard: AI help shown, or no sign of it."""
    return "AI help shown" if label in ("agent", "ai-disclosed") else "No sign of AI help"
