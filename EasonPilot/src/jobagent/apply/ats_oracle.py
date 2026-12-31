"""Oracle Recruiting Cloud (*.oraclecloud.com/hcmUI/CandidateExperience): an employer, Akamai, an employer ….

No password: the applicant types an email address, and an address the employer already knows is confirmed with a
six-digit code sent to it. The applicant agreed to codes being read from their mailbox and to accounts being made with
the job-search address. Everything else (a refusal by the site, a human check, a phone code) stops here."""
from __future__ import annotations

import calendar
import contextlib
import hashlib
import imaplib
import json
import logging
import os
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from .. import config
from ..resume import description, structured
from . import forms, resume_fill
from .adapters import (_APPLIED, _CLOSED, Adapter, Blocked, Failed, Skip, Unconfirmed, already_applied_reason, click_through,
                       dismiss_cookies, keep_posting)
from .forms import _STATES, Snapshot, best_option, fill_field, is_empty, load_dropdown_options, norm, snapshot, visible_option_texts
from .mail import Mailbox, _arrived, _close_name, _peek

log = logging.getLogger("jobagent")

CODE_WAIT = 120          # Oracle's mail server is slower than Greenhouse's
EMAIL, PIN = 'input[name="primary-email"]:visible', ".pin-code-input input:visible"
_FORM_URL = re.compile(r"/apply/section/\d+")
_MAINTENANCE = re.compile(r"(?i)currently undergoing (scheduled )?maintenance")
_GONE = re.compile(r"(?i)job (posting )?(is )?no longer (available|posted)|this job (is|has been) (unavailable|closed|removed)|"
                   r"(position|requisition) (is )?(no longer|not) available|job (was )?not found")
_HELD = re.compile(r"(?i)you previously applied for .{3,1500}? on (\d{1,2}/\d{1,2}/\d{4})\.? do you want to confirm your job application\?")
_TROUBLE = re.compile(r"(?i)went wrong|\berrors?\b|try again|unable to|\bsorry\b|(could|can) ?no?.?t (be )?(confirm|complet|submit|process)")
QUIET = 5  # seconds the page has to go on saying only "You already applied for this job"
_MUST_TICK = "e => e.required || e.getAttribute('aria-required') === 'true' || !!(e.closest('label') && e.closest('label').querySelector('[class*=required]'))"
_CONSENT = "#consent_prompt_submit:visible"   # Tealium's cookie banner: "Agree and Proceed"
_BY_EMAIL = re.compile(r"do you want to communicate by e-?mail instead", re.I)  # Greenwood Village South asks for a phone number first
# Says that the site turned the program away: "refused this operation ... apply by hand" read like the jobs that only wait for his click, though no
# click helps here, and the supervisor counted them as faults of ours. "网站拒绝" is what 找岗位/apply_jobs.py and manager.doors go by
_REFUSED = "网站拒绝程序访问（{status}），没有绕过，只能自己投"


_ADDRESS = {"country": "Country", "addressLine1": "Address Line 1", "addressLine2": "Address Line 2", "postalCode": "ZIP Code",
            "city": "City", "region2": "State", "region1": "County"}


def _place(name: str) -> set[str]:
    """The words of a place, St. = Saint: "Saint Louis (Ind City)" has all of "St. Louis City"."""
    return {"st" if w == "saint" else w for w in norm(name).split()}


def best_zip(options: list[str], address: dict) -> str | None:
    """Among "63101, St. Louis, Saint Louis (Ind City), MO" / "63101, University City, St Louis, MO": the applicant's own
    city and county, never just any place that shares the ZIP code."""
    rows = [(o, [p.strip() for p in o.split(",")]) for o in options]
    alone = next((o for o, p in rows if len(p) == 1 and re.fullmatch(rf"{str(address['zip'])[:5]}", p[0])), None)  # a list of nothing but ZIP codes
    rows = [(o, p) for o, p in rows if len(p) >= 3 and p[0][:5] == str(address["zip"])[:5] and _place(p[1]) == _place(address["city"])]
    county = _place(address.get("county") or "")
    if county and any(county <= _place(p[2]) for _, p in rows):
        rows = [(o, p) for o, p in rows if county <= _place(p[2])]
    rows.sort(key=lambda r: (r[1][1] != address["city"], len(r[0])))  # spelled as the applicant spells it first
    return rows[0][0] if rows else alone


def best_place(options: list[str], want: str, address: dict) -> str | None:
    """The applicant's city, state or county in a list of such: never the one of that name in another state, and "Saint Louis" before "Saint Louis Park"."""
    codes = {c for o in options for c in re.findall(r"\b[A-Z]{2}\b", o)} & set(_STATES)
    own = {c for c, name in _STATES.items() if norm(address["state"]) in (norm(c), norm(name))}
    others = {norm(name) for c, name in _STATES.items()} - {norm(_STATES[c]) for c in own}  # "Saint Louis, Michigan"
    rows = [o for o in options if _place(o) >= _place(want) and not (codes & set(re.findall(r"\b[A-Z]{2}\b", o)) - own)
            and not others & {norm(x) for x in re.split(r"\s*[,(]\s*|\s+[-–]\s+", o)[1:]}]
    return min(rows, key=lambda o: len(_place(o.split(",")[0])), default=None)


