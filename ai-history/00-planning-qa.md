# Planning Q&A (before the 24-hour clock)

Tool: Claude Code (Opus) with the superpowers `brainstorming` skill, then 5 parallel review
subagents and a 2-round roundtable. The raw session log for this planning conversation is not
exported because it ran in a workspace that also holds unrelated personal files; this is a
faithful transcript of the challenge-relevant questions and answers. All build work after the
clock started is in the exported history next to this file.

## Q&A

1. **Which track?** AI laid out the three tracks with trade-offs and recommended Track 1
   (closest to the company's business). **Answer: Track 3, Messy Data.**
2. **Why this track / what should a reviewer think?** **Answer:** I've worked with this kind of
   data, and it fits my "I build the evaluation before the model" approach.
   AI profiled the messy file first (187 rows, 5 sources, `id` unreliable, price conflicts,
   placeholder values, 7 date shapes, truncated ZIPs, 27 city spellings) and found the
   date-separator pattern (dash = day-first, slash = month-first, zero counterexamples).
3. **Where does the evaluation live?** AI proposed a corruptor with an answer key plus scoring
   against the 30 clean houses. Options: in product vs developer-only. **Answer: in the
   product, keep it small.**
4. **When sources disagree, who wins?** AI proposed a per-field precedence table (county for
   physical facts, partner/agent feeds for market state) and a 10% price-review gate.
   **Answer: correct as proposed; review queue is human-in-the-loop.** (Gate later revised,
   see roundtable.)
5. **Fix / flag / reject policy?** AI proposed auto-fix (format, aliases, dates by separator,
   sibling fill), flag (conflicts, unresolvable ZIPs, ambiguous dates), invalid-field-not-
   record for placeholders, batch isolation and rollback. **Answer: fine, plus add a label
   column marking records corrected by AI.**
6. **What may AI do on its own?** Options: small fixes auto-applied and labeled / suggest only
   / AI decides merges too. **Answer: A (small fixes), with HITL: AI suggestions that a human
   approves, rejects, edits or comments on.**
7. **Manager screen, record history, export, no login with reset demo?** **Answer: all fine.**
8. **Stack?** Options: Python FastAPI + Postgres on Render / Next.js on Vercel / Streamlit.
   **Answer: Python. Also support all API providers (Hugging Face, OpenAI, Gemini, Claude).**
9. **Provider choice in UI or env?** **Answer: UI dropdown, compare providers in the
   scorecard.**
10. **Orchestration?** **Answer:** use LangChain/LangGraph with structured output, tools, a
    review layer and HITL; **add LangSmith for observability.** After discussing cost,
    briefly chose LangChain-only, then: **"LangGraph is better here: states, checkpoints,
    threads and memory. One graph per review item, connected end to end."**
11. **Memory?** AI proposed a cross-thread store of past human decisions feeding later
    suggestions. **Answer: yes, use it to improve suggestions over time.**

## Roundtable (5 Opus subagents, 2 rounds)

Lenses: builder check, grader (100-point rubric), data-quality engineer (ran analysis on the
file), LangChain/LangGraph architect (verified APIs against current docs), ship/scope.
Key findings that changed the design:
- The "same attributes, different address" rows are generator clones of the 30 real houses on
  90 new addresses, not duplicates. Flagging them would have created 432 bogus review items.
  Address is the identity (suffix-aware key: precision 1.00, recall 1.00 on the 30 truths).
- The 10% price gate never fires (real splits are 5–6%) and precedence silently picks the wrong
  price for 4347 Ash Ave → majority of valid sources, tie goes to review.
- `listed_date` has no ground truth → never scored or queued.
- City spelling is fixed by a fuzzy match against the known city list; an LLM is only a
  fallback that must beat that baseline.
- Golden table recomputed from batches + human decisions (idempotent re-import, simple
  rollback); surrogate house ids; decisions keyed by house + field + fingerprint.
- LangGraph layered on a plain `decide()` function; pooled Neon connection; lazy graph start;
  idempotent apply; scorecard runs use a separate memory namespace (no answer-key leak).
- Estimate ~9 focused hours with a cut line; public URL needs AI spend guards.

## Final decisions by the author

- Accept ~9 hours and report honestly.
- AI spelling = fallback after rules, `ai_corrected` label kept, scored vs baseline.
- Price: majority of valid sources, tie → review with precedence as the suggestion.
- Free tiers only, no paid keys: Gemini (free) and Grok are the available providers.
- Clock started 2026-12-21 16:35 PST. Build with subagent-driven development from a locked plan.
