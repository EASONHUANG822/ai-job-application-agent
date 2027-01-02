"""Deterministic rules: URL identity, ATS detection, hard filters, resume choice."""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import Posting

AI_CATEGORIES = {"AI/ML/Data", "Data Science, AI & Machine Learning"}
BUSINESS_CATEGORIES = {"Finance", "Business", "Product"}

# ---------------------------------------------------------------- URL identity

_TRACKING = re.compile(r"^(utm_\w+|ref|gh_src)$", re.I)


_TEST_SITE = re.compile(r"(?i)^(https?://[\w-]+?)-(?:test|dev)\d*(?=[.-][\w.-]*(?<=\.)oraclecloud\.com(?:[:/?#]|$))")


def real_site(url: str) -> str:
    """The employer's own site for a link to its Oracle test site (ejko-dev5.fa.us2.oraclecloud.com): a web search and CoAwp gave
    23 of those, and what is sent there never reaches the employer."""
    return _TEST_SITE.sub(r"\1", url.strip())


def jazzhr_page(url: str) -> str:
    """JazzHR draws the same posting in two ways, with the same questions: /apply/jobs/details/<code> in the old one, /apply/<code> in the new one.
    The one application that went in was sent from the new one; the old one gave Cicero's back twice as if no resume had been
    attached, though it was the very file Viking took. Why isn't known. The address on file stays as it is: the job's id hangs on it."""
    return re.sub(r"(?i)(//[\w-]+\.applytojob\.com/apply/)jobs/details/(?=\w)", r"\1", url)


def normalize_url(url: str) -> str:
    p = urlsplit(real_site(url))
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)]
    path = re.sub(r"/(apply|application)/?$", "", p.path).rstrip("/")
    return urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), path, urlencode(query), ""))


def canonical_key(url: str) -> str:
    """Stable identity for a posting, so the same job from two lists collapses to one row."""
    u = normalize_url(url)
    p = urlsplit(u)
    qs = dict(parse_qsl(p.query))
    if "greenhouse.io" in p.netloc or "gh_jid" in qs:
        m = re.search(r"/jobs/(\d+)", p.path)
        jid = qs.get("gh_jid") or qs.get("token") or (m.group(1) if m else None)
        if jid:
            return f"greenhouse:{jid}"
    if "myworkdayjobs.com" in p.netloc or "myworkdaysite.com" in p.netloc:
        path = re.sub(r"^/[a-z]{2}-[A-Z]{2}(?=/)", "", p.path)
        return f"workday:{p.netloc}{path}".lower()
    if p.netloc in ("jobs.lever.co", "jobs.ashbyhq.com"):
        return f"{p.netloc}{p.path}".lower()
    return u


def job_id(url: str) -> str:
    return hashlib.sha1(canonical_key(url).encode()).hexdigest()[:12]


def company_title_key(company: str, title: str) -> str:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()  # noqa: E731
    return f"{norm(company)}|{norm(title)}"


_TERM_WORDS = re.compile(r"\b(interns?|internships?|summer|20\d\d|program|inc|llc|corp|corporation|the|of|and)\b")


def same_job_key(company: str, title: str) -> str:
    """company_title_key without the words lists add or drop: "Pricing Analytics Intern" and "Pricing Analytics
    Intern - Summer 2027" are one an employer job on two lists, with two links (2026-12)."""
    name, job = company_title_key(company, title).split("|")
    words = lambda s: list(dict.fromkeys(_TERM_WORDS.sub(" ", s).split()))  # noqa: E731 - "CRM Intern - CRM" → crm
    name_words = [w for w in words(name) if len(w) > 1]  # "Acme" → grainger
    return f"{' '.join(name_words) or name}|{' '.join(words(job)) or job}"


# ---------------------------------------------------------------- ATS detection

