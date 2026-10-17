# DECISIONS

Design decisions and trade-offs. For each decision: what was chosen, why, what was rejected, where it fails.

## 1. Python 3.12 for Lambdas
- Why: faster to debug and more help available than Go. The Lambda code is small, so speed is irrelevant.
- Rejected: Go (faster cold start, single binary). Not worth the learning cost in a timed build.
- Fails when: a compiled dependency (psycopg binary) must be packaged for Lambda's Linux. Fallback: pg8000.

## 2. Serverless Framework v3, pinned
- Why: the assignment asks for `serverless.yml`. v3 is MIT and needs no login, so a reviewer can run it.
- Rejected: SAM and SST (not what was asked). v4 (needs account auth and license terms).
- Fails when: v3 is out of active development. Acceptable for a short project.

## 3. Presigned POST straight to S3
- Why: bytes never touch Lambda or API Gateway, which avoids the 6 MB and 10 MB limits the assignment hints at. POST policy can enforce key, content type and a size cap. PUT cannot cap size.
- Rejected: upload through API Gateway and Lambda. Presigned PUT. Multipart (single POST up to 5 GB is plenty for this data).
- Fails when: file is multi-GB or the connection is slow. Scale path: multipart upload with resume.

## 4. S3 event invokes ingest directly, with a DLQ
- Why: fewer moving parts. Async invocation retries by default. Failures land in an SQS DLQ.
- Rejected: SQS between S3 and Lambda (adds buffering and batching we do not need at 10k rows).
- Fails when: bursts of many files. Scale path: SQS buffer plus reserved concurrency.

## 5. Ingest in the VPC, webhook sender outside it
- Why: RDS is locked by security group, so ingest needs a fixed network path to it. A VPC Lambda has no internet without a paid NAT gateway. So ingest does DB work and its success destination invokes a separate Lambda that calls the n8n webhook.
- Rejected: one Lambda with NAT (cost). Open RDS to the world (insecure).
- Fails when: destination config does not behave as expected (VERIFY early). Fallback: n8n polls `upload_batches` for status `loaded`.

## 6. Public RDS, locked to my IP and the Lambda SG, SSL forced, no RDS Proxy
- Why: n8n runs on my laptop and must reach RDS. Locked SG plus forced SSL is acceptable for a demo. Proxy bills per vCPU-hour, which fights the free budget.
- Rejected: private RDS plus SSM tunnel (more setup, documented as the prod path). RDS Proxy.
- Fails when: my home IP changes. Fix: update the SG rule. Many concurrent Lambdas could exhaust connections, so: pool of 1 to 2 outside the handler, reserved concurrency cap.

## 7. psycopg 3, COPY into a staging table, then upsert
- Why: COPY is the fastest bulk path in Postgres. S3 bytes are read in chunks into memory (bounded by the 50 MB presign cap and 512 MB memory), validated in Python, and loaded into staging. True streaming without buffering is the production scale path.
- Rejected: row-by-row inserts (slow). pg8000 (fine, slower bulk).
- Fails when: rows violate a constraint inside COPY. We validate in Python first and count rejects.

## 8. Schema choices
- `user_id` primary key. `email` NOT unique (data has 10,000 rows but 2,632 distinct emails).
- `employment_status` CHECK of 3 values: a typo fails loudly instead of silently never matching.
- `upload_batch_id` on users, plus an `upload_batches` table: this is how "newly added users" is defined, and it gives retries and status.
- Rejected for "new users": `created_at` window (breaks on overlapping uploads), `processed` flag (breaks on reprocess).
- Fails when: a new employment value appears in a future file. It is rejected and counted.

## 9. Idempotency
- Ingest claims a batch with a conditional insert. Retried events do not reload.
- `matches` has UNIQUE (user_id, product_id). A duplicate webhook cannot duplicate matches or emails.
- Fails when: a batch is stuck in `loading` after a crash. Manual reset to `failed`, then retry.

