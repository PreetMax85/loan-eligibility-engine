# Loan Eligibility Engine

A serverless loan eligibility engine built with Python 3.12 Lambdas, AWS (ap-south-1), PostgreSQL 18 on RDS, and n8n workflows running in Docker. The system ingests user profiles from CSV files, crawls bank personal loan criteria using Google Gemini, performs two-stage eligibility matching, and delivers top loan recommendations via Amazon SES to verified test aliases.

When a user uploads a CSV:
1. The local UI requests an upload URL from the presign Lambda with an API key header.
2. The presign Lambda returns a scoped S3 presigned POST policy capping file size at 50 MB.
3. The browser POSTs the CSV directly to S3 without passing bytes through Lambda or API Gateway.
4. S3 `ObjectCreated` triggers the ingest Lambda asynchronously inside the VPC.
5. Ingest reads the S3 CSV in chunks into memory (bounded by the 50 MB upload cap and 512 MB memory), validates rows in Python, and loads them into RDS staging via COPY.
6. An async Lambda destination invokes the notify Lambda, which POSTs the batch ID to the n8n webhook (notify has no DLQ; recovery is `make replay-notify`).
7. Workflow B claims the batch, runs Stage 1 SQL matching, and updates batch stats.
8. Workflow B triggers Workflow C on `http://localhost:5678/webhook/loan-notify` inside Docker, which selects top matches and emails them via SES to verified aliases.

## Architecture

```mermaid
flowchart TD
  subgraph Local["Local Machine"]
    UI["Upload UI (localhost:8000)"]
    Tunnel["ngrok Static Tunnel"]
    subgraph Docker["Docker Compose"]
      N8N["n8n (v2.43.6)"]
      N8NDB[("n8n Postgres 16 (Metadata)")]
      N8N --- N8NDB
    end
  end

  subgraph AWS["AWS (ap-south-1)"]
    PS["Lambda: presign (Function URL)"]
    S3[("S3: loan-eligibility-uploads")]
    DLQ["SQS: IngestDlq"]
    NOT["Lambda: notify (outside VPC)"]

    subgraph VPC["Default VPC"]
      VPCE["S3 Gateway Endpoint"]
      ING["Lambda: ingest (inside VPC)"]
      RDS[("RDS PostgreSQL 18 (loanapp)")]
    end

    SES["Amazon SES (ap-south-1)"]
  end

  subgraph External["External Services"]
    BANKS["Bank Sites (ICICI, Axis, HDFC)"]
    LLM["Google Gemini API"]
  end

  UI -->|1. Request presigned POST| PS
  PS -->|Return POST policy| UI
  UI -->|2. Direct multipart upload| S3
  S3 -->|3. ObjectCreated async| ING
  S3 -.->|Read CSV via Endpoint| VPCE --> ING
  ING -->|COPY + upsert| RDS
  ING -.->|onFailure| DLQ
  ING -->|onSuccess destination| NOT
  NOT -->|4. Webhook via tunnel| Tunnel --> N8N
  N8N <-->|SQL over SSL| RDS
  N8N -->|Daily crawl| BANKS
  N8N -->|Extract criteria & verdicts| LLM
  N8N -->|Send email to verified alias| SES
```

## Repository Layout

```text
.
├── .env.example             # Template for local environment variables
├── Makefile                 # Operational commands (deploy, e2e, test, db-schema, tunnel)
├── serverless.yml           # AWS infrastructure definition (Serverless Framework v3)
├── docker-compose.yml       # Local n8n 2.43.6 and Postgres 16 metadata container
├── package.json             # Pinned serverless and serverless-python-requirements
├── requirements.txt         # Lambda Python dependencies (psycopg[binary])
├── db/
│   └── schema.sql           # PostgreSQL 18 schema (tables, constraints, indices)
├── lambdas/
│   ├── presign/handler.py   # Mint S3 presigned POST URLs with size and key policy
│   ├── ingest/handler.py    # Stream CSV, validate rows, COPY to RDS, upsert
│   └── notify/handler.py    # Async destination handler, POST batch_id to n8n webhook
├── n8n/workflows/
│   ├── workflow-a-loan-discovery.json  # Workflow A: daily bank crawler and LLM extraction
│   ├── workflow-b-matching.json        # Workflow B: Stage 1 SQL and Stage 2 matching
│   └── workflow-c-notify.json          # Workflow C: SES email delivery with alias guard
├── fixtures/                # Cached bank HTML pages for offline crawler runs
│   ├── axis-personal-loan.html
│   ├── hdfc-personal-loan.html
│   └── icici-personal-loan.html
├── tests/
│   └── test_ingest_validate.py  # 20 pure unit tests for header and row validation
└── ui/
    └── index.html           # Local static upload UI
```

