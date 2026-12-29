"""Answers a finished form was checked with, given again word for word the next time the same job is filled in.

The trial fill passed every check, then the real run had the LLM write the essay again, and the new
text claimed a team the applicant never led. So once a form has passed the pre-submit check and the caller's reviewer,
its answers are kept in the `checked_answers` table (one row per job), and answers.plan() takes them from here instead
of asking the LLM. Everything after that is unchanged: fields are read back, sensitive answers and the whole form are
checked as before.

A question is answered afresh when its wording or options changed, the job's resume changed, an answers.yaml entry or a
part of profile.yaml that applies to it changed, a later check named it, or it asks for today's date.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from . import answers, audit, forms
from .forms import CHOICE_KINDS, best_option, is_empty, norm

log = logging.getLogger("jobagent")

BASIS = "沿用试填"   # what the review shows as the source of such an answer
_TABLE = "CREATE TABLE IF NOT EXISTS checked_answers (job_id TEXT PRIMARY KEY, at TEXT NOT NULL, mode TEXT NOT NULL, data TEXT NOT NULL)"
_FORMAT = 1          # raise it when `data` changes: older rows are then ignored
_LONG = 60           # dropdowns this long are read a part at a time: a different part isn't a different list

# which part of profile.yaml a question is about. A short answer that matches none depends on all of it.
_TOPICS = {
    "work_authorization": r"sponsor|visa|authori[sz]|citizen|national|resident|green card|immigra|\b(cpt|opt|ead|f-?1|h-?1b)\b|"
                          r"right to work|eligib|legal|export|permit",
    "eeo": r"gender|\bsex\b|\brace\b|racial|ethnic|hispanic|latin|veteran|disab|orientation|transgender|pronoun|identif",
    "education": r"school|universit|college|degree|major|field of study|discipline|\bgpa\b|grade|graduat|education|student|"
                 r"senior|junior|enroll|course",
    "availability": r"availab|start|begin|when can|earliest|duration|weeks|hours|full[- ]?time|summer|spring|\bfall\b|winter|\bterm\b",
    "contact": r"address|\bcity\b|\bstate\b|\bzip\b|postal|country|county|phone|e-?mail|locat|resid|\blive\b|commut",
    "name": r"\bname\b|sign",
    "links": r"linkedin|github|website|portfolio|\burl\b",
    "defaults": r"salary|compensation|\bpay\b|locat|hear about|previous|\bever\b|worked|former|source",
}
_ESSAY_TOPICS = ("education", "availability")
_ASKS_TODAY = re.compile(r"(?i)\btoday\b|\bcurrent date\b|^\W*date\W*$|\bdate (signed|of (signature|application))\b|"
                         r"\bsign(ed|ature)?\b.*\bdate\b|\bas of (today|now)\b")
# a question about the answer before it: it goes with that one
_FOLLOW_UP = re.compile(r"(?i)\bif (yes|no|so|not|other|applicable|selected|answered|"
                        r"you('ve| have)? (previously )?(selected|answered|chose|picked|responded|indicated))\b|"
                        r"\b(the )?above\b|^\W*(please )?(specify|explain|elaborate)\b")
_DATE_FORMATS = ("%m/%d/%Y", "%Y-%m-%d", "%m-%d-%Y", "%m/%d/%y", "%d/%m/%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y")


def _hash(x) -> str:
    return hashlib.sha1(json.dumps(x, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _key(f: dict) -> str:
    return json.dumps([f["kind"], " ".join(str(f.get("label") or "").split()).casefold(), f.get("nth", 0)], ensure_ascii=False)


def _alike(f: dict, fields: list[dict]) -> int:
    """How many boxes of the page have this wording. An employer's "End date" of a job comes up only once its "current" box is unticked:
    then the first two on the page are the schools', and they got the jobs' dates."""
    return sum(norm(o.get("label")) == norm(f.get("label")) for o in fields)


def _options(f: dict) -> str:
    """"" when they weren't read (a dropdown that already shows a pick)."""
    opts = sorted({norm(o) for o in f.get("options") or [] if o})
    return _hash(opts) if opts else ""


def _rules(f: dict, profile: dict, company: str | None = None) -> str:
    """Everything the applicant decides that applies to this question (at this employer): a change means it has to be answered again."""
    label = f.get("label") or ""
    topics = [t for t, rx in _TOPICS.items() if re.search(rx, label, re.I)] or \
        (_ESSAY_TOPICS if f["kind"] == "textarea" else list(_TOPICS))
    return _hash([answers.rules_for(label, company), {t: profile.get(t) for t in topics}])


def _file_hash(path: Path | None) -> str:
    try:
        return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:16] if path else ""
    except OSError:
        return ""


