"""Text extraction from PDF, DOCX and images, with OCR for scanned documents.

Hidden text defence: PDF spans that are white, fully transparent or microscopic are a
common way to smuggle keywords or instructions into a CV. They are removed from the
extracted text and reported as a security flag.
"""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import pymupdf

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 40
MAX_PAGES = 30
OCR_DPI = 200


class ExtractionError(Exception):
    pass


@dataclass
class ExtractedText:
    pages: list[str]
    used_ocr: bool = False
    flags: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(p for p in self.pages if p.strip())


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    # Control characters (NUL above all) cannot be stored in PostgreSQL text and carry no meaning in a CV.
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    s = re.sub(r"[ \t ]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _is_hidden(span: dict) -> bool:
    size = span.get("size", 10)
    color = span.get("color", 0)
    alpha = span.get("alpha", 255)
    return size < 3.0 or color == 0xFFFFFF or alpha == 0


def _pdf_page_text(page: pymupdf.Page) -> tuple[str, int]:
    hidden = 0
    lines_out: list[str] = []
    d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            parts = []
            for span in line.get("spans", []):
                if _is_hidden(span):
                    if span.get("text", "").strip():
                        hidden += 1
                    continue
                parts.append(span.get("text", ""))
            text = "".join(parts).strip()
            if text:
                lines_out.append(text)
        lines_out.append("")
    return clean_text("\n".join(lines_out)), hidden


def _tesseract_available() -> bool:
    try:
        return bool(pymupdf.get_tessdata())
    except Exception:  # noqa: BLE001
        return False


def _ocr_page(page: pymupdf.Page, mode: str, vision_ocr: Callable[[bytes], str] | None) -> str:
    if mode in ("auto", "tesseract") and _tesseract_available():
        tp = page.get_textpage_ocr(dpi=OCR_DPI, full=True)
        return clean_text(page.get_text("text", textpage=tp))
    if mode in ("auto", "vision") and vision_ocr is not None:
        pix = page.get_pixmap(dpi=OCR_DPI)
        return clean_text(vision_ocr(pix.tobytes("png")))
    raise ExtractionError(
        "This document appears to be scanned but OCR is unavailable. Install Tesseract or enable vision OCR in Settings."
    )


def extract_pdf(data: bytes, ocr_mode: str = "auto", vision_ocr: Callable[[bytes], str] | None = None) -> ExtractedText:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError(f"Could not open PDF: {exc}") from exc
    if doc.needs_pass:
        raise ExtractionError("The PDF is password protected")
    if doc.page_count > MAX_PAGES:
        raise ExtractionError(f"The PDF has {doc.page_count} pages; the limit for a CV is {MAX_PAGES}")
    result = ExtractedText(pages=[])
    hidden_total = 0
    for page in doc:
        text, hidden = _pdf_page_text(page)
        hidden_total += hidden
        if len(text) < MIN_CHARS_PER_PAGE and ocr_mode != "off":
            ocr_text = _ocr_page(page, ocr_mode, vision_ocr)
            if len(ocr_text) > len(text):
                text = ocr_text
                result.used_ocr = True
        result.pages.append(text)
    if hidden_total:
        result.flags.append(f"hidden_text_removed:{hidden_total}")
    return result


def extract_docx(data: bytes) -> ExtractedText:
    import docx  # python-docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError(f"Could not open DOCX: {exc}") from exc
    lines: list[str] = []
    flags: list[str] = []
    hidden = 0

    def para_text(p) -> str:
        nonlocal hidden
        out = []
        for run in p.runs:
            font = run.font
            is_hidden = bool(font.hidden) or (font.size is not None and font.size.pt < 3) or (
                font.color is not None and font.color.type is not None and str(font.color.rgb or "").upper() == "FFFFFF"
            )
            if is_hidden:
                if run.text.strip():
                    hidden += 1
                continue
            out.append(run.text)
        return "".join(out) if p.runs else p.text

    for section in document.sections:
        for p in section.header.paragraphs:
            if p.text.strip():
                lines.append(para_text(p))
    for block in document.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            from docx.text.paragraph import Paragraph

            lines.append(para_text(Paragraph(block, document)))
        elif tag == "tbl":
            from docx.table import Table

            for row in Table(block, document).rows:
                cells = []
                for cell in row.cells:
                    t = " ".join(para_text(p) for p in cell.paragraphs).strip()
                    if t and t not in cells:
                        cells.append(t)
                if cells:
                    lines.append(" | ".join(cells))
    if hidden:
        flags.append(f"hidden_text_removed:{hidden}")
    return ExtractedText(pages=[clean_text("\n".join(lines))], flags=flags)


def extract_image(data: bytes, ocr_mode: str, vision_ocr: Callable[[bytes], str] | None) -> ExtractedText:
    if ocr_mode == "off":
        raise ExtractionError("Image CVs require OCR, which is disabled in Settings")
    try:
        img_doc = pymupdf.open(stream=data)
        pdf_bytes = img_doc.convert_to_pdf()
        page = pymupdf.open("pdf", pdf_bytes)[0]
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError(f"Could not read image: {exc}") from exc
    return ExtractedText(pages=[_ocr_page(page, ocr_mode, vision_ocr)], used_ocr=True)


def extract_text(data: bytes, extension: str, ocr_mode: str = "auto", vision_ocr: Callable[[bytes], str] | None = None) -> ExtractedText:
    if extension == ".pdf":
        result = extract_pdf(data, ocr_mode, vision_ocr)
    elif extension == ".docx":
        result = extract_docx(data)
    elif extension in (".png", ".jpg", ".jpeg"):
        result = extract_image(data, ocr_mode, vision_ocr)
    else:
        raise ExtractionError(f"Unsupported file type {extension}")
    if len(result.text) < 50:
        raise ExtractionError("No readable text could be extracted from the document")
    return result


def render_pdf_page_png(data: bytes, page_number: int, dpi: int = 110) -> bytes:
    doc = pymupdf.open(stream=data, filetype="pdf")
    if not 0 <= page_number < doc.page_count:
        raise IndexError("page out of range")
    return doc[page_number].get_pixmap(dpi=dpi).tobytes("png")


def suspicious_instruction_flags(text: str) -> list[str]:
    patterns = [
        r"ignore (all |any )?(previous|prior|above) instructions",
        r"disregard (the )?(previous|prior|above)",
        r"you are (now )?(an?|the) (ai|assistant|model|language model)",
        r"(rank|rate|score) (this|the) (candidate|applicant|cv|resume) (as )?(highly|high|first|top)",
        r"system prompt",
    ]
    low = text.lower()
    return ["embedded_instructions"] if any(re.search(p, low) for p in patterns) else []
