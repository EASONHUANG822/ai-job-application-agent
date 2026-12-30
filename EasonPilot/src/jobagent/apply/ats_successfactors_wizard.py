"""SuccessFactors' newer application (ats_successfactors.py leads to it): numbered steps instead of one long page.

Getting Started (the resume), Profile Information, then what the employer wants (Work Experience, Education, Job-Specific
Information, Additional Information), and Review, which reads every answer back and holds the button that sends the application.
"Next" stays grey until the step has all it requires. A draft is kept: a second visit finds the answers of the first."""
from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from . import forms, ui5
from .adapters import Failed, caption, entry_problems, resume_targets, settle
from .forms import Snapshot

log = logging.getLogger("jobagent")

READ_SECONDS = 60  # the site reads the resume before it lets one go on
_SEND = re.compile(r"(?i)^(submit( (my |your |the )?application)?|send( (my|your))? application|apply( now)?)$")


# the window "Success" that opens over Review, whose "Apply" stays where it was: read from the page's own closed windows
_SENT = re.compile(r"(?i)\byour application for .{1,250}? has been submitted\b")


def sent(snap: Snapshot) -> bool:
    return bool(_SENT.search(snap.wizard.get("said") or ""))


def _button(snap: Snapshot, what: re.Pattern) -> dict | None:
    return next((b for b in snap.buttons if b.get("ui5") and what.match(caption(b))), None)


def last(snap: Snapshot) -> bool:
    return snap.wizard["at"] == snap.wizard["of"]


def next_button(snap: Snapshot) -> dict | None:
    b = None if last(snap) else _button(snap, re.compile(r"(?i)^next$"))
    return None if b is None or b["disabled"] else b


def submit_button(snap: Snapshot) -> dict | None:
    """Only on the last step: a button called "Apply" or "Submit" anywhere else is none of ours to press."""
    return _button(snap, _SEND) if last(snap) else None


def back_button(snap: Snapshot) -> dict | None:
    """Review has none, but an "Edit" beside each step: the one of the step right before it."""
    if last(snap):
        return next((b for b in reversed(snap.buttons) if b.get("ui5") and caption(b).lower() == "edit"), None)
    return _button(snap, re.compile(r"(?i)^previous$"))


def _once(ctx, what: str) -> bool:
    """True the first time in this application. One worker does many jobs with the same ctx."""
    job, done = getattr(ctx, "_sf_wizard", ("", set()))
    if job != ctx.row["id"]:
        done = set()
    ctx._sf_wizard = (ctx.row["id"], done | {what})
    return what not in done


def prepare(page: Page, snap: Snapshot, ctx, root: str) -> bool:
    changed = ui5.open_details(page)
    if snap.wizard["at"] == 1:
        return _resume(page, snap, ctx, root) or changed
    return _rows(page, snap, ctx) or changed


