"""Structured logs and CloudWatch metrics.

Metrics use CloudWatch Embedded Metric Format (EMF): printing one JSON line
creates the metrics, with no PutMetricData calls and no extra latency.
"""

import json
import time

NAMESPACE = "LLMOps/PolicyAssistant"


def emit(record: dict, metrics: dict[str, tuple[float, str]], dimensions: dict[str, str]) -> None:
    """record: fields to log. metrics: name -> (value, unit). dimensions: name -> value."""
    payload = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": NAMESPACE,
                    "Dimensions": [list(dimensions)],
                    "Metrics": [{"Name": n, "Unit": u} for n, (_, u) in metrics.items()],
                }
            ],
        },
        **dimensions,
        **{n: v for n, (v, _) in metrics.items()},
        **record,
    }
    print(json.dumps(payload, default=str))
