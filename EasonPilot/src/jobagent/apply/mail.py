"""Read verification codes / links from Gmail over IMAP. For codes alone use jobagent setup-codes on macOS.

.env:
  GMAIL_ADDRESS=you@gmail.com
  GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx   # Google Account → Security → 2-Step Verification → App passwords
"""
from __future__ import annotations

import email
import html
import imaplib
import os
import re
import ssl
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email import policy
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup
from dotenv import load_dotenv

from .. import config


CODE_TIMEOUT = 60  # the applicant's limit per application
# All 16 codes/23 were sent 0-1 s after the click, and submissions were at least 77 s apart, so the time
# tells applications apart better than the name does (the applicant's idea).
SENT_WITHIN = 15
TIME_AFTER = 10  # how long to look for the exact name before the time decides
CLOSE_NAME_AFTER = 20


class Mailbox:
    def __init__(self, address: str, app_password: str):
        self.address, self.app_password = address, app_password
        self._handed_out: set[str] = set()   # codes/links already used by some worker: never reuse one
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, default_address: str) -> "Mailbox | None":
        load_dotenv(config.ROOT / ".env")
        pw = os.environ.get("GMAIL_APP_PASSWORD")
        return cls(os.environ.get("GMAIL_ADDRESS") or default_address, pw.replace(" ", "")) if pw else None

    def _messages(self, sender: str, since: datetime, naming: str = "") -> list[tuple[datetime, str, str]]:
        out = []
        with imaplib.IMAP4_SSL("imap.gmail.com", timeout=30) as m:
            m.login(self.address, self.app_password)
            m.select("INBOX", readonly=True)
            day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
            nums = set()  # those that name the site have places of their own: 35 later Workday emails hid one of 2 h ago
            for what, last in ((f'FROM "{sender}"', 30), *([(f'TEXT "{naming}"', 15)] if naming else [])):
                _, data = m.search(None, f'(SINCE "{day}" {what})')
                nums.update((data[0].split() if data and data[0] else [])[-last:])
            for num in sorted(nums, key=int):
                _, msg_data = m.fetch(num, "(RFC822)")
                msg = email.message_from_bytes(msg_data[0][1])
                try:
                    sent = _sent(msg)
                except (TypeError, ValueError):
                    continue
                if sent < since - timedelta(seconds=10):  # only mail triggered by this attempt (small clock slack)
                    continue
                subject = _decode(msg["Subject"])
                out.append((sent, subject, _body_text(msg)))
        return sorted(out, reverse=True)

    def confirmations(self, since: datetime) -> list[tuple[datetime, str, str]]:
        """(sent, sender, subject) of application-confirmation emails received since `since`."""
        return _confirmation_headers(self, since)

    def wait_for_application_code(self, company: str, since: datetime, timeout: int = CODE_TIMEOUT, *,
                                  board_name: str = "", alone: Callable[[], bool] = lambda: False) -> str | None:
        """A connection to the mailbox that breaks off is opened again while there is time.
        A refused login is not: that needs the applicant."""
        began, got = time.monotonic(), []
        end = began + timeout
        for left in (2, 1, 0):
            try:
                return self._application_code(company, since, timeout and end - time.monotonic(), board_name, alone, began, got)
            except (OSError, imaplib.IMAP4.abort):
                if got:  # read already, only the goodbye went wrong: asked again, it counts as used
                    return got[0]
                if not left or end - time.monotonic() < 5:
                    raise
                time.sleep(1)

    def _application_code(self, company: str, since: datetime, timeout: float, board_name: str, alone: Callable[[], bool],
                          began: float | None = None, got: list | None = None) -> str | None:
        """Only an unambiguous Greenhouse application email from this attempt can supply a code. It names the employer
        as its Greenhouse board does (`board_name`), which is not always the name on our list. Without an exact
        name, after TIME_AFTER seconds the time decides: the only code sent within SENT_WITHIN seconds of the click, if no other application was
        being submitted then (`alone`). After CLOSE_NAME_AFTER seconds a single one with a close name will do."""
        if not company or not company.strip() or not self.address.strip() or since.tzinfo is None or timeout <= 0:
            return None
        deadline = time.monotonic() + timeout
        start, close, prompt = time.monotonic() if began is None else began, [], []
        since = since.replace(microsecond=0)  # email Date has one-second resolution
        day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
        checked = set()
        with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=min(10, timeout)) as m:
            m.login(self.address, self.app_password)
            if m.select("INBOX", readonly=True)[0] != "OK":
                return None
            while time.monotonic() < deadline:
                # Search is only a prefilter. Check the actual addresses before requesting any body.
                status, data = m.uid("search", None, f'(SINCE "{day}" FROM "greenhouse")')
                if status != "OK" or not data:
                    return None
                matches = []
                for uid in _arrived(m, [u for u in (data[0] or b"").split() if u not in checked], since):
                    if time.monotonic() >= deadline:
                        return None
                    checked.add(uid)
                    hdr = _peek(m, uid, "HEADER.FIELDS (FROM TO SUBJECT DATE AUTHENTICATION-RESULTS)")
                    if not _application_header(hdr, self.address, since):
                        continue
                    msg = _peek(m, uid, "")
                    if (exact := _application_codes(msg, company, board_name)):
                        matches.extend(exact)
                    elif (named := _APPLICATION_TO.search(str(msg["Subject"]))):
                        codes = _application_codes(msg, named.group(1))
                        if hdr["Date"].datetime <= since + timedelta(seconds=SENT_WITHIN):
                            prompt.extend(codes)
                        if any(_close_name(named.group(1), c) for c in (company, board_name)):
                            close.extend(codes)
                    if len(matches) > 1:
                        return None  # ambiguous even if one of these messages was already used
                waited = time.monotonic() - start
                if not matches and waited >= TIME_AFTER and len(prompt) == 1 and alone():
                    matches = prompt
                if not matches and waited >= CLOSE_NAME_AFTER:
                    if len(close) > 1:
                        return None
                    matches = close
                if matches and time.monotonic() < deadline:
                    code = matches[0]
                    with self._lock:
                        if code in self._handed_out:
                            return None
                        self._handed_out.add(code)
                    if got is not None:
                        got.append(code)
                    return code
                time.sleep(max(0, min(2, deadline - time.monotonic())))
        return None

    def wait_for(self, sender: str, pattern: re.Pattern, since: datetime | None = None, timeout: int = 180,
                 about: str | None = None, naming: str = "") -> str | None:
        """Poll for a message from `sender` newer than `since` and return the first regex group found in it.
        `naming`: any sender will do when the message has this text (a site's address).
        `about` (a company name) must appear in the subject or body, so parallel applications can't swap codes."""
        since = since or datetime.now(timezone.utc)
        deadline = time.time() + timeout
        words = [w for w in re.findall(r"[a-z0-9]+", (about or "").lower()) if len(w) > 2][:2]
        while time.time() < deadline:
            for _, subject, body in self._messages(sender, since, naming):
                text = f"{subject}\n{body}".lower()
                if words and not any(w in text for w in words):
                    continue
                for m in pattern.finditer(body):
                    with self._lock:
                        if m.group(1) in self._handed_out:
                            continue
                        self._handed_out.add(m.group(1))
                    return m.group(1)
            time.sleep(10)
        return None


