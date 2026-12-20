# Product guide

RC3 supersedes the RC2 live workflow below with persistent profile context, read-only progress reporting, optional related knowledge and the live pipeline inspector. See [RC3 guide](RC3_GUIDE.md) for current product behavior. The research workflow and mastery policy described here remain unchanged.

## Architecture and responsibilities

Browser (HTML/CSS/JS, served by FastAPI) -> authenticated product API -> live tutoring pipeline -> existing provider abstraction and domain services -> PostgreSQL / Neo4j. Research workspace -> existing ExperimentService -> separate durable worker -> isolated experimental identities. No external JS CDN or Node build is required. This is a deliberate simpler frontend than the React stack proposed earlier; no research algorithm was replaced.

| Location | Responsibility |
|---|---|
| `backend/app/main.py` | Health checks, product router, static browser entry and response security headers |
| `backend/app/product/web/` | Authentication, chat, persistent sessions, state/evidence/history, graph, research planner, CSV review tooling and account management |
| `backend/app/product/security.py` | Salted scrypt password hashes, signed expiring HttpOnly cookie authentication |
| `backend/app/product/api.py` | Ownership and role checks, session/chat API, graph and learner state, development-run plan/confirm/start/stop, annotation and rating packet API |
| `backend/app/product/live.py` | Live-only adaptation of the original pipeline: recent dialogue included in final tutor prompt, explicit assessment context, configurable recent exchanges, current-opportunity context |
| `backend/app/product/job.py`, `worker.py` | Durable job request, single worker, explicit approved development runs, bounded-item stopping and resumability |
| `backend/app/services/evidence_analyzer.py` | One structured LLM interpretation of student reasoning |
| `backend/app/services/evidence_validator.py` | Check concept, quotation, attribution, assistance, type compatibility and eligibility |
| `backend/app/services/mastery_policy.py` | Original v1/w1/w3 deterministic mastery definitions |
| `backend/app/services/learner_state_manager.py` | Transactional updates, evidence deduplication/supersession and reconstruction |
| `backend/app/services/mastery_policy.py` and `learner_state_manager.py` | Original misconception lifecycle and persistence |
| `backend/app/services/prerequisite_reasoner.py`, `strategy_selector.py` | Graph context and explicit pedagogical decision |
| `backend/app/services/tutor_context.py` | Frozen B1–B5 and original live prompt composer; product adds recent live dialogue only |
| `backend/app/providers/` | Shared Gemini, OpenAI and Anthropic adapters, structured results, normalized errors and cost metadata |
| `backend/app/experiments/` | Frozen settings, cost estimation, replay and A/B comparisons |
| `backend/app/annotation/`, `analysis/` | Original annotation, rating and statistical primitives |
| `backend/migrations/` | 0001–0003 retained; 0004 adds product job queue |
| `datasets/`, `prompts/`, `db_exports/` | Original synthetic scenarios, domain graph, templates, research backups and signed freeze |

## Student request flow

1. Login; API authenticates the cookie and verifies session ownership.
2. Persist student message with a client-request ID; a PostgreSQL advisory lock serializes live tutoring per student across sessions.
3. Interpret the current message and relevant dialogue with the configured analyzer. Previous mastery is not supplied as the correctness label. The current opportunity's context is retained where identified.
4. Validate candidates and apply only eligible P/N evidence. Nondecisive W/V/Z/U observations remain audit data. Distinct opportunities prevent artificial confidence. Two accepted P observations -> CONFIDENT; N,N -> NEEDS_SUPPORT; P,N or N,P -> DEVELOPING with conflict; no decisive evidence -> UNKNOWN.
5. Update misconception lifecycle separately using original rules. Query Neo4j and retrieve learner states for relevant foundations. The original reasoner and strategy selector select support.
6. Compose actual live tutoring prompt with recent dialogue, selected state, selected strategy, and student-declared assessment context. Tutor generation is a second provider call. Prompt and response are recorded. Failure never produces a fake response. For an unanswered latest message, the retry endpoint regenerates without re-applying evidence; a request interrupted before analysis commit may therefore remain unassessed.
7. Student can inspect mastery/sufficiency/conflict, supporting evidence, state history, misconception records, and graph nodes. These are educational estimates, not grades.

