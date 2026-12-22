# Property Data Trust

For a data manager who gets messy property CSVs from several sources: it cleans them with explicit rules, shows what it changed, and sends the doubtful cases to a human.

**Live URL:** https://data-trust.onrender.com (Render free tier: the first visit after idle can take up to a minute)
**Track:** 3, Messy Property Data
**Video walkthrough:** https://youtu.be/CZl58LGtdnM (4:55)
**Repo:** https://github.com/Rishabh-792/newwestern-data-trust

There is no demo login. The app is open, by design.

## The problem

Five sources send listing data: county records, a partner feed, an agent spreadsheet, a legacy system and manual entry. The same house appears several times with different prices, cities are spelled many ways, ZIPs are missing or cut short, and some values are placeholders. Nobody trusts the data. This app turns the messy file into one golden record per house, with a record of what was fixed, what was flagged and what a human still has to decide.

## What I built

1. Landing page: the quality % (see formula below), the import history, the per-source error shares, and the scorecard panel against the 30 known-clean houses.
2. `/queue`: one card per house with its open decisions. Each card shows the candidate values, the AI suggestion and its reasoning timeline, and past decisions the AI was shown. Accept, pick another candidate, edit, or comment. Reload and the thread is still there.
3. `/houses/<id>`: the golden values and the full audit history (actor rule, ai or human; from, to, reason, batch, time).
4. `/export.csv`: the golden table.
5. Upload another CSV (needs columns `address, city, state, list_price, source`), then roll the batch back or press Reset to return to the seed.
6. Landing page, "Run" buttons: score the cleaner against synthetic corrupted data per AI provider.

The review queue uses an AI (Gemini or Grok through LangChain) to suggest an answer that the human accepts or overrides. Every change is audited, imports can be rolled back, and a scorecard measures the cleaner against known truth.

## Key decisions

Full list in [DECISION_LOG.md](DECISION_LOG.md). The top three:

1. House identity is the address only. `id` is reused across addresses, and 90 seed houses copy a clean house's attributes onto a new street, so matching on attributes merges distinct houses.
2. The AI only picks among the candidates the data already holds, and `verify()` checks every suggestion. A human stays the authority.
3. The golden table is a recompute from active batches, human decisions and house links. Rollback is "mark the batch inactive and recompute".

## Architecture

Stack: FastAPI, Jinja2 and htmx, Postgres, LangChain, LangGraph, LangSmith. Hosting: Render free web service (one uvicorn worker) and Neon free Postgres (direct URL). Monthly cost: $0. Postgres is needed because the LangGraph checkpointer and store need it. Render deploys on every push to `master` through `.github/workflows/render-deploy.yml`.

```
CSV upload (<= 5 MB, <= 20,000 rows)
   |
   v
import        read_csv: encoding, binary check, required columns, row and cell caps
   |
   v
normalize     source alias, city (alias -> known list -> difflib 0.85 -> AI), address key, numbers, dates, ZIP
   |
   v
validate      reject (nulled, audited) | suspicious (shown, out of the vote) | quarantine rows with no address
   |
   v
dedupe        block (state, city, number, unit) -> address key -> house_id; near match -> review item
   |
   v
resolve       majority of sources -> else precedence (location, estimates, market status) -> else review item
   |                                                 ^ human decisions replay by house + field + candidate fingerprint
   v
golden        recomputed from active batches + decisions + house links; audit event per change
   |
   +--> review queue: one card per house
          |
          v
        LangGraph thread per item (thread_id = item)
          gather (past decisions) -> suggest (AI, budgeted) -> verify -> wait for human (interrupt) -> apply -> decide()
          |            |
          |            +-- LangGraph Postgres store: memory of past human decisions, cited back into the prompt
          +-- PostgresSaver checkpointer: threads survive a redeploy and resume
          LangSmith traces each model call
```

The app is server-rendered. htmx polls a card while its AI step runs. All state, including the LangGraph checkpoints and store, lives in one Postgres database through one connection pool.

## Running locally

Python 3.13 and Docker.

```
docker run -d --name ndt-pg -p 55432:5432 -e POSTGRES_PASSWORD=<choose one> -e POSTGRES_DB=datatrust postgres:16
cp .env.example .env        # then fill in values; never commit .env
pip install -r requirements.txt
uvicorn app.main:app --workers 1
```

