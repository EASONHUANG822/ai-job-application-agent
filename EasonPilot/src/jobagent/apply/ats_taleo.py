"""Taleo Enterprise (<employer>.taleo.net/careersection/…): getting in. The form is in ats_taleo_form.py.

A privacy agreement, then sign in with a user name; a new user gives only a
user name and an email address, and the password is set from the email."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from . import accounts, answers
from .adapters import Blocked, caption, click_button, settle
from .ats_taleo_form import TaleoForm
from .forms import Snapshot, snapshot

log = logging.getLogger("jobagent")


NEEDS_QUESTIONS = ("{} 的账号已经建好，但要先设两个密保问题，程序不替你编：请本人用 credentials.txt 的邮箱和密码登录一次，"
                   "自己设好问题和答案，再重新投")


def site(url: str) -> accounts.Site:
    host = (urlsplit(url).hostname or "").lower()
    return accounts.Site(f"Taleo（{host.split('.')[0]}）", f"taleo:{host.split('.')[0]}", ("taleo.net",), kept_later=True)


class Taleo(TaleoForm):
    HOSTS = ("taleo.net",)

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if self.tidy(page) or self.from_the_start(page) or self.too_long(page, snap) or self._paper(page, ctx) or self.once_is_enough(page, snap, ctx):  # that step has no box of its own, so prepare() isn't asked
            return True
        here = site(ctx.row["url"])
        if (again := page.locator('input[type="password"][id$="flowConfmEditPassword"]:visible')).count():
            self._password_again(page, again.first, ctx, here)
            return True
        accept = next((b for b in snap.buttons if re.match(r"(?i)^i accept$", caption(b))), None)
        if accept and re.search(r"(?i)privacy (agreement|statement|policy)", snap.text):
            accounts.login(ctx, here)  # only on the way to an account: a plain dry run stops here
            accounts.note_terms(ctx, f"{here.name} Privacy Agreement")
            click_button(page, accept)
            settle(page, 3000)
            return True
        if accept and re.search(r"(?i)\backnowledge?ment\b|\bi certify\b", snap.text) and not self._steps(page):
            self._acknowledge(page, accept, snap.text, ctx, here)
            return True
        if any(re.match(r"(?i)^register$", caption(b)) for b in snap.buttons) and any(re.match(r"(?i)^re-?enter (e-?mail|password)", f["label"]) for f in snap.fields):
            self._new_user(page, snap, ctx, here)
            return True
        if _security_questions(page):
            raise Blocked(NEEDS_QUESTIONS.format(here.name))
        if page.locator('input[type="password"]:visible').count() >= 2:
            self._new_password(page, ctx, here)
            return True
        if accounts.on_auth_page(page) and accounts.signin_failed(ctx, here) and (since := _registered_at(here)):
            self._first_sign_in(page, snap, ctx, here, since)
            return True
        if accounts.on_auth_page(page) and accounts.signin_failed(ctx, here) \
                and (b := next((b for b in snap.buttons if re.match(r"(?i)^new user$", caption(b))), None)):
            click_button(page, b)
            settle(page, 3000)
            return True
        try:
            return accounts.handle(page, ctx, here)
        except Blocked:
            if _security_questions(page):  # signed in, but its answer boxes look like password boxes
                raise Blocked(NEEDS_QUESTIONS.format(here.name)) from None
            raise

    def _acknowledge(self, page: Page, accept: dict, text: str, ctx, here: accounts.Site) -> None:
        """Before the sign-in Kaiser has the applicant certify that the answers are true and names its checks after an offer
