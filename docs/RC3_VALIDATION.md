# RC3 engineering validation

## Delivered behavior

- Same student's stored concept/evidence state available across sessions, even if current topic extraction is empty; explicit aliases are retrieval-only.
- Persistent explicit programming-language preference and editable teaching preferences; a legacy suggestion requires user confirmation.
- Direct database-backed progress report without any model calls, evidence or mastery changes.
- Optional array/indexing/linked-list implementation context for stacks and queues, not mandatory graph edges. No change to the authoritative 20-concept / 18-edge graph.
- Actual current-turn before/after snapshots (complete persisted state rows, misconception rows plus human-readable projection), analyzer output, gate results, opportunity, selected context/earlier task, prerequisite reasoning, strategy, exact model prompt, provider output, model timing and journal in owned student-session inspector.
- Failure/retry handling: no new evidence after unsuccessful setup; safe first processing on setup-only retry; tutor retries do not reapply evidence. Existing RC2 turns show legacy logs instead of fabricated snapshots.

## Executed validation

| Check | Result |
|---|---|
| Selected Python regression suite, including actual temporary PostgreSQL 16.2 integration tests and in-memory graph implementation | **390 passed, 12 deselected** |
| RC3-specific suite (includes 22 pure tests and 4 PostgreSQL tests) before final snapshot refinement | **26 passed**; all included again in the final 390 |
| Existing RC2 scripted scenario contract tests | Included in the final suite, all 74 scenarios passing |
| PostgreSQL migration 0004 -> 0005 on a populated test DB | Passed; user, session, message, preference and state retained |
| Actual authenticated API, cross-session array knowledge / Java / stack optional support / progress read | Passed with scripted provider outputs (including equality of composed prompt and actual mock provider input) |
| Session authorization, separate students, duplicate request, state persistence, provider failure and retry | Passed in PostgreSQL tests |
| Frontend JS syntax and jsdom smoke test | Passed: tutor workspace, profile recovery/save, inspector navigation, before/after state, evidence, strategy and prompt rendering |
| Actual headless Chromium launch | Environment could not launch browser; DOM smoke is not a rendered visual test |
| Actual Docker build/Compose, real Neo4j, live Gemini/OpenAI/Anthropic | Not run: no Docker engine or live credentials available here |
| Exhaustive length-three mastery-policy test | Not run; previously long-running |
| Independent human review / research efficacy | Not established |

Final output logs:
- docs/test_outputs/rc3_full_selected_pytest.txt
- docs/test_outputs/rc3_product_pytest.txt (earlier RC3-focused rerun)
- docs/test_outputs/rc3_dom_smoke.txt

The test database was created separately using PostgreSQL 16.2, not the user's database. The test providers are controlled engineering fixtures, not independent labels or live model output. All package dependencies were installed in the test environment. The selected command excluded live/Neo4j-marked tests and the very long length-three exhaustive test. The first broad run exposed a stale RC2 test assertion (expected frozen version dictionary omitted the existing pipeline_revision=rc2) and a SOCKS proxy dependency for the SDK-instantiation test; the assertion was corrected to verify actual RC2 metadata, and the second run removed inherited proxy environment variables for the no-network test. No research implementation was modified to hide either failure.

## Decisions and constraints

1. RC3 is a product-only context variant. All original B1–B5 research prompt and algorithm files and all datasets are unchanged. The new prompt ID common_tutor_live_v3 is live-only; experiment configuration still records RC2 research-pipeline revision. Do not execute old held-out runs against the modified release.
2. The original graph has no mandatory prerequisites for stack behavior, by design. Optional context links are an engineering choice, not expert-validated new prerequisites.
3. The direct progress route is intentionally conservative and covers the reported phrasings; other learning requests still go through the model. A broad model-generated tutor response can still ignore context, so live tests are required.
4. Preferences from old RC2 chats are not silently inferred or retroactively written. The profile editor offers a suggested explicit declaration (bounded search) that the user can accept.
5. The live journal is a local debug feature, not a public telemetry service. Only the owner of a session can access its trace, including raw own transcripts and prompts. Older calls have no stage journal; crashed in-flight turns may remain RUNNING until investigated. Do not share trace exports containing private data. No new trace retention/deletion policy is supplied for real participants.
6. The learner-state policy still evaluates observable evidence, not proof of independent learning outside the conversation.
7. Dependency, provider-model availability, and actual educational quality on the user's machine remain to be checked.

See RC3_GUIDE.md for the upgrade and manual acceptance flow and compose.test.yaml for the isolated Docker test recipe.
