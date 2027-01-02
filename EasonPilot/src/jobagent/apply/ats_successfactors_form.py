"""SAP SuccessFactors' application form, once signed in (ats_successfactors.py).

One page of folded sections. Every question is on the page from the start, but
nothing in a folded section can be seen or filled, and an unfilled one would pass for "no such question": so all of them are
opened first and must be open at the end. The resume goes next: the site reads it, draws the whole form anew and adds a row
for each job and school it found. Those rows are then brought to the number the resume has, and filled like everywhere else.

The button at the end is called "Apply", as on the posting; it sends the application. Only the runner presses it.
"""
from __future__ import annotations

import contextlib
import html
import logging
import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from . import answers, forms
from . import ats_successfactors_profile as profile
from . import ats_successfactors_wizard as wizard
from .adapters import Adapter, Failed, entry_problems, resume_targets, settle
from .forms import Snapshot

log = logging.getLogger("jobagent")

_SITES = re.compile(r"(?i)successfactors|sapsf|ns2cloud|ondemand")  # its own servers, under whatever name

FOLDED = '.rcmFormSectionTopBar[aria-expanded="false"]:visible'

# the title of the page after it was sent is "Career Opportunities: Successfully Applied to <job>" (the site's own messages)
# A page comes as one line, menus included ("... Connect With Us Your application has been sent. Thank you!", an employer), so where a
# sentence begins shows only in its capital: "A code for your application was sent to a***@mail.com" says nothing was sent off yet.
_SENT = re.compile(r"(?i:\bsuccessfully applied (?:to|for)\b)|"
                   r"\b(?:Your|The) application (?:has been|was) (?:successfully )?(?:(?:re)?submitted\b|sent\b(?!\s+(?:to you|back|an?)\b))|"
                   r"(?<!for )\bYour Application has been sent\.?\s*Thank you\b|"  # An employer; "A code for Your Application was sent to ..." is no such thing
                   r"(?i:\bwe(?:'ve| have) received your application\b|\bthank you for (?:applying|your application)\b)")
_NOT_YET = re.compile(r"(?i)\b(after|once|until|when|if|before|unless|as soon as)\b[^.!?\n]*$")
# still a step to go, whatever else the page says: "Thank you for applying. Enter the code we sent to your email"
_ONE_MORE_STEP = re.compile(r"(?i)\b(pass ?code|(verification|security|access|one[ -]?time|confirmation) (code|pin)|enter (the|your|this) code|"
                            r"(verify|confirm|validate) (your|the) e-?mail|verif\w+ (e-?mail|link)|code (to|for) \w+ your application|to (complete|finish|confirm|submit|continue) your application)\b")


def _sent(title: str, text: str) -> bool:
    """The page says the application is in. "Once your application was submitted, ..." is only advice."""
    said = lambda t: any(not _NOT_YET.search(t[:m.start()]) for m in _SENT.finditer(t))  # noqa: E731
    return said(title) or said(text) and not _ONE_MORE_STEP.search(text)


# sections of jobs and schools: how many rows each has, and its Add button and rows tagged for the calls below
_JOB_LISTS_JS = """() => [...document.querySelectorAll('.rcmFormSection')].filter((s) => s.querySelector('.addRowButton'))
  .map((s) => ((s.querySelector('.rcmFormSectionTitle') || {}).innerText || '').trim())
  .filter((name) => !/education/i.test(name) && /employment|work|experience/i.test(name))"""

# "here": titles of the lists for jobs at this very employer (_here)
_ROWS_JS = """(here) => { const out = {};
  for (const s of document.querySelectorAll('.rcmFormSection')) {
    const add = s.querySelector('.addRowButton'), title = s.querySelector('.rcmFormSectionTitle');
    const name = ((title && title.innerText) || '').trim();
    const kind = (here || []).includes(name) ? 'here' : /education/i.test(name) ? 'edu' : /employment|work|experience/i.test(name) ? 'work' : '';
    if (!add || !kind || out[kind] !== undefined) continue;
    s.setAttribute('data-ja-rows', kind);
    out[kind] = s.querySelectorAll('[id$=":_rowNum"]').length;
  }
  return out; }"""


