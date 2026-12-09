"""Stage 5: synthetic extension pack, contamination check, signed freeze manifest and held-out verifier."""
from __future__ import annotations

import ast
import asyncio
import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.datasets.extension import (EXT_DATASET_NAME, EXT_DATASET_VERSION, import_extension, load_extension,
                                    validate_extension)
from app.datasets.importer import import_pack
from app.experiments import config as cfg_mod
from app.experiments import freeze_manifest as fm
from app.experiments.config import ExperimentConfig, HeldoutLocked, ModelSpec
from app.experiments.runner import ExperimentService
from app.graph.memory import InMemoryGraphRepository
from tests.conftest import REPO
from tests.support.routing_mock import RoutingMock

EXT = REPO / "datasets" / "v1_1_extension"
SPEC = ModelSpec(provider="mock", model="mock-model", max_output_tokens=300)


@pytest.fixture(scope="module")
def ext():
    return load_extension(EXT)


def ext_copy(tmp_path, mutate):
    dst = tmp_path / "ext"
    shutil.copytree(EXT, dst)
    p = dst / "long_history_scenarios.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    mutate(doc)
    p.write_text(json.dumps(doc), encoding="utf-8")
    return load_extension(dst)


# ------------------------------------------------------------------ extension pack
def test_extension_meets_protocol(ext, loaded):
    rep = validate_extension(ext, loaded)
    assert rep.ok, rep.errors
    assert rep.stats["long_history"] >= 12 and all(15 <= n <= 40 for n in rep.stats["long_history_messages"])
    assert rep.stats["dev_variant"] == 16
    for items in ext.scenarios.values():
        for s in items:
            assert s.review_status == "PENDING" and "synthetic" in s.provenance and "LLM" in s.provenance
    assert {s.derived_from for s in ext.scenarios["dev_variant"]} <= {s.id for s in loaded.scenarios["development"]}


def test_protocol_coverage_targets(ext):
    cats = {s.category for s in ext.scenarios["long_history"]}
    for needed in ("persistent_with_distractors", "improvement_with_stale_errors", "resolution_then_reactivation",
                   "two_hop_prerequisite", "unknown_prerequisite", "assisted_correct_answers", "alternating_mixed_evidence",
                   "irrelevant_active_state", "window_sensitive", "interleaved_concepts",
                   "assessment_with_weak_prerequisite", "no_decisive_evidence"):
        assert needed in cats
    targets = {s.target_concept for s in ext.scenarios["long_history"]}
    assert {"P01", "D05"} <= targets   # never-targeted P01; P03 reached as a prerequisite of D05
    assert any(s.assessment_mode == "verified_assessment" for s in ext.scenarios["long_history"])


def test_contamination_check_rejects_copied_heldout_text(tmp_path, loaded):
    e01 = next(s for s in loaded.scenarios["evaluation"] if s.id == "E01")

    def copy_in(doc):
        doc["scenarios"][0]["history"][1]["content"] = "Honestly " + e01.history[1].content
    rep = validate_extension(ext_copy(tmp_path, copy_in), loaded)
    assert any("8-gram" in e for e in rep.errors)


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["scenarios"][0].update(history=d["scenarios"][0]["history"][:8]), "protocol requires 15-40"),
    (lambda d: d["scenarios"][0].update(review_status="APPROVED"), "PENDING"),
    (lambda d: d["scenarios"][0].update(provenance="real class logs"), "provenance"),
    (lambda d: d["scenarios"][0]["history"].insert(1, dict(d["scenarios"][0]["history"][0], id="X1")), "alternate"),
    (lambda d: d["scenarios"][0].update(target_concept="Z99"), "unknown target"),
    (lambda d: d["scenarios"].__delitem__(slice(3, None)), "need at least 12"),
])
def test_protocol_violations_are_rejected(tmp_path, loaded, mutate, expect):
    rep = validate_extension(ext_copy(tmp_path, mutate), loaded)
    assert any(expect in e for e in rep.errors), rep.errors


def test_author_intent_files_are_never_read_by_the_application():
    app_dir = REPO / "backend" / "app"
    for py in app_dir.rglob("*.py"):
        src = py.read_text(encoding="utf-8")
        assert "_intent.json" not in src and "authoring" not in [
            n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str)], py


