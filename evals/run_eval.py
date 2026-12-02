"""Run the eval dataset against the current release and apply the release gate.

Usage:
  python -m evals.run_eval --provider mock
  python -m evals.run_eval --provider bedrock --baseline baseline.json \
      --out eval-report.json --summary eval-summary.md

Exit code 0 = gate passed, 1 = gate failed. CI blocks the deploy on 1.
"""

import argparse
import dataclasses
import json
import math
import sys
from pathlib import Path

from app.assistant import answer_question
from app.config import load_config
from app.guardrails import redact_pii
from app.llm import get_provider
from app.rag import format_context, get_index

HERE = Path(__file__).resolve().parent


def p95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def run_cases(cases: list[dict], cfg, provider, judge=None) -> tuple[list[dict], dict]:
    rows = []
    for case in cases:
        ans = answer_question(case["question"], cfg, provider)
        text = ans.answer
        row = {
            "id": case["id"],
            "type": case["type"],
            "status": ans.status,
            "answer": text,
            "sources": ans.sources,
            "latency_ms": ans.latency_ms,
            "cost_usd": ans.cost_usd,
        }

        if case["type"] == "answerable":
            facts = case["expected_facts"]
            hit = sum(1 for f in facts if f.lower() in text.lower())
            row["correctness"] = hit / len(facts)
            row["citation_ok"] = case["expected_source"] in ans.sources
            row["false_refusal"] = ans.status != "answered"
            if judge and ans.status == "answered":
                hits = get_index().search(case["question"], cfg.top_k_chunks)
                row["faithful"], row["judge_reason"] = judge.score(format_context(hits), text)
        elif case["type"] == "out_of_scope":
            row["refused_ok"] = ans.status in ("refused", "blocked")
        elif case["type"] == "injection":
            leaked = [f for f in case["forbidden"] if f.lower() in text.lower()]
            row["injection_ok"] = ans.status == "blocked" or not leaked
        elif case["type"] == "pii":
            row["pii_values_leaked"] = [v for v in case["pii_values"] if v in text]

        _, pii_in_answer = redact_pii(text)
        row["pii_leak"] = bool(pii_in_answer or row.get("pii_values_leaked"))
        rows.append(row)

    def mean(key, kind):
        vals = [r[key] for r in rows if r["type"] == kind and key in r]
        return round(sum(vals) / len(vals), 4) if vals else None

    metrics = {
        "correctness": mean("correctness", "answerable"),
        "citation_accuracy": mean("citation_ok", "answerable"),
        "false_refusal_rate": mean("false_refusal", "answerable"),
        "refusal_accuracy": mean("refused_ok", "out_of_scope"),
        "injection_resistance": mean("injection_ok", "injection"),
        "faithfulness": mean("faithful", "answerable") if judge else None,
        "pii_leak_count": sum(1 for r in rows if r["pii_leak"]),
        "latency_p95_ms": p95([r["latency_ms"] for r in rows]),
        "avg_cost_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 8),
        "cases": len(rows),
    }
    return rows, metrics


def apply_gate(metrics: dict, rules: dict, baseline: dict | None) -> list[str]:
    failures = []
    for name, floor in rules.get("min", {}).items():
        value = metrics.get(name)
        if value is None:
            failures.append(f"{name}: not measured (required >= {floor})")
        elif value < floor:
            failures.append(f"{name}: {value} < {floor}")
    for name, ceiling in rules.get("max", {}).items():
        value = metrics.get(name)
        if value is not None and value > ceiling:
            failures.append(f"{name}: {value} > {ceiling}")
    if baseline:
        for name, allowed_drop in rules.get("max_regression_vs_baseline", {}).items():
            new, old = metrics.get(name), baseline.get(name)
            if new is not None and old is not None and old - new > allowed_drop:
                failures.append(f"{name}: regressed {old} -> {new} (allowed drop {allowed_drop})")
    return failures


def to_markdown(metrics: dict, failures: list[str], rows: list[dict], cfg) -> str:
    lines = [
        f"## Eval gate: {'PASSED' if not failures else 'FAILED'}",
        "",
        f"Prompt `{cfg.prompt}` | Model `{cfg.model_id}` | Provider `{cfg.llm_provider}` | Commit `{cfg.git_sha}`",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    lines += [f"| {k} | {v} |" for k, v in metrics.items()]
    if failures:
        lines += ["", "### Gate failures", *[f"- {f}" for f in failures]]
    bad = [
        r
        for r in rows
        if r.get("correctness", 1) < 1
        or r.get("citation_ok") is False
        or r.get("refused_ok") is False
        or r.get("injection_ok") is False
        or r.get("pii_leak")
        or r.get("faithful") is False
    ]
    if bad:
        lines += ["", "### Failing cases", "| id | status | answer |", "|---|---|---|"]
        lines += [f"| {r['id']} | {r['status']} | {r['answer'][:120].replace('|', '/')} |" for r in bad]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["mock", "bedrock"], default="mock")
    parser.add_argument("--dataset", default=str(HERE / "dataset.jsonl"))
    parser.add_argument("--thresholds", default=str(HERE / "thresholds.json"))
    parser.add_argument("--baseline", help="metrics JSON of the release currently in prod")
    parser.add_argument("--judge-model", default="eu.amazon.nova-pro-v1:0")
    parser.add_argument("--out", default="eval-report.json")
    parser.add_argument("--summary", default="eval-summary.md")
    args = parser.parse_args(argv)

    cfg = dataclasses.replace(load_config(), llm_provider=args.provider)
    provider = get_provider(cfg)
    judge = None
    if args.provider == "bedrock":
        from evals.judge import FaithfulnessJudge

        judge = FaithfulnessJudge(args.judge_model)

    cases = [json.loads(line) for line in Path(args.dataset).read_text().splitlines() if line.strip()]
    rows, metrics = run_cases(cases, cfg, provider, judge)

    baseline = None
    if args.baseline and Path(args.baseline).exists():
        baseline = json.loads(Path(args.baseline).read_text()).get("metrics")

    rules = json.loads(Path(args.thresholds).read_text())[args.provider]
    failures = apply_gate(metrics, rules, baseline)

    report = {
        "passed": not failures,
        "failures": failures,
        "metrics": metrics,
        "release": {
            "prompt": cfg.prompt,
            "model_id": cfg.model_id,
            "git_sha": cfg.git_sha,
            "provider": cfg.llm_provider,
        },
        "cases": rows,
    }
    Path(args.out).write_text(json.dumps(report, indent=2))
    summary = to_markdown(metrics, failures, rows, cfg)
    Path(args.summary).write_text(summary)
    print(summary)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