def _spellings(place: str) -> list[str]:
    """Yanfeng's list finds nothing for "St. Louis"."""
    return list(dict.fromkeys([place, re.sub(r"(?i)^st\.?\s+", "Saint ", place), re.sub(r"(?i)^(saint|st\.?)\s+", "St ", place)]))


def pod(url: str) -> str:
    """The employer's own name on Oracle's servers: "ibwujb.fa" for ibwujb.fa.ocs.oraclecloud.com, "jpmc.fa" …; its
    emails come from <pod>.sender@…oraclecloud.com."""
    return ".".join((urlsplit(url).hostname or "").lower().split(".")[:2])


# one everyday word left of a signature names nobody: "American Global Talent" isn't an employer
_COMMON = re.compile(r"(?i)(the )?(global|american?|first|united|national|general|international|us|usa|north|south|west|east|new|our|your|universal|allied|advanced)")


def identity_code(msg, address: str, site: str, company: str, since: datetime, by_time: bool = True) -> str | None:
    """The code in this message, if it is Oracle's "Confirm your identity" for this employer, sent to the applicant
    after the click. Never one from another employer, from an unverified sender, or taken from a link."""
    try:
        sender, to, sent = msg["From"].addresses[0], [a.addr_spec.lower() for a in msg["To"].addresses], msg["Date"].datetime
    except (AttributeError, IndexError, TypeError):
        return None
    auth = str(msg.get("Authentication-Results", ""))
    if address.lower() not in to or not sent or not since <= sent <= datetime.now(timezone.utc) + timedelta(minutes=1) \
            or not re.search(r"(?i)\bdmarc=pass\b", auth):
        return None
    if not re.search(r"(?i)confirm your identity|verif(y|ication)|pass ?code|\bcode\b", str(msg["Subject"])):
        return None
    text = ""
    for part in msg.walk():
        if part.is_attachment() or part.get_content_type() not in ("text/plain", "text/html"):
            continue
        body = part.get_content()
        text += "\n" + (BeautifulSoup(body, "html.parser").get_text("\n", strip=True) if part.get_content_type() == "text/html" else body)
    text = " ".join(re.sub(r"https?://\S+", "", text).split())
    from_oracle = sender.domain.lower().endswith((".oraclecloud.com", ".cloud.oracle.com")) and sender.username.lower().startswith(site + ".")  # the second: BCBSM
    # Oracle's one address for everybody, signed by a daughter: "Holland America Group" for an employer's Princess. Known by its time then;
    # two such mails with different codes are still two codes, and neither is used. "DANY Recruitment" <noreply@oracle.com> is the Manhattan
    # District Attorney's Office.
    from_oracle = from_oracle or by_time and (sender.addr_spec.lower() in ("no-reply@oracle.com", "noreply@oracle.com") and sent <= since + timedelta(seconds=25))
    # an employer may send Oracle's mails from its own address: then it must sign with its name
    named = re.findall(r"(?i)\b(?:sincerely|regards|thank you|thanks),?\s+(.{2,60}?)(?:(?: global)? (?:recruiting|careers|talent)|\s+team|[.,]|$)", text)
    if not from_oracle and not (company and any(_close_name(n, company) and not _COMMON.fullmatch(n.strip()) for n in named)):
        return None
    codes = set(re.findall(r"(?i)\b(?:pass)?code\b[^0-9]{0,40}\b(\d{6})\b", text))
    return codes.pop() if len(codes) == 1 else None


def wait_for_code(box: Mailbox, site: str, company: str, since: datetime, timeout: int = CODE_WAIT) -> str | None:
    """Poll the mailbox (read-only) for the one code this click asked for. Two different ones: neither is used."""
    since = since.replace(microsecond=0) - timedelta(seconds=2)
    deadline, checked, found, guessed = time.monotonic() + timeout, set(), {}, set()
    day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
    with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=15) as m:
        m.login(box.address, box.app_password)
        while time.monotonic() < deadline:
            if m.select("INBOX", readonly=True)[0] != "OK":
                return None
            _, data = m.uid("search", None, f'(SINCE "{day}")')
            for uid in _arrived(m, [u for u in (data[0] or b"").split() if u not in checked], since):
                checked.add(uid)
                header = _peek(m, uid, "HEADER.FIELDS (FROM TO SUBJECT DATE AUTHENTICATION-RESULTS)")
                sender = str(header["From"] or "").lower()
                if not header["Date"] or not header["Date"].datetime or header["Date"].datetime < since \
                        or not re.search(r"(?i)identity|verif|code", str(header["Subject"] or "")):
                    continue  # other people's mail: its body is never opened
                msg = _peek(m, uid, "")
                if (code := identity_code(msg, box.address, site, company, since, by_time=False)):
                    found[code] = sender
                elif site and (code := identity_code(msg, box.address, site, company, since)):
                    guessed.add(code)
            if len(found) > 1:
                return None
            if found:
                return next(iter(found))
            # known by its time only: not before that time is over, another employer's late mail may have come first
            if guessed and time.monotonic() > deadline - timeout + 27:
                return guessed.pop() if len(guessed) == 1 else None
            time.sleep(1.5)
    return None


_SIZE = """() => { const all = [...document.querySelectorAll('input, textarea, select, button')].filter((e) => e.offsetParent);
  return [all.length, all.filter((e) => e.value || e.checked || e.getAttribute('aria-pressed') === 'true' || e.getAttribute('aria-checked') === 'true').length].join() }"""


