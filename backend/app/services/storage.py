# featureos:export-anywhere@1.0.1
"""Private, content-addressed file storage.

Files live outside any web root under ``STORAGE_DIR`` and are only served through
authenticated API endpoints. Paths are derived from the SHA-256 hash, never from
user-provided names.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.config import get_settings


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _root() -> Path:
    root = Path(get_settings().storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def save_bytes(data: bytes, digest: str, extension: str, namespace: str, *, company_id: int) -> str:
    """Store a company's file; returns a storage path relative to the storage root.

    Files are kept per company (``cv/c12/ab/ab12….pdf``): the same CV sent to two companies is two files, so deleting
    it in one company never touches the other's."""
    if not all(c in "0123456789abcdef" for c in digest) or len(digest) != 64:
        raise ValueError("invalid digest")
    if not isinstance(company_id, int) or isinstance(company_id, bool) or company_id <= 0:
        raise ValueError("a company's file needs its company")
    if extension and (not extension.startswith(".") or not extension[1:].isalnum() or len(extension) > 10):
        raise ValueError("invalid extension")
    rel = Path(namespace) / f"c{company_id}" / digest[:2] / f"{digest}{extension}"
    path = _root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return rel.as_posix()


def save_unique(data: bytes, namespace: str, name: str) -> str:
    """Store bytes under a caller-chosen unique name (letters, digits, dashes and one dot only)."""
    if not name or len(name) > 100 or not all(c.isalnum() or c in "-." for c in name) or name.count(".") > 1:
        raise ValueError("invalid file name")
    rel = Path(namespace) / name
    path = _resolve(rel.as_posix())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return rel.as_posix()


def _resolve(rel: str) -> Path:
    root = _root()
    path = (root / rel).resolve()
    if root not in path.parents:
        raise ValueError("path escapes storage root")
    return path


def read_bytes(rel: str) -> bytes:
    return _resolve(rel).read_bytes()


def delete_file(rel: str | None) -> None:
    if not rel:
        return
    try:
        _resolve(rel).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
