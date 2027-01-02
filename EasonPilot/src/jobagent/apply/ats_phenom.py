"""Phenom's own application form, on the employer's address and marked ?ats=phenom: five to
seven steps, no account. Other employers' Phenom sites only lead to Workday or SuccessFactors; those links are followed when a job is found."""
from __future__ import annotations

import contextlib
import logging
import re
import time
from dataclasses import replace
from urllib.parse import parse_qsl, urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from . import forms, reuse
from .adapters import Failed, Skip, Stalled, Unconfirmed, already_applied_reason, entry_problems, resume_targets, settle
from .answers import _PLACEHOLDER, bare_pay, pay_number
from .ats_tidy import TidyAdapter
from .audit import correction
from .forms import Snapshot, _another_date, _slashes, close_calendars, fill_field, norm, own_site_option, same_school

log = logging.getLogger("jobagent")
SEQ = re.compile(r"(?i)/job/([A-Z0-9]+)(?:/|$)")  # CUWCUPUS80863EXTERNALENUS
# what the page says about this one box: not about the number next to it, no standing hint ("help-block", the label), not "this is a valid phone number"
_SAYS = r"""(e, of) => {
  const long = /max(imum)? length allowed is \d+ (digits|characters|numbers)|(number|phone) (should|must|can) ?not exceed (the )?max(imum)? length/i;  // AFL, Merz
  const bad = of ? new RegExp(of, 'i') : new RegExp(/should match pattern|(?<!\bis an? )valid (phone|mobile|telephone) number|(phone|mobile|telephone) number (is (in|not )|isn.t |must be )valid/.source + '|' + long.source, 'i');
  const cls = (n) => (n && n.getAttribute && n.getAttribute('class')) || '';
  const other = (n) => [...n.querySelectorAll('input, textarea')].some((o) => o !== e && !/^(hidden|checkbox|radio|button|submit|file)$/.test(o.type) && o.labels && o.labels.length);
  let at = e;
  while (at.parentElement && at.parentElement.tagName !== 'FORM' && !other(at.parentElement)) { at = at.parentElement; if (/field/.test(cls(at))) break; }
  const hint = (n) => { for (; n && n !== at; n = n.parentElement) if (n.tagName === 'LABEL' || /help|hint|descri|tooltip/i.test(cls(n) + ' ' + n.id)) return true; return false; };
  const red = (n) => { const c = (getComputedStyle(n).color.match(/[\d.]+/g) || []).map(Number); return c[0] > 140 && c[1] < 100 && c[2] < 100; };
  for (const n of at.querySelectorAll('*')) {
    if (!n.getClientRects().length || !bad.test(n.textContent) || [...n.children].some((c) => bad.test(c.textContent)) || /^(SCRIPT|STYLE)$/.test(n.tagName)) continue;
    let marked = red(n) || e.getAttribute('aria-invalid') === 'true';
    for (let p = n; p; p = p === at ? null : p.parentElement) marked = marked || /error|danger|invalid/i.test(cls(p)) || p.getAttribute('role') === 'alert';
    if (hint(n) && !marked) continue;
    return { pattern: /should match pattern/i.test(n.textContent), long: long.test(n.textContent), sure: marked || e.getAttribute('aria-invalid') !== 'false' };
  }
  return null; }"""
# One like "St. Paul" kept the whole step back
_LETTERS = r"only (alphabets?|alphabetic(al)? characters|letters)( and (white ?)?spaces?)? (is|are) allowed"
_FIGURES = r"(enter|use|only|must be) (a )?(numbers?|digits|numeric)( values?)?( only)?\b"
_TOWN = re.compile(r"(?i)^\W*(?:(?:home|current|mailing) )?(?:city|town|city ?/ ?town)\W*$")
# a phone beside the first one, for which there is no other number
_SECOND_PHONE = re.compile(r"(?i)^(?:.* — )?\W*(?:secondary|second|alternate|alternative|other|additional)\b.{0,12}\b(?:phone|mobile|cell|telephone)\b(?: ?(?:number|no\.?|type|ext(?:ension)?\.?|country code))?\W*(?:\(.*\)\W*)?$"
                           r"|^\W*(?:secondary|alternate|alternative) (?:contact )?number\W*$")
# "I consent to receive emails and informational text messages … participation is voluntary" (Acadia): that agrees to be written to, and to the terms of it
_MORE_THAN_MESSAGES = re.compile(r"(?i)\b(?:certif(?:y|ies)|attest|background (?:check|screen\w*|investigation)|(?:to process|process(?:ed|ing))\b.{0,60}\b(?:data|information|application)|"
                                 r"(?:data|information)\b.{0,60}\bprocess(?:ed|ing)|(?:true|accurate|correct)\b.{0,40}\b(?:true|accurate|correct|complete))\b")
_OPT_IN = re.compile(r"(?i)\b(?:receiv(?:e|ing)|send(?:ing)? me)\b.{0,80}?\b(?:e-?mails?|texts?|text messages?|sms|newsletters?|marketing|promotion\w*|job alerts?)\b")
# the job the page shows, out of the page's own data: its numbers, first the one its form goes by, and how many characters each of its questions takes
_JOB = """() => { const j = ((((window.phApp || {}).ddo || {}).jobDetail || {}).data || {}).job || {}, asks = (j.jobsPreScreeningQuestions || {}).results, most = {};
  for (const q of Array.isArray(asks) ? asks : []) if (+q.maxLength > 0) most[String(q.questionName || '').replace(/\\s+/g, ' ').replace(/[\\s*]+$/, '').trim()] = +q.maxLength;
  return { no: [j.jobSeqNo, j.jobId, j.reqId].map((x) => String(x || '').toUpperCase()), most }; }"""
