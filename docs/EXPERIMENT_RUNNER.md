# Experiment runner (Stage 4)

Code: `backend/app/experiments/` (`config.py`, `cost.py`, `runner.py`), CLI in `backend/app/cli.py`.

```
python -m app.cli experiment plan    --config run.json     # freeze + estimate + enqueue; makes NO LLM calls
python -m app.cli experiment confirm --run ID --estimate-sha SHA --note "who/why"   # paid runs only
python -m app.cli experiment run     --run ID [--max-items N]   # also used to resume
python -m app.cli experiment status  --run ID
```

| Condition | What runs | LLM calls per scenario × repetition |
|---|---|---|
| A1 / A1b | direct LLM state update per student turn (`prompts/direct_state_update*.md`) | one per historical student turn |
| A2 | shared replay: analyzer → validator → v1 policy per student turn | one per historical student turn |
| A3 | adjudicated human evidence → same policy; refused at plan time if no adjudicated evidence exists | none |
| B1, B2 | tutor | 1 |
| B3, B5 | shared replay + final-query analysis (never committed) + tutor | 1 tutor (+ the shared analyzer calls) |
| B4 | summary + tutor | 2 |

Safety properties tested in `backend/tests/test_experiment_runner.py`: held-out lock, paid gate tied to the estimate hash, spend cap, prompt-drift refusal, single worker, crash/resume without duplicates, failure recording and retry cap, real accounts untouched, final query never committed, B3/B5/A2 sharing one replay.

`scripts/experiments/cost_projection.py` produces offline projections (`docs/test_outputs/stage4_cost_projection.json`). Prices must be re-verified on the official pages before any paid run.
