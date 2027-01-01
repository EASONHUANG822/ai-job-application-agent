"""Per-ATS knowledge: where the form starts, which buttons advance it, what success looks like, how to sign in."""
from __future__ import annotations

import contextlib
import html as htmllib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path, PurePath
from urllib.parse import parse_qsl, urlsplit

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config, site_pace
from ..rules import detect_ats, normalize_url
from . import accounts, forms, timing, ui5
from .answers import posted_pay
from .forms import CHOICE_KINDS, EDU_SECTION, WORK_SECTION, Snapshot, norm, snapshot, work_section
from .mail import CODE_TIMEOUT

log = logging.getLogger("jobagent")


class Skip(Exception):
    """Rules say don't apply (closed, essay required, cover letter required)."""


class Blocked(Exception):
    """Needs a human: CAPTCHA, unsupported login, unanswerable required question."""


class Walled(Blocked):
    """A whole page asking to confirm a human instead of the posting or the form (pause.py counts these)."""


WALL = "网站要人机验证（一打开就是整页安全检查，不会绕过）"


REFUSED = re.compile(r"(?i)access (is temporarily restricted|(to this page )?(has been )?denied)|\b403\b(?![-. )]+\d{3})|\bforbidden\b|(been|are) blocked|"
                     r"unusual activity|automated \(bot\) activity")


def refused(page: Page) -> bool:
    return bool(REFUSED.search(f"{page.title()} {page.locator('body').inner_text()[:1500]}"))


# A site that is down for the moment says so on a page of its own: "Unexpected Downtime … 503 Service Unavailable". A number needs its own words beside it: "Suite 503" is an address.
_DOWN = re.compile(r"(?i)\b50[234]\b\W{0,5}(service (is )?(temporarily )?unavailable|bad gateway|gateway time-?out)|"
                   r"(service (is )?(temporarily )?unavailable|bad gateway|gateway time-?out)\W{0,5}\(?(http |error |code )*50[234]\b|\bhttp error 50[234]\b|"
                   r"\b50[234] backend fetch failed\b|\b(experiencing|undergoing|during|due to) (\w+ ){0,3}(downtime|outage)\b|"
                   # now, not "will be down for maintenance on Sunday" on a page that says something else; and no "service technician performing maintenance"
                   r"\b(site|website|page|portal|system|service|server|application|we)( is|'s| are|'re| has been)?( (currently|temporarily|presently|now))* "
                   r"(down|offline|unavailable|undergoing|under|performing) (for |due to )?(\w+ ){0,3}maintenance\b|"
                   r"\b(is|are)( (currently|temporarily|presently|now))* (down|offline|unavailable) (for|due to|because of|while|as) (\w+ ){0,5}maintenance\b")
# turned away, or asked to slow down, or a check for a person: some sites answer that with a 503 as well. Those are never tried again by themselves
_NOT_JUST_DOWN = re.compile(r"(?i)\b429\b|too many requests|rate.?limit|slow down|robot|\bbots?\b|captcha|automated|unusual (traffic|activity)|"
                            r"security check|verify (that )?you|verifying|checking your browser|human(?! resources?)|javascript and cookies|blocked|"
                            r"too many (connections|attempts|visits)|exceed|throttl|quota|suspicious|incapsula|imperva|datadome|\bdenied\b|\b401\b|not (allowed|authori[sz]ed|permitted)|unauthori[sz]ed|\bbanned\b")
# such a check may say nothing at all on the page around it
_CHECK_THERE = ", ".join(f'{tag}[{at}*="{word}" i]' for tag, at in (("iframe", "src"), ("iframe", "title"), ("div", "class"), ("div", "id")) for word in ("captcha", "challenge", "turnstile"))
_A_POSTING = re.compile(r"(?i)^\s*(apply|start (my |your )?application)\b")


def site_down(page: Page) -> str:
    """What the page says when the whole of it is a notice that the site is out of order ("503 Service Unavailable"), else ''."""
    try:
        text = " ".join(page.locator("body").inner_text().split()).replace("\u2019", "'")
        if len(text) > 900:  # a posting for a maintenance intern
            return ""
        # the number first, where there is one
        said = sorted((m[0] for m in _DOWN.finditer(text)), key=lambda x: not re.search(r"\b50[234]\b", x))
        if not said or _NOT_JUST_DOWN.search(text) or REFUSED.search(text):
            return ""
        if page.locator(_CHECK_THERE).count() or page.locator("button:visible, a:visible, [role=button]:visible").filter(has_text=_A_POSTING).count():
            return ""
        return "" if page.locator("input:visible, textarea:visible, select:visible").count() else said[0][:80]
    except PlaywrightError:
        return ""


def page_lines(page: Page) -> list[str]:
    """The page's visible text, line by line, with single spaces."""
    return [t for line in page.locator("body").inner_text().splitlines() if (t := " ".join(line.split()))]


class Stalled(Blocked):
    """Before Submit, boxes the page didn't react to in time: nothing was sent, so the form is filled again in this run."""


class Failed(Exception):
    """Technical failure; retried on a later run."""


class Unconfirmed(Exception):
    """Submit was clicked but no confirmation was seen. Never retried automatically."""


_SUCCESS = re.compile(
    r"(?i)thank(s| you)[^.]{0,60}(appl|submi|interest)|application (has been |was )?(successfully )?(submitted|received)|"
    r"we('ve| have) received your application|successfully submitted|submission (was )?successful|application submitted"
)
# a status line, not job-description advice such as "If you have already applied for this position ... you may reapply"
_APPLIED = re.compile(r"(?i)(?<!if )(?<!when )(?<!once )you applied for this (?:job|position) on ([A-Za-z]+ \d{1,2}, \d{4})|"
                      r"(?<!if )(?<!when )(?<!once )you(?:'ve| have) already applied (?:for|to) this (?:job|position)|"
                      r"(?-i:\bYou) already applied for this (?:job|position)\.")  # An employer's whole page; not "Have you already applied ...?"
_CLOSED = re.compile(
    r"(?i)no longer (accepting applications|available|open|active)|position (has been )?(filled|closed)|"
    r"job (posting )?(is )?(no longer|not) (available|found|active)|this (job|position|posting) (has )?(expired|closed)|"
    r"the page you (are looking for|requested) (doesn.t|does not|could not)|job not found|"
    # SuccessFactors on the employer's own address: several employers
    r"this job is currently unposted|you can.t view this job because it.s not available"
)
# the address says it, whatever the page does: Paylocity sends a job that was taken down to /Recruiting/Jobs/JobNotFound
_CLOSED_AT = re.compile(r"(?i)/(job|posting|position|requisition|vacancy)s?[-_]?(not[-_]?found|no[-_]?longer[-_]?available|unavailable|closed|expired)(\.\w{2,5})?/?$")
_COOKIES = re.compile(r"(?i)^(accept( all)?( cookies)?|allow all( cookies)?|i accept|agree|got it|ok)$")


_ARROWS = re.compile(r"[\u2190-\u21ff\u25a0-\u25ff\u2b00-\u2bff\ue000-\uf8ff\u2303\u2304\u203a\u2039\u276f\u2771\u2794-\u27be\u1405\u1433»«>|]+|"
                     r"(keyboard_)?(arrow|chevron)_(left|right|up|down|forward|back|drop_down)|\bopen_in_new\b")
# offered by the site itself instead of a sign-in (Dayforce)
_GUEST = re.compile(r"(?i)^(apply|continue|proceed) (without (an )?(account|signing in|logging in)|as (a )?guest)$")
_CLOSE = re.compile(r"(?i)^(close|dismiss|skip( tour)?|end tour|not now|no,? thanks?|maybe later|×|✕|x)$")


def caption(btn: dict) -> str:
    """A button's words without the arrows around them: "Next →" (Jobvite), "Apply now »", "APPLY NOW ᐳ" (MAHLE, whose
    arrow is a letter of another script)."""
    return " ".join(_ARROWS.sub(" ", btn["text"]).split())


_PRESS_MS = 10000


def click_button(page: Page, btn: dict) -> None:
    b = page.locator(f'[data-ja-id="{btn["id"]}"]').first
    if btn.get("ui5"):
        return ui5.press(page, b, 10000)
    try:
        b.click(timeout=_PRESS_MS)
    except PlaywrightError as e:
        if not went_through(e):
            raise
        log.info("   「%s」点上了，网站还没回应，接着等", (btn.get("text") or "")[:30])


def went_through(e: PlaywrightError) -> bool:
    """The click was made; only the page it leads to took longer than the wait. Koch registers the applicant behind Continue."""
    return "click action done" in str(e)


def landed_elsewhere(e: PlaywrightError) -> bool:
    """Something lay over the button all the while, so the click reached nothing: the browser looks first and lets a covered one go nowhere."""
    return "intercepts pointer events" in str(e) and "performing click action" not in str(e)


def press_through(page: Page, btn: dict) -> None:
    """click_button for Next and Submit, once more when the site's cookie notice lay over it. An employer's covers the end of the page and
    Apply with it, where no scrolling helps: two finished applications were never sent."""
    try:
        click_button(page, btn)
    except PlaywrightError as e:
        if not landed_elsewhere(e) or not close_cover(page, btn):
            raise
        click_button(page, btn)


def click_through(page: Page, loc, timeout: int = 10000) -> None:
    """press_through for a button an adapter finds itself: Mayo Clinic's "I DECLINE" window lay over Oracle's Next."""
    try:
        loc.click(timeout=timeout)
    except PlaywrightError as e:
        if went_through(e):
            return
        if not landed_elsewhere(e):
            raise
        mark = loc.evaluate("(e) => e.dataset.jaId || (e.dataset.jaId = 'ja-covered')", timeout=3000)
        if not close_cover(page, {"id": mark, "text": (loc.inner_text(timeout=3000) or "").strip()}):
            raise
        loc.click(timeout=timeout)


# What lies over a button, when that is a notice about cookies fixed to the window and no form of its own: not the application's own
# window, whose × throws it away. One that asks for more than cookies (terms, arbitration, marketing by e-mail) may be refused or closed, never agreed to
_COVER_JS = """(id) => {
  const e = document.querySelector(`[data-ja-id="${id}"]`);
  if (!e) return '';
  e.scrollIntoView({ block: 'center' });
  const r = e.getBoundingClientRect(), fixed = (x) => ['fixed', 'sticky'].includes(getComputedStyle(x).position);
  let box = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  if (!box || e.contains(box) || box.contains(e)) return '';
  const under = box;
  while (box.parentElement && !fixed(box)) box = box.parentElement;
  // A chat window in a corner ("Career Coach" at Pike's Oracle site, 2026-12-31: "review and accept our Terms and Conditions" before it answers).
  // Nothing in it is part of the application and nothing in it is agreed to: it is put out of sight, on this page only
  const at = box.getBoundingClientRect(), names = (x) => `${x.tagName} ${x.id} ${typeof x.className === 'string' ? x.className : ''} ${x.getAttribute('aria-label') || ''} ${x.title || ''}`;
  let chat = /^\\W*(career coach|career assistant|virtual assistant|recruiting assistant|chat( with us)?|chatbot)\\W*(\\n|$)/i.test((box.innerText || '').trim());
  for (let x = under; x && !chat; x = x === box ? null : x.parentElement) chat = /(^|[\\s_-])(oda|chat|chatbot|livechat|webchat|career-coach)([\\s_-]|$)|chat-?(widget|window|bot)/i.test(names(x));
  // one that is called an assistant's widget by its own classes, wherever it is fixed and whatever it could take ("ai-assistant-widget", a box to type in
  // and a button for a file: Pike again, later that day): its outermost part, unless that holds a code, a password or a check for a person
  let widget = null;
  for (let x = under; x && x !== document.body; x = x.parentElement)
    if (/(^|[\\s_-])(ai|virtual|digital|career)-assistant([\\s_-]|$)|assistant-(widget|window|bot)/i.test(names(x)) && !x.contains(e) && x.getBoundingClientRect().width < innerWidth * 0.6) widget = x;
  // Its name alone doesn't make it one: it also has to speak like an assistant ("Before I can assist you"). Questions to choose from, an address to sign in
  // with, more than one box to type in or one that is filled in, a consent: that is the application's own ("career-assistant-questions"). Turnstile draws its
  // frame where querySelector can't see it, so its box counts too
  const seen = (x) => x.getClientRects().length || (x.closest('label') || x).getClientRects().length, all = (what) => widget ? [...widget.querySelectorAll(what)] : [];
  const typed = all('textarea, input:not([type]), input[type="text"], input[type="search"]').filter(seen);
  const asks = all('select, input[type="radio"], [role="radio"], input[type="email"], input[type="tel"], input[type="date"], input[type="number"]').some(seen) || typed.length > 1 || typed.some((x) => x.value.trim() && !x.disabled && !x.readOnly)
    || all('button, [role="button"], input[type="button"]').some((x) => seen(x) && /^\\W*(yes|no)\\b/i.test(x.innerText || x.value || ''));
  if (widget && !asks && /\\b(help|assist(ance|ant)?|ask me|coach|chat(bot)?|messag(e|ing))\\b/i.test(widget.innerText || '') && !widget.querySelector('input[type="password"], input[autocomplete="one-time-code"], iframe[src*="captcha" i], iframe[title*="captcha" i], iframe[src*="challenge" i], iframe[title*="challenge" i], '
        + 'iframe[src*="arkose" i], [class*="captcha" i], [id*="captcha" i], [class*="turnstile" i], [name^="cf-turnstile"]')
      && !/\\b(submit|confirm|sign in|log ?in|password|(verification|security) code|the code|(finish|complete|review) your application|are you sure|applying for|not a robot|(are|a|re) human|i (agree|accept|acknowledge|certify|understand|do not)|consent(ing|s)?|arbitrat\\w*|waiv\\w*|signature|full name|opt[- ]?out|(create|set up) (an |your )?account|(correct|fix) the (following|errors?)|unsaved|(save|lose) your (changes|progress|application))\\b/i.test(widget.innerText || '')) {
    widget.style.setProperty('display', 'none', 'important');
    return 'chat';
  }
  // whatever may be the application's own stays: a question, a code, a check for a person, "Are you sure?"
  const own = box.querySelector('input[type]:not([type="hidden"]):not([type="button"]):not([type="submit"]):not([type="text"]):not([type="search"]):not([type="checkbox"]), select, [required], [aria-required="true"], [aria-modal="true"], '
      + 'input[autocomplete="one-time-code"], iframe[src*="captcha" i], iframe[title*="captcha" i], iframe[src*="challenge" i], iframe[title*="challenge" i]') || box.matches('[aria-modal="true"]')
    || /\\b(submit|confirm|upload|sign in|log ?in|password|(verification|security) code|the code|(finish|complete|review) your|are you sure|applying for)\\b/i.test(box.innerText || '');
  if (chat && fixed(box) && !box.contains(e) && at.width < innerWidth * 0.6 && !own) {
    box.style.setProperty('display', 'none', 'important');
    return 'chat';
  }
  if (!fixed(box) || box.contains(e) || !/\\bcookies?\\b/i.test(box.innerText) || box.querySelector('textarea, select, input:not([type="checkbox"]):not([type="button"]):not([type="hidden"])')) return '';
  const words = (b) => (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
  const named = (rx) => [...box.querySelectorAll('button, a, [role="button"], input[type="button"]')].find((b) => b.offsetWidth && rx.test(words(b)));
  const b = named(/^(i )?(reject|decline|deny|refuse|do not accept)( all)?( cookies)?$|^(use |only )?(strictly )?(necessary|essential)( cookies)?( only)?$/i)
    || !/\\b(terms (of|and)|agreements?|arbitrat\\w*|waiv\\w*|class action|newsletters?|job alerts?|sms|(marketing|promotional|text) (e-?mails?|messages?|texts?|communications?|and (sms|text)))\\b/i.test(box.innerText)
      && named(/^(accept|allow)( all)?( cookies)?$|^(i )?(accept|agree)$|^(ok|okay|got it)$/i)
    || named(/^(close|dismiss|×|✕|x)$/i);
  if (b) b.click();
  return b ? words(b) : '';
}"""


def close_cover(page: Page, btn: dict) -> bool:
    try:
        said = page.evaluate(_COVER_JS, btn["id"])
        if said:
            page.wait_for_timeout(700)
            log.info("   网站的%s盖住了「%s」，关掉了（%s）", "聊天窗" if said == "chat" else " Cookie 提示", btn.get("text", "")[:20], said[:30])
            return True
    except PlaywrightError:
        return False
    return deny_usercentrics(page)


def settle(page: Page, ms: int = 2500) -> None:
    try:
        page.wait_for_load_state("domcontentloaded", timeout=20000)
    except PlaywrightError:
        pass
    page.wait_for_timeout(ms)


