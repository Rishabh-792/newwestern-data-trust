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
- Neon: linked with `neon init --no-config` (Python app; no neon.ts). App uses the direct (unpooled) URL.

## What broke and how it was fixed

- (filled during build)

## Hosting cost and limits

$0 — Render free web service, Neon free Postgres, Gemini free key, LangSmith free tier. Filled in at Task 13.
