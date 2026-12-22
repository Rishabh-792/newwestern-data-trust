# Build notes

Overflow from `DECISION_LOG.md` and `AI_LOG.md`: running notes, spec corrections, corruptor results, the full what-broke table and AI mistakes.

## Running notes (build)

- Price reject floor raised from <1,000 to <10,000: the seed's 1,200 placeholder must be rejected so 5 placeholder-only houses become incomplete; lowest real seed price is 94,000.
- Suspicious values (robust z / sqft range) are excluded from the vote when a non-suspicious value exists: avoids a fake sqft tie on 4347 Ash Ave (county 45,000 vs legacy 2,917).
- House identity key = state | city | address key (number, normalized street, unit); `id` never merges alone.
- Source labels map through an exact alias table; unknown labels become `manual` (security review caught substring matching).
- Unit forms `#2`, `Apt #2`, `Apt. 2`, `Unit 2` normalize to one key (task review caught it).
- Per-source latest batch supersedes that source's older values before voting; a majority must be a unique winner.
- Seed summary snapshot (`tests/test_pipeline_seed.py`): `before` counts rows in the raw import, `after` counts golden houses or open review items. duplicate_rows 67→0 (187 rows fold into 120 houses; 0 near-duplicate review items). city_spelling 66→0 (59 case/whitespace + 7 alias fixes; no city left outside the closed list). zip 32→17 (5 ZIP+4, 15 four-digit, 12 blank; 3 filled from a sibling row, 3 from a unique city ZIP; 9 four-digit ZIPs match two city ZIPs (`3035`, `3036`, `6414`) and become zip review items; 8 houses have no ZIP at all). number_format 17→0 (12 `$144,000.0` prices, 5 `2,630 sqft`). missing_required 70 rows→44 incomplete houses (beds/baths/zip/price gaps with no sibling). value_conflicts 8→1 (house fields in price/physical facts with more than one distinct value; only 4347 Ash Ave price stays open). Issues: 94 fixes (all rule, 0 AI), 10 rejected prices (5 sentinel 9999999, 5 below 10,000), 21 suspicious (10 sqft out of range, 7 price/sqft on those same rows, 4 future dates). Per source: share of rows with at least one fix / one rejected value. The spec's "12 four-digit, 2 ZIP+4, only Kansas City ambiguous" does not match the file; the counts above are what the file holds.
- Neon: linked with `neon init --no-config` (Python app; no neon.ts). App uses the direct (unpooled) URL.

## Spec corrections

- Spec section 4 miscounts the ZIP column. The file has 5 ZIP+4, 15 four-digit and 12 blank (the spec says 2, 12 and 12). Nine four-digit ZIPs match two cities' ZIPs (`3035`, `3036` in Atlanta, `6414` in Kansas City), so they become ZIP review items, not only Kansas City. 8 houses have no ZIP at all. The counts in the seed summary snapshot above are what the file holds.
- Price reject floor: the spec says below 1,000, the code uses below 10,000, because the seed's 1,200 placeholder has to be rejected.
- Where the code and the spec differ on a threshold, the README documents the code.

## Corruptor results

Three seeds, 40 houses each, 115 to 125 rows. Cells are fixed_right / fixed_wrong / flagged / let_through. Protected keeps one clean reference copy per house (optimistic for held-out typos). Unprotected does not (the number to trust). Dedupe is pairwise precision / recall.

| Seed | Run | Seen | Held-out | Held-out typos (let_through) | Dedupe P / R |
|---|---|---|---|---|---|
| 1 | protected | 70/0/16/0 | 48/0/7/2 | 2 | 1.00 / 0.96 |
| 1 | unprotected | 88/0/16/0 | 45/0/11/8 | 8 | 1.00 / 0.84 |
| 2 | protected | 92/0/20/0 | 29/0/5/1 | 1 | 1.00 / 0.98 |
| 2 | unprotected | 119/0/17/0 | 42/0/9/10 | 10 | 1.00 / 0.85 |
| 3 | protected | 60/0/25/0 | 42/0/7/6 | 6 | 1.00 / 0.88 |
| 3 | unprotected | 99/0/20/2 | 41/0/9/16 | 16 | 1.00 / 0.78 |

