"""Local deployment authentication. Passwords are salted scrypt hashes; cookies are signed, not bearer keys in JS."""
import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return f"scrypt${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, salt, expected = stored.split('$')
        if kind != 'scrypt':
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def issue_token(user_id: uuid.UUID, secret: str, ttl: int = 28800) -> str:
    body = base64.urlsafe_b64encode(json.dumps({'sub': str(user_id), 'exp': int(time.time()) + ttl}).encode()).decode().rstrip('=')
    return body + '.' + hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()


def read_token(token: str, secret: str) -> uuid.UUID:
    body, sig = token.split('.')
    if not hmac.compare_digest(sig, hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
        raise ValueError('invalid session')
    data = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    if data['exp'] <= time.time():
        raise ValueError('expired session')
    return uuid.UUID(data['sub'])
