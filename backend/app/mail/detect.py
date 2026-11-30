"""Rule-based CV detection for e-mail attachments (no AI, deterministic).

Each attachment gets a CV-likeness score from 0 to 100:

* **likely** (≥ 55) and **possible** (30–54) are treated as CVs and imported automatically;
  the AI extraction step then confirms the document really is a CV (safety net).
* **unlikely** (< 30) is ignored.

Positive signals: CV section headings, contact details, employment date ranges, typical CV
length, a CV-like file name, an application-like subject. Negative signals: invoice, offer
letter, contract, job description, company brochure, bank statement or cover-letter wording.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

LIKELY = 55
POSSIBLE = 30
CV_EXTENSIONS = (".pdf", ".docx")
MIN_BYTES = 1024
MIN_TEXT_WORDS = 30

# ---------------------------------------------------------------- headings
_HEADINGS: dict[str, str] = {
    "Experience": r"(?:(?:work|professional|relevant|industry|employment|career|job|work and)\s+)?"
                  r"(?:experiences?|employment(?:\s+(?:history|record|details))?|work\s+history|career\s+history|"
                  r"internships?(?:\s+experience)?)(?:\s+(?:summary|details|history))?",
    "Education": r"education(?:al\s+(?:background|qualifications?|details))?(?:\s+(?:and|&)\s+(?:training|certifications?))?|"
                 r"academic\s+(?:background|qualifications?|details|profile|record|credentials)|academics|"
                 r"qualifications?|scholastic\s+profile",
    "Skills": r"(?:(?:key|core|technical|professional|relevant|soft|hard|it|computer|functional)\s+)?"
              r"(?:skills?|skill\s?set|competenc(?:ies|es)|expertise|proficienc(?:y|ies))"
              r"(?:\s+(?:and|&)\s+(?:tools|technologies|expertise|abilities|competencies|interests))?|"
              r"technical\s+stack|tools\s+(?:and|&)\s+technologies|technologies|tech\s+stack|areas\s+of\s+expertise",
    "Projects": r"(?:(?:academic|personal|key|major|professional|selected|notable|other)\s+)?projects?"
                r"(?:\s+(?:undertaken|handled|(?:and|&)\s+research))?",
    "Certifications": r"certifications?|certificates?|licen[cs]es?(?:\s+(?:and|&)\s+certifications?)?|"
                      r"(?:courses?|trainings?)(?:\s+(?:and|&)\s+certifications?)?|professional\s+development",
    "Summary": r"(?:(?:professional|career|executive|profile)\s+)?summary|(?:(?:career|professional|job)\s+)?objectives?|"
               r"(?:professional\s+|career\s+)?profile|about\s+me|personal\s+statement|summary\s+of\s+qualifications",
    "Achievements": r"(?:key\s+)?(?:achievements?|accomplishments?)|awards?(?:\s+(?:and|&)\s+(?:achievements?|honou?rs?|recognitions?))?|"
                    r"honou?rs?(?:\s+(?:and|&)\s+awards?)?|recognitions?",
    "Languages": r"languages?(?:\s+known)?",
    "Interests": r"hobbies(?:\s+(?:and|&)\s+interests)?|interests|extra[- ]?curricular(?:\s+activities)?|"
                 r"co[- ]?curricular(?:\s+activities)?|volunteer(?:ing)?(?:\s+(?:experience|work))?",
    "Personal details": r"personal\s+(?:details|information|profile|data)|declaration|references?",
    "Publications": r"publications?|research(?:\s+(?:experience|papers?))?",
}
_HEADING_RE = {k: re.compile(rf"(?:{v})", re.I) for k, v in _HEADINGS.items()}
_LINE_PREFIX = re.compile(r"^[\W\d_]+")
_LINE_SUFFIX = re.compile(r"[\s:\-–\u2014|•.]+$")

# ---------------------------------------------------------------- contact / dates
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,18}\d(?!\w)")
_PROFILE_URL = re.compile(r"linkedin\.com/in/|github\.com/[\w-]+", re.I)
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE = (rf"(?:{_MONTH}\.?,?\s*'?(?:19|20)?\d{{2}}|\d{{1,2}}\s*[/.-]\s*(?:19|20)\d{{2}}|"
         rf"(?:19|20)\d{{2}}\s*[/.-]\s*(?:0?[1-9]|1[0-2])(?!\d)|(?:19|20)\d{{2}})")
_RANGE = re.compile(
    rf"\b{_DATE}\s*(?:-|–|\u2014|~|to|till|until)\s*(?:{_DATE}|present|current|now|till\s+date|to\s+date|date|ongoing)\b", re.I)

# ---------------------------------------------------------------- file name / subject
_CV_NAME = re.compile(r"(resume|r[eé]sum[eé]|curriculum|bio\s?data|(?:^|[^a-z])cv(?:[^a-z]|$)|(?:^|[^a-z])c\s?v(?:[^a-z]|$))", re.I)
_NEG_NAME = re.compile(
    r"(invoice|receipt|statement|quotation|\bquote\b|purchase\s?order|\bpo\b|pay\s?slip|salary\s?slip|offer\s?letter|"
    r"appointment\s?letter|relieving|experience\s?letter|agreement|contract|\bnda\b|brochure|catalog|report|proposal|"
    r"\bmenu\b|ticket|itinerary|boarding|policy|\bform\b|cover\s?letter|covering\s?letter|job\s?description|\bjd\b|"
    r"presentation|\bdeck\b|minutes|timesheet|certificate|marksheet|mark\s?sheet|transcript|aadhaa?r|passport|\bpan\b)",
    re.I)
_SUBJECT_CV = re.compile(
    r"\b(applica(?:tion|nt)s?|applying|apply|candidature|candidate|resume|r[eé]sum[eé]|cv|curriculum\s+vitae|"
    r"job|position|vacanc(?:y|ies)|opening|role|opportunity|hiring|referral|referred|internship|profile)\b", re.I)
_SUBJECT_NEG = re.compile(
    r"\b(invoice|receipt|payment|order|statement|newsletter|webinar|unsubscribe|quotation|purchase|subscription|"
    r"bill|ticket|booking|reminder|offer\s+letter)\b", re.I)

# ---------------------------------------------------------------- non-CV wording (each group counts once)
_NEG_TEXT: dict[str, re.Pattern] = {k: re.compile(v, re.I | re.M) for k, v in {
    "Invoice wording": r"\btax\s+invoice\b|\binvoice\s*(?:no\.?|number|#|date)|^\s*invoice\s*$|\bproforma\b",
    "Payment amounts": r"\bamount\s+(?:due|payable|paid|in\s+words)\b|\btotal\s+(?:amount|due|payable)\b|"
                       r"\bbalance\s+due\b|\bgrand\s+total\b|\bsub\s?-?total\b",
    "Billing details": r"\bbill\s+to\b|\bship\s+to\b|\bbilling\s+address\b|\bpayment\s+terms\b|\bremit\s+to\b",
    "Tax registration": r"\bgstin\b|\bgst\s+(?:no|number)\b|\bvat\s+(?:no|number|reg)|\bhsn\b|\bsac\s+code\b",
    "Offer/appointment letter": r"we\s+are\s+(?:pleased|delighted|happy)\s+to\s+(?:offer|extend|appoint)|"
                                r"\boffer\s+of\s+employment\b|\byour\s+(?:annual\s+)?(?:ctc|compensation|remuneration)\s+(?:will|is|shall)\b|"
                                r"\bletter\s+of\s+(?:offer|appointment|intent)\b|\bplease\s+sign\s+and\s+return\b",
    "Legal agreement": r"\bhereinafter\b|\bwhereas\b|\bin\s+witness\s+whereof\b|\bterms\s+and\s+conditions\b|"
                       r"\bthe\s+parties\s+(?:agree|hereto)\b|\bgoverning\s+law\b",
    # Not "job description" itself: CVs mention it ("parsed job descriptions with NLP").
    "Job description": r"\bwe\s+are\s+(?:looking|hiring)\s+for\b|\babout\s+the\s+role\b|"
                       r"\bthe\s+ideal\s+candidate\b|\bwhat\s+you(?:'|’|\s+wi)ll\s+do\b|\bwhat\s+we\s+offer\b|"
                       r"\bhow\s+to\s+apply\b|\bequal\s+opportunity\s+employer\b|\byou\s+will\s+be\s+responsible\b|"
                       r"\bjob\s+type\s*:|\bemployment\s+type\s*:|\bapply\s+now\b|\bkey\s+requirements\b",
    "Company profile": r"\bcompany\s+profile\b|\babout\s+us\b|\bwhy\s+choose\s+us\b",
    "Company services": r"\bour\s+(?:services|clients|products|mission|vision)\b",
    "Bank statement": r"\baccount\s+statement\b|\bopening\s+balance\b|\bclosing\s+balance\b|\btransaction\s+(?:date|details)\b|"
                      r"\bifsc\b",
}.items()}
_SALUTATION = re.compile(r"^\s*(?:dear\b|to\s+whom\s+it\s+may\s+concern|respected\s+(?:sir|madam))", re.I | re.M)
_CLOSING = re.compile(r"\b(?:sincerely|yours\s+(?:faithfully|truly|sincerely)|best\s+regards|kind\s+regards|warm\s+regards|"
                      r"thank\s+you\s+for\s+(?:your\s+)?(?:time|consideration))\b", re.I)


@dataclass
class Detection:
    score: int
    band: str  # likely | possible | unlikely
    reasons: list[str] = field(default_factory=list)

    @property
    def is_cv(self) -> bool:
        return self.band != "unlikely"


def extension(filename: str) -> str:
    m = re.search(r"(\.[A-Za-z0-9]+)$", filename or "")
    return m.group(1).lower() if m else ""


def precheck(filename: str, size: int, max_bytes: int) -> str | None:
    """Reason to ignore an attachment before reading it, or None."""
    ext = extension(filename)
    if ext == ".doc":
        return "Legacy Word .doc files are not supported (PDF or DOCX only)"
    if ext not in CV_EXTENSIONS:
        return f"Not a PDF or Word document ({ext or 'no file extension'})"
    if size < MIN_BYTES:
        return "File is too small to be a CV"
    if size > max_bytes:
        return f"File is larger than the {max_bytes // (1024 * 1024)} MB limit"
    return None


def sender_skip_reason(from_address: str | None, own_address: str | None) -> str | None:
    addr = (from_address or "").lower()
    if own_address and addr == own_address.lower():
        return "Sent from the connected mailbox itself"
    local = addr.split("@", 1)[0]
    if local in ("mailer-daemon", "postmaster"):
        return "Delivery failure notice"
    return None


def heading_groups(text: str) -> list[str]:
    found: list[str] = []
    for raw in text.splitlines():
        line = _LINE_SUFFIX.sub("", _LINE_PREFIX.sub("", raw.strip())).strip()
        if not line or len(line) > 45:
            continue
        line = re.sub(r"\s+", " ", line)
        for name, rx in _HEADING_RE.items():
            if name not in found and rx.fullmatch(line):
                found.append(name)
                break
    return found


def _phone_found(text: str) -> bool:
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13 and not re.fullmatch(r"(?:19|20)\d{2}(?:19|20)\d{2}", digits[:8]):
            return True
    return False


def _band(score: int) -> str:
    return "likely" if score >= LIKELY else "possible" if score >= POSSIBLE else "unlikely"


def detect_cv(filename: str, text: str, page_count: int | None, subject: str = "", body: str = "") -> Detection:
    reasons: list[str] = []
    name = re.sub(r"[_\-.]+", " ", re.sub(r"\.[A-Za-z0-9]+$", "", filename or ""))
    cv_name = bool(_CV_NAME.search(name))
    neg_name = bool(_NEG_NAME.search(name))
    context = f"{subject}\n{body[:3000]}"
    cv_subject = bool(_SUBJECT_CV.search(context))
    neg_subject = bool(_SUBJECT_NEG.search(subject or ""))
    words = len(text.split())

    # Scanned document without a text layer: decide on the file name and e-mail only.
    if words < MIN_TEXT_WORDS:
        reasons.append("No readable text (scanned document)")
        score = (40 if cv_name else 0) + (30 if cv_subject else 0) - (35 if neg_name else 0) - (10 if neg_subject else 0)
        if cv_name:
            reasons.append("File name suggests a CV")
        if cv_subject:
            reasons.append("E-mail looks like a job application")
        if neg_name:
            reasons.append("File name suggests another document type")
        score = max(0, min(100, score))
        return Detection(score, _band(score), reasons)

    score = 0
    headings = heading_groups(text)
    if headings:
        score += min(5, len(headings)) * 8
        reasons.append("CV sections: " + ", ".join(headings[:6]))
    if len(headings) < 2:
        low = text.lower()
        kw = [k for k in ("experience", "education", "skills") if re.search(rf"\b{k}\b", low)]
        if kw:
            score += 4 * len(kw)
            reasons.append("Mentions " + ", ".join(kw))

    contact = []
    if _EMAIL.search(text):
        score += 8
        contact.append("e-mail")
    if _phone_found(text):
        score += 7
        contact.append("phone")
    if _PROFILE_URL.search(text):
        score += 5
        contact.append("LinkedIn/GitHub")
    if contact:
        reasons.append("Contact details: " + ", ".join(contact))

    ranges = len(_RANGE.findall(text))
    if ranges >= 3:
        score += 18
        reasons.append(f"{ranges} date ranges (work/education history)")
    elif ranges == 2:
        score += 12
        reasons.append(f"{ranges} date ranges (work/education history)")
    elif ranges == 1:
        score += 6
        reasons.append("1 date range")

    if 120 <= words <= 3500:
        score += 5
    if page_count is not None:
        if page_count <= 5:
            score += 5
        elif page_count > 15:
            score -= 40
            reasons.append(f"Very long document ({page_count} pages)")
        elif page_count > 8:
            score -= 20
            reasons.append(f"Long document ({page_count} pages)")

    if cv_name:
        score += 20
        reasons.append("File name suggests a CV")
    if neg_name:
        score -= 35
        reasons.append("File name suggests another document type")
    if cv_subject:
        score += 10
        reasons.append("E-mail looks like a job application")
    if neg_subject:
        score -= 10
        reasons.append("E-mail subject suggests another document type")

    negatives = [label for label, rx in _NEG_TEXT.items() if rx.search(text)]
    if negatives:
        score -= min(60, 12 * len(negatives))
        reasons.append("Non-CV wording: " + ", ".join(negatives))
    if len(headings) < 3 and _SALUTATION.search(text[:1500]) and _CLOSING.search(text):
        score -= 25
        reasons.append("Looks like a letter (cover letter)")

    score = max(0, min(100, score))
    return Detection(score, _band(score), reasons)