- fixed_wrong is 0 in every run. Seen let_through is 0 except two case/whitespace rows in seed 3 unprotected, reported and not tuned away.
- All held-out let_through is typo family: city typos below the 0.85 difflib ratio, and street typos with no id match that split a house. Unprotected let_through is 4 to 8 times the protected figure.
- Seen "flagged" is the seed placeholders. New sentinels are all flagged. Unseen formats are all fixed_right, because the existing parsers already accept them.
- The difflib baseline fixed 5 to 10 of 5 to 14 city typos per seed in the protected runs. The AI rows per provider are on the landing page.
- These numbers were measured at the end of the corruptor task. The corruptor, rules and dedupe may change after (hardening); rerun `python scripts/score.py` for current values.

## What broke, full table

Each of these was written by an AI implementer, caught by an AI reviewer (per-task review, the security review, or the code review), and fixed in a review round with a regression test.

| What broke | How it was caught | Fix |
|---|---|---|
| Re-import erased a human's value. A later import with conflicting values replaced the person's answer, and a reject adopted the bad value. A new majority with a different value set also overrode an older human value. | Task review of persistence | A prior human decision is never auto-changed. A differing candidate set becomes a new conflict with the human value as baseline. Decisions replay while the candidate fingerprint matches. |
| Approving an AI suggestion applied a value that was not one of the candidates. | Task review | `decide()` checks the AI value against the stored candidates; the AI can never write outside them. Suggestions are written only after `verify()` passes. |
| Upload cap applied after spooling. A 5 MB check that ran after Starlette had already written the whole body to disk. | Task review of the web UI | ASGI middleware checks Content-Length, then counts bytes, and returns 413 before the body is read. |
| Threadpool exhaustion from polling. Each polled card started its review thread in the anyio threadpool; with 40 or more open items every route hung. | Task review of AI wiring | Non-blocking `BoundedSemaphore(3)` on review runs; extra items wait for the next poll. Provider calls have a separate cap of 3. |
| Dedupe CPU denial of service. Levenshtein over every pair in a block, quadratic scans of seen and known rows, all under the global writer lock, so one crafted CSV exhausted the pool. | Security review | Row, cell and body caps. A per-block cap was tried first and it silently lost merges (11 streets, one house number); replaced by a global comparison budget. |
| Dedupe hole 1: after the budget, lists were still sliced quadratically (40 s on a second import under the lock). | Re-review of the hardening | Lazy block scans, bounded character cache, `fuzzy_skipped` count shown. |
| Dedupe hole 2: the budget did not charge match expansion, so a long street with many near variants took 9 s with 351 attacker rows. | Re-review of the hardening | Round 2 kept one representative row per (street, house, raw id) and charged expansion; round 3 charged the whole expansion up front, before the sort. The crafted file now takes 0.5 s. |
| Returning visitors kept the old stylesheet after the redesign deploy, so the new markup rendered unstyled. | Live check after deploy | The stylesheet URL carries a content hash (`style.css?v=…`), so every deploy busts cached CSS. |
| Rate-limit race on the scorecard Run button. A check-then-add on an in-memory set in a threadpool route allowed duplicate eval jobs. | Security review of the scorecard | The claim is a row written under a Postgres advisory transaction lock. |
| Scorecard shown against non-seed data. After uploading another file, the panel compared the golden table to the 30 seed truth houses and reported nonsense. | Task review | The panel appears only while the seed batch is active (matched by row-hash set, whatever the file was called). |
| Corruptor scored itself in a circle. An address counted as fixed_right with no check that it landed in the right house, dates were re-parsed instead of read from pipeline output, and clean reference copies made held-out results look better than they are. | Task review of the corruptor, two rounds | Scoring by house assignment and pipeline output, a `protected` flag and an unprotected run, labels on every number. |
| Shared test database deadlocks. Parallel agents TRUNCATEd the same tables and got flaky REDs and a deadlock. | Seen by the implementers and the controller | One Postgres database per agent. Documented in the README test section. |
| Source labels matched by substring, so an unknown label could pose as a known one. | Security review | Exact alias table, unknown becomes `manual`. |
| Unit regex missed `Apt #2` and `Apt. 2`. | Task review | One normalizer for all unit forms. |
| `fix_zip` kept the old buggy body as unreachable code after a fix. | Re-review | Dead body removed. |
| NaN or infinity in a numeric cell crashed the pipeline. | Task review | Rejected in `parse_number`. |
| Review thread work blocked the writer lock for up to 20 s on a live AI city call. | Controller note on the first persistence pass | AI is called before taking the lock, once per import. |
| AI city fixes could be stored for strings that were never sent. | Security review | Filter by the strings actually sent. |

