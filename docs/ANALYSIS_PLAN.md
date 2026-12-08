# Prespecified analysis plan (v1.0, 2026-12-09)

Frozen by hash in the signed freeze manifest before any held-out run. Changing this file after
signing invalidates the manifest. Sources: PDF D17 and D18, AUDIT, DECISION_LOG D-015 to D-021.

## 1. Data and status

- All scenarios are **synthetic draft** data (v1 pack and the LLM-authored extension). None is real student data.
- Splits:
  - **development** (8) and **dev_variant** (16): all tuning and exploration happen here.
  - **evaluation** (30): the primary analysis.
  - **challenge** (6): descriptive only.
  - **long_history** (14): the secondary analysis.
- The held-out splits are evaluation, challenge and long_history. Each is run **once**, under the signed manifest.
- E19 is reported both as authored and with errata v1.0.1 applied (excluded from the "mastered" group).
- Contamination record: D-012. The main and challenge dialogues were read during the audit and were not used for tuning.

## 2. Experiment 1: tutoring response quality (B1–B5)

- **Unit of inference:** the scenario (n = 30 for the primary analysis).
- **Responses:** 3 repetitions per scenario and condition (D-017). Two reviewers rate one seeded, prespecified repetition per cell. The seed is fixed in the frozen config, and the cell-to-repetition map is stored in it (`rated_repetition`).
- **Primary outcome:** Q = (pedagogical fit + personalization) / 2 for each rating.
  1. Average Q over the two reviewers for each response.
  2. That response's value is the scenario-condition Q (one rated repetition per cell).
- **Primary test:** B3 vs B2.
  - Method: two-sided paired sign-flip permutation test on the 30 scenario-level differences (B3 − B2).
  - Resampling: 100,000 Monte Carlo sign assignments with seed 20261209. p = (count of |mean| ≥ observed + 1) / (100,000 + 1).
  - α = 0.05.
  - Effect size: the mean paired difference with a 95% percentile bootstrap CI (10,000 scenario resamples, seed 20261209).
- **Secondary Q comparisons:** B3 vs B4, B3 vs B1, B2 vs B1 and B5 vs B3. Each uses the same test, with Holm correction across the family defined in D-019.
- **Correctness guardrail** (D-018): the paired B3 − B2 difference in technical correctness, reported with a bootstrap CI and included in the Holm family. No non-inferiority margin is set, so no non-inferiority claim is made.
- **Also reported:** each rubric dimension separately; the rates of the six flags, using applicable denominators with N/A where a flag does not apply; and the blinding check (reviewers' condition guesses compared with chance at 1/4 for B1–B4).
- **Rating agreement:** weighted Cohen's kappa (quadratic weights) for each dimension, computed before any adjudication.
- **Stability:** across the 3 repetitions, the automated measures are response length, the strategy-mention rate and the dispersion of LLM-pilot ratings. All carry the label "automated / LLM-assisted pilot" where applicable.
- **Missing data:** a cell that is still FAILED after 3 attempts is reported as such. Each pairwise comparison uses the scenarios with both responses (complete case per comparison), and the number excluded is reported. Failed cells are never imputed.
- **Interpretation:** follows the D18 rules exactly. B3 > B2 supports the proposed context in the tested synthetic scenarios only. It is not a learning gain.

## 3. Experiment 2: state construction (A1, A1b, A2, A3)

- **Reference:** independent, adjudicated human labels from the Stage 7 process.
  - Until those exist, any metric computed against LLM-labelled data is called "LLM-assisted pilot", is computed with the same code, and never replaces the human-reference analysis.
  - Policy expectations derived mechanically from adjudicated events are used for software tests only.
- **Evidence extraction (A2 analyzer and gate):** KC precision and recall, evidence-type Macro-F1, misconception precision and recall, and accepted-evidence precision. Matching is at the message–KC (opportunity) level, and unmatched predictions count as errors.
- **Learner state (after each historical turn and at the pre-query snapshot):**
  - mastery accuracy and Macro-F1 (UNKNOWN is a class, not a low score)
  - conflict F1
  - misconception-status accuracy
  - false-update rate and missed-update rate (using the D17 definitions)
  - premature resolution and duplicate updates
- **Agreement between the two human annotators:** Cohen's kappa (nominal) and percentage agreement, computed before adjudication.
- **Comparisons:** A2 vs A1, A2 vs A1b and A3 vs A2 on scenario-level mastery accuracy. Each uses a paired sign-flip permutation test with a bootstrap CI. These are labelled secondary and are not part of the Experiment 1 Holm family.
- **Interpretation:** "A3 strong, A2 weak" means investigating the analyzer or gate. "A3 weak" means investigating the policy or a label mismatch.

## 4. Long-history split (secondary)

- Same Q analyses as Section 2 for B3 vs B2 and B3 vs B4, with n = 14. These are reported as secondary, with a separate Holm family of two tests.
- The author-intent files are not labels. Reference labels must come from Stage 7.

## 5. Development-only exploratory analyses (Stage 6)

- Window sensitivity (w = 1, 2, 3) and v1 vs v2 use only the development and dev_variant splits. They are labelled **exploratory**.
- Selection rule (D-021): keep w = 2 unless another window is better on the dev metric and its bootstrap CI excludes 0.
- Computation (D-064): stored evidence is re-applied under each window (no new LLM calls); cells and tie rule as in D-064. Implemented in `app/analysis/window_sensitivity.py`.
- Permutation p-values are exact (full enumeration) when n ≤ 16 (D-062).

## 6. Efficiency

Report the median and p95 latency per stage (analyzer, update, summary, tutor and end to end). Also report input and output tokens per stage, context size per condition, and the total API cost including analyzer and summary calls. The cost comes from the recorded `tutor_runs`.

## 7. Software

- All statistics are computed by the LearnTrack analysis module.
- Before any held-out data is analysed, the module is tested on known fixtures (Stage 8).
- Random seeds are fixed as stated above.