def _arrived(m: imaplib.IMAP4_SSL, uids: list[bytes], since: datetime) -> list[bytes]:
    """The messages that may have reached the mailbox after `since`, newest first, with one question for all of them. Reading
    each one's header took 0.2 s: the day's 52 Greenhouse emails cost 10 of the 60 seconds a code has."""
    if not uids:
        return []
    status, lines = m.uid("fetch", b",".join(uids), "(UID INTERNALDATE)")
    at = {}
    for line in lines or [] if status == "OK" else []:
        line = line[0] if isinstance(line, tuple) else line
        uid = re.search(rb"\bUID (\d+)", line or b"")
        if uid and (when := imaplib.Internaldate2tuple(line)):
            at[uid[1]] = datetime(*when[:6]).timestamp()
    # one with no time given is kept: its own header is read next, and decides
    return [u for u in uids[::-1] if at.get(u, float("inf")) >= since.timestamp() - 60]


def _peek(m: imaplib.IMAP4_SSL, uid: bytes, section: str) -> EmailMessage:
    # UIDs keep a header and its body paired even if another client deletes a message.
    status, parts = m.uid("fetch", uid, f"(BODY.PEEK[{section}])")
    if status != "OK" or not parts or not isinstance(parts[0], tuple):
        raise imaplib.IMAP4.error("无法读取验证邮件")
    return email.message_from_bytes(parts[0][1], policy=policy.default)


def _application_header(msg: EmailMessage, address: str, since: datetime) -> bool:
    for field in ("From", "To", "Date", "Subject"):
        if len(msg.get_all(field, [])) != 1 or msg[field].defects:
            return False
    sender, recipient = msg["From"].addresses, msg["To"].addresses
    if len(sender) != 1 or len(recipient) != 1 or recipient[0].addr_spec.casefold() != address.casefold():
        return False
    domain = sender[0].domain.casefold()
    if not any(domain == d or domain.endswith("." + d) for d in ("greenhouse-mail.io", "greenhouse.io")):
        return False
    # Gmail prepends its authentication verdict above any headers supplied by the sender.
    auth = msg.get("Authentication-Results", "")
    if re.match(r"(?i)\s*mx\.google\.com\s*;", auth) and not re.search(r"(?i)\bdmarc=pass\b", auth):
        return False
    sent = msg["Date"].datetime
    now = datetime.now(timezone.utc)
    return bool(sent and sent.tzinfo and max(since, now - timedelta(minutes=5)) <= sent <= now
                and re.search(r"(?i)\b(?:code|verify|verification|application)\b", msg["Subject"]))


_OTHER_PURPOSE = re.compile(
    r"(?i)\b(?:(?:log|sign)[ -]?in(?:to)?|password|reset|account|authentication|captcha|recaptcha|robot|bot|"
    r"human(?!\s+resources)|real person|postal code|zip code|tracking code)\b")
