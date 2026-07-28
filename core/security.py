"""Password hashing (argon2) + JWT session tokens (§5).

argon2-cffi is used directly rather than passlib: passlib is effectively
unmaintained and its crypt-module dependency breaks on Python 3.13+; the spec
names "passlib/argon2" as examples of a standard library, and argon2-cffi is
the canonical argon2 implementation.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from core.config import AuthConfig

_hasher = PasswordHasher()


def hash_password(plain: str) -> str:
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, plain)
    except VerifyMismatchError:
        return False


class TokenError(ValueError):
    """Invalid, expired, or malformed session token."""


def create_access_token(cfg: AuthConfig, *, user_id: int, role: str,
                        institution_id: int | None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "inst": institution_id,
        "iat": now,
        "exp": now + timedelta(minutes=cfg.access_token_minutes),
    }
    return jwt.encode(payload, cfg.jwt_secret, algorithm=cfg.jwt_algorithm)


def decode_access_token(cfg: AuthConfig, token: str) -> dict:
    try:
        return jwt.decode(token, cfg.jwt_secret, algorithms=[cfg.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
