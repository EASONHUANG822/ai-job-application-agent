"""Teamtailor:
one page at <posting>/applications/new, no account. Some employers hold the application until a link they e-mail is opened.

The markup was first described in atsfill's docs/adapters/teamtailor.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import contextlib
import html
import imaplib
import re
import time
from datetime import datetime
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import accounts
from .adapters import Blocked, dismiss_cookies, settle
from .ats_tidy import TidyAdapter
from .forms import Snapshot, snapshot

OTHER_JOBS = re.compile(r"(?i)\b(other|future|new|upcoming) (job|employment|career|position|role|opportunit|posting|vacanc)")
POSTING = re.compile(r"(?i)^(https://[^/?#]+(?:/[a-z]{2}(?:-[a-z]{2})?)?/jobs/\d+[^/?#]*)")
HELD = re.compile(r"(?i)^https://([^/?#]+)(?:/[a-z]{2}(?:-[a-z]{2})?)?/jobs/(\d+)[^/?#]*/applications/email_verification_needed\b")
# the voluntary survey comes once the application is in: at /surveys?job_application_id=…, or behind a key of its own, 32 random bytes as
# text, with or without the number
SENT = re.compile(r"(?i)/applications/[0-9a-f-]{36}/thanks|/jobs/\d+[^/?#]*/surveys(?:\?(?:[^#]*&)?job_application_id=[0-9a-f-]{36}|"
                  r"/(?-i:(?=[\w-]*\d)(?=[\w-]*[a-z])(?=[\w-]*[A-Z]))[\w-]{40,}/?(?:[?#]|$))")
MAIL_WAIT = 90  # seconds; MacLean-Fogg's came within one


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
        """The voluntary EEO survey comes after the application, and its address has the application's number."""
        return bool(SENT.search(snap.url)) or not HELD.match(snap.url) and super().is_success(snap)

    def finish_by_mail(self, page: Page, snap: Snapshot, ctx, since: datetime) -> bool:
        """"We've sent you an email. Please click the verification link to complete your application": asked of an address that has
        applied there before. Only the link of this employer's own site for this same posting is opened."""
        if not (m := HELD.match(snap.url)):
            return False
        from .. import code_access
        if (box := code_access.activation_mailbox(ctx.profile["contact"]["email"])) is None:
            raise Blocked("点了提交，但要点网站发来的邮件里的链接才算交上；程序读不到邮箱，请本人点一下那封邮件，不要重投")
        host, number = m.groups()
        # some send it from their own address (recruiting.macleanfogg.com). Gmail finds that name, but not the whole host of a link
        own = accounts._registrable(host)
        name = host.split(".")[0] if own == "teamtailor.com" else own.split(".")[0]
        link = re.compile(rf"""(https://{re.escape(host)}(?:/[a-z]{{2}}(?:-[a-z]{{2}})?)?/jobs/{number}(?!\d)[^/\s"'<>]*/applications/confirm_email/[^\s"'<>]+)""")
        end, url = time.monotonic() + MAIL_WAIT, None
        while not url and (left := end - time.monotonic()) > 0:
            try:
                url = box.wait_for("teamtailor", link, since, timeout=left, naming=name)
            except (OSError, imaplib.IMAP4.error):  # Gmail didn't answer once
                page.wait_for_timeout(3000)
        if not url:
            # "点了提交" and "本人" keep it off the pile of the unfinished (apply_jobs.unfinished): the site has the application already
            raise Blocked(f"点了提交，但要点网站发来的邮件里的链接才算交上；{MAIL_WAIT} 秒内没有收到这封邮件，申请没有交上：收到后请本人点一下，不要重投")
        page.goto(html.unescape(url), wait_until="domcontentloaded", timeout=45000)
        settle(page, 5000)  # "If you are not automatically redirected, please click the button below to complete your application"
        words = re.compile(r"^\s*complete application\s*$", re.I)
        done = page.get_by_role("button", name=words).locator("visible=true")
        # Primergy's is a link. Only one that stays with this posting
        onward = re.compile(rf"(?i)^https://{re.escape(host)}(?:/[a-z]{{2}}(?:-[a-z]{{2}})?)?/jobs/{number}(?!\d)[^/?#]*/applications/verify_email/")
        there = page.get_by_role("link", name=words).locator("visible=true")
        with contextlib.suppress(PlaywrightError):  # it may be leaving the page just now
            if not done.count() and there.count() == 1 and onward.match(str(there.evaluate("e => e.href", timeout=3000) or "")):
                done = there
        if "/confirm_email/" in page.url and done.count() == 1:
            dismiss_cookies(page, snapshot(page, None))
            with contextlib.suppress(PlaywrightError):  # it may be leaving the page just now
                done.click(timeout=8000)
        settle(page, 2000)
        return True
