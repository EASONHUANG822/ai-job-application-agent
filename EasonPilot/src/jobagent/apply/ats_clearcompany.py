"""ClearCompany, once HRMDirect. Every employer keeps its own accounts, and none has a password: the first step of the form (name,
e-mail) makes one and goes on signed in; an address that is known already gets a sign-in link by e-mail. Then a wizard whose
pages are saved as Continue leaves them.

The pages were first described in atsfill's docs/adapters/hrmdirect.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import imaplib
import logging
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import accounts
from .adapters import Blocked, Failed, settle
from .ats_tidy import TidyAdapter
from .forms import Snapshot
from .mail import _peek

log = logging.getLogger("jobagent")

_ID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
NEW = "#personal-info-form"                 # the first step: who are you
PAGE = ".form-page-holder form.section-form"  # a page of the application itself
LOADING = "Loading..."
GONE = "having trouble loading the job description"
STILL_GONE = 8000  # ms
TURNS_IN = 20000  # ms from one page of the application to another
REFUSED = re.compile(r"(?i)unfortunately[^.]{0,80}\b(unable|not able|cannot|do(es)? not (meet|qualify))\b[^.]*\.")  # Farm Bureau: "… unable to provide employment sponsorship"
_ANSWERING = re.compile(r"(?i)\b(contact|respond|repl(y|ies)|answer|reach|notify|calls?|speak|follow[- ]?up|get back|status|updates?|feedback|phone|e-?mails?|each|every\w*|all (applicants|candidates)|individual(ly)?)\b")
_TAKEN = re.compile(r"(?i)\bthank(s| you) for (applying|submitting|completing|your (application|submission))|\b(application|submission) (has been |was |is )?(successfully )?(submitted|received|complete)|"
                    r"\b(received|submitted) your application|\bsuccessfully submitted")


def turned_down(text: str) -> str:
    """The sentence in which the site refuses the applicant. "" when it says that the application is in, or only speaks of answering people."""
    return "" if _TAKEN.search(text) else next((m[0] for m in REFUSED.finditer(text) if not _ANSWERING.search(m[0])), "")


SIGNED_FORM = "iframe.third-party-iframe[src*=formsengine]"  # MWH Constructors: the last page is signed and sent inside a frame
REFERENCE = re.compile(r"(?i)^((first|second|third|fourth|professional|personal) )*reference( #?\d)?(:|('s)?( full)? name\b)")
KNOWN = "text=Sign in with username and password instead"  # shown instead of the first step: there is an account already


def site(url: str) -> accounts.Site:
    org = (urlsplit(url).hostname or "").split(".")[0].lower()
    return accounts.Site(f"ClearCompany（{org}）", f"clearcompany:{org}", ClearCompany.HOSTS)


class ClearCompany(TidyAdapter):
    name = "clearcompany"
    HOSTS = ("clearcompany.com", "hrmdirect.com")
    root = PAGE
    _began = False  # this run has been on the first page
    TIDY = r"""
      let did = false;
      const form = root.querySelector('.form-page-holder form.section-form');
      if (!form) return false;
      // rows of schools and jobs: "Education 1", "Work Experience 2", as everywhere else
      const n = {};
      for (const row of form.querySelectorAll('.section-repeatable')) {
        const asks = [...row.querySelectorAll('.field-title')].map(words).join(' | ');
        const kind = /\b(school|institution|college|university)\b/i.test(asks) ? 'Education' : /\b(employer|company|position title|job title)\b/i.test(asks) ? 'Work Experience' : '';
        if (!kind) continue;
        const name = `${kind} ${n[kind] = (n[kind] || 0) + 1}`;
        let l = row.querySelector(':scope > .ja-row');
        if (!l) { l = document.createElement('span'); l.className = 'ja-row'; l.hidden = true; l.id = 'ja-row-' + Math.random().toString(36).slice(2); row.prepend(l); }
        if (l.textContent !== name) { l.textContent = name; did = true; }
        did = set(row, 'aria-labelledby', l.id) || did;
      }
      // "First Reference Name", then a bare "Phone Number" and "Email Address": hers, not the applicant's
      let whose = '';
      for (const t of form.querySelectorAll('h3, .field-title')) {
        if (t.tagName === 'H3') { whose = ''; continue; }
        const m = words(t).match(/^((?:(?:first|second|third|fourth|professional|personal) )*reference)(?: #?(\d))?(?:'s)?(?: full)? name\b/i);
        if (m) whose = m[1] + (m[2] ? ' ' + m[2] : '');
        const box = whose && t.htmlFor && document.getElementById(t.htmlFor);
        if (!box || words(t).startsWith(whose)) continue;
        t.id = t.id || 'ja-t-' + t.htmlFor;
        let l = t.parentElement.querySelector(':scope > .ja-whose');
        if (!l) { l = document.createElement('span'); l.className = 'ja-whose'; l.hidden = true; l.id = 'ja-w-' + t.htmlFor; t.before(l); }
        if (l.textContent !== whose + ':') { l.textContent = whose + ':'; did = true; }
        did = set(box, 'aria-labelledby', l.id + ' ' + t.id) || did;
      }
      // "Initial: *" under each statement of the employer's (Highline Warren): the statement is the question
      let stated = null;
      for (const t of form.querySelectorAll('div.control-label, .field-title')) {
        if (!t.matches('.field-title')) { stated = t; continue; }
        const box = t.htmlFor && document.getElementById(t.htmlFor);
        if (!stated || !box || !/^initials?\s*:?\s*\*?$/i.test(words(t))) continue;
        t.id = t.id || 'ja-t-' + t.htmlFor;
        stated.id = stated.id || 'ja-s-' + t.htmlFor;
        did = set(box, 'aria-labelledby', t.id + ' ' + stated.id) || did;
      }
      return did;"""

    def is_success(self, snap: Snapshot) -> bool:
        """Farm Bureau turns people down after the first page with "Thank you for your interest": it passed for an application."""
        return not turned_down(snap.text) and super().is_success(snap)

    def relevant(self, f: dict) -> bool:
        """Nobody is made up as a reference; the boxes about one stay empty (asked for: the runner says it isn't filled).
        The "Present" boxes of all jobs read as one question of their own: `_rows` sees to them."""
        if set(f.get("options") or []) == {"Present"} or f.get("label") == "Present":
            return False
        return not (REFERENCE.match(f.get("label") or "") and not f.get("required")) and super().relevant(f)

    def clear_way(self, page: Page, ctx) -> None:
        """A date's calendar stays open over the boxes below it."""
        page.evaluate("() => document.querySelectorAll('.datepicker.dropdown-menu').forEach((d) => { d.style.display = 'none'; })")

    def prepare(self, page: Page, ctx) -> bool:
        return self._rows(page, ctx) or super().prepare(page, ctx)

    def _rows(self, page: Page, ctx) -> bool:
        """The site makes a row per school and job it found in the resume; as many as the resume has, no fewer, no more."""
        from ..resume import structured
        self.tidy(page)
        data, changed = structured(dict(ctx.row).get("resume")) or {}, False
        for kind, own in (("Education", [e.get("school") for e in data.get("education") or []]), ("Work Experience", [e.get("company") for e in data.get("experience") or []])):
            want = len(own)
            for _ in range(8):
                rows = page.locator(f'{PAGE} .section-repeatable:has(> .ja-row:text-matches("^{kind} [0-9]+$"))')
                have = rows.count()
                if not want or not have or have == want:
                    break
                if have > want:
                    self._remove(page, next((r for r in rows.all() if not _names(r.locator("input[type=text]").first.input_value(), own)), rows.last))
                else:
                    rows.last.locator("xpath=following::a[contains(@class, 'add-row-button')][1]").click(timeout=5000)
                page.wait_for_timeout(700)
                self.tidy(page)
                changed = True
                if rows.count() == have:
                    break  # the site doesn't let us
        for n, job in enumerate(data.get("experience") or [], 1):
            now = page.locator(f'{PAGE} .section-repeatable:has(> .ja-row:text-is("Work Experience {n}")) input.present-date-option')
            if now.count() and now.first.is_checked() != (still := str(job.get("end") or "").strip().lower() in ("", "present", "current")):
                now.first.set_checked(still, timeout=5000)
                changed = True
        return changed

    def _remove(self, page: Page, row) -> None:
        """The site takes a course project for a job (Ripken Baseball). A row with something in it is asked about first."""
        row.locator(".remove-row-button").click(timeout=5000)
        page.wait_for_timeout(500)
        if (sure := page.locator(".modal, [role=dialog]").filter(has_text=re.compile("remove this row", re.I)).locator("button, a.btn").filter(
                has_text=re.compile(r"^\s*remove\s*$", re.I)).locator("visible=true")).count():
            sure.first.click(timeout=5000)
            page.wait_for_timeout(500)

    def submit_button(self, snap: Snapshot) -> dict | None:
        return None if LOADING in snap.text else super().submit_button(snap)

    def next_button(self, snap: Snapshot) -> dict | None:
        return None if LOADING in snap.text else super().next_button(snap)

    def start_url(self, row) -> str:
        """The posting. Many links lead straight to the form, which stays open after the posting is gone."""
        return re.sub(rf"(?i)(clearcompany\.com/careers/jobs/{_ID})/apply\b.*$", r"\1", row["url"])

    def drawn(self, page: Page) -> None:
        try:
            page.locator(f'a[href*=".clearcompany.com/careers/jobs/"][href*="/apply"], :text("{GONE}")').first.wait_for(state="attached", timeout=15000)
        except PlaywrightError:
            pass
        super().drawn(page)
        try:
            page.locator(f':text("{GONE}")').first.wait_for(state="hidden", timeout=STILL_GONE)  # it can say so for a moment while it loads
        except PlaywrightError:
            raise Blocked("ClearCompany 打不开这个岗位的说明（trouble loading the job description），多半已经关了") from None

    def form_url(self, page: Page, row) -> str:
        """Its Apply link: the application can be at another employer's address (a parent company's)."""
        link = page.locator('a[href*=".clearcompany.com/careers/jobs/"][href*="/apply"]').first
        try:
            link.wait_for(state="attached", timeout=15000)
            return link.get_attribute("href") or page.url
        except PlaywrightError:
            raise Failed("ClearCompany 的岗位页上没有找到 Apply 链接") from None

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if page.locator(NEW).locator("visible=true").count():
            self._go_in(page, ctx, site(page.url))
            return True
        if LOADING in snap.text:  # the frame of the form and its Submit button are there before the questions
            try:
                page.locator(f"text={LOADING}").locator("visible=true").first.wait_for(state="hidden", timeout=20000)
            except PlaywrightError:
                raise Failed("ClearCompany 的申请表一直在加载") from None
            settle(page, 500)
            return True
        if not snap.fields and (no := turned_down(snap.text)):
            raise Blocked("答完第一页，网站说不收：" + no[:200])
        if page.locator(SIGNED_FORM).locator("visible=true").count():
            raise Blocked("最后一页是内嵌的签名表（联邦承包商的退伍军人自愿声明，按 Sign and Submit 就交出），程序还不会填，请手动投")
        return super().handle_auth(page, snap, ctx) or self._from_the_first_page(page)

    def _from_the_first_page(self, page: Page) -> bool:
        """Signed in again, the site opens the application where it was left, on its last page: the resume and everything before it
        would go out without anybody having looked. The page of questions
        that comes before the account can't be gone back to, and is answered in every run."""
        if self._began or not page.locator(PAGE).count() or page.locator("li.active.breadcrumbs-prescreen").count():
            return False
        self._began = True
        if not (earlier := page.locator("li.breadcrumbs-page-link").locator("visible=true")).count():
            return False
        name = earlier.first.inner_text().strip()
        earlier.first.click(timeout=10000)
        try:
            page.locator("li.active").filter(has_text=re.compile(rf"^\s*{re.escape(name)}\s*$")).first.wait_for(timeout=TURNS_IN)
        except PlaywrightError:
            raise Failed(f"ClearCompany 回不到申请的“{name}”，前面几页没法核对") from None
        settle(page, 1500)
        return True

    def _go_in(self, page: Page, ctx, here: accounts.Site) -> None:
        address, _ = accounts.login(ctx, here)
        st = accounts._state(ctx, here)
        st.passes += 1
        if st.passes > 3:
            raise Blocked(f"{here.name} 登录/注册多次没有成功，请手动投")
        if page.locator(f"{NEW} iframe[title=reCAPTCHA], {NEW} .g-recaptcha").count():
            raise Blocked(f"{here.name} 建账号要点“我不是机器人”，只能你本人点，请手动投")
        with accounts._turn(page, here, st):  # their mails all come from one address: one employer at a time
            if accounts.known(here, address) or not self._create(page, ctx, here, address, st):
                self._by_mail(page, ctx, here, address)
            accounts.remember(here, address, "程序注册（没有密码，网站发登录链接）")
        settle(page, 1500)

    def _create(self, page: Page, ctx, here: accounts.Site, address: str, st) -> bool:
        """The first step. False: this address has an account at this employer already."""
        form, name = page.locator(NEW), ctx.profile["name"]
        for box, value in (("first-name", name["first"]), ("last-name", name["last"]), ("email", address), ("email-confirm", address)):
            form.locator(f"input.{box}").first.fill(value)
        phone = form.locator("input.mobile-number")
        if phone.count() and not form.locator(".form-group:has(input.mobile-number) .common-option-label").count():
            phone.first.fill(str(ctx.profile["contact"]["phone"]))
        for group in form.locator(".radio-group:has(input[required])").all():  # "considered for other positions?": also e-mails; No
            group.locator("label:has(input[value=false])").first.click()
        form.locator("button.submit-button").first.click()
        try:
            page.locator(f"{PAGE}, {NEW} .has-error, .alert-danger:visible").or_(page.locator(KNOWN)).first.wait_for(timeout=40000)
        except PlaywrightError:
            raise Failed(f"{here.name} 填了姓名和邮箱后没有动静") from None
        if page.locator(KNOWN).locator("visible=true").count():
            return False
        if not page.locator(PAGE).count():
            raise Blocked(f"{here.name} 没有收下姓名和邮箱：" + " ".join(page.locator(".alert-danger:visible, .has-error").all_inner_texts())[:160])
        log.info("   %s 建好了账号", here.name)
        return True

    def _by_mail(self, page: Page, ctx, here: accounts.Site, address: str) -> None:
        """Have a sign-in link sent, open it, and go back to this job's form."""
        back, since = page.url, datetime.now(timezone.utc)
        if (have := page.locator("button.have-account-button").locator("visible=true")).count():
            have.first.click()
            page.locator(KNOWN).first.wait_for(timeout=15000)
        ask = page.get_by_role("button", name=re.compile(r"^(next|resend email)$", re.I)).locator("visible=true")
        box = page.locator('input[type="text"]:visible, input[type="email"]:visible')
        if box.count():
            box.first.fill(address)
        ask.first.click(timeout=10000)
        log.info("   %s 没有密码，等它发到邮箱的登录链接……", here.name)
        page.goto(self._mailed_link(page, ctx, here, since), wait_until="domcontentloaded", timeout=45000)
        settle(page, 3000)
        if (urlsplit(page.url).hostname or "").lower() != (urlsplit(back).hostname or "").lower():
            raise Blocked(f"{here.name} 的登录链接打开后不在这家公司的网站上，已停下，请手动投")
        page.goto(back, wait_until="domcontentloaded", timeout=45000)
        settle(page, 2500)

    def _mailed_link(self, page: Page, ctx, here: accounts.Site, since: datetime) -> str:
        box = accounts._mailbox(ctx)
        if box is None:
            raise Blocked(f"{here.name} 只能用发到邮箱的链接登录，程序读不到邮箱，请手动投")
        end = time.monotonic() + accounts.MAIL_WAIT
        while time.monotonic() < end:
            page.wait_for_timeout(6000)
            try:
                if link := next(filter(None, map(sign_in_link, newest_mail(box, since))), None):
                    return link
            except (OSError, imaplib.IMAP4.error):
                pass
        raise Blocked(f"{here.name} 的登录链接 {accounts.MAIL_WAIT} 秒内没有收到，请稍后再投")


def _names(shown: str, own: list) -> bool:
    """An empty row, or one about a school or employer of the resume."""
    from .answers import norm
    a = norm(shown)
    return not a or any(b and (a in b or b in a) for b in (norm(str(x or "")) for x in own))


def sign_in_link(html: str) -> str | None:
    """The one button of the mail. clrco.com is ClearCompany's own short address (same servers as clearcompany.com)."""
    for a in BeautifulSoup(html, "html.parser").find_all("a"):
        if re.search(r"(?i)view/edit application", a.get_text(" ")) and accounts._own_host(a.get("href") or "", ("clearcompany.com", "clrco.com")):
            return a["href"]
    return None


def newest_mail(box, since: datetime) -> list[str]:
    """ClearCompany's mails with a sign-in link, sent to the applicant after `since`, newest first."""
    out = []
    with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30) as m:
        m.login(box.address, box.app_password)
        if m.select("INBOX", readonly=True)[0] != "OK":
            return []
        _, data = m.uid("search", None, f'(SINCE "{(since - timedelta(days=1)).strftime("%d-%b-%Y")}" FROM "clearcompany.com")')
        for uid in (data[0] or b"").split()[::-1][:5]:
            h = _peek(m, uid, "HEADER.FIELDS (FROM TO SUBJECT DATE)")
            try:
                sent, sender, to = h["Date"].datetime, h["From"].addresses[0], [a.addr_spec.casefold() for a in h["To"].addresses]
            except (AttributeError, IndexError, TypeError):
                continue
            if sent is None or sent.tzinfo is None or sent < since - timedelta(seconds=accounts.MAIL_SLACK) or box.address.casefold() not in to \
                    or sender.domain.casefold() != "clearcompany.com" or "sign-in link" not in str(h["Subject"] or "").lower():
                continue
            part = _peek(m, uid, "").get_body(("html",))
            out.append(part.get_content() if part else "")
    return out