## Prerequisites

- Python: 3.12 (verified on 3.12.3)
- Node.js: 20+ (verified on v24.11.0)
- Docker: 24+ and Docker Compose v2 (verified on 29.1.3)
- AWS CLI: v2 (verified on 2.38.1)
- ngrok: v3 (verified on 3.39.10)
- psql: PostgreSQL client 16+ (verified on 16.15 connecting to PostgreSQL 18)

## Setup and Deployment

### 1. AWS IAM User and Profile
Create an IAM user with programmatic access and attach policies for S3, Lambda, RDS, EC2 VPC, SQS, SES, and CloudFormation. Configure the local AWS profile:
```bash
aws configure --profile loan-engine
# Region: ap-south-1, Output: json
```

### 2. Environment Configuration
Copy the template and fill in your values:
```bash
cp .env.example .env
```
Key variables required in `.env`:
- `DB_PASSWORD`: master password for RDS `loanadmin`.
- `MY_IP_CIDR`: your workstation public IP (e.g. `203.0.113.4/32`) for RDS ingress.
- `UPLOAD_SECRET`: random token for presign Lambda header authentication.
- `N8N_ENCRYPTION_KEY`: random 32-character key for n8n credential encryption.
- `N8N_WEBHOOK_SECRET`: shared secret for n8n webhook header `X-Webhook-Secret`.
- `NGROK_DOMAIN`: your static ngrok domain (e.g. `your-domain.ngrok-free.dev` or `https://your-domain.ngrok-free.dev`).
- `VPC_ID`, `SUBNET_1`, `SUBNET_2`, `SUBNET_3`, `ROUTE_TABLE_ID`: default VPC parameters (run `make vpc-info` to query).
- `N8N_DB_VOLUME`: name of Docker volume for n8n metadata (defaults to `n8n-metadata-db`).

### 3. Deploy AWS Infrastructure
Install Node dependencies and deploy the stack:
```bash
npm ci
make deploy
```
Copy `DbEndpoint` and `PresignUrl` from CloudFormation outputs into `.env` (`DB_HOST=<DbEndpoint>`, `DB_PORT=5432`, `DB_NAME=loanapp`, `DB_USER=loanadmin`). Update `window.CONFIG.presignUrl` in `ui/index.html` with your deployed `PresignUrl`.

### 4. Initialize Database Schema
Apply `db/schema.sql` to RDS over SSL:
```bash
make db-schema
```

### 5. SES Verification & IAM Setup
The SES-only IAM user (`loan-engine-n8n-ses`) and the SES identities are created manually in the AWS console, because identity verification requires clicking a verification link sent by email, and the deployment agent's scoped IAM role cannot create IAM users or mint access keys.
1. Open the Amazon SES console in `ap-south-1`.
2. Verify your sender email address.
3. In sandbox mode, verify your test recipient email addresses or aliases.
4. In the IAM console, create an IAM user `loan-engine-n8n-ses` with `ses:SendEmail` permission only, and mint access keys.

### 6. Start n8n and ngrok Tunnel
Start the local n8n container and expose the webhook port:
```bash
make n8n-up
make tunnel
```
Set `N8N_WEBHOOK_URL="https://<YOUR-NGROK-DOMAIN>/webhook/loan-batch"` in `.env`, then redeploy the notify Lambda:
```bash
npx serverless@3 deploy function -f notify
```

### 7. Configure n8n Credentials
Open `http://localhost:5678` in your browser. Create the following credentials:
- `RDS loan app` (Postgres): Host `$DB_HOST`, Database `loanapp`, User `loanadmin`, Password `$DB_PASSWORD`, Port `5432`, SSL `require`, Ignore SSL Issues `true`.
- `Gemini` (Google Gemini(PaLM) Api): API Key from Google AI Studio.
- `Loan webhook secret` (Header Auth): Name `X-Webhook-Secret`, Value matching `$N8N_WEBHOOK_SECRET`.
- `AWS SES` (AWS): Access Key ID and Secret Access Key from `loan-engine-n8n-ses`, Region `ap-south-1`.

