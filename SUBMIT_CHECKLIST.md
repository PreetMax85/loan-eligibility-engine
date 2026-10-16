# SUBMIT CHECKLIST — end-of-project cleanup pass

Run this once, when the product is FULLY done (all workflows live-verified),
before inviting reviewers/collaborators. Do not execute early: the process
docs below are still load-bearing during the build.
After finishing, DELETE THIS FILE TOO (it is itself a process artifact).

## 0. Preserve first (personal space only, never this repo)
- Copy any still-needed bits to ~/hiring-notes/ (or a separate private repo):
  agent instructions worth reusing, the collaborator-invite identifiers and
  form links (currently in docs/WORKFLOW.md), scratch queries, prompts.
- Branches are visible to invited collaborators. Personal notes must NEVER
  live on a branch of this repo.

## 1. REMOVE (process artifacts — an AI reviewer flags these on sight)
- `AGENTS.md` — AI operating instructions. Nothing product-related needs it.
- `docs/HANDOFF.md` — stale session handoff, agent-facing.
- `docs/WORKFLOW.md` — milestone loop, hour estimates, internal hiring
  details (usernames, form links, personal emails, IAM/budget internals).
  Confirm §0 preserved what you need BEFORE deleting.
- `docs/DECISIONS.md` → "Defense questions to rehearse" section only.
  Keep decisions 1–N (documented trade-offs are reviewer gold). While there,
  rephrase any remaining "agent/review" voice to neutral engineering voice.
- `n8n/workflows/b-matching.json` — superseded M2c file; only after
  confirming zero references: `grep -rn "b-matching" Makefile serverless.yml
  ui/ lambdas/ docs/ARCHITECTURE.md docs/DECISIONS.md README.md`.
  (Same treatment for any other superseded JSON, e.g. old C file after rebuild.)
- Command: `git rm <files>` in ONE commit: `chore(repo): remove process docs`.
  History retains them (they entered on main) — accepted; do NOT filter-repo
  (rewrites hashes, breaks pushed branches, signals paranoia on a private repo).

## 2. EDIT (keep the file, fix the framing)
- `docs/ARCHITECTURE.md`: remove "Status: DRAFT" banner, close every
  VERIFY/PROPOSED marker (verify it or delete the claim). A submission that
  says DRAFT reads as unfinished.
- `README.md` (see §3): must exist, with diagram (checked against the real
  deploy), setup <5 min, credential steps for n8n, decisions index.
- `package.json`: fine as-is; drop `package-lock.json` only if it churns.

## 3. ADD (gaps reviewers unanimously flag)
- `README.md` — none exists. Highest-ROI item on this list.
- Tests — zero test files tracked. Minimum: ingest row-validation unit tests
  (happy path + 2-3 edge cases). Reviewers treat tests as the teamwork proxy.
- Secret scan: `gitleaks detect --source .` over full history. A past debug
  step echoed a secret into tool output — confirm it never reached git. If it
  did, rotate the secret (needs Lambda redeploy) — do not rewrite history.

## 4. VERIFY (read-only, day of submission)
- `git ls-files | grep -E 'node_modules|dist|build|__pycache__|\.pyc$|\.idea|\.vscode|\.DS_Store|\.env$|\.pem$|\.key$'` → must print nothing.
- `.env` untracked, `data/users.csv` untracked, `n8n-data/ .serverless/ node_modules/` untracked.
- Fresh-clone test: clone to /tmp, follow README setup, run one end-to-end.
  If it doesn't run from README alone, README is wrong.
- `git log --oneline`: no "wip" pileups on the submit branch; squash WIP
  before merging to main (reviewers read history).
- Stale remote branches deleted (`feat/m1-closeout`, `m2a`, `m3`, … — anything
  merged or abandoned). Dead branches invite archaeology.
- Live state matches repo: active n8n workflows == committed JSONs
  (re-import check), no scratch batches/users/products/cache rows in RDS,
  real demo data counts recorded in README or video.

## 5. SUBMIT SEQUENCE
1. Finish product. 2. Execute §1–§4 on a `chore/submit-cleanup` branch.
3. Merge to main. 4. Push. 5. THEN invite collaborators (≥3h before deadline).
6. Stop tunnel, stop RDS or delete stack (cost). 7. Delete the IAM access key.
