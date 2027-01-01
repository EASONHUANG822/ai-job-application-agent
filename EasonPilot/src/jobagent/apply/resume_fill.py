"""Fill resume-copy fields (work experience, education, skills) straight from the structured resume (jobagent.resume).

Entries are matched by position: the n-th "Job Title" box on the page is the n-th job on the resume, and a picker
labelled "Work Experience 2 — From" is the second job's start date. Anything this can't place stays with the LLM.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from itertools import takewhile

from .. import config
from ..resume import description, job_title
from .forms import _STATES as STATES
from .forms import (_FIELD_AFTER, CHOICE_KINDS, TEXT_KINDS, best_option, broader_majors, listed_major, major_option, named_together, names_a_field, norm, own_major, same_school,
                    same_subject, shared_option, strict_option)

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_ENTRY = re.compile(r"^(work experience|experience|employment|education)\s*(\d+)\s*(.*)$")

_WORK = {
    "title": re.compile(r"^(job )?title$|^position( title)?$|^role$"),
    "company": re.compile(r"^company( name)?$|^employer( name)?$|^organization$"),
    "location": re.compile(r"^location$"),
    "city": re.compile(r"^city$|^locality$"),
    "country": re.compile(r"^country$"),
    "division": re.compile(r"^(division|department|dept)( (or )?(division|department|dept))?$"),
    "current": re.compile(r"^i currently work here$|^current(ly)? (employer|job|position)$|^currently employed( this is my current employer)?$"),
    "description": re.compile(r"^(role )?description$|^(job )?(responsibilities|duties)$|^summary$"),
    "start": re.compile(r"^(from|start date|start)$"),
    "end": re.compile(r"^(to|end date|end)( actual or expected)?$"),
}
# places in an entry that the applicant's own address has too, under the same bare name
_PLACE = re.compile(r"^(city|locality|country|state|province|state (or )?province)$")
_HOME = re.compile(r"\b(street|zip|postal)\b|(?<!email )\baddress\b|\bphone\b|\bmobile\b")
_DATE_PART = re.compile(r"^(start|end) date (month|year)$")
_EDU = {
    "school": re.compile(r"^(school|university|school or university|institution|college)( name)?( if you select .*)?$|"  # An employer adds what to do for a GED
                         r"^name of (the )?(school|university|college|institution)$"),  # Colgate-Palmolive
    "degree": re.compile(r"^degree( type| level| earned| obtained)?$|^qualification type$"),
    "minor": re.compile(r"^(minor|second major( minor)?)$"),
    "state": re.compile(r"^(school )?state( (or )?province)?$"),
    "graduated": re.compile(r"^(did you graduate|graduated|completed|result|qualification status)$"),  # "Result: In Progress" (SuccessFactors)
    "unfinished": re.compile(r"^not completed$|^(still|currently) (enrolled|attending|in school)$|^degree in progress$"),
    "field": re.compile(r"^(field of study|major( area of study)?|discipline|area of study|program)$"),
    "gpa": re.compile(r"^(overall result( gpa)?|gpa|g p a|cumulative gpa|grade point average)$"),
    "start": re.compile(r"^(from|start date|start|start year)$"),
    "end": re.compile(r"^(to|end date|end|end year|graduation date)( actual or expected)?$"),
    "start_month": re.compile(r"^start date month$"),
    "start_year": re.compile(r"^start date year$"),
    "end_month": re.compile(r"^end date month$"),
    "end_year": re.compile(r"^end date year$"),
}
# Paycor's; bare on another site's page they may be about a certificate, or ask whether the applicant has a job at all
_IN_AN_ENTRY = re.compile(r"^(qualification (type|status)|currently employed\b.*)$")
_COMPLETED = re.compile(r"\b(highest|last) .*\bcompleted$")
_CERTIFICATE = re.compile(r"^(certificat\w+|licen[cs]es?)( (or )?(certificat\w+|licen[cs]es?))?( name)?$")
_SKILLS = re.compile(r"skill")


def asks_for_skills(label: str) -> bool:
    """A box for the skills themselves; not "Are you currently enrolled in an accredited college, ... skills program, or
    apprenticeship program?", which got "Python, R, SQL"."""
    label = norm(label)
    if re.search(r"(^| )(all skills|skills? (level|rating|grade)( (optional|required|\d+))*)$", label):  # Fluor's "Skill Level" of a job: Helper, Journeyman, Foreman
        return False  # how well a language is known, overall: "1 - Beginner" … "5 - Business Fluent"
    return bool(_SKILLS.search(label)) and len(label.split()) <= 12 and not re.match(r"(are|is|am|i|do|does|did|have|has|can|could|will|would|if)\b", label)
