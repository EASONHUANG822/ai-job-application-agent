"""Fetch job-description text (and, where exposed, application questions) without a browser.

Each ATS gets the public JSON endpoint that its own job pages use; anything else falls back to
JSON-LD or the visible text of the server-rendered page.
"""
from __future__ import annotations

import html as htmllib
import json
import re
import threading
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import requests
from bs4 import BeautifulSoup

from . import http
from .history import company_key

MIN_TEXT = 400  # shorter than this means we only got a JS shell


@dataclass
class JobDetail:
    text: str
    via: str                              # which fetcher produced it
    questions: list[dict] | None = None   # Greenhouse application questions
    location: str = ""
    title: str = ""                       # title and company: only needed by `jobagent add`
    company: str = ""


def html_to_text(fragment: str) -> str:
    soup = BeautifulSoup(fragment or "", "html.parser")
    text = soup.get_text("\n")
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _is_404(e: Exception) -> bool:
    return isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code == 404


def _is_refused(e: Exception) -> bool:
    """Not found, or the site declined the request: don't retry, the browser phase reads it instead."""
    return isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code in (401, 403, 404, 410)


# ------------------------------------------------------------------ Greenhouse

_gh_board_by_host: dict[str, str] = {}
_gh_lock = threading.Lock()


def _gh_board_guesses(host: str, company: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", company.lower())
    labels = [x for x in host.lower().split(".") if x not in {"www", "careers", "jobs", "job", "com", "io", "co", "net", "org"}]
    guesses = ["".join(words), *(words[:1]), *labels]
    seen, out = set(), []
    for g in guesses:
        if g and g not in seen:
            seen.add(g)
            out.append(g)
    return out


def _greenhouse(url: str, company: str) -> JobDetail | None:
    p = urlsplit(url)
    qs = dict(parse_qsl(p.query))
    m = re.search(r"greenhouse\.io/([\w-]+)/jobs/(\d+)", url)
    if m and m.group(1) != "embed":
        boards, jid = [m.group(1)], m.group(2)
    else:
        jid = qs.get("gh_jid") or qs.get("token")
        if not jid:
            return None
        with _gh_lock:
            known = _gh_board_by_host.get(p.netloc)
        boards = [qs["for"]] if "for" in qs else ([known] if known else _gh_board_guesses(p.netloc, company))
    for board in boards:
        try:
            data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}?questions=true")
        except requests.HTTPError as e:
            if _is_404(e):
                continue
            raise
        with _gh_lock:
            _gh_board_by_host[p.netloc] = board
        return JobDetail(
            text=html_to_text(htmllib.unescape(data.get("content", ""))),
            via=f"greenhouse:{board}",
            questions=data.get("questions") or [],
            location=(data.get("location") or {}).get("name", ""),
            title=(data.get("title") or "").strip(), company=(data.get("company_name") or "").strip(),
        )
    return None


def greenhouse_gone(url: str, company: str) -> bool:
    """A posting known by its employer's own page ("…?gh_jid=7982648") that the employer's Greenhouse list doesn't have any more. It has to be the
    list behind this very site: others on it stand at the same address. False also when no such list is found."""
    p = urlsplit(url)
    host = (p.hostname or "").removeprefix("www.")
    jid, sure = dict(parse_qsl(p.query)).get("gh_jid"), False
    if not jid or host.endswith("greenhouse.io"):
        return False
    for board in _gh_board_guesses(p.netloc, company):
        try:
            jobs = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")["jobs"]
        except requests.HTTPError as e:
            if _is_404(e):
                continue
            raise
        if any(str(j["id"]) == jid for j in jobs):
            return False
        sure = sure or any((urlsplit(j.get("absolute_url") or "").hostname or "").removeprefix("www.") == host for j in jobs)
    return sure


# ------------------------------------------------------------------ Lever / Ashby

def _slug_name(slug: str) -> str:
    """Their APIs give no company name, only the board's: "acme-robotics" → "Acme Robotics"."""
    name = unquote(slug)
    return re.sub(r"[-_]+", " ", name).title() if name.islower() else name


def _lever(url: str, company: str) -> JobDetail | None:
    m = re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", url)
    if not m:
        return None
    d = http.get_json(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}")
    parts = [d.get("descriptionPlain", "")]
    for lst in d.get("lists", []):
        parts.append(lst.get("text", ""))
        parts.append(html_to_text(lst.get("content", "")))
    parts.append(d.get("additionalPlain", ""))
    return JobDetail(text="\n".join(x for x in parts if x), via="lever",
                     location=(d.get("categories") or {}).get("location", ""),
                     title=d.get("text") or "", company=_slug_name(m.group(1)))