_ATS = [
    ("workday", r"\.myworkdayjobs\.com|\.myworkdaysite\.com"),
    ("greenhouse", r"greenhouse\.io|[?&]gh_jid="),
    ("lever", r"jobs\.(eu\.)?lever\.co"),
    ("ashby", r"jobs\.ashbyhq\.com"),
    ("smartrecruiters", r"smartrecruiters\.com"),
    ("successfactors", r"successfactors|\.sapsf\.(com|eu|cn)\b|\.ns2cloud\.com\b|[?&]ats=successfactors|jobs\.sap\.com"),
    ("oracle", r"\.oraclecloud\.com/hcmUI|^https?://[^/?#]+/hcmUI/CandidateExperience/"),  # on the employer's own address too: an employer, Stanford
    ("icims", r"\.icims\.com"),
    ("jobvite", r"\.jobvite\.com"),
    ("taleobe", r"\.tbe\.taleo\.net/"),  # Taleo Business Edition: another system under Taleo's name
    ("tiktok", r"lifeattiktok\.com|jobs\.bytedance\.com"),
    ("amazon", r"amazon\.jobs"),
    ("google", r"google\.com/about/careers"),
    # An employer's own career site: the address has the maker's shape. SuccessFactors: /job/<City-Title-ST-12345>/<8 to 11
    # digits>/, sometimes a brand before it (/RWE/job/…). Every one of the 97 hosts with it was SuccessFactors
    # or not known yet. TalentBrew has more parts (/job/city/title/27595/100620927632), Phenom the number first.
    ("successfactors", r"^https?://[^/?#]+(/[a-z][\w-]*)?/job/[^/?#]+/\d{8,11}/?([?#]|$)|/talentcommunity/apply/\d+|\.jobs2web\.com/|\.jobs\.hr\.cloud\.sap/|"
                       r"^https?://jobs\.loves\.com/[^?#]*/job/\d+|"
                       # its newer sites: an invitation, /job-invite/623/, that leads on to /job/<title>/623-en_US/
                       r"^https?://[^/?#]+(/[a-z][\w-]*)?/(job-invite/\d+|job/[^/?#]+/\d{1,11}-(?-i:[a-z]{2}_[A-Z]{2}))/?([?#]|$)"),
    ("icims", r"[?&]icims=1\b|\.jibeapply\.com/"),  # Jibe: iCIMS's career pages on the employer's domain
    ("avature", r"/(?-i:JobDetail|FolderDetail)(/|\?jobId=)"),  # An employer, EA, IBM; Taleo writes jobdetail.ftl
    ("eightfold", r"[?&]ats=eightfold\b"),
    ("phenom", r"^[^#]*[?&]ats=phenom(?![\w-])"),  # its own form on the employer's address, marked by the finder
    ("teamtailor", r"[?&]ats=teamtailor\b"),  # on the employer's own address the finder marks it
    ("pinpoint", r"^https?://[^/?#]+/[a-z]{2}(-[a-z]{2})?/postings/[0-9a-f]{8}-[0-9a-f-]{27}"),
]
# Systems on addresses of their own. The names say what it is; how it is filled still goes by the address (adapters._own_site)
_HOSTS = {
    "ukg": ("ultipro.com", "ultipro.ca", "ukg.net"), "ukgready": ("saashr.com",), "dayforce": ("dayforcehcm.com",),
    "workable": ("workable.com",), "paylocity": ("paylocity.com",), "rippling": ("ats.rippling.com",),
    "jazzhr": ("applytojob.com",), "bamboohr": ("bamboohr.com",), "breezy": ("breezy.hr",), "dover": ("dover.com", "dover.io"),
    "avature": ("avature.net", "careers.twosigma.com"), "taleo": ("taleo.net",), "adp": ("adp.com",), "paycom": ("paycomonline.net",),
    "paycor": ("recruitingbypaycor.com",), "eightfold": ("eightfold.ai", "apply.careers.microsoft.com"), "cornerstone": ("csod.com",),
    "applicantpro": ("applicantpro.com", "isolvedhire.com"), "yello": ("yello.co", "recsolu.com"), "recruitee": ("recruitee.com",),
    "pinpoint": ("pinpointhq.com",), "teamtailor": ("teamtailor.com",), "clearcompany": ("clearcompany.com", "hrmdirect.com"),
    "crelate": ("jobs.crelate.com",), "meta": ("metacareers.com",), "goldman": ("higher.gs.com",), "tesla": ("tesla.com",),
}


