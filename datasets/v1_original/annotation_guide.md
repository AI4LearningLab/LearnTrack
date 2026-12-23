# LearnTrack v1.0 — independent annotation protocol (draft)

Use `review_scenarios.json`, the concept and misconception catalogues, and your own copy of `annotation_template.csv`. Do not view model outputs, policy-derived states or scenario category/target metadata while labelling. Two DSA educators should annotate independently; adjudicate disagreements after calculating agreement. Catalogue and task scopes require educator review first. This dataset is synthetic, not actual learner data.

## Turn labels
Annotate each student turn in context of the preceding dialogue only (do not look ahead); split multi-concept reasoning into separate rows. Record concept ID or NONE if not relevant; for one concept and one opportunity, record at most one decisive classification. Record correctness (CORRECT/INCORRECT/MIXED/NOT_ASSESSED), assistance (NONE_OBSERVED/HINT/ANSWER_GIVEN/UNKNOWN), task difficulty (BASIC/APPLIED/TRANSFER/UNKNOWN), exact supporting quotation, evidence type and rationale. NONE_OBSERVED means no assistance is visible, not proof the learner used no outside help.

- P: diagnostic correct independent explanation/trace; no observed answer-bearing assistance. A bare correct answer normally W.
- N: explicit incorrect conceptual reasoning endorsed by student, not a typo or a quotation of another person's belief. A wrong output without diagnostic reasoning normally V.
- W: correct but limited or hint-assisted performance. Z if reproducing supplied answer without new reasoning.
- V: tentative incorrect response, isolated slip or non-diagnostic failure.
- Z: question, request, acknowledgement, copied answer or self-report without demonstration.
- U: conflicting or ambiguous evidence for the same concept and opportunity, or missing necessary context.

Eligibility: P/N only, with valid concept, clear attribution, exact quotation and distinct opportunity. Do not use model-produced confidence as evidence. If a task is ambiguous, mark U and explain. If an earlier turn within the same opportunity was subsequently corrected, preserve both raw observations and adjudicate the opportunity-level evidence; do not count both. For fixture replay, opportunity IDs are candidate groupings to be reviewed; live IDs must be server-managed and not accepted from the LLM. A new session alone does not prove a new independent opportunity.

Misconceptions: match endorsed beliefs to candidate catalogue IDs (ENDORSE); mark CORRECT only for explicit independent reasoning that addresses that exact belief. For unknown misconception, describe candidate separately for expert review. No automatic deletion. A tutor explaining a correction does not count. Differentiate a single observed endorsement from repeated stable misconception.

## Independent educational state judgement
For each relevant KC after each historical turn and at the final pre-query snapshot, judge independently: UNKNOWN = insufficient evidence; NEEDS_SUPPORT = observed conceptual difficulty; DEVELOPING = partial or conflicting knowledge; CONFIDENT = repeated diagnostic correct evidence in assessed scope. Mark evidence sufficiency NONE/LIMITED/REPEATED and conflict TRUE/FALSE. Do not mechanically run the proposed algorithm to create reference educational labels; note when professional judgement diverges from its policy. Separately derive exact expected implementation states from adjudicated event labels to test policy fidelity. Human judgments are reference estimates, not latent true mastery. UNKNOWN is not a lower mastery score.

## Response review
Use the common rubric and identical fixed historical transcript plus final query. Hide condition name, system prompt, state and design category; shuffle anonymized response IDs per scenario. Rate each independently 1–5, using 1/3/5 anchors, 2/4 intermediate. Flag unsupported or stale claims, unnecessary repetition, missed relevant prerequisites and assessment solution leakage only when an applicable opportunity exists (otherwise N/A). Do not penalize justified abstention when no evidence exists. A technically incorrect answer cannot be treated as educationally successful merely because personalized.

## Freeze protocol
Development: 8 cases. Main candidate benchmark: 30 cases. Challenge: 6 cases, report separately. The main set has been adapted from a prior draft visible to the team; do not tune prompts or rules against its responses. Obtain independent review and reserve fresh holdout cases if any benchmark examples were used for development. Save version/hash and label files before experiments. Never pass design category, expected states, annotations or ratings to the tutor/analyzer. Final response experiment uses state built from historical turns only and the common final query. Final-query evidence can be assessed separately. Actual human data collection requires institutional ethics approval and informed consent.
