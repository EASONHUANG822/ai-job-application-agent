"""ApplicantStack (<employer>.applicantstack.com/x/detail/<id>): one page of table rows, no account."""
from __future__ import annotations

import re

from playwright.sync_api import Page

from .ats_tidy import TidyAdapter


class ApplicantStack(TidyAdapter):
    HOSTS = ("applicantstack.com",)
    TIDY = r"""
      let did = false;
      const said = (e) => words(e).replace(/^[\s*]+|[\s*:]+$/g, '');
      const call = (e, name) => {
        const id = 'ja-name-' + e.id;
        let s = document.getElementById(id);
        if (!s) { s = document.createElement('span'); s.id = id; s.hidden = true; document.body.append(s); }
        if (s.textContent !== name) s.textContent = name;
        return set(e, 'aria-labelledby', id);
      };
      const ask = (radio, name, must) => {  // the box around all the answers of one question
        let g = radio.parentElement;
        const all = root.querySelectorAll(`input[type="radio"][name="${CSS.escape(radio.name)}"]`).length;
        while (g && g.querySelectorAll('input[type="radio"]').length < all) g = g.parentElement;
        if (!g || !name) return;
        if (!g.id) g.id = 'ja-group-' + radio.name;
        did = set(g, 'role', 'radiogroup') || did;
        did = call(g, name) || did;
        if (must) did = set(g, 'aria-required', 'true') || did;
      };
      // Graycor's yes / no questions stood under the name of the whole part, "PERSONAL INFORMATION", and stayed empty
      for (const q of root.querySelectorAll('td.qtable_q')) {
        const radio = q.nextElementSibling && q.nextElementSibling.querySelector('input[type="radio"]');
        if (radio) ask(radio, said(q), /^\s*\*/.test(words(q)));
      }
      for (const q of root.querySelectorAll('div.question')) {  // gender, race
        const radio = q.querySelector('input[type="radio"]'), own = [...q.childNodes].find((n) => n.nodeType === 3 && n.data.trim());
        for (const e of q.querySelectorAll('table.radiotable input[type="radio"]')) {  // the race's answers were read as 1, 2, 3
          const cell = e.closest('td').nextElementSibling;
          if (cell && cell.firstChild) did = set(e, 'aria-label', (cell.firstChild.textContent || '').trim()) || did;
        }
        if (radio && own) ask(radio, own.data.trim().replace(/[\s:*]+$/, ''), false);
      }
      // a job's boxes: named by the head of their column, "From:" and "To:" by the words before them
      [...root.querySelectorAll('table.displaytable')].forEach((t, n) => {
        let heads = [];
        for (const row of t.rows) {
          if (row.cells.length && [...row.cells].every((c) => c.tagName === 'TH')) { heads = [...row.cells].map(said); continue; }
          [...row.cells].forEach((cell, i) => {
            const head = heads[i];
            if (!head) return;
            const radio = cell.querySelector('input[type="radio"]');
            if (radio) return ask(radio, `Work Experience ${n + 1} — ${head}`, false);
            for (const e of cell.querySelectorAll('input[type="text"], textarea')) {
              const before = e.previousElementSibling, part = before && before.tagName === 'DIV' ? said(before) : '';
              const again = [...cell.querySelectorAll('input[type="text"], textarea')].indexOf(e);
              if (e.id) did = call(e, `Work Experience ${n + 1} — ${part || head}${!part && again ? ' (second line)' : ''}`) || did;
            }
          });
        }
      });
      return did;"""

    def form_url(self, page: Page, row) -> str:
        return re.sub(r"/x/detail/", "/x/apply/", page.url.split("?")[0], count=1)
