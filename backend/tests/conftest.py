from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "datasets" / "v1_original"
ERRATA = REPO / "datasets" / "errata" / "v1.0.1.json"


@pytest.fixture(scope="session")
def pack_dir() -> Path:
    return PACK


@pytest.fixture(scope="session")
def loaded():
    from app.datasets.loader import load_pack

    return load_pack(PACK)


@pytest.fixture
def pack_copy(tmp_path) -> Path:
    """Writable copy of the pack for mutation tests (originals are never touched)."""
    dst = tmp_path / "pack"
    shutil.copytree(PACK, dst)
    return dst


# ---------------------------------------------------------------- PostgreSQL
@pytest.fixture(scope="session")
def pg_url():
    url = os.environ.get("LT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("LT_TEST_DATABASE_URL not set")
    return url


@pytest.fixture
def migrated_db(pg_url):
    """Fresh schema per test: downgrade to base, upgrade to head."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    cfg = Config(str(REPO / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "backend" / "migrations"))
    cfg.cmd_opts = type("o", (), {"x": [f"url={pg_url}"]})()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_engine(pg_url, future=True)
    yield engine, cfg
    engine.dispose()


# ---------------------------------------------------------------- Neo4j
@pytest.fixture(scope="session")
def neo4j_driver():
    uri = os.environ.get("LT_TEST_NEO4J_URI")
    if not uri:
        pytest.skip("LT_TEST_NEO4J_URI not set")
    from neo4j import GraphDatabase

    drv = GraphDatabase.driver(uri, auth=(os.environ.get("LT_TEST_NEO4J_USER", "neo4j"), os.environ["LT_TEST_NEO4J_PASSWORD"]))
    yield drv
    drv.close()
