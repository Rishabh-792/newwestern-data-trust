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
