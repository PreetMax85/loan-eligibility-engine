# Why: single place for run/deploy commands (docs/WORKFLOW.md). Secrets come from .env, never committed.
-include .env
export

AWS_PROFILE ?= loan-engine
AWS_REGION ?= ap-south-1
STACK := loan-eligibility-engine-dev
.PHONY: ui e2e match test demo-reset replay-notify vpc-info
# Lazy (=) so targets that don't need AWS never call it. Reads the DbEndpoint stack output.
DB_HOST = $(shell aws --profile $(AWS_PROFILE) cloudformation describe-stacks --stack-name $(STACK) --region $(AWS_REGION) --query "Stacks[0].Outputs[?OutputKey=='DbEndpoint'].OutputValue" --output text 2>/dev/null)

print: # render resolved serverless.yml without deploying
	npx --yes serverless@3 print

deploy: # deploy the stack (ask before running)
	npx --yes serverless@3 deploy

up: # start n8n + its metadata db
	docker compose up -d

down: # stop n8n + its metadata db
	docker compose down

db-schema: # apply db/schema.sql to RDS over SSL (needs DB_PASSWORD in .env)
	PGPASSWORD=$$DB_PASSWORD psql "host=$(DB_HOST) port=5432 dbname=loanapp user=loanadmin sslmode=require" -f db/schema.sql

n8n-up: # start n8n + its metadata db
	docker compose up -d

n8n-down: # stop n8n + its metadata db
	docker compose down

tunnel: # expose local n8n on the static ngrok domain (foreground; Ctrl-C to stop)
	@[ -n "$$NGROK_DOMAIN" ] || { echo "error: NGROK_DOMAIN is not set in .env"; exit 1; }; \
	DOMAIN="$$NGROK_DOMAIN"; \
	case "$$DOMAIN" in http://*|https://*) ;; *) DOMAIN="https://$$DOMAIN";; esac; \
	ngrok http 5678 --url "$$DOMAIN"

vpc-info: # output default VPC, subnets, and route table in .env format
	@python3 -c '\
import json, subprocess;\
cmd = lambda c: json.loads(subprocess.check_output(c, shell=True));\
v = cmd("aws --profile $(AWS_PROFILE) --region $(AWS_REGION) ec2 describe-vpcs --filters Name=isDefault,Values=true")["Vpcs"][0]["VpcId"];\
subs = [s["SubnetId"] for s in sorted(cmd(f"aws --profile $(AWS_PROFILE) --region $(AWS_REGION) ec2 describe-subnets --filters Name=vpc-id,Values={v}")["Subnets"], key=lambda x: x["AvailabilityZone"])[:3]];\
rt = cmd(f"aws --profile $(AWS_PROFILE) --region $(AWS_REGION) ec2 describe-route-tables --filters Name=vpc-id,Values={v} Name=association.main,Values=true")["RouteTables"][0]["RouteTableId"];\
print(f"VPC_ID={v}");\
for i, s in enumerate(subs, 1): print(f"SUBNET_{i}={s}");\
print(f"ROUTE_TABLE_ID={rt}");\
'

USERS_CSV ?= data/users.csv
# Lazy (=) so `make ui` never calls AWS. Same CFN-output pattern as DB_HOST.
PRESIGN_URL = $(shell aws --profile $(AWS_PROFILE) cloudformation describe-stacks --stack-name $(STACK) --region $(AWS_REGION) --query "Stacks[0].Outputs[?OutputKey=='PresignUrl'].OutputValue" --output text 2>/dev/null)

ui: # serve the M2b upload page on localhost:8000 (matches CORS whitelist)
	python3 -m http.server 8000 --directory ui

