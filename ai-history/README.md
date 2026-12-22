# AI History

Index of the AI-assisted work behind this project.

- [00-planning-qa.md](00-planning-qa.md): planning Q&A from before the build clock started.
- `claude-code-transcript.md`: the exported Claude Code session that built the app (exported with `/export`; local database password, emails and a local file path are redacted). It ends at 12:38 AM on Dec 22. The video work that followed in the same session is summarized in [../AI_LOG.md](../AI_LOG.md), and its script is in [video-voiceover-script.md](video-voiceover-script.md).
- LangSmith project `data-trust` on aws.smith.langchain.com. Public example thread (review item 10, the Ash Ave price conflict): https://aws.smith.langchain.com/public/9d1dd611-6818-44c6-a9a7-b54b101e6391/t The account region is AWS, so set `LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com`. Production review threads and the live smoke test trace there.

Decisions and review findings are summarized in [../DECISION_LOG.md](../DECISION_LOG.md) and [../AI_LOG.md](../AI_LOG.md).

## Live AI smoke (2026-12-21)

- `tests/test_ai_live.py::test_gemini_structured_suggestion`, run once with `RUN_LIVE_AI=1` and the real key.
- Model `google_genai:gemini-3.1-flash-lite`. Item: 4347 Ash Ave list price, candidates 322000 (legacy) vs 341000 (county).
- Result: pass. It picked 341000 from the county source with high confidence, and `verify()` accepted it. The test checks that the answer is a valid candidate. The clean file says 322000, so this answer was valid but wrong, which is why a human decides.
- The trace upload was refused with 403 until the AWS endpoint was set; later runs trace to project `data-trust`.
