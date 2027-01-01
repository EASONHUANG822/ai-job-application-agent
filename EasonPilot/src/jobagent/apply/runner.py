"""Apply to shortlisted jobs: open → fill (one or more steps) → submit, or stop before submit in dry-run → record."""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from collections import Counter
from calendar import monthrange
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config, history, pipeline, resume_match, rules, shared, site_pace
from ..db import DB
from ..llm import LLM, Throttled
from openai import RateLimitError
from ..resume import default_kind
from ..rules import blocked_company, csv_category, too_old
from . import accounts, answers, audit, cover_letter, forms, pause, person, reuse, statement, timing
from .adapters import (EDU_SCHOOL, OTHER_SCHOOL, Adapter, Blocked, Failed, Skip, Stalled, Unconfirmed, Walled, adapter_for, already_applied_reason, caption, click_button,
                       close_cookie_window, home_page, looks_like_application, name_unlisted_school, page_lines, press_through, settle, site_down)
from .adapters import refused as _refused
from .browser import BrowserSession, bring_forward
from .mail import Mailbox

log = logging.getLogger("jobagent")

# "它有在线测评的话，你就停下来标记一下，然后直接跳过"
ASSESSMENT = "这家要做在线测评，留给本人做：前面的都填好、存成草稿了，登录进去做完测评就能交"
SAME_PAGE = 8    # times Next is pressed on one page, others in between: two pages that send each other back were followed to the last step
MAX_STEPS = 45   # pages plus waits for slow pages / refreshes (J&J ran out at 12; Taleo reads every page twice, and Mercedes-Benz had nine); stuck pages are caught separately
# Anything not submitted goes on the manual-apply list and is never retried automatically,
# so a job you apply to by hand can't be applied to again by the agent.
STAGE = {"submitted": "applied", "skip": "skip", "blocked": "manual", "unconfirmed": "manual", "failed": "manual"}
CSV_STATUS = {"submitted": history.SUBMITTED, "skip": history.SKIPPED, "blocked": history.FAILED,
              "unconfirmed": history.FAILED, "failed": history.FAILED}
LABEL = {"submitted": "✅ 已提交", "dry_run": "🟡 试运行：已填完", "skip": "⏭ 跳过", "blocked": "✋ 需人工处理",
         "unconfirmed": "❓ 未确认", "failed": "❌ 失败", "retry": "🔁 稍后重试", "held": "⏸ 先不动"}
# unknown sites that show no fillable form need a person (usually an account wall); known ATSes get retried
_MANUAL = {True: "（这个网站可能需要先登录，请手动投）", False: ""}
# The attempts row written right before a real submit click. _record's row for the outcome supersedes it; if the run
# dies in between (killed session, crash, closed laptop, minutes into an emailed-code wait) it stays the job's latest
# attempt, and the next run must not apply again: recover_interrupted() sends the job to the manual list instead.
SUBMITTING = "submitting"
CODE_WAIT_SECONDS = 600  # for a person to fetch an emailed code and type it in the visible window
# every "the click may have gone through" reason starts with 点了提交但: report.write_manual_list lists those under
# 可能已经提交 (check the inbox first) instead of with the jobs to apply to by hand
INTERRUPTED = ("点了提交但程序没等到结果就中断了（{at} 点的提交；进程被关掉、崩溃或电脑休眠），可能已经提交："
               "请先运行 `uv run jobagent brief` 或查邮箱有没有确认信，确认没投成再重新排队（jobagent mark <ID> apply）")
REVIEW_LABEL = "总核对 agent"
AFTER_CLICK = "点了提交但之后出错（{error}），可能已经提交，请先查邮箱有没有确认信"


@dataclass
class Outcome:
    status: str
    reason: str
    answers: list[dict] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    url: str = ""
    wall: bool = False  # stopped by a whole-page security check
    turned: bool = False  # "Next" was pressed and no other page was seen after it: on some sites that sends the application


@dataclass
class ApplyContext:
    llm: LLM
    profile: dict
    mode: str                                  # dry_run | submit
    mailbox: Mailbox | None
    credentials: tuple[str, str] | None
    shots_dir: Path
    base_profile: dict | None = None           # `profile` before it was adjusted to the job (answers.job_profile)
    accounts_in_dry_run: bool = False          # allow Workday sign-in / sign-up during dry runs
    headed: bool = False                       # a person can see the window (and finish a CAPTCHA themselves)
    unwatched: bool = False                    # there is a window, but nobody was asked to look at it: it says so
    he_submits: bool = False                   # in a window that comes forward the person presses Submit, not the program
    guest_tried: bool = False                  # "Apply without an account" was pressed for this job
    resume_pdf: Path | None = None             # this job's resume file
    person_checks: int = 0                     # whole-page "are you human" checks a person passed for this job
    person_turn: object = None                 # this window is the one the person may be called to (person.py)
    started: float = 0                         # when this job was begun
    resume_step: bool = False                  # ... or on a first page that asks only for it
    posting: str = ""                          # the job description on the employer's own page, as shown today
    descriptions: dict = field(default_factory=dict)   # job id → the description the caller has on file
    places: dict = field(default_factory=dict)         # job id → where the caller says the job is
    dialog_upload: bool = False                # the resume was already given to a dialog in front of the form
    letter_inside: bool = False                # the resume that was uploaded has the cover letter behind it, in the same PDF
    letter_sent: bool = False                  # the cover letter the posting wants stands beside the resume in the box for all files
    letter: Future | None = None               # ... being written
    paper: Future | None = None                # the short statement the posting wants from everybody, being written (statement.py)
    paper_sent: str = ""                       # ... and the name under which the site has taken it
    insists: set = field(default_factory=set)  # questions without a star that the site called empty
    unlisted: set = field(default_factory=set) # schools of the resume this form has no way to enter: their entries were taken off
    workday_auth_attempts: int = 0
    workday_signin_tried: bool = False
    workday_account_created: bool = False
    workday_verified: bool = False
    row: object = None                         # the job being worked on (one context per worker thread)
    answer_cache: dict = field(default_factory=dict)   # this job's LLM answers, reused when a page is re-filled
    corrections: dict = field(default_factory=dict)    # fixes from the pre-submit check: (label, nth) → value
    audit_rounds: int = 0                              # correction rounds used by the pre-submit check
    filled_again: set = field(default_factory=set)     # jobs filled a second time, the site having lost a school or a job of his
    seen: list = field(default_factory=list)           # every field shown on earlier pages, with what it displayed
    printed: dict = field(default_factory=dict)        # each page's whole text, to see where such a sentence stands; None: unreadable
    binds: list = field(default_factory=list)          # sentences on earlier pages by which the applicant gives up a right
    field_options: dict = field(default_factory=dict)  # (label, nth) → dropdown options read while filling
    audit_settled: dict = field(default_factory=dict)  # (label, value) that stayed after re-entering the fix
    db_path: Path | None = None                        # where the "submitting" marker goes before a real submit
    submit_clicked: bool = False                       # this job's submit button was (maybe) clicked
    turned: str = ""                                   # the page "Next" was pressed on, until another one has come
    part_sent: bool = False                            # a "Submit" was clicked and another page came: failing there is "unconfirmed"
    code_active: bool = False                          # no further screenshots or raw errors for this application
    qa: list = field(default_factory=list)             # this job's answers so far (an adapter adds what it chose in a dialog)
    reviewer: object = None                            # second opinion on the whole form: (row, sheet) → problems
    checked: object = None                             # reuse.Checked: this job's answers that passed every check before
    visited: list = field(default_factory=list)        # (page, its fields) as we left each page, for reuse.save


def read_credentials(path: Path) -> tuple[str, str] | None:
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    e = re.search(r"(?im)^\s*(?:email|e-mail|邮箱)\s*[:：=]\s*(\S+)", text)
    p = re.search(r"(?im)^\s*(?:password|密码)\s*[:：=]\s*(\S+)", text)
    return (e.group(1), p.group(1)) if e and p else None


def read_backup_password(path: Path, n: int = 2) -> str:
    """A second password the applicant wrote down, for sites that refuse the first as too short.
    n=3: a third, for sites that refuse both."""
    names = rf"password ?{n}|密码 ?{n}" + ("|backup password|备用密码" if n == 2 else "")
    p = re.search(rf"(?im)^\s*(?:{names})[ \t]*[:：=][ \t]*(\S+)", path.read_text(encoding="utf-8")) if path.exists() else None
    return p.group(1) if p else ""


RESUME_AND_LETTER = "resume_and_letter"  # both in one PDF


def resolve_file(profile: dict, row, what: str, accept: str) -> Path | None:
    if what == "resume":
        r = profile["resumes"].get(row["resume"]) or profile["resumes"][default_kind(profile)]
        a = (accept or "").lower()
        pdf, docx = config.ROOT / (r.get("pdf") or r["docx"]), config.ROOT / (r.get("docx") or r["pdf"])
        use_docx = (bool(a) and "pdf" not in a and "doc" in a) or not pdf.exists()  # no PDF exported yet: send the .docx
        return docx if use_docx else pdf
    if what.startswith("transcript"):
        # `transcript` is the latest school's; other degrees go in `transcripts: {bachelor: …}`
        level = what.partition("_")[2]
        latest = str((profile.get("education") or [{}])[0].get("level") or "")
        path = (profile.get("transcripts") or {}).get(level) or (profile.get("transcript") if level in ("", latest) else None)
        return config.ROOT / path if path else None
    if what == RESUME_AND_LETTER:
        return cover_letter.behind(row["id"], resolve_file(profile, row, "resume", ""))
    if what == "statement":
        return statement.on_file(row["id"])
    return cover_letter.on_file(row["id"]) if what == "cover_letter" else None


_TRANSCRIPT = {"transcript_bachelor": "本科", "transcript_master": "研究生", "transcript_phd": "博士"}


def unreviewed_resume(profile: dict, row) -> str | None:
    """Why this job's resume must not be sent to an employer yet (`reviewed: false` in profile.yaml), or None."""
    resumes = profile.get("resumes") or {}
    r = resumes.get(row["resume"]) or (resumes[default_kind(profile)] if resumes else {})
    if r.get("reviewed") is not False:
        return None
    return (f"这个岗位配的简历「{r.get('name') or row['resume']}」还没核对过，没有提交。核对后把 profile.yaml 里它的 "
            "reviewed 改成 true，再运行 jobagent mark <ID> apply")


def _show(v) -> str:
    if isinstance(v, list):
        return "、".join(map(str, v))
    if isinstance(v, bool):
        return "勾选" if v else "不勾选"
    return str(v)


def _uploaded(page: Page, path: Path | None) -> bool:
    """The file's name is already listed on the page (Workday redraws the upload box after each upload)."""
    try:
        # not in a list of files saved earlier, offered but not chosen
        return bool(path) and any(page.get_by_text(name, exact=False).evaluate_all("es => es.some((e) => e.tagName !== 'OPTION')")
                                  for name in {path.name, forms.SENT_AS.get(path.name, path.name)})
    except PlaywrightError:
        return False


def _sent_now(page: Page, ctx: ApplyContext, row, what: str, path: Path | None, qa: list) -> bool:
    """The file is up. The resume with the letter behind it has the resume's own name, and so has a new letter that of the one the last check stopped:
    where a site kept the file of a broken-off visit (Breezy), the name doesn't tell which of them it is. Then it goes up once more."""
    if not _uploaded(page, path):
        return False
    if what == RESUME_AND_LETTER:
        return getattr(ctx, "letter_inside", False)
    if any(q["kind"] == "file" and q["value"] == what and not q["error"] for q in qa):
        return True
    if what == "cover_letter":
        return path.stat().st_mtime < getattr(ctx, "started", 0)  # else written since this visit began
    return what != "resume" or not cover_letter.behind(row["id"], path).is_file()


def _beside(work) -> Future:
    """`work()` in a thread of its own, while this one goes on with the page. Nothing in it may touch the page."""
    out: Future = Future()

    def run() -> None:
        try:
            out.set_result(work())
        except BaseException as e:  # noqa: BLE001 - raised where the result is asked for
            out.set_exception(e)
    threading.Thread(target=run, daemon=True).start()
    return out


def _resume_box(page: Page, todo: list[dict], row, ctx: ApplyContext) -> answers.Item | None:
    """The empty resume box of this page, when the file isn't up yet."""
    for f in todo:
        it = answers._deterministic(f, ctx.profile, row) if f["kind"] == "file" and forms.is_empty(f) else None
        if it is not None and it.value == "resume":
            path = resolve_file(ctx.profile, row, "resume", f.get("accept", ""))
            return None if _uploaded(page, path) or audit.correction(ctx, f) is not None else it
    return None


def _upload_first(page: Page, adapter: Adapter, it: answers.Item, row, ctx: ApplyContext, qa: list) -> str | None:
    """The upload the fill loop would begin with, done while the LLM thinks: the site reads the file for 3.5 s anyway.
    Returns what went wrong: the fill loop then uploads again and reports it."""
    f = it.field
    adapter.clear_way(page, ctx)
    timing.mark("上传简历")
    if err := forms.fill_field(page, f, it.value, lambda v: resolve_file(ctx.profile, row, v, f.get("accept", ""))):
        return err
    qa.append({"label": f["label"], "kind": "file", "value": it.value, "basis": it.basis, "error": None, "nth": f.get("nth", 0)})
    adapter.resume_read(page, 3500)
    return None


def _letter_for(boxes: list[dict], row, ctx: ApplyContext, resume_pdf: Path) -> Path:
    """The cover letter these boxes insist on. Runs beside the page: it takes as long as the answers to all other questions."""
    if any((a := (f.get("accept") or "").lower()) and "pdf" not in a and "*" not in a for f in boxes):
        raise cover_letter.NoLetter("这个上传框不收 PDF")
    asked = " ".join(x for f in boxes for x in (f.get("label"), f.get("note")) if x)
    return cover_letter.prepare(ctx.llm, ctx.profile, row, resume_pdf, ctx.posting, asked)


WITH_RESUME = "Cover letter（和简历放在同一个上传框）"
IN_RESUME = "Cover letter（和简历合成一个 PDF）"
# National Laboratory of the Rockies asks on a later page; "No" stops the application there
_SENT_BOTH = re.compile(r"(?i)^\W*(I have|have you) (uploaded|attached|included|submitted) (both )?(my |your |a )?(cover letter and (my |your |a )?(resume|cv)|(resume|cv)\S* and (my |your |a )?cover letter)")


def _wished_letter(letter: Future) -> Path | None:
    """The letter the posting wants and the form doesn't insist on: whatever goes wrong with it, the application goes on."""
    try:
        return letter.result()
    except (RateLimitError, Throttled):
        raise
    except Exception as e:  # noqa: BLE001
        log.info("   招聘启事要求交求职信，没写成：%s", str(e)[:300])
        return None


def _letter_beside_resume(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list) -> None:
    """The posting wants a letter from everybody and the form has one box for all files. When there can't be a letter the application goes on
    without it, as before: the last check reads the posting too and decides."""
    timing.mark("大模型想答案")
    if (path := _wished_letter(ctx.letter)) is None:
        ctx.letter_sent = None  # not tried again for this job
        return
    timing.mark("上传简历")
    if (box := adapter.more_files(page)) is None:
        return
    if err := forms.add_workday_file(page, box, path):
        log.info("   求职信没传上：%s", err)
        forms.remove_workday_file(page, path.name)  # what the site refused stays in its list, and Next stops at it
        ctx.letter_sent = None
        return
    log.info("   求职信和简历放在同一个上传框里")
    ctx.letter_sent = True
    if not any(q["label"] == WITH_RESUME for q in qa):
        qa.append({"label": WITH_RESUME, "kind": "file", "value": "cover_letter", "basis": "求职信", "error": None, "nth": 0})


def _add_statement(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list) -> None:
    """The short statement goes up before Next. Without it the last check stops the application, so what is in the way of it is said here, as it is:
    it can't be written, the person has to write it, the site didn't take it."""
    timing.mark("大模型想答案")
    try:
        path = ctx.paper.result()
    except cover_letter.NoLetter as e:
        raise (Blocked if "要你自己写" in str(e) else Skip)(f"招聘启事要每个申请人另附一篇短文：{e}") from None
    timing.mark("上传简历")
    if ctx.paper_sent != path.name or not adapter.has_paper(page, path):
        ctx.paper_sent = ""
        adapter.add_paper(page, path)
        ctx.paper_sent = path.name
    if not any(q["kind"] == "file" and q["value"] == "statement" for q in qa):
        qa.append({"label": adapter.PAPERS, "kind": "file", "value": "statement", "basis": "启事要求另附的短文", "error": None, "nth": 0})


def _box_for_both(page: Page, adapter: Adapter, snap: forms.Snapshot, todo: list[dict], row, ctx: ApplyContext, asked: bool, sent: bool = False) -> dict | None:
    """The upload box that has to take the resume and the letter as one PDF: its own words say so, or the posting wants a letter from everybody
    and the form has no other place for one (Artis on Breezy, Beyond Holding on BambooHR went out without it, December 2026).
    For the posting's sake only where the form ends on this page. A later page may have a box for the letter, and a site that fills its next
    pages from the resume would read the letter for more of it; there it goes on as before, and the last check decides."""
    if not cover_letter.wanted(ctx.profile) or adapter.more_files(page) is not None:
        return None
    here = [f for f in snap.fields if adapter.relevant(f)]
    resume = lambda f: f["kind"] == "file" and (it := answers._deterministic(f, ctx.profile, row)) is not None and it.value == "resume"  # noqa: E731
    for f in todo:
        if f["kind"] != "file":
            continue
        if getattr(ctx, "letter_inside", False) and (resume(f) or cover_letter.both_in_one(f)):
            return f  # the page is gone through once more: never the resume alone in its place
        if not forms.is_empty(f) and (sent or f.get("value") != ctx.resume_pdf.name):  # else kept from an earlier visit, with this letter or an older one or none
            continue
        others = [g for g in here if g["id"] != f["id"]]
        if cover_letter.both_in_one(f) and (f.get("required") or not any(resume(g) for g in others)):
            return f
        if asked and resume(f) and adapter.submit_button(snap) and not adapter.next_button(snap) and not any(cover_letter.place(g) for g in others):
            return f
    return None


def _both_in_one(box: dict, letter: Future, row, ctx: ApplyContext) -> bool:
    """The PDF for that box is there. If it can't be made: a form that insists on it is left, for the reason; the posting's wish alone stops nothing."""
    insists = cover_letter.both_in_one(box)
    try:
        path = letter.result() if insists else _wished_letter(letter)
        if path is None:
            return False
        cover_letter.join(row["id"], resolve_file(ctx.profile, row, "resume", ""), path)
        return True
    except cover_letter.NoLetter as e:
        if insists:
            raise Skip(f"申请表必填 cover letter：要和简历放在一个文件里「{box['label'][:60]}」：{e}") from None
        log.info("   求职信没能放进简历的 PDF：%s", e)
        return False


def _note_letter_inside(ctx: ApplyContext, qa: list) -> None:
    """The last check has to see the letter too: the box shows the resume's name only."""
    if getattr(ctx, "letter_inside", False) and not any(q["label"] == IN_RESUME for q in qa):
        qa.append({"label": IN_RESUME, "kind": "file", "value": "cover_letter", "basis": "求职信", "error": None, "nth": 0})


def _only_figure(label: str, said: str) -> str:
    """"$25 per hour" for a box that takes digits only: 25. "" when it says more than that one figure, or another period than the question."""
    figures = re.findall(r"\d[\d,]*(?:\.\d+)?", said)
    if len(figures) != 1 or re.search(r"(?i)\b(less|under|below|fewer|more|over|above|about|around|approx\w*|almost|nearly|at least|up to|not?)\b|\d\s*k\b", said):
        return ""
    units = {"hour": r"hours?|hourly|hrs?", "day": r"days?|daily", "week": r"weeks?|weekly", "month": r"months?|monthly", "year": r"years?|yearly|yrs?|annual(ly)?|per annum"}
    of = lambda text: {u for u, words in units.items() if re.search(rf"(?i)\b(?:{words})\b", text)}  # noqa: E731
    if of(said) and of(said) != of(label) and (of(label) or not re.search(r"(?i)\b(pay|salary|wage|compensation|rate)\b", label)):
        return ""  # "10 months" is no answer to "how many years", nor to a question that names no unit
    return figures[0].replace(",", "")


def _put(page: Page, f: dict, it, ctx: ApplyContext, row) -> str | None:
    """Fill one field. A list the page covered for a moment gets one more click,
    and a pay box that won't take "Negotiable" gets the figure."""
    fill = lambda value: forms.fill_field(page, f, value, lambda v: resolve_file(ctx.profile, row, v, f.get("accept", "")))  # noqa: E731
    # An employer's box drops what isn't a digit: "Less than 1 year (about 3 months ...)" became 13 years
    err = None
    if f["kind"] == "number" and re.search(r"[A-Za-z]", str(it.value)):
        if figure := _only_figure(f.get("label") or "", str(it.value)):
            it.value = f["picked"] = figure
        else:
            err = "这一格只收数字"
    err = err or fill(it.value)
    if err and err.startswith("TimeoutError") and f["kind"] == "combobox":
        forms.close_list(page)
        page.wait_for_timeout(600)
        err = fill(it.value)
    if err and f["kind"] in ("text", "number") and (pay := answers.pay_number(f.get("label") or "", it.value, ctx.profile)) and (err := fill(pay)) is None:
        it.value = f["picked"] = pay
    if err and f["kind"] == "combobox" and forms.norm(f.get("label") or "") == "language" and re.search(r"看到的选项：(Select One、)?English、(Spanish|Español)）$", err) \
            and (err := fill("English")) is None:
        it.value = f["picked"] = "English"  # which language the disability form is shown in: English or Spanish
    return err