_ashby_boards: dict[str, list[dict]] = {}
_ashby_lock = threading.Lock()


def _ashby(url: str, company: str) -> JobDetail | None:
    m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url)
    if not m:
        return None
    org, jid = m.group(1), m.group(2)
    with _ashby_lock:
        jobs = _ashby_boards.get(org)
    if jobs is None:
        jobs = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(org)}").get("jobs", [])
        with _ashby_lock:
            _ashby_boards[org] = jobs
    job = next((j for j in jobs if j.get("id") == jid), None)
    if not job:
        return None
    return JobDetail(text=job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml", "")),
                     via="ashby", location=job.get("location", ""),
                     title=(job.get("title") or "").strip(), company=_slug_name(org))


# ------------------------------------------------------------------ Workday

def _workday(url: str, company: str) -> JobDetail | None:
    p = urlsplit(url)
    segs = [s for s in p.path.split("/") if s]
    if segs and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segs[0]):
        segs = segs[1:]
    if "myworkdaysite.com" in p.netloc and segs[:1] == ["recruiting"]:
        tenant, segs = segs[1], segs[2:]
    else:
        tenant = p.netloc.split(".")[0]
    if "job" not in segs or segs.index("job") == 0:
        return None
    i = segs.index("job")
    site, rest = segs[i - 1], [s for s in segs[i + 1:] if s != "apply"]
    path = f"/{site}/job/{'/'.join(rest)}"
    try:
        d = http.get_json(f"https://{p.netloc}/wday/cxs/{tenant}{path}")
    except requests.HTTPError:
        if "-" not in tenant:
            raise
        # the host says osv-edf, the tenant is osv_edf
        d = http.get_json(f"https://{p.netloc}/wday/cxs/{tenant.replace('-', '_')}{path}")
    info = d.get("jobPostingInfo") or {}
    return JobDetail(text=html_to_text(info.get("jobDescription", "")), via="workday",
                     location=info.get("location", ""), title=info.get("title") or "",
                     company=(d.get("hiringOrganization") or {}).get("name") or "")


# ------------------------------------------------------------------ SmartRecruiters / Oracle

def _smartrecruiters(url: str, company: str) -> JobDetail | None:
    m = re.search(r"smartrecruiters\.com/([^/]+)/(\d+)", url)
    if not m:
        return None
    d = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}")
    sections = (d.get("jobAd") or {}).get("sections") or {}
    text = "\n".join(html_to_text(s.get("text", "")) for s in sections.values() if isinstance(s, dict))
    loc = d.get("location") or {}
    return JobDetail(text=text, via="smartrecruiters",
                     location=", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x),
                     title=d.get("name") or "", company=(d.get("company") or {}).get("name") or "")


def _oracle(url: str, company: str) -> JobDetail | None:
    m = re.search(r"https://([^/]+)/hcmUI/CandidateExperience/[^/]+/sites/([^/]+)/job/(\d+)", url)
    if not m:
        return None
    host, site, jid = m.groups()
    api = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
           f"?expand=all&onlyData=true&finder=ById;Id=%22{jid}%22,siteNumber={site}")
    items = http.get_json(api).get("items") or []
    if not items:
        return None
    it = items[0]
    keys = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
    return JobDetail(text="\n".join(html_to_text(it.get(k) or "") for k in keys), via="oracle",
                     location=it.get("PrimaryLocation", ""), title=it.get("Title") or "")


# ------------------------------------------------------------------ Workable / BambooHR / an employer
# Their job pages are JavaScript shells: the generic reader got 5–70 characters (Bask and an employer on Workable,
# an employer on BambooHR, Rivet on an employer, 2026-11). Each page loads the JD from a public JSON endpoint.

def _join_place(*parts) -> str:
    return ", ".join(p for p in parts if p)


def _workable(url: str, company: str) -> JobDetail | None:
    m = re.search(r"apply\.workable\.com/([\w-]+)/j/([A-Za-z0-9]+)", url)
    if not m:
        return None
    d = http.get_json(f"https://apply.workable.com/api/v2/accounts/{m.group(1)}/jobs/{m.group(2)}")
    loc = d.get("location") or {}
    place = _join_place(loc.get("city"), loc.get("region"), loc.get("country"))
    if d.get("remote") or d.get("workplace") == "remote":
        place = f"Remote ({place})" if place else "Remote"
    text = "\n".join(html_to_text(d.get(k) or "") for k in ("description", "requirements", "benefits"))
    return JobDetail(text=text, via="workable", location=place)


