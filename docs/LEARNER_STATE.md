# Learner state: how evidence becomes state (Stage 2)

Code: `backend/app/services/` (`evidence_validator.py`, `opportunity_manager.py`, `mastery_policy.py`, `learner_state_manager.py`).

1. **Analyzer** (`evidence_analyzer.py`) returns observations only. Its schema forbids ids, eligibility and mastery (`extra="forbid"`). It never sees learner mastery or scenario metadata.
2. **Validator** decides `accepted` (structure, catalogue, quote provenance, type/correctness/signal consistency) and `eligible` (P/N only, student-attributed, P needs no observed assistance, P quote not copied from the tutor, an opportunity exists). Every reason is stored. A matching quote proves provenance only, not that the interpretation is correct.
3. **Opportunity manager** assigns server-generated opportunities (D-037).
4. **Learner-state service** commits one turn in one transaction under a per-learner row lock (D-039): stores every observation (rejected ones with `finalized=false`), applies D-035 supersession, then rebuilds each affected concept by deterministic replay (D-038), writes state and misconception history, and stores unclassified misconception reports for review.
5. **Supersession / retraction** (`supersede`) and **rebuild** use the same replay. A forced rebuild after corrupting the cached row restores it (tested).

Field definitions: D-040. Status RETRACTED and tombstones: D-041.

Fidelity evidence: `backend/tests/test_mastery_policy.py` compares `ConceptPolicyState` against the unmodified reference on every sequence of length 1–3 over a 144-event alphabet plus 20,000 random longer sequences.