@pytest.mark.postgres
def test_import_extension_idempotent_and_separate(migrated_db, loaded, ext):
    engine, _ = migrated_db
    with Session(engine) as db:
        import_pack(db, loaded)
        a = import_extension(db, ext, loaded)
        b = import_extension(db, ext, loaded)
        assert a.id == b.id and a.name == EXT_DATASET_NAME and a.is_synthetic
        splits = dict(db.execute(select(m.Scenario.split, func.count()).where(m.Scenario.dataset_version_id == a.id)
                                 .group_by(m.Scenario.split)).all())
        assert splits == {"long_history": 14, "dev_variant": 16}


# ------------------------------------------------------------------ manifest build / sign / verify
def fake_git(commit="abc123", dirty=False):
    return lambda: (commit, dirty)


def pinned_root(tmp_path) -> Path:
    root = tmp_path / "repo"
    for rel in fm.pinned_files(REPO):
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
    return root


def lh_cfg(**kw):
    base = dict(name="lh", dataset_name=EXT_DATASET_NAME, dataset_version=EXT_DATASET_VERSION, split="long_history",
                scenario_ids=["LH01"], conditions=["B1", "B3"], repetitions=1, analyzer=SPEC, tutor=SPEC)
    base.update(kw)
    return ExperimentConfig(**base)


def test_split_must_match_its_dataset():
    """The first signed manifest pinned long_history against learntrack-v1, which has no such split (D-077)."""
    with pytest.raises(ValueError, match="learntrack-ext"):
        lh_cfg(dataset_name="learntrack-v1", dataset_version="1.0")
    with pytest.raises(ValueError, match="learntrack-v1"):
        lh_cfg(split="evaluation")
    assert cfg_mod.EXTENSION_DATASET == EXT_DATASET_NAME
    for path in sorted((REPO / "experiments" / "configs").glob("*.json")):
        ExperimentConfig.model_validate_json(path.read_text(encoding="utf-8"))

def test_build_refuses_dirty_tree_and_empty_runs():
    with pytest.raises(fm.ManifestError, match="clean git commit"):
        fm.build_manifest([lh_cfg()], note="x", git_state=fake_git(dirty=True))
    with pytest.raises(fm.ManifestError, match="at least one"):
        fm.build_manifest([], note="x", git_state=fake_git())
    with pytest.raises(fm.ManifestError, match="not a held-out split"):
        fm.build_manifest([lh_cfg(split="dev_variant")], note="x", git_state=fake_git())
    draft = fm.build_manifest([], note="draft", git_state=fake_git(dirty=True), allow_draft=True)
    assert draft["status"] == "DRAFT_UNSIGNABLE"
    priv, _ = fm.generate_keypair()
    with pytest.raises(fm.ManifestError, match="draft"):
        fm.sign(draft, priv, "x")


def test_manifest_pins_datasets_prompts_and_analysis_plan():
    man = fm.build_manifest([lh_cfg()], note="t", git_state=fake_git())
    files = man["files"]
    for must in ("datasets/v1_original/evaluation_scenarios.json", "datasets/errata/v1.0.1.json",
                 "datasets/v1_1_extension/long_history_scenarios.json", "prompts/common_tutor.md",
                 "prompts/strategies/fade_support.md", "prompts/direct_state_update_rules.md", "docs/ANALYSIS_PLAN.md"):
        assert must in files
    assert man["heldout_runs"]["long_history"]["config_sha256"] == fm.run_config_hash(lh_cfg())
    assert fm.run_config_hash(lh_cfg(name="other name")) == fm.run_config_hash(lh_cfg())
    assert fm.run_config_hash(lh_cfg(repetitions=2)) != fm.run_config_hash(lh_cfg())


def test_manifest_keys_are_posix_on_every_os():
    files = fm.pinned_files(REPO)
    assert files and all("\\" not in k and not k.startswith("/") for k in files)
    assert fm.manifest_key(REPO / "datasets" / "errata" / "v1.0.1.json", REPO) == "datasets/errata/v1.0.1.json"


