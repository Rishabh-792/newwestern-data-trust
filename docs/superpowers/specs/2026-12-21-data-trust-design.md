# Property Data Trust — Design (approved)

Track 3 (Messy Property Data) of https://github.com/manpow/intern-build-challenge
Clock: started 2026-12-21 16:35 PST, ends 2026-12-22 16:35 PST. Target ~9 focused hours.
Design and planning (the Q&A and a 5-reviewer roundtable) happened before the clock; see
`ai-history/00-planning-qa.md`.

## 1. Intent

Five sources send listing data (county records, partner feed, agent spreadsheet, legacy system,
manual entry). The same house appears several times with different prices, cities are spelled
many ways, ZIPs are missing or truncated, some values are placeholders. Nobody trusts the data.

We build a web product: messy file in → trusted golden table out, with a record of what was
fixed, what was flagged, and what a human still has to decide.

**Angle: evaluation before the model.** The cleaner ships with its own scorecard. Rules and AI
are measured against answer keys and against dumb baselines, not asserted to work.

Success for the data manager: open the site and, on one screen, see what arrived, what was
fixed, what needs a decision, how trustworthy the result is, and which source is worst.
Success for graders: core flow obvious in 30 seconds; rules correct and tested; AI verified.

## 2. Goals / non-goals / anti-goals

Goals: import via UI (any column order, extra columns ignored, clear error on missing required
column); deterministic rules fix / flag / reject; explainable dedupe; HITL review queue
(approve / reject / edit / comment); AI suggestions on every review item; AI fallback for
spelling the rules cannot resolve, labeled `ai_corrected`; provider dropdown; small in-product
scorecard; full audit trail; CSV export; mobile card layout; persistence across redeploy.

Non-goals: accounts/roles/login, editable rules UI, live feeds, charts.

Anti-goals: AI changing money, merges, or physical facts on its own; AI inventing a value not
present in the data; a bad import overwriting good or human-decided data; unexplained scores;
hand-cleaned data; real personal data; anything that costs money (no paid services or keys).

## 3. Constraints

- Free tiers only: Render free web service, Neon free Postgres, LangSmith free tier,
  Gemini free API key, xAI (Grok) key if its free access works. No paid keys.
- Render free sleeps after ~15 min idle (~1 min wake). Mitigation: free keep-warm ping
  (GitHub Actions cron or UptimeRobot free) + README note.
- Neon free suspends idle compute; connections drop → pooled connections with health check.
- Public, no-login URL → AI spend must be capped even on free keys (rate limits).
- Tests required for validation and dedupe rules.

## 4. Data facts (verified by analysis)

`data/messy-properties.csv`: 187 rows. `data/properties.csv`: 30 clean houses.
- Sources (5, inconsistent names): manual entry 42, LEGACY 39, county_records 38,
  agent spreadsheet 37, Partner Feed 31. Clean set uses other labels (County Records,
  Legacy System, Agent Listing) → one source alias table maps both.
- **Identity = address.** Suffix-aware address key: 120 houses = 30 multi-row groups (97 rows,
  exactly the 30 clean houses) + 90 single-row houses. Pairwise on the 30 truths: suffix-aware
  key P=1.00 R=1.00; case-only key R=0.90; `id` alone P=0.74 (ids are reused across up to 5
  addresses). `id` is never a merge signal on its own.
- The 90 single-row houses (ids P031–P120) copy a clean house's attributes onto a new street
  address. They are **distinct houses**, not duplicates. No "same attributes" duplicate rule.
- No two address keys share a house number → no street-typo or unit cases on the seed.
  Whole-string fuzzy matching is a trap: "1525 hickory ln" vs "5235 hickory ln" scores 0.93.
- Price: after placeholder rejection, real splits are 5–6%. Majority-of-valid-sources resolves
  7562 Magnolia (106k) and 5244 Sycamore (218k) correctly; 4347 Ash Ave is a 1–1 tie (county
  341k vs legacy 322k; truth 322k) → one review item. Plain precedence would get it wrong.
- 5 single-row houses have only a placeholder price → price null → incomplete (not queued).
- Placeholders: price 12, 1200, 9999999; sqft 120, 45000. Formats: `$144,000.0`, `2,630 sqft`.
- Dates: 25 dash dates unambiguously day-first, 19 slash dates unambiguously month-first,
  0 counterexamples; 44 rows ambiguous. 4 future dates (2026-12-24..27). `listed_date` differs
  across rows of the same house and has **no ground truth** → never scored, never queued as a
  conflict.
