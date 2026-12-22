# Task 11b report

Status: done. Tests in tests/test_scorecard_runs.py.
- RED (before implementation): 4 failed (ModuleNotFoundError scripts.score; /scorecard/run missing; landing lacks "Cached provider runs").
- GREEN: 4 passed. Full suite: 136 passed.

Built: scorecard_runs gains `protected` (ALTER ... IF NOT EXISTS; table already existed); app/evalrun.py (in-memory run_eval, save, latest, rate check);
scripts/score.py; POST /scorecard/run (BackgroundTask, 429 once per 10 min per provider, plus in-process running set; 400 unknown provider);
landing "Cached provider runs" table + one how-computed line, separate from the seed panel.
Each run stores protected AND unprotected rows for the seed. Provider "none" = rules only.

score.py --provider none --seeds 1 2 3 (test DB t11b), seen / held-out let_through:
seed1 prot: seen right 70 flagged 16 wrong 0 let 0 | held 2; unprot: 88/16/0/0 | 8
seed2 prot: 92/20/0/0 | 1; unprot: 119/17/0/0 | 10
seed3 prot: 60/25/0/0 | 6; unprot: 99/20/0/2 | 16
Eval leaves golden, review_items, decisions, houses counts unchanged (tested).

Concerns: rate limit is a DB check plus per-process set (ponytail comment); city_typos.ai_resolved only filled for a real provider, untested live; no live AI run done.