e2e: # presign -> upload USERS_CSV -> poll upload_batches until loaded/failed (max 120s)
	@set -e; \
	START=$$(date +%s); \
	TMP=/tmp/m2b-upload.csv; \
	python3 -c 'import csv,sys; src,dst=sys.argv[1],sys.argv[2]; f=open(src,newline="",encoding="utf-8-sig"); o=open(dst,"w",newline="",encoding="utf-8"); r=csv.DictReader(f); w=csv.writer(o); w.writerow(["user_id","monthly_income","credit_score","age","employment_status","email"]); [w.writerow([x["user_id"].strip(),x["monthly_income"].strip(),x["credit_score"].strip(),x["age"].strip(),x["employment_status"].strip().lower(),x["email"].strip()]) for x in r]' "$(USERS_CSV)" "$$TMP"; \
	curl -sS -X POST "$(PRESIGN_URL)" -H "x-api-key: $$UPLOAD_SECRET" -o /tmp/m2b-presign.json; \
	BATCH=$$(python3 -c 'import json;print(json.load(open("/tmp/m2b-presign.json"))["batch_id"])'); \
	S3HTTP=$$(python3 -c 'import json,subprocess,sys; pj,csvf=sys.argv[1],sys.argv[2]; d=json.load(open(pj)); c=["curl","-sS","-o","/dev/null","-w","%{http_code}",d["url"]]; [c.extend(["-F",f"{k}={v}"]) for k,v in d["fields"].items()]; c.extend(["-F",f"file=@{csvf};type=text/csv"]); r=subprocess.run(c,capture_output=True,text=True); h=r.stdout.strip(); ok=r.returncode==0 and h.startswith("2"); print(h if ok else ""); sys.stderr.write("" if ok else f"S3 POST failed: HTTP {h}\n"); sys.exit(0 if ok else 1)' /tmp/m2b-presign.json "$$TMP"); \
	echo "s3_http=$$S3HTTP"; \
	echo "batch=$$BATCH"; \
	for i in $$(seq 1 60); do \
	  ROW=$$(PGPASSWORD="$$DB_PASSWORD" psql "host=$(DB_HOST) port=$${DB_PORT:-5432} dbname=$${DB_NAME:-loanapp} user=$${DB_USER:-loanadmin} sslmode=require" -tAc "select status||'|'||coalesce(rows_total,-1)||'|'||coalesce(rows_loaded,-1)||'|'||coalesce(rows_rejected,-1) from upload_batches where batch_id='$$BATCH'" || true); \
	  case "$$ROW" in \
	    loaded*) echo "$$ROW"; break;; \
	    failed*) echo "FAILED: $$ROW"; exit 1;; \
	  esac; \
	  sleep 2; \
	  if [ "$$i" = 60 ]; then echo "timeout: $$ROW"; exit 1; fi; \
	done; \
	END=$$(date +%s); echo "wall=$$((END-START))s"

match: # POST BATCH to Workflow B, poll upload_batches to matched (max 120s)
	@set -e; \
	[ -n "$(BATCH)" ] || { echo "usage: make match BATCH=<uuid>"; exit 1; }; \
	curl -sS -w "\nhttp=%{http_code}\n" -X POST "$(N8N_WEBHOOK_URL)" -H "X-Webhook-Secret: $$N8N_WEBHOOK_SECRET" -H "Content-Type: application/json" -d "{\"batch_id\":\"$(BATCH)\"}"; \
	for i in $$(seq 1 60); do \
	  ROW=$$(PGPASSWORD="$$DB_PASSWORD" psql "host=$(DB_HOST) port=$${DB_PORT:-5432} dbname=$${DB_NAME:-loanapp} user=$${DB_USER:-loanadmin} sslmode=require" -tAc "select status from upload_batches where batch_id='$(BATCH)'" || true); \
	  case "$$ROW" in \
	    matched*) echo "$$ROW"; break;; \
	    failed*) echo "FAILED: $$ROW"; exit 1;; \
	  esac; \
	  sleep 2; \
	  if [ "$$i" = 60 ]; then echo "timeout: $$ROW"; exit 1; fi; \
	done
# Why no curl -f: until the SES IAM key lands, C fails at Send (dummy cred)
# so B's webhook returns 500 AFTER Set matched. The poll is the assertion.

test: # run unit tests for pure ingest validation
	PYTHONPATH=. .venv/bin/pytest -v tests/test_ingest_validate.py

demo-reset: # delete rows from matches while keeping users, loan_products, and verdicts warm
	PGPASSWORD="$$DB_PASSWORD" psql "host=$(DB_HOST) port=$${DB_PORT:-5432} dbname=$${DB_NAME:-loanapp} user=$${DB_USER:-loanadmin} sslmode=require" -c "DELETE FROM matches;"

replay-notify: # re-invokes notify Lambda for BATCH=<uuid> with destination payload shape
	@[ -n "$(BATCH)" ] || { echo "usage: make replay-notify BATCH=<uuid>"; exit 1; }; \
	aws --profile $(AWS_PROFILE) --region $(AWS_REGION) lambda invoke --function-name $(STACK)-notify --payload "{\"responsePayload\":{\"batch_id\":\"$(BATCH)\"}}" --cli-binary-format raw-in-base64-out /dev/stdout

