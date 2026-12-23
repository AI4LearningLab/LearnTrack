# LearnTrack RC3 — persistent learner awareness and live diagnostics

RC3 addresses the reported cross-session continuity failure. It is a local engineering release candidate, not evidence that our method is superior to B2. The v1 mastery and misconception policies, original analyzer/evidence validator, original graph and datasets, signed research artifacts, experiment runner and B1–B5 prompts are retained.

## 1. Upgrade an existing RC2 installation (Windows)

Use the existing `learntrack-final` Compose project and its named volumes. Keep the ORIGINAL working `.env` (especially both database passwords and AUTH_SECRET). The new migration is additive: 0004 -> 0005 creates `product_turn_traces`. It does not rewrite learner states, messages or experiment rows.

1. While RC2 is running, take a backup. For default PostgreSQL username/database:
   ```powershell
   docker compose exec -T postgres pg_dump -U learntrack -d learntrack -Fc -f /tmp/learntrack_before_rc3.dump
   docker compose cp postgres:/tmp/learntrack_before_rc3.dump .\learntrack_before_rc3.dump
   ```
   Check the exported file exists. If credentials/database names differ, use the values in your existing configuration. Back up the existing graph/volumes according to your Docker Desktop backup procedure as well. Do not use PowerShell 5 binary redirection for the dump.
2. From the old RC2 directory, run `docker compose down` **without -v**. Do not delete any volumes.
3. Extract the RC3 ZIP into a new directory. Open the `learntrack` folder containing `compose.yaml`.
4. Copy the working environment file (adjust the source path if necessary):
   ```powershell
   Copy-Item "$HOME\Downloads\LearnTrack_Final_Project_RC2\learntrack\.env" .env -Force
   ```
   Do NOT generate new DB passwords or restore an older bundled dump over the current installation.
5. Rebuild and verify:
   ```powershell
   docker compose up --build -d
   docker compose ps -a
   Invoke-RestMethod http://localhost:8080/api/v1/health/ready
   ```
   Expected: PostgreSQL/Neo4j healthy; init exited 0; backend healthy; worker running. If init fails, inspect `docker compose logs init`. Existing database credentials must match existing volumes.
6. Open http://localhost:8080 (or the configured APP_PORT), sign into the same student account. Press Ctrl+F5 to refresh frontend assets. Previous sessions and learner states remain available.
7. Open **Learner profile**. RC2 did not persist conversational preferences. If an earlier clear declaration is detected in up to 100 recent short messages, RC3 offers a suggestion; click Use Java (or another language) and Save preferences. Alternatively choose the language yourself. RC3 will remember future explicit preference declarations automatically. This is separate from mastery, and clearing a preference does not silently restore it.

For a clean installation only, see README's setup instructions.

## 2. Changes and rationale

| RC2 failure | RC3 behavior | Why |
|---|---|---|
| Progress question had no target KC; tutor denied persistent memory | Direct own-profile/progress questions return a deterministic report from PostgreSQL | Reliable transparency; no LLM call, evidence, mastery change or guessed memory |
| Java preference repeated across chats | Supported explicit preferences stored in existing Student fields; editable profile | Self-declared preference must stay separate from assessed knowledge |
| New array session started from zero | Live prompt receives target evidence plus compact persistent knowledge overview, recent topics and an optional earlier relevant posed task | Continuity across session boundaries without supplying full conversation history |
| Stack did not use array knowledge | Optional implementation-related context and up to four current eligible evidence excerpts for arrays/indexing or linked lists | Array knowledge may help implementation but is not a compulsory prerequisite of LIFO; original graph remains unchanged |
| Analyzer missing target | Limited explicit DSA topic aliases may supplement retrieval only | Existing knowledge is not hidden merely because target selection is empty; aliases never create evidence or change mastery |
| Unknown assessment treated as assignment | Live-only v3 prompt explicitly says not to infer assessment from university attendance | Preserve pedagogical boundary without unsupported accusations |
| No way to inspect live pipeline | Persistent stage journal and own-session trace API with per-turn export | Actual inputs, outputs, evidence and snapshots identify the failing stage |

The overview is small for the supported DSA catalogue (20 concepts); only non-UNKNOWN estimates are rendered there. Detailed selected evidence is separately bounded by RC2 (8 excerpts); optional implementation-support excerpts are capped at 4; one earlier posed-task excerpt is capped at 600 characters. Relevant topics are bounded, and the current-session dialogue window is retained. A last posed task is not proof it was completed. Profile parsing is deliberately conservative; ambiguous statements do not automatically change profile. Explicit saved preferences can be edited/cleared. External assistance cannot be detected reliably from text alone.

The live common prompt is `common_tutor_live_v3.md`; the original research prompts remain unchanged. Ordinary teaching uses the existing structured analyzer and tutor provider (two calls in the normal case). Direct profile queries use no provider calls. No extra LLM summarization or preference extraction call is introduced.

## 3. UI inspection

