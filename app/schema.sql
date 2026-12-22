-- Idempotent schema (spec 6.3). Golden is derived: recompute(active raw rows, decisions, house links).
CREATE TABLE IF NOT EXISTS ai_calls (day date PRIMARY KEY, count int NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS workspace (id int PRIMARY KEY DEFAULT 1 CHECK (id = 1), gen int NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS batches (
    id serial PRIMARY KEY, filename text NOT NULL, row_hash_set text NOT NULL,
    active bool NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now(),
    summary jsonb, date_order jsonb NOT NULL DEFAULT '{}', ai_fixes jsonb NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS raw_rows (
    id bigserial PRIMARY KEY, batch_id int NOT NULL REFERENCES batches ON DELETE CASCADE,
    idx int NOT NULL, row_hash text NOT NULL, data jsonb NOT NULL);
CREATE INDEX IF NOT EXISTS raw_rows_batch ON raw_rows (batch_id, idx);
CREATE TABLE IF NOT EXISTS houses (id text PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS house_addresses (key text PRIMARY KEY, house_id text NOT NULL REFERENCES houses);
CREATE TABLE IF NOT EXISTS golden (
    house_id text PRIMARY KEY REFERENCES houses, values jsonb NOT NULL, methods jsonb NOT NULL,
    sources jsonb NOT NULL, complete bool NOT NULL, ai_corrected bool NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS review_items (
    id serial PRIMARY KEY, house_id text, kind text NOT NULL, field text, payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'decided', 'superseded')),
    seed text NOT NULL, thread_id text, ai_suggestion jsonb, batch_id int,
    created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS decisions (
    id serial PRIMARY KEY, item_id int NOT NULL UNIQUE REFERENCES review_items, house_id text, field text,
    value jsonb, fingerprint text, actor text NOT NULL, action text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS comments (
    id serial PRIMARY KEY, item_id int NOT NULL REFERENCES review_items, body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS audit_events (
    id bigserial PRIMARY KEY, house_id text, field text, actor text NOT NULL, value_from jsonb, value_to jsonb,
    reason text, batch_id int, item_id int, created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS audit_house ON audit_events (house_id, id);
CREATE TABLE IF NOT EXISTS scorecard_runs (
    id serial PRIMARY KEY, provider text NOT NULL, seed int, results jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE scorecard_runs ADD COLUMN IF NOT EXISTS protected bool NOT NULL DEFAULT true;
CREATE TABLE IF NOT EXISTS scorecard_claims (provider text PRIMARY KEY, claimed_at timestamptz NOT NULL);
