"""A company's profile: region and currency, contact details, brand colour, tagline and logo.

Every value is checked and normalised here before it reaches the database (which checks the shapes again). The logo
arrives as a ``data:`` URL; its real type is read from its bytes, never taken from what the browser claims, and an SVG
is refused if it could run a script or load anything from elsewhere.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from app.models import Company

# Region (ISO 3166 country code) -> (country, ISO 4217 currency). The Gulf first, then the rest by name.
REGIONS: dict[str, tuple[str, str]] = {
    "AE": ("United Arab Emirates", "AED"),
    "SA": ("Saudi Arabia", "SAR"),
    "QA": ("Qatar", "QAR"),
    "KW": ("Kuwait", "KWD"),
    "BH": ("Bahrain", "BHD"),
    "OM": ("Oman", "OMR"),
    "AU": ("Australia", "AUD"),
    "CA": ("Canada", "CAD"),
    "EG": ("Egypt", "EGP"),
    "FR": ("France", "EUR"),
    "DE": ("Germany", "EUR"),
    "IN": ("India", "INR"),
    "IE": ("Ireland", "EUR"),
    "IT": ("Italy", "EUR"),
    "JO": ("Jordan", "JOD"),
    "NL": ("Netherlands", "EUR"),
    "NZ": ("New Zealand", "NZD"),
    "PK": ("Pakistan", "PKR"),
    "PH": ("Philippines", "PHP"),
    "SG": ("Singapore", "SGD"),
    "ZA": ("South Africa", "ZAR"),
    "ES": ("Spain", "EUR"),
    "LK": ("Sri Lanka", "LKR"),
    "CH": ("Switzerland", "CHF"),
    "GB": ("United Kingdom", "GBP"),
    "US": ("United States", "USD"),
}
DEFAULT_REGION = "AE"

# Optional text fields: name -> (label, longest)
TEXT_FIELDS: dict[str, tuple[str, int]] = {
    "legal_name": ("Legal name", 200),
    "office_address": ("Office address", 300),
    "tagline": ("Tagline", 160),
}
PROFILE_FIELDS = ("legal_name", "website", "support_email", "support_phone", "office_address", "vat_number",
                  "brand_color", "tagline")

LOGO_MAX_BYTES = 2 * 1024 * 1024
LOGO_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg"}
# A data URL of the largest logo, base64 (4 bytes per 3) plus its header.
LOGO_MAX_DATA_URL = 4 * (LOGO_MAX_BYTES // 3 + 1) + 64

_EMAIL = re.compile(r"^[^@\s<>()\[\],;:\"\\]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$")
_HOST = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}[a-z0-9]$")
_PHONE = re.compile(r"^\+?[0-9(][0-9 ()./-]*$")
_VAT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ./-]*$")
_COLOR = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_DATA_URL = re.compile(r"^data:([a-z0-9.+/-]{1,40});base64,(.+)$", re.IGNORECASE | re.DOTALL)


class ProfileError(ValueError):
    pass


def _has_control(value: str) -> bool:
    return any(unicodedata.category(ch).startswith("C") for ch in value)


def _blank(value: str | None) -> str | None:
    """Whitespace collapsed; None for an empty value (a cleared field)."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def region(value: str | None) -> tuple[str, str]:
    code = (value or "").strip().upper()
    if code not in REGIONS:
        raise ProfileError("Choose a region from the list")
    return code, REGIONS[code][1]


def regions_out() -> list[dict]:
    return [{"code": code, "country": country, "currency": currency} for code, (country, currency) in REGIONS.items()]


def _text(name: str, value: str | None) -> str | None:
    label, longest = TEXT_FIELDS[name]
    v = _blank(value)
    if v is None:
        return None
    if len(v) > longest:
        raise ProfileError(f"{label} is at most {longest} characters long")
    if _has_control(v):
        raise ProfileError(f"{label} contains characters that are not allowed")
    return v


def website(value: str | None) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*://", v, re.IGNORECASE):
        v = "https://" + v
    bad = ProfileError("Enter a website address such as https://example.com")
    if len(v) > 300 or _has_control(v) or any(ch.isspace() for ch in v):
        raise bad
    try:
        parts = urlsplit(v)
        port = parts.port  # raises for a port that is not a number
    except ValueError:
        raise bad from None
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc or not host:
        raise bad
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise bad from None
    if not _HOST.match(host):
        raise bad
    netloc = host + (f":{port}" if port else "")
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, parts.fragment))


