"""Avature's application pages, once signed in or past the sign-in (ats_avature.py).

Every employer has the same kinds of page: how to give the resume (/ApplicationMethods), the person's details with the password
of a new account among them (/Register), then the employer's questions. A bar above them names the steps, and that bar says
which button sends the application: the one on the last step, whatever is written on it. Where
the bar is missing, the form's own note of the page that comes after it says so.
Only the runner presses that button."""
from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
from datetime import datetime
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from ..resume import structured
from . import accounts, answers, forms
from .adapters import Adapter, Failed, looks_like_application
from .forms import Snapshot

log = logging.getLogger("jobagent")

_INSIDE = re.compile(r"(?i)/(ApplicationMethods|Register|Login|ApplicationForm\d*|YourInformation\w*|CompleteApplication)\b")  # the last two: Koch
_SENT = re.compile(r"(?i)thank(s| you) for (applying|submitting|your (application|submission)\b(?! so far))|application (has been |was |is )?(successfully )?(received|submitted|complete)\b|"
                   r"received your application\b|submission (was |is )?successful|taking the time to apply\b|successfully (submitted|applied)")  # "Thank you for your interest in Acme." is on the employer's first page as well
_LAST = re.compile(r"(?i)^(next|continue|save( (and|&) (continue|submit))?|apply( now)?|submit.*|send.*|finish|done|confirm|complete.*)$")

# the bar's items, and which of them is marked as the one we are at. Counted, not read: an employer's says "/6" and has five
_STEPS_JS = """() => { const bar = document.querySelector('ul.list--steps, ul.registrationSteps'); if (!bar) return null;
  const at = [...bar.children].findIndex((li) => /--current\\b|\\bregStepCurrent\\b/.test(li.className));
  return at < 0 ? null : [at + 1, bar.children.length]; }"""
# which page of the form this is, by the form's own count; '' where there is no form
_PAGE_JS = """() => { const n = document.querySelector('input[name="currentStepIndex"]');
  return n ? `${location.pathname.split('/').pop()} ${n.value}` : ''; }"""
_AFTER_JS = """() => { const n = document.querySelector('input[name="currentStepIndex"]'), r = n && n.form && n.form.querySelector('input[name="referer"]');
  try { return new URL(JSON.parse(r.value)).pathname.split('/').pop(); } catch { return ''; } }"""
_MORE_PAGES = re.compile(r"(?i)^(AdditionalQuestions|Questionnaire|ApplicationForm|ApplicationReview|Register|Compliance|SelfId|Voluntary|EEO|Review)\w*$")


# the site's own names for things on the resume
_SAME_SKILL = {"structured query language": "sql", "pandas library": "pandas", "hadoop distributed file system": "hdfs", "amazon web services": "aws",
               "microsoft excel": "excel", "microsoft powerpoint": "powerpoint", "bourne again shell": "bash", "numerical python": "numpy"}
ENOUGH_SKILLS = 5
_JOB_NOW = re.compile(r"(?i)^\W*(current|present) (employer|company|organi[sz]ation|position|job|((job|position) )?title|role)\W*$")
_MIDDLE = re.compile(r"\bdo you have an? (legal )?middle name\b", re.I)  # also given to the browser, which knows no (?i)

# the skills box the site filled from the resume: a hidden list with every tag as a chosen option. Koch and an employer have one
# on the page that nobody is shown, box and all: that one is left alone
_SKILLS_JS = """(keep) => { const all = [...document.querySelectorAll('select.select2-hidden-accessible[multiple]')].filter((s) => s.parentElement.getClientRects().length);
  const words = (e) => (e && e.innerText || '').trim(), own = (s) => words(document.getElementById(`${s.id}-label`) || (s.labels || [])[0]), over = (s) => words((s.closest('fieldset') || s).querySelector('legend'));
  // Murphy-Hoffman: only the section says "Skills". "Languages & Skills" may be about the other list
  const box = all.find((s) => /\\bskills?\\b/i.test(own(s))) || all.find((s) => !own(s) && /\\bskills?\\b/i.test(over(s)) && !/\\blanguages?\\b/i.test(over(s)));
  if (!box) return null;
  if (keep) { const seen = new Set();  // Lenovo's reading had "Backtesting" twice
    for (const o of box.options) if (o.selected) { o.selected = keep.includes(o.text) && !seen.has(o.text); seen.add(o.text); }
    box.dispatchEvent(new Event('change', {bubbles: true})); }
  return {id: box.id, tags: [...box.selectedOptions].map((o) => o.text)}; }"""


