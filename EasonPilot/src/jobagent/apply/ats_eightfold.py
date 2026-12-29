"""Eightfold:
the posting at /careers/job/<pid>, the whole form on one page at /careers/apply?pid=<pid>, no account. Some employers let nobody in
without one (Qualcomm): those are left to the applicant."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .adapters import Blocked, Failed, settle
from .answers import _keep_terms, agreed_with, binding_sentences, in_agreed_terms
from .ats_tidy import TidyAdapter
from .forms import Snapshot

log = logging.getLogger("jobagent")

POSTING = re.compile(r"(?i)^(https://[^/?#]+/careers)/(?:job/|apply/?\?(?:[^#]*&)?pid=)(\d{6,})")
APPLY = re.compile(r"^\s*apply( now)?\s*$", re.I)  # given to Playwright, which knows no (?i)
SAVE_ANSWERS = re.compile(r"(?i)\bsave my answers\b")
# not "This posting stays open until the position is filled"
GONE = re.compile(r"(?i)didn.t find any relevant jobs|(?<!until the )(?<!until this )(?<!once the )(?<!when the )(position|job|posting|role) (is|has been|was) (no longer|closed|filled|expired|removed)|"
                  r"no longer (available|active|accepting)")
CLOSES_IN = 15000  # ms the privacy window may take to go away once it was agreed to
CHECK_MAIL = re.compile(r"check your e-?mail|one-time code|6-digit code", re.I)
SENT = re.compile(r"(?i)\byour application is submitted\b")
SUBMIT = re.compile(r"/api/(application/v2/submit|agencies/[^?]*/apply)\b")
SIGN_IN = re.compile(r"(?i)^(sign in|log ?in|continue with (e-?mail|google|linkedin)|create (an )?account)$")


def _keep_answer(said: dict) -> None:
    """What the server said when it gave no reason in words: only on this computer, under data/."""
    from .. import config
    try:
        folder = config.DATA_DIR / "debug"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "eightfold-answer.txt").write_text(json.dumps(said, ensure_ascii=False, indent=1)[:20000], encoding="utf-8")
    except (OSError, TypeError, ValueError) as e:
        log.warning("   网站的回答没有存下来：%s", str(e)[:120])


class Eightfold(TidyAdapter):
    name = "eightfold"
    HOSTS = ("eightfold.ai",)
    _told = 0  # how often the form itself says SENT ("Once your application is submitted, you cannot change it")
    TIDY = r"""
      let did = false;
      // the code it may e-mail after "Submit application" goes into one box per digit
      for (const box of root.querySelectorAll('[role="dialog"] input[aria-label^="Digit "]')) did = set(box, 'autocomplete', 'one-time-code') || did;
      const send = root.querySelector('[data-test-id="submitApplicationButton"]'), form = send && send.closest('form');
      if (!form) return false;
      const rowOf = (e) => { while (e && e !== form && !/(^|\s)field-/.test(e.getAttribute('class') || '')) e = e.parentElement; return e === form ? null : e; };
      const BOX = 'input:not([type="hidden"]), textarea, select';
      // what a file is for stands only in the name of its button: "Select file - Upload resume"
      for (const box of form.querySelectorAll('input[type="file"]')) {
        let b = null;
        for (let e = box.parentElement, n = 0; e && !b && n < 6; e = e.parentElement, n++) b = e.querySelector('button[aria-label*=" - "]');
        const name = b && b.getAttribute('aria-label').replace(/^.*? - /, '').trim();
        if (name) did = set(box, 'aria-label', name) || did;
      }
      // a statement stands in rows of its own, over the box that accepts or signs it, and is folded behind "Read more"
      for (const box of form.querySelectorAll(BOX)) {
        const row = box.type === 'file' ? null : rowOf(box);
        if (!row || row.querySelector('[class*="instruction-"]')) continue;
        const told = [];
        for (let s = row.previousElementSibling; s && !s.querySelector(BOX); s = s.previousElementSibling) {
          const words = s.querySelector('[class*="instruction-"]');
          if (!words) break;
          if (!words.id) words.id = 'ja-told-' + (window.__jaTold = (window.__jaTold || 0) + 1);
          told.unshift(words.id);
        }
        if (told.length) did = set(box, 'data-ja-terms', told.join(' ')) || did;
      }
      return did;"""

    def open(self, page: Page, row, ctx, snapshot) -> None:
        if not hasattr(self, "_answers"):
            self._answers: list = []
            self._asked = 0
            page.on("request", lambda r: setattr(self, "_asked", self._asked + (r.method == "POST" and bool(SUBMIT.search(r.url)))))
            page.on("response", lambda r: self._answers.append(r) if r.request.method == "POST" and SUBMIT.search(r.url) else None)
        super().open(page, row, ctx, snapshot)

    def turned_away(self) -> str:
        """Why the application wasn't taken stands on the page for five seconds and is gone: Plexus's page looked as before the
        click, and nobody could tell what had happened. The server's own answer says it."""
        if not (last := (getattr(self, "_answers", None) or [None])[-1]) or last.status >= 500:  # a server that broke down may have it all the same
            return ""
        if getattr(self, "_asked", 0) > len(self._answers):
            return ""  # sent once more, by the site itself: that one has no answer yet
        try:
            said = last.json()
        except (PlaywrightError, ValueError):
            return ""
        data = said.get("data") if isinstance(said, dict) else None
        if not isinstance(said, dict) or said.get("success") or isinstance(data, dict) and data.get("success"):
            return ""
        error = said.get("error")
        if isinstance(error, dict) and error.get("emailVerificationRequired"):
            return ""  # it asks for the emailed code first and sends the form again by itself once that is right
        why = (error.get("message") if isinstance(error, dict) else error) or said.get("message") or ""
        if not why and isinstance(error, dict):  # "Please try again later", in a list of its own
            told = [m.get("message") for m in error.get("errorMessagesWithFieldIds") or [] if isinstance(m, dict)]
            why = "；".join(dict.fromkeys(str(m) for m in told if m))
        log.info("   网站对提交的回答：HTTP %s，%s，%s", last.status, "、".join(sorted(said))[:120], str(why)[:200])
        if not why and last.ok:
            return ""  # neither yes nor no
        if not why:
            _keep_answer(said)
        if re.search(r"(?i)captcha|robot|\bbot\b|automated", str(why)):
            return f"它的后台把这次提交当成了程序（{str(why)[:120]}），请手动投"
        return str(why)[:200] or f"HTTP {last.status}"

    def relevant(self, f: dict) -> bool:
        """"Save my answers for future applications" is the site's own offer (ticked from the start), no question of the employer's."""
        return not (f["kind"] == "checkbox_single" and SAVE_ANSWERS.search(f.get("label") or "")) and super().relevant(f)

    def drawn(self, page: Page) -> None:
        """The posting is drawn some seconds after its page has loaded."""
        for _ in range(20):
            page.wait_for_timeout(500)
            text = page.evaluate("() => document.body ? document.body.innerText : ''")
            if GONE.search(text[:3000]) or page.locator("a, button").filter(has_text=APPLY).locator("visible=true").count():
                break
        settle(page, 500)

    def is_closed(self, snap: Snapshot) -> bool:
        return bool(GONE.search(snap.text[:3000])) or super().is_closed(snap)

    def form_url(self, page: Page, row) -> str:
        m = POSTING.match(page.url)
        if not m:
            raise Blocked("eightfold 的岗位页没有打开（被转到了别的页面），请手动看一下")
        self._host, self._company = urlsplit(page.url).hostname, dict(row).get("company") or ""
        domain = parse_qs(urlsplit(page.url).query).get("domain", [""])[0]
        return f"{m.group(1)}/apply?pid={m.group(2)}" + (f"&domain={domain}" if re.fullmatch(r"[\w.-]+", domain) else "")

    def resume_read(self, page: Page, first: int = 0) -> None:
        """The site takes the file only after a yes to its privacy notice (Symetra's "Agree", Plexus's "Confirm"), then reads it."""
        yes = page.locator('[data-test-id="confirm-upload-resume"]')
        try:
            yes.first.wait_for(state="visible", timeout=4000)
        except PlaywrightError:
            return super().resume_read(page, first)  # nothing to agree to
        said = yes.first.locator("xpath=ancestor::*[@role='dialog'][1]").inner_text(timeout=5000)
        if (binds := [b for b in binding_sentences(said) if not in_agreed_terms(b)]) and not agreed_with(self._company):
            _keep_terms({"label": f"Resume upload ({self._company})", "terms": said})
            raise Blocked(f"传简历前要同意的说明里有约束条款，要你本人决定：{binds[0][:200]}")
        yes.first.click(timeout=8000)
        log.info("   传简历前网站要先同意它的隐私说明，已同意")
        try:
            yes.first.wait_for(state="hidden", timeout=CLOSES_IN)
        except PlaywrightError:
            raise Failed("同意隐私说明后，窗口没有关掉，简历没传上去") from None
        super().resume_read(page, max(first, 3500))

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        held = page.locator('form button[aria-label^="Delete file"]').count()
        self._told = len(SENT.findall(" ".join(page.locator("body").inner_text(timeout=5000).split())))  # the whole page: a snapshot has only its two ends
        return ([] if held else ["简历没有传上去：上传框里没有文件"]) + super().check_before_submit(page, ctx)

    def is_success(self, snap: Snapshot) -> bool:
        """The window that says so ("Congratulations! Your application is submitted") lies over the form, which is still there: it has to
        say it once more than before the click, or a form sent back with "City is required" passed for an application."""
        return len(SENT.findall(snap.text)) > self._told or super().is_success(snap)

    def _code_window(self, page: Page) -> bool:
        return page.locator('[role="dialog"]').filter(has_text=CHECK_MAIL).locator("visible=true").count() > 0

    def email_code_needed(self, page: Page, snap: Snapshot) -> bool:
        """The site may want the address confirmed before it takes the application; it sends it by itself once the code is right."""
        return self._code_window(page)

    def can_fill_email_code(self, page: Page, snap: Snapshot, before: frozenset[str] = frozenset()) -> bool:
        return not snap.captcha and self._code_window(page)

    def email_code(self, ctx, since: datetime) -> str | None:
        from .. import code_access
        box = code_access.mailbox(ctx.profile["contact"]["email"].strip().casefold()) or ctx.mailbox
        return box.wait_for("eightfold", re.compile(r"(?<!\d)(\d{6})(?!\d)"), since, 60) if box else None

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        if (host := getattr(self, "_host", None)) and urlsplit(page.url).hostname != host:
            raise Blocked(f"这家公司在别的网站收申请（{urlsplit(page.url).hostname}），请手动投")
        if self.submit_button(snap) is None and any(SIGN_IN.match(b["text"].strip()) for b in snap.buttons) and not any(self.relevant(f) for f in snap.fields if f["kind"] == "file"):
            page.wait_for_timeout(4000)  # the form is drawn late as well
            if not page.locator('[data-test-id="submitApplicationButton"]').count():
                raise Blocked("这家要先登录或注册账号才给填表，程序还不会，请手动投")
        return super().handle_auth(page, snap, ctx)
