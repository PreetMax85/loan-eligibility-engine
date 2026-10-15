# Why: single place for run/deploy commands (docs/WORKFLOW.md). Secrets come from .env, never committed.
-include .env
export

AWS_PROFILE ?= loan-engine
AWS_REGION ?= ap-south-1
STACK := loan-eligibility-engine-dev
# Lazy (=) so targets that don't need AWS never call it. Reads the DbEndpoint stack output.
DB_HOST = $(shell aws --profile $(AWS_PROFILE) cloudformation describe-stacks --stack-name $(STACK) --region $(AWS_REGION) --query "Stacks[0].Outputs[?OutputKey=='DbEndpoint'].OutputValue" --output text 2>/dev/null)

print: # render resolved serverless.yml without deploying
	npx serverless@3 print

deploy: # deploy the stack (ask before running)
	npx serverless@3 deploy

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
	ngrok http 5678 --url https://fester-tux-swiftly.ngrok-free.dev
