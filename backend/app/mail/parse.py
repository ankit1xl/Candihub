"""Parse a raw RFC 822 e-mail into sender, subject, body text and attachments.

Attachments of forwarded e-mails (``message/rfc822`` parts) are included.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses

from app.ai.provider import clean_text_value

MAX_ATTACHMENTS = 25
BODY_CHARS = 4000


@dataclass
class Attachment:
    filename: str
    content_type: str
    data: bytes


@dataclass
class ParsedEmail:
    from_address: str | None
    from_name: str | None
    subject: str
    body_text: str
    attachments: list[Attachment] = field(default_factory=list)


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return html.unescape(s)


def _header(msg: EmailMessage, name: str) -> str:
    try:
        return str(msg.get(name, "") or "")
    except Exception:  # noqa: BLE001 - malformed header
        return ""


def _body(msg: EmailMessage) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        content = part.get_content()
        if not isinstance(content, str):
            return ""
        if part.get_content_subtype() == "html":
            content = _strip_html(content)
    except Exception:  # noqa: BLE001 - undecodable body: classification still works on attachments
        return ""
    return re.sub(r"\s+", " ", content).strip()[:BODY_CHARS]


def parse_raw(raw: bytes) -> ParsedEmail:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    addrs = getaddresses([_header(msg, "From")])
    name, addr = addrs[0] if addrs else ("", "")
    addr = addr.strip().lower() or None
    subject = re.sub(r"\s+", " ", _header(msg, "Subject")).strip()[:500]

    attachments: list[Attachment] = []
    for part in msg.walk():
        if part.is_multipart() or part.get_content_type() == "message/rfc822":
            continue
        try:
            filename = part.get_filename()
        except Exception:  # noqa: BLE001
            filename = None
        if not filename and part.get_content_disposition() != "attachment":
            continue
        try:
            data = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            continue
        attachments.append(Attachment(filename=(filename or "attachment").strip(), content_type=part.get_content_type(), data=data))
        if len(attachments) >= MAX_ATTACHMENTS:
            break
    # Header text and file names go into PostgreSQL text columns, which cannot hold NUL characters.
    for a in attachments:
        a.filename = clean_text_value(a.filename).strip() or "attachment"
    return ParsedEmail(from_address=clean_text_value(addr) if addr else None,
                       from_name=clean_text_value(name or "").strip()[:200] or None, subject=clean_text_value(subject),
                       body_text=clean_text_value(_body(msg)), attachments=attachments)