def _drawn(page: Page, still: int, first: str = "body", most: int = 40) -> None:
    """Until the page has stopped adding boxes and saved answers, instead of a fixed wait each time: opening one application
    took 26 s, 18 of them standing still. `first` has to be there before the count starts: the form's address
    comes up to a second before the form, and an empty page doesn't change either."""
    last, same = None, 0
    for _ in range(most):
        now = page.evaluate(_SIZE) if page.locator(first).count() else None
        same = same + 1 if now is not None and now == last else 0
        if same >= still:
            return
        last = now
        page.wait_for_timeout(200)


# the start of each question's own text, for rows with nothing typed, picked or ticked
_EMPTY_ROWS = """es => es.filter((e) => ![...e.querySelectorAll('input, textarea, select')].some((i) => /radio|checkbox/.test(i.type) ? i.checked : i.value)
    && !e.querySelector('[aria-checked="true"], [aria-pressed="true"]'))
  .map((e) => (e.querySelector('.input-row__label--required').innerText || '').replace(/\\s+/g, ' ').replace(/[ *]+$/, '').trim().slice(0, 80))"""


def _shown(tiles) -> list[str]:
    return [" ".join(t.split()) for t in tiles.all_inner_texts()]


def _put_there(site: str, part: str, entries: list[dict], shown: list[str], save: bool = False) -> bool:
    """Does the page show just what the program made of this resume's jobs or schools on an earlier visit? `save`: note it.
    The words of the resume can't tell: an employer's lists have neither the school nor the major, so Nanjing University stands
    there as "Applied Mathematics, Other - Not Listed", without dates, and went in a second time."""
    path = config.DATA_DIR / "oracle_history.json"
    try:
        have = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = {}
    ours = {"resume": hashlib.sha1(json.dumps(entries, sort_keys=True, default=str).encode()).hexdigest(), "shown": sorted(shown)}
    if save:
        have[f"{site}:{part}"] = ours
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_name(f"{path.name}.{os.getpid()}")
        new.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(new, path)
    return have.get(f"{site}:{part}") == ours


_TILE, _NEW_TILE = ".apply-flow-profile-item-tile", ".apply-flow-profile-item-tile__new-tile"
_SECTIONS = {"experience": ("add experience", "工作经历", "Work Experience"), "education": ("add education", "教育经历", "Education")}


def _job_answer(f: dict, job: dict):
    label = norm(f["label"])
    if re.match(r"(employer|company)( name)?$", label):
        return job["company"]
    if re.match(r"(job |business )?title$|position( title)?$", label):
        return job.get("title")
    if re.match(r"current(ly)? (job|employer)$|i currently work here$", label):
        return True if job.get("end") == "present" else None
    if re.match(r"(employer )?country$", label):
        return resume_fill.country(job)
    if re.match(r"(achievements|responsibilities|(job )?description)$", label):
        return description(job, f.get("maxlength"))
    return _month_or_year(label, job)


def _school_answer(f: dict, school: dict):
    label = norm(f["label"])
    if re.match(r"(school|university|educational establishment)( name)?$", label):
        return school["school"]
    if re.match(r"degree( name)?$", label):
        return [school.get("degree", ""), *resume_fill.degree_words(school.get("level"))]
    if re.match(r"major$|area of study$", label):
        return school.get("field")
    if re.match(r"country$", label):
        return resume_fill.country(school) or ("United States" if re.search(r", [A-Z]{2}$", school.get("location") or "") else None)
    if label == "gpa":
        return re.sub(r"\s*/.*$", "", school.get("gpa") or "") or None
    if re.match(r"graduated$|did you graduate$", label):
        return True if school.get("end", "9999") < datetime.now().strftime("%Y-%m") else None
    return _month_or_year(label, school)


def _lit(page: Page, f: dict) -> bool:
    """A pressed pill shows it a moment later, and the press is lost when the next box is typed into before that: Yanfeng's
    Degree came out empty in three applications, and both schools were left to the resume."""
    on = page.locator(f'[data-ja-id="{f["id"]}"] :is([aria-checked="true"], [aria-pressed="true"])')
    for _ in range(15):
        if on.count():
            return True
        page.wait_for_timeout(100)
    return False


def _month_or_year(label: str, entry: dict):
    m = re.match(r"(start|end) date (month|year)$", label)
    day = re.match(r"(\d{4})-(\d{2})$", str(entry.get(m.group(1)) or "")) if m else None
    return None if not day else day.group(1) if m.group(2) == "year" else calendar.month_name[int(day.group(2))]


