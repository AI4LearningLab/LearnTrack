"""Signed freeze manifest (Stage 5; DECISION_LOG D-057..D-059).

The manifest pins, before any held-out run:
- hashes of every dataset file (v1 pack, errata, extension), every prompt file and the analysis plan;
- component versions (policy, reasoner, strategy, composer);
- the clean git commit of the code;
- the exact experiment config of each permitted held-out run (split, conditions, repetitions,
  models and decoding), hashed without the manifest field itself.
The researcher signs its canonical JSON with an Ed25519 private key that never enters the repo; the
public key is committed under datasets/freeze/trusted_keys/. The runner's held-out verifier accepts a
run only if: the signature verifies with a trusted key, every pinned file still matches, the code
commit matches a clean HEAD, the run config equals the pinned config for that split, and no run for
that (manifest, split) exists yet (held-out runs happen once).
"""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.services.prerequisite_reasoner import REASONER_VERSION
from app.services.strategy_selector import STRATEGY_POLICY_VERSION
from app.services.tutor_context import COMPOSER_VERSION

from .config import HELDOUT_SPLITS, REPO, ExperimentConfig, canonical, config_payload

MANIFEST_VERSION = "1.0"
FREEZE_DIR = REPO / "datasets" / "freeze"
PINNED_GLOBS = ["datasets/v1_original/*.json", "datasets/v1_original/*.py", "datasets/v1_original/*.md",
                "datasets/v1_original/*.csv", "datasets/v1_original/*.cypher", "datasets/errata/*.json",
                "datasets/v1_1_extension/*.json", "datasets/v1_1_extension/authoring/*",
                "prompts/*.md", "prompts/strategies/*.md", "docs/ANALYSIS_PLAN.md"]

GitState = Callable[[], tuple[str | None, bool]]


class ManifestError(ValueError):
    pass


# Files written after the pinned commit by the freeze procedure itself (signed manifests, trusted public keys,
# the unsigned manifest, sha-stamped held-out configs). They are not code or data, so committing or adding them
# does not move the code away from the pinned commit (D-076).
FREEZE_ARTEFACT_PREFIX = "datasets/freeze/"


