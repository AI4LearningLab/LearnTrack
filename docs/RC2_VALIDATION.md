# RC2 — pipeline correction and scenario regression

## Scope and reproducibility
This is an engineering development release candidate, not a validated educational intervention. Original signed manifests, domain datasets, dialogue datasets, backups, v1 mastery policy, v1 common tutor prompt and Git bundle remain unchanged. The RC2 code is not the previously signed research checkout. Do not use it for the old paid held-out runs. Complete development evaluation, independently review labels, then obtain a new approved research freeze before confirmatory testing of RC2. Old completed runs remain readable; unfinished paid runs from RC1 must run in their original checkout or be replanned as development runs.

## Findings and fixes
| Finding | Correction | Status |
|---|---|---|
| B3 v1 contains concept estimates and misconception status but not the student reasoning behind them. D01 B2 can exploit richer history. | Optional `composer-evidence-v2` adds bounded, accepted, finalized, unsuperseded decisive evidence excerpts and tentative analyzer reasons for relevant KCs. Maximum eight excerpts, with character caps. No new LLM call. | Offline verified; quality effect unmeasured. |
| D01 B3 factorial answer failed at zero although it referred to zero as a base case. | Common tutor v2 requires input assumptions and boundary tracing, identically for B1–B5. | Prompt verified; actual generated code not guaranteed correct. |
| A batch of positive and negative observations for a previously counted opportunity could leave its older decisive observation eligible. | Gate marks the mixed batch as conflicting with the earlier finalized event; existing state-manager supersession path handles retraction. | Gate unit test passed; database integration pending. |
| Blank/truncated tutor output could be treated as success. | Shared provider text generation rejects empty or MAX_TOKENS results as explicit failures. | Mock provider regression passed. |
| V2 replay could otherwise obscure failed historical or final-query analysis. | Development v2 run rejects incomplete analysis instead of generating a misleading completed item. | Source checked; database integration pending. |
| Existing research export omitted intermediate analysis and state traces. | Researcher/admin-only full diagnostic export includes stored analyzer outputs, evidence gate results, turn states, final-query analysis and tutor prompts/results. No extra paid calls. | Access-control test passed; real database export pending. |

## Test execution in authoring environment
- 74/74 scenario engineering regression cases: 318 historical turns and 74 final-query analyses using **scripted test-provider outputs**, with 370 condition prompt builds (B1–B5). The reference policy comparison uses actual project functions but no PostgreSQL transactions or live provider requests. Draft labels are not independent ground truth. Test fixtures were migrated from prior synthetic draft annotations for base scenarios and existing author-intent files for extension scenarios; four revised base scenarios received engineering fixture labels. Final target identification in the harness is scripted, not measured. Test-only material must never enter real prompts or be interpreted as educational accuracy.
- 172 passed in the first selected offline suite; 53 passed in a separate nonoverlapping suite; 2 additional exhaustive short-length policy tests passed: 227 completed passing tests in total. The reference suite also passed its original 216 sequence subtests, and the 1- and 2-event exhaustive policy comparisons passed. The 2,985,984-sequence length-3 test was not completed within this execution environment. Full SDK tests, live Gemini/OpenAI/Anthropic, PostgreSQL/Neo4j integration, Docker build and browser end-to-end remain unverified here. Do not interpret this as a full-suite pass.
- Python source compilation, JavaScript syntax check, Compose YAML parsing and RC2 experiment configuration schema validation passed.
- No live API credentials or Docker engine were available; no new real experiment was run and no charges were incurred by these tests.

Per-scenario results: `docs/test_outputs/rc2_scenario_regression.json`. The `backend/tests/fixtures/scenario_intents.json` file is test-only and must not be supplied to a provider or a blinded reviewer.

## Test on your machine
Install the test dependencies in a separate test environment (not the research database). From `backend` with the project's Python version and dependencies:

```sh
python -m pytest -q tests/test_rc2_scenarios.py tests/test_rc2_regressions.py
python -m pytest -q -m 'not live'
```

The second command includes long-running exhaustive checks. For PostgreSQL/Neo4j tests follow the existing test documentation and supply isolated test database configuration; never use the valuable live research database. Integration tests may reset data. No live test is run by these commands.

## D01 live pilot
In the browser research workspace, plan a NEW development run with `context_version: composer-evidence-v2`. Use D01 with B1/B2/B3; optionally add B5 and B4 (B4 requires a summary model). Check the estimated cost before confirming. Run and inspect all items. Use **Export full pipeline diagnostics** for the new run and, if still available in the database, the earlier D01 run. Compare each observation, eligibility, opportunity, state and prompt. A correct fixture trajectory is N,N,P,P,N → NEEDS_SUPPORT/CANDIDATE, NEEDS_SUPPORT/ACTIVE, DEVELOPING/ACTIVE, CONFIDENT/RESOLVED, DEVELOPING/CANDIDATE with conflict. The last two evidence excerpts should be the correct 4,2,0 explanation and the recurrence of automatic termination. Actual LLM extraction may differ. Compare old and new outputs using blinded reviewers; do not claim an improvement from this expected trajectory or a single pilot.

The `experiments/configs/rc2_*_gemini.json` files provide one-scenario and two complete development-split configurations. They are planning examples only. For CLI use copy into the container (e.g. `docker compose cp experiments/configs/rc2_d01_gemini.json backend:/tmp/rc2_d01.json`) then `docker compose exec backend python -m app.cli experiment plan --config /tmp/rc2_d01.json`. Review and confirm the exact estimate through the UI before starting. Model IDs come from the previously supplied configuration; verify account access. No config automatically executes paid work.

## Research interpretation
D01 response quality can differ because of analyzer errors, state errors, context loss or stochastic tutor generation. The provided previous response export did not expose the real intermediate trace, so the actual cause of its weaker B3 result is not yet established. The changes target demonstrable software defects and a concrete information bottleneck; they are not proof B3 beats B2. Keep B2 and B4 strong. Compare across 24 development scenarios, then freeze the method and use appropriately independent held-out evaluation. Report latency and cost including analyzer calls, retries and failed items. The current price and token estimates are approximate and not a hard provider-side spending cap.
