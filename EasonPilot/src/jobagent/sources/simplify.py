"""SimplifyJobs internships, read from the repo's structured listings.json."""
from __future__ import annotations

from .. import http
from ..models import NO_TERM, Posting


def parse(listings: list[dict], categories: list[str], term: str, unlabelled: bool = False) -> list[Posting]:
    """unlabelled: also keep entries whose term is "N/A"."""
    out = []
    for x in listings:
        if not x.get("is_visible", True):
            continue
        terms = x.get("terms") or [NO_TERM]
        if term not in terms and not (unlabelled and terms == [NO_TERM]):
            continue
        if x.get("category") not in categories:
            continue
        out.append(Posting(
            source="Simplify",
            company=(x.get("company_name") or "").strip(),
            title=(x.get("title") or "").strip(),
            url=x["url"],
            locations=x.get("locations") or [],
            category=x.get("category") or "",
            date_posted=int(x.get("date_posted") or 0),
            active=bool(x.get("active")),
            sponsorship=x.get("sponsorship") or "",
            degrees=x.get("degrees") or [],
            terms=terms,
        ))
    return out


def fetch(cfg: dict, term: str) -> list[Posting]:
    return parse(http.get_json(cfg["url"]), cfg["categories"], term, cfg.get("include_unlabelled", False))