# the site's own complaint under a box ("Invalid number."), shown as soon as the cursor leaves it
_REFUSED_JS = """() => [...document.querySelectorAll('.RCMFormField .rcmValidationMsgArea')].map((m) => {
    const said = (m.innerText || '').replace(/\\s+/g, ' ').trim(), box = m.closest('.RCMFormField').querySelector('input, textarea');
    if (!said || m.getBoundingClientRect().height < 2 || !box) return null;
    return {id: box.dataset.jaId || '', said, text: box.getAttribute('role') !== 'combobox' && !box.readOnly}; }).filter(Boolean)"""


# The site's own program behind the form. "dead": none of the sections it works with is on the page. After an upload it asks its
# server to read the resume and draws everything anew from the answer; when that reading fails it breaks off halfway: the old form stays on the page and can be filled, but
# Apply only ever turns and sends nothing.
_PROGRAM_JS = """() => { const parts = (window.juic && juic.Component && juic.Component._registry) || {};
  for (const p of Object.values(parts)) for (const list of Object.values((p && p._events) || {})) for (const l of [].concat(list || [])) {
    const form = l && l.handler;
    if (!form || !Array.isArray(form._sections) || !form._deltaModel) continue;
    let resume = null;
    try { resume = form._model.getResume(); } catch (e) {}
    return {dead: !form._sections.some((s) => s && s.id && document.querySelector(`[id^="${CSS.escape(s.id)}"]`)), resume: (resume && resume.attachmentURL) || ''}; }
  return null; }"""


_PRESENT = re.compile(r"(?i)^(current|present) ((job )?title|position|company|employer)\b")
_SKILLS_JS = """() => [...document.querySelectorAll('button.candidateSkillToken')].map((b) =>
  ((b.querySelector('[data-component-name="ObjectStatusTextContainer"]') || b).innerText || '').trim())"""


def _dead(page: Page) -> bool:
    try:
        return bool((page.evaluate(_PROGRAM_JS) or {}).get("dead"))
    except PlaywrightError:
        return False


def _broke(page: Page) -> bool:
    """The site failed to read the resume: the form broke off halfway, or its "Error occurred ... refresh the page and try the action
    again" lies over everything."""
    try:
        return _dead(page) or page.locator("#ajaxErrorDialog:visible").count() > 0
    except PlaywrightError:
        return False


_READING = re.compile(r"/upload(\?|$)|ControllerProxy\.(getJobApplication|getCandidateProfileByParsingResume)\.dwr")


@contextlib.contextmanager
def _until_read(page: Page):
    """Goes on once the site has read the resume that is put in here: with the file in, it asks its server for the form anew. That took
    8 s at L3Harris, Daiichi Sankyo and an employer; the form looked whole and still until then and broke right after."""
    asked = set()  # not counted: one that was sent before and comes back now would stand for the one that matters
    back = lambda r: asked.discard(r)  # noqa: E731, PLW0108 - Playwright takes no built-in for a handler
    hear = {"request": lambda r: asked.add(r) if _READING.search(r.url) else None, "requestfinished": back, "requestfailed": back}
    for event, note in hear.items():
        page.on(event, note)
    try:
        yield
        quiet = 0
        for _ in range(150):  # 45 s
            quiet = 0 if asked else quiet + 1
            if quiet > 3:
                break
            page.wait_for_timeout(300)
    finally:
        for event, note in hear.items():
            page.remove_listener(event, note)


def _still(page: Page) -> None:
    """Until the form has stopped being drawn: after an upload the site replaces every control, in more than one go."""
    last, same = None, 0
    for i in range(150):
        if i >= 40 and not (last and last[3]):
            return  # it may take the site long to read a resume, and then it draws the form anew
        try:
            now = page.evaluate("() => [document.querySelectorAll('.RCMFormField').length, document.querySelectorAll('.RCMFormField [id]').length,"
                                " (document.querySelector('.RCMFormField [id]') || {}).id, [...document.querySelectorAll('.sfloadingIcon')].some((e) => e.getBoundingClientRect().width > 1)]")
        except PlaywrightError:
            now = None
        same = same + 1 if now and now == last and not now[3] else 0
        if same >= 3:
            return
        last = now
        page.wait_for_timeout(300)