In `.env`, set `DATABASE_URL` (or `DATABASE_URL_UNPOOLED`, which wins when set) to `postgresql://<user>:<password>@localhost:55432/datatrust`. Use a direct (unpooled) connection: the LangGraph Postgres checkpointer needs session features a transaction pooler breaks. Set at least one AI key (`GOOGLE_API_KEY` for Gemini, `XAI_API_KEY` for Grok); with none, the app runs with AI "none": rules and human review only.

On first boot with an empty database the app imports `data/messy-properties.csv` (187 rows). Run exactly one uvicorn worker. Review threads, per-item provider choice and the concurrency caps live in process memory.

## Tests

```
export TEST_DATABASE_URL=postgresql://<user>:<password>@localhost:55432/<a database used only for tests>
python -m pytest -q
```

Tests truncate tables, so point `TEST_DATABASE_URL` at a throwaway database, not the app's. Tests that need the database skip when it is unset. If you run test sessions in parallel, give each its own database (a shared one deadlocked in our runs). The live AI test calls a real provider and is skipped unless you set `RUN_LIVE_AI=1` and a key:

```
RUN_LIVE_AI=1 python -m pytest tests/test_ai_live.py
```

The final suite is 201 passed, 1 skipped. The skipped test is the live-AI smoke, which runs only with `RUN_LIVE_AI=1`. The tests cover normalization, validation, dedupe, resolution and decision replay, the pipeline against the seed (a snapshot of every count), the web routes and their limits, the AI wrapper and `verify()`, the scorecard and the corruptor.

## AI usage

See [AI_LOG.md](AI_LOG.md) for the tools, the prompts that mattered, where the AI was wrong and how output was verified. The exported history is indexed in [ai-history/README.md](ai-history/README.md). Overflow notes are in [docs/build-notes.md](docs/build-notes.md). The approved design and plan are in `docs/superpowers/`.

## Known limitations

- One uvicorn worker. Review threads, provider choice and the run caps are per process, and the seed import at first boot assumes a single process.
- The public demo has no login. The only protection is the Origin check, which stops a cross-site form from wiping data. Anyone who reaches the URL can upload, decide, reset or roll back. Treat the demo data as shared and disposable.
- Storage can fill: the audit ledger only grows. `POST /reset` wipes imports and review state and recovers.
- Imports run under one global writer lock, so concurrent uploads queue.
- Render free: cold start up to a minute after idle, and the keep-warm ping reduces but does not remove it. Set `DATABASE_URL` on Render to the direct (unpooled) Postgres URL.
- Deploys: every push to `master` runs `.github/workflows/render-deploy.yml`, which starts a Render deploy through the Render API. It needs the repository secret `RENDER_API_KEY`.
- If LangSmith is on an AWS-region account, set `LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com`, or the trace upload is refused with 403.
- When `LANGSMITH_*` is set, uploaded rows and AI prompts are traced to LangSmith. Leave it unset to keep them local.
- Hosting cost is $0. See [DECISION_LOG.md](DECISION_LOG.md) for what breaks first at 1,000 users.
- No login, no multi-worker scaling, no keyboard browsing of the parcel grid, and no LangSmith trace links on the item timeline. These were cut on purpose; see [DECISION_LOG.md](DECISION_LOG.md).
- The AI city fix is only as good as the known-city list. A city it cannot resolve stays a count in the summary and does not open a review item.
- Held-out typos still let some wrong values through in unprotected runs (see the scorecard section and [docs/build-notes.md](docs/build-notes.md)).

## Rules and thresholds

Everything below is what the code does. Where it differs from the design spec, the difference is noted.

### Normalization (`app/normalize.py`)

