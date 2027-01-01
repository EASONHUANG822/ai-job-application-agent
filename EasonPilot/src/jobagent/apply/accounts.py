"""Sign in or register with the applicant's job email and password, on hiring sites other than Workday.
 An adapter describes
its system in a `Site` and calls `handle()` from `handle_auth()`; it returns True after doing something (read the page
again) and False when there is no sign-in here. A form that asks for a new password in the middle of the application
itself uses `fill_new_account()` instead.

What it will not do: use an address other than contact.email, make up another password, register twice on one site,
answer a security question, ask for a text message, touch a human check, or open a link that isn't this site's own.
The password is never logged, never put in an error message and never kept in data/accounts.json.
"""
from __future__ import annotations

import html as htmllib
import imaplib
import json
import logging
import re
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config, shared
from . import forms, person

log = logging.getLogger("jobagent")

MAIL_WAIT = 150  # seconds to wait for a site's verification email
ANSWER_WAIT = 60  # seconds a site gets to answer a click on sign in / create account
TURN_WAIT = 300  # seconds to wait while another employer on the same system is being registered at
MAIL_SLACK = 10  # an email dated this many seconds before the click still counts (two clocks)
MAX_PASSES = 6   # sign-in / registration pages handled for one job before giving up


@dataclass
class Site:
    """One employer's hiring site, as the adapter knows it."""
    name: str                       # for messages: "SuccessFactors（paccarinc）"
    key: str                        # one account per key: "successfactors:paccarinc"
    domains: tuple[str, ...] = ()   # the hiring system's own domains; a verification link may lead there or to the page's own domain
    kept_later: bool = False        # the account only exists once a later page is saved (UKG, HireTrue): the adapter calls remember() then
    create_link: re.Pattern = re.compile(r"(?i)^\W*((create|register|sign up|open)( (for|with))?( an?| my| your| new)*( (account|profile|user))?|new user\W*|not a (registered )?user( yet)?\W*)\W*$")
    signin_link: re.Pattern = re.compile(r"(?i)^\W*((already (registered|have an account)|existing user)\W*)?(please )?(sign|log) ?(in|on)( (here|now))?\W*$|^\W*already (registered|have an account)\W*$")
    answer: Callable[[dict], object] | None = None          # value for a further field of the registration form, None = don't know
    errors: Callable[[Page], list[str]] | None = None      # error lines this system draws where forms.snapshot doesn't look
    accept_terms: Callable[[Page], list[str]] | None = None  # accept the terms the account itself needs (a dialog); returns their names
    puzzle: str = ""  # selector of the site's own human check, shown after the click


@dataclass
class _State:
    passes: int = 0
    signin_tried: bool = False
    created: bool = False
    verified: bool = False
    since: datetime | None = None


_locks: dict[str, threading.Lock] = {}
_file_lock = threading.Lock()


# ------------------------------------------------------------------ which sites already have an account

def _path():
    return config.DATA_DIR / "accounts.json"


def accounts() -> dict[str, dict]:
    """site key → {email, since, how}. No passwords."""
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def known(site: Site, address: str) -> bool:
    return str(accounts().get(site.key, {}).get("email", "")).lower() == address.lower()


def remember(site: Site, address: str, how: str) -> None:
    if site.key in _second_now:  # which password it was belongs to the account, not to the attempt
        settled(site, got_in=how == "程序注册")
    with _file_lock:
        have = accounts()
        if site.key in have and have[site.key].get("email", "").lower() == address.lower():
            return
        have[site.key] = {"email": address, "since": datetime.now().isoformat(timespec="seconds"), "how": how, "name": site.name}
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")


def backup_password() -> str:
    from .runner import read_backup_password
    return read_backup_password(config.ROOT / "credentials.txt")


def third_password() -> str:
    from .runner import read_backup_password
    return read_backup_password(config.ROOT / "credentials.txt", 3)


def spare_passwords() -> list[str]:
    """The passwords after the first, in the order they are tried."""
    return [p for p in dict.fromkeys((backup_password(), third_password())) if p]


def _second_path():
    return config.DATA_DIR / "second_password.json"


def _third_path():  # a site in here is in second_password.json too: "not the first one"
    return config.DATA_DIR / "third_password.json"


_second_now: set[str] = set()  # sites where the second password is being tried: written down once the account is made
_third_now: set[str] = set()  # those of them where it is the third


def _listed(path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _keep_second(key: str, taken: bool, third: bool = False) -> None:
    with _file_lock:
        for path, on in ((_second_path(), taken), (_third_path(), taken and third)):
            have = _listed(path)
            if on == (key in have):
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(sorted(have | {key} if on else have - {key}), ensure_ascii=False, indent=1), encoding="utf-8")


def takes_second(site: Site) -> bool:
    """Not the first password here, but one of the spare ones: password_at() says which."""
    return site.key in _second_now or site.key in _listed(_second_path())


def password_at(site: Site, first: str) -> str:
    """The one of the applicant's passwords that this site has, or is being tried with."""
    if not takes_second(site):
        return first
    third = site.key in _third_now if site.key in _second_now else site.key in _listed(_third_path())
    return third and third_password() or backup_password() or first


def settled(site: Site, got_in: bool = True) -> None:
    """For a site that isn't in accounts(): the spare password, when one is being tried, got the applicant in and is written down; or it didn't."""
    if site.key in _second_now:
        third = site.key in _third_now
        _second_now.discard(site.key)
        _third_now.discard(site.key)
        if got_in:
            _keep_second(site.key, True, third)


def another_password(refused: str) -> str:
    """The applicant's next password after the one that was refused, or "" when there is none left."""
    spare = spare_passwords()
    return next(iter(spare[spare.index(refused) + 1:] if refused in spare else spare), "")


def switch_password(site: Site, refused: str, for_good: bool = False) -> bool:
    """The site doesn't take `refused` for a new account. True when the applicant wrote down another one that hasn't been tried
    here: login() gives that from now on. The program never makes one up. `for_good`: the page states a rule `refused` can't meet,
    so whatever account there is or will be has the other one."""
    if site.key in accounts():
        return False  # there is an account already, with the password it was made with
    if not (other := another_password(refused)):
        if spare_passwords() and takes_second(site):  # none will do: once the person has written better ones, start with the first again
            _second_now.discard(site.key)
            _third_now.discard(site.key)
            _keep_second(site.key, False)
        return False
    third = other != backup_password()
    if for_good:
        _second_now.discard(site.key)  # left by a sign-up that was given up: password_at() would go on giving that one, and the caller asking, without end
        _third_now.discard(site.key)
        _keep_second(site.key, True, third)
    else:
        _second_now.add(site.key)
        (_third_now.add if third else _third_now.discard)(site.key)
    log.info("   %s 不收第%s个密码，改用 credentials.txt 里的%s", site.name, "二" if refused == backup_password() else "一", "第三个密码" if third else "备用密码")
    return True


