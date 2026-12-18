"""Settings, all from environment variables (see .env.example)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


RULEPACK_DIR = Path(env("OUVRAGE_RULEPACK_DIR", ROOT / "rulepack"))
COMPANIES_DIR = Path(env("OUVRAGE_COMPANIES_DIR", ROOT / "companies"))
LIBRARY_DIR = Path(env("OUVRAGE_LIBRARY_DIR", ROOT / "library"))
DATA_DIR = Path(env("OUVRAGE_DATA_DIR", ROOT / "data"))

# LLM provider: anthropic | openai_compat | offline (auto = anthropic if key, else openai_compat if key, else offline)
LLM_PROVIDER = env("LLM_PROVIDER", "auto")
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
ANTHROPIC_EXTRACT_MODEL = env("ANTHROPIC_EXTRACT_MODEL", "claude-haiku-5-5")   # light model (extraction, facts, mapping)
ANTHROPIC_JUDGE_MODEL = env("ANTHROPIC_JUDGE_MODEL", "claude-opus-5-5")        # stronger model (judgement, Q&A)
ANTHROPIC_JUDGE_EFFORT = env("ANTHROPIC_JUDGE_EFFORT", "medium")
ANTHROPIC_FALLBACKS = env("ANTHROPIC_FALLBACKS", "1") == "1"                    # server-side refusal fallback on the judge model

OPENAI_COMPAT_BASE_URL = env("OPENAI_COMPAT_BASE_URL", "https://api.deepseek.com")
OPENAI_COMPAT_API_KEY = env("OPENAI_COMPAT_API_KEY")
OPENAI_COMPAT_EXTRACT_MODEL = env("OPENAI_COMPAT_EXTRACT_MODEL", "deepseek-chat")
OPENAI_COMPAT_JUDGE_MODEL = env("OPENAI_COMPAT_JUDGE_MODEL", "deepseek-chat")
OPENAI_COMPAT_JSON_MODE = env("OPENAI_COMPAT_JSON_MODE", "1") == "1"            # send response_format={"type":"json_object"}

# Embeddings: voyage | openai_compat | local (auto = voyage if key, else local hashing)
EMBEDDINGS_PROVIDER = env("EMBEDDINGS_PROVIDER", "auto")
VOYAGE_API_KEY = env("VOYAGE_API_KEY")
VOYAGE_MODEL = env("VOYAGE_MODEL", "voyage-3.5")
EMBEDDINGS_BASE_URL = env("EMBEDDINGS_BASE_URL")
EMBEDDINGS_API_KEY = env("EMBEDDINGS_API_KEY")
EMBEDDINGS_MODEL = env("EMBEDDINGS_MODEL", "text-embedding-3-small")

# Thresholds (decree 15-247 art. 13, to reconfirm – keep configurable)
THRESHOLD_FOURNITURES = float(env("OUVRAGE_THRESHOLD_FOURNITURES", 12_000_000))
THRESHOLD_SERVICES = float(env("OUVRAGE_THRESHOLD_SERVICES", 6_000_000))

MAX_PARALLEL_LLM = int(env("OUVRAGE_MAX_PARALLEL_LLM", 6))
