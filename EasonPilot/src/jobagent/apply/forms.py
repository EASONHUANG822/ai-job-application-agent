"""Form snapshots (extract.js), dropdown option discovery, and filling single fields."""
from __future__ import annotations

import calendar
import contextlib
import difflib
import json
import logging
import mimetypes
import os
import re
import threading
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from . import ui5

log = logging.getLogger("jobagent")

JS = Path(__file__).with_name("extract.js").read_text(encoding="utf-8")

TEXT_KINDS = {"text", "email", "tel", "url", "number", "date", "month", "textarea"}
CHOICE_KINDS = {"select", "radio", "buttons", "combobox", "checkbox"}
_NO_OPTIONS = re.compile(r"(?i)^(no options|no results|no matches|no items|loading|searching|type to search|start typing)")

# Headings of the repeated work / education sections (entries repeat them with a number: "Work History (Optional) 1").
# An employer "Your Experience", an employer "Professional Experience", an employer "Work or Other Experience", an employer
# "Work History (Optional)" / "Education (Required)", Ocean Spray "Job History", NCR Atleos "Where have you worked?" / "Schools Attended". Shared by the Workday entry counter and both review-page checks;
# extract.js names the entries with its own copy (ENTRY), keep the two in step.
_SECTION_TAG = r"(?:\s*\((?:optional|required)\))?"
WORK_SECTION = (r"(?:(?:your |professional )?(?:work (?:or other )?)?experience|(?:your )?(?:employment|work) (?:history|details?)|(?:your )?job history|where have you worked\??)"
                + _SECTION_TAG)
EDU_SECTION = r"(?:(?:your )?education|schools? attended)" + _SECTION_TAG


def work_section(text: str) -> str:
    """The name of the jobs' section on a page with this text. "My Experience" is the title of every Workday step of that kind;
    Sysco also calls the section and its entries so: only the numbers ("My Experience 1") tell."""
    return "my experience" if re.search(r"(?im)^\s*my experience \d+\s*$", text) else WORK_SECTION


# Marks the currently open dropdown's options with data-ja-opt=<index> and returns their texts.
# Selected "pills" of other Workday widgets also use promptOption, so anything inside a selected-items list is skipped.
# Avature's "Suggestions" under the skills box are buttons that stand on the page all the time and call themselves options too: they stood in front of every list's own entries, and made the ones that were closed or still empty look open.
_OPTIONS_JS = """() => {
  const sel = '[role="option"], [id*="-option-"], [data-automation-id="promptOption"], [id*="-select-row-"], .VirtualizedSelectOption, .cx-select__list [role="gridcell"], .sugInput-sug-span';
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                       return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-ja-opt]').forEach((e) => e.removeAttribute('data-ja-opt'));
  const picked = [];
  for (const e of document.querySelectorAll(sel)) {
    if (!vis(e) || e.closest('[data-automation-id="selectedItemList"], .Select-value, .select2-selection__choice, .SemanticSuggestions')) continue;
    if (picked.some((p) => p.contains(e) || e.contains(p))) continue;
    const t = (e.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!t || t === 'No Selection') continue;  // SuccessFactors' empty answer, listed first
    e.setAttribute('data-ja-opt', String(picked.length));
    picked.push(e);
  }
  return picked.map((e) => (e.innerText || '').replace(/\\s+/g, ' ').trim());
}"""


# Scroll the open dropdown's list one screen further (Workday renders only the options in view). True if it moved.
_SCROLL_OPTIONS_JS = """() => { const o = document.querySelector('[data-ja-opt]'); if (!o) return false;
  for (let a = o.parentElement; a; a = a.parentElement) {
    const s = getComputedStyle(a);
    if (/(auto|scroll)/.test(s.overflowY) && a.scrollHeight > a.clientHeight + 2) {
      const before = a.scrollTop; a.scrollTop = before + Math.max(40, a.clientHeight - 30); return a.scrollTop > before; } }
  return false; }"""

# The options that exist fill the open list from top to bottom: there are no others further down.
_ALL_DRAWN_JS = """() => { const all = [...document.querySelectorAll('[data-ja-opt]')]; if (!all.length) return true;
  const tall = all.reduce((n, e) => n + e.getBoundingClientRect().height, 0);
  for (let a = all[0].parentElement; a; a = a.parentElement) {
    const s = getComputedStyle(a);
    if (/(auto|scroll)/.test(s.overflowY) && a.scrollHeight > a.clientHeight + 2) return tall >= a.scrollHeight * 0.85; }
  return true; }"""

# Jump to the end of the open list (null), or back to where it was. Returns the position before.
_LIST_END_JS = """(back) => { const o = document.querySelector('[data-ja-opt]'); if (!o) return null;
  for (let a = o.parentElement; a; a = a.parentElement) {
    const s = getComputedStyle(a);
    if (/(auto|scroll)/.test(s.overflowY) && a.scrollHeight > a.clientHeight + 2) {
      const before = a.scrollTop; a.scrollTop = back === null ? a.scrollHeight : back; return before; } }
  return null; }"""


@dataclass
class Snapshot:
    fields: list[dict]
    buttons: list[dict]
    errors: list[str]
    captcha: bool
    url: str
    title: str
    text: str
    frames: list[str]           # visible iframes ("host WxH"), for diagnosing stuck submits
    captcha_box: str = ""       # an "I'm not a robot" box inside the form: "open" | "done" (ticked by a person)
    wizard: dict | None = None  # the step of a UI5 wizard we are at (ui5.py): {"at": 2, "of": 5, "title": "Profile Information"}
    form_step: bool = False     # Avature's own mark of a page of the form: still there, so nothing was sent


def snapshot(page: Page, root: str | None = None) -> Snapshot:
    for attempt in range(4):
        try:
            snap = Snapshot(**page.evaluate(JS, root))
            if ui5.here(snap.url):
                ui5.read(page, snap)
        except PlaywrightError as e:
            # the page navigated mid-read (e.g. the confirmation page loading right after Submit), or the next one has no body
            # yet: read it again
            if attempt == 3 or not re.search(r"(?i)execution context was destroyed|navigat|frame was detached|of null \(reading 'querySelectorAll'\)", str(e)):
                raise
            page.wait_for_timeout(1500)
            continue
        seen: dict[tuple, int] = {}
        for f in snap.fields:  # position among same-label fields on this page
            k = (f["kind"], f.get("label") or "")
            f["nth"], seen[k] = seen.get(k, 0), seen.get(k, 0) + 1
            if (said := f.pop("said", None)) and not f.get("value"):
                f["value"] = next((name for t in said if (name := file_there(t))), "")
        return snap
    raise AssertionError("unreachable")


_FILE_KIND = r"\.(?:pdf|docx?|rtf|txt)"
# "Please name your file LastName_FirstName.pdf", "Download Consent-Form.pdf", "Job Description.pdf": what to send or to read, not what is there
_NOT_SENT = re.compile(r"(?i)(?<![a-z])(?:(?:first|last|full)[ _-]*name|e\.?g|examples?|samples?|please|name[ds]?|save[ds]?|uploads?|attach|download|fill|sign(?:ed)?|max|only|as|in|or|accept(?:ed|s)?|formats?|types?|templates?|forms?|\d+ ?mb|"
                       r"instructions?|guidelines?|guide|descriptions?|disclosures?|notices?|handbook|policy|policies|brochure|checklist|agreements?|consent|waiver|benefits|flyer|faqs?)(?![a-z])")
_WHAT_IT_IS = re.compile(r"(?i)(?:un)?official|resum[eé]|cv|curriculum|vitae|cover|letter|transcripts?|portfolio|your|my|the|of|file|documents?|attachments?|copy|required|optional|[^a-z]")


def file_there(said: str) -> str:
    """The name of a file that the site already holds, read from the words at an empty upload box; '' when they only tell what to send. A required box was
    taken for filled because it said "Accepted types: .pdf, .doc, .docx". One of the applicant's own files is known by its
    name, whatever stands before it. Any other name has to be all there is, so that a stranger's file still reaches the last check."""
    last = re.search(rf"(?i)[^\s/\\:]*[\w)\]-]{_FILE_KIND}$", said)  # "a .pdf" has no name
    if not last:
        return ""
    p = config.profile()
    known = [Path(str(v)).stem for r in [*(p.get("resumes") or {}).values(), {"pdf": p.get("transcript")}, p.get("transcripts") or {}] if isinstance(r, dict) for v in r.values()
             if v and re.search(rf"(?i){_FILE_KIND}$", str(v))]
    name = {norm(n) for n in ((p.get("name") or {}).get("first"), (p.get("name") or {}).get("last")) if n}
    for stem in known:  # may have blanks in it. "Transcript.pdf" may just as well say what to send
        if _WHAT_IT_IS.sub("", stem) and (m := re.search(rf"(?i)(?<!\w){re.escape(stem)}{_FILE_KIND}$", said)):
            return m[0]
    if name and name <= set(norm(last[0]).split()):  # his letters: Alex_Rivera_Cover_Letter.pdf
        return last[0]
    plain = re.fullmatch(rf"(?i)[^/\\,:\n]{{1,150}}{_FILE_KIND}", said) and len(re.findall(rf"(?i){_FILE_KIND}\b", said)) == 1
    return said if plain and not _NOT_SENT.search(said) and _WHAT_IT_IS.sub("", re.sub(rf"(?i){_FILE_KIND}$", "", said)) else ""


def norm(s) -> str:
    return re.sub(r"[^a-z0-9+]+", " ", str(s).lower()).strip()


_DEGREE_WORDS = {"bachelor", "bachelors", "master", "masters", "doctor", "doctorate", "phd", "associate", "associates", "mba"}
_NEGATION = {"not", "no", "never", "non"}
_DEGREE_LEVEL = {"bachelors": "bachelor", "masters": "master", "doctorate": "doctor", "phd": "doctor", "associates": "associate"}


def _conflicts(a: str, b: str) -> bool:
    """Near-identical strings that still mean different things: another degree level, or one of them negated."""
    wa, wb = set(a.split()), set(b.split())
    # "bachelor s degree" and "bachelors degree" are the same level: compare levels, not spellings
    la, lb = {_DEGREE_LEVEL.get(x, x) for x in wa & _DEGREE_WORDS}, {_DEGREE_LEVEL.get(x, x) for x in wb & _DEGREE_WORDS}
    if la and lb and not (la & lb):
        return True
    return bool(wa & _NEGATION) != bool(wb & _NEGATION)