# What the site says went wrong with what stands in the form already. Its Submit does nothing while an answer is too long. A file it didn't keep is
# taken out of its box, so that the next round sends it again
_REFUSED = r"""sel => { const root = document.querySelector(sel), out = [], words = (e) => (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
  // words kept ready for later, unseen: invisible, or in a fold of no height
  const seen = (e) => { if (!e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') return false;
    for (let p = e; p; p = p.parentElement) { const s = getComputedStyle(p); if (+s.opacity === 0 || s.overflowY !== 'visible' && p.getBoundingClientRect().height < 2) return false; }
    return true; };
  const says = (re, top) => [...top.querySelectorAll('*')].filter((e) => re.test(words(e)) && ![...e.children].some((c) => re.test(words(c))) && seen(e));
  // "Maximum characters allowed: 500" may stand there from the start (Phenom has those very words for it): a complaint only where it is marked as one
  const red = (e) => { const c = (getComputedStyle(e).color.match(/[\d.]+/g) || []).map(Number); return !!e.closest('[class*="error" i], [role="alert"]') || c[0] > 140 && c[1] < 100 && c[2] < 100; };
  for (const f of root ? root.querySelectorAll('form.rjsf .field') : []) {
    const l = f.querySelector(':scope > label.control-label');
    if (l && (says(/^max(imum)? (length|characters) (allowed is \d+|exceeded)\b.{0,40}$/i, f).length || says(/^max(imum)? (length|characters)( allowed)?\b.{0,40}$/i, f).some(red))) out.push(`${words(l).slice(0, 60)}（网站说写得太长）`);
  }
  // the words stand in the box's frame (University of Maryland) or under it, and the name of a file that is there beside them
  const beside = (re) => root ? says(re, root).filter((e) => !e.closest('form')) : [], no = beside(/^(unable|failed) to upload\b.{0,80}$/i)[0];
  const boxes = root ? [...root.querySelectorAll('.resume-upload-wrapper input[type="file"]')] : [], sent = boxes.filter((e) => e.files.length);
  if (no && boxes.length && beside(/\w\.(pdf|docx?|rtf|txt)(\W.{0,20})?$/i).filter((e) => !no.contains(e)).length < Math.max(1, sent.length)) {
    for (const e of sent) e.value = '';
    out.push(`简历没有传上去（网站说“${words(no)}”）`);
  }
  return out; }"""
# the apply page's own data when its server got no form: {status: 404, error: "Error in WS call"}, and no `response` in it
_NO_ANSWER = "() => { const r = ((window.phApp || {}).ddo || {}).response; return r && !r.response && r.error ? String(r.error) : ''; }"
# the boxes for the applicant's mail address on this page, and whether the site has read the resume into the form: null where there is no such box
_READ_IN = """root => { const mail = [...document.querySelectorAll(root + ' form.rjsf .field')].filter((f) => { const l = f.querySelector(':scope > label.control-label'), e = f.querySelectorAll('input[type="text"], input[type="email"]');
    return l && /^\\W*(home |personal |primary |your )?e-?mail\\b/i.test(l.textContent) && e.length === 1; }).map((f) => f.querySelector('input[type="text"], input[type="email"]'));
  return mail.length ? mail.some((e) => e.value.includes('@')) : null; }"""
# how many entries of schools the form has
_SCHOOLS = """root => new Set([...document.querySelectorAll(root + ' [id^="educationData["]')].map((e) => e.id.match(/^educationData\\[(\\d+)\\]/)).filter(Boolean).map((m) => m[1])).size"""
# Press the one button that takes this box's own entry away: Merz has a red "-" beside each, Acadia "[-] Remove Education". The entry reaches as far up as
# no box of another one comes in; with no such button there, or two, nothing is pressed
_REMOVE_ITS_ENTRY = """box => {
  const id = (e) => (e.id.match(/^(experience|education)Data\\[\\d+\\]/) || [''])[0], mine = id(box);
  const alone = (a) => [...a.querySelectorAll('[id^="educationData["], [id^="experienceData["]')].every((e) => !id(e) || id(e) === mine);
  if (!mine) return false;
  let entry = box;
  while (entry.parentElement && entry.parentElement.tagName !== 'FORM' && alone(entry.parentElement)) entry = entry.parentElement;
  const press = [...entry.querySelectorAll('button, a, [role="button"]')].filter((b) => b.getClientRects().length && !b.closest('.rbt, .react-datepicker-popper'))
    .filter((b) => { const t = b.innerText.trim(), says = [b.getAttribute('aria-label'), b.title, b.getAttribute('class')].join(' ');
      return /^([-\u2013\u2212\u00d7]|\\W*(remove|delete)( (this )?(education|school|entry))?\\W*)$/i.test(t) || !t && /\\b(remove|delete)\\b/i.test(says); });
  return press.length === 1 && (press[0].click(), true); }"""
# "Enter" in a box of this form can stand for "Next". The search needs none: it answers while one types
_NO_ENTER = """box => { const stop = (k) => { if (k.key === 'Enter' && k.target === box) { k.preventDefault(); k.stopImmediatePropagation(); } };
  window.addEventListener('keydown', stop, true); window.__jaEnterAgain = () => window.removeEventListener('keydown', stop, true); }"""
# every mail address the form shows, in words or in a box
_MAILS = """root => [...document.querySelectorAll(root)].flatMap((r) => (r.innerText + '\\n' + [...r.querySelectorAll('input, textarea')].map((e) => e.value).join('\\n')).toLowerCase().match(/[\\w.+-]+@[\\w-]+(\\.[\\w-]+)+/g) || [])"""
_OPTIONS = "e => [...e.options].map((o) => o.value ? o.textContent.trim() : '')"  # each at its own place in the list


