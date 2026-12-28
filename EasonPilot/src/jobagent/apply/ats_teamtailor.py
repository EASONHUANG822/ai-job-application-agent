"""Teamtailor:
one page at <posting>/applications/new, no account. Some employers hold the application until a link they e-mail is opened.

The markup was first described in atsfill's docs/adapters/teamtailor.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from playwright.sync_api import Page

from .adapters import Blocked
from .ats_tidy import TidyAdapter
from .forms import Snapshot

OTHER_JOBS = re.compile(r"(?i)\b(other|future|new|upcoming) (job|employment|career|position|role|opportunit|posting|vacanc)")
POSTING = re.compile(r"(?i)^(https://[^/?#]+(?:/[a-z]{2}(?:-[a-z]{2})?)?/jobs/\d+[^/?#]*)")


class Teamtailor(TidyAdapter):
    name = "teamtailor"
    HOSTS = ("teamtailor.com",)
    root = "form#job-application-form"
    TIDY = r"""
      let did = false;
      const form = root.querySelector('form#job-application-form');
      if (!form) return false;
      // "First name* Required": the last word is there for screen readers only
      for (const s of form.querySelectorAll('sup[aria-hidden="true"] + span')) {
        if (/^required$/i.test(words(s)) && s.style.display !== 'none') { s.style.display = 'none'; did = true; }
      }
      // a drop-down made of menu items over hidden radios: the same as a list box, by another name
      for (const b of form.querySelectorAll('button[aria-haspopup="menu"][aria-controls^="dropdown-"]')) {
        const menu = document.getElementById(b.getAttribute('aria-controls'));
        const items = menu ? [...menu.querySelectorAll('[role="menuitemradio"], [role="menuitemcheckbox"]')] : [];
        if (!items.length) continue;
        set(b, 'aria-haspopup', 'listbox');
        set(menu, 'role', 'listbox');
        items.forEach((i) => set(i, 'role', 'option'));
        // questions that decide who may apply stand first, and nothing below opens before they are answered: its choices are read from
        // the page instead, or "December 2027" was the answer to a list that says "Fall 2027" (MacLean-Fogg, 2026-12-28)
        b.dataset.jaOptions = JSON.stringify(items.map(words).filter(Boolean));
        did = true;
      }
      // once something is picked, its button still says "Select an option" too, for screen readers
      for (const b of form.querySelectorAll('button[aria-controls^="dropdown-"]')) {
        const picked = b.querySelector('[data-forms--inputs--choice-target^="selectedOption"]'), hint = b.querySelector(':scope > .sr-only');
        if (!picked || !hint) continue;
        const want = (picked.textContent || '').trim() ? 'none' : '';
        if (hint.style.display !== want) { hint.style.display = want; did = true; }
        if (b.hasAttribute('aria-label')) { b.removeAttribute('aria-label'); did = true; }  // "Select an option"; its question is in aria-labelledby
      }
      // an uploaded file is listed under its box, and the box itself is empty again: no longer asked for once it is there
      for (const box of form.querySelectorAll('[data-controller="forms--inputs--upload"]')) {
        const list = box.querySelector('[data-forms--inputs--upload-target="previewsContainer"]'), star = box.querySelector('label sup');
        const held = [...box.querySelectorAll('input[name$="_remote_url]"]')].some((i) => !i.disabled && /^https:/.test(i.value));
        if (!list || !star) continue;
        const want = held ? 'none' : '';
        if (star.style.display !== want) { star.style.display = want; did = true; }
      }
      return did;"""

    def relevant(self, f: dict) -> bool:
        """Being kept for other jobs is optional, and at an employer the same box also asks for e-mails about new postings: left alone."""
        return not (f["kind"] == "checkbox_single" and not f.get("required") and OTHER_JOBS.search(f.get("label") or "")) and super().relevant(f)

    def start_url(self, row) -> str:
        m = POSTING.match(row["url"])
        return m.group(1) if m else row["url"]

    def form_url(self, page: Page, row) -> str:
        m = POSTING.match(page.url)
        if not m:
            raise Blocked("Teamtailor 的岗位页没有打开（被转到了别的页面），请手动看一下")
        self._host = urlsplit(page.url).hostname
        return m.group(1) + "/applications/new"

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if (host := getattr(self, "_host", None)) and urlsplit(page.url).hostname != host:
            raise Blocked(f"这家公司在别的网站收申请（{urlsplit(page.url).hostname}），请手动投")
        return super().handle_auth(page, snap, ctx)

    def is_success(self, snap: Snapshot) -> bool:
        return bool(re.search(r"/applications/[0-9a-f-]{36}/thanks", snap.url)) or super().is_success(snap)
