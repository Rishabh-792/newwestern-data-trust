# Voiceover script for `demo-take2-2560x1440.mp4` (4:54)

Recorded on the live site on 2026-12-22, full screen at 2560×1440. Times are in the edited video. Each line fits its slot at about 2.3 words a second, so a calm pace lands on time.

Claude Code drafted this script; I read it from a timed teleprompter and recorded the voiceover. What I said differs in places. Three factual slips were cut in editing. Video: https://youtu.be/CZl58LGtdnM

| Time | On screen | Say |
|---|---|---|
| 0:00 to 0:10 | Overview: 62.5% ready, the house grid | This is for a data manager whose property listings come from five sources that disagree. The goal is one trusted record per house. |
| 0:10 to 0:19 | "What was fixed" table | 187 rows became 120 houses. 67 duplicates merged, all 66 city spellings fixed, and value conflicts down from eight to one. |
| 0:19 to 0:26 | Sources table, manual marked "Most fixes" | By source, the manual feed is the worst. About 60% of its rows needed a fix. |
| 0:26 to 0:46 | Scorecard: dedupe, field accuracy, baselines | The scorecard checks the result against the 30 houses that have a known clean answer. Dedupe is 100% on those, but that's 30 of 120 houses. Prices are 29 of 30, the same as just trusting the top source. The missing one is waiting for a person. |
| 0:46 to 0:53 | Review queue: 10 open decisions | The review queue has ten open decisions. Nine are ZIP codes and one is a price. |
| 0:53 to 1:05 | Ash Ave card: legacy 322,000 vs county 341,000, AI suggests 341,000 | 4347 Ash Ave. Legacy says 322,000, the county says 341,000, and the AI suggests 341,000. That's also what the top-source rule would have written. |
| 1:05 to 1:18 | Review steps open: gather, suggest, verify | The review steps show what ran: gather the evidence, get the AI's suggestion, then check that its answer is one of the real candidates. It can't invent a value. |
| 1:18 to 1:30 | "Decided 322,000 by you" | The clean file says 322,000, so I pick the legacy price over the AI. It's logged as my decision. |
| 1:30 to 1:40 | Cedar Blvd ZIP card: "AI is unsure" | Here the source sent a four-digit ZIP, 6414. It could be 64147 or 64148, and the AI says it's unsure. |
| 1:40 to 1:48 | Comment typed and posted | I leave a note saying why, and it stays on the item. |
| 1:48 to 1:56 | Pick 64147: "Decided 64147 by you" | Then I pick 64147. That leaves eight decisions. |
| 1:56 to 2:05 | Ash Ave house page: golden record, "How decided" | Every house has a golden record, and each field says how it was decided. List price now says human. |
| 2:05 to 2:17 | History: actor rule / human | The history has every change, who made it, rule, AI or human, and why. That's what you show someone who asks where a number came from. |
| 2:17 to 2:21 | Back to the overview | Back to the scorecard. |
| 2:21 to 2:29 | Field accuracy: list price 30/30 | List price is now 30 of 30, and that thirtieth one is my decision. |
| 2:29 to 2:45 | Baselines: 29/30 vs 30/30, AI vs precedence 0/1 vs 0/1 | So it's 30 to 29 against the baseline, and the difference is the human review step. AI versus the rule is zero of one each. That's a single sample, and here the AI was wrong. |
| 2:45 to 2:58 | Upload county-update.csv: 2 rows, now 121 houses | Imports have to be safe. This two-row county file adds one new house, so we're at 121. Its other row has a different price, and the existing sources outvote it. |
| 2:58 to 3:13 | Roll back county-update.csv: back to 120 | If an import turns out bad, I roll it back. The golden table is recomputed from what's left, so we're back to 120, and my decisions are still there. |
| 3:13 to 3:24 | GitHub DECISION_LOG: the user and the problem | The decision log is in the repo. It starts with who the user is and the problem they have. |
| 3:24 to 3:36 | "Five decisions I made" | The plan had a 10% price rule, but real splits here are 5 to 6%, so it would never fire. Now the majority wins and ties go to a person. |
| 3:36 to 3:45 | "What I cut" | I cut login, multi-worker scaling and keyboard browsing of the house grid to fit in 24 hours. |
| 3:45 to 3:54 | "What broke" | One bug: a re-import could overwrite a human's decision. Each bug got a failing test first, then the fix. |
| 3:54 to 4:03 | "If I had one more week" | With another week I'd add a login and per-user data, because shared state breaks first with real users. |
| 4:03 to 4:16 | GitHub AI_LOG: tools I used | I built it with Claude Code, with a separate agent and a review for each task. In the app, Gemini only suggests answers for review items. |
| 4:16 to 4:28 | "Where the AI was wrong" | Where the AI was wrong: one agent matched source names by substring, so an unknown source could pass as a trusted one. A security review caught it. |
| 4:28 to 4:37 | "How I verified the work" | 201 tests on a real Postgres database, the scorecard you saw, and a live check after every deploy. |
| 4:37 to 4:43 | "Full history" | The full AI history is linked here, with the build transcript and a LangSmith trace. |
| 4:43 to 4:53 | Back to the live overview | It's live at data-trust.onrender.com, and the code is on GitHub. Thanks for watching. |