def _close_left_open(page: Page) -> None:
    """SuccessFactors' lists stay when their box is left, over whatever is below, and take Escape only in that box. One that came
    late covered the next question or its own box (Fluor), 8 s each time."""
    if page.evaluate("() => { const box = document.querySelector('.rcmpaginatedselectinput[aria-expanded=\"true\"]');"
                     " if (!box || box === document.activeElement) return false; box.focus(); return true; }"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(100)


# ja-stays: a list that some sites keep in the page while it's shut, only invisible, or always in view: waited for once, not at every Escape
_STILL_DRAWN_JS = """() => { const boxes = [...document.querySelectorAll('[role="listbox"][id]:not([data-ja-stays])')].filter((l) => l.getClientRects().length)
    .map((l) => document.querySelector(`[role="combobox"][aria-controls="${CSS.escape(l.id)}"]`)).filter(Boolean);
  return !boxes.length ? '' : boxes.some((b) => b.getAttribute('aria-expanded') === 'false') ? 'shut' : 'open'; }"""


def close_list(page: Page) -> None:
    """Escape, so that no dropdown stays open over the next field. In a closed box of the older react-select it clears the
    choice instead: an employer's University, Degree and Field of Study were empty again after every pick."""
    _close_left_open(page)
    if page.evaluate("() => { const box = document.activeElement && document.activeElement.closest('.Select');"
                     " return !box || box.classList.contains('is-open'); }"):
        page.keyboard.press("Escape")
    # Eightfold draws its list for another 0.2 s: a pointer that comes over it by then keeps it open, on top of the next box
    for n in range(10):
        if not (drawn := page.evaluate(_STILL_DRAWN_JS)) or drawn == "open" and n > 1:  # one that Escape doesn't shut isn't waited for
            break
        page.wait_for_timeout(50)
    else:
        page.evaluate("() => document.querySelectorAll('[role=\"listbox\"][id]').forEach((l) => l.getClientRects().length && (l.dataset.jaStays = '1'))")


_NAMES_A_FIELD = re.compile(r"(master|bachelor|associate|doctor|ms|msc|bs|bsc|ma|ba|m s|b s)s?( s)?\b( of [a-z]+| degree)*( (m|b) ?(s|sc|a)\b)?( degree)? in "
                            r"(?!(progress|any|process|hand|stem|a |an |the |related|relevant|science$|arts$))")


# without an "in": "Master of Science Bioethics", taken for the M.S. beside a plain "MS"
_FIELD_AFTER = re.compile(r"(master|bachelor)s?( s)? of (science|arts) (law\b|math\b|"
                          r"(?!(degrees?|equivalent|general|other|honou?rs|level|programs?|programmes?|current(ly)?|complete(d)?|incomplete|pursuing|expected|received|"
                          r"earned|masters?|bachelors?|science|sciences|(under|post)graduate|diploma|awarded|conferred|obtained|thesis|major|candidate|student|engineering|graduated?|progress|enrolled)\b)[a-z]{5,})")


def names_a_field(option) -> bool:
    """A degree with a field of study in its name. What stands in brackets may be the site's own code for it: "(MASTSCI)"."""
    return bool(_NAMES_A_FIELD.match(norm(option)) or _FIELD_AFTER.match(norm(re.sub(r"\([^()]*\)", " ", str(option)))))


_US_DOLLAR = re.compile(r"^(?:usd )?(?:(?:us|u s|usa|united states(?: of america)?|american) )?(?:dollars?|usd)(?: (?:usd|us))?$|^usd (?:us|u s|usa|united states(?: of america)?)$")


_US_ISLANDS = re.compile(r"^(?:united states|u ?s(?: ?a)?)\b.*\b(?:minor|outlying|virgin|pacific)\b.*\bislands?\b")  # not "US - Rhode Island"


def best_option(want, options: list[str], fuzzy: bool = True) -> str | None:
    """Pick the option matching `want`: exact, then word-prefix, then whole-word containment, then fuzzy
    (never across degree levels or negations: "Master of Science" is not "Bachelor of Science")."""
    w = norm(want)
    if not w or not options:
        return None
    pairs = [(o, norm(o)) for o in options]
    if _US_DOLLAR.match(w):  # An employer's list of currencies has "USD Coin" as well
        if (dollar := next((o for o, n in pairs if _US_DOLLAR.match(n)), None)):
            return dollar
        pairs = [(o, n) for o, n in pairs if not re.search(r"\b(coin|tether|stablecoin|crypto\w*)\b", n)]
    if set(w.split()) & _DEGREE_WORDS and not _other_field(w):
        # a degree: never one naming another field, even as a prefix match (J&J: "Master of Science" picked
        # "Master of Science in Medicine or Surgery")
        pairs = [(o, n) for o, n in pairs if not _other_field(n)]
        if " in " not in w and not names_a_field(want):  # nor any field at all, when none was asked for: "... in Systems Engineering" beside "MS"
            pairs = [(o, n) for o, n in pairs if not names_a_field(o)]
    if "island" not in w:  # "United States" is the start of "United States Minor Outlying Islands", in a list that calls the country "USA"
        pairs = [(o, n) for o, n in pairs if not _US_ISLANDS.search(n)]
    exact = [o for o, n in pairs if n == w]
    if exact:
        return exact[0]
    prefix = [o for o, n in pairs if n and (n.startswith(w + " ") or w.startswith(n + " "))]
    if prefix:
        return min(prefix, key=len)
    contains = [o for o, n in pairs if n and (f" {w} " in f" {n} " or (len(n) > 4 and f" {n} " in f" {w} "))]
    if contains:
        return min(contains, key=len)
    if not fuzzy:
        return None
    words = set(w.split())
    if len(words) >= 2:  # "Computer Science" → "Computer and Information Science" (J&J's field-of-study list)
        within = [o for o, n in pairs if n and words <= set(n.split()) and not _conflicts(w, n)]
        if within:
            return min(within, key=len)
    close = [c for c in difflib.get_close_matches(w, [n for _, n in pairs], n=3, cutoff=0.75) if not _conflicts(w, c)]
    if set(w.split()) & _DEGREE_WORDS and "science" in w.split():  # letters alone made "Bachelor of Commerce" of it, beside "BS"
        close = [c for c in close if "science" in c.split()]
    if close:
        return next(o for o, n in pairs if n == close[0])
    for group in _SYNONYMS:  # same thing, different word
        if w in group:
            if (hit := next((o for o, n in pairs if n in group and n != w), None)):
                return hit
            # one synonym inside a longer option: "Personal Cell", but never "Mobile Landline"-style mixes,
            # nor "Lat. America Other", seen before the list had got to "United States"
            words_in = [o for o, n in pairs if any(f" {g} " in f" {_only_the_us(n) if 'america' in group else n} " for g in group) and not _conflicts(w, n)]
            if words_in:
                return min(words_in, key=len)
    level = next((lvl for lvl, words in _LEVELS.items() if set(w.split()) & words), None)
    if level:  # "Bachelor's degree" when the list only has abbreviations
        # "B.E/B.Tech", and the abbreviation in brackets: "Bachelor of Science (B.S.)"
        parts = {o: {norm(x).replace(" ", "") for x in re.split(r"[/,()]", o)} for o, _ in pairs}
        abbrs = _ABBREVIATIONS[level]
        if "science" in w.split():  # "Bachelor of Science" is "B.S." before "B.E."
            abbrs = sorted(abbrs, key=lambda a: a not in ("bs", "bsc", "ms", "msc"))
        for abbr in abbrs:
            if (hit := next((o for o, n in pairs if abbr in parts[o] and not _other_field(n)), None)):
                return hit
        # a general option of that level: "University/Bachelors Degree or Equivalent" (J&J)
        same = [o for o, n in pairs if set(n.split()) & _LEVELS[level] and not _conflicts(w, n) and not _other_field(n)]
        if same:
            return min(same, key=lambda o: (not re.search(r"\b(degree|science|engineering)\b", norm(o)), len(o)))
    return None


# what may stand in front of a major without making it another one: "Statistics / Business Analytics", "Master of Science
# Business Analytics", "52.1301 Business Analytics", "Business > Business Analytics"
_BEFORE_A_MAJOR = re.compile(r"(?i)([/,;:|(&+>)]|(?<!\w)[-\u2013\u2014]|\d[-.]?|\b(and|or|in|of|applied|general|other|degree|science|graduate|major|"
                             r"masters?|master['\u2019]s|bachelors?|bachelor['\u2019]s|m\.?s\.?c?\.?|b\.?s\.?c?\.?|ma|ba))\s*$")


def own_major(want: str, options: list[str]) -> str | None:
    """The applicant's own major. A word in front makes it another one: "Healthcare Business Analytics" isn't
    "Business Analytics", while "Statistics / Business Analytics" is."""
    words = r"[\W_]+".join(map(re.escape, norm(want).split()))

    def same(o: str) -> bool:
        m = re.search(rf"(?i)\b{words}\b", o) if words else None
        before = o[:m.start()] if m else ""
        return not before.strip() or bool(_BEFORE_A_MAJOR.search(before)) and not re.search(r"(?i)\bmba\b", before)
    return best_option(want, [o for o in options if same(o)], fuzzy=False)


def strict_option(want: str, options: list[str]) -> str | None:
    """The option that is `want`, alone or first in a list of names: "Business Administration/Management" and
    "Other (please specify)", but never "Business Education" for "Business", nor "Business and Personal/Financial
    Services Marketing Operations": what follows "and" may only be a name of its own."""
    w = norm(want)
    return next((o for o in options if norm(o) == w), None) or next(
        (o for o in options if w and norm(re.split(r"[/,;:(&–]|\s-\s|\band\b(?=(?:\W+\w+){1,2}\W*$)", o)[0]) == w), None)


_PLAIN_TAIL = r"and|or|general|gen|studies|related|other|field|fields|not|listed|please|specify|degree|major|undeclared|unspecified|any|all|analytics|data|finance|financial|commerce"
_NEAR_TAIL = r"management|economics|managerial|accounting|marketing|support|services|banking|insurance|investments?|real|estate|corporate"


def strict_major(want: str, options: list[str], near: bool | None = None) -> str | None:
    """strict_option for a major: "Business and Social Skills", "Business and Tourism" (Heidelberg) and "Business -
    Airline Transport" are subjects of their own. The applicant's order then goes on to Finance.
    `near`: only the plain name (False), only one with a neighbouring subject behind it, "Business - Accounting" (True), or the one, then the other."""
    words = r"[\W_]+".join(map(re.escape, norm(want).split()))

    def rest(o: str) -> str | None:
        m = re.match(rf"(?i)\W*{words}(?=\W|$)", o)
        return o[m.end():] if m else None
    # "Business Administration/Management" is how lists write Business Administration, no neighbour of it
    plain = _PLAIN_TAIL + "|management" * ("administration" in norm(want).split())
    for allowed in [plain] * (near is not True) + [f"{_PLAIN_TAIL}|management|managerial|corporate|support|services", f"{_PLAIN_TAIL}|{_NEAR_TAIL}"] * (near is not False):
        # "Business - Finance" before "Business - Management", and that before "Business - Accounting", a subject the applicant has not studied
        if (o := strict_option(want, [o for o in options if (r := rest(o)) is not None and re.fullmatch(rf"(?i)(\W*\b({allowed})\b)*\W*", r) and not _ANOTHER_MAJOR.search(r)])):
            return o
    return None


# Delek's "Business/Managerial Economics": one subject, economics, with two names
_ANOTHER_MAJOR = re.compile(r"(?i)\bmanagerial economics\b")


def listed_major(alts: list[str], options: list[str]) -> str | None:
    """The first of the applicant's replacements the list has: each by its plain name first. "Business", then "Finance", and only then
    "Business - Accounting": with "Finance" in the list, nobody who studies it takes the other."""
    return next((o for near in (False, True) for a in alts if (o := strict_major(a, options, near))), None)


def shared_option(want: str, options: list[str], alts: list[str] = ()) -> str | None:
    """One entry that stands for several majors, `want` among them: "Accounting / Finance" for "Finance".
    Not "Social Sciences (Economics/Finance)", nor "Business Administration / Finance": a longer name than one of `alts`, the
    applicant's own list, is a major they left out."""
    w, own = norm(want), [norm(a) for a in alts]
    for o in options:
        parts = [norm(p) for p in o.split("/")] if "/" in o and "(" not in o else []
        if w and w in parts and not _ANOTHER_MAJOR.search(o) and not any(p.startswith(a + " ") or p.endswith(" " + a) for p in parts for a in own):
            return o
    return None


_PLATFORM = (r"(facebook|linked ?in|twitter|x|instagram|tik ?tok|you ?tube|reddit|we ?chat|whats ?app|snapchat|threads|indeed|glassdoor|monster|"
             r"zip ?recruiter|handshake|google|bing|dice|wellfound|simplify|career ?builder)")
_NAMED_SOURCE = re.compile(r"(\s[-–—]\s|[–—:])\s*(?!please|specify|not listed)\S|\((?!please|specify|not listed)[\w.]+\)\W*$|"
                           rf"^[^(]*[/,|]\s*{_PLATFORM}\b", re.I)


# what a list hangs on a source without saying anything about it: the group in front and a code of
# consonants in brackets behind it, on nearly every line
_SOURCE_GROUP = re.compile(r"(?i)^(social (media|network(s|ing)?)( sites?)?|job (board|site)s?|online|internet|web ?sites?|digital( media)?|source) ?[-–—:/>] ?(?=\S)")
_SOURCE_CODE = re.compile(r"(?i)\s*\((?!(?:hr|pr|tv|fb|x|tw|zr|gd|cb|ln|lk|lnk|tt|yt|cl|rps|rp|rpc|vp|bbb|nbc|cbs|wsj|nyt|mstr|hs|cf)\))[b-df-hj-np-tv-z]{1,3}\)\s*$")


def _uncoded(options: list[str]) -> dict[str, str]:
    """{the entry without such a code: the entry}. A code says nothing where other lines carry it too, or where a search brought up this one line
    alone; one line's own may be short for a site or a person: "Social Media (KW)", and "(FB)" is so everywhere."""
    codes = [m[0].strip().lower() for o in options if (m := _SOURCE_CODE.search(o))]
    plain = lambda o: (m := _SOURCE_CODE.search(o)) and (len(options) == 1 or codes.count(m[0].strip().lower()) > 1)  # noqa: E731
    return {_SOURCE_CODE.sub("", o) if plain(o) else o: o for o in options}


def heard_option(want: str, options: list[str]) -> str | None:
    """strict_option for "how did you hear about us", where the rest of the name is a fact of its own: "Social Media" is the
    applicant's answer, "Social Media - Facebook" isn't. The company's own site stays that, whatever follows."""
    if not _PEOPLE.search(want):  # "Direct Applicant/Employee Referral", "Job Sites and Career Fairs": half of it isn't so
        options = [o for o in options if not _PEOPLE.search(o)]
    if re.fullmatch(_PLATFORM, want.strip(), re.I):  # a platform he named himself: "LinkedIn", "Job Board - LinkedIn", "LinkedIn Job Posting"; not "Indeed / LinkedIn"
        named = re.compile(rf"(?i)\b{re.sub(r'(?i)^linked ?in$', 'linked ?in', re.escape(want.strip()).replace(chr(92) + ' ', ' '))}\b")
        rest = {o: set(norm(named.sub(" ", _SOURCE_GROUP.sub("", bare))).split()) for bare, o in _uncoded(options).items() if named.search(o)}
        return next((o for o, left in sorted(rest.items(), key=lambda x: len(x[1]))
                     if left <= {"job", "jobs", "board", "boards", "posting", "post", "ad", "advertisement", "social", "media", "com", "www", "site", "website", "online", "internet", "network", "search", "page"}), None)
    if (spelled := {re.sub(r"(?i)\bweb site\b", "website", bare): o for bare, o in _uncoded(options).items()}).keys() != set(options):  # "Company Web Site": an employer
        return spelled.get(heard_option(_SOURCE_CODE.sub("", want), list(spelled)))  # his own entry may be written with the code
    if re.search(r"(?i)\b(web ?site|careers?|page)\b", want):
        # "Website - Corporate Website" beside "Website - Indeed": only the kind in front, the exact name after it
        if (own := next((o for o in options if norm(re.sub(r"(?i)^(web ?sites?|online|internet) ?[-–:/] ?", "", o)) == norm(want)), None)):
            return own
        # "Acme Company Website": the employer's own name in front changes nothing
        return strict_option(want, [o for o in options if not re.search(rf"(?i)\b{_PLATFORM}\b", o)]) or next((o for o in options if re.fullmatch(rf"(\w+ ){{1,3}}{re.escape(norm(want))}", norm(o))
                                                     and not _NAMED_SOURCE.search(o) and not re.search(r"(?i)\b(other|another|not|job|universit\w*|college|school|campus|alumni|partner|parent|client|previous|former|linked ?in|indeed|glassdoor|handshake|google|facebook)\b", o)), None)
    return strict_option(want, [o for o in options if norm(o) == norm(want) or not _NAMED_SOURCE.search(o)]) or \
        next((o for o in options if norm(o) == f"{norm(want)} other"), None)  # "Job Board - Other": a board, none of the named ones


_SITE_WORDS = {"website", "websites", "web", "site", "sites", "page", "pages", "career", "careers", "portal", "jobs", "com"}
_SITE_FILLER = _SITE_WORDS | {"corporate", "corp", "company", "official", "online", "our", "the", "s"}
_FIRM_ENDING = re.compile(r"(inc|llc|ltd|corp|corporation|co|plc|group|company|companies|holdings|usa|us|careers?|jobs|external|(?<=county)government|(?<=city)government|(?<=town)government|(?<=township)government|(?<=village)government|(?<=borough)government|(?<=parish)government)$")  # "Richland County Career Portal" at Richland County Government


def _names_of(company: str, url: str) -> set[str]:
    """How an employer may be written in its own list, without spaces: "halifaxhealth", "rli" for acmecorp, "bcbsm"."""
    words = [w for w in norm(company).split() if w != "the"]
    whole = {"".join(words), _tenant(url).replace("-", "")}
    out = {n for w in whole for n in (w, _FIRM_ENDING.sub("", w), _FIRM_ENDING.sub("", _FIRM_ENDING.sub("", w)))}
    initials = "".join(w[0] for w in words if w not in ("of", "and", "for"))
    return {n for n in out | ({initials} if len(initials) > 2 else set()) if len(n) > 1 and n not in _SITE_FILLER | {"job", "city", "county", "town", "village"}}


def own_site_option(company: str, options: list[str], url: str = "") -> str | None:
    """"Maximus_Website" at an employer: the employer's own site, which the applicant picks when nothing on their list is offered.
    However the list writes it: "Halifax Health Website" at halifaxhealth, "Corporate Website Acciona", "SitusAMC Careers",
    "Taylor Morrison Career Page(s)"; last, a bare "Website"."""
    if (coded := _uncoded(options)).keys() != set(options):
        return coded.get(own_site_option(company, list(coded), url))
    name, names = norm(company), _names_of(company, url)

    def rest(o: str) -> list[str]:
        return [w for w in norm(o).split() if w not in _SITE_FILLER]

    def named(o: str) -> bool:
        return bool(_SITE_WORDS & set(norm(o).split())) and "".join(rest(o)) in names

    def bare(o: str) -> bool:
        w = set(norm(o).split())
        if w & {"websites", "sites"} and w & {"career", "careers"}:
            return False  # "Career Websites" beside "Job Sites": the boards
        return bool(w) and not rest(o) and "jobs" not in w and (bool(w & {"website", "websites"}) or "web" in w and bool(w & {"site", "sites", "page"})
                                                                or bool(w & {"site", "sites", "page", "pages", "portal"}) and bool(w & {"career", "careers", "company", "corporate", "our"}))
    return next((o for o in options if name and re.fullmatch(rf"{re.escape(name)}(( com| corp| corporate| company| careers?)* (web ?site|careers?( (web ?)?(site|page))?)| com| corp(orate)? site)", norm(o))), None) or \
        next((o for o in options if _own_web_address(o, name, url)), None) or next((o for test in (named, bare) for o in options if test(o)), None)


def _tenant(url: str) -> str:
    """"som" in som.wd5.myworkdayjobs.com: the short name the employer goes by at its recruiting system."""
    host = (urlsplit(url or "").hostname or "").lower()
    return host.split(".")[0] if host.endswith((".myworkdayjobs.com", ".avature.net", ".icims.com")) else ""


def _own_web_address(option: str, name: str, url: str) -> bool:
    """"jobs.meijer.com" at an employer; "Acme Website" at an employer, whose jobs are at clearwateranalytics.wd1.myworkdayjobs.com."""
    site = _tenant(url)
    if m := re.fullmatch(r"(?:https?://)?(?:www\.|jobs\.|careers?\.)?([a-z0-9-]+)\.(com|org|net|edu|jobs)/?", option.strip().lower()):
        said = m[1].replace("-", "")
        # "SOM.com" at som.wd5.myworkdayjobs.com; som.org is somebody else's, and jobs.icims.com names nobody
        flat = name.replace(" ", "")  # "Bairdcareers.com"
        return bool(flat) and said in (flat, *(f"{flat}{x}" for x in ("careers", "jobs", "inc", "corp", "llc"))) or said == site and m[2] in ("com", "jobs") and site not in ("jobs", "job", "careers", "career")
    said = re.fullmatch(r"(.+?) (?:web ?site|careers? (?:web ?)?(?:site|page))", norm(option))
    return bool(said and len(site) > 3 and said[1].replace(" ", "") == site)


_STRONG_OTHER = re.compile(r"\b(medicine|surgery|health|laws?|nursing|music|education|pharmacy|divinity)\b")
_WEAK_OTHER = re.compile(r"\b(arts?|business|administration|management)\b")


def _other_field(n: str) -> bool:
    """A degree naming another field than CS / AI engineering: "Master of Science in Medicine or Surgery", "Master of
    Business Administration"; "Arts or Science" is a general one."""
    return bool(_STRONG_OTHER.search(n) or (_WEAK_OTHER.search(n) and "science" not in n.split()))


_LEVELS = {"bachelor": {"bachelor", "bachelors", "undergraduate"}, "master": {"master", "masters", "graduate"},
           "phd": {"phd", "doctorate", "doctoral", "doctor"}}
# most specific first: the applicant's degrees are a B.Eng. and an M.S.
# no "mba": a business degree is not the M.S. (Expedia: "Master of Science" fell through to MBA)
_ABBREVIATIONS = {"bachelor": ["beng", "be", "btech", "bs", "bsc", "ba"], "master": ["ms", "msc", "ma"],
                  "phd": ["phd", "dphil"]}


_SYNONYMS = [{"mobile", "cell", "cellular", "cell phone", "mobile phone", "cellphone"},
             # An employer lists "USA": "United States" matched nothing and the box ended up on "Other"
             {"united states", "united states of america", "usa", "u s a", "us", "u s", "america"}]
# the "s" of "u s" is no South: "America (U.S.)", "U.S. of America"
_ELSEWHERE_IN_AMERICA = re.compile(r"\b(?:lat|latin|latam|south|central|north|n|(?<!u )s|c) america\b|\bamerica (?:latina?|south|central|north)\b")
_NOT_THE_US = re.compile(r"\b(?:samoa|islands?|territor\w+|non|not|outside|excluding|except)\b")


def _only_the_us(n: str) -> str:
    """A country's name in a list, without what only sounds like the United States: "Lat. America Other", "US Virgin Islands". "North America - US" still names it."""
    return "" if _NOT_THE_US.search(n) else _ELSEWHERE_IN_AMERICA.sub(" ", n)


def _loc(page: Page, jid: str):
    return page.locator(f'[data-ja-id="{jid}"]').first


def is_locked(page: Page, f: dict) -> bool:
    """The question is still on the page, but the site has switched it off and left it empty."""
    try:
        loc = page.locator(f'[data-ja-id="{f.get("id")}"]')
        if not f.get("id") or loc.count() != 1 or not loc.is_visible():
            return False
        # a calendar is no input of its own: SAP's says "disabled" itself, Workday's has three boxes in it
        return loc.is_disabled() or f.get("kind") == "date_parts" and loc.evaluate("""e => { const own = [...e.querySelectorAll('input')];
            return e.disabled === true || own.length > 0 && own.every((x) => x.disabled); }""")
    except PlaywrightError:
        return False


def _leave_cx(loc) -> None:
    """Oracle's dropdowns empty themselves when Escape is pressed after a pick: take the focus away, so a later Escape doesn't reach them."""
    try:
        loc.evaluate("e => { if (e.classList.contains('cx-select-input')) e.blur(); }")
    except PlaywrightError:
        pass


def visible_option_texts(page: Page) -> list[str]:
    """Texts of the open dropdown's options; also tags them so click_option(i) can target one."""
    try:
        return page.evaluate(_OPTIONS_JS)
    except PlaywrightError:
        return []


def click_option(page: Page, index: int) -> None:
    page.locator(f'[data-ja-opt="{index}"]').first.click(timeout=5000)


# pre-filled dropdowns whose options are read again: resume parsing / drafts often hold a wrong pick
_RELOAD = re.compile(r"(?i)\bdegree\b|(visa|immigration) (status|type)")


def holds(page: Page, f: dict) -> str:
    """What stands in a box that can't be read any more: the site may put its own there and shut it, the state of a zip code."""
    try:
        return page.locator(f'[data-ja-id="{f.get("id")}"]').first.evaluate(
            "e => (typeof e.value === 'string' && e.value || [...e.querySelectorAll('input')].map((x) => x.value).join('')).trim()", timeout=2000)
    except PlaywrightError:
        return ""


# A box that is still shut, whose own list isn't there, beside a list that is: that list is another question's
_LIST_OF_ANOTHER_JS = """(e) => { const own = (e.getAttribute('aria-controls') || '').trim();
  return !!own && e.getAttribute('aria-expanded') === 'false' && !document.getElementById(own)
    && [...document.querySelectorAll('[role="listbox"][id]:not([data-ja-stays])')].some((l) => l.getClientRects().length  // a list of picked items is nobody's
      && document.querySelector(`[role="combobox"][aria-controls="${CSS.escape(l.id)}"]`)); }"""


def _open_box(loc, timeout: int) -> None:
    """Click a dropdown, and wait until the list of the one before it has gone: Eightfold takes 0.2 s to draw it away, and Lockheed's
    "Sex" was read as "Yes / No", the answers of the question above it."""
    _click_box(loc, timeout)
    try:
        for _ in range(20):
            if not loc.evaluate(_LIST_OF_ANOTHER_JS, timeout=1000):
                break
            loc.page.wait_for_timeout(50)
    except PlaywrightError:
        pass


def _click_box(loc, timeout: int) -> None:
    """When the widget draws its own value or placeholder over its input (Paylocity's "Select a
    state"), the input can't be hit: click the widget around it. Anything else in the way still raises."""
    around = loc.locator('xpath=ancestor::*[@aria-haspopup="listbox" or contains(@class, "Select-control") or '
                         'contains(@class, "ant-select-selector")][1]')  # An employer's input is 5px wide, under the value
    try:
        loc.click(timeout=2000 if around.count() else timeout)
    except PlaywrightError:
        if not around.count():
            raise
        around.first.click(timeout=timeout)


# thousands of names, loaded a page at a time: the filler types the name instead of reading them all
_SCHOOL_LIST = re.compile(r"(?i)school|university|college")
_TYPED_ONLY = re.compile(r"(?i)\btype to add skills\b|(^|— )\W*skills?\W*$|\bschool or university\W*$")


_PROMPT = re.compile(r"(?i)^\W*((please )?(select|choose|pick)( one| an? \w+)?)?\W*$")


def _settled(page: Page, most: int, seen: list[str] = ()) -> list[str]:
    """The open list's options as soon as some of them aren't in `seen` and they stop changing; after `most` ms, whatever
    is there. Fixed waits here took 40 s of a 98 s application."""
    last, still, waited = None, 0, 0
    while True:
        texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
        still = still + 1 if texts == last else 0
        last = texts
        # "Select One" alone is the head of a list still to come: Cumming's races were read as that one word
        if waited >= most or (still >= 2 and any(t not in seen and not _PROMPT.match(t) for t in texts)):
            return texts
        page.wait_for_timeout(50)
        waited += 50


_MARK_OPTIONS_JS = """() => { for (const e of document.querySelectorAll('[data-ja-old]')) e.removeAttribute('data-ja-old');
  for (const e of document.querySelectorAll('[data-ja-opt]')) e.setAttribute('data-ja-old', e.innerText.trim()); }"""
_NEW_OPTION_JS = "() => [...document.querySelectorAll('[data-ja-opt]')].some((e) => e.getAttribute('data-ja-old') !== e.innerText.trim())"
_FRESH_OPTIONS_JS = """() => [...document.querySelectorAll('[data-ja-opt]')]
  .filter((e) => e.getAttribute('data-ja-old') !== e.innerText.trim()).map((e) => +e.getAttribute('data-ja-opt'))"""
STEADY = 300  # ms a list has to stay the same: Workday draws the hits a few at a time


def bare(url: str) -> str:
    """An address without what may be private in it: SuccessFactors puts the key to the login behind the "?" (_s.crb)."""
    return re.split(r"[?#;]", url, maxsplit=1)[0]


class _Traffic:
    """What the page itself is asking its server (fetch, XHR, the next page): how many questions so far, and since when none is open.
    `sent`: everything that carried something off this computer, address only. `broke`: the errors of the page's own program."""

    def __init__(self, page: Page) -> None:
        self.open, self.started, self.marked, self.last = {}, 0, 0, time.monotonic()
        self.sent, self.broke = [], []
        page.on("request", self._sent)
        page.on("popup", lambda p: self.sent.append(f"POPUP {bare(p.url)}"))  # what a second window sends doesn't show here
        page.on("pageerror", lambda e: self.broke.append(re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "…", str(e).split("\n")[0])[:200]))
        page.on("requestfinished", self._over)
        page.on("requestfailed", self._over)

    def _sent(self, r) -> None:
        if r.method != "GET" or bare(r.url).endswith(".dwr"):  # a call to SuccessFactors' server, whichever way it goes
            self.sent.append(f"{r.method} {bare(r.url)}")
        if r.resource_type in ("xhr", "fetch", "document"):
            self.open[r] = time.monotonic()
            self.started += 1

    def _over(self, r) -> None:
        if self.open.pop(r, None):
            self.last = time.monotonic()

    def quiet(self, ms: float) -> bool:
        """Every question has been answered for `ms`. One without an answer after 20 s isn't about the form."""
        now = time.monotonic()
        return all(now - t > 20 for t in self.open.values()) and now - self.last >= ms / 1000


