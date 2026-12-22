# Task 8b + 9b + 12 report: AI, review threads and memory wired into the app

Branch: worktree-agent-a677b12d93b49b82d (from feat/data-trust 9da9292). Test DB: localhost:55432/t8b.
Commits: 0226247 (8b persist), 0adc356 (9b/12 graph and memory), d88e6ac (app wiring).

## Part A: 8b, AI in import
- `persist._ask_ai_city`: a pure `run()` pass with a collector finds the unresolved city strings. Then one `ai.spend(pool)`
  and one provider call, all **before** `LOCK`. Strings already answered by active batches are skipped (read outside
  the lock; a stale read can only cause one extra ask). The result reaches `_import` as a lookup, so no provider
  call runs under `pg_advisory_xact_lock(4242)`. `reset_demo` does the same. Any exception, or no budget left, means no AI fixes;
  the import still completes. The old `# ponytail/upgrade` note is gone.
- Coordinator security addition: `_city_fn` stores only fixes for strings actually sent (`if s in miss`).
  `_ask_ai_city` filters the same way.
- main.py: an AI provider `<select>` in the upload and reset forms. Choices are `ai.available_providers()` plus "none". The choice
  is remembered in the `provider` cookie (httponly, lax). Default: first keyed provider, else "none". Unknown or unkeyed
  values are ignored. Import and reset pass `ai.ai_city_fn(p)` unless "none".
- AI unsure is counted: `landing_stats.ai_unsure` = non-superseded items whose thread ran and left no usable
  suggestion (null, from parse error, exception, budget or verify fail, or an `unsure` action). Landing shows "AI unsure: N".
- conftest strips provider keys and LANGSMITH_TRACING unless `RUN_LIVE_AI=1`, so the default suite never calls a provider.

## Part B: 9b, threads in the app
- lifespan: `PostgresSaver(pool)` and `PostgresStore(pool)` on the one shared pool (it already has autocommit, dict_row,
  prepare_threshold=0, which langgraph-checkpoint-postgres 3.3.0 requires; checked via context7 and the source). `.setup()` is called on both.
  The graph is built with `partial(persist.get_item|save_suggestion|decide, pool)`. Provider calls go through
  `_suggest`, which returns None for "none" without spending budget.
- No attribute stashing (9a item c): `start_review(graph, item_id, load_item)`, `start_pending(graph, ids, load_item)`,
  `resume_review(graph, item_id, action, value, load_item, decide_fn)`, `timeline(graph, item_id, load_item)`, and a public
  `config(item)`. The `build_graph` defaults now also use partials with `pool` (item d).
- After import and reset, `BackgroundTasks` runs `review_open(provider)`, which calls `start_pending` over the open items (3 workers;
  provider calls also capped by `ai._SEM`).
- The decide route calls `resume_review` (the one marked call site). It resumes only when `next == ("human",)`. When `next == ("apply",)`
  (the last apply raised, e.g. a bad edit value), it calls `update_state(as_node="human")` with the new decision and runs again. Otherwise it calls `decide()` directly.
- Item (a): `start_review` continues a thread that has values but stopped before `human` (`invoke(None)`). An in-process
  `_BUSY` set stops two runs of one thread (`# ponytail:` one worker only).
- Item (b): `test_concurrent_double_resume_one_decision` uses the real DB and PostgresSaver/Store: two threads resume → 1 decision
  row, 1 memory item.
- `_item.html`: a step timeline (`<details>`, node, note, time) and "AI thinking…". While it shows, the card has
  `hx-get="/items/{id}" hx-trigger="every 2s" hx-swap="outerHTML"`; the returned card drops it once the thread waits for
  a human or is done, so polling stops. New `GET /items/{id}`: the card for htmx, a full page (`item.html`) otherwise.

## Part C: 12, memory
- gather: `store.search(ns(kind), limit=3)` → examples (`{field, candidates, chosen, action, item_id}`), passed to suggest.
- apply: `store.put(ns(kind), str(item_id), {field, candidates, chosen, action})`, only when `decide()` returned True.
  `chosen` mirrors decide: the edit value, merge/keep_separate, the approved verified suggestion, or else the baseline.
- `build_graph(..., eval_run=None)`: when set, memory is `("eval", eval_run)` for both read and write.
- The card shows "Based on N past decision(s)" with links to `/items/{id}`.
- Reset deletes the `("decisions",)` memories: item ids restart after reset, so old citations would point at the wrong items.

## Tests
New or changed: test_review_graph.py (stuck-thread retry, resume while not at human, failed-apply retry,
test_apply_writes_memory_upsert, memory chosen per action, test_gather_reads_latest_three [real PostgresStore],
test_eval_namespace_isolated; existing tests moved to the explicit helper params); test_persist.py
(test_ai_city_runs_before_lock_and_spends_once [checks lock 4242 is free during the call, ai_calls = 1, stored answers
not asked again], test_ai_city_unrequested_fix_not_stored, test_import_completes_when_ai_city_raises); test_web.py
(test_provider_dropdown_hides_unkeyed, test_import_completes_when_provider_raises, test_decide_resumes_thread_and_remembers,
test_concurrent_double_resume_one_decision, test_card_polls_only_while_thinking,
test_card_cites_past_decisions_and_reset_forgets); test_ai_live.py.