| A cold start after a full rollback re-seeded the database and wiped decisions, comments and audit. | Final whole-branch review | Seeds only when no batch has ever existed. |
| An empty edit or approve wrote a null human decision, which crashed later imports. | Final whole-branch review | Refused. |
| Human ZIP, date-format and merge decisions were audited as actor `rule`. | Final whole-branch review | Audited as `human`, scoped to the decided field. |
| Golden table and export lacked state. | Final whole-branch review | Added; the live backfill was verified. |
| Render pushes did not auto-deploy (repo linked by URL without the Render GitHub app). | Live check after a push | `.github/workflows/render-deploy.yml` calls the Render deploy API. |

A later security review added caps: 20k-char prompt cap checked before budget spend, queue and house paging at 100, a 20k active-row cap including re-activation, an exact 50-comment cap under lock, eval runs on the daily AI budget, and a fixed audit reason for AI city fixes.

Not fixed, by decision: the public POST `/reset` and rollback have no login (demo, Origin check only), and storage can fill (reset recovers).

## AI mistakes, full list


- Planning roundtable: a 10% price-difference gate was proposed; it never fires on the seed's real 5–6% splits and silently picks a wrong price. Replaced by majority-of-sources with tie → review.
- Planning: treating same-attribute rows as duplicates would merge 90 distinct cloned-attribute houses. Identity is address only.
- Build: source-label substring matching (security review).
- Build: tests and code written in one pass with no RED captured (corruptor, scorecard); caught in review.
- Build: unit regex missed `Apt #2` / `Apt. 2` (task review).
- Build: a fix left the old buggy fix_zip body as unreachable code (re-review caught it).

Defects an AI implementer shipped and an AI reviewer caught (details in `DECISION_LOG.md`, "What broke"):

- A re-import overwrote a human's decision, and a later implementer first fixed only the same-set case; the reviewer's addendum extended it to new majorities.
- Approving an AI suggestion applied a value that was not a candidate.
- The 5 MB upload cap ran after Starlette had spooled the body.
- Polling cards started review threads in the shared threadpool and exhausted it.
- Dedupe was quadratic under the writer lock (CPU denial of service). The first fix, a per-block cap, silently dropped real merges. The second fix still sliced lists quadratically. A third hole let expansion of matches go uncharged.
- The scorecard Run button had a check-then-add race.
- The scorecard panel compared non-seed data to the seed truth.
- The corruptor scored its own rule in a circle, and its clean reference copies flattered the held-out numbers.
- A fix to the corruptor generator was added unrequested; the reviewer was asked to judge it rather than assume it was fine.
- Implementers wrote tests and code in one pass twice (corruptor, scorecard) and reported "no RED captured". The reviewer treated it as a gap, not a pass.

## Known drift from the spec

- The item timeline does not link to LangSmith traces; traces are in the LangSmith project (see README).
- A city the AI could not resolve stays a count in the summary; it does not open a review item.
- Seed suggestions start when a card first polls, not precomputed at seed time.

## Full decisions table