def bad_password(site: Site, said: str, password: str) -> str:
    return (f"credentials.txt 的密码不符合 {site.name} 的要求，没有注册，程序不自己换密码"
            f"{'（可以在 credentials.txt 加一行 password2: 备用密码）' if not backup_password() else '' if third_password() else '（可以在 credentials.txt 加一行 password3: 更长、不含单词的密码）'}：{_quiet(said, password)}")


# ------------------------------------------------------------------ reading the page

# Marks (data-ja-acc) the boxes and the button of the sign-in form and of the registration form, and says which are there.
# Never reads what is in a password box.
_FORMS_JS = r"""() => {
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && r.right + scrollX > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const words = (e) => {
    const ids = (e.getAttribute('aria-labelledby') || '').split(/\s+/).map((i) => i && document.getElementById(i)).filter(Boolean);
    const lab = e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`), wrap = e.closest('label');
    return [...ids.map((n) => n.innerText), lab && lab.innerText, wrap && wrap.innerText, e.getAttribute('aria-label'), e.placeholder, e.name, e.id]
      .filter(Boolean).join(' | ').replace(/\s+/g, ' ');
  };
  document.querySelectorAll('[data-ja-acc]').forEach((e) => e.removeAttribute('data-ja-acc'));
  const AGAIN = /\bre-?\s?(type|enter)|confirm|verify|repeat|again/i, MAIL = /e-?mail|user ?-?_?(name|id)|\blogin\b/i;
  // Entergy's box for the emailed "Passcode" is of type password: the account's password must never go in there
  const pw = [...document.querySelectorAll('input[type="password"]')].filter((e) => vis(e) && !e.disabled && !/pass ?code|one[- ]?time/i.test(words(e)));
  if (!pw.length) return {};
  // a registration form with a single password box (UKG's Auth0 page, HireTrue): it is new by what it or its form says
  const box = (e) => {  // the form, or the nearest part of the page that holds this password, a name for it and a button
    if (e.form && [...e.form.querySelectorAll('button, input[type="submit"], input[type="button"], [role="button"], a')].some((b) => vis(b) && /^\W*((sign|log) ?(in|on)|create|register|sign up|submit|continue|next|save)\b/i.test(b.innerText || b.value || b.getAttribute('aria-label') || ''))) return e.form;
    let a = (e.form || e).parentElement;  // TikTok draws its buttons after the form, not in it
    while (a && a !== document.body && !([...a.querySelectorAll('input')].some((i) => i.type !== 'password' && vis(i)) &&
           [...a.querySelectorAll('button, input[type="submit"], [role="button"]')].some(vis))) a = a.parentElement;
    return e.form && (!a || a === document.body) ? e.form : a || document.body;
  };
  const buttons = (e) => [...box(e).querySelectorAll('button, input[type="submit"]')].filter(vis).map((b) => (b.innerText || b.value || '').trim());
  // TikTok's sign-in box says new-password too; its form has a "Sign in" button and no "Create" button
  const signsIn = (e) => { const b = buttons(e); return b.some((t) => /^\W*(sign|log) ?(in|on)\W*$/i.test(t)) && !b.some((t) => /^\W*(create|register|sign up)\b/i.test(t)); };
  const isNew = (e) => (e.autocomplete === 'new-password' && !/current/i.test(words(e)) && !signsIn(e)) || /^\W*(new|choose|create)( an?| your)? password/i.test(words(e)) ||
    (![...(e.form || document).querySelectorAll('button, input[type="submit"]')].some((b) => vis(b) && /^\W*(sign|log) ?(in|on)\W*$/i.test(b.innerText || b.value || '')) &&
     [...((e.form || document).querySelectorAll('h1, h2, h3, legend, [role="heading"]'))].some((h) => vis(h) &&
      /^\W*(create|sign up|register)\b(?!.*\b(sign|log) ?in\b)/i.test((h.innerText || '').trim())));
  let second = pw.filter((e) => AGAIN.test(words(e)));
  // two boxes in different forms are a registration page with a sign-in dialog over it (HireTrue), not "type it again"
  if (!second.length && pw.length === 2 && pw[0].form === pw[1].form && !/current|old/i.test(words(pw[0]))) second = [pw[1]];
  const fresh = second.length ? pw[pw.indexOf(second[0]) - 1] : pw.find(isNew) || null;
  const old = pw.find((e) => e !== fresh && !second.includes(e));
  const out = {};
  const mark = (e, name) => { if (e) e.setAttribute('data-ja-acc', name); return !!e; };
  // the one below the password first: Freeman's whole page is one form, and the "Sign In" of its header, a link, comes before the
  // form's own button. Pressing it only opened the same page again, "the password doesn't work" (SuccessFactors, 2026-12-28).
  // Schneider's own button says "Returning user", and the page's header has a "Login" (Taleo, 2026-12-30)
  const press = (scope, rx, after) => [...scope.querySelectorAll('button, input[type="submit"], input[type="button"], [role="button"], a')]
    .filter((b) => vis(b) && rx.test((b.innerText || b.value || b.getAttribute('aria-label') || '').trim()))
    .sort((a, b) => !(after.compareDocumentPosition(a) & 4) - !(after.compareDocumentPosition(b) & 4));
  if (old) {
    const s = box(old), names = [...s.querySelectorAll('input')].filter((i) => ['text', 'email', '', 'tel'].includes(i.type) && vis(i));
    mark(old, 'in-pass');
    mark(names.find((i) => MAIL.test(words(i)) && !AGAIN.test(words(i))) || names[0], 'in-mail');
    const under = (b) => old.compareDocumentPosition(b) & 4, own = press(s, /^(sign|log) ?(in|on)$/i, old), send = press(s, /^(continue|submit|next)$/i, old);
    const back = press(s, /^returning user$/i, old).filter((b) => under(b) && b.tagName !== 'A' && b.getAttribute('role') !== 'tab');
    const b = own.find(under) || back[0] || own[0] || send[0];
    out.signin = mark(b, 'in-go');
  }
  if (fresh) {
    const s = box(fresh), names = [...s.querySelectorAll('input')].filter((i) => ['text', 'email', ''].includes(i.type) && vis(i) && MAIL.test(words(i)));
    s.setAttribute('data-ja-acc-form', '');
    mark(fresh, 'new-pass'); mark(second[0], 'new-pass2');
    mark(names.find((i) => !AGAIN.test(words(i))), 'new-mail'); mark(names.find((i) => AGAIN.test(words(i))), 'new-mail2');
    const b = press(s, /^(create|register|sign up)( (an?|my|your|new))*( (account|profile))?$/i, fresh)[0] || press(s, /^(submit|continue|next|save|confirm)$/i, fresh)[0];  // "Confirm": Omterra
    out.register = true; out.again = !!second.length; out.register_button = mark(b, 'new-go');
  }
  return out;
}"""