## 10. n8n single instance, Postgres metadata, volume, key backup
- Why: 72 hours. Queue mode needs Redis and workers.
- Rejected: queue mode. SQLite (default, weak, and breaks on some modes).
- Fails when: the container restarts without the volume or the encryption key. Credentials are lost. Back up the key on day one.

## 11. ngrok static domain tunnel, header-auth webhook
- Why: AWS must reach n8n on my laptop. A stable URL avoids rewriting Lambda config on every restart.
- Rejected: cloudflared quick tunnel (URL changes). Hosting n8n on EC2 (cost and time).
- Fails when: the tunnel is down at demo time, or free plan terms changed (VERIFY). The editor is also exposed, so n8n login stays on and the tunnel is stopped after the demo.

## 12. Crawler: HTTP first, hash skip, strict JSON, fixtures
- Why: calling the site directly is cheaper and more stable than a browser. Hashing page text skips unchanged pages, so the LLM is not called for nothing. A strict schema plus code validation stops LLM filler from reaching Postgres.
- Rejected: Firecrawl (paid at scale), full browser (only needed against anti-bot).
- Fails when: a site blocks bots or changes layout. Handling: keep last good product, log the run, use cached HTML fixtures for the demo.
- D4 OPEN: which 2 to 3 sites. A good set is one bank page, one comparison site (one page lists many lenders), and one fixture.
## 13. Matching pipeline
- Rule: each stage only removes pairs, never adds. Stage 1 is a superset filter, so no true match is lost.
- Stage 0: LLM extracts criteria once per product at crawl time. Stage 1: one SQL join for hard rules. Stage 2: LLM only for prose rules, per user bucket, cached. Stage 3: top N per user.
- Fields we do not have (city, tenure, bank account) are never guessed. They show in the email as "subject to lender verification".
- Rejected: LLM on every user-product pair (about 300,000 calls for 10,000 users and 30 products). Pulling all users into n8n items.
- Fails when: a bucket straddles a threshold. We sample 50 users and compare bucket verdicts to per-user verdicts. If no product has prose rules, stage 2 is empty and we say so.

## 14. SES sandbox, alias rewrite
- Why: assignment forbids emailing CSV addresses. We send only to verified test aliases.
- Rejected: requesting production access (days, opaque rejections, not needed).
- Fails when: an alias or the sender is not verified in ap-south-1 (identities are per region). Sandbox also caps sending rate.

## 15. LLM provider: Gemini free tier first
- Why: Google AI Pro does not include API credits, but the AI Studio free tier gives a key with modest limits. n8n model sub-nodes make the provider swappable.
- Plan: Gemini for testing, xAI Grok on rate limits, Claude only if needed. Do not send secrets. Prompts contain public pages and synthetic users only.
- Fails when: free-tier rate limits hit during the demo. Mitigation: cache verdicts, run the demo on cached results, keep a second provider configured.

## 16. Coding agent tooling and AWS access
- Choice: the agent gets a scoped IAM profile (`loan-engine`) and uses the AWS CLI and `serverless` in the shell. No AWS MCP. Context7 with pinned versions. `n8n-io/skills` from M3. OpenCode version frozen during the build.
- Why: an MCP runs on the same credentials, so it adds exposure without adding ability. Creating resources only through `serverless.yml` keeps infra reproducible and reviewable.
- Rejected: admin or root keys (one mistake or one bad tool can do anything). AWS MCP with write access. Many skills at once (several sources report token burn and runaway runs).
- Fails when: the agent deploys something billable. Handling: it asks before deploy, remove and delete. Budget alert. Access key deleted after submission.

## 17. M2b upload UI + e2e notes (differed from plan)- `make e2e` converts `data/users.csv` (7 cols, has `name`) to the 6-col
  presign contract in the recipe (drop `name`, reorder, lowercase
  employment). Why: ingest `_validate` takes exactly 6 cols and derives
  `name` from the email local-part; converting in make avoids touching the
  Lambdas (no redeploy). Revisit when M2b sends a real `name` column.
