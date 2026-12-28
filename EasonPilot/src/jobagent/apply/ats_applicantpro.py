"""ApplicantPro and isolved Hire. One "job profile" with a password for the whole system: made on one employer's site, it signs in on another's.
The sign-up asks for no code. The form is a wizard at /apply/<job>-0.php that keeps every step as it is left.

The pages were first described in atsfill's docs/adapters/isolvedhire.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from ..resume import structured
from . import accounts
from .adapters import Blocked, Failed, caption, resume_prefix, settle
from .answers import _keep_terms, agreed_with, binding_sentences, in_agreed_terms
from .ats_tidy import TidyAdapter
from .forms import Snapshot, norm

log = logging.getLogger("jobagent")

JOB = re.compile(r"(?i)^(https://[a-z0-9-]+\.(?:applicantpro|isolvedhire)\.com)/(?:jobs|apply)/(\d+)")
SIGNED_IN = 'a[href="/account/logout.php"]'
POPUP = "#verify_contact_info_popup"
NO_TEXTS, CELL = "2", "2"  # their lists' values for "don't text me" and "cell phone"
A_REFERENCE = '[data-question-title^="Reference"]:not([type="radio"]):not([type="checkbox"])'


def is_own(value: str, profile: dict) -> bool:
    """The applicant's own name, phone or e-mail address."""
    name, contact, said = profile["name"], profile["contact"], set(norm(value).split())
    digits = lambda v: re.sub(r"\D", "", str(v or ""))[-10:]  # noqa: E731
    firsts = [set(norm(str(name[k])).split()) for k in ("first", "preferred") if name.get(k)]
    return any(first | set(norm(name["last"]).split()) <= said for first in firsts) or str(contact["email"]).casefold() in value.casefold() or \
        len(digits(contact["phone"])) == 10 and digits(contact["phone"]) in re.sub(r"\D", "", value)


def site(url: str) -> accounts.Site:
    """The two names of the program don't know each other's accounts."""
    isolved = (urlsplit(url).hostname or "").endswith("isolvedhire.com")
    return accounts.Site("isolved Hire", "isolvedhire", ("isolvedhire.com",)) if isolved else accounts.Site("ApplicantPro", "applicantpro", ("applicantpro.com",))