. A page that also takes a right away is the person's to accept."""
        said = [s for s in answers.binding_sentences(text) if not answers.in_agreed_terms(s)]
        if said and not answers.agreed_with(ctx.row["company"]):
            answers._keep_terms({"label": f"Acknowledgement ({ctx.row['company']})", "terms": text})
            raise Blocked(f"申请前要接受的声明里有约束条款，要你本人决定：{said[0][:200]}")
        accounts.login(ctx, here)  # only on the way to an account
        accounts.note_terms(ctx, f"{here.name} Acknowledgement: {' '.join(text.split())[:150]}")
        click_button(page, accept)
        settle(page, 3000)

    def _password_again(self, page: Page, box, ctx, here: accounts.Site) -> None:
        """"You have changed your email address": a new account's first step isn't saved before the password is given once more (HDR)."""
        _, password = accounts.login(ctx, here)
        job, times = getattr(ctx, "_taleo_again", ("", 0))
        times = times + 1 if job == ctx.row["id"] else 1
        if times > 3:
            raise Blocked(f"{here.name} 要再输一次密码才肯保存邮箱，输了 {times - 1} 次还在问，请手动投")
        ctx._taleo_again = (ctx.row["id"], times)
        try:
            box.fill(password)
        except PlaywrightError:  # its text would quote the password
            raise Blocked(f"{here.name} 确认密码的格子填不进去") from None
        page.locator('input[id$="CmdFlowPopUp"][value="Confirm"]:visible').first.click(timeout=8000)
        settle(page, 4000)

    def _new_user(self, page: Page, snap: Snapshot, ctx, here: accounts.Site) -> None:
        """User name and address, and here the password too; without boxes for it the site mails a temporary one."""
        address, password = accounts.login(ctx, here)
        if getattr(ctx, "_taleo_registered", "") == ctx.row["id"]:
            raise Blocked(f"{here.name} 没有注册成功：" + ("；".join(snap.errors)[:200].replace(password, "……") or "还是停在注册页"))
        ctx._taleo_registered = ctx.row["id"]
        for f in snap.fields:
            if re.match(r"(?i)^(user name|e-?mail address|re-?enter e-?mail)", f["label"]):
                page.locator(f'[data-ja-id="{f["id"]}"]').first.fill(address)
        secret = page.locator('input[type="password"]:visible')
        if own := secret.count():
            try:
                for box in secret.all():
                    box.fill(password)
            except PlaywrightError:  # its text would quote the password
                raise Blocked(f"{here.name} 的注册页填不进去") from None
        accounts.keep_picture(page, here)
        if not own:
            accounts.remember(_pending(here), address, "注册了，等邮件里的临时密码")
        click_button(page, next(b for b in snap.buttons if re.match(r"(?i)^register$", caption(b))))
        settle(page, 4000)
        if own:
            if not page.locator('input[type="password"]:visible').count() >= 2 or _security_questions(page):
                accounts.remember(here, address, "程序注册")
                log.info("   在 %s 注册了账号", here.name)
            return
        said = " ".join(page.locator("body").inner_text().split())
        if not re.search(r"(?i)account has been created|validate your e-?mail|check your inbox", said):
            _forget(_pending(here))
            raise Blocked(f"{here.name} 没有注册成功：" + "；".join(snapshot(page, None).errors)[:200])
        log.info("   在 %s 注册了账号，等它发来临时密码", here.name)
        page.goto(ctx.row["url"], wait_until="domcontentloaded", timeout=45000)
        settle(page, 2500)
        self.enter(page, snapshot)

    def _first_sign_in(self, page: Page, snap: Snapshot, ctx, here: accounts.Site, since: datetime) -> None:
        """With the temporary password from the email of this registration; the site then asks for a new one."""
        if getattr(ctx, "_taleo_temporary", ("",))[0] == ctx.row["id"]:
            raise Blocked(f"{here.name} 不认邮件里的临时密码，请本人登录一次、改成 credentials.txt 的密码，再重新投")
        address, _ = accounts.login(ctx, here)
        temporary = _temporary_password(ctx, here, since, page)
        ctx._taleo_temporary = (ctx.row["id"], temporary)
        user, secret = page.locator('input[type="text"]:visible').first, page.locator('input[type="password"]:visible').first
        user.fill(address)
        try:
            secret.fill(temporary)
        except PlaywrightError:  # its text would quote the password
            raise Blocked(f"{here.name} 的登录框填不进去") from None
        if page.evaluate(accounts._FORMS_JS).get("signin"):  # Schneider's says "Returning user", and its header has a "Login"
            accounts._press(page, "in-go")
        else:
            click_button(page, next(b for b in snap.buttons if re.match(r"(?i)^(log|sign) ?in$", caption(b))))
        settle(page, 4000)

    def _new_password(self, page: Page, ctx, here: accounts.Site) -> None:
        """Right after the first sign-in: the temporary password is replaced by the applicant's."""
        address, password = accounts.login(ctx, here)
        job, temporary = getattr(ctx, "_taleo_temporary", ("", ""))
        boxes = page.locator('input[type="password"]:visible')
        if job != ctx.row["id"] or boxes.count() != 3:
            raise Blocked(f"{here.name} 要改密码，程序不自己改，请本人处理后再投")
        try:
            for box, value in zip(boxes.all(), (temporary, password, password)):
                box.fill(value)
        except PlaywrightError:  # its text would quote the password
            raise Blocked(f"{here.name} 的改密码页填不进去") from None
        click_button(page, next(b for b in snapshot(page, None).buttons if re.match(r"(?i)^(ok|save|submit|change password)$", caption(b))))
        settle(page, 4000)
        if page.locator('input[type="password"]:visible').count() >= 2 and not _security_questions(page):
            said = " ".join("；".join(snapshot(page, None).errors).split()).replace(password, "……").replace(temporary, "……")
            raise Blocked(f"{here.name} 不接受 credentials.txt 的密码，程序不自己换一个：{said[:200] or '页面没有变化'}")
        _forget(_pending(here))
        accounts.remember(here, address, "程序注册")
        log.info("   %s 的账号建好了", here.name)


def _security_questions(page: Page) -> bool:
    return "changequestionsanswers" in page.url.lower() or page.get_by_text("You must type a security question", exact=False).count() > 0


def _pending(here: accounts.Site) -> accounts.Site:
    return accounts.Site(here.name, here.key + ":pending")


def _forget(here: accounts.Site) -> None:
    with accounts._file_lock:
        have = accounts.accounts()
        if have.pop(here.key, None):
            accounts._path().write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")


def _registered_at(here: accounts.Site) -> datetime | None:
    """When the program registered here, while the temporary password has not been replaced yet."""
    made = accounts.accounts().get(_pending(here).key)
    return datetime.fromisoformat(made["since"]).astimezone(timezone.utc) if made else None


def _temporary_password(ctx, here: accounts.Site, since: datetime, page: Page) -> str:
    box = accounts._mailbox(ctx)
    if box is None:
        raise Blocked(f"{here.name} 把临时密码发到了邮箱，程序读不到：请本人登录一次、改成 credentials.txt 的密码，再重新投")
    words = [w for w in re.findall(r"[a-z]+", str(ctx.row["company"]).lower()) if len(w) > 3][:2]
    end = time.monotonic() + accounts.MAIL_WAIT
    while time.monotonic() < end:
        for _, body in accounts._site_mail(box, since, here.domains, words):
            text = BeautifulSoup(body, "html.parser").get_text("\n", strip=True)
            # Equitable's mail calls it "Access Code:"
            if (m := re.search(r"(?i)(?:temporary password\s*:?|\baccess code\s*:)\s*(\S{6,40})", text)) and here.domains[0] in body:
                return m.group(1)
        page.wait_for_timeout(8000)
    raise Blocked(f"{here.name} 的临时密码邮件几分钟内没有收到，请本人处理后再投")