# The applicant asked for this wording to be treated as an ordinary code, like on the page itself.
_HUMAN_PROMPT = re.compile(r"(?i)\b(?:confirm|verify) (?:that )?you(?:['’]re| are) (?:a )?human\b")
_APPLICATION_CODE = re.compile(
    r"(?i:\bcode(?:\s+field\s+on\s+your\s+application)?(?:\s+is\b\s*:?|\s*[:：]|[ \t]*\n))"
    r"\s*([0-9]{6}|[A-Za-z0-9]{8})\b")


_APPLICATION_TO = re.compile(r"(?i)\bapplication\s+(?:to|at|with|for)\s+(.+?)\s*$")
_NAME_TAIL = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "group", "holdings", "systems", "labs", "us", "usa"}


def _close_name(a: str, b: str) -> bool:
    """The same employer written longer or shorter: without brackets and
    endings like Inc, one name begins with all the words of the other. "Forward" is close to "Acme";
    "Acme Research" is not close to "Acme"."""
    def words(name: str) -> list[str]:
        out = re.findall(r"\w+", re.sub(r"\(.*?\)", " ", name).casefold())
        while len(out) > 1 and out[-1] in _NAME_TAIL:
            out.pop()
        return out
    x, y = sorted((words(a), words(b)), key=len)
    return bool(x) and y[:len(x)] == x


def _application_codes(msg: EmailMessage, *companies: str) -> set[str]:
    """Inspect visible text only. Unlike Workday activations, codes must never come from a link."""
    parts = [str(msg["Subject"])]
    for part in msg.walk():
        if part.is_attachment() or part.get_content_type() not in ("text/plain", "text/html"):
            continue
        body = part.get_content()
        if part.get_content_type() == "text/html":
            body = BeautifulSoup(body, "html.parser").get_text("\n", strip=True)
        parts.append(re.sub(r"https?://\S+", "", body))
    text = "\n".join(parts)
    if _OTHER_PURPOSE.search(_HUMAN_PROMPT.sub("", " ".join(text.split()))):
        return set()
    # Bound the employer name to the application phrase. Even a short name like EY must match in full.
    # Exact here; the caller decides when a close name may be used instead.
    name = "(?:" + "|".join(r"\s+".join(map(re.escape, c.split())) for c in companies if c.strip()) + ")"
    if not re.search(rf"(?i)\bapplication\s+(?:to|at|with|for)\s+{name}(?=\s*(?:[.!?:,|]|\n|$))|"
                     rf"(?<!\w){name}\s+(?:job\s+)?application\b", text):
        return set()
    return set(_APPLICATION_CODE.findall(text))


def _confirmation_headers(mailbox: "Mailbox", since: datetime) -> list[tuple[datetime, str, str]]:
    # the inbox scan's own subject rules: a looser "application" match counted GitHub's "A third-party OAuth
    # application has been added to your account" as a confirmation
    from ..inbox import triage
    out = []
    with imaplib.IMAP4_SSL("imap.gmail.com") as m:
        m.login(mailbox.address, mailbox.app_password)
        m.select("INBOX", readonly=True)
        # Gmail reads SINCE dates in its own time zone, so search a day back and filter by the Date header (an
        # evening run in U.S. Central time is already the next day in UTC, and found none of its confirmations).
        _, data = m.search(None, f'(SINCE "{(since - timedelta(days=1)).strftime("%d-%b-%Y")}")')
        for num in (data[0].split() if data and data[0] else [])[-300:]:
            _, d = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            msg = email.message_from_bytes(d[0][1])
            try:
                sent = _sent(msg)
            except (TypeError, ValueError):
                continue
            subject = _decode(msg["Subject"])
            sender = _decode(msg["From"])
            if sent >= since and triage(subject, sender) == "applied":
                out.append((sent, sender, subject))
    return sorted(out)


def _sent(msg) -> datetime:
    """The Date header. A few senders omit the zone or write -0000, and such a date can't be compared with ours."""
    sent = parsedate_to_datetime(msg["Date"])
    return sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)


def _decode(v) -> str:
    try:
        parts = decode_header(v or "")
    except HeaderParseError:  # base64 cut off in the middle: as it stands
        return str(v).replace("\n", " ").strip()
    try:
        text = str(make_header(parts))
    except (UnicodeError, LookupError):  # one advert whose subject wasn't the gb2312 it claimed stopped all reading
        text = "".join(p if isinstance(p, str) else p.decode({"gb2312": "gb18030"}.get((c or "").lower(), "utf-8"), "replace") for p, c in parts)
    return text.replace("\n", " ").strip()


def _body_text(msg) -> str:
    parts = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/html":
            text = re.sub(r"(?is)<(style|script|head)\b.*?</\1>", " ", text)
            text = html.unescape(re.sub(r"<[^>]+>", " ", text))
            parts.append(re.sub(r"\s+", " ", text))
            parts.extend(re.findall(r'href="([^"]+)"', payload.decode("utf-8", errors="replace")))
        else:
            parts.append(text)
    return "\n".join(parts)
