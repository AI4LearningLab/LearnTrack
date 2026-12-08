# Stage 6 development run: descriptive summary (EXPLORATORY)

**Labels:** exploratory · development split only (D01–D08) · synthetic draft scenarios · descriptive only.
There are no quality metrics here. No reference labels exist yet: there are no human labels, and the LLM-assisted pilot labels are pending.

| | |
|---|---|
| Run | `d0362c48-62e1-48c8-9af3-fb0f521569c0` (COMPLETED 2026-12-10) |
| Model | gemini-3.5-flash-lite for analyzer, tutor, summary and direct update (researcher's choice, D-069) |
| Design | 8 scenarios × 8 conditions (A1, A1b, A2, B1–B5) × 3 repetitions = 192 items |
| Estimate | `e5d5e6e1…`, confirmed by the researcher; expected $0.78, upper $2.72, cap $3.26 |
| Spend | **$0.4456** at list price from recorded tokens (a free-tier key is not billed) |
| Calls | 411 recorded; 5 ended in transport errors (4 × 429, 1 × 503), and each was retried as a whole item |
| Voided runs | `73df824c` (model unavailable, D-069) and `79f73f6d` (quota noise, D-070). Do not analyse them. |

Raw numbers: `docs/test_outputs/stage6_dev_run_summary.json` (`scripts/experiments/dev_run_summary.py`).

## Items
- All 192 items COMPLETED and none is left FAILED. All 24 shared replays COMPLETED.
- State conditions: 78 student turns per condition, with **0 failed turns** in A1, A1b and A2.
- Final-turn state is non-empty in A1 24/24, A2 20/24 and A1b 18/24. Mean number of concepts in the final state: A1 1.46, A2 0.96, A1b 0.88. This describes the output only; it says nothing about accuracy.

## Tutor response length (characters, n = 24 each)
| | B1 | B2 | B3 | B4 | B5 |
|---|---|---|---|---|---|
| median | 2466 | 1823 | 2283 | 2070 | 1798 |
| p95 | 3390 | 2388 | 3042 | 2696 | 2469 |

## Per stage (successful calls)
| Stage | Calls | Median input tok | Median output tok | Cost (USD) | Retries |
|---|---|---|---|---|---|
| Analyzer | 103 | 2759 | 190 | 0.1258 | 13 |
| Direct update | 158 | 2139 | 66 | 0.1338 | 23 |
| Summary | 26 | 214 | 106 | 0.0087 | 1 |
| Tutor | 124 | 398 | 543 | 0.1772 | 14 |

Every successful call finished with `stop` (no truncation). Gemini reported 0 reasoning tokens.

**Latency is not reported.** In this run, `duration_ms` includes the pacing wait (up to 6 s) and the quota back-off (D-071), so it is not API latency. Later runs exclude the pacing wait.

## Operational notes
- The free tier allows 500 requests/day for this model. The run paused at that limit on 2026-12-09 and finished after the reset (D-071).
- One machine restart interrupted the worker. Resume reset the running item without duplicates.

## Not done yet
- Window sensitivity and v1 vs v2 (D-064, ANALYSIS_PLAN section 5) need reference labels. Those will be LLM-assisted pilot labels from claude-haiku-5-5 (D-065), which are being produced in a separate session, then human labels from Stage 7.
- No v2 policy exists. One will be defined from dev results only.
- D-035 (contradicting evidence) was approved by the researcher on 2026-12-10 (D-075).