| Decision | Options considered | Chosen | Why |
|---|---|---|---|
| Duplicate identity | Match on `id`; match on same attributes; match on address | Address key only (state, city, number, normalized street, unit) | `id` is reused across up to 5 addresses (P=0.74 alone). 90 seed houses copy a clean house's attributes onto a new street, so attribute matching merges 90 distinct houses. Address key scored P=1.00 R=1.00 on the 30 truth houses. |
| Conflicting values | Source precedence only; a 10% price-difference gate; majority of sources, tie goes to a human | Majority of valid sources, unique winner; tie on price and physical facts becomes a review item with the precedence winner as baseline | Real seed splits are 5-6%, so a 10% gate never fires and silently picks a wrong price. Precedence alone and majority alone both get 29/30 prices. The one they miss is 4347 Ash Ave, a 1-1 tie: precedence silently writes the county's 341,000, majority leaves it blank for review, and a human picking 322,000 makes it 30/30. |
| What the AI may do | AI cleans values; AI fixes anything; AI picks among given candidates | AI picks a candidate, merges a flagged near-duplicate, keeps separate, or says unsure. City fixes only from the closed known list. Never edits, never guesses physical facts. `verify()` gates every suggestion | A model that can invent a value corrupts the golden table with confident text. The human stays the authority, and the AI vs baseline row measures whether it helps. |
| Golden table | Mutate rows in place; recompute from inputs | `golden = f(active batches, human decisions, house links)`, recomputed after every import, decision and rollback | Rollback becomes "mark batch inactive and recompute"; re-import is idempotent by row hash; every change can be audited. Milliseconds at this size. |
| Human decisions across imports | Keep forever; drop on any change; replay while candidates match | Decision keyed by house, field and a fingerprint of the candidate values the reviewer saw; replays while it matches. Once decided, never auto-changed: new candidates open a new item with the human value as baseline | A re-import must not erase or out-vote a person's answer (see What broke). |
| Review workflow | Plain request handlers; LangGraph per item | One LangGraph thread per review item with a Postgres checkpointer and store; `decide()` stays the only writer | Threads survive a redeploy and resume at the human step; the store gives the AI memory of past decisions. The graph wraps `decide()` instead of replacing it, so the data path stays testable without LangGraph. |
| Review UI | SPA; server-rendered pages with htmx | Jinja2 plus htmx, one card per house, polling while the AI runs | No build step, works on a phone, and a free-tier host has little to spare. |
| Scorecard honesty | Score on the seed only; synthetic corruptor with one run | Seed truth plus a seeded corruptor with seen and held-out families, 3 seeds, protected and unprotected runs, difflib baseline for the AI | Tuning on the data you score on proves nothing. The held-out families were frozen first, and a reviewer caught the corruptor's reference copies flattering the results, so both runs are reported. |
| Database | SQLite; Neon Postgres | Neon free Postgres, direct (unpooled) URL | LangGraph's Postgres checkpointer and store need real Postgres, and the free tier costs nothing. The pooled URL breaks session features, so the app prefers `DATABASE_URL_UNPOOLED`. |
| Hosting | Render, Fly, Railway, Vercel | Render free web service, one uvicorn worker, GitHub Actions ping to `/health` every 10 minutes | $0, deploys from the repo. One worker because review threads and run caps are in process memory. The ping softens, but does not remove, the cold start. |
| Public demo access | Add login; leave open | Open, with a same-origin check on POSTs, size caps and a `/reset` | The reviewer must be able to click without signing up. The Origin check costs five lines and stops a cross-site form from wiping the data; everything else about the demo is shared and disposable. |
| Parallel build | One implementer at a time; parallel implementers in worktrees | Parallel implementers in isolated git worktrees, each with its own Postgres database | Disjoint files merge cleanly. A shared test database with per-test TRUNCATE gave flaky REDs and a deadlock, hence one database per agent. |
| Dedupe CPU cap | Per-block cap; global budget | Global budget of 250,000 fuzzy comparisons per run, skips counted and shown on the landing page | A per-block cap silently dropped real merges (11 streets with one number). A global budget bounds the cost and makes any loss visible. Real files never reach it. |

Planning (the Q&A and a 5-reviewer roundtable) happened before the 24h clock started on 2026-12-21 at 16:35 PST. See [../ai-history/00-planning-qa.md](../ai-history/00-planning-qa.md) and [the design spec](superpowers/specs/2026-12-21-data-trust-design.md).
