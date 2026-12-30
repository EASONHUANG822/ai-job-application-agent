"""Avature sites that want a sign-in before the form. The form is in
ats_avature_form.py.

Two kinds of "Create profile": a registration page, or straight on to the application itself
(Koch, an employer: /ApplicationMethods, the page that asks for the resume), where the account is made along with the form.
Sites that let anyone apply never show the sign-in; the second application there needs one."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page

from . import accounts
from .adapters import Adapter, Blocked, Failed, Skip, already_applied_reason, settle
from .ats_avature_form import _STEPS_JS, AvatureForm
from .forms import Snapshot, snapshot

log = logging.getLogger("jobagent")

_VERIFY_FIRST = re.compile(r"(?i)account has been (successfully )?created\.?\s.{0,80}\bverify your e-?mail( address)?\b", re.S)
_COMPLETE = re.compile(r"^\s*complete( (my|your))? application\s*$", re.I)
_KNOWN_HERE = re.compile(r"(?i)\balready submitted your personal information\b.{0,400}\bafter clicking apply\b", re.S)
_MAY_BE_DRAFT = re.compile(r"(?i)\bcontinue your application\b")
# what a page says itself, without its menus: "Already registered? Log in" can stand above every one
_OWN_WORDS_JS = """() => { let t = document.body.innerText;
  for (const e of document.querySelectorAll('header, nav, footer, a, button')) if ((e.innerText || '').trim()) t = t.replace(e.innerText, ' ');
  return t.replace(/[^.!?\\n]*\\?/g, ' '); }"""
# the applicant's page lists their applications; the status of one that was never sent leads back into it
_DRAFT_JS = """(job) => { const a = [...document.querySelectorAll('a[href]')].find((a) => /not complete|incomplete|in progress|draft/i.test(a.innerText)
  && ['jobId', 'folderId'].some((k) => new URL(a.href).searchParams.get(k) === job)); return a ? a.href : ''; }"""


def _password_errors(page: Page) -> str:
    """What stands under the password boxes: the list at the top only says "There are some errors"."""
    return page.evaluate("""() => [...document.querySelectorAll('input[type=password][aria-invalid=true]')].map((e) => (e.getAttribute('aria-describedby') || '').split(/\\s+/)
      .filter((i) => /error/i.test(i)).map((i) => (document.getElementById(i) || {}).innerText || '').join(' ')).join(' ').trim()""")


def site(url: str) -> accounts.Site:
    host = (urlsplit(url).hostname or "").lower()
    return accounts.Site(f"Avature（{host}）", f"avature:{host}", ("avature.net",))


class Avature(AvatureForm):
    HOSTS = ("avature.net", "careers.twosigma.com")
    returned = False  # opened the posting again after signing in
    home = ""         # the employer's own domain, from the job's own link, not from where that led: the password goes nowhere else
    tenant = ""       # "siemens" of siemens.avature.net
    portal = ""       # "externaljobs" of siemens.avature.net/en_US/externaljobs/JobDetail/1
    drafted = False   # went on with an application that was begun earlier
    applied_again = False  # pressed the Apply of the page that greets an applicant the site knows
    begun_again = False  # from the resume on once more, after the site said there is an account

    def already_applied(self, snap: Snapshot) -> str | None:
        return None if _MAY_BE_DRAFT.search(snap.text[:3000]) else super().already_applied(snap)  # _go_on_with_draft finds out

    def site(self, ctx) -> accounts.Site:
        return site(ctx.row["url"])

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        self._where(page)  # a page without questions never gets to check()
        here = self.site(ctx)
        self._know_home(ctx)
        if accounts.on_auth_page(page) and not self._ours(page.url):
            raise Blocked(f"登录页在别的网站上（{urlsplit(page.url).hostname}），没有填密码，请手动投")
        if self.new_account and (done := self._account_made(page, ctx, here)) is not None:
            return done
        if super().already_applied(snap) is not None and _MAY_BE_DRAFT.search(snap.text[:3000]):
            return self._go_on_with_draft(page, ctx)
        path = urlsplit(page.url).path
        begun = page.locator('a[href*="/ContinueApplication?"]:visible').or_(page.locator('a[href*="/ApplicationForm?"]:visible').filter(has_text=_COMPLETE)).first
        if not self.drafted and re.search(r"/JobDetail\b", path) and begun.count():
            # Several employers say so on the posting itself. The draft goes on after the resume, which the last check then misses: give it again
            draft = begun.evaluate("e => e.href")
            page.goto(re.sub(r"/(ContinueApplication|ApplicationForm)\?", "/ApplicationMethods?", draft), wait_until="domcontentloaded", timeout=45000)
            settle(page, 1500)
            if re.search(r"/ApplicationMethods\b", urlsplit(page.url).path) and page.locator("input[type=file]").count():
                self.drafted = True
                log.info("   网站上有一份上次没交的草稿，从传简历开始重新填")
                return True
            return self._from_its_first_page(page, draft)
        if not self.applied_again and not ctx.qa and re.search(r"/ApplicationConfirmation$", path) and _KNOWN_HERE.search(snap.text) and \
                (again := page.locator("a:visible, button:visible").filter(has_text=re.compile(r"^\s*Apply\s*$")).first).count():
            self.applied_again = True  # An employer's second posting: a page between Apply and the form, with an Apply of its own
            again.click(timeout=10000)
            settle(page, 2500)
            return True
        if re.search(r"/Error$", path):  # A posting that is still shown, but none of the ways to apply opens
            raise Failed("招聘网站报错（Page not found），这个岗位的申请页打不开，多半已经关了")
        if (re.search(r"(?i)/ApplicationMethods\b", path) or page.locator("form#manualRegisterMethodsForm").count()) and self._sign_in_first(page, ctx, here):  # An employer: /Job-Application
            return True
        if not accounts.on_auth_page(page):
            return self._back_to_the_job(page, ctx, here) or super().handle_auth(page, snap, ctx)
        if not re.search(r"(?i)/(login|register)\b", path) or self._in_application(page):
            return False  # a "Log in" box beside the ways to apply without one, or a new account's password among the questions
        if accounts.signin_failed(ctx, here) and not accounts.known(here, accounts.login(ctx, here)[0]):
            for start in page.locator('a[href*="/ApplicationMethods"]:visible').all():
                if here.create_link.match(" ".join(start.inner_text().split())):
                    start.click(timeout=10000)
                    settle(page, 2500)
                    log.info("   %s 没有单独的注册页，账号在申请表里建", here.name)
                    return True
        return accounts.handle(page, ctx, here)

    def _go_on_with_draft(self, page: Page, ctx) -> bool:
        """An employer says "You have already applied to this position … or continue your application" of one that a trial run left at
        step 2 of 3 as well. It is filled again from the first page of questions, so that the checks see all of them."""
        asked = parse_qs(urlsplit(page.url).query)
        job = (asked.get("jobId") or asked.get("folderId") or [""])[0]  # An employer: folderId
        mine = page.locator('a[href$="/Profile"]').first
        if self.drafted or not job or not mine.count():
            raise Failed("网站说这个岗位申请过或者有草稿，程序进不去那份草稿，请本人到网站的 My profile 里看一眼")
        page.goto(mine.evaluate("e => e.href"), wait_until="domcontentloaded", timeout=45000)
        settle(page, 1500)
        if not (draft := page.evaluate(_DRAFT_JS, job)):
            raise Skip(already_applied_reason(""))
        return self._from_its_first_page(page, draft)

    def _from_its_first_page(self, page: Page, draft: str) -> bool:
        self.drafted = True
        log.info("   网站上有一份上次没交的草稿，从第一页问题重新填")
        first = lambda url: re.sub(r"/ApplicationForm[3-9]\b", "/ApplicationForm2", url)  # noqa: E731
        page.goto(first(draft), wait_until="domcontentloaded", timeout=45000)
        settle(page, 1500)
        if first(page.url) != page.url:  # /ContinueApplication leads to the page that was reached
            page.goto(first(page.url), wait_until="domcontentloaded", timeout=45000)
            settle(page, 1500)
        for _ in range(6):  # An employer keeps one address for all its steps; the first has the contact details and the resume
            back = page.locator("button, a, input[type=submit]").filter(has_text=re.compile(r"^\W*(Previous|Back)\W*$")).locator("visible=true").first
            if (page.evaluate(_STEPS_JS) or [1])[0] <= 1 or not back.count():
                break
            back.click(timeout=10000)
            settle(page, 2000)
        return True

    def _know_home(self, ctx) -> None:
        host = (urlsplit(ctx.row["url"]).hostname or "").lower()
        self.home = accounts._registrable(host)
        self.tenant = host.removesuffix(".avature.net") if host.endswith(".avature.net") else ""
        self.portal = next((p for p in urlsplit(ctx.row["url"]).path.lower().split("/") if p and not re.fullmatch(r"[a-z]{2}([_-][a-z]{2})?", p)), "")

    def _ours(self, url: str) -> bool:
        """siemens.avature.net goes on at jobs.siemens.com: there the employer's own name has to be the domain's,
        and the part of the site the same ("externaljobs"): uop.avature.net is the an employer, uop.com is not. One called
        "careers" says nothing, so that goes for the sites known here."""
        host = (urlsplit(url).hostname or "").lower()
        own = accounts._registrable(host)
        named = own if self.tenant and self.portal in urlsplit(url).path.lower().split("/")[1:-1] and (host in self.HOSTS or not re.fullmatch(r"(careers?|jobs?)", self.portal)) and own in (f"{self.tenant}.com", f"{self.tenant}.org", f"{self.tenant}.edu") else ""
        return accounts._own_host(url, tuple(d for d in (self.home, "avature.net", named) if d))

    def _in_application(self, page: Page) -> bool:
        """/Register after the resume was given is a step of the application, not a page of its own."""
        return page.locator('input[name="uploadedResumeId"]').count() > 0

    def _sign_in_first(self, page: Page, ctx, here: accounts.Site) -> bool:
        """The ways to apply are shown to anyone. With an account from an earlier application, its address is refused further on."""
        self._know_home(ctx)
        link = page.locator('a[href*="/Login?"][href*="obId="]:visible').first
        if not link.count():  # An employer has only the one at the top of every page: _back_to_the_job comes back here
            link = page.locator('a[href$="/Login"]:visible').first
        if not link.count() or not self._ours(link.evaluate("e => e.href")) or not ctx.credentials or not accounts.known(here, ctx.credentials[0]) or accounts.signin_failed(ctx, here):
            return False
        page.goto(link.evaluate("e => e.href"), wait_until="domcontentloaded", timeout=45000)
        settle(page, 1500)
        return accounts.on_auth_page(page)

    def _account_made(self, page: Page, ctx, here: accounts.Site) -> bool | None:
        """After the page with the new password was sent. None: nothing to do here, go on as usual."""
        if not accounts.on_auth_page(page) and _VERIFY_FIRST.search(snapshot(page, None).text):
            # The account is made, but the form goes on only after the link in its email
            accounts.remember(*self.new_account, "程序注册")
            self.new_account = None
            st = accounts._state(ctx, here)
            st.created, st.since = True, datetime.now(timezone.utc) - timedelta(minutes=3)
            accounts._verify(page, ctx, here, st)
            Adapter.open(self, page, ctx.row, ctx, snapshot)
            return True
        if accounts.on_auth_page(page) and not accounts._EXISTS.search(accounts._errors(page, here)) and \
                accounts._BAD_PASSWORD_RULE.search(said := _password_errors(page) or accounts._errors(page, here)):
            password = accounts.login(ctx, here)[1]
            if not accounts.switch_password(here, password):
                raise Blocked(accounts.bad_password(here, said, password))
            page.locator('input[type="password"]:visible').evaluate_all("es => es.forEach(e => { e.value = ''; })")  # prepare() enters the other one
            return False
        if re.search(r"/Error$", urlsplit(page.url).path) and accounts._EXISTS.search(page.evaluate(_OWN_WORDS_JS)):  # An employer says it on a page of its own
            return self._has_account(page, ctx, here)
        if not (accounts.on_auth_page(page) and self._in_application(page)):
            if not page.locator('a[href*="/Login"]:visible').count():  # An employer makes it only with the whole application
                accounts.remember(*self.new_account, "程序注册")
                log.info("   在 %s 注册了账号", here.name)
                self.new_account = None
            return None
        return self._has_account(page, ctx, here) if accounts._EXISTS.search(accounts._errors(page, here)) else None

    def _has_account(self, page: Page, ctx, here: accounts.Site) -> bool:
        accounts.remember(*self.new_account, "网站说已经注册过")
        self.new_account = None
        if self.begun_again or accounts.signin_failed(ctx, here):  # no way in: else round and round to the last step
            raise Blocked(f"{here.name} 上已经有这个邮箱的账号，但程序登录不进去：请本人在网站上用“忘记密码”改成 credentials.txt 里的密码")
        log.info("   %s 上已经有账号，改为登录", here.name)
        self.begun_again, self.emptied = True, frozenset()  # the site reads the resume anew: "Current Employer" too
        ctx.resume_step = False  # nothing was kept: from the resume on once more
        for kept in (ctx.qa, getattr(ctx, "seen", []), getattr(ctx, "visited", [])):
            kept.clear()
        Adapter.open(self, page, ctx.row, ctx, snapshot)  # its sign-in link names the job; _sign_in_first follows it
        return True

    def _back_to_the_job(self, page: Page, ctx, here: accounts.Site) -> bool:
        """Signed in, but at the applicant's own page instead of the application."""
        if not accounts.signin_failed(ctx, here) or self.returned or self.has_form(snapshot(page, None)):
            return False
        self.returned = True
        Adapter.open(self, page, ctx.row, ctx, snapshot)
        return True
