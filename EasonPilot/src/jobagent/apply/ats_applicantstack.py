"""ApplicantStack (<employer>.applicantstack.com/x/detail/<id>): one page of table rows, no account."""
from __future__ import annotations

import contextlib
import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .ats_tidy import TidyAdapter

REFUSED = re.compile(r"please (?:correct|fix) the (?:(?:following|highlighted) )?(?:(?:submission|form) )?errors?\b", re.I)
# what stands after these words: the list under them, or the text up to the first question. Never the form: its lists and the applicant's data went into the reason
_WRONG = r"""(e, says) => {
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT), rx = new RegExp(says, 'i');
  let before = '', on = false, out = '', list = null;
  const seen = (x) => !!x && x.getClientRects().length > 0 && getComputedStyle(x).visibility !== 'hidden';
  w.currentNode = e;
  for (let n = w.nextNode(); n && out.length < 300; n = w.nextNode()) {
    if (list && !list.contains(n)) break;
    if (n.nodeType === 1) {
      if (on && n.matches('input:not([type="hidden"]), select, textarea, button, label, legend, fieldset, form, .question, .qtable_q, .qtable')) break;
      if (on && !list && n.matches('ul, ol')) list = n;
    } else if (seen(n.parentElement) && !n.parentElement.closest('script, style')) {
      if (on) { out += ' ' + n.data; continue; }
      before += n.data.replace(/\s+/g, ' ');
      const m = rx.exec(before);
      if (m) { on = true; out = before.slice(m.index + m[0].length).replace(/^[^:•]{0,80}:/, ''); }
    }
  }
  return out.replace(/\s+/g, ' ').trim().slice(0, 300);
}"""