_TRAFFIC: "weakref.WeakKeyDictionary[Page, _Traffic]" = weakref.WeakKeyDictionary()


def traffic(page: Page) -> _Traffic:
    if page not in _TRAFFIC:
        _TRAFFIC[page] = _Traffic(page)
    return _TRAFFIC[page]


def _mark_options(page: Page) -> None:
    """Remember what the open list shows now: until something else is there, the old hits aren't the answer to a new search."""
    visible_option_texts(page)
    net = traffic(page)
    net.marked = net.started
    try:
        page.evaluate(_MARK_OPTIONS_JS)
    except PlaywrightError:
        pass


def _until_answered(page: Page, most: int, over: Callable[[], bool] = lambda: False, want: str = "",
                    found: Callable[[list[str]], object] = bool, early: int = 900, floor: int = 1800) -> list[str]:
    """What the open list shows once it can be relied on. At once when `over()` holds (the site picked by itself) or something
    new (since _mark_options) reads exactly `want`; after `early` ms when `found` takes one of the new hits and nothing has
    changed for STEADY ms. "Nothing found" is only believed after `floor` ms: hits drawn half a second after the server had
    answered, or in two batches, were missed."""
    net, last, since, t0 = traffic(page), None, 0.0, time.monotonic()
    while (now := (time.monotonic() - t0) * 1000) < most and not over():
        texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
        try:
            new = bool(texts) and bool(page.evaluate(_NEW_OPTION_JS))
        except PlaywrightError:
            new = False
        if texts != last:
            last, since = texts, now
        if new and want and any(norm(t) == norm(want) for t in texts):
            break
        calm = now - since >= STEADY and (net.quiet(STEADY) or net.started == net.marked)
        if calm and now >= (early if new and found(texts) else floor):
            break
        page.wait_for_timeout(50)
    return visible_option_texts(page)


def _click_text(page: Page, option: str) -> bool:
    """Click the option that reads so now. A number read earlier may belong to another one by now: with hits still being drawn
    above it, "Finance and Law 1" was clicked for "Finance"."""
    texts = visible_option_texts(page)
    if option not in texts:
        return False
    try:
        click_option(page, texts.index(option))
    except PlaywrightError:
        return False  # the list may have closed because the selection already happened
    return True


def _whole_list(page: Page, first_page: bool = False, top: list[str] | None = None) -> list[str]:
    """Every option of the open list. Three kinds: all in the page at once, drawn only where in view (Workday), or loaded
    a page at a time when scrolled to the end (Greenhouse's majors; `first_page` stops there early)."""
    texts, back = list(top or _settled(page, 700)), None
    for _ in range(40):  # long lists render a screenful at a time
        if not page.evaluate(_SCROLL_OPTIONS_JS):
            break
        fresh = [t for t in _settled(page, 250, texts) if t not in texts]
        if fresh or back is not None:
            texts += fresh
            continue
        if len(texts) < 20:  # the lists that load more at their end give 25 or more at a time
            if page.evaluate(_ALL_DRAWN_JS):
                break
            # drawn only where in view, and slowly: 16 degrees were read as 6 when a screenful took 0.3 s
            if fresh := [t for t in _settled(page, 700, texts) if t not in texts]:
                texts += fresh
                continue
            break
        # a screen further shows nothing new: the page has them all, unless the end of the list loads more
        back = page.evaluate(_LIST_END_JS, None)
        for _ in range(1 if first_page else 12):
            now = _settled(page, 600, texts)
            fresh = [t for t in now if t not in texts]
            if not fresh or not set(texts) <= set(now):
                break
            texts += fresh
            page.evaluate(_LIST_END_JS, None)
        if set(texts) <= set(now):
            break
        page.evaluate(_LIST_END_JS, back)  # it only draws what is in view after all: go on screen by screen
        texts += [t for t in _settled(page, 250, texts) if t not in texts]
    return texts


def load_dropdown_options(page: Page, fields: list[dict], limit: int = 1000, filled: bool = False) -> None:
    """Open each empty custom dropdown once to read its options. Type-ahead ones (no list until typing) stay empty.
    `filled`: also the ones that show a pick (a saved draft whose answer has to be worked out again)."""
    read: dict[str, tuple[list[str], list[str]]] = {}  # question → (what its list showed first, all of it)
    same: set[str] = set()  # questions seen again with the very same list
    for f in fields:
        prefilled_degree = bool(f.get("value")) and _RELOAD.search(f.get("label") or "")
        # SuccessFactors keeps the answers of the last application there: without the list, "In Progress" didn't look like the
        # planned "No", and "I am not a protected veteran" not like the best the list offers
        if f["kind"] != "combobox" or f.get("options") or (f.get("value") and not prefilled_degree and not filled and not f.get("paged")):
            continue  # pre-filled degree dropdowns are re-read: resume parsing often picks the wrong level
        if f.get("prompt") and _TYPED_ONLY.search(f.get("label") or ""):
            continue  # Workday shows "No Items." there until something is typed: opening it read nothing
        if (known := read.get(f.get("label") or "")) and f["label"] in same:
            # the third entry of the same kind: opening its lists too showed nothing new, 0.9 s each
            f["options"], f["option_count"] = list(known[1][:limit]), len(known[1])
            continue
        loc = _loc(page, f["id"])
        try:
            if f.get("ui5"):
                ui5.load_options(page, f, limit)
                continue
            loc.scroll_into_view_if_needed(timeout=3000)
            _open_paged(page, loc) if f.get("paged") else _open_box(loc, 3000)
            # a list that opens on a click always has something: Workday's took over 0.7 s to come and was read as empty
            slow = 700 if f.get("editable") or f.get("prompt") else 3000
            top = _settled(page, slow)
            if top and read.get(f.get("label") or "", ([],))[0] == top:
                # the same question in the next entry, with the same list: an employer asks for six skills in each of three
                # languages, and reading 21 lists to the end took 29 s
                f["options"], f["option_count"] = list(read[f["label"]][1][:limit]), len(read[f["label"]][1])
                same.add(f["label"])
                continue
            if f.get("searches"):
                if not (texts := _all_hits(page, top)):
                    continue  # the first ten of a long list are not its choices: the filler types the answer
                f["options"], f["option_count"] = texts, len(texts)
                continue
            texts = _whole_list(page, first_page=bool(_SCHOOL_LIST.search(f.get("label") or "")), top=top) if top else []
            if not texts and f.get("editable") and not asks_school(f.get("label") or ""):
                # Ashby's lists open on a key, not on a click: an employer's ten sponsorship answers were never read, the
                # planner wrote "No" and nothing matched
                loc.press("ArrowDown", timeout=2000)
                texts = _whole_list(page)
            if _RELOAD.search(f.get("label") or "") and len(texts) >= 6 and not f.get("paged"):
                # lists that don't scroll as a container: walk them by keyboard, to the end (J&J / an employer list
                # hundreds of international degrees before the bachelor's ones; it stops once nothing new shows)
                texts += _arrow_scan(page, texts, batches=150)
            f["options"], f["option_count"] = texts[:limit], len(texts)
            if top and f.get("label"):
                read[f["label"]] = top, texts
            if f.get("paged") and not texts:
                log.info("   「%s」的选项没有读到", (f.get("label") or "")[:60])
        except PlaywrightError as e:
            if f.get("paged"):
                log.info("   「%s」的选项没有读到：%s", (f.get("label") or "")[:60], str(e).splitlines()[0][:100])
        finally:
            close_list(page)
            page.wait_for_timeout(50)


def _arrow_scan(page: Page, seen: list[str], want: str | None = None, batches: int = 30) -> list[str]:
    """Press ArrowDown through an open list so it renders the options further down. Returns the new option texts;
    with `want`, stops at the first batch that shows a matching option (still highlighted, not picked)."""
    new, stale = [], 0
    for _ in range(batches):
        for _ in range(5):
            page.keyboard.press("ArrowDown")
        page.wait_for_timeout(150)
        texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
        fresh = [t for t in texts if t not in seen and t not in new]
        new += fresh
        if want is not None and best_option(want, texts):
            break
        stale = 0 if fresh else stale + 1
        if stale >= 2:
            break
    return new


def _set_input_checked(page: Page, jid: str, want: bool = True) -> None:
    el = _loc(page, jid)
    if el.evaluate("e => e.matches('button.cx-select-pill-section:not([role])')"):  # Oracle's "+" pills
        if (el.get_attribute("aria-pressed") == "true") != want:
            el.click(timeout=5000)
        return
    if el.evaluate("(e, want) => e.tagName === 'OPTION' && (e.selected = want, e.parentElement.closest('select')"
                   ".dispatchEvent(new Event('change', {bubbles: true})), true)", want):  # a list where several can be chosen
        return
    if el.is_checked() == want:
        return
    eid = el.get_attribute("id")
    if eid:
        lab = page.locator(f'label[for="{eid}"]').first
        if lab.count() and lab.is_visible():
            with contextlib.suppress(PlaywrightError):  # the label can lie under something else: then the box itself, below
                lab.click(timeout=5000)
            if el.count() and el.is_checked() == want:
                return
    try:
        el.set_checked(want, force=True, timeout=5000)
    except PlaywrightError:
        if not el.count():
            return  # it was clicked and drawn anew: Paylocity's "Other" turns into a text box; waiting for it took 15 s
        el.evaluate("e => e.click()", timeout=5000)


def _search_terms(value: str) -> list[str]:
    """Type-ahead searches are often prefix matches: try the value, then without a leading article, then shorter."""
    terms = [value, re.sub(r"(?i)^(the|a|an)\s+", "", value)]
    words = terms[-1].split()
    if len(words) > 3:
        terms.append(re.sub(r" (?:in|of|at|and|for|the)$", "", " ".join(words[:3])))  # "Lincoln University in" found nothing
    plain = " ".join(re.sub(r"[^\w\s.,&'()/+-]|\+\d+", " ", value).split())
    if plain != " ".join(value.split()):
        terms.insert(0, plain)  # "🇺🇸 +1 United States of America" (Dayforce) is found by the country's name only
    return list(dict.fromkeys(t for t in terms if t))


def school_named(a: str, b: str) -> bool:
    """"Lincoln University-St Louis", never "Nanjing Technology University" for Nanjing University."""
    words = [{"st" if w == "saint" else w for w in norm(x).split()} - {"in", "of", "at", "the", "main", "campus"} for x in (a, b)]
    return words[0] == words[1]


# What a school list calls "my school isn't here": usually "Other"; Eversource asks for "Not Found"; Jefferson Health has only "Unknown School Conv"
UNLISTED_SCHOOL = ["Other", "Not Found", "Not Listed", "School Not Listed", "Other - Not Listed", "Unknown School"]
_UNLISTED_RE = re.compile(r"^((the|my|school|university|college)( is)? )?others?\b(?! university college$)|\bnot (listed|found|(on|in) (the |this |our )?list)\b|^not available$|"  # Turner's
                          r"^(school|university|college|institution) unknown$|^unknown (school|university|college|institution)( conv(ersion)?)?$")
_FILLER = set("other others my your the a an this our school schools university universities univ college colleges institution institutions institute is was not listed found available on in list "
              "unknown conv conversion please specify provide enter type write state name its below above next field box manually or and of if here".split())
_US = {"united states", "united states america", "united states of america", "usa", "us", "u s", "u s a", "america"}
_ABROAD = {"foreign", "foreign country", "international", "non us", "non u s", "outside us", "outside u s", "outside united states"}


def _besides_other(text: str) -> str | None:
    """What a "my school isn't here" option says besides that: "" for "Other (School Not Listed)", "angola" for "Other - Angola"
    and "Angola - Not Listed", None for an option of another kind. A chosen entry ends with its own delete sign; a number in
    front keeps it at the top of the list."""
    said = re.sub(r"^\d+ (?=\D)", "", norm(re.sub(r"\s+[x×]$", "", str(text or "").strip())))
    return " ".join(w for w in said.split() if w not in _FILLER) if _UNLISTED_RE.search(said) else None


def is_unlisted_school(text: str) -> bool:
    """A school list's "my school isn't here" option, however it is put: "Other (School Not Listed)", "NOT LISTED / NOT ON
    THIS LIST". One test for filling and for checking."""
    return _besides_other(text) == ""


def unlisted_option(f: dict, texts: list[str]) -> str | None:
    """"My school isn't here" among these. A list with one for each country has "Other - Angola" first, and LincolnU got that
: the one for the school's own country, else one that names no place at all."""
    home = norm(f.get("school_country") or "")
    same = (_US if home in _US else {home}) - {""}
    return next((t for t in texts if _besides_other(t) in same), None) or \
        (home and home not in _US and next((t for t in texts if _besides_other(t) in _ABROAD), None)) or \
        min((t for t in texts if is_unlisted_school(t)), key=lambda t: "unknown" in norm(t), default=None)  # An employer: "Other Foreign School" beside "Other US School"


# Majors many discipline lists leave out, and the broader fields they sit in. Earlier picks of the closest field were accepted.
_MAJOR_LABEL = re.compile(r"(?i)field of study|\bmajor\b|discipline|area of study")
_BROADER_MAJOR = [
    (re.compile(r"(?i)artificial intelligence|machine learning|\bai\b"),
     ["Computer Science", "Computer Engineering", "Computer and Information Science", "Engineering"]),
    (re.compile(r"(?i)data science|analytics"), ["Data Science", "Statistics", "Computer Science", "Mathematics"]),
]


def broader_majors(value: str) -> list[str]:
    # "Mathematics and Applied Mathematics" finds nothing in a list that has "Mathematics"
    first = [value.split(" and ")[0].strip()] if " and " in (value or "") else []
    return first + next((alts for pat, alts in _BROADER_MAJOR if pat.search(value or "")), [])


