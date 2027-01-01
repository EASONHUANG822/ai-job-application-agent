"""Paycor Recruiting: no account. Up to four pages, each
posting to the next: a federal contractor's self-identification, Yes / No questions, then the form.

The pages were first described in atsfill's docs/adapters/paycor.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .adapters import Blocked, Stalled
from .ats_tidy import TidyAdapter
from .forms import Snapshot

log = logging.getLogger(__name__)
CAREER = "https://recruitingbypaycor.com/career/"
_WENT_WRONG = re.compile(r"(?i)\berror (has )?(occurred|while|processing)|\b(an|unexpected|server|system|internal) error\b|\bwent wrong\b|\bnot (been |yet )*(submitted|received|processed|accepted|completed?)\b|"
                         r"\b(unable to|could ?n.t|could not|cannot|can.t) (be )?(process|submit|complet|accept|sav|receiv)\w*|\bsession (has )?(expired|timed out)|\b(please|and) try again\b|\b(service|page|site|temporarily) (is )?unavailable\b|"
                         r"\balready (applied|submitted|been submitted)\b")
LOAD_SECONDS, UPLOAD_SECONDS = 45, 70  # it gives an upload up after 60 itself
# its script has run, or the page is complete and it never will (ten looks after that)
_DRAWN_JS = """() => { const own = window.gnewton_fieldsMap || {};
  if (!document.getElementById('gnewtonForm') || typeof gnewton_init !== 'function' || own.initialized) return true;
  return document.readyState === 'complete' && (window.__jaLooks = (window.__jaLooks || 0) + 1) > 10; }"""
_UPLOADING_JS = "() => { const e = document.getElementById('resumeDropping'); return !!e && e.offsetParent !== null; }"
# taken in, the box is emptied and the file has a name on the server; given up, the box keeps the file and nothing is said
_NOT_TAKEN_JS = """() => { const up = document.getElementById('uploadResumeInput'), sent = document.querySelector('input[name="ajaxResumeHashFilename"]');
  return !!(up && up.files.length && sent && !sent.value); }"""


def ids(url: str) -> tuple[str, str] | None:
    q = parse_qs(urlsplit(url).query)
    client, job = q.get("clientId", [""])[0], (q.get("id") or q.get("gni") or [""])[0]
    return (client, job) if client and job else None


class Paycor(TidyAdapter):
    name = "paycor"
    HOSTS = ("recruitingbypaycor.com",)
    root = ".gnewtonSubmitResume"  # the resume has a form of its own, above the other
    TIDY = r"""
      let did = false;
      // The site fills the form from the resume, each value into the first empty box of that name: the university as the high school,
      // a past internship ticked as the current job (Loop Capital, PENTAX, 2026-12-28). It keeps the file; the answers are the
      // applicant's. The e-mail stays in: by it the site looks whether this person has applied before
      const helper = typeof gnns === 'object' && gnns && gnns.upload_helpers;
      if (helper && !helper.jaPlain) {
        const was = helper.success;
        helper.jaPlain = true;
        helper.success = function (r, again) { return was.call(this, { ...r, fields: (r.fields || []).filter((f) => f.id === 'email'), checkedFields: [] }, again); };
      }
      // the Yes / No questions are coloured <div>s that write true / false into a hidden box
      for (const w of root.querySelectorAll('.gnewtonQuestionWrapper')) {
        const q = w.querySelector('.gnewtonQuestion'), all = [...w.querySelectorAll('.gnewtonYes, .gnewtonNo')];
        if (!q || !all.length || w.classList.contains('radioGroup')) continue;
        const key = all[0].id.slice(2);
        w.id = w.id || 'ja-q-' + key;
        const l = document.createElement('label');
        l.htmlFor = w.id; l.hidden = true; l.textContent = words(q);
        w.append(l);
        const held = () => { const v = (document.getElementById(key) || {}).value;
          for (const a of all) a.setAttribute('aria-checked', String(v === (a.matches('.gnewtonYes') ? 'true' : 'false'))); };
        for (const a of all) { a.setAttribute('role', 'radio'); a.setAttribute('aria-labelledby', a.id); }
        w.addEventListener('click', held);
        held();
        w.setAttribute('role', 'radiogroup'); w.setAttribute('aria-required', 'true');
        w.classList.add('radioGroup');
        did = true;
      }
      // a choice's words stand beside its box, in no label
      for (const box of root.querySelectorAll('#gnewtonForm input[type="radio"], #gnewtonForm input[type="checkbox"]')) {
        const by = box.parentElement;
        if (box.closest('label') || box.hasAttribute('aria-label') || (box.id && document.querySelector(`label[for="${CSS.escape(box.id)}"]`))) continue;
        if (by.querySelectorAll('input:not([type="hidden"])').length === 1 && words(by)) did = set(box, 'aria-label', words(by)) || did;
      }
      // "Desired Compensation": currency, then an amount and a period whose own label is empty
      let asked = '';
      for (const l of root.querySelectorAll('#gnewtonForm .gnewtonQuestionLabelClass')) {
        if (words(l)) { asked = words(l).replace(/^\W+/, ''); continue; }
        const box = l.nextElementSibling && l.nextElementSibling.querySelector('input:not([type="hidden"]), select');
        if (asked && box && box.title) did = set(box, 'aria-label', `${asked} - ${box.title}`) || did;
      }
      // Long forms (Loop Capital, HC Forklift, 2026-12-28) ask for schools, jobs and people to call in boxes of the same bare names,
      // "School Name", "First Name", "Start Date". Whose they are stands above them, in the section's title or a line of text:
      // "College or Technical School", "2nd Previous Employer", "Professional Reference #1"
      // These head nothing: "Acme is an equal opportunity employer", "your reference number"; and "I authorize Acme to contact my former
      // employers and references" ends the list above it: the name and the signature that follow are the applicant's
      const ASIDE = /\bequal (employment )?opportunity\b|\b(reference (number|id|code|no)|(for|in|with) (your |our |future )*reference)\b(?!\W*(\d|one|two|three))/i;
      const DECLARES = /\bI (hereby |also |further )*(authori[sz]e|certify|understand|agree|acknowledge|declare|affirm|consent|release)\b/i;
      // "College" above "Graduate School": the resume begins with the newest school, the form doesn't. Named by their level, not by number
      const GRADUATE = (t) => t.length < 60 && /^\W*(post[ -]?)?graduate\b/i.test(t);
      const byLevel = [...root.querySelectorAll('#gnewtonForm .gnewtonSectionTitleClass, #gnewtonForm input[id$="_desclaimerText"]')].some((e) => GRADUATE(words(e.matches('input') ? e.parentElement : e)));
      // "Referral Details", First Name, Last Name, Email, Phone, Employer Name, Title (Priority Tax Relief, 2027-01-01): whoever sent the applicant
      const REFERRED = /\b(referrals?|referrers?|referred by)\b/i;
      const about = (t) => ASIDE.test(t) || DECLARES.test(t) ? '' : /\b(references?|referees?)\b/i.test(t) ? 'Reference' : REFERRED.test(t) && t.length < 60 ? 'Referral' : /\bmilitary\b/i.test(t) ? 'Military Service'
        : /\bhigh school\b/i.test(t) && !/college|universit|highest/i.test(t) ? 'High School'
        : GRADUATE(t) ? 'Graduate School' : byLevel && /college|universit|under-?graduate/i.test(t) ? 'College'
        : /\beducation|\bschool|\bcollege|\buniversit/i.test(t) ? (byLevel ? 'Other School' : 'Education')
        : /\bemployers?\b|\b(employment|work|job) (history|experience|record)\b|^\W*employment\W*$/i.test(t) ? 'Work Experience' : '';
      const SCHOOL = /^(school|institution|college|university)( name)?$|^name of (the )?(school|institution|college|university)|^(city|country|address|location)$|^(city and )?state( (or|and|\/) province)?$|^qualification (type|status)$|^(major|minor|area of study|field of study|degree)|^years? (completed|attended)$|^last grade completed$|^(start|end|graduation) date$|^currently attend|^(did you graduate|graduated)|^gpa$/i;
      const PERSON = /^(?!(are|do|does|did|have|has|is|will|would|can|could|may|were|was|what|which|why|when|where|if|how did)\b)(?=.{1,80}$).*\b(name|phone|telephone|tel|cell|mobile|fax|e-?mail|contact|employer|company|organi[sz]ation|business|title|position|occupation|profession|association|relationship|known|acquainted|address|city|state|province|country|zip|postal)\b/i;
      const ASKED = { Education: SCHOOL, 'High School': SCHOOL, College: SCHOOL, 'Graduate School': SCHOOL, 'Other School': SCHOOL,
        // by a word in it: each employer has its own, "Contact Name", "Phone #", "Name and Phone Number", and one left out gets the applicant's
        Reference: PERSON, Referral: PERSON,
        'Military Service': /^(branch|rank|start date|end date|type of|job-related|discharge)/i,
        'Work Experience': /^((job|position) )?title$|^position( held)?$|^(employer|company)( name)?$|^(city|country|address|location)$|^(city and )?state( (or|and|\/) province)?$|^currently employed|^(start|end) date$|^(company|employer) (phone|address)|^((direct|immediate) )?supervisor|^(duties|responsibilities|description)|^reason for leaving|^explanation$|^((starting|ending|final) )?(rate of )?(pay|salary|wage)$/i };
      // a line of text heads the boxes under it only when one of them opens such an entry; else the section's title does
      const OPENS = { Education: /school|institution|college|universit/i, Reference: /name|contact|relationship|known/i, Referral: /^((first|last|full|contact|their|referr\w*|employee)(\W?s)?\W*)*name\b(?! of)|^(full )?name of .*(person|employee|referr)/i, 'Military Service': /branch|rank|service/i, 'Work Experience': /title|position|employer|company/i };
      const seen = {};
      let kind = '', section = '', said = null, boxes = [], marks = 0;
      const nameThem = () => {
        const opens = OPENS[kind] || OPENS.Education, opened = boxes.some(([, l]) => opens.test(l) && kind && ASKED[kind].test(l))
          // "Who referred you?", "Referred By": that box keeps its words, the e-mail and the phone beside it are that person's
          || kind === 'Referral' && boxes.some(([, l]) => /^who\b.*\breferred\b|^referred by\b|^if (yes|so)\b.*\bname\b/i.test(l)) && boxes.some(([, l]) => /\b(e-?mail|phone)\b/i.test(l));
        // "Referral Source" with no name asked for is about how he heard of the job
        const own = opened || kind === section && kind !== 'Referral' ? kind : section === 'Referral' ? '' : section, who = own === 'Referral' ? 'Reference' : own,
           asked = boxes.filter(([, l]) => own && ASKED[own].test(l));
        boxes = [];
        for (const [e, l, shown] of asked) {
          if (l === asked[0][1]) seen[who] = (seen[who] || 0) + 1;  // the first box again: another entry begins
          const name = `${who}${/^(High|College|Graduate|Other|Military)/.test(who) ? '' : ' ' + seen[who]} — ${shown}`;
          for (const box of e.querySelectorAll('input:not([type="hidden"]):not([type="radio"]):not([type="checkbox"]), select, textarea')) did = set(box, 'aria-label', name) || did;
          if (own === 'Work Experience') for (const box of e.querySelectorAll('input, select, textarea')) set(box, 'data-ja-own-row', '1');
          if (!e.querySelector('input[type="checkbox"]')) continue;
          let s = e.querySelector('.ja-entry');  // "This is my current employer" keeps its own words after the name
          if (!s) { s = document.createElement('span'); s.className = 'ja-entry'; s.hidden = true; s.textContent = name; e.append(s); }
          if (s.textContent !== name) s.textContent = name;
          const id = `ja-e-${++marks}`;  // one school may have two such boxes, "Graduated?" and "Currently Attending?"
          set(s, 'id', id);
          did = set(e, 'aria-labelledby', id) || did;
        }
      };
      for (const e of root.querySelectorAll('#gnewtonForm .gnewtonSectionTitleClass, #gnewtonForm input[id$="_desclaimerText"], #gnewtonForm .gnewtonFieldClass, #gnewtonForm .gnewtonQuestionInputClass')) {
        if (!e.matches('.gnewtonQuestionInputClass')) {
          const title = e.matches('.gnewtonSectionTitleClass'), block = e.matches('input') ? e.parentElement : e, line = words(block);
          const says = line.length < 200 ? about(line) : '', now = says === 'Referral' && !title ? '' : says, over = title || DECLARES.test(line);
          if (over || now) { nameThem(); kind = now; if (over) section = now; }
          if (title) said = null;
          else if (line.length >= 150 && !block.querySelector('.gnewtonQuestionInputClass')) said = block;
          continue;
        }
        const l = words(e.previousElementSibling).replace(/^\W+/, '');
        // "I have read and agree to this statement" and the signature under it: the statement stands above them, tied to neither
        if (said && (/\bsignature\b/i.test(l) || e.querySelector('input[type="checkbox"]') && /\b(agree|accept|acknowledge|certify)\b/i.test(words(e)))) {
          said.id = said.id || 'ja-said-' + root.querySelectorAll('[id^="ja-said-"]').length;
          for (const box of e.querySelectorAll('input:not([type="hidden"])')) did = set(box, 'data-ja-terms', said.id) || did;
        }
        if (kind || section) boxes.push([e, l.replace(/[\s:*.]+$/, ''), l]);  // "Name:" is a name too
      }
      nameThem();
      // the resume goes up at once; its box is empty again afterwards and the file's name is kept in the other form
      const up = root.querySelector('#uploadResumeInput'), sent = root.querySelector('input[name="ajaxResumeHashFilename"]');
      if (up) {
        const title = up.form && up.form.querySelector('.gnewtonSectionTitleClass');
        if (title) { title.id = title.id || 'ja-resume-title'; did = set(up, 'aria-labelledby', title.id) || did; }
        did = set(up, 'aria-required', String(up.classList.contains('gnewtonRequired') && !(sent && sent.value))) || did;
      }
      for (const b of root.querySelectorAll('#saveBtn')) did = set(b, 'role', 'button') || did;
      return did;"""

    def is_success(self, snap: Snapshot) -> bool:
        """The page after it, whatever the employer wrote there: "We appreciate ... the effort you put into your application"."""
        there = urlsplit(snap.url).path.endswith("/ShowConfirmation.action") and self.submit_button(snap) is None
        return there and bool(snap.text.strip()) and not snap.errors and not _WENT_WRONG.search(snap.text) or super().is_success(snap)

    def start_url(self, row) -> str:
        """m=t: Paycor's own layout. Without it the page goes on to the employer's site, which shows this one in a frame."""
        if not (at := ids(row["url"])):
            raise Blocked("这个 Paycor 链接里没有公司和岗位编号，请手动投")
        return f"{CAREER}JobIntroduction.action?{urlencode({'clientId': at[0], 'id': at[1], 'm': 't'})}"

    def form_url(self, page: Page, row) -> str:
        return self.start_url(row).replace("JobIntroduction.action", "SubmitResume.action")

    def tidy(self, page: Page) -> bool:
        """Once everything on the page has come, its script puts the states into their list and empties every text box: what had
        been typed before that was gone, and "Missouri" was in no list."""
        end = time.time() + LOAD_SECONDS
        try:
            while not page.evaluate(_DRAWN_JS):
                if time.time() > end:
                    raise Stalled(f"网页 {LOAD_SECONDS} 秒还没加载完，没有填")
                page.wait_for_timeout(300)
        except PlaywrightError:  # on its way to another page
            return False
        return super().tidy(page)

    def resume_read(self, page: Page, first: int = 0) -> None:
        """The file goes up by itself, for up to a minute. CRIT TeletonUSA's Submit was pressed under "Uploading...": the page kept the
        application back for want of a resume."""
        super().resume_read(page, first)
        for again in (True, False):
            end, busy = time.time() + UPLOAD_SECONDS, False
            while page.evaluate(_UPLOADING_JS):
                if not busy:
                    log.info("   网站还在收简历，等它收完")
                busy = True
                if time.time() > end:
                    raise Stalled(f"网站 {UPLOAD_SECONDS} 秒还没收完简历，没有接着填")
                page.wait_for_timeout(500)
            if not page.evaluate(_NOT_TAKEN_JS):
                return
            if again:
                log.info("   网站没收下简历，再传一次")
                page.evaluate("document.getElementById('uploadResumeInput').dispatchEvent(new Event('change', {bubbles: true}))")
                page.wait_for_timeout(500)
        raise Stalled("网站两次都没收下简历，没有接着填")

    def kept_back(self, snap: Snapshot | None, sent: list[str]) -> bool:
        """The form goes out as one POST to ApplyJob.action. It is still here when the page has only sent the resume up and asked whether
        this e-mail has applied before. Anything else of the site's: no telling. The form names its server itself, so ApplyJob.action and
        Paycor's other addresses count wherever they are; the rest only count visitors."""
        if snap is None or self.submit_button(snap) is None:
            return False
        asked = [urlsplit(s.split(" ", 1)[1]) for s in sent if not s.startswith("POPUP")]
        own = lambda u: "paycor" in u.netloc or u.netloc == urlsplit(snap.url).netloc or u.path.endswith(".action") or "/career/" in u.path  # noqa: E731
        return len(asked) == len(sent) and all(u.path.endswith(("/duplicate-check", "/resume-fields")) or not own(u) for u in asked)

    def prepare(self, page: Page, ctx) -> bool:
        """HC Forklift asks for three references, every box of theirs required."""
        changed = super().prepare(page, ctx)
        if not (getattr(ctx, "profile", None) or {}).get("references") and page.locator('#gnewtonForm [aria-label^="Reference "][aria-label*=" — "]:is([required], .gnewtonRequired)').count():
            raise Blocked("这家必须填推荐人，资料里没有，请手动投")
        return changed
