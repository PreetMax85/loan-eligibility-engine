# Handoff — M2a done, M2b next

## Project snapshot
Loan eligibility engine. Python 3.12 Lambdas, Serverless Framework v3,
AWS ap-south-1 (profile `loan-engine`), n8n in Docker Compose.
Repo rules: AGENTS.md (read it first). Run/test/deploy commands: Makefile.
Deploys only via `serverless.yml`. Ask before any deploy/remove/delete.

## M2a status: DONE and e2e-verified (2026-10-15)
Branch: `feat/m2a-upload-pipeline` (based on `feat/m1-closeout`). Not pushed.
Commits include: `feat(upload)` Lambdas, `feat(deploy)` serverless wiring,
plus review fixes (see below). Working tree clean after this handoff commit.

Pipeline: UI → presign (Function URL, `x-api-key` = UPLOAD_SECRET) →
presigned POST → S3 `uploads/{batch_id}.csv` → ingest (VPC) →
`upload_batches` + `users` → onSuccess notify → n8n webhook (placeholder).
Deployed names:
- fns: `loan-eligibility-engine-dev-presign|ingest|notify`
- bucket: `loan-eligibility-uploads-062472745643-dev`
- presign URL: `https://flmbygpxqete24iuaudb4uj4wy0ybger.lambda-url.ap-south-1.on.aws/`
- S3 gateway endpoint on main route table; 14-day IngestDlq; RDS as M1.
E2E proof run twice: `loaded|3|2|1` on mixed CSV; dup-`user_id` CSV loads
once (first row wins), no abort. Test rows deleted after.

## Review fixes applied (Gemini review, adjudicated — only these stuck)
- Claim is status-aware: `failed` reprocesses, else quiet dedup (ARCH §8 row
  updated to match: redelivery ≠ retry).
- Upsert: `DISTINCT ON (user_id) ... ORDER BY user_id`, `updated_at = now()`.
- Lazy `_get_conn()` with closed-guard (RDS drops idle sessions).
- IngestRole VPC statement has all six EC2 actions (AWS-managed policy).
- Rejected from review with evidence: income `<= 0` stays (spec says
  positive); OOM rewrite refused (measured 190 MB peak at 52 MB input,
  ~340 MB total < 512 MB); concurrent-duplicate race accepted as negligible
  (idempotent matches blunt it).

## Known limitations / debt
- `N8N_WEBHOOK_URL` is a placeholder (`example.invalid`); notify raises until
  M4 supplies the real Workflow B URL → then redeploy notify env only.
- No `reservedConcurrency`: account Lambda limit is 10, AWS needs ≥10
  unreserved, so any reservation fails. Single-file demo holds 1 DB conn.
- `users.name` derived from email local-part; M2b should send a real column.
- Function URL id was recreated out-of-band during 403 debug; harmless
  (CFN updates address the function, not the URL id).
- Secrets: `.env` holds real values (gitignored). Never print or paste them.
  One debug step echoed a secret into tool output — rotation of
  UPLOAD_SECRET/N8N_WEBHOOK_SECRET is optional-but-clean (needs redeploy).

## M2b contract (the UI must match this exactly)
- `POST {presignUrl}/` with header `x-api-key: <UPLOAD_SECRET>` →
  `{batch_id, url, fields}`. Fail: 401.
- Multipart POST to `url` with all `fields` + file. Needs: key fixed,
  `Content-Type: text/csv`, 1 byte–50 MB, ≤15 min.
- CSV header + columns exactly:
  `user_id,monthly_income,credit_score,age,employment_status,email`
  lowercase employment labels only: `salaried|self-employed|business`
  (also accepts `self_employed`). income > 0 int; credit 300–900;
  age 18–100; valid email; user_id UUID. Bad rows reject individually
  (first 20 kept in `upload_batches.stats`).
- CORS already whitelists `http://localhost:8000` (bucket + Function URL).
- Check batch: `upload_batches(batch_id)` → `loaded` + counts.

## Suggested M2b scope
Static page on `localhost:8000`: secret input (never logged), file picker,
presign → S3 POST, batch status poll (query `upload_batches` — needs a tiny
read path: direct psql for demo, or extend presign with a GET status route).
No new AWS resources if polling via existing DB access.