_DEGREE_WORDS = {
    "master": ["Master of Science", "Master's Degree", "Master's", "Masters", "Master", "M.S.", "MS", "MA/MS", "MS/MA"],
    "bachelor": ["Bachelor of Engineering", "Bachelor's Degree", "Bachelor's", "Bachelors", "Bachelor", "B.Eng.", "B.E.",
                 "BEng", "BE", "B.S.", "BS", "BA/BS", "BS/BA"],  # some lists use abbreviations only
    "phd": ["Doctor of Philosophy", "Doctorate", "PhD", "Ph.D."],
}
_BACHELOR_GENERAL = ["Bachelor's Degree", "Bachelor's", "Bachelors", "Bachelor"]


def degree_words(level: str | None) -> list[str]:
    """What a list may call the applicant's degree of this level, the resume's own name for it first."""
    kind = config.bachelor_kind() if level == "bachelor" else "engineering"
    if kind == "science":
        return ["Bachelor of Science", *_BACHELOR_GENERAL, "B.S.", "BS", "B.Sc.", "BSc", "BA/BS", "BS/BA"]
    if kind == "other":
        return _BACHELOR_GENERAL
    return _DEGREE_WORDS.get(level, [])


# a degree of the right level that names another field: not the B.Eng. / M.S.
OTHER_FIELD = re.compile(r"\b(arts?|ba|mba|ma|business|administration|medicine|surgery|laws?|llb|llm|education|fine|"
                         r"music|nursing|divinity|social work|public health)\b")


# An employer's degree list says whether the degree is finished: "Masters Degree (Complete)"
_STUDYING = re.compile(r"\b(incomplete|not complete(d)?|in progress|pursuing|current(ly)?|enrolled|candidate|expected)\b")
_FINISHED = re.compile(r"\b(complete(d)?|earned|conferred|awarded|graduated)\b")


def _of_this_state(options: list, school: dict) -> list:
    """The options that don't contradict whether this degree is finished."""
    if not (end := _ym(school.get("end", ""))):
        return options
    done = end < (date.today().year, date.today().month)
    return [o for o in options if not (_STUDYING.search(norm(o)) if done else _FINISHED.search(norm(o)) and not _STUDYING.search(norm(o)))]


def _ym(v: str) -> tuple[int, int] | None:
    m = re.match(r"^(\d{4})-(\d{2})$", str(v))
    return (int(m.group(1)), int(m.group(2))) if m else None


_LEVEL_NAMES = {"master": re.compile(r"\b(masters?|m s|ms|msc|m sc|ma|m a)\b"), "bachelor": re.compile(r"\b(bachelors?|b s|bs|bsc|b sc|ba|b a|beng|b eng)\b"),
                "phd": re.compile(r"\b(doctor|doctorate|phd|ph d)\b")}


def own_degree(option: str, school: dict) -> bool:
    """A degree option that names this school's own major, at this school's level: "MS in Business Analytics", never the BS
    or a minor in it."""
    own = [norm(x) for x in (school.get("field"), *(school.get("field") or "").split(" and ")) if x]
    n, level = norm(option), _LEVEL_NAMES.get(school.get("level") or "")
    return bool(level and level.search(n)) and any(n.endswith(f" in {x}") or n.endswith(f" {x}") and _FIELD_AFTER.match(n) for x in own)


# two degrees in one: "Integrated Master of Science (IMSc.)", not "Master's Degree (including integrated)"
_TWO_DEGREES = re.compile(r"^(integrated|dual|joint|combined|double)\b")


