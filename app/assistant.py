"""The request pipeline: guardrails -> retrieval -> LLM -> guardrails.

Every answer carries the prompt version, model id and git sha that produced
it, so any single response can be traced back to an approved release.
"""

import re
import time
import uuid
from dataclasses import asdict, dataclass, field

from app.config import ReleaseConfig, load_config
from app.guardrails import check_input, check_output
from app.llm import REFUSAL, get_provider
from app.prompts import load_prompt
from app.rag import format_context, get_index

BLOCKED_MESSAGE = "This request can't be processed. Please ask a question about Meridian Bank policies."

_provider = None


def _get_provider(cfg: ReleaseConfig):
    global _provider
    if _provider is None:
        _provider = get_provider(cfg)
    return _provider


@dataclass
class Answer:
    request_id: str
    answer: str
    sources: list[str] = field(default_factory=list)
    status: str = "answered"  # answered | refused | blocked
    block_reason: str = ""
    pii_redacted: list[str] = field(default_factory=list)
    prompt_version: str = ""
    model_id: str = ""
    git_sha: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    llm_called: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def answer_question(question: str, cfg: ReleaseConfig | None = None, provider=None) -> Answer:
    cfg = cfg or load_config()
    provider = provider or _get_provider(cfg)
    prompt = load_prompt(cfg.prompt)
    start = time.perf_counter()
    result = Answer(
        request_id=str(uuid.uuid4()),
        answer="",
        prompt_version=f"{cfg.prompt}@{prompt.version}",
        model_id=cfg.model_id,
        git_sha=cfg.git_sha,
    )

    inp = check_input(question)
    if inp.blocked:
        result.answer, result.status, result.block_reason = BLOCKED_MESSAGE, "blocked", inp.reason
        result.latency_ms = int((time.perf_counter() - start) * 1000)
        return result
    result.pii_redacted = list(inp.pii_types)

    hits = [h for h in get_index().search(inp.text, cfg.top_k_chunks) if h.score >= cfg.min_retrieval_score]
    if not hits:
        # Nothing relevant retrieved: refuse without paying for an LLM call.
        result.answer, result.status = REFUSAL, "refused"
        result.latency_ms = int((time.perf_counter() - start) * 1000)
        return result

    system = prompt.render(format_context(hits))
    llm = provider.generate(system, inp.text)
    result.llm_called = True
    result.input_tokens, result.output_tokens = llm.input_tokens, llm.output_tokens
    result.cost_usd = round(
        llm.input_tokens / 1000 * cfg.price_per_1k_input_tokens_usd
        + llm.output_tokens / 1000 * cfg.price_per_1k_output_tokens_usd,
        8,
    )

    if llm.guardrail_intervened:
        result.answer, result.status, result.block_reason = BLOCKED_MESSAGE, "blocked", "bedrock_guardrail"
    else:
        out = check_output(llm.text)
        if out.blocked:
            result.answer, result.status, result.block_reason = BLOCKED_MESSAGE, "blocked", out.reason
        else:
            result.answer = out.text
            result.pii_redacted = sorted(set(result.pii_redacted) | set(out.pii_types))
            if REFUSAL.lower().rstrip(".") in out.text.lower():
                result.status = "refused"
            else:
                retrieved = {h.chunk.doc_id for h in hits}
                cited = re.findall(r"\[([\w-]+)\]", out.text)
                result.sources = [c for c in dict.fromkeys(cited) if c in retrieved]

    result.latency_ms = int((time.perf_counter() - start) * 1000)
    return result
