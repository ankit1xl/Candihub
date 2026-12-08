"""Google OAuth 2.0 + Gmail API client.

* The administrator enters the OAuth Client ID / Client Secret of their Google Cloud project.
* "Connect Gmail" sends the browser to Google once; the callback exchanges the code for a
  **refresh token** (stored encrypted) and a short-lived **access token**.
* Access tokens (≈1 hour) are renewed automatically with the refresh token.
* Scopes: ``gmail.readonly`` to import CVs (the mailbox is never modified) and ``gmail.send`` for rejection
  e-mails. Google lets the person untick the second one: the inbox then imports CVs but sends nothing.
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
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SEND_LIMIT_REASONS = ("rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded")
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


class SendNotAllowed(GmailError):
    """The inbox was connected without Google's permission to send e-mail; reconnecting it and allowing sending
    fixes it. Reading is not affected."""

    def __init__(self, message: str = "This inbox is not allowed to send e-mail. Reconnect it in Settings → Gmail "
                                      "and allow sending."):
        super().__init__(message, retryable=False)


def redirect_uri() -> str:
    return get_settings().public_app_url.rstrip("/") + "/api/pipeline/gmail/callback"


def authorization_url(client_id: str, state: str, login_hint: str | None = None) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": f"{SCOPE} {SEND_SCOPE}",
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

    def _call(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> httpx.Response:
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self._token(attempt == 1)}", "Accept": "application/json"}
            try:
                with _http() as c:
                    r = c.request(method, f"{API_BASE}{path}", params=params, json=body, headers=headers)
            except httpx.HTTPError as exc:
                raise GmailError(f"Could not reach Gmail: {exc.__class__.__name__}") from exc
            if r.status_code != 401 or attempt == 1:
                return r
            # 401 on the first try: the access token expired early; refresh it once.
        raise AssertionError("unreachable")

    @staticmethod
    def _error(r: httpx.Response) -> tuple[str, str]:
        try:
            err = r.json().get("error", {})
            return (err.get("errors") or [{}])[0].get("reason", "") or err.get("status", ""), err.get("message", "")
        except (ValueError, AttributeError):
            return "", r.text[:200]

    def _get(self, path: str, params: dict | None = None) -> dict:
        r = self._call("GET", path, params)
        if r.status_code == 200:
            return r.json()
        reason, message = self._error(r)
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

    def list_page(self, query: str, page_token: str | None = None, page_size: int = 500) -> tuple[list[str], str | None]:
        """One page of message ids matching ``query`` (newest first, as Gmail returns them) and the token of the
        next page (None on the last page)."""
        params: dict = {"q": query, "maxResults": max(1, min(500, page_size))}
        if page_token:
            params["pageToken"] = page_token
        body = self._get("/messages", params)
        ids = [m["id"] for m in body.get("messages", []) if m.get("id")]
        return ids, body.get("nextPageToken") or None

    def list_message_ids(self, query: str, limit: int) -> list[str]:
        """Newest first, as Gmail returns them."""
        ids: list[str] = []
        token = None
        while len(ids) < limit:
            page, token = self.list_page(query, token, limit - len(ids))
            ids += page
            if not token:
                break
        return ids

    def send_raw(self, raw: bytes) -> str:
        """Send one RFC 822 message from this inbox. Returns Gmail's id of the sent message."""
        r = self._call("POST", "/messages/send", body={"raw": base64.urlsafe_b64encode(raw).decode("ascii")})
        if r.status_code == 200:
            return str(r.json().get("id") or "")
        reason, message = self._error(r)
        if r.status_code == 401:
            raise ReauthRequired("Gmail rejected the stored authorization. Reconnect Gmail in Settings.")
        if r.status_code == 403 and reason in ("insufficientPermissions", "PERMISSION_DENIED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            raise SendNotAllowed()
        if r.status_code == 403 and ("has not been used" in message or reason in ("accessNotConfigured", "SERVICE_DISABLED")):
            raise GmailError("The Gmail API is not enabled in your Google Cloud project. Enable it, then wait a few minutes.",
                             retryable=False)
        if r.status_code in (429, 500, 502, 503, 504) or (r.status_code == 403 and reason in SEND_LIMIT_REASONS):
            # Includes Gmail's daily sending limit (dailyLimitExceeded, userRateLimitExceeded): try again later.
            raise GmailError(f"Gmail did not accept the e-mail for now ({r.status_code}{', ' + reason if reason else ''})")
        raise GmailError(f"Gmail refused the e-mail ({r.status_code}): {message or reason}"[:300], retryable=False)

    def find_sent(self, message_id_header: str) -> str | None:
        """Gmail's id of a message this inbox sent with this Message-ID, or None. Before an e-mail is sent again
        after an error, this tells whether the first try got through after all."""
        mid = message_id_header.strip().strip("<>")
        ids, _ = self.list_page(f"in:sent rfc822msgid:{mid}", page_size=1)
        return ids[0] if ids else None

    def get_raw(self, message_id: str) -> RawMessage:
        body = self._get(f"/messages/{message_id}", {"format": "raw"})
        raw = body.get("raw")
        if not raw:
            raise GmailError("Gmail returned an empty message", retryable=False)
        return RawMessage(id=body.get("id", message_id), thread_id=body.get("threadId"),
                          internal_date_ms=int(body.get("internalDate") or 0), raw=_b64url(raw))