class Oracle(Adapter):
    name = "oracle"
    redraws_steps = True
    NEXT = re.compile(r"(?i)^(next|continue|save and continue)$")
    SUBMIT = re.compile(r"(?i)^submit( application)?$")

    def open(self, page: Page, row, ctx, read) -> None:
        refused = self._refused
        page.on("response", lambda r: refused.append(r.status) if r.status in (401, 403, 429) and
                re.search(r"recruitingCE(VerificationTokens|JobApplication|CandidateVerif)", r.url) else None)
        page.goto(row["url"], wait_until="domcontentloaded", timeout=45000)
        apply = page.get_by_role("button", name=re.compile(r"^apply( now)?$", re.I)).or_(
            page.get_by_role("link", name=re.compile(r"^apply( now)?$", re.I))).first
        # Blue Cross of Michigan's own design: the browser's list of buttons doesn't have it, though it stands there
        unlisted = page.locator(".apply-now-button:visible", has_text=re.compile(r"^\s*apply( now)?\s*$", re.I))
        for n in range(80):  # a single-page app: the posting is drawn a few seconds after the page has loaded
            page.wait_for_timeout(250)
            if n > 8 and not apply.count() and unlisted.count() == 1:  # of two, nobody knows which is this job's
                apply = unlisted
            if apply.count() and apply.is_visible():
                break
            if _GONE.search(page.locator("body").inner_text()[:3000]):
                raise Skip("岗位已关闭或不再接受申请")
            if _MAINTENANCE.search(page.locator("body").inner_text()[:3000]):
                raise Failed("网站在维护，过几个小时程序自己再试")  # manager.after_maintenance
        else:
            raise Failed("Oracle 页面上没有找到 Apply 按钮")
        keep_posting(page, ctx)
        for n in range(3):  # the cookie banner may be drawn after the button, over it
            dismiss_cookies(page, read(page, None))
            if (agree := page.locator(_CONSENT)).count():  # a link, so not among the page's buttons
                agree.first.click(timeout=3000)
            try:
                apply.click(timeout=6000)
                break
            except PlaywrightError:
                if n == 2:
                    raise
        self._wait(page, refused)
        coded = False
        for _ in range(3):  # the email page, then perhaps the code page
            if _FORM_URL.search(page.url):
                break
            if page.locator(EMAIL).count():
                self._give_email(page, ctx)
                self._wait(page, refused, left=EMAIL)
            elif page.locator(PIN).count():
                if coded:  # another code was asked for at the same moment, which cancels the first
                    raise Blocked(f"Oracle 没有接受验证码：{self._message(page) or '页面没有说明原因'}")
                coded = True
                self._give_code(page, ctx, refused)
                self._wait(page, refused, left=PIN)
            else:
                break
        # An employer says "You already applied for this job." at the form's own address, beside a chat window with a box to type in
        told = _APPLIED.search(page.locator("body").inner_text()[:3000]) and not page.locator(".input-row:visible").count()
        if told:  # its question may come after the heading, and so may the form
            for _ in range(20):
                if self.waits_for_yes(page) or page.locator(".input-row:visible").count():
                    break
                page.wait_for_timeout(250)
            told = not page.locator(".input-row:visible").count()
        if (told or not _FORM_URL.search(page.url)) and not self.waits_for_yes(page):
            self._explain(page)

    # -------------------------------------------------------------- sent, but held back by the site

    def finish_by_mail(self, page: Page, snap: Snapshot, ctx, since: datetime) -> bool:
        """"You're almost done": an address the employer hasn't seen before is asked for its code only after Submit."""
        if not page.locator(PIN).count():
            return False
        ctx.oracle_asked = since
        self._refused.clear()
        try:
            self._give_code(page, ctx, self._refused)
        except Failed as e:  # the page broke down after the code had been typed: it may have been taken
            raise Unconfirmed(f"点了提交，填网站发来的验证码时页面出错，不确定申请交上没有，请查邮箱确认：{e}") from None
        except Blocked as e:
            raise Blocked(f"点了提交，但要填网站发来的验证码才算交上：{e}。申请没有交上，挂在网站上等确认") from None
        self._confirming = True
        return True

    def waits_for_yes(self, page: Page) -> tuple[dict, str] | None:
        """"You previously applied … on 12/25/2026. Do you want to confirm your job application?" REMOVE / CONFIRM → the button and the date."""
        text = " ".join(page.locator("body").inner_text()[:3000].split())
        if not (m := _HELD.search(text)):
            return None
        yes = [b for b in snapshot(page, None).buttons if re.fullmatch(r"(?i)confirm", b["text"].strip())]
        return (yes[0], m.group(1)) if len(yes) == 1 else None

    def say_yes(self) -> None:
        self._confirming = True

    def is_success(self, snap: Snapshot) -> bool:
        if super().is_success(snap):
            return not any(re.fullmatch(r"(?i)verify", b["text"].strip()) for b in snap.buttons)  # a thank-you over the boxes for the code
        # the yes or the code given, the page may only stop asking. It also stops while it waits for the site's answer, and that can be a no
        text = " ".join(snap.text.split())
        asks = _HELD.search(text) or any(re.fullmatch(r"(?i)confirm|remove|verify", b["text"].strip()) for b in snap.buttons)
        if not self._confirming or asks or self._refused or any(not _APPLIED.search(e) for e in snap.errors) or _TROUBLE.search(text[:3000]) or not _APPLIED.search(text[:3000]):
            self._quiet_since = None
            return False
        self._quiet_since = self._quiet_since or time.monotonic()
        return time.monotonic() - self._quiet_since >= QUIET

    # -------------------------------------------------------------- the form

    def __init__(self):
        self._mine: set[str] = set()      # fields of the address block, filled by _fill_address
        self._address_noted = False
        self._history: dict[str, int] = {}  # sections of past jobs / schools dealt with, and how many the resume has
        self._took: dict[str, str] = {}  # of the entry being added: what the site's lists had in place of the resume's words
        self._us = False                  # the applicant's phone is a U.S. one: "+1" is already right
        self._refused: list[int] = []     # the server's own no to a code or an application
        self._quiet_since: float | None = None  # since when the page has said nothing but "already applied"
        self._confirming = False          # the yes to an application that was held back has been given

    def relevant(self, f: dict) -> bool:
        # reading a resume into the form adds and overwrites answers; the resume itself has its own box further down
        return super().relevant(f) and not (f["kind"] == "file" and re.search(r"(?i)import your (profile|information)", f.get("label") or ""))

    def filled(self, f: dict) -> bool:
        return f["id"] in self._mine or (f["kind"] == "email" and bool(f.get("value"))) or (  # the address typed on the first page
            f.get("label") == "Country code" and f.get("value") == "+1" and self._us)

    def prepare(self, page: Page, ctx) -> bool:
        self._us = bool(re.match(r"(?i)united states", str((ctx.profile["contact"].get("address") or {}).get("country") or "")))
        changed = super().prepare(page, ctx)
        changed = self._drop_old_resume(page, ctx) or changed
        changed = self._fill_address(page, ctx) or changed
        return self._add_history(page, ctx) or changed

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        """What was typed or picked is still there, and the page marks nothing as wrong: a red "Enter a valid number."
        beside an optional box stops the submission without being a missing answer."""
        given = {(q["label"], q.get("nth", 0)): q for q in ctx.qa if q["kind"] in ("combobox", "buttons", "text", "tel") and not q.get("error") and q["value"]}
        lost = [f["label"] for f in snap.fields if (f.get("label"), f.get("nth", 0)) in given and is_empty(f)]
        late = ["页面上的简历是上次留下的，不是这次上传的"] if self._old_resume(page, ctx) else []  # drawn after prepare() had looked
        return super().check(page, snap, ctx) + late + [f"「{x[:60]}」填过，但页面上是空的" for x in lost] + self._marked(page) + self._too_many(page)

    def check_before_submit(self, page: Page, ctx) -> list[str]:
        return self._marked(page) + self._not_looked_at(page) + self._too_many(page)

    def only_adds(self, page: Page) -> bool:
        return any(self._section(page, part).is_visible() for part in _SECTIONS)

    def _not_looked_at(self, page: Page) -> list[str]:
        """Entries on a page where nothing was done about them, most likely left by an earlier visit: they would go in with this
        application. A list that is empty may stay so, the resume has it all."""
        out = []
        for part, (_, called, _) in _SECTIONS.items():
            box = self._section(page, part)
            if part in self._history or not box.count():
                continue
            if (n := box.locator(_TILE).count()):
                out.append(f"表上有 {n} 条{called}没有核对过，多半是上次留下的")
            else:
                log.info("   %s：这一栏一直没有显示出来，没有填，留给简历", called)
        return out

    def page_says_empty(self, page: Page) -> list[str]:
        said = page.locator(".input-row:visible:not(.input-row--filled):has(.input-row__label--required)").evaluate_all(_EMPTY_ROWS)
        half = [f"没填完的一条经历（{' '.join(t.split())[:60]}）" for t in page.locator(f"{_TILE}[class*=invalid]:visible").all_inner_texts()]
        return [t for t in dict.fromkeys(said) if t] + half

    def _marked(self, page: Page) -> list[str]:
        said = page.locator(".input-row--invalid:visible").evaluate_all(
            "es => es.map((e) => (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 160))")
        return [f"页面标红：{t}" for t in dict.fromkeys(said) if t]

    def _old_resume(self, page: Page, ctx):
        """The button that removes a resume this application did not upload, or None."""
        if any(q["kind"] == "file" and re.search(r"(?i)resume|\bcv\b", q["label"]) and not q.get("error") for q in ctx.qa):
            return None
        old = page.get_by_role("button", name=re.compile(r"^remove resume", re.I))
        return old.first if old.count() else None

    def _drop_old_resume(self, page: Page, ctx) -> bool:
        """The employer keeps the resume of an earlier visit. All of the applicant's resumes have the same file name, so
        it can't be told from this job's: remove it, and this job's own is uploaded."""
        if (old := self._old_resume(page, ctx)) is None:
            return False
        old.click(timeout=5000)
        page.wait_for_timeout(1500)
        log.info("   移除了上次留下的简历，重新上传这个岗位的")
        return True

    def _section(self, page: Page, part: str):
        button = re.compile(rf"^\s*{_SECTIONS[part][0]}\s*$", re.I)
        return page.locator(".profile-item-container", has=page.locator(_NEW_TILE, has_text=button)).first

    def _add_history(self, page: Page, ctx) -> bool:
        """Jobs and schools of the resume, one at a time through the small form that ADD EXPERIENCE / ADD EDUCATION opens.
        What an earlier visit left is cleared first, unless it is exactly what this resume gave then. Both sections are
        optional, so an entry that won't go in is left out: the resume itself has it."""
        changed = False
        for part, name, answer in (("experience", "company", _job_answer), ("education", "school", _school_answer)):
            box, (_, called, label) = self._section(page, part), _SECTIONS[part]
            # Tradeweb and an employer ask on four pages and have all of them drawn, the later ones hidden: each when its page is shown
            if part in self._history or not box.count() or not box.is_visible():
                continue
            entries, tiles, site = (structured(ctx.row["resume"]) or {}).get(part) or [], box.locator(_TILE), pod(page.url)
            self._history[part] = len(entries)  # tried once, whatever comes of it
            if not entries:
                continue
            notes = [{"label": f"{label} {n}", "kind": "text", "basis": "resume-data", "error": None, "nth": 0,
                      "value": f"{e[name]} · {e.get('title') or e.get('degree')} · {e.get('start')} – {e.get('end')}"} for n, e in enumerate(entries, 1)]
            if _put_there(site, part, entries, _shown(tiles)):
                ctx.qa += [{**n, "basis": "resume-data（页面上已填好）"} for n in notes]
                continue
            if (old := tiles.count()):
                self._drop(page, tiles, list(range(old)))
                log.info("   清掉了上次留下的 %d 条%s，照简历重新填", old, called)
            changed, added = True, 0
            for entry, note in zip(entries, notes):
                self._took = {}
                why = self._add_one(page, box, entry, answer)
                for _ in range(24):  # drawn a moment after the small form has closed
                    if why or tiles.count() > added:
                        break
                    page.wait_for_timeout(250)
                else:
                    why = "添加以后页面上没有这一条"
                took = "、".join(f"{k} = {v}" for k, v in self._took.items())  # what its lists had instead: the entry shows that, not the resume's words
                log.info("   %s：%s%s", called, entry[name], f"没加上（{why}），留给简历" if why else "已加上" + (f"（页面上选的：{took}）" if took else ""))
                if not why:
                    note = {**note, "value": f"{note['value']} · 页面上选的：{took}"} if took else note
                    added += 1
                    ctx.qa.append(note)
            if added == len(entries) == tiles.count():
                _put_there(site, part, entries, _shown(tiles), save=True)
        return changed

    def _too_many(self, page: Page) -> list[str]:
        """More jobs or schools on the page than the resume has, or the same one twice. It is looked at again next time."""
        out = []
        for part, n in list(self._history.items()):
            box = self._section(page, part)
            shown = _shown(box.locator(_TILE)) if n and box.count() else []
            if len(shown) > n or len(set(shown)) < len(shown):
                del self._history[part]
                out.append(f"{_SECTIONS[part][1]}在页面上有 {len(shown)} 条" + (f"，简历只有 {n} 条" if len(shown) > n else "，有两条一模一样"))
        return out

    def _drop(self, page: Page, tiles, which: list[int]) -> bool:
        """Delete these entries, also one left half-filled ("Fields to fix: 1"), which would block Submit."""
        for i in reversed(which):
            before = tiles.count()
            tiles.nth(i).locator(".apply-flow-profile-item-tile__delete-icon").first.click(timeout=5000)  # it asks nothing, and takes a second
            for _ in range(20):
                page.wait_for_timeout(250)
                if tiles.count() < before:
                    break
            else:
                raise Failed("Oracle：删不掉上次留下的经历，没有接着填")
        return bool(which)

    def _add_one(self, page: Page, box, entry: dict, answer) -> str:
        """"" once the small form took the entry, else why not; the form is closed either way, or it stays as a half-filled entry."""
        form, why = box.locator(".profile-item-content--form:visible"), ""
        try:
            box.locator(_NEW_TILE).first.click(timeout=5000)
            form.first.wait_for(timeout=5000)
            page.evaluate("() => document.querySelectorAll('[data-entry]').forEach((e) => e.removeAttribute('data-entry'))")
            form.first.evaluate("e => e.setAttribute('data-entry', '')")
            given, said = {}, {}
            for again in range(2):
                for f in snapshot(page, "[data-entry]").fields:
                    names = []
                    value = given.get(f["label"], answer(f, entry)) if again else answer(f, entry)
                    if isinstance(value, list):  # names of one thing: the one its list has
                        load_dropdown_options(page, [f])
                        if f["kind"] == "text" and not f.get("options"):  # Technip Energies has a plain box, and takes no application without a school
                            names, value = value, value[1] if len(value) > 1 else value[0] or None
                            forms._mark_options(page)
                        else:
                            value = next((o for v in value if (o := best_option(v, [x for x in f.get("options") or [] if not resume_fill.only_a_certificate(x)], fuzzy=False))), None)
                    if value is None and f.get("required"):
                        listed = "、".join(str(x) for x in f.get("options") or [])[:300]  # Technip's degrees were none of ours, and nothing said what they were
                        why = f"必填的「{f['label']}」答不了，" + (f"它的选项：{listed}" if listed else "没读到它的选项")
                    elif value is not None and is_empty(f):
                        if f["kind"] == "buttons" and f["label"] in given and not said[f["label"]] and _lit(page, f):
                            continue  # slower still: pressed once more, it would go out again
                        given[f["label"]] = value
                        said[f["label"]] = fill_field(page, f, value, lambda v: None)
                        if names and forms._settled(page, 700) and page.evaluate(forms._NEW_OPTION_JS):  # no plain box after all: what is only typed there is lost, or turns into its first hit
                            hits = [t for t in visible_option_texts(page) if not resume_fill.only_a_certificate(t)]
                            if (own := next((o for v in names if v and (o := best_option(v, hits, fuzzy=False))), None)) and forms._click_text(page, own):
                                f["picked"] = own if norm(own) != norm(value) else None
                        self._took.pop(f["label"], None)  # the second time round it may be the very school asked for
                        if f.get("picked") and not said[f["label"]]:
                            self._took[f["label"]] = str(f["picked"])
                        if f["kind"] == "buttons" and not said[f["label"]]:
                            _lit(page, f)
                if why:
                    break
            empty = [f["label"] for f in snapshot(page, "[data-entry]").fields if f["label"] in given and is_empty(f)]
            why = why or ("这几格填不上：" + "、".join(f"{x}（要填 {str(given[x])[:60]!r}，{said.get(x) or '填了又空了'}）" for x in empty) if empty else "")
            if not why:
                box.locator("button:visible", has_text=re.compile(r"^\s*(add|save|update)\b", re.I)).last.click(timeout=5000)
                form.first.wait_for(state="hidden", timeout=8000)
                return ""
        except PlaywrightError as e:
            why = str(e).splitlines()[0][:80]
        try:
            box.locator("button:visible", has_text=re.compile(r"^\s*cancel\s*$", re.I)).first.click(timeout=3000)
            form.first.wait_for(state="hidden", timeout=5000)
        except PlaywrightError:
            pass
        return why

    def _fill_address(self, page: Page, ctx) -> bool:
        """Country, ZIP, city, state and county depend on each other: the ZIP's own list ("63101, St. Louis, Saint Louis
        (Ind City), MO") sets the rest in one pick, where typing them one by one clears the others."""
        a = ctx.profile["contact"].get("address") or {}
        box = lambda name: page.locator(f'.address-form-element [name="{name}"]:visible, [name="{name}"]:visible').first  # noqa: E731
        have = [n for n in _ADDRESS if box(n).count()]
        if not a or "addressLine1" not in have:
            return False
        value = lambda n: box(n).input_value().strip()  # noqa: E731
        changed = False
        if "country" in have and norm(value("country")) != norm(a["country"]):
            changed = self._pick(page, box("country"), a["country"], lambda ts: next((t for t in ts if norm(t) == norm(a["country"])), None)) or changed
            page.wait_for_timeout(1500)
            have = [n for n in _ADDRESS if box(n).count()]
        if "postalCode" in have and value("postalCode")[:5] != str(a["zip"])[:5]:
            changed = self._pick(page, box("postalCode"), str(a["zip"]), lambda ts: best_zip(ts, a)) or changed
            page.wait_for_timeout(1500)
        for name, want in (("city", a["city"]), ("region2", a["state"]), ("region1", a.get("county") or "")):
            if name in have and want and not value(name):
                changed = any(self._pick(page, box(name), w, lambda ts: best_zip(ts, a) or best_place(ts, want, a)) for w in _spellings(want)) or changed
                page.wait_for_timeout(800)
        if "postalCode" in have and not value("postalCode"):  # Yanfeng asks for it last, and lists it once the city is known
            changed = self._pick(page, box("postalCode"), str(a["zip"]), lambda ts: best_zip(ts, a)) or changed
        for name, want in (("addressLine1", a["street"]), ("addressLine2", a.get("line2") or "")):
            if name in have and want and norm(value(name)) != norm(want):
                box(name).click(timeout=5000)
                box(name).fill("")
                page.keyboard.type(want, delay=30)
                page.wait_for_timeout(1200)
                page.keyboard.press("Escape")  # its suggestions are in capitals, without the unit
                page.keyboard.press("Tab")
                page.wait_for_timeout(500)
                changed = True
        snapshot(page, None)  # the pick draws city, state and county anew, without the mark they are known by: County was then "corrected"
        # to another one, which emptied the ZIP code or moved it to the next town's
        self._mine = {i for n in have if value(n) and (i := box(n).get_attribute("data-ja-id"))}
        if changed and not self._address_noted:
            self._address_noted = True
            for n in have:
                ctx.qa.append({"label": f"Address — {_ADDRESS[n]}", "kind": "text", "value": value(n), "basis": "profile", "error": None, "nth": 0})
        return changed

    def _pick(self, page: Page, box, typed: str, choose) -> bool:
        """Type into one of Oracle's search-and-pick boxes and click the option `choose` returns. False: nothing suitable. The list that
        stood there before the search answers can go under the click."""
        box.scroll_into_view_if_needed(timeout=5000)
        box.click(timeout=5000)
        box.fill("")
        page.keyboard.type(typed, delay=50)
        before = None
        for _ in range(12):
            page.wait_for_timeout(500)
            texts = visible_option_texts(page)
            if texts == before and (opt := choose(texts)):
                try:
                    page.locator(f'[data-ja-opt="{texts.index(opt)}"]').first.click(timeout=2000)
                except PlaywrightError:
                    before = None
                    continue
                page.wait_for_timeout(500)
                return True
            before = texts
        page.keyboard.press("Escape")
        return False

    # -------------------------------------------------------------- signing in with the address

    def _wait(self, page: Page, refused: list, left: str = "") -> None:
        """Until the page asks for something we know, or has reached the form. `left`: the boxes just answered; they can
        flash up once more while the page changes."""
        swapped, again = 0, 0
        for n in range(100):
            page.wait_for_timeout(250)
            if refused:
                raise Blocked(_REFUSED.format(status=refused[-1]))
            if not left and swapped < 2 and n >= again and not _FORM_URL.search(page.url) and not page.locator(f"{EMAIL}, {PIN}").count() \
                    and (by_email := page.get_by_text(_BY_EMAIL).first).is_visible():
                with contextlib.suppress(PlaywrightError):  # the page may be changing just now
                    by_email.click(timeout=2000)  # the codes come to the mailbox, never to the phone
                swapped, again = swapped + 1, n + 32  # a second press while the page is still on its way would switch back
                continue
            if _FORM_URL.search(page.url) or (left != PIN and page.locator(PIN).count()) or (not left and page.locator(EMAIL).count()):
                if _FORM_URL.search(page.url):
                    _drawn(page, 5, ".input-row")
                else:
                    _drawn(page, 1)
                if refused:
                    raise Blocked(_REFUSED.format(status=refused[-1]))
                return
            if snapshot(page, None).captcha:  # JP Morgan: pictures to pick, right after the email address
                raise Blocked("网站要求人机验证（选图片），没有绕过，请手动投")
            if self._message(page) or _APPLIED.search(page.locator("body").inner_text()[:3000]):
                return

    def _message(self, page: Page) -> str:
        loc = page.locator(".notifications__item:visible, .input-row__validation:visible")
        try:
            return " ".join(" ".join(loc.all_inner_texts()).split())[:200]
        except PlaywrightError:
            return ""

    def _explain(self, page: Page) -> None:
        text = page.locator("body").inner_text()[:4000]
        if (m := _APPLIED.search(text)):
            if re.search(r"(?i)confirm your (job )?application", text) or page.get_by_role("button", name=re.compile(r"^\s*remove\s*$", re.I)).count():
                raise Blocked("网站上有一份申请等着确认，程序没看懂它的问法：请本人看过再点 Confirm（不要点 Remove）")
            raise Skip(already_applied_reason(m.group(1) or ""))
        if _CLOSED.search(text):
            raise Skip("岗位已关闭或不再接受申请")
        raise Blocked(f"Oracle：填了邮箱以后没有进入申请表：{self._message(page) or '页面没有说明原因'}")

    def _give_email(self, page: Page, ctx) -> None:
        address = ctx.profile["contact"]["email"].strip()
        page.locator(EMAIL).first.fill(address)  # the hidden "honeypot" box beside it stays empty, as for anyone
        box = page.locator("#legal-disclaimer-checkbox")
        # An employer words it as "I agree to receive recruiting related messages": ticked only where one can't apply without it
        if box.count() and not box.is_checked() and box.evaluate(_MUST_TICK):
            label = page.locator('label[for="legal-disclaimer-checkbox"]').first
            text = " ".join(label.inner_text().split())
            label.click(position={"x": 6, "y": 6}, timeout=5000)
            page.wait_for_timeout(800)
            agree = page.get_by_role("button", name=re.compile(r"^(i )?(agree|accept)$", re.I))
            if not box.is_checked() and agree.count():  # some sites show the terms first
                agree.last.click(timeout=5000)
                page.wait_for_timeout(800)
            if not box.is_checked():
                raise Failed("Oracle：没能勾选申请条款")
            ctx.qa.append({"label": text, "kind": "checkbox_single", "value": "勾选", "basis": "rule", "error": None, "nth": 0})
            log.info("   勾选了申请条款：%s", text[:80])
        ctx.oracle_asked = datetime.now(timezone.utc)
        click_through(page, page.get_by_role("button", name=re.compile(r"^next$", re.I)).last)

    def _give_code(self, page: Page, ctx, refused: list) -> None:
        """An address this employer has seen before: type the code it has just sent there."""
        from .. import code_access
        text = page.locator("body").inner_text()
        address = ctx.profile["contact"]["email"].strip().lower()
        if re.search(r"(?i)sent (to|via|by) [^.]{0,40}(phone|mobile|text|sms)", text) or address not in text.lower():
            raise Blocked("Oracle 的验证码没有发到申请邮箱，需要本人处理")
        if re.search(r"(?i)maximum|too many attempts", text):
            raise Blocked("Oracle：验证码次数用完了，过一阵再试或手动投")
        box = code_access.mailbox(address) or ctx.mailbox
        if box is None or box.address.strip().lower() != address:
            raise Blocked("未设置验证码邮箱，或和申请邮箱不一致，可运行 jobagent setup-codes")
        asked = getattr(ctx, "oracle_asked", None) or datetime.now(timezone.utc)
        log.info("   等待 Oracle 发来的邮箱验证码……")
        ctx.code_active = True  # no screenshot while a code is on the page
        try:
            ours = (urlsplit(page.url).hostname or "").lower().endswith(".oraclecloud.com")
            code = wait_for_code(box, pod(page.url) if ours else "", ctx.row["company"], asked)
        except (OSError, imaplib.IMAP4.error):
            raise Blocked("读取验证码邮件失败，请用 jobagent check --mail 检查授权") from None
        if not code:
            raise Blocked("没有收到能唯一对上这家公司的验证码")
        try:
            boxes = page.locator(PIN)
            if boxes.count() != len(code):
                raise Blocked("验证码长度和页面要求不一致")
            for i, digit in enumerate(code):
                boxes.nth(i).fill(digit)
            page.wait_for_timeout(600)
            go = page.get_by_role("button", name=re.compile(r"^(verify|confirm|submit|continue|next)$", re.I))
            if page.locator(PIN).count() and go.count():
                click_through(page, go.last, 8000)
            for _ in range(80):
                page.wait_for_timeout(250)
                if refused:
                    raise Blocked(_REFUSED.format(status=refused[-1]))
                if not page.locator(PIN).count():
                    break
            else:
                raise Blocked("Oracle 没有接受验证码")
        except PlaywrightError as e:
            raise Failed(f"填 Oracle 验证码时页面出错：{type(e).__name__}") from None
        ctx.code_active = False
        log.info("   验证码通过")