def _bamboohr(url: str, company: str) -> JobDetail | None:
    m = re.search(r"https?://([\w-]+)\.bamboohr\.com/careers/(\d+)", url)
    if not m:
        return None
    d = (http.get_json(f"https://{m.group(1)}.bamboohr.com/careers/{m.group(2)}/detail").get("result") or {})
    job = d.get("jobOpening") or {}
    loc = job.get("location") or {}
    place = _join_place(loc.get("city"), loc.get("state"), loc.get("addressCountry"))
    if str(job.get("locationType")) == "1":  # BambooHR: 0 on-site, 1 remote, 2 hybrid
        place = f"Remote ({place})" if place else "Remote"
    return JobDetail(text=html_to_text(job.get("description") or ""), via="bamboohr", location=place)


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _dover(url: str, company: str) -> JobDetail | None:
    m = _UUID.search(urlsplit(url).path)
    if not m:
        return None
    # app.dover.io/apply/job/<id> redirects to jobs.dover.com/job/<id>, whose script reads this endpoint
    d = http.get_json(f"https://app.dover.com/api/v1/inbound/application-portal-job/{m.group(0)}")
    places = []
    for loc in d.get("locations") or []:
        name = (loc.get("location_option") or {}).get("display_name") or ""
        places.append(f"Remote ({name})" if loc.get("location_type") == "REMOTE" else name)
    text = html_to_text(d.get("user_provided_description") or "")
    if isinstance(d.get("visa_support"), bool):  # shown on the an employer page as a separate field, not in the text
        text += f"\nVisa sponsorship offered: {'yes' if d['visa_support'] else 'no'}"
    return JobDetail(text=text, via="dover", location="; ".join(p for p in places if p))


# ------------------------------------------------------------------ public copy (freehire.me)

FREEHIRE = "https://freehire.me/api/v1"  # free public API for personal use, no key; its guests get 300 requests a minute
_GENERIC = re.compile(r"careers?|jobs?|boards?|www\d*|campus|americas|apply|external|global|us|eu|com|net|org|io|co|ai|edu|icims|jibeapply|"
                      r"greenhouse|lever|ashbyhq|myworkday\w*|oraclecloud|successfactors|smartrecruiters|rippling|ats|gem|fa|ocs|wd\d+|\w\w\d")
_UUID_OR_NUMBER = re.compile(_UUID.pattern + r"|(?<![\w%])[A-Za-z]{0,4}[-_]?\d{4,}(?![\w%])")


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _posting_key(link: str) -> tuple[frozenset[str], str] | None:
    """(words that name the employer's site, requisition number): what a copy must share with our link to be the same
    posting. Reads our links (any system) and the copies' own ids ("bocusa:4081", "careers.sig.com:10820",
    "acme.wd1.myworkdayjobs.com/Careers:/job/Boston/Analyst_R123", "careers.acme.com:ACMEUSR123EXTERNALENUS")."""
    if "://" not in link and (m := re.fullmatch(r"([^:/]*):([^:/]+)", link)):
        site, number = m.groups()
    else:
        p = urlsplit(link if "://" in link else f"https://{link.replace(':/job/', '/job/')}")
        site, path = p.netloc.lower(), re.sub(r"/(apply|job|login)/?$", "", unquote(p.path).rstrip("/"))
        if ".myworkday" in site:
            if not (m := re.search(r"_([^/_]*\d[^/_]*)$", path)):
                return None
            number = re.sub(r"-\d{1,2}$", "", m.group(1))  # R123-1: R123 posted again
            site = path.split("/")[2] if "myworkdaysite" in site and path.startswith("/recruiting/") else site.split(".")[0]
        else:
            query = dict(parse_qsl(p.query))
            asked = query.get("gh_jid") or query.get("jobId") or query.get("token")
            if not asked and not (found := _UUID_OR_NUMBER.findall(re.sub(r"/job/[^/]*%20[^/]*", "", path))):
                return None
            number = asked or found[-1]
            if m := re.search(r"greenhouse\.io/([\w-]+)/jobs|(?:lever\.co|ashbyhq\.com|rippling\.com|gem\.com)/([^/]+)/", link):
                site = m.group(1) or m.group(2)
            site += "." + query.get("company", "")
    words = frozenset(w for w in re.split(r"[^a-z0-9]+", site.lower()) if len(w) > 1 and not _GENERIC.fullmatch(w) and "career" not in w)
    return (words, _plain(number)) if any(c.isdigit() for c in number) else None


