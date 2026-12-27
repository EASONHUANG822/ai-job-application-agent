"""CoAwp's internship lists (CC BY 4.0, https://github.com/coawp-com), read from the repo's listings.json.

They cover every field, so settings.yaml picks the categories; the list holds open roles only."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .. import http
from ..models import NO_TERM, Posting

# CoAwp category → the category names the rest of the program uses (resume choice, applications.csv)
_CATEGORY = {"data_analytics": "AI/ML/Data", "ai_ml": "AI/ML/Data", "software_engineering": "Software",
             "quantitative_finance": "Quant", "product_project": "Product", "consulting_strategy": "Business",
             "business_operations": "Business", "marketing_communications": "Business"}
_FIELD = {"finance": "Finance", "insurance": "Finance", "business": "Business", "software": "Software"}


def _epoch(day: str | None) -> int:
    try:
        return int(datetime.strptime(day or "", "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return 0


def parse(listings: list[dict], categories: list[str], term: str) -> list[Posting]:
    out = []
    for x in listings:
        if x.get("type") != "internship" or x.get("category") not in categories or not x.get("apply_url"):
            continue
        terms = x.get("terms") or [NO_TERM]
        if term not in terms and terms != [NO_TERM]:
            continue
        out.append(Posting(
            source="CoAwp",
            # "Acme (first.com)": without the note, it is recognised as the company other lists name
            company=re.sub(r"\s*\([^()]*\)$", "", (x.get("company") or "").strip()),
            title=(x.get("title") or "").strip(),
            url=x["apply_url"],
            locations=x.get("locations") or [],
            category=_CATEGORY.get(x["category"]) or _FIELD.get(x.get("field") or "", ""),
            date_posted=_epoch(x.get("posted")),
            terms=terms,
        ))
    return out


def fetch(cfg: dict, term: str) -> list[Posting]:
    return parse(http.get_json(cfg["url"]), cfg["categories"], term)
