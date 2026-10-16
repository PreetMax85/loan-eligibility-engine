# AGENTS.md

Take-home: loan eligibility engine. Python 3.12 Lambdas, Serverless Framework v3, AWS ap-south-1, n8n in Docker Compose.

- Smallest change that works. No new files, abstractions or features unless asked.
- Before coding, list the files you will touch. After coding, show the diff and stop.
- Comment the why, not the what. Small functions. Python typed where cheap.
- Never commit secrets. Config via env vars or `${ssm:}` at deploy. `.env` is gitignored.
- Library details (boto3, psycopg 3, Serverless v3, n8n): look up with Context7 at the pinned version, never from memory. Serverless is v3 and online docs describe v4, so check the version before using syntax.
- AWS: profile `loan-engine`, region ap-south-1. Create resources only through serverless.yml. Ask before any deploy, remove or delete.
- Git: conventional commits, small commits, feature branches. Push when a feature is done or after several commits, not after each commit. Details: docs/WORKFLOW.md.
- Read only the doc section for the current task:
  - upload, ingest, S3, Lambda, schema: docs/ARCHITECTURE.md sections 3 and 4
  - n8n workflows and matching: sections 5 and 6
  - security and failures: sections 7 and 8
- Do not read docs/RESEARCH.md or docs/HANDOFF.md unless told.
- Run, test and deploy commands live in the Makefile (created in milestone 1).
- Boundary invariants (M3 lesson): untrusted web/LLM input crosses into Postgres
  only through a strict gateway. Before writing a node, state: (1) cardinality -
  after every If/split, which items survive and what key joins them downstream
  (never positional index across streams); (2) domain - empty array means NEVER
  (ANY('{}') is false for all), null means unknown, 0 means zero; (3) types -
  guard LLM JSON (typeof, isFinite, enum) before it touches SQL. Fix the broken
  upstream assumption, never patch the visible error.