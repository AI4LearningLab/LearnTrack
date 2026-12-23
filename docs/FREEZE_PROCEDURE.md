# Freeze procedure before any held-out run (Stage 5)

Held-out splits: **evaluation** (30), **challenge** (6) and **long_history** (14, synthetic, LLM-authored).
The runner refuses to plan them unless a signed manifest verifies (`backend/app/experiments/freeze_manifest.py`).

## What the manifest pins

- SHA-256 of every file in `datasets/v1_original/`, the errata, `datasets/v1_1_extension/` (scenarios and authoring sources), every prompt file, and `docs/ANALYSIS_PLAN.md`
- reasoner, strategy and composer versions
- the clean git commit
- the exact config of each permitted held-out run: split, scenarios, conditions, repetitions, models and decoding

## Steps (the researcher does steps 4 to 6)

1. **Choose the experiment models.** Pick analyzer, tutor, summary and direct-update models, re-check their prices on the official pages, and review a cost estimate. Development runs on the `development` and `dev_variant` splits should happen before this step.
2. Write one config JSON per held-out split, with `heldout_manifest_sha256` left out (`experiments/configs/heldout_*.json`).
3. Commit everything. Then run `python -m app.cli freeze build --config eval.json --config challenge.json --config long.json --note "..." --out ../datasets/freeze/unsigned/manifest.json` and commit that file. Building refuses a dirty tree. The manifest pins the commit it was built at.
4. On your own machine, in a Git checkout of that commit (or a later one that only adds files under `datasets/freeze/`), run `python -m app.cli freeze keygen --private ~/learntrack_signing_private.pem --public ../datasets/freeze/trusted_keys/<name>.pem`. The private key never enters the repository, and `.gitignore` blocks `*private*.pem`.
5. Run `python -m app.cli freeze sign --manifest ../datasets/freeze/unsigned/manifest.json --key ~/learntrack_signing_private.pem --signer "<name>"`. This writes `datasets/freeze/manifests/<sha>.signed.json`. Then `python -m app.cli freeze verify --signed ../datasets/freeze/manifests/<sha>.signed.json` must print `"verified": true`.
6. Commit the public key and the signed manifest. Later commits that touch only `datasets/freeze/` keep the manifest valid (D-076); a commit that changes anything else, including code, docs or experiment outputs, invalidates it.
7. Write each config with `"heldout_manifest_sha256": "<sha>"` added under `datasets/freeze/heldout_configs/`, then `experiment plan` all three splits straight away (no LLM calls), before committing anything outside `datasets/freeze/`. Then `confirm` (paid) and `run`. Each held-out split can be planned **once** under a manifest. A crashed run is resumed, never re-planned.

## Notes

- Verification needs a git checkout because it checks for a clean HEAD at the pinned commit. Held-out runs are therefore launched from the repository, not from inside the container image.
- Changing any pinned file, including a prompt, the analysis plan or a scenario, invalidates the manifest. That needs a new manifest and a decision-log entry.
- `datasets/freeze/manifest_draft.json` is an **unsignable draft** showing what is pinned today. It has no held-out run configs because no models have been chosen.
- Manifests are OS-independent (D-074): file keys are repo-relative POSIX paths (`datasets/v1_original/...`) whether the manifest is built on Windows, macOS or Linux, and verification normalises any backslash keys. On Windows run the commands as `py -m app.cli freeze ...` from `backend`, inside a Git checkout (the `.gitattributes` keeps pinned files byte-identical, so their hashes match the Linux ones).