# Without the finder's mark: /jobs/<5 to 8 digits>-<title>, last in the address. All 17 employers with that shape were Teamtailor
# (MacLean-Fogg, Numberly, Prenetics); three of them had been left as unknown and never tried. Only where nothing else tells the system
_TEAMTAILOR = re.compile(r"(?i)^https?://[^/?#]+(/[a-z]{2}(-[a-z]{2})?)?/jobs/\d{5,8}-(?=[\w-]*[a-z])[a-z0-9][\w-]*/?([?#]|$)")
# Boards number their postings the same way: 13 of wellfound.com's passed for Teamtailor, and the program went to two forms that aren't there.
# The name of the site, whatever stands before it and whichever country's address it is (uk.indeed.com, glassdoor.co.uk, builtinnyc.com)
_BOARDS = re.compile(r"(^|\.)(angel\.co|(wellfound|builtin[a-z]*|himalayas|remoteok|weworkremotely|simplyhired|ziprecruiter|glassdoor|indeed|linkedin)"
                     r"\.(com|org|net|app|io|[a-z]{2}|com?\.[a-z]{2}))$")


def detect_ats(url: str) -> str:
    for name, pattern in _ATS:
        if re.search(pattern, url, re.I):
            return name
    host = (urlsplit(url).hostname or "").lower()
    shape = "teamtailor" if _TEAMTAILOR.search(url) and not _BOARDS.search(host) else "other"
    return next((name for name, hosts in _HOSTS.items() if any(host == h or host.endswith("." + h) for h in hosts)), shape)


# ---------------------------------------------------------------- location

US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM "
    "NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC PR".split()
)
_US = re.compile(r"\b(USA|U\.S\.A?\.?|United States|US)\b")
_NON_US = re.compile(
    r"\b(Canada|UK|United Kingdom|England|Scotland|London|Ireland|Dublin|India|Bangalore|Bengaluru|"
    r"Hyderabad|China|Beijing|Shanghai|Shenzhen|Singapore|Germany|Berlin|Munich|France|Paris|"
    r"Netherlands|Amsterdam|Poland|Israel|Tel Aviv|Japan|Tokyo|Korea|Seoul|Taiwan|Taipei|Hong Kong|"
    r"Australia|Sydney|Melbourne|Mexico|Brazil|Spain|Switzerland|Zurich|Sweden|Denmark|Italy|"
    r"Romania|Czech|Hungary|Portugal|Philippines|Vietnam|Malaysia|Indonesia|UAE|Dubai)\b",
    re.I,
)
_US_STATE_NAMES = re.compile(
    r"\b(Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|"
    r"Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|"
    r"Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|"
    r"New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|"
    r"Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|"
    r"West Virginia|Wisconsin|Wyoming)\b",
    re.I,
)


# Dublin, OH and Melbourne, FL: American towns named after a foreign city, 40-odd postings thrown out as abroad. The state has to
# stand with it, and not be a code of that city's own country: "Bangalore, IN" is India, "Berlin, DE" Germany, "London, CA" Canada,
# "Amsterdam, NH" Noord-Holland, "Dublin, CO" the county
_NAMESAKE = re.compile(r"(?i)\b(London|Dublin|Beijing|Shanghai|Shenzhen|Paris|Amsterdam|Tokyo|Seoul|Taipei|Sydney|Melbourne|Zurich|Dubai|"
                       r"Bangalore|Bengaluru|Hyderabad|Berlin|Munich|Tel Aviv)\b")
_AT_HOME = {"london": {"CA"}, "paris": {"CA"}, "sydney": {"CA", "WA"}, "melbourne": {"CA", "WA"}, "amsterdam": {"NH"}, "dublin": {"CO"}, "berlin": {"DE"},
            "munich": {"DE"}, "tel aviv": {"IL"}, "bangalore": {"IN"}, "bengaluru": {"IN"}, "hyderabad": {"IN"}, "shanghai": {"PR"}, "beijing": {"PR"}, "shenzhen": {"PR"}}


