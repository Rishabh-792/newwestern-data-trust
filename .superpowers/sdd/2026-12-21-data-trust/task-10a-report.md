# Task 10a report: seed-truth scorecard

Built `app/scorecard.py` (plain functions: `row_key`, `score_against_truth`) and `tests/test_scorecard.py` (4 tests).
Brief file task-10-brief.md was absent in the worktree; followed the controller rulings and spec 6.7.

## TDD
Honest note: implementation and tests were written together, so no separate RED run was captured. One real failure surfaced and was fixed in the test:
first GREEN attempt failed `test_after_ash_ave_edit_price_is_30_of_30` (29/30) because `run()` mints random house ids per run, so the Decision's house_id did not match. Fixed with a deterministic `new_id` in both runs.
Final: `pytest tests/test_scorecard.py -q` -> 4 passed. Full suite (TEST_DATABASE_URL set): 75 passed.

## Seed scorecard (today=2026-12-21)
- dedupe: P=1.0 R=1.0 (tp 119, fp 0, fn 0)
- field_accuracy: list_price 29/30, sqft/beds/baths/zip/city 30/30 each (the 1 miss is the Ash Ave pending conflict)
- placeholders_caught: 10/10
- baselines: precedence_only_price 29/30; majority_review_price "29/30 (+1 pending)"; after human edit 30/30
- ai_vs_precedence: n=0 without decided items

## Design notes
- Truth matched by house_key via `row_key` (canonical city, address_key). `house_of(house_key)->house_id`.
- Placeholders: counted per (messy row of a truth house, field) occurrence of 12/1200/9999999 price, 120/45000 sqft; caught if golden value != placeholder.
- precedence baseline computed from raw rows: parse_number, drop values `reject_value` rejects, pick best market-precedence source (canonical_source).
- ai_vs_precedence uses float compare; decided items for houses not in truth are ignored.

## Concerns
- Empty-denominator P/R return 1.0.
- Baseline "non-placeholder valid" uses reject_value (<10000, sentinels, negative), not the suspicious() outlier check.

Files: app/scorecard.py, tests/test_scorecard.py, this report.

## Fix round 1
Changes (app/scorecard.py): `_same` now handles None and non-numeric values and is reused for ai_vs_precedence (no more float() crash); empty-denominator precision/recall return None.
Tests added (tests/test_scorecard.py): test_seed_other_fields_and_placeholders (5 fields 30/30, placeholders 10/10); test_scorer_drops_when_cleaner_is_wrong (merge two houses -> fp>0, split a row -> fn>0, bad zip/placeholders in golden -> accuracy and caught drop); test_ai_vs_precedence_with_decided (Ash Ave ai 322000 vs baseline 341000, plus a None/city item -> ai_right 1, baseline_right 0, n 2); test_empty_run_has_no_pr.
Command: `.venv/Scripts/python -m pytest tests/test_scorecard.py -q` -> `8 passed in 0.58s`
