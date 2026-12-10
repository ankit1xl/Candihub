# featureos:scheduled-reports-module@1.0.10
"""Signed links in a report e-mail (owner: B3, contract §4.1; spec "The shared report page", parts 89-99, 154).

A link is ``<purpose>.<run id>.<recipient key>.<signature>``:

* ``purpose`` is what the link opens: ``page`` (the shared report page), ``pdf`` or ``xlsx`` (one file each), or
  ``stop`` (the stop page). A token for one purpose never opens another (part 90).
* ``recipient key`` is a keyed hash of the lower-case address, never the address itself (decision 12). One link per
  recipient per send; the delivery row of that run with the same key proves the send reached the address.
* ``signature`` is HMAC-SHA256 over the three, with a key derived from the project's own secret (JWT_SECRET) and a
  fixed label, so a token minted here can never be mistaken for one the sign-in system signs. Rotating the secret
  retires every outstanding link.
* There is NO expiry inside the token: the 30-day window and whether the reader stopped the report are judged on the
  server, so both can change after the link was sent.

No link of this module existed before the purpose split, so there is no cut-over date (decision 12).
The addresses are built from PUBLIC_APP_URL (configuration), never from the incoming request (part 154).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Literal, cast

from app.config import get_settings

Purpose = Literal["page", "pdf", "xlsx", "stop"]
PURPOSES: tuple[str, ...] = ("page", "pdf", "xlsx", "stop")
LABEL = b"candihub/scheduled-reports/link-key/v1"
_KEY_RE = re.compile(r"^[0-9a-f]{16}$")
_RUN_RE = re.compile(r"^[1-9][0-9]{0,17}$")
_SIG_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
MAX_TOKEN = 120


def _key() -> bytes:
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, LABEL, hashlib.sha256).digest()


def recipient_key(address: str) -> str:
    """16 hex characters: a keyed hash of the lower-case, trimmed address."""
    norm = (address or "").strip().lower().encode("utf-8")
    return hmac.new(_key(), b"recipient:" + norm, hashlib.sha256).hexdigest()[:16]


def _sign(purpose: str, run_id: int, rkey: str) -> str:
    mac = hmac.new(_key(), f"{purpose}.{run_id}.{rkey}".encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")


def mint(purpose: Purpose, run_id: int, address: str) -> str:
    if purpose not in PURPOSES:
        raise ValueError(f"unknown link purpose {purpose!r}")
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0:
        raise ValueError("a run id is a positive whole number")
    rkey = recipient_key(address)
    return f"{purpose}.{run_id}.{rkey}.{_sign(purpose, run_id, rkey)}"


def verify(token: str) -> tuple[Purpose, int, str] | None:
    """(purpose, run id, recipient key) of a genuine token; None for anything forged, truncated or malformed. The
    signature is compared in constant time; nothing is looked up."""
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN:
        return None
    parts = token.split(".")
    if len(parts) != 4:
        return None
    purpose, run, rkey, sig = parts
    if purpose not in PURPOSES or not _RUN_RE.match(run) or not _KEY_RE.match(rkey) or not _SIG_RE.match(sig):
        return None
    run_id = int(run)
    if not hmac.compare_digest(_sign(purpose, run_id, rkey).encode("ascii"), sig.encode("ascii")):
        return None
    return cast(Purpose, purpose), run_id, rkey


def base_url() -> str:
    return get_settings().public_app_url.rstrip("/")


def page_url(run_id: int, address: str) -> str:
    """The shared report page of one send, for one recipient (no sign-in)."""
    return f"{base_url()}/r/{mint('page', run_id, address)}"


def file_url(run_id: int, address: str, kind: str) -> str:
    """One file of the send, through the API address (part 96: never a path relative to the page)."""
    if kind not in ("pdf", "xlsx"):
        raise ValueError("a file link is for the pdf or the xlsx")
    return f"{base_url()}/api/r/f/{mint(cast(Purpose, kind), run_id, address)}"


def stop_url(run_id: int, address: str) -> str:
    """The stop page: says which report, asks, then stops this report for this address only (part 20)."""
    return f"{base_url()}/r/s/{mint('stop', run_id, address)}"


def app_url() -> str:
    """The product's own front door, the quiet second way in for people with an account (part 110)."""
    return f"{base_url()}/"


def sign_in_url() -> str:
    return f"{base_url()}/login"