_NO_PHONE = re.compile(r"(?i)(code|pin)[^.]{0,60}\b(text message|sms|texted|mobile (phone|number)|cell ?phone)|\b(text(ed)?|sms)\b[^.]{0,40}\b(code|pin)\b")
_NEEDS_VERIFY = re.compile(r"(?i)verify your (e-?mail|account)|(verification|activation|confirmation) (e-?mail|link|code)|activate your account|check your (e-?mail|inbox)|"
                           r"confirm your (e-?mail|account)|(is|has) not (yet )?(been )?(verified|activated)|sent (you )?an? (e-?mail|code)")
_EXISTS = re.compile(r"(?i)already (exists?|in use|registered|associated|taken|been used)|(user ?name|e-?mail( address)?|account)[^.]{0,60}\balready\b|(?<!\bno )(?<!\bany )(?<!\bfind an )(?<!\bnot have an )(?<!n['’]t have an )(?<!\bif you have an )(?<!\bdo you have an )(?<!(?<!cannot )(?<!can not )(?<!can['’]t )\bcreate an )account with this e-?mail|duplicate (user|account)|(?<!\bif )\bthere( i|['’])s an existing (record|account|user|profile) (with|for|under) (that|this|your|the) e-?mail")
_BAD_PASSWORD_RULE = re.compile(r"(?i)password[^.]{0,80}(must|should|needs? to|does(n.t| not)|is too|at (least|most)|not meet|requirement|polic|minimum|maximum|invalid|not valid|cannot contain)")
_LOCKED = re.compile(r"(?i)account[^.]{0,30}(is |has been )?(locked|suspended|disabled)|too many (failed )?(attempts|tries|log-?ins)|temporarily (locked|blocked)")
_SECURITY_QUESTION = re.compile(r"(?i)(security|secret|challenge) (question|answer)|mother.s maiden|first pet|city .{0,20}\bborn\b")
_ADVERTS = re.compile(r"(?i)marketing|newsletter|promotion|job (alert|posting|recommendation|notification)|career opportunit|other (job|opportunit)|notification|"
                      r"talent (community|network|pool)|hear (more )?(about|from)|contact me about|relevant opportunit|keep me (informed|updated)|text messages?|\bsms\b")
_TERMS = re.compile(r"(?i)terms|privacy|data protection|conditions|consent to (the )?(processing|use)|\bagree\b|\baccept\b|acknowledge")
_INACTIVE = re.compile(r"(?i)\b(account|it)\b[^.]{0,30}\b(isn.t|is not|not) (yet )?activated\b(?! for)|\bactivation e-?mail sent\b")
_CODE_BOX = re.compile(r"(?i)\b(verification|security|confirmation|activation|one[ -]?time|e-?mail(ed)?|access)[ _-]*(code|pin|passcode)\b|\botp\b|^enter (the )?code\b|^code$|^\W*(one[ -]?time )?(pass ?code|password)\W*$")
_CODE_SENT = re.compile(r"(?i)\b(sent|e-?mailed)\b[^.]{0,80}\b(one[ -]?time|pass ?code|code)\b")
_BAD = r"(incorrect|invalid|expired|not valid|wrong|does(n.t| not) match|failed)"
_CODE_WORDS = r"((?<!zip )(?<!postal )code|pass ?code|one[ -]?time password)"
_CODE_REFUSED = re.compile(rf"(?i)\b{_CODE_WORDS}\b[^.]{{0,40}}\b{_BAD}|\b{_BAD}\b[^.]{{0,40}}\b{_CODE_WORDS}\b")


# also while the site shows what was typed: "Show" makes the box a text box
PASSWORD_BOXES = 'input[type="password"], input[autocomplete*="password" i], input[name*="passw" i], input[id*="passw" i]'


def page_source(page: Page, credentials: tuple[str, str] | None, *spare: str) -> str:
    """The page as html, to look at later, without the password. An employer's own script writes what is typed into the html, so
    `page.content()` had it. The page itself is left as it is."""
    source = page.evaluate("""(boxes) => { const copy = document.documentElement.cloneNode(true);
      copy.querySelectorAll(boxes).forEach((e) => e.removeAttribute('value')); return '<!doctype html>\\n' + copy.outerHTML; }""", PASSWORD_BOXES)
    return _hidden(source, credentials[1] if credentials else "", *spare)


def _hidden(text: str, *passwords: str) -> str:
    """Without the passwords. The longest first: one may be the start of the other."""
    amp = lambda p: p.replace("&", "&amp;")  # noqa: E731 - as the browser writes it: quotes stay in a text, "'", "<" and ">" in an attribute
    for secret in sorted({s for p in passwords if p for s in (p, htmllib.escape(p), htmllib.escape(p, quote=False), amp(p).replace('"', "&quot;"),
                                                              htmllib.escape(p, quote=False).replace('"', "&quot;"), json.dumps(p)[1:-1])}, key=len, reverse=True):
        text = text.replace(secret, "……")
    return text


def on_auth_page(page: Page) -> bool:
    return page.locator('input[type="password"]:visible').count() > 0


def _part(page: Page, name: str):
    loc = page.locator(f'[data-ja-acc="{name}"]').first
    return loc if loc.count() else None


def _type(page: Page, name: str, value: str) -> None:
    from .adapters import Failed
    if (loc := _part(page, name)):
        try:
            loc.fill(value, timeout=8000)
        except PlaywrightError:  # its text can quote what was being typed: never let it out
            raise Failed("登录 / 注册页的输入框填不进去") from None