# every file name written on the applicant's own page, one by one. Read with a GET from the form's page: that page stays as it is
_PROFILE_FILES_JS = """async (url) => { const r = await fetch(url, {credentials: 'same-origin'});
  if (!r.ok || r.redirected && /\\/(login|register)\\b/i.test(new URL(r.url).pathname)) return null;
  const doc = new DOMParser().parseFromString(await r.text(), 'text/html'), out = [], is = /\\.(pdf|docx?|rtf|txt|odt)\\b.{0,40}$/i;
  if (doc.querySelector('input[type=password]')) return null;
  doc.querySelectorAll('script, style, template, noscript').forEach((e) => e.remove());
  for (const e of doc.querySelectorAll('*')) {
    for (const n of e.childNodes) if (n.nodeType === 3 && is.test(n.data.trim())) out.push(n.data);
    for (const k of ['title', 'download', 'aria-label', 'value', 'data-filename', 'data-file-name']) if (is.test((e.getAttribute(k) || '').trim())) out.push(e.getAttribute(k));
  }
  const tidy = (t) => t.replace(/\\s+/g, ' ').trim();
  const near = [...doc.querySelectorAll('a[href], button')].filter((e) => /resume|\\bcv\\b|document|attach|file\\b/i.test(e.textContent + e.getAttribute('href')))
    .map((e) => `${tidy(e.textContent).slice(0, 40)}→${(e.getAttribute('href') || '').split('?')[0].split('/').pop().slice(0, 40)}`);
  return {files: out.map(tidy), near: [...new Set(near)].slice(0, 6)}; }"""
_BEFORE_NAME = re.compile(r"(?i)^(your |my |current |attached |uploaded )*(resume|cv|curriculum vitae|file|document|attachment|download|view|open|preview|remove|delete)s?( ?/ ?(resume|cv))?( file)?( name)?(\s*[:*]\s*|\s+)(?=\S)")
_FILE_NAME = re.compile(r"(?i)(.{0,150}?[\w)\]]\.(?:pdf|docx?|rtf|txt|odt))(?![\w.])")
_OTHER_PAPER = re.compile(r"(?i)cover[\W_]*letter|transcript|portfolio|certificat|reference")


def _stored_as(name: str, own: str) -> bool:
    """The name under which the site itself keeps the file `own`: a folder of two letters, the name in small letters, sixteen random signs
. A capital among them shows that they aren't part of the file's own name."""
    stem, _, kind = own.lower().rpartition(".")
    m = re.fullmatch(r"[a-z0-9_-]{2}/" + re.escape(stem) + r"-([\w-]{16})\." + re.escape(kind), name, re.ASCII)
    return bool(m and re.search(r"[A-Z]", m[1]))


def own_skills(data: dict | None) -> list[str]:
    """The resume's skills one by one: "Python (pandas, NumPy)" is three."""
    out = [part.strip() for group in ((data or {}).get("skills") or {}).values() for s in group or [] for part in re.split(r"[(),]", str(s))]
    return list(dict.fromkeys(s for s in out if s))


