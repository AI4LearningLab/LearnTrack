"""Operational CLI.

  python -m app.cli validate   [--pack DIR]
  python -m app.cli import-db  [--pack DIR] [--errata FILE]
  python -m app.cli seed-graph [--pack DIR]
  python -m app.cli verify-graph
  python -m app.cli experiment plan    --config FILE.json      (freeze + cost estimate; no LLM calls)
  python -m app.cli experiment confirm --run ID --estimate-sha SHA --note TEXT
  python -m app.cli experiment run     --run ID [--max-items N] (refuses paid runs without confirmation)
  python -m app.cli experiment status  --run ID
  python -m app.cli import-ext   [--ext DIR]                    (synthetic long-history + dev-variant splits)
  python -m app.cli freeze build  --config A.json [--config B.json ...] --note TEXT [--draft] --out FILE
  python -m app.cli freeze keygen --private OUT.pem --public datasets/freeze/trusted_keys/NAME.pem
  python -m app.cli freeze sign   --manifest FILE --key PRIVATE.pem --signer NAME
  python -m app.cli freeze verify --signed FILE
  python -m app.cli annotate packets   --scenarios D01,D02 --reviewers R1,R2 --seed N --out DIR
  python -m app.cli annotate import    --sheet FILE --source HUMAN_INDEPENDENT|HUMAN_ADJUDICATED
  python -m app.cli annotate agreement --scenarios ... [--reviewers R1,R2]   (before adjudication)
  python -m app.cli annotate adjudication-sheet --scenarios ... --reviewers R1,R2 --out FILE
  python -m app.cli pilot estimate --scenarios ... --provider P --model M --analyzer-provider Q
  python -m app.cli pilot run      ... [--confirm-sha SHA]   (LLM-assisted pilot labels; paid runs need the hash)
  python -m app.cli ratings export   --run ID --raters R1,R2 --seed N --out DIR --key-dir DIR
  python -m app.cli ratings import   --sheet FILE --key KEY.json
  python -m app.cli ratings blinding --key KEY.json
  python -m app.cli analysis window  --run ID --reference HUMAN_ADJUDICATED|LLM_ASSISTED_PILOT [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.datasets.loader import load_pack
from app.datasets.validator import validate_pack

DEFAULT_PACK = Path(__file__).resolve().parents[2] / "datasets" / "v1_original"
DEFAULT_EXT = Path(__file__).resolve().parents[2] / "datasets" / "v1_1_extension"
DEFAULT_ERRATA = Path(__file__).resolve().parents[2] / "datasets" / "errata" / "v1.0.1.json"


def _neo4j():
    from app.graph.neo4j_repo import Neo4jGraphRepository

    s = get_settings()
    return Neo4jGraphRepository.connect(s.neo4j_uri, s.neo4j_username, s.neo4j_password.get_secret_value())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="learntrack")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "import-db", "seed-graph"):
        sp = sub.add_parser(name)
        sp.add_argument("--pack", default=str(DEFAULT_PACK))
        if name == "import-db":
            sp.add_argument("--errata", default=str(DEFAULT_ERRATA))
    sub.add_parser("verify-graph")
    ie = sub.add_parser("import-ext")
    ie.add_argument("--pack", default=str(DEFAULT_PACK))
    ie.add_argument("--ext", default=str(DEFAULT_EXT))
    fz = sub.add_parser("freeze")
    fz.add_argument("action", choices=["build", "keygen", "sign", "verify"])
    fz.add_argument("--config", action="append", default=[])
    fz.add_argument("--note", default="")
    fz.add_argument("--draft", action="store_true")
    fz.add_argument("--out")
    fz.add_argument("--private")
    fz.add_argument("--public")
    fz.add_argument("--manifest")
    fz.add_argument("--key")
    fz.add_argument("--signer")
    fz.add_argument("--signed")
    ex = sub.add_parser("experiment")
    ex.add_argument("action", choices=["plan", "confirm", "run", "status"])
    ex.add_argument("--config")
    ex.add_argument("--run")
    ex.add_argument("--estimate-sha")
    ex.add_argument("--note", default="")
    ex.add_argument("--max-items", type=int)
    for name, actions in (("annotate", ["packets", "import", "agreement", "adjudication-sheet"]),
                          ("pilot", ["estimate", "run"]), ("ratings", ["export", "import", "blinding"]),
                          ("analysis", ["window"])):
        sp = sub.add_parser(name)
        sp.add_argument("action", choices=actions)
        for opt in ("--scenarios", "--reviewers", "--raters", "--out", "--key-dir", "--sheet", "--source", "--key",
                    "--run", "--reference", "--provider", "--model", "--analyzer-provider", "--confirm-sha"):
            sp.add_argument(opt)
        sp.add_argument("--seed", type=int, default=20261209)
        sp.add_argument("--max-output-tokens", type=int, default=2000)
    args = p.parse_args(argv)

    if args.cmd in ("annotate", "pilot", "ratings", "analysis"):
        return _stage7(args)
    if args.cmd == "experiment":
        return _experiment(args)
    if args.cmd == "freeze":
        return _freeze(args)
    if args.cmd == "import-ext":
        from app.core.db import make_engine, make_session_factory
        from app.datasets.extension import import_extension, load_extension, validate_extension

        base, ext = load_pack(args.pack), load_extension(args.ext)
        rep = validate_extension(ext, base)
        print(json.dumps({"ok": rep.ok, "errors": rep.errors, "stats": rep.stats, "checksum": ext.checksum}, indent=2))
        if not rep.ok:
            return 1
        with make_session_factory(make_engine(get_settings().database_url))() as session:
            ds = import_extension(session, ext, base)
            print(json.dumps({"dataset_version_id": str(ds.id), "name": ds.name, "version": ds.version}))
        return 0

    if args.cmd == "verify-graph":
        repo = _neo4j()
        try:
            print(json.dumps({"counts": repo.counts("DSA").__dict__, "domain": repo.domain_info("DSA")}, indent=2))
        finally:
            repo.close()
        return 0

    loaded = load_pack(args.pack)
    report = validate_pack(loaded)
    print(json.dumps({"ok": report.ok, "errors": report.errors, "warnings": report.warnings,
                      "domain_checksum": loaded.domain_checksum, "scenario_checksum": loaded.scenario_checksum}, indent=2))
    if not report.ok:
        return 1
    if args.cmd == "import-db":
        from app.core.db import make_engine, make_session_factory
        from app.datasets.errata import load_errata
        from app.datasets.importer import import_pack

        errata = load_errata(args.errata)
        with make_session_factory(make_engine(get_settings().database_url))() as session:
            print(import_pack(session, loaded, errata_version=errata["errata_version"]))
    elif args.cmd == "seed-graph":
        repo = _neo4j()
        try:
            repo.import_domain(loaded.domain_pack, loaded.domain_checksum)
            print(repo.counts(loaded.domain_pack.domain.id))
        finally:
            repo.close()
    return 0


def _freeze(args) -> int:
    from app.experiments import freeze_manifest as fm
    from app.experiments.config import ExperimentConfig

    if args.action == "build":
        cfgs = [ExperimentConfig.model_validate_json(Path(c).read_text(encoding="utf-8")) for c in args.config]
        man = fm.build_manifest(cfgs, note=args.note, allow_draft=args.draft)
        Path(args.out).write_text(json.dumps(man, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"status": man["status"], "manifest_sha256": fm.manifest_sha(man), "files": len(man["files"]),
                          "heldout_runs": sorted(man["heldout_runs"])}, indent=2))
    elif args.action == "keygen":
        priv, pub = fm.generate_keypair()
        Path(args.private).write_bytes(priv)
        Path(args.private).chmod(0o600)
        Path(args.public).write_bytes(pub)
        print(json.dumps({"public_key": args.public, "fingerprint": fm.key_fingerprint(pub),
                          "warning": "keep the private key outside the repository"}, indent=2))
    elif args.action == "sign":
        man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        doc = fm.sign(man, Path(args.key).read_bytes(), args.signer)
        out = fm.FREEZE_DIR / "manifests" / f"{doc['manifest_sha256']}.signed.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"signed": str(out), "manifest_sha256": doc["manifest_sha256"]}, indent=2))
    else:
        doc = json.loads(Path(args.signed).read_text(encoding="utf-8"))
        fm.verify_signed(doc, keys_dir=fm.FREEZE_DIR / "trusted_keys")
        print(json.dumps({"verified": True, "manifest_sha256": doc["manifest_sha256"],
                          "heldout_runs": sorted(doc["manifest"]["heldout_runs"])}, indent=2))
    return 0


def _experiment(args) -> int:
    import asyncio
    import uuid

    from app.core.db import make_engine, make_session_factory
    from app.experiments.config import ExperimentConfig
    from app.experiments.runner import ExperimentService
    from app.providers.factory import build_provider

    settings = get_settings()
    repo = _neo4j()
    try:
        svc = ExperimentService(make_session_factory(make_engine(settings.database_url)), repo,
                                lambda name: build_provider(name, settings))
        if args.action == "plan":
            cfg = ExperimentConfig.model_validate_json(Path(args.config).read_text(encoding="utf-8"))
            run_id = svc.plan(cfg)
            with svc.sf() as db:
                from app import models as m
                run = db.get(m.ExperimentRun, run_id)
                print(json.dumps({"run_id": str(run_id), "config_sha256": run.config_sha256,
                                  "estimate_sha256": run.cost_estimate_sha256, "budget_usd": float(run.budget_usd or 0),
                                  "estimate": run.cost_estimate}, indent=2, default=str))
                if run.cost_estimate["paid"]:
                    print("\nPAID RUN: nothing has been called. To proceed, confirm this exact estimate:\n"
                          f"  experiment confirm --run {run_id} --estimate-sha {run.cost_estimate_sha256} --note '...'")
        elif args.action == "confirm":
            svc.confirm(uuid.UUID(args.run), args.estimate_sha, args.note)
            print("confirmed")
        elif args.action == "run":
            print(json.dumps(asyncio.run(svc.execute(uuid.UUID(args.run), max_items=args.max_items)), indent=2))
        else:
            print(json.dumps(svc.status(uuid.UUID(args.run)), indent=2))
    finally:
        repo.close()
    return 0


def _stage7(args) -> int:
    import asyncio
    import uuid

    from sqlalchemy import select

    from app import models as m
    from app.analysis import window_sensitivity as ws
    from app.annotation import annotations as an
    from app.annotation import pilot as pl
    from app.annotation import ratings as rt
    from app.core.db import make_engine, make_session_factory

    split = lambda v: [x.strip() for x in (v or "").split(",") if x.strip()]
    dump = lambda o: print(json.dumps(o, indent=2, default=str))
    repo = _neo4j()
    try:
        with make_session_factory(make_engine(get_settings().database_url))() as db:
            key = json.loads(Path(args.key).read_text(encoding="utf-8")) if args.key else None
            if args.cmd == "annotate" and args.action == "packets":
                dump(an.export_packets(db, repo, split(args.scenarios), split(args.reviewers), args.seed, Path(args.out)))
            elif args.cmd == "annotate" and args.action == "import":
                n = an.import_sheet(db, repo, Path(args.sheet).read_text(encoding="utf-8"), args.source)
                db.commit()
                dump({"imported_messages": n, "label_source": args.source})
            elif args.cmd == "annotate" and args.action == "agreement":
                revs = tuple(split(args.reviewers)) or None
                dump(an.agreement(db, split(args.scenarios), revs))
            elif args.cmd == "annotate":
                sheet, unresolved = an.adjudication_sheet(db, repo, split(args.scenarios), tuple(split(args.reviewers)))
                Path(args.out).write_text(sheet, encoding="utf-8")
                dump({"sheet": args.out, "unresolved_rows": unresolved})
            elif args.cmd == "pilot" and args.action == "estimate":
                pl.check_family(args.provider, args.analyzer_provider)
                est, sha = pl.estimate(db, repo, split(args.scenarios), args.provider, args.model, args.max_output_tokens)
                dump({"estimate": est, "estimate_sha256": sha, "label": "LLM-assisted pilot labels"})
            elif args.cmd == "pilot":
                from app.providers.factory import build_provider
                prov = build_provider(args.provider, get_settings())
                dump(asyncio.run(pl.run_pilot(db, repo, prov, model=args.model, scenario_ids=split(args.scenarios),
                                              analyzer_provider=args.analyzer_provider,
                                              max_output_tokens=args.max_output_tokens,
                                              confirmed_estimate_sha256=args.confirm_sha)))
            elif args.cmd == "ratings" and args.action == "export":
                man = rt.export_packets(db, uuid.UUID(args.run), split(args.raters), args.seed, Path(args.out),
                                        Path(args.key_dir))
                dump({k: v for k, v in man.items() if k != "order"})
            elif args.cmd == "ratings" and args.action == "import":
                n = rt.import_ratings(db, Path(args.sheet).read_text(encoding="utf-8"), key)
                db.commit()
                dump({"imported_ratings": n})
            elif args.cmd == "ratings":
                dump(rt.blinding_check(db, key))
            else:
                reps = list(db.scalars(select(m.ExperimentReplay).where(
                    m.ExperimentReplay.run_id == uuid.UUID(args.run), m.ExperimentReplay.repetition == 1,
                    m.ExperimentReplay.status == "COMPLETED")))
                scen = [ws.load_replay_evidence(db, r.id) for r in reps]
                refs = {s.scenario_id: ws.load_reference(db, r.scenario_pk, args.reference) for s, r in zip(scen, reps)}
                out = ws.compare_versions(scen, {k: v for k, v in refs.items() if v}, args.reference)
                if args.out:
                    Path(args.out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
                dump(out)
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
