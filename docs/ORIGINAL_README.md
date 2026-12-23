# LearnTrack (research prototype)

Evidence-gated learner modelling for DSA tutoring. This is an undergraduate research project. All 44 supplied scenarios are **synthetic drafts**, every catalogue item is **PENDING educator review**, and no experiment results exist yet.

Status: **Stage 1 (foundation)** complete. See `docs/AUDIT.md` and `docs/DECISION_LOG.md`.

## Layout

```
backend/            FastAPI app, providers, graph repository, datasets, SQLAlchemy models, Alembic
  app/providers/    Gemini / OpenAI / Anthropic adapters behind LLMProvider
  app/graph/        GraphRepository (Neo4j default, in-memory)
  app/datasets/     pack loader (checksums), validator, errata overlay, Postgres importer
  tests/            pytest suite (mock provider lives only here)
datasets/v1_original/   the supplied v1 pack, unmodified (+ SHA256SUMS)
datasets/errata/        analysis-only errata (v1.0.1: E19)
research/reference_policy/  supplied policy_reference.py + test_policy.py, unmodified
docs/               audit, decision log, provider guide, deployment, test outputs
compose.yaml, .env.example
```

## Run with Docker

```bash
cp .env.example .env     # set POSTGRES_PASSWORD, NEO4J_PASSWORD (+ provider keys later)
docker compose up --build -d
curl http://127.0.0.1:8080/api/v1/health/ready
```

PowerShell: `Copy-Item .env.example .env`, then `docker compose up --build -d`.

The one-shot `init` service runs migrations, validates and imports the dataset with checksums, seeds Neo4j and verifies the counts (20 KCs, 18 edges, 20 misconceptions). Behind a TLS-intercepting proxy, pass `EXTRA_CA_CERT` (PEM text) as a build arg.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt     # requirements.lock + pytest, numpy, scipy, scikit-learn (test-only)
LT_TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/learntrack_test \
LT_TEST_NEO4J_URI=bolt://localhost:7687 LT_TEST_NEO4J_PASSWORD=... \
python -m pytest -v
```

On Windows (PowerShell), from `backend`:

```powershell
py -m pip install -r requirements-dev.txt
py -m pytest -v
```

`PYTHONUTF8=1` is not needed: every text file read and write names `encoding="utf-8"` (a test enforces this), and freeze-manifest keys are POSIX paths on every OS. If you use the repository through Git, the committed `.gitattributes` keeps line endings byte-for-byte so the pinned dataset hashes still match on Windows. Set the `LT_TEST_*` variables with `$env:NAME = "..."`.

Without the two `LT_TEST_*` variables, the Postgres and Neo4j tests are skipped and reported as skipped. The latest real run is in `docs/test_outputs/stage1_pytest.txt`.
