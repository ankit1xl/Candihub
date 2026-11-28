"""Upload validation and malware protection.

Checks (in order): size, extension, magic bytes, format-specific structural checks,
optional ClamAV scan. Files are never executed or rendered by the browser directly.
"""

from __future__ import annotations

import io
import re
import socket
import struct
import zipfile
from dataclasses import dataclass, field

from app.config import get_settings

ALLOWED = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
MAX_DOCX_UNCOMPRESSED = 60 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000


class FileRejected(Exception):
    pass


@dataclass
class ValidatedFile:
    extension: str
    mime_type: str
    flags: list[str] = field(default_factory=list)


def _ext(filename: str) -> str:
    m = re.search(r"(\.[A-Za-z0-9]+)$", filename or "")
    return m.group(1).lower() if m else ""


def safe_filename(filename: str) -> str:
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", (filename or "file").split("/")[-1].split("\\")[-1]).strip(" .")
    return (name or "file")[:200]


def validate_upload(filename: str, data: bytes, max_bytes: int, allow_images: bool = True) -> ValidatedFile:
    if not data:
        raise FileRejected("The file is empty")
    if len(data) > max_bytes:
        raise FileRejected(f"The file exceeds the {max_bytes // (1024 * 1024)} MB upload limit")
    ext = _ext(filename)
    if ext == ".doc":
        raise FileRejected("Legacy .doc files are not supported. Save the document as .docx or PDF")
    if ext not in ALLOWED or (not allow_images and ext in (".png", ".jpg", ".jpeg")):
        raise FileRejected(f"Unsupported file type '{ext or 'none'}'")

    flags: list[str] = []
    if ext == ".pdf":
        if not data[:1024].lstrip().startswith(b"%PDF-"):
            raise FileRejected("The file does not look like a valid PDF")
        if re.search(rb"/Launch\b", data):
            raise FileRejected("PDF contains a launch action, which is not allowed")
        if re.search(rb"/JavaScript\b|/JS\b", data):
            flags.append("pdf_javascript")  # never executed: we only extract text / render images
        if re.search(rb"/EmbeddedFile\b", data):
            flags.append("pdf_embedded_files")
    elif ext == ".docx":
        if not data.startswith(b"PK\x03\x04"):
            raise FileRejected("The file does not look like a valid DOCX document")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_DOCX_ENTRIES:
                    raise FileRejected("DOCX contains too many parts")
                if sum(i.file_size for i in infos) > MAX_DOCX_UNCOMPRESSED:
                    raise FileRejected("DOCX expands to an unsafe size")
                names = {i.filename for i in infos}
                if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                    raise FileRejected("The file is not a Word document")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise FileRejected("Macro-enabled documents are not allowed")
                if any(n.startswith("word/embeddings/") for n in names):
                    flags.append("docx_embedded_objects")
        except zipfile.BadZipFile as exc:
            raise FileRejected("The DOCX file is corrupted") from exc
    elif ext == ".png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise FileRejected("The file does not look like a valid PNG image")
    elif ext in (".jpg", ".jpeg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise FileRejected("The file does not look like a valid JPEG image")

    verdict = clamav_scan(data)
    if verdict is not None:
        raise FileRejected(f"Malware detected: {verdict}")
    return ValidatedFile(ext, ALLOWED[ext], flags)


def clamav_scan(data: bytes) -> str | None:
    """Scan with clamd (INSTREAM) when CLAMAV_HOST is configured. Returns signature name or None."""
    settings = get_settings()
    if not settings.clamav_host:
        return None
    try:
        with socket.create_connection((settings.clamav_host, settings.clamav_port), timeout=30) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 64 * 1024):
                chunk = data[i : i + 64 * 1024]
                s.sendall(struct.pack(">I", len(chunk)) + chunk)
            s.sendall(struct.pack(">I", 0))
            reply = s.recv(4096).decode("utf-8", "replace").strip("\0\n ")
    except OSError as exc:
        raise FileRejected(f"Malware scanner unavailable: {exc}") from exc
    if reply.endswith("OK"):
        return None
    if "FOUND" in reply:
        return reply.split(":", 1)[-1].replace("FOUND", "").strip()
    raise FileRejected(f"Malware scanner error: {reply}")
