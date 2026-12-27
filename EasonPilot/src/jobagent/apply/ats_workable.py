"""Workable: one page, no account; the generic form filling does the rest.

Two things ended as "not confirmed" although nothing had been sent, and three of those stop every application:
- After Submit the site runs Cloudflare Turnstile. It usually passes by itself; when it asks for a click, the box is 65 px
  high and `extract.js` counts human checks from 100 px. The click is the person's. Only a box that stays for 15 s counts:
  one that is still passing by itself has sent the application a moment later. Submit was clicked, so a box that stays is
  "not confirmed", never "not sent": the site may have it, and applying by hand would be the second time.
- The site refuses a value (a phone number it takes for a wrong one) only beside its box, and Submit then does nothing."""
from __future__ import annotations

import contextlib
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .adapters import Adapter, Failed
from .forms import Snapshot

_REFUSED_JS = """() => [...document.querySelectorAll('[id$="_error"]')].filter((e) => e.getClientRects().length && (e.innerText || '').trim())
  .map((e) => e.id.replace(/_error$/, '') + '：' + e.innerText.replace(/\\s+/g, ' ').trim().slice(0, 160))"""


class Workable(Adapter):  # still "generic" by name: everything a page of unknown make gets, it gets too
    HOSTS = ("workable.com",)
    CHECK_STAYS = 15.0  # seconds
    may_have_sent = True
    _since: float | None = None  # when the box was first seen, without a break since

    def refused(self, page: Page) -> list[str]:
        try:
            return page.evaluate(_REFUSED_JS)
        except PlaywrightError:
            return []

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        return super().check_before_submit(page, ctx) + [f"网站不收这一格：{x}" for x in self.refused(page)]

    def _box_in_sight(self, page: Page) -> bool:
        """The human check drawn where the snapshot can't look into."""
        for frame in page.frames:
            with contextlib.suppress(PlaywrightError):
                if frame.url.startswith("https://challenges.cloudflare.com/") and (b := frame.frame_element().bounding_box()) and min(b["width"], b["height"]) > 40:
                    return True
        return False

    def email_code_needed(self, page: Page, snap: Snapshot) -> bool:
        """Asked after Submit, before anything else about the page: the small Turnstile box is a human check too."""
        if refused := self.refused(page):  # it looks at every box before it sends anything
            raise Failed("提交后网站不收这几格，申请没有发出去：" + "；".join(refused[:3]))
        if self.is_success(snap) or not (any(f.startswith("challenges.cloudflare.com") for f in snap.frames) or self._box_in_sight(page)):
            self._since = None
            return False
        self._since = self._since or time.monotonic()
        if time.monotonic() - self._since >= self.CHECK_STAYS:
            snap.captcha = True
        return False
