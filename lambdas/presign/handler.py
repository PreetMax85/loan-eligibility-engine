"""Presign Lambda: mint a one-shot S3 POST ticket for a CSV upload."""

import json
import os
import uuid

import boto3
from botocore.config import Config

# Why module-level: reused across warm invocations, avoids rebuilding SigV4 signer.
_s3 = boto3.client(
    "s3",
    region_name=os.environ.get("AWS_REGION", "ap-south-1"),
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)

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
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if headers.get("x-api-key") != os.environ.get("UPLOAD_SECRET"):
        return _resp(401, {"error": "unauthorized"})

    batch_id = str(uuid.uuid4())
    key = f"uploads/{batch_id}.csv"
    bucket = os.environ["UPLOAD_BUCKET"]

    # Why presigned POST, not PUT: POST policy enforces size cap + content-type.
    # PUT cannot cap size (DECISIONS section 3).
    post = _s3.generate_presigned_post(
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
