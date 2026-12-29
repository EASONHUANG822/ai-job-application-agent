"""Knorr-Bremse: SuccessFactors behind it, but the application is a window of the site's own making, all of it
in the shadow of one <kb-apply-dialog>: a welcome, then personal data, files, questions, and a last page. No account, no human check.

extract.js reads a page's own elements only; "kb-apply-dialog >>>" as the root tells it to read inside that window. Playwright's locators get there by themselves."""
from __future__ import annotations

import contextlib
import logging
import re
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import forms, timing
from .adapters import Adapter, Blocked, Failed, Skip, Stalled, dismiss_cookies, keep_posting, posted_pay, settle
from .forms import Snapshot

log = logging.getLogger("jobagent")
WINDOW = "kb-apply-dialog"
RESUME = "Resume/CV（申请窗口第二步）"
# The window's own program goes here once the server has taken the application, and at no other time. What the page says ("Your application has been
# sent!") stands in another shadow, where nobody reads it
SENT = re.compile(r"(?i)^https://careers\.knorr-bremse\.com/(?:[^?#]*/)?application-success/?(?:[?#]|$)")
# its answers that mean "not taken". Anything else ("Unknown error occurred"): the application may be in all the same
REFUSED = re.compile(r"(?i)already a profile with this email|already applied for this position|files with active content|upload failed|no job loaded")
COUNTERS = re.compile(r"(?i)(^|\.)(google-analytics|googletagmanager|doubleclick|linkedin|facebook|bing|hotjar|clarity)\.")
SHOWN_SECONDS = 20  # until the name of an uploaded file stands in the window


class KnorrBremse(Adapter):
    name = "knorr"
    HOSTS = ("careers.knorr-bremse.com",)
    root = f"{WINDOW} >>>"
    SUBMIT = re.compile(r"(?i)^(apply|submit( (my |your )?application)?|send( my)? application)$")  # "Apply now" is the posting's

    def _window(self, page: Page):
        """The page holds three of them, one per Apply button; the open one shows its content."""
        return page.locator(f"{WINDOW} .wrapper-container").locator("visible=true")

    def open(self, page: Page, row, ctx, snapshot) -> None:
        self._page = page
        page.goto(self.start_url(row), wait_until="domcontentloaded", timeout=45000)
        settle(page, 2500)
        snap = snapshot(page, None)
        dismiss_cookies(page, snap)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        if snap.captcha:
            return  # the runner says so
        self._keep_posting(page, ctx)
        timing.mark("进申请入口")
        apply = page.locator("a, button").filter(has_text=re.compile(r"apply now", re.I)).locator("visible=true")
        with contextlib.suppress(PlaywrightError):  # drawn half a second after the rest
            apply.first.wait_for(timeout=10000)
        for n in reversed(range(apply.count())):  # the first lies under the page's header
            try:
                apply.nth(n).click(timeout=5000)
                self._window(page).first.wait_for(timeout=8000)
                break
            except PlaywrightError:
                continue
        else:
            raise Stalled("点了 Apply now，申请窗口没有打开")
        for _ in range(4):  # the welcome asks nothing. Pressed while the window is still being drawn, its button does nothing
            page.wait_for_timeout(1500)
            if self.has_form(now := snapshot(page, self.root)):
                return
            if (first := self.next_button(now)) is not None:
                page.locator(f'[data-ja-id="{first["id"]}"]').first.click(timeout=8000)
        raise Stalled("申请窗口打开了，点了「Next」也没有看到要填的格子")

    def _keep_posting(self, page: Page, ctx) -> None:
        """The posting lies in what the window's page puts in its shadow: the page's own text has 600 characters, none of them about the job."""
        keep_posting(page, ctx)
        text = "\n".join(x.evaluate("e => e.innerText").strip() for x in page.locator('h1, [itemprop="jobLocation"], [itemprop="description"]').all())[:40000]
        if len(text) > len(getattr(ctx, "posting", "") or ""):
            ctx.posting = text
            if pay := posted_pay(text):
                ctx.profile = {**ctx.profile, "posted_pay": pay}

    def is_success(self, snap: Snapshot) -> bool:
        return bool(SENT.search(snap.url))

    def turned_away(self) -> str:
        """It says no in a window of its own, <kb-error>, laid over the form: that one has no size itself, only the dialog in it."""
        with contextlib.suppress(PlaywrightError):
            for said in self._page.locator("kb-error dialog[open]").all_inner_texts():
                log.info("   网站的弹窗：%s", " ".join(said.split())[:200])
                if REFUSED.search(said):
                    return " ".join(said.split())[:200]
        return ""

    def kept_back(self, snap: Snapshot | None, sent: list[str]) -> bool:
        """An answer it finds wrong: the form stays and nothing goes out, not even the file, which is sent up by Apply as well."""
        return snap is not None and not self.is_success(snap) and all(COUNTERS.search(urlsplit(s.split(" ", 1)[1]).netloc) for s in sent)

    def clear_way(self, page: Page, ctx) -> None:
        """The first application makes a profile; from then on the site knows the address and wants a sign-in."""
        if page.locator("kb-email-exists dialog[open]").count():
            raise Blocked("这个邮箱在 Knorr-Bremse 的网站上已经有资料，要登录才能再投，请手动投")

    def save(self, page: Page, ctx) -> None:
        self.clear_way(page, ctx)

    def printed(self, page: Page) -> str:
        """The window's own words; the page behind it is the posting, and says nothing the applicant agrees to."""
        shown = self._window(page)
        return "\n".join(shown.all_inner_texts()) if shown.count() else super().printed(page)

    def has_form(self, snap: Snapshot) -> bool:
        return any(f["kind"] != "file" for f in snap.fields)

    def prepare(self, page: Page, ctx) -> bool:
        changed = super().prepare(page, ctx)
        box = self._window(page).locator('csb-upload[name="resume"]').locator("visible=true")
        if not box.count() or ctx.resume_pdf is None or self._shows(page, ctx.resume_pdf.name):
            return changed
        box.locator('input[type="file"]').first.set_input_files(str(ctx.resume_pdf), timeout=15000)
        for _ in range(SHOWN_SECONDS * 2):
            if self._shows(page, ctx.resume_pdf.name):
                break
            page.wait_for_timeout(500)
        else:
            raise Failed("简历没有传上：申请窗口里看不到文件名")
        if not any(q["label"] == RESUME for q in ctx.qa):
            ctx.qa.append({"label": RESUME, "kind": "file", "value": "resume", "basis": "简历", "error": None, "nth": 0})
        log.info("   简历已传：%s", ctx.resume_pdf.name)
        return True

    def _shows(self, page: Page, name: str) -> bool:
        return self._window(page).locator('csb-upload[name="resume"]').get_by_text(name).count() > 0

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        sent = any(q["kind"] == "file" and q["value"] == "resume" and not q["error"] for q in ctx.qa)
        return ([] if sent else ["简历没有传上"]) + ([] if ctx.seen else ["整份申请一道题都没有读到"]) + super().check_before_submit(page, ctx)
