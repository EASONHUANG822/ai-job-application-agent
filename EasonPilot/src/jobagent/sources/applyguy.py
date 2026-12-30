"""Apply Guy's internship list (https://github.com/ApplyGuy/2027-Internships), read from the repo's data/internships.json.

US software and product internships, open ones only. "listingUrl" is the employer's page; "url" is Apply Guy's own."""
from __future__ import annotations

import html
import re

from .. import http
from ..models import NO_TERM, Posting
from .coawp import _epoch

_CATEGORY = {"Software Engineering": "Software", "Product": "Product"}
_OTHER_SEASON = re.compile(r"(?i)spring|winter|fall|autumn|co-?op|apprentice")


def parse(data: dict, term: str) -> list[Posting]:
    out = []
    for x in data["jobs"]:
        season = (x.get("season") or "").strip()
        if not x.get("listingUrl") or _OTHER_SEASON.search(season) or (re.search(r"summer\s*20\d\d", season, re.I) and season.lower() != term.lower()):
            continue
        out.append(Posting(
            source="ApplyGuy",
            company=html.unescape(x.get("company") or "").strip(),
            title=html.unescape(x.get("title") or "").strip(),
            url=x["listingUrl"],
            locations=[p.strip() for p in (x.get("location") or "").split(";") if p.strip()],
            category=_CATEGORY.get(x.get("category") or "", ""),
            date_posted=_epoch(x.get("posted")),
            terms=[term] if season.lower() == term.lower() else [NO_TERM],  # "Not specified", "2027", "Summer": the JD decides
        ))
    if not out:
        raise ValueError("ApplyGuy 名单里没有读到岗位，文件结构可能变了")
    return out


def fetch(cfg: dict, term: str) -> list[Posting]:
    return parse(http.get_json(cfg["url"]), term)
