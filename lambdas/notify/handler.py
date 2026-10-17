"""Notify Lambda: forward batch_id to n8n webhook (runs outside VPC)."""

import json
import os
import urllib.request
from urllib.error import HTTPError, URLError

TIMEOUT = 15  # per task spec; one retry below


def _batch_id(event: dict) -> str:
    # Why two shapes: async destination wraps our return as responsePayload,
    # but manual invoke/test passes batch_id at top level.
    rp = event.get("responsePayload") or {}
    bid = rp.get("batch_id") or event.get("batch_id")
    if not bid:
        raise ValueError("no batch_id in destination payload")
    return str(bid)


def _post_once(url: str, secret: str, batch_id: str) -> None:
    # Why stdlib, not requests: zero extra dependency for a 20-line forwarder.
    req = urllib.request.Request(
        url,
        data=json.dumps({"batch_id": batch_id}).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Secret": secret,
            "ngrok-skip-browser-warning": "1",
        },
    )
    try:
        # Why nosec B310: URL is operator env N8N_WEBHOOK_URL, never user input.
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # nosec B310
            if not 200 <= r.status < 300:
                raise RuntimeError(f"n8n webhook HTTP {r.status}")
    except HTTPError as e:
        raise RuntimeError(f"n8n webhook HTTP {e.code}") from e
    except URLError as e:
        raise RuntimeError(f"n8n webhook unreachable: {e}") from e


def handler(event: dict, context: object) -> dict:
    batch_id = _batch_id(event)
    url = os.environ["N8N_WEBHOOK_URL"]
    secret = os.environ["N8N_WEBHOOK_SECRET"]
    # Why one retry: covers a tunnel cold-start blip; persistent failure raises
    # to CloudWatch (notify has no DLQ; recovery is make replay-notify).
    try:
        _post_once(url, secret, batch_id)
    except Exception:  # noqa: BLE001
        # Why retry on any error: tunnel blips raise URLError, HTTP 5xx raises
        # RuntimeError; second failure exhausts retries to CloudWatch.
        _post_once(url, secret, batch_id)
    return {"batch_id": batch_id, "notified": True}
