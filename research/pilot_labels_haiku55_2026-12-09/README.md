# Haiku 5.5 pilot labels (2026-12-09)

- Labeller: anthropic:claude-haiku-5-5, analyzer family gemini (D-065), scenarios D01-D08, max output 2000.
- Code: bundle commit d57fe13. Estimate hash 53e421d065cb4f3168fb774012047c8597d3df13a78c76c817700008e77a6c51 (confirmed by researcher).
- Result: 34/34 turn labels written, $0.0303 spent (estimate $0.0226 expected, $0.0447 cap).

Files
- pilot_labels.jsonl: one row per labelled turn, keyed by scenario_id + message_ref (join key for the window analysis; DB UUIDs differ between databases), with payload and token/cost.
- pilot_tables.sql: pg_dump --data-only of human_annotations and tutor_runs. tutor_runs also holds 34 failed first-attempt rows (401: the sandbox proxy dropped the SDK's Bearer auth header); they carry no labels.
- pilot_run_summary.json: CLI output of the successful run.

Runtime note: anthropic SDK 2.18 sends the key only as Authorization: Bearer, which the hosted sandbox proxy strips from container traffic. Workaround used, with no code change: ANTHROPIC_CUSTOM_HEADERS="x-api-key: <key>" in .env.
