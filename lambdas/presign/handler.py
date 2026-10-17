"""Presign Lambda: mint a one-shot S3 POST ticket for a CSV upload."""

import hmac
import json
import os
import uuid

_s3 = None


def _get_s3():
    global _s3
    if _s3 is None:
        import boto3
        from botocore.config import Config

        # Why lazy module-level: reused across warm invocations, avoids rebuilding SigV4 signer,
        # but allows pure auth tests to run without boto3 installed.
        _s3 = boto3.client(
            "s3",
            region_name=os.environ.get("AWS_REGION", "ap-south-1"),
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )
    return _s3

MAX_BYTES = 50 * 1024 * 1024  # 50 MB cap from ARCHITECTURE section 3
EXPIRY = 900  # 15 min, enough to pick a file and POST it


def _resp(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def handler(event: dict, context: object) -> dict:
    # Why shared secret, not IAM: demo-level auth per ARCHITECTURE section 7.
    # Prod path is Cognito; this header check is the smallest gate that works.
    secret = os.environ.get("UPLOAD_SECRET")
    if not secret:
        return _resp(401, {"error": "unauthorized"})

    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    api_key = headers.get("x-api-key") or ""
    if not hmac.compare_digest(api_key, secret):
        return _resp(401, {"error": "unauthorized"})

    batch_id = str(uuid.uuid4())
    key = f"uploads/{batch_id}.csv"
    bucket = os.environ["UPLOAD_BUCKET"]

    # Why presigned POST, not PUT: POST policy enforces size cap + content-type.
    # PUT cannot cap size (DECISIONS section 3).
    post = _get_s3().generate_presigned_post(
        bucket,
        key,
        Fields={"Content-Type": "text/csv"},
        Conditions=[
            {"Content-Type": "text/csv"},
            ["content-length-range", 1, MAX_BYTES],
        ],
        ExpiresIn=EXPIRY,
    )
    return _resp(
        200, {"batch_id": batch_id, "url": post["url"], "fields": post["fields"]}
    )
