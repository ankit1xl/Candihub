# featureos:global-header@1.0.0
"""Global search endpoints: the palette, the results page and the modules the caller can jump to.

Every endpoint needs a signed-in session; results, group totals and facet counts are filtered by the caller's role
on the server (app/services/search.py). Searching is limited to 30 requests per 10 seconds per user.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.security import DB, CurrentUser
from app.services import rate_limit, search
from app.services.search import SearchInputError

router = APIRouter(tags=["search"])


@router.get("/search/modules")
def search_modules(user: CurrentUser):
    """The "Jump to" chips: modules the caller can see."""
    return [{"module": p.module, "label": p.label, "icon": p.icon} for p in search.visible_modules(user)]


@router.get("/search/palette")
def search_palette(user: CurrentUser, db: DB, q: str = Query("", max_length=2000), module: str | None = Query(None, max_length=100),
                   perGroup: int = Query(3, ge=1, le=10)):  # noqa: N803 - the spec's parameter name
    rate_limit.enforce("search", user.id)
    try:
        return search.palette(db, user, q, module, perGroup)
    except SearchInputError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/search")
def search_results(
    user: CurrentUser, db: DB,
    q: str = Query("", max_length=2000),
    module: list[str] = Query([]),
    type: list[str] = Query([]),  # noqa: A002 - the spec's parameter name
    status: list[str] = Query([]),
    date: str = Query("", max_length=20),
    date_from: str | None = Query(None, alias="from", max_length=20),
    date_to: str | None = Query(None, alias="to", max_length=20),
    sort: str = Query("relevance", max_length=20),
    page: int = Query(1),
):
    rate_limit.enforce("search", user.id)
    try:
        filters = search.parse_filters(module, type, status, date, date_from, date_to, sort, page)
        return search.search_page(db, user, q, filters)
    except SearchInputError as exc:
        raise HTTPException(422, str(exc)) from None