def _one(v):
    """A radio's value is a list of one."""
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def _same(a, b) -> bool:
    """The same answer to the letter; only spacing may differ."""
    flat = lambda v: [" ".join(str(x).split()) for x in v] if isinstance(v, list) else " ".join(str(v or "").split())  # noqa: E731
    a, b = _one(a), _one(b)
    return sorted(flat(a)) == sorted(flat(b)) if isinstance(a, list) and isinstance(b, list) else flat(a) == flat(b)


def _redate(value, then: date, today: date):
    """The value with the day it was checked replaced by today, or None when it doesn't contain that day."""
    if not isinstance(value, str):
        return None
    for fmt in _DATE_FORMATS:
        for strip in (False, True):  # "07/04/2026" and "7/4/2026"
            old, new = then.strftime(fmt), today.strftime(fmt)
            if strip:
                old, new = (re.sub(r"\b0(\d)", r"\1", s) for s in (old, new))
            if re.search(rf"(?<!\d){re.escape(old)}(?!\d)", value):
                return re.sub(rf"(?<!\d){re.escape(old)}(?!\d)", new, value)
    return None


def _about(f: dict, labels: list[str]) -> bool:
    """One of `labels` is this question; a long one may be cut short or have a note after it."""
    label = norm(f.get("label"))
    return any(n == label or min(len(n), len(label)) >= 25 and (n.startswith(label) or label.startswith(n)) for n in map(norm, labels) if n)


class Checked:
    """One job's checked answers, for one run. `named`: the questions a later check found something wrong with, None
    when it didn't say which."""

    def __init__(self, items: dict[str, dict], day: str, profile: dict, named: list[str] | None = (), company: str | None = None):
        self.company = company
        self.items, self.day, self.profile, self.named = items, date.fromisoformat(day), profile, named
        self.drift = False  # a question was answered differently this time: its follow-ups can't be reused

    def pick(self, ask: list[dict], fields: list[dict], entries: list[str]) -> dict[str, dict]:
        """field id → {"value", "basis", "same"} for the questions that need no new answer. `same`: the page already
        shows it. `entries`: the companies and schools this page has or is about to get."""
        out, waiting, afresh = {}, {f["id"] for f in ask}, False
        for f in fields:
            if f["id"] not in waiting:
                afresh = False
                continue
            follow_up = bool(_FOLLOW_UP.search(f.get("label") or ""))
            hit = None if follow_up and (afresh or self.drift) else self._get(f, entries, _alike(f, fields))
            if hit is not None:
                out[f["id"]] = hit
            if not follow_up:
                afresh = hit is None
        return out

    def _get(self, f: dict, entries: list[str], alike: int) -> dict | None:
        a = self.items.get(_key(f))
        if a is None or a.get("ambiguous") or a["rules"] != _rules(f, self.profile, self.company) or a["note"] != norm(f.get("note")) \
                or a.get("alike", 1) != alike:
            return None
        value, blank = a["value"] if f["kind"] == "checkbox" else _one(a["value"]), a["value"] in (None, "", [], False)
        if blank and (f.get("required") and not a["required"] or not is_empty(f)):
            return None
        if answers.is_entry(f) and not (len(entries) == len(a["entries"]) and all(
                best_option(now, [then], fuzzy=False) for now, then in zip(entries, a["entries"]))):
            return None  # "Work Experience 1 — From" belongs to whatever job is entry 1 on this page
        now, listed = _options(f), f.get("options") or []
        if now and now != a["options"] and not blank:
            offered = all(best_option(v, listed, fuzzy=False) for v in (value if isinstance(value, list) else [value]))
            if not offered or a["options"] and not (len(listed) >= _LONG and a["count"] >= _LONG):
                return None
        if not blank and (redated := _redate(value, self.day, answers.today())) is not None:
            return {"value": redated, "basis": BASIS, "same": _same(f.get("value"), redated)}
        if _ASKS_TODAY.search(f.get("label") or "") or _ASKS_TODAY.search(f.get("note") or ""):
            return None
        same = not blank and _same(f.get("value"), value)
        if not same and f["kind"] == "combobox" and a.get("typed") and (f.get("editable") or f.get("prompt")):
            value = a["typed"]  # a search box: what found the pick last time
        return {"value": value, "basis": BASIS, "same": same}

    def was_wrong(self, f: dict) -> bool:
        """A check stopped on this answer: ask the LLM itself, not the cache it shares with other jobs."""
        return self.named is None or _about(f, self.named)

    def answered(self, f: dict, value) -> None:
        """A question that had to be answered again, and what it got this time."""
        a = self.items.get(_key(f))
        if a and f["kind"] in CHOICE_KINDS and not (_same(a["value"], value) or isinstance(value, str) and isinstance(_one(a["value"]), str)
                                                    and best_option(value, [_one(a["value"])], fuzzy=False)):
            self.drift = True