## Data, settings and cost

All original 74 synthetic scenarios remain: 8 development, 16 variants, 30 main evaluation, 6 challenge, 14 long history. Domain graph: 20 KCs and 18 prerequisite edges, 20 candidate misconceptions; educator review remains pending. The domain graph is seeded into Neo4j, relational identifiers and student state reside in PostgreSQL. The original data and experiment files are not regenerated.

AI provider defaults are environment-based. Each component can override the provider/model; the research runner instead uses frozen experiment config. No paid calls on initialization, health, catalogue, browsing, planning or confirmation. Both live chat and explicit execution can incur provider charges. The worker's recorded budget is an estimate, not a billing guarantee. Recheck current provider prices and rate limits before approving batch experiments; actual token metadata may be unavailable. The worker processes a single explicitly queued development job; cancellation is cooperative after the current item and may not interrupt an in-flight API call. After restart interrupted jobs are marked failed and need explicit resume. Do not use CLI and worker to run the same ID simultaneously.

## Research evaluation

- A1, A1b: direct LLM state generation (A1b has explicit rules).
- A2: evidence-gated deterministic state maintenance; A3: actual adjudicated human evidence fed to same policy.
- B1: stateless; B2: raw history; B3: structured learner state; B4: summary; B5: state plus strategy.
- Existing engine freezes model settings, scenario list, prompt hashes, config and rated repetitions. Product live-context additions are not applied to experiment prompts.
- Browser planner accepts development/dev_variant configs. For dev_variant set dataset_name `learntrack-ext` and use the version from supplied config/dataset. Use the original experiment JSONs for model settings where applicable. Main evaluation/challenge/long_history are blocked from this modified application's web worker.
- Annotation: generate packets for two reviewers; independently label with the original guide. Import only actual submitted CSVs, never mark pilot annotations as human. Original `app.cli annotate agreement` and `adjudication-sheet` support coordination. Follow `docs/ANNOTATION_AND_RATING.md`.
- Rating: distribute anonymous packets; keep key separate; import returned sheets. Browser statistical endpoint calculates scenario-paired Q differences for B3 vs B2 using the frozen rated repetition, with at least two human ratings per condition. It reports paired n, planned n, mean difference, two-sided permutation p, and bootstrap CI. This is a partial research dashboard, not a full automated D17/D18 reporting pipeline.
- Existing CLI commands, docs and backups remain available. Restore only on an empty new database, never use destructive restore against an active research database. A separate test database is mandatory for database tests.

## Acceptance checklist for the team

1. Start new Docker project; all dependencies ready, init exits zero, graph counts match.
2. Register and sign in; create sessions, send two independent demonstrations, inspect state and history; ensure restart retains state.
3. Open another student account and verify it cannot access the first account's sessions.
4. Test misconception candidate/active/resolved transitions using fresh diagnostic tasks; inspect source quotations. Verify relevant follow-up messages work.
5. Test actual Gemini key/model and optional OpenAI switch with supported settings; check provider quota/usage.
6. Create admin; run a one-scenario development plan, inspect estimate, confirm and start, inspect actual outputs and stop/resume.
7. Download independent-review packets, import reviewed CSV, check real ratings and paired statistics.
8. Verify original freeze separately and complete independently reviewed held-out experiments. Do not use product release for confirmatory runs without reapproval.

## Remaining production/research work

The browser is a working vanilla JS local interface, not a React app; no full online reviewer assignment/adjudication portal, account recovery, per-user distributed quota, full privacy deletion/consent workflow, student correction workflow, full D17 statistical dashboard, or streaming chat has been added. Current auth uses signed expiring cookies; logout removes the cookie, not a server-side token revocation record. Local only (127.0.0.1), not approved for public/Internet deployment or real participant data. For real deployment add HTTPS, robust session revocation, operational monitoring, privacy/consent/retention controls, role-scoped research authorization and external security review. Complete the Docker/DB/provider tests and independent educational evaluation before considering the project finished. No claims of real learning gains are established.
