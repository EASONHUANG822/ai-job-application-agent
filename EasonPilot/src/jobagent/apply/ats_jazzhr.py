"""JazzHR (<employer>.applytojob.com/apply/…): one page, no account. The "I'm not a robot" box and Submit are the person's (runner._he_presses)."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from playwright.sync_api import Page

from .. import rules
from .adapters import Adapter, looks_like_application
from .forms import Snapshot

_NO = re.compile(r"(?i)please (?:fix|correct) the (?:highlighted )?errors[^.]{0,60}")
_NO_FILE = re.compile(r"(?i)attach or paste (?:a |your )?resume|(?:invalid|unsupported) file type[^.]{0,40}")
_IN = re.compile(r"(?i)application (?:has been |was )?(?:successfully )?(?:received|submitted)|thank(?:s| you) for (?:applying|submitting)")  # not "for your interest": lists of jobs say so
_ON_HOLD = re.compile(r"(?i)hiring for this (?:position|job|role) has (?:been|ended)|click here to view more opportunities at")


class JazzHR(Adapter):
    HOSTS = ("applytojob.com",)

    def start_url(self, row) -> str:
        return rules.jazzhr_page(row["url"])

    def is_closed(self, snap: Snapshot) -> bool:
        """The old drawing leads to the employer's list of jobs without a word, the new one says "Hiring for this position has
        been put on hold at this time. Click here to view more opportunities at JonnyPops." where the form was."""
        return super().is_closed(snap) or bool(re.fullmatch(r"(?i)/apply(/jobs)?/?", urlsplit(snap.url).path)) or \
            bool(_ON_HOLD.search(snap.text)) and not looks_like_application(snap.fields)

    def has_form(self, snap: Snapshot) -> bool:
        """The old drawing keeps the form folded away under "Apply Now", and its boxes for files are read all the same (Institute for Justice)."""
        return super().has_form(snap) and self.submit_button(snap) is not None

    def is_success(self, snap: Snapshot) -> bool:
        """/apply/confirm/<code>, "Your application has been received." While the page sends, the old drawing has no Submit button any more but
        still the posting, and a posting may thank everybody for their interest: with the form on the page nothing is in. "?c=s1" is only the
        first of two steps, says the site's own program."""
        if re.search(r"(?i)/apply/confirm/\w", snap.url):
            return not re.search(r"[?&]c=s1\b", snap.url)
        return bool(_IN.search(snap.text)) and super().is_success(snap) and not looks_like_application(snap.fields) and not self.is_closed(snap)

    def before_his_turn(self, page: Page) -> None:
        """The file box is folded away: "Attach resume" stood there as if nothing had been attached."""
        page.evaluate("""() => { const box = document.querySelector('#resumator-resume-value'), open = document.querySelector('#resumator-choose-upload');
          if (box && open && box.files.length && !box.getClientRects().length) open.click(); }""")

    def given_back(self, page: Page, snap: Snapshot) -> str:
        """A red band across the top, and red words beside the box they are about, in the middle of a long page. Read by their words: how the site
        marks them has only been seen on a picture. Those about the resume first."""
        beside = page.evaluate("() => (document.querySelector('#resumator-resume') || {innerText: ''}).innerText")
        said = _NO_FILE.search(beside) or _NO.search(snap.text[:1500])
        return " ".join(said.group(0).split()) if said else ""

    def paste_resume(self, page: Page, text: str) -> bool:
        """"Invalid file type", for a .pdf and a .docx. The link empties the file box, so only the text goes out."""
        link, box = page.locator("#resumator-resume-switch-paste, #resumator-choose-paste").locator("visible=true"), page.locator("#resumator-resumetext-value")
        if not box.count():
            return False
        if not box.first.input_value().strip():
            if not link.count():
                return False
            link.first.click(timeout=5000)
            box.first.fill(text, timeout=5000)
        file = page.locator("#resumator-resume-value")
        if file.count() and file.first.evaluate("(e) => e.files.length"):
            file.first.set_input_files([])
        return True