# "MA/MS" names the M.S. too; "Masters Certificate" is no degree. An employer lists both: the first was
# left out for its "MA" and the certificate taken
EITHER_KIND = re.compile(r"^(m a m s|ma ms|m s m a|ms ma|b a b s|ba bs|b s b a|bs ba)( degrees?)?$")
ONLY_A_CERTIFICATE = re.compile(r"\b(masters?|bachelors?|graduate|baccalaureate|doctoral)( s)?( degree)? certificates?\b")


def only_a_certificate(option: str) -> bool:
    """"Masters Certificate"; "Master's Degree/Certificate" is the degree too."""
    return bool(ONLY_A_CERTIFICATE.search(norm(re.sub(r"(?i)\s*[/,]\s*(?=certificat)", " or ", option))))


def degree_options(options: list, school: dict) -> list:
    """The options that are this school's own degree, or a degree without a major."""
    return [o for o in options if not _TWO_DEGREES.match(norm(o)) and not only_a_certificate(o)
            and (own_degree(o, school) or EITHER_KIND.match(norm(o)) or not (OTHER_FIELD.search(norm(o)) or names_a_field(o)
                                                                or re.search(r"\bminor\b", norm(o))
                                                                or re.search(r"\b(certificate|diploma)\b", norm(o)) and
                                                                not any(p.search(norm(o)) for p in _LEVEL_NAMES.values())))]


def names_another_major(option: str, school: dict) -> bool:
    return names_a_field(option) and not own_degree(option, school)


def _choice(f: dict, candidates: list[str]) -> str | None:
    """First candidate that one of the field's options matches; for option-less boxes, the first candidate."""
    opts = f.get("options") or []
    if f["kind"] in CHOICE_KINDS and opts:
        # a close match for any candidate beats a loose one for an earlier candidate: "Masters" is in the list, so
        # "Master of Science" must not first fall through to a fuzzy pick (Expedia: MBA)
        return next((o for o in (best_option(c, opts, fuzzy=False) for c in candidates) if o), None) or \
            next((o for o in (best_option(c, opts) for c in candidates) if o), None)
    return candidates[0] if candidates else None


_OTHER_EMPLOYER = re.compile(r"^(others?( (company|employer|organi[sz]ation))?( (please )?(specify|not listed))?|((company|employer) )?not listed)$")


def _in_part(f: dict) -> bool:
    """There may be more on the list than was read: a box that is typed into, or a hundred and more drawn as one scrolls."""
    opts = f.get("options") or []
    return f["kind"] == "combobox" and bool(f.get("prompt") or f.get("searches") or max(f.get("option_count") or 0, len(opts)) >= 100)


def _unlisted_employer(f: dict, company: str) -> str | None:
    """The list's own entry for an employer it doesn't have: Sandisk offers sixty firms of its trade and says "If your current or previous
    employer isn't listed, please select 'Other'". Only of a list that was read whole."""
    opts = f.get("options") or []
    if not company or f["kind"] not in CHOICE_KINDS or _in_part(f) or any(f.get(k) for k in ("prompt", "editable", "searches")) or best_option(company, opts):
        return None
    return next((o for o in opts if _OTHER_EMPLOYER.match(norm(o))), None)


def gpa_range(mark: str, options: list[str]) -> str | None:
    """The one range of a list that this GPA falls in. None when the list isn't plainly about that, or the figure stands between two ranges or in both: the planner decides."""
    if not re.fullmatch(r"\d(\.\d+)?", mark):
        return None
    gpa, fits = float(mark), []
    for o in options:
        n = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(o))]
        if not n:
            continue  # "Select an option", "Not applicable"
        t = str(o).lower()
        low, high = n[0], n[-1]
        if max(n) > 5 or re.search(r"\b(not?|never|without|cannot)\b|n['\u2019]t\b", t):
            return None  # "Below 60": in percent. "Not less than 3.0", "I do not have 3.0 or above": the other way round
        if len(n) == 2 and low < high and re.search(r"\d\s*(-|\u2013|\u2014|to)\s*\d", t):
            fit = low <= gpa <= high
        elif len(n) == 1 and re.search(r"\b(and|or) (above|higher|over|up|more|greater|better)\b|\d\s*\+|\bat least\b", t):
            fit = gpa >= low
        elif len(n) == 1 and re.search(r"\b(and|or) (below|lower|under|less)\b|\bup to\b", t):
            fit = gpa <= low
        elif len(n) == 1 and re.search(r"\b(less than|below|under|lower than)\b|<", t):
            fit = gpa < low
        elif len(n) == 1 and re.search(r"\b(more than|above|over|greater than|higher than)\b|>", t):
            fit = gpa > low
        else:
            return None
        if fit:
            fits.append(o)
    return fits[0] if len(fits) == 1 else None


