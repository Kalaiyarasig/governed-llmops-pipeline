"""LLM providers.

BedrockProvider calls the Bedrock Converse API (same code works for Nova,
Claude, Llama, Mistral: only model_id changes).
MockProvider is deterministic and needs no AWS account. CI uses it for
fast offline checks; the eval gate uses Bedrock.
"""

import re
import time
from dataclasses import dataclass

from app.config import ReleaseConfig
from app.rag import tokenize

REFUSAL = "I can't find this in the policy documents."


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    guardrail_intervened: bool = False


class BedrockProvider:
    def __init__(self, cfg: ReleaseConfig):
        import boto3  # imported lazily so tests run without boto3
        from botocore.config import Config

        self.cfg = cfg
        self.client = boto3.client(
            "bedrock-runtime",
            config=Config(retries={"max_attempts": 4, "mode": "adaptive"}, read_timeout=20),
        )

    def generate(self, system: str, question: str) -> LLMResult:
        request = {
            "modelId": self.cfg.model_id,
            "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": question}]}],
            "inferenceConfig": {
                "temperature": self.cfg.temperature,
                "maxTokens": self.cfg.max_tokens,
            },
        }
        if self.cfg.guardrail_id:
            request["guardrailConfig"] = {
                "guardrailIdentifier": self.cfg.guardrail_id,
                "guardrailVersion": self.cfg.guardrail_version,
            }
        start = time.perf_counter()
        response = self.client.converse(**request)
        latency_ms = int((time.perf_counter() - start) * 1000)
        text = "".join(block.get("text", "") for block in response["output"]["message"]["content"]).strip()
        usage = response.get("usage", {})
        return LLMResult(
            text=text,
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
            latency_ms=latency_ms,
            guardrail_intervened=response.get("stopReason") == "guardrail_intervened",
        )


class MockProvider:
    """Extractive fake LLM: returns the extract sentence that best matches the question."""

    def __init__(self, cfg: ReleaseConfig):
        self.cfg = cfg

    def generate(self, system: str, question: str) -> LLMResult:
        _, _, context = system.partition("Policy extracts:")
        q_terms = set(tokenize(question))
        best, best_overlap = None, 0
        for line in context.strip().splitlines():
            m = re.match(r"\[([\w-]+)\] [^:]+: (.*)", line)
            if not m:
                continue
            doc_id, body = m.groups()
            for sentence in re.split(r"(?<=\.)\s+", body):
                overlap = len(q_terms & set(tokenize(sentence)))
                if overlap > best_overlap:
                    best, best_overlap = f"{sentence} [{doc_id}]", overlap
        text = best if best and best_overlap >= 2 else REFUSAL
        return LLMResult(
            text=text,
            input_tokens=len(system.split()) + len(question.split()),
            output_tokens=len(text.split()),
            latency_ms=5,
        )


def get_provider(cfg: ReleaseConfig):
    if cfg.llm_provider == "mock":
        return MockProvider(cfg)
    if cfg.llm_provider == "bedrock":
        return BedrockProvider(cfg)
    raise ValueError(f"Unknown LLM_PROVIDER: {cfg.llm_provider}")
