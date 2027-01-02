"""SAP SuccessFactors: from the employer's posting to the first page of the application form.

The posting is on the employer's own domain (jobs.paccar.com, careers.acuityinc.com); its Apply button leads to the
employer's space on successfactors.com / .eu or sapsf.com, `careers?company=paccarinc`. That address doesn't name the job:
the session does, so it can't be opened again later, and a sign-in there continues to the job that was applied to.
Every employer has its own accounts. Two ways to get one: a "Create an Account" page before the form, or the account boxes at the top of the form itself.
This file ends where the form begins; the form itself is in ats_successfactors_form.py.
"""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from . import accounts, forms
from .adapters import ADAPTERS, Blocked, Failed, settle
from .ats_successfactors_form import SuccessFactorsForm
from .forms import Snapshot

log = logging.getLogger("jobagent")

DOMAINS = ("successfactors.com", "successfactors.eu", "sapsf.com", "sapsf.eu", "sapsf.cn", "ns2cloud.com")  # the last: an employer

# the newer sign-in page asks "Don't have an account yet?" instead of offering "Create an account"; CalPortland's
# says "New Applicant? Apply here", and "Current Employees Apply Here" in its menu, which isn't this
_CREATE = re.compile(accounts.Site.create_link.pattern + r"|(?i:^\W*(don.t have an account( yet)?|apply here)\W*$)")

# error lines of the account page; its help text about passwords is not one of them
_ERRORS_JS = """() => [...document.querySelectorAll('[id^="fbclc_"][id$="_error"], [id*="visibility_options_error"], .rcmErrorMessage, .globalMessageError, .gigya-error-msg-active, [id*="errorMsg" i]')]
  .filter((e) => { const r = e.getBoundingClientRect(); return r.height > 1 && !e.classList.contains('hide'); })
  .map((e) => (e.innerText || '').replace(/\\s+/g, ' ').trim()).filter(Boolean)"""

# The page after Apply was only this. The next visit was fine
_BROKEN = re.compile(r"(?i)an error occurred while processing your request")

FORM_WAIT = 90  # seconds the form gets to appear after signing in

# "loading": the grey cover over the whole page. "form": the form's own button, or the older portal's profile before it, with the cover gone
_STAGE_JS = """() => { const seen = (q) => [...document.querySelectorAll(q)].some((e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; });
  return seen('.sfloadingIcon') ? 'loading' : seen('[id$="_submitBtn"], #fbqa_apply, #fbja_apply, input[type="password"], [ui5-wizard-step], .candProfileUpperRight') ? 'form' : ''; }"""


def _stage(page: Page) -> str:
    try:
        return page.evaluate(_STAGE_JS)
    except PlaywrightError:
        return "loading"  # on its way to another page


def wait_for_form(page: Page) -> None:
    """An employer shows an empty page with "Loading..." for a long time after signing in: that isn't the form yet."""
    began = time.monotonic()
    while (stage := _stage(page)) != "form":
        waited = time.monotonic() - began
        if stage == "loading" and waited > FORM_WAIT:
            raise Failed(f"SuccessFactors 的申请表 {FORM_WAIT} 秒还停在 Loading，没有打开，请稍后再试")
        if not stage and waited > min(15 if at_successfactors(page.url) else 5, FORM_WAIT):
            return  # another kind of page (closed, already applied): the runner reads what it says
        page.wait_for_timeout(500)


def at_successfactors(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in DOMAINS)


def _broken(page: Page) -> bool:
    try:
        return at_successfactors(page.url) and not accounts.on_auth_page(page) and bool(_BROKEN.search(page.locator("body").inner_text(timeout=5000)))
    except PlaywrightError:
        return False


def company_id(page: Page) -> str:
    """The employer's own space: "paccarinc". Later pages leave it out of the address but keep it in the form."""
    got = parse_qs(urlsplit(page.url).query).get("company")
    if got:
        return got[0].lower()
    try:
        box = page.locator('input[name="company"], input[name="career_company"]').first
        return (box.get_attribute("value", timeout=2000) or "").lower() if box.count() else ""
    except PlaywrightError:
        return ""