def _american_namesake(s: str) -> bool:
    towns = {t.lower() for t in _NAMESAKE.findall(s)}
    if not towns or _NON_US.search(_NAMESAKE.sub(" ", s)):  # a country, or nothing of the kind
        return False
    home = set().union(*(_AT_HOME.get(t, set()) for t in towns))
    for place in re.split(r"[;|]", s):
        # a code ends there: not "PARIS, LA DEFENSE". One that is no state's names a country or its province: "London, ON, CA", "Amsterdam, NH, NL"
        codes = set(re.findall(r"(?:,\s*|^\s*)([A-Z]{2})(?=\s*(?:$|[,/()-]|\d))", place))
        if not codes - US_STATES and (codes - home or _US_STATE_NAMES.search(place)):
            return True
    return False


def is_us_location(loc: str) -> bool:
    """True for U.S. (or ambiguous) locations; the LLM double-checks ambiguous ones against the JD."""
    s = loc.strip()
    if _US.search(s) or _american_namesake(s):
        return True
    if _NON_US.search(s):
        return False
    m = re.search(r",\s*([A-Z]{2})\b", s)
    if m:
        return m.group(1) in US_STATES
    if _US_STATE_NAMES.search(s):
        return True
    # "Remote", "Hybrid", "3 locations", bare city names: both lists are U.S.-focused, keep them.
    return True


# ---------------------------------------------------------------- hard filters

_INTERN = re.compile(r"(?i)intern|co-?op|apprentice")
_FULLTIME = re.compile(r"(?i)\bnew\s*grad|\bfull[\s-]?time\b|\bentry[\s-]level\b")
_UNDERGRAD = re.compile(r"(?i)\bundergrad")
# "… Intern - Undergraduate and Master's": the two named together. Not "Undergraduate Intern - 2028 Graduates" or "… - Mastercard"
_GRADUATE = r"(?:graduates?(?!\s+(?:in|by|between|school|admissions?)\b)|grads?|masters?(?:['’]s?)?(?:\s+degree)?|m\.?s\.?|mba)"
_AND = r"\s*(?:students?\s*)?(?:/|&|\+|,|\band\b|\bor\b)\s*"
_GRADUATES_TOO = re.compile(rf"(?i)\bundergrad\w*{_AND}{_GRADUATE}(?!\w)|\b{_GRADUATE}(?!\w){_AND}undergrad")
_PHD = re.compile(r"(?i)\bph\.?\s?d\b")
_MASTERS = re.compile(r"(?i)master|\bm\.?s\.?\b|graduate student")
_BACHELOR = re.compile(r"(?i)\bundergrad|\bbachelor|\bb\.?s\.?\b")
_OTHER_TERM = re.compile(r"(?i)\b(fall|autumn|winter|spring|summer)\s*'?(20)?(2[5-9])\b")
_GRAD_CONTEXT = re.compile(r"(?i)grad|class of")


# Roles reserved for one school's students, or for attendees of a diversity conference / program
_ONE_SCHOOL = re.compile(r"\b(?:University of [A-Z][\w&.-]*(?: [A-Z][\w&.-]*)?|[A-Z][\w&.-]* (?:State )?University)\b")
_EVENT_ONLY = re.compile(r"(?i)society of women engineers|\bswe conference|grace hopper|\bghc\b|\bnsbe\b|\bshpe\b|\bsase\b|"
                         r"\bostem\b|afrotech|women in (?:stem|tech|engineering)|hbcu|\bveterans? program")


def blocked_company(company: str, entries: list | None, today: date | None = None) -> str | None:
    """Skip reason when the company is on the blocklist (settings.yaml `blocked_companies`), else None.
    An entry is a company name, or {name, until, reason}; after `until` the entry no longer applies.
    Names match whole words from the start of the company name: "Wing" matches "Wing LLC", not "Wingstop"."""
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()  # noqa: E731
    name, today = norm(company), today or date.today()
    for e in entries or []:
        e = e if isinstance(e, dict) else {"name": e}
        block, until = norm(e.get("name") or ""), e.get("until")
        until = date.fromisoformat(str(until)) if until else None
        if not block or (until and today > until) or not (name == block or name.startswith(block + " ")):
            continue
        return "禁用列表：" + "，".join(x for x in (e["name"], e.get("reason"), until and f"{until} 之后恢复") if x)
    return None