# Every database error below only costs a new answer next time; it must never stop an application that is otherwise fine.

def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)  # of its own: this runs in a worker thread
    conn.execute(_TABLE)
    return conn


def _read(ctx) -> dict | None:
    with closing(_connect(ctx.db_path)) as conn:
        row = conn.execute("SELECT data FROM checked_answers WHERE job_id = ?", (ctx.row["id"],)).fetchone()
    data = json.loads(row[0]) if row else None
    return data if data and data.get("format") == _FORMAT else None


def load(ctx) -> Checked | None:
    """This job's checked answers, unless there are none or its resume has changed since."""
    if ctx.db_path is None:
        return None
    try:
        data = _read(ctx)
    except (sqlite3.Error, ValueError) as e:
        log.warning("   读不到上次核对过的答案（%s），这次重新作答", e)
        return None
    if data is None:
        return None
    if data["answers"] and data["resume"] != [ctx.row["resume"], _file_hash(ctx.resume_pdf)]:
        log.info("   简历和上次核对时不一样，答案全部重新作答")
        data["answers"] = {}
    if data["answers"]:
        log.info("   有 %s 核对过的答案：没变化的题照用", data["at"][5:16].replace("T", " "))
    return Checked(data["answers"], data["day"], ctx.profile, data["named"], ctx.row["company"])


def save(page, adapter, ctx, qa: list[dict]) -> None:
    """Keep what the form shows, right after the audit and the reviewer passed it."""
    if ctx.db_path is None:
        return
    typed = {(q["kind"], q["label"], q.get("nth", 0)): q["value"] for q in qa if not q.get("error") and q["kind"] in ("combobox", "file")}
    ours = {(q["label"], q.get("nth", 0)) for q in qa}
    last = [f for f in forms.snapshot(page, adapter.root).fields if adapter.relevant(f)]
    items: dict[str, dict] = {}
    for where, fields in [*ctx.visited, (forms.page_signature(page) if last else "", last)]:
        entries, here = answers.entry_names(fields), fields is last
        for f in fields:
            if not f.get("label"):
                continue
            place = (f.get("label"), f.get("nth", 0))
            if place not in ours and not is_empty(f):
                continue  # the site's own text, never our answer: at an employer its resume parser put the employer under Department
            f = {**f, "options": f.get("options") or ctx.field_options.get(place) or []}
            known = typed.get((f["kind"], *place))
            fix = None if here else audit.correction(ctx, f)  # corrected on its page after we had left it
            value = (known or "") if f["kind"] == "file" else f.get("value") if fix is None else fix
            a = {"value": value, "required": bool(f.get("required")), "options": _options(f), "count": len(f["options"]),
                 "rules": _rules(f, ctx.profile, ctx.row["company"]), "entries": entries if answers.is_entry(f) else [], "where": where,
                 "note": norm(f.get("note")), "alike": _alike(f, fields)}
            if known and fix is None:
                a["typed"] = known
            before = items.get(_key(f))
            if before and before["where"] != where and not _same(before["value"], value):
                a["ambiguous"] = True  # the same words on two pages with two answers: nothing tells them apart
            items[_key(f)] = a
    _write(ctx, {**_new(), "resume": [ctx.row["resume"], _file_hash(ctx.resume_pdf)], "answers": items})


def _new() -> dict:
    return {"format": _FORMAT, "at": datetime.now().isoformat(timespec="seconds"), "day": answers.today().isoformat(), "resume": [], "answers": {}, "named": []}


def _write(ctx, data: dict) -> None:
    try:
        with closing(_connect(ctx.db_path)) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO checked_answers (job_id, at, mode, data) VALUES (?, ?, ?, ?)",
                         (ctx.row["id"], data["at"], ctx.mode, json.dumps(data, ensure_ascii=False)))
    except sqlite3.Error as e:
        log.warning("   没能记下核对过的答案（%s），下次会重新作答", e)


def drop(ctx, labels: list[str] | None) -> None:
    """A check found something wrong with these questions: don't give the same answers again. None: it didn't say
    which, so none of them is reused."""
    if getattr(ctx, "db_path", None) is None or labels == []:
        return
    try:
        data = _read(ctx)
    except (sqlite3.Error, ValueError) as e:
        log.warning("   没能更新核对过的答案（%s）", e)
        return
    data = data or _new()
    if labels is None or data["named"] is None:
        data["answers"], data["named"] = {}, None
    else:
        data["named"] = sorted({*data["named"], *labels})
        data["answers"] = {k: a for k, a in data["answers"].items() if not _about({"label": json.loads(k)[1]}, labels)}
    _write(ctx, data)
