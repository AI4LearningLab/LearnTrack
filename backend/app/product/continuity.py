"""Live-only profile and continuity projection. Never change mastery or experimental prompts."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select

from app import models as m
from app.services.learner_snapshot import LearnerSnapshot

LANGUAGES = ("Java", "Python", "JavaScript", "TypeScript", "C", "C++", "C#", "Go", "Rust", "Kotlin", "Swift", "Ruby", "PHP", "SQL")
DEPTHS = ("beginner", "intermediate", "advanced")
PROFILE_FIELDS = ("programming_language_pref", "language_pref", "explanation_depth_pref")
_LANG_PATTERN = "|".join(re.escape(s) for s in sorted(LANGUAGES, key=len, reverse=True))
_LANG = re.compile(r"(?<![\w+#])(" + _LANG_PATTERN + r")(?![\w+#])", re.I)
# Narrow declarations, not every mention of a language. Avoid quoted/code examples and ambiguous alternatives.
_DECLARED = re.compile(
    r"\b(?:i\s+(?:prefer|use|usually use|am using|want to use|would like to use|work with)|"
    r"let[’']?s\s+use|please\s+use)\s+(" + _LANG_PATTERN + r")(?![\w+#])", re.I
)
_USED = re.compile(r"\bi\s+used\s+(" + _LANG_PATTERN + r")(?![\w+#])", re.I)
_CONFIRM = re.compile(r"\b(?:go with that|use that|stick with that|continue with that|let[’']?s go with)\b", re.I)


def explicit_language(text: str) -> str | None:
    """Conservative explicit preference parser; not a learner-knowledge assessment."""
    if len(text) > 300 or any(x in text for x in ('```', '"', '\n')) or re.search(r"\b(?:not|don[’']?t|instead of|versus|compare|or)\b", text, re.I):
        return None
    clean = text.strip()
    match = _DECLARED.search(clean)
    if match is None and _CONFIRM.search(clean):
        match = _USED.search(clean)
    if match is None or any(x.group(1).casefold() != match.group(1).casefold() and x.group(1).casefold() != "go" for x in _LANG.finditer(clean)):
        return None
    # Do not infer a preference from a question or someone else's preference.
    if "?" in clean or re.search(r"\b(?:he|she|they|my friend|teacher said|example)\b", clean, re.I):
        return None
    return next(x for x in LANGUAGES if x.casefold() == match.group(1).casefold())


def profile_record(student) -> dict:
    return {name: getattr(student, name, None) for name in PROFILE_FIELDS}


@lru_cache(maxsize=1)
def catalogue() -> dict:
    root = Path(__file__).resolve().parents[3] / "datasets" / "v1_original"
    concepts = json.loads((root / "knowledge_components.json").read_text(encoding="utf-8"))
    mis = json.loads((root / "misconceptions.json").read_text(encoding="utf-8"))
    return {"concepts": {f"DSA:{c['id']}": c["name"] for c in concepts},
            "misconceptions": {f"DSA:{x['id']}": x["claim"] for x in mis}}


def snapshot_view(snapshot: LearnerSnapshot) -> dict:
    """All catalogue entries, including unassessed values; explicit current evidence references."""
    names = catalogue()["concepts"]
    return {
        "domain": snapshot.domain_id,
        "concepts": [
            {"concept_id": cid, "name": names.get(cid, cid), **asdict(snapshot.state(cid))}
            for cid in sorted(set(names) | set(snapshot.states)) if cid.startswith(snapshot.domain_id + ":")
        ],
        "misconceptions": [
            {**asdict(x), "claim": catalogue()["misconceptions"].get(x.misconception_id, x.misconception_id)}
            for x in snapshot.misconceptions
        ],
    }


_PROGRESS = re.compile(r"\b(?:(?:my|the)\s+learner\s+(?:state|profile)|my\s+(?:learning\s+)?progress|"
                       r"what\s+(?:do\s+you\s*know|you\s+know)\s+about\s+(?:me|my\b)|what\s+have\s+i\s+(?:learned|learnt)|"
                       r"what\s+(?:do\s+i\s+know|have\s+you\s+stored)|"
                       r"what\s+is\s+my\s+(?:level|knowledge)|my\s+knowledge\s+(?:level|state))\b", re.I)
_TEACH = re.compile(r"\b(?:how\s+(?:can|do|should)\s+i|where\s+(?:can|should|do)\s+i|from\s+where|"
                    r"(?:teach|explain|help)\s+me|(?:start|continue)\s+learning|"
                    r"give\s+me\s+(?:an?\s+)?(?:example|exercise))\b", re.I)


def progress_requested(text: str) -> bool:
    return bool(len(text) <= 500 and _PROGRESS.search(text))


def direct_progress_request(text: str) -> bool:
    return ((progress_requested(text) or text.strip().lower() in ("learner state", "learner profile"))
            and not _TEACH.search(text) and "```" not in text and "\n" not in text)


# Explicit aliases supplement *retrieval only* when the analyzer did not identify a useful target.
# Do not feed these to the evidence gate or modify the research graph.
_ALIASES = {
    "DSA:D01": r"\barrays?\b", "DSA:P02": r"\b(?:array\s+index(?:ing|es)?|zero[- ]based\s+index(?:ing)?|indices)\b",
    "DSA:D02": r"\b(?:array\s+traversal|travers(?:e|ing)\s+(?:an?\s+)?array)\b",
    "DSA:D07": r"\bstacks?\b", "DSA:D08": r"\bqueues?\b", "DSA:P04": r"\brecurs(?:ion|ive)\b",
    "DSA:D05": r"\blinked[- ]lists?\b", "DSA:D10": r"\bbinary\s+search\b(?!\s+tree)",
    "DSA:D09": r"\blinear\s+search\b", "DSA:D12": r"\binsertion\s+sort\b",
    "DSA:D04": r"\b(?:big[- ]o|time\s+complexity)\b", "DSA:D13": r"\bbinary\s+trees?\b",
    "DSA:D15": r"\b(?:binary\s+search\s+trees?|bst)\b",
}


def explicit_targets(text: str) -> tuple[str, ...]:
    return tuple(cid for cid, pattern in _ALIASES.items() if re.search(pattern, text, re.I))


# Related knowledge for implementation alternatives, not compulsory prerequisites.
_OPTIONAL_CONNECTIONS = {
    "DSA:D07": ("DSA:D01", "DSA:P02", "DSA:D05", "DSA:D06"),
    "DSA:D08": ("DSA:D01", "DSA:P02", "DSA:D05", "DSA:D06"),
    "DSA:D01": ("DSA:P02", "DSA:D02"),
}


def context_projection(snapshot: LearnerSnapshot, targets, profile: dict, recent, *, overview: bool = False) -> dict:
    view = snapshot_view(snapshot)
    known = [c for c in view["concepts"] if c["mastery"] != "UNKNOWN" or c["conflict"]]
    optional_ids = {cid for target in targets for cid in _OPTIONAL_CONNECTIONS.get(target, ())}
    def brief(c):
        return {k: c[k] for k in ("concept_id", "name", "mastery", "evidence_sufficiency", "conflict")}
    optional = [brief(c) for c in known if c["concept_id"] in optional_ids and c["concept_id"] not in targets]
    return {
        "profile": profile,
        "recent_topics": [{"concept_id": cid, "name": catalogue()["concepts"].get(cid, cid)}
                          for cid in recent[:6]],
        "known_concepts": [brief(c) for c in known],
        "unknown_count": len(view["concepts"]) - len(known),
        "optional_related_knowledge": optional,
        "progress_overview_requested": overview,
        "relevant_misconceptions": [
            {k:x[k] for k in ("concept_id", "misconception_id", "status", "claim")}
            for x in view["misconceptions"] if x["status"] in ("ACTIVE", "CANDIDATE")
            and (overview or x["concept_id"] in optional_ids or x["concept_id"] in targets)
        ],
        "note": "Knowledge estimates are tentative, not grades. Optional connections are for implementation or learning continuity, never mandatory prerequisites. Unknown is not weakness.",
    }


def render_progress(snapshot: LearnerSnapshot, profile: dict, recent: list) -> str:
    view = snapshot_view(snapshot)
    names = catalogue()["concepts"]
    known = [c for c in view["concepts"] if c["mastery"] != "UNKNOWN"]
    descriptions = {"DEVELOPING": "developing", "NEEDS_SUPPORT": "needs support", "CONFIDENT": "demonstrated with repeated evidence"}
    lines = ["Here is the learner state LearnTrack currently stores for you across your sessions.",
             "Programming language preference: " + (profile["programming_language_pref"] or "not set") + "."]
    if profile.get("language_pref"):
        lines.append("Explanation language: " + profile["language_pref"] + ".")
    if profile.get("explanation_depth_pref"):
        lines.append("Explanation depth: " + profile["explanation_depth_pref"] + ".")
    if known:
        lines.append("\nConcept knowledge:")
        lines += [f"• {c['name']}: {descriptions[c['mastery']]} ({c['evidence_sufficiency'].lower()} evidence"
                  + ("; recent evidence conflicts" if c["conflict"] else "") + ")." for c in known]
    else:
        lines.append("\nNo decisive concept evidence has been recorded yet.")
    lines.append(f"{len(view['concepts']) - len(known)} other concepts are still unassessed (UNKNOWN), not necessarily weak.")
    active = [x for x in view["misconceptions"] if x["status"] in ("CANDIDATE", "ACTIVE")]
    if active:
        lines.append("\nUnresolved misconception estimates:")
        lines += [f"• {x['claim']} — {x['status'].lower()}." for x in active]
    else:
        lines.append("\nNo classified candidate or active misconceptions are recorded.")
    if recent:
        lines.append("\nRecently discussed: " + ", ".join(names.get(cid, cid) for cid in recent[:6]) + ".")
    lines.append("\nThese are evidence-based estimates, not grades. Seen or discussed does not mean mastered. You can inspect the exact evidence in Learner state.")
    return "\n".join(lines)


def recent_topics(db, student_id, domain_id) -> list[str]:
    row = db.get(m.StudentDomain, (student_id, domain_id))
    return list(row.recent_concept_ids or []) if row else []


def remember_topics(db, student_id, domain_id, targets) -> list[str]:
    row = db.get(m.StudentDomain, (student_id, domain_id))
    old = list(row.recent_concept_ids or []) if row else []
    allowed = catalogue()["concepts"]
    new = list(dict.fromkeys([cid for cid in targets if cid in allowed] + old))[:12]
    if row is not None:
        row.recent_concept_ids = new
    return new


def prior_task(db, student_id, session_id, domain_id, targets, overview=False) -> dict | None:
    """One earlier, relevant posed task. Open does not mean unanswered; state remains authoritative."""
    if not targets and not overview:
        return None
    runs = db.scalars(select(m.TutorRun).join(m.Session, m.Session.id == m.TutorRun.session_id).where(
        m.TutorRun.student_id == student_id, m.TutorRun.session_id != session_id,
        m.Session.student_id == student_id, m.Session.domain_id == domain_id,
        m.TutorRun.purpose == "TUTOR", m.TutorRun.experiment_run_id.is_(None),
        m.TutorRun.error.is_(None)).order_by(m.TutorRun.created_at.desc()).limit(24))
    for run in runs:
        trace = (run.composed_messages or {}).get("trace", {})
        old_targets = trace.get("live_targets") or trace.get("targets", [])
        if not old_targets or not (set(targets).intersection(old_targets) or overview):
            continue
        task = db.scalar(select(m.LearningOpportunity).where(
            m.LearningOpportunity.student_id == student_id, m.LearningOpportunity.session_id == run.session_id,
            m.LearningOpportunity.opened_by_message_id == run.message_id, m.LearningOpportunity.kind == "TUTOR_TASK"))
        if task and task.task_text:
            return {"concept_ids": old_targets, "excerpt": (task.task_text if len(task.task_text) <= 600 else "[ending excerpt] " + task.task_text[-600:]),
                    "source_session_id": str(run.session_id), "source_message_id": str(run.message_id),
                    "note": "Earlier posed task; completion not inferred. Use only if relevant."}
    return None


def related_excerpts(db, student_id, snapshot, projection):
    """At most four verified, current excerpts from optional related concepts."""
    concepts = {x["concept_id"] for x in projection["optional_related_knowledge"]}
    ids = [uuid.UUID(eid) for cid in concepts for eid in snapshot.state(cid).evidence_ids]
    if not ids:
        return []
    rows = db.scalars(select(m.LearningEvidence).where(
        m.LearningEvidence.student_id == student_id, m.LearningEvidence.domain_id == snapshot.domain_id,
        m.LearningEvidence.id.in_(ids), m.LearningEvidence.accepted.is_(True),
        m.LearningEvidence.eligible.is_(True), m.LearningEvidence.is_decisive.is_(True),
        m.LearningEvidence.finalized.is_(True), m.LearningEvidence.superseded_by.is_(None))
        .order_by(m.LearningEvidence.seq.desc()).limit(4))
    return [{"concept_id": r.concept_id, "type": r.evidence_type, "excerpt": (r.source_quote or "")[:300]} for r in rows]


def preference_suggestion(db, student_id):
    """Recover a possible RC2 explicit declaration only with the student's confirmation."""
    messages = db.scalars(select(m.Message.content).join(m.Session, m.Session.id == m.Message.session_id)
        .where(m.Session.student_id == student_id, m.Message.role == "student", func.length(m.Message.content) <= 300)
        .order_by(m.Message.created_at.desc(), m.Message.seq.desc()).limit(100))
    for text in messages:
        value = explicit_language(text)
        if value:
            return value
    return None
