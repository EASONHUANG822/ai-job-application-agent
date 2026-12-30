"""QC of the additions to batch 45: the mailbox that breaks off, Taleo's resume that was sent earlier, "Returning user". Fictional data only."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_code_mail import ADDRESS, SINCE, inbox, message  # noqa: F401
from test_taleo_form import ONE_FILE, UP, _review, at, bar, notes, page  # noqa: F401

from jobagent.apply import accounts, ats_taleo, mail

ABORT = mail.imaplib.IMAP4.abort


def test_a_code_is_not_lost_when_only_the_goodbye_fails(inbox, monkeypatch):  # noqa: F811
    """The code had been read and noted as handed out; the second look then said there was none."""
    inbox.messages = [message()]

    def leave(self, *args):
        raise ABORT("connection lost at LOGOUT")
    with monkeypatch.context() as m:
        m.setattr(mail.imaplib.IMAP4_SSL, "__exit__", leave)
        assert inbox.get("Acme", SINCE) == "001234"
    assert inbox.get("Acme", SINCE) is None  # never twice


def test_the_wait_for_a_close_name_is_not_begun_anew(inbox, monkeypatch):  # noqa: F811
    """Broken off after 45 seconds: 20 more would be too late."""
    inbox.messages, real = [message(subject="Security code for your application to Acme Labs Robotics", sent=SINCE)], mail.imaplib.IMAP4_SSL.uid
    left = [1]

    def uid(self, *args):
        if left[0]:
            left[0], inbox.seconds = 0, 45
            raise TimeoutError
        return real(self, *args)
    monkeypatch.setattr(mail.imaplib.IMAP4_SSL, "uid", uid)
    assert inbox.get("Acme Labs", SINCE, 60) == "001234" and inbox.seconds < 60


def test_another_employers_code_stays_where_it_is_after_a_break(inbox, monkeypatch):  # noqa: F811
    inbox.messages, real, left = [message(subject="Security code for your application to Umbrella")], mail.imaplib.IMAP4_SSL.uid, [2]

    def uid(self, *args):
        if left[0]:
            left[0] -= 1
            raise ABORT("lost")
        return real(self, *args)
    monkeypatch.setattr(mail.imaplib.IMAP4_SSL, "uid", uid)
    assert inbox.get("Acme", SINCE, 60) is None and inbox.seconds <= 61


# ---- Taleo
def test_a_corrected_resume_under_the_same_name_is_another_one(page, notes, tmp_path):  # noqa: F811
    pdf = tmp_path / "Resume_A_DE.pdf"
    pdf.write_bytes(b"old")
    assert not _review(page, qa=[UP], resume_pdf=pdf)[2] and not _review(page, resume_pdf=pdf)[2]
    pdf.write_bytes(b"new")
    assert "没有这次传上去的记录" in _review(page, resume_pdf=pdf)[2]


def test_a_visit_that_breaks_off_after_choosing_another_file_leaves_no_note(page, notes, tmp_path):  # noqa: F811
    """A went up first, then B was chosen and the visit ended there: whether the draft holds A or B nobody knows."""
    one, two = tmp_path / "Resume_A_DE.pdf", tmp_path / "Resume_A_IB.pdf"
    one.write_bytes(b"1"), two.write_bytes(b"2")
    assert not _review(page, qa=[UP], resume_pdf=one)[2]
    a, _ = at(page, bar(0, steps=("Resume Upload", *ONE_FILE)))
    a.from_the_start(page), a.prepare(page, SimpleNamespace(resume_pdf=two, qa=[UP], row={"id": "1"}))
    assert "没有这次传上去的记录" in _review(page, resume_pdf=one)[2] and "没有这次传上去的记录" in _review(page, resume_pdf=two)[2]


def test_without_the_bar_nothing_is_noted(page, notes):  # noqa: F811
    a, _ = at(page, "<p>Uploading…</p>")
    a._opened = ["Resume Upload"]
    a.prepare(page, SimpleNamespace(resume_pdf=Path("/x/Resume_A_DE.pdf"), qa=[UP], row={"id": "1"}))
    assert not notes.exists()


# ---- "Returning user"
BOXES = '<label for=u>User Name</label><input id=u type=text><label for=p>Password</label><input id=p type=password>'


@pytest.mark.parametrize("body, want", [
    (f"<a id=top href=#>Login</a><form>{BOXES}<input id=own type=submit value='Returning user'><input type=button value='New user'></form>", "own"),  # Schneider
    (f"<form><button type=button id=tab>Returning User</button><button type=button>New User</button>{BOXES}<button id=own>Log in</button></form>", "own"),
    (f"<form><button type=button id=tab>Returning User</button><button type=button>New User</button>{BOXES}<button id=own>Continue</button></form>", "own"),  # the tab, the password typed and gone
    (f"<div><div role=tab id=tab>Returning User</div>{BOXES}<button id=own>Submit</button></div>", "own"),
    (f"<form>{BOXES}<button id=own>Submit</button><a href=/signin id=link>Returning User</a></form>", "own"),
    (f"<form><button id=own>Sign In</button>{BOXES}</form>", "own")])
def test_the_forms_own_button(page, body, want):  # noqa: F811
    page.set_content(body)
    assert page.evaluate(accounts._FORMS_JS).get("signin") and page.evaluate("document.querySelector('[data-ja-acc=\"in-go\"]').id") == want


@pytest.mark.parametrize("link", ["Returning user?", "Returning User"])
def test_a_registration_page_with_a_link_for_returning_users_is_no_sign_in(page, link):  # noqa: F811
    page.set_content(f"<h2>Candidate registration</h2><form><label for=u>Email</label><input id=u type=email>{BOXES.split('type=text>')[1]}<button>Register</button><a href=/signin>{link}</a></form>")
    assert not page.evaluate(accounts._FORMS_JS).get("signin")


@pytest.mark.parametrize("body", [
    f"<a id=top href=# onclick='window.hit=1'>Login</a><form onsubmit='window.went=1;return false'>{BOXES}<input type=submit value='Returning user'></form>",
    f"<form onsubmit='window.went=1;return false'><button type=button onclick='window.hit=1'>Returning User</button>{BOXES}<button>Log In</button></form>"])
def test_the_first_sign_in_presses_the_forms_button(page, monkeypatch, body):  # noqa: F811
    from jobagent.apply import forms
    monkeypatch.setattr(ats_taleo, "_temporary_password", lambda *a: "fictional-1"), monkeypatch.setattr(accounts, "login", lambda *a: ("alex@example.test", "x")), monkeypatch.setattr(ats_taleo, "settle", lambda *a: None)
    page.set_content(body)
    sign_in = next(c for c in vars(ats_taleo).values() if isinstance(c, type) and "_first_sign_in" in vars(c))
    sign_in._first_sign_in(object.__new__(sign_in), page, forms.snapshot(page, None), SimpleNamespace(row={"id": "1"}), SimpleNamespace(name="Acme", key="acme"), SINCE)
    assert page.evaluate("[window.went, window.hit]") == [1, None]
