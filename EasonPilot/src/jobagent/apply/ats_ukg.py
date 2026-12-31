"""UKG Pro Recruiting (recruiting*.ultipro.com / .ca, *.rec.pro.ukg.net): getting in. The form is in ats_ukg_form.py.

"Apply now" leads to one shared sign-in host (Auth0), but every employer keeps its own accounts: the name of the board in
the address (CON1051CONPC) tells them apart. A new account is an address and a password (one box), then a last page with
name, phone, the privacy policy and a Cloudflare human check. The employer keeps nothing until that page is saved
. The check is the person's, once per
employer; after that the program signs in by itself."""
from __future__ import annotations

import re
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import accounts, person
from .adapters import Blocked, settle
from .ats_ukg_form import UKGForm
from .forms import Snapshot

_AUTO = '[data-automation="registrationDetails-{}"]'
_TOKEN = '[name="cf-turnstile-response"]'
NEEDS_PERSON = ("{} 要先注册账号，注册的最后一页有人机验证，只能你本人点（每家公司一次，以后程序自己登录）：运行 "
                "找岗位/register.py --headed {}，在打开的窗口里点一下；或者你自己在它的网站上用 credentials.txt 的邮箱和密码注册")


def site(url: str) -> accounts.Site:
    board = re.search(r"(?i)/([a-z]{3}\d{4}[a-z]*)/jobboard/", url)
    name = board.group(1).upper() if board else "?"
    return accounts.Site(f"UKG（{name}）", f"ukg:{name.lower()}", UKG.HOSTS, kept_later=True)


class UKG(UKGForm):
    HOSTS = ("ultipro.com", "ultipro.ca", "ukg.net")

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        here = site(ctx.row["url"])
        if re.search(r"(?i)/AuthCode/Register\b", page.url):
            self._finish_account(page, ctx, here)
            return True
        if accounts.on_auth_page(page) and ctx.credentials and not ctx.headed and accounts.signin_failed(ctx, here) \
                and not accounts.known(here, ctx.credentials[0]):
            raise Blocked(NEEDS_PERSON.format(here.name, ctx.row["id"]))  # known beforehand: don't start a sign-up nobody can finish
        return accounts.handle(page, ctx, here)

    def _finish_account(self, page: Page, ctx, here: accounts.Site) -> None:
        """The last page of a new account. Text messages stay off; the human check is left to the person."""
        if not ctx.headed:
            raise Blocked(NEEDS_PERSON.format(here.name, ctx.row["id"]))
        address, _ = accounts.login(ctx, here)
        name, phone = ctx.profile["name"], re.sub(r"\D", "", str(ctx.profile["contact"]["phone"]))
        for box, value in (("firstName-input", name["first"]), ("lastName-input", name["last"]), ("phoneNumber-input", phone)):
            put = page.locator(_AUTO.format(box)).locator("input").first
            if put.count():
                put.fill("")
                put.press_sequentially(value)  # UKG's own boxes take typed keys only (atsfill's notes on 16 employers)
        for tick in page.locator('[data-automation^="registrationDetails-"][data-automation$="checkbox"]').all():
            # only the policy the account needs; text messages and AI scoring (ticked beforehand at some employers) are optional
            want = "privacy" in (tick.get_attribute("data-automation") or "")
            if (tick.get_attribute("aria-checked") == "true") != want:
                tick.click()
        accounts.note_terms(ctx, f"{here.name} Consent and Privacy Policy")
        accounts.keep_picture(page, here)  # now: the person may press the button themselves
        from .runner import PERSON_WAIT, _call_person
        token = page.locator(_TOKEN).first
        try:
            if token.count() and not token.input_value():
                person.take(page, ctx)
                _call_person(page, f"{ctx.row['company']}：注册的最后一页要你点一下人机验证（等 {PERSON_WAIT // 60} 分钟）。只点它，别的由程序来")
            end = time.time() + PERSON_WAIT
            go = page.locator(_AUTO.format("submit-button")).first
            while time.time() < end:
                try:
                    if not re.search(r"(?i)/AuthCode/Register\b", page.url):
                        break  # the person pressed the button too
                    if (not token.count() or token.input_value()) and "disabled" not in (go.get_attribute("class") or ""):
                        person.came()
                        go.click()
                        settle(page, 4000)
                        break
                    if getattr(ctx, "person_turn", None) and person.was_away(ctx):  # he said "stop"
                        raise Blocked(person.STOPPED)
                    page.wait_for_timeout(500)
                except PlaywrightError:
                    settle(page, 2000)
            else:
                person.nobody_came()
                raise Blocked(f"{PERSON_WAIT // 60} 分钟内没有点人机验证，{here.name} 的账号没有建好")
        finally:
            person.leave(ctx)
        if re.search(r"(?i)/AuthCode/Register\b", page.url):
            raise Blocked(f"{here.name} 的账号没有建好：" + "；".join(self._errors(page))[:200])
        accounts.remember(here, address, "程序注册，本人点了人机验证")

    @staticmethod
    def _errors(page: Page) -> list[str]:
        from .forms import snapshot
        return snapshot(page, None).errors[:3] or ["页面没有变化"]