- `ui`/`e2e` are `.PHONY`: the `ui/` directory now exists, so bare targets
  would no-op without it.
- S3 upload builds curl argv exactly (python subprocess), not shell `eval`:
  eval mangled a presigned field and the first live run got S3 403.
- Notify failure is isolated, not DLQ'd: with the placeholder webhook URL,
  notify raises and async-retries while ingest stays `loaded` and IngestDlq
  stays empty (the DLQ is ingest's `onFailure` only; notify has no failure
  destination, so its retries exhaust and drop).

## 18. M2c matching + notify notes (differed from plan)
- B calls C over http://localhost:5678/webhook/loan-notify inside the Docker container (HTTP Request node), not
  Execute Workflow: cross-workflow node only runs same-workflow subsheets.
  Same header-auth credential reused, so no secret in the repo JSON.
- Repo JSONs are credential-id-free by design (importable anywhere);
  credential ids are linked post-import via API/CLI. GET /workflows strips
  credentials, so sync scripts must re-inject stored ids on every PUT or the
  publish wipes them and activation fails validation.
- Postgres executeQuery reads params from `options.queryReplacement`, NOT a
  top-level `queryParams` field (v2.7 source). A `queryParams` key is silently
  ignored -> `there is no parameter $1`.
- If v2.3: number ops are `gt/lt/gte/lte` (UI label "larger" = `gt`);
  boolean `operation` must be the string `'true'`/`'false'`. count(*) arrives
  as string, so compare `Number($json.count)` with `gt 0`.
- RDS credential uses ssl=require + allowUnauthorizedCerts (== psql
  sslmode=require: encrypted, no chain verify; the container cannot verify
  the RDS chain). Demo-acceptable: SG-locked, SSL-forced.
- SES node: resource `email` (not `message`), body param is `body` (not
  `email`), toAddresses takes an array expression. Verified to
  InvalidClientTokenId on the dummy key: shape correct, send pending IAM key.
- Until the SES key lands, B returns 500 AFTER Set matched (C fails at
  Send). `make match` asserts on the poll, not the curl status.
- TEST products/matches verified then deleted; batch reset to `loaded`.
- Re-upload catch (Claude): B stats + C select/mark scoped by
  `matches.batch_id`, so a re-uploaded batch saw 0 matches (proved: old
  C-select returned 0 on a moved batch). Re-scoped all three via
  `users.upload_batch_id`; stage-1 already used it. `notified_at IS NULL`
  still prevents double email (proved: second re-upload after notify -> 0).
- Post-rotation `sls deploy` (49s) pushed the new UPLOAD_SECRET + real tunnel
  webhook URL; re-verified with a 5-row batch: presign 200, S3 204,
  `matched|5|5|0`, then deleted the 5 users + batch row (10k intact).
- SES live: dedicated `loan-engine-n8n-ses` user (send-only inline policy),
  key pasted in n8n UI by owner. Full chain on 5-row batch + 2 TEST products:
  `notified|5|5|0`, 10/10 matches stamped, B + C executions success. TEST rows
  cleaned (10k users, 0 products/matches).

## 19. M3 Workflow A crawler notes (differed from plan)
- D4 DECIDED: ICICI https://www.icici.bank.in/personal-banking/loans/personal-loan,
  Axis https://www.axis.bank.in/loans/personal-loan,
  HDFC https://www.hdfc.bank.in/personal-loan (final URLs after redirect; robots
  verified on all three final hosts; canonical tags in saved HTML equal these URLs).
  Rejected: BankBazaar/Paisabazaar/Wishfin (terms forbid scrapers, no numeric
  thresholds). Never www.hdfcbank.com (Cloudflare 403).
- Fixtures are the saved bank HTML files (~2.8MB), mounted read-only into n8n;
  N8N_RESTRICT_FILE_ACCESS_TO jails file-node reads to /home/node/fixtures.