def test_verify_accepts_a_manifest_signed_with_windows_backslash_keys(tmp_path):
    """A manifest written before D-074 on Windows used backslash keys; verification normalises them."""
    root = pinned_root(tmp_path)
    keys = tmp_path / "keys"
    keys.mkdir()
    priv, pub = fm.generate_keypair()
    (keys / "researcher.pem").write_bytes(pub)
    man = fm.build_manifest([lh_cfg()], note="win", root=root, git_state=fake_git())
    man["files"] = {k.replace("/", "\\"): v for k, v in man["files"].items()}
    doc = fm.sign(man, priv, "test researcher")
    assert fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git())["note"] == "win"
    (root / "docs" / "ANALYSIS_PLAN.md").write_text("changed", encoding="utf-8")
    with pytest.raises(fm.ManifestError, match="docs/ANALYSIS_PLAN.md"):
        fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git())


def signed_setup(tmp_path, configs):
    root = pinned_root(tmp_path)
    keys, mans = tmp_path / "keys", tmp_path / "manifests"
    keys.mkdir()
    mans.mkdir()
    priv, pub = fm.generate_keypair()
    (keys / "researcher.pem").write_bytes(pub)
    man = fm.build_manifest(configs, note="test", root=root, git_state=fake_git())
    doc = fm.sign(man, priv, "test researcher")
    (mans / f"{doc['manifest_sha256']}.signed.json").write_text(json.dumps(doc), encoding="utf-8")
    return root, keys, mans, doc


def test_sign_verify_roundtrip_and_tamper_detection(tmp_path):
    root, keys, mans, doc = signed_setup(tmp_path, [lh_cfg()])
    assert fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git())["note"] == "test"
    with pytest.raises(fm.ManifestError, match="clean git"):
        fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git(commit="other"),
                         changed_since=lambda c: ["backend/app/cli.py"])
    later = fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git(commit="later"),
                             changed_since=lambda c: ["datasets/freeze/manifests/x.signed.json",
                                                      "datasets/freeze/trusted_keys/r.pem"])
    assert later["note"] == "test"
    with pytest.raises(fm.ManifestError, match="pinned commit not found"):
        fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git(commit="later"), changed_since=lambda c: None)
    bad = json.loads(json.dumps(doc))
    bad["manifest"]["heldout_runs"]["long_history"]["config"]["repetitions"] = 9
    with pytest.raises(fm.ManifestError, match="hash mismatch"):
        fm.verify_signed(bad, keys_dir=keys, root=root, git_state=fake_git())
    bad["manifest_sha256"] = fm.manifest_sha(bad["manifest"])
    with pytest.raises(fm.ManifestError, match="invalid signature"):
        fm.verify_signed(bad, keys_dir=keys, root=root, git_state=fake_git())
    other = tmp_path / "otherkeys"
    other.mkdir()
    (other / "x.pem").write_bytes(fm.generate_keypair()[1])
    with pytest.raises(fm.ManifestError, match="not trusted"):
        fm.verify_signed(doc, keys_dir=other, root=root, git_state=fake_git())
    (root / "prompts" / "common_tutor.md").write_text("changed", encoding="utf-8")
    with pytest.raises(fm.ManifestError, match="pinned files changed"):
        fm.verify_signed(doc, keys_dir=keys, root=root, git_state=fake_git())



@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_real_git_freeze_artefacts_after_the_pinned_commit_keep_it_valid(tmp_path):
    """The signed manifest and public key are committed after the pinned commit (FREEZE_PROCEDURE, D-076)."""
    import subprocess

    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t.invalid", *a],
                       check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "pinned")
    pinned, dirty = fm.default_git_state(tmp_path)
    assert pinned and not dirty
    (tmp_path / "datasets" / "freeze" / "manifests").mkdir(parents=True)
    (tmp_path / "datasets" / "freeze" / "manifests" / "a.signed.json").write_text("{}", encoding="utf-8")
    assert fm.default_git_state(tmp_path) == (pinned, False)  # untracked freeze artefact is not "dirty"
    git("add", "-A")
    git("commit", "-q", "-m", "signed manifest")
    head, dirty = fm.default_git_state(tmp_path)
    assert head != pinned and not dirty
    assert fm.default_changed_since(pinned, tmp_path) == ["datasets/freeze/manifests/a.signed.json"]
    (tmp_path / "code.py").write_text("x = 2\n", encoding="utf-8")
    assert fm.default_git_state(tmp_path)[1] is True
    assert fm.default_changed_since("0" * 40, tmp_path) is None
    assert fm.default_git_state(tmp_path / "nope") == (None, True)


