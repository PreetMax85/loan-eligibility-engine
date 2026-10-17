# ARCHITECTURE

Status: Complete and verified against live deployment.

## 1. Goal

CSV of users goes in. Matches against crawled loan products come out. Matched users get an email (to test aliases only). All business logic runs in n8n. AWS does ingestion and email only.

Data facts (profiled from users.csv): 10,000 rows, 7 columns (user_id, name, email, monthly_income, credit_score, employment_status, age). user_id unique. Only 2,632 distinct emails. Income 25,000 to 150,000. Credit 650 to 800. Age 22 to 50. Employment: Salaried, Self-Employed, Business. No blanks.

## 2. Components

```mermaid
flowchart LR
  UI[Upload UI] -->|1 request upload| PS[Lambda presign]
  PS -->|presigned POST| UI
  UI -->|2 upload CSV| S3[(S3 uploads/)]
  S3 -->|3 ObjectCreated| ING[Lambda ingest, in VPC]
  ING -->|COPY + upsert| RDS[(RDS Postgres)]
  ING -->|onSuccess destination| NOT[Lambda notify-n8n]
  ING -.->|onFailure| DLQ[SQS DLQ]
  NOT -->|4 webhook via tunnel| N8N
  N8N <-->|SQL over SSL| RDS
  N8N -->|crawl daily| WEB[Loan sites]
  N8N -->|extract / judge| LLM[LLM API]
  N8N -->|send| SES[SES ap-south-1]
  N8N --- N8NDB[(n8n Postgres, Docker)]
```

| Piece | Runs where | Job |
|---|---|---|
| UI | Local static page (D6) | Ask for upload URL, POST file to S3 |
| presign Lambda | AWS, outside VPC | Mint presigned POST. Never touches DB or file bytes |
| S3 bucket | AWS | Receives CSV. Lifecycle: abort incomplete uploads, expire objects after 7 days |
| ingest Lambda | AWS, in default VPC | Stream CSV, validate, bulk load to RDS, record batch stats |
| notify-n8n Lambda | AWS, outside VPC | POST webhook to n8n. Triggered by ingest success destination |
| RDS Postgres | AWS, ap-south-1 | App data. Public, SG locked to my IP + Lambda SG, SSL forced |
| n8n + its own Postgres | Docker Compose, laptop | Workflows A, B, C. n8n metadata DB is separate from RDS |
| Tunnel | Laptop | Gives AWS a public URL for the n8n webhook (D2) |
| SES | AWS, ap-south-1 | Sends email. Sandbox: sender and each recipient alias verified |

## 3. End-to-end flow

1. UI calls presign Lambda (shared-secret header). It generates batch_id (UUID) and returns a presigned POST for key `uploads/{batch_id}.csv`. Policy conditions: key fixed, content-type text/csv, content-length-range (cap 50 MB), expiry 15 min.
2. Browser POSTs the file straight to S3. No bytes pass through Lambda or API Gateway (avoids the 6 MB / 10 MB limits).
3. S3 ObjectCreated (prefix `uploads/`, suffix `.csv`) invokes ingest asynchronously.
4. ingest claims the batch, reads chunks off the wire into memory (bounded by the 50 MB presign cap and 512 MB Lambda memory), validates each row in Python, COPYs good rows into a temp staging table (`stg_users`), upserts into `users` with the batch_id, updates `upload_batches`. Returns `{batch_id, loaded, rejected}`. True streaming without in-memory buffering is the production scale path.
5. On success, Lambda destinations invoke notify-n8n with that result. It POSTs `{batch_id}` to the n8n webhook with a header secret (notify has no DLQ; recovery is `make replay-notify`).
6. Workflow B matches users of that batch. When done it triggers Workflow C on `http://localhost:5678/webhook/loan-notify` directly inside Docker.
7. Workflow C emails matched users (test aliases only) through the SES node.
8. Workflow A runs on its own daily schedule and keeps `loan_products` fresh.

