"""Keep a secret an organisation gave us (an API key for another product) encrypted at rest.

The database holds only the encrypted form; the key that opens it is derived from this
server's own SECRET_KEY, so a copy of the database alone does not reveal it."""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from auth.config import SECRET_KEY


def _box() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("secret-box:" + SECRET_KEY).encode()).digest()))


def seal(plain: str) -> str:
    return _box().encrypt(plain.encode()).decode()


def unseal(sealed: str) -> str | None:
    """The secret, or None when it can't be opened (the server's SECRET_KEY changed)."""
    try:
        return _box().decrypt(sealed.encode()).decode()
    except (InvalidToken, ValueError):
        return None
