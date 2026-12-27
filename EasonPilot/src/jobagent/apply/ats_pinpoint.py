"""Pinpoint:
one page, no account. Rails controls plus React ones without names of their own.

The markup was first described in atsfill's docs/adapters/pinpoint.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from .adapters import Blocked
from .ats_tidy import TidyAdapter
from .forms import Snapshot

log = logging.getLogger("jobagent")

DEMO = re.compile(r"(?i)this is a demo environment|this is not a real job|applying here will not apply you")
POSTING = re.compile(r"(?i)^(https://[^/?#]+/[a-z]{2}(?:-[a-z]{2})?/postings/[0-9a-f-]{36})")


class Pinpoint(TidyAdapter):
    name = "pinpoint"
    HOSTS = ("pinpointhq.com",)
    root = "form#application-form"
    TIDY = r"""
      let did = false;
      const LABEL = '.external-form__label';
      const need = (l) => /label--required/.test(l.className + ' ' + [...l.querySelectorAll('*')].map((e) => e.className).join(' '));
      // yes / no: each answer is named "<question> yes", the question itself belongs to no box
      for (const box of root.querySelectorAll('input[type="radio"][aria-labelledby^="answer-label"]')) {
        const l = document.querySelector(`label[for="${CSS.escape(box.id)}"]`);
        let q = box.parentElement;
        while (q && !q.querySelector(':scope > ' + LABEL)) q = q.parentElement;
        if (!l || !q) continue;
        box.removeAttribute('aria-labelledby');
        set(q, 'role', 'radiogroup');
        if (need(q.querySelector(':scope > ' + LABEL))) set(q, 'aria-required', 'true');
        did = true;
      }
      // lists drawn by react-select, and boxes whose label points at nothing
      for (const box of root.querySelectorAll('.react-select input[role="combobox"], .react-select__input, .file-field__input')) {
        if (box.type === 'hidden') continue;
        let q = box.closest('.react-select, .file-field') || box, l = null;
        for (let i = 0; i < 6 && q && !l; i++, q = q.parentElement) {
          for (let s = q.previousElementSibling; s && !l; s = s.previousElementSibling) if (s.matches(LABEL) || s.matches('label')) l = s;
        }
        if (!l) continue;
        const name = words(l.querySelector('div, .external-form__label--title') || l);
        if (box.type !== 'file') did = set(box, 'aria-label', name) || did;
        const sent = box.type === 'file' && box.closest('.file-field').querySelector('.bp3-tag, [class*="tag"]');
        if (need(l) && !sent) did = set(box, 'aria-required', 'true') || did;
        if (sent && box.hasAttribute('aria-required')) { box.removeAttribute('aria-required'); did = true; }
      }
      for (const c of root.querySelectorAll('.react-select__control')) did = set(c, 'aria-haspopup', 'listbox') || did;  // what to click when its value covers the box
      for (const c of root.querySelectorAll('.react-select__placeholder')) if (c.style.pointerEvents !== 'none') c.style.pointerEvents = 'none';
      // pretty-checkbox: the unseen box lies over its own label and takes the click meant for it
      for (const box of root.querySelectorAll('.pretty input[type="checkbox"]')) if (box.style.pointerEvents !== 'none') { box.style.pointerEvents = 'none'; did = true; }
      return did;"""

    def is_closed(self, snap: Snapshot) -> bool:
        # "This is a demo environment for testing purposes only. This is not a real job"
        return bool(DEMO.search(snap.text)) or super().is_closed(snap)

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """The phone box puts the cursor at the end when it is entered: filled a second time, the number stood there twice."""
        problems = super().check(page, snap, ctx)
        for box in page.locator(f'{self.root} input[type="tel"]').all():
            v = box.input_value()
            if len(v) > 10 and len(v) % 2 == 0 and v[:len(v) // 2] == v[len(v) // 2:]:
                box.fill("")
                box.fill(v[:len(v) // 2])
                log.info("   电话被网页接成了两遍，已经改回一遍")
                if box.input_value() != v[:len(v) // 2]:
                    problems.append("电话那一格的号码不对")
        return problems

    def start_url(self, row) -> str:
        m = POSTING.match(row["url"])
        return m.group(1) if m else row["url"]

    def form_url(self, page: Page, row) -> str:
        m = POSTING.match(page.url)
        if not m:
            raise Blocked("Pinpoint 的岗位页没有打开（被转到了别的页面），请手动看一下")
        return m.group(1) + "/applications/new"
