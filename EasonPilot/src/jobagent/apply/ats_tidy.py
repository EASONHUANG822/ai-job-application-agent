"""Small hiring systems whose pages the common reader (extract.js) half understands: a script puts the missing names and roles on
the page (which words are the question, that two styled boxes are a choice), then everything goes the common way. Only ARIA
names, roles and required marks are added; what the page sends is untouched.

`TIDY` is the body of a function(root) returning true when it changed something. It runs again whenever the page draws something
new (a question that opens under an answer)."""
from __future__ import annotations

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .adapters import Adapter, Skip, dismiss_cookies, keep_posting, settle
from .forms import Snapshot

_INSTALL = """() => {
  if (!window.__jaTidy) {
    const set = (e, k, v) => { if (e && e.getAttribute(k) !== v) { e.setAttribute(k, v); return true; } return false; };
    const words = (e) => ((e && (e.innerText || e.textContent)) || '').replace(/\\s+/g, ' ').trim();
    const tidy = (root) => { %s };
    window.__jaTidied = false;
    window.__jaTidy = () => { try { if (tidy(document)) window.__jaTidied = true; } catch (e) { window.__jaTidyError = String(e); } };
    new MutationObserver(window.__jaTidy).observe(document.documentElement, {childList: true, subtree: true});
  }
  window.__jaTidy();
  const did = window.__jaTidied;
  window.__jaTidied = false;
  return did;
}"""


class TidyAdapter(Adapter):
    TIDY = "return false;"

    def tidy(self, page: Page) -> bool:
        """True when the page now reads differently than it did for the last snapshot."""
        try:
            return bool(page.evaluate(_INSTALL.replace("%s", self.TIDY)))
        except PlaywrightError:  # on its way to another page
            return False

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        return self.tidy(page) or super().handle_auth(page, snap, ctx)

    def prepare(self, page: Page, ctx) -> bool:
        changed = super().prepare(page, ctx)
        return self.tidy(page) or changed

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """A page that was still loading, or a menu's "Submit Application", passed for a finished form: an application in which no question was seen isn't one."""
        unseen = [] if ctx.seen or ctx.qa else ["整份申请一道题都没有读到，页面可能还没加载完"]
        return unseen + super().check_before_submit(page, ctx)

    def is_success(self, snap: Snapshot) -> bool:
        """Never while the form is still there. Paycor's says "Thank you for your interest. Please complete the fields below" above its
        boxes: a form sent back for a missing answer passed for an application."""
        return self.submit_button(snap) is None and super().is_success(snap)

    def form_url(self, page: Page, row) -> str:
        """The address of the form, seen from the posting that is open now."""
        return page.url

    def drawn(self, page: Page) -> None:
        """Wait until the posting can be read."""
        settle(page, 1500)

    def open(self, page: Page, row, ctx, snapshot) -> None:
        """The posting first (the last check reads its requirements), then the form, both by address."""
        page.goto(self.start_url(row), wait_until="domcontentloaded", timeout=45000)
        self.drawn(page)
        snap = snapshot(page, None)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        if snap.captcha:
            return  # the runner says so
        keep_posting(page, ctx)
        page.goto(self.form_url(page, row), wait_until="domcontentloaded", timeout=45000)
        settle(page, 2000)
        dismiss_cookies(page, snapshot(page, None))
        self.tidy(page)

    def after_check(self, page: Page, row, ctx, snapshot) -> None:
        """The check stood in place of the posting or of the form: both are opened by address, as before it."""
        self.open(page, row, ctx, snapshot)