_SAID_JS = """(e) => { for (let b = e.parentElement; b; b = b.parentElement) { const s = b.querySelector('[role=status]'); if (s) return s.innerText; } return ''; }"""
_ANY_OTHER = re.compile(r"(?i)\b(others?|not|unlisted)\b|^\W*foreign (school|universit|institut|college)")  # rather stop at a word too many
_NO_HITS = re.compile(r"(?i)\bno (results|matches)\b")  # "There were no results"


def _not_in_list(page: Page, f: dict, name: str) -> bool:
    """Whether the site itself says that its list has neither this school nor an "Other": every word is searched for anew, and
    each has to be answered, with "no results" or with other schools. A slow list looks just like one without the school."""
    names = [name, *next((e.get("aliases") or [] for e in config.profile().get("education") or [] if e.get("school") == name), [])]
    box, none = page.locator(f'[data-ja-id="{f["id"]}"]').first, lambda: bool(_NO_HITS.search(box.evaluate(_SAID_JS)))
    try:
        for word in dict.fromkeys([*(str(x).split()[0] for x in names if str(x).split()), "Other", "Not", "Foreign"]):
            box.fill("", timeout=5000)
            forms.close_list(page)
            first = forms._open_paged(page, box)
            if not first or none():
                return False
            box.fill(word[:-1], timeout=5000)
            box.press_sequentially(word[-1], timeout=8000)
            hits = first
            for _ in range(12):
                hits = forms._settled(page, 500, first)
                if none() or hits and hits != first:
                    break
            else:
                return False
            if hits and not none() and (len(hits) >= 90 or any(_ANY_OTHER.search(x) for x in hits) or any(forms.own_school(x, hits) for x in names)):
                return False
        return True
    except PlaywrightError:
        return False
    finally:
        with contextlib.suppress(PlaywrightError):
            box.fill("", timeout=5000)
            forms.close_list(page)