- Trim, collapse whitespace, title-case text.
- Source labels go through one exact alias table (`county_records` and `County Records` are one source; `LEGACY` and `Legacy System`; and so on). An unknown label becomes `manual`. No substring matching.
- City: alias map, then the closed list of known cities (the 7 seed cities plus Newark and Boston for the corruptor), then a fuzzy match on the city name only (difflib ratio at least 0.85 and a unique best match). Still unresolved: sent to the AI, which may only answer with a city from the known list. The AI call is made once per import, before the writer lock is taken.
- Address key: lowercase, punctuation stripped, USPS suffix map (St/Str/Street, Ave/Av/Avenue, and so on), directionals, ordinals. Unit (`Apt`, `Unit`, `#`) is its own key part; `#2`, `Apt #2`, `Apt. 2`, `Unit 2` are one unit.
- Numbers: strip `$`, `,`, ` sqft`, a trailing `.0`. NaN and infinity are rejected at parse.
- Dates: ISO forms directly. Dash and slash order (day-first or month-first) is learned per import from that import's unambiguous rows. If one separator contradicts itself, one batch-level review decision is raised ("dash dates in this import are day-first?"), not one item per row. A few explicit extra formats parse (`Nov 17 2026`, `2026.11.17`); anything else becomes null and is flagged. Dates after today are flagged suspicious.

### Validation (`app/validate.py`)

