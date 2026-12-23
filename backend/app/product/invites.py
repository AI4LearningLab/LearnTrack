"""Operator-only 25-code issuance. Redirect stdout to a PRIVATE file exactly once."""
from app.core.config import get_settings
from app.core.db import make_engine, make_session_factory
from .pilot_access import create_invites, invite_hash
from app import models as m
from sqlalchemy import select


def main():
    sf = make_session_factory(make_engine(get_settings().database_url))
    with sf() as db:
        try:
            codes = create_invites(db)
        except ValueError as exc:
            raise SystemExit(str(exc))
        ids = {row.code_hash: row.id for row in db.scalars(select(m.PilotInvite))}
    print("invite_id,tester_code")
    for code in codes:
        print(f"{ids[invite_hash(code)]},{code}")


if __name__ == "__main__":
    main()
