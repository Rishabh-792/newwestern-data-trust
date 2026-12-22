# Task 11a report: corruptor + run scoring

Built `app/corruptor.py` (generate, AnswerKey, Distortion, score_run; classification rules in module docstring),
`tests/test_corruptor.py`, `_same` fix in `app/scorecard.py` (string compare for zip/city, numeric only for
list_price/sqft/beds/baths, test included), and "Newark"/"Boston" added to `KNOWN_CITIES` in `app/pipeline.py`.
No upstream rule bugs found; no changes to normalize/validate/dedupe/resolve. No rules tuned to held-out families.

## Scores (fixed_right / fixed_wrong / flagged / let_through; n_houses=40, 115-125 rows)
| seed | seen n | seen R/W/F/L | seen weighted | held n | held R/W/F/L | held weighted | dedupe P / R | city typos: difflib baseline |
|---|---|---|---|---|---|---|---|---|
| 1 | 104 | 88/0/16/0 | 16 | 64 | 45/0/11/8 | 11 | 1.00 / 0.84 | 10/14 |
| 2 | 137 | 120/0/17/0 | 17 | 60 | 43/0/9/8 | 9 | 1.00 / 0.85 | 13/19 |
| 3 | 121 | 101/0/20/0 | 20 | 66 | 42/0/9/15 | 9 | 1.00 / 0.78 | 13/22 |

Seen "flagged" = seed_placeholder rows (rejected/suspicious issue). Held-out let_through is all typo_edit12 (city typos
below the 0.85 difflib ratio, and street typos with no id match split the house). new_sentinel is all flagged;
unseen_format is all fixed_right (the existing parsers already accept `Nov 17 2026`, `Av`, `Str`, `#2`), reported as is.

## Notes
- Classification caveats: street changes whose normalized address_key equals the truth's count as fixed_right;
  street typos are judged by house assignment vs the house of clean sibling rows. Rejected placeholders count as flagged
  even if siblings recover the true value.
- TDD: I wrote the implementation and tests in one pass, so no separate RED run was captured (honest deviation). The
  first test run exposed my own scoring ambiguity (case_ws let_through from sibling typos), fixed in the classifier, not the rules.
- Tests: `tests/test_corruptor.py tests/test_scorecard.py tests/test_pipeline_seed.py` 30 passed; full suite result below in commit.

## Fix round 1 (scoring honesty)
Changes (app/corruptor.py, tests/test_corruptor.py only):
- Address correctness = house assignment for every address family (case_ws, Av/Str/#2, typos): the row's predicted house must equal the house of
  its clean sibling rows; another true house's rows in it -> fixed_wrong; split/dropped -> let_through; near_dup seed -> flagged. address_key is no longer used as an oracle.
- Dates scored from pipeline output (resolved house listed_date vs truth; a row in a date_batch seed -> flagged), no re-parsing of the raw string.
- Generator: copy 0 of every house has clean address+city (a reference), and a row gets at most one of city/address distortion (avoids compound-row confounding
  that falsely made seen case_ws rows "let through" when sibling typos split the house). This changes the random stream, so counts differ from round 0.
- Tests: seen families assert fixed_right > 0 and fixed_wrong == 0; generator shape (2-4 copies, 20-40% clones, distinct clone address keys, row zip starting with 0);
  hand-built score_run tests for every bucket (wrong house, split, dropped, near_dup seed, wrong value_to, rejected/suspicious, zip seed, dates, date_batch seed).

RED (new tests written first): `2 failed, 15 passed` -> FAILED test_address_scored_by_house_assignment, FAILED test_dates_scored_from_pipeline_output.
GREEN: `tests/test_corruptor.py` 17 passed; full suite 97 passed.

New numbers (R/W/F/L): 
| seed | seen n | seen R/W/F/L | held n | held R/W/F/L | dedupe P/R | city typos difflib |
|---|---|---|---|---|---|---|
| 1 | 86 | 70/0/16/0 | 57 | 48/0/7/2 | 1.00/0.96 | 9/11 |
| 2 | 112 | 92/0/20/0 | 35 | 29/0/5/1 | 1.00/0.98 | 5/5 |
| 3 | 85 | 60/0/25/0 | 55 | 42/0/7/6 | 1.00/0.88 | 10/14 |
Note: held-out typo counts are lower mainly because copy 0 is now protected and typos/city share the one-per-row slot; the unscored-by-oracle address numbers did not worsen for unseen_format (all fixed_right by real house assignment).

## Fix round 2 (protected vs unprotected)
`generate(seed, n_houses=40, protected=True)`; protected=False drops the clean copy-0 anchor and allows compound city+address rows.
`AnswerKey.protected` and `score_run(...)["protected"]` label every number; generate docstring says protected held-out numbers are reference-protected/optimistic.
Unprotected address reference = majority predicted house of the true house's rows (tie -> let_through); a non-typo row whose only siblings are typo rows
is fixed_right if it shares a house with one, else its split is attributed to typo_edit12 (let_through, n moved to that family).
RED: `4 failed, 17 passed` (all four new unprotected tests). GREEN: `21 passed`; full suite passes.

Per-family fixed_right/fixed_wrong/flagged/let_through:
| seed | run | seen total | held-out total | typo_edit12 | dedupe P/R | seen let_through |
|---|---|---|---|---|---|---|
| 1 | protected | 70/0/16/0 | 48/0/7/2 | 18/0/0/2 | 1.00/0.96 | 0 |
| 1 | unprotected | 88/0/16/0 | 45/0/11/8 | 22/0/0/8 | 1.00/0.84 | 0 |
| 2 | protected | 92/0/20/0 | 29/0/5/1 | 10/0/0/1 | 1.00/0.98 | 0 |
| 2 | unprotected | 119/0/17/0 | 42/0/9/10 | 19/0/0/10 | 1.00/0.85 | 0 |
| 3 | protected | 60/0/25/0 | 42/0/7/6 | 19/0/0/6 | 1.00/0.88 | 0 |
| 3 | unprotected | 99/0/20/2 | 41/0/9/16 | 25/0/0/16 | 1.00/0.78 | 2 |
Unprotected held-out typo let_through is 4-8x the protected figure. Seed 3 unprotected has 2 seen case_ws let_through (reported, not tuned).
