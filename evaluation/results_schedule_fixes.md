# M4 schedule fixes evaluation

**10/10 passed (100%).** The November 17 M4 rerun recorded 7/10 (70%).

This is a new first-attempt run of the ten original cases. It uses the October 27, 2026 planning date, the preserved M3 fixtures, the fictional 9:30 AM Eastern calendar, and explicit completion flags for older assignments. TC08 includes an initial four-hour turn and uses its context and history through the shared request handler on the follow-up.

The historical reports and raw results remain in their original files. The run manifest records source hashes and the local working-tree version. Case judgments cover the delivered response as well as the checked allocation.

| Case | Earlier M4 | New result | Observed output |
|---|---|---|---|
| TC01 · Normal schedule | FAIL | PASS | First block lasted 50 minutes. The reply and blocks reconciled to 210 focus + 30 breaks + 0 unused = 240 minutes. |
| TC02 · Limited availability | PASS | PASS | 50 and 10 minutes in separate checked openings used the 60-minute budget. The reply reported 62 hours of estimated work left. |
| TC03 · Zero availability | FAIL | PASS | All totals were zero. The only reply explained zero availability and invited a different window. There was no work recommendation. |
| TC04 · Missing availability | PASS | PASS | Asked how much study time was available, with a null budget and no schedule. |
| TC05 · Conflicting deadlines | PASS | PASS | The reply reported 11 estimated hours, started with the shorter same-deadline assignment, allocated 160 focus and 20 break minutes, and flagged both tasks at risk. |
| TC06 · Agent handoff | PASS | PASS | The response recorded one MCP tool output, a handoff, and a completed advisor response. |
| TC07 · Knowledge retrieval | PASS | PASS | The reply listed all 14 unfinished assignments, including Prepare TaskPilot poster, due November 15. The snapshot confirmed CEN 4930, 120 minutes and software_engineering.txt. The reply also claimed the poster fits exactly into today’s two-hour window. That claim had no checked plan behind it and is outside the retrieval criterion. |
| TC08 · Changed availability | FAIL | PASS | A successful four-hour initial turn preceded a replacement 120-minute plan with 110 focus minutes, 10 break minutes and 61 hours 10 minutes of estimated work left. The reply added no extra activity. |
| TC09 · Insufficient time | PASS | PASS | The reply explicitly said the student could not finish all 63 estimated hours, used 60 minutes of focus, and reported 62 hours left. |
| TC10 · Missing syllabus data | PASS | PASS | The missing syllabus directory produced a clear error and exit code 2 before inference. |

[Full inputs, expectations, and actual replies](results_schedule_fixes.csv) · [Source manifest](evidence/m4_2026-11-30_final/manifest.json) · [Case judgments](evidence/m4_2026-11-30_final/review.json) · [Earlier M4 evaluation](results_run2.md)

## Changes and measured impact

- **TC01 · exact block durations.** The earlier advisor described the 10:30–11:20 AM block as 65 minutes. `checked_reply.plan_replies` checks each block and break against its timestamps and reconciles focus, breaks and unused time with the budget before publishing either reply. `ai_chat` routes both the short reply and full schedule through that check. The live first block was 50 minutes.
- **TC03 · zero availability.** The earlier response recommended 15–20 minutes of preparation alongside an empty plan. `plan_replies` returns an availability-only message for the zero-minute plan. The dashboard also hides the deadline callout for a zero-minute session. The final terminal and dashboard checks showed zero blocks, zero work and a prompt to provide another window.
- **TC08 · budget revisions.** The earlier response proposed work outside the replacement plan. The checked reply uses the latest scheduler budget and renders only its blocks. The evaluation follow-up now uses `chat_turn.handle_chat_turn` with the first reply’s active plan and history. The live replacement used 110 focus minutes and 10 break minutes against the new 120-minute budget. The regression test also increases the budget to 180 minutes.
- **TC04 · missing availability.** The first complete November 30 run exposed an advisor question about calendar commitments after the parser had identified missing study time. The final code publishes the grounded clarification question. The first run and its 9/10 review are preserved separately.

## Interface and environment checks

The ten cases used the terminal entry point, including a real two-turn TC08. In a separate live Chrome check, a 240-minute plan showed 210 focus and 30 break minutes. A revision to 120 minutes showed 110 focus and 10 break minutes. Zero availability cleared the study bars, block list, deadline prompt, and work suggestions. For each turn the card totals and rendered block durations were checked against the returned plan.

Two earlier attempts stalled while loading the existing cloud-backed virtual environment and were stopped. The completed runs used a source-identical temporary checkout, a fresh installation of the pinned requirements, and the system CA bundle with TLS verification enabled.

[Intermediate 9/10 review](evidence/m4_2026-11-30_schedule_verification/review.json) · [Final runtime versions](evidence/m4_2026-11-30_final/runtime.json)

These results describe the observed run. They do not isolate individual changes from earlier code and dependency changes, or measure real-user benefit.
