"""LLM-as-judge for faithfulness: is every claim in the answer supported by the extracts?

Uses a separate judge model (configurable) through the Bedrock Converse API.
Only used with the bedrock provider.
"""

import json
import re

JUDGE_PROMPT = """You check answers from a bank policy assistant.
Decide if EVERY factual claim in the ANSWER is directly supported by the EXTRACTS.
Reply with ONLY a JSON object: {{"faithful": true or false, "reason": "one short sentence"}}

EXTRACTS:
{extracts}

ANSWER:
{answer}
"""


class FaithfulnessJudge:
    def __init__(self, model_id: str):
        import boto3

        self.model_id = model_id
        self.client = boto3.client("bedrock-runtime")

    def score(self, extracts: str, answer: str) -> tuple[bool, str]:
        response = self.client.converse(
            modelId=self.model_id,
            messages=[
                {
                    "role": "user",
                    "content": [{"text": JUDGE_PROMPT.format(extracts=extracts, answer=answer)}],
                }
            ],
            inferenceConfig={"temperature": 0.0, "maxTokens": 150},
        )
        text = "".join(b.get("text", "") for b in response["output"]["message"]["content"])
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return False, f"judge returned no JSON: {text[:100]}"
        try:
            verdict = json.loads(match.group())
        except json.JSONDecodeError:
            return False, f"judge returned bad JSON: {text[:100]}"
        return bool(verdict.get("faithful")), str(verdict.get("reason", ""))