Why ingest sits in a VPC and notify-n8n does not: RDS is locked by security group. A Lambda outside the VPC has no fixed IP, so it cannot be allowed in. A Lambda inside a VPC has no internet without a NAT gateway (paid). Splitting the jobs removes the need for NAT: ingest talks to RDS and S3 (S3 gateway endpoint, free), and the Lambda service itself invokes notify-n8n through the success destination. Verified: destination from an S3-triggered async invoke to notify Lambda via Serverless v3 destinations.

## 4. Data model

```sql
CREATE TABLE upload_batches (
  batch_id      uuid PRIMARY KEY,
  s3_key        text NOT NULL,
  status        text NOT NULL DEFAULT 'loading'
    CHECK (status IN ('loading','loaded','matching','matched','notified','failed')),
  rows_total    int, rows_loaded int, rows_rejected int,
  stats         jsonb,              -- pairs per stage, LLM calls, timings
  error         text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  user_id           uuid PRIMARY KEY,
  name              text NOT NULL,
  email             text NOT NULL,   -- NOT unique: 10,000 rows share 2,632 emails
  monthly_income    integer  NOT NULL CHECK (monthly_income >= 0),
  credit_score      smallint NOT NULL CHECK (credit_score BETWEEN 300 AND 900),
  employment_status text NOT NULL
    CHECK (employment_status IN ('Salaried','Self-Employed','Business')),
  age               smallint NOT NULL CHECK (age BETWEEN 18 AND 100),
  upload_batch_id   uuid NOT NULL REFERENCES upload_batches(batch_id),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX users_batch_idx ON users(upload_batch_id);

CREATE TABLE loan_products (
  product_id            bigserial PRIMARY KEY,
  lender                text NOT NULL,
  product_name          text NOT NULL,
  source_url            text NOT NULL,
  interest_rate_min     numeric(5,2),
  interest_rate_max     numeric(5,2),
  min_income            integer  NOT NULL DEFAULT 0,
  min_credit_score      smallint NOT NULL DEFAULT 0,
  min_age               smallint NOT NULL DEFAULT 18,
  max_age               smallint NOT NULL DEFAULT 100,
  allowed_employment    text[],        -- NULL = any
  conditional_rules     text,          -- prose rule the columns cannot express (LLM stage)
  unverifiable_criteria text,          -- needs data we lack (city, tenure, bank): never guessed
  raw_criteria          text,
  content_hash          text NOT NULL,
  is_active             boolean NOT NULL DEFAULT true,
  last_seen_at          timestamptz,
  UNIQUE (lender, product_name)
);

CREATE TABLE matches (
  match_id    bigserial PRIMARY KEY,
  user_id     uuid   NOT NULL REFERENCES users(user_id),
  product_id  bigint NOT NULL REFERENCES loan_products(product_id),
  batch_id    uuid   NOT NULL REFERENCES upload_batches(batch_id),
  status      text   NOT NULL DEFAULT 'confirmed'
    CHECK (status IN ('candidate','confirmed')),
  notified_at timestamptz,
  UNIQUE (user_id, product_id)         -- makes webhook retries safe
);

CREATE TABLE llm_verdicts (            -- cache for stage 2
  product_id   bigint NOT NULL,
  content_hash text   NOT NULL,
  bucket_key   text   NOT NULL,
  verdict      boolean NOT NULL,
  PRIMARY KEY (product_id, content_hash, bucket_key)
);
```

Re-upload rule: upsert on user_id moves the user to the newest batch, so they count as "new" for matching again. Existing matches are kept (DO NOTHING), so nobody is emailed twice for the same product.

## 5. Matching pipeline (Optimization Treasure Hunt)

Rule: each stage may only remove pairs, never add. Stage 1 is a superset filter so no true match is lost.

| Stage | Where | What | Pairs |
|---|---|---|---|
| 0 | Crawl time (Workflow A) | LLM turns messy criteria text into columns ONCE per product, not per user | cost scales with products |
| 1 | One SQL statement | Hard rules: income, credit, age, employment | all pairs, DB-side, set-based |
| 2 | n8n + LLM | Only products with `conditional_rules`, judged per profile bucket, cached | tiny residual |
| 3 | SQL in Workflow C | Top N products per user (TOP_N, default 3) by lowest interest rate | keeps email readable |