def _click(page: Page, loc, timeout: int = 10000, force: bool = False) -> None:
    """Click, then wait for the page it asks for. A slow site still shows the old page
    or a blank one meanwhile: the first reads as "no account here", the second as "signed in"."""
    from .adapters import Failed, deny_usercentrics, landed_elsewhere, settle
    asked, done = [], []

    def main(r) -> bool:
        try:
            return r.is_navigation_request() and r.frame == page.main_frame
        except PlaywrightError:
            return False
    heard = {"request": lambda r: main(r) and asked.append(1), "requestfinished": lambda r: main(r) and done.append(1),
             "requestfailed": lambda r: main(r) and done.append(1)}  # failed: given up for another page
    for event, what in heard.items():
        page.on(event, what)
    try:
        # no_wait_after: an error then means the click never landed, not that the answer is slow
        try:
            loc.click(timeout=timeout, no_wait_after=True)
        except PlaywrightError as e:
            if landed_elsewhere(e) and deny_usercentrics(page):  # it comes some seconds after the page
                loc.click(timeout=timeout, no_wait_after=True)
            elif not force:
                raise
            else:
                loc.click(timeout=5000, force=True, no_wait_after=True)
        page.wait_for_timeout(700)
        until = time.monotonic() + ANSWER_WAIT
        while len(asked) > len(done) or not _has_content(page):
            if time.monotonic() > until:
                raise Failed(f"点了以后网站 {ANSWER_WAIT} 秒没有回应，请稍后再试")
            page.wait_for_timeout(500)
    finally:
        for event, what in heard.items():
            page.remove_listener(event, what)
    settle(page, 2500)


def _has_content(page: Page) -> bool:
    try:
        return page.evaluate("() => document.readyState !== 'loading' && !!document.body && (!!document.body.innerText.trim() || !!document.querySelector('input, iframe'))")
    except PlaywrightError:  # on its way to another page
        return False


def _press(page: Page, name: str) -> None:
    from .adapters import Failed
    if (loc := _part(page, name)):
        try:
            _click(page, loc, force=True)
        except PlaywrightError:
            raise Failed("登录 / 注册页的按钮点不下去") from None


def _lines(page: Page) -> set[str]:
    try:
        return {" ".join(t.split()) for t in page.locator("body").inner_text(timeout=5000).splitlines() if t.strip()}
    except PlaywrightError:
        return set()


def _errors(page: Page, site: Site) -> str:
    try:
        return " / ".join(dict.fromkeys([*(site.errors(page) if site.errors else []), *forms.snapshot(page, None).errors]))
    except PlaywrightError:
        return ""


def _said(page: Page, site: Site, before: set[str]) -> str:
    """What the page says since the click: its error lines, then the lines that weren't there. "Already registered? Sign
    in" and the password rules were on the page all along and say nothing about this attempt."""
    return "\n".join([_errors(page, site), *sorted(_lines(page) - before)])[:5000]


# "Current employee? Apply here" beside "New Applicant? Apply here": the link itself says the same in both
_HERE = re.compile(r"(?i)^\W*apply here\b")
_STAFF = re.compile(r"(?i)(?<!not )(?<!not a )(?<!not an )(?<!not a current )(?<!not an existing )(?<!not current )(?<!not currently an )\b(?:(?:current|existing|active|internal) )?(?:employees?|associates?|team members?|staff|colleagues?|internal (?:applicants?|candidates?))"
                    r"(?: (?:of|at) (?:[\w&.'’-]+ ?){1,4}| only)?\W*(?:(?:please|can|may|should|must) )*$")
_BEFORE_JS = """e => { const r = document.createRange(); r.setStart(document.body, 0); r.setEndBefore(e); return r.toString().replace(/\\s+/g, ' ').slice(-120); }"""


def _follow(page: Page, rx: re.Pattern) -> bool:
    """Press the link, tab or button with these words ("Create an account", "Sign in")."""
    for loc in page.locator('a, button, [role="tab"], [role="link"], [role="button"], input[type="button"]').filter(visible=True).all():
        try:
            t = " ".join((loc.inner_text(timeout=1000) or loc.get_attribute("aria-label") or loc.get_attribute("value") or "").split())
            if t and len(t) < 60 and rx.match(t) and not loc.get_attribute("data-ja-acc") and not (_HERE.match(t) and _STAFF.search(loc.evaluate(_BEFORE_JS))):
                look = lambda: (page.url, page.locator('input[type="password"]:visible').count())  # noqa: E731
                before = look()
                _click(page, loc, 8000)
                if look() == before and loc.is_visible():
                    # leaving the email box drew "An email address is required" above the link and moved it from under
                    # the mouse (SuccessFactors): the first click went nowhere
                    _click(page, loc, 8000)
                return True
        except PlaywrightError:
            continue
    return False


# ------------------------------------------------------------------ the flow

def _state(ctx, site: Site) -> _State:
    """This job's progress on this site; starts afresh with every job."""
    token = (str(ctx.row["id"]), site.key)
    if getattr(ctx, "_account_state", (None, None))[0] != token:
        ctx._account_state = (token, _State())
    return ctx._account_state[1]


def signin_failed(ctx, site: Site) -> bool:
    """This job already tried to sign in here, and it is still asked to: there is no account yet (or another password)."""
    return _state(ctx, site).signin_tried


def login(ctx, site: Site) -> tuple[str, str]:
    """The address and password that may be used here, or Blocked."""
    from .adapters import Blocked
    if ctx.mode != "submit" and not ctx.accounts_in_dry_run:
        raise Blocked(f"试运行停在登录/注册页（{site.name}；试运行默认不登录、不注册账号）")
    if ctx.credentials is None:
        raise Blocked(f"{site.name} 需要账号：credentials.txt 里没有找到 email / password")
    address, password = ctx.credentials
    if address.strip().lower() != str(ctx.profile["contact"]["email"]).strip().lower():
        raise Blocked("credentials.txt 里的邮箱和资料里的申请邮箱不一样，没有登录或注册：请本人把 credentials.txt 改成现在的邮箱")
    return address.strip(), password_at(site, password)


def _puzzled(page: Page, site: Site) -> bool:
    try:
        return bool(site.puzzle) and page.locator(site.puzzle).locator("visible=true").count() > 0
    except PlaywrightError:  # on its way to another page
        return False