class SuccessFactorsForm(Adapter):
    root = "#rcmJobApplicationCtr, body"  # not the language list and the menus above the form

    def submit_button(self, snap: Snapshot) -> dict | None:
        if snap.wizard:
            return wizard.submit_button(snap)
        return next((b for b in snap.buttons if b.get("dom", "").endswith(":_submitBtn") or b.get("dom") in ("fbqa_apply", "fbja_apply")), None)  # fbja: the older form

    def back_button(self, snap: Snapshot) -> dict | None:
        return wizard.back_button(snap) if snap.wizard else None

    def next_button(self, snap: Snapshot) -> dict | None:
        if snap.wizard:
            return wizard.next_button(snap)
        return None if self.submit_button(snap) else super().next_button(snap)

    def is_success(self, snap: Snapshot) -> bool:
        """Never while the form is still there: an employer's own form says "Thank you for your interest in this position!", and a
        form sent back for a missing answer would pass for an application."""
        if snap.wizard:
            return wizard.sent(snap)
        return self.submit_button(snap) is None and not any(f.get("codeField") for f in snap.fields) and _sent(snap.title, snap.text)

    def kept_back(self, snap: Snapshot | None, sent: list[str]) -> bool:
        """The one-page form goes out as a call to the server it came from (…applyJob.dwr). It is still here when that server was asked
        about the privacy statement at most; other servers only count visitors. Anything else there: no telling."""
        if snap is None or snap.wizard or self.submit_button(snap) is None:
            return False
        home = urlsplit(snap.url).netloc
        for way, url in (s.split(" ", 1) for s in sent):
            to = urlsplit(url)
            sites = way == "POPUP" or to.netloc == home or to.path.endswith(".dwr") or _SITES.search(to.netloc)
            if sites and not to.path.endswith("/rcmDpcsControllerProxy.getDpcs2Config.dwr"):
                return False
        return bool(home)

    def unfold(self, page: Page) -> bool:
        """Open every section. True if one was closed."""
        opened = False
        for _ in range(3):
            folded = page.locator(FOLDED)
            if not (n := folded.count()):
                return opened
            opened = True
            every = page.locator('[id$=":_expandAllSections"]:visible')
            if every.count():
                every.first.click(timeout=8000)
            else:
                for i in reversed(range(n)):
                    folded.nth(i).click(timeout=8000)
            page.wait_for_timeout(600)
            _still(page)
        return opened

    def filled(self, f: dict) -> bool:
        return bool(f.get("profile") and f.get("value")) or wizard.filled(f)  # a second upload would have the site write the profile's rows anew

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        return wizard.check_review(page, ctx) if forms.snapshot(page, self.root).wizard else super().check_before_submit(page, ctx)

    def prepare(self, page: Page, ctx) -> bool:
        if (snap := forms.snapshot(page, self.root)).wizard:
            return wizard.prepare(page, snap, ctx, self.root)
        if profile.box(snap) is not None:
            return self._profile(page, profile.box(snap), ctx)
        changed = self.unfold(page)
        changed = self._resume_first(page, ctx) or changed
        changed = self._own_rows(page, ctx) or changed
        return self.unfold(page) or changed

    def _profile(self, page: Page, box: dict, ctx) -> bool:
        """The profile before the older form, where it insists on a resume (ats_successfactors_profile.py): the resume if it has none, then its rows."""
        first = getattr(ctx, "_sf_profile", None) != ctx.row["id"]
        if first and not box["value"] and getattr(ctx, "resume_pdf", None) is not None:
            for last in (False, True):
                with _until_read(page):
                    err = forms.fill_field(page, box, "resume", lambda v: ctx.resume_pdf)
                _still(page)
                for _ in range(3):  # a new profile opens with the window for the file up; one that is left would lie over the rows
                    if not page.locator('[role="dialog"]:visible').count():
                        break
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(500)
                box = profile.box(forms.snapshot(page, self.root)) or box
                if not err or box["value"]:
                    break
                if last:
                    raise Failed(f"个人资料页的简历没传上去：{err}")
                log.info("   个人资料页的简历第一次没传上，再传一次：%s", err)
            log.info("   个人资料页先传了简历，网站按它写了几段经历，再改成简历上的")
        changed = profile.own_rows(page, ctx)
        if first:
            self._blank_rows(page, ctx)
            ctx._sf_profile = ctx.row["id"]
        return changed or first

    def _resume_first(self, page: Page, ctx) -> bool:
        if getattr(ctx, "resume_pdf", None) is None or getattr(ctx, "dialog_upload", False):
            return False
        tile = lambda: next((f for f in forms.snapshot(page, self.root).fields if f.get("tile") and "resume" in f["label"].lower()  # noqa: E731
                             or f.get("tile") and f["label"].lower().startswith("cv")), None)
        if not (box := tile()):
            return False
        ctx.dialog_upload = True
        # left by an earlier application to this employer: maybe another resume under the same name. A required one has no bin.
        if box["value"] and page.locator(f'[data-ja-id="{box["id"]}"]').first.evaluate("e => e.matches('.removeAttachments')"):
            page.locator(f'[data-ja-id="{box["id"]}"]').click(timeout=8000)
            page.locator('[role="dialog"]:visible').get_by_role("button", name="OK", exact=True).first.click(timeout=8000)
            for _ in range(30):
                page.wait_for_timeout(500)
                if (box := tile()) and not box["value"]:
                    break
            else:
                raise Failed(f"上次留在 {ctx.row['company']} 档案里的简历删不掉，没有接着填")
            _still(page)
            box = tile() or box
        with _until_read(page):
            if err := forms.fill_field(page, box, "resume", lambda v: ctx.resume_pdf):
                raise Failed(f"简历没传上去：{err}")
        _still(page)
        settle(page, 500)
        if _broke(page):
            self._open_again(page, ctx)
        self.unfold(page)  # Tenaris draws the form anew once the resume is in, all sections folded
        self._own_rows(page, ctx)
        self._blank_rows(page, ctx)
        self._own_skills(page, ctx)
        log.info("   先传了简历，网站按它填了一遍，再逐格改对")
        return True

    def _own_skills(self, page: Page, ctx) -> list[str]:
        """Of the skills the site read from the resume, only those the resume names. An employer made 130 of it, "Fuel
        Cell" and "Strength Training" among them, and then takes no more than 100. A click on one takes it out. Those that
        are still there come back."""
        tokens, gone = page.locator("button.candidateSkillToken"), 0
        wrong = {name for name in page.evaluate(_SKILLS_JS) if not answers.names_skill(ctx.row["resume"], name)}
        while wrong and (at := next((i for i, name in enumerate(page.evaluate(_SKILLS_JS)) if name in wrong), None)) is not None:
            n = tokens.count()
            try:
                tokens.nth(at).click(timeout=5000)
            except PlaywrightError:
                break  # in a folded section: check() looks again once all are open
            for _ in range(20):
                if tokens.count() < n:
                    break
                page.wait_for_timeout(100)
            else:
                break  # a click doesn't take it out here: 100 of them would take the whole five minutes
            gone += 1
        if gone:
            log.info("   网站从简历里猜的技能，简历上没写的 %d 个去掉了，留 %d 个", gone, tokens.count())
        return [name for name in page.evaluate(_SKILLS_JS) if name in wrong]

    def _open_again(self, page: Page, ctx) -> None:
        """The site couldn't read the resume and stopped halfway through drawing the form (_PROGRAM_JS), or says so (_broke). The file is in the
        applicant's profile by then: loaded once more, the form is whole and has it. All five resumes go by the same name, so
        what the site has is compared with ours."""
        from .ats_successfactors import wait_for_form  # it builds on this module
        log.info("   网站自己读简历出错；重新打开这一页接着填")
        page.reload(wait_until="domcontentloaded", timeout=45000)
        settle(page)
        wait_for_form(page)
        self.unfold(page)
        _still(page)
        now = page.evaluate(_PROGRAM_JS) or {}
        if now.get("dead", True):
            raise Failed("网站自己读简历出错，重新打开以后申请表还是坏的，没有接着填")
        got = page.request.get(urljoin(page.url, html.unescape(now["resume"])), timeout=20000) if now["resume"] else None
        if got is None or not got.ok or got.body() != ctx.resume_pdf.read_bytes():
            raise Failed("网站自己读简历出错，重新打开以后，留在上面的不是刚传的那份简历，没有接着填")

    def _blank_rows(self, page: Page, ctx) -> None:
        """The site's reading of the resume runs lines together: an employer's first school was "WASHINGTON UNIVERSITY IN ST. LOUIS
        ...; SHENZHEN UNIVERSITY ...", which contains the right name and so was kept. The resume's own words go in instead.
        Its "Current Title" was "Team Leader" and the "Current Company" a course project (Corning and Knights of Columbus too)."""
        want = resume_targets(ctx)
        for f in forms.snapshot(page, self.root).fields:
            kind = "edu" if f["label"].startswith("Education ") else "work" if f["label"].startswith("Work Experience ") else ""
            if (kind and want[kind] or _PRESENT.match(f["label"])) and f["kind"] in ("text", "textarea") and f.get("value"):
                page.locator(f'[data-ja-id="{f["id"]}"]').first.fill("", timeout=5000)

    def _here(self, page: Page, ctx) -> list[str]:
        """Precision Drilling asks for "Work Experience with Precision / Grey Wolf or Affiliates" first and for "Previous Employment" after it.
        The applicant's three jobs were opened in the first, as if they had been there. Where it is the only list, the jobs belong in it."""
        lists = page.evaluate(_JOB_LISTS_JS)
        here = [name for name in lists if wizard.about_this_employer(name, ctx.row["company"])]
        if not here or len(here) == len(lists):
            return []
        if wizard.had_a_job_here(ctx):
            raise Failed(f"「{here[0][:80]}」问的是在本公司干过的经历，简历上有，请自己填这一段")
        return here

    def _own_rows(self, page: Page, ctx) -> bool:
        """As many rows of jobs and schools as the resume has. The site read three jobs and one of the two schools."""
        want, changed, here = {**resume_targets(ctx), "here": 0}, False, self._here(page, ctx)
        for kind, n in page.evaluate(_ROWS_JS, here).items():
            for _ in range(20):
                if not want[kind] and kind != "here" or n == want[kind]:
                    break
                section = page.locator(f'[data-ja-rows="{kind}"]').first
                if n < want[kind]:
                    section.locator(".addRowButton").first.click(timeout=8000)
                else:
                    section.locator('[title="Delete Row"]').last.click(timeout=8000)
                page.wait_for_timeout(500)
                _still(page)
                if (now := page.evaluate(_ROWS_JS, here).get(kind)) == n:
                    raise Failed(f"{'教育' if kind == 'edu' else '工作'}经历的行数改不了（现在 {n} 行，简历上 {want[kind]} 条）")
                n, changed = now, True
        return changed

    def leave_out_school(self, page: Page, errors: dict, ctx) -> int:
        """Fluor's list has neither Nanjing University nor an "Other", and no row goes without a school. The last
        row goes then: the resume says it all the same. Never the first one, the school the applicant is at."""
        from ..resume import structured
        schools, rows = (structured(ctx.row["resume"]) or {}).get("education") or [], page.evaluate(_ROWS_JS).get("edu")
        n = len(schools)
        if n < 2 or rows != n or resume_targets(ctx)["edu"] != n:
            return 0
        name = schools[-1].get("school") or ""
        asked = next((key for key, said in errors.items() if f"：下拉框里找不到 {name!r}" in said
                      and re.match(rf"(?i)education {n} — .*\b(school|university|college)\b", key[1] or "")), None)
        box = next((f for f in forms.snapshot(page, self.root).fields if (f["kind"], f["label"], f.get("nth", 0)) == asked), None)
        if box is None or not _not_in_list(page, box, name):
            return 0
        page.locator('[data-ja-rows="edu"] [title="Delete Row"]').last.click(timeout=8000)
        page.wait_for_timeout(500)
        _still(page)
        if page.evaluate(_ROWS_JS).get("edu") != n - 1:
            return 0
        ctx.unlisted.add(name)
        log.info("   学校列表里没有「%s」，也没有“其他”，这一段填不了，删掉（简历上有）", name)
        return n

    def _refused(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """Answers the site won't take. One it doesn't need is left out."""
        out, fields = [], {f["id"]: f for f in snap.fields}
        page.evaluate("() => document.activeElement && document.activeElement.blur()")  # a complaint stays until the box is left
        page.wait_for_timeout(400)
        for r in page.evaluate(_REFUSED_JS):
            f = fields.get(r["id"])
            if f is not None and r["text"] and (pay := answers.pay_number(f["label"], f.get("value"), getattr(ctx, "profile", None) or {})
                                                     or answers.bare_pay(f["label"], f.get("value"))):
                box = page.locator(f'[data-ja-id="{r["id"]}"]').first
                box.fill(pay, timeout=5000)
                box.press("Tab")
                page.wait_for_timeout(400)
                if not any(x["id"] == r["id"] for x in page.evaluate(_REFUSED_JS)):
                    log.info("   「%s」只收数字，填了 %s", f["label"][:50], pay)
                    for q in ctx.qa:
                        if q["label"] == f["label"] and q.get("nth", 0) == f.get("nth", 0):
                            q.update(value=pay, error=None)
                    continue
            if f is None or f.get("required") or not r["text"]:
                out.append(f"「{(f or {}).get('label', '?')[:60]}」网站不收：{r['said'][:80]}")
                continue
            box = page.locator(f'[data-ja-id="{r["id"]}"]').first
            box.fill("", timeout=5000)
            box.press("Tab")
            log.info("   「%s」网站不收（%s），这题选填，留空", f["label"][:50], r["said"][:60])
            for q in ctx.qa:
                if q["label"] == f["label"] and q.get("nth", 0) == f.get("nth", 0):
                    q.update(value="（留空）", basis=f"网站不收原来的答案：{r['said'][:60]}")
        return out

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        if snap.wizard:
            return wizard.check(page, snap, ctx, self.root)
        if _dead(page):
            return ["网站的申请表画到一半坏了，现在按 Apply 什么也发不出去"]
        # the site draws them by itself, maybe after the resume was put in
        made_up = self._own_skills(page, ctx) if getattr(ctx, "resume_pdf", None) is not None else []
        refused = self._refused(page, snap, ctx)
        folded = [" ".join(t.split()) for t in page.locator(FOLDED).all_inner_texts()]
        on_profile = profile.problems(snap, ctx) if profile.box(snap) is not None else []
        return super().check(page, snap, ctx) + refused + entry_problems(snap, ctx) + on_profile + ([f"这几节还折叠着，里面的题没看到：{'、'.join(folded[:5])}"] if folded else []) + (
            [f"网站从简历里猜的技能，简历上没写，也去不掉：{'、'.join(made_up[:5])}"] if made_up else [])
