"""Smoke test the deployed API through API Gateway.

Usage: python scripts/smoke_test.py https://abc.execute-api.eu-west-1.amazonaws.com [expected_git_sha]
"""

import json
import sys
import time
import urllib.request


def call(url: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method="POST" if data else "GET", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def main() -> int:
    base = sys.argv[1].rstrip("/")
    expected_sha = sys.argv[2] if len(sys.argv) > 2 else None

    for _attempt in range(6):  # alias update can take a few seconds to show
        health = call(f"{base}/health")
        print("health:", health)
        if not expected_sha or health.get("git_sha") == expected_sha:
            break
        time.sleep(5)
    else:
        print(f"FAIL: live git_sha {health.get('git_sha')} != expected {expected_sha}")
        return 1

    ans = call(f"{base}/ask", {"question": "How many days does a customer have to raise a card dispute?"})
    print("ask:", ans)
    if "120" not in ans.get("answer", "") or "card-disputes" not in ans.get("sources", []):
        print("FAIL: unexpected answer")
        return 1
    print("Smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
