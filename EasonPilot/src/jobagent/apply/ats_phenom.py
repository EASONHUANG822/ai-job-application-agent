"""Phenom's own application form, on the employer's address and marked ?ats=phenom: five to
seven steps, no account. Other employers' Phenom sites only lead to Workday or SuccessFactors; those links are followed when a job is found."""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qsl, urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from .adapters import Skip, Stalled, Unconfirmed, already_applied_reason, entry_problems, settle
from .answers import _PLACEHOLDER
from .ats_tidy import TidyAdapter
from .forms import Snapshot, close_calendars, norm, own_site_option

log = logging.getLogger("jobagent")
SEQ = re.compile(r"(?i)/job/([A-Z0-9]+)(?:/|$)")  # CUWCUPUS80863EXTERNALENUS
# what the page says about this one box: not about the number next to it, no standing hint ("help-block", the label), not "this is a valid phone number"
_SAYS = r"""e => {
  const bad = /should match pattern|(?<!\bis an? )valid (phone|mobile|telephone) number|(phone|mobile|telephone) number (is (in|not )|isn.t |must be )valid/i;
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
    return { pattern: /should match pattern/i.test(n.textContent), sure: marked || e.getAttribute('aria-invalid') !== 'false' };
  }
  return null; }"""
_OPTIONS = "e => [...e.options].map((o) => o.value ? o.textContent.trim() : '')"  # each at its own place in the list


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
      for (const c of form.querySelectorAll('.field-boolean')) {
        const ticks = c.querySelectorAll('input[type="checkbox"]');
        for (const t of ticks) {
          const g = ticks.length === 1 ? c : t.closest('.checkbox, label');
          if (!g || g.querySelectorAll('input').length !== 1) continue;
          did = set(g, 'role', 'group') || did;
          const l = t.closest('label'), wrong = g.querySelector('.error-detail'), all = words(g).replace(wrong ? words(wrong) : '', '').replace(/\*/g, '').trim();
          // the words beside the label and not in it: the terms were called "Application Form", and their star was not seen
          if (all && !(l && words(l).replace(/[\s*]/g, ''))) { if (!t.id) t.id = 'ja-tick-' + (++window.__jaMade); call(g, 'ja-says-' + t.id, all); }
          if (/^\s*\*/.test(words(g)) || g.querySelector('.required')) did = set(t, 'aria-required', 'true') || did;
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
      // "Source": the second half of "How did you hear about us?"
      const more = form.querySelector('select#applicantSource'), first = form.querySelector('label[for="sourceType"]');
      if (more && first) call(more, 'ja-source', words(first).replace(/[\s*]+$/, '') + ' — Source');
      return did;"""

    def form_url(self, page: Page, row) -> str:
        seq = SEQ.search(urlsplit(row["url"]).path)
        links = [a.get_attribute("href") or "" for a in page.locator('a[href*="apply?jobSeqNo="]').all()]
        mine = next((h for h in links if seq and f"jobSeqNo={seq[1]}" in h), None)
        if not mine:
            raise Stalled("岗位页上没有找到这个岗位的 Apply 链接")
        return urljoin(page.url, mine)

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

    def filled(self, f: dict) -> bool:
        return f["id"] in self._mine  # one half answered anew empties the other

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
        wrong = []
        close_calendars(page)
        for f in snap.fields:
            digits = re.sub(r"^1(?=\d{10}$)", "", re.sub(r"\D", "", str(f.get("value") or "")))  # the country's code has a list of its own
            if f["kind"] not in ("text", "tel") or len(digits) != 10 or not re.search(r"(?i)\b((tele|cell)?phone|mobile|cell(ular)?)\b", f.get("label") or "") \
                    or re.match(r"\s*\+(?!1)", str(f["value"])):  # another country's
                continue
            box = page.locator(f'[data-ja-id="{f["id"]}"]').first
            says = box.evaluate(_SAYS)
            if not says:
                continue
            whole = f["value"]
            for new in (digits,) if says["pattern"] else (digits, f"+1{digits}", f"+1 {digits}"):  # digits please every pattern of theirs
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
        return wrong + (entry_problems(snap, ctx) if numbered and "resume" in ctx.row.keys() else []) + super().check(page, snap, ctx)

    @staticmethod
    def _taken(page: Page, box) -> bool:
        """The complaint is gone and stays away for a second: typing takes it off, leaving the box may bring it back."""
        until, quiet = time.monotonic() + 2.5, None
        while (now := time.monotonic()) < until:
            quiet = None if box.evaluate(_SAYS) else quiet or now
            if quiet and now - quiet >= 1:
                return True
            page.wait_for_timeout(150)
        return False

    def is_success(self, snap: Snapshot) -> bool:
        """On the page after Submit only its address counts: "status=" with any word but success stands over the same green tick and the same thanks."""
        said = _after(snap.url)
        return super().is_success(snap) if said is None else said in ("", "success")

    def already_applied(self, snap: Snapshot) -> str | None:
        return "" if _after(snap.url) == "alreadyapplied" else super().already_applied(snap)

    def _told(self, page: Page) -> None:
        """An application that was there before is no doubtful one, and a word nobody has seen yet is no "never sent" that may be tried again."""
        said = _after(page.url)
        if said == "alreadyapplied":
            raise Skip(already_applied_reason(""))
        if said not in (None, "", "success"):
            raise Unconfirmed(f"网站的结果页写的不是成功（{said[:40]}），不确定有没有交上，请查邮箱确认")

    def another_page(self, page: Page) -> bool:  # asked every two seconds after Submit
        self._told(page)
        return super().another_page(page)

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:  # and at every step before it
        self._told(page)
        return super().handle_auth(page, snap, ctx)
