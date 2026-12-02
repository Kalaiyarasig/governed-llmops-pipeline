"""Release configuration.

Everything that changes AI behaviour (prompt version, model, temperature,
retrieval settings) lives in config/release.json, so it goes through the
same pull request, eval gate and approval as code.
"""

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(os.environ.get("APP_ROOT", Path(__file__).resolve().parent.parent))


@dataclass(frozen=True)
class ReleaseConfig:
    prompt: str
    model_id: str
    temperature: float
    max_tokens: int
    top_k_chunks: int
    min_retrieval_score: float
    price_per_1k_input_tokens_usd: float
    price_per_1k_output_tokens_usd: float
    git_sha: str
    environment: str
    llm_provider: str
    guardrail_id: str
    guardrail_version: str


@lru_cache(maxsize=1)
def load_config() -> ReleaseConfig:
    release = json.loads((ROOT / "config" / "release.json").read_text())
    build_info_path = ROOT / "config" / "build_info.json"
    build_info = json.loads(build_info_path.read_text()) if build_info_path.exists() else {}
    return ReleaseConfig(
        prompt=release["prompt"],
        model_id=os.environ.get("MODEL_ID_OVERRIDE") or release["model_id"],
        temperature=float(release["temperature"]),
        max_tokens=int(release["max_tokens"]),
        top_k_chunks=int(release["top_k_chunks"]),
        min_retrieval_score=float(release["min_retrieval_score"]),
        price_per_1k_input_tokens_usd=float(release["price_per_1k_input_tokens_usd"]),
        price_per_1k_output_tokens_usd=float(release["price_per_1k_output_tokens_usd"]),
        git_sha=build_info.get("git_sha", "local"),
        environment=os.environ.get("ENVIRONMENT", "local"),
        llm_provider=os.environ.get("LLM_PROVIDER", "bedrock"),
        guardrail_id=os.environ.get("BEDROCK_GUARDRAIL_ID", ""),
        guardrail_version=os.environ.get("BEDROCK_GUARDRAIL_VERSION", "DRAFT"),
    )
