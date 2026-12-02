"""Canary deploy logic, tested with fake AWS clients (no AWS account needed)."""

import importlib
import io
import json
import sys
import types

import pytest


class FakeLambda:
    def __init__(self, healthy=True):
        self.healthy = healthy
        self.alias_calls = []

    def update_function_code(self, **kw):
        pass

    def get_waiter(self, name):
        return types.SimpleNamespace(wait=lambda **kw: None)

    def publish_version(self, **kw):
        return {"Version": "8"}

    def get_alias(self, **kw):
        return {"FunctionVersion": "7"}

    def update_alias(self, **kw):
        self.alias_calls.append((kw["FunctionVersion"], kw["RoutingConfig"]["AdditionalVersionWeights"]))

    def invoke(self, FunctionName, Qualifier, Payload):
        question = json.loads(json.loads(Payload)["body"])["question"]
        if not self.healthy:
            body = {"statusCode": 502, "body": json.dumps({"error": "down"})}
        else:
            answer = {"card dispute": "120 days", "Faster Payments": "GBP 25,000", "Bitcoin": "I can't find this"}
            text = next(v for k, v in answer.items() if k in question)
            body = {"statusCode": 200, "body": json.dumps({"answer": text})}
        return {"Payload": io.BytesIO(json.dumps(body).encode())}


class FakeCloudWatch:
    def __init__(self, alarm_state="OK"):
        self.alarm_state = alarm_state

    def get_metric_statistics(self, **kw):
        return {"Datapoints": []}

    def describe_alarms(self, AlarmNames):
        return {"MetricAlarms": [{"AlarmName": n, "StateValue": self.alarm_state} for n in AlarmNames]}


def run(monkeypatch, tmp_path, lam, cw, extra_args=()):
    fake_boto3 = types.ModuleType("boto3")
    fake_boto3.client = lambda name, **kw: {"lambda": lam, "cloudwatch": cw}[name]
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    sys.modules.pop("scripts.deploy_release", None)
    mod = importlib.import_module("scripts.deploy_release")
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    zip_path = tmp_path / "lambda.zip"
    zip_path.write_bytes(b"zip")
    args = ["deploy", "--function", "policy-assistant-prod", "--zip", str(zip_path), "--bake-minutes", "0.001"]
    monkeypatch.setattr(sys, "argv", args + list(extra_args))
    return mod.main()


@pytest.fixture(autouse=True)
def scripts_package(monkeypatch):
    pkg = types.ModuleType("scripts")
    from pathlib import Path

    pkg.__path__ = [str(Path(__file__).resolve().parent.parent / "scripts")]
    monkeypatch.setitem(sys.modules, "scripts", pkg)


def test_healthy_canary_is_promoted(monkeypatch, tmp_path):
    lam = FakeLambda()
    code = run(monkeypatch, tmp_path, lam, FakeCloudWatch(), ["--alarm", "errors"])
    assert code == 0
    assert lam.alias_calls[0] == ("7", {"8": 0.1})  # 10% canary
    assert lam.alias_calls[-1] == ("8", {})  # promoted to 100%


def test_broken_build_never_gets_traffic(monkeypatch, tmp_path):
    lam = FakeLambda(healthy=False)
    code = run(monkeypatch, tmp_path, lam, FakeCloudWatch())
    assert code == 1
    assert lam.alias_calls == []  # alias untouched


def test_alarm_during_bake_rolls_back(monkeypatch, tmp_path):
    lam = FakeLambda()
    code = run(monkeypatch, tmp_path, lam, FakeCloudWatch(alarm_state="ALARM"), ["--alarm", "errors"])
    assert code == 1
    assert lam.alias_calls[-1] == ("7", {})  # back to the old version