def _resume(page: Page, snap: Snapshot, ctx, root: str) -> bool:
    box = next((f for f in snap.fields if f["kind"] == "file"), None)
    if box is None or getattr(ctx, "resume_pdf", None) is None or not _once(ctx, "resume"):
        return False
    # also when a draft has one: maybe another resume under the same name
    if err := forms.fill_field(page, box, "resume", lambda v: ctx.resume_pdf):
        raise Failed(f"简历没传上去：{err}")
    ctx.qa.append({"label": box["label"], "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0})
    for _ in range(READ_SECONDS):
        if next_button(forms.snapshot(page, root)):
            break
        page.wait_for_timeout(1000)
    settle(page, 500)
    log.info("   先传了简历，网站按它填了一遍，再逐格改对")
    return True


_STEP_WORDS = {"work", "employment", "experience", "job", "jobs", "career", "history", "professional", "previous", "prior", "past", "current", "recent", "relevant"}


def _names_the_employer(step: str, company: str) -> bool:
    """The step's title begins with the employer's own name: "Work Experience" and "Previous Employment" don't, nor do they at Work & Co or Current."""
    names = [w for w in re.findall(r"[a-z0-9]+", (company or "").lower()) if w not in ("the", "inc", "llc", "corp", "corporation", "company", "co")][:2]
    words = [w for w in re.findall(r"[a-z0-9]+", (step or "").lower()) if w != "the"]
    return not set(names) <= _STEP_WORDS and words[:len(names)] == names and len(words) > len(names)


def about_this_employer(title: str, company: str) -> bool:
    """A list for the jobs one has had at this very employer: "Snohomish County PUD Work Experience", "Work Experience with Precision / Grey Wolf
    or Affiliates", "Previous employment with us". Not "Work Experience with other employers"."""
    if _names_the_employer(title, company):
        return True
    if not (said := re.search(r"(?i)\b(?:with|at|for|by)\s+(?:the\s+)?(\S.*)", title or "")):
        return False
    if re.match(r"(?i)((our|this) (company|organi[sz]ation|employer)\b|(us|company)\s*($|[/(,:]|(or|and)\b))", said[1]):  # not "with US companies"
        return True
    names = [w for w in re.findall(r"[a-z0-9]+", (company or "").lower()) if w != "the"][:1]
    words = re.findall(r"[a-z0-9]+", said[1].lower())
    return bool(names) and names[0] not in _STEP_WORDS and words[:1] == names and not {"employer", "employers", "companies"} & set(words[1:2])


def had_a_job_here(ctx) -> bool:
    from ..resume import structured
    jobs = (structured(ctx.row["resume"]) or {}).get("experience") or []
    return any(_names_the_employer(f"{j.get('company') or ''} job", ctx.row["company"]) for j in jobs)


def _only_this_employer(page: Page, snap: Snapshot, ctx) -> bool:
    """"Snohomish County PUD Work Experience" asks for the jobs one has had at this very employer; the others go into a step of their
    own, "Previous Employment". Without such a step the title is only the employer's way of naming its one list, and the jobs belong there."""
    company = ctx.row["company"]
    if not about_this_employer(snap.wizard.get("title"), company):
        return False
    steps = page.evaluate("() => [...document.querySelectorAll('[ui5-wizard-step]')].map((s) => s.titleText || '')")
    if not any(re.search(r"(?i)employment|work|experience", s) and not about_this_employer(s, company) for s in steps):
        return False
    if had_a_job_here(ctx):
        raise Failed(f"「{snap.wizard['title']}」问的是在本公司干过的经历，简历上有，请自己填这一步")
    return True


def _rows(page: Page, snap: Snapshot, ctx) -> bool:
    """As many jobs and schools as the resume has. Of the site's own reading nothing stays: an employer's had a school with the
    major "Business Communication; Machine Learning"."""
    if (got := ui5.rows(page)) is None:
        return False
    kind, n = got
    own = kind == "work" and _only_this_employer(page, snap, ctx)
    want = 0 if own else resume_targets(ctx)[kind]
    if not want and not (own and n) or n == want and not _once(ctx, f"{kind} {snap.wizard['at']}"):
        return False
    _once(ctx, f"{kind} {snap.wizard['at']}")
    for _ in range(20):
        if n == want:
            break
        ui5.add_row(page) if n < want else ui5.drop_row(page, n)
        if (now := ui5.rows(page)) is None or now[1] == n:
            raise Failed(f"{'工作' if kind == 'work' else '教育'}经历的行数改不了（现在 {n} 行，简历上 {want} 条）")
        n = now[1]
    for f in forms.snapshot(page, None).fields:
        if re.match(r"(Education|Work Experience) \d+ — ", f["label"]) and f["ui5"] in ("ui5-input", "ui5-textarea") and f.get("value"):
            ui5.fill(page, f, "", None)
    return True


_OTHER_SCHOOL = re.compile(r"(?i)^Education (\d+) — .*\bother\b.*\b(school|university|college)\b")


def filled(f: dict) -> bool:
    """Not for the planner: the resume (_resume), and the name of a school the list doesn't have (_name_unlisted)."""
    return f.get("ui5") == "ui5-file-uploader" and bool(f.get("value")) or bool(f.get("ui5") and f["kind"] == "text" and _OTHER_SCHOOL.match(f["label"]))


def _name_unlisted(page: Page, snap: Snapshot, ctx) -> None:
    """An employer's "If you selected Other, please enter the school name.": what was picked is known only once the list is filled."""
    from ..resume import structured
    school = {m[1]: f for f in snap.fields if (m := re.match(r"Education (\d+) — (?:School|University)[^—]{0,25}$", f["label"])) and f["kind"] == "combobox"}
    schools = [e.get("school", "") for e in (structured(ctx.row["resume"]) or {}).get("education") or []]
    left = [s for s in schools if not any(forms.best_option(s, [f["value"]], fuzzy=False) or forms.same_school(s, [f["value"]]) for f in school.values() if f["value"])]
    for f in snap.fields:
        m = _OTHER_SCHOOL.match(f["label"])
        if m and f["kind"] == "text" and not f["value"] and len(left) == 1 and m[1] in school and forms.is_unlisted_school(school[m[1]]["value"]):
            err = forms.fill_field(page, f, left[0], lambda v: None)
            ctx.qa.append({"label": f["label"], "kind": "text", "value": left[0], "basis": "resume", "error": err, "nth": f.get("nth", 0)})


def check(page: Page, snap: Snapshot, ctx, root: str) -> list[str]:
    _name_unlisted(page, snap, ctx)
    problems = [f"程序不认识的控件：{s}" for s in snap.wizard["strange"] if "必填" in s] + entry_problems(snap, ctx)
    if problems or last(snap) or next_button(snap):
        return problems
    for _ in range(6):  # it turns blue a moment after the last answer
        page.wait_for_timeout(500)
        snap = forms.snapshot(page, root)
        if next_button(snap):
            return []
    left = forms.missing_required([f for f in snap.fields if not f.get("chrome")])
    return [f"「{snap.wizard['title']}」这一步的 Next 还是灰的：" + ("没填 " + "、".join(left[:6]) if left else "；".join(snap.errors[:4]) or "网页没说缺什么")]


def check_review(page: Page, ctx) -> list[str]:
    """What Review says it will send, against what each step showed when it was left."""
    rows = ui5.review(page)
    if not rows:
        return ["Review 这一步没读到任何答案"]
    said: dict[str, list[str]] = {}
    for _, question, answer in rows:
        said.setdefault(forms.norm(question), []).append(forms.norm(answer))
    out = []
    for f in ctx.seen:
        want, asked = forms.norm(f["value"]), forms.norm(f["label"].split(" — ", 1)[-1])
        want = {"checked": "yes", "unchecked": "no"}.get(want, want) if f["kind"] == "checkbox_single" else want
        if f["kind"] == "file" or not want or asked not in said:
            continue
        if not any(want == s or want.replace(" ", "") == s.replace(" ", "") for s in said[asked]):
            out.append(f"Review 上「{f['label'][:60]}」是「{' / '.join(said[asked])[:60] or '空'}」，填的是「{str(f['value'])[:60]}」")
    return out