def _leave_puzzle_to_person(page: Page, ctx, site: Site) -> None:
    from .adapters import Blocked
    if not ctx.headed:
        raise Blocked(f"{site.name} 弹出了拼图验证，程序不做，只能你本人来：用 --headed 运行，在窗口里做一下，剩下的程序接着做")
    from .runner import PERSON_WAIT, _call_person
    with person.turn(page, ctx):
        _call_person(page, f"{site.name} 要你做一下拼图验证（等 {PERSON_WAIT // 60} 分钟）。只做它，别的由程序来")
        end = time.time() + PERSON_WAIT
        while _puzzled(page, site):
            if time.time() > end:
                person.nobody_came()
                raise Blocked(f"{PERSON_WAIT // 60} 分钟内没有做完 {site.name} 的拼图验证，没有登录或注册，也没有提交")
            if person.was_away(ctx):  # he said "stop"
                raise Blocked(person.STOPPED)
            page.wait_for_timeout(500)
        person.came()
    page.wait_for_timeout(3000)


def human_check(page: Page, ctx, site: Site) -> None:
    """A human check on the sign-in or registration page is the person's. With a window open they get time to do it."""
    from .adapters import Blocked
    if _puzzled(page, site):
        _leave_puzzle_to_person(page, ctx, site)
        return
    snap = forms.snapshot(page, None)
    if not snap.captcha:
        return
    if snap.captcha_box == "done":
        return
    if snap.captcha_box != "open" or not ctx.headed:
        raise Blocked(f"{site.name} 的登录页有人机验证，只能你本人点：用 --headed 运行，在窗口里点一下，剩下的程序接着做" if snap.captcha_box == "open"
                      else "遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投")
    from .runner import PERSON_WAIT, _call_person
    with person.turn(page, ctx):
        _call_person(page, f"{ctx.row['company']} 的登录页要你点一下“我是真人”（等 {PERSON_WAIT // 60} 分钟）。只点它，登录由程序来")
        end = time.time() + PERSON_WAIT
        while time.time() < end:
            page.wait_for_timeout(500)
            try:
                if forms.snapshot(page, None).captcha_box == "done":
                    person.came()
                    return
            except PlaywrightError:
                break
            if person.was_away(ctx):  # he said "stop"
                raise Blocked(person.STOPPED)
        person.nobody_came()
    raise Blocked(f"{PERSON_WAIT // 60} 分钟内没有点登录页的“我是真人”，没有登录，也没有提交")


def handle(page: Page, ctx, site: Site) -> bool:
    """One pass over a sign-in or registration page. Sign in first; register only when there is no account here yet."""
    from .adapters import Blocked, Failed
    st = _state(ctx, site)
    if st.created and not st.verified and not on_auth_page(page) and _code_box(page):
        with _turn(page, site, st):
            if _enter_code(page, ctx, site, st):
                return True
    if not on_auth_page(page):
        return False
    address, password = login(ctx, site)
    st.passes += 1
    if st.passes > MAX_PASSES:
        raise Blocked(f"{site.name} 登录/注册多次没有成功，请手动投")
    human_check(page, ctx, site)
    with _locks.setdefault(site.key, threading.Lock()):  # two workers at one employer: one account
        parts = page.evaluate(_FORMS_JS)
        if parts.get("register") and not parts.get("signin") and not st.signin_tried and not st.created and _follow(page, site.signin_link):
            return True  # the page opened on "register": an account may exist already, so try signing in first
        if "signin" in parts and (not st.signin_tried or st.created):
            _sign_in(page, ctx, site, st, address, password)
            return True
        if not parts.get("register"):
            if known(site, address) or not _follow(page, site.create_link):
                raise Blocked(f"{site.name} 登录不上，也没有找到注册入口，请手动投")
            page.wait_for_timeout(500)
            if not page.evaluate(_FORMS_JS).get("register"):
                raise Blocked(f"{site.name} 的注册页认不出来，请手动投")
            return True
        if known(site, address):
            raise Blocked(f"{site.name} 上已经有这个邮箱的账号，但 credentials.txt 的密码登录不了：请本人在网站上用“忘记密码”改成同一个密码")
        with _turn(page, site, st):
            if not known(site, address):
                _register(page, ctx, site, st, address, password)
                return True
        # another window registered here while this one waited for its turn: sign in with that account
        st.signin_tried = False
        if not _follow(page, site.signin_link):
            raise Failed(f"{site.name} 的账号刚在另一个窗口注册好，这一页回不到登录，请稍后再试")
    return True


@contextmanager
def _turn(page: Page, site: Site, st: _State) -> Iterator[None]:
    """One registration at a time on one hiring system, across windows and processes: SuccessFactors emails the codes of
    every employer from the same address, and nothing in them has to say whose code it is."""
    from .adapters import Failed
    system, end = site.key.split(":")[0], time.monotonic() + TURN_WAIT
    while (held := shared.hold(f"register-{system}")) is None:
        if time.monotonic() > end:
            raise Failed(f"另一家公司正在 {system} 上注册，等了 {TURN_WAIT // 60} 分钟还没轮到，请稍后再试")
        page.wait_for_timeout(1000)
    had = st.verified
    try:
        yield
        if st.verified and not had:
            page.wait_for_timeout((MAIL_SLACK + 1) * 1000)  # the next one also looks at emails from just before its click
    finally:
        held.release()


def _sign_in(page: Page, ctx, site: Site, st: _State, address: str, password: str) -> None:
    from .adapters import Blocked
    st.signin_tried = True
    _type(page, "in-mail", address)
    _type(page, "in-pass", password)
    before, form = _lines(page), page.url
    _press(page, "in-go")
    for _ in range(6):
        if _puzzled(page, site):
            human_check(page, ctx, site)
        if _INACTIVE.search("\n".join(_lines(page) - before)):  # new words only: a sign-in page may explain what to do with such an account
            # signed in, but the link emailed when the account was made was never opened
            again = re.compile(r"^\W*(resend|send again)( (the |an? |my )?(new )?((activation|verification|confirmation) )?(e-?mail|link))?( again)?\W*$", re.I)
            b = page.get_by_role("button", name=again).or_(page.get_by_role("link", name=again)).filter(visible=True)
            if st.verified or b.count() != 1:  # its link was opened just now, or no new one can be asked for: an old email may be another employer's
                raise Blocked(f"{site.name} 上的账号还没激活：请本人打开它发来的激活邮件，再重新投")
            with _turn(page, site, st):
                st.since = datetime.now(timezone.utc)
                _click(page, b.first)
                _verify(page, ctx, site, st, back=form)
            if page.url != form:  # a sign-in page of its own, which doesn't know the job
                page.goto(form, wait_until="domcontentloaded", timeout=45000)
            st.signin_tried = False
            return
        if not on_auth_page(page):
            log.info("   已登录 %s", site.name)
            remember(site, address, "登录成功")
            return
        said = _said(page, site, before)
        if _LOCKED.search(said):
            raise Blocked(f"{site.name} 说这个账号被锁定了，请本人处理后再投")
        if _NEEDS_VERIFY.search(said) and (st.created or known(site, address)):
            with _turn(page, site, st):
                _verify(page, ctx, site, st)
            return
        page.wait_for_timeout(1000)
    if st.created or known(site, address):
        raise Blocked(f"{site.name} 上已经有这个邮箱的账号，但 credentials.txt 的密码登录不了：请本人在网站上用“忘记密码”改成同一个密码")
    log.info("   %s 上还没有账号，去注册", site.name)


