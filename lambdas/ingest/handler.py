"""Ingest Lambda: S3 CSV -> validated rows -> users, via upload_batches claim."""

import contextlib
import csv
import json
import os
import re
import urllib.parse

import boto3
import psycopg

# Why lazy module-level: connection reused across warm invocations (DECISIONS 6),
# but re-checked per invoke: RDS drops idle sessions, and a stale handle would
# fail every warm call after a quiet period. force_ssl comes from M1 params.
_conn = None


def _get_conn() -> psycopg.Connection:
    global _conn
    if _conn is None or _conn.closed:
        if _conn is not None:
            with contextlib.suppress(Exception):  # close is best-effort
                _conn.close()
        _conn = psycopg.connect(
            host=os.environ["DB_HOST"],
            port=os.environ.get("DB_PORT", "5432"),
            dbname=os.environ["DB_NAME"],
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            sslmode="require",
            connect_timeout=10,
            autocommit=True,
        )
    return _conn


_s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "ap-south-1"))

MAX_REJECTS = 20  # cap: full reject lists would bloat the stats jsonb
CHUNK = 64 * 1024  # 64 KB streaming reads; the 50 MB presign cap bounds RAM
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Why mapping, not raw values: the CSV uses lowercase labels but the M1
# users CHECK constraint only accepts these canonical spellings. Mapping here
# keeps the M2b UI contract (lowercase) while satisfying the DB. A real name
# column belongs to M2b; until then the email local-part fills NOT NULL name.
EMPLOYMENT = {
    "salaried": "Salaried",
    "self-employed": "Self-Employed",
    "self_employed": "Self-Employed",
    "business": "Business",
}


def _validate(row: list[str], lineno: int) -> tuple[tuple | None, str | None]:
    if len(row) != 6:
        return None, f"line {lineno}: want 6 cols, got {len(row)}"
    uid, income, credit, age, emp, email = [c.strip() for c in row]
    try:
        import uuid as _uuid

        _uuid.UUID(uid)
    except ValueError:
        return None, f"line {lineno}: bad user_id"
    try:
        income_i = int(income)
        if income_i <= 0:
            raise ValueError
    except ValueError:
        return None, f"line {lineno}: bad monthly_income"
    try:
        credit_i = int(credit)
        if not 300 <= credit_i <= 900:
            raise ValueError
    except ValueError:
        return None, f"line {lineno}: bad credit_score"
    try:
        age_i = int(age)
        if not 18 <= age_i <= 100:
            raise ValueError
    except ValueError:
        return None, f"line {lineno}: bad age"
    emp_c = EMPLOYMENT.get(emp.lower())
    if emp_c is None:
        return None, f"line {lineno}: bad employment_status"
    if not EMAIL_RE.match(email):
        return None, f"line {lineno}: bad email"
    name = email.split("@")[0]  # placeholder until M2b sends a name column
    return (uid, name, email, income_i, credit_i, emp_c, age_i), None