def _fill_step(page: Page, adapter: Adapter, snap: forms.Snapshot, row, ctx: ApplyContext, resume_pdf: Path, qa: list) -> bool:
    done, handled, typed, stood = set(), set(), {}, {}
    # no star was seen, and the page wouldn't go on without it. Remembered: once it is filled in, the page says so no longer
    if (insists := {forms.norm(x) for x in _called_empty(snap)} | getattr(ctx, "insists", set())):
        ctx.insists = insists
        for f in snap.fields:
            f["required"] = f.get("required") or forms.norm(f.get("label")) in insists
    refused = set()  # uploads the site didn't take: its "resume.pdf could not be processed" shows the file's name as well
    locked: dict[str, answers.Item] = {}  # boxes another answer switched off: asked again if they are ever open
    errors: dict[tuple, str] = {}  # question → what went wrong; answered right in a later pass, it is no error any more
    offered: dict[tuple, dict] = {}  # question that went wrong → what its list has
    asks = lambda f: (f["kind"], f["label"], f.get("nth", 0))  # noqa: E731

    def right_after_all(f: dict) -> None:
        if errors.pop(asks(f), None):
            for q in qa:
                if (q.get("kind"), q.get("label"), q.get("nth", 0)) == asks(f):
                    q["error"] = None
    sig, noted, letter = forms.page_signature(page), len(qa), None
    asked = cover_letter.wanted(ctx.profile) and bool(cover_letter.asked_for(ctx.posting))
    beside = asked and ctx.letter_sent is False and adapter.more_files(page) is not None
    if beside and ctx.letter is None:
        ctx.letter = _beside(lambda: _letter_for([], row, ctx, resume_pdf))
    paper = statement.asked_for(ctx.posting) if cover_letter.wanted(ctx.profile) and adapter.paper_box(page) is not None else None
    if paper and ctx.paper is None:
        says = snap.text
        ctx.paper = _beside(lambda: statement.prepare(ctx.llm, ctx.profile, row, resume_pdf, ctx.posting, paper, says))
    # Later passes pick up conditional questions revealed by earlier answers. After the third only questions nobody has answered yet: Melotech's
    # form asks for one school and one company after the other
    for pass_no in range(8):
        if pass_no and adapter.prepare(page, ctx):  # an upload can make Workday re-parse the resume and add entries
            snap = forms.snapshot(page, adapter.root)
        todo = [f for f in snap.fields if adapter.relevant(f) and not adapter.filled(f) and f["id"] not in done]
        if pass_no:  # redrawn copies of fields already answered in this step aren't new questions
            # one that failed and now shows something is looked at again: the site may have filled it with its own guess
            todo = [f for f in todo if asks(f) in errors or not (asks(f) in handled and (f["kind"] == "file" or not forms.is_empty(f)))]
        if pass_no >= 3:
            todo = [f for f in todo if asks(f) not in handled]
        if not todo:
            break
        timing.mark("读表单")
        forms.load_dropdown_options(page, todo)
        ctx.field_options.update({(f["label"], f.get("nth", 0)): f["options"] for f in todo if f.get("options")})
        timing.mark("大模型想答案")
        on_page = [f for f in snap.fields if adapter.relevant(f)]
        # a box of its own that the form doesn't insist on, but the posting does
        boxes = [f for f in todo if cover_letter.box(f) or asked and cover_letter.box({**f, "required": True})] if cover_letter.wanted(ctx.profile) else []
        if boxes and letter is None:
            letter = _beside(lambda: _letter_for(boxes, row, ctx, resume_pdf))
        one = None if boxes else _box_for_both(page, adapter, snap, todo, row, ctx, asked, any(q["kind"] == "file" and q["value"] == "resume" and not q["error"] for q in qa))
        if one and letter is None:
            letter = _beside(lambda: _letter_for([one], row, ctx, resume_pdf))
        both, says = {}, [f for f in todo if f["kind"] in forms.CHOICE_KINDS and _SENT_BOTH.search(f.get("label") or "")]
        if says and (boxes or one):  # the letter goes up in this round, the question comes in the next
            todo = [f for f in todo if f not in says]
        elif says and any(q["value"] == "cover_letter" and not q["error"] for q in qa):
            both = {f["id"]: o for f in says if (o := next((o for o in f.get("options") or [] if re.match(r"(?i)yes\b", str(o))), None))}
        elif says:  # the planner can't know, and said Yes
            if must := next((f for f in says if f.get("required")), None):
                raise Skip(f"表上要你确认求职信和简历都传了，求职信没传上：「{must['label'][:80]}」")
            todo = [f for f in todo if f not in says]
            if pass_no and not todo:
                break
        think = lambda: answers.plan([f for f in todo if f["id"] not in both], ctx.llm, ctx.profile, row, resume_pdf, ctx.answer_cache, getattr(ctx, "checked", None),  # noqa: E731
                                     lambda fs: _read_filled_dropdowns(page, fs, ctx), on_page)
        # a list that already shows a pick may have to be opened to answer it, which only this thread can
        picked = any(f["kind"] in forms.CHOICE_KINDS and not forms.is_empty(f) for f in todo)
        if (box := None if pass_no or picked or one else _resume_box(page, todo, row, ctx)) is None:
            plan = think()
        else:
            ahead = _beside(think)
            if err := _upload_first(page, adapter, box, row, ctx, qa):
                log.info("   简历第一次没传上，再传一次：%s", err)
                refused.add(asks(box.field))
            timing.mark("大模型想答案")
            plan = ahead.result()
            if asks(box.field) not in refused:
                plan.items = [it for it in plan.items if it.field["id"] != box.field["id"]]
        timing.mark("填")
        plan.items += [answers.Item(f, both[f["id"]], "求职信和简历都传了") for f in todo if f["id"] in both]
        if plan.cover_letter_required and (not (boxes or one) or (left := cover_letter.left_empty(todo, boxes or [one]))):
            raise Skip("申请表必填 cover letter" + (f"：还有一个别的框要交「{left}」" if boxes or one else ""))
        if plan.open_ended:
            raise Skip("需要开放式回答（题目要求不用 AI 写，需要你自己写）：" + "；".join(plan.open_ended[:3]))
        if plan.conflicts:
            note_choices([c.split(" → ")[0] for c in plan.conflicts], todo)
            raise Blocked("工作授权类问题的答案和资料不一致，已停下：" + "；".join(plan.conflicts[:3]))
        for it in plan.items:
            if it.field["kind"] == "file" and str(it.value).startswith("transcript"):
                # the planner says "transcript" for any of them: the box's own words decide which one
                it.value = answers.transcript_kind(it.field.get("label") or "")
                if it.field.get("required") and not ((t := resolve_file(ctx.profile, row, it.value, "")) and t.is_file()):
                    level = _TRANSCRIPT.get(it.value, "")
                    where = f"transcripts 里的 {it.value.partition('_')[2]}" if level else "transcript"
                    raise Blocked(f"申请表必填{level}成绩单，还没有这份文件：把 PDF 放进 materials/，写进 profile.yaml 的 {where}")
        if plan.unknown and _only_extra_entries(plan.unknown, ctx) and adapter.prepare(page, ctx):
            # a re-parse after the upload added an entry the resume doesn't have (J&J: a blank Work Experience 5):
            # prepare() deleted it; read the page again instead of giving up
            log.info("   多出来的经历条目已删除，重新读取这一页")
            page.wait_for_timeout(1500)
            snap = forms.snapshot(page, adapter.root)
            continue
        if plan.unknown:
            above = _source_above(plan.unknown, on_page, ctx)
            note_choices(plan.unknown + [f["label"] for f in above], todo + above)
            _keep_words(page, ctx, adapter, plan.unknown)
            raise Blocked("有必填题答不了：" + "；".join(plan.unknown[:12]) + "（可在 config/answers.yaml 补充答案后重新排队）")
        if boxes:  # asked for last: a form that stops at another question says so
            timing.mark("大模型想答案")
            if any(f.get("required") for f in boxes):
                try:
                    letter.result()
                except cover_letter.NoLetter as e:
                    raise Skip(f"申请表必填 cover letter：{e}") from None
            elif _wished_letter(letter) is None:
                boxes = []
            plan.items += [answers.Item(f, "cover_letter", "求职信") for f in boxes]
            timing.mark("填")
        if one:
            timing.mark("大模型想答案")
            if _both_in_one(one, letter, row, ctx):
                plan.items = [it for it in plan.items if it.field["id"] != one["id"]] + [answers.Item(one, RESUME_AND_LETTER, "简历，后面接着求职信")]
            timing.mark("填")
        for it in plan.items:  # the pre-submit check found this field wrong earlier: enter its correction instead
            if (fix := audit.correction(ctx, it.field)) is not None:
                it.value, it.basis = fix, "audit-fix"
        qa += [{"label": it.field["label"], "kind": it.field["kind"], "value": _show(it.value), "basis": f"{it.basis}（页面上已填好）",
                "error": None, "nth": it.field.get("nth", 0)} for it in plan.kept if audit.correction(ctx, it.field) is None]
        for it in plan.kept:
            if audit.correction(ctx, it.field) is None:
                right_after_all(it.field)
        stood |= {it.field["id"]: (it, next(n for n in range(len(qa) - 1, -1, -1) if (qa[n]["kind"], qa[n]["label"], qa[n].get("nth", 0)) == asks(it.field)))
                  for it in plan.kept if it.field["kind"] != "file" and it.field.get("tags") is None and audit.correction(ctx, it.field) is None}
        retry, shut = [], []
        # "Did you graduate? No" hides the degree box and keeps what is in it, the site's own guess
        for it in sorted(plan.items, key=lambda it: (it.field["kind"] != "file", bool(_GRADUATED.search(it.field.get("label") or "")))):
            if forms.page_signature(page) != sig:
                if not forms.still_on_page(page, it.field):
                    log.info("   页面在填写途中换了一步，重新读")
                    return True
                sig = forms.page_signature(page)  # the same form, redrawn: keep filling
            if not forms.all_there(page, it.field):  # else each box that is gone is waited for, 5 to 20 s
                g = None
                for look in range(7):  # it may be gone for a moment only, while the site draws it again
                    if look:
                        page.wait_for_timeout(500)
                    if not any(forms.still_on_page(page, x.field) for x in plan.items):
                        # all of it was drawn again, with what the site put in: what was entered is gone too
                        log.info("   网页把这一页整个重画了，重新读")
                        del qa[noted:]
                        return True
                    g = next((g for g in forms.snapshot(page, adapter.root).fields if asks(g) == asks(it.field)), None)
                    if g is not None:
                        break
                if g is None:
                    log.info("   「%s」从网页上消失了，不用填", (it.field.get("label") or "")[:60])
                    qa.append({"label": it.field["label"], "kind": it.field["kind"], "value": "（网页上已经没有这一格，没填）", "basis": it.basis,
                               "error": None, "nth": it.field.get("nth", 0)})
                    continue
                was, now = it.field.get("options") or [], g.get("options") or []
                if g.get("option_ids") and sorted(map(forms.norm, was)) != sorted(map(forms.norm, now)):
                    log.info("   「%s」重画后选项不一样了，重新读这一页", (it.field.get("label") or "")[:60])
                    return True
                # the choices go with their boxes: in another order, "No" was noted and "Yes" ticked
                it.field = {**it.field, "id": g["id"], **{k: g[k] for k in ("part_ids", "option_ids", "value") if k in g}, "options": now or was}
            f = it.field
            if f["kind"] == "file" and asks(f) not in refused and _sent_now(page, ctx, row, str(it.value), resolve_file(ctx.profile, row, str(it.value), f.get("accept", "")), qa):
                sent = "resume" if it.value == RESUME_AND_LETTER else it.value
                if sent and not any(q["kind"] == "file" and q["value"] == sent and not q["error"] for q in qa):
                    qa.append({"label": f["label"], "kind": "file", "value": sent, "basis": it.basis, "error": None, "nth": f.get("nth", 0)})  # left by an earlier draft: the reviewer must see it was sent
                continue  # already uploaded; uploading again would attach a second copy
            if f["kind"] in ("date_parts", "text", "combobox") and forms.is_locked(page, f) and not forms.holds(page, f):
                shut.append(it)  # else 8 to 20 s of trying, and "not filled" at the end; the others first
                continue
            adapter.clear_way(page, ctx)
            timing.mark("上传简历" if f["kind"] == "file" else "填")
            err = _put(page, f, it, ctx, row)
            if it.value == RESUME_AND_LETTER:
                f["picked"], ctx.letter_inside = "resume", not err  # to everybody else it is the resume, with a letter noted beside it
            qa.append({"label": f["label"], "kind": f["kind"], "value": f.pop("picked", None) or _show(it.value), "basis": it.basis, "error": err,
                       "nth": f.get("nth", 0)})
            if 2 < len(f.get("options") or []) <= 25 and _ABOUT_STATUS.search(f["label"]):  # not the first 25 of 200 countries without the one picked: the check of a review page reads them
                qa[-1]["options"] = [str(o)[:160] for o in f["options"]]  # "Require work visa sponsorship" is right or wrong by what else was offered
            _note_letter_inside(ctx, qa)
            if f["kind"] == "combobox":
                forms.close_list(page)  # never leave a dropdown open over the next fields
            if err and f.get("required"):
                retry.append((it, len(qa) - 1))
            elif not err:
                right_after_all(f)
            if not err and f["kind"] != "file" and f.get("tags") is None:
                typed[f["id"]] = (it, len(qa) - 1)
            if f["kind"] == "file" and not err:
                refused.discard(asks(f))
                adapter.resume_read(page, 3500)  # let resume parsing finish before typing answers
        timing.mark("填")
        # A list may only wait for its server, "State" after "Country"; Corning's Graduation Date stays shut after "Completed: No"
        locked = {i: it for i, it in locked.items() if i not in {f["id"] for f in todo}} | {it.field["id"]: it for it in shut}
        for _ in range(12 if shut else 4 if locked else 0):
            if not all(forms.is_locked(page, it.field) for it in locked.values()):
                break
            page.wait_for_timeout(500)
        if retry:  # Workday redraws sections after a pick, so look the field up again instead of reusing a stale id
            forms.close_list(page)
            page.wait_for_timeout(600)
            now = forms.snapshot(page, adapter.root).fields
            fresh, same = {(g["kind"], g["label"], g.get("nth", 0)): g for g in now}, {(g["id"], g["label"]): g for g in now}
        for it, qa_index in retry:  # dropdowns occasionally fail to open on the first try
            adapter.clear_way(page, ctx)
            forms.close_list(page)
            page.wait_for_timeout(600)
            f = same.get((it.field["id"], it.field["label"])) or fresh.get((it.field["kind"], it.field["label"], it.field.get("nth", 0)), it.field)
            f.update({k: it.field[k] for k in ("heard", "employer_site", "heard_last") if it.field.get(k)})
            if f is not it.field and f["kind"] != "file" and isinstance(f.get("value"), str) and isinstance(it.value, str) \
                    and f["value"] and forms.best_option(it.value, [f["value"]], fuzzy=False):
                qa[qa_index]["error"] = None  # the redrawn field already holds the wanted value (e.g. auto-selected)
                continue
            if f["kind"] == "combobox" and not f.get("options"):
                # planned without its options: read them now and let the resume decide
                forms.load_dropdown_options(page, [f])
                page_fields = [g for g in fresh.values() if g is not f] + [f]
                if (fix := answers._education_by_school(page_fields, row).get(f["id"])) is not None:
                    log.info("   「%s」按简历改选 %s（%r 不在选项里）", f["label"][:60], fix.value, it.value)
                    it = answers.Item(f, fix.value, fix.basis)
                    qa[qa_index].update(value=_show(it.value), basis=it.basis)
                elif f.get("options") and not forms.best_option(str(it.value), f["options"]):
                    # planned before its list was read: "No" for one that has "In Progress". Plan it again
                    again = answers.plan([f], ctx.llm, ctx.profile, row, resume_pdf, ctx.answer_cache, None, None, page_fields)
                    if len(again.items) == 1 and not (again.unknown or again.conflicts or again.open_ended):
                        log.info("   「%s」看到选项后改选 %s（原来想填 %r）", f["label"][:60], again.items[0].value, it.value)
                        it = again.items[0]
                        qa[qa_index].update(value=_show(it.value), basis=it.basis)
            err = _put(page, f, it, ctx, row)
            qa[qa_index]["error"] = err
            if it.value == RESUME_AND_LETTER:
                ctx.letter_inside = not err
            if f.get("picked"):
                qa[qa_index]["value"] = f.pop("picked")
            _note_letter_inside(ctx, qa)
            if err:
                errors[asks(it.field)] = f"{f['label'][:60]}：{err}"
                offered[asks(it.field)] = {"label": f["label"], "options": f.get("offered") or f.get("options")}
            else:
                right_after_all(it.field)
        done |= {f["id"] for f in todo} - locked.keys()
        handled |= {(f["kind"], f["label"], f.get("nth", 0)) for f in todo}
        page.wait_for_timeout(800)
        snap = forms.snapshot(page, adapter.root)
    for it in locked.values():
        f, open_now = it.field, any(asks(g) == asks(it.field) and forms.is_empty(g) for g in snap.fields)
        if not open_now:
            log.info("   「%s」被网页关掉了，不用填", (f.get("label") or "")[:60])
        qa.append({"label": f["label"], "kind": f["kind"], "value": _show(it.value) if open_now else "", "basis": it.basis if open_now else "网页变灰，不用填",
                   "error": "网页把它变灰了一会儿，没填上" if open_now else None, "nth": f.get("nth", 0)})
    for old in [k for k in errors if k not in {asks(g) for g in snap.fields}]:
        # read before the site's script had turned the plain list into its own box, then answered there
        same = [g for g in snap.fields if (g["label"], g.get("nth", 0)) == old[1:]]
        said = [q for q in qa[noted:] if len(same) == 1 and not q["error"] and asks(q) == asks(same[0])]
        if said and forms.norm(re.sub(r"\s*×\s*(Clear)?\s*$", "", str(same[0].get("value") or ""))) == forms.norm(str(said[-1]["value"])) != "":
            del errors[old]
            for q in qa[noted:]:
                if asks(q) == old:
                    q.update(value=said[-1]["value"], basis=said[-1]["basis"], error=None)
    if errors and (n := adapter.leave_out_school(page, errors, ctx)):
        qa[:] = [q for q in qa if not re.match(rf"(?i)education {n} — ", q["label"] or "")]  # an earlier try's as well: Fluor's lists time out at first
        gone = {"label": f"Education {n}", "kind": "note", "value": "（这个网站的学校列表里没有这所学校，也没有“其他”，这一段填不了，删掉了；简历附件里有）", "nth": 0}
        qa.append({**gone, "basis": "resume", "error": None})
        ctx.seen.append({**gone, "required": False, "note": "", "options": []})  # the last check is told as well
        return True
    if errors:
        sources = [offered[key] for key in errors if forms._HEARD_LABEL.search(key[1])]
        note_choices([f["label"] for f in sources], sources)
        raise Failed("必填项填写失败：" + "；".join([*errors.values()][:4]))
    if not getattr(ctx, "letter_sent", False) and adapter.more_files(page) is not None:
        # a letter in the draft has the same name for every job, and may be the one the last check refused: never sent unseen
        forms.remove_workday_file(page, "_Cover_Letter.pdf")
        if beside:
            _letter_beside_resume(page, adapter, ctx, qa)
    if paper:
        _add_statement(page, adapter, ctx, qa)
    _note_letter_inside(ctx, qa)
    _refill_emptied(page, adapter, ctx, typed, qa, stood)
    _note_switched_off(page, typed, qa)
    _match_education_to_schools(page, adapter, row, ctx, qa)
    if paper and adapter.paper_box(page) is not None and not adapter.has_paper(page, ctx.paper.result()):
        raise Failed("启事要的短文传上去以后，页面上又不见了")  # the last check would be told that it is there
    return False


def _other_choice(f: dict, it, shown) -> bool:
    """The page shows another option of this very list than the one recorded."""
    listed = {forms.norm(o) for o in it.field.get("options") or []}
    now, meant = forms.norm(str(f.get("value") or "")), forms.norm(str(shown))
    if now == "yes" and re.fullmatch(r"yes i (agree|accept|consent|acknowledge|do)", meant):
        return False  # An employer's statement has both in its list
    return f["kind"] in ("combobox", "select", "radio", "buttons") and isinstance(f.get("value"), str) and now != meant and {now, meant} <= listed


def _also_the_major(f: dict, shown, profile: dict) -> bool:
    """A degree in two subjects, and the page shows the other one: "Mathematics and Applied Mathematics"."""
    now, meant = forms.norm(str(f.get("value") or "")), forms.norm(str(shown))
    subjects = [{forms.norm(x) for x in re.split(r"\s+(?:and|&)\s+|\s*[,/]\s*", str(e.get("degree") or "").split(" in ", 1)[-1])} for e in profile.get("education") or []]
    return bool(now and meant and forms._MAJOR_LABEL.search(f.get("label") or "")) and any({now, meant} <= s for s in subjects)


_GRADUATED = re.compile(r"(?i)did you graduate|^graduated\b")


def _other_text(f: dict, shown) -> bool:
    """A text box that the site drew again holds words of its own, not ours in another spelling ("(314) 740-0000")."""
    if f["kind"] not in ("text", "email", "tel", "url", "textarea") or not isinstance(f.get("value"), str):
        return False
    now, meant = (re.sub(r"\W+", "", str(v)).casefold() for v in (f["value"], shown))
    return bool(meant) and meant not in now and now not in meant