class ApplicantPro(TidyAdapter):
    name = "applicantpro"
    HOSTS = ("applicantpro.com", "isolvedhire.com")
    root = "#landingStrip"
    redraws_steps = True
    _sent = False  # the site has the resume
    _cleared = False  # what an earlier run had uploaded is gone
    _read = False  # so has the program the applicant statement
    _resume: dict | None = None
    _entry = ""    # the school or job that is being added
    TIDY = r"""
      let did = false;
      const box = root.querySelector('#landingStrip');
      if (!box) return false;
      for (const e of box.querySelectorAll('input.required, select.required, textarea.required')) {
        if (e.type !== 'hidden' && e.type !== 'radio' && e.type !== 'checkbox') did = set(e, 'aria-required', 'true') || did;
      }
      // "Reference #1", then a bare "Name:" and "Phone Number:": hers, not the applicant's (Group One Trading, 2026-12-28: the applicant
      // stood there as their own reference, three times over)
      for (const e of box.querySelectorAll('[data-question-title^="Reference"]:not([type="radio"]):not([type="checkbox"])')) {
        const id = 'ja-ref-' + (e.id || e.name);
        let l = document.getElementById(id);
        if (!l) { l = document.createElement('span'); l.id = id; l.hidden = true; e.before(l); }
        const name = 'Reference ' + ((e.id.match(/_(\d+)$/) || [])[1] || '') + ' — ' + e.dataset.questionTitle.replace(/^Reference\s*/, '');
        if (l.textContent !== name) { l.textContent = name; did = true; }
        did = set(e, 'aria-labelledby', id) || did;
      }
      // the empty form under the list of employers or schools: "Education 2", as everywhere else (Python says which one it is).
      // Not wanted, it is put away: a word in it and the site asks about unsaved information
      const now = box.dataset.jaEntry || '';
      for (const form of box.querySelectorAll('#employment_0 form, #education_0 form')) {
        const show = now ? '' : 'none';
        if (form.style.display !== show) { form.style.display = show; did = true; }
        if (!now) continue;
        let l = form.querySelector(':scope > .ja-entry');
        if (!l) { l = document.createElement('span'); l.className = 'ja-entry'; l.id = 'ja-entry'; l.hidden = true; form.prepend(l); }
        if (l.textContent !== now) { l.textContent = now; did = true; }
        for (const e of form.querySelectorAll('input:not([type="hidden"]):not([type="submit"]):not([type="radio"]):not([type="checkbox"]), select, textarea')) {
          const t = e.id && form.querySelector(`label[for="${CSS.escape(e.id)}"]`);
          if (!t) continue;
          t.id = t.id || 'ja-l-' + e.id;
          did = set(e, 'aria-labelledby', l.id + ' ' + t.id) || did;
        }
      }
      return did;"""

    def start_url(self, row) -> str:
        m = JOB.match(row["url"])
        return f"{m[1]}/jobs/{m[2]}" if m else row["url"]

    def form_url(self, page: Page, row) -> str:
        if not (m := JOB.match(row["url"])):
            raise Blocked("这个链接里没有岗位编号，请手动投")
        self._form = f"{m[1]}/apply/{m[2]}-0.php"
        return self._form

    def next_button(self, snap: Snapshot) -> dict | None:
        """Once a file is chosen, the resume step's button uploads it instead and the step loads again with the file listed."""
        if self._entry and (save := next((b for b in snap.buttons if re.match(r"(?i)^save (employer|employment|education|school|institution)\b", caption(b))), None)):
            return save
        return next((b for b in reversed(snap.buttons) if b["tag"] == "button" and re.match(r"(?i)^(proceed to next step|upload files)$", caption(b))), None)

    def relevant(self, f: dict) -> bool:
        if f["kind"] == "file" and self._sent:
            return False
        if re.match(r"(?i)reference\b", f.get("label") or "") and not f.get("required"):
            return False  # nobody is made up as one; where the site insists, _statement has stopped
        return f.get("label") != "Text Resume" and super().relevant(f)  # the same resume again, as words

    def submit_button(self, snap: Snapshot) -> dict | None:
        """The list of steps on the left has a link "Submit Application" from the first page on."""
        found = super().submit_button(Snapshot(**{**vars(snap), "buttons": [b for b in snap.buttons if b["tag"] == "button"]}))
        return found if self.next_button(snap) is None else None

    def is_success(self, snap: Snapshot) -> bool:
        return "/apply/thanks.php" in snap.url or super().is_success(snap)

    def tidy(self, page: Page) -> bool:
        self._sent = page.locator(".uploaded-resumes-container .file").count() > 0
        self._entry = self._next_entry(page)
        return super().tidy(page)

    def _next_entry(self, page: Page) -> str:
        """"Education 2" while a list the site insists on ("You must provide at least 1 …") is shorter than the resume's. One it
        doesn't insist on stays empty: its form wants a supervisor's name and title, which nobody has given us."""
        kind, label = {"employment": ("experience", "Work Experience"), "education": ("education", "Education")}.get(self._step(page), ("", ""))
        name = ""
        if kind and page.locator("#landingStrip", has_text=re.compile(r"you must provide at least [1-9]", re.I)).count():
            page.locator("#landingStrip form").first.wait_for(state="attached", timeout=15000)
            have = page.locator("#landingStrip .panel a.edit").count()
            if page.locator("#landingStrip .panel .glyphicon-flag").count():  # made by the site from the resume: "required fields missing"
                raise Blocked("学校或工作经历要在网站自己拆出来的条目里逐条补全，程序还不会，请手动投")
            if have < len((self._resume or {}).get(kind) or []):
                name = f"{label} {have + 1}"
        page.evaluate("(n) => { const b = document.querySelector('#landingStrip'); if (b) b.dataset.jaEntry = n; }", name)
        return name

    def _statement(self, page: Page, ctx) -> None:
        """What only the applicant can give is asked for in the last steps: read before anything is filled. Tanimura & Antle's
        statement releases the employer and everybody it asks from liability, and wants a signature drawn with the mouse; CHFA
        wants three references."""
        if self._read or not page.locator("#steps a.step").count():
            return
        self._read = True
        if (people := self._view(page, "references")) and people.select_one("input.required, select.required, textarea.required"):
            raise Blocked("这家必须填推荐人的姓名、电话和邮箱，资料里没有，请手动投")
        if (said := self._view(page, "disclosure")) is None:
            return
        text = said.get_text("\n")
        if (binds := [b for b in binding_sentences(text) if not in_agreed_terms(b)]) and not agreed_with(ctx.row["company"]):
            _keep_terms({"label": f"Applicant Statement ({ctx.row['company']})", "terms": text})
            raise Blocked(f"申请声明里有约束条款，要你本人决定：{binds[0][:200]}")
        if said.select_one("canvas.pad"):
            raise Blocked("最后要用鼠标手写签名，请手动投")

    def _view(self, page: Page, step: str) -> BeautifulSoup | None:
        """A step as the page itself loads it, without going there."""
        if not page.locator(f'#steps a.step[data-file="{step}"]').count():
            return None
        said = BeautifulSoup(page.evaluate("""async (f) => {
          const q = new URLSearchParams({n: 'apply', f, csrf_token: (document.querySelector('input[name=csrf_token]') || {}).value || ''});
          const r = await fetch('/apply/view.php?' + q, {credentials: 'include'});
          return r.ok ? await r.text() : ''; }""", step), "html.parser")
        for t in said(["script", "style"]):
            t.decompose()
        return said

    def handle_auth(self, page: Page, snap: Snapshot, ctx) -> bool:
        self._resume = structured(dict(ctx.row).get("resume"))
        if urlsplit(page.url).path.startswith("/account"):
            self._go_in(page, ctx)
            return True
        if self._contact(page):
            return True
        self._statement(page, ctx)
        return super().handle_auth(page, snap, ctx) or self._old_resume(page, ctx) or self._own_reference(page, ctx) or self._pass_over(page, snap, ctx)

    def _old_resume(self, page: Page, ctx) -> bool:
        """The draft keeps the file of an earlier run. It may not be the one this job gets now, and nothing said which one went out
: the applicant's own files come off first, and this run uploads its own. True if one was removed."""
        if self._cleared or self._step(page) != "resume":
            return False
        self._cleared, gone, prefix = True, 0, resume_prefix(ctx.profile)
        files = page.locator(".uploaded-resumes-container .file")
        yes = lambda d: d.accept() if "remove this file" in d.message.lower() else d.dismiss()  # noqa: E731
        page.on("dialog", yes)
        try:
            while prefix and (own := files.filter(has=page.locator(f'img[alt^="{prefix}"]'))).count():
                before = files.count()
                own.first.locator(".delete").click(timeout=10000)
                for _ in range(60):
                    page.wait_for_timeout(250)  # the step is drawn anew
                    if files.count() < before and page.locator("#landingStrip input[type=file]").count():
                        break
                else:
                    raise Blocked("草稿里以前传的简历删不掉，说不准交上去的是哪一份，请手动投")
                gone += 1
        finally:
            page.remove_listener("dialog", yes)
        if gone:
            log.info("   删掉了草稿里 %d 份以前传的简历", gone)
        return bool(gone)

    def _own_reference(self, page: Page, ctx) -> bool:
        """The site keeps every step as it was left: the applicant, written in as three references by an earlier run, was still there
        on the next one, and nobody looked, as the boxes may stay empty. True if some were emptied:
        all of such a reference, and nothing of somebody else's. Each box is saved as it loses the focus, not by "Next"."""
        boxes = [(e, (e.get_attribute("id") or "").rpartition("_")[2]) for e in page.locator(f"#landingStrip {A_REFERENCE}:not(select)").all() if e.is_visible()]
        own = {n for e, n in boxes if is_own(e.input_value(), ctx.profile)}
        held = [e for e, n in boxes if n in own and e.input_value()]
        for e in held:
            e.fill("", timeout=5000)
            e.blur()
        if held:
            log.info("   推荐人那一栏还留着申请人自己（以前的草稿），清空了 %d 格", len(held))
            page.wait_for_timeout(500)
        return bool(held)

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        """The step as the site has it now, whatever this run did there."""
        said = []
        if (kept := self._view(page, "references")) is not None:
            own = [e for e in kept.select(A_REFERENCE) if is_own(str(e.get("value") or e.get_text() or ""), ctx.profile)]
            said = [f"推荐人那一栏填的是申请人自己（{len(own)} 格）"] if own else [] if kept.get_text(strip=True) else ["推荐人那一步没有读到，不知道里面写着谁"]
        return said + super().check_before_submit(page, ctx)

    def _pass_over(self, page: Page, snap: Snapshot, ctx) -> bool:
        """A step that asks nothing (the instructions, the resume once it is listed, a list that may stay empty)."""
        step, go = self._step(page), page.locator("#landingStrip button#next")
        if step in ("", "submit") or any(self.relevant(f) for f in snap.fields) or self._entry or not go.count() \
                or "proceed" not in go.first.inner_text().lower():
            return False
        ctx.binds += binding_sentences(page.locator("#landingStrip").inner_text())
        go.first.click(timeout=10000)
        for _ in range(60):
            page.wait_for_timeout(250)
            if self._step(page) not in ("", step) and page.locator("#landingStrip #next, #landingStrip #previous").count():
                return True
        return False

    def _step(self, page: Page) -> str:
        at = page.locator("#steps a.step.current")
        return (at.first.get_attribute("data-file") or "") if at.count() else ""

    def _go_in(self, page: Page, ctx) -> None:
        here = site(page.url)
        address, password = accounts.login(ctx, here)
        st = accounts._state(ctx, here)
        st.passes += 1
        if st.passes > 2:
            raise Blocked("ApplicantPro 登录/注册没有成功，请手动投")
        with accounts._turn(page, here, st):
            if accounts.known(here, address):
                form = page.locator("#login")
                form.locator("#email").fill(address)
                form.locator("#password").fill(password)
                form.locator("[type=submit]").first.click()
                self._signed(page, signing_in=True)
            else:
                self._sign_up(page, ctx, address, password)
                accounts.remember(here, address, "程序注册")
        page.goto(self._form, wait_until="domcontentloaded", timeout=45000)
        settle(page, 2500)

    def _sign_up(self, page: Page, ctx, address: str, password: str) -> None:
        page.locator('a[href="/account/"]').first.click()
        form, name, contact = page.locator("form#apply"), ctx.profile["name"], ctx.profile["contact"]
        form.wait_for(timeout=30000)
        if form.locator("iframe[title*=captcha i], .g-recaptcha, .h-captcha, .cf-turnstile").count():
            raise Blocked("ApplicantPro 建账号要做真人验证，请手动投")
        home = contact["address"]
        for box, value in (("first_name", name["first"]), ("last_name", name["last"]), ("email", address), ("email_confirm", address),
                           ("contact_number", re.sub(r"^\+1\s*", "", str(contact["phone"]))), ("street1", home["street"]),
                           ("city", home["city"]), ("zip_code", str(home["zip"])), ("password", password), ("password_confirm", password)):
            form.locator(f"#{box}").fill(value)
        for box, want in (("country_id", {"label": home["country"]}), ("state_id", {"label": home["state"]}), ("contact_number_type", {"value": CELL}),
                          ("applicant_consent_approval", {"value": NO_TEXTS})):
            sel = form.locator(f"#{box}")
            if box == "country_id" and sel.locator("option:checked").inner_text().strip() == want["label"]:
                continue
            sel.select_option(**want, timeout=10000)
            page.wait_for_timeout(800 if box == "country_id" else 100)
        form.locator("#info_use_consent").check()
        form.locator("#submit_apply").click()
        self._signed(page)
        log.info("   ApplicantPro 建好了账号")

    def _signed(self, page: Page, signing_in: bool = False) -> None:
        end = time.monotonic() + accounts.ANSWER_WAIT
        while time.monotonic() < end:
            page.wait_for_timeout(500)
            try:
                if page.locator(SIGNED_IN).count():
                    return
                if parse_qs(urlsplit(page.url).query).get("error"):
                    raise Blocked("ApplicantPro 不接受 credentials.txt 的密码，请手动投")
                if signing_in and (box := page.locator("#login #email")).count() and not box.input_value():
                    raise Blocked("ApplicantPro 登录没有成功（回到了空的登录页），请手动投")
                if said := " ".join(page.locator("[id^=message_]:visible, .alert-danger:visible").all_inner_texts()).strip():
                    raise Blocked(f"ApplicantPro 没有让登录/注册：{' '.join(said.split())[:160]}")
            except PlaywrightError:
                pass  # on its way to another page
        raise Failed("ApplicantPro 登录/注册后没有动静")

    def _contact(self, page: Page) -> bool:
        """On an employer's site first visited: the profile's contact details again, no way round. Saved as they are, no text messages."""
        popup = page.locator(POPUP)
        if not popup.count():
            return False
        try:
            popup.wait_for(state="visible", timeout=2500)
        except PlaywrightError:
            return False
        texts = popup.locator("#applicant_consent_approval")
        if texts.count() and not texts.input_value():
            texts.select_option(NO_TEXTS)
        popup.locator("#info_use_consent").check()
        popup.locator("#verify_contact_info_button").click()
        try:
            popup.wait_for(state="hidden", timeout=20000)
        except PlaywrightError:
            raise Failed("ApplicantPro 的联系方式窗口保存不了：" + " ".join(popup.locator("[id^=message_]:visible").all_inner_texts())[:160]) from None
        settle(page, 1500)
        return True