def _same_name(a: str, b: str) -> bool:
    a, b = (_plain(company_key(x)) for x in (a, b))
    return bool(a and b) and (a == b or min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a)))


def _same_employer(ours: tuple, company: str, copy: dict) -> bool:
    theirs = _posting_key(str(copy.get("external_id") or ""))
    return bool(theirs and ours[0] & theirs[0]) or _same_name(company, copy.get("company") or "")


def _is_copy(ours: tuple, company: str, copy: dict) -> bool:
    """The same requisition number at the same employer. Phenom sites wrap the number: BHABHAGBJR101602EXTERNALENGB."""
    for link in (str(copy.get(k) or "") for k in ("external_id", "source_url", "url")):
        theirs = _posting_key(link) if link else None
        if theirs and (theirs[1] == ours[1] or re.fullmatch(rf".*(?<!\d){re.escape(ours[1])}external\w*", theirs[1])):
            if ours[0] & theirs[0] or _same_name(company, copy.get("company") or ""):
                return True
    return False


def _title_of(url: str, title: str) -> str:
    if not title:  # the link spells the title: …/2027-Risk-Analyst_R123, /jobs/4081/risk-analyst/job
        words = re.sub(r"_[^/_]*$", "", unquote(urlsplit(url).path).rstrip("/").removesuffix("/apply").removesuffix("/job"))
        title = words.rsplit("/", 1)[-1].replace("XMLNAME-", "")
    return re.sub(r"\W+", " ", title).strip()