# Words that name no subject of their own in an entry of a list of majors
_NO_SUBJECT = set("and or of in the for a an with to general gen other others related studies study science sciences pure applied theoretical field fields major majors degree "
                  "program programs concentration emphasis bachelor bachelors master masters undergraduate graduate not listed please specify any all".split())
_SAME_WORD = {"math": "mathematics", "maths": "mathematics", "mathematical": "mathematics"}
_COMPUTING_WORDS = set("computer computers computing information systems technology software artificial intelligence machine learning robotics ai".split())
_OTHER_MAJOR = re.compile(r"(?i)^(\d+ ?[-–.] ?)?(others?( (major|field|field of study|area of study|discipline))?( ?[-–(/] ?((please )?specify|(major )?not listed)\)?)?|"
                          r"((major|field of study|discipline|my major is) )?not listed)$")


_CODE = re.compile(r"^\s*([A-Z][A-Z0-9]{2,11})\s+[-\u2013]\s+(?=.*[a-z])")


def _without_code(text: str) -> str:
    """"APPLDMATH - Applied Mathematics" without the code of the site's own list, when that is the name shortened. "MBA - Finance" says more than "Finance" and stays."""
    text = str(text or "")
    if not (m := _CODE.match(text)):
        return text
    rest = iter(text[m.end():].lower())
    return text[m.end():] if all(c in rest for c in m[1].lower()) else text


def _major_words(text: str) -> list[str]:
    return [_SAME_WORD.get(w, w) for w in norm(re.sub(r"['\u2019]s\b", "", _without_code(text))).split()]


def other_subject(want: str, option: str) -> bool:
    """`option` names a subject that isn't in `want`: "Chemistry and Applied Mathematics" for "Mathematics and Applied Mathematics". Computing has many names: "Computer and Information Science"."""
    own = set(_major_words(want))
    known = own | _NO_SUBJECT | (_COMPUTING_WORDS | {"cs", "it"} if own & {"computer", "computing", "artificial"} else set())
    return any(w not in known for w in _major_words(option) if (len(w) > 2 or w in ("ed", "cs", "it", "ee")) and w.isalpha())  # "Math Ed." trains teachers


def same_subject(own: str, alts: list[str]) -> bool:
    """The replacements are other names of the major itself ("Mathematics and Statistics" for mathematics), not majors that may stand in for it
    ("Finance" for "Business Analytics")."""
    subject = set(_major_words(own)) - _NO_SUBJECT
    return bool(alts) and all(subject & set(_major_words(a)) for a in alts)


def named_together(name: str, options: list[str]) -> str | None:
    """A replacement that names two subjects, however the list joins them: "Mathematics / Statistics" for "Mathematics and Statistics". Not "Applied
    Mathematics and Statistics", nor "Mathematics - Statistics", which is the second one alone."""
    words = lambda x: sorted(w for w in _major_words(x) if w not in ("and", "or", "the", "general"))  # noqa: E731
    return next((o for o in options if norm(_without_code(o)) == norm(name)), None) or next(
        (o for o in options if words(o) == words(name) and not re.search(r"\s[-\u2013\u2014]\s|[:(>]", _without_code(o))), None)


def major_option(want: str, options: list[str]) -> str | None:
    """The applicant's own major in a list of majors: the very name, else one of the two it is made of ("Mathematics", "Applied Mathematics"), else
    another way to write it ("Math/Science", "Mathematics, General"). Never one with a subject beside it that the applicant didn't study."""
    subject = set(_major_words(want)) - _NO_SUBJECT
    fits = {o: " ".join(words) for o in options if subject & set(words := _major_words(o)) and not other_subject(want, o)}
    names = [" ".join(_major_words(x)) for x in dict.fromkeys([want, *re.split(r"\s+(?:and|&)\s+", want or "")])]
    return next((o for n in names for o, said in fits.items() if said == n), None) or \
        next((o for n, loose in [*((n, False) for n in names), (names[0], True)] if (hit := best_option(n, [*fits.values()], loose))
              for o, said in fits.items() if said == hit), None)


def _own_subject(value: str) -> bool:
    """The value is a major of the applicant's, or part of its name: the box may as well ask for the "closest major city"."""
    names = [str(e.get("degree") or "").split(" in ", 1)[-1] for e in config.profile().get("education") or []]
    return bool(norm(value)) and any(f" {norm(value)} " in f" {norm(n)} " for n in names)


_STATES = dict(zip("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX "
                   "UT VT VA WA WV WI WY".split(), (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|"
    "Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|"
    "New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|"
    "South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming").split("|")))
_STATE_LABEL = re.compile(r"(?i)\b(state|province)\b")


def _other_state_name(f: dict, value: str) -> str | None:
    """"MO" for "Missouri" and the other way round, in a box for a state: one Paylocity form lists the codes for the home
    address and the full names for the school."""
    if not _STATE_LABEL.search(f.get("label") or ""):
        return None
    return _STATES.get(value.strip().upper()) or next((code for code, name in _STATES.items() if norm(name) == norm(value)), None)


_STREET_WORDS = {"boulevard": "blvd", "street": "st", "avenue": "ave", "av": "ave", "road": "rd", "drive": "dr", "lane": "ln", "court": "ct", "place": "pl", "parkway": "pkwy",
                 "highway": "hwy", "circle": "cir", "terrace": "ter", "north": "n", "south": "s", "east": "e", "west": "w", "saint": "st"}


_FLAT = re.compile(r"(?i),?\s*(?:#|\b(?:apt|apartment|unit|ste|suite)\b\.?)\s*#?\s*((?=[\w-]*\d)[\w-]+|[a-z])\b")
_IN_THE_US = re.compile(r"(?i)[\s,]*\b(united states( of america)?|u\.?s\.?a?\.?)\s*$")


def _address(s: str) -> tuple[list[str], list[str], str, str]:
    """The words of its street (none when no comma ends it), all of its words down to the state, its zip code, its flat."""
    flat, s = _FLAT.search(s), _IN_THE_US.sub("", _FLAT.sub("", s))
    for code, name in sorted(_STATES.items(), key=lambda x: -len(x[1])):
        s = re.sub(rf"(?i)\b{name}\b", code, s)
    number, _, rest = s.strip().partition(" ")
    zips = re.findall(r"\b(\d{5})(?:-\d{4})?\b", rest)
    s = f"{number} " + re.sub(r"\b\d{5}(-\d{4})?\b", " ", rest)
    words = lambda x: [_STREET_WORDS.get(w, w) for w in norm(x).split()]  # noqa: E731
    return words(s.partition(",")[0]) if "," in s else [], words(s), zips[-1] if zips else "", flat[1].lower() if flat else ""


def same_address(want: str, options: list[str]) -> str | None:
    """The suggestion for this very street and number, or none: to the letters "310 S" was nearer to 310 N than its own entry with a
    nine-digit zip code. The same street and number stand in other towns too, and
    behind one door the other flats: the zip code has to be the same, or, where one of the two has none, town and state; and a flat his own."""
    line, mine, code, flat = _address(want)
    home = config.profile()["contact"].get("address") or {}
    if not code and mine == (own := _address(", ".join(str(home.get(k) or "") for k in ("street", "city", "state", "zip"))))[0]:
        line, mine, code, _ = own  # the street alone: the rest of it is on file
    state = lambda w: w[-1] if w and w[-1].upper() in _STATES else ""  # noqa: E731
    fits = []
    for i, o in enumerate(options):
        its_line, its, its_code, its_flat = _address(o)
        n = len(street := line or its_line or its)
        if not mine[:n] == its[:n] == street or its_flat not in ("", flat):
            continue
        if code == its_code if code and its_code else state(its) in ("", state(mine) or state(its)) and set(its[n:]) <= {*mine[n:], state(its)}:
            fits.append((not its_flat, not its_code, i))
    return options[min(fits)[2]] if fits else None


def _fill_combobox(page: Page, f: dict, value: str) -> str | None:
    """Pick an option in a custom dropdown / type-ahead. A school must match by name, else "Other" (if offered);
    a major the list doesn't have takes the broader field it belongs to."""
    if f.get("editable") and re.match(r"\d+[a-zA-Z]? +[^\W\d]", value) and re.search(r"(?i)\baddress\b", f.get("label") or ""):
        got = []
        pick = lambda texts: got.append(same_address(value, texts)) or got[-1]  # noqa: E731
        if (err := _fill_combobox_once(page, f, value, False, pick)) is None:
            f["picked"] = got[-1]
        else:  # typed to search for it: "310 N Maple" would stay there, and the second try took it for the whole address
            _loc(page, f["id"]).fill("", timeout=5000)
        return err
    if (picks := _own_picks(f, value)):
        listed, heard = f.get("options") or [], _HEARD_LABEL.search(f.get("label") or "")
        # The whole list is known: no blind tries. A box one can type in may show only part of a long list, but a dozen
        # sources are all there are: an employer's seven were searched for twelve names, one after the other, 3 min
        if listed and f.get("option_count", 0) < (30 if heard else 100) and (heard or not f.get("editable")):
            picks = [p for p in picks if p[1](listed)]
            if not picks:
                gone = "没有允许选的来源" if heard else "列表里没有你指定的选项" if config.major_alternatives(value) else f"下拉框里找不到 {value!r}"
                return f"{gone}（这个列表只有：{'、'.join(listed[:12])}）"

        def once(v: str, pick: Callable) -> str | None:
            got: list[str | None] = []
            if (e := _fill_combobox_once(page, f, v, False, lambda texts: got.append(pick(texts)) or got[-1])) is None and got and got[-1]:
                f["picked"] = got[-1]  # what stands there now: "Business (General)", not the "Business" looked for
            return e
        return _fill_first(page, f, picks, once)
    school = asks_school(f.get("label") or "")
    twin = _other_state_name(f, value)
    if twin and not f.get("editable"):
        return _fill_combobox_once(page, f, value, False, lambda texts: best_option(value, texts, fuzzy=False) or best_option(twin, texts, fuzzy=False))
    err = _fill_combobox_once(page, f, value, school)
    if err and twin:
        close_list(page)
        err = _fill_combobox_once(page, f, twin, False)
    if err and school and not is_unlisted_school(value):
        for fallback in UNLISTED_SCHOOL:
            close_list(page)
            if fallback == UNLISTED_SCHOOL[-1] and _fill_combobox_once(page, f, value, school) is None:
                return None  # as in _fill_prompt
            close_list(page)
            got = []
            pick = lambda texts: got.append(unlisted_option(f, texts)) or got[-1]  # noqa: B023, E731 - "OTHERS" too (Hyundai, 2026-12-27)
            if _fill_combobox_once(page, f, fallback, True, pick) is None:
                log.info("   「%s」的列表里没有「%s」，选了「%s」", (f.get("label") or "")[:50], value[:40], got[-1])
                f["picked"] = got[-1]
                return None
    if err and not school and _MAJOR_LABEL.search(f.get("label") or ""):
        for broader in broader_majors(value):
            close_list(page)
            if _fill_combobox_once(page, f, broader, False) is None:
                f["picked"] = f.get("picked") or broader
                log.info("   「%s」的列表里没有「%s」，选了「%s」", (f.get("label") or "")[:50], value[:40], f["picked"])
                return None
    if err and _DECLINES.search(value):
        # planned before the list was read: an employer offers "I do not wish to answer", "Prefer not to say"
        got = []
        pick = lambda texts: got.append(next((t for t in texts if _DECLINES.search(t)), None)) or got[-1]  # noqa: E731
        close_list(page)
        if _fill_combobox_once(page, {**f, "editable": False}, value, False, pick) is None:
            f["picked"] = got[-1]
            return None
    if err and _PHONE_TYPE.search(f.get("label") or ""):
        # An employer's Workday offers only "Main": any type will do for the one number given
        for alt in ("Main", "Primary", "Personal", "Home", "Other"):
            close_list(page)
            if _fill_combobox_once(page, f, alt, False) is None:
                return None
    return err


_DECLINES = re.compile(r"(?i)^(i )?(decline|prefer not|choose not|(do not|don.t) (wish|want|care)) ?(to (answer|say|disclose|identify|self|state|specify|respond|provide)|$)")
_PHONE_TYPE = re.compile(r"(?i)phone (device )?type|type of phone|phone device")
_SCHOOL_LABEL = re.compile(r"(?i)school|university|institution|college")
# "Which campus event or university career fair did you attend?" is not a school box
PAST_EVENT = re.compile(r"(?i)career fair|\b(campus|recruiting)\b.*\bevents?\b|\bevents?\b.*\b(campus|recruiting|attend)|info(rmation)? session")


def asks_school(label: str) -> bool:
    return bool(_SCHOOL_LABEL.search(label)) and not PAST_EVENT.search(label)


def _own_picks(f: dict, value: str, merged: bool = True) -> list[tuple[str, Callable]]:
    """(text to look for, option chooser) in order, for the two questions where the applicant listed what may be
    picked, and for a major of theirs without such a list; [] for any other field. `merged`: at the very end also an entry that
    stands for several majors, or the list's "Other"."""
    label = f.get("label") or ""
    strict = lambda vs: [(v, lambda texts, v=v, near=near: strict_major(v, texts, near)) for near in (False, True) for v in vs]  # noqa: E731 - as in listed_major
    if _HEARD_LABEL.search(label):
        picks = [(v, lambda texts, v=v: heard_option(v, texts)) for v in f.get("heard") or config.heard_options()]
        # the list is often read only while filling, one level after the other: the employer's own site is known there too
        own = [(who, lambda texts: own_site_option(who, texts, url)) for who, url in [f.get("employer_site") or ("", "")] if who]
        return picks + own + [(v, lambda texts, v=v: heard_option(v, texts)) for v in f.get("heard_last") or []]
    alts = config.major_alternatives(value) if _MAJOR_LABEL.search(label) else []
    if alts and not same_subject(value, alts):
        shared = [(v, lambda texts, v=v: shared_option(v, texts, alts)) for v in alts] if merged else []
        if value in alts:  # already one of the replacements: "Business" is not "Agricultural Business and Management" (Seagate)
            return strict(alts[alts.index(value):]) + shared[alts.index(value):]
        return [(value, lambda texts: own_major(value, texts))] + strict(alts) + shared
    if _MAJOR_LABEL.search(label) and (alts or _own_subject(value)):
        two = [a for a in alts if other_subject(value, a)]
        picks = [(v, lambda texts, v=v: major_option(value, texts) or major_option(v, texts)) for v in dict.fromkeys([value, *(a for a in alts if a not in two), *broader_majors(value)])]
        picks += [(a, lambda texts, a=a: major_option(value, texts) or named_together(a, texts)) for a in two]
        if "mathematics" in _major_words(value):  # a search for "Mathematics" doesn't bring up "Math/Science"
            picks.append(("Math", picks[0][1]))
        # like a school that isn't in the list. ACCIONA's has no mathematics at all, and the job stopped. A box without a star gets
        # only what says so itself: Acadia's "Other/Major Not Listed", where the job stopped at the last page
        if merged and (f.get("required") or any(_OTHER_MAJOR.match(o.strip()) and "not listed" in o.lower() for o in f.get("options") or [])):
            picks.append(("Other", lambda texts: next((o for o in texts if _OTHER_MAJOR.match(o.strip())), None)))
        return picks
    return []


def major_pick(f: dict, value, options: list[str]) -> tuple[bool, str | None]:
    """(is this a major the applicant listed replacements for, the option to pick). Nothing looser may follow a None:
    "Healthcare Business Analytics" came in by best_option, though the applicant had said Business, then Finance."""
    if not _MAJOR_LABEL.search(f.get("label") or "") or not isinstance(value, str):
        return False, None
    for e in config.profile().get("education") or []:  # the LLM itself may name such an option
        own = re.split(r"(?i)\bin\b", str(e.get("degree") or ""), maxsplit=1)[-1]
        own = re.split(r"[,;(]", own)[0].strip()  # "Business Analytics, Financial Technology concentration"
        if e.get("field_alternatives") and norm(own) != norm(value) and f" {norm(own)} " in f" {norm(value)} " and own_major(own, [value]) is None:
            value = own
    if not (alts := config.major_alternatives(value)) or same_subject(value, alts):
        if not alts and not _own_subject(value):
            return False, None
        whole = len(options) < 100 and not f.get("editable")  # a list read only in part may have the major further down
        own = major_option(value, options) or (next((o for _, pick in _own_picks(f, value) if (o := pick(options))), None) if whole else None)
        # without one the caller goes on as with any other box, but not to a neighbour that has a second subject in it
        loose = None if own else best_option(value, options)
        return own is not None or loose is not None and other_subject(value, loose), own
    return True, next((o for _, pick in _own_picks(f, value) if (o := pick(options))), None)


def _fill_first(page: Page, f: dict, picks: list[tuple[str, Callable]], fill: Callable) -> str | None:
    err = None
    for i, (value, pick) in enumerate(picks):
        if i:
            close_list(page)
            page.wait_for_timeout(400)
        if (err := fill(value, pick)) is None:
            f["picked"] = f.get("picked") or value
            log.info("   「%s」选了「%s」", (f.get("label") or "")[:50], f["picked"])  # what the page now holds, for the record: "Finance", not the "Business Analytics" looked for
            return None
    if _HEARD_LABEL.search(f.get("label") or "") and f.get("options"):  # Qube: typing "Internet" found nothing, the list has seven
        return f"没有允许选的来源（允许：{'、'.join(v for v, _ in picks)}），列表只有：{'、'.join(f['options'][:12])}"
    return f"列表里没有你指定的选项：{'、'.join(v for v, _ in picks)}（{err}）"


_SHORT_WORDS = {"u": "university", "univ": "university", "c": "college", "coll": "college", "inst": "institute"}
_PLACES = {w for code, name in _STATES.items() for w in (code.lower(), *norm(name).split())} | set("usa us s united states america china prc guangdong canada ontario campus main".split())


def _own_schools() -> set[str]:
    return {norm(re.sub(r"(?i)^the\s+", "", n)) for e in config.profile().get("education") or [] for n in (e.get("school"), *(e.get("aliases") or [])) if n}


