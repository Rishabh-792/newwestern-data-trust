# AI Log

## Tools

- Claude Code with superpowers skills: subagent-driven development, parallel implementer subagents in git worktrees, per-task spec and quality review, re-review loops.
- ponytail (minimal-code) mode.
- Automated security review on commits.
- Gemini (primary) and Grok in the product, via LangChain.
- LangSmith tracing.

## Three prompts that mattered

- (filled at Task 13)

## Where the AI was wrong

- Planning roundtable: a 10% price-difference gate was proposed; it never fires on the seed's real 5–6% splits and silently picks a wrong price. Replaced by majority-of-sources with tie → review.
- Planning: treating same-attribute rows as duplicates would merge 90 distinct cloned-attribute houses. Identity is address only.
- Build: source-label substring matching (security review).
- Build: unit regex missed `Apt #2` / `Apt. 2` (task review).
- Build: a fix left the old buggy fix_zip body as unreachable code (re-review caught it).

## How output was verified

- (filled at Task 13)

## Done without AI

- (filled at Task 13)