def applicant_schools(profile: dict) -> tuple[str, ...]:
    """The applicant's schools and their other names (profile.yaml education[].school / aliases)."""
    return tuple(str(n) for e in profile.get("education") or [] for n in [e.get("school"), *(e.get("aliases") or [])] if n)


def _is_applicant_school(name: str, schools: tuple[str, ...]) -> bool:
    squash = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()  # noqa: E731
    n = squash(name)
    return any(s and (s in n or n in s) for s in map(squash, schools))


_COOP = re.compile(r"(?i)\bco[-\u2010\u2011\u2013 ]?ops?\b")  # Co-op, Coop, Co op, Co-ops; not "Cooperative"


def coop_title(title: str) -> str | None:
    """The user: a job whose title says it is a co-op is not applied to."""
    return "岗位名称写明是 co-op（你要求 co-op 不投）" if _COOP.search(title or "") else None


def hard_filter(p: Posting, term: str = "Summer 2027", level: str = "master", citizen: bool = False,
                schools: tuple[str, ...] = ()) -> str | None:
    """Return a skip reason (Chinese, for the logs), or None if the posting passes.
    level: the degree the applicant is studying for (master | bachelor | phd); citizen: U.S. citizen or permanent
    resident; schools: the applicant's schools, so a role for one school's students is kept when it is theirs."""
    if not p.active:
        return "岗位已关闭"
    if p.sponsorship == "U.S. Citizenship is Required" and not citizen:
        return "要求美国公民（Simplify 标注）"
    if p.locations and not any(is_us_location(loc) for loc in p.locations):
        return f"非美国地点：{'; '.join(p.locations)}"
    t = p.title
    if _FULLTIME.search(t) and not _INTERN.search(t):
        return "非实习岗位（岗位名称）"
    if level != "bachelor" and _UNDERGRAD.search(t) and not _GRADUATES_TOO.search(t):
        return "仅限本科生（岗位名称）"
    if level == "bachelor" and (_PHD.search(t) or _MASTERS.search(t)) and not _BACHELOR.search(t):
        return "仅限研究生（岗位名称）"
    if level != "phd" and _PHD.search(t) and not _MASTERS.search(t):
        return "仅限 PhD（岗位名称）"
    if level != "phd" and p.degrees and set(p.degrees) <= {"PhD"}:
        return "仅限 PhD（Simplify 标注）"
    if (m := _ONE_SCHOOL.search(t)) and not _is_applicant_school(m.group(0), schools):
        return f"只招某所学校的学生（岗位名称含 {m.group(0)}）"
    if (m := _EVENT_ONLY.search(t)):
        return f"面向特定群体 / 活动（岗位名称含 {m.group(0)}）"
    want_season, want_year = term.lower().split()[0], term[-2:]
    terms_in_title = [
        (m.group(1).lower(), m.group(3))
        for m in _OTHER_TERM.finditer(t)
        if not _GRAD_CONTEXT.search(t[max(0, m.start() - 20): m.start()])  # "Grad Year: Spring 2028" is not a term
    ]
    both = re.search(rf"(?i)\b{want_season}\s*(/|&|[-–—]|,|\bor\b|\band\b)\s*(fall|autumn|winter|spring)\s*'?(20)?{want_year}\b", t)  # "Summer/Fall 2027": the posting says which
    if terms_in_title and not both and (want_season, want_year) not in terms_in_title:
        season, year = terms_in_title[0]
        return f"非 {term}（岗位名称含 {season.title()} 20{year}）"
    if reason := coop_title(t):  # last, so a more specific reason (another term, one school) is the one shown
        return reason
    return None


# ---------------------------------------------------------------- search focus