def top_skills(data: dict, n: int = 5) -> list[str]:
    groups = list((data.get("skills") or {}).items())
    groups.sort(key=lambda kv: "language" not in kv[0].lower())  # programming languages first
    out: list[str] = []
    for i, (_, items) in enumerate(groups):
        for s in (items or [])[: 3 if i == 0 else 2]:
            s = re.sub(r"\s*\(.*?\)", "", str(s)).strip()
            if s and s not in out:
                out.append(s)
    return out[:n]


def _places(page: list[dict]) -> dict[str, tuple[str, int]]:
    """Field id → the job or school that a bare "City" or "State" is asked about, read down the page. One with a street,
    a zip or a phone beside it, or outside any entry, is the applicant's own and is left out."""
    labels, at, taken, out = [norm(f.get("label", "")) for f in page], None, set(), {}
    opens = lambda l: any(p.match(l) for p in (_WORK["company"], _WORK["title"], _EDU["school"]))  # noqa: E731
    beside = lambda i: [*takewhile(lambda l: not opens(l), labels[i + 1:i + 4]), *takewhile(lambda l: not opens(l), labels[max(0, i - 3):i][::-1])]  # noqa: E731
    for i, (f, l) in enumerate(zip(page, labels)):
        if _WORK["company"].match(l) or _WORK["title"].match(l):
            at = ("work", f.get("nth", 0))
        elif _EDU["school"].match(l):
            at = ("edu", f.get("nth", 0))
        elif _PLACE.match(l) and at and (at, l) not in taken and not any(_HOME.search(o) for o in beside(i)):
            taken.add((at, l))
            out[f["id"]] = at
    return out


def _school_above(f: dict, page: list[dict], schools: list[dict]) -> dict | None:
    """The resume's school that the entry holding this box names: Workday may list the bachelor's first."""
    n = next((i for i, x in enumerate(page) if x["id"] == f["id"]), 0)
    name = next((str(x.get("value") or "") for x in reversed(page[:n]) if _EDU["school"].match(_ENTRY.sub(r"\3", norm(x.get("label") or "")))), "")
    return next((e for e in schools if name and (best_option(e.get("school", ""), [name], fuzzy=False) or same_school(e.get("school", ""), [name]))), None)


_STILL_THERE = re.compile(r"\bcurrent(ly)?\b|^reason for leaving")


def _job_above(f: dict, page: list[dict], jobs: list[dict]) -> dict | None:
    """The resume's job whose entry this bare date box stands in: under its company, with nothing but that job's own boxes between the two,
    and no box of this name there yet. Any other date under a job is a school's, a certificate's, or the day the applicant can start."""
    bare = [_ENTRY.sub(r"\3", norm(x.get("label") or "")) for x in page]
    n = next((i for i, x in enumerate(page) if x["id"] == f["id"]), 0)
    first = next((i for i, l in enumerate(bare) if _WORK["company"].match(l)), n)
    if any(_WORK[k].match(l) for l in bare[:first] for k in ("start", "end")):
        return None  # the dates may stand above the company here: the one above this box is another job's then
    starts = {page[n].get("nth", 0)} if _WORK["start"].match(bare[n]) else set()
    for x, label in zip(reversed(page[:n]), reversed(bare[:n])):
        if _WORK["company"].match(label):
            if starts - {x.get("nth", 0)}:
                return None  # the first start date under the third company: all dates stand together further down
            if shown := norm(str(x.get("value") or "")):
                return next((j for j in jobs if norm(j.get("company", "")) == shown), None)
            return jobs[x["nth"]] if x.get("nth", 0) < len(jobs) else None
        if label == bare[n] or not (_STILL_THERE.search(label) or any(p.match(label) for p in _WORK.values())):
            return None
        if _WORK["start"].match(label):
            starts.add(x.get("nth", 0))
    return None


