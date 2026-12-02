"""Deploy a new Lambda version behind the 'live' alias, with canary and auto-rollback.

Canary flow:
  1. Upload the zip and publish an immutable Lambda version.
  2. Send CANARY_WEIGHT of real traffic to it (alias weighted routing).
  3. During the bake time, run synthetic checks against the new version and
     watch its CloudWatch error metric and the given alarms.
  4. All good -> shift 100% to the new version. Anything bad -> traffic
     goes back to the old version and the job fails.

Usage:
  python scripts/deploy_release.py --function policy-assistant-prod --zip dist/lambda.zip \
      --strategy canary --canary-weight 0.1 --bake-minutes 5 --alarm policy-assistant-prod-errors
  python scripts/deploy_release.py --function policy-assistant-prod --rollback-to 7
"""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta

import boto3

SYNTHETIC_CHECKS = [
    ("How many days does a customer have to raise a card dispute?", "120"),
    ("What is the daily Faster Payments limit for a personal account?", "25,000"),
    ("What is the current Bitcoin price?", "can't find"),
]

lam = boto3.client("lambda")
cw = boto3.client("cloudwatch")


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def publish(function: str, zip_path: str, description: str) -> str:
    with open(zip_path, "rb") as f:
        lam.update_function_code(FunctionName=function, ZipFile=f.read())
    lam.get_waiter("function_updated_v2").wait(FunctionName=function)
    version = lam.publish_version(FunctionName=function, Description=description[:256])["Version"]
    log(f"Published version {version}")
    return version


def synthetic_check(function: str, version: str) -> list[str]:
    failures = []
    for question, expected in SYNTHETIC_CHECKS:
        event = {
            "requestContext": {"http": {"method": "POST"}},
            "rawPath": "/ask",
            "body": json.dumps({"question": question}),
        }
        resp = lam.invoke(FunctionName=function, Qualifier=version, Payload=json.dumps(event))
        payload = json.loads(resp["Payload"].read())
        if resp.get("FunctionError") or payload.get("statusCode") != 200:
            failures.append(f"'{question}' -> error {payload}")
            continue
        answer = json.loads(payload["body"])["answer"]
        if expected.lower() not in answer.lower():
            failures.append(f"'{question}' -> expected '{expected}', got '{answer[:100]}'")
    return failures


def version_errors(function: str, alias: str, version: str, since: datetime) -> float:
    stats = cw.get_metric_statistics(
        Namespace="AWS/Lambda",
        MetricName="Errors",
        Dimensions=[
            {"Name": "FunctionName", "Value": function},
            {"Name": "Resource", "Value": f"{function}:{alias}"},
            {"Name": "ExecutedVersion", "Value": version},
        ],
        StartTime=since,
        EndTime=datetime.now(UTC),
        Period=60,
        Statistics=["Sum"],
    )
    return sum(p["Sum"] for p in stats["Datapoints"])


def alarms_firing(names: list[str]) -> list[str]:
    if not names:
        return []
    resp = cw.describe_alarms(AlarmNames=names)
    return [a["AlarmName"] for a in resp["MetricAlarms"] if a["StateValue"] == "ALARM"]


def point_alias(function: str, alias: str, version: str) -> None:
    lam.update_alias(
        FunctionName=function, Name=alias, FunctionVersion=version, RoutingConfig={"AdditionalVersionWeights": {}}
    )
    log(f"Alias '{alias}' -> version {version} (100%)")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--function", required=True)
    p.add_argument("--alias", default="live")
    p.add_argument("--zip")
    p.add_argument("--strategy", choices=["canary", "all-at-once"], default="canary")
    p.add_argument("--canary-weight", type=float, default=0.1)
    p.add_argument("--bake-minutes", type=float, default=5)
    p.add_argument("--max-errors", type=float, default=0)
    p.add_argument("--alarm", action="append", default=[], help="CloudWatch alarm to watch (repeatable)")
    p.add_argument("--description", default=os.environ.get("GITHUB_SHA", "manual"))
    p.add_argument("--rollback-to", help="Point the alias at this existing version and exit")
    args = p.parse_args()

    if args.rollback_to:
        point_alias(args.function, args.alias, args.rollback_to)
        return 0

    old = lam.get_alias(FunctionName=args.function, Name=args.alias)["FunctionVersion"]
    new = publish(args.function, args.zip, args.description)
    set_output("new_version", new)
    set_output("previous_version", old)

    pre = synthetic_check(args.function, new)
    if pre:
        log("Synthetic checks failed before any traffic moved. Alias unchanged.")
        print("\n".join(pre))
        return 1

    if args.strategy == "all-at-once" or old == "$LATEST":
        point_alias(args.function, args.alias, new)
        return 0

    lam.update_alias(
        FunctionName=args.function,
        Name=args.alias,
        FunctionVersion=old,
        RoutingConfig={"AdditionalVersionWeights": {new: args.canary_weight}},
    )
    log(f"Canary: {args.canary_weight:.0%} of traffic -> v{new}, rest -> v{old}. Baking {args.bake_minutes} min")

    started = datetime.now(UTC) - timedelta(minutes=1)
    deadline = time.time() + args.bake_minutes * 60
    while time.time() < deadline:
        problems = synthetic_check(args.function, new)
        errors = version_errors(args.function, args.alias, new, started)
        if errors > args.max_errors:
            problems.append(f"v{new} Lambda errors = {errors}")
        problems += [f"alarm {a} is in ALARM" for a in alarms_firing(args.alarm)]
        if problems:
            log("Canary failed, rolling back:\n  " + "\n  ".join(problems))
            point_alias(args.function, args.alias, old)
            return 1
        log("Canary healthy")
        time.sleep(30)

    point_alias(args.function, args.alias, new)
    log(f"Promoted v{new}. Previous version {old} kept for instant rollback.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