def email(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    if not v:
        return None
    if len(v) > 200 or not _EMAIL.match(v):
        raise ProfileError("Enter a valid support e-mail address")
    return v


def phone(value: str | None) -> str | None:
    v = _blank(value)
    if v is None:
        return None
    digits = sum(ch.isdigit() for ch in v)
    if len(v) > 40 or not _PHONE.match(v) or not 5 <= digits <= 15:
        raise ProfileError("Enter a phone number with 5 to 15 digits, for example +971 4 555 0100")
    return v


def vat(value: str | None) -> str | None:
    v = _blank(value)
    if v is None:
        return None
    if len(v) > 40 or not _VAT.match(v):
        raise ProfileError("VAT / TRN may only contain letters, digits, spaces and - . /")
    return v.upper()


def color(value: str | None) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    m = _COLOR.match(v)
    if not m:
        raise ProfileError("Enter the brand colour as a hex code such as #1a3330")
    hexa = m.group(1).lower()
    return "#" + ("".join(ch * 2 for ch in hexa) if len(hexa) == 3 else hexa)


def clean_profile(values: dict) -> dict:
    """Validate the profile fields present in ``values`` (others are left alone). Returns normalised values."""
    out: dict = {}
    for name, value in values.items():
        if name in TEXT_FIELDS:
            out[name] = _text(name, value)
        elif name == "website":
            out[name] = website(value)
        elif name == "support_email":
            out[name] = email(value)
        elif name == "support_phone":
            out[name] = phone(value)
        elif name == "vat_number":
            out[name] = vat(value)
        elif name == "brand_color":
            out[name] = color(value)
    return out


# ---------------------------------------------------------------- logo
_SVG_FORBIDDEN_TAGS = {"script", "foreignobject", "iframe", "embed", "object", "handler", "listener", "audio", "video",
                       "canvas", "frame", "frameset", "applet", "meta", "link", "base"}


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1].lower()


def _check_svg(data: bytes) -> None:
    bad = ProfileError("This SVG can't be used as a logo: it contains scripts, links or other active content")
    try:
        doc = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProfileError("The SVG must be saved as UTF-8 text") from None
    lowered = doc.lower()
    # No document type: it is how entity tricks (billion laughs, external files) get in.
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise bad
    try:
        root = ET.fromstring(doc)
    except ET.ParseError:
        raise ProfileError("The SVG file is damaged and can't be read") from None
    if _local(root.tag) != "svg":
        raise ProfileError("The file is not an SVG image")
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if _local(el.tag) in _SVG_FORBIDDEN_TAGS:
            raise bad
        if _local(el.tag) == "style":
            css = re.sub(r"\s+", "", (el.text or "")).lower()
            if "@import" in css or "javascript:" in css or re.search(r"url\((?!['\"]?#)", css):
                raise bad
        for key, value in el.attrib.items():
            name = _local(key)
            compact = re.sub(r"[\s\x00-\x1f]+", "", value).lower()
            if name.startswith("on") or "javascript:" in compact or "vbscript:" in compact:
                raise bad
            if name in ("href", "src") and compact and not (compact.startswith("#") or compact.startswith("data:image/")):
                raise bad
            if name == "attributename" and compact in ("href", "xlink:href", "src"):
                raise bad
            if "url(" in compact and re.search(r"url\((?!['\"]?#)", compact):
                raise bad


def _sniff(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:2048].lstrip(b"\xef\xbb\xbf").lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith((b"<?xml", b"<!--")) and b"<svg" in data[:8192].lower()):
        return "image/svg+xml"
    return None


def parse_logo(data_url: str) -> tuple[bytes, str]:
    """``data:<type>;base64,<bytes>`` -> (bytes, content type). Refuses anything but a PNG, JPG, WebP or safe SVG."""
    if len(data_url) > LOGO_MAX_DATA_URL:
        raise ProfileError("The logo is larger than 2 MB")
    m = _DATA_URL.match(data_url.strip())
    if not m:
        raise ProfileError("The logo could not be read. Choose the file again")
    try:
        data = base64.b64decode("".join(m.group(2).split()), validate=True)
    except (binascii.Error, ValueError):
        raise ProfileError("The logo could not be read. Choose the file again") from None
    if not data:
        raise ProfileError("The logo file is empty")
    if len(data) > LOGO_MAX_BYTES:
        raise ProfileError("The logo is larger than 2 MB")
    kind = _sniff(data)
    if kind is None:
        raise ProfileError("The logo must be a PNG, JPG, WebP or SVG image")
    if kind == "image/svg+xml":
        _check_svg(data)
    return data, kind


def set_logo(c: Company, data_url: str | None) -> None:
    if data_url is None:
        c.logo, c.logo_type, c.logo_updated_at = None, None, None
        return
    data, kind = parse_logo(data_url)
    c.logo, c.logo_type, c.logo_updated_at = data, kind, datetime.now(timezone.utc)


def logo_url(c: Company) -> str | None:
    if not c.logo_type or not c.logo_updated_at:
        return None
    return f"/api/companies/{c.id}/logo?v={int(c.logo_updated_at.timestamp() * 1000)}"


def profile_out(c: Company) -> dict:
    country, _ = REGIONS.get(c.region, (c.region, c.currency))
    return {
        "region": c.region, "country": country, "currency": c.currency,
        **{f: getattr(c, f) for f in PROFILE_FIELDS},
        "logo_url": logo_url(c),
    }