def _school_option(f: dict, value: str) -> str | None:
    """The applicant's own school in a plain list: by its name, with at most a place more ("Lincoln Univ - St Louis, MO"), else
    the list's own "my school isn't here". Letters alone made "Shepherd University" of Nanjing University."""
    options = f.get("options") or []
    opt = own_school(value, options)
    if opt is None and (opt := unlisted_option(f, options)):
        log.info("   「%s」的列表里没有「%s」，选了「%s」", (f.get("label") or "")[:50], value[:40], opt)
        f["picked"] = opt
    return opt


_SMALL = ("in", "of", "at", "the")
_ANY_COUNTRY = set("usa us u s united states america china prc p r canada main campus".split())


def _where_it_is(names: list[str]) -> set[str] | None:
    """The words for a school's own place, from the resume ("St. Louis, MO"); None when that doesn't say."""
    from ..resume import structured
    if not config.profile().get("resumes"):
        return None
    same = {norm(n) for n in names}
    place = next((e.get("location") for e in (structured(None) or {}).get("education") or [] if norm(e.get("school") or "") in same), None) or ""
    state = _STATES.get(place.rpartition(",")[2].strip().upper(), "")
    words = {"st" if w == "saint" else w for w in norm(f"{place} {state}").split()}
    land = set("usa us u s united states america".split()) if state else set("prc p r guangdong cn chn mainland people peoples s republic".split()) if "china" in words else _ANY_COUNTRY
    return words | land | {"main", "campus"} if words else None


def own_school(value: str, options: list[str]) -> str | None:
    """The option that is this school, by any name the profile has for it, with nothing more than its place or a number: "Lincoln University"
    picked "George Lincoln University" and "Lincoln University of Virginia", and "Nanjing University of Technology" is another one too."""
    full = lambda v: ["st" if w == "saint" else _SHORT_WORDS.get(w, w) for w in norm(v).split()]  # noqa: E731
    words = lambda v: [w for w in full(v) if w not in _SMALL]  # noqa: E731
    names = [value]
    for e in config.profile().get("education") or []:
        every = [str(n) for n in (e.get("school"), *(e.get("aliases") or [])) if n]
        if any(words(n) == words(value) for n in every):
            names += every
    here = _where_it_is(names)
    also = sorted({" ".join(full(n)) for n in names} - {""}, key=len, reverse=True)  # "Lincoln University (LincolnU)", "... - Olin Business School"

    def is_it(option: str, own: list[str], places: set[str]) -> bool:
        said = full(re.sub(r"\(([A-Z]{2,6})\)", lambda m: m[0] if m[1] in _STATES else " ", option))  # "Nanjing University (SZU)"
        for i in range(len(said)):
            j, k = i, 0
            while j < len(said) and k < len(own) and (said[j] == own[k] or k and said[j] in _SMALL):
                j, k = j + 1, k + (said[j] == own[k])
            if k == len(own):
                rest = " ".join([*said[:i], "|", *said[j:]])
                for n in also:
                    rest = re.sub(rf"(?<!\S){re.escape(n)}(?!\S)", " ", rest)
                return said[j:j + 1] != ["of"] and all(w in places or w in _SMALL or w.isdigit() or w == "|" for w in rest.split())
        return False

    for name in names:
        own, places = words(name), here or (_PLACES if len(full(name)) > 2 else _ANY_COUNTRY)
        if own and (opt := next((o for o in options if is_it(o, own, places)), None) or same_school(name, options)
                    or (best_option(name, options, fuzzy=False) if len(own) > 2 else None)):
            return opt
    return None


def listed_school(value: str, texts: list[str], term: str = "") -> str | None:
    """The school in a list that is searched by typing (`term`: what was typed). The applicant's own goes by its own names only: searched for by
    "Lincoln University", the list at Manhattan's District Attorney gave "George Lincoln University", and that was taken
    because it holds those words. Nothing else on the way to Submit looks at a school in Oracle's small form again."""
    said = norm(re.sub(r"(?i)^the\s+", "", value))
    for e in config.profile().get("education") or []:
        names = {norm(re.sub(r"(?i)^the\s+", "", str(n))) for n in (e.get("school"), *(e.get("aliases") or [])) if n} - {""}  # a Chinese name has no letters
        # "Nanjing University of Technology" and "Nanjing University Affiliated High School" only begin like it
        if said in names or own_school(e.get("school") or value, [value]) or \
                any(said.startswith(n + " ") and not re.search(r"^of\b|\b(high|middle|secondary|preparatory|affiliated|attached)\b", said[len(n) + 1:]) for n in names):
            return own_school(e.get("school") or value, texts)
    return best_option(value, texts, fuzzy=False) or (best_option(term, texts, fuzzy=False) if term else None)


def same_school(want: str, options: list[str]) -> str | None:
    """The school in a list that shortens names: "Lincoln U" is "Lincoln University in St. Louis". The place at
    the end may be missing only from a name that is whole without it: "University of Texas" isn't "... at Austin"."""
    full = lambda v: " ".join(_SHORT_WORDS.get(w, w) for w in norm(v).split())  # noqa: E731
    names = {full(want)}
    if (short := re.sub(r" (in|at) .*$", "", full(want))).endswith((" university", " college", " institute")):
        names.add(short)
    return next((o for o in options if full(o) in names), None)


def _open_paged(page: Page, loc) -> list[str]:
    """Open the list and wait for the server to fill it. Now and then a click only takes the focus, so look whether it opened and click again."""
    texts: list[str] = []
    for i in range(4):
        if not i:
            _close_left_open(page)
        elif (texts := _settled(page, 300)):
            break  # it came after all: over its own box, so that a second click is no use
        loc.click(timeout=8000)
        texts = _settled(page, 800)
        if all(_PROMPT.match(t) for t in texts) and loc.get_attribute("aria-expanded", timeout=5000) != "false":
            texts = _settled(page, 5000)
        if texts:
            break
        loc.evaluate("e => e.blur()")
        page.wait_for_timeout(300)
    return texts


def _fill_paged(page: Page, f: dict, value: str, school: bool, pick: Callable | None = None) -> str | None:
    """SuccessFactors' dropdown: the list comes from the server after the click, 100 options at a time, and typing searches it.
    Typing before it has come left an employer's State box without a list for good, so wait for it first."""
    by_name = lambda texts: own_school(value, texts)  # noqa: E731
    choose = pick or (by_name if school else lambda texts: best_option(value, texts))
    loc = _loc(page, f["id"])
    loc.scroll_into_view_if_needed(timeout=5000)
    if norm(value) and norm(loc.input_value(timeout=5000)) == norm(value):
        return None
    texts = first = _open_paged(page, loc)
    many = len(first) >= 90  # the first page of a long list: only the very name counts there, the rest is looked up
    opt = choose(texts)
    if many and opt is not None and norm(opt) != norm(value) and not (school and same_school(value, [opt])):
        opt = None
    words = value.split()
    terms = [value, words[0]] if school and len(words) > 1 else [value]
    if not school and pick is None and len(words) > 2:  # "St. Louis City" stands there as "St. Louis, City of MO" (Tractor Supply)
        terms.append(" ".join(words[:-1]))
    for term in terms if opt is None and many else []:
        if term is not value and not school:
            choose = lambda texts: best_option(value, texts, fuzzy=False)  # noqa: E731 - a shorter search brings up others as well
        loc.fill(term[:60][:-1], timeout=5000)  # it searches after a key; one for every letter took an employer past 15 s once
        loc.press_sequentially(term[:60][-1], timeout=8000)
        texts = first
        for _ in range(4):  # the first page still shown isn't the answer yet
            if not (texts := _settled(page, 2500, texts)) or texts != first and (opt := choose(texts)) is not None:
                break
        if opt is not None:
            break
    if opt is None:
        loc.fill("", timeout=5000)  # what was typed would stay in the box, and the next search would find nothing
        close_list(page)
        return f"下拉框里找不到 {value!r}（看到的选项：{'、'.join((texts or first)[:6]) or '无'}）"
    click_option(page, texts.index(opt))
    for _ in range(20):
        if norm(loc.input_value(timeout=5000)) == norm(opt):
            if norm(opt) != norm(value):
                f["picked"] = opt
            return None
        page.wait_for_timeout(100)
    return f"点了 {opt!r}，网页上还是 {loc.input_value(timeout=5000) or '空'}"


_STREET = re.compile(r"(?i)(^|— )\W*(home |mailing |current )?(street( address)?|address( line)? 1)\W*(required|optional)?\W*$")


def _fill_street(page: Page, f: dict, value: str) -> str | None:
    """A street in a box that only suggests addresses while one types (Paylocity): put in whole, it stays as it is. Typed
    letter by letter the site swallowed one now and then, no suggestion matched, and the shorter search that came next
    was left in the box without its "Blvd". A box that keeps picked suggestions only gets one that
    begins with this very street."""
    loc = _loc(page, f["id"])
    try:
        loc.click(timeout=5000)
        loc.fill(value)
        page.wait_for_timeout(800)
        if visible_option_texts(page):
            close_list(page)
        loc.press("Tab")
        page.wait_for_timeout(1500)  # a site may empty the box a second after one leaves it
        if norm(loc.input_value(timeout=3000)) == norm(value):
            return None
    except PlaywrightError:
        pass  # not a plain input
    return _fill_combobox_once(page, f, value, False, lambda texts: next((t for t in texts if norm(t).startswith(norm(value))), None))


def _click_exact(page: Page, option: str) -> bool:
    """Click the option that reads exactly so as soon as the open list shows it; False when it doesn't within a second.
    Not one that was there before this box was opened (_mark_options): the list of the question before may still be closing,
    and its "Yes" was turned into the "No" meant for this one."""
    for _ in range(20):
        page.wait_for_timeout(50)
        texts = visible_option_texts(page)
        fresh = page.evaluate(_FRESH_OPTIONS_JS)
        at = next((i for i, t in enumerate(texts) if t == option and i in fresh), None)
        if at is None:
            continue
        try:
            click_option(page, at)
        except PlaywrightError:
            return False
        for _ in range(6):  # the list closes once the site has taken the pick
            page.wait_for_timeout(50)
            if not visible_option_texts(page):
                break
        return True
    return False