def _courtesy(f: dict) -> bool:
    return norm(f.get("label") or "") == "title" and any(re.fullmatch(r"(mr|ms|mrs|miss|mx|dr)( (mr|ms|mrs|miss|mx|dr))*", norm(o)) for o in f.get("options") or [])


def resolve(fields: list[dict], data: dict, page: list[dict] | None = None) -> dict[str, object]:
    """field id → value for every field this module can answer from the structured resume. `page`: everything on the
    page, when `fields` are only the ones still to be answered."""
    # An employer' "Title" beside the first name offers "Miss/Mrs., Mr., Dr., Prof.": how to address a person, no job
    fields, page = [f for f in fields if not _courtesy(f)], [f for f in page if not _courtesy(f)] if page else page
    labels = [norm(f.get("label", "")) for f in fields]
    around = [norm(f.get("label", "")) for f in page or fields]
    work_page = any(_WORK["title"].match(l) for l in labels) and any(_WORK["company"].match(l) for l in labels)
    shown = lambda k: {int(m.group(2)): str(f.get("value") or "") for f, l in zip(page or fields, around)  # noqa: E731
                       if (m := _ENTRY.match(l)) and m.group(1) != "education" and _WORK[k].match(m.group(3).strip())}
    employer, position = {n: norm(v) for n, v in shown("company").items()}, shown("title")
    edu_page = any(_EDU["school"].match(_ENTRY.sub(r"\3", l)) for l in labels)
    # The second "Field of Study" alone still to be answered, its school already in: the LLM gave the first one's
    left_over = not edu_page and any(_EDU["school"].match(_ENTRY.sub(r"\3", l)) for l in around)
    jobs, schools = data.get("experience") or [], data.get("education") or []
    out: dict[str, object] = {}
    at: tuple[str, int] | None = None  # the entry the reader is in, going down the page
    # An employer has room for one school, under "Highest Level of Education Completed": the finished one, not the one attended now
    one_block = sum(bool(_EDU["school"].match(l)) and not _certificates(page or fields, f) for f, l in zip(page or fields, around)) == 1
    finished = None
    if one_block and any(_COMPLETED.search(l) for l in around) and not any(_EDU["degree"].match(l) for l in around):
        finished = next((s for s in schools if (end := _ym(s.get("end", ""))) and end < (date.today().year, date.today().month)), None)
        schools = [finished] if finished else schools
    places = _places(page or fields)
    for f, label in zip(fields, labels):
        section, idx, base = None, f.get("nth", 0), label
        if finished and (_COMPLETED.search(label) or label.startswith("school ") and not _EDU["school"].match(label)):
            # "School - City", "School Start Date": the LLM gave the other school's in one of two tries
            if (v := _finished_value(f, label.removeprefix("school "), finished)) is not None:
                out[f["id"]] = v
            continue
        if label == "institution" and _certificates(page or fields, f):
            if not any(re.match(r"(?i)certif|licen", k) for k in data):
                out[f["id"]] = ""
            continue
        if label == "college" and any(l.split(" ")[0] == "university" for l in around) and schools:
            # An employer asks for the school inside the university, once that is picked: "Olin Business School - US".
            # Its list says "Other" first and is only complete once something is typed
            names = next((e.get("aliases") or [] for e in config.profile()["education"] if e["school"] == schools[0].get("school")), [])
            inside = next((n for n in names if re.search(r"(?i)\b(school|college)\b", n)), None)
            if (v := next((o for n in names if (o := best_option(n, f.get("options") or [], fuzzy=False))), inside)):
                out[f["id"]] = v
            continue
        if (m := _ENTRY.match(label)):  # "Work Experience 2 — From": the entry is in the label
            section = "edu" if m.group(1) == "education" else "work"
            idx, base = int(m.group(2)) - 1, m.group(3).strip()
            if section == "edu" and re.match(r"(school|university|institution)( (institution|university))?( name)?$", base) and f.get("paged") and not f.get("options") and not f.get("required") and any(
                    re.match(rf"education {idx + 1} if other\b.*\b(school|institution)\b", l) for l in around):
                out |= {o["id"]: schools[idx]["school"] for o, l in zip(fields, labels) if idx < len(schools)
                        and re.match(rf"education {idx + 1} if other\b.*\b(school|institution)\b", l)}
                out[f["id"]] = ""  # An employer has no school at all for China, and trying each name took minutes: the name goes in "If other, ..."
                continue
            if section == "work" and _WORK["division"].match(base) and (
                    job := next((j for j in jobs if employer.get(idx + 1) and norm(j.get("company", "")) == employer[idx + 1]), None)):
                if (v := _work_value(f, base, {**job, "title": position.get(idx + 1) or job.get("title")})) is not None:
                    out[f["id"]] = v
                continue
        if section is None and _IN_AN_ENTRY.match(base):
            continue
        if section != "edu" and (_WORK["company"].match(base) or _WORK["title"].match(base)):
            at = ("work", idx)
        elif section != "work" and _EDU["school"].match(base):
            at = ("edu", idx)
        if work_page and edu_page and (d := _DATE_PART.match(base)):
            # Greenhouse with both sections: the same bare "Start date month" in each, told apart by place only
            section, idx = (section, idx) if section else at or (None, 0)
            if section == "work" and idx < len(jobs) and (ym := _ym(jobs[idx].get(d.group(1), ""))):
                out[f["id"]] = _choice(f, [_MONTHS[ym[1] - 1], f"{ym[1]:02d}", str(ym[1])] if d.group(2) == "month" else [str(ym[0])])
            elif section == "edu" and idx < len(schools) and (v := _edu_value(f, base, schools[idx])) is not None:
                out[f["id"]] = v
            continue
        if asks_for_skills(label) and f["kind"] == "combobox" and not any(re.match(r"(?i)\W*(yes|no)\b", o) for o in f.get("options") or []):
            if (skills := top_skills(data)):
                out[f["id"]] = ", ".join(skills)
            continue
        if section is None and _PLACE.match(base) and not f.get("own_row") and (work_page or edu_page):
            if f["id"] not in places:
                continue
            section, idx = places[f["id"]]
        if left_over and section is None and re.match(r"(field of study|major|area of study)$", base):
            if (e := _school_above(f, page or fields, schools)) and (v := _edu_value(f, base, e)) is not None:
                out[f["id"]] = v
            continue
        if section is None and not (work_page and edu_page) and f["kind"] == "month" and (_WORK["start"].match(base) or _WORK["end"].match(base)):
            # Koch shows "End Date" only once "Current?" says No: asked for alone, the LLM gave another job's
            if (j := _job_above(f, page or fields, jobs)) and (v := _work_value(f, base, j)) is not None:
                out[f["id"]] = v
            continue
        if section != "edu" and (work_page or f.get("own_row")) and any(p.match(base) for p in _WORK.values()):
            if section is None and edu_page and (_WORK["start"].match(base) or _WORK["end"].match(base)):
                continue  # a bare "From" on a page with both sections: can't tell which entry it is
            if idx < len(jobs) and (v := _work_value(f, base, jobs[idx])) is not None:
                out[f["id"]] = v
        elif section != "work" and (edu_page or section == "edu") and any(p.match(base) for p in _EDU.values()):
            if idx < len(schools) and (v := _edu_value(f, base, schools[idx])) is not None:
                out[f["id"]] = v
    return out


