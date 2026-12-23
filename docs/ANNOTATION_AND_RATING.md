# Annotation, adjudication, pilot labels and blinded ratings (Stages 6–7 tooling)

Status: built and tested with test-only providers. **No human annotation, no rating and no LLM pilot
labelling has been executed.** All scenarios are synthetic drafts, not real student data.

## Label sources (hard rule 3)

| `label_source` | Written by | Used for |
|---|---|---|
| `HUMAN_INDEPENDENT` | `annotate import` from one reviewer's sheet | agreement (before adjudication) |
| `HUMAN_ADJUDICATED` | `annotate import` from the adjudicated sheet | A3 and the human-reference analysis |
| `LLM_ASSISTED_PILOT` | `pilot run` only | pilot analyses, always labelled "LLM-assisted pilot" |

A database check makes pilot rows carry `labeller_model` and no reviewer.

## Human annotation workflow (D-066)

1. `learntrack annotate packets --scenarios … --reviewers R1,R2 --seed N --out DIR`
   writes, per reviewer, `annotation_<R>.csv` (one prefilled row per student message), `dialogues_<R>.md`
   (dialogue only, scenario order shuffled per reviewer), `catalogue.json` and `packet_manifest.json`.
   No category, target, provenance, model output or learner state is included.
2. Reviewers fill their sheets independently (format: `datasets/templates/README.md`).
3. `learntrack annotate import --sheet R1.csv --source HUMAN_INDEPENDENT` (and the same for R2). Every row is
   validated: enums, catalogue ids, misconception–concept membership, exact quotation from that message,
   signal consistency (ENDORSE only with N, CORRECT only with P), no judged state on final-query rows.
   All errors are reported at once; nothing is imported if any row fails; existing labels are never overwritten.
4. `learntrack annotate agreement --scenarios …` reports Cohen's kappa and percent agreement for evidence type,
   judged mastery and misconception status, before adjudication.
5. `learntrack annotate adjudication-sheet --scenarios … --reviewers R1,R2 --out ADJ.csv`: agreed fields are
   pre-filled (AGREED); any disagreement leaves the field blank, marks the row UNRESOLVED and puts both values
   in `adjudication_note`. The adjudicator fills blanks and sets RESOLVED.
6. `learntrack annotate import --sheet ADJ.csv --source HUMAN_ADJUDICATED` (refuses UNRESOLVED rows).
   A3 can then be planned (it refuses scenarios without adjudicated labels).

## LLM pilot annotator (D-065)

`prompts/pilot_annotator.md` (v1.0.0, written from the annotation guide only). One call per student message,
with the preceding dialogue and the pilot's own previous judgement. The provider family must differ from the
analyzer's. `learntrack pilot estimate` composes every prompt offline and prices it; `pilot run` on a paid
provider needs `--confirm-sha` equal to that estimate's hash and stops at the spend cap (upper × 1.2).

Offline estimates (no call made; `docs/test_outputs/pilot_annotator_cost_estimate.json`, max 2,000 output tokens):

| Split (scenarios, calls) | 2.5 Flash-Lite | 3.1 Flash-Lite | 3.5 Flash-Lite | Haiku 5.5 |
|---|---|---|---|---|
| development (8, 34) | $0.02 / $0.04 | $0.06 / $0.13 | $0.09 / $0.20 | $0.02 / $0.04 |
| dev_variant (16, 70) | $0.04 / $0.08 | $0.13 / $0.27 | $0.19 / $0.42 | $0.05 / $0.09 |
| evaluation (30, 120) | $0.07 / $0.13 | $0.22 / $0.45 | $0.32 / $0.71 | $0.08 / $0.16 |
| challenge (6, 25) | $0.01 / $0.03 | $0.05 / $0.09 | $0.07 / $0.15 | $0.02 / $0.03 |
| long_history (14, 143) | $0.09 / $0.16 | $0.27 / $0.55 | $0.40 / $0.86 | $0.10 / $0.19 |

(expected / upper bound; Gemini upper bounds assume thinking tokens count within max output tokens, unverified.)

## Blinded response ratings (D-067)

1. `learntrack ratings export --run ID --raters R1,R2 --seed N --out PACKETS --key-dir RESEARCHER` writes
   `ratings_<R>.csv` and `responses_<R>.md` per rater; `rating_key.json` and `packet_manifest.json` (including
   missing or FAILED cells) go to the researcher directory, which must be outside the packet directory.
2. `learntrack ratings import --sheet R1.csv --key RESEARCHER/rating_key.json`: scores 1–5, flags Y/N/NA,
   guess codes validated; no overwrite.
3. `learntrack ratings blinding --key …`: per-rater guess accuracy on B1–B4 vs 1/4.

## Dev-only window sensitivity (D-064)

`learntrack analysis window --run ID --reference HUMAN_ADJUDICATED|LLM_ASSISTED_PILOT` re-applies the stored
evidence of repetition 1 of each dev replay under v1-w1, v1 and v1-w3 (no LLM call) and applies D-021.
Non-development splits are refused. No v2 policy exists yet; one will be defined only from dev results.
