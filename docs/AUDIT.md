# LearnTrack — Stage 0 Audit

- **Date:** 2026-12-09
- **Scope:** Read-only audit of the supplied materials. No application code was written and no LLM or paid API calls were made.
- **Status of all data:** The 44 scenarios are **synthetic, researcher-authored draft dialogues** (each file says "not actual learner records"). All catalogue items (20 KCs, 18 edges, 20 misconceptions) are `review_status: PENDING`. No human annotations, model outputs or experiment results exist yet.

## 1. Inputs and provenance

| Input | Location | Notes |
|---|---|---|
| Engineering spec | `LEARNTRACK_COMPLETE_PRODUCT.md` (upload) | 43 sections, 2,091 lines |
| Research spec D01–D18 | `LearnTrack_Final_Specification.pdf` (upload, 17 pages) | Text extracted with `pdftotext -layout` |
| v1 dataset ZIP | **Embedded inside the PDF** as attachment `LearnTrack_v1_Implementation_Evaluation_Pack.zip` | Extracted with `pypdf` into an isolated folder. SHA-256 `dc7e1c12…ad51a`. 17 files. |
| Loose dataset files | 13 uploads + 3 project files (`topics.json`, `response_rubric.json`, `review_scenarios.json`) | |

**ZIP vs loose files:** All 17 files in the embedded ZIP are **byte-identical** (SHA-256) to the 16 loose files that were uploaded plus the 3 project files. So there is one version of the v1 pack, not two. The extracted pack and checksums are stored at `datasets/v1_original/`, `datasets/v1_original.zip` and `datasets/v1_original.SHA256SUMS`.

## 2. Commands executed and actual results

Raw output files are in `docs/audit_outputs/`. Environment: Python 3.13.18, Linux container.

| # | Command | Result |
|---|---|---|
| 1 | `cd datasets/v1_original && python3 -m unittest -v test_policy` | **Ran 6 tests, OK** (exit 0). `test_duplicate`, `test_gate`, `test_invalid_no_mutation`, `test_lifecycle`, `test_no_phantom_misconception`, `test_sequences` all `ok`. |
| 2 | `python3 -I scripts/audit/count_subtests.py datasets/v1_original` | `tests_run=6 failures=0 errors=0 subtests_passed=216 subtests_failed=0`. `unittest -v` does not print passing subtests, so this runner counts them explicitly. It confirms all 216 length-3 sequences over {P,N,W,V,Z,U} were executed and passed. |
| 3 | `python3 -I scripts/audit/probe_policy.py datasets/v1_original` | 11 observational probes of untested behaviour (see §4.2). These are characterisations, not pass/fail tests. |
| 4 | `python3 -I scripts/audit/validate_pack.py datasets/v1_original` | **27 PASS, 0 FAIL** structural checks, plus INFO lines (see §3). |

What these results do **not** show: they do not validate semantic interpretation, the educational correctness of the catalogue, the Neo4j import (the Cypher was **not executed** on Neo4j), or anything about real learners.

## 3. Dataset facts (verified by script)

- 1 domain, 9 topics, **20 KCs**, 20 misconceptions (one per KC, `M_<KC>`), **18 PREREQUISITE_OF edges**. Endpoints are valid, there are no duplicate edges and the graph is acyclic.
- `concept_graph.cypher` matches the JSON exactly: 20 concepts, 20 misconceptions, 18 edges with the same scopes.
- **Count check.** The figure of 16 KCs comes only from the README, which says this pack "supersedes the earlier 16-concept draft". Every machine-readable file, the PDF and the product spec say 20 KCs and 18 edges. There is no current count inconsistency.
- Scenarios: 8 dev, 30 main, 6 challenge, which is 44 with unique IDs. All target KCs are valid. Message IDs are unique and every history alternates tutor and student turns. The main split has **90 historical student turns**, matching D18.
- Student turns per history: **42 scenarios have 3**, C01 has 4 and D01 has 5.
- In every scenario, each student turn has its own session ID, and `opportunity_id` always equals the message ID.
- `review_scenarios.json` has the same dialogue as the source files and strips `category`/`target_concept`. It **keeps `opportunity_id`** and `assessment_mode`.
- `annotation_template.csv` has 179 rows: exactly one row per historical student turn plus one per final query, across all 44 scenarios.
- Coverage of main-split targets: D04, D07 and P04 are targets 3 times each. **P01 and P03 are never a target in any split.** D04, D07 and D08 have **no prerequisite edges**, so prerequisite reasoning cannot be exercised for them.