RED (before implementation; tests/test_review_graph.py tests/test_persist.py tests/test_web.py tests/test_ai_live.py):
```
______________ test_resume_after_failed_apply_uses_new_decision _______________
    def test_resume_after_failed_apply_uses_new_decision():
FAILED tests/test_review_graph.py::test_runs_to_interrupt_with_suggestion - T...
FAILED tests/test_review_graph.py::test_verify_failure_retries_once_then_unsure
FAILED tests/test_review_graph.py::test_resume_applies_decision_via_decide - ...
FAILED tests/test_review_graph.py::test_resume_twice_one_decision - TypeError...
FAILED tests/test_review_graph.py::test_start_review_is_noop_when_thread_exists
FAILED tests/test_review_graph.py::test_start_pending_skips_failures - TypeEr...
FAILED tests/test_review_graph.py::test_start_review_retries_stuck_thread - T...
FAILED tests/test_review_graph.py::test_resume_while_not_at_human_falls_back_to_decide
FAILED tests/test_review_graph.py::test_resume_after_failed_apply_uses_new_decision
FAILED tests/test_review_graph.py::test_apply_writes_memory_upsert - TypeErro...
FAILED tests/test_review_graph.py::test_memory_chosen_value_per_action - Type...
FAILED tests/test_review_graph.py::test_gather_reads_latest_three - TypeError...
FAILED tests/test_review_graph.py::test_eval_namespace_isolated - TypeError: ...
FAILED tests/test_persist.py::test_ai_city_runs_before_lock_and_spends_once
FAILED tests/test_persist.py::test_ai_city_unrequested_fix_not_stored - asser...
FAILED tests/test_persist.py::test_import_completes_when_ai_city_raises - Run...
FAILED tests/test_web.py::test_provider_dropdown_hides_unkeyed - assert ('val...
FAILED tests/test_web.py::test_import_completes_when_provider_raises - Attrib...
FAILED tests/test_web.py::test_decide_resumes_thread_and_remembers - Attribut...
FAILED tests/test_web.py::test_concurrent_double_resume_one_decision - Attrib...
FAILED tests/test_web.py::test_card_polls_only_while_thinking - AttributeErro...
FAILED tests/test_web.py::test_card_cites_past_decisions_and_reset_forgets - ...
22 failed, 29 passed, 1 skipped in 46.87s
```
GREEN: test_review_graph 13 passed; test_persist 17 passed; test_web 21 passed.
Full suite: `148 passed, 1 skipped in 66.03s` (the skip is the live smoke). Baseline before the work: 132 passed.

## Live smoke (run once)
PASS. Model `google_genai:gemini-3.1-flash-lite`, 4347 Ash Ave price item (322000 legacy vs 341000 county):
`Suggestion(action='pick_value', value=341000.0, candidate_source='county', confidence='high')`, verify true.
LangSmith project `data-trust`, tracing on: **the trace upload failed with 403 Forbidden** (`/runs/multipart`), so no trace
was recorded. The key needs write access or replacing before the controller captures a trace. Noted in ai-history/README.md.
(An earlier attempt failed at collection, ModuleNotFoundError from the pytest.main runner, before any provider call.)

## Deviations and decisions
- **Lazy start, no start at boot.** The first version started reviews in a thread at boot. Each Postgres checkpoint write costs about 125 ms here,
  so every client test waited about 8 s. Now an open item whose thread is not yet waiting for a human counts as "thinking", and the
  card's poll schedules `start_pending([id])`. That starts it, or continues one a crash or redeploy cut off (spec: "started lazily").
  Seed items on first boot start when their cards are first viewed. `# ponytail:` an item that always fails retries every 2 s.
- **durability="exit"** on every invoke: one checkpoint per run (at the interrupt, the end, or an error), not one per step.
  Stuck-thread retry still works because an error exit saves the state.
- Helper signatures take `load_item` / `decide_fn` explicitly, which replaces the stashed graph attributes.
- `apply` writes memory only when `decide()` returns True, so a losing concurrent resume or a superseded item stores nothing.
- Memory values add `item_id` when read back (from the key) for the card links; the stored value is exactly
  `{field, candidates, chosen, action}`. An edit's `chosen` is the form string (e.g. "322000").
- A decision made while the AI is still thinking goes to `decide()` directly (no graph run), so it is not written to memory.
- Provider per item lives in process memory (`PROVIDER`); after a restart unfinished threads use the default provider (`# ponytail:`).
- UploadLimit middleware is untouched, as asked.

## Concerns
- LangSmith 403: no trace for the live run.
- Card render calls `get_state` per item (queue N+1 grows); `# ponytail:` noted at /queue.
- No links from the timeline to LangSmith traces (spec 6.5 mentions them); skipped because tracing does not upload yet.
