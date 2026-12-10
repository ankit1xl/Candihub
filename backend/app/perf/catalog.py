# featureos:page-performance@1.2.0
"""The pages that are measured: the company pages of the app, by route pattern (as the frontend's router has them).

A page is keyed by its path pattern only: ``/candidates/227`` is stored as ``/candidates/:id`` (no record ids), and
``?tab=`` switches inside a page are not new opens. The browser sends the pattern; the server accepts only patterns
listed here, so nothing else can ever be stored. The super admin's own pages are not measured (they belong to no
company), and neither is the read-only company view or the sign-in screens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

KINDS = ("dashboard", "list", "detail", "report", "form", "settings", "other")
KIND_LABEL = {"dashboard": "Dashboard", "list": "List", "detail": "Detail", "report": "Report", "form": "Form",
              "settings": "Settings", "other": "Other"}


@dataclass(frozen=True)
class Page:
    route: str
    name: str
    kind: str


PAGES: tuple[Page, ...] = (
    Page("/dashboard", "Dashboard", "dashboard"),
    Page("/upload", "Upload CVs", "form"),
    Page("/pipeline", "Pipeline", "list"),
    Page("/candidates", "Candidates", "list"),
    Page("/candidates/:id", "Candidate profile", "detail"),
    Page("/compare", "Candidate comparison", "report"),
    Page("/jobs", "Jobs & matching", "list"),
    Page("/jobs/:id", "Job", "detail"),
    Page("/jobs/:id/match", "Job matches", "report"),
    Page("/processing", "Processing center", "list"),
    Page("/search", "Search results", "list"),
    Page("/notifications", "Notifications", "list"),
    Page("/exports/:id", "Export download", "other"),
    Page("/settings", "Settings", "settings"),
)
BY_ROUTE = {p.route: p for p in PAGES}

# An API path as the browser reports it: ids already replaced by ":id", no query string.
API_PATH = re.compile(r"^/api(/[A-Za-z0-9:_.-]{1,60}){0,8}$")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def known(route: str) -> bool:
    return route in BY_ROUTE
