"""Google OAuth 2.0 + Gmail API client (read-only).

* The administrator enters the OAuth Client ID / Client Secret of their Google Cloud project.
* "Connect Gmail" sends the browser to Google once; the callback exchanges the code for a
  **refresh token** (stored encrypted) and a short-lived **access token**.
* Access tokens (≈1 hour) are renewed automatically with the refresh token.
* Scope: ``gmail.readonly`` — the mailbox is never modified.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlencode

import httpx

from app.config import get_settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)

_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Tests replace Google's endpoints with an ``httpx.MockTransport``."""
    global _transport
    _transport = transport


def _http() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, transport=_transport, follow_redirects=False)


class GmailError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class ReauthRequired(GmailError):
    """Google no longer accepts the stored authorization; an administrator must reconnect."""

    def __init__(self, message: str):
        super().__init__(message, retryable=False)


def redirect_uri() -> str:
    return get_settings().public_app_url.rstrip("/") + "/api/pipeline/gmail/callback"


def authorization_url(client_id: str, state: str, login_hint: str | None = None) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",             # issue a refresh token
        "prompt": "select_account consent",   # pick the mailbox; always return a refresh token, also on reconnect
        "include_granted_scopes": "false",
        "state": state,
    }
    if login_hint:
        params["login_hint"] = login_hint     # reconnecting: preselect that mailbox
    return f"{AUTH_URL}?{urlencode(params)}"


@dataclass
class Tokens:
    access_token: str
    expires_in: int
    refresh_token: str | None
    scope: str


def _token_error(r: httpx.Response) -> GmailError:
    try:
        body = r.json()
    except ValueError:
        body = {}
    err = str(body.get("error", "")) if isinstance(body, dict) else ""
    desc = str(body.get("error_description", "")) if isinstance(body, dict) else ""
    if err == "invalid_grant":
        return ReauthRequired("Google access has expired or was revoked. Reconnect Gmail in Settings.")
    if err in ("invalid_client", "unauthorized_client"):
        return GmailError("Google rejected the Client ID / Client Secret. Check them in Settings → Gmail.", retryable=False)
    if r.status_code >= 500 or r.status_code == 429:
        return GmailError(f"Google sign-in service unavailable ({r.status_code})")
    return GmailError(f"Google sign-in failed: {err or r.status_code} {desc}".strip(), retryable=False)


def _post_token(data: dict) -> dict:
    try:
        with _http() as c:
            r = c.post(TOKEN_URL, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise GmailError(f"Could not reach Google: {exc.__class__.__name__}") from exc
    if r.status_code != 200:
        raise _token_error(r)
    return r.json()


def exchange_code(client_id: str, client_secret: str, code: str) -> Tokens:
    body = _post_token({
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect_uri(), "grant_type": "authorization_code",
    })
    if not body.get("access_token"):
        raise GmailError("Google did not return an access token", retryable=False)
    return Tokens(body["access_token"], int(body.get("expires_in") or 3600), body.get("refresh_token"),
                  str(body.get("scope", "")))


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, int]:
    body = _post_token({
        "client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    })
    if not body.get("access_token"):
        raise GmailError("Google did not return an access token")
    return body["access_token"], int(body.get("expires_in") or 3600)


def revoke(token: str) -> None:
    """Best effort: revoking a refresh token removes the app's access to the mailbox."""
    try:
        with _http() as c:
            c.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        pass


def _b64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


@dataclass
class RawMessage:
    id: str
    thread_id: str | None
    internal_date_ms: int
    raw: bytes


class GmailClient:
    """Minimal Gmail REST client. ``token(force)`` returns a valid access token."""

    def __init__(self, token: Callable[[bool], str]):
        self._token = token

    def _get(self, path: str, params: dict | None = None) -> dict:
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self._token(attempt == 1)}", "Accept": "application/json"}
            try:
                with _http() as c:
                    r = c.get(f"{API_BASE}{path}", params=params, headers=headers)
            except httpx.HTTPError as exc:
                raise GmailError(f"Could not reach Gmail: {exc.__class__.__name__}") from exc
            if r.status_code == 401 and attempt == 0:
                continue  # access token expired early — refresh once
            break
        if r.status_code == 200:
            return r.json()
        reason = ""
        try:
            err = r.json().get("error", {})
            reason = (err.get("errors") or [{}])[0].get("reason", "") or err.get("status", "")
            message = err.get("message", "")
        except (ValueError, AttributeError):
            message = r.text[:200]
        if r.status_code == 401:
            raise ReauthRequired("Gmail rejected the stored authorization. Reconnect Gmail in Settings.")
        if r.status_code == 403 and reason in ("insufficientPermissions", "PERMISSION_DENIED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            raise ReauthRequired("Gmail read permission was not granted. Reconnect Gmail and allow access to read e-mail.")
        if r.status_code == 403 and ("has not been used" in message or reason in ("accessNotConfigured", "SERVICE_DISABLED")):
            raise GmailError("The Gmail API is not enabled in your Google Cloud project. Enable it, then wait a few minutes.",
                             retryable=False)
        if r.status_code == 404:
            raise GmailError("Message not found", retryable=False)
        if r.status_code in (429, 500, 502, 503, 504) or (r.status_code == 403 and "rateLimit" in reason):
            raise GmailError(f"Gmail is temporarily unavailable ({r.status_code})")
        raise GmailError(f"Gmail request failed ({r.status_code}): {message or reason}"[:300], retryable=False)

    def profile_email(self) -> str:
        return str(self._get("/profile").get("emailAddress", "")).lower()

    def list_message_ids(self, query: str, limit: int) -> list[str]:
        """Newest first, as Gmail returns them."""
        ids: list[str] = []
        token = None
        while len(ids) < limit:
            params = {"q": query, "maxResults": min(500, limit - len(ids))}
            if token:
                params["pageToken"] = token
            body = self._get("/messages", params)
            ids += [m["id"] for m in body.get("messages", []) if m.get("id")]
            token = body.get("nextPageToken")
            if not token:
                break
        return ids

    def get_raw(self, message_id: str) -> RawMessage:
        body = self._get(f"/messages/{message_id}", {"format": "raw"})
        raw = body.get("raw")
        if not raw:
            raise GmailError("Gmail returned an empty message", retryable=False)
        return RawMessage(id=body.get("id", message_id), thread_id=body.get("threadId"),
                          internal_date_ms=int(body.get("internalDate") or 0), raw=_b64url(raw))