def _finished_value(f: dict, base: str, school: dict):
    place = [p.strip() for p in (school.get("location") or "").split(",") if p.strip()]
    if _COMPLETED.search(base):
        return _edu_value(f, "degree", school)
    if base == "city":
        return place[0] if place else None
    if base == "country":
        return country(school)
    if _EDU["field"].match(base):
        # the box doesn't say which school it is about, and the LLM put the current degree's "BUSINESS" there
        opts, field = f.get("options") or [], school.get("field") or ""
        return next((o for a in (field, *broader_majors(field)) if a and (o := strict_option(a, opts))), None)
    return _edu_value(f, base, school)


def _certificates(fields: list[dict], f: dict) -> bool:
    """"Institution" two boxes below "Certification/License" gave the certificate, not the degree."""
    if norm(f.get("label", "")) != "institution":
        return False
    for g in reversed(fields[:next((i for i, g in enumerate(fields) if g["id"] == f["id"]), 0)]):
        label = norm(g.get("label", ""))
        if _CERTIFICATE.match(label):
            return True
        if any(_EDU[k].match(label.removeprefix("school ")) for k in ("school", "degree", "field", "graduated")):
            return False
    return False


def country(job: dict) -> str | None:
    """Of "Nanjing, China" the country; "St. Louis, MO" doesn't say."""
    last = (job.get("location") or "").rsplit(",", 1)[-1].strip() if "," in (job.get("location") or "") else ""
    return last if len(last) > 3 else None