- **Tutor workspace**: the right side shows a live processing panel during a submitted request. Each student message has **Inspect turn**. If a provider error occurs, the message is retained with failure trace when the setup failure or processing step can be recorded.
- **Learner profile**: preferences, prior explicit preference suggestion, recently discussed concept IDs. Profile updates do not change mastery.
- **Learner state**: current persistent state, history, misconceptions. Existing Learning evidence and Concept graph screens remain.
- **Pipeline inspector**: choose a session and a student turn. Inspect status, before/after concept state and full stored rows (including misconception records), gate decisions, selected/rejected evidence, prior context, prerequisite findings, strategy, exact transformed user/system prompt, recorded analyzer/tutor outputs, provider usage and stage journal. Stage durations appear when both start and end are recorded. Click Export trace JSON. Export only your synthetic/test data; a trace can contain student quotations and prior task text. Trace APIs are restricted to the owner of the session.
- RC2 messages appear as LEGACY. Existing precisely correlated model calls and evidence are available. There are no invented RC2 before/after snapshots or stage timestamps.
- A direct progress report intentionally marks analyzer, gate, state and tutor as SKIPPED; it reads the saved state and writes only the conversational messages and trace.
- Fallbacks have their actual stage status. For a failed tutor response, retry regenerates using stored analysis without double-counting evidence. If the only failure was provider setup before any analysis/evidence, retry performs the first real analysis on the existing message. Incomplete older turns without sufficient evidence history may need to be re-attempted as new tasks. A RUNNING trace that stopped updating can indicate process interruption; the UI does not fabricate completion.

## 4. Reproduce the reported issue

Use either an existing test account with array evidence or a fresh synthetic student.

| Step | Action | Expected |
|---|---|---|
| 1 | Chat: “I used java work in university so i think we can go with that” | Profile Java saved; inspect profile stage; no mastery change simply for preference |
| 2 | Independent correct array declaration and index explanation | Eligible P if analyzer recognizes independent diagnostic reasoning; D01/P02 develop based on approved evidence |
| 3 | Create new session: “hey i need to learn array where from i can start” | Inspector retrieval contains existing D01 state, Java, prior evidence; actual tutor prompt contains that context |
| 4 | Ask “what do youknow about my array knowledge with perious chat history” | Database report lists stored knowledge across sessions; no provider calls, no mastery mutation |
| 5 | New stack session: “with my previous knowledge where can I start learning stack?” | Stack target, optional demonstrated array/indexing knowledge and explicit preference in prompt; no artificial prerequisite penalty |
| 6 | Ask “can you give me the learner state you store about me” | Truthful read-only database report |
| 7 | Restart RC3, log back in | Profile, learner state, old sessions and recorded traces persist |
| 8 | Another student account | No access to first student's sessions, profile or pipeline traces |
| 9 | Test invalid provider configuration only in a separate test installation | Actual setup failure shown; no evidence update; retry after key correction is safe |

Check the actual prompt and state rather than requiring an exact wording from Gemini. RC3 does not guarantee identical or optimal generated text. If a model ignores the provided learner context, inspect the trace; this is a model behavior issue rather than a missing state update.

## 5. Automated verification

Run the isolated Docker test project from the RC3 root (requires Docker and package/image access):

```powershell
docker compose -f compose.test.yaml up --build --abort-on-container-exit --exit-code-from tests
docker compose -f compose.test.yaml down
```

This uses a separate project name `learntrack-rc3-tests`, disposable PostgreSQL tmpfs, no production .env, and scripted test providers only. It must not be connected to your real research database. The Docker test definition is supplied but was not executed in the authoring environment.

Or in a Python environment with backend/requirements-dev.txt installed, use the existing test documentation; isolated PostgreSQL integration tests require LT_TEST_DATABASE_URL. Never use the production research DB; fixtures downgrade/upgrade schema. See docs/test_outputs/rc3_product_pytest.txt and rc3_full_selected_pytest.txt for executed results.

## 6. Implementation files

- backend/app/product/continuity.py — conservative preference parsing, stored overview, related knowledge, earlier task retrieval and progress report.
- backend/app/product/profile_reply.py — read-only deterministic profile responses.
- backend/app/product/live.py — live request handling, structured analysis and live-only context; record every normal stage.
- backend/app/product/live_trace.py — stage journal and exact ID-based diagnostics.
- backend/app/product/api.py — owned profile, pipeline trace, preflight and chat routes.
- backend/app/product/web/app.js, style.css — profile/editor, live status, inspector and export.
- backend/migrations/versions/0005_product_turn_traces.py — additive table migration.
- backend/tests/test_rc3_continuity.py — functional and PostgreSQL regression tests.
- backend/tests/ui/rc3_dom_smoke.cjs — optional DOM smoke using jsdom, test-only fake API responses.
- compose.test.yaml — separate disposable regression project.

## 7. Research boundaries

Treat RC3 as product engineering, not confirmatory evidence. Do not change B2 or introduce extra context into one comparison unless the approved research design requires it. Old signed held-out runs remain blocked in this modified release; use the original verified checkout or obtain a new approved freeze. Graph scope and optional live implementation links still require educator review if used as research variables. Real learner data, full public deployment and trace retention/deletion policy require separate privacy/security approval. No live Gemini credentials were used in authoring validation.