| Check | Rule | Outcome |
|---|---|---|
| Sentinel | value matches `^(9{5,}\|0+\|1)$` | rejected |
| Negative | below 0 | rejected |
| Price floor | `list_price` below 10,000 (the spec says 1,000; the seed's 1,200 placeholder must be rejected, and the lowest real seed price is 94,000) | rejected |
| Sqft floor | `sqft` below 100 | rejected |
| Beds | integer 0 to 15 | rejected if outside |
| Baths | steps of 0.5, 0 to 10 | rejected if outside |
| Year built | 1800 to next year | rejected if outside |
| Sqft range | outside 300 to 15,000 | suspicious |
| Outlier | robust z-score of log(value) above 3.5 (median and MAD within the import, needs 3 or more values) | suspicious |
| Price / ARV | outside 0.2 to 1.5 | suspicious |
| Price / sqft | outside $10 to $2,000 | suspicious |
| Future date | listed date after today | suspicious |

Rejected values are nulled, kept in the audit trail, and cannot win a vote. Suspicious values stay and are shown, but are left out of the vote whenever a non-suspicious value exists for that field.

ZIP: ZIP+4 becomes 5 digits. A 4-digit ZIP is zero-padded in NJ, MA, CT, RI, NH, VT, ME, PR; elsewhere it is filled from a sibling row with exactly one match, else from the one known ZIP for that city with that prefix, else it becomes a review item (ambiguous) or is left missing. A row with no usable address is quarantined (never deleted).

### Dedupe (`app/dedupe.py`)

- House identity is address only: `state | city | number | street | unit`. `id` alone never merges. Same attributes never merge (the seed has 90 distinct houses cloned from 30 others).
- Rows are blocked on (state, canonical city, house number, unit). Within a block, a street-name near match (Levenshtein at most 1, or Jaro-Winkler at least 0.92) merges automatically only when the raw ids also match; otherwise it opens a near-duplicate review item. A different unit never merges.
- A surrogate `house_id` is assigned once. Every address ever seen for a house maps to it, so a later address fix does not split the house.

### Resolution (`app/resolve.py`)

- Per field, among valid values from the latest batch of each source: a strict, unique majority of sources wins.
- No majority: price and physical facts (`list_price`, `sqft`, `beds`, `baths`, `year_built`, `lot_sqft`) become a review item with the precedence winner as the baseline suggestion. Other fields take precedence.
- Precedence: physical County, Legacy, Partner, Agent, Manual. Market (price, status, days listed) Partner, Agent, County, Legacy, Manual. Location (address, city, zip) County, Partner, Agent, Legacy, Manual.
- Majority comes before precedence for every field, including location.
- Estimates (ARV, repair, rent): majority, else the median.
- `status`, `days_listed`, `listed_date`: no majority means latest batch, then precedence. `listed_date` is never queued as a conflict (the seed has no truth for it).
- Missing fields are filled from sibling rows and logged. Missing with no sibling stays null and the house is marked incomplete (not queued). The AI never guesses physical facts.
- A human decision replays while the candidate values the reviewer saw are unchanged. After a human decision the value is never changed automatically; if the candidates change, a new review item opens with the human value as baseline.
- The golden table is a pure recompute from active batches, human decisions and house links, run after every import, decision and rollback. Re-import is idempotent (row hashes).

### Limits and security

| Limit | Value |
|---|---|
| Upload size | 5 MB for `POST /import`, enforced before the body is spooled (Content-Length, then counted bytes), body cap 5 MB plus 64 KB for multipart overhead |
| Rows per import | 20,000 |
| Cell length | 300 characters |
| Other POST bodies | 64 KB |
| Origin check | a POST with an `Origin` header that does not match `Host` gets 403. No `Origin` is allowed (curl, scripts) |
| Near-duplicate budget | 250,000 fuzzy street comparisons per run, plus streets over 100 characters never fuzzy-matched. Past the budget, rows skip the fuzzy check; the count is shown on the landing page as `fuzzy_skipped` |
| AI daily budget | `AI_DAILY_CALL_BUDGET` calls per day (default 300), taken atomically from a Postgres counter. Over budget means "no suggestion", not an error |
| Concurrent AI runs | 3 provider calls at once, 3 review-thread runs at once (non-blocking) |
| Scorecard "Run" | once per 10 minutes per provider (claimed under a Postgres advisory lock) |
| CSV export | cells starting `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` |
| Response headers | every response, refusals included, carries a Content-Security-Policy (scripts only from this site and the pinned htmx on jsDelivr, no framing), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin` and HSTS |

The AI never writes a value that is not one of the candidates: suggestions pass `verify()` before they are stored or applied, an `edit` is never allowed from the AI, and everything in a prompt (addresses, cell values, past decisions) is treated as untrusted data.

## Quality % and scorecard

**Quality %** (landing page) = houses that are complete and have no open review item, divided by (golden houses + quarantined rows) in the active batches. A house with an open question, a missing required field (price, sqft, beds, baths, zip, city) or a quarantined row lowers it.

**Scorecard against the seed** (`app/scorecard.py`). Only shown while the seed batch is active, since it compares to `data/properties.csv` (the 30 clean houses); after another upload the numbers would be meaningless, so the panel hides.
- Dedupe precision and recall: pairwise over messy rows that belong to a truth house. Precision is the share of predicted same-house pairs that are right; recall is the share of true same-house pairs found. Shows "n/a" when undefined.
- Field accuracy: price, sqft, beds, baths, zip, city, per truth house. Zip and city compare as strings.
- Placeholders caught: of the seed's placeholder values (price 12, 1200, 9999999; sqft 120, 45000), how many did not reach the golden value.
- Baselines: precedence-only price against majority plus human review (29/30 versus 30/30 after review), and AI suggestion against the precedence baseline on decided items.

**Scorecard against the corruptor** (`app/corruptor.py`, 3 seeds). Each seed makes 40 synthetic houses with 2 to 4 copies across shuffled sources, about 30% cloned-attribute distinct houses, and NJ/MA leading-zero ZIPs. Every distorted row lands in one bucket:

| Bucket | Meaning |
|---|---|
| fixed_right | the pipeline repaired it to the truth |
| fixed_wrong | the pipeline "repaired" it to a wrong value |
| flagged | rejected, suspicious, or queued for review |
| let_through | wrong value kept silently |

`weighted_error = 2 x fixed_wrong + flagged`: a wrong auto-fix costs twice a flag. Review items are not answered in eval runs, so a pending item counts as flagged.

- **Seen** distortion families were available while the rules were written: case and whitespace, alias-map city spellings, seed placeholders, ZIP+4 and 4-digit ZIPs, mixed date formats.
- **Held-out** families were frozen before any tuning and never used to tune rules: edit-distance 1 to 2 typos in street and city, new sentinels (0, 99999999, -1), unseen formats (`Nov 17 2026`, `Av`, `Str`, `#2`).
- **Protected** runs keep one clean reference copy of every house and one distortion per row, so a typo row can always be judged against a clean sibling. That flatters held-out results. **Unprotected** runs drop the clean copy and allow city plus address distortion on one row. Report both; the unprotected one is the honest number.
- Address correctness is judged by house assignment (the row's predicted house must be the house of its clean siblings), not by comparing address keys, so the score does not reward the rule it tests.
- Results are cached per (provider, seed, protected) in Postgres. A CLI (`scripts/score.py`) writes them; the Run button does the same, rate limited.
- The AI is compared with a plain difflib baseline on held-out city typos.

Final numbers are in [docs/build-notes.md](docs/build-notes.md).