def _own_value(f: dict, profile: dict):
    """What the profile answers on a registration form; None = leave it (or stop, when it is required)."""
    label, a = forms.norm(f.get("label")), profile["contact"]["address"]
    if f["kind"] in ("select", "combobox"):
        if "country" in label or "region" in label:
            return next((o for o in f.get("options") or [] if re.match(r"(?i)^united states( of america)?( ?\(?\+?1\)?)?$", o.strip())), None) or "United States"
        if re.search(r"\b(state|province)\b", label):
            return a.get("state")
        return None
    if f["kind"] not in forms.TEXT_KINDS:
        return None
    for rx, value in ((r"\b(first|given) name\b", profile["name"]["first"]), (r"\b(last|family|sur) ?name\b", profile["name"]["last"]),
                      (r"\b(phone|mobile|cell)\b", re.sub(r"\D", "", str(profile["contact"]["phone"]))), (r"\bcity\b", a.get("city")),
                      (r"\b(zip|postal)\b", a.get("zip")), (r"\b(street|address( line 1)?)$", a.get("street")), (r"\bstate\b", a.get("state")),
                      (r"\bcountry\b", a.get("country"))):
        if re.search(rx, label):
            return value
    return None


# "Make my profile visible to: any recruiter worldwide / in my country / only recruiters managing jobs I apply to"
_NARROWEST = re.compile(r"(?i)\bonly\b.*\b(appl(y|ied)|this|specific)\b|\b(this|the) (job|position|application|vacancy) only\b|"
                        r"\bexclusively for (the )?(jobs?|positions?|vacanc(y|ies))\b.*\b(appl(y|ied|ying))\b")  # An employer; the other choice is its talent pool
_WIDER = re.compile(r"(?i)\bnot (only|exclusively|just|limited)\b|\btalent (pool|community|network)\b|\bothers?\b|\bfuture\b|\bsimilar\b|\balso\b|\badditional\b|\bincluding\b|\bas well\b")
# "Only L&P recruiters managing jobs I apply to (this section is not recommended and limits your chances of being considered for other L&P jobs)"
_LIMITS = r"(?:limits?|reduces?|lowers?|limiting|reducing) your (?:chances?|opportunit(?:y|ies))(?: (?:of being|to be) considered)?(?: for (?:any |all )?(?:other|future|similar|additional) (?:[\w&'’-]+ ){0,3}?(?:jobs?|positions?|roles?|openings?|vacancies|opportunities))?"
_ADVICE = re.compile(rf"(?i)\(\s*(?:(?:choosing |selecting )?(?:this|the) (?:section|option|choice|setting)(?: is)? )?(?:(?:is )?not recommended(?: by (?:the |our )?[\w&]+)?(?:,? (?:and|as|because|since)(?: it)? {_LIMITS})?|(?:this |it |which )?{_LIMITS})\s*\.?\s*\)")


def narrowest(option: str) -> bool:
    """This choice lets the profile be used for the applicant's own applications and nothing else."""
    said = _ADVICE.sub(" ", option)
    return bool(_NARROWEST.search(said)) and not _WIDER.search(said) and not re.match(r"(?i)\W*(any|all|every)\b", said)  # "All recruiters (choosing only jobs you apply to is not recommended)"


def fill_new_account(page: Page, ctx, site: Site, address: str, password: str, every: bool = True) -> None:
    """Fill the boxes of a new account that are on the page: address, password, both again; `every`: also the names,
    phone and country a registration form asks for. Job alerts and marketing are switched off."""
    from .adapters import Blocked
    parts = page.evaluate(_FORMS_JS)
    if not parts.get("register"):
        return
    for name, value in (("new-mail", address), ("new-mail2", address), ("new-pass", password), ("new-pass2", password)):
        _type(page, name, value)
    if not every:
        return
    unknown = []
    inside = lambda i: page.evaluate("i => { const e = document.querySelector(`[data-ja-id=\"${i}\"]`); return !!e && !!e.closest('[data-ja-acc-form]') && !e.matches('[data-ja-acc]'); }", i)  # noqa: E731
    for f in forms.snapshot(page, None).fields:
        if f.get("chrome") or f["kind"] == "file" or not inside((f.get("option_ids") or [f["id"]])[0] if f["kind"] in ("radio", "checkbox") else f["id"]):
            continue
        label = f.get("label") or ""
        if _SECURITY_QUESTION.search(label):
            raise Blocked(f"{site.name} 注册时要设密保问题，程序不替你编，请本人注册后再投")
        value = site.answer(f) if site.answer else None
        if value is None and f["kind"] in ("checkbox_single", "checkbox"):
            opts = " ".join(f.get("options") or [])
            if _ADVERTS.search(f"{label} {opts}") and not (f.get("required") and _TERMS.search(label)):
                value = [] if f["kind"] == "checkbox" else False
            elif f["kind"] == "checkbox_single" and _TERMS.search(label) and f.get("required"):
                value = True
                note_terms(ctx, label)
            elif not f.get("required"):
                continue
        if value is None and f["kind"] == "radio":
            value = next((o for o in f["options"] if narrowest(o)), None)
        if value is None:
            value = _own_value(f, ctx.profile)
        if value is None:
            if f.get("required"):
                unknown.append(label or "（没有题目）")
            continue
        if (err := forms.fill_field(page, f, value, lambda v: None)) and f.get("required"):
            unknown.append(f"{label}（{err}）")
    if unknown:
        raise Blocked(f"{site.name} 注册时要填的内容资料里没有：" + "；".join(unknown[:6]))


