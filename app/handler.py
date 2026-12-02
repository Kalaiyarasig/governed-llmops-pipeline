"""AWS Lambda entry point (API Gateway HTTP API, payload format 2.0).

POST /ask     {"question": "..."}  -> answer with sources and release metadata
GET  /health                       -> release metadata (used by smoke tests)
"""

import json

from app.assistant import answer_question
from app.config import load_config
from app.prompts import load_prompt
from app.telemetry import emit


def _response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def lambda_handler(event, context):
    cfg = load_config()
    method = event.get("requestContext", {}).get("http", {}).get("method", "POST")
    path = event.get("rawPath", "/ask")

    if method == "GET" and path.endswith("/health"):
        prompt = load_prompt(cfg.prompt)
        return _response(
            200,
            {
                "status": "ok",
                "environment": cfg.environment,
                "prompt_version": f"{cfg.prompt}@{prompt.version}",
                "model_id": cfg.model_id,
                "git_sha": cfg.git_sha,
                "lambda_version": getattr(context, "function_version", "local"),
            },
        )

    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _response(400, {"error": 'Body must be JSON: {"question": "..."}'})
    question = body.get("question")
    if not isinstance(question, str):
        return _response(400, {"error": "Field 'question' (string) is required"})

    try:
        ans = answer_question(question, cfg)
    except Exception as exc:  # noqa: BLE001 - log, count, and return a clean 502
        emit(
            {"event": "llm_error", "error": type(exc).__name__, "detail": str(exc)[:300]},
            {"Errors": (1, "Count")},
            {"Environment": cfg.environment},
        )
        return _response(502, {"error": "The assistant is temporarily unavailable"})

    # Log metadata only. Questions and answers are not logged, to keep
    # customer data out of CloudWatch.
    emit(
        {
            "event": "answer",
            "request_id": ans.request_id,
            "status": ans.status,
            "block_reason": ans.block_reason,
            "pii_redacted": ans.pii_redacted,
            "sources": ans.sources,
            "prompt_version": ans.prompt_version,
            "model_id": ans.model_id,
            "git_sha": ans.git_sha,
            "lambda_version": getattr(context, "function_version", "local"),
        },
        {
            "LatencyMs": (ans.latency_ms, "Milliseconds"),
            "InputTokens": (ans.input_tokens, "Count"),
            "OutputTokens": (ans.output_tokens, "Count"),
            "CostUSD": (ans.cost_usd, "None"),
            "Refused": (1 if ans.status == "refused" else 0, "Count"),
            "GuardrailBlocked": (1 if ans.status == "blocked" else 0, "Count"),
            "PIIRedacted": (1 if ans.pii_redacted else 0, "Count"),
        },
        {"Environment": cfg.environment},
    )
    return _response(200, ans.to_dict())
