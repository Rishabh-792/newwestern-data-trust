-- Idempotent schema; tables arrive in Task 6.
CREATE TABLE IF NOT EXISTS ai_calls (day date PRIMARY KEY, count int NOT NULL DEFAULT 0);