### 8. Import and Activate Workflows
1. Import `n8n/workflows/workflow-a-loan-discovery.json`:
   - Attach `RDS loan app` to Postgres nodes (`Check change`, `Touch seen`, `Upsert products`).
   - Attach `Gemini` to `Google Gemini`.
   - Publish the workflow. Run manually to seed the 3 loan products.
2. Import `n8n/workflows/workflow-b-matching.json`:
   - Attach `RDS loan app` to all Postgres nodes.
   - Attach `Gemini` to `Gemini buckets` and `Gemini sampler`.
   - Attach `Loan webhook secret` to `Loan batch webhook` and `Trigger Workflow C`.
   - Publish the workflow.
3. Import `n8n/workflows/workflow-c-notify.json`:
   - Attach `RDS loan app` to all Postgres nodes.
   - Attach `Loan webhook secret` to `Loan notify webhook`.
   - In `Config` node, set `SENDER`, `ALIAS_LOCAL`, `ALIAS_TAGS`, `REGION` (`ap-south-1`).
   - Attach `AWS SES` to `Send via SES`.
   - Publish the workflow.

### 9. Upload and Verification
Serve the upload page:
```bash
make ui
```
Open `http://localhost:8000`, paste your `UPLOAD_SECRET`, select `data/users.csv`, and click Upload.
Expected live result:
- S3 upload returns HTTP 204.
- Ingest Lambda completes in ~2 seconds (10,000 rows loaded, 0 rejected).
- Workflow B completes matching in ~1-4 seconds (16,778 matches).
- Workflow C delivers emails for top matches to verified test aliases.

## Design Decisions

### Ingestion Pipeline
- Presigned POST straight to S3: Lambda never buffers file bytes. This avoids the 6 MB Lambda payload limit and the 10 MB API Gateway limit.
- POST policy: Enforces key `uploads/{batch_id}.csv`, `Content-Type: text/csv`, and a 50 MB size ceiling with a 15-minute expiration.
- Buffered Ingest + COPY: Ingest reads chunks off the wire into memory (bounded by the 50 MB presign cap and 512 MB Lambda memory), validates rows in pure Python, and writes into a temporary staging table via `COPY stg_users FROM STDIN`. True streaming without in-memory buffering is the production scale path.
- Set-based upsert: `INSERT INTO users ... SELECT ... FROM stg_users ON CONFLICT (user_id) DO UPDATE ...`. User re-uploads update `upload_batch_id`.
- Idempotency: `upload_batches` tracks batch status (`loading`, `loaded`, `matching`, `matched`, `notified`, `failed`). Redelivered S3 events exit quietly.
- Why not API Gateway: API Gateway adds unnecessary cost, enforces a 10 MB limit, and requires buffering payloads in memory.

### n8n Workflow Design