def _all_hits(page: Page, texts: list[str]) -> list[str]:
    """The whole of a list that gives a few choices and more when scrolled to its end (an employer's races come three at a time,
    "Prefer not to say" among the last), or [] when it is a long one (countries)."""
    more = page.locator(".select2-results__option--load-more")

    def whole() -> list[str]:
        """The last ones can come between reading the list and seeing that there are no more."""
        now, still = [], 0
        while still < 2:
            page.wait_for_timeout(120)
            before, now = now, [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
            still = still + 1 if now == before else 0
        return now if len(now) <= 60 else []
    for _ in range(25):
        if not more.count():
            return whole()
        page.evaluate("() => document.querySelectorAll('.select2-results__options').forEach((e) => { e.scrollTop = 0; e.scrollTop = e.scrollHeight; })")
        now = texts
        for _ in range(20):
            page.wait_for_timeout(150)
            now = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
            if len(now) > len(texts) or not more.count():
                break
        if len(now) <= len(texts):
            return [] if more.count() else whole()
        texts = now
        if len(texts) > 60:
            return []
    return [] if more.count() else whole()


def _fill_searched(page: Page, f: dict, value: str, school: bool, pick: Callable | None) -> str | None:
    """A list with its own search box that asks the site for what is typed there. The old
    choices stay in view for a second after typing: they are not the answer."""
    loc, texts = _loc(page, f["id"]), []
    box, busy = page.locator(".select2-container--open .select2-search__field"), page.locator(".select2-results__option.loading-results")
    dollars = ["US Dollar", "United States Dollar", "USD"] if _US_DOLLAR.match(norm(value)) else None
    for term in dollars or _search_terms(value):
        loc.scroll_into_view_if_needed(timeout=5000)
        if not box.count():
            _open_box(loc, 5000)
        try:
            box.last.wait_for(state="visible", timeout=2500)
        except PlaywrightError:  # a short list without a search box
            close_list(page)
            f["searches"] = False
            return _fill_combobox_once(page, f, value, school, pick)
        before = _settled(page, 3000)
        box.last.fill("")
        box.last.press_sequentially(term[:60], delay=30)
        deadline, texts, still = time.time() + 7, before, 0
        while time.time() < deadline:
            page.wait_for_timeout(200)
            now = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
            still, texts = (still + 1 if now == texts and not busy.count() else 0), now
            if still >= 2 and (now != before or time.time() > deadline - 4):
                break
        # what a shortened search brought up is measured against the whole answer: "Lincoln University" found "... of Health"
        opt = pick(texts) if pick else next((t for t in texts if _US_DOLLAR.match(norm(t))), None) if dollars else \
            next((t for t in texts if school_named(value, t)), None) if school else best_option(value, texts)
        if opt is not None:
            click_option(page, visible_option_texts(page).index(opt))
            page.wait_for_timeout(300)
            if norm(opt) != norm(value):
                f["picked"] = opt
            return None
    close_list(page)
    return f"下拉框里找不到 {value!r}（搜到的选项：{'、'.join(texts[:6]) or '无'}）"


def _fill_combobox_once(page: Page, f: dict, value: str, school: bool, pick: Callable | None = None) -> str | None:
    if f.get("ui5"):
        return ui5.pick(page, f, value, school, pick)
    if f.get("paged"):
        return _fill_paged(page, f, value, school, pick)
    if f.get("searches"):
        return _fill_searched(page, f, value, school, pick)
    loc = _loc(page, f["id"])
    texts: list[str] = []
    for term in _search_terms(value) if f.get("editable") else [value]:
        loc.scroll_into_view_if_needed(timeout=5000)
        _mark_options(page)
        _open_box(loc, 5000)
        exact = next((o for o in f.get("options") or [] if norm(o) == norm(value)), None) if pick is None else None
        if exact and _click_exact(page, exact):  # its name is known from reading the list: nothing to type, nothing to guess
            _leave_cx(loc)
            return None
        if f.get("editable"):
            loc.fill("")
            loc.press_sequentially(term[:60], delay=30)
        deadline, nudged, jumped, scrolls = time.time() + 7, False, False, 0
        while time.time() < deadline:
            page.wait_for_timeout(400)
            texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
            if not texts:
                if not nudged and time.time() > deadline - 5:
                    loc.press("ArrowDown")  # some menus only open on keyboard input
                    nudged = True
                continue
            opt = pick(texts) if pick else \
                listed_school(value, texts, term) if school else \
                (best_option(value, texts) or best_option(term, texts))
            if opt is None and pick is None and _HEARD_LABEL.search(f.get("label") or ""):
                # "how did you hear" (unimportant, per the user): a neutral choice like Other, else the first option
                real = [t for t in texts if not re.match(r"(?i)^\s*(select( one)?|choose( one)?|please select)\s*$", t)]
                opt = next((o for o in (best_option(c, real) for c in _FALLBACK_LEAF) if o), real[0] if real else None)
            if opt is None and f.get("editable") and len(texts) == 1 and not school and pick is None:
                opt = texts[0]  # type-ahead narrowed to a single hit (never for schools: it can be a different school)
            if opt is None and not f.get("editable") and not jumped:
                page.keyboard.type(value[:12], delay=60)  # long listboxes scroll to the typed prefix
                jumped, deadline = True, time.time() + 4
                continue
            if opt is None and not f.get("editable") and scrolls < 40 and page.evaluate(_SCROLL_OPTIONS_JS):
                scrolls, deadline = scrolls + 1, time.time() + 2  # not in view yet: scroll the list further
                continue
            if opt is None and not f.get("editable") and scrolls < 40:
                scrolls = 40  # once: walk the list by keyboard until the option is rendered
                _arrow_scan(page, texts, want=value, batches=150)
                deadline = time.time() + 2
                continue
            if opt is None:
                break
            click_option(page, texts.index(opt))
            page.wait_for_timeout(300)
            _leave_cx(loc)
            if norm(opt) != norm(value):
                f["picked"] = opt
            return None
        close_list(page)
    shown = "、".join(texts[:6]) or "无"
    if (dump := os.environ.get("JOBAGENT_DEBUG_DIR")):  # what the open list really looks like, for debugging
        try:
            loc.click(timeout=3000)
            page.wait_for_timeout(800)
            visible_option_texts(page)  # tags the open list's options with data-ja-opt
            html = page.evaluate("""() => { const o = document.querySelector('[data-ja-opt="0"]'); if (!o) return 'no option';
              const chain = []; for (let a = o; a && a !== document.body; a = a.parentElement) {
                const st = getComputedStyle(a);
                chain.push([a.tagName, a.getAttribute('role'), a.getAttribute('data-automation-id'), a.scrollHeight, a.clientHeight,
                            st.overflowY, a.children.length].join(':')); }
              const list = o.closest('[role="listbox"]') || o.parentElement;
              return JSON.stringify(chain) + ' ||| ' + list.outerHTML.slice(0, 30000); }""")
            Path(dump, f"dropdown-{re.sub(r'[^a-z0-9]+', '-', (f.get('label') or '').lower())[:40]}.html").write_text(html)
            close_list(page)
        except PlaywrightError:
            pass
    return f"下拉框里找不到 {value!r}（看到的选项：{shown}）"


def _prompt_selected(page: Page, f: dict) -> bool:
    note = _loc(page, f["id"]).evaluate(
        "e => (e.closest('[data-automation-id=\"multiSelectContainer\"]')"
        "?.querySelector('[data-automation-id=\"promptAriaInstruction\"]')?.innerText || '')")
    return bool(re.search(r"(?i)\b[1-9]\d* items? selected", note))


def _pill_texts(page: Page, f: dict) -> list[str]:
    try:
        return _loc(page, f["id"]).evaluate(
            "e => Array.from((e.closest('[data-automation-id=\"multiSelectContainer\"]') || e.parentElement)"
            ".querySelectorAll('[data-automation-id=\"selectedItem\"]')).map((p) => p.innerText.trim())")
    except PlaywrightError:
        return []


def _pill_count(page: Page, f: dict) -> int:
    """Selected items shown as pills in a Workday prompt (multi-select skills add one pill per pick)."""
    try:
        return _loc(page, f["id"]).evaluate(
            "e => (e.closest('[data-automation-id=\"multiSelectContainer\"]') || e.parentElement)"
            ".querySelectorAll('[data-automation-id=\"selectedItem\"]').length")
    except PlaywrightError:
        return 0


_FALLBACK_LEAF = ["Other", "Online", "Internet", "Website", "Job Board", "LinkedIn"]
_HEARD_LABEL = re.compile(r"(?i)how did you (hear|learn|find out)|where did you (hear|find|learn)|(?<!as a )referral source")


def _skills_seen() -> dict[str, dict[str, list[str]]]:
    try:
        return json.loads((config.DATA_DIR / "workday_skills.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def skills_not_listed() -> set[str]:
    """Skills two employers' Workday lists didn't have and none did. The lists come from Workday itself; looking for one that
    isn't there takes 2 to 4 s, and six of seventeen weren't."""
    return {s for s, at in _skills_seen().items() if len(at.get("no", [])) >= 2 and not at.get("yes")}


def note_skills(host: str, got: list[str], none: list[str]) -> None:
    seen = _skills_seen()
    for names, key in (([re.sub(r"\s*\(.*", "", g) for g in got], "yes"), (none, "no")):
        for name in filter(None, map(norm, names)):
            at = seen.setdefault(name, {}).setdefault(key, [])
            if host and host not in at and len(at) < 5:
                at.append(host)
    path = config.DATA_DIR / "workday_skills.json"
    try:
        new = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.new")
        new.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(new, path)
    except OSError:
        pass  # only a time saver


def skill_match(want: str, options: list[str]) -> str | None:
    """Skills: the exact name, or the name plus a qualifier ("Python (Programming Language)"); never "Python IDLE"."""
    w = norm(want)
    exact = [o for o in options if norm(o) == w]
    if exact:
        return exact[0]
    qualified = [o for o in options if re.match(rf"(?i)^\s*{re.escape(want.strip())}\s*\(", o)]
    return min(qualified, key=len) if qualified else None


def _fill_prompt(page: Page, f: dict, value: str, strict: bool = False) -> str | None:
    """Workday prompt: pick a top-level option, drill into sub-lists if it's a category, confirm the selection.
    A school that isn't in the list becomes "Other" (Workday's own instruction for unlisted schools)."""
    school = asks_school(f.get("label") or "")
    if (picks := _own_picks(f, value)):
        have, whole = _pill_texts(page, f), _own_picks(f, value, merged=False)  # a merged entry only after its own was looked for
        if have and all(any(pick([h]) for _, pick in whole) for h in have):
            f["picked"] = have[-1]  # for the record: "Finance" stood there, "Business Analytics" was noted
            return None  # an allowed one is already there
        _clear_pills(page, f)
        def fill(v: str, pick: Callable) -> str | None:
            if (e := _fill_prompt_once(page, f, v, False, False, pick)) is None and (got := _pill_texts(page, f)):
                f["picked"] = got[-1]
            return e

        if not _HEARD_LABEL.search(f.get("label") or ""):
            return _fill_first(page, f, picks, fill)
        # a dozen names searched one after the other took several employers over four minutes, and the lists were read after that
        # : read them first; what they don't show is searched for by a few words only
        err, seen = _fill_from_lists(page, f, picks)
        if err is None:
            return None
        rest = [(v, pick) for v, pick in _searched_together(picks) if not seen or v in ("Website", "Career", "Other")]
        return (_fill_first(page, f, rest, fill) and err) if seen else _fill_first(page, f, rest, fill)
    if not strict:
        _clear_wrong_pills(page, f, value)
        bare = lambda v: norm(re.sub(r"\(.*?\)", "", v)).removesuffix(" of america").strip()  # noqa: E731
        if any(bare(h) == bare(value) for h in _pill_texts(page, f)):
            return None  # there already: Workday fills in the phone code itself, "United States of America (+1)"
    err = _fill_prompt_once(page, f, value, strict, school)
    if err and school and not is_unlisted_school(value):
        try:  # An employer found nothing at all for a school every other employer lists, not even "Other"
            page.screenshot(path=str(config.DATA_DIR / "debug" / f"school-{re.sub(r'[^a-z0-9]+', '-', page.url.split('/')[2])}.png"), timeout=5000)
        except (PlaywrightError, OSError, IndexError):
            pass
        # An employer has "Other-[Country Name]" and shows none of them for "Other" alone
        abroad = [f"Other {f['school_country']}"] if f.get("school_country") else []
        for fallback in [UNLISTED_SCHOOL[0], *abroad, *UNLISTED_SCHOOL[1:]]:
            close_list(page)
            page.wait_for_timeout(400)
            if fallback == UNLISTED_SCHOOL[-1]:  # one lost answer would make the school the applicant is at "unknown", and no check minds that
                if (err := _fill_prompt_once(page, f, value, strict, school)) is None:
                    break
                page.wait_for_timeout(400)
            if _fill_prompt_once(page, f, fallback, False, True, lambda texts: unlisted_option(f, texts)) is None:
                f["picked"] = next(iter(_pill_texts(page, f)[-1:]), fallback)
                log.info("   「%s」的列表里没有「%s」，选了「%s」", (f.get("label") or "")[:50], value[:40], f["picked"])
                return None
    if err and not school and _MAJOR_LABEL.search(f.get("label") or ""):
        # Visa's Workday "Field of Study" prompt has no "Artificial Intelligence" either (the dropdown case is above)
        for broader in broader_majors(value):
            close_list(page)
            page.wait_for_timeout(400)
            if _fill_prompt_once(page, f, broader, False, False) is None:
                f["picked"] = next(iter(_pill_texts(page, f)[-1:]), broader)
                log.info("   「%s」的列表里没有「%s」，选了「%s」", (f.get("label") or "")[:50], value[:40], f["picked"])
                return None
    if err is None and not strict and (got := _pill_texts(page, f)) and norm(got[-1]) != norm(value):
        f["picked"] = got[-1]  # the record says what stands there: "Chemistry and Applied Mathematics" was noted as the major looked for
    return err


def _searched_together(picks: list[tuple[str, Callable]]) -> list[tuple[str, Callable]]:
    """One search for "Website" shows "Company Website", "Corporate Website" and the rest: an employer's prompt was searched ten
    times for them, 24 s. Which one is taken still goes by the applicant's order."""
    out: list[tuple[str, Callable]] = []
    groups: dict[str, list[Callable]] = {}
    for value, pick in picks:
        word = next((w for w in ("Website", "Career") if re.search(rf"(?i)\b{w}", value) and norm(value) != norm(w)), None)
        if word is None:
            out.append((value, pick))
        elif word in groups:
            groups[word].append(pick)
        else:
            groups[word] = members = [pick]
            out.append((word, lambda opts, members=members: next((o for p in members if (o := p(opts))), None)))
    return out


_PEOPLE = re.compile(r"(?i)\b(employees?|referr\w*|referred|recruiters?|workers?|staff|interns?|alumni|academy|fairs?|events?|friends?|family|agency|agencies|universit\w*|campus)\b")
_ONLINE_CATEGORY = re.compile(r"(?i)^(?!.*\b(fairs?|events?|referr\w*|referred|campus|agency|agencies|schools?|universit\w*|employees?)\b).*(online|internet|\bweb|social|job (board|site)|career (board|site|page)|\bother\b)")


def _keep_list(page: Page, name: str) -> None:
    """The HTML around a list that shows only a row or two, kept in data/debug to find out why the rest isn't there."""
    try:
        html = page.evaluate("""() => { let o = document.querySelector('[data-ja-opt]'); for (let i = 0; o && o.parentElement && i < 7; i++) o = o.parentElement;
          return o ? o.outerHTML.slice(0, 60000) : '' }""")
        folder = config.DATA_DIR / "debug"
        folder.mkdir(exist_ok=True)
        (folder / f"list-{re.sub(r'[^A-Za-z0-9]+', '-', name)[:40]}.html").write_text(html, encoding="utf-8")
    except (PlaywrightError, OSError):
        pass


def _fill_from_lists(page: Page, f: dict, picks: list[tuple[str, Callable]]) -> tuple[str | None, list[str]]:
    """Workday's "how did you hear" prompt: read its first list and every online-type category in it (only the rows in view
    are rendered; many don't search their sub-lists), then take the first allowed option in the applicant's order.
    Returns what went wrong (None: picked) and every option seen."""
    loc = _loc(page, f["id"])
    chosen = lambda: _pill_count(page, f) > 0  # noqa: E731  (the pills were cleared before)

    def scan(texts: list[str], stop: Callable | None = None) -> list[str]:
        """Scroll to the end, or until `stop` accepts what is in view: then that view."""
        seen = list(texts)
        for _ in range(60):
            if stop and stop(texts):
                break
            if not page.evaluate(_SCROLL_OPTIONS_JS):
                break
            texts = _settled(page, 300, texts)
            seen += [t for t in texts if t not in seen]
        return texts if stop else seen

    def first_list() -> list[str]:
        close_list(page)
        page.wait_for_timeout(200)
        if f.get("editable"):
            loc.fill("")
        _mark_options(page)
        loc.click(force=True, timeout=5000)
        return [t for t in _until_answered(page, 5000, early=STEADY, floor=4500) if not _NO_OPTIONS.match(t)]

    def go_in(option: str) -> list[str]:
        """Click an option of the first list: the category's own list, or [] when that picked it."""
        was = scan(first_list(), stop=lambda ts: option in ts)
        _mark_options(page)
        if not _click_text(page, option):
            return []
        texts = _until_answered(page, 3000, chosen, found=lambda ts: set(ts) != set(was), early=STEADY)
        if chosen() or set(texts) == set(was):
            return []
        if len(texts) < 3:  # An employer's "Job Board" had drawn its first line only: "Job Board: Other" comes further down
            texts += [t for t in _settled(page, 1500, texts) if t not in texts]
            _keep_list(page, option)
        return [t for t in texts if not _NO_OPTIONS.match(t)]

    def took(pick: Callable) -> bool:
        if any(pick([p]) for p in _pill_texts(page, f)):
            f["picked"] = _pill_texts(page, f)[-1]
            log.info("   「%s」选了「%s」", (f.get("label") or "")[:50], f["picked"])
            close_list(page)
            return True
        _clear_pills(page, f)
        return False

    top, inside = scan(first_list()), {}
    for _, pick in picks:  # on the first list itself
        if (opt := pick(top)) is not None and opt not in inside:
            inside[opt] = scan(go_in(opt))
            if chosen() and took(pick):
                return None, top
    # the employer's own channels go by its name: "Adobe Source"
    names = {norm(v)[:-len(" careers website")] for v in f.get("heard") or [] if norm(v).endswith(" careers website")} - {"", "company"}
    own = lambda t: any(norm(t).startswith(f"{n.split()[0]} ") for n in names) and not _PEOPLE.search(t)  # noqa: E731
    for category in [t for t in top if (_ONLINE_CATEGORY.search(t) or own(t)) and t not in inside]:
        inside[category] = scan(go_in(category))
        if chosen():  # not a category after all: clicking it selected it
            _clear_pills(page, f)
    for _, pick in picks:
        for category, options in inside.items():
            if options and pick(options) is not None:
                texts = scan(go_in(category), stop=pick)
                if (opt := pick(texts)) is not None and _click_text(page, opt):
                    _until_answered(page, 4500, chosen, floor=4000)
                    if chosen() and took(pick):
                        return None, options
    close_list(page)
    if inside:
        page.wait_for_timeout(1000)
        if chosen():  # a click that was only answered now
            if any(took(pick) for _, pick in picks if any(pick([p]) for p in _pill_texts(page, f))):
                return None, top
            _clear_pills(page, f)
    seen = list(dict.fromkeys(t for options in inside.values() for t in options)) or top
    log.info("   「%s」第一层：%s；点进去看到：%s", (f.get("label") or "")[:40], "、".join(top[:60]), {k: v[:30] for k, v in inside.items()})
    # What the page offers, for the applicant to choose from later (runner.note_choices). The names looked for stood in front of it, some 700
    # letters of them, and Elevance's three real sources were cut off behind them
    f["offered"] = [f"{t}：{o}" if o else t for t in top for o in inside.get(t) or [""]]
    log.info("   「%s」找过：%s", (f.get("label") or "")[:40], "、".join(v for v, _ in picks))
    return f"列表里没有你指定的选项（看到的选项：{'、'.join(dict.fromkeys([*(t for t in top if not inside.get(t)), *seen])) or '无'}）", seen


def _remove_pills_not_matching(page: Page, f: dict, wanted: list[str]) -> None:
    """Multi-pick prompts (skills): drop selected items that don't match any wanted value."""
    box = page.locator('[data-automation-id="multiSelectContainer"]').filter(has=_loc(page, f["id"])).first
    for _ in range(30):
        pills = box.locator('[data-automation-id="selectedItem"]')
        texts = [t.strip() for t in pills.all_inner_texts()]
        bad = next((i for i, t in enumerate(texts) if not any(skill_match(w, [t]) for w in wanted)), None)
        if bad is None:
            return
        try:
            pills.nth(bad).locator('[data-automation-id="DELETE_charm"]').first.click(force=True, timeout=3000)
            page.wait_for_timeout(600)
        except PlaywrightError:
            return


def _clear_wrong_pills(page: Page, f: dict, value: str) -> None:
    """A single-pick prompt already holding something else: remove it first, or the new pick never replaces it."""
    have = _pill_texts(page, f)
    if not have or any(best_option(value, [h], fuzzy=False) for h in have):
        return
    _clear_pills(page, f)


def _clear_pills(page: Page, f: dict) -> None:
    have = _pill_texts(page, f)
    box = page.locator('[data-automation-id="multiSelectContainer"]').filter(has=_loc(page, f["id"])).first
    for _ in range(len(have)):
        try:
            charm = box.locator('[data-automation-id="DELETE_charm"]').first
            if charm.count():
                charm.click(force=True, timeout=3000)  # a real click: Workday ignores synthetic events here
            else:
                pill = box.locator('[data-automation-id="selectedItem"]').first
                pill.focus(timeout=3000)
                page.keyboard.press("Delete")      # the pill's own hint: "press delete to clear value"
            page.wait_for_timeout(800)
        except PlaywrightError:
            break


def _drop_pill(page: Page, f: dict, text: str) -> bool:
    """Remove one pick from a Workday prompt and leave the others. True when it is gone."""
    box = page.locator('[data-automation-id="multiSelectContainer"]').filter(has=_loc(page, f["id"])).first
    have = _pill_texts(page, f)
    if text not in have:
        return True
    pill = box.locator('[data-automation-id="selectedItem"]').nth(len(have) - 1 - have[::-1].index(text))
    try:
        charm = pill.locator('[data-automation-id="DELETE_charm"]').first
        if charm.count():
            charm.click(force=True, timeout=3000)
        else:
            pill.focus(timeout=3000)
            page.keyboard.press("Delete")
        page.wait_for_timeout(800)
    except PlaywrightError:
        pass
    return _pill_texts(page, f).count(text) < have.count(text)


_ANY_OTHER = re.compile(r"(?i)\b(others?|not|unlisted|none|unknown|outside|unavailable)\b|\bnon\W?(u\W?s|listed|american)\b|^\W*n\W?a\W*$|"  # rather stop at a word too many
                        r"^\W*(foreign|international)(\W+(schools?|universit\w+|univ|institut\w+|colleges?|or|and|foreign|international))*\W*$")
# "Unlisted High School": the way out for a high school only, never for a university
_OTHER_HIGH_SCHOOL = re.compile(r"(?i)^\W*((unlisted|other|unknown|non[ -]?listed|not (listed|found))[\s-]+)?(u\W?s\W? )?high schools?([\s(-]+(unlisted|other|unknown|not (listed|found)))?\W*$")
# What the page itself tells those to do whose school the list lacks: "If you are unable to find your school, please enter "Not Found"" (Eversource),
# "If your school is not listed, choose "Other-[Country Name]"", "... please search and select "Other""
_LACKING = r"(\bnot\b|n['’]t\b|\bcannot\b|\bunable to\b|\bunlisted\b).{0,40}\b(list\w*|find|found|locate\w*|see|appear\w*|shown|available|there|option)|\bunlisted\b|\b(choose|select|enter|pick|use|type)\W{1,3}(other|not)\b"
_WHAT_TO_PICK = re.compile(rf"(?i)^(?=.*\b(school|universit\w+|college|institution)s?\b).*({_LACKING})", re.M)


def says_what_to_pick(text: str) -> bool:
    return any(_WHAT_TO_PICK.search(s) for s in re.split(r"(?<=[.!?])\s|\n", text or "") if len(s) < 400)


def prompt_lacks(page: Page, f: dict, names: list[str], listed: str, country: str = "", a_school: str = "") -> bool:
    """Whether Workday's own search says that its list has neither this school, by any of its names, nor an "Other".
    Every word is searched for anew and has to be answered, with "No Items." or with other schools: a slow list looks like one without the school.
    `listed` is a school of the same list, chosen in another entry. It is looked up before and after: a search that doesn't work, or a server that is
    down, has "No Items." for that one too.
    `a_school`: a name that reads like a way out and is a school in this system's lists, "International College" among 22 others with that word. It counts as one only beside five or more such others in the same answer; alone it stops the job like any other way out."""
    box, net = _loc(page, f["id"]), traffic(page)
    if not listed or _pill_count(page, f):
        log.info("   学校列表里到底有没有，没有去查（%s），这一段不删", "这一段里已经选了一所" if listed else "第一段的学校还没选好")
        return False

    def look(word: str) -> list[str] | None:
        """All the schools the site has for this word, None when it didn't say."""
        close_list(page)
        box.click(force=True, timeout=5000)
        box.fill("", timeout=5000)
        _mark_options(page)
        box.fill(word[:80], timeout=5000)
        box.press("Enter", timeout=5000)
        shown = _until_answered(page, 8000, lambda: _pill_count(page, f) > 0, floor=4000)
        if (alone := _pill_texts(page, f)):  # a lone hit is chosen by the site itself
            _clear_pills(page, f)
            return None if _pill_count(page, f) else alone
        asked = net.started != net.marked
        if not shown or asked and not net.quiet(STEADY) or not asked and not page.evaluate(_NEW_OPTION_JS):
            return None  # no answer in time: what stands there belongs to the word before
        if any(re.match(r"(?i)^(loading|searching|type to search|start typing)", t) for t in shown):
            return None
        hits = [t for t in shown if not _NO_OPTIONS.match(t)]
        hits = _whole_list(page, top=hits) if hits else hits  # only the rows in view are drawn: "Other" stood further down
        return hits if len(hits) < 90 else None

    def works() -> bool:
        return any(norm(listed) in map(norm, look(term) or []) for term in _search_terms(listed))

    college = not any("high school" in norm(n) for n in names)

    def way_out(t: str) -> bool:
        return bool(_ANY_OTHER.search(t) or is_unlisted_school(t)) and not (college and _OTHER_HIGH_SCHOOL.match(t))

    def without_it(hits: list[str]) -> list[str]:
        if a_school and len({norm(t) for t in hits if re.search(r"(?i)\binternational\b", t) and not way_out(t)}) >= 5:
            return [t for t in hits if norm(t) != norm(a_school)]
        return hits

    why = ""
    try:
        if not works():
            why = f"搜「{listed}」（第一段已经选好的）没搜到"
            return False
        for word in dict.fromkeys([*(str(n).split()[0] for n in names if str(n).split()), "Other", *([f"Other {country}"] if country else []), "Not", "Foreign",
                                   "International", "Unlisted", "None", "Non", "Non-US", "N/A", "Unknown", "Outside"]):
            hits = look(word)
            hits = hits and without_it(hits)
            if hits is None or any(map(way_out, hits)) or any(own_school(n, hits) or any(school_named(n, t) for t in hits) for n in names):
                told = [t for t in hits or [] if way_out(t)] or hits or []
                why = f"搜「{word}」{'网站没答清楚' if hits is None else '有：' + '、'.join(told[:3])}"
                return False
        if not works():
            why = f"最后再搜「{listed}」没搜到"
        return not why
    except PlaywrightError as e:
        why = str(e).split("\n")[0][:100]
        return False
    finally:
        if why:
            log.info("   学校列表里到底有没有，说不准（%s），这一段不删", why)
        try:
            box.fill("", timeout=5000)
            close_list(page)
        except PlaywrightError:
            pass


def _fill_prompt_once(page: Page, f: dict, value: str, strict: bool, school: bool,
                      pick: Callable | None = None) -> str | None:
    loc = _loc(page, f["id"])
    loc.scroll_into_view_if_needed(timeout=5000)
    _mark_options(page)
    try:
        # an already-selected pill sits on top of the search box: a click that waits for it to go away
        # took 5 s
        loc.click(force=_pill_count(page, f) > 0, timeout=5000)
    except PlaywrightError:
        loc.click(force=True, timeout=5000)
    if not _TYPED_ONLY.search(f.get("label") or ""):  # nothing to see there before something is typed
        _until_answered(page, 1500, want=value, early=STEADY)

    held = _pill_texts(page, f)
    pills_before = _pill_count(page, f)
    picked = lambda: _pill_count(page, f) > pills_before  # noqa: E731

    def done() -> bool:
        if _prompt_selected(page, f) or _pill_count(page, f) > pills_before:
            if school and not pick and not any(best_option(value, [p], fuzzy=False) or school_named(value, p) for p in _pill_texts(page, f)):
                # Workday auto-picks a lone search hit (an unrelated "… University" for a school it doesn't list)
                _clear_wrong_pills(page, f, value)
                loc.click(force=True, timeout=5000)
                page.wait_for_timeout(500)
                return False
            if pick and not any(pick([p]) for p in _pill_texts(page, f)):
                _clear_pills(page, f)  # a lone search hit that isn't one the applicant allows
                loc.click(force=True, timeout=5000)
                page.wait_for_timeout(500)
                return False
            close_list(page)
            for _ in range(6):
                if not visible_option_texts(page):
                    break
                page.wait_for_timeout(50)
            return True
        return False

    texts: list[str] = []
    for depth in range(4):
        texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
        opt = pick(texts) if pick else skill_match(value, texts) if strict else best_option(value, texts, fuzzy=not school)
        opt = opt or (next((o for o in texts if school_named(value, o)), None) if school and not pick else None)  # "Nanjing Technology University" is another
        if opt is None and depth == 0 and texts and pick is None and _HEARD_LABEL.search(f.get("label") or ""):
            # "how did you hear" (unimportant, per the user): a neutral choice like Other, else the first option
            opt = next((o for o in (best_option(c, texts) for c in _FALLBACK_LEAF) if o), texts[0])
        if opt is None and depth == 0:  # not in the first list: search for it
            for term in _search_terms(value):
                _mark_options(page)
                loc.fill(term[:40])
                loc.press("Enter")
                # searched on the server: a slow one took over 1.8 s, and what it found wasn't seen
                hit = pick or (lambda ts, t=term: skill_match(value, ts) or skill_match(t, ts)) if pick or strict else \
                    (lambda ts: best_option(value, ts, fuzzy=False) or next((o for o in ts if school_named(value, o)), None)) if school else \
                    lambda ts, t=term: best_option(value, ts, fuzzy=False) or best_option(t, ts, fuzzy=False)
                _until_answered(page, 8000, picked, want=value, found=hit, floor=4000 if school else 1800)
                if done():  # a single search hit gets selected automatically
                    return None
                texts = [t for t in visible_option_texts(page) if not _NO_OPTIONS.match(t)]
                if pick:
                    opt = pick(texts)
                elif strict:
                    opt = skill_match(value, texts) or skill_match(term, texts)
                elif school:  # a school must match by name; one unrelated search hit is not good enough
                    opt = hit(texts)  # not by the shorter term: "George Lincoln University" has "Lincoln University" in it
                else:
                    opt = best_option(value, texts) or best_option(term, texts) or (texts[0] if len(texts) == 1 else None)
                if opt is not None:
                    break
        if opt is None and depth > 0 and not strict and pick is None:  # inside a category the planner didn't see: the most generic leaf
            opt = next((o for o in (best_option(c, texts) for c in _FALLBACK_LEAF) if o), texts[0] if texts else None)
        if opt is None:
            break
        _mark_options(page)
        _click_text(page, opt)
        _until_answered(page, 2500, picked, found=lambda ts, was=texts: set(ts) != set(was))  # picked, or a category's own list
        if done():
            others = {norm(t) for t in texts} - {norm(opt)}
            if (wrong := next((p for p in _pill_texts(page, f) if p not in held and norm(p) in others), None)):
                gone = _drop_pill(page, f, wrong)
                return f"想选 {opt!r}，网页上成了 {wrong!r}，{'已去掉' if gone else '没能去掉'}"
            return None
    close_list(page)
    return f"选不中 {value!r}（看到的选项：{'、'.join(texts[:6]) or '无'}）"


_MONTHS = {name: i for i, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def date_parts(value, fmt: str) -> list[str] | None:
    """Split a date answer ("07/2026", "Jul 2026", "2026-07-15", "10/28/2026") into the picker's parts, e.g. MM/YYYY."""
    v = str(value).strip().lower()
    year = next((n for n in re.findall(r"\d+", v) if len(n) == 4), None)
    small = [int(n) for n in re.findall(r"\d+", v) if len(n) <= 2]
    if fmt.startswith("DD") and len(small) == 2 and small[0] > 12 >= small[1]:
        small.reverse()  # already written the page's way, "25/12/2026"
    named = next((i for name, i in _MONTHS.items() if re.search(rf"\b{name}", v)), None)
    month = named or (small.pop(0) if small else None)
    day = small.pop(0) if small else 1
    want = fmt.split("/")
    if year is None or ("MM" in want and not (month and 1 <= month <= 12)) or not 1 <= day <= 31:
        return None
    return [{"MM": f"{month or 1:02d}", "DD": f"{day:02d}", "YYYY": year}[w] for w in want]


_PART_VALUE_JS = "e => (e.value || e.getAttribute('aria-valuenow') || e.getAttribute('aria-valuetext') || '').replace(/\\D/g, '')"


def _fill_date_parts(page: Page, f: dict, value) -> str | None:
    """Workday date picker: focus each part (month, day, year) and type its digits, then check what stuck."""
    parts = date_parts(value, f["format"])
    if parts is None:
        return f"日期格式不对：{value!r}（需要 {f['format']}）"
    if f.get("typed"):  # one box that takes the whole date (SAP's calendar element, SuccessFactors)
        el = _loc(page, f["id"])
        box = el if el.evaluate("e => e.matches('input')") else el.locator("input").first
        box.fill("/".join(parts), timeout=8000)
        box.press("Tab")
        page.wait_for_timeout(200)
        got = el.evaluate("e => e.value || e.getAttribute('value') || ''")
        return None if [int(n) for n in re.findall(r"\d+", got)] == [int(n) for n in parts] else f"日期没填上：想填 {'/'.join(parts)}，页面上是 {got or '空'}"
    for pid, digits in zip(f["part_ids"], parts):
        el = _loc(page, pid)
        try:
            el.click(timeout=3000, force=True)
        except PlaywrightError:
            el.focus(timeout=3000)
        page.keyboard.type(digits, delay=60)
        page.wait_for_timeout(150)
    page.keyboard.press("Tab")
    page.wait_for_timeout(300)
    got = [_loc(page, pid).evaluate(_PART_VALUE_JS) for pid in f["part_ids"]]
    if [int(g) if g else None for g in got] != [int(d) for d in parts]:
        return f"日期没填上：想填 {'/'.join(parts)}，页面上是 {'/'.join(g or '?' for g in got)}"
    return None


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def iso_date(value: str, kind: str) -> str | None:
    """A date as a <input type="date"> ("2028-03-01") or type="month" ("2028-03") wants it. The planner writes
    "03/2028" or "March 2028"; those inputs reject anything but ISO (Notion's Graduation Date stayed empty)."""
    v = str(value).strip()
    if (m := re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", v)):
        year, month, day = m.groups()
    elif (m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)):
        month, day, year = m.groups()
    elif (m := re.fullmatch(r"(\d{1,2})/(\d{4})", v)):
        (month, year), day = m.groups(), None
    elif (m := re.fullmatch(r"(?i)([a-z]{3})[a-z]*\.? (\d{4})", v)) and m.group(1).lower() in _MONTHS:
        month, year, day = str(_MONTHS[m.group(1).lower()]), m.group(2), None
    else:
        return None
    if not 1 <= int(month) <= 12:
        return None
    # no day given: the 15th, so a site that shifts midnight to the previous day (Notion showed 02/29/2028 for
    # 2028-03-01) still shows the right month
    return f"{year}-{int(month):02d}" if kind == "month" else f"{year}-{int(month):02d}-{int(day or 15):02d}"


def clock(v: str) -> str | None:
    """"8:00 AM" as the browser's own time box wants it: "08:00". None for anything that isn't a time with AM or PM."""
    m = re.fullmatch(r"(?i)(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap])\.?m\.?", v.strip())
    return f"{int(m[1]) % 12 + 12 * (m[3].lower() == 'p'):02d}:{m[2] or '00'}" if m else None


def _write_in_editor(loc, value: str) -> str | None:
    """TinyMCE: the words go into the page inside the frame, and the site sends what its own box behind it holds."""
    body = loc.content_frame.locator("body")
    body.scroll_into_view_if_needed(timeout=5000)
    body.fill(value, timeout=8000)
    kept = loc.evaluate("""(frame) => { const id = frame.id.replace(/_ifr$/, ''), own = window.tinymce && tinymce.get(id);
      if (own) own.save();
      const box = document.getElementById(id); return box ? box.value : ''; }""")
    return None if not value.strip() or kept.strip() else "填了，但网站自己那一格还是空的"


def close_calendars(page: Page) -> None:
    """React's date picker opens as soon as the cursor is in its box and stays open over the boxes and the button below it; a press beside it closes it."""
    if page.evaluate("""() => { const open = !!document.querySelector('.react-datepicker-popper');
          if (open) document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); return open; }"""):
        page.wait_for_timeout(150)


def _another_date(shown: str, value: str) -> bool:
    """Both can be read, and they are not the same year or month."""
    if re.fullmatch(r"(19|20)\d\d", value) and re.fullmatch(r"\d{4}", shown):
        return shown != value
    return bool((a := iso_date(shown, "month")) and (b := iso_date(value, "month")) and a != b)


def _pick_in_calendar(page: Page, loc, value: str) -> None:
    """A calendar of years that takes no typing: "Start Year" in Phenom's education entries. Twelve years at a time."""
    year = re.fullmatch(r"\s*((?:19|20)\d\d)\s*", value)
    if not loc.evaluate("e => !!e.closest('.react-datepicker-wrapper')"):
        return
    if not year:
        _pick_month(page, loc, value)
        return close_calendars(page)  # one that doesn't offer the month is still open, over the boxes and the button below it
    close_calendars(page)  # the one of the box before lay over the years of this one
    loc.click(timeout=5000)
    years = page.locator(".react-datepicker__year-text:visible")
    if not years.count():
        page.wait_for_timeout(300)
    for _ in range(8):
        shown = [int(t) for t in years.all_inner_texts() if t.strip().isdigit()]
        if not shown:
            return
        if int(year[1]) in shown:
            one = years.nth(shown.index(int(year[1])))
            if "--disabled" not in (one.get_attribute("class") or ""):
                one.click(timeout=5000)
            return
        turn = page.locator(f".react-datepicker__navigation--{'previous' if int(year[1]) < shown[0] else 'next'}:visible")
        if not turn.count() or "--disabled" in (turn.first.get_attribute("class") or ""):
            return
        turn.first.click(timeout=5000)


def _slashes(v: str) -> str:
    return re.sub(r"^\s*(\d\d)-(\d\d)-(\d{4})\s*$", r"\1/\2/\3", v)  # Acadia's calendar writes 06-30-2026


def _pick_month(page: Page, loc, value: str) -> None:
    """The same calendar with a list of years in its head, over twelve months (AFL, Merz) or, beside a list of months, over the days. It takes no typing either: the site's own guess from the resume stayed, "01/2026" for June. A month it doesn't offer isn't picked."""
    day = iso_date(_slashes(value), "date")
    if not day:
        return
    year, month, date = (int(x) for x in day.split("-"))
    close_calendars(page)
    loc.click(timeout=5000)
    open_one = page.locator(".react-datepicker-popper:visible")
    if not open_one.count():
        page.wait_for_timeout(300)
    lists = open_one.locator(".react-datepicker__header select")
    for i in range(lists.count()):
        names = [n.strip() for n in lists.nth(i).evaluate("e => [...e.options].map((o) => o.textContent)")]
        want = str(year) if all(re.fullmatch(r"\d{4}", n) for n in names) else calendar.month_name[month]
        if want not in names:
            return
        lists.nth(i).select_option(label=want, timeout=5000)
        page.wait_for_timeout(200)
    cell = open_one.locator(f".react-datepicker__month-text.react-datepicker__month-{month - 1}")
    if not cell.count():
        cell = open_one.locator(f".react-datepicker__day--{date:03d}:not(.react-datepicker__day--outside-month)")
    says = (cell.first.get_attribute("aria-label") or "") if cell.count() else ""
    if calendar.month_name[month] in says and str(year) in says and "--disabled" not in (cell.first.get_attribute("class") or ""):
        cell.first.click(timeout=5000)


def fill_field(page: Page, f: dict, value, resolve_file: Callable[[str], Path | None]) -> str | None:
    """Set one field. Returns an error message (instead of raising) when this field can't be set."""
    kind, loc = f["kind"], _loc(page, f["id"])
    try:
        if f.get("ui5") and kind != "combobox":
            return ui5.fill(page, f, value, resolve_file)
        if f.get("rich"):
            return _write_in_editor(loc, str(value))
        if kind in TEXT_KINDS:
            if kind in ("date", "month"):
                value = iso_date(str(value), kind) or value
            loc.scroll_into_view_if_needed(timeout=5000)
            if f.get("tags") is not None:  # one tag per Enter (Paylocity's skills)
                for tag in [v.strip() for v in str(value).split(",") if v.strip()]:
                    if norm(tag) not in {norm(t) for t in f["tags"]}:
                        loc.fill(tag, timeout=8000)
                        loc.press("Enter")
                return None
            if kind == "text":  # one line: the browser drops line breaks, and two bullets ran together (SuccessFactors)
                value = " ".join(str(value).split("\n"))
            if (t := clock(str(value))) and loc.get_attribute("type") == "time":  # hours for each weekday
                value = t
            if picker := loc.evaluate("e => !!e.closest('.react-datepicker-wrapper')", timeout=5000):
                close_calendars(page)
                loc.click(timeout=5000)  # it has to be open while the text goes in: it shows what was typed until it closes
            loc.fill(str(value), timeout=8000)
            if picker:
                close_calendars(page)  # and what it can't read is gone only then
            if str(value) and not loc.input_value():
                # Paylocity's "Available to Start" stayed empty and was recorded as filled: once the cursor is in it, it is
                # the browser's own date box. A box with a mask takes typing only.
                if loc.get_attribute("type") == "date" and (day := iso_date(str(value), "date")):
                    loc.fill(day, timeout=8000)
                else:
                    close_calendars(page)
                    loc.click(timeout=5000)
                    loc.press_sequentially(str(value), delay=30)
                    if picker:
                        close_calendars(page)
                if not loc.input_value():
                    _pick_in_calendar(page, loc, str(value))
                loc.blur()
                if not loc.input_value():
                    return "填了但网页上还是空的"
            elif picker and _another_date(_slashes(had := loc.input_value()), _slashes(str(value))):  # the date that stood there came back
                _pick_in_calendar(page, loc, str(value))
                if re.fullmatch(r"\d\d/\d{4}", had) and _another_date(loc.input_value(), str(value)) and (month := iso_date(str(value), "month")):
                    loc.click(timeout=5000)
                    loc.fill(f"{month[5:]}/{month[:4]}", timeout=8000)  # "April 2026" where the box writes 04/2026
                    close_calendars(page)
                if _another_date(_slashes(loc.input_value()), _slashes(str(value))):
                    return f"日历里选不到 {value}（网页上是 {loc.input_value()}）"
        elif kind == "select":
            for _ in range(10):  # the states come once the country is picked, from the site's server: read as an empty list before that
                if f.get("options"):
                    break
                page.wait_for_timeout(300)
                f["options"] = loc.evaluate("e => [...e.options].filter((o) => o.value).map((o) => o.textContent.replace(/\\s+/g, ' ').trim())", timeout=5000)
            listed, opt = major_pick(f, value, f.get("options") or [])
            if not listed:
                own = asks_school(f.get("label") or "") and norm(re.sub(r"(?i)^the\s+", "", str(value))) in _own_schools()
                opt = _school_option(f, value) if own else best_option(value, f.get("options") or [])
            if opt is None and (twin := _other_state_name(f, str(value))):
                opt = best_option(twin, f.get("options") or [], fuzzy=False)
            if opt is None:
                return f"找不到选项 {value!r}"
            loc.select_option(label=opt, timeout=8000)
            if listed and _OTHER_MAJOR.match(opt.strip()):
                f["picked"] = opt  # the record says what the page shows
        elif kind in ("radio", "buttons"):
            listed, opt = major_pick(f, value, f["options"])
            if not listed:
                opt = best_option(value, f["options"])
            if opt is None:
                return f"找不到选项 {value!r}"
            oid = f["option_ids"][f["options"].index(opt)]
            if kind == "buttons":
                _loc(page, oid).click(timeout=5000)
            else:
                _set_input_checked(page, oid, True)
        elif kind == "checkbox":
            wanted = set()
            if value == []:  # tick none: a box a saved draft already ticked is unticked
                for oid in f.get("option_ids") or []:
                    _set_input_checked(page, oid, False)
            for want in value if isinstance(value, list) else [value]:
                opt = best_option(want, f["options"])
                if opt is None:
                    return f"找不到选项 {want!r}"
                _set_input_checked(page, f["option_ids"][f["options"].index(opt)], True)
                wanted.add(opt)
            for oid, opt in zip(f["option_ids"], f["options"]):  # a saved draft's ticks that are no longer the answer
                if opt not in wanted and opt in (f.get("value") or []):
                    _set_input_checked(page, oid, False)
        elif kind == "checkbox_single":
            _set_input_checked(page, f["id"], value is True or norm(value) in ("true", "yes", "1"))
        elif kind == "combobox" and f.get("prompt") and re.search(r"(?i)skill", f.get("label") or "") \
                and len(parts := [v.strip() for v in re.split(r"[,;、]", str(value)) if v.strip()]) > 1:
            # Workday "Type to Add Skills" takes one skill per pick: add each one not already there; ok if any stuck
            _remove_pills_not_matching(page, f, parts)  # e.g. "Python IDLE" picked by an earlier, looser run
            have = _pill_texts(page, f)
            not_listed = skills_not_listed()
            todo = [v for v in parts[:40] if not any(skill_match(v, [h]) for h in have) and norm(v) not in not_listed]
            errs = [e for e in (_fill_prompt(page, f, v, strict=True) for v in todo) if e]
            if (got := _pill_texts(page, f)):  # the record says what is on the page: 17 were noted, 11 were there
                f["picked"] = ", ".join(got)
                if (none := [v for v in parts[:40] if not any(skill_match(v, [h]) for h in got)]):
                    log.info("   「%s」里没有：%s", (f.get("label") or "")[:50], "、".join(none))
                note_skills(urlsplit(page.url).hostname or "", got, [v for v in todo if v in none])
            return errs[0] if todo and len(errs) == len(todo) and not have else None
        elif kind == "combobox":
            if f.get("editable") and not f.get("prompt") and _STREET.search(f.get("label") or ""):
                return _fill_street(page, f, str(value))
            return _fill_prompt(page, f, str(value)) if f.get("prompt") else _fill_combobox(page, f, str(value))
        elif kind == "date_parts":
            return _fill_date_parts(page, f, value)
        elif kind == "file":
            path = resolve_file(str(value))
            if path is None:
                return f"没有可上传的文件：{value!r}"
            if f.get("tile"):
                return _upload_tile(page, loc, path)
            told = loc.evaluate("""e => !!e.closest('[data-automation-id="attachments-FileUpload"], [data-automation-id="file-upload-drop-zone"]')""", timeout=5000)
            return add_workday_file(page, loc, path) if told else _upload(page, loc, path)
        else:
            return f"不认识的字段类型 {kind}"
    except PlaywrightError as e:
        return f"{type(e).__name__}: {str(e).splitlines()[0][:160]}"
    return None


_NAME_LIMIT = re.compile(r"(?i)\bfile ?names? (?:can ?not|can[’']t|must not|may not|should not) (?:exceed|be (?:longer|more) than) (\d{2,3}) characters")
SENT_AS: dict[str, str] = {}  # a file's own name → the shorter one a site was given


_NOT_TAKEN = re.compile(r"(?i)\b(fail\w*|error|invalid|unable|reject\w*|refused|unsupported|(can|could|was|is) ?not|(can|could|was|is)n['’]t|not (supported|accepted|allowed)|too (large|long|big)|try again)\b")


def _names_shown(text: str, name: str) -> tuple[int, bool]:
    """How often a file's name (or its beginning) is on the page, and whether all of it is, lines that say it wasn't taken left out."""
    lines = [x for x in text.splitlines() if x.strip()]
    bad = [bool(_NOT_TAKEN.search(x)) for x in lines]
    # "Failed" may stand on a line of its own under the name; the old red line about long names may too, and says nothing about this file
    good = [x for i, x in enumerate(lines) if not bad[i] and not (i + 1 < len(lines) and bad[i + 1] and not _NAME_LIMIT.search(lines[i + 1]))]
    return sum(x.count(name[:20]) for x in good), any(name in x for x in good)


def _limits(page: Page) -> list[int]:
    return [int(n) for n in _NAME_LIMIT.findall(page.evaluate("document.body.innerText"))]


def _upload(page: Page, loc, path: Path) -> str | None:
    """Cornerstone takes names of up to 50 characters. "…_Investment_Banking_Research.pdf" has 51: Turner said so in red under the box,
    and the form went on without a resume. The same file goes up once more, its name less the last words."""
    known = _limits(page) if (long := len(path.name) > 40) else []  # the page may say so before it is asked
    old = len(known) - int(loc.get_attribute("data-ja-refused", timeout=5000) or 0) if known else 0  # less the red line of a try that failed
    now, name = known, path.name
    if not known or len(name) <= min(known):
        loc.set_input_files(str(path), timeout=15000)
        for _ in range(6 if long else 0):
            page.wait_for_timeout(100)
            if len(now := _limits(page)) > len(known):
                break
    if not now or len(name) <= (limit := min(now)):
        return None
    stem, room = path.stem, limit - len(path.suffix)
    while len(stem) > room and (cut := re.sub(r"[_\-\s]+[^_\-\s]*$", "", stem)) != stem:
        stem = cut
    name = SENT_AS[path.name] = stem[:room] + path.suffix
    log.info("   文件名最多 %s 个字符，改用 %s 上传", limit, name)
    (often, whole), gone = _names_shown(page.evaluate("document.body.innerText"), name), 0
    loc.set_input_files({"name": name, "mimeType": mimetypes.guess_type(path.name)[0] or "application/octet-stream", "buffer": path.read_bytes()}, timeout=15000)
    for _ in range(20):  # the red line of the first try stays until the file is there: after 0.4 s Henkel's was taken for refused
        page.wait_for_timeout(200)
        text = page.evaluate("document.body.innerText")
        gone = gone + 1 if len(_NAME_LIMIT.findall(text)) <= old else 0  # some wipe the line first and say it again after a moment
        # listed: "Resume_Alex_Rivera_Investmen…", a list cuts it short; or in the place of the first one's name
        now_often, now_whole = _names_shown(text, name)
        if gone > 4 or now_often > often or now_whole and not whole:
            return None
    SENT_AS.pop(path.name)
    loc.evaluate("(e, n) => { e.dataset.jaRefused = n }", len(_limits(page)) - old, timeout=5000)
    return f"网站没收下文件：文件名最多 {limit} 个字符"


_WD_FILE = '[data-automation-id="file-upload-item"]'


def add_workday_file(page: Page, box, path: Path) -> str | None:
    listed = page.locator(_WD_FILE).count()
    box.set_input_files(str(path), timeout=15000)
    return _uploaded_to_workday(page, path, listed)


def remove_workday_file(page: Page, name: str) -> None:
    items = page.locator(_WD_FILE).filter(has_text=name)
    for _ in range(3):
        if not (left := items.count()) or not (out := items.first.locator('[data-automation-id="delete-file"]')).count():
            return
        out.first.click(timeout=5000)
        for _ in range(20):
            if items.count() < left:
                break
            page.wait_for_timeout(200)


def _uploaded_to_workday(page: Page, path: Path, listed: int) -> str | None:
    """Workday says "Successfully Uploaded!" under the file. Next was clicked before that at an employer and Dana-Farber, three
    times over, and "Upload a file is required" ended both. A file that was listed and stays away for 2 s is sent
    once more; one that was never listed isn't, it may only be slow. `listed`: the files there before this one."""
    every, done = page.locator(_WD_FILE), '[data-automation-id="file-upload-successful"]'
    item = every.filter(has_text=path.name)
    for attempt in range(2):
        gone, seen = 0, False
        for n in range(100):
            if item.locator(done).count():
                while item.count() > 1 and (extra := item.last.locator('[data-automation-id="delete-file"]')).count():  # the first one came back after all
                    left = item.count()
                    extra.first.click(timeout=5000)
                    page.wait_for_timeout(1000)
                    if item.count() >= left:
                        return "同一份文件传了两次，删不掉多的那份"
                return None
            if n > 15 and not seen and every.count() == listed + 1 == every.locator(done).count():
                return None  # listed under a shortened name; the last check reads which file it is
            seen, gone = seen or item.count() > 0, gone + 1 if seen and not item.count() else 0
            if gone > 6:
                break
            page.wait_for_timeout(300)
        if attempt or not gone:
            break
        again = page.locator('[data-automation-id="file-upload-input-ref"]')
        if again.count() != 1:
            break
        again.evaluate("e => { e.value = '' }")  # the same file twice is no change to the browser
        again.set_input_files(str(path), timeout=15000)
    return "文件一直没传完"


def _upload_tile(page: Page, icon, path: Path) -> str | None:
    """SuccessFactors: the tile opens a dialog with the file input; the tile then shows the file's name. A required file can't
    be taken out first, only replaced: there the old name proves nothing, the site's "uploaded" tick does."""
    if icon.evaluate("e => /:_uploadButton$/.test(e.id)"):
        return _upload_by_link(page, icon, path)
    wrap = icon.locator('xpath=ancestor::*[contains(@class, "attachWrapper")][1]')
    wrap_id = wrap.get_attribute("id", timeout=5000)
    wrap.evaluate("""w => { const l = w.querySelector('.successBtn [id$="_attachDownloadLabelLink"]'); if (l) l.dataset.jaOld = '1'; }""")
    icon.click(timeout=8000)
    page.locator('[role="dialog"]:visible input[type="file"]').first.set_input_files(str(path), timeout=15000)
    for _ in range(80):  # the resume's tile is drawn anew with another id once the site has read the file
        page.wait_for_timeout(500)
        said = page.evaluate("""([id, name]) => { const seen = (e) => e && e.getBoundingClientRect().height > 1, words = (e) => (e.innerText || '').trim();
          const w = document.getElementById(id), bad = w && w.querySelector('[id$=":_validationMsg"]'), bare = (v) => v.replace(/\\s+/g, '');
          if (seen(bad) && words(bad)) return 'x' + words(bad);
          return [...document.querySelectorAll('.attachWrapper')].some((t) => { const l = t.querySelector('[id$="_attachDownloadLabelLink"]');
            return (!w || t === w) && t.querySelector('.removeAttachments, .successBtn') && bare(t.innerText).includes(bare(name)) &&
              (!l || !l.dataset.jaOld || seen(t.querySelector('.attachSuccessIcon'))); }) ? 'ok' : ''; }""",
                             [wrap_id, path.name])
        if said:
            return None if said == "ok" else f"网站没收下文件：{said[1:160]}"
    return "文件传了 40 秒，网页上还没显示"


def _upload_by_link(page: Page, link, path: Path) -> str | None:
    """SuccessFactors' older form: the dialog has a button of its own that sends the file, says "File is
    uploaded successfully" and closes. The form then says "<name>'s Resume (pdf)", whatever the file is called.
    On the profile before it all of this gets new ids once the site has read the file, and a new profile opens with the window up."""
    profile = link.evaluate("e => e.closest('.candProfileUpperRight') ? (e.getAttribute('aria-label') || e.innerText).trim() : ''", timeout=5000)
    what = re.sub(r"(?i)^(upload|update|click here to attach your)\s+", "", profile)
    box = f'.candProfileUpperRight .candidate_summary:has([aria-label="Upload {what}"], [aria-label="Update {what}"])' if profile else \
        f"""[id="{link.locator('xpath=ancestor::*[starts-with(@id, "upload")][1]').get_attribute("id", timeout=5000)}"]"""
    # every file has a number of its own there; the words stay the same, also over the one an earlier application left
    holds = lambda: page.locator(box).evaluate("""e => { const f = e.querySelector('.resume_exists');  // noqa: E731
        return f ? [...f.innerHTML.matchAll(/attachmentId=(\\d+)/g)].map((m) => m[1]).join() || 'a file' : ''; }""", timeout=5000)
    before = holds()
    dialog = page.locator('[role="dialog"]').filter(has=page.locator('input[type="file"]')).locator("visible=true")
    if not (profile and dialog.count()):
        link.click(timeout=8000)
    dialog.last.locator('input[type="file"]').set_input_files(str(path), timeout=15000)
    dialog.last.get_by_role("button", name=re.compile(r"^\W*upload\W*$", re.I)).click(timeout=8000)
    said = ""
    for _ in range(60):
        page.wait_for_timeout(500)
        if not dialog.count():
            for _ in range(90 if profile else 10):  # the profile shows the file when the site has read it
                page.wait_for_timeout(500)
                if (now := holds()) and now != before:
                    return None
            return "窗口关了，网页上还是原来那份文件" if before else "文件传完了，网页上还是没有"
        try:
            said = " ".join(dialog.last.inner_text(timeout=1000).split())
        except PlaywrightError:
            pass  # closing
    return f"文件传了 30 秒，窗口还没关：{said[:160]}"


# Workday keeps the same URL and page header (the job title) on every step: the active step and the step's heading tell them apart
_PAGE_SIG_JS = """() => { const q = (s) => { const e = document.querySelector(s); return e ? e.innerText.trim() : ''; };
  return [location.pathname, q('[data-automation-id="pageHeaderTitleText"], h1'),
          q('[data-automation-id="progressBarActiveStep"]') || q('[aria-current="step"]')
            || ((document.querySelector('[ui5-wizard-step][selected]') || document.body).getAttribute('title-text') || '').replace('*', '').trim(),
          q('[data-automation-id="applyFlowPage"] h2') || q('main h2') || q('h2')].join('|'); }"""


def page_signature(page: Page) -> str:
    """Which page / form step we're on: a change mid-fill means the page moved on (e.g. an Enter submitted it)."""
    try:
        return page.evaluate(_PAGE_SIG_JS)
    except PlaywrightError:
        return ""


def wait_until_left(page: Page, sig: str, ids: list[str], seconds: float = 15) -> bool:
    """After "Next": the heading already names the new step while the old step's fields are still on the page. Wait until
    they are gone. Returns at once while the step hasn't changed; a site that keeps its fields costs `seconds`."""
    js = "ids => ids.some(id => document.querySelector(`[data-ja-id=\"${id}\"]`))"
    for _ in range(int(seconds * 2)):
        try:
            if page_signature(page) == sig or not page.evaluate(js, ids):
                return True
        except PlaywrightError:
            pass  # navigating
        page.wait_for_timeout(500)
    return False


# said while a step is being saved; not that something is wrong with it
_NOTICE = re.compile(r"(?i)^(?!.*\b(error|fail\w*|could|cannot|can't|unable|required|invalid|must|not)\b).*\b(sav(ing|ed)|loading|please wait|submitting|processing|success\w*)\b")


def wait_until_moved(page: Page, sig: str, errors: list[str], seconds: float = 30) -> bool:
    """After "Next": True once the next step's heading is there, False when the site stays and says why, or has answered
    and stays all the same. Saving three jobs and three languages took an employer longer than the fixed 3 s: the same step was
    read and planned again, and when the page then moved on, every one of its fields was waited for 5 to 20 s."""
    net, t0, told = traffic(page), time.monotonic(), 0.0
    while (now := time.monotonic() - t0) < seconds:
        if page_signature(page) not in (sig, ""):
            return True
        if now > 1:
            try:
                said = [e for e in snapshot(page).errors if e not in errors and not _NOTICE.search(e)]
            except PlaywrightError:
                said = []  # changing pages
            told = (told or now) if said else 0.0
            if said and (net.quiet(300) or now - told >= 3):
                return False
        if now > 3 and net.quiet(1500):
            return False
        page.wait_for_timeout(100)
    return False


def all_there(page: Page, f: dict) -> bool:
    """The field with each of its choices or date boxes. A site can keep the question and draw its choices anew: an employer's
    Yes / No after the country was picked, and the old ones were waited for 15 s. Or turn a box into a hidden one:
    an employer's "Contact Number", once "Preferred Method" is Email. Or put the whole question away: an employer's race and
    military service, once "Do you choose to disclose?" is No. A section that a button or a tab folds up is still
    asked, and goes with the form: that one is not gone."""
    ids = [f["id"], *(f.get("option_ids") or []), *(f.get("part_ids") or [])]
    try:
        return page.evaluate("""ids => ids.every((id) => { const e = document.querySelector(`[data-ja-id="${id}"]`);
            const away = e && e.parentElement && e.parentElement.closest('[hidden]'), by = away && away.id && `[aria-controls~="${CSS.escape(away.id)}"]`;
            const folded = away && (away.matches('[role="tabpanel"], [hidden="until-found"]') || by && document.querySelector(`button${by}, a${by}, summary${by}, [role="button"]${by}, [role="tab"]${by}`));
            return e && e.type !== 'hidden' && (!away || !!folded); })""", ids)
    except PlaywrightError:
        return False


def still_on_page(page: Page, f: dict) -> bool:
    """The field we are about to fill is still there: the page was redrawn, not left (Eightfold's sidebar marks the
    section in view as the current step, so the page signature changes as the agent works down one long form)."""
    try:
        return _loc(page, f["id"]).count() > 0
    except PlaywrightError:
        return False


def is_empty(f: dict) -> bool:
    v = f.get("value")
    return v in (None, "", [], False)


def missing_required(fields: list[dict]) -> list[str]:
    return [f["label"] or f["id"] for f in fields if f.get("required") and is_empty(f)]