# An employer: "Data Privacy Acknowledgement (required)", Acknowledge / Decline. An employer: "Data protection information", Take note of / Discard
_ACCEPT = re.compile(r"^\s*(Accept|Acknowledge|Take note of)\s*$")


def _terms_taken(page: Page) -> bool:
    """The page says so itself, under the link: "Data privacy statement has been accepted"."""
    try:
        return bool(page.evaluate("() => /^\\s*(the )?data (privacy|protection) statement has been accepted\\.?\\s*$/im.test(document.body.innerText)"))
    except PlaywrightError:
        return False


def _accept_terms(page: Page) -> list[str]:
    """"Read and accept the data privacy statement": without it there is no account. Its dialog has Accept / Decline."""
    _narrowest_audience(page)
    link = page.locator('#dataPrivacyId:visible, [name="dpcs-link"]:visible').first
    if not link.count():
        return []
    page.evaluate("""() => { for (const e of document.querySelectorAll('[role="dialog"], [class*="sfoverlaycontainer"]'))
        if (e.getBoundingClientRect().width > 0 && getComputedStyle(e).visibility !== 'hidden') e.setAttribute('data-ja-before', ''); }""")  # a cookie window has an Accept too
    dialog = page.locator('[role="dialog"]:not([data-ja-before]):visible, [class*="sfoverlaycontainer"]:not([data-ja-before]):visible').filter(has=page.get_by_role("button", name=_ACCEPT)).first
    text = " ".join(link.inner_text().split())
    for last in (False, True):  # the applicant may be busy in the same window
        try:
            if not dialog.is_visible():
                for wait in (5000, 10000):  # An employer: the first click only moved the page, its complaint about another box went away
                    link.click(timeout=8000)
                    try:
                        dialog.wait_for(timeout=wait)
                        break
                    except PlaywrightError:
                        if wait == 10000:
                            raise
            text = " ".join(dialog.inner_text().split())
            dialog.get_by_role("button", name=_ACCEPT).first.click(timeout=5000)
            dialog.wait_for(state="hidden", timeout=10000)
            page.wait_for_timeout(500)
            break
        except PlaywrightError as e:
            if _terms_taken(page) and not dialog.is_visible():
                break  # accepted all the same: the page says so and nothing is open any more
            log.info("   隐私声明的弹窗没有点成：%s", " ".join(str(e).split())[:200])
            if last:
                raise Blocked("SuccessFactors 注册要先同意隐私声明，但声明的弹窗没有打开或关不掉，没有注册") from None
    try:
        box = page.locator("#gigya-checkbox-terms:visible").first
        if box.count() and not box.is_checked():
            box.check(timeout=5000)
    except PlaywrightError:
        raise Blocked("SuccessFactors 注册要先同意隐私声明，但声明的弹窗没有打开或关不掉，没有注册") from None
    return [text.removeprefix("Press the ESC key to close the dialog. ")[:160]]


def _too_short_or_long(page: Page, password: str) -> bool:
    """The page says so beside the box: "Password must be at least 12 characters long." B. Braun refused six applications for a
    password of ten, one after the other, while the second one would have done."""
    text = " ".join(page.locator("body").inner_text(timeout=5000).split())
    least = re.search(r"(?i)password must (?:be|have|contain) at least (\d+) characters", text)
    most = re.search(r"(?i)password must not be longer than (\d+)", text)
    return bool(least and len(password) < int(least[1]) or most and len(password) > int(most[1]))


def _narrowest_audience(page: Page) -> None:
    """An employer's newer page asks "Make my profile visible to:" with radio buttons that forms.snapshot doesn't see."""
    for radio in page.locator('input[type="radio"][name="data.visibility"]').locator("visible=true").all():
        name = radio.evaluate("e => (e.labels && e.labels[0] ? e.labels[0].innerText : '').trim()")
        if accounts.narrowest(name):
            radio.check(timeout=5000)
            return


