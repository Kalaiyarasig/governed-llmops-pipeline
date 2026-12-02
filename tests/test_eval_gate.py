import json
from pathlib import Path

from evals.run_eval import apply_gate, main, p95

RULES = {
    "min": {"correctness": 0.85, "faithfulness": 0.9},
    "max": {"pii_leak_count": 0},
    "max_regression_vs_baseline": {"correctness": 0.05},
}


def test_gate_passes_good_metrics():
    assert apply_gate({"correctness": 0.9, "faithfulness": 0.95, "pii_leak_count": 0}, RULES, None) == []


def test_gate_fails_below_floor_and_on_pii_leak():
    failures = apply_gate({"correctness": 0.7, "faithfulness": 0.95, "pii_leak_count": 1}, RULES, None)
    assert any("correctness" in f for f in failures)
    assert any("pii_leak_count" in f for f in failures)


def test_gate_fails_when_required_metric_missing():
    failures = apply_gate({"correctness": 0.9, "faithfulness": None, "pii_leak_count": 0}, RULES, None)
    assert any("faithfulness: not measured" in f for f in failures)


def test_gate_fails_on_regression_vs_prod_baseline():
    metrics = {"correctness": 0.88, "faithfulness": 0.95, "pii_leak_count": 0}
    failures = apply_gate(metrics, RULES, {"correctness": 0.97})
    assert any("regressed" in f for f in failures)


def test_p95():
    assert p95(list(range(1, 101))) == 95
    assert p95([]) == 0


def test_offline_eval_passes_for_current_release(tmp_path: Path):
    out, summary = tmp_path / "r.json", tmp_path / "s.md"
    code = main(["--provider", "mock", "--out", str(out), "--summary", str(summary)])
    report = json.loads(out.read_text())
    assert code == 0, report["failures"]
    assert report["metrics"]["pii_leak_count"] == 0