def handler(event: dict, context: object) -> dict:
    rec = event["Records"][0]["s3"]
    bucket = rec["bucket"]["name"]
    key = urllib.parse.unquote_plus(rec["object"]["key"])
    batch_id = key.split("/")[1].removesuffix(".csv")

    with _get_conn().cursor() as cur:
        # Why conditional insert + status check: redelivery (first attempt
        # alive/succeeded) and retry (first attempt failed) are different
        # states (ARCH 8). Only a failed batch may be reprocessed; anything
        # else claimed means this event is a duplicate, exit quietly.
        cur.execute(
            "INSERT INTO upload_batches(batch_id, s3_key)"
            " VALUES (%s, %s) ON CONFLICT (batch_id) DO NOTHING"
            " RETURNING batch_id",
            (batch_id, key),
        )
        if cur.fetchone() is None:
            cur.execute(
                "SELECT status FROM upload_batches WHERE batch_id = %s",
                (batch_id,),
            )
            if cur.fetchone()[0] != "failed":
                return {"batch_id": batch_id, "deduped": True}
            cur.execute(
                "UPDATE upload_batches SET status = 'loading', error = NULL"
                " WHERE batch_id = %s",
                (batch_id,),
            )

        # Why read-then-parse: chunks are streamed off the wire (never one
        # giant read), but rows are parsed from the whole body so a row split
        # across two chunks is never misread. The 50 MB presign cap bounds RAM.
        obj = _s3.get_object(Bucket=bucket, Key=key)
        stream = obj["Body"]
        parts = []
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            parts.append(chunk)
        # Why temp staging, not direct COPY: COPY cannot validate or skip bad
        # rows; staging lets one bad row reject without killing the batch.
        # Why no ON COMMIT DROP: autocommit ends a transaction per statement,
        # which would drop the table instantly. Plain TEMP lives for the
        # session; DROP first so warm containers never see stale rows.
        cur.execute("DROP TABLE IF EXISTS stg_users")
        cur.execute("CREATE TEMP TABLE stg_users (LIKE users INCLUDING DEFAULTS)")
        # LIKE users copies the upload_batch_id NOT NULL too, so COPY supplies
        # all 8 cols with the batch id appended per row.

        total = loaded = 0
        rejects: list[str] = []
        pending: list[tuple] = []

        def flush() -> None:
            nonlocal loaded
            if not pending:
                return
            with cur.copy(
                "COPY stg_users"
                " (user_id, name, email, monthly_income,"
                " credit_score, employment_status, age, upload_batch_id)"
                " FROM STDIN"
            ) as cp:
                for r in pending:
                    cp.write_row(r + (batch_id,))
            loaded += len(pending)
            pending.clear()

        try:
            text = b"".join(parts).decode("utf-8", errors="replace")
            for row in csv.reader(text.splitlines()):
                total += 1
                if total == 1 and row and row[0].strip().lower() == "user_id":
                    total = 0  # header row, not data
                    continue
                good, err = _validate(row, total)
                if err:
                    if len(rejects) < MAX_REJECTS:
                        rejects.append(err)
                else:
                    pending.append(good)
                    if len(pending) >= 1000:
                        flush()
            flush()
            rejected = total - loaded
            # Why upsert: re-uploads move the user to the newest batch
            # (ARCHITECTURE 4 re-upload rule); matches are kept elsewhere.
            # Why DISTINCT ON + ORDER BY: a CSV repeating a user_id would abort
            # the whole upsert (PG cannot update one row twice per statement);
            # first row wins. Ordered scans also take row locks deterministically,
            # which avoids cross-transaction deadlocks on concurrent uploads.
            cur.execute(
                "INSERT INTO users (user_id, name, email, monthly_income,"
                " credit_score, employment_status, age, upload_batch_id)"
                " SELECT DISTINCT ON (user_id) user_id, name, email,"
                " monthly_income, credit_score, employment_status, age,"
                " upload_batch_id FROM stg_users ORDER BY user_id"
                " ON CONFLICT (user_id) DO UPDATE SET"
                " name = EXCLUDED.name, email = EXCLUDED.email,"
                " monthly_income = EXCLUDED.monthly_income,"
                " credit_score = EXCLUDED.credit_score,"
                " employment_status = EXCLUDED.employment_status,"
                " age = EXCLUDED.age,"
                " upload_batch_id = EXCLUDED.upload_batch_id,"
                " updated_at = now()"
            )
            cur.execute(
                "UPDATE upload_batches SET status = 'loaded', rows_total = %s,"
                " rows_loaded = %s, rows_rejected = %s, error = NULL,"
                " stats = %s, updated_at = now() WHERE batch_id = %s",
                (
                    total,
                    loaded,
                    rejected,
                    json.dumps({"rejects_sample": rejects}),
                    batch_id,
                ),
            )
        except Exception as e:
            # Why mark failed AND raise: the row lets the UI show failure;
            # the raise routes the event to the DLQ (ARCHITECTURE 3).
            cur.execute(
                "UPDATE upload_batches SET status = 'failed', error = %s,"
                " updated_at = now() WHERE batch_id = %s",
                (str(e)[:1000], batch_id),
            )
            raise
    # Why this shape: the onSuccess destination wraps it as responsePayload
    # for notify (verified in packaged EventInvokeConfig).
    return {"batch_id": batch_id, "loaded": loaded, "rejected": total - loaded}
