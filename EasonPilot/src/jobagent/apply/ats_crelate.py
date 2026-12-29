"""Crelate (jobs.crelate.com/portal/<employer>/job/<id>): one page, no account. Its boxes are
Kendo's, which call a date box a list ("combobox") and mark a required one with a red star beside the question only."""
from __future__ import annotations

import re

from playwright.sync_api import Page

from .ats_tidy import TidyAdapter


class Crelate(TidyAdapter):
    HOSTS = ("jobs.crelate.com",)
    TIDY = r"""
      let did = false;
      for (const e of root.querySelectorAll('input[data-role="datepicker"][role="combobox"]')) {
        did = set(e, 'role', 'textbox') || did;
        e.removeAttribute('aria-haspopup');
        if (!e.placeholder) e.placeholder = 'MM/DD/YYYY';
        // a date that is only typed is gone once the cursor leaves the box: the box's own program is told
        if (!e.dataset.jaTold) {
          e.dataset.jaTold = '1';
          e.addEventListener('input', () => {
            const own = window.jQuery && jQuery(e).data('kendoDatePicker'), m = e.value.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
            if (own && m) { own.value(new Date(+m[3], +m[1] - 1, +m[2])); own.trigger('change'); }
          });
        }
      }
      for (const star of root.querySelectorAll('.cr-form-item > .cr-required-indicator'))
        for (const e of star.parentElement.querySelectorAll('input[role="combobox"], textarea, select')) did = set(e, 'aria-required', 'true') || did;
      // yes / no is a list to pick several from: what is picked stands beside the box, and the box was then called "Yes"
      for (const e of root.querySelectorAll('.cr-form-item .k-multiselect input[role="combobox"]')) {
        did = set(e, 'aria-label', words(e.closest('.cr-form-item').querySelector('strong'))) || did;
        for (const [box, name] of [[e.closest('.k-multiselect'), 'ja-control'], ...[...e.closest('.k-multiselect').querySelectorAll('.k-chip-label')].map((c) => [c, 'ja-multi-value'])])
          if (!box.classList.contains(name)) { box.classList.add(name); did = true; }
      }
      // Jarrett ends with "Name:", "Phone:", "Email:" three times over, under no heading: other people's, the applicant's own come first
      let n = 0;
      for (const item of root.querySelectorAll('.cr-form-item.short-answer')) {
        const said = words(item.querySelector('strong')).replace(/[\s:*]+$/, ''), box = item.querySelector('input[type="text"]');
        if (/^name$/i.test(said)) n += 1;
        if (n && box && /^(name|phone|e-?mail)$/i.test(said)) did = set(box, 'aria-label', `Reference ${n} — ${said}`) || did;
      }
      return did;"""

    def form_url(self, page: Page, row) -> str:
        return re.sub(r"(/portal/[^/]+/job)/(?!apply/)", r"\1/apply/", page.url.split("?")[0], count=1)