- Set v3.5 has no array assignment: sources travel as a JSON string, expanded by
  Fan-out Code. Schedule has no timezone field (container is UTC): daily 02:00
  IST = cron `30 20 * * *`. Fixture mode still fires one GET per source to avoid
  the boolean-If validation trap from M2c. Markers group by lender (unique per
  source); Merge-append gathers them (empty branches resolve as skipped).
- Repo JSON carries no credential ids by design (same as B/C); attach Loan RDS
  + Gemini by hand in the UI, never in chat.
- Acceptance, all live: first fixture run upserted 3 products (Axis Personal
  Loan 9.99-22, HDFC XPRESS 9.99-24/min 25000, ICICI Personal Loan 9.99);
  second run `{sources:3, unchanged:3, llm:0, upserted:0, errors:[]}`.
  Fixture-edit test: probe paragraph placed after `<body>` (end-of-file probes
  are cut by Trim's 20k cap) changed ONLY Axis's hash -> `{sources:3,
  unchanged:2, llm:1, upserted:1}`; probe then reverted. Fixture files keep
  CRLF line endings (a text-mode edit once rewrote a whole file).
- M3 bug causes (reviewed, kept as defense record): symptom-driven patching
 (each fix chased the visible error: output-wrapper handled in 3 places,
 context matched by positional index); hidden stream cardinality (an If-split
 changes N items to M - joining by index across streams corrupts rows, join by
 lender key); unguarded LLM JSON ('750+'<300 is false, [].every is true -
 guard typeof/finite/enum before SQL); SQL set semantics (COALESCE(EXCLUDED.x,0)
 wipes a stated threshold - preserve with CASE WHEN EXCLUDED.min_income > 0
 THEN EXCLUDED.min_income ELSE loan_products.min_income END, same for min_age
 > 18; ANY('{}') matches nobody). Rejected: separate crawl_runs table (scope
 creep - one product per URL means 0 valid products leaves no row with the new
 hash, so change-check already forces a re-crawl).

## 20. M4 Workflow B rebuild notes (differed from plan)
- Why rebuild: M2c B was scoped by `matches.batch_id` (dead column going
  forward) and answered the webhook synchronously; M4 adds the claim gate
  (`loaded`->`matching`, losers stop quietly), early 200 `{accepted:true}`
  so the notifier never waits, bucketed LLM verdicts with a
  `verdict_cache` read-through, a 50-user agreement sample, and 14-key
  Final stats. Trigger C ships disabled until C is rebuilt on the same
  contract; every post-claim node has an error branch to Set failed.
- CLI import created a same-name duplicate, so the new copy was renamed to
  `B - loan matching M4` (live id GoqC9qXz276xFOg2, inactive until creds
  attached) and the repo JSON name synced. Old M2c B stays active on the
  `loan-match` path until M4 is proven, then it goes.
- Live credential truth beats the handoff: Postgres nodes take the existing
  `RDS loan app`, not a new `Loan RDS`. Setup sticky corrected to match.
  n8n 2.x Publish asks for a version name (`M4 initial import`) - that IS
  activation.
- Acceptance, all live on 10k-user batch `1b515425`: 200 in 140ms,
  `matched` in ~4s, `pairs_total:30000 -> after_stage1:16778 ->
  new_matches:16778, already_existed:0 -> confirmed_final:16778`.
  Re-run: accepted at the door, claim stopped it, 0 new rows, stats
  byte-identical. Wrong secret: 403. Bad uuid: `{accepted:false}`.
- `conditional_rules` is NULL on all 3 products, so Stage 2 honestly
  reports zeros (`buckets:0, llm_calls:0, sample_agreement:null`).
  Known wrinkle: the sample draws post-apply candidates, who by
  construction have no bucket verdict left, so agreement stays null
  whenever it runs - recorded, not patched, pending the ARCH reframing
  decision.

## 21. M4 Workflow B fix round (differed from plan)
- Gemini review was half-right: sampling inversion, index pairing, RPM pacing
  and candidate-stats were real; schema/claim accusations misfired (code
  already used `llm_verdicts`, `loaded`-only claim is intentional forensics).
- Live debugging then found 5 more, all root-caused in the pinned 2.43.6
  image source, never from memory: Wait v1.1 needs `resume: timeInterval`
  (not v1.0's `afterTimeInterval`); Gemini v1.2 `modelName` must be a plain
  string (RL object breaks it - proven against live workflow A); Merge does
  NOT synchronize async branches inside SplitInBatches loops (fires per
  arrival, proven 14 separate fires) - pairing is now by LLM-echoed key
  against static Expand maps, mismatch goes null (stays candidate, safe
  direction); node-level error text lives at item `.error`, invisible to
  `$json` - Shape error barrier reads it (proven extracting real messages);
  pg nodes emit `{success:true}`, losing `$json` - Apply nodes use absolute
  refs, Final input barrier recovers the contract; `queryReplacement` must
  nest in `options` (top-level dup silently mis-binds).
- Tail-behind-loop invariant (new): nothing downstream of a loop-back edge
  except the loop itself - Verdicts done fired per Insert wave (7x tail,
  9x tally, lucky-correct agreement). Fixed by triggering the tail from
  loop-done only.
- `elapsed_ms` redefined ingest-to-matched (anchored `created_at`): the
  claim anchor proved unmeasurable (209ms on a 120s run, query itself
  verified correct in psql). End-to-end is the better demo number anyway.
- Status is last-write-wins (Set failed vs Final race); Final does not clear
  `error`, so matched-with-503-note is honest forensics, not a lie.
- Google free-tier 503 flakiness is the operating constraint (4-30 per
  50-call sample despite 5x/10s retries); cache makes re-runs nearly free.
  If it blocks the demo, the swap is the model sub-node only (see 22).
- Proof: scratch TEST product + 4 scratch batches, full green (agreement
  82.4 persisted, 14 keys, deletes proven), then fully cleaned (590 matches,
  185 users, 5 batches, 17 verdicts, TEST product). Real data untouched
  (10k users, 16778 matches, 3 products).

## 22. v2 review + single-flight Final (differed from plan)
- v2 Gemini review: HOLD was fair. Verdicts-done guard was necessary but
  insufficient (Code runs on empty done-output); sample 503s must not touch
  primary status (data path fatal, QA path non-fatal); tally keys need init
  on retry, not just cleanup on success.
- New invariant from live evidence: Merge never synchronizes async branches
  in loops (fires per arrival); loop-done re-fires on loop-back revisits, so
  the sample tail ran 3x (results still exact: tally sums excluded
  error-path zeros, idempotent Apply/Final). Single-flight enforced by an
  atomic conditional UPDATE (Final gate: first wave passes, later waves match
  0 rows) - proven in psql (1 row, then UPDATE 0, UPDATE 0). Without it,
  enabling Workflow C would triple-fire notify webhooks.
- Proof (exec 63): Verdicts done x1, Read tally x3 (gate-collapsed to one
  Final), Set failed x0, status never flipped mid-run, agreement 100
  persisted, llm_calls 57 exact, claim-stop re-run 192->192. Scratch cleaned
  (192 matches, 60 users, batch, 7 verdicts, TEST product).

## 23. LLM fallback: Grok, not Groq (DECIDED, not built)
- Groq free (Oct 2026 sources): 30 RPM / 1K req-day / 8K TPM on
  gpt-oss-20b/120b + qwen models, no card. Fits our shape (12 RPM paced,
  ~200 tokens/call, ~60-250 calls/run = ~4-16 runs/day).
- Rejected for now: Groq rotates the free catalog without notice (Llama
  models reportedly went Enterprise-only Sep 2026), and Gemini already
  completes runs (503s are transient; cache + retries + rerun absorb them).
  Swapping providers mid-milestone adds unproven-model risk for no proven
  need. Trigger to swap: two failed demo-day runs in a row.
- Swap cost if triggered: replace the 2 model sub-nodes with
  `@n8n/n8n-nodes-langchain.lmChatGroq` v1 (present in pinned image;
  params `model` string + temperature, credential `GroqApi`, key pasted in
  UI by owner). Chains, prompts, schemas, parsers untouched. Re-baseline
  the agreement metric after any swap (different judge, different verdicts).
- xAI Grok stays second fallback (needs $5 prepaid before any free calls).

## 24. System limits, sizing, and cost controls
- **Lambda Concurrency & Account Limits**: Account concurrency limit is capped at 10. In AWS, setting `reservedConcurrency` requires at least 10 unreserved concurrent executions to remain across the entire account. Setting ANY reservation on an account with a limit of 10 causes deployment failure (`UnreservedConcurrentExecutions cannot be less than 10`). Concurrency is handled operationally: demo uploads are single-flight (one batch at a time), which avoids concurrency spikes. Prod path: request a quota increase and set reserved concurrency plus an SQS buffer.
- **Single DB Connection per Container**: Ingest Lambda maintains a single module-level connection per warm container (`autocommit=True`, SSL forced). A stale handle check reconnects if RDS drops idle sessions. This keeps Postgres connections minimal without needing a paid RDS Proxy ($15+/mo).
- **RDS Sizing (Free Tier)**: `db.t4g.micro` (burstable Arm, 1 GB RAM, 20 GB storage) running PostgreSQL 18 with `rds.force_ssl=1`. Fits within the AWS 750-hour free tier budget for ap-south-1.
- **SES Sandbox**: In sandbox mode, emails can only be sent to and from verified identities in ap-south-1. Workflow C enforces an alias rewrite guard so only verified test aliases receive emails, and recipient lists are capped (`DEMO_LIMIT=2`).
- **ngrok Static Domain**: Free-tier static domain provides a stable webhook URL but carries a 1 GB/month bandwidth limit. Webhook payloads are minimal JSON objects (`{"batch_id":"..."}`, ~50 bytes), consuming less than 1 MB across hundreds of runs. Tunnel is run on-demand via `make tunnel`.

## 25. Known limitations
- **Stuck-batch recovery after crash**: If an ingest Lambda execution crashes mid-load, the batch status remains `loading`. Retried events treat it as already processing, requiring manual recovery SQL (`UPDATE upload_batches SET status = 'failed' WHERE batch_id = '...'`) before re-upload.
- **Workflow C status stamping**: Workflow C claims the batch and marks status `notified` at the beginning of the run. A downstream failure (e.g., SES failure) leaves the batch marked `notified` or flips to `failed`; re-running requires resetting status to `matched`.
- **Crawler product deactivation**: Workflow A autonomously discovers and updates active products, but does not deactivate or prune obsolete products if a lender removes a loan offering (`is_active` remains `true`).
- **Stage 2 LLM bucketing path**: Evaluates products only when `conditional_rules` is non-null. For the crawled bank websites, all eligibility criteria were captured in relational columns, meaning Stage 2 exercised zero pairs in live runs.
- **Lambda concurrency**: Concurrency is unreserved because the AWS account concurrency ceiling is 10. Operations rely on single-flight execution.
- **Presign Function URL authorization**: Uses an application-level header check (`x-api-key`) with constant-time `hmac.compare_digest` rather than IAM SigV4 or Cognito user pool authorization.
- **In-memory buffering during ingest**: File bytes are buffered in Lambda memory up to the 50 MB presign cap before parsing; full streaming without memory buffering is the production scale path.
- **Notify Lambda DLQ**: The notify Lambda has no dead-letter queue or failure destination; failed webhook deliveries exhaust retries to CloudWatch logs and require replay via `make replay-notify`.