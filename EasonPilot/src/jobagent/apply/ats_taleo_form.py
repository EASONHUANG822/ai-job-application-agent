"""Taleo Enterprise's application pages, once signed in (ats_taleo.py): six or seven steps, each saved by "Save and Continue". A red star in the label is all that says a box is required."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, Page

from .. import config
from . import answers, forms
from .adapters import Adapter, Blocked, settle
from .ats_tidy import TidyAdapter
from .forms import Snapshot

log = logging.getLogger("jobagent")

# the review page's own list: attached to this application or not, a resume or not, the file's name
_FILES_JS = r"""() => [...document.querySelectorAll('table.list')].filter((t) => /relevant files/i.test((t.tHead || t).innerText)).flatMap((t) =>
  [...t.querySelectorAll('tbody tr')].map((r) => [...r.cells].slice(0, 3).map((c) => c.innerText.trim())))"""
# the same list where it can still be changed: every file ever sent to this employer, two check boxes each. Only the asked one of the
# applicant's own resumes stays ticked; other files are left as they are. `own`: the names this resume went up under, whatever they begin with.
# Gives back the ids of the boxes that stand wrong
_TICKS_JS = r"""([want, own]) => {
  const rows = [...document.querySelectorAll('table')].filter((t) => !t.querySelector('table') && /relevant files/i.test((t.tHead || t).innerText))
    .flatMap((t) => [...t.querySelectorAll('tr')]).map((r) => ({
      boxes: [...r.querySelectorAll('input[type="checkbox"]')], name: ((r.cells[2] || {}).innerText || '').trim() })).filter((r) => r.boxes.length && r.name);
  const ours = rows.find((r) => r.name.replace(/\.[^.]*$/, '') === want);
  if (!ours) return [];
  return rows.filter((r) => r === ours || /^resume/i.test(r.name) || own.includes(r.name)).flatMap((r) => r.boxes.filter((b) => b.checked !== (r === ours))).map((b) => b.id);
}"""
# the bar over the form: every step's name, which one is open, the link to it
_STEPS_JS = r"""() => [...document.querySelectorAll('ul.datatrain-t li')].map((li) => ({
  name: (li.querySelector('[id*="dtPageName"]') || li).textContent.replace(/\s+/g, ' ').trim(),
  here: !!li.querySelector('.datatrain-focus'), link: (li.querySelector('a[id$="dtGotoPageLink"]') || {}).id || ''}))"""
# D.R. Horton: "You must specify 1 reference entry."
WANTS_PEOPLE = re.compile(r"(?i)must (specify|provide|enter|add)( at least)? [\w() ]{1,12} references?( entr(y|ies))?\b")
# how many, or an "entry": "You must provide all licenses that apply to you" or "a valid license if the position requires driving" is only said
WANTS_PAPERS = re.compile(r"(?i)must (?:specify|provide|enter|add) (?:at least |a minimum of )?(?:"
                          r"(?:\d{1,2}|one|two|three)(?: \(\d+\))? (?:(?!(?:of|for)\b)[\w/]+ ){0,2}?[\w/]*(?:certifications?|licen[cs]es?)\b(?! (?:numbers?|plates?)\b)|"
                          r"[\w/() ]{1,40}?(?:certifications?|licen[cs]es?) entr(?:y|ies)\b)")
# the posting's own button: Kaiser calls it "Submit", which is not read as the way in
_WAY_IN_JS = r"""() => { for (const e of document.querySelectorAll('input[type="button"][id^="requisitionDescriptionInterface."][id*="APPLY_ON_REQ"]'))
  if (/^\s*submit\s*$/i.test(e.value)) e.value = 'Apply Online'; }"""
# Mercedes's page has "Save and Continue" twice at the bottom under one id, and its script for the sheet ties itself to the second one only:
# the first sends the sheet off empty. The tied ones have lost their own onclick
_UNTIED_JS = r"""() => {
  const all = [...document.querySelectorAll('.inputbutton[name*=saveContinueCmd]')], loose = all.filter((e) => e.onclick && e.getClientRects().length);
  if (!all.some((e) => !e.onclick && e.getClientRects().length)) return false;
  loose.forEach((e) => { e.style.setProperty('display', 'none', 'important'); e.removeAttribute('data-ja-id'); });  // the number goes to another button at the next reading
  return loose.length > 0;
}"""
TOO_LONG = re.compile(r'field "([^"]{2,120})" exceeds the maximum length allowed \((\d+)\)')
# one name is taken six times by one employer, for all its jobs together
FULL = re.compile(r'(?i)cannot update the file ["“]([^"”]{1,200})["”] because you have already reached the maximum number of updates')
NO_UPLOAD = re.compile(r"(?i)^\W*(i do not want to upload|no,? thanks)\b")
_OPEN_BOX = 'input[type="file"]:visible:enabled'
_IN_BOXES_JS = """() => [...document.querySelectorAll('input[type="file"]')].flatMap((e) => [...e.files].map((f) => f.name))"""
_ADDS_JS = r"""() => [...document.querySelectorAll('a, button, input[type="button"], input[type="submit"]')].filter((e) => e.getClientRects().length)
  .map((e) => (e.innerText || e.value || '').trim()).filter((t) => /^add\b/i.test(t) && t.length < 60)"""
ITS_RESUME = re.compile(r"(?i)\b(resume|résumé|cv)\b")  # "No thanks" is an answer to other questions as well
SECTIONS = {"education": re.compile(r"(?i)\b(education|schools?|degrees?)\b"), "work experience": re.compile(r"(?i)\b(experience|work history|employment history|employers?)\b")}  # not "Add to My Job Cart" (HDR)
FILES_STEP, RESUME_STEP = re.compile(r"(?i)attach|files?\b|documents?\b"), re.compile(r"(?i)resume|\bcv\b")


class TaleoForm(TidyAdapter):
    redraws_steps = True
    open = Adapter.open  # by its Apply button: the form has no address of its own
    after_check = Adapter.after_check

    def enter(self, page: Page, snapshot) -> None:
        page.evaluate(_WAY_IN_JS)
        super().enter(page, snapshot)

    TIDY = r"""
      let did = false;
      const call = (e, said) => {
        const id = 'ja-name-' + e.id;
        let s = document.getElementById(id);
        if (!s) { s = document.createElement('span'); s.id = id; s.hidden = true; document.body.append(s); }
        if (s.textContent !== said) s.textContent = said;
        return set(e, 'aria-labelledby', id);
      };
      for (const star of root.querySelectorAll('label img.mandatory-img, label img.requiredimg')) {
        const l = star.closest('label'), box = l.htmlFor && document.getElementById(l.htmlFor);
        if (box && l.getClientRects().length && box.type !== 'hidden') did = set(box, 'aria-required', 'true') || did;
        else if (!box && l.htmlFor) for (const end of ['.month', '.day', '.year']) {  // a date: its words point at nothing, its lists have ids of their own
          const list = document.getElementById(l.htmlFor + end);
          if (list && list.tagName === 'SELECT' && list.getClientRects().length) did = set(list, 'aria-required', 'true') || did;
        }
      }
      for (const star of root.querySelectorAll('fieldset > legend .mandatory-img, fieldset > legend .requiredimg')) {
        const g = star.closest('fieldset');
        if (g.querySelector('input[type="radio"], input[type="checkbox"]')) did = set(g, 'aria-required', 'true') || did;
        for (const e of g.querySelectorAll('select')) did = set(e, 'aria-required', 'true') || did;  // country, state, region
      }
      // "User Name . Required": the last words are for screen readers only, the mark above says the same
      for (const e of root.querySelectorAll(':is(label, legend) .hidden-audible')) if (/^[\s.]*(required)?[\s.]*$/i.test(e.textContent) && e.textContent.trim()) { e.textContent = ''; did = true; }
      // "Not Specified", already picked, passed for an answer: Zions's required question about a licence was left at it, and the site
      // sent the page back again and again
      for (const o of root.querySelectorAll('select > option:first-child')) if (/^(not specified|no selection)$/i.test(o.text.trim())) { o.text = 'Select One'; did = true; }
      for (const e of root.querySelectorAll('input[type="radio"][value=""]'))
        for (const t of (e.closest('label') || e).childNodes) if (t.nodeType === 3 && /^\s*(not specified|no selection)\s*$/i.test(t.data)) { t.data = ' Select One'; did = true; }
      // "Education Level" beside a school is that school's, not the highest one finished (Horton: "Bachelor's" beside the master's)
      for (const e of root.querySelectorAll('select[id$="education_StudyLevel"]')) {
        const n = (e.id.match(/-efi-(\d+)-/) || [])[1];
        for (const [end, name] of [['Institution', 'School or University'], ['Program', 'Field of Study'], ['StudyLevel', 'Degree'], ['gpa', 'GPA']]) {
          const box = document.getElementById(e.id.replace(/StudyLevel$/, end));
          if (n !== undefined && box) did = call(box, `Education ${+n + 1} — ${name}`) || did;
        }
      }
      // A date is two lists called "Month" and "Year"; which date it is, and whose, stands above them. The certificate's got the months of graduation
      // (Chicago Transit Authority, 2027-01-02), and "cannot be after the value in the field "Expiration Date"" came back for ever
      const plain = (e) => { const c = e && e.cloneNode(true); if (c) c.querySelectorAll('.hidden-audible').forEach((x) => x.remove()); return words(c); };
      const title = (id) => plain([...document.querySelectorAll('label')].find((x) => x.htmlFor === id));
      const entry = (e) => {
        const m = e.id.match(/-(efi|wei|certificationFragmentIter)-(\d+)-/);
        if (m) return `${{efi: 'Education', wei: 'Work Experience'}[m[1]] || 'Certification'} ${+m[2] + 1}`;
        for (let f = e.closest('fieldset'); f; f = f.parentElement.closest('fieldset')) {
          const t = plain(f.querySelector(':scope > legend'));
          if (/^[a-z][a-z ]{2,40} \d{1,2}$/i.test(t)) return t;
        }
        return '';
      };
      for (const e of root.querySelectorAll('select:is([id$=".month"], [id$=".day"], [id$=".year"])')) {
        const [, whole, part] = e.id.match(/^(.*)\.(month|day|year)$/), said = title(whole);
        if (said && e.getClientRects().length) did = call(e, [entry(e), said, part[0].toUpperCase() + part.slice(1)].filter(Boolean).join(' — ')) || did;
      }
      for (const e of root.querySelectorAll('input[type="text"][id*="certificationFragmentIter-"]')) if (title(e.id)) did = call(e, `${entry(e)} — ${title(e.id)}`) || did;
      for (const c of root.querySelectorAll('table.attachment-list > caption')) { c.remove(); did = true; }  // read as the name of every box in it
      // every file this employer was ever sent, two boxes each, all under one name: which are ticked isn't the planner's to say (save())
      for (const e of root.querySelectorAll('table tr input[type="checkbox"][id]')) {
        const r = e.closest('tr'), t = r.closest('table'), n = [...r.cells].indexOf(e.closest('td'));
        if (r.cells[2] && n >= 0 && n < 2 && /relevant files/i.test((t.tHead || t).innerText)) did = call(e, `${n ? 'Resume' : 'Relevant Files'} — ${words(r.cells[2])}`) || did;
      }
      // "Source Type" and the list it opens, under "Source Tracking": how the applicant heard of the job
      const src = [...root.querySelectorAll('select[id*="sourceType" i], select[id*="recruitmentSource" i]')];
      for (const e of src) {
        const l = [...document.querySelectorAll('label')].find((x) => x.htmlFor === e.id), said = words(l).replace(/[\s.]*(required)?[\s.]*$/i, '');
        if (said && e.getClientRects().length) did = call(e, `How did you hear about this job? — ${said}`) || did;
      }
      // "Social Media" only opens Facebook, LinkedIn and Twitter (HDR, D.R. Horton): with the employer's own site in the list it isn't offered
      if (src[0] && [...src[0].options].some((o) => /\bweb ?site\b|\bcareers? (site|page)\b/i.test(o.text)))
        for (const o of src[0].options) if (/^social\b/i.test(o.text)) { o.text = `Select a list: ${o.text}`; did = true; }
      // "You must provide an explanation for the answer "Yes"." (Zions, 2026-12-30): the box under that question has no star, and until then
      // nobody can know that it is wanted
      const must = [...words(root.body || root).matchAll(/must provide an explanation for the answer ["“]([^"”]{1,60})["”]/gi)].map((m) => m[1].trim().toLowerCase());
      // only the box right under that answer: any other question in between, answered or not, ends it, and so does a box with a question of its own
      let last = '', group = null;
      const why = /\b(explain|explanation|details?|describe|elaborate|specify)\b/i, own = /\?|^\W*(why|what|how|which|list)\b/i;
      if (must.length) for (const e of root.querySelectorAll('input, select, textarea')) {
        if (e.type === 'radio') {
          if (e.name !== group) { group = e.name; last = ''; }
          if (e.checked) last = words((e.labels || [])[0]).trim();
        } else if (e.type === 'hidden' || !e.getClientRects().length) continue;
        else if (e.tagName !== 'TEXTAREA') { group = null; last = e.tagName === 'SELECT' ? ((e.options[e.selectedIndex] || {}).text || '').trim() : ''; }
        else {
          const said = words([...document.querySelectorAll('label')].find((x) => e.id && x.htmlFor === e.id)).trim();
          group = null;
          if (last && must.includes(last.toLowerCase()) && !e.value.trim() && (!said || why.test(said) && !own.test(said))) {
            did = set(e, 'aria-required', 'true') || did;
            did = call(e, `If ${last}, please explain`) || did;
          }
          last = '';
        }
      }
      // A box that suggests names as one types, with a "Select" link beside it: some employers take the typed words (HDR, Lockton), Textron (2027-01-01)
      // sent the page back, "The value you have entered in the field "School or University" is not valid. Please click "Select"". From then on it is
      // one to pick from; the site keeps what was picked in a hidden box of its own, and words without that are none. Only school and major: an employer
      // the list doesn't have would become its nearest neighbour there
      const bad = [...words(root.body || root).matchAll(/value you have entered in the field ["“]([^"”]{1,80})["”] is not valid\. Please click ["“]Select["”]/gi)].map((m) => m[1].trim().toLowerCase());
      if (bad.length) for (const e of root.querySelectorAll('input.sugInput-input:is([id$="education_Institution"], [id$="education_Program"])')) {
        const kept = document.getElementById(e.id + '-hidden'), l = [...document.querySelectorAll('label')].find((x) => x.htmlFor === e.id);
        if (!kept || kept.value || !bad.includes(words(l).replace(/[\s.]*(required)?[\s.]*$/i, '').trim().toLowerCase())) continue;
        did = set(e, 'role', 'combobox') || did;
        if (e.value) { e.value = ''; did = true; }
      }
      return did;"""

    def __init__(self) -> None:
        super().__init__()
        self._leave: set[str] = set()  # optional boxes whose text the site found too long
        self._opened: list[str] = []  # the steps of the form this visit has been on
        self._as = ""  # the name this visit gave the resume, when its own isn't taken any more
        self._chosen = ""  # the name that stood in an upload box when Next was pressed; known to be there once that step is behind
        self._full: set[str] = set()  # names the site has refused during this visit
        self._no_upload = False  # the site has this very file: nothing is sent, the step for files ticks it
        self._mine: set[str] = set()  # the boxes of the upload step that are answered here and not by the planner
        self._put_at = ""  # the step where this resume lay in an upload box: not up before that step is behind
        self._was: str | None = None  # what the record said about this job before this visit changed it
        self._unread = False  # nothing was sent, and this draft never had this resume: has it any schools and jobs?
        self._adds: set[str] = set()  # "Add Education", "Add Work Experience": the links seen on the way

    @staticmethod
    def _steps(page: Page) -> list[dict]:
        """The bar's steps; of two with the same name the second is another one."""
        steps, names = page.evaluate(_STEPS_JS), []
        for s in steps:
            names.append(s["name"])
            if (n := names.count(s["name"])) > 1:
                s["name"] += f"（第 {n} 个）"
        return steps

    def from_the_start(self, page: Page) -> bool:
        """A draft opens at the step it was left at. HDR's opened on its last page: nobody had read this time what the
        steps before it say, the statement signed there among them. So every visit begins at the first step."""
        steps = self._steps(page)
        at = next((i for i, s in enumerate(steps) if s["here"]), None)
        if at is None:
            return False
        if at and not self._opened and steps[0]["link"]:
            self._opened = [""]  # only once: a site that opens the same step again goes on from there, and check_before_submit() says no
            log.info("   草稿停在「%s」，退回第一步，从头重新看一遍", steps[at]["name"])
            page.locator(f'[id="{steps[0]["link"]}"]').first.evaluate("e => e.click()")
            settle(page, 4000)
            return True
        if steps[at]["name"] not in self._opened:
            self._opened.append(steps[at]["name"])
        return False

    def relevant(self, f: dict) -> bool:
        if f["kind"].startswith("checkbox") and re.search(r"(^|— )(Relevant Files|Resume) — \S", f.get("label") or ""):
            return False
        if self._no_upload and f["kind"] == "file" and f.get("label") in self._mine:
            return False
        return f.get("label") not in self._leave and super().relevant(f)

    def filled(self, f: dict) -> bool:
        return f.get("label") in self._mine or super().filled(f)

    def save(self, page: Page, ctx) -> None:
        """HDR keeps every resume it was ever sent: the second application there would have gone out with the first one's,
        or with none. A click can draw the list anew, so it is read again after each."""
        self._adds |= set(page.evaluate(_ADDS_JS))
        here = self._where(page, ctx)
        if self._in_a_box(page, ctx):
            self._chosen = self._as or ctx.resume_pdf.name
        elif here and here == self._put_at:
            self._chosen = ""  # the site gave the step back, and nothing lies in its box now
        called = self._called(page, ctx) if ctx.resume_pdf is not None else ""
        for _ in range(12):
            wrong = page.evaluate(_TICKS_JS, [Path(called).stem, [*self._on_site(page, ctx), ctx.resume_pdf.name]]) if called else []
            if not wrong:
                return
            page.locator(f'[id="{wrong[0]}"]').first.click(timeout=5000)
            settle(page, 1500)
        log.info("   附件表里的勾没有改对")  # check_before_submit() reads the list once more

    def prepare(self, page: Page, ctx) -> bool:
        """References come as an open, empty entry whose boxes are required: with none demanded the entry is removed. Horton's got the
        applicant's own name and address."""
        if self._opened and self._steps(page):  # noted once the step that took it is behind; without a bar nothing tells where this is
            self._sent_up(page, ctx, past=self._behind(page, ctx))
        gone = page.locator('a[id$="cmdRemoveReference"]:visible')
        if gone.count():
            if WANTS_PEOPLE.search(" ".join(page.locator("body").inner_text(timeout=5000).split())):
                raise Blocked("这家必须填推荐人，资料里没有，请手动投")
            before = gone.count()
            gone.last.click(timeout=8000)
            settle(page, 3000)
            if gone.count() >= before:
                raise Blocked("推荐人那一栏的空表单去不掉，请手动投")
            log.info("   推荐人可以不填，去掉了空的那一条")
            return True
        if self._no_certificate(page, ctx):
            return True
        return super().prepare(page, ctx)

    def _in_a_box(self, page: Page, ctx) -> bool:
        return getattr(ctx, "resume_pdf", None) is not None and (self._as or ctx.resume_pdf.name) in page.evaluate(_IN_BOXES_JS)

    def _where(self, page: Page, ctx) -> str:
        """The step that is open, noted when this resume lies in one of its boxes."""
        here = next((x["name"] for x in self._steps(page) if x["here"]), "")
        if here and self._in_a_box(page, ctx):
            self._put_at = here
        return here

    def _behind(self, page: Page, ctx) -> bool:
        """Whether the step that takes the resume is done. Not while that step is open: "could not be uploaded" would leave the older file of that
        name there, noted as this one, and the next visit would tick it."""
        here = self._where(page, ctx)
        return not (here and here == self._put_at) and not RESUME_STEP.search(here)

    def _no_certificate(self, page: Page, ctx) -> bool:
        """"Certification 1" stands open and empty on a step of its own, no star on it. The resume has no
        certificate: every row goes, with whatever an earlier visit left in it. One that has to be filled is the person's."""
        from ..resume import structured
        if not page.locator('a[id*="Certification"]:visible').count() or any(re.match(r"(?i)certif|licen", k) for k in structured(ctx.row["resume"]) or {}):
            return False
        gone = page.locator('a[id$="cmdRemoveCertification"]:visible')
        before = gone.count()
        if WANTS_PAPERS.search(" ".join(page.locator("body").inner_text(timeout=5000).split())) or before and gone.evaluate_all(
                """as => as.some((a) => (a.closest('fieldset') || a.parentElement).querySelector('.mandatory-img, .requiredimg, [aria-required="true"], [required]'))"""):
            raise Blocked("这家必须填证书或执照，资料里没有，请手动投")
        if not before:
            return False
        while before:  # all of them at once: with three, one still stood there when "Save and Continue" was pressed
            gone.last.click(timeout=8000)
            settle(page, 3000)
            if (left := gone.count()) >= before:
                raise Blocked("证书那一栏的空表单去不掉，请手动投")
            before = left
        log.info("   没有证书，去掉了空的那一条")
        return True

    def _paper(self, page: Page, ctx) -> bool:
        """The government's form CC-305 as a sheet in a frame of its own, which the page around it doesn't show as boxes:
        name, date and one of three ticks. The site itself takes them out of the frame when "Save and Continue" is pressed. Any other sheet is the
        person's to read: a name written there signs it."""
        sheet = page.locator("iframe#document-html-viewer:visible")
        if not sheet.count():
            return False
        if sheet.count() > 1:
            raise Blocked("这一步有几张内嵌的表，程序分不清，请手动填")
        try:
            paper = json.loads(page.locator("input.pdf-data").first.input_value(timeout=3000))
            boxes = [f for p in paper["pages"] for f in p["fields"] if f.get("editable")]
        except (PlaywrightError, ValueError, KeyError, TypeError):
            raise Blocked("这一步是一张内嵌的表，程序读不懂，请手动填") from None
        ticks = [f for f in boxes if f["fieldType"] == "checkbox"]
        rest = [f for f in boxes if f["fieldType"] != "checkbox" and f.get("required")]
        name = next((f for f in rest if f["accessibilityText"].strip() == "Name"), None)
        date = next((f for f in rest if f["accessibilityText"].strip() == "Date" and f.get("dateField")), None)
        title = " ".join(re.sub(r"<[^>]+>", " ", paper.get("accessibilityText") or "").split())
        if not re.match(r"Voluntary Self-Identification of Disability\b.{0,20}\bCC-305\b", title) or len(ticks) != 3 or not name or not date or len(rest) != 2 \
                or not all("disability" in f["accessibilityText"] or forms._DECLINES.match(f["accessibilityText"].strip()) for f in ticks):
            raise Blocked(f"这一步是一张内嵌的表（{title[:60]}），程序不认识，请手动填")
        said, options = str(config.profile()["eeo"]["disability"]), [f["accessibilityText"] for f in ticks]
        want = next((o for o in options if forms._DECLINES.match(o.strip())), None) if forms._DECLINES.match(said) else forms.best_option(said, options, fuzzy=False)
        if not want:
            raise Blocked("残疾自愿表的三个选项里没有资料里写的那一个，请手动填")
        today = answers.today()
        day = {"M/d/yy": f"{today.month}/{today.day}/{today:%y}", "M/d/yyyy": f"{today.month}/{today.day}/{today.year}", "MM/dd/yyyy": f"{today:%m/%d/%Y}"}.get(paper.get("dateFormat"))
        if not day:
            raise Blocked(f"残疾自愿表要的日期写法没见过：{paper.get('dateFormat')}，请手动填")
        who = config.profile()["name"]
        frame = sheet.first.element_handle().content_frame()
        box = lambda f: frame.locator(f'[id="{f["fieldId"]}{"-shadow" if f["fieldType"] == "checkbox" else ""}"]').first  # noqa: E731
        frame.locator("input").first.wait_for(state="attached", timeout=10000)  # an empty frame, still loading, was taken for another sheet
        shown = " ".join(frame.locator("body").inner_text(timeout=5000).split())  # what the sheet itself prints, not what the page says about it
        if "Self-Identification of Disability" not in shown or "CC-305" not in shown or answers._GIVES_UP.search(shown):
            raise Blocked("这一步内嵌的表和它的说明对不上，或者还印着别的条款，请手动填")
        did = page.evaluate(_UNTIED_JS)
        for f, value in ((name, f"{who['first']} {who['last']}"), (date, day)):
            if box(f).input_value(timeout=5000) != value:
                box(f).fill(value)
                box(f).press("Tab")  # a calendar opens under the date and would lie over the ticks
                did = True
        for f in sorted(ticks, key=lambda f: f["accessibilityText"] == want):  # the wanted one last: ticking one may clear the others
            if box(f).is_checked() != (f["accessibilityText"] == want):
                box(f).click(timeout=5000)
                did = True
        # the page around it reads "Yes" out of the ticked box, not the tick
        if box(date).input_value() != day or [f["accessibilityText"] for f in ticks if box(f).is_checked()] != [want] \
                or [f["accessibilityText"] for f in ticks if box(f).evaluate("e => e.value") == "Yes"] != [want]:
            raise Blocked("残疾自愿表填了以后和要填的不一样，请手动填")
        if did:
            log.info("   残疾自愿表（内嵌的那张）填好了：%s", want)
            for label, kind, value in (("Name", "text", f"{who['first']} {who['last']}"), ("Date", "text", day), ("Please check one of the boxes below", "radio", want)):
                ctx.qa.append({"label": f"Voluntary Self-Identification of Disability — {label}", "kind": kind, "value": value, "basis": "fact", "error": None, "nth": 0})
        return did

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """The review page lists the files. A draft opens again after its first step, so the upload may have been an earlier visit's."""
        steps = self._steps(page)
        if steps and ctx.resume_pdf is not None and self._chosen:  # it went up in the last step before this one, and no box in between asked prepare()
            self._sent_up(page, ctx, past=self._behind(page, ctx))
        want = Path(called := self._called(page, ctx)).stem if ctx.resume_pdf is not None else ""
        there = self._on_site(page, ctx).get(ctx.resume_pdf.name, {}).get("sha") if want else None
        said = super().check_before_submit(page, ctx)  # first: the file added to ctx.qa below is nothing anybody has read
        if self._unread and not (unread := self._not_read(page, ctx)):
            self._unread = False
        elif self._unread:
            said += unread
        if not steps:  # an employer whose pages are built differently: then nothing tells whether the draft opened on its last page
            said.append("提交页上看不到步骤条，没法确认前面每一步这一次都看过")
        elif unread := [s["name"] for s in steps if not s["here"] and s["name"] not in self._opened]:
            said.append(f"这几步这一次没有打开看过：{'、'.join(unread)[:200]}")
        rows = [r for r in page.evaluate(_FILES_JS) if len(r) == 3]
        on = [name for relevant, _, name in rows if relevant.lower() == "yes"]
        if not rows and self._takes_one_file_only(page, steps):
            if not want or self._sent_up(page, ctx) != self._this(ctx):
                said.append("这家只在第一步收简历，没有这次传上去的记录")
            elif not any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") for q in ctx.qa):
                ctx.qa.append({"label": "Resume Upload（上一次来的时候传的）", "kind": "file", "value": "resume", "basis": "kept", "error": None, "nth": 0})
        elif want not in [Path(n).stem for n in on]:
            said.append(f"提交页列出的附件里没有这次的简历（{'、'.join(on)[:120] or '一个都没有'}）")
            if self._no_upload and called not in [r[2] for r in rows]:  # the record was wrong, or somebody deleted the file there: it goes up at the next visit
                self._note(lambda known: (known.pop(f"{urlsplit(page.url).hostname} {ctx.row['id']}", None), known.setdefault(
                    f"{urlsplit(page.url).hostname} files", {}).update({called: {**self._on_site(page, ctx).get(called, {}), "sha": ""}})))
        elif not any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") for q in ctx.qa):
            ctx.qa.append({"label": "Relevant Files（草稿里已经有的文件）", "kind": "file", "value": "resume", "basis": "kept", "error": None, "nth": 0})
        if want and there is not None and called == ctx.resume_pdf.name and there != self._sha(ctx) and not getattr(ctx, "letter_inside", False):
            said.append(f"网站上的 {called} 是改过以前的旧简历，这次的没有传上去" if there else f"说不准网站上的 {called} 是不是这一份，这次的没有传上去")
        if want and called != ctx.resume_pdf.name:  # the record keeps the file's own name; whoever checks the form finds the other one on the page
            for q in ctx.qa:
                if q["kind"] == "file" and q["value"] == "resume" and not q.get("error") and called not in q["label"]:
                    q["label"] += f"（网站上的名字：{called}）"
        mine = {ctx.resume_pdf.name, *self._on_site(page, ctx)} if want else set()
        others = [n for n in on if (re.match(r"(?i)resume", n) or n in mine) and Path(n).stem != want]
        return said + [f"还挂着另一份简历：{n}" for n in others]

    def _not_read(self, page: Page, ctx) -> list[str]:
        """The site reads schools and jobs out of the file it is sent. This time none was sent, for a draft that never had it: whether the site brings
        them along from the last application nobody has seen yet. Every one of them has to be there, or
        the person is asked. A form that has no such section is as it always was (HDR)."""
        from ..resume import structured
        data, out = structured(ctx.row["resume"]) or {}, []
        said = forms.norm(page.locator("body").inner_text(timeout=5000))
        asked = [*(s["name"] for s in self._steps(page)), *self._adds]
        for where, key, name, title, box in (("education", "education", "school", "学历", "school|university|college|institution"),
                                             ("work experience", "experience", "company", "工作经历", r"employer|company|organi[sz]ation")):
            # the company's box is only called "Employer", Trinity's for the school "Name of School"
            shown = {str(f.get("value") or "").strip() for f in ctx.seen if re.match(rf"(?i)({where} \d+ — )?(name of )?(the )?({box})\b", f.get("label") or "")} - {""}
            rows = any(re.match(rf"(?i){where} \d+ — ", f.get("label") or "") for f in ctx.seen)
            if not rows and not any(SECTIONS[where].search(x) for x in asked):
                continue
            there = lambda x: any(forms.best_option(x, [v], fuzzy=False) or key == "education" and forms.same_school(x, [v]) for v in shown) or forms.norm(x) in said  # noqa: E731
            missing = [x for e in data.get(key) or [] if (x := re.split(r"\s+[—-]\s+", e.get(name) or "")[0] if key == "experience" else e.get(name) or "") and not there(x)]
            if key == "education":
                missing = missing[sum(forms.is_unlisted_school(v) for v in shown):]  # "Other": the school isn't in this employer's list
            if missing:
                out.append(f"这次没有传简历，网站也就没有读它：{title}里没有 {'、'.join(missing)}，请手动投")
        return out

    @staticmethod
    def _takes_one_file_only(page: Page, steps: list[dict]) -> bool:
        """Lockton takes the resume in its very first step, "Resume Upload", and has neither a step for files nor a list of them on
        the review page. That step is gone from the bar once it is done."""
        return bool(steps) and not any(FILES_STEP.search(s["name"]) for s in steps) and not re.search(
            r"(?i)relevant files|\battach(ed|ments?)\b", page.locator("body").inner_text(timeout=5000))

    @staticmethod
    def _this(ctx) -> str:
        """The resume's name and its content: a corrected one keeps its name, and the draft would still hold the old one."""
        return f"{ctx.resume_pdf.stem} {TaleoForm._sha(ctx)}".strip()

    @staticmethod
    def _sha(ctx) -> str:
        try:
            return hashlib.sha256(ctx.resume_pdf.read_bytes()).hexdigest()[:16]
        except OSError:
            return ""

    @staticmethod
    def _noted() -> dict:
        try:
            known = json.loads((config.DATA_DIR / "taleo_resumes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        sound = lambda k, v: isinstance(v, dict) and all(isinstance(f, dict) for f in v.values()) if k.endswith(" files") else isinstance(v, str)  # noqa: E731
        return {k: v for k, v in known.items() if sound(k, v)} if isinstance(known, dict) else {}

    @classmethod
    def _note(cls, change) -> dict:
        """The record after `change` was made to it; several applications run at once."""
        path = config.DATA_DIR / "taleo_resumes.json"
        with path.with_suffix(".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            known = cls._noted()
            change(known)
            part = path.with_suffix(f".{os.getpid()}.tmp")
            part.write_text(json.dumps(known, ensure_ascii=False, indent=0), encoding="utf-8")
            part.replace(path)
        return known

    def _on_site(self, page: Page, ctx) -> dict[str, dict]:
        """What this employer's site has under each name: the content that went up last ("sha"), and whether it takes that name again ("full")."""
        known, host, own = self._noted(), urlsplit(page.url).hostname, ctx.resume_pdf
        files = {n: dict(f) for n, f in (known.get(f"{host} files") or {}).items()}
        if "sha" not in files.get(own.name, {}):  # sent before names were noted: every job's upload there has to say the same
            said = {v.rpartition(" ")[2] for k, v in known.items() if k.startswith(f"{host} ") and isinstance(v, str) and v.rpartition(" ")[0] == own.stem}
            if len(said) == 1:
                files.setdefault(own.name, {})["sha"] = said.pop()
        return files

    def _held(self, page: Page, ctx) -> str:
        """The name under which the site has this very resume, word for word; "" when that isn't certain."""
        files, this = self._on_site(page, ctx), self._sha(ctx)
        return next((n for n in (ctx.resume_pdf.name, *files) if this and files.get(n, {}).get("sha") == this), "")

    def _called(self, page: Page, ctx) -> str:
        return self._as or self._held(page, ctx) or ctx.resume_pdf.name

    def once_is_enough(self, page: Page, snap: Snapshot, ctx) -> bool:
        """"You cannot update the file … A file can be updated a maximum of 5 times": every visit to every job
        there had sent the resume anew, and the seventh time both jobs still open stood at their first step for good. The site keeps the file
        for all its jobs, and a draft keeps the schools and jobs read from it. So where files have a step of their own, which ticks this one by its
        name (save(), check_before_submit()), it isn't sent again for a draft that has had it, nor once the name is used up. What the site has under
        that name must be this very file; otherwise, and where that first step is the only place for a resume, it goes up under another name."""
        if getattr(ctx, "resume_pdf", None) is None or getattr(ctx, "letter_inside", False):
            return False
        own, sending = ctx.resume_pdf.name, self._as or ctx.resume_pdf.name
        said = {m.strip() for m in FULL.findall(" ".join(" ".join([*snap.errors, snap.text]).split()))}
        refused = sending in said and sending not in self._full
        ask = next((f for f in snap.fields if f["kind"] == "radio" and any(NO_UPLOAD.match(o) for o in f.get("options") or [])
                    and ITS_RESUME.search(" ".join([f.get("label") or "", *f["options"]]))), None)
        if not refused and (ask is None or self._as or self._no_upload):
            return False
        if refused:
            self._full.add(sending)
            self._chosen, self._no_upload = "", False
            if self._was is not None:  # noted during this visit, for the very upload that is refused now
                key, was, self._was = f"{urlsplit(page.url).hostname} {ctx.row['id']}", self._was, None
                self._note(lambda known: known.update({key: was}) if was else known.pop(key, None))
            had = self._on_site(page, ctx).get(sending, {}).get("sha", "")
            self._note(lambda known: known.setdefault(f"{urlsplit(page.url).hostname} files", {}).update({sending: {"sha": had, "full": True}}))
            for q in ctx.qa:  # or it would pass for sent
                if q["kind"] == "file" and q["value"] == "resume" and not q.get("error") and q.get("basis") != "kept":
                    q.update(kind="note", value=f"（网站没有收：{sending} 这个名字传满次数了）")
        files, held = self._on_site(page, ctx), self._held(page, ctx)
        used_up = files.get(own, {}).get("full", False)
        a_step_for_files = any(FILES_STEP.search(s["name"]) for s in self._steps(page))
        had_it = self._noted().get(f"{urlsplit(page.url).hostname} {ctx.row['id']}") == self._this(ctx)
        if ask is not None and held and a_step_for_files and (used_up or had_it):
            self._answer_upload(page, ctx, ask, want=False)
            self._as, self._no_upload, self._unread = "", True, not had_it
            said = f"网站上已经有这份简历（{held}），没有再传一次，到附件那一步勾上它"
            ctx.seen.append({"label": "Resume Upload", "kind": "note", "value": f"（{said}）", "nth": 0, "required": False, "note": "", "options": []})  # the last check reads "I do not want to upload a resume"
            log.info("   %s", said)
            return True
        if not used_up:
            return False
        new = [f for n, f in files.items() if re.fullmatch(rf"{re.escape(ctx.resume_pdf.stem)}_\d+{re.escape(ctx.resume_pdf.suffix)}", n)]
        if sum(bool(f.get("full")) and not f.get("sha") for f in new) > 1:  # refused the first time already: then it isn't the name
            raise Blocked(f"{own} 这个名字在这家传满次数了，换了两个名字也不收，请手动投")
        name = next(n for i in range(2, 100) if not files.get(n := f"{ctx.resume_pdf.stem}_{i}{ctx.resume_pdf.suffix}", {}).get("full"))
        if ask is not None:
            self._answer_upload(page, ctx, ask, want=True)
        box = page.locator(_OPEN_BOX)
        if box.count() != 1:
            raise Blocked(f"{own} 这个名字在这家传满次数了，换个名字也找不到上传的格子，请手动投")
        box.set_input_files({"name": name, "mimeType": mimetypes.guess_type(name)[0] or "application/octet-stream", "buffer": ctx.resume_pdf.read_bytes()}, timeout=15000)
        self._as, label = name, next((f["label"] for f in forms.snapshot(page, self.root).fields if f["kind"] == "file"), "Resume Upload")
        self._mine.add(label)
        ctx.qa.append({"label": label, "kind": "file", "value": "resume", "basis": "resume", "error": None, "nth": 0})
        log.info("   %s 这个名字在这家传满次数了，同一份简历改名 %s 上传", own, name)
        return True

    def _answer_upload(self, page: Page, ctx, ask: dict, want: bool) -> None:
        """Upload a resume or not. Both boxes of that question are then out of the planner's hands: it would choose the file once more."""
        option = next((o for o in ask["options"] if (re.search(r"(?i)upload|\bfile\b", o) and not NO_UPLOAD.match(o) if want else NO_UPLOAD.match(o))), None)
        if option is None or (err := forms.fill_field(page, ask, option, lambda v: None)):
            raise Blocked(f"第一步的“传不传简历”选不上（{option or '没有这一项'}），请手动投")
        settle(page, 1500)
        with contextlib.suppress(PlaywrightError):  # the click sends the page off, and the box is grey until the new one is there
            page.locator(_OPEN_BOX).first.wait_for(state="visible" if want else "hidden", timeout=10000 if want else 5000)
        self._mine |= {ask["label"], *(f["label"] for f in forms.snapshot(page, self.root).fields
                                       if f["kind"] == "file" and f["label"] and not re.search(r"(?i)letter|transcript|certificat", f["label"]))}
        ctx.qa.append({"label": ask["label"], "kind": ask["kind"], "value": option, "basis": "resume", "error": None, "nth": ask.get("nth", 0)})

    def _sent_up(self, page: Page, ctx, past: bool = True) -> str:
        """The resume that went up for this job, this time or on an earlier visit: a draft opens behind the step that took it. `past`: that
        step is done. Before that, one just chosen only crosses off another one noted earlier: nobody knows yet which of them the site keeps."""
        host, known = urlsplit(page.url).hostname, self._noted()
        key = f"{host} {ctx.row['id']}"
        if past and (name := self._chosen):
            self._chosen = ""
            # with this job's letter behind it, it has the resume's own name all the same: nothing for another job
            known = self._note(lambda k: k.setdefault(f"{host} files", {}).update({name: {"sha": "" if getattr(ctx, "letter_inside", False) else self._sha(ctx)}}))
        if getattr(ctx, "resume_pdf", None) is not None and any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") and q.get("basis") != "kept" for q in getattr(ctx, "qa", ())):
            files = self._on_site(page, ctx)
            # a file of that name in the list of a later step passes for sent; when it is known to be an older one, it wasn't
            old = files.get(ctx.resume_pdf.name, {}).get("sha") and not self._held(page, ctx) and any(FILES_STEP.search(s["name"]) for s in self._steps(page))
            if (this := self._this(ctx)) != known.get(key) and (past and not old and not self._unread or key in known):
                if self._was is None:
                    self._was = known.get(key, "")
                known = self._note(lambda k: k.update({key: this}) if past and not old and not self._unread else k.pop(key, None))
        return known.get(key, "")

    def too_long(self, page: Page, snap: Snapshot) -> bool:
        """D.R. Horton takes 25 letters in "Other education/training/skills" and says so only after the click: an optional box is left
        empty then, a required one is told its limit and answered again."""
        changed = False
        for label, most in TOO_LONG.findall(" ".join(snap.errors)):
            for f in snap.fields:
                row, _, name = f["label"].rpartition(" — ")  # "Work Experience 1 — Job Duties": the complaint names no entry (Schneider)
                if label not in (f["label"], name) or f["kind"] not in ("text", "textarea") or len(str(f.get("value") or "")) <= int(most):
                    continue
                box = page.locator(f'[data-ja-id="{f["id"]}"]').first
                box.evaluate("(e, n) => { e.maxLength = n; }", int(most))
                box.fill("", timeout=5000)
                again = f.get("required") or row.startswith("Work Experience ")  # what was done at a job is cut at a whole sentence, not dropped
                if not again:
                    self._leave.add(f["label"])
                log.info("   「%s」最多 %s 个字，%s", f["label"][:60], most, "重新写" if again else "不是必填，留空")
                changed = True
        return changed