# ------------------------------------------------------------------ held-out verifier in the runner
@pytest.fixture
def ext_env(migrated_db, loaded, ext):
    engine, _ = migrated_db
    with Session(engine) as db:
        import_pack(db, loaded)
        import_extension(db, ext, loaded)
    g = InMemoryGraphRepository()
    g.import_domain(loaded.domain_pack, loaded.domain_checksum)
    yield engine, g
    cfg_mod.register_heldout_verifier(None)


@pytest.mark.postgres
def test_long_history_locked_without_manifest(ext_env):
    engine, g = ext_env
    svc = ExperimentService(sessionmaker(engine), g, lambda n: RoutingMock())
    with pytest.raises(HeldoutLocked, match="signed freeze manifest"):
        svc.plan(lh_cfg())
    with pytest.raises(HeldoutLocked, match="no signed manifest"):
        svc.plan(lh_cfg(heldout_manifest_sha256="0" * 64))


@pytest.mark.postgres
def test_signed_manifest_authorises_exactly_one_matching_run(ext_env, tmp_path):
    engine, g = ext_env
    root, keys, mans, doc = signed_setup(tmp_path, [lh_cfg()])
    cfg_mod.register_heldout_verifier(fm.make_heldout_verifier(manifests_dir=mans, keys_dir=keys, root=root,
                                                               git_state=fake_git()))
    sha = doc["manifest_sha256"]
    svc = ExperimentService(sessionmaker(engine), g, lambda n: RoutingMock())
    with pytest.raises(HeldoutLocked, match="differs from the config pinned"):
        svc.plan(lh_cfg(heldout_manifest_sha256=sha, repetitions=3))
    with pytest.raises(HeldoutLocked, match="not authorised"):
        svc.plan(lh_cfg(heldout_manifest_sha256=sha, split="evaluation", dataset_name="learntrack-v1",
                        dataset_version="1.0", scenario_ids=["E01"]))
    run_id = svc.plan(lh_cfg(heldout_manifest_sha256=sha))
    assert asyncio.run(svc.execute(run_id))["status"] == "COMPLETED"
    with pytest.raises(HeldoutLocked, match="already has a run"):
        svc.plan(lh_cfg(heldout_manifest_sha256=sha))


@pytest.mark.postgres
def test_dev_variant_split_runs_without_manifest(ext_env):
    engine, g = ext_env
    svc = ExperimentService(sessionmaker(engine), g, lambda n: RoutingMock())
    run_id = svc.plan(ExperimentConfig(name="dv", dataset_name=EXT_DATASET_NAME, dataset_version=EXT_DATASET_VERSION,
                                       split="dev_variant", scenario_ids=["DV01a"], conditions=["A2", "B1"],
                                       repetitions=1, analyzer=SPEC, tutor=SPEC))
    assert asyncio.run(svc.execute(run_id))["status"] == "COMPLETED"


def test_window_sensitive_design_check_from_author_intent():
    """Design check of the AUTHORING (not an evaluation): LH09's intended decisive D14 sequence gives three
    different states under v1-w1, v1 and v1-w3, as protocol target 9 requires."""
    from app.services.mastery_policy import replay

    intent = json.loads((EXT / "authoring" / "long_history_intent.json").read_text(encoding="utf-8"))["intent"]
    turns = next(x for x in intent if x["scenario_id"] == "LH09")["turns"]
    events = [{"evidence_type": v["type"], "eligible": True, "opportunity_id": k, "evidence_id": k,
               "misconception_events": []} for k, v in turns.items() if v["concept"] == "D14"]
    states = {w: replay(events, w).derive() for w in ("v1-w1", "v1", "v1-w3")}
    assert len(set(states.values())) == 3, states
