# RC3 Azure research pilot — deployment add-on

**Start here:** [Azure pilot deployment guide](docs/AZURE_PILOT_DEPLOYMENT.md). This is RC3 with public landing, standard 10-message allowance, 25 one-time tester invites, usage controls and a CI/manual Azure release pipeline. RC3 learner-state/research logic is preserved. Go to /workspace.html to sign in or register; / is the research landing.

Local Compose continues to work. For online hosting use **compose.azure.yaml** through deploy/compose.sh and deploy/release.sh; never publish the local backend directly to the internet. Old accounts become standard accounts with allowance starting at the pilot deployment (historical RC3 messages are not charged).

See [pilot validation](docs/AZURE_PILOT_VALIDATION.md) for tested behavior and limitations.

---

# LearnTrack — RC3: persistent learner awareness and live pipeline inspector

This package extends the uploaded research backend rather than replacing it. It contains a real browser application, PostgreSQL, Neo4j, real Gemini/OpenAI/Anthropic adapters, the original evidence-based learner model and research runner, a development-job worker, and CSV-based independent-review workflows. No simulated tutor is used by the product. **It is a local release candidate, not a certified production deployment or completed research study.** See `docs/PRODUCT_GUIDE.md` and `docs/RELEASE_VALIDATION.md` for exact scope and outstanding verification.

## RC3 — start here

**Upgrading RC2?** Follow [RC3 upgrade and testing guide](docs/RC3_GUIDE.md). Back up existing databases, stop the old Compose project without deleting volumes, then copy its working .env and rebuild. RC3 adds migration 0005, a live-only tutor prompt, persistent explicit language preferences and a database-backed progress route. The new Pipeline inspector shows state before/after, evidence, selected context, prerequisite reasoning, strategy, actual prompt and model calls; export per-turn JSON. Existing research baselines remain separate. See [RC3 validation](docs/RC3_VALIDATION.md).

## RC2 improvements retained

See [RC2 validation and change log](docs/RC2_VALIDATION.md) and [per-scenario offline report](docs/test_outputs/rc2_scenario_regression.json). New development runs default to the evidence-aware context in the browser. The CLI configuration must explicitly request `context_version: composer-evidence-v2`. Previous signed held-out runs require their original verified checkout. RC2 does not claim educational superiority or production certification.

If upgrading RC1 or RC2, keep your existing `.env`, use the same Compose project and back up both databases before replacing the application files. Do not restore the old bundled dump over your existing database and do not delete volumes. Stop the old installation first, copy your existing `.env` into this extracted project, and rebuild using the commands below.

## Windows quick start (clean installation only)

1. Extract ZIP. Open PowerShell in the folder containing `compose.yaml`. Start Docker Desktop (WSL 2).
2. Run `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1` to generate a new `.env` with random database passwords and signing secret (existing `.env` is never overwritten).
3. Run `notepad .env`. Set `GEMINI_API_KEY` from Google AI Studio. `GEMINI_MODEL` defaults to the model recorded in the supplied development run, `gemini-3.5-flash-lite`; check that your API account supports it. If you change provider, see below. Do not use personal student data with an external model until approvals and data-processing conditions are in place.
4. **Choose one:** for a clean local installation skip restoration; to bring back the included completed development run and planned experiments, run `powershell -ExecutionPolicy Bypass -File .\scripts\restore-research.ps1` BEFORE the first full startup. The restore script refuses a nonempty database. It is not a migration of an existing deployment. Back up your old databases separately.
5. `docker compose up --build -d`
6. `docker compose ps -a` — postgres and neo4j healthy, init exited (0), backend healthy, worker running. Check `docker compose logs init` if initialization fails.
7. `Invoke-RestMethod http://localhost:8080/api/v1/health/ready` — DB and graph readiness only, not an AI smoke test.
8. Open **http://localhost:8080**. Register a student account (minimum 12-character password), sign in, create a session, and send a DSA question. Actual requests use your chosen provider and may incur costs.
9. To create the first administrator, run `docker compose exec backend python -m app.product.admin` and enter an email and password. Sign out of the student workspace, then sign in as the administrator to use the research laboratory and create accounts.

The Compose project is `learntrack-final`, distinct from the original `learntrack`, with its own named database volumes and image. If an older application is still using port 8080, set `APP_PORT=8081` before startup and use that port in the browser. Do not run `docker compose down -v` unless you intend to delete this project's data. Use `docker compose stop` or `docker compose down` for normal shutdown; volumes persist.

## Switching providers

Edit `.env`, keeping existing DB passwords and AUTH_SECRET. For Gemini set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and `GEMINI_MODEL`. For OpenAI set `LLM_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL` to an available API model; clear `ANALYZER_PROVIDER`, `ANALYZER_MODEL`, `TUTOR_PROVIDER` and `TUTOR_MODEL` to inherit the global settings. Some model families reject temperature; explicitly leave `ANALYZER_TEMPERATURE=` and `TUTOR_TEMPERATURE=` if necessary. A ChatGPT subscription is not an API key. For Anthropic use the equivalent `ANTHROPIC_*` settings, leaving temperatures empty where required. Then run `docker compose up -d --force-recreate backend worker`. Do not change frozen research configurations. The original adapters and pricing snapshot are retained, not independently validated against the current live SDKs or pricing.

## Research workflow

Sign in as ADMIN or RESEARCHER. The browser can browse scenarios and stored results, plan development runs, show exact estimates, confirm them, explicitly queue a run, stop after the current item, resume, and export results. Default planner uses scenario D01 and B1/B2/B3 with one repetition; no calls happen until Start. Refresh the run to inspect progress. The worker never starts a merely planned or held-out run. Confirm a complete estimate first. Unpriced models cannot be confirmed for paid experiments under the existing policy. A quota or provider error is an actual failure, not a fabricated response.

Use Annotations & ratings to download independent reviewer packets and import submitted CSV. For response ratings distribute ONLY `reviewer_packets/`; never distribute `RESEARCHER_ONLY/`. Reviewer assignments/annotation/adjudication remain researcher-coordinated offline; CLI tools handle inter-rater agreement and adjudication. A3 requires actual adjudicated labels. Primary B3 vs B2 statistics are computed from human ratings of the frozen rated repetitions, with missing cases disclosed; the full metrics workflow remains partially CLI-based and needs independent validation.

## Protect the frozen research

The source `learntrack.git.bundle`, original prompts, datasets, signed manifest, earlier outputs and three PostgreSQL backups remain included. This release changes application code, therefore it is **not** the original pinned confirmatory checkout. The web API and worker block held-out planning/confirmation/execution. Do not run held-out experiment IDs using this modified container or bypass the verifier. Use a separate checkout from the original bundle, follow `docs/FREEZE_PROCEDURE.md`, restore the appropriate backup in a separate environment and verify the signed manifest and source revision with the supervisor before executing. If necessary issue a new approved freeze for a changed research codebase. Never use synthetic draft or LLM-assisted pilot labels as independent human ground truth.

## Useful commands

```powershell
docker compose logs -f backend
docker compose logs -f worker
docker compose exec backend python -m app.cli validate
docker compose exec backend python -m app.cli verify-graph
docker compose exec backend python -m app.cli experiment status --run <RUN_ID>
docker compose down
```

OpenAPI: `http://localhost:8080/docs`. See `docs/PRODUCT_GUIDE.md` for modules, mechanisms, research workflows and acceptance checks. Original project documentation is preserved in `docs/ORIGINAL_README.md` and the existing docs directory.