Stage 1:

```sql
INSERT INTO matches (user_id, product_id, batch_id, status)
SELECT u.user_id, p.product_id, u.upload_batch_id,
       CASE WHEN p.conditional_rules IS NULL THEN 'confirmed' ELSE 'candidate' END
FROM users u
JOIN loan_products p
  ON  p.is_active
  AND u.monthly_income >= p.min_income
  AND u.credit_score   >= p.min_credit_score
  AND u.age BETWEEN p.min_age AND p.max_age
  AND (p.allowed_employment IS NULL OR u.employment_status = ANY(p.allowed_employment))
WHERE u.upload_batch_id = $1
ON CONFLICT (user_id, product_id) DO NOTHING;
```

Stage 2: only `candidate` rows. Users collapse into buckets (income band 10k, credit band 25, age band 5, employment). One LLM verdict per (product, content_hash, bucket), stored in `llm_verdicts`, batched many buckets per call. Candidates become `confirmed` or are deleted.

Honest limits:
- Users have only 6 fields. Criteria about city, job tenure or bank account cannot be checked. They go in `unverifiable_criteria` and appear in the email as "subject to lender verification". The LLM never guesses them.
- A bucket can straddle a threshold. Stage 1 already enforces exact numeric thresholds, so stage 2 only handles prose rules. Plan: compare bucket verdicts to exact per-user verdicts on a 50-user sample and report agreement.
- If the crawled sites contain no conditional rules, stage 2 does nothing and we say so.
- Metrics per run go into `upload_batches.stats`: total pairs (users x products), after stage 1, LLM candidates, LLM calls, final. These are the numbers for the video and the README.

## 6. Workflows

Workflow A, crawler (cron daily): list of 2 to 3 sites (D4) > HTTP Request > hash page text, skip if unchanged > trim HTML > LLM extract to a strict JSON schema > Code node validation (types, ranges, employment enum) > upsert `loan_products` by (lender, product_name). Cached HTML fixtures in the repo for demo day in case a site blocks bots.

Workflow B, matching (Webhook, header auth): set batch `matching` > fetch the batch's users summary (count, min and max values) > fetch all active products with criteria (the assignment's two fetch steps, kept as visible nodes) > stage 1 SQL > read stage-2 candidates > bucket, check cache, LLM for misses > confirm or delete > write `stats` > set `matched` > call Workflow C. Users are not pulled into n8n row by row: 10,000 items against dozens of products is slow, so the join runs in Postgres and n8n handles the small residual.

Workflow C, notify: read confirmed, un-notified matches for the batch, top TOP_N per user > cap to DEMO_LIMIT users > rewrite recipient to `abcd+N@gmail.com` (never the CSV address) > build email from a template > SES node > set `notified_at`, batch `notified`. Errors per user are logged and skipped, not fatal.

## 7. Security

| Risk | Control |
|---|---|
| Anyone mints upload URLs | Shared-secret header on presign (demo-level). Prod: Cognito or API key |
| Oversized or wrong file | Presigned POST conditions: size cap, content-type, fixed key |
| Overwrite other keys | Key generated server-side, prefix `uploads/` only |
| Fake webhook calls to n8n | Header auth secret, n8n Webhook node |
| n8n editor exposed by tunnel | n8n owner login on, tunnel stopped after demo |
| DB exposed | SSL forced, SG allows only my IP and the ingest Lambda SG |
| Secrets | Deploy-time `${env:...}` into Lambda env, never in repo. IAM user for n8n created in console with ses:SendEmail only |
| Malformed or hostile CSV | Per-row validation, rejected rows counted, row cap, size cap, UTF-8 check |

Prod path: private RDS + SSM port forwarding, RDS Proxy, Cognito, queue between S3 and ingest.

