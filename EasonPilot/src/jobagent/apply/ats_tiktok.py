"""An employer: from the posting to the first page of the application form.

"Apply Now" on the posting does nothing for a program; the form has its own address, /resume/<job>/apply, which leads to the
sign-in page and back. One account for all an employer jobs, by email (the other tab signs in by phone). Every page first opens
under the introduction of the site's AI assistant, which takes all clicks until "Maybe Later" is pressed.
An employer accepts two applications per person across all its companies: which two is the user's choice, not this file's.
"""
from __future__ import annotations

import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import accounts
from .adapters import Adapter, Blocked, settle
from .forms import Snapshot

# its own human check comes after "Create" ("Select 2 objects that are the same shape"): that is the person's to do
SITE = accounts.Site("TikTok", "tiktok", ("lifeattiktok.com", "tiktok.com"),
                     puzzle='#captcha_container, .captcha_verify_container, .captcha-verify-container, [id^="captcha-verify"], iframe[src*="captcha"]')
_COVER = ".hire-ai-assistant-guide-tt-mask"


class TikTok(Adapter):
    name = "tiktok"
    HOSTS = ("lifeattiktok.com",)

    def open(self, page: Page, row, ctx, snapshot) -> None:
        job = re.search(r"/(?:search|position|resume)/(\d{10,})", row["url"])
        if not job:
            raise Blocked("TikTok 的岗位链接里没有岗位号，打不开申请页，请手动投")
        page.goto(f"https://lifeattiktok.com/resume/{job[1]}/apply", wait_until="domcontentloaded", timeout=45000)
        settle(page, 6000)
        self.clear(page)

    def clear(self, page: Page) -> None:
        """Close the assistant's introduction. It says itself that its chat has nothing to do with the application."""
        later = page.locator(_COVER).get_by_role("button", name="Maybe Later").first
        try:
            if later.is_visible():
                later.click(timeout=5000)
                page.wait_for_timeout(800)
        except PlaywrightError:
            pass

    def agree(self, page: Page, ctx) -> None:
        """"I have read and agree to the User Agreement and Candidate Privacy Policy": without it the page won't sign in."""
        box = page.locator('input[type="checkbox"]:visible')
        if box.count() != 1 or box.is_checked():
            return
        words = box.evaluate("""e => { let a = e; while (a && !(a.innerText || '').trim()) a = a.parentElement; return a ? a.innerText.replace(/\\s+/g, ' ').trim() : ''; }""")
        if not re.match(r"(?i)I have read and agree to the User Agreement and Candidate Privacy Policy$", words):
            raise Blocked(f"TikTok 登录页要勾的条款变了，请本人看过再投：{words[:160]}")
        box.check(timeout=5000)
        accounts.note_terms(ctx, words)

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        self.clear(page)
        if accounts.on_auth_page(page):
            self.agree(page, ctx)
        return accounts.handle(page, ctx, SITE)