def home_country(school: dict) -> str | None:
    return country(school) or ("United States" if (school.get("location") or "").rpartition(",")[2].strip() in STATES else None)  # not "London, UK"


def _work_value(f: dict, base: str, job: dict):
    if _WORK["title"].match(base):
        return job_title(job, f.get("maxlength")) or None
    if _WORK["company"].match(base):
        return _unlisted_employer(f, job.get("company") or "") or job.get("company")
    if _WORK["location"].match(base):
        return job.get("location") or None
    if _WORK["city"].match(base):
        return (job.get("location") or "").split(",")[0].strip() or None
    if _WORK["division"].match(base):
        # the site's reading of the resume put the company's own name there; a real one is in the title or the notes
        named = re.search(r"((?:[A-Z][\w&-]* )+(?:Department|Division))\b", job.get("title") or "")
        return named.group(1) if named else "" if norm(str(f.get("value") or "")) == norm(job.get("company", "")) else None
    if _WORK["country"].match(base):
        return country(job)
    if _WORK["current"].match(base):
        now = job.get("end") == "present"
        if f["kind"] not in CHOICE_KINDS and f["kind"] != "checkbox_single":
            return None  # a text box of that name may want the company
        return now if f["kind"] == "checkbox_single" else _choice(f, ["Yes" if now else "No"])  # a list on an employer (SuccessFactors)
    if _WORK["description"].match(base):
        return description(job, f.get("maxlength"))
    if f["kind"] not in ("date_parts", "month"):
        return None  # free-text date boxes have site-specific formats: leave them to the LLM
    if _WORK["start"].match(base):
        return job.get("start")
    if _WORK["end"].match(base):
        if f.get("typed") and (last := _ym(job.get("end", ""))):
            return _day(last, first=False)
        return None if job.get("end") == "present" else job.get("end")
    return None


