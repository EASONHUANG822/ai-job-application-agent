"""Cornerstone: no account. Two to eight steps on one
address, all drawn by script. The step that takes the resume lists what the site read in it, as rows of jobs, schools and skills."""
from __future__ import annotations

import logging
import re
import time

from playwright.sync_api import Page

from .adapters import Failed, Stalled, entry_dates_off, entry_problems, resume_targets, settle
from .ats_tidy import TidyAdapter
from .forms import Snapshot

log = logging.getLogger("jobagent")
READ_SECONDS = 60
_JOB = re.compile(r"(/ux/ats/careersite/\d+)/(?:home/)?requisition/(\d+)(?:/application)?/?(?=\?|#|$)")
_BUSY_JS = "() => [...document.querySelectorAll('.p-preloader, .p-loading')].some((e) => e.getClientRects().length)"
_BLANK_JS = "() => document.body.innerText.trim().length < 400"
# the parts of the form that have rows, each under its heading, in the page's order: what they are, how many rows, and the links
# "Add Education" and "Delete Education" under the heading "Education". Columns alone don't say what a part is: references have a "Company"
# too, certificates an "Institution". Manhattan Construction asks for the "Name of School (High School, College, Other)": its schools were
# taken for a part that has to be empty, and the job stopped
_ASIDE_JS = r"""const aside = (title) => /\b(references?|referees?|documents?|attachments?)\b/i.test(title)
    || /\b(volunteer\w*|military)\b/i.test(title) && !/^(work|employment|professional)\b/i.test(title)
    || /\b(certificat\w*|licen[cs]\w*|designations?|skills?|languages?|awards?)\b/i.test(title) && !/\b(education|schools?|experience|employment|work history)\b/i.test(title);"""
_PARTS_JS = _ASIDE_JS + r"""
  const words = (e) => ((e && e.innerText) || '').replace(/\s+/g, ' ').trim();
  const parts = () => { const all = [], school = (n) => !/\bhigh ?school\b/i.test(n) || /\b(college|universit\w*|other)\b/i.test(n);
    for (const e of document.querySelectorAll('h2, label[for^="$resume-field_"], a[role="button"], button')) {
      const p = all[all.length - 1], said = words(e), does = (what) => said.toLowerCase() === `${what} ${p.title}`.toLowerCase();
      if (e.matches('h2')) all.push({ title: said, names: [], rows: new Set(), drop: [] });
      else if (!p) continue;
      else if (e.matches('label')) { p.names.push(said); p.rows.add(e.htmlFor.split('_')[2]); }
      else if (does('add')) p.add = e;
      else if (does('delete')) p.drop.push(e);
    }
    const has = (p, rx) => p.names.some((n) => rx.test(n));
    return all.filter((p) => p.add || p.rows.size).map((p) => ({ ...p, rows: p.rows.size,
      kind: aside(p.title) ? 'other' : has(p, /^(company|employer)\b/i) ? 'work' : p.names.some((n) => /^(name of (the )?)?(institution|school|university|college)\b/i.test(n) && school(n) && school(p.title)) ? 'edu' : p.names.length ? 'other'
        : /\b(education|schools?)\b/i.test(p.title) ? 'edu' : /\b(experience|employment|work history)\b/i.test(p.title) ? 'work' : 'other' })); };"""
_COUNT_JS = "() => { " + _PARTS_JS + " return parts().map((p) => [p.kind, p.rows, p.title]); }"
_REBUILD_JS = "async (want) => { " + _PARTS_JS + r"""
  const until = async (i, n) => { for (let t = 0; t < 80; t++) { const p = parts()[i]; if (p && p.rows === n) return true; await new Promise((r) => setTimeout(r, 40)); } return false; };
  for (let i = 0; i < parts().length; i++) {
    const kind = parts()[i].kind;
    for (let p = parts()[i]; p.drop.length; p = parts()[i]) {
      p.drop[p.drop.length - 1].click();
      if (!(await until(i, p.rows - 1))) return p.title;
    }
    if (parts()[i].rows > (want[kind] || 0)) return parts()[i].title;
    for (let n = parts()[i].rows + 1; n <= (want[kind] || 0); n++) {  // Turner's first school has no "Delete": it stays, to be filled over
      if (!parts()[i].add) return parts()[i].title;
      parts()[i].add.click();
      if (!(await until(i, n))) return parts()[i].title;
    }
  }
  return '';
}"""
_DATES_JS = r"""() => [...document.querySelectorAll('.p-input-wrapper')].filter((w) => w.querySelector('.p-calendar')).map((w) => w.querySelector('input'))
  .filter((e) => e && e.getClientRects().length && !e.disabled && !e.readOnly && !e.dataset.jaDate).map((e) => {
    // a number no box had before: rows added later were counted from 0 again, and the first job's box, which had that number still, got the
    // third one's date (Manhattan Construction starts with two empty rows, 2026-12-31)
    const i = window.jaWhen = (window.jaWhen || 0) + 1;
    e.setAttribute('data-ja-when', i);
    return [i, e.value, (e.id.match(/^\$resume-field_(\d+)_\d+_(\d+)/) || []).slice(1).join(' ') || `own ${i}`]; })"""
