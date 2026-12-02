"""Write the audit record for a release.

One DynamoDB item per deployment (who, what, when, which eval scores) plus the
full eval report in S3. For prod, the eval metrics also become the baseline
that the next release must not regress against.

Usage:
  python scripts/record_release.py --env prod --table llmops-release-registry \
      --bucket my-audit-bucket --report eval-report.json --lambda-version 12 --previous-version 11
"""

import argparse
import json
import os
from datetime import UTC, datetime
from decimal import Decimal

import boto3


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--env", required=True)
    p.add_argument("--table", required=True)
    p.add_argument("--bucket", required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--lambda-version", required=True)
    p.add_argument("--previous-version", default="")
    args = p.parse_args()

    report = json.loads(open(args.report).read())
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha = os.environ.get("GITHUB_SHA", report["release"]["git_sha"])
    run_url = (
        f"{os.environ.get('GITHUB_SERVER_URL', '')}/{os.environ.get('GITHUB_REPOSITORY', '')}"
        f"/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    )

    report_key = f"releases/{args.env}/{now}-{sha[:7]}.json"
    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=args.bucket, Key=report_key, Body=json.dumps(report, indent=2).encode(), ServerSideEncryption="aws:kms"
    )

    metrics = {k: Decimal(str(v)) for k, v in report["metrics"].items() if v is not None}
    boto3.resource("dynamodb").Table(args.table).put_item(
        Item={
            "environment": args.env,
            "released_at": now,
            "git_sha": sha,
            "prompt": report["release"]["prompt"],
            "model_id": report["release"]["model_id"],
            "lambda_version": args.lambda_version,
            "previous_lambda_version": args.previous_version,
            "deployed_by": os.environ.get("GITHUB_ACTOR", "unknown"),
            "pipeline_run": run_url,
            "eval_report_s3": f"s3://{args.bucket}/{report_key}",
            "eval_metrics": metrics,
        }
    )

    if args.env == "prod":
        s3.put_object(
            Bucket=args.bucket,
            Key="baselines/prod.json",
            Body=json.dumps({"metrics": report["metrics"], "git_sha": sha}).encode(),
            ServerSideEncryption="aws:kms",
        )
    print(f"Recorded release {sha[:7]} -> {args.env} (lambda v{args.lambda_version})")


if __name__ == "__main__":
    main()
