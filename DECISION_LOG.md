# Decision Log

## The user and the problem, in my own words

<!-- owner: review in your own words -->
The user is a data manager who gets property listings from five sources that disagree: duplicate houses, many city spellings, missing ZIPs, placeholder values. Success is opening one screen and seeing what arrived, what was fixed, what needs a decision, how far to trust the result and which source is worst, and getting one golden record per house with a trail for every change.

## Five decisions I made

1. **Decision:** House identity is the address only. **Options:** match on `id`; match on same attributes; match on address. **Why:** `id` is reused across up to 5 addresses, and 90 seed houses copy a clean house's attributes onto a new street. The address key scored precision 1.00 and recall 1.00 on the 30 truth houses. (Technical)
2. **Decision:** Conflicting values go to majority of sources, and a tie on price or physical facts becomes a review item. **Options:** source precedence only; a 10% price-difference gate; majority then human. **Why:** real seed splits are 5-6%, so a 10% gate never fires. Precedence alone and majority alone both get 29/30 prices. The one they miss is 4347 Ash Ave, a 1-1 tie: precedence silently writes the county's 341,000, majority leaves it blank for review, and a human picking 322,000 makes it 30/30. (Product)
3. **Decision:** The AI picks among given candidates, or says unsure, and `verify()` gates every suggestion. **Options:** AI cleans values; AI fixes anything; AI picks among candidates. **Why:** a model that can invent a value corrupts the golden table with confident text. The human stays the authority. (Product)
4. **Decision:** The golden table is a recompute from active batches, human decisions and house links. **Options:** mutate rows in place; recompute. **Why:** rollback becomes "mark the batch inactive and recompute", re-import is idempotent by row hash, and every change can be audited. It takes milliseconds at this size. (Technical)
5. **Decision:** Render free web service with Neon free Postgres, kept warm by a GitHub Actions ping. **Options:** Render, Fly, Railway, Vercel; SQLite or Neon. **Why:** $0, deploys from the repo, and LangGraph's Postgres checkpointer and store need real Postgres. The direct (unpooled) URL is used because the pooled one breaks session features. (Hosting)

Other decisions (human decisions across imports, LangGraph per review item, htmx UI, scorecard honesty, open demo access, parallel worktrees, the dedupe CPU budget) are in [docs/build-notes.md](docs/build-notes.md).

## Assumptions

- The data manager reviews a few hundred rows at a time, not millions. If files were huge, the recompute and the writer lock would need to change.
- The seed CSV is representative: five labelled sources, US addresses, placeholders such as 9999999 and 1200. A new source with other quirks would need new rules and new corruptor families.
- Nobody uploads real personal data to the public demo. Rows and prompts go to LangSmith when `LANGSMITH_*` is set.
- One person uses the demo at a time. If that is wrong, reset and rollback collide, and a login and per-user data become necessary.
- The spec's thresholds were estimates. Where the file disagreed, the code follows the file (see spec corrections in [docs/build-notes.md](docs/build-notes.md)).

## What I cut

- Login and roles. The reviewer must be able to click without signing up, and an Origin check stops cross-site wipes.
- Multi-worker scaling. Review threads and run caps live in process memory.
- Keyboard browsing of the parcel grid.
- LangSmith trace links on the item timeline. Traces are in the LangSmith project.
- An editable rules UI, live feeds and charts.

Each would take longer than the value it adds for a 24 hour demo.

## What broke

Each item was found in review or in a live check and fixed with a regression test. The full table is in [docs/build-notes.md](docs/build-notes.md).

- A re-import erased a human's decision. A prior human decision is now never auto-changed.
- A cold start after a full rollback re-seeded the database and wiped decisions, comments and audit. It now seeds only when no batch ever existed.
- An empty edit or approve wrote a null human decision, which crashed later imports. It is now refused.
- Human ZIP, date-format and merge decisions were audited as actor "rule". They are now "human", scoped to the decided field.
- The golden table and export lacked state. Added, and the live backfill was verified.
- Dedupe was a CPU denial of service under the writer lock. It now has a global budget of fuzzy comparisons, and skips are counted on the landing page.
- The 5 MB upload cap ran after the body was spooled. It is now checked before.
- Render pushes did not auto-deploy, because the repo was linked by URL without the Render GitHub app. `render-deploy.yml` now calls the Render deploy API.
- Cached CSS stayed stale after the redesign. The stylesheet URL now carries a content hash (`?v=`).
- A security review led to caps: a 20k-character prompt cap checked before budget spend, queue and house paging at 100, a 20k active-row cap including re-activation, an exact 50-comment cap under lock, eval runs on the daily AI budget, and a fixed audit reason for AI city fixes.

## Hosting and cost

Render free web service, Neon free Postgres, a Gemini free-tier key and LangSmith free tier. $0 per month. Every push to `master` deploys through `.github/workflows/render-deploy.yml` (secret `RENDER_API_KEY`), and `keepwarm.yml` pings `/health` every 10 minutes.

What breaks first at 1,000 users:

1. The single worker and the global writer lock. Imports queue, and sync routes share one threadpool.
2. Shared state. One demo dataset means people reset and roll back each other's work.
3. The AI budget. 300 calls a day is gone in minutes, then everyone gets rules-only review.
4. Neon free storage and compute hours. The audit trail only grows.
5. Cold starts on the small free instance.

## If I had one more week

<!-- owner: review in your own words -->
1. Per-session data and a login, because shared state breaks first for real users.
2. Several workers, with the review-run caps moved into Postgres and imports queued.
3. LangSmith trace links on the item timeline, and keyboard browsing of the parcel grid.