def in_focus(title: str, focus: dict | None) -> bool:
    """Whether a job title is in the applicant's field (settings.yaml `focus`: regexes; `exclude` beats `titles`)."""
    hit = lambda key: any(re.search(p, title or "", re.I) for p in (focus or {}).get(key) or [])  # noqa: E731
    return hit("titles") and not hit("exclude")


# ---------------------------------------------------------------- resume choice

_AI_TITLE = re.compile(
    r"(?i)data scien|machine learning|\bml\b|\bai\b|artificial intelligence|applied scien|"
    r"research scien|\bllms?\b|\bnlp\b|computer vision|deep learning|\bgen\s?ai\b|generative"
)
_ENGINEERING_TITLE = re.compile(
    r"(?i)\b(software|swe|developer|data engineer\w*|platform|infrastructure|backend|back-end|"
    r"frontend|front-end|full[\s-]?stack|devops|sre|firmware|embedded)\b"
)


# Business analysis, consulting and data roles use the AIE resume too
_BUSINESS_DATA_TITLE = re.compile(
    r"(?i)\bdata\b|analytic|analyst|business|consult|strategy|insight|\bbi\b|power bi|tableau|reporting|\bquant"
)
# ...unless it is a software role that merely touches data ("Data Infra Software Engineering Intern")
_SOFTWARE_TITLE = re.compile(
    r"(?i)\b(software|swe|developer|backend|back-end|frontend|front-end|full[\s-]?stack|devops|sre|firmware|"
    r"embedded|mobile|ios|android|web)\b"
)
_ANALYSIS_TITLE = re.compile(r"(?i)analytic|analyst|consult|business|strategy|insight|\bbi\b|power bi|tableau|reporting")


def pick_resume(title: str, category: str) -> str:
    """AIE for DS/AI/ML, business-analysis, consulting and data roles; SDE for software engineering and the rest."""
    if _AI_TITLE.search(title):
        return "AIE"
    if _BUSINESS_DATA_TITLE.search(title) and not (_SOFTWARE_TITLE.search(title) and not _ANALYSIS_TITLE.search(title)):
        return "AIE"
    if category in AI_CATEGORIES | BUSINESS_CATEGORIES and not _ENGINEERING_TITLE.search(title):
        return "AIE"
    return "SDE"


def csv_category(category: str) -> str:
    return "DS/AI" if category in AI_CATEGORIES else category if category in BUSINESS_CATEGORIES else "SWE"


# ---------------------------------------------------------------- apply order

# Systems where unattended submission has never worked go to the back: generic career sites (no adapter submits them)
# and Lever (always an hCaptcha on submit).
_UNATTENDED_TIER = {"greenhouse": 0, "ashby": 0, "workday": 0, "lever": 2}
DAY = 86400


def unattended_tier(ats: str) -> int:
    return _UNATTENDED_TIER.get(ats, 1)


def too_old(date_posted: int, max_age_days: int | None, now: float) -> str | None:
    """Skip reason for a posting older than `max_age_days`, or None.
    A posting with no date is kept."""
    if max_age_days and date_posted and now - date_posted > max_age_days * DAY:
        return f"发布超过 {max_age_days} 天（{datetime.fromtimestamp(date_posted):%Y-%m-%d}）"
    return None


def posted_today(date_posted: int, now: float) -> bool:
    """"当日发布": posted in the last 24 hours, i.e. since the previous daily run. The lists date some postings only by
    day (midnight UTC), so a calendar-day test would depend on the time zone."""
    return bool(date_posted) and now - date_posted < DAY


def apply_order(rows: list, now: float, pinned: list[str] = ()) -> list:
    """Order the apply queue: jobs the user pinned for the next run, then jobs posted in the last
    24 hours, then the best resume match, then the newest posting."""
    def key(r):
        if r["id"] in pinned:
            return (0, pinned.index(r["id"]))
        fit = r["fit"] if r["fit"] is not None else -1  # not rated yet: after every rated job
        return 1, unattended_tier(r["ats"]), not posted_today(r["date_posted"], now), -fit, -r["date_posted"]
    return sorted(rows, key=key)
