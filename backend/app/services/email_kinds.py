# featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10
"""Every kind of email Candihub sends to a person with an account (spec §3.2, §3.3, Appendix B).

* Ordinary kinds have a choice: Now, Summary or Off, per person (Settings: Email settings).
* Important kinds are always sent at once; the gate returns "send" for them before reading anything.
* Left out (no choice, sent as today): mail to people without an account (rejection emails to candidates, page speed
  alerts to typed-in addresses) and technical tests (outgoing mail server tests, test page speed alerts).

Keys are stable forever: choices are saved by key. Never rename one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Literal

if TYPE_CHECKING:
    from app.models import EmailPrefEvent, User

# keep-current: the first deploy changes nothing (everything Now). recommended: §0.6. A code constant, not a setting.
EMAIL_SUMMARY_DEFAULT_MODE: Literal["keep-current", "recommended"] = "keep-current"

IMMEDIATE, CONSOLIDATED, DISABLED = "IMMEDIATE", "CONSOLIDATED", "DISABLED"
ALL_CHOICES = (IMMEDIATE, CONSOLIDATED, DISABLED)
TOP_ADMIN = "super_admin"  # the deployment-wide role: owns "Default for everyone" and sees everyone's sent emails


@dataclass(frozen=True)
class Column:
    """One column of the summary table. ``key``: a key of the event's details, or "occurred_at" for the time."""

    label: str
    key: str


def _active(user: "User") -> bool:
    return bool(user.is_active)


def _everyone(user: "User") -> bool:
    return _active(user)


def _perf_people(user: "User") -> bool:
    return _active(user) and user.role in ("super_admin", "developer")


@dataclass(frozen=True)
class EmailKind:
    key: str
    name: str
    description: str
    group: str
    title: str  # "Page speed" → "Page speed Summary"
    receivable: Callable[["User"], bool]
    important: bool = False
    allowed: tuple[str, ...] = ALL_CHOICES
    recommended: Literal["NOW", "SUMMARY"] = "SUMMARY"
    unique_by: Literal["person", "record"] = "person"
    unique_label: str = "people"  # "Unique people" / "Unique pages"
    record_label: str = "record"
    columns: tuple[Column, ...] = field(default_factory=tuple)
    # Who may still see one stored event when a summary is built or opened (spec §8.5 step 4, §17).
    can_see: Callable[["User", "EmailPrefEvent"], bool] | None = None

    def visible_to(self, user: "User", event: "EmailPrefEvent") -> bool:
        if not self.receivable(user):
            return False
        return True if self.can_see is None else self.can_see(user, event)


def _own_sign_in(user: "User", event: "EmailPrefEvent") -> bool:
    return event.actor_user_id == user.id


CATALOGUE: tuple[EmailKind, ...] = (
    # ---- important: always sent at once (§3.3)
    EmailKind(
        key="auth.sign_in_code", name="Sign-in codes", group="Your account", title="Sign-in codes",
        description="The code that signs you in without your password",
        receivable=_everyone, important=True,
    ),
    EmailKind(
        key="export.ready", name="Export download links", group="Your work", title="Export links",
        description="The link to a large export, which works for 24 hours",
        receivable=_everyone, important=True,
    ),
    # ---- ordinary: Now, Summary or Off
    EmailKind(
        key="auth.code_sign_in", name="Sign-ins with an email code", group="Your account", title="Code sign-ins",
        description="When your account is signed in to with a code sent to this address, instead of the password",
        receivable=_everyone, recommended="NOW", unique_by="person", unique_label="people",
        columns=(Column("Signed in", "occurred_at"),),
        can_see=_own_sign_in,
    ),
    EmailKind(
        key="perf.alert", name="Page speed alerts", group="Page performance", title="Page speed",
        description="When a page is slow for a company, gets slower, or is fast again",
        receivable=_perf_people, recommended="NOW", unique_by="record", unique_label="pages", record_label="page",
        columns=(Column("Alert", "alert"), Column("Page", "page"), Column("Company", "company"),
                 Column("Slowest 5 of 100", "p95"), Column("Started", "occurred_at")),
    ),
)

KINDS: dict[str, EmailKind] = {k.key: k for k in CATALOGUE}

# Sends that are not in the module, with the reason (§3.2). The "nothing missed" test reads this list.
LEFT_OUT: dict[str, str] = {
    "smtp.test": "Technical test: Settings → Outgoing email → Send a test email",
    "perf.test": "Technical test: the sample alert from Page performance → Settings & Recipients",
    "perf.alert.address": "Page speed alerts to typed-in addresses that are not an account",
    "rejection.candidate": "Rejection emails go to candidates, who have no account (sent through the company's Gmail)",
    # featureos:scheduled-reports-module@1.0.10 (mailer.send_report)
    "report.recipient": "Scheduled reports go to the addresses typed into each report, each email with its own stop link",
}


def get(key: str | None) -> EmailKind | None:
    return KINDS.get(key) if key else None


def ordinary(user: "User") -> list[EmailKind]:
    """The kinds with a choice that this person can receive today, in catalogue order."""
    return [k for k in CATALOGUE if not k.important and k.receivable(user)]


def important(user: "User") -> list[EmailKind]:
    return [k for k in CATALOGUE if k.important and k.receivable(user)]


def every_ordinary() -> list[EmailKind]:
    """For "Default for everyone": every kind with a choice, whoever receives it."""
    return [k for k in CATALOGUE if not k.important]


def recommended_delivery(kind: EmailKind) -> str:
    return IMMEDIATE if kind.recommended == "NOW" else CONSOLIDATED


def mode_delivery(kind: EmailKind) -> str:
    """Step 3 of §11: what applies when neither the person nor the default has a row."""
    return IMMEDIATE if EMAIL_SUMMARY_DEFAULT_MODE == "keep-current" else recommended_delivery(kind)


def describe(kind: EmailKind) -> dict[str, Any]:
    return {"key": kind.key, "name": kind.name, "description": kind.description, "group": kind.group,
            "allowed": list(kind.allowed), "recommended": recommended_delivery(kind), "offForEveryone": False}