def _title_words(title: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", title.lower())) - {"intern", "internship", "summer", "the", "and", "for", "program", "xmlname"}


def _freehire(path: str, **params) -> list[dict]:
    return http.get_public_json(FREEHIRE + path, params=params).get("data") or []


def _copy_detail(j: dict) -> JobDetail | None:
    text = html_to_text(j.get("description") or "")
    if len(text) < MIN_TEXT or j.get("closed_at"):
        return None
    return JobDetail(text=text, via="freehire", location=j.get("location") or "", title=j.get("title") or "", company=j.get("company") or "")


_slugs: dict[str, list[str]] = {}      # company → its names on freehire
_closed: dict[str, list[dict]] = {}    # one of those → the postings it took down lately


def _slugs_of(ours: tuple, company: str, hits: list[dict]) -> list[str]:
    found = list(dict.fromkeys(j["company_slug"] for j in hits if j.get("company_slug") and _same_employer(ours, company, j)))
    if company and company not in _slugs:
        _slugs[company] = [c["slug"] for c in _freehire("/companies", q=company, limit=10) if c.get("slug") and _same_name(company, c.get("name") or "")]
    return list(dict.fromkeys(found + _slugs.get(company, [])))[:3]


def public_copy(url: str, company: str, title: str = "") -> JobDetail | None:
    """The same posting on freehire.me, a job board with a public API. For sites that won't be read by a program: Workday
    answered every request with a bot check, and iCIMS was down for days. Only a copy
    that names the same employer and requisition number counts, and only while it is listed as open. Three places to look:
    the search, the employer's own list there, and the other cities folded under one card."""
    if not (ours := _posting_key(url)):
        return None
    title = _title_of(url, title)
    ask = lambda **kw: _freehire("/agent/jobs/search", description_format="text", **kw)  # noqa: E731
    hits = ask(q=f"{title} {company}".strip(), limit=30)
    if found := next((d for j in hits if _is_copy(ours, company, j) and (d := _copy_detail(j))), None):
        return found
    for slug in _slugs_of(ours, company, hits):
        more = ask(q=title, company_slug=slug, limit=50)
        if found := next((d for j in more if _is_copy(ours, company, j) and (d := _copy_detail(j))), None):
            return found
        hits += more
    want, place, seen = _title_words(title), _plain(unquote(url)), set()
    alike = [j for j in hits if j.get("public_slug") and _same_employer(ours, company, j) and len(want & _title_words(j.get("title") or "")) >= max(1, 0.6 * len(want))]
    for j in alike:
        if j["public_slug"] in seen or len(seen) > 40:
            continue
        cities = [c for c in _freehire(f"/jobs/{quote(j['public_slug'])}/copies", limit=100) if c.get("public_slug")]
        cities.sort(key=lambda c: _plain((c.get("location") or "-").split(",")[0]) not in place)  # ours names its city: that one first
        for c in cities[:12]:
            if c["public_slug"] in seen or c["public_slug"] == j["public_slug"]:
                continue
            seen.add(c["public_slug"])
            one = http.get_public_json(f"{FREEHIRE}/jobs/{quote(c['public_slug'])}").get("data") or {}
            if _is_copy(ours, company, one) and (d := _copy_detail(one)):
                return d
        seen.add(j["public_slug"])
    return None


def copy_closed(url: str, company: str, title: str = "") -> tuple[str, JobDetail | None]:
    """, or ("", None). Ask only after public_copy
    found no open one. No proof that it is gone: of four such postings two were still marked open in the GitHub list, and
    many went on the same two days, as if the board couldn't read the sites either."""
    if not (ours := _posting_key(url)):
        return "", None
    for slug in _slugs_of(ours, company, []) or _slugs_of(ours, company, _freehire("/agent/jobs/search", q=f"{_title_of(url, title)} {company}".strip(), limit=30)):
        if slug not in _closed:
            gone = []
            for page in range(5):
                part = _freehire(f"/companies/{quote(slug)}/closed-jobs", limit=100, offset=100 * page)
                gone += [{k: j.get(k) for k in ("external_id", "source_url", "url", "company", "title", "location", "description", "closed_at")} for j in part]
                if len(part) < 100:
                    break
            _closed[slug] = gone  # only when complete: other threads read it too
        if j := next((j for j in _closed[slug] if j["closed_at"] and _is_copy(ours, company, j)), None):
            return j["closed_at"][:10], _copy_detail({**j, "closed_at": None})
    return "", None


# ------------------------------------------------------------------ generic page

def _generic(url: str, company: str) -> JobDetail | None:
    page = http.get_text(url, allow_redirects=True)
    soup = BeautifulSoup(page, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting" and it.get("description"):
                org = it.get("hiringOrganization")
                return JobDetail(text=html_to_text(it["description"]), via="json-ld", title=html_to_text(str(it.get("title") or "")),
                                 company=str(org.get("name") or "") if isinstance(org, dict) else str(org or ""))
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    text = html_to_text(str(soup))
    return JobDetail(text=text, via="page") if len(text) >= MIN_TEXT else None


_FETCHERS = {
    "greenhouse": _greenhouse,
    "lever": _lever,
    "ashby": _ashby,
    "workday": _workday,
    "smartrecruiters": _smartrecruiters,
    "oracle": _oracle,
}
# Sites detected as "other" (the apply step treats them generically), recognised here by host
_HOST_FETCHERS = (
    (re.compile(r"(^|\.)workable\.com$"), _workable),
    (re.compile(r"\.bamboohr\.com$"), _bamboohr),
    (re.compile(r"(^|\.)dover\.(io|com)$"), _dover),
)


def _fetcher_for(url: str, ats: str):
    if ats in _FETCHERS:
        return _FETCHERS[ats]
    host = urlsplit(url).netloc.lower()
    return next((f for pat, f in _HOST_FETCHERS if pat.search(host)), None)


def fetch_detail(url: str, ats: str, company: str) -> JobDetail | None:
    """Return the JD, or None if it can't be read without a browser. Network errors propagate."""
    try:
        return _fetch_detail(url, ats, company)
    except requests.ConnectionError:  # iCIMS was down for days (2026-12)
        try:
            copy = public_copy(url, company)
        except (requests.RequestException, http.RateLimited, ValueError):
            copy = None
        if copy is None:
            raise
        return copy


def _fetch_detail(url: str, ats: str, company: str) -> JobDetail | None:
    if ats == "workday":  # a copy first: the site itself puts a bot check in front of programs
        try:
            if (copy := public_copy(url, company)):
                return copy
        except (requests.RequestException, http.RateLimited, ValueError):
            pass  # the board is down or busy: ask the employer's site
    fetcher = _fetcher_for(url, ats)
    detail = None
    if fetcher:
        try:
            detail = fetcher(url, company)
        except requests.HTTPError as e:
            if not _is_refused(e):
                raise
    if detail is None or len(detail.text) < MIN_TEXT:
        try:
            detail = _generic(url, company) or detail
        except requests.HTTPError as e:
            if not _is_refused(e):
                raise
    if detail is None or len(detail.text) < MIN_TEXT:
        return None
    return detail
