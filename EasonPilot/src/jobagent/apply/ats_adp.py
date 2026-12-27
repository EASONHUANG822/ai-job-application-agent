"""ADP: both of its career centres are left to the applicant, and Apply is never clicked on either.

workforcenow.adp.com: no password; Apply asks for name,
email and phone, then sends a one-time code. The page's own script adds `w: navigator.webdriver` to every request for a code and
every sign-in, and loads F5's bot defence. For this program that says "true": the site answered "success", the page said "sent to
your email address", and no mail came, three times out of three. That the flag is the reason is a conclusion, not something ADP
says; trying it without the flag would mean hiding that a program is at work, which this project does not do.

myjobs.adp.com: signed in, Apply itself sends the application and the questions come after it (atsfill's
notes, docs/adapters/adpmyjobs.md, MIT). A click there is a real submission, in a dry run too."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from playwright.sync_api import Page

from .adapters import Adapter, Blocked, Skip, keep_posting, until_visible
from .forms import Snapshot

WORKFORCE, MYJOBS = "workforcenow.adp.com", "myjobs.adp.com"
_WHY = {
    WORKFORCE: "ADP 能认出自动程序，程序要的验证码从来没寄到（试过 3 家），程序投不了。请用你自己平时的浏览器打开岗位链接，点 Apply，收验证码，自己投",
    MYJOBS: "ADP 这种招聘页登录后一点 Apply 就算交了申请，题目在那之后才出现，程序不点。请用你自己平时的浏览器打开岗位链接，自己投",
}
_DRAWN = "#recruitment_jobDescription_candidateApply:visible, sdf-button:visible:has-text('Apply'), " \
         ":text-matches('no longer accepting applications|problem with the service', 'i')"


def leave_to_the_applicant(url: str) -> None:
    """Called before anything is pressed, also when an employer's own page has led to ADP."""
    if why := _WHY.get((urlsplit(url).hostname or "").lower()):
        raise Blocked(why)


class ADP(Adapter):
    HOSTS = (MYJOBS, WORKFORCE)

    def open(self, page: Page, row, ctx, snapshot) -> None:
        page.goto(self.start_url(row), wait_until="domcontentloaded", timeout=45000)
        until_visible(page, _DRAWN, 25000)  # the posting is drawn about 10 s after the page has loaded
        snap = snapshot(page, None)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        if re.search(r"(?i)problem with the service", snap.text[:3000]):  # OceanFirst, Superior Essex: the posting was gone
            raise Blocked("ADP 打不开这个岗位（Problem with the service），多半已经关闭，请你自己打开链接看一眼")
        keep_posting(page, ctx)
        leave_to_the_applicant(page.url)
        super().open(page, row, ctx, snapshot)  # the link has led somewhere else

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if re.search(r"(?i)myjobs\.adp\.com/[^/?#]+/auth\b", page.url):
            raise Blocked("ADP 没有密码，每次登录都用发到邮箱或手机的一次性验证码，这一步要你本人来：打开岗位链接，点 Apply，收验证码，自己投")
        return super().handle_auth(page, snap, ctx)
