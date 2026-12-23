# v1.1 templates (D-008, D-009, D-063)

These templates are blank. They hold no labels or ratings.

- `annotation_template_v1.1.csv`: one row per (student message, concept). Rows are prefilled by
  `learntrack annotate packets`; reviewers fill them in chronological order without looking ahead.
  - `turn_kind`: `history` or `final`. Final-query rows are assessed separately and never feed learner state.
  - Observation columns (`evidence_type` … `rationale`): leave `evidence_type` blank for a state-only row.
  - `judged_*_after`: the reviewer's judged state for that concept after this message. A concept with no
    row for a message is judged UNKNOWN / NONE / no conflict. One misconception per row; add rows for more.
  - `judged_conflict_after` and `eligible`: `Y` or `N`.
- `response_ratings_template_v1.1.csv`: one row per blinded response. Scores 1–5; flags Y/N/NA; the
  canonical flag names come from `datasets/v1_original/response_rubric.json`.
  `condition_guess` is one of NONE, FULL, STATE, SUMMARY, UNSURE (blinding check).
- `rating_flag_name_map.json`: maps the v1.0 rating columns to the v1.1 canonical flags.

Any label produced by a language model is stored as an **LLM-assisted pilot label**, never as a human annotation.