def keep_picture(page: Page, site: Site) -> None:
    """The filled registration page as it was just before the click: shows that no marketing or job alerts were on. It has
    the applicant's name and address, so it stays under data/."""
    folder = config.DATA_DIR / "registrations"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{re.sub(r'[^\w.-]+', '_', site.key)}.png"), full_page=True, timeout=15000,
                        mask=[page.locator(PASSWORD_BOXES)])
    except (PlaywrightError, OSError) as e:
        log.warning("   注册前的截图没有存下来：%s", str(e).splitlines()[0][:120])


def note_terms(ctx, terms: str) -> None:
    """Terms accepted because there is no account without them: shown in the review, like every other answer."""
    log.info("   注册账号需要，接受了条款：%s", terms[:80])
    ctx.qa.append({"label": f"注册账号时接受的条款：{terms[:200]}", "kind": "checkbox_single", "value": "勾选", "basis": "account", "error": None, "nth": 0})


def _register(page: Page, ctx, site: Site, st: _State, address: str, password: str) -> None:
    from .adapters import Blocked
    if not page.evaluate(_FORMS_JS).get("register_button"):
        raise Blocked(f"{site.name} 的注册页上找不到注册按钮，请手动投")
    fill_new_account(page, ctx, site, address, password)
    for terms in (site.accept_terms(page) if site.accept_terms else []):
        note_terms(ctx, terms)
    page.evaluate(_FORMS_JS)  # a dialog may have redrawn the page
    human_check(page, ctx, site)
    st.since = datetime.now(timezone.utc)
    before, where = _lines(page), page.url
    keep_picture(page, site)
    _press(page, "new-go")
    said = ""
    for _ in range(12):
        if _puzzled(page, site):
            human_check(page, ctx, site)
        said = _said(page, site, before)
        if not page.evaluate(_FORMS_JS).get("register") or _errors(page, site) or _EXISTS.search(said):
            break
        page.wait_for_timeout(1000)
    still = page.evaluate(_FORMS_JS).get("register")
    if still and _EXISTS.search(said):
        remember(site, address, "网站说已经注册过")
        raise Blocked(f"{site.name} 上已经有这个邮箱的账号，但 credentials.txt 的密码登录不了：请本人在网站上用“忘记密码”改成同一个密码")
    if still and _BAD_PASSWORD_RULE.search(said):
        if switch_password(site, password):
            page.locator(PASSWORD_BOXES).locator("visible=true").evaluate_all("es => es.forEach(e => { e.value = ''; })")
            page.evaluate(_FORMS_JS)
            return _register(page, ctx, site, st, *login(ctx, site))
        raise Blocked(bad_password(site, said, password))
    if still:
        human_check(page, ctx, site)
        raise Blocked(f"{site.name} 没有注册成功：{_quiet(said, password) or '页面没有变化'}")
    coded = _enter_code(page, ctx, site, st)  # where a code is asked for, there is no account until it is accepted
    st.created = True
    if not site.kept_later:
        remember(site, address, "程序注册")
        log.info("   在 %s 注册了账号（%s）", site.name, urlsplit(where).netloc)
    if not coded and _NEEDS_VERIFY.search(said):
        _verify(page, ctx, site, st)


def _quiet(text: str, password: str) -> str:
    return _hidden(" ".join(text.split()), password, *spare_passwords())[:200]


# ------------------------------------------------------------------ proving the address is the applicant's

def _registrable(host: str) -> str:
    p = host.lower().split(":")[0].split(".")
    return ".".join(p[-3:] if len(p) > 2 and len(p[-1]) == 2 and p[-2] in ("co", "com", "org", "gov", "ac", "net") else p[-2:])


def _own_host(url: str, domains: tuple[str, ...]) -> bool:
    u = urlsplit(url)
    if "@" in u.netloc or re.search(r"[\\\x00-\x20\x7f]", url):
        return False  # a browser reads "https://evil.example\@career2.successfactors.eu/" as evil.example, urlsplit as the other
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == d or host.endswith("." + d) for d in domains)


_VERIFY_LINK = re.compile(r"(?i)verif|activat|confirm|validat|complete[^a-z]*(your[^a-z]*)?registration")
_NOT_LINK = re.compile(r"(?i)unsubscribe|opt-?out|privacy|forgot|reset|password")
_CODE = re.compile(r"(?i:\b(?:code|pin|passcode)\b(?:[^\n.]{0,40}?(?:\bis\b|[:：])|[^\n.]{0,80}?\bis\b[ \t\xa0]*[:：]|[ \t]*\n)?\s*)([0-9]{4,8}|[A-Z0-9]{6,8})\b")


def read_verification(messages: list[tuple[str, str]], domains: tuple[str, ...], want: str) -> str | None:
    """From (subject, html or text) of this registration's emails: the one code, or the one link of this site."""
    found = []
    for subject, body in messages:
        soup = BeautifulSoup(body, "html.parser") if "<" in body else None
        if want == "link":
            links = [(a.get_text(" ", strip=True), a.get("href") or "") for a in soup.find_all("a")] if soup else []
            text = soup.get_text(" ") if soup else body
            links += [("", u) for u in re.findall(r"https://[^\s\"'<>)]+", text)]
            found += [htmllib.unescape(u) for words, u in links
                      if _own_host(u, domains) and _VERIFY_LINK.search(f"{words} {urlsplit(u).path} {urlsplit(u).query}") and not _NOT_LINK.search(f"{words} {urlsplit(u).path}")]
        else:
            text = soup.get_text("\n", strip=True) if soup else body
            found += _CODE.findall(f"{subject}\n{re.sub(r'https?://[^ ]+', '', text)}")
        if found:
            break  # newest first: a resent email replaces the earlier one
    found = list(dict.fromkeys(found))
    return found[0] if len(found) == 1 else None


