# AI History

Index of the AI-assisted work behind this project.

- `00-planning-qa.md`: planning Q&A from before the build clock started.
- Build transcript: the exported Claude Code session that built the app (subagent dispatches, review rounds, fix rounds). The build ledger and task briefs are not copied here; `DECISION_LOG.md` and `AI_LOG.md` summarize the decisions and the review findings.
- LangSmith traces of the in-product AI calls, project `data-trust` on aws.smith.langchain.com.
  - Traces: LangSmith project `data-trust` on aws.smith.langchain.com (account region AWS; set `LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com`). Production review threads and the live smoke test trace there.

## Live AI smoke (Task 8b, 2026-12-21)

- `tests/test_ai_live.py::test_gemini_structured_suggestion`, run once with `RUN_LIVE_AI=1` and the real key.
- Model `google_genai:gemini-3.1-flash-lite`. Item: 4347 Ash Ave list price, candidates 322000 (legacy) vs 341000 (county).
- Result: PASS. `Suggestion(action='pick_value', value=341000.0, candidate_source='county', confidence='high',
  explanation='The county record is the most reliable source for current property list price data.')`; `verify()` true.
- LangSmith (`LANGSMITH_PROJECT=data-trust`, tracing on): the trace upload was refused with `403 Forbidden` on
  `/runs/multipart`, so this run has no trace. The API key needs write access to the project (or a new key) before
  the trace screenshot can be captured.
