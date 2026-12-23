"""Deployment-only invitations and quota admissions. No mastery or research policy changes."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, text
from app import models as m

GLOBAL_LOCK = 68571293144002199
INVITE_LOCK = 68571293144002200


def setting(name, default, minimum=0):
    value = int(os.environ.get(name, str(default)))
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def enabled():
    return os.getenv("PILOT_ACCESS_ENABLED", "true").lower() == "true"


def notice_required():
    return os.getenv("PILOT_REQUIRE_NOTICE", "false").lower() == "true"


def public_limit():
    return setting("PILOT_PUBLIC_LIMIT", 10, 1)


def invite_hash(code):
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def lock_invite(db, code):
    normalized = code.strip().upper()
    if not re.fullmatch(r"LT-[A-F0-9]{32}", normalized):
        raise HTTPException(422, "Invalid or unavailable tester code.")
    row = db.scalar(select(m.PilotInvite).where(m.PilotInvite.code_hash == invite_hash(normalized)).with_for_update())
    if row is None or row.claimed_by is not None or row.revoked_at is not None:
        raise HTTPException(422, "Invalid or unavailable tester code.")
    return row


def create_invites(db):
    # Exactly one initial batch. Concurrent invocations cannot create more codes.
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": INVITE_LOCK})
    if db.scalar(select(func.count()).select_from(m.PilotInvite)):
        raise ValueError("The 25-code batch already exists. No additional codes generated.")
    codes = ["LT-" + secrets.token_hex(16).upper() for _ in range(25)]
    db.add_all([m.PilotInvite(code_hash=invite_hash(code)) for code in codes])
    db.commit()
    return codes


def quota(db, user):
    used = db.scalar(select(func.count()).select_from(m.PilotRequest).where(m.PilotRequest.user_id == user.id))
    unlimited = bool(user.is_tester) or not enabled()
    limit = None if unlimited else public_limit()
    return {"tier": "TESTER" if user.is_tester else "STANDARD", "limit": limit,
            "used": used, "remaining": None if limit is None else max(0, limit-used),
            "unlimited": unlimited, "enabled": enabled()}


def _daily(db):
    cap = setting("PILOT_DAILY_TURN_LIMIT", 0)
    if not cap:
        return
    # Serialize admissions across students; transaction includes the usage event.
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": GLOBAL_LOCK})
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    count = db.scalar(select(func.count()).select_from(m.PilotUsageEvent).where(m.PilotUsageEvent.created_at >= midnight))
    if count >= cap:
        raise HTTPException(429, "The shared research pilot has reached its daily usage allowance. Try again tomorrow (UTC) or contact the team.")


def admit(db, user_id, sid, request_id, message_text, *, retry=False):
    """Reserve before any provider call, under per-user API advisory lock + row lock.
    Returns False for an original request that already has a persisted message.
    One admission per session/request id; failed admissions count to protect credits.
    Explicit retry is bounded and records a separate global usage event, not a second question.
    """
    if not enabled():
        return True
    u = db.scalar(select(m.User).where(m.User.id == user_id).with_for_update())
    if u is None or u.role != "STUDENT":
        raise HTTPException(403, "Student account required")
    digest = hashlib.sha256(message_text.encode()).hexdigest()
    row = db.scalar(select(m.PilotRequest).where(m.PilotRequest.session_id == sid, m.PilotRequest.request_id == request_id))
    old = db.scalar(select(m.Message).where(m.Message.session_id == sid, m.Message.client_request_id == request_id))
    if row and (row.user_id != user_id or row.payload_hash != digest):
        raise HTTPException(409, "Request ID already used for different content.")
    if old and old.content != message_text:
        raise HTTPException(409, "Request ID already used for different content.")
    if not retry and old:
        return False
    if retry and not row:
        # Old RC3 messages are readable but must not bypass quota by retrying them.
        raise HTTPException(409, "This older message has no pilot admission. Start a new question.")
    if row is None:
        if not u.is_tester and quota(db, u)["remaining"] == 0:
            raise HTTPException(429, "Your 10-question trial is complete." if public_limit() == 10 else "Your question allowance is complete.")
        _daily(db)
        row = m.PilotRequest(user_id=user_id, session_id=sid, request_id=request_id, payload_hash=digest)
        db.add(row)
        db.flush()
    else:
        # A pre-message crash may leave a reservation; a repeat counts as a bounded attempt.
        if row.retries >= setting("PILOT_MAX_RETRIES", 2):
            raise HTTPException(429, "Retry allowance reached for this question.")
        _daily(db)
        row.retries += 1
    db.add(m.PilotUsageEvent(request_id=row.id))
    db.commit()
    return True