_HOW = re.compile(r"(?i)\b((?:mm|dd|yyyy)(?:/(?:mm|dd|yyyy)){1,2})\b")
_NO_DATE = re.compile(r"(?i)\bvalid date\b")


class Cornerstone(TidyAdapter):
    name = "cornerstone"
    HOSTS = ("csod.com",)
    # A row's boxes are "$resume-field_0_2_1" (part, row, column) and bear the column's bare name, each employer its own: "Position",
    # "Job Title". The common reader takes a hidden name before the label. The employer's own questions are named in raw HTML,
    # "What is your desired salary?<a style=…>*</a>", and one of them takes only a number (Barge)
    TIDY = _ASIDE_JS + r"""
      let did = false, names = document.getElementById('ja-names');
      const call = (box, said) => {
        if (!names) { names = document.createElement('div'); names.id = 'ja-names'; names.hidden = true; document.body.append(names); }
        if (!box.dataset.jaName) box.dataset.jaName = `ja-name-${window.jaNames = (window.jaNames || 0) + 1}`;
        let s = document.getElementById(box.dataset.jaName);
        if (!s) { s = document.createElement('span'); s.id = box.dataset.jaName; names.append(s); }
        if (s.textContent !== said) { s.textContent = said; did = true; }
        did = set(box, 'aria-labelledby', s.id) || did;
        return s.id;
      };
      for (const e of root.querySelectorAll(':is(input, textarea, select)[aria-label*="<"]:not([id^="$resume-field_"])'))
        call(e, new DOMParser().parseFromString(e.getAttribute('aria-label'), 'text/html').body.textContent.replace(/\s+/g, ' ').trim());
      for (const e of root.querySelectorAll('.p-viewSF-psqnumeric input')) did = set(e, 'inputmode', 'decimal') || did;
      // boxes without a name were all one question: every place to work, and "I agree" with them (Barge)
      for (const e of root.querySelectorAll('input[type="checkbox"]:not([name])'))
        if (!e.closest('fieldset, [role="group"], [role="radiogroup"]')) did = set(e.closest('label') || e.parentElement, 'role', 'group') || did;
      // "Disclaimer", a text, and under it a bare Yes / No: the text is the question (Interfor's background report, 2026-12-28)
      for (const g of root.querySelectorAll('.p-view-applicationworkflowdisclaimeraction')) {
        const said = g.querySelector('.p-htmlviewer');
        if (!said) continue;
        said.id = said.id || 'ja-said-' + root.querySelectorAll('[id^="ja-said-"]').length;
        for (const e of g.querySelectorAll('[role="radiogroup"], [role="radiogroup"] label, input[type="radio"]')) did = set(e, 'data-ja-terms', said.id) || did;
      }
      const COLUMNS = [[/^(company|employer)( name)?$/i, 'Company'], [/^(job |position )?title$|^position( title)?$|^role$/i, 'Job Title'],
        [/^(institution|school|university|college)( name)?$|^university ?\/ ?college$|^name of (the )?(institution|school|university|college)( ?\([^()]*\))?$/i, 'School or University'],
        [/^(academic )?major$|^(area|field) of study$/i, 'Field of Study'], [/^(job )?(responsibilities|duties)\b.{0,30}$|^(role )?description$/i, 'Description']];
      const parts = {};
      let head = '';
      for (const l of root.querySelectorAll('h2, label[for^="$resume-field_"]')) {
        if (l.matches('h2')) { head = words(l); continue; }
        const [, part, row] = l.htmlFor.split('_'), box = document.getElementById(l.htmlFor), said = words(l), name = said.replace(/\s*\*\s*$/, '');
        if (!box) continue;
        const p = parts[part] = parts[part] || { rows: [], boxes: [], kind: '', aside: aside(head),
          title: /\breferences?\b/i.test(head) ? 'Reference' : /\bskills?\b/i.test(head) ? '' : head };
        const high = (n) => /\bhigh ?school\b/i.test(n) && !/\b(college|universit\w*|other)\b/i.test(n);  // a university is no answer there
        const own = p.aside || high(head) || high(name) ? '' : (COLUMNS.find(([rx]) => rx.test(name)) || [])[1];
        if (!p.rows.includes(row)) p.rows.push(row);
        if (own === 'Company') p.kind = 'Work Experience';
        if (own === 'School or University') p.kind = 'Education';
        p.boxes.push([box, row, own || name, said !== name]);
      }
      for (const [part, p] of Object.entries(parts)) for (const [box, row, name, must] of p.boxes) {
        const id = call(box, `${p.kind || p.title || 'Part ' + part} ${p.rows.indexOf(row) + 1} — ${name}${must ? '*' : ''}`);
        if (box.type === 'checkbox') did = set(box.closest('label') || box.parentElement, 'aria-labelledby', id) || did;
        if (window.jaRows && p.kind === 'Work Experience') did = set(box, 'data-ja-own-row', '1') || did;  // the n-th is the resume's n-th job
      }
      return did;
    """

    def start_url(self, row) -> str:
        return _JOB.sub(r"\1/home/requisition/\2", row["url"])

    def form_url(self, page: Page, row) -> str:
        return _JOB.sub(r"\1/requisition/\2/application", row["url"])

    def drawn(self, page: Page) -> None:
        settle(page, 1500)
        end = time.time() + 15
        while time.time() < end and (page.evaluate(_BUSY_JS) or page.evaluate(_BLANK_JS)):
            page.wait_for_timeout(300)

    def resume_read(self, page: Page, first: int = 0) -> None:
        """A spinner turns for about five seconds, then the rows are there."""
        super().resume_read(page, 800)
        end, calm = time.time() + READ_SECONDS, 0
        while calm < 3:
            calm = 0 if page.evaluate(_BUSY_JS) else calm + 1
            if time.time() > end:
                raise Stalled(f"网站读简历超过 {READ_SECONDS} 秒还没完，没有接着填")
            page.wait_for_timeout(300)

    def prepare(self, page: Page, ctx) -> bool:
        changed = self._own_rows(page, ctx)
        changed = super().prepare(page, ctx) or changed
        return self._ask_for_dates(page) or changed

    def _own_rows(self, page: Page, ctx) -> bool:
        """What the site read is wrong in every form seen: projects as past employers, 81 "skills" that each want a type and a level.
        Its rows go, and as many empty ones come as the resume has jobs and schools: resume_fill answers those in the resume's order."""
        want = resume_targets(ctx)
        if not any(want.values()) or not page.locator('button[aria-label^="Delete File"]').count() or page.evaluate("() => !!window.jaRows"):
            return False
        before = page.evaluate(_COUNT_JS)
        if not before:
            return False
        if stuck := page.evaluate(_REBUILD_JS, want):
            raise Failed(f"「{stuck[:40]}」那一栏里网站自己填的内容删不掉或加不上，没有接着填")
        kept = page.locator(':is(input:not([type="checkbox"]), textarea)[id^="$resume-field_"]')  # what the site wrote in a row that stays
        for box in kept.all():
            if box.is_visible() and box.input_value():
                box.fill("", timeout=5000)
                box.press("Tab")
        for box in page.locator('select[id^="$resume-field_"]').all():
            if box.is_visible() and box.input_value() and (blank := box.evaluate("e => [...e.options].findIndex((o) => !o.text.trim() || !o.value)")) >= 0:
                box.select_option(index=blank, timeout=5000)
        page.evaluate("() => { window.jaRows = true; }")
        log.info("   网站从简历里认出来的 %s 条都删了，按简历重新填", sum(n for _, n, _ in before))
        return True

    def _ask_for_dates(self, page: Page) -> bool:
        """MACOM takes 6/1/2024 only, the others 06/2024: a box says so once it was given something else."""
        how, changed = {}, False
        for i, value, column in page.evaluate(_DATES_JS):
            box = page.locator(f'input[data-ja-when="{i}"]').first
            if column not in how:
                box.fill("0", timeout=5000)
                box.press("Tab")
                page.wait_for_timeout(250)
                said = box.evaluate("e => (e.closest('.p-textbox') || e.closest('.p-input-wrapper')).innerText")
                box.fill(value, timeout=5000)
                box.press("Tab")
                how[column] = m[1].upper() if (m := _HOW.search(said)) else "MM/DD/YYYY" if _NO_DATE.search(said) else ""  # "Please enter a valid date." (Barge)
            if how[column]:
                box.evaluate("(e, how) => { e.dataset.jaDate = how; }", how[column])
                changed = True
        return changed

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        want, names = resume_targets(ctx), {"work": "工作经历", "edu": "教育经历"}
        problems = [f"{names[k]}有 {n} 段（简历上有 {want[k]} 段）" for k, n, _ in page.evaluate(_COUNT_JS) if want.get(k) and n != want[k]]
        undated = [f["label"] for f in snap.fields if re.match(r"Work Experience \d+ — Start Date$", f.get("label") or "") and not f.get("value")]
        return problems + entry_problems(snap, ctx) + entry_dates_off(snap, ctx) + ([f"这些经历字段是空的：{'；'.join(undated)}"] if undated else []) + super().check(page, snap, ctx)