- ZIP: 12 missing, 12 four-digit (every one a prefix of a known ZIP for its city → truncated),
  2 ZIP+4. Kansas City `6414` matches both 64147 and 64148 → ambiguous.
- Missing with no sibling to fill: beds 12, baths 12, ZIP 8 (single-row houses).

## 5. Approaches considered (decisions)

- Stack: **Python FastAPI + Jinja/HTMX + Postgres (Neon) on Render** (chosen) vs Next.js/Vercel
  (logic in TS, serverless limits) vs Streamlit (notebook look, weak mobile).
- AI autonomy: **auto-fix only small things, labeled** (chosen) vs suggest-only vs AI merges.
  Refined after review: deterministic rules first; AI only for leftovers the rules cannot
  resolve, so AI must beat a baseline to matter.
- Scorecard: **in product, small** (chosen) vs dev-only.
- Providers: **dropdown + per-provider scorecard rows** (chosen) vs env-only.
- Orchestration: **LangChain (structured output) + LangGraph (graph per review item,
  checkpointer, cross-thread memory) + LangSmith** (chosen). Considered: LangChain-only with a
  plain queue (simpler; author chose LangGraph for state/checkpoints/threads/memory); whole
  import as one graph (rule nodes gain nothing; many pending interrupts in one thread).
  Mitigation: the queue works as plain rows behind `decide()`; the graph is layered on top.
- Price conflicts: 10% gate (rejected: never fires on real 5–6% splits and silently picks a
  wrong price) → **majority of valid sources, tie → review with precedence as suggestion**.
- Golden table: in-place upsert vs **recompute from active batches + decisions** (chosen:
  idempotent re-import, rollback = deactivate + recompute, ~1h cheaper, pure and testable).
- Corruptor: live button only vs pytest only → **seeded generator used by pytest and a CLI;
  scorecard shows cached results; live run button rate-limited**.

## 6. Design

### 6.1 Normalization and validation (pure functions, actor `rule`)

- Trim, collapse whitespace, title-case; source alias table; city: alias map → closed list of
  known cities (from the data) → fuzzy match on the city name only (difflib ratio ≥ 0.85,
  unique best match). Unresolved → AI fallback (§6.4).