def _opt_in(f: dict) -> bool:
    return f["kind"] == "checkbox_single" and not f.get("required") and bool(_OPT_IN.search(f.get("label") or "")) and not _MORE_THAN_MESSAGES.search(f["label"])


# "offline-success": taken, and handed on to the employer's own system later. "Thank you for your Application" and the job's name stand there
_SENT = ("", "success", "offline-success")


def _after(url: str) -> str | None:
    """What the address of the page after Submit says: "success", "alreadyapplied", another word, "" when it says nothing. None: another page."""
    at = urlsplit(url)
    if not at.path.lower().rstrip("/").endswith("/applythankyou"):
        return None
    said = {k.lower(): v.lower() for k, v in parse_qsl(at.query, keep_blank_values=True)}
    return said.get("status") or next((f"{k}={v}" for k, v in said.items() if re.search("status|error|fail", k)), "")


class Phenom(TidyAdapter):
    name = "phenom"
    root = ".phenom-form-container"  # the box for the resume stands beside the form, not in it
    redraws_steps = True
    _mine: frozenset = frozenset()  # the two lists of the source, when they hold a true pair
    _none_true = None
    _asked_again = False
    _most: dict = {}  # question → how many characters it takes: only the posting's page says so
    NEXT = re.compile(r"(?i)^(next|continue|save (and|&) (continue|next))$")
    TIDY = r"""
      let did = false;
      window.__jaMade = window.__jaMade || 0;
      const form = root.querySelector('form.rjsf');
      if (!form) return false;
      // "Application Form", the name of the whole step, was the question of every box in it: the terms and "send me marketing messages" together
      const call = (e, id, name) => {
        let s = document.getElementById(id);
        if (!s) { s = document.createElement('span'); s.id = id; s.hidden = true; document.body.append(s); }
        if (s.textContent !== name) s.textContent = name;
        did = set(e, 'aria-labelledby', id) || did;
      };
      for (const c of form.querySelectorAll('.field-boolean, .field-string')) {
        const ticks = c.querySelectorAll('input[type="checkbox"]');
        // Bouygues' box for marketing messages is a "string": left out, it and the box of the privacy notice were one required question (2027-01-02)
        if (!c.matches('.field-boolean') && (ticks.length !== 1 || c.querySelector('.field, label.control-label, legend'))) continue;
        for (const t of ticks) {
          const g = ticks.length === 1 ? c : t.closest('.checkbox, label');
          if (!g || g.querySelectorAll('input').length !== 1) continue;
          did = set(g, 'role', 'group') || did;
          const l = t.closest('label'), wrong = g.querySelector('.error-detail'), all = words(g).replace(wrong ? words(wrong) : '', '').replace(/\*/g, '').trim();
          // the words beside the label and not in it: the terms were called "Application Form", and their star was not seen
          // the part of the form it stands in ("Privacy"): Bouygues' boxes were called "Fields marked with an asterisk (*) are mandatory", the marketing one too
          const part = [...form.querySelectorAll('.step-title')].filter((h) => h.compareDocumentPosition(g) & Node.DOCUMENT_POSITION_FOLLOWING).pop();
          if (!t.id) t.id = 'ja-tick-' + (++window.__jaMade);
          if (all && !(l && words(l).replace(/[\s*]/g, ''))) call(g, 'ja-says-' + t.id, all);
          else if (part && words(part)) call(g, 'ja-part-' + t.id, words(part));
          // Acadia calls its yes to emails and text messages required where only a program reads it, and hides the star: what the applicant sees says
          // "participation is voluntary"
          // once the page has called it required, it stays so: the words beside it go when it is ticked
          const must = window.__jaMust = window.__jaMust || {};
          if (all && wrong && wrong.getClientRects().length && /\brequired\b|must be (checked|selected|accepted)/i.test(words(wrong))) must[all] = true;
          const star = [...g.querySelectorAll('.required')], unseen = !t.required && !star.some((e) => e.getClientRects().length);
          if (must[all]) did = set(t, 'aria-required', 'true') || did;
          else if (unseen && /\breceiv\w*\b.{0,80}\b(e-?mails?|texts?|text messages?|sms)\b/i.test(words(g)) && /\bvoluntary\b/i.test(words(g))) did = set(t, 'aria-required', 'false') || did;
          else if (/^\s*\*/.test(words(g)) || star.length) did = set(t, 'aria-required', 'true') || did;
        }
      }
      // a question with several answers: all of them went by the name of the step ("Application Form"), and two lists of boxes were one question
      for (const l of form.querySelectorAll('.field > label.control-label, .field > legend')) {
        const f = l.parentElement, ticks = [...f.querySelectorAll('input[type="radio"], input[type="checkbox"]')];
        if (!ticks.length || f.querySelector('.field') || f.matches('.field-boolean') && ticks[0].type === 'checkbox' || new Set(ticks.map((t) => t.type)).size > 1) continue;
        let g = ticks[0].parentElement;
        while (ticks.some((t) => !g.contains(t))) g = g.parentElement;
        if (g.contains(l)) continue;
        if (!g.id) g.id = 'ja-answers-' + (++window.__jaMade);
        did = set(g, 'role', ticks[0].type === 'radio' ? 'radiogroup' : 'group') || did;
        did = set(g, 'data-ja-named', '1') || did;
        call(g, 'ja-says-' + g.id, words(l).replace(/[\s*]+$/, ''));
        if (/\*\s*$/.test(words(l)) || l.querySelector('.required') || ticks.some((t) => t.required)) did = set(g, 'aria-required', 'true') || did;
      }
      // three times "From" and "To" with nothing to tell the jobs apart (Brooks, 2026-12-30): "Work Experience 2 — To", as everywhere else.
      // An open calendar's name for its box is "Date picker opened. No date currently selected."
      for (const e of form.querySelectorAll('[id^="experienceData["], [id^="educationData["]')) {
        const m = e.matches('input:not([type="hidden"]), select, textarea') && e.id.match(/^(experience|education)Data\[(\d+)\]\.(?:\w+\.)*(\w+)$/);
        if (!m) continue;
        const l = form.querySelector(`label[for="${CSS.escape(e.id)}"]`), own = ((l && words(l)) || e.getAttribute('aria-label') || '').replace(/[\s*]+$/, '');
        const name = { companyName: 'Company', schoolName: 'School or University' }[m[3]] || own;  // "Most recent employer", of the second job as well
        if (name) call(e, 'ja-entry-' + e.id, `${m[1] === 'education' ? 'Education' : 'Work Experience'} ${+m[2] + 1} — ${name}`);
      }
      // the box for the resume has no name, and LinkedIn's button left the words of its own program beside it. A box for another file isn't it
      const boxes = [...root.querySelectorAll('.resume-upload-wrapper')].filter((w) => w.querySelector('input[type="file"]'));
      boxes.forEach((w, i) => {
        const up = [w, w.parentElement, w.parentElement.parentElement].filter((e) => e && e.querySelectorAll('input[type="file"]').length === 1);
        const kind = (e) => (words(e).match(/cover letter|transcripts?|portfolio|writing samples?|certificat\w+|(additional|other|supporting) (documents?|files?)|references?/i) || [''])[0];
        const says = up.find((e) => kind(e) || /\b(resume|résumé|cv)\b/i.test(words(e)));  // the innermost words that name a file; "resume and cover letter" is the resume's
        const other = says && (i || !/\b(resume|résumé|cv)\b/i.test(words(says))) && kind(says);
        if (other) call(w, 'ja-file-' + i, other); else call(w, 'ja-resume', 'Resume');
      });
      // The form doesn't say how long an answer may be until it is too long, and then names another number (Bouygues: 500, "Max length allowed is 200")
      for (const l of form.querySelectorAll('.field > label.control-label')) {
        const most = (window.__jaMost || {})[words(l).replace(/[\s*]+$/, '')], e = most && l.parentElement.querySelector('textarea, input[type="text"]');
        if (e) did = set(e, 'maxlength', String(most)) || did;
      }
      // "Source": the second half of "How did you hear about us?"
      const more = form.querySelector('select#applicantSource'), first = form.querySelector('label[for="sourceType"]');
      if (more && first) call(more, 'ja-source', words(first).replace(/[\s*]+$/, '') + ' — Source');
      return did;"""

    def form_url(self, page: Page, row) -> str:
        """The Apply link of this job and no similar one's. Where the posting's address has only the employer's number (Bouygues: /job/36382), the link
        still goes by the long one (BOBBOUGLOBAL36382EXTERNALENGLOBAL), and "no Apply link" was said of a page that had it."""
        seq = SEQ.search(urlsplit(row["url"]).path)
        mine = {seq[1].upper()} if seq else set()
        job = page.evaluate(_JOB)
        if job["no"][0] and mine & set(job["no"]):  # the page is this job's
            mine.add(job["no"][0])
            self._most = job["most"]
        for a in page.locator('a[href*="apply?jobSeqNo="]').all():
            href = a.get_attribute("href") or ""
            if dict(parse_qsl(urlsplit(href).query)).get("jobSeqNo", "").upper() in mine:
                return urljoin(page.url, href)
        raise Stalled("岗位页上没有找到这个岗位的 Apply 链接")

    def tidy(self, page: Page) -> bool:
        if self._most:
            try:
                page.evaluate("most => { window.__jaMost = most }", self._most)
            except PlaywrightError:  # on its way to another page
                return False
        return super().tidy(page)

    def recover(self, page: Page, snap: Snapshot) -> bool:
        """Bouygues' server sometimes can't get the form from its own back end: the page comes with
        head and foot and nothing between them. Nothing is filled in then, so it is opened once more; after that the job waits a few hours."""
        if snap.fields or not (said := page.evaluate(_NO_ANSWER)):
            return super().recover(page, snap)
        if self._asked_again:
            raise Failed(f"网站在维护，申请表没有出来（{said[:60]}），过几个小时程序自己再试")  # manager.after_maintenance knows the first words
        self._asked_again = True
        log.info("   网站没给出申请表（%s），重新打开一次", said[:60])
        page.wait_for_timeout(5000)
        page.reload(wait_until="domcontentloaded", timeout=45000)
        settle(page, 3000)
        return True

    def drawn(self, page: Page) -> None:
        try:
            page.locator('a[href*="apply?jobSeqNo="]').first.wait_for(state="attached", timeout=15000)
        except PlaywrightError:
            pass
        settle(page, 1500)

    def has_form(self, snap: Snapshot) -> bool:
        return any(f["kind"] != "file" for f in snap.fields)

    def prepare(self, page: Page, ctx) -> bool:
        late = not page.locator(self.root).count()  # until then the search box at the top of the page passed for the form
        if late and _after(page.url) is not None:
            return False
        if late:
            try:
                page.locator(self.root).first.wait_for(state="attached", timeout=15000)
                settle(page, 1500)
            except PlaywrightError:  # LED FastStart's short form of its own: the boxes of the page around it would be read with it
                raise Stalled("这家的申请表是另一种版式，程序还不会填") from None
        changed = super().prepare(page, ctx) or late
        return self._where_from(page, ctx) or changed

    def resume_read(self, page: Page, first: int = 0) -> None:
        """Nothing on the page says that the site is still reading the resume. With the answers known from a trial run the boxes were filled 3.5 s after the
        upload, and then the resume's school address came into "Email Address". So after an upload
        its own mail address is waited for, eight seconds more at most: AFL's leaves the box empty."""
        super().resume_read(page, first)
        until = time.monotonic() + (8 if first else 0)
        while page.evaluate(_READ_IN, self.root) is False and time.monotonic() < until:
            page.wait_for_timeout(300)
        page.wait_for_timeout(500 if first else 0)  # the other boxes come with it

    @staticmethod
    def _facts(ctx) -> dict:
        """What was last entered in each box, where it was a fact of the profile. After a trial run such an answer may only say "as in the trial"
        (Viega's "E-Mail"): it counts when it is one of the applicant's own contact data."""
        plain, me = lambda v: re.sub(r"[\W_]", "", str(v or "")).lower(), getattr(ctx, "profile", None) or {}  # noqa: E731
        contact = me.get("contact") or {}
        own = {plain(v) for d in (me.get("name") or {}, contact, contact.get("address") or {}) for v in d.values() if isinstance(v, str)} - {""}
        last = {(q.get("label"), q.get("nth", 0)): q for q in getattr(ctx, "qa", ())}
        known = lambda q: (b := str(q.get("basis") or "")).startswith("fact") or b.startswith(reuse.BASIS) and plain(q.get("value")) in own  # noqa: E731
        return {k: str(q["value"]) for k, q in last.items() if known(q) and not q.get("error") and re.search(r"[^\W_]", str(q.get("value") or ""))}

    def _put_back(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """A contact box that shows something else than was entered got it from the site, out of the resume: what was entered goes in again, twice at
        most. Only where more than the punctuation differs. A mail address that doesn't stay stops the job; the last check sees to the other boxes."""
        plain = lambda v: re.sub(r"[\W_]", "", str(v or "")).lower()  # noqa: E731
        facts, wrong = self._facts(ctx), []
        for f in snap.fields:
            want = facts.get((f.get("label"), f.get("nth", 0)))
            if f["kind"] not in ("text", "email", "tel") or not want or re.match(r"(Work Experience|Education) \d+ — ", f["label"]) or correction(ctx, f) is not None:
                continue
            box, mail = page.locator(f'[data-ja-id="{f["id"]}"]').first, "@" in want
            there = lambda: (has := box.input_value().strip().lower()) == want.strip().lower() or not mail and (  # noqa: B023, E731
                plain(has) == plain(want) or plain(has)[-10:] == plain(want)[-10:] and plain(want)[-10:].isdigit())  # a phone with or without the country's code
            if there() or not f.get("required") and not box.input_value().strip():  # empty: the same words on a later page, left so on purpose
                continue
            for _ in range(2):
                fill_field(page, f, want, lambda _: None)
                box.press("Tab")
                page.wait_for_timeout(1000)  # it may come back once the cursor has left the box
                if there():
                    break
            f["value"] = box.input_value()
            log.info("   网站把「%s」改成了别的，按资料重新填%s", f["label"][:40], "上" if there() else "，还是没填上")
            if mail and not there():
                wrong.append(f"{f['label'][:40]}（网站总把它改成别的邮箱）")
        return wrong

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """Once more what each page showed when it was left, and what the last one shows now: never sent with another mail address than was entered."""
        facts, same = self._facts(ctx), lambda a, b: str(a or "").strip().lower() == str(b or "").strip().lower()
        left = {(s.get("label"), s.get("nth", 0)): s.get("value") for s in ctx.seen}
        out = [f"「{k[0][:40]}」翻页时网页上不是填进去的那个邮箱" for k, v in left.items() if "@" in facts.get(k, "") and str(v or "").strip() and not same(v, facts[k])]
        entered = {str(q.get("value") or "").strip().lower() for q in ctx.qa if "@" in str(q.get("value") or "")}
        own = {str(a).strip().lower() for k in ("email", "school_email") if (a := (ctx.profile.get("contact") or {}).get(k))}
        if entered and own & set(page.evaluate(_MAILS, self.root)) - entered:
            out.append("最后一页上写的是你的另一个邮箱，不是填进去的那个")
        return out + super().check_before_submit(page, ctx)

    def leave_out_school(self, page: Page, errors: dict, ctx) -> int:
        """As on SuccessFactors (Fluor) and Workday (Jefferson Health): Merz' list has neither Nanjing University nor an "Other", and no entry goes without a
        school. The last entry goes then, never the school the applicant is at; the resume file still says it."""
        from ..resume import structured
        from .resume_fill import home_country
        schools = (structured(ctx.row["resume"]) or {}).get("education") or []
        n = len(schools)
        if n < 2 or page.evaluate(_SCHOOLS, self.root) != n or resume_targets(ctx)["edu"] != n:
            return 0
        name, school = schools[-1].get("school") or "", lambda k: rf"(?i)education {k} — .*\b(school|university|college)\b"  # noqa: E731
        asked = next((key for key, said in errors.items() if f"：下拉框里找不到 {name!r}" in said and re.match(school(n), key[1] or "")), None)
        fields = forms.snapshot(page, self.root).fields
        box = next((f for f in fields if (f["kind"], f["label"], f.get("nth", 0)) == asked), None)
        first = lambda fs: next((str(f.get("value") or "") for f in fs if f["kind"] == "combobox" and re.match(school(1), f["label"])), "")  # noqa: E731
        listed = first(fields)
        if box is None or not listed or not forms.own_school(schools[0].get("school") or "", [listed]):
            return 0
        if (told := next((s for s in self.printed(page).splitlines() if forms.says_what_to_pick(s)), "")):
            log.info("   网页自己写了没有这所学校怎么办（%s），这一段不删", told.strip()[:120])
            return 0
        if not self._list_lacks(page, box, name, listed, lambda known: home_country(known) or home_country(schools[-1])) or not page.locator(f'[data-ja-id="{box["id"]}"]').first.evaluate(_REMOVE_ITS_ENTRY):
            return 0
        for _ in range(12):  # three seconds: one that comes back stays on the form, and the job stops
            page.wait_for_timeout(250)
            left = page.evaluate(_SCHOOLS, self.root)
        self.tidy(page)
        if left != n - 1 or first(forms.snapshot(page, self.root).fields) != listed:
            log.info("   点了这一段的删除，现在是 %s 段，没删成", left)
            return 0
        ctx.unlisted.add(name)
        note = {"label": "Education", "kind": "note", "value": f"（删掉一段以后，表上还有 {left} 段学历，第一段还在）", "nth": 0}
        ctx.qa.append({**note, "basis": "resume", "error": None})
        log.info("   学校列表里没有「%s」，也没有“其他”，这一段填不了，删掉（简历上有），表上还有 %s 段", name, left)
        return n

    def _list_lacks(self, page: Page, f: dict, name: str, listed: str, home_country) -> bool:
        """`forms.prompt_lacks` in this form's search box. Two things are different here. The box keeps the answers it has had, so that the second look for the
        other school would say nothing about the server: that one is searched for once more by words that weren't used. And "nothing found" may stand
        there because the server failed, which the page doesn't say. "Other" was typed already when the box was filled, so that the box may answer it out of
        its memory, with a failure nobody heard of: it is asked for once more as well, by a word that wasn't used."""
        known = next((e for e in config.profile().get("education") or [] if e.get("school") == name), {})
        box, heard = page.locator(f'[data-ja-id="{f["id"]}"]').first, []
        mine = lambda r: r.resource_type in ("xhr", "fetch") and urlsplit(r.url).hostname == urlsplit(page.url).hostname  # noqa: E731
        answer, lost = lambda r: mine(r.request) and heard.append(r), lambda r: mine(r) and heard.append(None)

        def failed(r) -> bool:
            """Also a failure told in an answer that came through: "no such school" is a failure to Merz too, NO_RECORD_FOUND_ERROR."""
            if r is None or not r.ok:
                return True
            try:
                said = r.json()["applyGetReferences"]
                return said.get("status") != "success" and said.get("statusCode") != "NO_RECORD_FOUND_ERROR"
            except (PlaywrightError, ValueError, AttributeError, KeyError, TypeError):
                return "applyGetReferences" in (r.request.post_data or "")  # asked for schools, and that is no answer; else it is somebody else's
        page.on("response", answer)
        page.on("requestfailed", lost)
        box.evaluate(_NO_ENTER)
        try:
            names = [name, *(known.get("aliases") or [])]
            if not forms.prompt_lacks(page, f, [*names, *(re.sub(r"(?i)\buniversity\b", "Uni", n) for n in names)], listed, home_country(known) or "", a_school="International College"):
                return False
            before = len(heard)
            box.fill("", timeout=5000)
            forms._mark_options(page)
            box.fill("Othe", timeout=5000)
            shown = forms._until_answered(page, 8000, floor=4000)
            hits = [t for t in (forms._whole_list(page, top=shown) if shown else []) if not forms._NO_OPTIONS.match(t)]
            told = [t for t in hits if (forms._ANY_OTHER.search(t) or forms.is_unlisted_school(t)) and not forms._OTHER_HIGH_SCHOOL.match(t)]
            if not shown or len(heard) == before or told or len(hits) >= 90 or any(re.match(r"(?i)(loading|searching)", t) for t in shown):
                log.info("   学校列表里到底有没有，说不准（换个词再搜「Other」，%s），这一段不删", "有：" + "、".join(told[:3]) if told else "网站没答清楚")
                return False
            before = len(heard)
            box.fill("", timeout=5000)
            forms._mark_options(page)
            box.fill(listed[:-2], timeout=5000)
            there = norm(listed) in map(norm, forms._until_answered(page, 8000, floor=4000))
            bad = any([failed(r) for r in heard])
            if not there or len(heard) == before or bad:
                log.info("   学校列表里到底有没有，说不准（%s），这一段不删", "查的时候网站出过错" if bad else f"最后换个词再搜「{listed}」，网站没答出来")
            return there and len(heard) > before and not bad
        except PlaywrightError:
            return False
        finally:
            page.remove_listener("response", answer)
            page.remove_listener("requestfailed", lost)
            with contextlib.suppress(PlaywrightError):
                box.fill("", timeout=5000)
                forms.close_list(page)
                page.evaluate("() => window.__jaEnterAgain()")

    def filled(self, f: dict) -> bool:
        """Not to be answered: the two lists of the source (one half answered anew empties the other), a second phone nobody insists on (the same number
        again is none; AFL), and a voluntary yes to emails and text messages. The planner ticked Acadia's, though it is told not to."""
        return f["id"] in self._mine or _opt_in(f) or not f.get("required") and bool(_SECOND_PHONE.search(f.get("label") or ""))

    def _where_from(self, page: Page, ctx) -> bool:
        """Two lists for one question, the second one filled by the first: after "Social Media" Corning's offers Facebook, Instagram and WeChat, none
        of them true. Taken is the first pair of which both halves are among the applicant's own sources; then one with the employer's own site; only
        then one with LinkedIn."""
        first, more = page.locator("select#sourceType:visible"), page.locator("select#applicantSource:visible")
        shown = lambda s: s.evaluate("e => e.selectedIndex < 0 || !e.value ? '' : e.options[e.selectedIndex].textContent.trim()")  # noqa: E731
        if not first.count() or not _PLACEHOLDER.match(shown(first.first)):
            return False
        offered = first.first.evaluate(_OPTIONS)
        if offered == self._none_true:
            return False
        company, url = ctx.row["company"], dict(ctx.row).get("url") or ""

        def mine(names: list[str]) -> list[tuple[int, int]]:
            """(how good: 0 his own, 1 the employer's site, 2 the last resort; the place in the list) of each true one."""
            out = [(0, i) for w in config.heard_options(company) for i, n in enumerate(names) if n and norm(n) == norm(w)]
            out += [(1, names.index(o))] if (o := own_site_option(company, [n for n in names if n], url)) else []
            return out + [(2, i) for w in config.heard_last() for i, n in enumerate(names) if n and norm(n) == norm(w)]

        tried, best = set(), None
        for rank, one in mine(offered):
            if one in tried or best and rank >= best[0]:
                continue
            tried.add(one)
            then = self._pick_first(page, first, more, one)
            two = min(mine(then), default=None) if then else None
            if then and two is None:
                continue
            found = (rank + .5 if then == [] else max(rank, two[0] if two else 0), one, two[1] if two else None, then)
            if best is None or found[0] < best[0]:
                best = found
            if best[0] == 0:
                break
        if best:
            _, one, two, then = best
            if first.first.evaluate("e => e.selectedIndex") != one:
                then = self._pick_first(page, first, more, one)
            if two is None or then and two < len(then) and then == best[3]:
                if two is not None:
                    more.first.select_option(index=two)
                    page.wait_for_timeout(500)
                if first.first.evaluate("e => e.selectedIndex") == one and (two is None or more.count() and more.first.evaluate("e => e.selectedIndex") == two):
                    log.info("   来源：%s%s", offered[one], f" / {then[two]}" if two is not None else "")
                    self._mine = frozenset(x.first.evaluate("(e, id) => e.dataset.jaId || (e.dataset.jaId = id)", f"phenom-source-{n}") for n, x in enumerate((first, more)) if x.count())
                    return True
        first.first.select_option(index=0)  # none is true: the question stays open, and the job stops for the applicant
        self._none_true = offered
        return True

    @staticmethod
    def _pick_first(page: Page, first, more, one: int) -> list[str] | None:
        """What the second list offers once the first one shows `one`. None: there is no second list. It is filled by the site's server: what
        stands in it at once belongs to the pick before."""
        read = lambda: more.first.evaluate(_OPTIONS) if more.count() else None  # noqa: E731
        old = read()
        first.first.select_option(index=one)
        for _ in range(12):
            page.wait_for_timeout(300)
            if (now := read()) and any(now) and now != old:
                page.wait_for_timeout(300)
                return read()
        return now if now and any(now) else None if now is None else []

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """Beside the phone it only says "should match pattern …", at Viega "Please enter a valid phone number": the same number as digits, or with
        the country's code. Viega's Submit did nothing while that stood there, and the job counted as unconfirmed."""
        close_calendars(page)
        for f in snap.fields:
            if _opt_in(f) and f.get("value") and norm(f["label"]) not in getattr(ctx, "insists", ()):  # ticked by the site, or in an earlier visit
                fill_field(page, f, False, lambda _: None)
        self._only_figures(page, snap, ctx)
        wrong, first = self._put_back(page, snap, ctx) + self._only_letters(page, snap), set()
        for f in snap.fields:
            digits = re.sub(r"^1(?=\d{10}$)", "", re.sub(r"\D", "", str(f.get("value") or "")))  # the country's code has a list of its own
            if f["kind"] not in ("text", "tel") or len(digits) != 10 or not re.search(r"(?i)\b((tele|cell)?phone|mobile|cell(ular)?)\b", f.get("label") or "") \
                    or re.match(r"\s*\+(?!1)", str(f["value"])):  # another country's
                continue
            box = page.locator(f'[data-ja-id="{f["id"]}"]').first
            if _SECOND_PHONE.search(f["label"]) and not f.get("required") and digits in first:
                box.fill("")  # put there by the site, out of the resume
                box.press("Tab")
                continue
            first.add(digits)
            says = box.evaluate(_SAYS)
            if not says:
                continue
            whole = f["value"]
            for new in (digits,) if says["pattern"] or says["long"] else (digits, f"+1{digits}", f"+1 {digits}"):  # digits please every pattern of theirs
                box.fill(new)
                if re.sub(r"\D", "", box.input_value())[-10:] != digits:  # a box for eleven characters cuts the last digit off: another number
                    box.fill(whole)
                    continue
                whole = new
                box.press("Tab")
                log.info("   网站不认电话的写法，改成%s", "只有数字" if new == digits else "带国家号的")
                if self._taken(page, box):
                    break
            else:
                if not says["pattern"] and says["sure"]:
                    wrong.append(f"{f['label'][:40]}（网站说电话的写法不对）")
                elif not says["pattern"]:  # nothing marks the box as wrong and the words never go: they only say how to write it
                    box.fill(f["value"])
                    box.press("Tab")
        numbered = any(re.match(r"(Work Experience|Education) \d+ — ", f.get("label") or "") for f in snap.fields)
        wrong += page.evaluate(_REFUSED, self.root)
        if getattr(ctx, "unlisted", ()) and (now := page.evaluate(_SCHOOLS, self.root)) > (most := resume_targets(ctx)["edu"]):
            wrong.append(f"删掉的那段学历又回来了（现在 {now} 段，应该是 {most} 段）")
        if numbered and "resume" in ctx.row.keys():
            named = self._as_in_the_resume(snap, ctx)
            wrong += entry_problems(named, ctx) + self._other_dates(named, ctx)
        return wrong + super().check(page, snap, ctx)

    @staticmethod
    def _as_in_the_resume(snap: Snapshot, ctx) -> Snapshot:
        """The applicant's own schools by the resume's names, for comparing only: Merz' list writes "Saint Louis" where the resume has "St. Louis", and the
        one school counted as two, one missing and one too many."""
        from ..resume import structured
        mine = [e["school"] for e in (structured(ctx.row["resume"]) or {}).get("education") or [] if e.get("school")]

        def name(f: dict) -> dict:
            if not re.match(r"(?i)education \d+ — school or university\W*$", f.get("label") or "") or not isinstance(f.get("value"), str) or not f["value"]:
                return f
            own = [s for s in mine if forms.own_school(s, [f["value"]])]
            return {**f, "value": own[0]} if len(own) == 1 else f
        return replace(snap, fields=[name(f) for f in snap.fields])

    @staticmethod
    def _other_dates(snap: Snapshot, ctx) -> list[str]:
        """The resume has only the years of a school, and the site wrote January for them ("2022 - 2026": 01/2026). Typing didn't change that, and it
        was to be sent."""
        from ..resume import structured
        rows, out, first = {}, [], lambda v: norm(re.split(r"\s+[—-]\s+", v or "")[0])
        for f in snap.fields:
            if m := re.match(r"(?i)^((?:work experience|education) \d+) — (company|school or university|from|to|start date|end date)\W*$", f.get("label") or ""):
                rows.setdefault(m[1], {})[{"from": "start", "start date": "start", "to": "end", "end date": "end"}.get(m[2].lower(), "name")] = str(f.get("value") or "")
        data = structured(ctx.row["resume"]) or {}
        for row, has in rows.items():
            own = [e for e in data.get("experience") or [] if first(e.get("company")) == first(has.get("name"))] if row.lower().startswith("work") else \
                [e for e in data.get("education") or [] if has.get("name") and same_school(e.get("school") or "", [has["name"]])]
            if len(own) == 1:  # twice at one place: which of the two isn't known here
                out += [f"{row} 的{said}日期是 {has[k]}，简历上是 {own[0][k]}" for k, said in (("start", "开始"), ("end", "结束")) if _another_date(_slashes(has.get(k, "")), str(own[0].get(k) or ""))]
        return out

    def _only_figures(self, page: Page, snap: Snapshot, ctx) -> None:
        """"What is your minimum acceptable salary?" takes no "Negotiable" at Acadia: "Please enter numbers only". The figure of the
        applicant's own goes in, and the record gets what the box shows now."""
        for f in snap.fields:
            if f["kind"] != "text" or not re.search(r"(?i)\b(salary|pay|wages?|compensation|rate)\b", f.get("label") or "") \
                    or re.search(r"(?i)\b(current(ly)?|present|existing|recent|history|past|former|last|previous|prior)\b", f["label"]) \
                    or not (pay := pay_number(f["label"], f.get("value"), ctx.profile) or bare_pay(f["label"], f.get("value"))):
                continue
            box = page.locator(f'[data-ja-id="{f["id"]}"]').first
            if not box.evaluate(_SAYS, _FIGURES) or fill_field(page, f, pay, lambda _: None):
                continue
            box.press("Tab")
            log.info("   「%s」只收数字，填了 %s", f["label"][:50], pay)
            for q in (*ctx.qa, *getattr(ctx, "seen", ())):
                if q.get("label") == f["label"] and q.get("nth", 0) == f.get("nth", 0):
                    q["value"] = pay

    def _only_letters(self, page: Page, snap: Snapshot) -> list[str]:
        """Acadia takes no "St. Paul": "Only alphabets and space are allowed." The town is written without its dot, and only where the site says so. Any
        other box it says this of stops the job: a name is never changed, and what may be left out of an address or a school isn't known."""
        wrong = []
        for f in snap.fields:
            if f["kind"] != "text" or not re.search(r"[^A-Za-z ]", str(f.get("value") or "").strip()):
                continue
            box = page.locator(f'[data-ja-id="{f["id"]}"]').first
            if not box.evaluate(_SAYS, _LETTERS):
                continue
            if _TOWN.match(f.get("label") or ""):
                box.fill(new := " ".join(re.sub(r"[-–/,]", " ", re.sub(r"[.'’]", "", str(f["value"]))).split()))
                box.press("Tab")
                log.info("   网站的城市名只收字母和空格，去掉了标点")
                if self._taken(page, box, _LETTERS) and box.input_value() == new:
                    continue
            wrong.append(f"{f['label'][:40]}（网站说只能写字母和空格）")
        return wrong

    @staticmethod
    def _taken(page: Page, box, of: str | None = None) -> bool:
        """The complaint is gone and stays away for a second: typing takes it off, leaving the box may bring it back."""
        until, quiet = time.monotonic() + 2.5, None
        while (now := time.monotonic()) < until:
            quiet = None if box.evaluate(_SAYS, of) else quiet or now
            if quiet and now - quiet >= 1:
                return True
            page.wait_for_timeout(150)
        return False

    def is_success(self, snap: Snapshot) -> bool:
        """On the page after Submit only its address counts: "status=" with any word but success stands over the same green tick and the same thanks."""
        said = _after(snap.url)
        return super().is_success(snap) if said is None else said in _SENT

    def already_applied(self, snap: Snapshot) -> str | None:
        return "" if _after(snap.url) == "alreadyapplied" else super().already_applied(snap)

    def _told(self, page: Page) -> None:
        """An application that was there before is no doubtful one, and a word nobody has seen yet is no "never sent" that may be tried again."""
        said = _after(page.url)
        if said == "alreadyapplied":
            raise Skip(already_applied_reason(""))
        if said is not None and said not in _SENT:
            raise Unconfirmed(f"网站的结果页写的不是成功（{said[:40]}），不确定有没有交上，请查邮箱确认")

    def another_page(self, page: Page) -> bool:  # asked every two seconds after Submit
        self._told(page)
        return super().another_page(page)

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:  # and at every step before it
        self._told(page)
        return super().handle_auth(page, snap, ctx)