class AvatureForm(Adapter):
    name = "avature"
    step = None        # [2, 3]: the second of three steps; None where the site shows no bar
    after = ""         # "AdditionalQuestions2", "Success": where the site goes once this form is through
    page_no = ""       # the page that was filled last, by the form's own count
    looked = False     # read the applicant's own page for the resume it holds
    emptied = frozenset()  # boxes for the present job, cleared once
    new_account = None # (site, address) beside a new password: the account exists once the site shows us as signed in, or took the application

    def has_form(self, snap: Snapshot) -> bool:
        """On the posting's page the boxes are the site's search."""
        return bool(_INSIDE.search(urlsplit(snap.url).path)) or looks_like_application([f for f in snap.fields if self.relevant(f)])

    def relevant(self, f: dict) -> bool:
        return not f.get("chrome") and not f.get("secret")  # the new account's password: _new_account

    def prepare(self, page: Page, ctx) -> bool:
        changed = super().prepare(page, ctx)
        changed = self._no_middle_name(page, ctx) or changed
        changed = self._new_account(page, ctx) or changed
        changed = self._no_job_now(page, ctx) or changed
        return self._own_skills(page, ctx) or changed

    def _no_job_now(self, page: Page, ctx) -> bool:
        """The site puts the newest job of the resume into "Current Employer" and "Current Position", also one that has ended
. Only its own reading is taken out, once: not what is answered there."""
        jobs = (structured(dict(ctx.row).get("resume")) or {}).get("experience") or []
        still = lambda end: end.strip().lower() in ("", "present", "current") or end[:7] >= f"{answers.today():%Y-%m}"  # noqa: E731
        if not jobs or any(still(str(j.get("end") or "")) for j in jobs):
            return False
        ended = {forms.norm(str(j.get(k) or "")) for j in jobs for k in ("company", "title")} - {""}
        boxes = [f for f in forms.snapshot(page, self.root).fields if f["kind"] == "text" and _JOB_NOW.match(f["label"])
                 and forms.norm(str(f.get("value") or "")) in ended and f["label"] not in self.emptied]
        for f in boxes:
            page.locator(f'[data-ja-id="{f["id"]}"]').first.fill("", timeout=5000)
            self.emptied |= {f["label"]}
            log.info("   「%s」网站填的是已经结束的实习，清空了", f["label"][:50])
        return bool(boxes)

    def _no_middle_name(self, page: Page, ctx) -> bool:
        """An employer's "Do you have a legal middle name?" starts at Yes, and the name it then asks for is required: a page with
        a required question that can't be answered is not filled at all."""
        if ctx.profile["name"].get("middle") or not page.get_by_text(_MIDDLE).count():
            return False
        f = next((f for f in forms.snapshot(page, self.root).fields if _MIDDLE.search(f["label"]) and f["kind"] in forms.CHOICE_KINDS), None)
        if f is None or re.match(r"(?i)no\b", str(f.get("value") or "")):
            return False
        forms.load_dropdown_options(page, [f])
        if err := forms.fill_field(page, f, "No", lambda v: None):
            log.info("   「%s」没选上 No：%s", f["label"][:50], err)
            return False
        page.wait_for_timeout(800)
        return True

    def filled(self, f: dict) -> bool:
        return f["kind"] == "combobox" and bool(f.get("value")) and bool(re.search(r"(?i)\bskills?\b", f.get("label") or ""))  # _own_skills

    def _where(self, page: Page) -> None:
        self.step, self.after, self.page_no = page.evaluate(_STEPS_JS), page.evaluate(_AFTER_JS), page.evaluate(_PAGE_JS)
        if re.fullmatch(r"(?i)(application)?review", self.after) and self.page_no.split(" ")[0] == self.after:
            self.after = ""  # the review itself: nothing comes after it, and its button sends the application

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        self._where(page)
        self._resume_there(page, ctx)
        if self.submit_button(snap) is not None:  # the page that is taken for the last one: the last check comes next
            self._resume_on_profile(page, ctx)
        self._yearly_pay(page, snap, ctx)
        return super().check(page, snap, ctx)

    def _resume_there(self, page: Page, ctx) -> None:
        """A draft goes on after the page that takes the resume, and shows the file it has: "CV / Resume * Resume_….pdf". Noted when it is this job's file by its whole name, so that the last check knows which one is sent."""
        if ctx.resume_pdf is None or any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") for q in ctx.qa):
            return
        shown = re.search(r"(?i)\b(?:resume|cv)\b[\s*:]{0,6}([^\n/\\]{0,120}?[\w)\]]\.(?:pdf|docx?|rtf))(?![\w.])", page.inner_text("body"))
        if self.drafted and shown and shown[1].strip() != ctx.resume_pdf.name and "..." not in shown[1] and "…" not in shown[1]:
            raise Failed(f"草稿里的简历是 {shown[1].strip()}，这个岗位该用 {ctx.resume_pdf.name}，没有继续")
        if re.search(r"(?i)\b(resume|cv)\b[\s*:]{0,6}" + re.escape(ctx.resume_pdf.name), page.inner_text("body")):
            ctx.qa.append({"label": "CV / Resume（草稿里已经有的文件）", "kind": "file", "value": "resume", "basis": "kept", "error": None, "nth": 0})

    def _resume_on_profile(self, page: Page, ctx) -> None:
        """CBRE takes the resume once: for the next job it goes straight to the employer's questions and uses what the account has, and the
        last check, rightly, saw no resume. The applicant's own page names the file: only looked at, never changed. Noted when it is this
        job's file by its whole name and the only resume there. An earlier application is no proof: it may have had another one."""
        if self.looked or ctx.resume_pdf is None or any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") for q in ctx.qa):
            return
        self.looked = True
        link = page.locator('a[href$="/Profile"]').first
        url = link.evaluate("e => e.href") if link.count() else re.sub(r"/[^/]+/?$", "/Profile", page.url.split("?")[0].split("#")[0])
        if urlsplit(url)[:2] != urlsplit(page.url)[:2]:
            return  # another site's page: not this account's
        try:
            said = page.evaluate(_PROFILE_FILES_JS, url)
        except PlaywrightError as e:
            log.info("   账号的个人资料页没读到：%s", str(e).splitlines()[0][:100])
            return
        own = ctx.resume_pdf.name
        names = {m[1].strip() for t in (said or {}).get("files") or [] if (m := _FILE_NAME.match(t))}  # not "We accept .pdf and .docx"
        stored = {n for n in names if _stored_as(n, own)}
        resumes = {n if n == own else own if n in stored else _BEFORE_NAME.sub("", n).strip() for n in names if not _OTHER_PAPER.search(n)}
        if not resumes:
            log.info("   这家没让重新传简历，账号的个人资料页上%s", f"没写存的是哪个文件。页上和文件有关的：{'；'.join(said['near']) or '没有'}" if said is not None else "要重新登录才看得到")
        elif resumes == {own} and not self._went_up_here(page, ctx):
            log.info("   账号里存的也叫 %s，但没有这一版（%s 改过）在这个网站传上去的记录，可能是旧版，不算", own, f"{datetime.fromtimestamp(ctx.resume_pdf.stat().st_mtime):%m-%d %H:%M}")
        elif resumes == {own} and len(stored) > 1 and not self._account_is_newer(ctx):
            log.info("   账号里有 %s 份都叫 %s，证明不了每一份都是现在这一版，不算", len(stored), own)
        elif resumes == {own}:
            log.info("   这家没让重新传简历，用的是账号里存的 %s，正是这次该用的", own)
            ctx.qa.append({"label": "CV / Resume（账号个人资料里存的文件）", "kind": "file", "value": "resume", "basis": "kept", "error": None, "nth": 0})
        else:
            raise Failed(f"这家没让重新传简历，账号里存的是 {'、'.join(sorted(resumes))[:200]}，这个岗位该用 {own}，没有投")

    def _went_up_here(self, page: Page, ctx) -> bool:
        """This version of the file was uploaded at this site: a new version keeps the name, and the account would go on with the old one."""
        if not getattr(ctx, "db_path", None) or not ctx.resume_pdf.is_file():
            return True  # nothing to go by (a test)
        since, host = datetime.fromtimestamp(ctx.resume_pdf.stat().st_mtime).isoformat(), urlsplit(page.url).hostname
        with contextlib.closing(sqlite3.connect(f"file:{ctx.db_path}?mode=ro", uri=True)) as conn:
            rows = conn.execute("SELECT final_url, answers FROM attempts WHERE status IN ('submitted', 'unconfirmed') AND at >= ?", (since,)).fetchall()
        return any(urlsplit(url or "").hostname == host and any(q.get("kind") == "file" and q.get("value") == "resume" and q.get("basis") != "kept" and not q.get("error") for q in json.loads(said or "[]"))
                   for url, said in rows)

    def _account_is_newer(self, ctx) -> bool:
        """The program made this account after the resume got its present version: so whatever file of that name is in it is this version. An account
        that was there before, or was made by somebody else, may hold an older one, and nothing on the page tells them apart."""
        account = accounts.accounts().get(self.site(ctx).key) or {}
        return account.get("how") == "程序注册" and ctx.resume_pdf.is_file() and \
            str(account.get("since") or "") > datetime.fromtimestamp(ctx.resume_pdf.stat().st_mtime).isoformat()

    def _yearly_pay(self, page: Page, snap: Snapshot, ctx) -> None:
        """An employer asks for the "Annual Gross Salary Expectation" in a box that keeps only the digits: "$38 per hour" became 38 a year."""
        for f in snap.fields:
            if f["kind"] not in ("text", "number") or not re.search(r"(?i)\b(annual(ly)?|year(ly)?)\b.*\b(salary|pay|compensation)\b", f["label"]) \
                    or not re.search(r"(?i)expect|desire|require|request|target", f["label"]) or re.search(r"(?i)\b(current|previous|last|recent|thousands?|bonus|hour(ly)?)\b", f["label"]) \
                    or not re.fullmatch(r"\d{1,3}(\.\d+)?", str(f.get("value") or "").strip()):
                continue
            if not (pay := answers.pay_number(f["label"], (ctx.profile.get("defaults") or {}).get("salary_expectation"), ctx.profile)):
                continue
            page.locator(f'[data-ja-id="{f["id"]}"]').first.fill(pay, timeout=5000)
            log.info("   「%s」问的是年薪，格子里只剩 %s，改成 %s", f["label"][:50], f["value"], pay)
            for q in ctx.qa:
                if q["label"] == f["label"] and q.get("nth", 0) == f.get("nth", 0):
                    q.update(value=pay, error=None)

    def next_button(self, snap: Snapshot) -> dict | None:
        if not self._more_to_come(snap):
            return None
        # An employer's fourth step of five goes on with "Save", beside a "Save as Draft". In a draft there is no bar: the page after it is the review
        goes_on = self.step and 0 < self.step[0] < self.step[1] or re.match(r"(?i)(application)?review", self.after)
        return super().next_button(snap) or (next((b for b in snap.buttons if b["text"] == "Save" and re.fullmatch(r"\d+-save", b.get("dom") or "") and not b.get("overlay")), None)
                                             if goes_on else None)

    def submit_button(self, snap: Snapshot) -> dict | None:
        named = super().submit_button(snap)
        if self._more_to_come(snap):  # An employer: "Submit" on the fourth of five steps, a survey after it. It may well send the application
            return named if self.page_no and not self.next_button(snap) else None
        return named or next((b for b in reversed(snap.buttons) if _LAST.match(b["text"]) and not b.get("overlay")), None)

    def _more_to_come(self, snap: Snapshot) -> bool:
        """The site itself says that another page follows. Without that, the button at the end may be the one that sends the
        application, whatever is written on it."""
        return not self.page_no or bool(_MORE_PAGES.match(self.after)) or bool(self.step) and 0 < self.step[0] < self.step[1]

    def is_success(self, snap: Snapshot) -> bool:
        """Never while the form is there: a form sent back for a missing answer may say "Thank you for your interest"."""
        path = urlsplit(snap.url).path
        done = bool(re.search(r"(?i)/(success|thanks|thank-?you)\b", path))
        page = next((p for p in reversed(path.split("/")) if p and not p.isdigit()), "")
        if _INSIDE.search(path) and any(self.relevant(f) and f["kind"] != "file" for f in snap.fields):
            return False
        if not done and (snap.form_step or re.match(r"(?i)(my)?(profile|applications)$", page)  # a list of all applications, of other jobs too
                         or _MORE_PAGES.match(page) and not self.page_no  # a form that never counted its pages: can't tell
                         or not _SENT.search(snap.text) or any(_LAST.match(b["text"]) and not b.get("chrome") for b in snap.buttons)):
            return False
        if self.new_account:
            accounts.remember(*self.new_account, "程序注册")
            self.new_account = None
        return True

    def save(self, page: Page, ctx) -> None:
        """An employer has its "I'm not a robot" box on the page with the new password, long before the end: the person ticks it."""
        from . import runner
        runner._person_ticks_box(page, self, ctx, lambda tag: None)

    def another_page(self, page: Page) -> bool:
        """The last step of the bar can hold several pages, each with a "Next", and nothing
        says beforehand which one is the last. Pressing it is taken for sending the application; a new page of the same form says
        it wasn't."""
        return bool(self.page_no) and page.evaluate(_PAGE_JS) not in ("", self.page_no)

    def _own_skills(self, page: Page, ctx) -> bool:
        """The site reads the resume and tags 59 skills, "Hardwood Flooring" and "Debt" among them. Only
        those the resume names stay; when few do, the resume's own are looked up."""
        if not (box := page.evaluate(_SKILLS_JS, None)) or not (mine := own_skills(structured(dict(ctx.row).get("resume")))):
            return False
        is_mine = lambda tag: forms.norm(_SAME_SKILL.get(forms.norm(tag), tag)) in {forms.norm(s) for s in mine}  # noqa: E731
        wrong = [t for t in box["tags"] if not is_mine(t)]
        if not wrong and len(box["tags"]) >= ENOUGH_SKILLS and len(set(box["tags"])) == len(box["tags"]):
            return False
        have = page.evaluate(_SKILLS_JS, [t for t in box["tags"] if is_mine(t)])["tags"]
        for skill in mine if len(have) < ENOUGH_SKILLS else ():
            if len(have) >= ENOUGH_SKILLS:
                break
            self._add_skill(page, box["id"], skill)
            have = page.evaluate(_SKILLS_JS, None)["tags"]
        if wrong:
            log.info("   网站从简历认出的技能里去掉了 %d 个简历上没有的（%s …），留下：%s", len(wrong), "、".join(wrong[:3]), "、".join(have))
        return True

    def _add_skill(self, page: Page, box: str, skill: str) -> None:
        search = page.locator(f'[id="{box}-search__field"]')
        search.click(timeout=5000)
        search.press_sequentially(skill, delay=20)
        shown = page.locator(".select2-results__option[aria-selected]")
        for _ in range(12):
            page.wait_for_timeout(300)
            texts = [" ".join(t.split()) for t in shown.all_inner_texts()]
            if texts and not texts[0].startswith("Searching"):
                hit = next((i for i, t in enumerate(texts) if forms.norm(_SAME_SKILL.get(forms.norm(t), t)) == forms.norm(skill)), None)
                if hit is not None and shown.nth(hit).get_attribute("aria-selected") != "true":
                    shown.nth(hit).click(timeout=5000)
                break
        page.keyboard.press("Escape")

    def _new_account(self, page: Page, ctx) -> bool:
        """Password boxes among the questions: the account is made when this page is sent (ats_avature.Avature._account_made)."""
        parts = page.evaluate(accounts._FORMS_JS)
        if not parts.get("register") or parts.get("signin") or \
                not page.locator('input[type="password"]:visible').evaluate_all("es => es.some(e => !e.value)"):
            return False
        here = self.site(ctx)
        address, password = accounts.login(ctx, here)
        accounts.fill_new_account(page, ctx, here, address, password, every=False)
        self.new_account = here, address
        log.info("   %s 上还没有账号：填这一页会顺带注册", here.name)
        return True