- Address key: lowercase, strip punctuation, USPS suffix map (Street/St/Str, Avenue/Ave/Av,
  Lane, Drive, Boulevard, Court, Road, Place, Circle, Way, Parkway), directionals, ordinals;
  unit (Apt/Unit/#) is its own key part.
- Numbers: strip `$`, `,`, ` sqft`, trailing `.0`.
- Dates: ISO forms direct; dash/slash order learned **per import** from that import's
  unambiguous rows. If a separator contradicts itself in an import → **one batch-level review
  decision** ("dash dates in this import are day-first?"), not N items. Future dates flagged.
  Unseen formats (`Nov 17 2026`, `2026.11.17`) parsed by a small explicit list; else null + flag.
- Field bounds: beds integer 0–15; baths 0.5 steps 0–10; year 1800..next year.
- **Reject (field nulled, kept in audit, cannot win):** sentinel patterns `^(9{5,}|0+|1)$`,
  negatives, price < 1,000, sqft < 100.
- **Flag as suspicious (stays, shown):** robust z-score of log(value) > 3.5 (median/MAD within
  the import), price/ARV outside 0.2–1.5, sqft outside 300–15,000 (SFH/townhouse),
  price/sqft outside $10–$2,000. These catch the seed's placeholders without hard-coding them.
- ZIP: ZIP+4 → 5. 4-digit: leading-zero states (NJ, MA, CT, RI, NH, VT, ME, PR) → pad 0;
  else fill from a sibling, else from a unique known ZIP for the city with that prefix, else
  flag.
- Row quarantined (never deleted) only when it has no usable address.

### 6.2 Dedupe and resolution

- Block on (state, canonical city, house number). Same normalized street + unit → same house.
  Street-name near match (edit distance ≤ 1 or Jaro-Winkler ≥ 0.92, street name only) →
  merge automatically only if ids also match, else a near-duplicate review item. Different
  unit never merges. `id` match alone never merges.
- **Surrogate house_id** assigned once; `raw_row → house_id` stored. New rows match against
  every address ever seen for a house, so a later address fix does not split the house.
- Per field, among non-rejected values: a strict majority of sources agree → take it.
  Otherwise: price and physical facts (sqft, beds, baths, year, lot) → **review item**, with
  the precedence winner as the baseline suggestion; address/city/zip → precedence.
  Precedence (author-approved):
  - physical: County → Legacy → Partner → Agent → Manual
  - market (price, status, days_listed): Partner → Agent → County → Legacy → Manual
  - address/city/zip: County → Partner → Agent → Legacy → Manual
  - estimates (ARV, repair, rent): majority, else median of valid values (builder's call).
- Missing fields filled from siblings (logged "filled from R0051 (county)"). Missing with no
  sibling → null, house marked **incomplete**, not queued. AI never guesses physical facts.
- Across imports: "newer" = later batch. For market fields a later batch wins over an earlier
  one of equal or higher precedence; within one batch, majority/precedence as above.
- Review items are **grouped per house** (one card, several field decisions).

### 6.3 Golden table = recompute

`golden = f(active batches' raw rows, human decisions, house links)`, recomputed after each
import / decision / rollback (milliseconds at this size). Re-import is idempotent (row hashes).
Rollback = mark batch inactive + recompute. Human decisions attach to **house_id + field +
fingerprint of the candidate values the reviewer saw**; they replay while the fingerprint
matches; a new conflicting value opens a new review item. Merge / keep-separate choices are
stored as house links. Every derived change writes an audit event (actor rule / ai / human,
from, to, reason, batch, time).

### 6.4 AI layer

- Providers via LangChain `init_chat_model`: **Gemini** (`google_genai:`, free key, primary),
  **Grok** (`xai:` if the free key works). OpenAI, Anthropic, Hugging Face (OpenAI-compatible
  router `https://router.huggingface.co/v1`, experimental) are supported in code and hidden
  when no key is set. Dropdown lists only keyed providers.
- One seam: `get_structured_model(provider, model)`; tests monkeypatch it.
- Structured output with `include_raw=True` (parse failure → "AI unsure", counted):
  ```
  Suggestion: action (pick_value | edit | merge | keep_separate | unsure), value | None,
              candidate_source | None, explanation (≤200 chars), evidence [str],
              confidence (low | medium | high)
  ```
- **Spelling fallback:** strings the rules cannot resolve (city not matched; street suffix
  unknown) go to the model in **one batched call per import**, with the closed city list as an
  enum. Applied only if the deterministic verify passes (result in the closed list, edit
  distance ≤ 2 from input); actor `ai`, record `ai_corrected = yes`, audit stores provider,
  model, confidence, reason. Otherwise → review item.
- **Review suggestions:** every review item gets a suggestion + one-line explanation. Verify:
  `value` must be one of the candidate values (or None); `merge` must also pass the
  deterministic near-match check. Coarse confidence buckets, not floats.
- AI failure never blocks an import: rules complete; items fall to the queue as "AI unsure".
- **Spend guard:** global concurrency semaphore, daily call budget counter in Postgres
  (past budget → "AI unsure"), seed import suggestions precomputed/cached, scorecard live run
  limited to once per 10 min per provider, low `max_tokens`, cheapest model per provider.
- **LangSmith:** `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`; off in
  tests. Retention is 14 days on free → also save screenshots in `ai-history/`.

### 6.5 Review graph (LangGraph, layered on `decide()`)

`decide(item, action, value, actor, ai_suggestion)` is the only writer of decisions + audit;
idempotent (unique (item_id, decision_seq)). The queue works without the graph.

State: `item_id, kind (price|physical|zip|near_dup|date_batch), context, examples,
suggestion, attempts, decision`.
Nodes: `gather` (pure reads + `store.search(("decisions", kind), limit=3)`) → `suggest`
(LLM; failure → None) → `verify` (deterministic; fail and attempts < 1 → suggest, else
"AI unsure") → `human` (`decision = interrupt({...})`, nothing else in the node) → `apply`
(`decide()`, then `store.put(("decisions", kind), item_id, ...)`, an upsert).
- Thread id `"{workspace_gen}:{import_id}:{item_id}"`. Started lazily / in capped
  BackgroundTasks after import; start only if `get_state` is empty. Item page polls (HTMX)
  while "AI thinking". Resume via `Command(resume=...)` from the Approve/Reject/Edit POST,
  guarded by `SELECT … FOR UPDATE` on the queue row.
- Persistence: one sync `psycopg_pool.ConnectionPool` on Neon's **direct** URL
  (`autocommit=True, prepare_threshold=0, row_factory=dict_row`, `check=check_connection`,
  small max), shared by `PostgresSaver` and `PostgresStore`; `.setup()` in the FastAPI
  lifespan. All sync (plain `def` routes).
- Item page shows the step timeline (suggest → verify → retry → waiting → human action),
  linked to LangSmith traces. History page reads the audit table only; comments are a plain
  table.
- **Memory:** past human decisions, namespace `("decisions", kind)`, latest 3 as examples.
  The suggestion panel shows "Based on N past decisions" with links. Scorecard runs use
  `("eval", run_id)` (starts empty) → no answer-key leak. Claim: memory is used and cited;
  no claim that it raises the score.
- Video moment: leave an item pending, redeploy, open it, resume.

### 6.6 Screens

1. **Landing = manager screen for the latest import** (seed pre-imported on first boot and by
   "reset demo"): rows, distinct houses, merged, quarantined; fixes by problem type split rule
   vs AI, before/after counts; open review items (link); data quality %; per-source table;
   scorecard panel; import history table (with rollback). Upload form here.
2. **Review queue**: per-house cards (candidates with sources, rejected values struck through,
   AI suggestion + explanation + "based on past decisions"), Approve / Reject / Edit /
   Comment. Mobile: stacked cards.
3. **House history**: every audit event, AI suggestions, comments, step timeline.
4. **Export**: golden CSV with `ai_corrected`, `house_id`, `complete`, link to history.

**Data quality %** = houses that are valid, complete, and have no open review item ÷ all
houses (quarantined rows stay in the denominator). Shown with field-level completeness and
counts of auto-resolved vs human-resolved items. Per-source table: share of each source's rows
needing a fix or having a rejected value.

### 6.7 Scorecard

- **Seed truth:** 30 clean houses, matched by address key. Shows dedupe P/R, field accuracy
  (price, physical, zip, city), rejected-placeholder catch rate, and **baseline rows**:
  precedence-only vs majority+review on price (29/30 vs 30/30 after human), AI suggestion vs
  precedence baseline.
- **Corruptor** (`app/corruptor.py`, seeded): 30–50 new synthetic houses (incl. NJ/MA
  leading-zero ZIPs), 2–4 copies across shuffled sources, ~30% cloned-attribute distinct houses
  with id collisions. 8 distortion families with an answer key:
  - seen: case/whitespace, alias-map city, seed placeholders, ZIP+4 / 4-digit, mixed date
    formats;
  - held-out (frozen before rules are tuned): edit-1/2 street and city typos, new sentinels
    (0, 99999999, -1), unseen formats (`Nov 17 2026`, `Av`, `Str`, `#2`).
  Report fixed-right / fixed-wrong / flagged / let-through, seen vs held-out, 3 seeds; a wrong
  auto-fix costs 2× a flag. No review items answered in eval runs (pending = flagged).
  **AI vs difflib baseline** on held-out typos is a scorecard row per provider.
- Results cached in Postgres per (provider, seed) with timestamp; a CLI writes them; the
  in-product "Run" button is rate-limited (§6.4).

## 7. Build order and cut line

1. Skeleton deployed (Render + Neon, `/health`) — checkpoint 1.
2. Rules + pytest (normalize, validate, dedupe key, resolution).
3. Pipeline (pure `run(rows) -> Result`) + recompute golden + audit + export + summary —
   checkpoint 2: import→export live.
4. Queue (plain rows, `decide()`), history, landing, mobile CSS — **checkpoint 3: floor
   complete and deployed.**
5. AI layer (Gemini first, then Grok), spelling fallback, suggestions, spend guard.
6. Review graph on top of `decide()`.
7. Scorecard on seed truth with baselines.
— **cut line** —
8. Corruptor + held-out scoring + cached per-provider rows.
9. Memory.
10. Docs (README, AI_LOG, DECISION_LOG, ai-history, trace screenshots), keep-warm, video.
(Docs are written incrementally; step 10 is finishing them.)

## 8. Left to the builder

Exact difflib/Jaro thresholds within the ranges above; default model ids per provider
(verify current free-tier models); table schema details; CSS (light classless framework is
fine); page layout details; estimate-field resolution details.

## 9. Repo layout

```
app/main.py  app/db.py  app/schema.sql
app/normalize.py  app/validate.py  app/dedupe.py  app/resolve.py
app/pipeline.py  app/persist.py  app/ai.py  app/review_graph.py
app/scorecard.py  app/corruptor.py  app/templates/  app/static/
tests/  scripts/  data/  docs/  ai-history/
render.yaml  requirements.txt  README.md  AI_LOG.md  DECISION_LOG.md
```