def default_git_state(root: Path = REPO) -> tuple[str | None, bool]:
    """(HEAD commit, dirty). Changes under datasets/freeze/ do not count as dirty (D-076)."""
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              encoding="utf-8", timeout=5)
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", ".",
                                f":(exclude){FREEZE_ARTEFACT_PREFIX.rstrip('/')}"],
                               capture_output=True, text=True, encoding="utf-8", timeout=5)
        if head.returncode != 0 or dirty.returncode != 0:
            return None, True
        return (head.stdout.strip() or None), bool(dirty.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return None, True


def default_changed_since(commit: str, root: Path = REPO) -> list[str] | None:
    """Repo paths that differ between `commit` and HEAD, or None if git cannot tell."""
    try:
        out = subprocess.run(["git", "-C", str(root), "diff", "--name-only", f"{commit}", "HEAD", "--"],
                             capture_output=True, text=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


ChangedSince = Callable[[str], list[str] | None]


def manifest_key(path: Path, root: Path) -> str:
    """Repo-relative POSIX path, so a manifest built on Windows matches one built on Linux (D-074)."""
    return path.relative_to(root).as_posix()


def _normalise_keys(files: dict[str, str]) -> dict[str, str]:
    return {k.replace("\\", "/"): v for k, v in files.items()}


def pinned_files(root: Path = REPO) -> dict[str, str]:
    out = {}
    for g in PINNED_GLOBS:
        for p in sorted(root.glob(g)):
            if p.is_file() and "__pycache__" not in p.parts:
                out[manifest_key(p, root)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return dict(sorted(out.items()))


def run_config_hash(cfg: ExperimentConfig) -> str:
    d = config_payload(cfg)
    d.pop("heldout_manifest_sha256", None)
    d.pop("name", None)
    return hashlib.sha256(canonical(d).encode()).hexdigest()


def build_manifest(heldout_runs: list[ExperimentConfig], *, note: str, root: Path = REPO,
                   git_state: GitState = default_git_state, allow_draft: bool = False) -> dict:
    commit, dirty = git_state()
    if not allow_draft:
        if dirty or commit is None:
            raise ManifestError("commit all work first: the manifest must pin a clean git commit")
        if not heldout_runs:
            raise ManifestError("a signable manifest needs at least one held-out run config")
    for c in heldout_runs:
        if c.split not in HELDOUT_SPLITS:
            raise ManifestError(f"{c.split} is not a held-out split")
    splits = [c.split for c in heldout_runs]
    if len(splits) != len(set(splits)):
        raise ManifestError("one config per held-out split")
    return {
        "manifest_version": MANIFEST_VERSION,
        "status": "DRAFT_UNSIGNABLE" if allow_draft and (dirty or not heldout_runs) else "READY_TO_SIGN",
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "note": note,
        "git_commit": commit, "git_dirty": dirty,
        "files": pinned_files(root),
        "versions": {"reasoner": REASONER_VERSION, "strategy": STRATEGY_POLICY_VERSION, "composer": COMPOSER_VERSION},
        "heldout_runs": {c.split: {"config": {k: v for k, v in config_payload(c).items() if k not in {"heldout_manifest_sha256", "name"}},
                                   "config_sha256": run_config_hash(c)} for c in heldout_runs},
        "data_status": "All scenarios are synthetic draft data; none is real student data.",
    }


def manifest_sha(manifest: dict) -> str:
    return hashlib.sha256(canonical(manifest).encode()).hexdigest()


def generate_keypair() -> tuple[bytes, bytes]:
    key = Ed25519PrivateKey.generate()
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return priv, pub


def key_fingerprint(pub_pem: bytes) -> str:
    return hashlib.sha256(pub_pem.strip()).hexdigest()[:16]


def sign(manifest: dict, private_pem: bytes, signer: str) -> dict:
    if manifest.get("status") != "READY_TO_SIGN":
        raise ManifestError("refusing to sign a draft manifest")
    key = serialization.load_pem_private_key(private_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ManifestError("an Ed25519 key is required")
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    sig = key.sign(canonical(manifest).encode())
    return {"manifest": manifest, "manifest_sha256": manifest_sha(manifest), "signer": signer,
            "public_key_fingerprint": key_fingerprint(pub), "signature": base64.b64encode(sig).decode()}


def trusted_keys(directory: Path) -> dict[str, Ed25519PublicKey]:
    out = {}
    for p in sorted(directory.glob("*.pem")):
        pem = p.read_bytes()
        k = serialization.load_pem_public_key(pem)
        if isinstance(k, Ed25519PublicKey):
            out[key_fingerprint(pem)] = k
    return out


def verify_signed(doc: dict, *, keys_dir: Path, root: Path = REPO, git_state: GitState = default_git_state,
                  changed_since: ChangedSince = default_changed_since) -> dict:
    manifest = doc["manifest"]
    if manifest_sha(manifest) != doc.get("manifest_sha256"):
        raise ManifestError("manifest hash mismatch")
    key = trusted_keys(keys_dir).get(doc.get("public_key_fingerprint", ""))
    if key is None:
        raise ManifestError("signature key is not trusted")
    try:
        key.verify(base64.b64decode(doc["signature"]), canonical(manifest).encode())
    except InvalidSignature as exc:
        raise ManifestError("invalid signature") from exc
    current = pinned_files(root)
    signed = _normalise_keys(manifest["files"])
    changed = sorted(k for k in set(current) | set(signed) if current.get(k) != signed.get(k))
    if changed:
        raise ManifestError(f"pinned files changed since signing: {', '.join(changed[:5])}")
    commit, dirty = git_state()
    if commit is None or dirty:
        raise ManifestError("code is not at the pinned clean git commit (uncommitted changes or no git checkout)")
    if commit != manifest["git_commit"]:
        # Commits after the pinned one may only add freeze artefacts (signed manifest, public key, stamped configs).
        moved = changed_since(manifest["git_commit"])
        if moved is None:
            raise ManifestError("code is not at the pinned clean git commit (pinned commit not found)")
        code = [p for p in moved if not p.startswith(FREEZE_ARTEFACT_PREFIX)]
        if code:
            raise ManifestError(f"code is not at the pinned clean git commit; changed since: {', '.join(code[:5])}")
    return manifest


def make_heldout_verifier(*, manifests_dir: Path = FREEZE_DIR / "manifests", keys_dir: Path = FREEZE_DIR / "trusted_keys",
                          root: Path = REPO, git_state: GitState = default_git_state,
                          changed_since: ChangedSince = default_changed_since):
    """Verifier used by experiments.config.freeze for evaluation / challenge / long_history."""

    def verify(cfg: ExperimentConfig, db: Session) -> bool:
        path = manifests_dir / f"{cfg.heldout_manifest_sha256}.signed.json"
        if not path.exists():
            raise ManifestError(f"no signed manifest {cfg.heldout_manifest_sha256}")
        manifest = verify_signed(json.loads(path.read_text(encoding="utf-8")), keys_dir=keys_dir, root=root,
                                 git_state=git_state, changed_since=changed_since)
        pinned = manifest["heldout_runs"].get(cfg.split)
        if pinned is None:
            raise ManifestError(f"split {cfg.split} is not authorised by this manifest")
        if pinned["config_sha256"] != run_config_hash(cfg):
            raise ManifestError("run config differs from the config pinned in the manifest")
        for run in db.scalars(select(m.ExperimentRun)):
            c = run.frozen_config.get("config", {})
            if c.get("heldout_manifest_sha256") == cfg.heldout_manifest_sha256 and c.get("split") == cfg.split:
                raise ManifestError(f"held-out split {cfg.split} already has a run under this manifest (runs once; resume it)")
        return True

    return verify