| Workflow | Node Count | Key Nodes | Responsibility |
|---|---|---|---|
| A: Loan Discovery | 26 regular, 8 stickies | Schedule, Fetch page, Trim page, Hash, Check change, Gemini Chain, Validate products, Upsert products | Daily crawl of bank sites, change detection, schema extraction, validation, upsert |
| B: Matching Pipeline | 48 regular, 5 stickies | Webhook, Validate batch, Respond accepted, Claim batch, Stage 1 SQL, Cache hits, Bucket loop, Final gate, Trigger C | Idempotent claim, set-based matching, Stage 2 LLM bucketing, audit stats, trigger C (calls http://localhost:5678/webhook/loan-notify inside Docker) |
| C: Notification Delivery | 22 regular, 5 stickies | Webhook, Respond accepted, Claim batch, Select recipients, Build emails, Guard aliases, Send via SES, Mark notified | Select top-3 matches, cap to DEMO_LIMIT, rewrite to verified aliases, send SES email |

### Crawling Strategy
- 3 bank sources: ICICI Bank, Axis Bank, and HDFC Bank personal loan pages.
- Why not aggregators: Aggregator terms of service prohibit scrapers, implement aggressive anti-bot blocking, and omit verifiable minimum credit and income thresholds.
- Canonical endpoints: URLs point to verified final targets (`https://www.icici.bank.in/...`, `https://www.axis.bank.in/...`, `https://www.hdfc.bank.in/...`). `www.hdfcbank.com` is avoided because it triggers Cloudflare 403 blocks.
- Trimming and hashing: HTML strips scripts, styles, SVGs, nav, headers, and footers while preserving schema JSON. SHA-256 hashes skip LLM calls on unchanged pages.
- Strict JSON schema: Structured Output Parser enforces typed keys (`min_income`, `min_credit_score`, `min_age`, `max_age`, `allowed_employment`, `conditional_rules`, `unverifiable_criteria`).
- Range validation: Code node enforces rate between 1% and 60%, credit score between 300 and 900, age between 18 and 100, and employment status enum.
- Offline fixtures: Checked-in HTML snapshots in `fixtures/` mounted read-only for offline evaluation.

### Optimization Treasure Hunt
The pipeline filters pairs in progressive stages. Each stage only removes pairs, never adds.

```text
30,000 Total Pairs (10,000 Users × 3 Products)
        │
        ▼  Stage 1: Set-based SQL Filter (Income, Credit, Age, Employment)
16,778 Confirmed Matches (0 Candidates, 13,222 Disqualified)
        │
        ▼  Stage 2: LLM Evaluation (Only for products with conditional_rules)
16,778 Confirmed Final Matches (0 LLM Calls needed)
        │
        ▼  Stage 3: Notification Selection (Top 3 per user, DEMO_LIMIT=2)
6 Recommended Loan Options Delivered across 2 Users
```

Funnel numbers from live `upload_batches.stats` (Batch `1b515425-0cda-4135-a68d-1767f934cdd8`):

| Metric | Recorded Value | Notes |
|---|---|---|
| `pairs_total` | 30,000 | 10,000 users × 3 active loan products |
| `after_stage1` | 16,778 | Verified matches after single SQL join |
| `candidates` | 0 | Pairs requiring Stage 2 conditional evaluation |
| `buckets` | 0 | Unique profile buckets generated |
| `llm_calls` | 0 | Zero calls needed because `conditional_rules` was null |
| `confirmed_final` | 16,778 | Final confirmed match rows |
| `elapsed_ms` | 961 | Matching execution time in Postgres |

Stage 2 behavior:
- Stage 2 executes only when a loan product has non-null `conditional_rules` (prose criteria that relational columns cannot express).
- For the three crawled bank products, all stated criteria mapped into numeric columns (`min_income`, `min_credit_score`, `min_age`, `max_age`, `allowed_employment`) or `unverifiable_criteria` (tenure, city, work experience).
- As a result, `conditional_rules` was null on all three products, candidate count was 0, and Stage 2 skipped LLM calls entirely.
- In synthetic test runs with prose rules enabled, Stage 2 groups users into profile buckets (income/10k, credit/25, age/5, employment), checks `llm_verdicts` cache, and queries Gemini only for uncached buckets, achieving >80% agreement with per-user verdicts.

Cost comparison:
- Naive approach: 10,000 users × 3 products = 30,000 LLM calls per upload batch. At $0.0005 per call, this costs $15 per batch and takes several hours.
- Pipeline approach: Stage 1 SQL eliminates 13,222 non-qualifying pairs in under 1 second at $0 LLM cost. Stage 2 caches verdicts by bucket, keeping LLM calls to zero for standard products and under 60 calls for products with conditional rules.

### Security Controls
- Secrets management: No credentials committed to git. `.env` is gitignored. Sensitive variables are injected via `${env:}` environment variables at deploy time.
- Presigned POST conditions: Restricted to `uploads/{batch_id}.csv`, content type `text/csv`, and 50 MB maximum length.
- Header authentication: Shared secret header `x-api-key` on presign Lambda Function URL; `X-Webhook-Secret` on n8n webhooks.
- SES sandbox alias guard: Guard aliases node strictly enforces recipient rewriting to verified `ALIAS_LOCAL+tag@gmail.com` addresses. Any attempt to email a raw CSV address aborts execution.
- Scoped IAM permissions: `PresignRole` permits `s3:PutObject` under `uploads/*` only. `IngestRole` permits `s3:GetObject`, `sqs:SendMessage` to DLQ, and `lambda:InvokeFunction` to notify. `NotifyRole` permits CloudWatch logging only. `loan-engine-n8n-ses` permits `ses:SendEmail` only.

### Failure Handling
- SQS DLQ: `loan-eligibility-engine-dev-IngestDlq` catches failed S3 ingest events after Lambda retry exhaustion. Message retention is 14 days. Notify Lambda has no failure destination/DLQ; failed webhook calls exhaust retries to CloudWatch logs and are recovered via `make replay-notify BATCH=<uuid>`.
- Webhook failure recovery: If n8n or the ngrok tunnel is down when ingest completes, replay the notification using:
  ```bash
  make replay-notify BATCH=<uuid>
  ```
- Stuck-batch recovery:
  - If a batch is stuck in `loading` after an abrupt interruption:
    ```sql
    UPDATE upload_batches SET status = 'failed', error = 'manual reset' WHERE batch_id = '<uuid>' AND status = 'loading';
    ```
  - If a batch is stuck in `matching`:
    ```sql
    UPDATE upload_batches SET status = 'loaded', error = 'manual reset' WHERE batch_id = '<uuid>' AND status = 'matching';
    ```
    Then re-invoke via `make replay-notify BATCH=<uuid>`.

### Cost and Sizing
- RDS: `db.t4g.micro` running PostgreSQL 18 fits within the AWS 750-hour free tier for `ap-south-1`.
- Lambda memory and duration: Ingest runs with 512 MB and finishes 10,000 rows in ~2 seconds, well within free tier compute allocations.
- VPC S3 Gateway Endpoint: Route table entry is free and avoids the need for a paid NAT Gateway ($32 per month).
- Account concurrency: Account limit is 10 concurrent executions in `ap-south-1`. Operational pattern uses single-flight uploads to avoid concurrency throttling.
- Single database connection per container: Ingest Lambda reuses a single module-level connection with `autocommit=True`, avoiding the cost of RDS Proxy ($15 per month).
- ngrok static domain: Free tier bandwidth limit is 1 GB per month. Webhook payloads are under 100 bytes, consuming under 1 MB across test cycles.

## Testing

Run unit tests:
```bash
make test
```
Result: 20/20 pure ingest and presign unit tests passed in 0.04s. Tests cover header parsing with BOM, quoted fields with commas or newlines, column reordering, unmapped columns, bad UUIDs, non-positive income, credit score bounds, age bounds, employment status normalization, email formatting, column count guards, and presign fail-closed auth.

Integration test:
```bash
make e2e
```
Executes the presign request, uploads `data/users.csv`, and polls `upload_batches` until `loaded`.

Static analysis and security audits:
- `ruff check .`: All checks passed, 0 lint errors.
- `bandit -r lambdas/`: 0 security issues identified across 315 lines of Lambda code.
- `pip-audit`: No known vulnerabilities found in installed dependencies.
- `gitleaks detect --source . -v`: 44 commits scanned on `main`, 0 leaks found.

## Known Limitations

- **Stuck-batch recovery after crash**: If an ingest Lambda execution crashes mid-load, the batch status remains `loading`. Retried events treat it as already processing, requiring manual recovery SQL (`UPDATE upload_batches SET status = 'failed' WHERE batch_id = '...'`) before re-upload.
- **Workflow C status stamping**: Workflow C claims the batch and marks status `notified` at the beginning of the run. A downstream failure (e.g., SES failure) leaves the batch marked `notified` or flips to `failed`; re-running requires resetting status to `matched`.
- **Crawler product deactivation**: Workflow A autonomously discovers and updates active products, but does not deactivate or prune obsolete products if a lender removes a loan offering (`is_active` remains `true`).
- **Stage 2 LLM bucketing path**: Evaluates products only when `conditional_rules` is non-null. For the crawled bank websites, all eligibility criteria were captured in relational columns, meaning Stage 2 exercised zero pairs in live runs.
- **Lambda concurrency**: Concurrency is unreserved because the AWS account concurrency ceiling is 10. Operations rely on single-flight execution.
- **Presign Function URL authorization**: Uses an application-level header check (`x-api-key`) with constant-time `hmac.compare_digest` rather than IAM SigV4 or Cognito user pool authorization.
- **In-memory buffering during ingest**: File bytes are buffered in Lambda memory up to the 50 MB presign cap before parsing; full streaming without memory buffering is the production scale path.
- **Notify Lambda DLQ**: The notify Lambda has no dead-letter queue or failure destination; failed webhook deliveries exhaust retries to CloudWatch logs and require replay via `make replay-notify`.

## Use of AI Coding Tools

Coding agents generated implementation code under a constrained `AGENTS.md` specifying architectural boundaries, typed Python conventions, and minimal changes. I defined and documented all technical decisions in `docs/DECISIONS.md`, reviewed every diff, conducted secondary model code reviews, and verified system behavior against live AWS and n8n runs. I can explain the mechanics and trade-offs of every component in this repository.
