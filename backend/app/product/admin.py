"""Create the first administrator interactively, without passing a password on the command line."""
import getpass
from sqlalchemy import select
from app import models as m
from app.core.config import get_settings
from app.core.db import make_engine, make_session_factory
from .security import hash_password


def main():
    email = input('Administrator email: ').strip().lower()
    password = getpass.getpass('Password (at least 12 characters): ')
    if '@' not in email or len(email) > 320 or len(password) < 12 or len(password) > 128:
        raise SystemExit('Invalid email or password length.')
    sf = make_session_factory(make_engine(get_settings().database_url))
    with sf() as db:
        if db.scalar(select(m.User).where(m.User.email == email)):
            raise SystemExit('Account already exists; no changes made.')
        db.add(m.User(email=email, password_hash=hash_password(password), role='ADMIN'))
        db.commit()
    print('Administrator created.')

if __name__ == '__main__':
    main()
