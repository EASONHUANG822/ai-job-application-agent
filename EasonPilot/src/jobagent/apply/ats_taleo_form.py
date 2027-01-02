"""Taleo Enterprise's application pages, once signed in (ats_taleo.py): six or seven steps, each saved by "Save and Continue". A red star in the label is all that says a box is required."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import logging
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
# applicant's own resumes stays ticked; other files are left as they are. Gives back the ids of the boxes that stand wrong
_TICKS_JS = r"""(want) => {
  const rows = [...document.querySelectorAll('table')].filter((t) => !t.querySelector('table') && /relevant files/i.test((t.tHead || t).innerText))
    .flatMap((t) => [...t.querySelectorAll('tr')]).map((r) => ({
      boxes: [...r.querySelectorAll('input[type="checkbox"]')], name: ((r.cells[2] || {}).innerText || '').trim() })).filter((r) => r.boxes.length && r.name);
  const ours = rows.find((r) => r.name.replace(/\.[^.]*$/, '') === want);
  if (!ours) return [];
  return rows.filter((r) => r === ours || /^resume/i.test(r.name)).flatMap((r) => r.boxes.filter((b) => b.checked !== (r === ours))).map((b) => b.id);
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
        return f.get("label") not in self._leave and super().relevant(f)

    def save(self, page: Page, ctx) -> None:
        """HDR keeps every resume it was ever sent: the second application there would have gone out with the first one's,
        or with none. A click can draw the list anew, so it is read again after each."""
        for _ in range(12):
            wrong = page.evaluate(_TICKS_JS, ctx.resume_pdf.stem) if ctx.resume_pdf is not None else []
            if not wrong:
                return
            page.locator(f'[id="{wrong[0]}"]').first.click(timeout=5000)
            settle(page, 1500)
        log.info("   附件表里的勾没有改对")  # check_before_submit() reads the list once more

    def prepare(self, page: Page, ctx) -> bool:
        """References come as an open, empty entry whose boxes are required: with none demanded the entry is removed. Horton's got the
        applicant's own name and address."""
        if self._opened and (steps := self._steps(page)):  # noted once the step that took it is behind; without a bar nothing tells where this is
            self._sent_up(page, ctx, past=not any(x["here"] and re.search(r"(?i)resume|\bcv\b", x["name"]) for x in steps))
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
        want = ctx.resume_pdf.stem if ctx.resume_pdf is not None else ""
        said = super().check_before_submit(page, ctx)  # first: the file added to ctx.qa below is nothing anybody has read
        steps = self._steps(page)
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
        elif not any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") for q in ctx.qa):
            ctx.qa.append({"label": "Relevant Files（草稿里已经有的文件）", "kind": "file", "value": "resume", "basis": "kept", "error": None, "nth": 0})
        others = [n for n in on if re.match(r"(?i)resume", n) and Path(n).stem != want]
        return said + [f"还挂着另一份简历：{n}" for n in others]

    @staticmethod
    def _takes_one_file_only(page: Page, steps: list[dict]) -> bool:
        """Lockton takes the resume in its very first step, "Resume Upload", and has neither a step for files nor a list of them on
        the review page. That step is gone from the bar once it is done."""
        return bool(steps) and not any(re.search(r"(?i)attach|files?\b|documents?\b", s["name"]) for s in steps) and not re.search(
            r"(?i)relevant files|\battach(ed|ments?)\b", page.locator("body").inner_text(timeout=5000))

    @staticmethod
    def _this(ctx) -> str:
        """The resume's name and its content: a corrected one keeps its name, and the draft would still hold the old one."""
        try:
            return f"{ctx.resume_pdf.stem} {hashlib.sha256(ctx.resume_pdf.read_bytes()).hexdigest()[:16]}"
        except OSError:
            return ctx.resume_pdf.stem

    def _sent_up(self, page: Page, ctx, past: bool = True) -> str:
        """The resume that went up for this job, this time or on an earlier visit: a draft opens behind the step that took it. `past`: that
        step is done. Before that, one just chosen only crosses off another one noted earlier: nobody knows yet which of them the site keeps."""
        path, key = config.DATA_DIR / "taleo_resumes.json", f"{urlsplit(page.url).hostname} {ctx.row['id']}"

        def noted() -> dict:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        known = noted()
        if getattr(ctx, "resume_pdf", None) is not None and any(q["kind"] == "file" and q["value"] == "resume" and not q.get("error") and q.get("basis") != "kept" for q in getattr(ctx, "qa", ())):
            if (this := self._this(ctx)) != known.get(key) and (past or key in known):
                with path.with_suffix(".lock").open("w") as lock:  # several applications run at once
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    known = noted()
                    if past:
                        known[key] = this
                    else:
                        known.pop(key, None)
                    part = path.with_suffix(f".{os.getpid()}.tmp")
                    part.write_text(json.dumps(known, ensure_ascii=False, indent=0), encoding="utf-8")
                    part.replace(path)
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
