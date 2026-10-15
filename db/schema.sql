-- Why: canonical DDL from docs/ARCHITECTURE.md section 4, plus IF NOT EXISTS
-- guards so `make db-schema` is re-runnable. Do not change columns here; change the doc first.
CREATE TABLE IF NOT EXISTS upload_batches (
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

CREATE TABLE IF NOT EXISTS users (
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
CREATE INDEX IF NOT EXISTS users_batch_idx ON users(upload_batch_id);

CREATE TABLE IF NOT EXISTS loan_products (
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

CREATE TABLE IF NOT EXISTS matches (
  match_id    bigserial PRIMARY KEY,
  user_id     uuid   NOT NULL REFERENCES users(user_id),
  product_id  bigint NOT NULL REFERENCES loan_products(product_id),
  batch_id    uuid   NOT NULL REFERENCES upload_batches(batch_id),
  status      text   NOT NULL DEFAULT 'confirmed'
    CHECK (status IN ('candidate','confirmed')),
  notified_at timestamptz,
  UNIQUE (user_id, product_id)         -- makes webhook retries safe
);

CREATE TABLE IF NOT EXISTS llm_verdicts (            -- cache for stage 2
  product_id   bigint NOT NULL,
  content_hash text   NOT NULL,
  bucket_key   text   NOT NULL,
  verdict      boolean NOT NULL,
  PRIMARY KEY (product_id, content_hash, bucket_key)
);
