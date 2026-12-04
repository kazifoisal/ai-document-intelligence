"""Password hashing with bcrypt.

Passwords are first SHA-256 hashed and base64-encoded, because bcrypt only uses
the first 72 bytes of its input (and recent bcrypt versions reject longer input).
"""

from __future__ import annotations

import base64
import hashlib

import bcrypt


def _prehash(password: str) -> bytes:
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password: str, rounds: int) -> str:
    """Return a bcrypt hash string for ``password``."""
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(rounds=rounds)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time check of ``password`` against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(_prehash(password), password_hash.encode("ascii"))
    except ValueError:
        return False


# A valid hash of a random value, used to equalise timing when the username does not exist.
DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password", rounds=4)