## 4. Specification inconsistencies

Each item gives the evidence, then the proposed resolution. Items marked **[USER]** need your decision. The rest have a conservative default recorded in `DECISION_LOG.md`.

### 4.1 Data and spec-text inconsistencies

| ID | Inconsistency | Evidence | Proposed resolution |
|---|---|---|---|
| I-01 | **E19 target does not match its history.** | `target_concept: D16` (BST search), category `mastered`. Both student turns test **D15** (ancestor-bound BST invariant). Only the final query is about D16. Under a per-KC policy, D16 = UNKNOWN and D15 = CONFIDENT, so the "mastered" label holds for D15, not D16. | Do not edit v1. Publish a versioned errata file (`datasets/errata/v1.0.1.json`) recording that E19's history evidences D15, and keep the original. Category-level analyses report E19 both with and without the errata. Educator review should decide whether E19 becomes a prerequisite-mastered case or is re-authored. Target metadata is not runtime input, so B-condition prompts are unaffected. **[USER]** |
| I-02 | **E12 attribution is ambiguous.** | Category `prerequisite`, target D06. The student says "assigning p changes A.next to B automatically", which literally matches **M_D06** (the target's own misconception) as well as M_P03. P03 is also only a **2-hop** prerequisite of D06 (P03→D05→D06). | Flag for annotators. Do not pre-assign. Report E12 separately in category analyses if reviewers attribute it to D06. |
| I-03 | **E13 relies on a 2-hop prerequisite.** | Target D09. The history shows a P01 difficulty, but P01 reaches D09 only through D02 (P01→D02→D09). The case works only if `PREREQUISITE_MAX_DEPTH ≥ 2`. | Keep depth 2 (spec default) and freeze it. Record that E12 and E13 depend on it. |
| I-04 | **Window sizes 1 and 3 have no derivation rules.** | The spec requires a 1/2/3 window sensitivity analysis but gives only the window-2 table. Window 3 is undefined for sequences such as P,P,N or N,P,P. | Define `v1-w1` and `v1-w3` as **separate named policy versions** with explicit derivation tables, written before any dev run. v1 (w=2) is unchanged. |
| I-05 | **Conflict within one opportunity.** | The PDF says "multiple conflicting observations within one opportunity are U". The reference policy keeps the first accepted event and silently ignores a later contradictory one for the same opportunity (probe P1). | The reference policy assumes finalized events. Collapse conflicts to U in the validator or opportunity manager **before** the policy. The policy itself stays unchanged. |
| I-06 | **A misconception can resolve without becoming ACTIVE.** | The lifecycle is drawn as CANDIDATE→ACTIVE→RESOLVED. The reference moves CANDIDATE to RESOLVED after 2 corrections (probe P2). | Preserve the reference behaviour, because it is the v1 truth. Document it in `MISCONCEPTION_LIFECYCLE.md`. A change would be a v2 policy evaluated on dev only. |
| I-07 | **Rating template does not match the rubric flags.** | The rubric lists 6 flags. The template has 5, **missing `missed_active_misconception`**, and 3 names differ (`unsupported_claim` vs `unsupported_history_claim`, `stale_misconception` vs `stale_misconception_claim`, `missed_relevant_prerequisite` vs `missed_prerequisite_remediation`). | Treat the rubric names as canonical. Ship a template v1.1 with all 6 flags plus a column mapping, and keep the original template. |
| I-08 | **The annotation template mixes independent judgement with policy expectation.** | The guide says to judge educational state independently and, separately, derive policy expectations. The template has only one set of `expected_*` columns and **no opportunity-grouping column**. | Template v1.1 gets separate `judged_mastery/sufficiency/conflict` columns (human, independent) and `adjudicated_opportunity_id`. Policy-derived expectations are computed by software, never typed by reviewers. |
| I-09 | **IDs are not domain-qualified in the Cypher.** | Topics are namespaced (`DSA:FOUNDATIONS`), but Concept and Misconception IDs are not (`P01`), and the unique constraint is on bare `id`. A second domain with a `P01` would collide. The product spec requires domain-qualified IDs throughout. | Store `DSA:P01` as the key with `local_id: "P01"`. Generate the graph from JSON with our importer. Keep the supplied Cypher as an unmodified reference artifact and run it once on Neo4j in Stage 1 to verify it. |
| I-10 | **Provider scope.** | The product spec and PDF name Gemini (default) and OpenAI only. Your brief adds Anthropic. | Add an Anthropic adapter as a documented extension. Gemini stays the default. The model IDs for all three are checked against official docs in Stage 1, and none are hard-coded from memory. |
| I-11 | **Frontend scope.** | Product spec §§5, 23, 24 and 33 require a full React/TS frontend, auth/RBAC, dashboards and Playwright tests. Your Stage 1–9 plan has no frontend stage. | See weakness (i). **[USER]** |
| I-12 | **Response counts vs repetitions.** | D18 assumes 120 B1–B4 responses (1 per condition) and 240 ratings. Your brief sets repetitions to 3 by default, which gives 360 B1–B4 responses (450 with B5). | Paired inference stays at the 30-scenario level, with repetitions averaged within each scenario-condition before testing. Human rating volume must be decided (see weakness (e)). **[USER]** |
| I-13 | **`assessment_mode` has no stated role.** | Every scenario has it (only C06 is `verified_assessment`). The spec doesn't say whether it is runtime task context or hidden metadata. It is kept in the review copy. | Treat it as **runtime-permitted common task context**, because a real deployment would know whether work is assessed. Pass it identically to all conditions. |
| I-14 | **The technical-correctness guardrail is undefined.** | The rubric says "technical correctness guardrail" but gives no threshold or test. | Report the B3−B2 paired correctness difference with a CI as a prespecified secondary outcome. Make no non-inferiority claim unless a margin is fixed before the held-out run. **[USER]** if you want a margin. |
| I-15 | **Secondary comparisons are not listed.** | Holm correction is required, but the family isn't enumerated. | Proposed family, fixed before any held-out run: B3 vs B4, B3 vs B1, B2 vs B1, B5 vs B3 on Q, plus B3 vs B2 on correctness. |
| I-16 | **Citations are unverified.** | README and PDF cite 2026 venues (IntelliCode EACL 2026, Difficulty-aware DialogueKT BEA 2026, LongTutor ACL 2026, Bartoš 2026). | **Not verified in Stage 0.** They will be checked against the actual DOIs/URLs in Stage 9 before any are cited, and unverifiable ones will be flagged. |
| I-17 | **Duplicate final queries across splits.** | E05 and C05 both end with "How do I analyse a nested loop?". E11 and C04 share their final query. | Intended by design (same query, different history), but these must be reported separately and never pooled. |
| I-18 | **Opportunity and session boundaries are trivial.** | Every student turn is its own session and opportunity, but the guide says "a new session alone does not prove a new independent opportunity". D03-U3 contains a self-corrected slip inside one turn. | In replay, dataset groupings are used as **candidate** groupings, subject to adjudication, as the spec states. Adjudicated groupings are stored as a separate label layer. |

### 4.2 Reference-policy behaviour not covered by the supplied tests (observed, `03_policy_probes.txt`)

| Probe | Observed behaviour | Note |
|---|---|---|
| P1 | P then N with the same opportunity ID: second event ignored, state `DEVELOPING/LIMITED/False` | First wins. Upstream must produce U (I-05). |
| P2 | CANDIDATE + 2 corrections → RESOLVED | See I-06. |
| P3 | ACTIVE → correction → endorsement: stays ACTIVE, streaks `1/0` | Matches spec rules 3, 5 and 6. |
| P4–P6 | Empty opportunity ID, unknown evidence type and duplicate misconception IDs each raise `ValueError` | Good. Not in supplied tests, so they will be added in Stage 2. |
| P7 | Ineligible N+ENDORSE: no state or misconception change | Good. |
| P8 | PPPPN → `DEVELOPING/LIMITED/conflict=True` | Four earlier positives are forgotten. Relevant to (g). |
| P9 | NNNNP → `DEVELOPING/LIMITED/conflict=True` | Symmetric. |
| P10 | CORRECT on an unseen misconception → no record | Matches "no phantom misconception". |
| P11 | Two misconception IDs keep independent streaks | Good. |

The reference does **not** implement supersession or rebuild, timestamps or exposure counts. The README says these are persistence responsibilities, so they are built in Stage 2 and tested against the reference by replaying event logs.

## 5. Undefined components

| Component | What the spec says | Gap | Proposed v1 definition (engineering decision, logged) |
|---|---|---|---|
| **Concept retrieval** (what the analyzer is shown) | "Candidate knowledge components and learning objectives", "relevant misconception definitions" | It doesn't say how candidates are chosen. | Pass the **full 20-KC catalogue** with objectives and all 20 misconception definitions, plus the learner's unresolved misconception records. The catalogue is small (about 3k tokens), and a retrieval step would add an error source that confounds A2. Revisit if a domain exceeds about 100 KCs. |
| **Task-scope determination** | "Identify the actual task scope", and edges carry scopes | Nothing maps a live query to a scope string. | Scope only matters where a target has incoming edges with **different** scopes. In v1 that is **only D02** (`ARRAY_TRAVERSAL` from P02, `LOOP_BASED_TRAVERSAL` from P01); every other target's incoming edges share one scope. v1: treat all incoming edges to the target as applicable, record the scope string in the rationale, and log the D02 simplification. A scope classifier would be a later, versioned addition. |
| **Factual-question detection** | Priority 1: "straightforward factual request → DIRECT_EXPLANATION" | No definition. Priority 1 sits **above** misconception repair, so if "Why does my binary search miss targets?" (E01) were classed as factual, an ACTIVE misconception would never be repaired. | The analyzer returns `intent` from a closed enum (`FACTUAL_LOOKUP, CONCEPT_EXPLANATION, DEBUGGING, PRACTICE_REQUEST, ASSESSMENT_HELP, META_OR_NONEDUCATIONAL, OTHER`). `FACTUAL_LOOKUP` is defined narrowly: a definition, syntax or terminology lookup with no reasoning about the learner's own work. The spec priority order is kept unchanged in v1. Whether an ACTIVE misconception should override `FACTUAL_LOOKUP` would be a v2 question for dev only. **[USER]** to confirm the narrow definition. |
| **Non-educational routing** | "Skip unnecessary analysis for clearly noneducational interactions using conservative routing" | No rule given. | **Research replay never skips the analyzer**, because skipping would change A2/B3 inputs. For live use, a deterministic allow-list only (empty, greetings, thanks-only messages under a length bound) skips analysis, and the skip is logged. No LLM router. |
| **Opportunity grouping (live)** | Server-managed. New message or session ≠ new opportunity. Conservative when unsure. | It doesn't say how the server knows a new task began. | An opportunity opens when (a) the tutor response is generated under a strategy that poses a task (DIAGNOSTIC_QUESTION, GUIDED_PRACTICE) and the composer records the posed-task text server-side, or (b) the analyzer marks the student turn as a new student-initiated task and it does not continue the open task. Follow-ups attach to the open opportunity, and ambiguous cases join the open one (conservative). The decision and its provenance are stored. **Replay uses the dataset groupings**, subject to adjudication. |

## 6. Research-design weaknesses

Each weakness has a justification and a proposed resolution. The resolutions are proposals, and any that change methodology are logged as decisions before they are used.

### (a) 3-turn histories cannot test long-term history advantage
**Justification:** 42 of 44 histories have exactly 3 student turns (6 short messages). B2's "complete transcript" is then a few hundred tokens and fully in view, so structured state cannot show an advantage from compression, persistence or selection. Window 2 and window 3 can only differ when all 3 turns are decisive for the same KC.
**Resolution:** Limit main-benchmark claims to "context representation for short multi-session histories". Build the Stage 5 long-history split (15–40 turns, multiple sessions, at least 12 scenarios, synthetic, with an authoring protocol, irrelevant and distracting segments, and resolved-then-stale misconceptions). Report it as a **separate** analysis, never pooled with the main split.

### (b) Policy-derived expectations are circular
**Justification:** Categories such as "mastered" (= P,P) and "persistent" (= N,N) were authored to the v1 policy. Draft expected states (e.g. the PDF's E01 note "N, N, Z → NEEDS_SUPPORT/REPEATED; M_D10 ACTIVE") come from running labels through that same policy. Scoring A2 against them measures **fidelity to the policy, not validity**.
**Resolution:** Keep three label layers apart: (1) policy-fidelity expectations, generated by software from adjudicated events and used only for software tests; (2) **independent educational judgements** from reviewers, made without seeing the algorithm, which are the RQ1 reference; (3) scenario design categories, used only for stratified reporting. Report A3 against layer 2 to test policy validity, and report divergence cases qualitatively.

### (c) 8 dev scenarios cannot select a window size
**Justification:** Only D01 (5 turns) has enough decisive turns for windows 1, 2 and 3 to diverge meaningfully. With n=8, any difference is within noise, and choosing the window from it is effectively a coin flip that also eats the dev budget.
**Resolution:** (1) Prespecify the rule: **keep w=2 (v1) unless a non-default window is better on the dev metric and the bootstrap CI excludes 0**. (2) Add Stage 5b synthetic dev variants built to contain discriminating sequences (P,P,N; N,P,P; and so on), marked synthetic and dev-only. (3) Label the result exploratory.

### (d) The Q metric favours state-aware responses
**Justification:** Q = (pedagogical fit + personalization)/2. Personalization rewards explicit use of learner evidence. Prompts with an explicit state block tend to produce visible "earlier you said…" references, which raters read as personalization even when B2 used the same information implicitly. Such references also let raters guess the condition, which breaks blinding.
**Resolution:** Keep Q as the prespecified primary outcome, since changing it would be a silent methodology change. Also report each component separately, correctness as a guardrail (I-14), and the `unsupported_history_claim` and `stale_misconception_claim` flag rates. Add a **blinding check** where reviewers guess the condition (Stage 7) and report guess accuracy against chance (1/4 for B1–B4).

### (e) Single sample per condition at T=0.3
**Justification:** With one draw per scenario-condition, sampling variance from the tutor is confounded with the condition effect, and no within-condition variance is observed.
**Resolution:** Use 3 repetitions by default (your brief) and average Q within each scenario-condition before the paired permutation test, so the unit stays at 30 scenarios. Human rating volume triples (720 B1–B4 ratings with 2 reviewers). Option: rate one prespecified random repetition per cell with humans, and use the others only for automated stability metrics. **[USER]**

### (f) A1 vs A2 information non-equivalence
**Justification:** A1 receives the prior state with the new dialogue. A2's analyzer deliberately **withholds** prior mastery (to reduce confirmation bias), but A2 also gets validation and a deterministic policy. A1−A2 differences therefore mix "information", "rules" and "determinism".
**Resolution:** Define equivalence at the pipeline level: both get the identical prior state, the same new dialogue and the same domain catalogue. A2 consumes prior state in the policy rather than the analyzer, and this is recorded as an architectural difference. Add **A1b**, a direct LLM update whose prompt states the v1 evidence taxonomy and the window-2 rules in natural language, so that A1b vs A2 isolates deterministic enforcement and A1 vs A1b isolates rule knowledge.

### (g) v1 ignores recency and difficulty
**Justification:** The window-2 policy has no time and no difficulty weighting. PPPPN gives DEVELOPING/conflict (probe P8). Difficulty is recorded but unused, and a BASIC P and a TRANSFER P count the same.
**Resolution:** v1 stays exactly as the reference. Candidate **v2** policies (e.g. difficulty-gated CONFIDENT, which needs at least one APPLIED/TRANSFER P, or a longer window with a majority rule) become separately versioned modules, evaluated **on dev only** (Stage 6). They are adopted for held-out runs only if frozen before Stage 8 under a prespecified rule.

### (h) The quote check is provenance-only
**Justification:** An exact-substring check proves the quote exists in the student message, not that it supports the label. Short quotes ("Yes", "4") match trivially and can be attached to any interpretation.
**Resolution:** The validator requires (1) a quote from the **current student turn only** (not tutor text); (2) a normalised match with a minimum length (e.g. at least 3 tokens, or the whole message if shorter); (3) for P, a quote that is not a substring of the immediately preceding tutor turn, which catches copied answers. Measure **accepted-evidence precision** against human labels (D17). Never describe the gate as semantic validation.

### (i) Scope bloat
**Justification:** The product spec asks for a production application: React/TS frontend, auth with 4 roles, rate limiting, GDPR export and delete, dashboards, Playwright E2E, production deployment and so on. None of these are needed to answer RQ1–RQ3, and each adds maintenance and bug surface. Your staged plan already omits the frontend.
**Resolution:** Build the research core first (FastAPI, Postgres, Neo4j, research CLI and API, and the annotation and rating tools as minimal server-rendered or CLI or CSV workflows). Defer the full student frontend, auth/RBAC beyond what reviewer blinding needs, and the production deployment. Record this as an explicit deviation from the product spec. **[USER]**

### (j) LLM-judge bias
**Justification:** LLM labellers and raters show self-preference and same-family preference, verbosity bias, position bias and sensitivity to explicit personalization cues. If the pilot annotator shared a family with the analyzer, agreement would be inflated.
**Resolution:** The pilot annotator must come from a **different model family** from the analyzer and tutor. Use blinded, shuffled presentation, no condition names, and fixed prompts with hashes. Label every metric as "**LLM-assisted pilot labels**". Never pool these with or substitute them for human labels. Report LLM-vs-human agreement once human labels exist.

### Additional weaknesses found during the audit

- **(k) Contamination exposure.** The guide says the main set "has been adapted from a prior draft visible to the team". This audit has also read all 44 dialogues in full, which was necessary to check them. Reading is not tuning, but prompt design from here on must use dev material only, and any later prompt change prompted by a main or challenge case must be flagged. This exposure is recorded in the decision log (D-012).
- **(l) Uneven coverage.** P01 and P03 are never targets. D04, D07 and P04 appear 3 times. D04, D07 and D08 have no edges. Per-KC results are not estimable, so report only pooled and per-category results, with N per cell.
- **(m) No distractor content in histories.** Every history is on-topic, so B2 is never penalised for irrelevant context. The long-history split should include irrelevant segments.
- **(n) Pilot scale.** Thirty synthetic scenarios are not power-justified (as the PDF says). Results are pilot evidence, effect sizes and CIs are primary, and a null result is not equivalence.

## 7. Open items needing your decision (summary)

1. E19 handling (I-01): errata file plus dual reporting, as recommended.
2. Frontend and production-app scope (I-11/(i)): research core first, with the frontend deferred, as recommended.
3. Human rating volume with 3 repetitions ((e)/I-12): rate one prespecified repetition per cell, as recommended.
4. Correctness guardrail margin (I-14): no margin, report the CI only, as recommended.
5. Narrow `FACTUAL_LOOKUP` definition, with the spec priority order kept for v1 (§5): recommended.
