REPOS = [
    "kubernetes/kubernetes",
    "vllm-project/vllm",
    "huggingface/transformers",
    "microsoft/vscode",
    "rust-lang/rust",
    "nodejs/node",
    "home-assistant/core",
    "llvm/llvm-project",
    "langchain-ai/langchain",
    "ollama/ollama",
    "grafana/grafana",
    "apache/airflow",
    "elastic/kibana",
    "ray-project/ray",
    "sgl-project/sglang",
    "astral-sh/ruff",
    "microsoft/TypeScript",
    "ggml-org/llama.cpp",
    "meshery/meshery",
    "Project-HAMi/HAMi",
]

HORIZON_DAYS = 14
QUESTIONS_PER_REPO = 8
# History questions are asked at this age, the middle of the 0-24 h age range of live questions.
HISTORY_AGE_HOURS = 12
LOOKBACK_DAYS = 45
STORE_DAYS = 80

REPO_URL = "https://github.com/Priyanshi507/orgcast-arena"


def opted_out():
    """GitHub accounts that asked to be left out of new questions, samples and datasets (one per line in optout.txt)."""
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "optout.txt"
    if not path.exists():
        return set()
    return {line.strip().lower() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")}