def resume_prefix(profile: dict) -> str:
    """What the names of all the applicant's resume files begin with, or "": nothing tells them apart from other files, which are left alone."""
    prefix = os.path.commonprefix([PurePath(str(v)).stem for r in profile["resumes"].values() for k, v in (r or {}).items() if v and k in ("pdf", "docx")])
    return prefix if len(prefix) >= 4 else ""


def until_visible(page: Page, what: str, ms: int) -> None:
    """Like settle(), but over as soon as `what` can be seen."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=20000)
        page.locator(what).first.wait_for(state="visible", timeout=ms)
        page.wait_for_timeout(300)  # the page still attaches its handlers
    except PlaywrightError:
        pass


# "I accept" under more than cookies: an agreement to arbitrate, a subscription. The text is that of the window the button is in, else of the
# smallest box around it that has any. One that speaks of cookies is the notice, however short: around it stands the whole page, with its "job alerts"
_MORE_THAN_COOKIES_JS = """(id) => {
  const btn = document.querySelector(`[data-ja-id="${id}"]`), said = (x) => (x.innerText || '').trim();
  let box = btn && btn.closest('[role="dialog"], [role="alertdialog"], dialog, [aria-modal="true"]');
  if (!box) for (box = btn; box && box !== document.body && (box === btn || box.parentElement !== document.body) && said(box).length < 80 && !/\\bcookies?\\b/i.test(said(box)); box = box.parentElement);
  return !!box && /\\b(arbitrat\\w*|waiv\\w*|class action|jury|indemnif\\w*|newsletters?|job alerts?|(marketing|promotional|text) (e-?mails?|messages?|texts?))\\b/i.test(box.innerText);
}"""


def dismiss_cookies(page: Page, snap: Snapshot) -> None:
    for b in snap.buttons:
        if _COOKIES.match(b["text"]):
            try:
                if page.evaluate(_MORE_THAN_COOKIES_JS, b["id"]):
                    log.info("   「%s」不只是 Cookie（有仲裁或订阅邮件的内容），没有点", b["text"][:20])
                    continue
                click_button(page, b)
                page.wait_for_timeout(500)
            except PlaywrightError:
                pass
            break
    deny_usercentrics(page)
    close_cookie_window(page)


_SAYS_YES = re.compile(r"(?i)\b(accept|agree|allow|consent|enable|ok|okay|got it)\b")
_ONLY_NEEDED = re.compile(r"(?i)\b(only|without|not|don.t|reject|decline|deny)\b|\b(accept|allow) (strictly )?(required|necessary|essential)( cookies)?\W*$")
_REFUSE_ALL = re.compile(r"^\s*(decline|reject) all( cookies)?\s*$", re.I)  # the flag apart: the browser knows no (?i)
# what lies over the page at five points: marked before the settings are opened, put away afterwards when it is new and theirs
_OVER_PAGE_JS = """(away) => {
  let left = 0;
  for (const [x, y] of [[.5, .5], [.25, .3], [.75, .3], [.25, .7], [.75, .7]]) {
    let top = null;
    for (let e = document.elementFromPoint(innerWidth * x, innerHeight * y); e && e !== document.body && e !== document.documentElement; e = e.parentElement)
      if (getComputedStyle(e).position === 'fixed' || e.matches('dialog')) top = e;
    if (!top) continue;
    if (!away) top.setAttribute('data-ja-over', '');
    else if (!top.hasAttribute('data-ja-over') && /truste|trustarc|\bcookies?\b/i.test(top.outerHTML.slice(0, 20000)) && !top.querySelector('input[type="text"], input[type="email"], input[type="file"], input[type="password"], textarea')) {
      left++;
      if (away === 'hide') top.style.setProperty('display', 'none', 'important');
    }
  }
  return left;
}"""


def _no_behind_settings(page: Page, more) -> bool:
    """Open TrustArc's settings and press "Decline All", on the page or in the frame it uses on other sites. Without one the settings
    are put away again, with nothing agreed to: left open they lie over a page whose narrow bar was in nobody's way."""
    page.evaluate(_OVER_PAGE_JS, "")
    more.click(timeout=3000)
    pressed = False
    for _ in range(8):
        page.wait_for_timeout(500)
        for where in [page, *(f for f in page.frames if f != page.main_frame)]:
            try:
                if where is not page and not re.search(r"(?i)truste|trustarc", f"{where.url} {where.frame_element().get_attribute('class')} {where.frame_element().get_attribute('id')}"):
                    continue
                no = where.locator("button.trustarc-declineall-btn:visible" if where is page else "a:visible, button:visible").filter(has_text=_REFUSE_ALL)
                if no.count():
                    no.first.click(timeout=2000)
                    pressed = True
                    break
            except PlaywrightError:
                continue  # a frame still loading
        if pressed:
            break
    page.wait_for_timeout(500 if pressed else 0)
    if page.evaluate(_OVER_PAGE_JS, "look"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        page.evaluate(_OVER_PAGE_JS, "hide")
    if not pressed:
        log.info("   Cookie 设置里没有“全部拒绝”，收起来了，什么都没同意")
    return pressed


_USERCENTRICS = ":is(#usercentrics-root, #usercentrics-cmp-ui)"
_MORE_CHOICES = re.compile(r"^\s*(more( (information|options|settings))?|((cookie|privacy) )?settings|customi[sz]e|manage (cookies|settings|options|preferences))\s*$", re.I)
_SAVE_CHOICES = re.compile(r"^\s*(save|confirm)( my)?( (services|settings|choices|selections?|preferences))?( (and|&) (close|exit))?\s*$", re.I)


# every switch of the window, also one that is folded away or a plain check box: saved with it on, it is agreed to all the same
_SWITCHES_JS = """() => {
  const all = (root) => [...root.querySelectorAll('*')].flatMap((e) => e.shadowRoot ? [e, ...all(e.shadowRoot)] : [e]);
  return [...document.querySelectorAll('#usercentrics-root, #usercentrics-cmp-ui')].flatMap((h) => h.shadowRoot ? all(h.shadowRoot) : all(h))
    .filter((e) => e.matches('[role="switch"], [role="checkbox"], input[type="checkbox"]')).map((e, i) => {
      e.setAttribute('data-ja-switch', i);
      const by = e.getAttribute('aria-labelledby'), l = by && e.getRootNode().getElementById && e.getRootNode().getElementById(by.split(' ')[0]);
      return { i, on: e.matches('input') ? e.checked : e.getAttribute('aria-checked') === 'true', fixed: !!e.disabled || e.getAttribute('aria-disabled') === 'true',
               said: [e.getAttribute('aria-label'), l && l.textContent, (e.closest('label') || e).textContent].filter(Boolean).join(' ').slice(0, 300) }; }); }"""
_SWITCHED_ON_IS_NO = re.compile(r"(?i)\b(do not|don.t) (sell|share)\b|\bopt(ed)?[- ]?out\b")
_THEIRS_OVER_PAGE_JS = """(hide) => {
  const hosts = [...document.querySelectorAll('#usercentrics-root, #usercentrics-cmp-ui')];
  if (hide) hosts.forEach((h) => h.style.setProperty('display', 'none', 'important'));
  return [[.5, .5], [.25, .3], [.75, .3], [.25, .7], [.75, .7]].filter(([x, y]) => { const e = document.elementFromPoint(innerWidth * x, innerHeight * y); return hosts.some((h) => h === e || h.contains(e)); }).length; }"""


def _nothing_optional_on(page: Page) -> bool:
    """Switch off what isn't needed, one after the other, each waited for. False when one stays on, or no switch is there to go by."""
    wrong = lambda: [s["i"] for s in page.evaluate(_SWITCHES_JS) if not s["fixed"] and s["on"] != bool(_SWITCHED_ON_IS_NO.search(s["said"]))]  # noqa: E731
    if not page.evaluate(_SWITCHES_JS):
        return False
    for _ in range(12):
        if not (left := wrong()):
            return True
        page.locator(f'{_USERCENTRICS} [data-ja-switch="{left[0]}"]').first.evaluate("e => e.click()", timeout=2000)
        for _ in range(10):
            page.wait_for_timeout(150)
            if left[0] not in wrong():
                break
        else:
            return False
    return not wrong()


def _only_what_is_needed(page: Page, more) -> bool:
    """Mercedes-Benz offers "More" and "Accept All", nothing else, over the whole page. Behind "More" stands "Save
    Services" with only the necessary ones on: whatever else is on goes off first, and with anything left on nothing is saved. A window that
    came of it over a page which was free before (a narrow bar) is put away, with nothing agreed to."""
    before, done = page.evaluate(_THEIRS_OVER_PAGE_JS, False), False
    try:
        done = _say_no_behind(page, more)
    finally:
        if not done:
            log.info("   Cookie 设置里没有能拒绝的，什么都没同意")
            page.wait_for_timeout(300)
            if not before or page.evaluate(_THEIRS_OVER_PAGE_JS, False) > before:
                page.evaluate(_THEIRS_OVER_PAGE_JS, True)
    return done


def _say_no_behind(page: Page, more) -> bool:
    more.click(timeout=3000)
    seen = lambda rx: page.locator(f"{_USERCENTRICS} button:visible").filter(has_text=rx)  # noqa: E731
    no, save = seen(re.compile(r"^\s*(deny|reject|decline)( all)?\s*$", re.I)), seen(_SAVE_CHOICES)
    try:
        no.or_(save).first.wait_for(timeout=6000)  # it fetches its list first
    except PlaywrightError:
        pass
    if not no.count() and save.count() and _nothing_optional_on(page):
        no = save
    if no.count():
        no.first.click(timeout=3000)
        page.wait_for_timeout(500)
        return True
    back = page.locator(f'{_USERCENTRICS} [data-testid="uc-close-button"]:visible')
    if back.count():
        back.first.click(timeout=2000)
    return False


def deny_usercentrics(page: Page) -> bool:
    """An employer: Usercentrics lays its cookie window over the page some seconds after it has loaded, from inside a
    shadow root, where the page reader doesn't look. For visitors from the U.S. it may have nothing to refuse, only "OK". True if a window was closed."""
    try:
        for words in (r"(deny|reject|decline)( all)?", "ok"):
            b = page.locator(f"{_USERCENTRICS} button:visible").filter(has_text=re.compile(rf"^\s*{words}\s*$", re.I))
            if b.count():
                b.first.click(timeout=3000)
                page.wait_for_timeout(500)
                return True
        more = page.locator(f"{_USERCENTRICS} button:visible").filter(has_text=_MORE_CHOICES)
        if more.count() and page.evaluate("() => { const e = document.documentElement, first = !e.hasAttribute('data-ja-uc'); e.setAttribute('data-ja-uc', ''); return first; }"):  # once on a page
            return _only_what_is_needed(page, more.first)
        # TrustArc does the same, with a dark layer over the page. No, else its
        # "Close". Theirs shows neither: the × there is "accept all", and no is said behind "Cookies Settings"
        for b in (page.locator(f"#truste-consent-track #truste-consent-{x}:visible") for x in ("reject-all", "required", "close")):
            if b.count():
                said = " ".join(" ".join((b.first.inner_text(timeout=1000), *(b.first.get_attribute(x) or "" for x in ("aria-label", "title")))).split())
                if _SAYS_YES.search(said) and not _ONLY_NEEDED.search(said):
                    continue  # each site words them itself: "Accept and close" on the ×
                b.first.click(timeout=3000)
                page.wait_for_timeout(500)
                return True
        more = page.locator("#truste-consent-track:visible #truste-show-consent:visible")
        if more.count() and page.evaluate("() => { const e = document.documentElement, first = !e.hasAttribute('data-ja-truste'); e.setAttribute('data-ja-truste', ''); return first; }"):  # once on a page
            return _no_behind_settings(page, more.first)
    except PlaywrightError as e:
        log.info("   Cookie 窗口没关掉：%s", str(e).splitlines()[0][:120])
    return False


# The window with a site's cookie categories. It says what it is in its heading and has a box or switch per category; a
# form that merely mentions cookies does not.
_COOKIE_WINDOW_JS = """(press) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                       return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const words = (e) => (e.getAttribute('aria-label') || e.innerText || e.title || '').replace(/\\s+/g, ' ').trim();
  for (const d of document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog[open]')) {
    if (!vis(d)) continue;
    const by = (d.getAttribute('aria-labelledby') || '').split(/\\s+/).map((i) => i && document.getElementById(i)).find(Boolean);
    const head = [by, ...d.querySelectorAll('h1, h2, h3, [role="heading"]')].filter(Boolean).map((e) => e.innerText || '');
    const title = [d.getAttribute('aria-label') || '', ...head].find((t) => /\\bcookies?\\b|privacy preference/i.test(t));
    const boxes = [...d.querySelectorAll('input[type="checkbox"], [role="switch"], [role="checkbox"]')];
    if (!title || !boxes.length || d.querySelector('input[type="text"], input[type="email"], input[type="file"], textarea')) continue;
    if (d.querySelector('[test-id^="client-privacy-policy-modal"]')) continue;  // Dayforce: closing it leaves the application
    if (!press) return title.trim();
    const on = boxes.some((b) => !b.disabled && b.getAttribute('aria-disabled') !== 'true' &&
                                 (b.checked || b.getAttribute('aria-checked') === 'true'));
    const buttons = [...d.querySelectorAll('button, [role="button"]')].filter((b) => vis(b) && !b.disabled);
    const named = (rx) => buttons.find((b) => rx.test(words(b)));
    const save = /^(save|save (my |and )?(preferences|settings|choices|close|exit)|confirm( my)? (choices|selection)s?|(reject|decline|deny)( all)?( cookies)?)$/i;
    const close = /^(close|dismiss|cancel|×|✕|x)$/i;
    const b = (press === 'save' && !on && named(save)) || named(close) || (!on && named(save));
    if (b) b.click();
    return b ? title.trim() : '';
  }
  return '';
}"""


def close_cookie_window(page: Page) -> bool:
    """Close the cookie settings if they are open over the page, with no optional category ticked by us. Dayforce opened
    them once instead of taking the banner's Accept: they
    hid Apply, and their boxes were read as the application form. True if a window was closed."""
    title = ""
    for press in ("save", "close"):
        try:
            title = page.evaluate(_COOKIE_WINDOW_JS, press)
            if not title:
                continue  # none is open, or it has no such button
            for _ in range(10):
                page.wait_for_timeout(300)
                if not page.evaluate(_COOKIE_WINDOW_JS, ""):
                    log.info("   关掉了网站的 Cookie 设置窗口（没有勾选任何可选 Cookie）")
                    return True
        except PlaywrightError:
            return False  # the page is changing; the next look decides
    if title:
        log.info("   网站的「%s」窗口点了也没关掉", title[:40])
    return False


# A dialog over the form asking to acknowledge the privacy statement.
# Ticking a required privacy acknowledgement is what the agent does in forms anyway; a dialog that also signs the user up
# for job-recommendation or marketing email is the user's call.
_PRIVACY_JS = """() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                       return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const boxes = document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog[open], ' +
                                          '[class*="modal" i], [class*="dialog" i]');
  for (const d of boxes) {
    const t = (d.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!vis(d) || t.length > 1500 || !/privacy (statement|policy|notice|agreement)|data privacy/i.test(t)) continue;
    const ok = [...d.querySelectorAll('button')].find((b) => /^(i )?(agree|accept)$/i.test((b.innerText || '').trim()));
    if (!ok) continue;
    if (/job (recommendation|alert)|marketing|newsletter|promotion|text message|\\bsms\\b|subscribe/i.test(t)) return 'declined';
    ok.click();
    return 'accepted';
  }
  return '';
}"""


def accept_privacy_notice(page: Page) -> bool:
    """Acknowledge a privacy-statement dialog covering the form. True if one was accepted; raises Blocked when the dialog
    also asks for job-alert / marketing consent."""
    try:
        result = page.evaluate(_PRIVACY_JS)
    except PlaywrightError:
        return False
    if result == "declined":
        raise Blocked("页面弹出同意框，里面还要同意订阅职位推荐 / 营销邮件，agent 不替你同意，请手动投")
    if result == "accepted":
        log.info("   确认了隐私声明弹窗（只是确认已阅读隐私声明）")
        page.wait_for_timeout(1000)
        return True
    return False


# the upload box of a dialog that is open right now (its input is hidden behind a button)
_DIALOG_FILE = ':is([role="dialog"], .modal):visible:has(button:visible) input[type="file"]'


def keep_posting(page: Page, ctx) -> None:
    """The posting as the employer's own page shows it today, without the application form: the caller's last check
    reads its hard requirements (找岗位/final_check.py), since the description on file can be cut short or outdated."""
    try:
        text = page.evaluate("""() => { let t = document.body.innerText;
          for (const f of document.querySelectorAll('form')) if (f.querySelectorAll('input, select, textarea').length > 3) t = t.replace(f.innerText, ' ');
          return t.trim().slice(0, 40000); }""")
    except PlaywrightError:
        return
    if len(text) > len(getattr(ctx, "posting", "") or ""):
        ctx.posting = text
        if pay := posted_pay(text):
            ctx.profile = {**ctx.profile, "posted_pay": pay}


def already_applied_reason(when: str) -> str:
    return f"已经申请过这个岗位{f'（{when}）' if when else ''}：招聘网站显示已申请，不用再投"


# what only an application form asks for
_APPLICANT = {"name": re.compile(r"(?i)\b(first|last|full|legal|given|family|your|middle)( legal)? name\b|^name$"),
              "email": re.compile(r"(?i)\be-?mail\b"), "phone": re.compile(r"(?i)\b(tele)?phone\b|\bmobile\b"),
              "resume": re.compile(r"(?i)\bresume\b|résumé|\bcv\b|curriculum"), "address": re.compile(r"(?i)\b(street|address line|zip|postal)\b")}


# the button of a box that sends alerts, not an application (ApplicantPro / Refer.io: "Send Me Jobs")
_ALERTS = re.compile(r"(?i)^(send me (jobs|(job )?alerts)|sign up for (job )?alerts|(create|get|email me)( a)? job alerts?)$")


def looks_like_application(fields: list[dict]) -> bool:
    """A newsletter or job-alert box asks for an email address and nothing else."""
    asks = {k for f in fields for k, rx in _APPLICANT.items() if rx.search(f.get("label") or "")}
    return len(asks) >= 2 or sum(bool(f.get("required")) for f in fields) >= 2


# nothing but the prompt: "Select Gender" and "Please select preferred shift" do say what is asked, and may stay blank
_PROMPT = re.compile(r"(?i)^\W*(please )?(click|select|choose|tap|pick)(\W+(here|on|to|one|an?|the|from|below|options?|view|see|list|drop-?down|menu|open|item|value|answer|choice|of|following|or|more|any))*\W*$")
# "May we contact this employer", "Current job": one per row, the last row empty; not a heading over several questions
_PER_ROW = re.compile(r"(?i)^\W*(may|can|do|does|did|are|is|was|were|have|has|will|would|could|i|current(ly)?|graduated?|present(ly)?)\b")


def _unread_questions(seen: list[dict]) -> list[str]:
    """On a system nobody wrote an adapter for, the words over a choice may not be its question: Graycor's five under one heading were all
    "PERSONAL INFORMATION" (Yes / No), Picus Capital's six lists "Click to view options". The planner left them empty,
    nothing called them required, and both checks passed a form that was half blank."""
    choices = list({(f["label"], f.get("nth", 0)): f for f in seen if f["kind"] in CHOICE_KINDS}.values())  # a page read twice: as it was left
    left = [f["label"] for f in choices if not f["value"] and (_PROMPT.match(f["label"]) or not f["label"].rstrip(" *:").endswith("?") and not _PER_ROW.match(f["label"])
            and {str(o).strip().lower()[:1] for o in f.get("options") or []} == {"y", "n"} and len(f["options"]) < 4 and sum(x["label"] == f["label"] for x in choices) > 1)]
    return [f"有 {len(left)} 道选择题读不出问的是什么（都写着「{'」「'.join(dict.fromkeys(left))[:120]}」），没有答"] if left else []


def home_page(url: str) -> bool:
    u = urlsplit(url)
    return u.path in ("", "/") and not u.query and not u.fragment


class Adapter:
    name = "generic"
    root: str | None = None
    may_have_sent = False  # a human check seen after Submit doesn't prove that nothing was sent
    person_submits = True  # in a window that comes forward the person presses Submit himself (runner._his_to_send)
    next_never_sends = False  # the button to the next page can't be the one that sends the application: that one is always called something else
    redraws_steps = False  # each step replaces the fields of the one before: wait for that before reading the next
    NEXT = re.compile(r"(?i)^(next|continue|save (and|&) continue|next step|proceed|continue (to|with) (apply|(the |your )?application))$")
    SUBMIT = re.compile(r"(?i)^(submit( (my |your )?application)?|send( my)? application|finish|complete application)$")
    APPLY = re.compile(r"(?i)^(apply|apply (now|online|here|today)|apply (for|to) (this |the )?(job|position|role|opening|opportunity)|"
                       r"i'?m interested|start (my |your |an )?application|apply manually|type it in myself)$")

    def start_url(self, row) -> str:
        return row["url"]

    def open(self, page: Page, row, ctx, snapshot) -> None:
        page.goto(self.start_url(row), wait_until="domcontentloaded", timeout=45000)
        settle(page)
        snap = snapshot(page, None)
        dismiss_cookies(page, snap)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        keep_posting(page, ctx)
        timing.mark("进申请入口")
        self.enter(page, snapshot)

    def after_check(self, page: Page, row, ctx, snapshot) -> None:
        """A person got past the site's human check: go on from the page behind it, without loading it anew."""
        keep_posting(page, ctx)
        if self.name == "generic":
            self.enter(page, snapshot)

    def has_form(self, snap: Snapshot) -> bool:
        """The application form is on the page. A company's own posting page has boxes too (search, site language, job
        alerts, a map switch): with an Apply button beside them they are not the form."""
        fields = [f for f in snap.fields if self.relevant(f)]
        if self.name != "generic":
            return any(f["kind"] != "file" for f in fields)
        return looks_like_application(fields) and not self._only_alerts(snap)

    def _only_alerts(self, snap: Snapshot) -> bool:
        return any(_ALERTS.match(caption(b)) for b in snap.buttons) and not self.submit_button(snap) and not self.next_button(snap)

    def enter(self, page: Page, snapshot) -> None:
        """From the posting to its form: press Apply (again in the menu it opens), closing a tour or survey laid over it.
        Stops at a form, a sign-in, a human check or a choice of how to apply; the runner reads what is there."""
        from .ats_adp import leave_to_the_applicant  # it builds on this module
        tried, waits, windows, again = set(), 0, 0, 1
        for _ in range(12):
            leave_to_the_applicant(page.url)  # an employer's own Apply can lead to ADP, where the next Apply sends the application
            if self.name == "generic" and detect_ats(page.url) in ADAPTERS:
                return  # a system with its own adapter, which knows its Apply button
            deny_usercentrics(page)
            if windows < 2 and close_cookie_window(page):
                windows += 1
                tried.clear()  # what was pressed with the window over it did not count
            snap = snapshot(page, None)
            if self.has_form(snap) or snap.captcha or page.locator('input[type="password"]:visible').count() \
                    or any(_GUEST.match(caption(b)) for b in snap.buttons):
                return
            extra = next((b for b in snap.buttons if b.get("overlay") and _CLOSE.match(b["text"]) and b["id"] not in tried), None)
            # a menu's "Apply Now" that only opens the search for jobs comes last
            btn = min((b for b in snap.buttons if not b.get("overlay") and self.APPLY.match(caption(b)) and b["id"] not in tried),
                      key=lambda b: bool(re.search(r"/search(-jobs|-results)?/?([?#]|$)", b.get("href") or "")), default=None)
            if extra or (btn and len(tried) < 6):
                tried.add((extra or btn)["id"])
                if not self._press(page, extra or btn, snap, snapshot, tried) and again and not extra:
                    again -= 1
                    tried.discard(btn["id"])  # the click went nowhere: look at the page again, then press once more
                continue
            if btn or tried or waits >= 3 or any(self.relevant(f) for f in snap.fields):
                return
            waits += 1  # UKG and Dayforce draw the posting a few seconds after the page has loaded
            page.wait_for_timeout(2000)

    def _press(self, page: Page, btn: dict, snap: Snapshot, snapshot, tried: set) -> bool:
        """Click and wait until something changes: another page, a new tab (opened here instead), a form or a menu.
        False if nothing did."""
        look = lambda s: ({b["id"] for b in s.buttons}, {f["id"] for f in s.fields})  # noqa: E731
        before, seen, tabs, failed = page.url, look(snap), [], ""
        keep = lambda tab: tabs.append(tab)  # noqa: E731 - Playwright can't take the bound method itself
        page.context.on("page", keep)
        try:
            try:
                click_button(page, btn)
            except PlaywrightError as e:
                if "intercepts pointer events" not in str(e) or page.url != before or btn.get("ui5"):
                    raise
                # a chat window lies over it. The page's own handler, then: opening the button's link leads to the search
                page.locator(f'[data-ja-id="{btn["id"]}"]').first.evaluate("e => e.click()")
            href = btn.get("href") or ""
            leaves = not btn.get("overlay") and href.startswith("http") and href.split("#")[0] != before.split("#")[0]
            for i in range(40 if leaves else 20):
                page.wait_for_timeout(500)
                if tabs or page.url != before or (now := look(snapshot(page, None)))[0] - seen[0] or now[1] != seen[1]:
                    break
                if i == 19 and leaves:  # An employer's page swallows a click that comes before its script is ready, and its link leads away
                    click_button(page, btn)
            else:
                failed = "页面没有变化"
        except PlaywrightError as e:
            if page.url == before:  # else the click worked and the next page is slow
                failed = str(e).splitlines()[0][:120]
        finally:
            page.context.remove_listener("page", keep)
        try:
            if tabs:
                settle(tabs[0], 1000)
                url = tabs[0].url
                for t in tabs:
                    t.close()
                if url.startswith("http"):
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
            elif failed and not btn.get("overlay"):
                href = btn.get("href") or ""
                log.info("   点「%s」没有打开申请表：%s%s", btn["text"][:40], failed, "，改为直接打开它的链接" if href.startswith("http") else "")
                if href.startswith("http") and href.split("#")[0] != before.split("#")[0]:
                    page.goto(href, wait_until="domcontentloaded", timeout=45000)
                    if home_page(page.url) and not home_page(before):  # An employer: its Apply link only works when pressed on the posting
                        log.info("   直接打开被网站转到了首页，退回岗位页再点")
                        page.goto(before, wait_until="domcontentloaded", timeout=45000)
                        settle(page)
                        return False
        except PlaywrightError as e:
            log.info("   打开申请页出错：%s", str(e).splitlines()[0][:120])
        settle(page)
        return not failed or page.url != before

    def relevant(self, f: dict) -> bool:
        return not (self.name == "generic" and f.get("chrome"))

    def filled(self, f: dict) -> bool:
        """The adapter has filled this field itself (linked address boxes): still read and checked, not filled again."""
        return False

    def _entries(self, page: Page) -> dict[str, int]:
        """Entries per section: the highest "Work Experience N" / "Education N" among field labels (the first entry
        of a section may have no Delete button, so buttons alone undercount). Only sections present on the page."""
        from .forms import snapshot
        sections = page.evaluate(_ENTRIES_JS, None)  # also tags each section's Add button
        out = {k: 0 for k in sections}
        for f in snapshot(page, self.root).fields:
            m = re.match(r"(?i)^(work experience|education) (\d+) —", f.get("label") or "")
            if m:
                k = "work" if m.group(1).lower().startswith("work") else "edu"
                if k in out:
                    out[k] = max(out[k], int(m.group(2)))
        page.evaluate(_ENTRIES_JS, None)  # re-tag: the snapshot doesn't touch buttons, but keep tags fresh
        return out

    def prepare(self, page: Page, ctx) -> bool:
        """Get the page ready before its fields are read (e.g. add missing entries). True if the page changed."""
        self._people_wanted(page, ctx)
        changed = accept_privacy_notice(page) or self._upload_in_dialog(page, ctx) or self._resume_step(page, ctx)
        return (self.name == "generic" and self._employer_countries(page, ctx)) or changed

    def only_adds(self, page: Page) -> bool:
        """This page may have no box at all, only a button that adds entries: prepare() has work there too."""
        return False

    def _people_wanted(self, page: Page, ctx) -> None:
        """Paylocity's own data says on the first page whether a reference is required further on: 23 of the 52 forms waiting. There "Reference 1" may be a bare "Name" (Naples Soap, Prolific): the applicant's own went in, and only the
        last check refused it."""
        if self.name != "generic" or urlsplit(page.url).netloc != "recruiting.paylocity.com" or (getattr(ctx, "profile", None) or {}).get("references"):
            return
        if page.evaluate("() => !!(window.pageData && window.pageData.customJobApplication || {}).referencesRequired"):
            raise Blocked("这家必须填推荐人，资料里没有，请手动投")

    def _employer_countries(self, page: Page, ctx) -> bool:
        """Paylocity: each past employer's address starts as a U.S. one with a required county and state; for an employer
        abroad the country comes first, then the boxes are others."""
        from . import forms, resume_fill
        from ..resume import structured
        if not page.locator('input[id^="public-candidate-work-history-address-"][id$="-country"]').count():
            return False
        jobs, changed = (structured(dict(ctx.row).get("resume")) or {}).get("experience") or [], False
        for f in forms.snapshot(page, self.root).fields:
            m = re.match(r"^Work Experience (\d+) — Country$", f["label"])
            land = resume_fill.country(jobs[int(m[1]) - 1]) if m and int(m[1]) <= len(jobs) else None
            if land and forms.norm(str(f.get("value") or "")) != forms.norm(land):
                if forms.fill_field(page, f, land, lambda v: None):
                    # the page was still busy with the box before it and took no typing for 15 s: once more
                    page.wait_for_timeout(2000)
                    f = next((x for x in forms.snapshot(page, self.root).fields if x["label"] == f["label"]), f)
                    if err := forms.fill_field(page, f, land, lambda v: None):
                        raise Failed(f"「{f['label']}」没选上 {land}：{err}")
                page.wait_for_timeout(800)
                changed = True
        return changed

    def _resume_step(self, page: Page, ctx) -> bool:
        """Avature's first page only asks how to give the resume. Setting its hidden input does
        nothing: the site shows its Continue button after the file was chosen through the "From Device" button. Each employer
        words that button its own way ("Upload Resume" at several employers, "Upload file" at an employer), its mark is the same."""
        form, resume = page.locator("form#manualRegisterMethodsForm"), getattr(ctx, "resume_pdf", None)
        if self.name not in ("generic", "avature") or resume is None or not form.count() or getattr(ctx, "resume_step", False):
            return False
        ctx.resume_step = True
        before, go = page.url, form.locator("#uploadFileResume")
        try:
            with page.expect_file_chooser(timeout=8000) as chooser:
                page.locator('[data-registermethod="file"]').or_(page.get_by_text(re.compile(r"^\s*from device\s*$", re.I))) \
                    .locator("visible=true").first.click(timeout=5000)
            chooser.value.set_files(str(resume))
            page.wait_for_timeout(2500)
            with contextlib.suppress(PlaywrightError):  # An employer goes on by itself once it has the file: the button is gone under the click
                if page.url == before and go.is_visible():
                    go.click(timeout=5000)
            page.wait_for_url(lambda u: u != before, timeout=40000, wait_until="commit")
        except PlaywrightError as e:
            why = " ".join(form.locator(".errorMessage:visible").all_inner_texts())
            raise Failed(f"简历上传后没能进入下一步：{why or str(e).splitlines()[0][:120]}") from None
        settle(page, 3000)
        ctx.qa.append({"label": "From Device", "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0})
        log.info("   简历传上去了，网站进了下一步")
        return True

    def _upload_in_dialog(self, page: Page, ctx) -> bool:
        """Paylocity opens with "Apply with resume" laid over the form, and nothing under it can be clicked until the
        resume is uploaded there."""
        box, resume = page.locator(_DIALOG_FILE), getattr(ctx, "resume_pdf", None)
        if self.name != "generic" or resume is None or not box.count() or getattr(ctx, "dialog_upload", False):
            return False
        ctx.dialog_upload = True
        box.first.set_input_files(str(resume), timeout=15000)
        ctx.qa.append({"label": "弹窗：先上传简历", "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0})
        for _ in range(30):
            page.wait_for_timeout(1000)
            if not box.count():
                break
        page.wait_for_timeout(3000)  # the site fills the form from it: let that finish before typing
        log.info("   先在弹窗里上传了简历%s", "" if not box.count() else "，但弹窗没有关掉")
        return True

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """Problems that must be fixed before leaving this page (e.g. missing work-experience entries)."""
        # An employer's privacy dialog is hidden until the form is touched, then covers it: accept it and fill the page again
        return ["隐私声明弹窗挡住了表单，确认后重填这一页"] if accept_privacy_notice(page) else []

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """Last look at the final page before Submit; any problem stops the submission."""
        return _unread_questions(ctx.seen) if type(self) is Adapter else []

    def page_says_empty(self, page: Page) -> list[str]:
        """Required questions the site itself shows as unanswered, also those of a kind the program doesn't know."""
        return []

    def clear_way(self, page: Page, ctx) -> None:
        """Before each field: close whatever the last answer opened over the form (Dayforce asks about texts once the
        phone number is typed, and every field after it "timed out")."""

    def save(self, page: Page, ctx) -> None:
        """Right before Next: whatever the site wants pressed to keep what was typed (Dayforce's Update buttons)."""

    def leave_out_school(self, page: Page, errors: dict, ctx) -> int:
        """The number of the education entry taken off the form because its school can't be entered there, else 0."""
        return 0

    def more_files(self, page: Page):
        """The box that takes other files beside the resume, on this page, or None."""
        return None

    PAPERS = "Additional Documents"

    def paper_box(self, page: Page):
        """Where a paper the posting asks for goes (statement.py), on this page, or None: only where this system says whether it took the file.
        Elsewhere the last check decides about what the posting wants, as before."""
        return None

    def add_paper(self, page: Page, path: Path) -> None:
        """Upload it there. Failed unless the site has taken it and lists it."""
        raise Failed("这个系统还没有上传附加文件的办法")

    def has_paper(self, page: Page, path: Path) -> bool:
        """The site has taken a file of this name, and it is still in the list."""
        return False

    def resume_read(self, page: Page, first: int = 0) -> None:
        """Wait until the site has finished reading the uploaded resume: it types over the form when it is done. Lever still
        said "Analyzing resume..." when Humble's form had been filled and checked, and at an employer the e-mail became the
        resume's school address."""
        page.wait_for_timeout(first)
        end, busy = time.time() + RESUME_READ_SECONDS, False
        while page.evaluate(_READING_JS):
            if not busy:
                log.info("   网站在解析简历，等它完")
            busy = True
            if time.time() > end:
                raise Failed(f"网站解析简历超过 {RESUME_READ_SECONDS} 秒还没完，没有接着填")
            page.wait_for_timeout(1000)
        if busy:
            page.wait_for_timeout(1500)  # "Success!" shows just before the boxes change

    def printed(self, page: Page) -> str:
        """All the words on the page: what is agreed to may be printed far from any box."""
        return page.locator("body").inner_text(timeout=5000)

    def back_button(self, snap: Snapshot) -> dict | None:
        """The button to the previous step of a multi-page form (single-page forms have none)."""
        return None

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if not getattr(ctx, "guest_tried", False) and (b := next((b for b in snap.buttons if _GUEST.match(caption(b))), None)):
            ctx.guest_tried = True
            click_button(page, b)
            settle(page, 3000)
            return True
        if page.locator('input[type="password"]:visible').count() or (
                self.name == "generic" and re.search(r"(?i)/(auth|log-?in|sign-?in)/?$", urlsplit(page.url).path)
                and not any(self.relevant(f) for f in snap.fields)):  # ADP asks for a code by email or phone
            raise Blocked("需要登录/注册账号，这个网站暂不支持自动登录，请手动投")
        if type(self) is Adapter and self._only_alerts(snap) and (page.wait_for_timeout(3000) or self._only_alerts(snapshot(page, self.root))):  # its own buttons may be drawn later; Name, e-mail and resume went in there
            raise Blocked("页面上只有“订阅职位提醒”的框，没有申请表（申请要先收验证码或登录），请手动投")
        return False

    def next_button(self, snap: Snapshot) -> dict | None:
        return next((b for b in snap.buttons if self.NEXT.match(caption(b)) and not b.get("overlay")), None)

    def submit_button(self, snap: Snapshot) -> dict | None:
        return next((b for b in reversed(snap.buttons) if self.SUBMIT.match(caption(b)) and not b.get("overlay")), None)

    def is_success(self, snap: Snapshot) -> bool:
        return bool(_SUCCESS.search(snap.text) or re.search(r"(?i)/(confirmation|thanks|thank-you|success)\b", snap.url))

    def kept_back(self, snap: Snapshot | None, sent: list[str]) -> bool:
        """It is certain that the application is still here: nothing the page sent since the click can have been it."""
        return False

    def turned_away(self) -> str:
        """The site's server has answered that it did not take the application: what it said. "" when it took it or can't be told."""
        return ""

    def before_his_turn(self, page: Page) -> None:
        """The person is about to look at the form and press Submit himself: show what the site keeps folded away."""

    def given_back(self, page: Page, snap: Snapshot) -> str:
        """The person pressed Submit and the site returned the form: its own words for why. "" when it says nothing, or nothing that is known."""
        return ""

    def paste_resume(self, page: Page, text: str) -> bool:
        """The site's own way to give the resume as text instead of a file. True once it stands there."""
        return False

    def another_page(self, page: Page) -> bool:
        """After the click that was taken for Submit: the form went on to one more page, so nothing has been sent yet."""
        return False

    def finish_by_mail(self, page: Page, snap: Snapshot, ctx, since: datetime) -> bool:
        """After Submit: the site holds the application until a link it has just emailed is opened. True once that has been done."""
        return False

    def is_closed(self, snap: Snapshot) -> bool:
        return bool(_CLOSED.search(snap.text[:3000]) or _CLOSED_AT.search(urlsplit(snap.url or "").path))

    def assessment(self, page: Page) -> bool:
        """This step is an online test the applicant takes themselves, not a part of the form."""
        return False

    def already_applied(self, snap: Snapshot) -> str | None:
        """'You've already applied for this job' / 'You applied for this job on October 27, 2026' → the date, or ''."""
        m = _APPLIED.search(snap.text[:3000])
        return None if m is None else (m.group(1) or "")

    def waits_for_yes(self, page: Page) -> tuple[dict, str] | None:
        """An earlier application stands on the site and only wants a yes: the button, and the day it was made as the page writes it."""
        return None

    def say_yes(self) -> None:
        """The button of `waits_for_yes` is about to be pressed."""

    def email_code_needed(self, page: Page, snap: Snapshot) -> bool:
        return False

    def can_fill_email_code(self, page: Page, snap: Snapshot, before: frozenset[str] = frozenset()) -> bool:
        return False

    def recover(self, page: Page, snap: Snapshot) -> bool:
        """Handle a transient error page (e.g. "Something went wrong, refresh the page"). True if it reloaded."""
        if re.search(r"(?i)something went wrong", snap.text) and re.search(r"(?i)refresh the page|try again", snap.text):
            page.reload(wait_until="domcontentloaded")
            settle(page, 4000)
            return True
        return False

    def email_code(self, ctx, since: datetime) -> str | None:
        return None


# Greenhouse blocks: count school--N / company…--N ids; with a kind, click that block's "Add another" button
# (the one inside the smallest container holding the block's first field).
_GH_BLOCKS_JS = """(add) => {
  const ids = Array.from(document.querySelectorAll('[id]')).map((e) => e.id);
  // employment ids are "company-name--0" on some boards and "company-name-0" on others
  const count = (re) => new Set(ids.filter((i) => re.test(i)).map((i) => i.match(/(\\d+)$/)[1])).size;
  const out = {edu: count(/^school--\\d+$/), work: count(/^(company|employer)[\\w-]*?-{1,2}\\d+$/)};
  if (!add) return out;
  const first = document.getElementById(add === 'edu' ? 'school--0' : ids.find((i) => /^(company|employer)[\\w-]*?-{1,2}0$/.test(i)));
  for (let a = first && first.parentElement; a; a = a.parentElement) {
    const btn = Array.from(a.querySelectorAll('button, a')).find((b) => /^\\+?\\s*add another/i.test((b.innerText || '').trim()));
    if (btn) { btn.click(); return true; }
  }
  return false;
}"""


# applications sent there never get a Greenhouse code
_NO_CODE_SITE = re.compile(r"(?i)^https://([\w-]+\.)*(ashbyhq\.com|myworkday(jobs|site)\.com|lever\.co|oraclecloud\.com)/")


@lru_cache(maxsize=512)
def _public_posting(url: str, company: str) -> tuple[str, str]:
    """Greenhouse's public list of postings: (board, title) of the one this address is about."""
    from .. import jd
    found = jd._greenhouse(url, company)
    return (found.via, found.title) if found else ("", "")


def _greenhouse_board(url: str, row: dict) -> str | None:
    """The employer's name on Greenhouse, for a posting known only by its own page's address. Asked before any page is opened, like for every other Greenhouse job; None unless number and title fit."""
    if (urlsplit(url).hostname or "").endswith("greenhouse.io"):
        return None
    try:
        via, title = _public_posting(url, row.get("company") or "")
    except Exception as e:  # no answer: the address we have is as good as before
        log.info("   没查到这个岗位在 Greenhouse 上的代号（%s），照原来的网址打开", type(e).__name__)
        return None
    ours, theirs = (set(re.findall(r"[a-z0-9]+", (t or "").lower())) for t in (row.get("title"), title))
    if not via.startswith("greenhouse:") or not ours or not theirs or not (ours <= theirs or theirs <= ours):
        return None
    return via.split(":", 1)[1]


class Greenhouse(Adapter):
    name = "greenhouse"
    emails_code = True  # after the click: the runner sends these one at a time
    root = "#application-form, form#application_form, form"
    SUBMIT = re.compile(r"(?i)^submit( (my |your )?application)?$")  # "Submit your application": an employer's own page, with a "Next" on its pictures

    def start_url(self, row) -> str:
        # The embed form never redirects; job-boards.greenhouse.io/{board}/jobs/{id} redirects to the company's
        # own careers site when the company has set one up, and that page hides the form in an iframe.
        url = row["url"]
        m = re.search(r"greenhouse\.io/([\w-]+)/jobs/(\d+)", url)
        if m and m.group(1) != "embed":
            board, jid = m.group(1), m.group(2)
        else:
            qs = dict(parse_qsl(urlsplit(url).query))
            jid = qs.get("gh_jid") or qs.get("token")
            via = json.loads(row["screen_json"] or "{}").get("jd_via", "")
            board = qs.get("for") or (via.split(":", 1)[1] if via.startswith("greenhouse:") else None) or \
                (qs.get("gh_jid") and _greenhouse_board(url, dict(row)))
        return f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={jid}" if board and jid else url

    def open(self, page: Page, row, ctx, snapshot) -> None:
        page.goto(self.start_url(row), wait_until="domcontentloaded", timeout=45000)
        settle(page)
        if not self._at_greenhouse(page):
            self._leave_company_site(page, row, ctx, snapshot)
        snap = snapshot(page, None)
        dismiss_cookies(page, snap)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        keep_posting(page, ctx)

    def _at_greenhouse(self, page: Page) -> bool:
        return (urlsplit(page.url).hostname or "").endswith("greenhouse.io")

    def _embedded(self, page: Page, seconds: int) -> bool:
        """The Greenhouse form in an iframe of the company's page: open the iframe itself."""
        for i in range(seconds):
            frame = next((f for f in page.frames if "greenhouse.io/embed/job_app" in f.url), None)
            if frame:
                page.goto(frame.url, wait_until="domcontentloaded", timeout=45000)
                settle(page)
                return True
            page.wait_for_timeout(1000)
        return False

    def is_success(self, snap: Snapshot) -> bool:
        """An employer's own page puts a bare "Thank you" where the form was."""
        return super().is_success(snap) or self.submit_button(snap) is None and not snap.errors and \
            not any(f["kind"] == "file" or re.search(r"(?i)\b(e-?mail|first name|last name|code)\b", f.get("label") or "") for f in snap.fields) and \
            bool(re.search(r"Applications beyond this limit will not be considered\.\s+Thank you\b(?!\W+(?i:for|but|however|your|this|we|please|unfortunately|sorry|something|an error)\b)", snap.text))

    def _leave_company_site(self, page: Page, row, ctx, snapshot) -> None:
        """From the company's own posting page to its Greenhouse form, when start_url() did not find the board. An employer's page
 has no iframe, only an Apply link and a newsletter box in the footer, whose Continue was pressed as if
        it were the form's Next."""
        if snapshot(page, None).captcha:
            return  # the runner stops there; the form is not opened some other way behind the site's back
        if self._embedded(page, 10):
            return
        snap = snapshot(page, None)
        if snap.captcha:  # it can come up seconds after the page
            return
        dismiss_cookies(page, snap)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        keep_posting(page, ctx)
        tried: set = set()
        for _ in range(2):
            snap = snapshot(page, None)
            send = self.submit_button(snap)
            if send and "application" in caption(send).lower() and any(f["kind"] == "file" for f in snap.fields) and looks_like_application(snap.fields):
                return  # the form is part of the posting; Apply only reloaded it, into "Content missing"
            btn = next((b for b in snap.buttons if not b.get("overlay") and self.APPLY.match(caption(b)) and b["id"] not in tried), None)
            if snap.captcha or not btn:
                break
            tried.add(btn["id"])
            self._press(page, btn, snap, snapshot, tried)
            if self._at_greenhouse(page) or self._embedded(page, 5):
                return
        snap = snapshot(page, None)
        if not snap.captcha and not looks_like_application(snap.fields):  # a newsletter box is not to be filled either
            if refused(page):  # An employer: its own site says "403 Forbidden"; not opened some other way
                raise Blocked("网站拒绝访问（不会尝试绕过），请手动投")
            if self._taken_down(row, snap):
                raise Skip("岗位已关闭或不再接受申请")
            raise Failed("公司网站上没找到 Greenhouse 申请表：没有内嵌的表，点申请按钮也没打开")

    @staticmethod
    def _taken_down(row, snap: Snapshot) -> bool:
        """The employer's page has no form and doesn't name the job either ("Whoops. Error loading this job posting", Jump Trading; "Looks like
        you got lost", an employer), and the employer's list on Greenhouse hasn't got it any more. Without that list's word it isn't called closed."""
        from .. import jd
        if norm(row["title"]) in norm(snap.text):
            return False
        try:
            return jd.greenhouse_gone(row["url"], row["company"])
        except Exception as e:  # no answer
            log.info("   没查到这个岗位还在不在 Greenhouse 的名单上（%s）", type(e).__name__)
            return False

    def prepare(self, page: Page, ctx) -> bool:
        """Education / employment blocks: "Add another" until every school and job on the resume has one."""
        changed, targets = False, resume_targets(ctx)
        for _ in range(8):
            counts = page.evaluate(_GH_BLOCKS_JS, None)
            short = [k for k, n in targets.items() if counts.get(k) and counts[k] < n]
            if not short or not page.evaluate(_GH_BLOCKS_JS, short[0]):
                break
            page.wait_for_timeout(1000)
            changed = True
        return changed

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        counts, targets = page.evaluate(_GH_BLOCKS_JS, None), resume_targets(ctx)
        names = {"work": "工作经历", "edu": "教育经历"}
        problems = [f"{names[k]}只有 {counts[k]} 段（简历上有 {n} 段）"
                    for k, n in targets.items() if counts.get(k) and counts[k] < n]
        # a section the block counter can't read: never submit unchecked
        problems += [f"页面上有{names[k]}栏，但程序认不出它的结构，无法确认填满"
                     for k in sections_on_page(snap) if targets.get(k) and not counts.get(k)]
        return problems + entry_problems(snap, ctx)

    def email_code_needed(self, page: Page, snap: Snapshot) -> bool:
        if any(f.get("codeField") for f in snap.fields):
            return True
        # Some split controls have no label. Still hand them over if the visible prompt asks for a code.
        return bool(re.search(r"(?i)\b(?:security|verification|one[ -]?time) code\b", snap.text))

    def can_fill_email_code(self, page: Page, snap: Snapshot, before: frozenset[str] = frozenset()) -> bool:
        site = urlsplit(snap.url)
        if snap.captcha or site.scheme != "https" or site.netloc not in {
            "job-boards.greenhouse.io", "boards.greenhouse.io", "job-boards.eu.greenhouse.io", "boards.eu.greenhouse.io"
        }:
            return False
        # This can be in the middle of a long page, outside the shortened snapshot. Greenhouse's
        # "confirm you're a human" prompt is still an emailed security code: read it from the applicant's
        # own mailbox and fill it, like an ordinary email verification code.
        # Only what the click brought up counts (`before`: the lines that were there already). An employer's posting speaks
        # of "robot teleoperation data", which was taken for "I'm not a robot".
        text = " ".join(line for line in page_lines(page) if line not in before)
        text = re.sub(r"(?i)this site is protected by (?:google )?recaptcha\b", "", text)
        if re.search(r"(?i)\b(?:captcha|recaptcha|robot|bot|real person|"
                     r"prove your humanity|unusual traffic|access denied|too many requests|"
                     r"(?:sign|log)[ -]?in code|reset (?:your )?password)\b", text):
            return False
        return bool(re.search(r"(?i)\b(?:(?:verify|confirm) (?:your |the )?e-?mail(?: address)?|"
                              r"e-?mail verification|(?:code|sent|emailed) [^.]{0,80}\be-?mail|"
                              r"(?:emailed|e-?mail) [^.]{0,60}\bcode|"
                              r"(?:confirm|verify) (?:that )?you(?:['’]re| are) (?:a )?human)\b", text))

    def _alone(self, ctx, since: datetime) -> bool:
        """No other application that could get a Greenhouse code was submitted around this one, so a code sent right
        after the click is this one's."""
        import sqlite3
        if ctx.db_path is None:
            return False
        around = (since - timedelta(seconds=30)).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
        try:
            with sqlite3.connect(f"file:{ctx.db_path}?mode=ro", uri=True) as db:
                others = db.execute("SELECT final_url FROM attempts WHERE status = 'submitting' AND job_id != ? AND at >= ?",
                                    (ctx.row["id"], around)).fetchall()
                return all(_NO_CODE_SITE.search(url or "") for (url,) in others)
        except sqlite3.Error:
            return False

    def board_name(self, row) -> str:
        """The employer's name as Greenhouse writes it in its emails: "Acme (University)", or "Forward" for
        an employer. "" when it can't be looked up."""
        try:
            board = dict(parse_qsl(urlsplit(self.start_url(row)).query)).get("for")
            if not board:
                return ""
            # no retries: the code is waiting, and the other checks work without this name
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}", timeout=5)
            return str(r.json().get("name") or "").strip() if r.ok else ""
        except Exception as e:  # only a second spelling: the name on our list is still tried
            log.info("   没查到 Greenhouse 上的公司名（%s）", type(e).__name__)
            return ""

    def email_code(self, ctx, since: datetime) -> str | None:
        from .. import code_access
        address = ctx.profile["contact"]["email"].strip().casefold()
        box = code_access.mailbox(address) or ctx.mailbox
        if box is None:
            raise Blocked("未设置验证码邮箱，可运行 jobagent setup-codes")
        if not address or box.address.strip().casefold() != address:
            raise Blocked("验证码邮箱和申请邮箱不一致")
        log.info("   等待本次申请的邮箱验证码，最多 1 分钟……")
        start = time.monotonic()
        board_name = self.board_name(ctx.row)
        left = max(30, CODE_TIMEOUT - int(time.monotonic() - start))
        try:
            return box.wait_for_application_code(ctx.row["company"], since, timeout=left, board_name=board_name,
                                                 alone=lambda: self._alone(ctx, since))
        except Exception:
            # An IMAP error may include server data. Do not include it in the application log.
            raise Blocked("读取验证码邮件失败，请用 jobagent check --mail 检查授权") from None


def no_current_job(row) -> bool:
    """The resume lists jobs and every one of them has ended."""
    from ..resume import structured
    kind = row["resume"] if row is not None and "resume" in row.keys() else None
    jobs = (structured(kind) or {}).get("experience") or []
    now = datetime.now().strftime("%Y-%m")
    return bool(jobs) and all(re.match(r"\d{4}-\d{2}", str(j.get("end") or "")) and str(j["end"])[:7] < now for j in jobs)


RESUME_READ_SECONDS = 60
_READING_JS = r"""() => Array.from(document.querySelectorAll('body *')).some((e) => {
  const own = Array.from(e.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').trim();
  if (!/^(we('|’)?re |we are )?(currently )?(analy[sz]ing|parsing|processing|reading|scanning|importing)( your| the)? (resume|r[eé]sum[eé]|cv)\b.{0,40}$/i.test(own)) return false;
  const r = e.getBoundingClientRect(), s = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.opacity !== '0';
})"""


class Lever(Adapter):
    name = "lever"
    root = "form"
    SUBMIT = re.compile(r"(?i)^submit( application)?$")

    def start_url(self, row) -> str:
        return normalize_url(row["url"]) + "/apply"

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        pick_lever_location(page, ctx.profile)
        self._clear_past_employer(page, snap, ctx)
        return super().check(page, snap, ctx)

    def _clear_past_employer(self, page: Page, snap: Snapshot, ctx) -> None:
        """Lever's resume parsing puts the latest employer into "Current company"; with no job held now, an optional box
        stays empty."""
        box = next((f for f in snap.fields if re.match(r"(?i)^current (company|employer)$", f.get("label") or "")), None)
        if not box or box.get("required") or not box.get("value") or not no_current_job(ctx.row):
            return
        page.locator(f'[data-ja-id="{box["id"]}"]').first.fill("", timeout=5000)
        log.info("   现在没有在职的工作，清空了「%s」", box["label"])


def pick_lever_location(page: Page, profile: dict) -> bool:
    """Lever's "Current location" keeps only a suggestion picked from its dropdown (the hidden selectedLocation);
    typed text alone was cleared, and an employer, Humble and Pattern failed on it five times. True if one was picked."""
    box, chosen = page.locator("#location-input"), page.locator("#selected-location")
    if not box.count() or not chosen.count() or chosen.first.input_value():
        return False
    a = profile["contact"]["address"]
    try:
        box.first.click()
        box.first.fill("")
        box.first.type(f"{a['city']}, {a['state']}", delay=40)
        hit = page.locator(".dropdown-location").filter(has_text=a["city"]).first
        hit.wait_for(state="visible", timeout=8000)
        hit.click()
        page.wait_for_timeout(500)
        return bool(chosen.first.input_value())
    except PlaywrightError:
        log.info("   Lever「Current location」没能从建议里选中")
        return False


class Ashby(Adapter):
    name = "ashby"
    root = "form, main"
    SUBMIT = re.compile(r"(?i)^submit( application)?$")

    def start_url(self, row) -> str:
        return normalize_url(row["url"]) + "/application"

    def relevant(self, f: dict) -> bool:
        # the "autofill from resume" drop zone at the top is not a form question. A required attachment is one, whatever
        # its name: Teza's "Your Research (project) proposal" was dropped here and the form passed for finished
        return f["kind"] != "file" or bool(f.get("required") or re.search(r"(?i)resume|cv|cover|transcript", f["label"]))


# Workday "My Experience": count "Work Experience N" / "Education N" entries per section and tag each section's
# Add / Add Another button with data-ja-add=work|edu. Walks the page in document order between section headings.
_ENTRIES_JS = """(deleteLast) => {
  const txt = (e) => (e.innerText || '').replace(/\\s+/g, ' ').trim();
  // forms.WORK_SECTION / EDU_SECTION, filled in below. "My Experience" is the page's title; Sysco's section has the same name and
  // numbers its entries "My Experience 1" (forms.work_section). Not seen as jobs, they were all entered a second time (2026-12-30)
  // The section's own heading is the last one before the first entry; with no entry yet, a second one with Add right under it
  const heads = Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, [role="heading"], button')), says = (e, re) => !!e && e.tagName !== 'BUTTON' && re.test(txt(e));
  const first = heads.findIndex((e) => says(e, /^my experience \\d+$/i)), named = heads.filter((e, i) => says(e, /^my experience$/i) && (first < 0 || i < first));
  const last = named[named.length - 1], under = heads[heads.indexOf(last) + 1];
  const own = first >= 0 ? last : named.length > 1 && under && under.tagName === 'BUTTON' && /^add$/i.test(txt(under)) ? last : null;
  const SECTION = {work: own ? /^my experience$/i : new RegExp(__WORK__, 'i'), edu: new RegExp(__EDU__, 'i')};
  // "Employment Details" can also head a few plain questions: a section only once it has an entry or an Add button
  const LOOSE = /\\bdetails?\\b/i, see = (k) => { out[k] = out[k] || 0; dels[k] = dels[k] || []; };
  const out = {}, dels = {}; let cur = null, curTag = null;
  document.querySelectorAll('[data-ja-add]').forEach((e) => e.removeAttribute('data-ja-add'));
  for (const el of document.querySelectorAll('h1, h2, h3, h4, h5, [role="heading"], button')) {
    const t = txt(el);
    if (el.tagName !== 'BUTTON') {
      const key = Object.keys(SECTION).find((k) => SECTION[k].test(t) && (k !== 'work' || !own || el === own));
      if (key) { cur = key; curTag = el.tagName; if (!LOOSE.test(t)) see(key); continue; }
      if (cur && el.tagName === curTag) cur = null;   // the next section started
      continue;
    }
    if (!cur) continue;
    if (/^delete$/i.test(t)) { see(cur); out[cur] += 1; dels[cur].push(el); }   // every entry has its own Delete button
    else if (/^add( another)?$/i.test(t) && !el.closest('[data-ja-add]')) { see(cur); el.setAttribute('data-ja-add', cur); }
  }
  if (deleteLast) {
    const list = dels[deleteLast] || [];
    if (!list.length) return false;
    list[list.length - 1].click();
    return true;
  }
  return out;
}""".replace("__WORK__", json.dumps(f"^{WORK_SECTION}$")).replace("__EDU__", json.dumps(f"^{EDU_SECTION}$"))

# The Delete button of the entry this box is in: going up from the box, the first that comes. Where several come at once none can be told
# to be its own. Returns whether it was pressed.
_DELETE_ITS_ENTRY_JS = """(box) => { for (let a = box.parentElement; a; a = a.parentElement) {
  const del = [...a.querySelectorAll('button')].filter((b) => /^delete$/i.test((b.innerText || '').trim()));
  if (del.length) return del.length === 1 && (del[0].click(), true); }
  return false; }"""

# The later of two "Language N" entries that name the same language: Penn State takes neither. An entry reaches up to where a second entry's heading would come in; where that
# is at once, no Delete can be told to be its own. Only the list called "Language" names it: two languages may well share a level.
# Returns how many entries there were when Delete was pressed, 0 when there was nothing to press.
_LANGUAGE_TWICE_JS = """() => {
  const txt = (e) => (e.innerText || '').replace(/\\s+/g, ' ').trim(), heads = [...document.querySelectorAll('h1, h2, h3, h4, h5, [role="heading"]')].filter((h) => /^languages? \\d+$/i.test(txt(h)));
  const called = (b, box) => { let p = b.parentElement; while (p !== box && !p.querySelector('label, legend')) p = p.parentElement; const l = p.querySelector('label, legend'); return l ? txt(l) : (b.getAttribute('aria-label') || '').split(' ')[0]; };
  const seen = new Set();
  for (const h of heads) {
    const alone = (e) => !heads.some((o) => o !== h && e.contains(o));
    let box = h.parentElement;
    if (!alone(box)) continue;
    const list = () => [...box.querySelectorAll('button[aria-haspopup="listbox"]')].find((b) => /^languages?\\W*$/i.test(called(b, box)));
    const del = () => [...box.querySelectorAll('button')].find((b) => /^delete$/i.test(txt(b)));
    while (box.parentElement && alone(box.parentElement) && !(list() && del())) box = box.parentElement;
    const name = list() ? txt(list()).toLowerCase() : '';
    if (!name || /^select one$/.test(name)) continue;
    if (seen.has(name) && del()) { del().click(); return heads.length; }
    seen.add(name);
  }
  return 0;
}"""

# Click the delete button next to every uploaded resume file (a name starting with `prefix`, the part all the
# applicant's resume file names share) that isn't the current one.
_REMOVE_OLD_RESUMES_JS = """([current, prefix]) => {
  const txt = (e) => (e.innerText || '').trim();
  let n = 0;
  for (const el of document.querySelectorAll('div, span, a, p')) {
    const t = txt(el);
    if (el.children.length || !t.toLowerCase().startsWith(prefix.toLowerCase()) || !/\\.(pdf|docx?)$/i.test(t)
        || t === current || /cover.?letter/i.test(t)) continue;
    let box = el;
    for (let d = 0; d < 6 && box; d++, box = box.parentElement) {
      const del = Array.from(box.querySelectorAll('button')).find((b) =>
        /delete|remove|trash/i.test((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('data-automation-id') || '') + ' ' + txt(b)));
      if (del) { del.click(); n += 1; break; }
    }
  }
  return n;
}"""


def resume_targets(ctx) -> dict[str, int]:
    """How many jobs / schools the resume lists (from config/resumes/<KIND>.yaml)."""
    from ..resume import structured
    data = structured(ctx.row["resume"]) or {}
    return {"work": len(data.get("experience") or []), "edu": sum(e.get("school") not in getattr(ctx, "unlisted", ()) for e in data.get("education") or [])}


OTHER_SCHOOL = re.compile(r"(?i)^education (\d+) — if (?:other|not listed)\b.{0,30}\b(?:school|institution|university)\b.{0,20}$")
# not its "School Type: University/College", which stood beside "Name of School"
EDU_SCHOOL = re.compile(r"(?i)^education (\d+) — (?:school or university|college/university(?:/school)?|school(?! type\b)|university|name of (?:the )?(?:school|university|college|institution))\b")


# the box for the name of a school the list lacks: "Education 2 — If Other School" (Delek), "If your school is not listed, please enter it"
_NAME_OF_OTHER = re.compile(r"(?i)^(?:education (?P<n>\d+) — )?(?=.*\bif\b)(?=.*\b(?:other|not (?:listed|found|shown|on the list)|unlisted)\b)(?=.*\b(?:school|institution|university|college)\b)(?!.*\b(?:high school|degree|major|field|program|employe[er]|reference|city|state|country|address|gpa|grades?|years?|dates?|type|credits?|explain|why|how|relative\w*|referr\w*|worked|district|fraternity|sorority|club|financial|attended other|website|phone)\b).{0,110}$")


def name_unlisted_school(page: Page, snap: Snapshot, ctx) -> bool:
    """The list has no such school and "Other" was picked: its name goes into the box for that. What was picked is known only once the list is
    filled, and the planner had left the box empty before. Only for the one school of the resume that no entry names."""
    from ..resume import structured
    from .forms import best_option, fill_field, is_unlisted_school, same_school
    empty = lambda f: re.fullmatch(r"(?i)\W*(n/?a|none|not applicable)?\W*", str(f.get("value") or ""))  # noqa: E731
    if not any(f["kind"] == "text" and empty(f) and _NAME_OF_OTHER.match(f.get("label") or "") for f in snap.fields):
        return False
    schools = [e["school"] for e in (structured(dict(ctx.row).get("resume")) or {}).get("education") or [] if e.get("school")]
    picked = [f for f in snap.fields if f["kind"] in ("combobox", "select") and re.match(
        r"(?i)^(education \d+ — )?(your |name of )?(the )?(school|university|college|institution)\b(?! (type|continent|country|state|city|location|address)\b)", f.get("label") or "")]
    left = [s for s in schools if not any(best_option(s, [f["value"]], fuzzy=False) or same_school(s, [f["value"]]) for f in picked if f.get("value") and not is_unlisted_school(f["value"]))]
    done = False
    for i, f in enumerate(snap.fields):
        if f["kind"] != "text" or not (m := _NAME_OF_OTHER.match(f.get("label") or "")):
            continue
        if not empty(f):
            left = [s for s in left if not same_school(s, [f["value"]])]
            continue
        above = [p for p in picked if p["label"].lower().startswith(f"education {m['n']} — ")] if m["n"] else [p for p in snap.fields[:i] if p in picked][-1:]
        if len(above) != 1 or not is_unlisted_school(above[0].get("value") or ""):
            continue
        own = schools[int(m["n"]) - 1] if m["n"] and 0 < int(m["n"]) <= len(schools) else ""
        name = own if own in left else left[0] if len(left) == 1 else ""
        if not name:
            continue
        err = fill_field(page, f, name, lambda v: None)
        ctx.qa.append({"label": f["label"], "kind": "text", "value": name, "basis": "resume", "error": err, "nth": f.get("nth", 0)})
        log.info("   「%s」写了列表里没有的那所学校", f["label"][:60])
        left = [s for s in left if s != name]
        done = True
    return done


def entry_dates_off(snap: Snapshot, ctx) -> list[str]:
    """Jobs whose start or end on the page is another month than the resume gives for the company shown in that row."""
    from ..resume import structured
    from .forms import _another_date
    name = lambda v: re.sub(r"\W+", " ", re.split(r"\s+[—-]\s+", str(v or ""))[0]).strip().casefold()  # noqa: E731
    rows, jobs = {}, {}
    for f in snap.fields:
        if m := re.match(r"(?i)^work experience (\d+) — (company|start date|end date)\W*$", f.get("label") or ""):
            rows.setdefault(m[1], {})[m[2].lower()] = f.get("value")
    for job in (structured(ctx.row["resume"]) or {}).get("experience") or []:
        jobs.setdefault(name(job.get("company")), []).append(job)
    off = []
    for n, row in rows.items():
        if len(mine := jobs.get(name(row.get("company")), [])) != 1:  # twice at one company: which of the two isn't known here
            continue
        for what, key, said in (("start date", "start", "开始"), ("end date", "end", "结束")):
            if _another_date(str(row.get(what) or ""), str(mine[0].get(key) or "")):
                off.append(f"第 {n} 段工作（{row['company']}）的{said}日期是 {row[what]}，简历上是 {mine[0][key]}")
    return off


def entry_problems(snap: Snapshot, ctx) -> list[str]:
    """Experience / education entries on any site: every resume school and job present (sites may re-sort them),
    and no entry with an empty school, degree, job title, company or start date."""
    from ..resume import structured
    from .forms import best_option, is_unlisted_school, same_school, unlisted_option
    from .resume_fill import home_country
    data = structured(ctx.row["resume"]) or {}
    bare = lambda v: re.sub(r"(?i)^the\s+", "", v or "").strip()  # noqa: E731
    problems, on_page = [], {"edu": [], "work": []}
    # An employer: a school its list doesn't have is written in "If other, enter School/Institution Name", list left alone
    written = {m[1]: bare(f.get("value")) for f in snap.fields if f.get("value") and (m := OTHER_SCHOOL.match(f.get("label") or ""))}
    for f in snap.fields:
        label = f.get("label") or ""
        if m := EDU_SCHOOL.match(label):
            on_page["edu"].append(bare(f.get("value")) or written.get(m[1], ""))
        elif re.match(r"(?i)^work experience \d+ — (company|company name|employer)\b", label):
            on_page["work"].append(bare(f.get("value")))
    others = sum(is_unlisted_school(v) for v in on_page["edu"])
    # a school the resume doesn't have: "AMBERTON UNIVERSITY", the first of a list read only in part, went unseen because the
    # "Others" beside it was taken for the missing one
    mine = data.get("education") or []
    for f in snap.fields:
        v = bare(f.get("value")) if isinstance(f.get("value"), str) else ""
        if v and mine and re.match(r"(?i)^education \d+ — ((school or university|college/university(/school)?|school|university)( name)?|name of (the )?(school|university|college|institution))\W*(\(.*)?$", f.get("label") or "") and not is_unlisted_school(v) \
                and not any(best_option(bare(e.get("school", "")), [v], fuzzy=False) or same_school(e.get("school", ""), [v])
                            or unlisted_option({"school_country": home_country(e)}, [v]) for e in mine):
            problems.append(f"教育经历里多了简历上没有的学校：{v}")
    for entry in data.get("education") or []:
        if entry.get("school") in getattr(ctx, "unlisted", ()):
            continue
        school, abroad = entry.get("school", ""), [v for v in on_page["edu"] if v and not is_unlisted_school(v)]
        if abroad and unlisted_option({"school_country": home_country(entry)}, abroad):
            continue  # "Other - United States of America"
        if on_page["edu"] and not (best_option(bare(school), [v for v in on_page["edu"] if v], fuzzy=False) or same_school(school, on_page["edu"])):
            if others:
                others -= 1  # "Other": the school isn't in this employer's list
            else:
                problems.append(f"教育经历里没有 {school}（页面上是：{'、'.join(v or '空' for v in on_page['edu'])}）")
    for job in (e.get("company", "") for e in data.get("experience") or []):
        first = re.split(r"\s+[—-]\s+", job)[0]
        if on_page["work"] and not any(best_option(first, [v], fuzzy=False) or best_option(job, [v], fuzzy=False)
                                       for v in on_page["work"] if v):
            problems.append(f"工作经历里没有 {job}（页面上是：{'、'.join(v or '空' for v in on_page['work'])}）")
    key = re.compile(r"(?i)^(work experience \d+|education \d+) — (job title|title|company|company name|from|"
                     r"start date year|school or university|school(?! type\b)|name of (the )?(school|university|college|institution)|degree(?! (received|conferred|awarded|date)\b))\b")  # L3Harris: the day it was conferred
    empty = [f["label"] for f in snap.fields if key.match(f.get("label") or "") and not f.get("value") and f["kind"] != "checkbox_single"  # "Degree in Progress"
             and not ((m := EDU_SCHOOL.match(f["label"])) and not f.get("required") and written.get(m[1]))]
    if empty:
        problems.append("这些经历字段是空的：" + "；".join(empty[:6]))
    return problems


_SECTION_LABELS = {
    "work": (re.compile(r"(?i)^(company( name)?|employer( name)?)$"), re.compile(r"(?i)^(job )?title$")),
    "edu": (re.compile(r"(?i)^(school( name)?|university|school or university)$"),),
}


def sections_on_page(snap: Snapshot) -> set[str]:
    """Experience / education sections the form shows, judged from field labels alone ("Company name" + "Title")."""
    bases = [re.sub(r"^.*—\s*", "", f.get("label") or "").strip() for f in snap.fields]
    return {k for k, pats in _SECTION_LABELS.items() if all(any(p.match(b) for b in bases) for p in pats)}


def norm_other(v: str) -> str:
    return re.sub(r"[^a-z]+", "", v.lower())




_ZONES = {"EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "UTC": 0, "GMT": 0}


def workday_down(text: str, now: datetime) -> float | None:
    """Seconds until Workday is back, from "Workday is performing planned maintenance during the following period: December 26,
    2026 at 1:00 AM CST - December 26, 2026 at 4:00 AM CST"; 30 minutes when it names no
    end. None: not down."""
    if not re.search(r"(?i)workday is (currently unavailable|performing (planned |scheduled )?maintenance)", text):
        return None
    if (m := re.search(r"-\s*(\w+ \d{1,2}, \d{4}) at (\d{1,2}:\d\d [AP]M) ([A-Z]{3})\b", text)) and m[3] in _ZONES:
        with contextlib.suppress(ValueError):
            end = datetime.strptime(f"{m[1]} {m[2]}", "%B %d, %Y %I:%M %p").replace(tzinfo=timezone(timedelta(hours=_ZONES[m[3]])))
            if 0 < (left := (end - now).total_seconds()) < 12 * 3600:
                return left + 180
    return 1800.0


# What Workday's registration page may ask of a password, and whether one meets it
_PASSWORD_NEEDS = (
    (re.compile(r"(?i)\b(?:minimum(?: length)?(?: of)?|at least|no (?:fewer|less) than)\W{0,2}(\d+)(?: or more)? characters\b"), lambda p, m: len(p) >= int(m[1])),
    (re.compile(r"(?i)\b(?:maximum(?: length)?(?: of)?|at most|no (?:more|longer) than)\W{0,2}(\d+) characters\b"), lambda p, m: int(m[1]) < 8 or len(p) <= int(m[1])),  # "no more than 2 characters in a row"
)


class Workday(Adapter):
    """Multi-step Workday flow: Apply → (sign in / create account) → steps with Save and Continue → Submit."""

    name = "workday"
    person_submits = False  # its check comes before the form; the window is behind by the time it is filled
    redraws_steps = True
    next_never_sends = True  # "Save and Continue" leads to the review at the latest, and only that has "Submit"
    root = '[data-automation-id="applyFlowPage"], main, body'
    SUBMIT = re.compile(r"(?i)^submit$")

    def assessment(self, page: Page) -> bool:
        """The step "Take Assessment". Read from the bar of steps, never from the job's title ("Risk Assessment Intern")."""
        try:
            step = page.evaluate("""() => { const e = document.querySelector('[data-automation-id="progressBarActiveStep"]'); return e ? e.innerText : ''; }""")
            # BrightView: a bar of dots without names. The step's own button says it
            if page.locator('[data-automation-id="inlineAssessmentButton"]').filter(visible=True).count():
                return True
            # by its words only where nothing else is asked: beside boxes to fill it is an offer, and behind "Thank you for applying" it comes after the application
            if page.get_by_role("button", name=re.compile(r"^\s*(take|start|begin) (the |your )?assessment( now)?\s*$", re.I)).filter(visible=True).count() \
                    and not page.locator('input, select, textarea, button[aria-haspopup="listbox"]').filter(visible=True).count() \
                    and not re.search(r"(?i)\b(optional|candidate home|my applications|thank you for (applying|your (application|interest))|application (has been |was )?(submitted|received))\b", page.inner_text("body")):
                return True
        except PlaywrightError:
            return False
        return bool(re.search(r"(?i)\bassessments?\b", step) and not re.search(r"(?i)disab|self[- ]?ident", step))

    def open(self, page: Page, row, ctx, snapshot) -> None:
        page.goto(row["url"], wait_until="domcontentloaded", timeout=45000)
        until_visible(page, '[data-automation-id="adventureButton"]', 3500)
        snap = snapshot(page, None)
        if snap.captcha and not snap.captcha_box:
            return self._at_the_door(ctx)
        self._go_in(page, ctx, snap, snapshot, row["url"])

    def after_check(self, page: Page, row, ctx, snapshot) -> None:
        self._go_in(page, ctx, snapshot(page, None), snapshot, row["url"])

    def _at_the_door(self, ctx) -> None:
        """A whole-page security check. With a window open the runner calls the person, who ticks the box there, and
        after_check goes on; otherwise the job stops. The program never touches the box."""
        if not getattr(ctx, "headed", False):
            raise Walled(WALL)

    def _go_in(self, page: Page, ctx, snap, snapshot, url: str) -> None:
        """From the job page into the application: Apply, then the way that reads the resume."""
        dismiss_cookies(page, snap)
        if self.is_closed(snap):
            raise Skip("岗位已关闭或不再接受申请")
        for n in range(16):  # the job page renders grey placeholders first
            now = snapshot(page, None)
            if now.captcha and not now.captcha_box and getattr(ctx, "person_checks", 0):  # passed a moment ago: it may flash by once more
                for _ in range(10):
                    page.wait_for_timeout(2000)
                    if not (now := snapshot(page, None)).captcha:
                        break
            if now.captcha and not now.captcha_box:  # the check can come seconds after the page: no second visit then
                return self._at_the_door(ctx)
            if n == 10:  # nothing but the top bar after 20 s: once more, like a person would
                if len(page.locator("body").inner_text(timeout=5000)) > 600:
                    break
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
            apply = page.locator('[data-automation-id="adventureButton"]').first
            if not apply.count():
                # an earlier attempt left a draft: the job page then offers "Continue Application" instead of Apply
                apply = page.locator('a:visible, button:visible').filter(
                    has_text=re.compile(r"^\s*continue application\s*$", re.IGNORECASE)).first  # no inline (?i): Playwright passes it to JS
            if apply.count() or self.already_applied(now) is not None:
                break
            page.wait_for_timeout(2000)
        keep_posting(page, ctx)
        if not apply.count():
            if (when := self.already_applied(snapshot(page, None))) is not None:
                raise Skip(already_applied_reason(when))
            if snapshot(page, None).captcha:
                return self._at_the_door(ctx)
            if (left := workday_down(page.locator("body").inner_text(timeout=5000), datetime.now().astimezone())) is not None:
                site_pace.rest(url, "Workday 官网写着在维护", left)  # not page.url: that is community.workday.com by now
                raise Failed("网站在维护，过几个小时程序自己再试")  # manager.after_maintenance
            raise Failed("Workday 页面上找不到 Apply 按钮")
        timing.mark("进申请入口")
        apply.click()
        until_visible(page, '[data-automation-id="autofillWithResume"]', 2500)
        for auto in ("autofillWithResume", "applyManually"):  # let Workday parse the resume, then correct it
            btn = page.locator(f'[data-automation-id="{auto}"]').first
            if btn.count() and btn.is_visible():
                btn.click()
                until_visible(page, '[data-automation-id="applyFlowPage"] :is(input, button), input[type="password"]', 2500)
                break

    def _targets(self, ctx) -> dict[str, int]:
        return resume_targets(ctx)

    def more_files(self, page: Page):
        """My Experience has one box for all files, and it takes several."""
        box = page.locator('[data-automation-id="applyFlowMyExpPage"] input[type="file"][multiple][data-automation-id="file-upload-input-ref"]')
        return box if box.count() == 1 else None

    def prepare(self, page: Page, ctx) -> bool:
        """My Experience: add Work Experience / Education entries until the resume's count, drop old resume files."""
        changed = self._remove_old_resumes(page, ctx)
        targets = self._targets(ctx)
        for _ in range(8):  # resume parsing can invent entries (e.g. a project read as a job): delete the extras
            entries = self._entries(page)
            extra = [k for k, n in targets.items() if n and entries.get(k, 0) > n]
            if not extra:
                break
            if not page.evaluate(_ENTRIES_JS, extra[0]):
                break
            page.wait_for_timeout(1500)
            changed = True
        for _ in range(8):
            entries = self._entries(page)
            short = [k for k, n in targets.items() if k in entries and entries[k] < n]
            if not short:
                break
            try:
                page.locator(f'[data-ja-add="{short[0]}"]').first.click(timeout=5000)
            except PlaywrightError:
                break
            page.wait_for_timeout(1500)
            changed = True
        for _ in range(3):
            if not (were := page.evaluate(_LANGUAGE_TWICE_JS)):
                break
            page.wait_for_timeout(1500)
            changed = True
            if page.get_by_role("heading", name=re.compile(r"^\s*languages? \d+\s*$", re.I)).count() >= were:
                log.info("   同一种语言有两条，后面那条没删掉")
                break
            log.info("   同一种语言有两条，删掉了后面那条")
        return changed

    def leave_out_school(self, page: Page, errors: dict, ctx) -> int:
        """As on SuccessFactors (Fluor): Jefferson Health's list has neither Nanjing University nor an "Other", and no entry goes without a school
. The last entry goes then, never the school the applicant is at; the resume file still says it."""
        from ..resume import structured
        from .resume_fill import home_country
        schools = (structured(ctx.row["resume"]) or {}).get("education") or []
        n = len(schools)
        if n < 2 or self._entries(page).get("edu") != n or self._targets(ctx)["edu"] != n:
            return 0
        name = schools[-1].get("school") or ""
        asked = next((key for key, said in errors.items() if f"：选不中 {name!r}（" in said and re.match(rf"(?i)education {n} — .*\b(school|university|college)\b", key[1] or "")), None)
        fields = forms.snapshot(page, self.root).fields
        box = next((f for f in fields if (f["kind"], f["label"], f.get("nth", 0)) == asked), None)
        if box is None:
            return 0
        if (told := next((s for s in self.printed(page).splitlines() if forms.says_what_to_pick(s)), "")):  # the list has an entry for it then, and the search was at fault
            log.info("   网页自己写了没有这所学校怎么办（%s），这一段不删", told.strip()[:120])
            return 0
        known = next((e for e in config.profile().get("education") or [] if e.get("school") == name), {})
        first = next((f for f in fields if f["label"] == re.sub(r"\d+", "1", box["label"], count=1)), None)  # where the school is that the applicant is at
        listed = next(iter(forms._pill_texts(page, first)[-1:]), "") if first else ""
        if not forms.prompt_lacks(page, box, [name, *(known.get("aliases") or [])], listed, home_country(known) or home_country(schools[-1]) or "") \
                or not page.locator(f'[data-ja-id="{box["id"]}"]').first.evaluate(_DELETE_ITS_ENTRY_JS):
            return 0
        for _ in range(40):  # up to 10 s: one that is still going would be added again
            page.wait_for_timeout(250)
            if (left := self._entries(page).get("edu")) != n:
                break
        if left != n - 1:
            log.info("   点了这一段的 Delete，还是 %s 段，没删成", left)
            return 0
        page.wait_for_timeout(500)
        ctx.unlisted.add(name)
        log.info("   学校列表里没有「%s」，也没有“其他”，这一段填不了，删掉（简历上有）", name)
        return n

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        problems = []
        entries, targets = self._entries(page), self._targets(ctx)
        names = {"work": "工作经历", "edu": "教育经历"}
        ctx.sections = getattr(ctx, "sections", set()) | set(entries)  # of this job: the adapter serves them all
        for k, n in targets.items():
            if k in entries and entries[k] < n:
                problems.append(f"{names[k]}只有 {entries[k]} 段（简历上有 {n} 段）")
        return problems + entry_problems(snap, ctx)

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """Review page: every resume job and school must appear (when the form has those sections at all)."""
        text = page.locator("body").inner_text()
        targets, problems = self._targets(ctx), []
        for key, section, name in (("work", work_section(text), "Work Experience"), ("edu", EDU_SECTION, "Education")):
            n = targets.get(key, 0)
            if not n or not re.search(rf"(?im)^\s*{section}\s*$", text):
                continue  # this form has no such section
            got = len(set(re.findall(rf"(?im)^\s*{section} (\d+)\s*$", text)))
            if not got and key not in getattr(ctx, "sections", ()) and all(re.search(r"(?i)details?", h) for h in re.findall(rf"(?im)^\s*({section})\s*$", text)):
                continue  # "Employment Details" over a few plain questions, not the resume's jobs
            if got < n:
                problems.append(f"Review 页上{name}只有 {got} 段（简历上有 {n} 段）")
        if re.search(r"(?im)^\s*resume(\s*/\s*cv)?( (and|&|or) cover letter)?\s*\n+\s*no response\s*$", text) and not (
                (pdf := getattr(ctx, "resume_pdf", None)) and PurePath(pdf).name in text):  # it may stand in a box of its own
            problems.append("Review 页上没有简历文件（Resume/CV 是空的）")
        return problems

    def back_button(self, snap: Snapshot) -> dict | None:
        return next((b for b in snap.buttons if re.match(r"(?i)^(back|previous)$", b["text"])), None)

    def _remove_old_resumes(self, page: Page, ctx) -> bool:
        """Drafts keep earlier uploads; leave only the current resume file attached."""
        from ..resume import known, source
        if not (prefix := resume_prefix(ctx.profile)):
            return False
        try:
            current = source(known(ctx.row["resume"])).name
            n = page.evaluate(_REMOVE_OLD_RESUMES_JS, [current, prefix])
        except PlaywrightError:
            return False
        if n:
            log.info("   删掉了草稿里 %d 份旧简历", n)
            page.wait_for_timeout(1500)
        return bool(n)

    def relevant(self, f: dict) -> bool:
        # page-header widgets (site search, language and settings menus) aren't application questions
        return not re.search(r"(?i)^search|skip to main content", f.get("label", ""))

    def _auth_page(self, page: Page) -> bool:
        return page.locator('input[type="password"]:visible, [data-automation-id="password"]:visible, '
                            '[data-automation-id="signInSubmitButton"]:visible, '
                            '[data-automation-id="createAccountSubmitButton"]:visible, '
                            'button:has-text("Sign in with email"):visible').count() > 0

    _NEEDS_VERIFY = re.compile(r"(?i)verify your (email|account)|verification (email|link)|activate your account|"
                               r"check your email|confirm your email|(is|has) not (yet )?(been )?(verified|activated)|"
                               r"resend (account )?verification")
    _EXISTS = re.compile(r"(?i)already (exists|in use|registered|associated)|account with this email|already have an account")

    def _visible(self, page: Page, auto: str):
        loc = page.locator(f'[data-automation-id="{auto}"]:visible').first
        return loc if loc.count() else None

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        """Sign in; if there's no account, create one; whenever Workday asks to verify the email address,
        open the activation link from that company's email, then sign in again and carry on with the application."""
        if not self._auth_page(page):
            if any(f.get("secret") for f in snap.fields):  # the sign-in page is being drawn anew: "Password" was asked as a question
                page.wait_for_timeout(1000)
                return True
            return False
        if ctx.mode != "submit" and not ctx.accounts_in_dry_run:
            raise Blocked("试运行停在 Workday 登录/注册页（试运行默认不登录、不注册账号）")
        if ctx.credentials is None:
            raise Blocked("Workday 需要账号：credentials.txt 里没有找到 email / password")
        email_addr, password = ctx.credentials
        if email_addr.lower() != str(ctx.profile["contact"]["email"]).strip().lower():
            # the account address is what the employer answers to
            raise Blocked("credentials.txt 里的邮箱和资料里的申请邮箱不一样，没有登录或注册：请本人把 credentials.txt 改成现在的邮箱")
        site = self._site(page)
        password = accounts.password_at(site, password)
        ctx.workday_auth_attempts += 1
        if ctx.workday_auth_attempts > 6:
            accounts.settled(site, got_in=False)
            raise Blocked("Workday 登录/注册多次没有成功（密码可能不符合该公司要求），请手动投")

        def fill(auto, value):
            if (loc := self._visible(page, auto)):
                try:
                    loc.fill(value)
                except PlaywrightError:  # its text can quote what was being typed: never let it out
                    raise PlaywrightError(f"Workday 登录 / 注册页的输入框（{auto}）填不进去") from None

        def press(auto):
            page.locator(f'[data-automation-id="{auto}"]').first.click(force=True)
            inside = page.locator('[data-automation-id="applyFlowPage"] :is(input, button):visible, [data-automation-id="errorMessage"]:visible')
            for _ in range(35):  # over once the form, or what is wrong with the login, can be seen
                page.wait_for_timeout(100)
                try:
                    if inside.count() and (not self._auth_page(page) or page.locator('[data-automation-id="errorMessage"]:visible').count()):
                        break
                except PlaywrightError:  # between two pages
                    continue
            settle(page, 400)

        def body() -> str:
            return page.locator("body").inner_text()[:4000]

        if (btn := page.locator('button:has-text("Sign in with email"):visible').first).count():
            btn.click()  # newer tenants show Apple / Google / email choices first
            settle(page, 1500)

        # 1) Sign in first: the account may already exist on this company's Workday.
        if not ctx.workday_signin_tried and self._visible(page, "createAccountSubmitButton") and self._visible(page, "signInLink"):
            self._visible(page, "signInLink").click()
            settle(page, 1500)
        if self._visible(page, "signInSubmitButton"):
            ctx.workday_signin_tried = True
            fill("email", email_addr)
            fill("password", password)
            press("signInSubmitButton")
            if not self._auth_page(page):
                accounts.settled(site)
                return True  # signed in
            if self._NEEDS_VERIFY.search(body()):
                self._verify_via_email(page, ctx, fresh=False)  # account made earlier, never activated
                return True
            if ctx.workday_account_created:
                return True  # just created and verified: let the next pass sign in again
            if (create := self._visible(page, "createAccountLink")):
                create.click()  # no account here yet
                settle(page, 1500)

        # 2) Create the account; Workday usually emails an activation link.
        if self._visible(page, "createAccountSubmitButton"):
            since = datetime.now(timezone.utc)
            fill("email", email_addr)
            # The page lists what a password needs. One that can't meet it is refused without an account being made, and the
            # page's own "Already have an account? Sign In" then read as "there is one": six rounds of signing in at an employer,
            # PIMCO, Citi and Blizzard, eight applications given up
            while said := self._password_refused(page, password):
                # not for good yet: an account from before the rule has the first one, and must not be shut out by one bad day of the site
                if not accounts.switch_password(site, password):
                    raise Blocked(accounts.bad_password(site, said, password))
                password = accounts.password_at(site, password)
            fill("password", password)
            fill("verifyPassword", password)
            box = page.locator('[data-automation-id="createAccountCheckbox"]').first
            if box.count() and not box.is_checked():
                box.check(force=True)
            press("createAccountSubmitButton")
            ctx.workday_account_created = True
            for _ in range(8):  # some tenants sign the new account straight in, a few seconds later
                if not self._auth_page(page):
                    accounts.settled(site)
                    return True
                text = body()
                if self._EXISTS.search(text) or self._NEEDS_VERIFY.search(text):
                    break
                page.wait_for_timeout(2000)
            if self._EXISTS.search(text):
                if (link := self._visible(page, "signInLink")):
                    link.click()
                    settle(page, 1500)
                return True
            self._verify_via_email(page, ctx, fresh=True, since=since)
            accounts.settled(site)
        return True

    @staticmethod
    def _site(page: Page) -> accounts.Site:
        """Where one account counts: the employer's own address, or its part of the address many share (wd12.myworkdaysite.com)."""
        url = urlsplit(page.url)
        shared = re.search(r"/recruiting/([^/?#]+)/", url.path) if (url.hostname or "").endswith("myworkdaysite.com") else None
        name = shared[1] if shared else (url.hostname or "").split(".")[0]
        return accounts.Site(name=f"Workday（{name}）", key=f"workday:{url.hostname}{'/' + shared[1] if shared else ''}")

    @staticmethod
    def _password_refused(page: Page, password: str) -> str:
        """The first of the page's "Password Requirements" that this password can't meet, or ""."""
        rules, text = page.locator('[data-automation-id="passwordRulesList"]:visible').first, ""
        with contextlib.suppress(PlaywrightError):  # drawn anew while it is read: as if there were none
            text = " ".join(rules.inner_text(timeout=2000).split()) if rules.count() else ""
        return next((m[0] for rule, met in _PASSWORD_NEEDS for m in rule.finditer(text) if not met(password, m)), "")

    def _verify_via_email(self, page: Page, ctx, fresh: bool, since: datetime | None = None) -> None:
        """Open the /activate/ link Workday emailed for this site, then come back to the sign-in page."""
        if ctx.mailbox is None:
            from .. import code_access
            ctx.mailbox = code_access.activation_mailbox(ctx.credentials[0])  # the account's own address
        if ctx.mailbox is None:
            raise Blocked("Workday 账号需要激活，程序读不到激活邮件：请本人打开邮件里的激活链接，再重新投；"
                          "或运行 jobagent setup-codes 并打开 settings.yaml 的 inbox.open_activation_links")
        host = urlsplit(page.url).netloc
        tenant = host.split(".")[0]
        # Activation links are valid for 24 h, so an account created on an earlier run can use an older email.
        day_ago = datetime.now(timezone.utc) - timedelta(hours=23)
        # many employers share wd12.myworkdaysite.com: there the link has to name this one as well
        shared = re.search(r"/recruiting/([^/?#]+)/", urlsplit(page.url).path) if host.endswith("myworkdaysite.com") else None
        own = rf"(?:[^\s\"'<>]*?/)?recruiting/{re.escape(shared[1])}/" if shared else ""
        pattern = re.compile(rf"(https://{re.escape(host)}/{own}(?:[^\s\"'<>]*?/)?activate/[^\s\"'<>]+)")
        log.info("   Workday（%s）需要验证邮箱，等待验证邮件……", tenant)
        # usually <tenant>@otp.workday.com, but an employer sends from an employer-Workday-DoNotReply@roche.com (its email came
        # in 13 s after the account was made, and was never looked at). The link pattern pins this site anyway.
        # An employer's came from CrewCentral_noreply@vanguardhr.com, which a search for "vanguard" doesn't find: so any
        # email that names this site's address is looked at.
        sender = "workday"
        link = None
        if fresh and since:  # a new account: wait for its own email first
            link = ctx.mailbox.wait_for(sender, pattern, since, timeout=110, naming=host)  # they come within seconds; the one of an employer whose never came cost 4 1/2 minutes
        # "already registered but never activated" also lands here: use the newest activation email from today
        link = link or ctx.mailbox.wait_for(sender, pattern, day_ago, timeout=10 if fresh else 100, naming=host) or \
            ctx.mailbox.wait_for(shared[1] if shared else tenant, pattern, day_ago, timeout=10)
        if not link:
            raise Blocked(f"Workday（{tenant}）的账号验证邮件几分钟内都没收到，请手动验证后再投")
        page.goto(htmllib.unescape(link), wait_until="domcontentloaded", timeout=45000)
        settle(page, 4000)
        ctx.workday_verified = True
        # The link redirects back to the application; Workday then asks to sign in with the now-active account.
        if (sign_in := self._visible(page, "signInLink")):
            sign_in.click()
            settle(page, 1500)

    def next_button(self, snap: Snapshot) -> dict | None:
        return next((b for b in snap.buttons if b.get("auto") == "pageFooterNextButton" and not self.SUBMIT.match(b["text"])), None) \
            or super().next_button(snap)

    def submit_button(self, snap: Snapshot) -> dict | None:
        return next((b for b in snap.buttons if b.get("auto") == "pageFooterNextButton" and self.SUBMIT.match(b["text"])), None)

    def is_success(self, snap: Snapshot) -> bool:
        """An employer says only "Thank you for submitting your application", an employer "Congratulations! Thank you for
        your interest. Our team looks forward to reviewing your qualifications": that window's title is Workday's, the words under it are the employer's
        own. Words like that can also stand on
        a page of the form, so they count when nothing is left to send there. Only the form's own button counts: behind
        that window Ace Hardware's list of 143 jobs has a "next" for its next page."""
        text = " ".join(snap.text.split())  # An employer: "You have successfully applied for this\n position.\xa0Thank\n you",
        return bool(re.search(r"(?i)application submitted|successfully (been )?submitted|thank(s| you) for applying|"  # "... has successfully been submitted"
                              r"(?:(?-i:\bYou)|(?<!\w )\byou) have successfully applied for this (job|position)\b", text)  # not "Once you have …"
                    or re.search(r"(?i)thank(s| you) for submitting your application\b|\bcongratulations!", text) and not snap.errors
                    and not any(b.get("auto") == "pageFooterNextButton" for b in snap.buttons))


# A dialog asking whether to get text messages: its words, and the button of the answer wanted once a choice is made
_SMS_JS = """(want) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const d = [...document.querySelectorAll('[role="dialog"]')].find((e) => vis(e) && /\\bsms\\b|text message/i.test(e.innerText || '') &&
                                                                          !e.querySelector('[test-id^="client-privacy-policy-modal"]'));
  if (!d) return '';
  if (want === null) return (d.innerText || '').replace(/\\s+/g, ' ').trim();
  const no = /do not|don.t|decline|\\bno\\b/i;
  const words = (e) => (e.innerText || '').trim();
  const choice = [...d.querySelectorAll('label')].filter((e) => words(e) && words(e).length < 90 && /consent|agree|receive|yes|no/i.test(words(e)))
    .find((e) => no.test(words(e)) !== want);
  if (!choice) return 'none';
  choice.click();
  return words(choice);
}"""
_FOR_ADS = re.compile(r"(?i)marketing|promotion|newsletter|job (alert|recommendation)s?|other (job|opportunit)")
_POLICY = '[test-id="client-privacy-policy-modal'
_DAYFORCE_POSTING = re.compile(r"/jobs/\d+/?$")  # the posting itself; the form is at …/apply/…, and what was sent ends at …/apply/success


PAPER_SECONDS = 40  # as long as the resume gets
# the files under an upload button of Ant Design, as the page lists them: the name is cut short on the screen only, its title has all of it
_LISTED_JS = """e => [...(e.closest('.ant-upload-wrapper') || e.closest('section') || e.parentElement).querySelectorAll('.ant-upload-list-item')].map((i) => {
  const n = i.querySelector('.ant-upload-list-item-name'), c = ' ' + i.className + ' ';
  return {name: ((n && (n.getAttribute('title') || n.textContent)) || '').trim(), state: c.includes('-item-error ') ? 'error' : c.includes('-item-uploading ') ? 'uploading' : 'done'}; })"""
_UNLIST_JS = """(e, n) => { const i = (e.closest('.ant-upload-wrapper') || e.closest('section') || e.parentElement).querySelectorAll('.ant-upload-list-item')[n];
  const b = i && i.querySelector('.ant-upload-list-item-actions button, [test-id$="delete-icon-button"]'); if (b) b.click(); }"""


class Dayforce(Adapter):
    """jobs.dayforcehcm.com. One page of sections, each its own form with
    Update / Cancel; Next refuses while a section is open and unsaved. References open as an empty form with required
    boxes although none is asked for: Cancel folds it. Some employers ask about text messages in a dialog over it all."""
    HOST = "jobs.dayforcehcm.com"

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        """Security Benefit and ten others want a Dayforce account first, one for every employer there: a page with only
        "Sign In" and "Create one now.", then a site of its own whose buttons are drawn where no page program looks."""
        from . import accounts
        if self._on_posting(page.url) and not getattr(ctx, "submit_clicked", False) and self._begun(ctx):
            page.wait_for_timeout(3000)
            if not self._on_posting(page.url):
                return True  # the next step was only slow to come: read that page, not the posting
            raise Failed("表填到一半，网站退回了岗位介绍页；没有点过 Submit，没有交上去")
        here = accounts.Site("Dayforce", "dayforce", ("dayforcehcm.com",), create_link=re.compile(r"(?i)^\W*create one now\W*$"), accept_terms=self._account_terms,
                             kept_later=True)  # its button says "Next": whether that made the account is known when the way back to the job is open
        if (urlsplit(page.url).hostname or "") == "dfid.dayforcehcm.com":
            self._may_have_account(ctx, here)
            for _ in range(4):
                page.evaluate("""() => document.querySelectorAll('evr-button[label]').forEach((e) => { e.setAttribute('role', 'button'); e.setAttribute('aria-label', e.getAttribute('label')); })""")
                if accounts.handle(page, ctx, here):
                    return True
                page.wait_for_timeout(2000)  # still being drawn, or on its way back
                if (urlsplit(page.url).hostname or "") != "dfid.dayforcehcm.com":
                    return True
            raise Blocked("Dayforce 的账号页多了程序没见过的一步，没有往下填，请本人在网站上做完再投")  # never filled in as if it were the application
        if self._account_only(snap):
            page.wait_for_timeout(1500)
            if (sign_in := self._account_only(snapshot(page, self.root))) is None:
                return True  # it was still being drawn: look again
            self._may_have_account(ctx, here)
            accounts._click(page, page.locator(f'[data-ja-id="{sign_in["id"]}"]').first)
            return True
        if accounts._state(ctx, here).created:
            accounts.remember(here, ctx.credentials[0], "程序注册")
        return super().handle_auth(page, snap, ctx)

    @staticmethod
    def _begun(ctx) -> bool:
        """This job's form was open already: "Next" was pressed, or something in it is filled. LWCC's last page, Submit, was open and its box
        ticked when the site went back to the posting; "turned" is forgotten by then. An account's terms come before the form."""
        return bool(getattr(ctx, "turned", "")) or any(q.get("basis") != "account" for q in getattr(ctx, "qa", None) or [])

    def _on_posting(self, url: str) -> bool:
        at = urlsplit(url or "")
        return at.hostname == self.HOST and bool(_DAYFORCE_POSTING.search(at.path))

    def _account_only(self, snap: Snapshot) -> dict | None:
        """The "Sign In" button of a page that leaves nothing but an account. Where the same page also lets one apply without, that is the way."""
        if any(self.relevant(f) for f in snap.fields) or any(_GUEST.match(caption(b)) for b in snap.buttons):
            return None
        said = {(b.get("text") or "").strip().lower(): b for b in reversed(snap.buttons)}
        return said.get("sign in") if "create one now." in said else None

    @staticmethod
    def _may_have_account(ctx, here) -> None:
        """Its terms of use have the applicant answer for claims others bring against Dayforce, so the first registration is the person's to allow."""
        from . import accounts
        address, _ = accounts.login(ctx, here)
        if not accounts.known(here, address) and (config.settings().get("applying") or {}).get("dayforce_account") is not True:  # "false" in quotes is no yes
            raise Blocked("这家要先注册 Dayforce 账号，它的使用条款里有一条赔偿条款（别人因为你告 Dayforce 时由你赔），要你同意才注册；同意后把 settings.yaml 的 applying.dayforce_account 改成 true")

    @staticmethod
    def _account_terms(page: Page) -> list[str]:
        box = page.locator("evr-checkbox input[type=checkbox]")
        if box.count() != 1:
            return []
        said = " ".join((box.get_attribute("aria-label") or "").split())
        if not re.search(r"(?i)\bagree\b.*\b(terms|privacy)\b", said) or _FOR_ADS.search(said):
            return []
        if not box.is_checked():  # the second password comes by here once more
            box.click(timeout=5000)
        return [f"Dayforce: {said[:200]}"]

    def is_success(self, snap: Snapshot) -> bool:
        """Oil-Dri prints "Thank you for your application!" under every page of its questions: not while the form's own buttons stand there.
        Never on the posting: LWCC's says "Thank you for your interest … a member of our team will review your application", and the site went back
        there before Submit was pressed. All 25 that were taken ended at /apply/success."""
        return not self._on_posting(snap.url) and super().is_success(snap) and not any(re.match(r"(?i)^(submit|next|previous)$", (b.get("text") or "").strip()) for b in snap.buttons)

    def prepare(self, page: Page, ctx) -> bool:
        changed = self._agree_to_policy(page, ctx)
        changed = super().prepare(page, ctx) or changed
        changed = self._answer_sms(page, ctx) or changed
        changed = self._import_resume(page, ctx) or changed
        changed = self._own_records(page, ctx) or changed
        return self._fold_references(page) or changed

    def _agree_to_policy(self, page: Page, ctx) -> bool:
        """The employer's applicant privacy policy laid over the form, with "I agree to the Privacy Statement" and Save. It has a chapter on cookies and mentions text messages, so it was closed as the cookie settings, and its
        Cancel leads back to the posting. Agreed to like a required privacy box in a form; one that also binds is the person's."""
        policy = page.locator('[role="dialog"]').filter(has=page.locator(_POLICY + '-agree-checkbox"]')).filter(visible=True)
        if not policy.count():
            return False
        from .answers import binding_sentences
        text, asks = policy.first.inner_text(), " ".join(policy.first.locator("label").last.inner_text().split())
        if binds := binding_sentences(text):
            raise Blocked(f"隐私声明里有约束力的条款，要你同意才能签：“{binds[0][:300]}”")
        if _FOR_ADS.search(asks):
            raise Blocked("页面弹出同意框，里面还要同意订阅职位推荐 / 营销邮件，agent 不替你同意，请手动投")
        policy.first.locator(_POLICY + '-agree-checkbox"]').check(timeout=5000)
        policy.first.locator(_POLICY + '-save-button"]').click(timeout=5000)
        try:
            policy.first.wait_for(state="hidden", timeout=10000)
        except PlaywrightError:
            raise Failed("隐私声明弹窗确认了也没关掉") from None
        log.info("   确认了公司的求职者隐私声明：%s", asks[:80])
        ctx.qa.append({"label": asks[:300], "kind": "checkbox_single", "value": "勾选", "basis": "consent", "error": None, "nth": 0})
        return True

    def _import_resume(self, page: Page, ctx) -> bool:
        """The resume goes first: reading it, the site types over everything."""
        box, resume = page.locator('input[type="file"][id$="files_resume"]'), getattr(ctx, "resume_pdf", None)
        if resume is None or not box.count() or getattr(ctx, "dialog_upload", False):
            return False
        ctx.dialog_upload = True
        try:
            with page.expect_response(lambda r: "uploadresume" in r.url.lower(), timeout=40000):
                box.first.set_input_files(str(resume), timeout=15000)
        except PlaywrightError as e:
            raise Failed(f"简历没传上去：{str(e).splitlines()[0][:120]}") from None
        page.wait_for_timeout(2500)
        self._answer_sms(page, ctx)  # it types the phone number, and that brings the dialog up again
        ctx.qa.append({"label": "Import Resume", "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0})
        log.info("   先传了简历，网站按它填了一遍，再逐格改对")
        return True

    def paper_box(self, page: Page):
        """An employer's form has three places for files, each with its own button: resume, cover letter, additional documents."""
        box = page.locator('input[type="file"][id$="files_additionalDocument"]')
        return box if box.count() == 1 else None

    def add_paper(self, page: Page, path: Path) -> None:
        """The page lists a file while it is still going up, and one the server refused too, in red. The number the server gives it is what goes out
        with the application: the site's own program leaves out a file without one. So only both count, that number and a place in the list.
        A file of this name that is there already comes from an earlier visit (the page keeps its form in the browser), and the name doesn't say
        which text is in it: it makes way, so that exactly the one the last check reads is there."""
        box, name = self.paper_box(page), path.name
        for _ in range(5):
            old = [i for i, f in enumerate(box.evaluate(_LISTED_JS)) if f["name"] == name]
            if not old:
                break
            box.evaluate(_UNLIST_JS, old[0])
            page.wait_for_timeout(600)
        else:
            raise Failed(f"以前传的 {name} 删不掉，不知道里面是哪一篇，停下")
        answers: list = []
        note = lambda r: answers.append(r) if "uploadadditionaldocument" in r.url.lower() else None  # noqa: E731
        page.on("response", note)
        try:
            box.set_input_files(str(path), timeout=15000)
            end = time.time() + PAPER_SECONDS
            while not answers and time.time() < end:
                page.wait_for_timeout(200)
        finally:
            page.remove_listener("response", note)
        if not answers:
            raise Failed(f"启事要的短文没传上去：{PAPER_SECONDS} 秒没等到网站回应")
        if (status := answers[-1].status) in (403, 429):
            raise Blocked("网站拒绝访问（不会尝试绕过），请手动投")
        try:
            number = answers[-1].json().get("fileId") if answers[-1].ok else None
        except (PlaywrightError, ValueError, AttributeError):  # not the answer its own program expects
            number = None
        if not number:
            raise Failed(f"启事要的短文没传上去：网站没收下文件（HTTP {status}）")
        for _ in range(50):
            if [f["state"] for f in box.evaluate(_LISTED_JS) if f["name"] == name] == ["done"]:
                log.info("   传了启事要的短文：%s", name)
                return
            page.wait_for_timeout(200)
        raise Failed(f"启事要的短文没传上去：网站回了话，页面上却没列出 {name}")

    def has_paper(self, page: Page, path: Path) -> bool:
        return any(f["name"] == path.name and f["state"] == "done" for f in self.paper_box(page).evaluate(_LISTED_JS))

    def _own_records(self, page: Page, ctx) -> bool:
        """Schools and jobs as the site read them: one invented from a course list, others with a wrong major or no start
        date. Every record of the resume is opened to be filled again, any other is deleted."""
        from ..resume import structured
        if getattr(ctx, "records_opened", None) == page.url:
            return False
        ctx.records_opened, changed = page.url, False
        data = structured(dict(ctx.row).get("resume")) or {}
        for kind, name, box in (("educationHistory", "school", "schoolName"), ("workHistory", "company", "companyName")):
            wanted = [norm_other(str(e.get(name) or "")) for e in data.get("education" if name == "school" else "experience") or []]
            for _ in range(12):
                edit = page.locator(f'form[id^="{kind}-"] button[aria-label^="Edit "]:visible')
                if not wanted or not edit.count():
                    break
                edit.first.click(timeout=5000)
                page.wait_for_timeout(700)
                changed = True
            for form_id in page.locator(f'form[id^="{kind}-"]').evaluate_all("es => es.map((e) => e.id)") if wanted else []:
                n, form = int(form_id.rsplit("-", 1)[1]), page.locator(f"form#{form_id}")
                typed = form.locator(f'input[id$="_{box}"]')
                shown = norm_other(typed.first.input_value()) if typed.count() else ""
                if n < len(wanted) and shown and (shown in wanted[n] or wanted[n] in shown):
                    continue
                form.locator('button[aria-label^="Cancel "]').first.click(timeout=5000)
                page.wait_for_timeout(700)
                if form.locator('button[aria-label^="Delete "]').count():  # a saved record only folds
                    form.locator('button[aria-label^="Delete "]').first.click(timeout=5000)
                    page.get_by_role("dialog").get_by_role("button", name=re.compile(r"^(ok|delete|yes)$", re.I)).last.click(timeout=5000)
                    page.wait_for_timeout(700)
                log.info("   删掉了网站从简历里读错的一条经历：%s", shown[:60] or "（没有名字）")
                changed = True
        return changed

    def clear_way(self, page: Page, ctx) -> None:
        self._agree_to_policy(page, ctx)
        self._answer_sms(page, ctx)

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        problems = super().check(page, snap, ctx)
        self._answer_sms(page, ctx)
        return problems

    def _answer_sms(self, page: Page, ctx) -> bool:
        """Texts about this application are agreed to only when answers.yaml says so; anything wider is declined."""
        from . import forms
        from .answers import _deterministic, rules_for
        text = page.evaluate(_SMS_JS, None)
        if not text:
            return False
        rule = next(iter(rules_for(text, ctx.row["company"])), "")
        yes = bool(re.match(r"(?i)yes\b", rule)) and "application" in text.lower() and not _FOR_ADS.search(text)
        picked = page.evaluate(_SMS_JS, yes)
        page.wait_for_timeout(500)
        dialog = '[role="dialog"]'
        for f in forms.snapshot(page, dialog).fields:  # agreeing opens a box for the number
            if f["kind"] in ("text", "tel", "combobox") and re.search(r"(?i)phone|dial", f["label"]) and not f.get("value"):
                forms.load_dropdown_options(page, [f])
                if (item := _deterministic(f, ctx.profile, None)) and (err := forms.fill_field(page, f, item.value, lambda v: None)):
                    raise Failed(f"短信弹窗里的「{f['label']}」没填上：{err}")
        page.locator(dialog).get_by_role("button", name=re.compile(r"^(save|submit|ok|confirm)$", re.I)).first.click(timeout=5000)
        page.wait_for_timeout(1500)
        if page.evaluate(_SMS_JS, None):
            raise Failed("短信弹窗关不掉：" + "；".join(forms.snapshot(page, dialog).errors[:3]))
        if any(q["label"] == text[:300] for q in ctx.qa):
            return True  # the same question again, after the phone number was entered once more
        log.info("   短信弹窗选了「%s」", picked)
        ctx.qa.append({"label": text[:300], "kind": "radio", "value": picked, "basis": "answers.yaml" if rule else "default",
                       "error": None, "nth": 0})
        return True

    def _fold_references(self, page: Page) -> bool:
        folded = False
        for form in page.locator('form[id^="reference-"]').all():
            typed = form.locator("input, textarea").evaluate_all("es => es.some((e) => (e.value || '').trim())")
            cancel = form.get_by_role("button", name=re.compile(r"^cancel", re.I))
            if not typed and cancel.count():
                cancel.first.click(timeout=5000)
                page.wait_for_timeout(800)
                folded = True
        if folded:
            log.info("   推荐人那一块可以不填，收起了空表单")
        return folded

    def save(self, page: Page, ctx) -> None:
        for n in range(8):
            update = page.locator('form[id] button[aria-label^="Update "]:visible:not([data-ja-saved])')
            if not update.count():
                return
            update.first.evaluate("(e, n) => e.setAttribute('data-ja-saved', n)", str(n))
            button = page.locator(f'[data-ja-saved="{n}"]')
            button.first.click(timeout=5000)
            page.wait_for_timeout(1500)
            if button.count() and button.first.is_visible():
                # some employers refuse a school that ends in the future and say nothing (atsfill's notes): without the
                # optional end date, "Not Completed" says the same
                form = page.locator("form").filter(has=button)
                end = form.locator('input[type="date"][id$="_effectiveEnd"]:not([aria-required="true"])')
                if form.locator('input[id$="_notCompleted"]:checked').count() and end.count() and end.first.input_value():
                    end.first.fill("")
                    button.first.click(timeout=5000)
                    page.wait_for_timeout(1500)


ADAPTERS = {a.name: a for a in (Greenhouse(), Lever(), Ashby(), Workday())}
from . import ats_successfactors  # noqa: E402,F401 - adds itself to ADAPTERS; it extends Adapter above


def _own_site(url: str, ats: str = "") -> Adapter | None:
    """Systems recognised by their address, each in its own ats_*.py."""
    from . import ats_adp, ats_applicantpro, ats_applicantstack, ats_avature, ats_breezy, ats_clearcompany, ats_cornerstone, ats_crelate, ats_eightfold, ats_jazzhr, ats_knorr, ats_paycor, ats_phenom, ats_pinpoint, ats_taleo, ats_teamtailor, ats_tiktok, ats_ukg, ats_workable
    if ats == "avature":  # also on the employer's own address: jobs.lenovo.com, careers.ibm.com, apply.deloitte.com
        return ats_avature.Avature()
    if ats == "teamtailor":  # as is this one: careers.robot.com/jobs/619654-…?ats=teamtailor
        return ats_teamtailor.Teamtailor()
    if ats == "eightfold":  # and this one: www.careers.teva/careers/job/563602813890155?ats=eightfold
        return ats_eightfold.Eightfold()
    if ats == "phenom":  # careers.corning.com/us/en/job/CUWCUPUS80863EXTERNALENUS?ats=phenom
        return ats_phenom.Phenom()
    if ats == "pinpoint":
        return ats_pinpoint.Pinpoint()
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith(".tbe.taleo.net"):  # Taleo Business Edition is another system
        return None
    for cls in (ats_ukg.UKG, ats_taleo.Taleo, ats_avature.Avature, ats_adp.ADP, ats_tiktok.TikTok, ats_workable.Workable,
                ats_breezy.Breezy, ats_paycor.Paycor, ats_pinpoint.Pinpoint, ats_teamtailor.Teamtailor, ats_clearcompany.ClearCompany,
                ats_applicantpro.ApplicantPro, ats_applicantstack.ApplicantStack, ats_cornerstone.Cornerstone, ats_crelate.Crelate, ats_eightfold.Eightfold, ats_jazzhr.JazzHR, ats_knorr.KnorrBremse):
        if any(host == h or host.endswith("." + h) for h in cls.HOSTS):
            return cls()
    return None


def adapter_for(ats: str, url: str = "") -> Adapter:
    if (ats not in ADAPTERS or (urlsplit(url).hostname or "").endswith("knorr-bremse.com")) and (own := _own_site(url, ats)):
        return own
    if ats not in ADAPTERS and (urlsplit(url).hostname or "") == Dayforce.HOST:
        return Dayforce()
    if ats == "oracle":
        from .ats_oracle import Oracle  # it builds on this module
        return Oracle()
    return ADAPTERS.get(ats) or Adapter()
