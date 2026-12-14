"""FastAPI health endpoints and authenticated local product application."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.config import get_settings

@asynccontextmanager
async def lifespan(app):
    if os.getenv("APP_ENV", "").lower() == "production":
        from app.product import pilot_access as pilot
        if os.getenv("COOKIE_SECURE", "").lower() != "true" or not pilot.enabled() or not pilot.notice_required():
            raise RuntimeError("Online pilot requires secure cookies, access controls and notice acknowledgement.")
        pilot.public_limit()
        pilot.setting("PILOT_MAX_RETRIES", 2)
        if pilot.setting("PILOT_DAILY_TURN_LIMIT", 0) <= 0:
            raise RuntimeError("Online pilot requires a positive shared daily turn limit.")
        if len(get_settings().auth_secret.get_secret_value()) < 32:
            raise RuntimeError("Online pilot requires a strong AUTH_SECRET.")
    yield


production = os.getenv("APP_ENV", "").lower() == "production"
app = FastAPI(title="LearnTrack API", version="1.0.0-rc3-pilot", lifespan=lifespan,
              docs_url=None if production else "/docs",
              redoc_url=None if production else "/redoc",
              openapi_url=None if production else "/openapi.json")


@app.get("/api/v1/health/live")
def live() -> dict:
    return {"status": "ok"}


@app.get("/api/v1/health/ready")
def ready() -> JSONResponse:
    s = get_settings()
    checks: dict[str, str] = {}
    try:
        from app.product.api import sf

        with sf().kw["bind"].connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error: {type(exc).__name__}"
    try:
        from app.graph.neo4j_repo import Neo4jGraphRepository

        repo = Neo4jGraphRepository.connect(s.neo4j_uri, s.neo4j_username, s.neo4j_password.get_secret_value())
        try:
            info = repo.domain_info("DSA")
            checks["neo4j"] = "ok" if info else "error: graph not seeded"
        finally:
            repo.close()
    except Exception as exc:  # noqa: BLE001
        checks["neo4j"] = f"error: {type(exc).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)

# Local product web layer (separate from the frozen research implementation).
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from app.product.api import router as product_router
app.include_router(product_router)
app.mount('/', StaticFiles(directory=Path(__file__).resolve().parent / 'product' / 'web', html=True), name='web')

@app.middleware("http")
async def product_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response
