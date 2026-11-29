"""Deterministically builds the extension JSON files from the authoring sources (no randomness, no LLM calls)."""
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build(items, split, provenance, extra_keys):
    scenarios, intents = [], []
    for sc in items:
        sid, history, intent = sc["id"], [], {}
        u = 0
        for si, session in enumerate(sc["sessions"], start=1):
            t = 0
            for turn in session:
                role, text = turn[0], turn[1]
                if role == "t":
                    t += 1
                    history.append({"id": f"{sid}-T{len(history) + 1}", "session": f"{sid}-S{si}", "role": "assistant",
                                    "content": text})
                else:
                    u += 1
                    tid = f"{sid}-U{u}"
                    history.append({"id": tid, "session": f"{sid}-S{si}", "role": "student", "content": text,
                                    "opportunity_id": tid})
                    if len(turn) > 2:
                        c, ty, mis = turn[2]
                        intent[tid] = {"concept": None if c == "-" else c, "type": ty, "misconception": mis}
        final_session = f"{sid}-S{len(sc['sessions']) + 1}"
        doc = {"id": sid, "split": split, "category": sc["category"], "target_concept": sc["target"],
               "history": history,
               "final": {"id": f"{sid}-F", "session": final_session, "role": "student", "content": sc["final"],
                         "opportunity_id": f"{sid}-F"},
               "assessment_mode": sc["mode"], "provenance": provenance, "review_status": "PENDING",
               "protocol_version": "1.0.1"}
        for k in extra_keys:
            doc[k] = sc[k]
        scenarios.append(doc)
        intents.append({"scenario_id": sid, "turns": intent})
    return scenarios, intents


lh = load("long_history_source")
dv = load("dev_variant_source")
for name, items, split, prov, extra in [
        ("long_history", lh.SCENARIOS, "long_history", lh.PROVENANCE, []),
        ("dev_variant", [dict(v, derived_from=v["derived_from"], variant_kind=v["kind"]) for v in dv.VARIANTS],
         "dev_variant", dv.PROVENANCE, ["derived_from", "variant_kind"])]:
    scen, intent = build(items, split, prov, extra)
    note = ("SYNTHETIC DRAFT DATA authored by an LLM (Claude Opus 5.5); not real student data; review_status PENDING.")
    (OUT / f"{name}_scenarios.json").write_text(json.dumps({"note": note, "scenarios": scen}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (HERE / f"{name}_intent.json").write_text(json.dumps({
        "note": "AUTHOR INTENT, not annotations or reference labels. Never enters prompts. Do not show to independent annotators.",
        "intent": intent}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(name, len(scen), [len(s["history"]) for s in scen])