## 8. Failure modes

| What breaks | Effect | Handling |
|---|---|---|
| S3 event delivered twice or Lambda retries | Duplicate load | Batch claim checks status: `loading`/`loaded` exits quiet (redelivery), `failed` reprocesses (retry). Upsert is idempotent |
| n8n or tunnel is down | Webhook fails | Notify has no DLQ; Lambda retries, fails to CloudWatch. Batch stays `loaded`. Replay with `make replay-notify BATCH=<uuid>` |
| Webhook delivered twice | Duplicate matches | UNIQUE (user_id, product_id), DO NOTHING |
| Home IP changes | n8n cannot reach RDS | Update the SG rule. Checklist item before demo |
| Tunnel URL changes (quick tunnels) | Lambda posts to dead URL | Static domain (D2) or update Lambda env |
| Crawled site changes layout | Extraction fails validation | Row rejected, last good product kept, run logged |
| SES still sandboxed | Unverified recipient rejected | Verify sender and every alias in ap-south-1 |
| CSV far larger than 10k rows | Lambda 15 min timeout | Scale path: split by byte range, fan out via SQS, or Glue. Not built |

### Stuck-batch recovery

When abnormal interruptions occur (Lambda OOM/timeout, n8n crash, or network severance), a batch can become stuck in a transitional status (`loading` or `matching`):

1. **Stuck in `loading`** (ingest died before setting `loaded` or `failed`):
   Ingest only reprocesses existing batches if status is `failed` (see section 4). Mark it `failed` so S3 retry or re-upload can proceed:
   ```sql
   UPDATE upload_batches
   SET status = 'failed', error = 'manual recovery: stuck in loading'
   WHERE batch_id = '<uuid>' AND status = 'loading';
   ```

2. **Stuck in `matching` or notify dropped** (n8n was offline or matching aborted):
   Reset status back to `loaded` and re-invoke the notify Lambda:
   ```sql
   UPDATE upload_batches
   SET status = 'loaded', error = 'manual recovery: reset to loaded'
   WHERE batch_id = '<uuid>' AND status = 'matching';
   ```
   Then trigger the notify Lambda using the destination payload shape:
   ```bash
   make replay-notify BATCH=<uuid>
   ```


## 9. Decisions

- D1 Presign endpoint: Lambda Function URL + shared secret. DECIDED.
- D2 Tunnel: ngrok free static domain. DECIDED. VERIFIED 2026-10-15: free-plan static domain served the n8n login end-to-end.
- D3 DB driver: psycopg 3 binary with COPY. DECIDED. Fallback: pg8000.
- D4 Crawl sites: DECIDED (M3): ICICI https://www.icici.bank.in/personal-banking/loans/personal-loan, Axis https://www.axis.bank.in/loans/personal-loan, HDFC https://www.hdfc.bank.in/personal-loan. Final URLs after redirect, robots verified on the final hosts. Never www.hdfcbank.com (Cloudflare 403). Aggregators rejected: terms forbid scrapers, no numeric thresholds. See DECISIONS.md 19.
- D5 LLM in n8n: DECIDED for testing. Gemini free-tier API key through the n8n Gemini chat model node. Swap the model sub-node to xAI Grok on rate limits. Claude later if needed. Google AI Pro does not include API credits.
- D6 UI: local static page. DECIDED.

serverless.yml scope: S3 bucket with CORS and lifecycle, 3 Lambdas, RDS instance and security groups, S3 gateway endpoint, SQS DLQ, and IAM roles. Note: SES email identities and the `loan-engine-n8n-ses` IAM user are created manually in the AWS console, because SES verification requires clicking an emailed verification link and the deployment agent's scoped IAM permissions cannot create IAM users or access keys.

VERIFIED 2026-10-15: default VPC vpc-00856f7d310d879a6 exists (3 subnets across 1a/1b/1c); the S3 gateway endpoint attaches to main route table rtb-053632bd8e06da3c1; Lambda destination setup in Serverless v3 and n8n LangChain nodes verified live.