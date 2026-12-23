from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

APP_DIR = Path(__file__).resolve().parents[1] / "app"
VENDOR_SDKS = {"anthropic", "openai", "google.genai", "google"}


def test_live_health():
    assert TestClient(app).get("/api/v1/health/live").json() == {"status": "ok"}


def test_vendor_sdks_imported_only_inside_provider_adapters():
    offenders = []
    for path in APP_DIR.rglob("*.py"):
        rel = path.relative_to(APP_DIR).as_posix()
        if rel.startswith("providers/") and rel.endswith("_provider.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [f"{rel}: {n}" for n in names if n.split(".")[0] in VENDOR_SDKS or n.startswith("google.genai")]
    assert offenders == []


def test_application_package_never_imports_test_mock():
    for path in APP_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not any("mock" in m or m.startswith("tests") for m in mods), (path, mods)


TEXT_IO = {"read_text", "write_text", "open"}


def test_text_file_io_always_names_utf8():
    """Windows defaults to a locale code page; every text read/write must say encoding="utf-8" (D-074)."""
    offenders = []
    for base in (APP_DIR, Path(__file__).resolve().parent):
        for path in base.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                if name not in TEXT_IO or any(k.arg == "encoding" for k in node.keywords):
                    continue
                modes = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                modes += [k.value.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                if name == "open" and isinstance(fn, ast.Attribute) and not modes:
                    continue  # e.g. om._open(db, ...) or a non-file .open(); only file opens carry a mode
                if any("b" in str(m) for m in modes):
                    continue
                offenders.append(f"{path.name}:{node.lineno}: {name}")
    assert offenders == []
