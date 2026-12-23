"""Read-only research trace export. Never calls a provider or mutates a learner."""
from sqlalchemy import select
from app import models as m


def collect_replay(db, replay, row_dict):
    trace = replay.trace or {}
    learner = db.get(m.Student, replay.student_id) if replay.student_id else None
    if learner is not None and (not learner.is_experimental or learner.user_id is not None):
        raise ValueError('Replay is not isolated from a real student')
    runs = list(db.scalars(select(m.TutorRun).where(m.TutorRun.student_id == replay.student_id,
                    m.TutorRun.experiment_run_id == replay.run_id, m.TutorRun.purpose == 'ANALYZER')
                    .order_by(m.TutorRun.created_at))) if learner else []
    evidence = list(db.scalars(select(m.LearningEvidence).where(m.LearningEvidence.student_id == replay.student_id)
                    .order_by(m.LearningEvidence.seq))) if learner else []
    # Trace IDs are explicit: chronological ordering alone must not invent a turn mapping.
    recorded_ids = trace.get('analyzer_run_ids', [])
    by_run = {str(r.id):r for r in runs}
    by_evidence = {}
    for e in evidence:
        by_evidence.setdefault(str(e.analyzer_run_id), []).append(row_dict(e))
    states = trace.get('turn_states', [])
    turns = []
    for i, t in enumerate(states):
        rid = recorded_ids[i] if i < len(recorded_ids) else None
        r = by_run.get(rid)
        turns.append({'turn':t['turn'], 'analyzer':row_dict(r) if r else None,
                      'gate_decisions':by_evidence.get(rid, []), 'state_after':t['state']})
    fq = replay.final_query or {}
    final_run = by_run.get(fq.get('analyzer_run_id'))
    return {'replay_id':replay.id, 'status':replay.status, 'error':replay.error, 'trace':trace,
            'historical_turns':turns, 'final_query':fq, 'final_query_analyzer':row_dict(final_run) if final_run else None,
            'pre_query_state':states[-1]['state'] if states else None,
            'unmapped_analyzer_runs':[row_dict(r) for r in runs if str(r.id) not in recorded_ids and r is not final_run],
            'warning':'Historical observations may be superseded later. State snapshots are as recorded at each turn.'}
