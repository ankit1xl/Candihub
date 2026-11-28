"""Encryption of stored credentials (Gmail client secret, OAuth tokens).

Fernet (AES-128-CBC + HMAC-SHA256). The key comes from ``CREDENTIALS_KEY`` or, when that is
not set, is derived from ``JWT_SECRET`` with HKDF. Values are never returned by the API.
"""

from __future__ import annotations

import base64
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings


class DecryptionError(Exception):
    """The stored value cannot be decrypted (the key changed). The credential must be re-entered."""


@lru_cache
def _fernet() -> Fernet:
    s = get_settings()
    material = (s.credentials_key or s.jwt_secret).encode("utf-8")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"ats-credentials-v1", info=b"fernet").derive(material)
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise DecryptionError("Stored credentials can no longer be decrypted") from exc
