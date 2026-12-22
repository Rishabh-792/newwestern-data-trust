# Decision Log

## Planning done before the clock

The design and a 5-reviewer roundtable happened before the 24h clock started on 2026-12-21 at 16:35 PST. See `ai-history/00-planning-qa.md` and `docs/superpowers/specs/2026-12-21-data-trust-design.md`.

## Decisions

| Decision | Options considered | Chosen | Why |
|---|---|---|---|

## Running notes (build)

- Price reject floor raised from <1,000 to <10,000: the seed's 1,200 placeholder must be rejected so 5 placeholder-only houses become incomplete; lowest real seed price is 94,000.
- Suspicious values (robust z / sqft range) are excluded from the vote when a non-suspicious value exists: avoids a fake sqft tie on 4347 Ash Ave (county 45,000 vs legacy 2,917).
- House identity key = state | city | address key (number, normalized street, unit); `id` never merges alone.
- Source labels map through an exact alias table; unknown labels become `manual` (security review caught substring matching).
- Unit forms `#2`, `Apt #2`, `Apt. 2`, `Unit 2` normalize to one key (task review caught it).
- Per-source latest batch supersedes that source's older values before voting; a majority must be a unique winner.
- Seed summary snapshot (`tests/test_pipeline_seed.py`): `before` counts rows in the raw import, `after` counts golden houses or open review items. duplicate_rows 67→0 (187 rows fold into 120 houses; 0 near-duplicate review items). city_spelling 66→0 (59 case/whitespace + 7 alias fixes; no city left outside the closed list). zip 32→17 (5 ZIP+4, 15 four-digit, 12 blank; 3 filled from a sibling row, 3 from a unique city ZIP; 9 four-digit ZIPs match two city ZIPs (`3035`, `3036`, `6414`) and become zip review items; 8 houses have no ZIP at all). number_format 17→0 (12 `$144,000.0` prices, 5 `2,630 sqft`). missing_required 70 rows→44 incomplete houses (beds/baths/zip/price gaps with no sibling). value_conflicts 8→1 (house fields in price/physical facts with more than one distinct value; only 4347 Ash Ave price stays open). Issues: 94 fixes (all rule, 0 AI), 10 rejected prices (5 sentinel 9999999, 5 below 10,000), 21 suspicious (10 sqft out of range, 7 price/sqft on those same rows, 4 future dates). Per source: share of rows with at least one fix / one rejected value. The spec's "12 four-digit, 2 ZIP+4, only Kansas City ambiguous" does not match the file; the counts above are what the file holds.
- Neon: linked with `neon init --no-config` (Python app; no neon.ts). App uses the direct (unpooled) URL.

## What broke and how it was fixed

- (filled during build)

## Hosting cost and limits

$0 — Render free web service, Neon free Postgres, Gemini free key, LangSmith free tier. Filled in at Task 13.
