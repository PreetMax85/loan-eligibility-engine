# WORKFLOW

How we work on this repo. For the human. The agent only gets the short git rule from AGENTS.md.

## Git

- Branches: `main` stays working. Each feature on `feat/<name>`. Fixes on `fix/<name>`.
- Commits: conventional (`feat:`, `fix:`, `chore:`, `docs:`, `refactor:`). One logical step per commit. Message says why.
- Push cadence: when a feature is done or after several commits, never after each commit. Always push at the end of each working day. A dead laptop with unpushed work is the real risk.
- Merge: squash noisy WIP commits before merging to `main`. Reviewers read history, so keep it clean.
- Worktrees: not now. Revisit only when two pieces are truly independent (for example UI and n8n workflows).

## Milestone loop (one milestone per agent session)

1. Tell the agent: read only the named doc section. List files to touch. Wait.
2. Agent codes the smallest diff. Stops and shows it.
3. You read the diff. You must be able to explain every part.
4. Run the deterministic checks (below).
5. Review pass by a different model than the writer, plus the prompt "what here is not required by the doc? delete it".
6. Commit. Update docs/DECISIONS.md if a decision changed.

## Deterministic checks (cheaper than a skill)

- `ruff check .` and `ruff format --check .`
- `bandit -r lambdas/`
- `pip-audit`
- `gitleaks detect`
- `npx serverless@3 print` (config renders, no secrets inline)
- `docker compose config`
- Real run: upload `users.csv`, check row counts in RDS and `upload_batches.stats`

## Review passes

- After each milestone: different-model review as above.
- Before submit: one deep pass on the ingest Lambda and the stage 1 SQL, with the strongest model available.
- README diagram: generate, then check it against the real deploy.

## n8n rules

- Pin the n8n image version. Postgres for n8n metadata. Volume for `.n8n`. Back up the encryption key on day one.
- Export each workflow to `n8n/workflows/*.json` after every change. Open the JSON and check no secret values are inside before committing.
- Webhook paths use the Production URL. The workflow must be Active.
- Credentials are created by hand in n8n. Steps go in the README.

## Secrets

- Never in git, never in chat with a model, never in an agent's environment beyond what the task needs.
- Agent uses the scoped IAM profile `loan-engine` through the AWS CLI and `serverless`. No AWS MCP. No root keys. Delete the access key after submission.
- Free-tier model endpoints may log prompts. Do not paste keys, passwords or `.env`.

## Milestones (PROPOSED hours, about 50h left at start)

| # | Milestone | Hours |
|---|---|---|
| M1 | Repo, `serverless.yml` skeleton, RDS up, `docker-compose.yml`, ngrok to n8n | 4 |
| M2 | Presign Lambda, S3, ingest Lambda, notify Lambda, UI upload page | 8 |
| M3 | Workflow A (crawler) | 6 |
| M4 | Workflow B (matching, stats) | 8 |
| M5 | Workflow C (SES email) | 4 |
| M6 | Hardening: retries, DLQ replay, edge cases | 4 |
| M7 | README, diagram, defense prep, video | 8 |
| | Buffer | 8 |

## Start of work (do early, some steps take days)

- [ ] Create private repo `loan-eligibility-engine`
- [ ] IAM user `loan-engine-agent` (no console login) with AWS CLI profile `loan-engine` in WSL, plus an AWS Budget alert at a low amount
- [ ] SES: verify sender and each test alias (`abcd+one@gmail.com`, `abcd+two@gmail.com`) in ap-south-1
- [ ] Confirm default VPC and RDS free tier or credits
- [ ] Gemini API key from AI Studio (free tier). Google AI Pro does not include API credits.
- [ ] D4: pick and test 2 to 3 crawl sites

## Submission checklist

- [ ] Repo is private
- [ ] Invite collaborators ujjwalkala-clickpe, HarshSrivastav-Dailype, ManishBiswal-clickpe, tushar-clickpe (invited is enough, do it at least 3 hours before the deadline)
- [ ] `serverless.yml`, `docker-compose.yml`, all workflow JSONs in the repo
- [ ] README: architecture diagram, setup and deploy steps, credential setup in n8n, design decisions (crawl strategy, treasure hunt)
- [ ] No secrets in git history (`gitleaks`)
- [ ] Video 5 to 10 min: each workflow node explained, live end-to-end run, received email shown
- [ ] Defense Q&A rehearsed from docs/DECISIONS.md
- [ ] Links submitted through the form within 72 hours of the assignment email
- [ ] After the demo: stop the tunnel, stop RDS or delete the stack to avoid cost