_POSTING = re.compile(r"/jobreqcareer(?:[?#]|$)|[?&]career_ns=job_listing(?:&|$)")  # job_listing_summary is the search


def _job_forgotten(page: Page) -> bool:
    """Signed in, on the search for jobs: Freeman's site went there once the account was made."""
    return at_successfactors(page.url) and not page.locator('[id$="_submitBtn"], #fbqa_apply, #fbja_apply, input[type="password"], [ui5-wizard-step]').locator("visible=true").count() \
        and page.get_by_text(re.compile(r"^\W*Search for Openings\W*$", re.I)).locator("visible=true").count() > 0


class SuccessFactors(SuccessFactorsForm):
    name = "successfactors"

    def open(self, page: Page, row, ctx, snapshot) -> None:
        self._released(page, row, ctx)
        if not at_successfactors(page.url):  # arrived from the employer's page: opening the address again loses the job
            super().open(page, row, ctx, snapshot)
        if _broken(page):  # nothing has been filled yet: start over from the posting, once
            log.info("   SuccessFactors 自己报错，重新打开岗位再试一次")
            page.wait_for_timeout(5000)
            super().open(page, row, ctx, snapshot)
            if _broken(page):
                raise Failed("SuccessFactors 连着两次报错（An error occurred while processing your request），没有打开申请表，请稍后再试")

    def _released(self, page: Page, row, ctx) -> None:
        """Every employer builds its own form here. Trial fills may go anywhere; a real application only goes to employers whose
        form was checked: the posting's host, or `successfactors:<employer>`, in settings.yaml's allowed_sites. A company's
        own page that leads here is listed as "other", so the queue's look at `unsupported` misses it."""
        cfg = config.settings()["applying"]
        if ctx.mode != "submit" or self.name not in (cfg.get("unsupported") or []):
            return
        here = {urlsplit(row["url"]).hostname or ""} | ({f"{self.name}:{company_id(page)}"} if at_successfactors(page.url) else set())
        if not here & set(cfg.get("allowed_sites") or []):
            raise Blocked("这家公司的 SuccessFactors 申请表质检还没放行，没有填，也没有提交")

    def has_form(self, snap: Snapshot) -> bool:
        """`enter()` presses Apply until this is true. On the employer's posting, never yet: its boxes are search and job
        alerts. On SuccessFactors, always: a signed-in applicant lands straight on the form, all sections folded, where the
        button called "Apply" sends the application. But /sfcareer/jobreqcareer?jobId=… there is the posting itself, and so is /career?career_ns=job_listing&…."""
        return at_successfactors(snap.url) and (not _POSTING.search(snap.url) or self.submit_button(snap) is not None)

    def relevant(self, f: dict) -> bool:
        return not f.get("chrome") and not f.get("secret")  # the new account's password: _account_boxes

    def site(self, page: Page, ctx) -> accounts.Site:
        # some pages of the same visit don't name the employer: keep the name seen first for this job
        job, tenant = getattr(ctx, "_sf_company", ("", ""))
        if job != ctx.row["id"] or not tenant:
            tenant = company_id(page)
            ctx._sf_company = (ctx.row["id"], tenant)
        if not tenant:
            raise Blocked("认不出这是哪家公司的 SuccessFactors，没有登录或注册，请手动投")
        return accounts.Site(name=f"SuccessFactors（{tenant}）", key=f"successfactors:{tenant}", domains=DOMAINS,
                             create_link=_CREATE, errors=lambda p: p.evaluate(_ERRORS_JS), accept_terms=_accept_terms)

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        """The form of a visitor who isn't signed in starts with the boxes of a new account and a "Please sign in" link. Always go through that link: with an account the rest of the
        form is the same everywhere, and no second account is made."""
        if not at_successfactors(page.url):
            return False
        if _stage(page) == "loading":
            wait_for_form(page)
            return True  # `snap` was taken while the page was empty: read it again
        if snap.wizard:  # a step for jobs that lists none yet has no question to be seen either
            return not snap.fields and self.prepare(page, ctx)
        if not accounts.on_auth_page(page):
            return self.unfold(page)  # a form with all its sections folded has no question to be seen
        site = self.site(page, ctx)
        if accounts.signin_failed(ctx, site) and self.account_in_form(page):
            return False  # the sign-in page sent us back here to register: the form fills these boxes (accounts.fill_new_account)
        if not accounts.handle(page, ctx, site):
            return False
        settle(page, 1500)
        wait_for_form(page)
        if _job_forgotten(page):
            log.info("   登录后网站停在找岗位的页面，重新打开这个岗位")
            super().open(page, ctx.row, ctx, forms.snapshot)
        elif not at_successfactors(page.url):  # The account was made, and its own site showed the list of all its jobs
            if getattr(ctx, "_sf_reopened", None) == ctx.row["id"]:
                raise Failed("登录以后，网站两次把人带回公司自己的岗位列表，没有进到申请表，什么都没填")
            ctx._sf_reopened = ctx.row["id"]
            log.info("   登录后网站把人带回了公司自己的岗位列表，重新打开这个岗位")
            super().open(page, ctx.row, ctx, forms.snapshot)
        return True

    def prepare(self, page: Page, ctx) -> bool:
        changed = super().prepare(page, ctx)
        return self._account_boxes(page, ctx) or changed

    def _account_boxes(self, page: Page, ctx) -> bool:
        """An employer: applying also makes the account. Address and password, the privacy statement it can't do without, no job alerts."""
        if not self.account_in_form(page):
            return False
        site, changed = self.site(page, ctx), False
        address, password = accounts.login(ctx, site)
        if page.locator('input[type="password"]:visible').evaluate_all("es => es.some(e => !e.value)"):
            while _too_short_or_long(page, password) and accounts.another_password(password) and accounts.switch_password(site, password, for_good=True):
                address, password = accounts.login(ctx, site)
            accounts.fill_new_account(page, ctx, site, address, password, every=False)
            log.info("   %s 上还没有账号：投递时会顺带注册", site.name)
            changed = True
        for box in ("#fbclc_emailEnabled", "#fbclc_campaignEmailEnabled"):
            tick = page.locator(box)
            if tick.count() and tick.first.is_checked():
                tick.first.uncheck(timeout=5000, force=True)
                changed = True
        country = page.locator("#fbclc_country:visible")  # TÜV SÜD keeps one out of sight, and its own "Country/Region" beside it
        if country.count() and not country.first.input_value():  # the statement depends on it, and doesn't open without
            country.first.select_option(label=ctx.profile["contact"]["address"]["country"], timeout=5000)
            country.first.press("Tab")
            page.wait_for_timeout(500)
            changed = True
        elif not country.count() and page.locator("#fbclc_country").evaluate_all("es => es.some(e => !e.value)") and (
                own := next((f for f in forms.snapshot(page, self.root).fields if f["kind"] == "combobox" and not f.get("value")
                             and forms.norm(f.get("label") or "") in ("country region", "country")), None)):
            if err := forms.fill_field(page, own, ctx.profile["contact"]["address"]["country"], lambda v: None):
                log.info("   隐私声明要先选国家，没选上：%s", err)
            changed = True
        if getattr(ctx, "_sf_terms", None) != ctx.row["id"]:
            for terms in _accept_terms(page):
                accounts.note_terms(ctx, terms)
                changed = True
            ctx._sf_terms = ctx.row["id"]
        return changed

    def account_in_form(self, page: Page) -> bool:
        return page.locator('input[type="password"]:visible').count() > 1 and page.locator("#fbqa_apply:visible").count() > 0


ADAPTERS[SuccessFactors.name] = SuccessFactors()