def _other_date(f: dict, shown) -> bool:
    """A job or a school shows another month than was entered there. Manhattan Construction's first job began when the third did: the box
    had been filled right, and written over after that. Only in such rows: elsewhere a site may well move a date itself."""
    if not re.match(r"(?i)(work experience|education) \d+ — ", f.get("label") or "") or not all(isinstance(v, str) for v in (f.get("value"), shown)) \
            or not forms._another_date(now := f["value"].strip(), shown.strip()):
        return False
    meant = forms.iso_date(shown.strip(), "month")
    if meant and (m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", now)) and f"{m[3]}-{int(m[2]):02d}" == meant:
        return False  # the day first, as in Europe: 01/05/2026 is the first of May
    # the first of May kept as midnight and shown in another time zone: April 30
    day = forms.iso_date(now, "date") if re.search(r"\d\D\d{1,2}\D\d", now) else None
    return not (day and meant and f"{date.fromisoformat(day) + timedelta(days=1)}" == f"{meant}-01")


def _refill_emptied(page: Page, adapter: Adapter, ctx: ApplyContext, typed: dict, qa: list, stood: dict | None = None) -> None:
    """What was entered is still on the page, and no other choice stands in its place. A suggested address picked in line 1 resets the boxes filled before it, some
    of them a moment later. What stays empty is recorded so.
    stood: what the page held already, and rightly: put back only when it is gone. ClearCompany keeps the address of the first application there but not
    the country, and choosing that emptied the state."""
    asks = lambda f: (f.get("kind"), f.get("label"), f.get("nth", 0))  # noqa: E731
    for attempt in range(3):
        lost, now = [], forms.snapshot(page, adapter.root).fields
        here = {f["id"] for f in now}
        # drawn anew, the box of a question has another id. While its own is there, the one of that name and place is another's: a job's "End date"
        # that shows above the school's once "Is current position?" is No got the school's
        asked = {asks(it.field): (it, n) for i, (it, n) in typed.items() if i not in here}
        for f in now:
            it, n = typed.get(f["id"]) or asked.get(asks(f)) or (stood or {}).get(f["id"]) or (None, 0)
            if it is None or it.value in ("", None, [], False) or f["label"] != it.field["label"] or getattr(it, "basis", "") == "clear" and forms.is_empty(f):  # "Select One" is empty
                continue
            shown = qa[n].get("value", it.value)
            if it is (stood or {}).get(f["id"], (None,))[0] and not forms.is_empty(f):
                continue
            if forms.is_empty(f) or _other_choice(f, it, shown) or _other_date(f, shown) or f["id"] not in typed and _other_text(f, shown):
                if _also_the_major(f, shown, ctx.profile):
                    qa[n]["value"] = it.value = f["value"]  # what the application says
                    continue
                lost.append((f, it, n))
        if not lost:
            return
        if attempt == 2:
            break
        log.info("   网站把填好的格清空或改掉了，重填：%s", "；".join(f["label"][:30] for f, _, _ in lost[:5]))
        for f, it, _ in lost:
            adapter.clear_way(page, ctx)
            f["options"] = f.get("options") or it.field.get("options") or []
            f.update({k: it.field[k] for k in ("heard", "employer_site", "heard_last") if it.field.get(k)})
            forms.fill_field(page, f, it.value, lambda v: None)
        page.wait_for_timeout(1500)
    for f, it, n in lost:
        if not forms.is_empty(f):
            raise Failed(f"「{f['label'][:60]}」想填 {qa[n].get('value', it.value)}，网页上却是 {f['value']}，改了两次没改过来")
        qa[n]["error"] = "填了两次，网页上还是空的"
        log.info("   「%s」填了两次，网页上还是空的", f["label"][:60])


_SWITCHED_OFF_JS = """ids => ids.filter(id => { const e = document.querySelector(`[data-ja-id="${id}"]`);
  return e && (e.disabled || e.closest('fieldset[disabled]')) && !(e.value || '').trim(); })"""


def _note_switched_off(page: Page, typed: dict, qa: list) -> None:
    """A box a later answer greyed out and emptied: the record says so. An employer: ticking "Still Student?"
    switched the end date off, and the record still said December 2027."""
    try:
        off = page.evaluate(_SWITCHED_OFF_JS, list(typed))
    except PlaywrightError:
        return
    for jid in off:
        it, n = typed[jid]
        log.info("   「%s」被网页关掉了，不用填", it.field["label"][:60])
        qa[n].update(value="", basis="网页变灰，不用填", error=None)


def _read_filled_dropdowns(page: Page, fields: list[dict], ctx: ApplyContext) -> None:
    """The lists of dropdowns that already show a pick, so the planner can choose from them like from an empty one's."""
    for f in fields:
        f["options"] = ctx.field_options.get((f["label"], f.get("nth", 0))) or []
        f["option_count"] = len(f["options"])
    timing.mark("读表单")
    forms.load_dropdown_options(page, fields, filled=True)
    timing.mark("大模型想答案")
    ctx.field_options.update({(f["label"], f.get("nth", 0)): f["options"] for f in fields if f.get("options")})


CHOICES = config.DATA_DIR / "unknown_choices.json"


def note_choices(unknown: list[str], fields: list[dict]) -> None:
    """Keep what the lists of unanswered questions offered: the applicant is asked later, away from the page, and can't choose
    without seeing them."""
    # answers.plan adds short lists to the question itself, and to a question about the source why none will do
    unknown = [re.split("（(?:选项：|没有你指定的来源)", q)[0] for q in unknown]
    found = {" ".join(q.split()).casefold(): f["options"][:40] for q in unknown for f in fields
             if f.get("options") and " ".join((f.get("label") or "").split())[:80] == " ".join(q.split())[:80]}
    if found:
        with contextlib.suppress(OSError, ValueError):
            old = json.loads(CHOICES.read_text(encoding="utf-8")) if CHOICES.exists() else {}
            new = CHOICES.with_suffix(f".{os.getpid()}-{threading.get_ident()}.new")
            new.write_text(json.dumps({**old, **found}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(new, CHOICES)


def _source_above(unknown: list[str], fields: list[dict], ctx: ApplyContext) -> list[dict]:
    """The question about the source, answered already, whose follow-up can't be: under Qorvo's "Social Media" the "Details" are Facebook, Twitter and a
    recruiter's InMail. Which other source leads to an allowed one is seen only in the list above."""
    return [{"label": f["label"], "options": ctx.field_options.get((f["label"], f.get("nth", 0))) or f.get("options")} for f, after in zip(fields, fields[1:])
            if forms._HEARD_LABEL.search(f.get("label") or "") and after.get("label") and any(re.split("（", q)[0] == after["label"] for q in unknown)]


def _only_extra_entries(labels: list[str], ctx: ApplyContext) -> bool:
    """Every unanswerable field belongs to an entry past the resume's count ("Work Experience 5" for 4 jobs)."""
    from .adapters import resume_targets
    targets = resume_targets(ctx)
    for label in labels:
        m = re.match(r"(?i)^(work experience|education) (\d+) —", label)
        if not m or int(m.group(2)) <= targets["work" if m.group(1).lower().startswith("work") else "edu"]:
            return False
    return bool(labels)


def _match_education_to_schools(page: Page, adapter: Adapter, row, ctx: ApplyContext, qa: list) -> None:
    """Now that every entry shows its school / company, give each the degree, major, job title and description of
    that resume entry (no LLM). The planner may have gone by position: an employer gave the bachelor's school the Master's."""
    snap = forms.snapshot(page, adapter.root)
    fields = [{**f, "options": f.get("options") or ctx.field_options.get((f.get("label"), f.get("nth", 0))) or []}
              for f in snap.fields if adapter.relevant(f)]
    fixes = {**answers._education_by_school(fields, row), **answers._experience_by_company(fields, row)}
    for f_id, it in fixes.items():
        err = forms.fill_field(page, it.field, it.value, lambda v: None)
        if err and forms.norm(it.field.get("label")) == "field of study" and not config.major_alternatives(str(it.value)):
            # the list may lack the major: the nearest broader field
            for broader in ("Computer Science", "Computer Engineering", "Engineering"):
                forms.close_list(page)
                if not (err := forms.fill_field(page, it.field, broader, lambda v: None)):
                    it = answers.Item(it.field, broader, it.basis)
                    break
        if it.field["kind"] == "combobox":
            forms.close_list(page)
        log.info("   按简历更正「%s」：%s → %s%s", it.field.get("label"), (audit.shown(it.field) or "空")[:40], str(it.value)[:40],
                 f"（失败：{err}）" if err else "")
        qa.append({"label": it.field["label"], "kind": it.field["kind"], "value": _show(it.value), "basis": "resume",
                   "error": err, "nth": it.field.get("nth", 0)})


def _put_back(page: Page, adapter: Adapter, ctx: ApplyContext, snap: forms.Snapshot, qa: list, stood: dict) -> bool:
    """The last check corrected one answer, and the site emptied those that hang on it: Fluor's state went with the country.
    They get what was meant for them; the check then reads the whole form again. `stood`: what the form held before the correction. A box
    that was not filled then, or that has only just come up, is no such box, though a question on an earlier page may be worded like it."""
    # the last word on each: one that failed or was changed since doesn't bring back the answer before it; what the check itself put right comes first
    last = {(q["kind"], q["label"], q.get("nth", 0)): q for q in qa}
    again = []
    for f in snap.fields:
        key = f["kind"], f.get("label") or "", f.get("nth", 0)
        if key in stood and f["kind"] in ("text", "textarea", "select", "combobox") and adapter.relevant(f) and forms.missing_required([f]):
            q, fix = last.get(key) or {}, audit.correction(ctx, f)
            if (v := fix if fix is not None else q.get("value") if not q.get("error") else None):
                again.append((f, v))
    for f, value in again:
        err = forms.fill_field(page, f, value, lambda v: None)
        if f["kind"] == "combobox":
            forms.close_list(page)
        log.info("   改了别的格以后「%s」空了，重填%s", f["label"][:40], f"（失败：{err}）" if err else "")
    return bool(again)


def _final_audit(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list, shot) -> dict:
    """Read back what the page displays and compare it with the facts (rules, then an LLM judge).
    Returns the form as it was read when everything matches (_still_filled compares it later). Problems that can't be
    corrected within audit.MAX_ROUNDS raise Failed: nothing is submitted."""
    found: list[audit.Problem] = []
    held: dict = {}
    while True:
        snap = forms.snapshot(page, adapter.root)
        if held and _put_back(page, adapter, ctx, snap, qa, held):  # from the second round on: something was corrected
            snap = forms.snapshot(page, adapter.root)
        if (missing := forms.missing_required([f for f in snap.fields if adapter.relevant(f)])):
            raise Failed("这些必填项没填上：" + "；".join(missing[:5]))
        held = _held(page, adapter, ctx, snap)  # before the judge: it takes seconds, and the site may change the form meanwhile
        try:
            items, found = audit.run(page, adapter, snap, ctx, qa)
        except (PlaywrightError, RateLimitError, Throttled):  # rate limits: the job is tried again later
            raise
        except Exception as e:  # no verdict means no submission
            shot("before-submit")
            raise Failed(f"提交前总核对没完成（{type(e).__name__}: {str(e)[:120]}），没有提交") from e
        # a field re-entered as asked that still shows the same value: that is the closest the site offers
        found = [p for p in found if (forms.norm(p.field), p.shown) not in ctx.audit_settled or p.fix is None or p.source == "major"]
        if not found:
            log.info("   🔎 提交前总核对通过")
            return held
        log.info("   🔎 提交前总核对发现 %d 处问题：%s", len(found), audit.describe(found))
        if ctx.audit_rounds >= audit.MAX_ROUNDS or any(p.fix is None for p in found):
            break
        ctx.audit_rounds += 1
        audit.remember(ctx, found)
        earlier = [p for p in found if p.item is None]
        if earlier:  # a review page: the wrong values were entered on earlier pages
            if not _fix_on_earlier_pages(page, adapter, earlier, shot, ctx.audit_settled):
                break
        if (here := [p for p in found if p.item is not None]) and not audit.fix_here(page, items, here, ctx.audit_settled):
            break
        log.info("   已修改，重新核对")
    shot("before-submit")
    reuse.drop(ctx, [p.field for p in found])
    why, job = "提交前总核对没通过，没有提交：" + audit.describe(found), dict(ctx.row or {}).get("id")
    if audit.only_lost_entries(found) and job not in ctx.filled_again:  # the next try had them all, 8 times out of 8
        ctx.filled_again.add(job)
        raise Stalled(why)
    raise Failed(why)


_ABOUT_STATUS = re.compile(r"(?i)\bsponsor|\bvisas?\b|citizen|immigration|\b(work|employment) (authori[sz]ation|eligibility|permit|status)|\b(authori[sz]ed|eligible|right|able) to (\w+ )?work\b")
_A_CONSENT = re.compile(r"(?i)\b(agree(ment)?s?|consents?|acknowledge\w*|certify|terms|conditions|waive\w*|arbitrat\w+|signature|authori[sz]e)\b")


def _keep_words(page: Page, ctx: ApplyContext, adapter: Adapter, unknown: list[str]) -> None:
    """A box to agree to that only he can answer: its words stand around it, and he is asked with the whole text at hand.
    Of CRC Group's nothing was left but screenshots: the last check, which keeps such texts, was never reached."""
    job = dict(ctx.row or {}).get("id")
    if not job or not any(_A_CONSENT.search(q) for q in unknown):
        return
    try:
        folder = config.DATA_DIR / "debug"
        folder.mkdir(parents=True, exist_ok=True)
        kept, mine = folder / f"terms-{job}.txt", "停在这一页，等你回答："
        if kept.is_file() and not kept.read_text(encoding="utf-8").startswith(mine):
            kept = folder / f"terms-{job}-page.txt"  # the last check wrote the other one on an earlier visit, with every page that binds
        kept.write_text("\n\n".join([mine, *unknown, "——这一页的文字：", adapter.printed(page)]), encoding="utf-8")
    except (OSError, ValueError, PlaywrightError):  # not kept: it stops all the same
        pass


def _binding_text(page: Page, snap, ctx, adapter: Adapter) -> list[str]:
    where = (snap.url, tuple(f.get("label") for f in snap.fields))
    try:
        ctx.printed[where] = adapter.printed(page)
    except PlaywrightError:
        ctx.printed[where] = None
    return answers.binding_sentences(ctx.printed[where] or snap.text)


# a box shows such words when nothing is in it: "Upload transcript, e.g. Transcript.pdf", "Transcript_Template.pdf", "Upload failed: Transcript.pdf"
_NO_FILE_THERE = re.compile(r"(?i)(?<![a-z])(e\.?g|examples?|samples?|templates?|please|name (it|your|the)|named|upload(ing)?|attach|download|failed|error|invalid|rejected|too large|not|must|only|formats?|types?|\d+ ?mb)(?![a-z])")


def shown_file(value) -> str:
    """The name of a file that was on the page already, from an earlier visit: such a box is kept by its name, not by "transcript". Without it
    the reviewer read the box as empty and turned the form down."""
    return value.strip() if isinstance(value, str) and re.fullmatch(r"[^\n/\\]{1,150}\.(pdf|docx?|txt|rtf)", value.strip(), re.I) and not _NO_FILE_THERE.search(value) else ""


def _same_box(was: str, now: str, name: str) -> bool:
    """An upload box by its words before and after the file went up."""
    a, b = forms.norm(was), forms.norm(now)
    kind = lambda s: set(re.findall(r"resume|\bcv\b|letter|transcript", s))  # noqa: E731
    return name in now or a in b or b in a or bool(kind(a) & kind(b))


def _sheet(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list) -> dict:
    """The whole application as it stands right before Submit: every page's fields, the files, the page itself."""
    _note_letter_inside(ctx, qa)
    snap = forms.snapshot(page, adapter.root)
    items, text = audit.readback(page, adapter, snap)
    now = [{"label": f.get("label") or "", "kind": f["kind"], "value": audit.shown(f), "required": bool(f.get("required")),
            "note": f.get("note") or "", "options": f.get("options") or ctx.field_options.get((f.get("label"), f.get("nth", 0))) or []} for f in items]
    here = {(f.get("label"), f.get("nth", 0)) for f in items}
    earlier = []
    for f in ctx.seen:
        if (f["label"], f["nth"]) not in here:
            fix = audit.correction(ctx, f)  # corrected on its page after we had left it
            earlier.append({"label": f["label"], "kind": f["kind"], "value": f["value"] if fix is None else str(fix),
                            "note": f.get("note") or "", "options": f["options"]})
    files, moved, put = [], {}, set()
    boxes = [(f, (f.get("label"), f.get("nth", 0))) for f in snap.fields if f["kind"] == "file"]
    for q in qa:
        if q["kind"] == "file" and isinstance(q["value"], str) and q["label"] != IN_RESUME:
            path = resolve_file(ctx.profile, ctx.row, q["value"], "")
            names = {name := path.name if path else shown_file(q["value"]), forms.SENT_AS.get(name, name)}
            put |= {(q["label"], n) for n in names}
            if (at := (q["label"], q.get("nth") or 0)) not in [k for _, k in boxes]:
                moved[at] = names  # its box has other words by now, or was on an earlier page
        if q["kind"] == "file" and not q.get("error"):
            path = resolve_file(ctx.profile, ctx.row, q["value"], "")
            files.append({"label": q["label"], "what": q["value"], "file": path.name if path else shown_file(q["value"])})
            if q["value"] in ("cover_letter", "statement"):
                files[-1]["text"] = (cover_letter if q["value"] == "cover_letter" else statement).text(path) if path else ""
    # still attached from an earlier visit, in a box the page drew after it was read: the transcript was there to see, and the reviewer was told of the
    # resume alone. A box that is in `qa` is told of already, with its error if it has one. So is one whose words
    # changed with the upload ("Replace Cover Letter", the file's name in the label): the letter of this very visit was taken for an old one. Of
    # several boxes with the same words ("Additional document" three times over) each counts for itself
    told = {(q["label"], q.get("nth") or 0) for q in qa if q["kind"] == "file"}
    for f, at in boxes:
        if not f.get("label") or at in told or not (name := shown_file(f.get("value"))) or (f["label"], name) in put:  # one box may have two inputs
            continue
        if (mine := next((k for k, names in moved.items() if name in names and _same_box(k[0], f["label"], name)), None)):
            del moved[mine]
            continue
        files.append({"label": f["label"], "what": name, "file": name})
    # a review page shows the applicant's own words too: "I have never signed a non-compete … agreement"
    own = " ".join(" ".join(str(f["value"]).split()) for f in earlier + now if f["kind"] in ("text", "textarea"))
    binds = [b for b in dict.fromkeys([*ctx.binds, *_binding_text(page, snap, ctx, adapter)]) if b not in own]
    return {"url": page.url, "page_title": page.title(), "fields": earlier + now, "files": files, "text": text, "binds": binds, "printed": list(ctx.printed.values()),
            "posting": ctx.posting, "mode": ctx.mode}


def _review(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list, shot, ahead: tuple[dict, Future] | None = None) -> None:
    """The caller's own check of the finished form, after _final_audit. Any problem, or no verdict, means no submission.
    `ahead`: the form as it was when the audit began, and the reviewer already at work on it. It counts only if the form is
    still word for word the same."""
    try:
        sheet = _sheet(page, adapter, ctx, qa)
        if ahead and ahead[0] == sheet:
            problems = ahead[1].result()
        else:
            if ahead:
                ahead[1].exception()  # let it end first: both write to the same notes
            problems = ctx.reviewer(ctx.row, sheet)
    except (PlaywrightError, RateLimitError, Throttled):
        raise
    except Exception as e:
        shot("before-submit")
        raise Failed(f"总核对 agent 没有得出结论（{type(e).__name__}: {str(e)[:120]}），没有提交") from e
    qa.append({"label": REVIEW_LABEL, "kind": "audit", "basis": "audit", "error": None, "value": "；".join(problems) or "通过"})
    if problems:
        shot("before-submit")
        named = [getattr(p, "fields", None) for p in problems]  # None: it didn't say which question
        reuse.drop(ctx, None if None in named else [label for labels in named for label in labels])
        letters = {f["label"] for f in sheet.get("files") or [] if f["what"] == "cover_letter"}
        if letters and (about := [p for p, labels in zip(problems, named) if letters & set(labels or []) or re.search(r"(?i)求职信|cover letter", p)]):
            cover_letter.reject(ctx.row["id"], about)
        papers = {f["label"] for f in sheet.get("files") or [] if f["what"] == "statement"}
        if papers and (about := [p for p, labels in zip(problems, named) if papers & set(labels or []) or any(x in p for x in papers) or re.search(r"(?i)短文|附加文[件档]|\bstatement\b|\.docx|word ?文[档件]", p)]):
            statement.reject(ctx.row["id"], about)
        raise Blocked("总核对 agent 发现问题，没有提交：" + "；".join(problems[:5]))
    log.info("   🔎 总核对 agent 通过")
    reuse.save(page, adapter, ctx, qa)


def _fix_on_earlier_pages(page: Page, adapter: Adapter, problems: list, shot=lambda tag: None,
                          settled: dict | None = None) -> bool:
    """A review page shows wrong values entered on earlier pages. Go Back until every one of those fields has been seen,
    then forward page by page re-entering ONLY those fields, Next, … back to the review page. Nothing else on those pages
    is refilled (refilling a whole Workday page once dropped an education entry). True if every fix went in."""
    want = {(forms.norm(p.field), p.nth): p.fix for p in problems}

    def key(f: dict):
        label, nth = forms.norm(f.get("label") or ""), f.get("nth", 0)
        if (hit := next((k for k in ((label, nth), (label, None)) if k in want), None)):
            return hit
        # the same question read a little differently on another visit (a trailing note, "Required"): one label
        # starting with the other, long enough not to be a generic word like "Name"
        return next((k for k in want if k[1] in (None, nth) and min(len(k[0]), len(label)) >= 25
                     and (label.startswith(k[0]) or k[0].startswith(label))), None)

    seen, backs = set(), 0
    while seen != set(want) and backs < 8:
        back = adapter.back_button(forms.snapshot(page, adapter.root))
        if back is None:
            break
        click_button(page, back)
        settle(page, 3000)
        backs += 1
        for _ in range(7):  # Workday re-renders a step for a few seconds after Back
            fields = forms.snapshot(page, adapter.root).fields
            if any(adapter.relevant(f) for f in fields):
                break
            page.wait_for_timeout(1500)
        seen |= {k for f in fields if (k := key(f))}
    if seen != set(want):
        log.info("   往回翻了 %d 页，没找到要改的字段：%s", backs, "；".join(p.field for p in problems if
                                                                (forms.norm(p.field), p.nth) not in seen)[:120])
        return False
    log.info("   返回 %d 页修改：%s", backs, "；".join(p.field[:40] for p in problems))
    for n in range(backs):
        snap = forms.snapshot(page, adapter.root)
        touched = []
        for f in snap.fields:
            if (k := key(f)) and (err := forms.fill_field(page, f, want[k], lambda v: None)):
                if settled is not None and re.search(r"(?i)field of study|major|discipline|degree", f.get("label") or "") \
                        and re.search(r"选不中|找不到", err):
                    # the list doesn't offer it: the current pick is the closest
                    log.info("   「%s」的列表里没有「%s」，保留现在的「%s」", f.get("label"), want[k], audit.shown(f))
                    forms.close_list(page)
                    settled[(forms.norm(f.get("label")), audit.shown(f))] = True
                    continue
                log.info("   修改失败：%s（%s）", f.get("label"), err)
                return False
            if k:
                touched.append((f.get("label"), f.get("nth", 0), want[k]))
                # Tab, not Escape: move focus on so Workday commits the pick (an employer: an Escape-closed pick showed
                # on the page but "Save and Continue" saved the old value)
                page.keyboard.press("Tab")
                page.wait_for_timeout(500)
        if touched:  # read the fixed fields back: a pick that didn't stick must not pass as fixed
            page.wait_for_timeout(1500)
            now = {(g.get("label"), g.get("nth", 0)): audit.shown(g) for g in forms.snapshot(page, adapter.root).fields}
            for label, nth, value in touched:
                log.info("   修改「%s」→「%s」，页面现在显示「%s」", (label or "")[:50], str(value)[:50], now.get((label, nth), "?")[:50])
                before = next((p.shown for p in problems if forms.norm(p.field) == forms.norm(label)), None)
                if before and now.get((label, nth)) == before:
                    if settled is not None and re.search(r"(?i)field of study|major|discipline|degree", label or ""):
                        settled[(forms.norm(label), before)] = True  # nothing closer in the list (HP: "Computer Science and Mathematics")
                    elif settled is not None and re.search(r"(?i)\bphone\b.*\btype\b|device type", label or "") \
                            and forms.best_option(str(value), [before]):
                        # the list's word for it: "Mobile" re-entered on an employer's list picks "Home Cellular" again
                        log.info("   「%s」：列表里的「%s」就是「%s」，保留", (label or "")[:50], before[:50], str(value)[:30])
                        settled[(forms.norm(label), before)] = True
                    else:  # any other field must take the fix
                        log.info("   修改没生效：「%s」还是「%s」", (label or "")[:50], before[:50])
                        return False
            if adapter.name == "workday" and not _touch_other_entries(page, adapter, touched):
                return False
            shot(f"fix{n + 1}")
        nxt, sig = adapter.next_button(snap), forms.page_signature(page)
        if nxt is None:
            return False
        click_button(page, nxt)
        settle(page, 3000)
        for _ in range(8):  # Workday saves the step before moving on: give it up to ~15 s
            if forms.page_signature(page) != sig:
                break
            page.wait_for_timeout(1500)
        if forms.page_signature(page) == sig:
            log.info("   修改后点下一步没有前进：%s", "；".join(forms.snapshot(page, adapter.root).errors[:2]))
            return False
        if adapter.redraws_steps:
            forms.wait_until_left(page, sig, [f["id"] for f in snap.fields])
    return adapter.submit_button(forms.snapshot(page, adapter.root)) is not None


def _entry_of(f: dict) -> tuple[str, int] | None:
    """("Education", 2) for a field of the second school. Workday's "Field of Study" doesn't say whose it is: ("Education", 0)."""
    if (m := re.match(r"(Education|Work Experience) (\d+) — ", f.get("label") or "")):
        return m[1], int(m[2])
    return ("Education", 0) if forms.norm(f.get("label")) == "field of study" else None


def _touch_other_entries(page: Page, adapter: Adapter, touched: list[tuple]) -> bool:
    """Workday saves only the schools that were changed on this visit and drops the rest: seven times out of seven the one that had been
    corrected was left on the review page. So each of the others gets another
    degree and its own again. False: one of them doesn't show its own degree afterwards."""
    fields = [f for f in forms.snapshot(page, adapter.root).fields if adapter.relevant(f)]
    done = {_entry_of({"label": label, "nth": nth}) for label, nth, _ in touched}
    if not any(e and e[0] == "Education" for e in done):
        return True
    for f in fields:
        entry = _entry_of(f)
        if entry is None or entry[0] != "Education" or entry in done or not re.search(r"(?i) — degree\W*$", f["label"]) or f["kind"] not in ("combobox", "select"):
            continue
        own = audit.shown(f)
        if f["kind"] == "combobox" and not f.get("options"):
            f["value"] = ""  # only a list that shows nothing is opened to be read
            forms.load_dropdown_options(page, [f])
        other = next((o for o in f.get("options") or [] if forms.norm(o) != forms.norm(own) and not answers._PLACEHOLDER.match(o)), None)
        if not own or other is None:
            log.info("   「%s」没法重选一遍，这一条可能会被网站丢掉", f["label"])
            continue
        for value in (other, own):
            err = forms.fill_field(page, f, value, lambda v: None)
            page.keyboard.press("Tab")
            page.wait_for_timeout(500)
            now = next((audit.shown(g) for g in forms.snapshot(page, adapter.root).fields if g["label"] == f["label"]), "")
            if value == other and forms.norm(now) == forms.norm(own):
                log.info("   「%s」换不成别的，没能重选，这一条可能会被网站丢掉", f["label"])
        if err or forms.norm(now) != forms.norm(own):
            log.info("   「%s」重选以后是「%s」，本来是「%s」", f["label"], now[:40], own[:40])
            return False
        log.info("   「%s」重选了一遍「%s」，免得网站把这一条丢掉", f["label"], own[:40])
        done.add(entry)
    return True


# one sign, three, three and four times: 999-999-9999, (###) ###-####, +1 xxx-xxx-xxxx. Brackets around all of it are not part of it.
_PHONE_PATTERN = re.compile(r"(?i)(?<![\w+-])(?:\+1[-. ]?|1-)?(?=\(?([9x#n0]))(?:\(\1{3}\)|\1{3})[-. ]{0,2}\1{3}[-. ]?\1{4}(?![\w-])")
_US_NUMBER = re.compile(r"\s*(\+?1[^\da-z+]{0,3})?(\(?[2-9]\d\d[^\da-z+]{0,3}\d{3}[^\da-z+]{0,3}\d{4})\s*", re.I)  # no extension, no other country, no date


def _plain_phone(page: Page, snap: forms.Snapshot) -> bool:
    """The page turned the phone number down for its format: the same number as digits only, or in the pattern the error names.
    Only a box that already holds a full U.S. number, and only after such an error."""
    pattern, sign = next(((m[0], m[1]) for e in snap.errors if (m := _PHONE_PATTERN.search(e))), ("", ""))
    if not pattern and not any(re.search(r"(?i)\bphone\b.*\b(format|invalid|valid|numeric|digits)\b|\binvalid phone\b|\b(10|ten)[ -](numeric|digit)", e) for e in snap.errors):
        return False
    done = False
    for f in snap.fields:
        number = _US_NUMBER.fullmatch(str(f.get("value") or ""))
        if f["kind"] not in ("text", "tel") or not number or not re.search(r"(?i)\b((tele|cell)?phone|mobile|cell(ular)?)\b", f.get("label") or ""):
            continue
        if number[1] and not pattern:  # "Invalid phone" does not say that the country code is what it minds
            continue
        digits = re.sub(r"\D", "", number[2])
        left = iter(digits)
        new = re.sub(re.escape(sign), lambda _: next(left), pattern, flags=re.I) if pattern else digits
        if new != f["value"] and not forms.fill_field(page, f, new, lambda v: None):
            page.keyboard.press("Tab")
            try:
                now = page.locator(f'[data-ja-id="{f["id"]}"]').first.input_value(timeout=1000)
            except PlaywrightError:
                now = new
            if re.sub(r"\D", "", now)[-10:] != digits:  # a box for ten characters cuts "314-555-0100" off: another number
                forms.fill_field(page, f, f["value"], lambda v: None)
                continue
            log.info("   网站不认电话的写法，改成%s", f"它要的 {pattern}" if pattern else "只有数字")
            done = True
    return done


_WANTED_PAY = re.compile(r"(?i)^(?!.*\b(current(ly)?|present(ly)?|existing|last|previous(ly)?|prior|past|former|history|recent|final|ending|earned|paid|bonus|were|was|did)\b).*\b(salary|salaries|pay|wages?|compensation|rate|earnings?)\b", re.S)


def _plain_pay(page: Page, snap: forms.Snapshot, ctx: ApplyContext) -> bool:
    """"The field "What are your salary requirements?" contains an invalid value.": "Negotiable" stood in a box that
    takes a number. The figure goes in, and the record and the last check get what the box shows now."""
    named = {forms.norm(m) for e in snap.errors for m in re.findall(r'(?i)\bthe field "([^"]{3,300})" contains an invalid value', e)}
    done = False
    for f in snap.fields:
        if f["kind"] not in ("text", "number") or forms.norm(f.get("label")) not in named or not _WANTED_PAY.search(f["label"]) or not (
                pay := answers.pay_number(f["label"], f.get("value"), ctx.profile) or answers.bare_pay(f["label"], f.get("value"))):
            continue
        if forms.fill_field(page, f, pay, lambda v: None):
            continue
        page.keyboard.press("Tab")
        log.info("   「%s」只收数字，填了 %s", f["label"][:50], pay)
        for q in (*ctx.qa, *ctx.seen):
            if q.get("label") == f["label"] and q.get("nth", 0) == f.get("nth", 0):
                q["value"] = pay
        done = True
    return done


def _called_empty(snap: forms.Snapshot) -> list[str]:
    """Workday lists what is missing in one box at the top. An employer's whole drug policy is one of its "questions": that box is too
    long to be among snap.errors."""
    return [" ".join(m.split()) for m in re.findall(r"(?is)\bthe field (.{3,600}?) is required and must have a value", snap.text or "")]


def _type_again(page: Page, snap: forms.Snapshot) -> bool:
    """The page calls a box empty that shows its text: a space and its removal make it read the box again. Only boxes the page itself marks as wrong."""
    named = {forms.norm(x) for x in _called_empty(snap)}
    if not named and not any(re.search(r"(?i)\brequired\b|must have a value", e) for e in snap.errors):
        return False
    done = False
    for f in snap.fields:
        if f["kind"] not in ("text", "textarea", "email", "tel") or forms.is_empty(f):
            continue
        box = page.locator(f'[data-ja-id="{f["id"]}"]').first
        try:
            if box.get_attribute("aria-invalid", timeout=1000) != "true" and forms.norm(f.get("label")) not in named:
                continue
            was = box.input_value(timeout=1000)
            box.press("End")
            box.press_sequentially(" ")
            box.press("Backspace")
            if box.input_value(timeout=1000) != was:
                box.fill(was)
            box.evaluate("e => e.blur()")  # not with Tab: that takes the first address of a list of suggestions
            page.wait_for_timeout(300)
            if box.input_value(timeout=1000) != was:
                box.fill(was)
        except PlaywrightError:
            continue
        log.info("   网页说「%s」是空的，其实有字：让它重新读一遍", (f.get("label") or "")[:60])
        done = True
    return done


LATE_SECONDS = 30  # after the usual wait: a slow server, looked at for this much longer
COVER_SECONDS = 150  # and this long while the page still says "Loading..." over the form it is sending
_COVER = re.compile(r"^\s*((loading|please wait|processing|submitting|sending|saving|one moment)\W*)+$", re.I)  # the browser matches it: no (?i) there


def _still_sending(page: Page) -> bool:
    """The page's own "Loading..." stands over the form."""
    try:
        return page.get_by_text(_COVER).locator("visible=true").count() > 0
    except (PlaywrightError, AttributeError):
        return False


def _code_boxes(snap: forms.Snapshot, before_ids: set[str]) -> list[dict]:
    """Only new controls identified as code fields. Never use an unrelated empty field as a fallback."""
    return [f for f in snap.fields if f.get("codeField") and f["id"] not in before_ids]


def _hand_over_code(page: Page, boxes: list[dict], since: datetime, ctx: ApplyContext) -> None:
    """Bring the window forward with the cursor in the code box. The person types the code and clicks submit."""
    timing.mark("等本人点")
    log.warning("   ⚠ 网站要本人输入邮箱验证码：请在弹出的浏览器窗口里填上邮件里的码，再点提交（等待 %d 分钟）。"
                "看到确认页面之前不要关窗口", CODE_WAIT_SECONDS // 60)
    try:
        page.bring_to_front()
        if sys.platform == "darwin":
            bring_forward()  # else the thread that keeps the window hidden puts it away again at once
        if boxes:
            page.locator(f'[data-ja-id="{boxes[0]["id"]}"]').focus(timeout=1500)
    except PlaywrightError:
        pass  # only a convenience: they can click the box themselves
    # Keep the user's Gmail login in their everyday browser, outside Playwright. Only the user sees this search.
    address = (getattr(ctx, "profile", {}).get("contact") or {}).get("email", "")
    if address.lower().endswith("@gmail.com") and config.settings()["applying"].get("open_code_search", True):
        query = f"after:{int(since.timestamp()) - 60} {{from:greenhouse-mail.io from:greenhouse.io}} code"
        link = "https://mail.google.com/mail/?authuser=" + quote(address) + "#search/" + quote(query)
        try:
            if webbrowser.open_new_tab(link):
                log.warning("   已在默认浏览器打开 Gmail 搜索，邮件尚未到达时请稍后刷新。")
                return
        except (OSError, webbrowser.Error):
            pass
        log.warning("   可在 Gmail 中搜索 %s", query)


def _fill_email_code(page: Page, adapter: Adapter, ctx: ApplyContext, since: datetime,
                     snap: forms.Snapshot, before_ids: set[str], url: str, before: frozenset[str] = frozenset()) -> None:
    """Only continue the same application. A person or the site may have acted while we waited for mail."""
    boxes = _code_boxes(snap, before_ids)
    if snap.url != url or not adapter.can_fill_email_code(page, snap, before):
        raise Blocked("页面要求本人验证或无法确认是普通邮箱验证")
    if len(boxes) not in (1, 6, 8) or not all(forms.is_empty(f) for f in boxes):
        raise Blocked("找不到明确且空白的验证码输入框")
    code = adapter.email_code(ctx, since)
    fresh = forms.snapshot(page)
    if adapter.is_success(fresh):
        return
    if fresh.url != url or _code_boxes(fresh, before_ids) != boxes or not adapter.can_fill_email_code(page, fresh, before):
        raise Unconfirmed("点了提交但等待验证码时页面或输入内容变了，请先查邮箱确认")
    if not code:
        raise Blocked("没有收到能唯一匹配本次申请的验证码")
    if len(boxes) not in (1, len(code)) or (len(boxes) == 1 and boxes[0].get("codeLength") not in (None, len(code))):
        raise Blocked("验证码长度和页面要求不一致")
    for f, value in zip(boxes, [code] if len(boxes) == 1 else code):
        field = page.locator(f'input[data-ja-id="{f["id"]}"]')
        if page.url != url or field.input_value() or not field.is_editable():
            raise Unconfirmed("点了提交但验证码框已变化，停止填写，请先查邮箱确认")
        field.fill(value)
    page.wait_for_timeout(800)
    # Some forms advance automatically on the last character. Never click a fresh application form.
    filled = forms.snapshot(page)
    current = _code_boxes(filled, before_ids)
    if (adapter.is_success(filled) or filled.url != url or [e for e in filled.errors if e not in fresh.errors]
            or [b["id"] for b in current] != [b["id"] for b in boxes]
            or "".join(b["value"] for b in current) != code or not adapter.can_fill_email_code(page, filled, before)):
        return
    verify = [b for b in filled.buttons if re.fullmatch(r"(?i)verify(?: code| email)?|confirm code", b["text"])]
    buttons = verify or [b for b in filled.buttons if adapter.SUBMIT.fullmatch(b["text"])]
    if len(buttons) == 1:
        click_button(page, buttons[0])


def _red_text(snap: forms.Snapshot | None) -> str:
    """The page's red text without the emailed code, which it may repeat ("Invalid code 001234")."""
    return "；".join(re.sub(r"\b(?=\w*\d)\w{4,}\b", "***", str(e))[:80] for e in snap.errors[:3]) if snap else ""


def _keep_code_page(page: Page, ctx: ApplyContext, snap: forms.Snapshot | None, shots: list) -> None:
    """What the page showed when no confirmation came after the emailed code, with every box covered: nobody could tell
    afterwards whether an employer was still sending, had refused the code or had taken the application."""
    if snap is not None:
        log.info("   填完验证码后的页面：%s；按钮：%s；报错：%s", snap.url, "、".join(b["text"][:20] for b in snap.buttons[:6]) or "没有",
                 _red_text(snap) or "没有")
    path = ctx.shots_dir / f"{ctx.row['id']}-after-code.png"
    try:
        page.screenshot(path=str(path), full_page=True, mask=[page.locator("input, textarea")])
        shots.append(str(path))
    except PlaywrightError:
        pass


def _keep_unsure(ctx: ApplyContext, sent: list[str], broke: list[str], snap: forms.Snapshot | None) -> None:
    """What the page did after a click no answer came to, on this computer only: addresses it sent something to, its own errors,
    what stood on it. Five SuccessFactors applications turned for ever and nothing told why."""
    with contextlib.suppress(OSError, KeyError, TypeError):
        folder = config.DATA_DIR / "debug"
        folder.mkdir(parents=True, exist_ok=True)
        lines = [f"网址：{forms.bare(snap.url) if snap else ''}", "发出去的：", *sent[-60:], "网页自己的错误：", *broke[-20:], "页面上的弹窗：", *(snap.frames if snap else [])]
        (folder / f"unsure-{ctx.row['id']}-{datetime.now():%m%d-%H%M%S}.txt").write_text("\n".join(lines), encoding="utf-8")


# What Playwright says of itself while it waits, word for word: everything else in its report can be what was typed (the value="…" of the box it found, the
# school it was looking for, a line of a letter), so it isn't kept
_BROKE = re.compile(r"[A-Za-z]+\.\w+: (?:Timeout \d+ms exceeded|Target (?:page, context or browser has been closed|crashed|closed)|Page crashed|Execution context was destroyed|"
                    r"Element is not [\w ,<>-]{1,60}|Unknown key|Error|TypeError|ReferenceError|Protocol error|net::ERR_\w+)|net::ERR_\w+")
_STEP_SAID = re.compile(r"\s*(?:-\s+)?(?:\d+ × )?(?P<said>waiting for (?:locator|get_by_\w+)(?=\()|(?:attempting|performing|retrying) \w+ action(?:, attempt #\d+)?$|\w+ action done$|"
                        r"waiting for element to be [a-z, ]{4,50}$|element (?:is|was) (?:not )?(?:visible|enabled|stable|editable|detached|outside)[a-z, ]{0,60}$|scrolling into view if needed$|"
                        r"done scrolling$|waiting \d+ms$|waiting for scheduled navigations to finish$|navigations have finished$|(?:fill|type|press|select_option)(?=\())")
_FOUND = re.compile(r"\s*(?:-\s+)?(?:\d+ × )?(?P<what>locator resolved to )?<(?P<tag>[\w-]+)(?P<attrs>[^>]*)")


def _said_by_the_browser(said: str) -> list[str]:
    out = [m[0] for line in said.split("\n")[:1] if (m := _BROKE.match(line))]
    for line in said.split("\n")[1:]:
        if m := _STEP_SAID.match(line):
            out.append(f"  - {m['said']}")
        elif (m := _FOUND.match(line)) and (m["what"] or line.rstrip().endswith("intercepts pointer events")):
            names = re.findall(r"""(?:^|\s)(id|class|type|role)=["']([\w: -]{1,80})["']""", re.sub(r"""\s(?!(?:id|class|type|role)=)[\w:-]+=(?:"[^"]*"|'[^']*')""", " ", m["attrs"]))
            out.append(f"  - {m['what'] or ''}<{m['tag']}{''.join(f' {k}={v}' for k, v in names)}>" + ("" if m["what"] else " intercepts pointer events"))
    return list(dict.fromkeys(out))[:60]


def _keep_broken(job_id: str, e: Exception) -> None:
    """Where in the program a step of the browser failed and what it was waiting for, on this computer only: an employer stopped three times
    with "Locator.click: Timeout 5000ms exceeded" and nothing told which click. What was typed is left out."""
    with contextlib.suppress(Exception):  # a note: whatever goes wrong with it, the outcome of the application must not be lost
        folder = config.DATA_DIR / "debug"
        folder.mkdir(parents=True, exist_ok=True)
        steps = [f"{Path(x.filename).name}:{x.lineno} {x.name}：{x.line}" for x in traceback.extract_tb(e.__traceback__) if "jobagent" in x.filename]
        (folder / f"broken-{job_id}-{datetime.now():%m%d-%H%M%S}.txt").write_text("\n".join([*steps, "", *_said_by_the_browser(str(e))]), encoding="utf-8")


def _confirm_earlier(page: Page, adapter: Adapter, button: dict, day: str, ctx: ApplyContext, qa: list, shots: list, shot) -> Outcome:
    """The site holds an application back until somebody says yes. Only one that this program filled in, had checked and sent
    itself, on the day the page names, is confirmed; whatever else lies there is the applicant's to look at."""
    if ctx.mode != "submit" or ctx.db_path is None:
        raise Blocked("网站上有一份点过提交、还没确认的申请；试填不点确认")
    db = DB(ctx.db_path)
    try:
        ours = [a for a in db.conn.execute("SELECT at, answers FROM attempts WHERE job_id = ? AND mode = 'submit' AND status = ? ORDER BY id DESC",
                                           (ctx.row["id"], SUBMITTING))]
    finally:
        db.close()
    a, b, year = (int(x) for x in day.split("/"))
    days = {date(year, m, d) for m, d in ((a, b), (b, a)) if m <= 12 and d <= monthrange(year, m)[1]}  # 12/25 or 25/12
    # the site's clock may be in another time zone
    ours = [x for x in ours if any(abs((date.fromisoformat(x["at"][:10]) - d).days) <= 1 for d in days)]  # a yes that came to nothing left a later mark
    if not ours:
        raise Blocked(f"网站上有一份 {day} 的申请等着确认，和程序的投递记录对不上：请本人看过再点 Confirm")
    ours = [json.loads(x["answers"] or "[]") for x in ours]
    if ctx.reviewer is not None and not all(any(q.get("label") == REVIEW_LABEL and q.get("value") == "通过" for q in sent) for sent in ours):
        raise Blocked(f"网站上有一份 {day} 的申请等着确认，但当时没有总核对通过的记录：请本人看过再点 Confirm")
    qa += ours[0]
    log.info("   %s 填好、点过提交的那份申请还挂着，现在确认", day)
    adapter.say_yes()
    return _press_submit(page, adapter, button, ctx, qa, shots, shot)


def _mark_submitting(db_path: Path, row, qa: list, shots: list, url: str) -> None:
    """Record that a real submit is about to be clicked. On a connection of its own: this runs in a worker thread,
    and the run's DB connection belongs to the main thread."""
    marks = DB(db_path)
    try:
        marks.add_attempt(row["id"], "submit", SUBMITTING, "正在点提交，还没有结果", qa, shots, url)
    finally:
        marks.close()  # close() commits


def _filled(page: Page, adapter: Adapter, ctx: ApplyContext) -> dict:
    return _held(page, adapter, ctx, forms.snapshot(page, adapter.root))


def _held(page: Page, adapter: Adapter, ctx: ApplyContext, snap: forms.Snapshot) -> dict:
    """What the form holds: (kind, label, nth) → value for every answered field, and the resume when its name is listed."""
    held = {(f["kind"], f.get("label") or "", f.get("nth", 0)): audit.shown(f)
            for f in snap.fields if adapter.relevant(f) and not forms.is_empty(f)}
    if _uploaded(page, ctx.resume_pdf):
        held[("file", ctx.resume_pdf.name, 0)] = ctx.resume_pdf.name
    return held


CODE_TURN_WAIT = 1200  # one application may take a person's 10 minutes for the challenge and more for the code


@contextmanager
def _code_turn(page: Page, adapter: Adapter, ctx: ApplyContext):
    """Greenhouse emails a code after the click. Applications sent there take turns from click to result, their clicks
    half a minute apart: then a code sent right after a click can only be that application's (adapters.Greenhouse._alone)."""
    if not getattr(adapter, "emails_code", False) or getattr(ctx, "db_path", None) is None:
        yield
        return
    end = time.time() + CODE_TURN_WAIT
    while (held := shared.hold("greenhouse-submit")) is None:
        if time.time() > end:
            raise Blocked("别的 Greenhouse 申请一直占着邮箱验证码，没轮到这一份，没有提交")
        page.wait_for_timeout(1000)
    try:
        end = time.time() + 40
        while not adapter._alone(ctx, datetime.now(timezone.utc)) and time.time() < end:
            page.wait_for_timeout(1000)
        yield
    finally:
        held.release()


_STATUS_QUESTION = re.compile(r"(?i)sponsor|\bvisas?\b|work (authori[sz]ation|permit|status|eligibility)|(authori[sz]ed|eligible|permitted|legally able|right) to work|"
                              r"citizen|immigra|\b(cpt|opt|ead|h-?1b|f-?1)\b|(permanent|lawful) resident|green card|nationality")
_ONLY_IF = re.compile(r"(?i)^\W*(if|enter additional comments here)\b|\bif (yes|no|so|not|other|applicable|you (answered|selected|chose|responded|indicated))\b")


def _holds(f: dict, wanted: str) -> bool:
    """The page shows what was meant to be entered."""
    if f["kind"] == "file":
        return not forms.is_empty(f)
    if f["kind"] == "checkbox_single":
        return f.get("value") in (wanted == "勾选", "checked" if wanted == "勾选" else "unchecked")
    has = ", ".join(map(str, f["value"])) if isinstance(f.get("value"), list) else str(f.get("value") or "")
    if not wanted or not has:
        return not wanted and not has
    day = forms.iso_date(wanted, "date")
    return (_letters(has) == _letters(wanted) or bool(day and day == forms.iso_date(has, "date"))
            or sorted(map(_letters, re.split(r"[、,]\s*", has))) == sorted(map(_letters, re.split(r"[、,]\s*", wanted)))
            or forms.best_option(wanted, [has], fuzzy=False) is not None)


# who he is and how to reach him, his signature, a line of a school or a job whose heading has no number, and what the law asks. "Not required" only says that no mark was seen
_NEVER_BLANK = re.compile(
    r"(?i)\be-?mail|\b(phone|mobile|cell|telephone)\b|\bnames?\b|\bsign(ed|ature)?\b|\binitials\b|"
    r"\b(school|universit(y|ies)|college|institution|degree|majors?|minor|discipline|(field|area|course) of study|g\.?p\.?a|graduat\w*|qualification)\b|"
    r"^\W*((current|previous|most recent|last|present) )?(company|employer|organi[sz]ation|job title|title|position|role)( \d+)?\W*$|"
    r"^\W*((date )?(from|to)|(start|end)(ed|ing)?)( (date|month|year))*( (month|year))?\W*$|"
    r"\bu\.?\s?s\.? persons?\b|\bitar\b|\bexport\b|\bclearance\b|\bconvict|\bfelon|\bcriminal|\b(18|eighteen)\b|\blegal(ly)?\b|\bnon-?compet")


def _may_stay_blank(f: dict) -> bool:
    """An empty box or list the page was read to call optional. Not a file, not a box to tick (often a statement), not a line of
    a job or a school, nothing of _NEVER_BLANK, and not a field that was never read."""
    return f.get("required") is False and forms.is_empty(f) and f["kind"] not in ("file", "tile", "checkbox_single") \
        and _entry_of(f) is None and not _NEVER_BLANK.search(f.get("label") or "")


def _about_status(f: dict, q: dict, options: list) -> bool:
    """Sponsorship, work permission or citizenship, wherever it is said: "Please select what describes you" has it in its choices only."""
    return bool(_STATUS_QUESTION.search(" ".join(map(str, (f.get("label") or "", q["label"], q.get("value") or "", q.get("error") or "", f.get("note") or "", *options)))))


def _thanks(adapter: Adapter, snap: forms.Snapshot) -> bool:
    """The page says the application is in, and nothing of the form is left on it. A box for job alerts, a "Continue" to the home
    page or an offer to make an account may stand under the thanks."""
    return adapter.is_success(snap) and not adapter.submit_button(snap) \
        and not (adapter.next_button(snap) and any(adapter.relevant(f) for f in snap.fields))


def _nothing_left_open(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list, shot) -> None:
    """Fixed rules, no LLM, right before Submit and at the end of every trial: no question whose entry failed, and no blank
    question about sponsorship, work permission or citizenship, required or not. An employer didn't mark
    its sponsorship list as required in a way we saw: "No" wasn't among its options, both checks passed and Submit was
    clicked. What the page holds now decides, not the record; steps that were left count as they were when they were left.
    Any other optional question that would not take its answer stays blank."""
    place = lambda f: (f.get("label") or "", f.get("nth", 0))  # noqa: E731
    now = [f for f in forms.snapshot(page, adapter.root).fields if adapter.relevant(f)]
    fields = {**{place(f): f for f in ctx.seen}, **{place(f): f for f in now}}
    here = {place(f) for f in now}

    def options(f: dict) -> str:
        found = f.get("options") or ctx.field_options.get(place(f)) or []
        if not found and f["kind"] == "combobox" and place(f) in here:
            forms.load_dropdown_options(page, [f], filled=True)
            found = f.get("options") or []
        return f"；网页上的选项：{' / '.join(map(str, found))}" if found else ""

    last = {(q["label"], q.get("nth", 0)): q for q in qa if q["kind"] != "audit"}
    open_: dict[tuple, str] = {}
    slow = set()  # the browser gave up waiting: an employer twice, a different question each time
    for key, q in last.items():
        if not q.get("error"):
            continue
        wanted = str(q["value"] or "")
        # a question drawn anew under a longer name is the same one: an employer's "How did you hear about us?" once "Other" is picked
        same = [fields[key]] if key in fields else [f for f in fields.values() if len(key[0]) >= 12 and f["label"].startswith(key[0])]
        if any(_holds(f, wanted) for f in same):
            continue
        if key not in here and any(forms.is_locked(page, f) for f in same):
            continue  # another answer closed it: Weave's End Date once "Still Student?" is ticked
        if (m := EDU_SCHOOL.match(key[0])) and same and all(forms.is_empty(f) and not f.get("required") for f in same) and any(
                (o := OTHER_SCHOOL.match(f.get("label") or "")) and o[1] == m[1] and _holds(f, wanted) for f in fields.values()):
            continue  # An employer list doesn't have the school; its name stands in "If other, enter School/Institution Name"
        if same and all(_may_stay_blank(f) and not _about_status(f, q, f.get("options") or ctx.field_options.get(place(f)) or []) for f in same):
            log.info("   「%s」没填上，不是必填，留空：%s", key[0][:60], str(q["error"])[:80])
            continue
        f = same[0] if same else {"label": key[0], "nth": key[1], "kind": q["kind"], "options": []}
        open_[key] = f"「{key[0]}」要填「{wanted}」，没填上（{str(q['error']).split('（看到的选项')[0]}）{options(f)}"
        if re.search(r"Timeout \d+ms exceeded", str(q["error"])):
            slow.add(key)
    for key, f in fields.items():
        if key in open_ or f["kind"] in ("file", "checkbox_single") or not forms.is_empty(f) or not _STATUS_QUESTION.search(key[0]) \
                or _ONLY_IF.search(key[0]) and not f.get("required"):
            continue
        wanted = str((last.get(key) or {}).get("value") or "")
        open_[key] = f"「{key[0]}」是空的{f'，要填「{wanted}」' if wanted else ''}{options(f)}"
    for label in adapter.page_says_empty(page):  # also a question the program did not recognise at all
        open_.setdefault((label, 0), f"「{label}」网页标了必填，还空着")
    if open_:
        shot("before-submit")
        reuse.drop(ctx, [k[0] for k in open_])
        # a saved draft filled a second time can hold a school twice: only the one-page forms, which keep none
        again = slow == set(open_) and (ctx.row["ats"] if "ats" in ctx.row.keys() else "") in ("greenhouse", "ashby")
        raise (Stalled if again else Blocked)("提交前还有题没填好，没有提交：" + "；".join(open_.values()))


def _still_filled(page: Page, adapter: Adapter, ctx: ApplyContext, checked: dict, shot) -> None:
    """Right before Submit: the page still holds what was checked. An employer loaded again while the
    person was passing its verification, and Submit was clicked on an empty form."""
    lost, changed, added = [], [], []
    for attempt in range(4):  # a page being redrawn gets a moment
        if attempt:
            page.wait_for_timeout(2000)
        try:
            now = _filled(page, adapter, ctx)
        except PlaywrightError:
            continue
        lost = [k[1] for k in checked if k not in now]
        changed = [k[1] for k, v in checked.items() if k in now and _letters(now[k]) != _letters(v)]
        added = [k[1] for k in now if k not in checked and k[0] != "file"]  # empty when it was checked: a past employer in "Current company"
        if not lost and not changed and not added:
            return
    shot("before-submit")
    raise Failed("核对以后网页变了，填好的内容不在了，没有点提交：" + "；".join(name[:40] for name in lost[:4]) if lost else
                 "核对以后网页自己改了这几格，没有点提交：" + "；".join(name[:40] for name in (changed + added)[:4]) if changed or added else
                 "核对以后网页读不出来了，没有点提交")


def _letters(v) -> str:
    return re.sub(r"[\W_]+", "", str(v)).lower()  # a phone number redrawn as (314) 555-0100 is the same number


def _submit(page: Page, adapter: Adapter, sub: dict, ctx: ApplyContext, qa: list, shots: list, shot) -> Outcome | None:
    """None: that wasn't the last page after all (adapter.another_page): the next one wants filling."""
    his = _his_to_send(adapter, ctx)
    try:
        # A check may come up after the click (Dayforce, SuccessFactors) and runs out in two minutes: this window's turn comes first.
        # Where the box stood in the form and is ticked, another check is rare.
        # Not at Greenhouse: there the unattended ones wait behind this one (_code_turn), and it asks for a code, not for a click.
        if his or getattr(ctx, "headed", False) and not getattr(adapter, "emails_code", False) and forms.snapshot(page, None).captcha_box != "done":
            person.take(page, ctx)
        out = _press_submit(page, adapter, sub, ctx, qa, shots, shot)
        if his and out:
            with contextlib.suppress(PlaywrightError):
                page.wait_for_timeout(SEEN)  # the confirmation is his to see before the window goes
        return out
    except Failed:
        if his:
            with contextlib.suppress(PlaywrightError):
                page.wait_for_timeout(SEEN)  # so is what the site has against it
        raise
    finally:
        person.leave(ctx)


_CHECKERS = re.compile(r"captcha|turnstile|challenges\.cloudflare|arkoselabs|google|gstatic|doubleclick|facebook|linkedin|bing\.|clarity|hotjar|analytics|sentry|newrelic|nr-data|datadog|segment\.|pendo|fullstory|qualtrics")


def _pictures(snap: forms.Snapshot) -> bool:
    return any(re.search(r"captcha|cloudflare|arkose", f) and int(f.rsplit("x", 1)[1]) > 100 for f in snap.frames)


def _check_is_up(snap: forms.Snapshot, his: bool = False) -> bool:
    """A check stands on the page and waits for the person. The form's own box, ticked, is still to be seen there while the site sends; where
    he presses Submit himself (`his`), an empty one is part of a form that came back (_is_back)."""
    return snap.captcha and not (snap.captcha_box in (("done", "open") if his else ("done",)) and not _pictures(snap))


def _moves(page: Page) -> int:
    """How often he has clicked or typed on this page."""
    try:
        return page.evaluate("() => (window.__jaPress || {any: 0}).any")
    except (PlaywrightError, AttributeError):
        return 0


def _went_out(sent: list[str]) -> list[str]:
    """What the page has sent, the checks themselves and those who count visitors left out."""
    return [s for s in sent if not _CHECKERS.search(urlsplit(s.split(" ", 1)[1]).netloc)]


SEEN = 3000  # ms
GIVEN_BACK = 4  # times he gets the same form again
BACK_AFTER = 4  # seconds a page may take to show that it is sending
STILL_AT_IT = 60  # seconds the window stays after the last thing he did on the page behind his press


def _is_back(adapter: Adapter, snap: forms.Snapshot, net, pressed: int, before: forms.Snapshot, no: str = "") -> bool:
    """He pressed Submit and the form is still there, wanting something: a box unticked again, red words, or nothing was sent at all.
    An empty form with an empty box after something was sent may be one that went in: sites clear it for the next applicant. `no`: the site's own
    words that it did not take it, where the adapter knows them."""
    return not _pictures(snap) and adapter.submit_button(snap) is not None and net.quiet(1500) and (
        snap.captcha_box == "open" and _kept(before, snap) or bool(no) or any(e not in before.errors for e in snap.errors) or not _went_out(net.sent[pressed:])
        or adapter.kept_back(snap, net.sent[pressed:]))  # SuccessFactors only asked its server about the privacy statement, and shows it: his to read


def _unanswered(net, began: float) -> bool:
    """What went out since his turn began is still without an answer: the red words on the page are the old ones. Traffic.quiet gives up after 20 s."""
    return any(t >= began and r.method != "GET" and _went_out([f"{r.method} {r.url}"]) for r, t in list(getattr(net, "open", {}).items()))


def _kept(before: forms.Snapshot, snap: forms.Snapshot) -> bool:
    """What was filled in still stands there (files aside)."""
    held = lambda s: {(f.get("label"), f.get("nth", 0)): _letters(f["value"]) for f in s.fields if f["kind"] != "file" and not forms.is_empty(f)}  # noqa: E731
    was, now = held(before), held(snap)
    return 2 * sum(now.get(k) == v for k, v in was.items()) >= len(was)


def _his_to_send(adapter: Adapter, ctx: ApplyContext) -> bool:
    """In a window that comes forward for a click he presses Submit himself, and it stays until the application is in. The program used to
    press it the moment the box was ticked, and the window was gone. Not at Workday, where the check comes before the
    form, nor where a code is emailed (Greenhouse): no window comes forward there."""
    return bool(getattr(ctx, "he_submits", False)) and adapter.person_submits and not getattr(adapter, "emails_code", False)


# Counts his presses on the form's button (by its words: a page drawn anew has another one) and any click or key at all
_WATCH = """(words) => {
  // SuccessFactors' newer form leaves the cursor on a "Skip to main content" that is only there while it has it: at the first press the page
  // moves up, and the press goes beside the button
  if (document.activeElement && document.activeElement.localName === 'a') document.activeElement.blur();
  const shade = (e) => [...(e.shadowRoot ? e.shadowRoot.children : [])].filter((x) => x.localName !== 'style').map((x) => x.innerText).join(' ');
  const said = (e) => (e.innerText || e.value || e.getAttribute('aria-label') || shade(e) || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  if (window.__jaPress) return;
  const seen = window.__jaPress = {sent: 0, any: 0};
  // SuccessFactors' newer form: <ui5-button-xweb-…>, whose words stand on it and not on the button inside; extract.js takes every <…-button> for one
  const isButton = (e) => e.matches && (e.matches('button, [role="button"], input[type="submit"], input[type="button"], a, [ui5-button]') || /-button$/.test(e.localName));
  document.addEventListener('click', (e) => {
    if (!e.isTrusted) return;
    seen.any++;
    if (e.composedPath().some((x) => isButton(x) && said(x) === words.toLowerCase())) seen.sent++;
  }, true);
  document.addEventListener('keydown', (e) => { if (e.isTrusted) seen.any++; }, true);
  // "Save" sends the form's box contents too: the button says which of the two it was. Without one (Enter, the page's own script) it counts
  document.addEventListener('submit', (e) => { if (seen.any && !(e.submitter && said(e.submitter) && said(e.submitter) !== words.toLowerCase())) seen.sent++; }, true);
}"""
_COUNT_ANEW = "() => { const p = window.__jaPress, had = p ? p.any : 0; if (p) p.sent = p.any = 0; return had; }"  # says what it had counted


def _shut(page: Page) -> None:
    """He may press Submit, or choose the last picture, in this very moment: nothing leaves from here on, an attempt counts as sent."""
    with contextlib.suppress(PlaywrightError):
        page.route("**/*", lambda r: r.abort())
        page.wait_for_timeout(500)


# Cloudflare's box is mostly answered without anybody, and again whenever its answer has run out: no sign that he is there
_BY_ITSELF = "() => !!document.querySelector('[name=\"cf-turnstile-response\"]')"


def _he_presses(page: Page, adapter: Adapter, sub: dict, ctx: ApplyContext, net, what: str, sent: int, arrived, maybe: bool = False, again: bool = False, busy: bool = False) -> list[dict]:
    """The window comes forward and stays. Returns once he has pressed Submit, or another page has come: the boxes as they stood just before.
    He may tick the box first, solve pictures, correct a line: nothing on the page is touched meanwhile, and the time runs from the last thing
    he did. `sent`: what the page had sent when his turn began. `maybe`: an earlier press of his may have sent the application. `again`: he has
    pressed it before and the form is still there; `busy`: he did something in it just before this. Only a window in which he did nothing at all means that he isn't there: Cicero's
    he had pressed, the site didn't take it, and the three windows behind it were put back unseen."""
    touched, box, lost, polled, did = busy, "", 0, sent, 0
    here = by_itself = longer = False  # `here`: he did something; `touched`: something was done, by whomever, that may have sent it

    def nothing_left(why: str) -> Exception:
        # Without a click or a key on the page nothing he did can have sent it. What went out since the last look counts too: he can press
        # Submit and close the window within one look (`polled`)
        return Unconfirmed(f"{why}，但窗口里有人动过、网页也发出过东西，不确定有没有提交：先查邮箱") \
            if maybe or touched and _went_out(net.sent[sent:]) or _went_out(net.sent[polled:]) else Blocked(f"{why}，申请没有提交；这份要你本人点（我是真人、提交）")  # these words put it on the list of 找岗位/together.py again

    def shut() -> None:
        nonlocal touched, here, polled
        _shut(page)
        try:
            seen = page.evaluate("() => window.__jaPress || null")
        except PlaywrightError:
            seen = None
        here = here or seen is None or bool(seen["any"])
        with contextlib.suppress(PlaywrightError):  # the box stands in a frame of its own: a click on it is not counted, and some forms go out with it
            touched = touched or box == "open" and forms.snapshot(page, None).captcha_box != "open"
        touched, polled = touched or here, len(net.sent)

    words = " ".join((sub.get("text") or "").split())
    stood = []
    with contextlib.suppress(PlaywrightError):
        first = forms.snapshot(page, None)
        stood, box, by_itself = first.fields, first.captcha_box, page.evaluate(_BY_ITSELF)
    page.evaluate(_WATCH, words)
    timing.mark("等本人点")
    _call_person(page, what, sub)
    end = time.time() + PERSON_WAIT
    while time.time() < end:
        try:
            page.wait_for_timeout(300)
            now = len(net.sent)
            seen = page.evaluate("() => window.__jaPress || null")
            here = here or bool(seen and seen["any"])
            touched, polled = touched or here, now
            if seen is None or seen["sent"]:
                break
            if person.was_away(ctx):  # he said "stop"
                shut()
                raise nothing_left("你说了先停，窗口收起来了")
            if seen["any"] != did:
                did, end = seen["any"], max(end, time.time() + PERSON_WAIT)
            snap = forms.snapshot(page, None)
            if arrived(snap):
                break
            lost, stood = 0, snap.fields or stood
        except PlaywrightError:
            if page.is_closed() or (lost := lost + 1) > 60:
                raise nothing_left("窗口被关掉了，没看到点提交") from None
            time.sleep(0.3)
            continue  # the next page is on its way
        if snap.captcha_box != box:
            ticked = (box, snap.captcha_box) == ("open", "done")
            touched, here = touched or ticked, here or ticked and not by_itself  # some forms go out by themselves once the box is ticked
            box = snap.captcha_box
            if box == "done" and not (by_itself and longer):
                longer, end = True, max(end, time.time() + PERSON_WAIT)
    else:
        shut()
        minutes = max(1, PERSON_WAIT // 60)
        if here or again:  # 找岗位/together.py goes on with the next window
            raise nothing_left(("你点过提交，网站把表退了回来，之后" if again else "你动过这个窗口，但") + f" {minutes} 分钟没等到你点提交")
        person.nobody_came()
        raise nothing_left(f"{minutes} 分钟内没有点提交")
    person.came()
    return stood


def _files_again(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list) -> list[str]:
    """A form the site gives back has lost its files (JazzHR): the ones it had go in again, so that he needn't look for them."""
    put = []
    for f in forms.snapshot(page, adapter.root).fields:
        if f["kind"] != "file" or not forms.is_empty(f):
            continue
        had = [q["value"] for q in qa if q["kind"] == "file" and not q.get("error") and q["value"] in ("resume", "cover_letter")]
        about = [w for w, name in (("resume", r"resume|résumé|\bcv\b"), ("cover_letter", "cover letter")) if re.search(name, f["label"] or "", re.I)]
        what = about[0] if len(about) == 1 and about[0] in had else ""
        if "resume" in about and "resume" in had and getattr(ctx, "letter_inside", False):
            what = RESUME_AND_LETTER
        if what and (path := resolve_file(ctx.profile, ctx.row, what, f.get("accept", ""))) and path.is_file():
            with contextlib.suppress(PlaywrightError):
                if not forms._upload(page, page.locator(f'[data-ja-id="{f["id"]}"]').first, path):
                    put.append(path.name)
    return put


def _answers_again(page: Page, adapter: Adapter, ctx: ApplyContext, qa: list, stood: list[dict]) -> list[str]:
    """What stood in the form when he pressed Submit and is gone from the one the site gave back. JazzHR lost "State & Local Government", one of
    three ticks, perhaps over the "&". Only what is missing goes in again, as he saw it; another value stays. A statement he
    ticked himself, and whatever binds him, is his to tick again."""
    own = {(q["label"], q.get("nth", 0)) for q in qa if not q.get("error")}
    asks = lambda f: (f["kind"], f.get("label"), f.get("nth", 0))  # noqa: E731
    had, put = {asks(f): f["value"] for f in stood if f["kind"] != "file" and f.get("label") and not forms.is_empty(f)}, []
    for f in forms.snapshot(page, adapter.root).fields:
        now, old = f.get("value"), had.get(asks(f))
        if old is None or not (forms.is_empty(f) or isinstance(now, list) and isinstance(old, list) and set(now) < set(old)):
            continue
        if f.get("secret") or f.get("codeField") or f["kind"] == "checkbox_single" and (f["label"], f.get("nth", 0)) not in own or answers.binds(f, old, ctx.row["company"]):
            continue
        if forms.fill_field(page, f, True if f["kind"] == "checkbox_single" else old, lambda what: None) is None:
            put.append(f["label"])
    return put


def _resume_as_text(page: Page, adapter: Adapter, ctx: ApplyContext) -> bool:
    """The site refused the resume file twice: its own other way, when it has one, is the text."""
    try:
        path = resolve_file(ctx.profile, ctx.row, "resume", "")
        return bool(path and (text := answers.resume_text(str(path))) and adapter.paste_resume(page, text))
    except (PlaywrightError, OSError):
        return False


def _press_submit(page: Page, adapter: Adapter, sub: dict, ctx: ApplyContext, qa: list, shots: list, shot) -> Outcome | None:
    timing.mark("点提交")
    ctx.code_active = False
    before = forms.snapshot(page, None)
    before_ids = {f["id"] for f in before.fields}
    try:
        lines = frozenset(page_lines(page))
    except PlaywrightError:
        lines = frozenset()  # then every word on the page counts, as strict as it gets
    shot("before-submit")
    if ctx.db_path is not None:
        try:
            _mark_submitting(ctx.db_path, ctx.row, qa, shots, page.url)
        except sqlite3.Error as e:  # without the marker a crash after the click could lead to a second application
            raise Failed(f"没能记下“正在提交”的标记（{e}），为避免中断后重复投递，这次没有提交") from e
    ctx.submit_clicked = True  # set before the click: a click that raised may still have reached the site
    since, net = datetime.now(timezone.utc), forms.traffic(page)
    sent, broke = len(net.sent), len(net.broke)

    def still_here(snap: forms.Snapshot | None) -> None:
        """Raises Failed when the application certainly never left; otherwise it may have, and only the mailbox can tell."""
        _keep_unsure(ctx, net.sent[sent:], net.broke[broke:], snap)
        if not adapter.kept_back(snap, net.sent[sent:]):
            return
        page.route("**/*", lambda r: r.abort())  # the page may be about to send it: from here on nothing leaves, and an attempt counts as sent
        page.wait_for_timeout(500)
        if adapter.kept_back(snap, net.sent[sent:]):
            seen = [*(f"网页自己报错：{e[:120]}" for e in net.broke[broke:][-1:]), *(f"页面上的弹窗：{w[:80]}" for w in snap.frames[:1])]
            raise Failed("按了提交，但网页什么也没发出去，申请没有交上" + (f"（{'；'.join(seen)}）" if seen else ""))

    his, given_back, refused, pressed, maybe, stood, as_text = _his_to_send(adapter, ctx), 0, 0, sent, False, [], False
    known, no_known, no_first, began, words = before.errors, "", "", time.monotonic(), " ".join((sub.get("text") or "").split())  # the red words he had before him when he pressed
    said_before = his and adapter.is_success(before)  # "Thank you for your interest in Acme" over the form itself

    def arrived(snap: forms.Snapshot) -> bool:
        return adapter.is_success(snap) and not (said_before and adapter.submit_button(snap) is not None)
    # "Apply" at SuccessFactors, "Next" or "Save" at some Avature employers: he is told which one it is
    it = "提交" if re.match(r"(?i)submit\b", name := caption({"text": "", **sub})) or not name else f"「{name}」（就是提交）"
    try:
        if his:
            first = "先点“我是真人”，再" if before.captcha_box == "open" else ""
            with contextlib.suppress(PlaywrightError):
                no_known = no_first = adapter.given_back(page, before)
            with contextlib.suppress(PlaywrightError):
                adapter.before_his_turn(page)
            stood = _he_presses(page, adapter, sub, ctx, net, f"{ctx.row['company']} 已填好：请你{first}自己点{it}（等 {PERSON_WAIT // 60} 分钟）。窗口等看到结果才收起来", sent, arrived)
        else:
            press_through(page, sub)
    except PlaywrightError:  # it may have gone through all the same
        with contextlib.suppress(PlaywrightError):
            page.wait_for_timeout(3000)
            still_here(forms.snapshot(page, None))
        raise
    timing.mark("等确认页")
    deadline, code_done, waited_for_human, snap = time.time() + 30, False, False, None
    code_by_hand = False  # a person is typing the emailed code in the visible window
    mailed = False  # the link the site emailed has been opened
    calls, asked_at = 0, sent  # how often the person was called, and how much the page had sent by then
    stopped = False  # he said "stop" while a check stood there
    pressed_at, moves = time.time(), _moves(page) if his else 0
    while time.time() < deadline:
        try:
            page.wait_for_timeout(2000)
        except PlaywrightError as e:
            if code_by_hand:  # they may have clicked submit just before closing it
                raise Unconfirmed("点了提交但等你输验证码时窗口被关掉了，不确定有没有提交，请查邮箱确认") from e
            raise
        try:
            snap = forms.snapshot(page, None)
        except PlaywrightError:
            continue  # still navigating to the confirmation page; a failure here must not hide a real submission
        with contextlib.suppress(PlaywrightError):
            if not adapter.is_success(snap) and adapter.another_page(page):
                log.info("   还有一页没填，接着填")
                # a "Submit" with a survey behind it may have sent the application already
                ctx.submit_clicked = ctx.part_sent = ctx.part_sent or bool(re.match(r"(?i)submit|send", sub.get("text") or ""))
                return None
        if not mailed and not adapter.is_success(snap) and adapter.finish_by_mail(page, snap, ctx, since):
            mailed, deadline = True, time.time() + 30
            continue
        needs_code = adapter.email_code_needed(page, snap)
        ctx.code_active = ctx.code_active or needs_code
        if arrived(snap):
            coded, ctx.code_active = ctx.code_active, needs_code
            shot("submitted")  # the proof; after an emailed code too, once the page no longer asks for or shows one
            ctx.code_active = coded
            return Outcome("submitted", "提交成功（看到确认页面）", qa, shots, before.url if ctx.code_active else page.url)
        if his:  # a window of the site's own ("Are you sure?"), a line to correct: it doesn't go while he is at it. A new page counts from 0
            if (now := _moves(page)) > moves:
                deadline = max(deadline, time.time() + STILL_AT_IT)
            moves = now
        so_far, no = len(net.sent), ""
        if his and _unanswered(net, began):
            if time.time() - pressed_at < 120:
                deadline = max(deadline, time.time() + 10)
            continue
        if his:
            with contextlib.suppress(PlaywrightError):
                no = adapter.given_back(page, snap)
        if his and time.time() - pressed_at > BACK_AFTER and not needs_code and _is_back(adapter, snap, net, pressed, before, no) and not _still_sending(page):
            fresh = page.evaluate("() => !window.__jaPress")  # the site has drawn the form anew: its red words are about this press
            page.evaluate(_WATCH, words)
            # what he presses from here on counts, also while the files go in. A click made since the last look ("Accept" in the site's own window)
            # may have sent it: without this the count forgot it, and the job went back on the list
            busy = page.evaluate(_COUNT_ANEW) > moves
            no = "" if no == no_first else no
            red = bool(no) and (fresh or no != no_known) or any(e not in (before.errors if fresh else known) for e in snap.errors)
            # it went somewhere, and nobody says why the form is still here
            maybe = maybe or not red and bool(_went_out(net.sent[pressed:so_far])) and not adapter.kept_back(snap, net.sent[pressed:so_far]) \
                or busy and bool(_went_out(net.sent[so_far:]))
            shot("after-submit")
            if not _kept(before, snap):  # loaded anew: an empty form is not his to send
                if maybe:
                    raise Unconfirmed("你点了提交，网页发出过东西，后来表空了，不确定有没有交上：先查邮箱")
                raise Failed("你点了提交，网站把表退了回来，填好的内容也没了，申请没有交上：" + (no or "；".join(snap.errors[:3]))) if red else \
                    Blocked("网页重新载入了，填好的内容不在了，申请没有提交；这份要你本人点（我是真人、提交）")
            if (given_back := given_back + 1) > GIVEN_BACK:
                if maybe:
                    raise Unconfirmed("你点了几次提交，表一直还在，但网页发出过东西，不确定有没有交上：先查邮箱")
                raise Failed("你点了提交，网站几次都把表退了回来，申请没有交上" + (f"：{no or '；'.join(snap.errors[:3])}" if no or snap.errors else ""))
            # not when he only forgot the box: nothing was sent, and the old red words still stand there
            refused += red and bool(_went_out(net.sent[pressed:so_far])) and bool(re.search(r"(?i)resume|file type", no))
            pasted = refused > 1 and (fresh or not as_text) and _resume_as_text(page, adapter, ctx)
            if not pasted and (fresh or not as_text):  # the text still stands there: a file beside it would send both
                _files_again(page, adapter, ctx, qa)
            as_text = pasted or as_text and not fresh
            with contextlib.suppress(PlaywrightError):
                if fresh:  # in the same page nothing is lost: what is missing there he has taken out himself
                    _answers_again(page, adapter, ctx, qa, stood)
                adapter.before_his_turn(page)
            pressed, known, no_known, began = so_far, snap.errors, no, time.monotonic()
            try:
                seen = page.evaluate("() => window.__jaPress || null")
            except PlaywrightError:
                seen = None
            if seen is None or seen["sent"]:  # he has pressed it already, while the files went in
                pressed_at, deadline, waited_for_human = time.time(), time.time() + 30, False
                continue
            see = "网站不收简历文件，已经改成贴文字" if pasted else "看一眼红字" if red or snap.errors else "“我是真人”没勾上或者过期了，先点它" if snap.captcha_box == "open" else \
                "网页弹了小窗（声明、“确定吗”）就在小窗里点；没有小窗"
            stood = _he_presses(page, adapter, sub, ctx, net, f"{ctx.row['company']} 的表还在，不确定交上没有：网页上要是写着已经收到，别再点，直接关掉窗口；没写就再点一次{it}" if maybe else
                        f"{ctx.row['company']} 的表还在，没交上" + (f"（{(no or snap.errors[0])[:60]}）" if no or snap.errors else "") + f"：{see}，再点一次{it}", so_far, arrived, maybe, again=True, busy=busy)
            pressed_at, deadline, waited_for_human, moves = time.time(), time.time() + 30, False, _moves(page)
            timing.mark("等确认页")
            continue
        if snap.captcha and (not ctx.headed or _check_is_up(snap, his)):
            if not ctx.headed:
                shot("captcha")
                if adapter.may_have_sent:
                    raise Unconfirmed("点了提交以后一直停在真人检查，不确定申请有没有发出去：先查邮箱，没有确认信再自己投")
                raise Blocked("提交时出现人机验证（不会自动处理）：用 --headed 运行可以在窗口里自己完成，或手动投")
            if getattr(ctx, "person_turn", None) and person.was_away(ctx):
                asked_at = asked_at if waited_for_human else len(net.sent)
                waited_for_human = stopped = True
                break
            if not waited_for_human or getattr(ctx, "person_turn", None) is None and calls < 3:  # the site may ask once more
                # never solved by the agent: a person completes it in the visible window, then we continue
                shot("captcha")
                try:
                    person.take(page, ctx)
                except Blocked:
                    if adapter.is_success(forms.snapshot(page, None)):  # it went through while this window waited for its turn
                        continue
                    raise
                timing.mark("等本人点")
                calls, asked_at = calls + 1, len(net.sent)  # before the call: that takes a second or two, and he may be done with it by then
                _call_person(page, "出现人机验证：请在浏览器窗口里完成它（等待 5 分钟）")
                waited_for_human, deadline = True, max(deadline, time.time() + 300)
        elif waited_for_human and not needs_code and getattr(ctx, "person_turn", None):
            # Passed, the form goes out at once. A check that is only gone has changed its pictures or run out by itself (two minutes)
            own = accounts._registrable(urlsplit(page.url).netloc)
            if any(accounts._registrable(urlsplit(s.split(" ", 1)[1]).netloc) == own for s in _went_out(net.sent[asked_at:])):
                person.came()
                if not his:
                    person.leave(ctx)  # done with: the next window may come while this one waits for its confirmation
        if not needs_code and not snap.captcha and (no := adapter.turned_away()):
            shot("after-submit")
            raise Failed(f"点了提交，网站没有收下，申请没有交上：{no}")
        if not code_by_hand and needs_code:
            if code_done:  # red text too: the page may still be sending
                continue
            try:
                if waited_for_human:
                    raise Blocked("出现人机验证，需本人完成")
                timing.mark("等验证码")
                _fill_email_code(page, adapter, ctx, since, snap, before_ids, before.url, lines)
                code_done, deadline = True, time.time() + 60  # Nothing after 30 s; the site was slow
                timing.mark("等确认页")
            except (Blocked, Unconfirmed) as e:
                if not ctx.headed:
                    if isinstance(e, Unconfirmed):
                        raise
                    raise Blocked(f"{e}。用 --headed 运行可在窗口里自己填写，或手动投") from None
                log.warning("   %s", e)
                try:
                    person.take(page, ctx)
                except Blocked:
                    if isinstance(e, Unconfirmed):  # nobody is there to look, and it may be in: that must not be lost
                        raise e from None
                    raise
                _hand_over_code(page, _code_boxes(snap, before_ids), since, ctx)
                code_by_hand, deadline = True, time.time() + CODE_WAIT_SECONDS
    shot("after-submit")
    if code_by_hand:
        boxes = _code_boxes(snap, before_ids) if adapter.email_code_needed(page, snap) else []
        if not code_done and boxes and all(forms.is_empty(f) for f in boxes):
            raise Blocked(f"网站要本人输入邮箱验证码，{CODE_WAIT_SECONDS // 60} 分钟内没有输入，申请没有提交")
        raise Unconfirmed("点了提交但输过验证码后没看到成功提示，不确定有没有提交，请查邮箱确认")
    if code_done:
        _keep_code_page(page, ctx, snap, shots)
        said = f"（页面上的红字：{red}）" if (red := _red_text(snap)) else ""
        raise Unconfirmed(f"点了提交但填写验证码后没看到成功提示，请查邮箱确认{said}")
    if waited_for_human and (snap and _check_is_up(snap, his) or not _went_out(net.sent[asked_at:])):
        _shut(page)
        # since the check came up something has gone out all the same: a first round of pictures solved, or the last one just now
        maybe = maybe or adapter.may_have_sent or bool(_went_out(net.sent[asked_at:]))
        if his:  # he was there a moment ago, to press Submit: the next window comes
            why = "你点了提交，网站又弹出真人检查，" + ("你说了先停，窗口收起来了" if stopped else f"{PERSON_WAIT // 60} 分钟没等到它做完")
            raise Unconfirmed(f"{why}，不确定申请有没有发出去：先查邮箱，没有确认信再自己投") if maybe else \
                Blocked(f"{why}，申请没有提交；这份要你本人点（我是真人、提交）")
        person.nobody_came()
        if maybe:
            raise Unconfirmed("点了提交，真人检查 5 分钟内没有完成，不确定申请有没有发出去：先查邮箱，没有确认信再自己投")
        raise Blocked("人机验证 5 分钟内没有完成，申请没有提交，请手动投")
    # passed, and the form went out: no "nothing was sent" from here on
    late, longest = time.time() + LATE_SECONDS, time.time() + COVER_SECONDS
    while snap and not [e for e in snap.errors if e not in known] and time.time() < late:
        with contextlib.suppress(PlaywrightError):  # An employer's "Congratulations!" came in the 31st second
            snap = forms.snapshot(page, None)
            if arrived(snap):
                shot("submitted")
                return Outcome("submitted", "提交成功（看到确认页面）", qa, shots, page.url)
            covered = _still_sending(page)
            page.wait_for_timeout(2000)
            if covered and time.time() < longest:
                late = max(late, time.time() + 10)  # what comes after the cover gets a look too
    if snap and (new := [e for e in snap.errors if e not in known]):
        raise Failed("提交后页面报错：" + "；".join(new[:3]))
    # Paylocity leaves "Please accept the acknowledgement" in red under a box that is ticked and that its own program knows
    # to be ticked: red from before the click says nothing about the click
    overlays = f"（页面上的弹窗：{'、'.join(snap.frames)}）" if snap and snap.frames else ""
    overlays += f"（提交前就有的红字还在：{'；'.join(e[:120] for e in snap.errors[:2])}）" if snap and snap.errors else ""
    still_here(snap)
    raise Unconfirmed("点了提交但 30 秒内没看到成功提示，可能已经提交，请查邮箱确认" + overlays)


NEEDS_CLICK = ("表单里有“我是真人”的勾选框，只能你本人点，没有提交：用 --headed 运行，程序填好后会弹窗叫你，"
               "你在窗口里点一下，剩下的它接着做")
PERSON_WAIT = 300  # seconds a filled form waits for the person to tick the box


_TO_THE_BOX = """() => {
  const box = Array.from(document.querySelectorAll('iframe')).find((f) => /recaptcha|hcaptcha|turnstile|challenges\\.cloudflare/.test(f.src)
    && f.getBoundingClientRect().height >= 60 && !f.closest('.grecaptcha-badge'));
  if (box) box.scrollIntoView({block: 'center', behavior: 'instant'});
  return !!box;
}"""


def _call_person(page: Page, what: str, button: dict | None = None) -> None:
    """Bring the window forward and say so on the desktop (macOS): the person may be doing something else."""
    log.warning("   ⚠ %s", what)
    try:
        if not page.evaluate(_TO_THE_BOX) and button:  # always at the same place of the window: with many in a row the mouse can stay there
            page.evaluate("(id) => { const b = document.querySelector(`[data-ja-id=\"${id}\"]`); if (b) b.scrollIntoView({block: 'center', behavior: 'instant'}); }", button["id"])
        page.bring_to_front()
        if sys.platform == "darwin":
            bring_forward()
            if person.just_clicked():
                return
            subprocess.run(["osascript", "-e", "on run a", "-e", 'display notification (item 1 of a) with title "投递：要你点一下" sound name "Ping"',
                            "-e", "end run", what], capture_output=True, timeout=10)
    except (PlaywrightError, OSError, subprocess.SubprocessError):
        pass


def _person_ticks_box(page: Page, adapter: Adapter, ctx: ApplyContext, shot) -> None:
    """The form is filled and checked; its "I'm not a robot" box is the person's to tick, never ours."""
    if forms.snapshot(page, adapter.root).captcha_box != "open":
        return
    if not ctx.headed:
        shot("captcha")
        raise Blocked(NEEDS_CLICK)
    with person.turn(page, ctx):
        # Avature has the box on the page with the new password, long before the end: the window goes, and comes back for Submit
        then = "只点它：后面几页程序接着填，填完再叫你来点提交" if _his_to_send(adapter, ctx) else "只点它，提交由程序来"
        _call_person(page, f"{ctx.row['company']} 已填好，请在浏览器窗口里点“我是真人”（等 {PERSON_WAIT // 60} 分钟）。{then}")
        end = time.time() + PERSON_WAIT
        while time.time() < end:
            page.wait_for_timeout(400)
            try:
                if forms.snapshot(page, adapter.root).captcha_box != "open":
                    person.came()
                    return
            except PlaywrightError:
                break
            if person.was_away(ctx):
                raise Blocked(person.STOPPED)
        person.nobody_came()
    raise Blocked(f"{PERSON_WAIT // 60} 分钟内没有点“我是真人”，申请没有提交")


NEEDS_PERSON = "网站要确认你是真人，要你本人过一次验证：用 --headed 运行，程序会弹窗叫你，你过了它接着填"
def _person_passes_check(page: Page, adapter: Adapter, ctx: ApplyContext, shot) -> None:
    """A whole page asking to confirm a human. The person passes it in the visible window
    and the program goes on from the page behind it; it never clicks or disguises anything. A refusal is final."""
    if _refused(page):
        raise Blocked("网站拒绝访问（不会尝试绕过），请手动投")
    if not ctx.headed:
        shot("captcha")
        raise Walled(NEEDS_PERSON)
    if ctx.person_checks:
        raise Walled("你过了验证，网站还是不让进，请手动投")
    ctx.person_checks += 1
    timing.mark("等本人点")
    with person.turn(page, ctx):
        _call_person(page, f"{ctx.row['company']} 的网站要确认你是真人，请在浏览器窗口里过一下验证（等 {PERSON_WAIT // 60} 分钟）。过了以后程序接着填")
        end, snap = time.time() + PERSON_WAIT, None
        while time.time() < end:
            page.wait_for_timeout(500)
            try:
                if not (snap := forms.snapshot(page, None)).captcha:
                    person.came()
                    break
                if _refused(page):
                    raise Blocked("网站拒绝访问（不会尝试绕过），请手动投")
            except PlaywrightError:
                continue  # the page is changing to the one behind the check
            if person.was_away(ctx):
                raise Blocked(person.STOPPED)
        else:
            person.nobody_came()
            snap = None
    if snap is None:
        raise Walled(f"{PERSON_WAIT // 60} 分钟内没有过真人验证，没有投")
    page.wait_for_timeout(2500)
    if _refused(page):
        raise Walled("你过了验证，网站还是不让进，请手动投")
    if adapter.is_closed(snap):
        raise Skip("岗位已关闭或不再接受申请")
    adapter.after_check(page, ctx.row, ctx, forms.snapshot)
    _settle_pay(ctx)


def _applied_through(db_path: Path | None, url: str, own_id: str) -> str:
    """The id of another row for the job at this address that has already been applied to, or ''."""
    jid = rules.job_id(url)
    if db_path is None or jid == own_id:
        return ""
    with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        hit = conn.execute("SELECT id FROM jobs WHERE id = ? AND stage = 'applied'", (jid,)).fetchone()
    return hit[0] if hit else ""


def _settle_pay(ctx: ApplyContext) -> None:
    """Freeman's page is one big form, so nothing of its posting was kept: "Pay Rate: $25 per hour" is in the one on file.
    The last check settles it the same way (找岗位/final_check.py): both name one figure. Once more when a page behind a human check was read."""
    on_file = (getattr(ctx, "descriptions", None) or {}).get(dict(ctx.row).get("id")) or ""
    read = (getattr(ctx, "profile", None) or {}).get("posted_pay")
    pay = answers.posted_pay(on_file) if not read else answers.job_pay(ctx.posting, on_file) if answers.posted_pay(getattr(ctx, "posting", "") or "") == read else read
    if pay and pay != read:
        ctx.profile = {**ctx.profile, "posted_pay": pay}
    if read and (filed := answers.posted_pay(on_file)) and filed != read:
        log.info("   招聘网页和存的正文写的工资不一样（%s / %s），按 %s 填。网页上写的：%s", read["amount"], filed["amount"], pay["amount"], answers.pay_lines(ctx.posting)[:300])


def _until_form(page: Page, adapter: Adapter, most: int) -> None:
    """Wait until the page shows questions (or a Submit button) and their number has stayed the same for a while: Workday draws
    a step in one go, other sites may add the rest a second or two after the first box."""
    still = 0.8 if adapter.redraws_steps else 2.5
    end, last, since = time.monotonic() + most / 1000, 0, time.monotonic()
    while time.monotonic() < end:
        page.wait_for_timeout(100)
        try:
            snap = forms.snapshot(page, adapter.root)
        except PlaywrightError:
            continue  # still changing pages
        n = sum(1 for f in snap.fields if adapter.relevant(f)) or int(bool(adapter.submit_button(snap)))
        if n != last:
            last, since = n, time.monotonic()
        elif n and time.monotonic() - since >= still:
            return


def _site_was_down(page: Page, adapter: Adapter, ctx, e: Exception) -> Exception:
    """Whatever it looked like ("no form here"): the page it ended on is the site's own notice that it is out of order, so the job is put back
    and tried again some hours later (找岗位/manager.after_maintenance knows it by the first words). Never once Submit was pressed; after
    "Next" nobody knows what the site took, because on some that button sends the application."""
    if ctx.submit_clicked or ctx.part_sent or ctx.code_active or isinstance(e, (Walled, Unconfirmed)) or str(e).startswith("网站在维护") or not (said := site_down(page)):
        return e
    # "already applied" stays so, whatever else the page says; "closed" was read off a "503" page only where the number stands there
    if isinstance(e, Skip) and not (str(e).startswith("岗位已关闭") and re.search(r"\b50[234]\b", said)):
        return e
    if ctx.turned and not adapter.next_never_sends:
        return Unconfirmed(f"点了“下一页”，网站就打不开了（{said}）。有的网站这一下就是提交，请查邮箱确认")
    return Failed(f"网站在维护或者临时宕机（{said}），没有提交，过几个小时程序自己再试")


def _place(row, ctx) -> str:
    said = (getattr(ctx, "places", None) or {}).get(row["id"]) or ""
    if not said and "locations" in row.keys():
        said = "; ".join(json.loads(row["locations"] or "[]"))
    said = re.sub(r"(?is)<summary>.*?</summary>|<[^>]+>", "; ", said)  # three rows hold "<details><summary>16 locations</summary>Houston, TX<br>…"
    return " ".join(re.sub(r"(\s*;\s*)+", "; ", said).strip("; ").split())[:300]


def apply_job(session: BrowserSession, row, ctx: ApplyContext) -> Outcome:
    if ctx.mode == "submit" and (why := unreviewed_resume(ctx.profile, row)):
        return Outcome("blocked", why)
    ctx.base_profile = getattr(ctx, "base_profile", None) or ctx.profile
    ctx.profile = answers.job_profile(ctx.base_profile, row)  # one worker does many jobs: always start from the plain one
    if place := _place(row, ctx):
        ctx.profile = {**ctx.profile, "job_place": place}
    adapter = adapter_for(row["ats"], row["url"])
    page, site = session.new_page(), None
    forms.traffic(page)  # counts from the start what the page asks its server
    qa: list[dict] = []
    shots: list[str] = []
    ctx.workday_auth_attempts, ctx.row, ctx.qa = 0, row, qa
    ctx.workday_signin_tried = ctx.workday_account_created = ctx.workday_verified = False
    ctx.answer_cache, ctx.corrections, ctx.audit_rounds, ctx.seen, ctx.field_options = {}, {}, 0, [], {}
    ctx.audit_settled, ctx.submit_clicked, ctx.code_active, ctx.guest_tried = {}, False, False, False
    ctx.part_sent, ctx.sections, ctx.turned = False, set(), ""
    resume_pdf = ctx.resume_pdf = resolve_file(ctx.profile, row, "resume", "")
    ctx.dialog_upload, ctx.resume_step, ctx.posting, ctx.person_checks, ctx.started = False, False, "", 0, time.time()
    ctx.letter_sent, ctx.letter_inside, ctx.letter, ctx.unlisted, ctx.insists = False, False, None, set(), set()
    ctx.paper, ctx.paper_sent = None, ""
    ctx.checked, ctx.visited, ctx.binds, ctx.printed = reuse.load(ctx), [], [], {}

    def shot(tag: str) -> None:
        if ctx.code_active:
            return
        # a dry run of a job that was already submitted must not overwrite the real submission's screenshots
        path = ctx.shots_dir / f"{row['id']}{'-dry' if ctx.mode == 'dry_run' else ''}-{tag}.png"
        try:
            page.screenshot(path=str(path), full_page=True, mask=[page.locator(accounts.PASSWORD_BOXES)])
            shots.append(str(path))
        except PlaywrightError:
            pass

    try:
        adapter.open(page, row, ctx, forms.snapshot)
        if adapter.name == "generic" and (real := adapter_for(rules.detect_ats(page.url))).name != "generic":
            # the company's own page led to a system we know
            url = re.sub(r"/(apply|login)(/.*)?$", "", page.url.split("?")[0]) if real.name == "workday" else page.url
            if (other := _applied_through(ctx.db_path, url, row["id"])):
                raise Skip(f"这个岗位已经通过另一个链接投过（{other}），不重复投")
            if (reason := pause.why(pause.as_seen(row, real.name))):
                return Outcome("held", reason, qa, shots, page.url)
            log.info("   公司网站跳到了 %s，按它的方式填", real.name)
            site = _wait_for_site(page, url)
            adapter, row = real, {**dict(row), "url": url, "ats": real.name}
            ctx.row = row
            adapter.open(page, row, ctx, forms.snapshot)
        elif adapter.name == "generic":
            adapter = adapter_for("other", page.url)  # a company's own page can lead to Dayforce too
        if held := adapter.waits_for_yes(page):
            return _confirm_earlier(page, adapter, *held, ctx, qa, shots, shot)
        _settle_pay(ctx)
        last_sig, stuck, reloads, empty_waits, relooks, redrawn, rereads, left = None, 0, 0, 0, 0, "", 0, 0
        turns: Counter = Counter()  # how often each page was left, and sent
        thanked = False  # the page "Next" was pressed on had such words itself
        while True:  # Workday's "Something went wrong, refresh the page" can break a click mid-step: reload, go on
            try:
                for step in range(1, MAX_STEPS + 1):
                    timing.mark("读表单")
                    snap = forms.snapshot(page, adapter.root)
                    if "cookie" in snap.text.lower() and close_cookie_window(page):  # its boxes are not the application's
                        snap = forms.snapshot(page, adapter.root)
                    if getattr(ctx, "unwatched", False):
                        page.evaluate("t => { document.title = t }", f"程序在自动投 {row['company']}，不用管")
                    if reloads < 2 and adapter.recover(page, snap):
                        reloads += 1
                        continue
                    if snap.captcha and not snap.captcha_box:
                        _person_passes_check(page, adapter, ctx, shot)
                        continue
                    if snap.captcha and snap.captcha_box == "open" and ctx.mode == "submit" and not ctx.headed:
                        raise Blocked(NEEDS_CLICK)  # known before anything is filled
                    if any(f.get("codeField") for f in snap.fields):
                        ctx.code_active = True
                        raise Blocked("提交前已有验证码框，无法关联本次申请，请手动验证")
                    if not any(adapter.relevant(f) for f in snap.fields) and (when := adapter.already_applied(snap)) is not None:
                        raise Skip(already_applied_reason(when))  # only a page without a form can be an "already applied" notice
                    if adapter.is_closed(snap):
                        raise Skip("岗位已关闭或不再接受申请")
                    if adapter.name == "workday" and adapter.assessment(page):
                        raise Blocked(ASSESSMENT)
                    if last_sig and not thanked and _thanks(adapter, snap):
                        page.wait_for_timeout(4000)  # the next step's heading can come before its boxes
                        if _thanks(adapter, forms.snapshot(page, adapter.root)):  # "Next" was the last button: never apply here again unasked
                            raise Unconfirmed("点了“下一页”，网站接着就说谢谢申请，这份可能已经交上去了，请查邮箱确认")
                        continue
                    timing.mark("登录")
                    if adapter.handle_auth(page, snap, ctx):
                        continue
                    timing.mark("读表单")
                    fields = [f for f in snap.fields if adapter.relevant(f)]
                    # Tradeweb's pages 2 and 3 hold only ADD EDUCATION / ADD EXPERIENCE: one wait for boxes, then its entries
                    adds = not fields and bool(adapter.next_button(snap)) and adapter.only_adds(page)
                    if not fields and not adapter.submit_button(snap) and empty_waits < (1 if adds else 4):
                        # no fields yet: still loading (Workday after a refresh showed only a spinner and a Next button;
                        # clicking it saved My Information unfilled, with the parser's "Middle Name: <first name>")
                        empty_waits += 1  # single-page apps often render the form a few seconds after navigation
                        _until_form(page, adapter, 5000)
                        continue
                    if fields:
                        empty_waits = 0  # the wait allowance is per page
                    if adapter.name == "generic" and home_page(page.url) and not looks_like_application(fields):
                        # An employer's careers home page: the address went into "Join Our Talent Network", "Next" was the picture slider's
                        raise Failed("被网站带回了首页，没有进到申请表，什么都没填")
                    if not fields and not adapter.submit_button(snap) and not adapter.next_button(snap):
                        if _refused(page):  # An employer's own site: "403 Forbidden", said to be a missing form
                            raise Blocked("网站拒绝访问（不会尝试绕过），请手动投")
                        raise (Blocked if adapter.name == "generic" else Failed)("页面上没有找到申请表" + _MANUAL[adapter.name == "generic"])
                    if ctx.turned and (now_on := forms.page_signature(page)) and now_on != ctx.turned:
                        ctx.turned = ""
                    timing.mark("填")
                    if (fields or adds) and adapter.prepare(page, ctx):  # e.g. Workday: add missing experience / education entries
                        snap = forms.snapshot(page, adapter.root)
                    moved = False  # the page wasn't filled to its end: read it again, never press Next on it
                    if fields:
                        try:
                            moved = _fill_step(page, adapter, snap, row, ctx, resume_pdf, qa)
                        except Failed as e:
                            if "Timeout" not in str(e):
                                raise
                            # the page was still re-rendering (Workday autofill keeps redrawing for a few seconds): once more
                            log.info("   页面还在刷新，等 5 秒重填这一页（%s）", " ".join(str(e).split())[:300])
                            page.wait_for_timeout(5000)
                            moved = _fill_step(page, adapter, forms.snapshot(page, adapter.root), row, ctx, resume_pdf, qa)
                    if moved:
                        now_at = forms.page_signature(page)
                        redrawn, rereads = now_at, rereads + 1 if now_at == redrawn else 1
                        if rereads > 4:
                            raise Failed("网页一直在重画这一页，没有填完")
                        _until_form(page, adapter, 5000)
                        continue
                    timing.mark("读表单")
                    snap = forms.snapshot(page, adapter.root)
                    if fields and name_unlisted_school(page, snap, ctx):
                        snap = forms.snapshot(page, adapter.root)
                    if (fields or adds) and (problems := adapter.check(page, snap, ctx)):
                        adapter.prepare(page, ctx)  # one more round: add entries, fill what is still empty
                        if _fill_step(page, adapter, forms.snapshot(page, adapter.root), row, ctx, resume_pdf, qa):
                            rereads += 1
                            if rereads > 4:
                                raise Failed("网页一直在重画这一页，没有填完")
                            _until_form(page, adapter, 5000)
                            continue
                        snap = forms.snapshot(page, adapter.root)
                        if (problems := adapter.check(page, snap, ctx)):
                            raise Failed("经历没填全，没有提交：" + "；".join(problems))
                    elif fields:
                        # check() may have set something itself (Lever: "Current location" picked from its
                        # suggestions after the typed text was cleared): the required-field check reads the page now
                        snap = forms.snapshot(page, adapter.root)
                    shot(f"step{step}")
                    # what each field shows as we leave the page (incl. values the site pre-filled): the review check refers to them
                    ctx.seen.extend({"label": f.get("label"), "kind": f["kind"], "nth": f.get("nth", 0), "value": audit.shown(f), "required": f.get("required"),
                                     "note": f.get("note") or "", "options": f.get("options") or ctx.field_options.get((f.get("label"), f.get("nth", 0))) or []}
                                    for f in snap.fields if adapter.relevant(f) and f["kind"] != "file" and f.get("label"))
                    if fields and ctx.reviewer is not None:  # only a form the reviewer passes is kept
                        ctx.visited.append((forms.page_signature(page), [f for f in snap.fields if adapter.relevant(f)]))
                    nxt, sub = adapter.next_button(snap), adapter.submit_button(snap)
                    if nxt and not sub:
                        sig = (snap.url, getattr(adapter, "page_no", "") or tuple(f["label"] for f in snap.fields))  # Koch puts the error into the label: 20 rounds on one page
                        stuck = stuck + 1 if sig == last_sig else 0
                        turns[again := re.sub(r"\d+", "#", str(sig)) if snap.errors and not getattr(adapter, "page_no", "") else str(sig)] += 1  # "attempt 3 of 5"
                        if turns[again] > SAME_PAGE:
                            raise Failed(f"网页在几页之间来回转，同一页已经过了 {SAME_PAGE} 次：" + "；".join(snap.errors[:2]))
                        if stuck == 1:  # both: the page may mind the phone number and call another box empty, and there is no third try
                            _plain_phone(page, snap)
                            _plain_pay(page, snap, ctx)
                            _type_again(page, snap)
                        if stuck >= 2:
                            detail = snap.errors[:3] or [f"{x[:80]}（网页说是空的）" for x in _called_empty(snap)[:3]] or forms.missing_required(snap.fields)[:3]
                            raise Failed("点了下一步但一直停在同一页：" + "；".join(detail))
                        last_sig, thanked = sig, adapter.is_success(snap)
                        step_sig = forms.page_signature(page)
                        timing.mark("翻页")
                        ctx.binds += _binding_text(page, snap, ctx, adapter)
                        adapter.save(page, ctx)
                        ctx.turned = step_sig or "?"
                        press_through(page, nxt)
                        if not adapter.redraws_steps:
                            settle(page, 3000)
                            if page.url == snap.url and forms.page_signature(page) == step_sig and not forms.traffic(page).quiet(500):
                                forms.wait_until_moved(page, step_sig, snap.errors, 25)  # still saving
                        elif forms.wait_until_moved(page, step_sig, snap.errors):
                            forms.wait_until_left(page, step_sig, [f["id"] for f in snap.fields])
                            _until_form(page, adapter, 5000)
                        continue
                    if not sub and reloads < 2 and adapter.recover(page, forms.snapshot(page, adapter.root)):
                        reloads += 1  # Workday's "Something went wrong" page, shown right after filling
                        log.info("   页面出错，刷新后继续")
                        continue
                    if not sub and not nxt and relooks < 2:
                        # the page moved on while being filled:
                        # read it again, so the wait for a page that is still loading applies
                        relooks += 1
                        log.info("   没看到「下一步」或「提交」，页面可能还在加载，重新读这一页")
                        page.wait_for_timeout(3000)
                        continue
                    if not sub:
                        raise (Blocked if adapter.name == "generic" else Failed)("找不到「下一步」或「提交」按钮" + _MANUAL[adapter.name == "generic"])
                    missing = forms.missing_required([f for f in snap.fields if adapter.relevant(f)])
                    if missing:
                        raise Failed("这些必填项没填上：" + "；".join(missing[:5]))
                    timing.mark("提交前核对")
                    if (problems := adapter.check_before_submit(page, ctx)):
                        shot("before-submit")
                        raise Failed("提交前检查没通过，没有提交：" + "；".join(problems))
                    # before the two checks, which ask the model each time; page_no: the pages of one step (Avature)
                    turns[page_now := ("submit", snap.url, getattr(adapter, "page_no", "") or tuple(f["label"] for f in snap.fields))] += 1
                    if turns[page_now] > 2:
                        raise Failed("提交按钮点过了，又回到同一页，不再点")
                    adapter.resume_read(page)
                    ahead = None
                    if ctx.reviewer is not None:  # both checks read the same form: ask them at the same time
                        sheet = _sheet(page, adapter, ctx, qa)
                        ahead = sheet, _beside(lambda: ctx.reviewer(ctx.row, sheet))
                    checked = _final_audit(page, adapter, ctx, qa, shot)
                    _nothing_left_open(page, adapter, ctx, qa, shot)
                    if ctx.reviewer is not None:
                        timing.mark("总核对")
                        _review(page, adapter, ctx, qa, shot, ahead)
                    if ctx.mode != "submit":
                        shot("before-submit")
                        click = "；表单里有“我是真人”的勾选框，正式投时要你本人点" if snap.captcha_box == "open" else ""
                        return Outcome("dry_run", "已填完，停在提交前（试运行，没有提交）" + click, qa, shots, page.url)
                    if not _his_to_send(adapter, ctx):  # else he ticks the box and presses Submit in one go, further down
                        timing.mark("等本人点")
                        _person_ticks_box(page, adapter, ctx, shot)
                    timing.mark("排队交")
                    with _code_turn(page, adapter, ctx):
                        _still_filled(page, adapter, ctx, checked, shot)
                        _nothing_left_open(page, adapter, ctx, qa, shot)
                        if (sent := _submit(page, adapter, sub, ctx, qa, shots, shot)) is not None:
                            return sent
                raise Failed(f"超过 {MAX_STEPS} 步还没到提交页")
            except PlaywrightError as e:
                if not ctx.submit_clicked and left < 3 and "Execution context was destroyed" in str(e):
                    left += 1  # the next page came while this one was being read again: an employer answers "Continue" late
                    settle(page, 2500)
                    continue
                # never reload and fill again once submit was clicked: that would be a second application
                if not ctx.submit_clicked and reloads < 2 \
                        and adapter.recover(page, forms.snapshot(page, adapter.root)):
                    reloads += 1
                    log.info("   页面出错，刷新后继续")
                    continue
                raise
    except (Skip, Blocked, Failed, Unconfirmed) as e:
        shot("end")
        e = _site_was_down(page, adapter, ctx, e)
        if (dump := os.environ.get("JOBAGENT_DEBUG_DIR")) and not ctx.code_active:  # the page we got stuck on, on this computer only
            with contextlib.suppress(PlaywrightError, OSError):
                Path(dump, f"{row['id']}-end.html").write_text(accounts.page_source(page, ctx.credentials, *accounts.spare_passwords()), encoding="utf-8")
        status = {Skip: "skip", Blocked: "blocked", Walled: "blocked", Stalled: "retry", Failed: "failed", Unconfirmed: "unconfirmed"}[type(e)]
        if ctx.part_sent and status != "unconfirmed":
            status, e = "unconfirmed", f"前面一页的「Submit」已经点过，申请可能已经交了，请查邮箱确认；后面这一页没填完：{e}"
        return Outcome(status, str(e), qa, shots, row["url"] if ctx.code_active else page.url, isinstance(e, Walled))
    except PlaywrightError as e:
        if ctx.code_active:
            return Outcome("unconfirmed", "点了提交但验证时浏览器操作中断，请查邮箱确认", qa, shots, row["url"])
        shot("error")
        _keep_broken(row["id"], e)
        msg = f"浏览器操作出错：{str(e).splitlines()[0][:200] if str(e) else ''}"
        if ctx.submit_clicked:  # not "failed": the application may be in, so it must not be applied to again
            return Outcome("unconfirmed", AFTER_CLICK.format(error=msg), qa, shots, page.url)
        why, crashed = timing.given_up(), "crash" in str(e).lower()
        if not why and not crashed and (down := _site_was_down(page, adapter, ctx, e)) is not e:  # waited for a button on the site's "503" page
            return Outcome("unconfirmed" if isinstance(down, Unconfirmed) else "failed", str(down), qa, shots, page.url)
        if ctx.turned and (why or crashed or "has been closed" in str(e)) and not adapter.next_never_sends:
            # some sites have "Next" on the button that sends it. The page froze after that press and nobody saw what
            # came: filled once more, in this very run or later, it could be a second application
            return Outcome("unconfirmed", "点了“下一页”，网页就卡死了，没看到后面是什么。有的网站这一下就是提交，请查邮箱确认", qa, shots, row["url"])
        if why:  # ended by browser._end_stuck_pages; nothing was sent
            return Outcome("failed", f"{why}，先放下", qa, shots, row["url"])
        if crashed:  # the page itself broke down, or was ended for that (browser._end_stuck_pages): once more
            return Outcome("retry", "网页自己卡死了，已断开", qa, shots, row["url"])
        return Outcome("failed", msg, qa, shots, page.url)
    except Exception as e:  # LLM/API/anything else: fail this job, keep the batch going
        if ctx.code_active:
            return Outcome("unconfirmed", "点了提交但邮箱验证中断，请查邮箱确认", qa, shots, row["url"])
        shot("error")
        msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"
        if ctx.submit_clicked:  # never "retry" (requeued in this same run) after the click
            log.exception("处理 %s 时出错（已点提交）", row["id"])
            return Outcome("unconfirmed", AFTER_CLICK.format(error=msg), qa, shots, page.url)
        if why := timing.given_up():
            return Outcome("failed", f"{why}，先放下", qa, shots, row["url"])
        if isinstance(e, (RateLimitError, Throttled)):
            return Outcome("retry", f"API 限流，稍后重试：{msg}", qa, shots, page.url)  # nothing was submitted
        log.exception("处理 %s 时出错", row["id"])
        return Outcome("failed", msg, qa, shots, page.url)
    finally:
        if site:
            site.release()
        page.close()


def _record(db: DB, row, out: Outcome, mode: str) -> None:
    db.add_attempt(row["id"], mode, out.status, out.reason, out.answers, out.screenshots, out.url)
    if mode == "submit" and out.status != "retry":
        db.update(row["id"], stage=STAGE[out.status], reason=out.reason)
        pipeline.unpin(db, row["id"])  # a pin is for one real attempt
        history.append(config.APPLICATIONS_CSV, [{
            "申请时间": history.now_str(), "公司名称": row["company"], "岗位名称": row["title"],
            "类别": csv_category(row["category"] or ""), "使用简历": row["resume"] or "", "申请链接": row["url"],
            "来源": pipeline.SOURCE_LABEL.get(row["source"], row["source"]), "状态": CSV_STATUS[out.status],
            "失败原因": "" if out.status == "submitted" else out.reason,
        }])
    db.commit()


def recover_interrupted(db: DB, ours: dict | None = None) -> list[tuple[object, Outcome]]:
    """Jobs whose latest attempt is still a "submitting" marker: an earlier run died between the submit click and
    _record. The click may have gone through, so each is recorded as unconfirmed (manual list, applications.csv)
    instead of staying in the queue. A job claimed by someone else is left alone: another run is submitting it right now.
    `ours`: the jobs this run has claimed already."""
    out = []
    for a in db.latest_attempts(SUBMITTING):
        if (held := shared.Held([]) if a["job_id"] in (ours or {}) else shared.hold("job-" + a["job_id"])) is None:
            continue
        try:
            if any(b["id"] == a["id"] for b in db.latest_attempts(SUBMITTING)):  # still: it may have ended just now
                out += _settle_interrupted(db, a)
        finally:
            held.release()
    return out


def _settle_interrupted(db: DB, a) -> list[tuple[object, Outcome]]:
    if (row := db.get(a["job_id"])) is None:
        return []
    o = Outcome("unconfirmed", INTERRUPTED.format(at=a["at"][:16].replace("T", " ")),
                json.loads(a["answers"] or "[]"), json.loads(a["screenshots"] or "[]"), a["final_url"] or "")
    if row["stage"] in ("applied", "skip", "done"):  # settled by hand (jobagent mark): only close the marker
        db.add_attempt(row["id"], a["mode"], o.status, o.reason, o.answers, o.screenshots, o.url)
        db.commit()
        return []
    _record(db, row, o, a["mode"])
    log.warning("   %s %s — %s：%s", LABEL[o.status], row["company"], row["title"][:50], o.reason)
    return [(row, o)]


def candidates(db: DB, ids: list[str] | None) -> list:
    if ids:
        rows = [db.get(i) for i in ids]
        missing = [i for i, r in zip(ids, rows) if r is None]
        if missing:
            raise SystemExit(f"找不到岗位：{', '.join(missing)}")
    else:
        hist = history.load(config.APPLICATIONS_CSV)
        max_failures = config.settings()["applying"]["max_failures"]
        max_age, now, pins = config.settings().get("max_age_days"), time.time(), pipeline.pinned(db)
        rows = [r for r in db.rows("stage = 'eligible' AND active = 1")
                if not hist.blocking_status(r["url"], r["company"], r["title"], max_failures)
                and (r["id"] in pins or not too_old(r["date_posted"], max_age, now))]
    keep = []
    for r in rows:  # the blocklist holds even for jobs named on the command line
        if (reason := blocked_company(r["company"], config.settings().get("blocked_companies"))):
            log.warning("跳过 %s — %s：%s", r["company"], r["title"], reason)
        else:
            keep.append(r)
    return keep


SCREEN_POLL_SECONDS = 30  # while older jobs are screened in the background, how often to look for newly passed ones


def _workday_site(url: str) -> str:
    """The employer's own Workday: one account and one draft there, whatever the company is called on our list."""
    p = urlsplit(url or "")
    host, path = (p.hostname or "").lower(), [x for x in p.path.split("/") if x]
    if host.endswith(".myworkdayjobs.com"):
        return host.split(".")[0]
    if host.endswith(".myworkdaysite.com") and "recruiting" in path[:-1]:
        return path[path.index("recruiting") + 1].lower()
    return ""


def _url(row) -> str:
    return row["url"] if "url" in row.keys() else ""


def claim(row) -> shared.Held | None:
    """What an application keeps to itself while it is worked on, against every other run: the job, the employer, its
    Workday, and a place on the recruiting system (site_pace). None: not now."""
    site = _workday_site(_url(row))
    held = shared.hold("job-" + row["id"], "company-" + (_Dispatcher._key(row) or row["id"]), *(["workday-" + site] if site else []))
    if held is None or (visit := site_pace.enter(_url(row))) is None:
        if held:
            held.release()
        return None
    return shared.Both(held, visit)


def _wait_for_site(page: Page, url: str):
    """A company's page led to its Workday: wait for the same things there. Whoever is there never waits for us."""
    if not (site := _workday_site(url)):
        return None
    end = time.time() + 1800
    while (held := shared.hold("workday-" + site)) is None or (visit := site_pace.enter(url)) is None:
        if held:
            held.release()
        if (until := site_pace.resting(url)) or time.time() > end:
            raise Blocked(f"这个招聘系统{f'在休息，{until} 以后' if until else '一直有别的申请在填，过后'}再试，没有提交")
        page.wait_for_timeout(2000)
    return shared.Both(held, visit)


def left_alone(row) -> str:
    """Why nobody opens this job for now, or ''."""
    if not _url(row):
        return ""
    if (why := pause.why(row)):
        return why
    until = site_pace.resting(_url(row))
    return f"{site_pace.system(_url(row))} 要休息到 {until}，之后再试；这个岗位没有打开，状态不变" if until else ""


class _Dispatcher:
    """Hands jobs to workers. Never two jobs at the same company at once (Workday sessions, emailed codes), in this run or
    any other, and never more in flight than submissions still needed, so a batch can't overshoot its target.
    `held`: claims the caller already has, by job id. `still(row)`: asked once the job is ours; False drops it."""

    def __init__(self, rows: list, target: int, max_attempts: int, low_water: int, held: dict | None = None, still=None):
        self.held, self.still = dict(held or {}), still
        self.theirs = set(self.held)  # the caller lets go of these itself, once it has written the result down too
        self.leave: dict[str, str] = {}  # job → why its recruiting system is left alone for now
        self.queue, self.target, self.max_attempts, self.low_water = list(rows), target, max_attempts, low_water
        self.in_flight = self.succeeded = self.attempts = 0
        self.busy: set[str] = set()
        self.retries: dict[str, int] = {}
        self.exhausted = self.stopped = False
        self.cv = threading.Condition()

    @staticmethod
    def _key(row) -> str:
        return re.sub(r"[^a-z0-9]+", "", row["company"].lower())

    def _finished(self) -> bool:
        idle = self.in_flight == 0
        return self.succeeded >= self.target or (self.attempts >= self.max_attempts and idle) or \
            (self.exhausted and not self.queue and idle)

    def take(self):
        with self.cv:
            while not self.stopped:
                if self.succeeded + self.in_flight < self.target and self.attempts < self.max_attempts:
                    for r in list(self.queue):
                        if (why := left_alone(r)):
                            self.leave[r["id"]] = why  # handed out only to be reported as "held": it isn't opened
                        elif self._key(r) in self.busy or not self._claim(r):
                            continue
                        self.queue.remove(r)
                        if not why and self.still and not self.still(r):  # submitted or taken since this run was planned
                            self.release(r)
                            continue
                        self.busy.add(self._key(r))
                        self.in_flight += 1
                        self.attempts += 1
                        return r
                if self._finished():
                    self.stopped = True
                    self.cv.notify_all()
                    break
                self.cv.wait(timeout=1.0)
            return None

    def _claim(self, row) -> bool:
        if row["id"] not in self.held and (held := claim(row)):
            self.held[row["id"]] = held
        return row["id"] in self.held

    def release(self, row=None) -> None:
        """Only after the outcome is recorded: until then the job's marker looks like an interrupted submission."""
        for jid in [row["id"]] if row is not None else list(self.held):
            if jid not in self.theirs and (held := self.held.pop(jid, None)):
                held.release()

    def may_retry(self, row) -> bool:
        with self.cv:
            n = self.retries.get(row["id"], 0)
            if n >= 2:
                return False
            self.retries[row["id"]] = n + 1
            return True

    def done(self, row, success: bool, requeue: bool = False, free: bool = False) -> None:
        with self.cv:
            self.busy.discard(self._key(row))
            self.in_flight -= 1
            self.succeeded += int(success)
            if requeue:  # transient failure: back of the queue, and it doesn't use up an attempt
                self.queue.append(row)
            if requeue or free:
                self.attempts -= 1
            self.stopped = self.stopped or self._finished()
            self.cv.notify_all()

    def add(self, rows: list) -> None:
        with self.cv:
            self.queue.extend(rows)
            self.cv.notify_all()

    def wants_more(self) -> bool:
        with self.cv:
            return not self.stopped and not self.exhausted and len(self.queue) <= self.low_water

    def no_more(self) -> None:
        with self.cv:
            self.exhausted = True
            self.stopped = self.stopped or self._finished()
            self.cv.notify_all()


class AlreadyRunning(RuntimeError):
    """Another `jobagent apply` / `daily` holds the browser profiles."""


# Trial runs and submissions don't wait for each other: each has its own lock files (one per program that may run at the
# same time) and browser folders.
LANES = {"submit": (("apply.lock", *(f"apply-{n}.lock" for n in range(2, 13))), "browser-profile"), "trial": (("apply-trial.lock",), "browser-profile-trial")}


def lane_of(mode: str) -> str:
    return "submit" if mode == "submit" else "trial"


@contextmanager
def _apply_lock(lane: str = "submit"):
    """Four submitting programs at a time, six more while the person is there to click, two started by name with nobody at the window, and one
    trial run. What they work on is kept apart by claim()."""
    for name in LANES[lane][0]:
        f = (config.DATA_DIR / name).open("w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            f.close()
    else:
        raise AlreadyRunning(f"另一个{'投递' if lane == 'submit' else '试填'}任务正在运行，这次没有{'投递' if lane == 'submit' else '试填'}") from None
    try:
        yield
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


@contextmanager
def _browser_folder(lane: str):
    """The lane's first browser folder that nobody has open: two browsers on one folder break each other."""
    n = 0
    while (held := shared.hold(name := LANES[lane][1] + (f"-{n}" if n else ""))) is None:
        n += 1
    try:
        yield config.DATA_DIR / name
    finally:
        held.release()


def run_apply(db: DB, mode: str, target: int | None = None, ids: list[str] | None = None,
              headless: bool | None = None, allow_accounts: bool = False, workers: int | None = None,
              llm: LLM | None = None, screening: threading.Thread | None = None, reviewer=None, held: dict | None = None,
              still=None, on_result=None, attended: bool = True, descriptions: dict | None = None,
              places: dict | None = None) -> list[tuple[object, Outcome]]:
    """Apply until `target` jobs are submitted (or filled, in dry-run), with parallel browser workers.
    Failures are skipped and land on the manual-apply list; the queue is topped up by screening more jobs.
    `screening` is a background screen of older jobs (pipeline.BacklogScreen): while it runs, the queue is topped up
    with what it has passed so far instead of screening here.
    `reviewer(row, sheet)` returns the problems it sees in a finished form (see _sheet); it runs in a worker thread, and so
    does `still(row)`: is this job still wanted, now that its turn has come?
    `held`: the caller's own claims on the jobs, by id (claim(row)). The caller releases them.
    `on_result(row, outcome)` hears about each job as soon as it is done, in the caller's thread.
    `attended=False`: a visible window with nobody at it. A CAPTCHA ends the job there as it does without a window.
    `descriptions`: job id → its description, for the pay it states when the employer's page can't be read for it.
    `places`: job id → where the job is; without it, what the job list said."""
    with _apply_lock(lane_of(mode)):
        return _run_apply(db, mode, target, ids, headless, allow_accounts, workers, llm, screening, reviewer, held, still,
                          on_result, attended, descriptions, places)


def _run_apply(db: DB, mode: str, target: int | None, ids: list[str] | None, headless: bool | None,
               allow_accounts: bool, workers: int | None, llm: LLM | None = None,
               screening: threading.Thread | None = None, reviewer=None, claims: dict | None = None, still=None,
               on_result=None, attended: bool = True, descriptions: dict | None = None,
               places: dict | None = None) -> list[tuple[object, Outcome]]:
    cfg = config.settings()["applying"]
    target = target or (len(ids) if ids else cfg.get("batch_size", 20))
    workers = max(1, min(workers or cfg.get("workers", 4), target))
    headless = cfg.get("headless", True) if headless is None else headless
    unsupported, let_in = set(cfg.get("unsupported") or []), set(cfg.get("allowed_sites") or [])
    held = [forms.norm(c) for c in cfg.get("hold_companies") or []]
    profile = config.profile()
    llm = llm or LLM(rps=config.settings()["screening"].get("llm_rps", 1.0))
    mailbox = Mailbox.from_env(profile["contact"]["email"])
    credentials = read_credentials(config.ROOT / "credentials.txt")
    shots_dir = config.DATA_DIR / "screenshots" / datetime.now().strftime("%Y-%m-%d")
    shots_dir.mkdir(parents=True, exist_ok=True)

    results: list[tuple[object, Outcome]] = recover_interrupted(db, claims)
    seen: set[str] = {r["id"] for r, _ in results}  # not even when named on the command line: check the inbox first
    if not ids:
        try:
            pipeline.score_fit(db, llm)  # the queue is ordered by fit, so rate jobs screened before scores existed
        except Exception as e:  # unrated jobs just go after rated ones
            log.warning("打匹配分失败：%s", e)

    def intake(rows: list) -> list:
        """Unsupported systems go straight to the manual list; the rest are returned for the workers."""
        keep = []
        for r in rows:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            if r["ats"] in unsupported and (urlsplit(r["url"]).hostname or "") not in let_in and not ids:
                out = Outcome("blocked", f"{r['ats']} 需要账号登录、邮箱验证码或不允许自动化访问，请手动投")
                _record(db, r, out, mode)
                results.append((r, out))
            elif not ids and any(forms.norm(r["company"]).startswith(h) for h in held):
                out = Outcome("blocked", "你在 agent 之外已经投过这家公司（settings.yaml 的 hold_companies），"
                                         "为避免重复投递没有自动投，请确认后再决定")
                _record(db, r, out, mode)
                results.append((r, out))
            else:
                keep.append(r)
        return pipeline.queue_order(db, keep)

    dispatcher = _Dispatcher(intake(candidates(db, ids)), target, cfg.get("max_attempts_per_batch", target * 4), workers,
                             claims, still)
    if ids:
        dispatcher.no_more()
    out_q: queue.Queue = queue.Queue()

    leads = {r["id"]: pause.leads_to(db, r["id"]) for r in dispatcher.queue if r["ats"] in ("", "other", None)}

    def worker(i: int) -> None:
        ctx = ApplyContext(llm=llm, profile=profile, mode=mode, mailbox=mailbox, credentials=credentials,
                           shots_dir=shots_dir, headed=not headless and attended, unwatched=not headless and not attended,
                           he_submits=not headless and attended and mode == "submit", db_path=db.path, reviewer=reviewer,
                           accounts_in_dry_run=allow_accounts or bool(cfg.get("accounts_in_dry_run", False)), descriptions=descriptions or {},
                           places=places or {})
        try:
            with _browser_folder(lane_of(mode)) as folder, BrowserSession(folder, headless=headless, behind=not attended) as session:
                while (row := dispatcher.take()) is not None:
                    if (reason := dispatcher.leave.pop(row["id"], "") or pause.why(pause.as_seen(row, leads.get(row["id"], "")))):  # the system is being left alone: not opened, not recorded
                        dispatcher.done(row, False, free=True)
                        out_q.put((row, Outcome("held", reason), False))
                        continue
                    log.info("→ [w%d] %s — %s（%s，%s 简历）", i + 1, row["company"], row["title"], row["ats"], row["resume"])
                    timing.start(row, mode)
                    out = apply_job(session, row, ctx)
                    out.turned = bool(ctx.turned)
                    met = rules.detect_ats(out.url) if out.url and row["ats"] in ("", "other", None) else ""
                    seen_as = pause.as_seen(row, "" if met == "other" else met)
                    if out.wall:
                        if (stop := pause.hit(seen_as)):
                            out.reason += f"；这个系统连着 {pause.IN_A_ROW} 家这样，其余岗位先停到 {stop:%H:%M}"
                    elif out.answers or out.status in ("submitted", "dry_run", "skip"):
                        pause.opened(seen_as)
                    timing.stop(out.status, out.reason)
                    requeue = out.status == "retry" and dispatcher.may_retry(row)
                    dispatcher.done(row, out.status in ("submitted", "dry_run"), requeue=requeue)
                    out_q.put((row, out, requeue))
        except Exception:
            log.exception("worker %d 崩溃", i + 1)

    threads = [threading.Thread(target=worker, args=(i,), name=f"apply-{i + 1}", daemon=True) for i in range(workers)]
    for t in threads:
        t.start()

    def drain(block: bool) -> bool:
        try:
            row, out, requeued = out_q.get(timeout=2 if block else 0)
        except queue.Empty:
            return False
        if out.status == "retry" and not requeued:
            out = Outcome("failed", out.reason, out.answers, out.screenshots, out.url, turned=out.turned)  # retried enough
        if out.status != "held":
            _record(db, row, out, mode)
        if not requeued:  # a job that is tried again keeps its claim
            dispatcher.release(row)
        log.info("   %s %s — %s：%s", LABEL[out.status], row["company"], row["title"][:50], out.reason)
        if not requeued:
            results.append((row, out))
            if on_result:
                on_result(row, out)
        return True

    refills, polled = 0, 0.0
    while any(t.is_alive() for t in threads):
        if drain(block=True):
            continue
        if dispatcher.wants_more():
            if screening is not None and screening.is_alive():
                if time.monotonic() - polled >= SCREEN_POLL_SECONDS:  # take what the background screen has passed
                    polled = time.monotonic()
                    if more := intake(candidates(db, None)):
                        log.info("后台筛选又通过 %d 个岗位，加入队列", len(more))
                        dispatcher.add(more)
            elif refills < cfg.get("max_refills", 6):
                refills += 1
                log.info("待投岗位快用完了，再筛选一批新岗位……")
                pipeline.screen_pending(db, llm=llm)
                more = intake(candidates(db, None))
                dispatcher.add(more) if more else dispatcher.no_more()
            else:
                dispatcher.no_more()
    while drain(block=False):
        pass
    dispatcher.release()  # a worker whose browser didn't start leaves its job claimed
    if llm.usage:
        log.info("LLM 调用：%s", "，".join(f"{m} {n} 次" for m, n in llm.usage.most_common()))
    return results


def write_review(results: list, mode: str) -> Path:
    """Append this run to reviews/YYYY-MM-DD.md: summary table plus every answer given, with screenshots."""
    day = datetime.now().strftime("%Y-%m-%d")
    out_dir = config.ROOT / "reviews"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"{day}.md"
    rel = lambda p: os.path.relpath(p, out_dir)  # noqa: E731
    cell = lambda s: str(s or "").replace("|", "\\|").replace("\n", " ")  # noqa: E731
    mode_label = "真实投递" if mode == "submit" else "试运行（不提交）"

    lines = [f"## {datetime.now():%H:%M} · {mode_label} · {len(results)} 个岗位", "",
             "| # | 结果 | 公司 | 岗位 | 系统 | 说明 |", "|---|---|---|---|---|---|"]
    for i, (row, o) in enumerate(results, 1):
        lines.append(f"| {i} | {LABEL[o.status]} | {cell(row['company'])} | [{cell(row['title'])}]({row['url']}) "
                     f"| {row['ats']} | {cell(o.reason)} |")
    for i, (row, o) in enumerate(results, 1):
        if not o.answers and not o.screenshots:
            continue
        lines += ["", f"### {i}. {row['company']} — {row['title']}", "",
                  f"{LABEL[o.status]} · {o.reason} · 简历 {resume_match.label(row['resume'])} · ID `{row['id']}`", ""]
        if o.screenshots:
            lines.append("截图：" + " · ".join(f"[{Path(p).stem.split('-', 1)[-1]}]({rel(p)})" for p in o.screenshots))
            lines.append("")
        if o.answers:
            lines += ["| 题目 | 填写 | 依据 | 问题 |", "|---|---|---|---|"]
            lines += [f"| {cell(a['label'][:90])} | {cell(a['value'][:120])} | {a['basis']} | {cell(a.get('error') or '')} |"
                      for a in o.answers]
    header = "" if path.exists() else f"# 投递记录 {day}\n\n"
    sep = "\n---\n\n" if path.exists() else ""
    with path.open("a", encoding="utf-8") as f:
        f.write(header + sep + "\n".join(lines) + "\n")
    return path
