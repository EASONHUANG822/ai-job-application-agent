"""Notify's internship lists (https://github.com/notify-careers): one README table per field, employer links."""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone

from .. import http
from ..models import Posting

_LINK = re.compile(r"\]\((https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)")  # the URL itself may contain (parentheses)
_COLUMNS = ["Company", "Role", "Location", "Apply", "Date Posted"]
_SECTION_CATEGORY = ((re.compile(r"(?i)quant"), "Quant"), (re.compile(r"(?i)financ|account"), "Finance"),
                     (re.compile(r"(?i)\bai\b|\bml\b|data"), "AI/ML/Data"), (re.compile(r"(?i)software|tech"), "Software"),
                     (re.compile(r"(?i)product"), "Product"))


def _epoch(cell: str, now: float) -> int:
    """"Dec 21" has no year: take the latest one that isn't in the future (a day of slack for time zones)."""
    year = datetime.fromtimestamp(now, timezone.utc).year
    for y in (year, year - 1):
        try:
            t = datetime.strptime(f"{cell} {y}", "%b %d %Y").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        if t <= now + 86400:
            return int(t)
    return 0


def parse(md: str, term: str, now: float | None = None) -> list[Posting]:
    now = time.time() if now is None else now
    title = next((ln for ln in md.splitlines() if ln.startswith("# ")), "")
    if term.lower() not in title.lower():  # last year's URL would otherwise label every row with this term
        raise ValueError(f"Notify 列表的标题是 {title!r}，不是 {term}；请检查 settings.yaml 里的链接")
    out, category, company, header = [], "Business", "", False
    for line in md.splitlines():
        if line.startswith("## "):
            category = next((c for pat, c in _SECTION_CATEGORY if pat.search(line)), "Business")
        if not line.startswith("|"):
            header = False
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if cells == _COLUMNS:
            header = True
            continue
        if not header or len(cells) != len(_COLUMNS) or not (link := _LINK.search(cells[3])):
            continue
        if "↳" not in cells[0]:  # ↳: same company as the row above
            company = html.unescape(cells[0].replace("**", "")).strip()
        out.append(Posting(
            source="Notify", company=company, title=html.unescape(cells[1]), url=html.unescape(link.group(1)),
            locations=[x.strip() for x in html.unescape(cells[2]).split("·") if x.strip()], category=category,
            date_posted=_epoch(cells[4], now), terms=[term],
        ))
    if not out:
        raise ValueError("Notify README 里没有读到岗位，页面结构可能变了")
    return out


def fetch(cfg: dict, term: str) -> list[Posting]:
    return [p for url in cfg["urls"] for p in parse(http.get_text(url), term)]
