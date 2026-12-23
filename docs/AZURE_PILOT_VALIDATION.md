# RC3 Azure pilot validation — 20 December 2026

## Verified

- Combined selected suite: **369 passed, 11 deselected** in 31.84 seconds using a real disposable PostgreSQL 16.2 instance (embedded distribution), with test providers and in-memory graph. No real LLM calls, production data or cloud resources used. The 11 deselected cases are Neo4j-dependent. The selected suite omits the independent statistics cross-check module and mastery exhaustive module; it is not the entire research evaluation.
- 8 new access/landing tests: 10 admitted questions over multiple sessions, 11th rejected, direct progress free, duplicate idempotency, payload collision, tester >10, 25 unique hashed codes, reused/invalid code rejection, failure rollback on duplicate email, atomic concurrent redemption, notice required, invite-only, shared cap, bounded retries, admin revocation/grant, student isolation, concurrent account and global cap transactions, public landing/route authentication. RC3 existing migration test now explicitly inserts an old-schema user using SQL before upgrading to head; verified state and historical message persisted and new access fields defaulted safely.
- RC3 continuity and regression tests, 74 RC2 fixture scenarios, selected research runner, dataset/freeze, provider, evidence, lifecycle, prompt, graph contract and analysis-related regression tests pass (not real provider evaluations).
- Both JS DOM smoke tests passed: tutor/trace/profile/navigation/remaining allowance and tester registration/notice/allowance. JavaScript syntax, Python compilation, Bash syntax, basic YAML/port/security assertions and bootstrap-config/overwrite refusal passed.
- 116 protected original RC3 files (research/datasets/prompts/experiments and core service/graph/provider/continuity/trace/pipeline code) compared byte-for-byte. The signed original research freeze still requires its own original verified checkout, not this pilot add-on.
- Direct Azure script config validation uses synthetic values; no actual credentials, tester plaintext, user trace uploads, or database dumps shipped. Previous historical DB exports and Git bundle omitted deliberately; original RC3 archive retains them.

## Known limits and unverified environment steps

No Docker daemon, actual Neo4j service, Azure subscription/VM, public DNS/TLS, real Gemini call or GitHub Actions execution in this authoring environment. Chromium headless launch failed; DOM tests are not a substitute for visual/mobile browser validation. Azure Compose/Caddy deployment still needs the runbook's actual VM tests. CI and shell files validated statically, not executed with Docker. The deployment check uses temporary TCP loopback PostgreSQL instead of the isolated Docker test service. Test log paths below.

Pilot account codes are generated on deployment, not included in source. A standard account counts each admitted provider-bound turn, including answers and failures; direct DB-only reads free, retries bounded, shared UTC-day cap applies to every student incl. tester. No individual lifetime cap for testers. This protects against some credit abuse, not every resource attack or a hard provider spend budget. No email verification, CAPTCHA, self-serve account recovery, production HA, off-host backups, or approved formal research consent process. Run a controlled synthetic pilot first.

No RC4 change to analyzer, tutor assessment style, deterministic learner-state or misconception algorithm. Previously observed live RC3 LLM classification limitations remain. Functional success is not a claim of educational effectiveness.

## Outputs

- docs/test_outputs/pilot_ci_pytest.txt
- docs/test_outputs/pilot_dom_smoke.txt
- docs/test_outputs/pilot_protected_comparison.txt
- docs/AZURE_PILOT_DEPLOYMENT.md
