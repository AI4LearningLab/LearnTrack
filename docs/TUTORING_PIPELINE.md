# Tutoring pipeline and experimental conditions (Stage 3)

Code: `backend/app/services/`.

| Step | Module | Notes |
|---|---|---|
| Learner snapshot | `learner_snapshot.py` | Read-only, immutable view; reasoner, selector and composer cannot write state. |
| Prerequisite reasoning | `prerequisite_reasoner.py` | reasoner-v1 (D-043). |
| Strategy selection | `strategy_selector.py` | strategy-v1, spec priority order (D-044). |
| Context + composition | `tutor_context.py` | One builder per condition; `compose()` enforces isolation (D-047). |
| B4 summary | `history_summarizer.py` | Gets only the rendered transcript and `prompts/history_summary.md`. |
| Research replay | `replay.py` | Experimental learners only; final query analysed, never committed (D-045). |
| Live turn | `tutoring_pipeline.py` | Runtime order 1–8 with fallbacks (D-048). |
| Audit | `run_recorder.py` | Every LLM call, success or failure, stored with exact composed messages and prompt hashes. |

## What each condition receives

| Condition | Builder | Historical information |
|---|---|---|
| B1 | `build_b1()` | none |
| B2 | `build_b2(transcript)` | complete fixed transcript |
| B3 | `build_b3(relevant_state)` | relevant evidence-backed state, no strategy |
| B4 | `build_b4(summary)` | ordinary LLM summary of the same transcript |
| B5 | `build_b5(relevant_state, decision)` | B3 + backend-selected strategy |

All five share the common policy, the task context line, the verbatim final question, the model, the temperature and the output budget (tested over all 44 scenarios). No builder accepts a scenario object, and a test checks that no scenario id, turn id, session id, category, target, provenance or review field appears in any prompt.

The tutor, analyzer and summary prompts have never been run against a live model yet.
