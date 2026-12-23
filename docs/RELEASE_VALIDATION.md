# Release validation (local candidate)

## Verified in the authoring environment

- Selected Python suite: 107 passed, 1 skipped (database-dependent isolation test). The exact command is below.
- Python source compilation and JavaScript syntax check succeeded.
- FastAPI root/static asset route and unauthenticated/role-restricted route checks passed; password hashing, signed-token tamper/expiry and live dialogue selection tests passed.
- YAML parsed with five expected services.
- Original domain dataset validation passed, with 58 items pending educator review.
- Byte comparison against the uploaded archive: 222 original files retained, none missing. Only `.env.example`, `backend/app/main.py`, `backend/migrations/env.py`, `compose.yaml` and `README.md` changed. New product modules, migration, docs, scripts and tests are additions. Original research-engine modules, prompts, datasets, freeze artifacts, backup bytes and Git bundle preserved.

```bash
cd backend
pytest -q tests/test_product.py tests/test_api_and_isolation.py tests/test_reference_policy.py tests/test_datasets.py tests/test_evidence_validator.py tests/test_prompt_composer.py tests/test_reasoner_and_strategy.py tests/test_analysis_stats.py
python -m app.cli validate
node --check app/product/web/app.js
```

## Not verified here

Docker engine, PostgreSQL/Neo4j servers, API keys and provider SDK integration are unavailable in this environment. No real container build, migration/restore, full database integration, worker execution, live provider call or paid research experiment has been performed. The Chromium browser smoke test was attempted and blocked by the browser's administrator policy for localhost; no browser end-to-end pass is claimed. PowerShell scripts have not been executed on Windows. The original dependency lockfile is retained and must be verified during a real Docker build.

The database isolation test requires a disposable `LT_TEST_DATABASE_URL`; the original database tests downgrade and recreate schemas. Never point them at an actual research database.

The original research backup contains previous experimental work and is not a new result of this release. Research validation is pending. See `PRODUCT_GUIDE.md` for acceptance checklist and limitations. This is a local release candidate, not public production or completed research.