class ApplicantStack(TidyAdapter):
    HOSTS = ("applicantstack.com",)
    TIDY = r"""
      let did = false, made = 0;
      const said = (e) => words(e).replace(/^[\s*]+|[\s*:]+$/g, '');
      const call = (e, name) => {
        while (!e.id) { const id = 'ja-box-' + (++made); if (!document.getElementById(id)) e.id = id; }
        const id = 'ja-name-' + e.id;
        let s = document.getElementById(id);
        if (!s) { s = document.createElement('span'); s.id = id; s.hidden = true; document.body.append(s); }
        if (s.textContent !== name) s.textContent = name;
        return set(e, 'aria-labelledby', id);
      };
      const BOXES = 'input:not([type="hidden"]):not([type="button"]):not([type="submit"]), textarea, select';
      // every word of `e` but the answers standing in it: "Do you <b>NOT</b> need a visa?" was read as "Do you". `short`: an answer without the paragraph under it
      const own = (e, short) => {
        let s = '';
        for (const n of e.childNodes) {
          if (n.nodeType === 3) s += n.data;
          if (n.nodeType !== 1 || n.matches('.answer, script, style, ' + BOXES) || n.querySelector(BOXES)) continue;
          if (/^(B|I|U|EM|STRONG|SPAN|A|FONT|SUP|SUB|LABEL)$/.test(n.tagName)) { s += n.textContent; continue; }
          if (short && n.tagName !== 'BR' && s.trim()) break;
          s += ' ' + words(n) + ' ';
        }
        return s.replace(/\s+/g, ' ').trim();
      };
      const starred = (s) => /^\*|\*[\s:]*$/.test(s), bare = (s) => s.replace(/^[\s*]+|[\s*:]+$/g, '');
      const ask = (radio, name, must) => {  // the box around all the answers of one question
        let g = radio.parentElement;
        const all = root.querySelectorAll(`input[type="radio"][name="${CSS.escape(radio.name)}"]`).length;
        while (g && g.querySelectorAll('input[type="radio"]').length < all) g = g.parentElement;
        if (!g || !name) return;
        if (!g.id) g.id = 'ja-group-' + radio.name;
        did = set(g, 'role', 'radiogroup') || did;
        did = set(g, 'data-ja-named', '1') || did;
        did = call(g, name) || did;
        if (must) did = set(g, 'aria-required', 'true') || did;
      };
      // one question and the box its answers stand in: a star must reach the answers whatever they are, or they go out empty
      const put = (box, name, must) => {
        const every = [...box.querySelectorAll(BOXES)], checks = every.filter((e) => e.matches('.inputcheck'));
        const radios = every.filter((e, i) => e.type === 'radio' && every.findIndex((x) => x.type === 'radio' && x.name === e.name) === i);
        const files = every.filter((e) => e.type === 'file'), typed = every.filter((e) => !/^(radio|checkbox|file)$/.test(e.type));
        const nth = (list, i) => list.length > 1 ? `${name} (${i + 1})` : name;
        radios.forEach((e, i) => ask(e, nth(radios, i), must));
        if (checks.length && !radios.length) {  // each box has a name of its own
          if (box.matches('.question')) { box = checks[0].parentElement; while (checks.some((c) => !box.contains(c))) box = box.parentElement; }
          if (!box.id) box.id = 'ja-group-' + checks[0].name;
          did = set(box, 'role', 'group') || did;
          did = set(box, 'data-ja-named', '1') || did;
          did = call(box, name) || did;
          if (must) did = set(checks.length > 1 ? box : checks[0], 'aria-required', 'true') || did;  // one box alone is read by itself
        }
        files.forEach((e, i) => { if (!box.matches('.qtable_q + td')) did = call(e, nth(files, i)) || did; if (must && files.length === every.length) did = set(e, 'aria-required', 'true') || did; });
        const beside = radios.length || checks.length;  // the line beside "Other"
        typed.forEach((e, i) => {  // Robinson's "Date" was called "Qtn 107006 3346118", its "Signature" not required
          did = call(e, beside ? `${name} — details` : nth(typed, i)) || did;
          if (must && !beside && !files.length) did = set(e, 'aria-required', 'true') || did;
        });
      };
      // Graycor's yes / no questions stood under the name of the whole part, "PERSONAL INFORMATION", and stayed empty
      for (const q of root.querySelectorAll('td.qtable_q')) if (q.nextElementSibling && said(q)) put(q.nextElementSibling, said(q), starred(words(q)));
      // the box beside the signature: "I agree that this form may be electronically signed …"
      const sign = root.querySelector('#electronic_signature_approval'), says = sign && sign.closest('.alert');
      if (says) { did = call(sign, words(says)) || did; did = set(sign, 'aria-required', 'true') || did; }
      for (const e of root.querySelectorAll('input.inputradio, input.inputcheck, table.radiotable input[type="radio"]')) {  // the answer stands in the next cell; the race's were read as 1, 2, 3
        const at = e.closest('td'), row = at && at.parentElement.cells, has = (c) => !!c.querySelector('input');
        if (!at || at.querySelectorAll('input').length !== 1 || words(at)) continue;
        const cell = !has(row[0]) && has(row[row.length - 1]) ? at.previousElementSibling : at.nextElementSibling;  // "Yes ( ) No ( )": the word stands in front
        const name = cell && !has(cell) && own(cell, true);
        if (name) did = set(e, 'aria-label', name) || did;
      }
      // the question is what its box says beside the answers, with a red star when it must be answered (gender, race; every question of Retensa's, 2026-12-30)
      for (const q of root.querySelectorAll('div.question')) if (bare(own(q))) put(q.querySelector('.answer') || q, bare(own(q)), starred(own(q)));
      // a job's boxes: named by the head of their column, "From:" and "To:" by the words before them
      const count = {};
      for (const t of root.querySelectorAll('table.displaytable')) {
        const part = t.closest('fieldset') && t.closest('fieldset').querySelector('legend') || t.previousElementSibling;
        const over = part && !part.querySelector(BOXES) && words(part).length < 60 ? words(part) : '';
        let heads = [], kind = '', seen = new Set();
        for (const row of t.rows) {
          if (row.cells.length && [...row.cells].every((c) => c.tagName === 'TH')) { heads = [...row.cells].map((c) => ({name: said(c), must: starred(words(c))})); continue; }
          if (!row.querySelector('input, textarea, select') || !heads.length) continue;
          const all = heads.map((h) => h.name).join(' | '), job = /\bemploy(er|ment)\b|\bjob\b|\bwork (history|experience)\b/i;
          // "Name, Company, Phone" under REFERENCES is a referee all the same: read as a job, the applicant's own went in
          if (!kind) kind = /\brelationship\b|\byears (known|acquainted)\b/i.test(all) || /\b(references?|referees?)\b/i.test(over) && !job.test(over) ? 'Reference'
            : /\b(school|college|university|institution)\b/i.test(heads[0].name) || /\beducation\b/i.test(over) && !job.test(over + all) ? 'Education' : 'Work Experience';
          // the same heads for another row: the next school, referee or job (Robinson: its schools were read as one job)
          if (!seen.size || seen.has(all)) { count[kind] = (count[kind] || 0) + 1; seen = new Set(); }
          seen.add(all);
          const entry = `${kind} ${count[kind]}`;
          [...row.cells].forEach((cell, i) => {
            const head = heads[i];
            if (!head || !head.name) return;
            const must = head.must && count[kind] === 1;
            const radio = cell.querySelector('input[type="radio"]');
            if (radio) return ask(radio, `${entry} — ${head.name}`, must);
            const boxes = [...cell.querySelectorAll(BOXES)].filter((e) => !/^(radio|checkbox|file)$/.test(e.type));
            boxes.forEach((e, again) => {
              const before = e.previousElementSibling, part = before && before.tagName === 'DIV' ? said(before) : '';
              did = call(e, `${entry} — ${part || head.name}${!part && again ? ' (second line)' : ''}`) || did;
              if (must && (part || !again)) did = set(e, 'aria-required', 'true') || did;
            });
          });
        }
      }
      return did;"""

    def relevant(self, f: dict) -> bool:
        """Nobody is made up as a reference: those boxes stay empty (one that must be filled in stops the job)."""
        return not (re.match(r"Reference \d", f.get("label") or "") and not f.get("required")) and super().relevant(f)

    def form_url(self, page: Page, row) -> str:
        return re.sub(r"/x/detail/", "/x/apply/", page.url.split("?")[0], count=1)

    _page, _stood = None, ""

    def open(self, page: Page, row, ctx, snapshot) -> None:
        self._page = page
        super().open(page, row, ctx, snapshot)

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        self._stood = self._red_list(page)
        return super().check_before_submit(page, ctx)

    def turned_away(self) -> str:
        """The form comes back with a red list over it. Beacon Mental Health wanted three references and a supervisor's phone number, none of them
        starred, and the job stood as unconfirmed."""
        said = self._red_list(self._page) if self._page else ""
        return "" if said == self._stood else said  # there before the click: it says nothing about it

    @staticmethod
    def _red_list(page: Page) -> str:
        with contextlib.suppress(PlaywrightError):
            for said in page.get_by_text(REFUSED).filter(visible=True).all():
                return said.evaluate(_WRONG, REFUSED.pattern) or "网站说有要改的地方，没写是哪里"
        return ""