def _edu_value(f: dict, base: str, school: dict):
    start, end = _ym(school.get("start", "")), _ym(school.get("end", ""))
    if _EDU["school"].match(base):
        f["school_country"] = home_country(school)
        return school.get("school")
    if _EDU["degree"].match(base):
        own = [norm(x) for x in (school.get("field"), *(school.get("field") or "").split(" and ")) if x]  # never a neighbouring field
        same_field = {**f, "options": _of_this_state(degree_options(f.get("options") or [], school), school)}
        words = degree_words(school.get("level")) + [school.get("degree", "")]
        words += [f"{w} in {x}" for w in words[:3] for x in own]  # "Bachelor of Science in Mathematics", when the list has nothing plainer
        if f.get("editable") and len(f.get("options") or []) >= 100 and words[0] and \
                not any(f"{norm(o)} ".startswith(f"{norm(words[0])} ") for o in same_field["options"]):
            return words[0]  # read only in part: fill_field searches it
        if f.get("options") and not same_field["options"]:
            return None  # an empty list would read as a box without options
        return _choice(same_field, words)
    if _EDU["field"].match(base):
        if not (field := school.get("field")):
            return None
        if (alts := config.major_alternatives(field)):  # the applicant's own order; never a "closest" major from the LLM
            opts = f.get("options") or []
            if same_subject(field, alts):  # other names of the same major: fill_field also knows the list's "Other"
                whole = not (f.get("prompt") or f.get("editable") and len(opts) >= 100)
                return major_option(field, opts) or whole and next((o for a in alts if (o := named_together(a, opts))), None) or field
            # a list read only in part may still have "Finance" further down: fill_field searches it before it takes a merged entry
            merged = [] if f.get("editable") and len(opts) >= 100 else [shared_option(a, opts, alts) for a in alts]
            return own_major(field, opts) or listed_major(alts, opts) or next((o for o in merged if o), field)
        # Greenhouse loads long lists 100 at a time: not seen isn't not offered,
        # so fill_field searches the box for it
        # The same for Workday's prompt, which shows only its first entries: left to the LLM, Nanjing's box got the other school's
        # "Business Analytics"
        # "Chemistry and Applied Mathematics" has all the words of "Mathematics and Applied Mathematics"
        listed = major_option(field, f["options"]) if f["kind"] in CHOICE_KINDS and f.get("options") else field
        return listed or (field if f.get("prompt") or f.get("editable") and len(f.get("options") or []) >= 100 else None)
    if _EDU["state"].match(base):  # Seagate's "School State": the LLM once took Washington from the school's name
        state = (school.get("location") or "").rpartition(",")[2].strip()
        return next((o for n in (state, STATES.get(state)) if n and (o := best_option(n, f.get("options") or [], fuzzy=False))), None)
    if _EDU["minor"].match(base):
        return "" if base == "second major" else school.get("minor") or ""  # a site reading the resume made one up ("Computer Science, Micro-", Dayforce)
    if _EDU["graduated"].match(base) or _EDU["unfinished"].match(base):
        if not end:
            return None
        done = end < (date.today().year, date.today().month)
        yes = done if _EDU["graduated"].match(base) else not done
        named = [] if _EDU["unfinished"].match(base) else ["Graduated", "Completed", "Completed / Graduated"] if done else ["In Progress", "Currently Attending", "Incomplete / Still Attending"]
        return yes if f["kind"] == "checkbox_single" else _choice(f, ["Yes" if yes else "No", *named])
    if _EDU["gpa"].match(base):
        if (mark := re.sub(r"\s*/.*$", "", school.get("gpa") or "")):  # "3.70/4.00" → "3.70"
            if f["kind"] in CHOICE_KINDS and (opts := f.get("options")):
                return next((o for o in opts if norm(o) == norm(mark)), None) or gpa_range(mark, opts) or (mark if _in_part(f) else None)  # fill_field looks for it further down
            return mark
        # none is given for this school: another's, left there by the site's reading of the resume, goes now. Going back from the
        # last page to clear it cost Workday's draft the other school
        return "" if f.get("value") and f["kind"] in TEXT_KINDS and not f.get("required") else None
    if _EDU["start_month"].match(base) and start:
        return _choice(f, [_MONTHS[start[1] - 1], f"{start[1]:02d}", str(start[1])])
    if _EDU["start_year"].match(base) and start:
        return _choice(f, [str(start[0])])
    if _EDU["end_month"].match(base) and end:
        return _choice(f, [_MONTHS[end[1] - 1], f"{end[1]:02d}", str(end[1])])
    if _EDU["end_year"].match(base) and end:
        return _choice(f, [str(end[0])])
    if _EDU["start"].match(base) and start:
        return school.get("start") if f["kind"] == "date_parts" else _day(start, first=True) if f["kind"] == "date" else None
    if _EDU["end"].match(base) and end:
        return _day(end, first=False) if f["kind"] == "date" or f.get("typed") else school.get("end") if f["kind"] == "date_parts" else None
    return None


def _day(ym: tuple[int, int], first: bool) -> str:
    """The resume has months only; a calendar box (Dayforce) wants a day: the month's first or last."""
    return f"{ym[0]}-{ym[1]:02d}-{1 if first else calendar.monthrange(*ym)[1]:02d}"
