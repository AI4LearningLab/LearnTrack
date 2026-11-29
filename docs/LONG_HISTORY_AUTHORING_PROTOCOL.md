# Authoring protocol: synthetic long-history and dev-variant scenarios (protocol v1.0)

Written and committed **before** any extension scenario was authored (see git history). Applies to
`datasets/v1_1_extension/`. Everything authored under this protocol is **synthetic draft data**.
It is not real student data and has not been reviewed by an educator.

## 1. Purpose

The supplied histories are short (42 of 44 have three student turns; AUDIT weakness (a)). A complete
transcript is then trivially in view, so B2 cannot be disadvantaged by length, distractors or stale
information, and windows 2 and 3 rarely differ. The long-history split tests those situations.
Dev variants give more development material for prompt and policy work (hard rule 6: tune on dev only).

## 2. Who authors, and how it is labelled

- Author: Claude Opus 5.5 (an LLM) working as the research software engineer, on 2026-12-09.
  Provenance on every scenario says so. No real learner text, logs or forum posts are used.
- `review_status` is `PENDING` for every scenario until an educator reviews it.
- The author's intended evidence per turn is recorded separately in `authoring/*_intent.json` as
  **author intent**. It is not an annotation, not a reference label and never enters a prompt. It must
  not be shown to independent annotators (it would bias them). Reference labels for these scenarios can
  only come from the Stage 7 annotation process.

## 3. Contamination rules

- The author has read the main and challenge dialogues during the Stage 0 audit (D-012). Extension
  scenarios must not copy or paraphrase them: an automated check rejects any 8-word sequence shared with
  any evaluation or challenge dialogue turn.
- Dev variants are derived **only** from the 8 development scenarios.
- Prompts were frozen at their current versions (analyzer, tutor, summary, strategies, A1/A1b) before
  authoring. Long-history content must never motivate a prompt or policy change. If it does, that change
  is flagged in the decision log and the long-history results are marked contaminated.
- The long-history split is **held out** (locked exactly like evaluation and challenge); dev variants
  are development data.

## 4. Structural requirements (checked by `app.datasets.extension`)

Long history:
- At least 12 scenarios; 15 to 40 history messages each (both roles counted); at least 3 sessions.
- History alternates tutor then student within a session; every student message carries a unique
  `opportunity_id`; the final message is a student question in a new session.
- Every concept id used in metadata exists in the catalogue.
- Per-scenario metadata: `category`, `target_concept`, `assessment_mode`, `provenance`, `review_status`,
  `protocol_version` (same separation as v1: metadata never reaches prompts).

Dev variant:
- 7 to 12 history messages, `derived_from` naming a development scenario, `variant_kind` in
  {paraphrase, concept_transfer, distractor_added}.

## 5. Coverage targets for the long-history split

Each target is met by at least one scenario:

1. A persistent misconception separated by long irrelevant segments (distractors; AUDIT weakness (m)).
2. Improvement over time, so stale-misconception claims are possible.
3. Resolution followed by reactivation.
4. A two-hop prerequisite weakness.
5. An unknown prerequisite: lots of unrelated activity, no evidence on the prerequisite.
6. Assisted correct answers that must not count as independent demonstrations.
7. Alternating mixed evidence across sessions.
8. An active misconception irrelevant to the final question.
9. A window-sensitive sequence (windows 1, 2 and 3 give different states).
10. Concepts never targeted in v1 (P01, P03).
11. Two interleaved concepts with different states.
12. Verified assessment context with a weak prerequisite.
13. A long history containing no decisive evidence at all.

## 6. Style

Undergraduate register, short messages (one to three sentences), plausible but simple DSA content,
no personal data, no names. Tutor turns pose a task or respond; they do not state the learner's state.

## Amendments

- **v1.0.1 (2026-12-09, during authoring, before any validation or run):** dev variants may have 6 to 12
  history messages (was 7 to 12), because five of the eight development sources have only 6 messages and
  paraphrase variants keep the source length. No other rule changed. Recorded as D-056.