def _site_mail(box, since: datetime, domains: tuple[str, ...], words: list[str]) -> list[tuple[str, str]]:
    """Emails this registration set off, newest first: to the applicant's address, after `since`, about an account, and
    from this site or naming the employer. Only their headers are read until all of that holds."""
    from .mail import _peek
    out = []
    with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30) as m:
        m.login(box.address, box.app_password)
        if m.select("INBOX", readonly=True)[0] != "OK":
            return []
        _, data = m.uid("search", None, f'(SINCE "{(since - timedelta(days=1)).strftime("%d-%b-%Y")}")')
        for uid in (data[0] or b"").split()[::-1][:25]:
            hdr = _peek(m, uid, "HEADER.FIELDS (FROM TO SUBJECT DATE)")
            try:
                sent, sender = hdr["Date"].datetime, hdr["From"].addresses[0]
                to = [a.addr_spec.casefold() for a in hdr["To"].addresses]
            except (AttributeError, IndexError, TypeError):
                continue
            if sent is None or sent.tzinfo is None or sent < since - timedelta(seconds=MAIL_SLACK) or box.address.casefold() not in to:
                continue
            subject = str(hdr["Subject"] or "")
            who = f"{sender.display_name} {sender.addr_spec} {subject}".casefold()
            if not re.search(r"(?i)verif|activat|validat|confirm|\bcode\b|account|regist|welcome|passcode|thank you for your interest", subject) or \
                    not (any(sender.domain.casefold() == d or sender.domain.casefold().endswith("." + d) for d in domains) or any(w in who for w in words)):
                continue
            msg = _peek(m, uid, "")
            part = msg.get_body(("html", "plain"))
            out.append((subject, part.get_content() if part else ""))
    return out


def _mailbox(ctx):
    from .. import code_access
    return code_access.activation_mailbox(ctx.credentials[0])


def _wait_for_mail(page: Page, ctx, site: Site, st: _State, want: str) -> str:
    from .adapters import Blocked
    box = _mailbox(ctx)
    if box is None:
        raise Blocked(f"{site.name} 要验证邮箱，程序读不到验证邮件：请本人在邮箱里完成验证，再重新投")
    domains = tuple(dict.fromkeys((_registrable(urlsplit(page.url).hostname or ""), _registrable(urlsplit(ctx.row["url"]).hostname or ""), *site.domains)))
    words = [w for w in re.findall(r"[a-z0-9]+", str(ctx.row["company"]).lower()) if len(w) > 3][:2]
    log.info("   %s 要验证邮箱，等它的邮件……", site.name)
    end = time.monotonic() + MAIL_WAIT
    while time.monotonic() < end:
        try:
            mail = _site_mail(box, st.since or datetime.now(timezone.utc) - timedelta(minutes=2), domains, words)
            if want == "code":  # a thank-you note may name a "Job code: 445566"
                mail = [m for m in mail if not re.search(r"(?i)thank you for your interest", m[0])]
            if (got := read_verification(mail, domains, want)):
                return got
        except (OSError, imaplib.IMAP4.error):
            pass
        page.wait_for_timeout(8000)
    raise Blocked(f"{site.name} 的验证邮件 {MAIL_WAIT // 60} 分钟内没有收到，或里面没有这个网站自己的链接 / 验证码：请本人在邮箱里完成验证，再重新投")


def _code_box(page: Page) -> dict | None:
    """The one box on the page that a code goes in."""
    boxes = [f for f in forms.snapshot(page, None).fields if f["kind"] in forms.TEXT_KINDS and (f.get("codeField") or _CODE_BOX.search(f.get("label") or ""))]
    return boxes[0] if len(boxes) == 1 else None


def _enter_code(page: Page, ctx, site: Site, st: _State) -> bool:
    """A box for the code emailed after registering. A code sent by text message is the person's. True: the site took it."""
    from .adapters import Blocked, settle
    if st.verified or not (box := _code_box(page)):
        return False
    text = forms.snapshot(page, None).text
    if re.match(r"(?i)\W*(one[ -]?time )?pass", box.get("label") or "") and not _CODE_SENT.search(text):
        return False  # a password, or a passcode nobody sent
    if _NO_PHONE.search(text) and not re.search(r"(?i)e-?mail", text):
        raise Blocked(f"{site.name} 要手机短信验证码，只能你本人来")
    code = _wait_for_mail(page, ctx, site, st, "code")
    before = _lines(page)
    if (err := forms.fill_field(page, box, code, lambda v: None)):
        raise Blocked(f"{site.name} 的验证码填不进去：{err}")
    if (b := next((b for b in forms.snapshot(page, None).buttons if re.match(r"(?i)^(verify|submit|continue|confirm|next|activate)( (code|account|e-?mail))?$", b["text"])), None)):
        _click(page, page.locator(f'[data-ja-id="{b["id"]}"]').first)
    settle(page, 3000)
    # its words differ from site to site ("Verification failed.", or nothing at all): while the box is there, there is no account
    gone, said = 0, ""
    for _ in range(12):
        gone, said = 0 if _asks_for_code(page) else gone + 1, _said(page, site, before)
        if gone > 1 or _CODE_REFUSED.search(said):  # twice: a box can be away for a moment while the site thinks
            break
        page.wait_for_timeout(1000)
    if gone < 2 or _CODE_REFUSED.search(said):
        raise Blocked(f"{site.name} 没有接受邮件里的验证码，账号没有建好。验证码不对、过期，或网站没说原因：{_quiet(said, ctx.credentials[1])[:120] or '页面没有变化'}")
    st.verified = True
    return True


def _asks_for_code(page: Page) -> bool:
    """Still on the page with the box for the code. A sign-in form after it is not: its "Password" reads like one."""
    try:
        return _code_box(page) is not None and not (page.evaluate(_FORMS_JS).get("signin") and _part(page, "in-mail"))
    except PlaywrightError:  # on its way to another page: not known yet
        return True


def _verify(page: Page, ctx, site: Site, st: _State, back: str = "") -> None:
    """Open the link this site emailed to the new account's address, then come back (to `back`)."""
    from .adapters import Blocked, settle
    if st.verified:
        raise Blocked(f"{site.name} 的邮箱验证没有成功，请本人处理后再投")
    if _enter_code(page, ctx, site, st):
        return
    back, domains = back or page.url, tuple(dict.fromkeys((_registrable(urlsplit(page.url).hostname or ""), _registrable(urlsplit(ctx.row["url"]).hostname or ""), *site.domains)))
    link = _wait_for_mail(page, ctx, site, st, "link")
    if not _own_host(link, domains):
        raise Blocked(f"{site.name} 的验证链接不是这个网站自己的，没有打开，请本人处理")
    page.goto(link, wait_until="domcontentloaded", timeout=45000)
    settle(page, 3000)
    st.verified = True
    if not on_auth_page(page):
        page.goto(back, wait_until="domcontentloaded", timeout=45000)
        settle(page, 2500)
