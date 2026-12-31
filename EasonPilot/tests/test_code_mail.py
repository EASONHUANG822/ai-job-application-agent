"""Offline Greenhouse email fixtures. No credentials or real mailbox are used."""
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from jobagent.apply import mail


ADDRESS = "alex@example.com"
SINCE = None  # when Submit was pressed: three seconds before each test begins (`inbox`). Set once for the whole run, it was a quarter of an hour old
#               by the time these tests came up in the full suite, and a code that old no longer counts


def message(*, sender="Greenhouse <no-reply@us.greenhouse-mail.io>", recipient=ADDRESS, sent=None,
            subject="Security code for your application to Acme", body="Your verification code is 001234."):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Date"], msg["Subject"] = sender, recipient, sent or SINCE, subject
    msg.set_content(body)
    return msg


@pytest.fixture
def inbox(monkeypatch, request):
    for module in {sys.modules[__name__], request.module}:  # another file that borrows this fixture has a SINCE of its own
        monkeypatch.setattr(module, "SINCE", datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=3), raising=False)
    state = SimpleNamespace(messages=[], reads=[], seconds=0, polls=0, asked=[], headers=[], arrived={})

    def sleep(seconds):
        state.seconds += seconds

    class FakeIMAP:
        def __init__(self, host, ssl_context, timeout):
            assert host == "imap.gmail.com" and timeout <= 10
            assert ssl_context.check_hostname and ssl_context.verify_mode == ssl.CERT_REQUIRED

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, address, password):
            assert (address, password) == (ADDRESS, "fictional")

        def select(self, folder, readonly):
            assert folder == "INBOX" and readonly is True
            return "OK", []

        def uid(self, action, uid, query):
            if action == "search":
                state.polls += 1
                assert "SINCE" in query and 'FROM "greenhouse"' in query
                return "OK", [b" ".join(str(i + 1).encode() for i in range(len(state.messages)))]
            if query == "(UID INTERNALDATE)":
                state.asked.append(uid)
                return "OK", [f'{n} (UID {n} INTERNALDATE "{state.arrived.get(int(n)) or state.messages[int(n) - 1]["Date"].datetime.strftime("%d-%b-%Y %H:%M:%S %z")}")'.encode()
                              for n in uid.decode().split(",")]
            state.headers.append(uid)
            assert action == "fetch" and query.startswith("(BODY.PEEK[")
            data = state.messages[int(uid) - 1].as_bytes()
            if query == "(BODY.PEEK[])":
                state.reads.append(uid)
            else:
                assert "HEADER.FIELDS" in query
                data = data.partition(b"\n\n")[0] + b"\n\n"
            return "OK", [(b"", data)]

    monkeypatch.setattr(mail, "time", SimpleNamespace(monotonic=lambda: state.seconds, sleep=sleep))
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", FakeIMAP)
    state.get = mail.Mailbox(ADDRESS, "fictional").wait_for_application_code
    return state


def test_plain_code_only_once(inbox):
    inbox.messages = [message()]
    assert inbox.get("Acme", SINCE) == "001234"
    assert inbox.get("Acme", SINCE) is None


def test_html_alternative_same_code_short_company(inbox):
    msg = message(sender="noreply@greenhouse.io", subject="Security code for your application to EY",
                  body="Copy and paste this code into the security code field on your application: Ab3dE9xZ")
    msg.add_alternative('<p>Your code:</p><strong>Ab3dE9xZ</strong><a href="https://example.com/code:111111">Help</a>',
                        subtype="html")
    inbox.messages = [msg]
    assert inbox.get("EY", SINCE) == "Ab3dE9xZ"


def test_filters_headers_before_reading_bodies(inbox):
    inbox.messages = [
        message(sender="greenhouse.io <no-reply@attacker.example>"),
        message(sender="noreply@notgreenhouse-mail.io"),
        message(sender="noreply@greenhouse.io.example.com"),
        message(recipient="Alex <alex+other@example.com>"),
        message(recipient=f"{ADDRESS}, second@example.com"),
        message(sent=SINCE - timedelta(seconds=1)),
        message(sent=SINCE + timedelta(minutes=30)),
        message(subject="Interview invitation"),
        message(),
    ]
    assert inbox.get("Acme", SINCE) == "001234"
    assert inbox.reads == [b"9"]


def test_rejects_failed_gmail_authentication(inbox):
    msg = message()
    msg["Authentication-Results"] = "mx.google.com; dmarc=fail header.from=greenhouse.io"
    inbox.messages = [msg]
    assert inbox.get("Acme", SINCE) is None
    assert not inbox.reads


def test_stale_attempt_cannot_unlock_old_mail(inbox):
    stale = SINCE - timedelta(hours=1)
    inbox.messages = [message(sent=stale)]
    assert inbox.get("Acme", stale) is None
    assert not inbox.reads


def test_html_only_message_with_company_punctuation(inbox):
    msg = message(subject="Verification for your application to A&B (US)")
    msg["Authentication-Results"] = "mx.google.com; dmarc=pass header.from=greenhouse-mail.io"
    msg.set_content("<p>Verification code:</p><strong>401234</strong>", subtype="html")
    inbox.messages = [msg]
    assert inbox.get("A&B (US)", SINCE) == "401234"


@pytest.mark.parametrize("company, subject", [
    ("Acme Capital", "Verification code for your application to Acme Credit"),
    ("EY", "Verification code for your application to Honey"),
    ("Acme", "Your Acme verification code"),
    ("", "Your application to Acme"),
])
def test_wrong_company_or_missing_application_context(inbox, company, subject):
    inbox.messages = [message(subject=subject)]
    assert inbox.get(company, SINCE) is None


@pytest.mark.parametrize("body", [
    "Sign in using this code: 123456",
    "Reset your password. Code: 123456",
    "Prove you are not a robot, enter this security code: 123456",
    "Complete the CAPTCHA. Code: 123456",
    "Postal code: 123456",
    "Order number: 123456. Reference: Ab3dE9xZ",
    "Code: 1234567",
    "Code: ABCDEF",
    "Code: 123456789",
    "Code: 123456. Your other code is Ab3dE9xZ",
])
def test_other_purpose_or_ambiguous_body(inbox, body):
    inbox.messages = [message(body=body)]
    assert inbox.get("Acme", SINCE) is None


def test_confirm_you_are_human_wording_is_an_ordinary_code(inbox):
    inbox.messages = [message(body="To confirm you're a human, enter this security code: 123456")]
    assert inbox.get("Acme", SINCE) == "123456"


def test_two_messages_cannot_be_disambiguated(inbox):
    inbox.messages = [message(), message(body="Your code: 543210")]
    assert inbox.get("Acme", SINCE) is None


def test_polling_stops_at_deadline(inbox):
    assert inbox.get("Acme", SINCE, timeout=7) is None
    assert (inbox.polls, inbox.seconds) == (4, 7)


def test_only_mail_that_came_after_the_click_is_opened(inbox):
    # 52 Greenhouse emails that day, each asked for its header (0.2 s) before the new one was found
    old = [message(sent=SINCE - timedelta(minutes=5 + n), body=f"Your code: {100000 + n}") for n in range(30)]
    inbox.messages = [*old, message()]
    assert inbox.get("Acme", SINCE) == "001234"
    assert inbox.headers == [b"31", b"31"] and len(inbox.asked) == 1     # its header, then its body
    inbox.arrived[1] = "nonsense"                                        # no time given: its own header still decides
    assert inbox.get("Acme", SINCE) is None and b"1" in inbox.headers    # (and 001234 is not handed out twice)


@pytest.mark.parametrize("company, board, named", [
    ("Smartsheet", "Smartsheet (University)", "Smartsheet (University)"),  # The code arrived, nothing matched
    ("Forward Networks", "Forward ", "Forward"),
    ("Samsung", "Samsung Semiconductor", "Samsung Semiconductor"),
    ("MerQube", "MerQube Inc", "MerQube Inc"),
    ("Acme", "Acme Holdings", "Acme"),                                      # the name on our list still counts
])
def test_the_name_on_the_greenhouse_board_counts(inbox, company, board, named):
    inbox.messages = [message(subject=f"Security code for your application to {named}")]
    assert inbox.get(company, SINCE, board_name=board) == "001234"


@pytest.mark.parametrize("company, named", [
    ("Forward Networks", "Forward"), ("Smartsheet", "Smartsheet (University)"), ("Samsung", "Samsung Semiconductor"),
    ("SambaNova Systems", "SambaNova"), ("Calico Labs", "Calico"), ("Lucid Motors", "Lucid"), ("TerraPower", "TerraPower LLC."),
])
def test_a_close_name_is_used_only_after_waiting_for_the_exact_one(inbox, company, named):
    inbox.messages = [message(subject=f"Security code for your application to {named}")]
    assert inbox.get(company, SINCE) == "001234" and inbox.seconds >= mail.CLOSE_NAME_AFTER


def test_the_exact_name_beats_a_close_one(inbox):
    inbox.messages = [message(subject="Security code for your application to Acme Capital", body="Your verification code is 999999."), message()]
    assert inbox.get("Acme", SINCE) == "001234" and inbox.seconds == 0


def test_two_close_names_stop(inbox):
    inbox.messages = [message(subject=f"Security code for your application to Acme {x}", body=f"Your verification code is {n}.")
                      for x, n in (("Capital", "111111"), ("Credit", "222222"))]
    assert inbox.get("Acme", SINCE) is None


@pytest.mark.parametrize("company, board, named", [
    ("Smartsheet", "Smartsheet (University)", "Prophet"),
    ("Samsung", "Samsung Semiconductor", "Prophet"),
    ("Samsung Semiconductor", "", "Samsung Research America Internship"),
    ("EY", "", "Eyeota"),
    ("Forward Networks", "Forward", "Networks Forward"),
])
def test_another_employers_code_is_never_taken(inbox, company, board, named):
    inbox.messages = [message(subject=f"Security code for your application to {named}")]
    assert inbox.get(company, SINCE, board_name=board) is None


def test_board_name_comes_from_the_jobs_own_board(monkeypatch):
    from jobagent.apply import adapters
    from jobagent.apply.adapters import Greenhouse
    asked = []
    monkeypatch.setattr(adapters.requests, "get", lambda url, timeout: asked.append(url) or SimpleNamespace(ok=True, json=lambda: {"name": "Forward "}))
    row = {"url": "https://job-boards.greenhouse.io/forwardnetworks/jobs/123", "screen_json": None}
    assert Greenhouse().board_name(row) == "Forward" and asked == ["https://boards-api.greenhouse.io/v1/boards/forwardnetworks"]
    own_site = {"url": "https://acme.com/careers?gh_jid=9", "screen_json": '{"jd_via": "greenhouse:acmeur"}'}
    Greenhouse().board_name(own_site)
    assert asked[-1].endswith("/acmeur")

    def down(url, timeout):
        raise OSError
    monkeypatch.setattr(adapters.requests, "get", down)
    assert Greenhouse().board_name(row) == ""


def test_a_different_name_is_settled_by_the_time(inbox):
    # sent the second Submit was clicked, while nothing else was being submitted
    inbox.messages = [message(subject="Security code for your application to Kaon")]
    assert inbox.get("Echo Neurotechnologies", SINCE, alone=lambda: True) == "001234"
    assert mail.TIME_AFTER <= inbox.seconds < mail.CLOSE_NAME_AFTER


def test_time_is_not_enough_when_it_could_be_another_applications_code(inbox):
    kaon = "Security code for your application to Kaon"
    inbox.messages = [message(subject=kaon)]
    assert inbox.get("Echo", SINCE, alone=lambda: False) is None        # another worker was submitting too
    inbox.messages = [message(subject=kaon), message(subject="Security code for your application to Prophet", body="Your verification code is 222222.")]
    assert inbox.get("Echo", SINCE, alone=lambda: True) is None         # two codes at once
    since = SINCE - timedelta(seconds=mail.SENT_WITHIN + 5)
    inbox.messages = [message(subject=kaon)]
    assert inbox.get("Echo", since, alone=lambda: True) is None         # sent too long after the click


def test_alone_looks_at_other_submissions_around_the_click(tmp_path):
    from jobagent.apply.adapters import Greenhouse
    from jobagent.db import DB
    db = DB(tmp_path / "t.db")
    ctx = SimpleNamespace(db_path=db.path, row={"id": "a"})
    now = datetime.now(timezone.utc)
    db.add_attempt("a", "submit", "submitting", "", [], [], "u")
    db.commit()
    assert Greenhouse()._alone(ctx, now)
    db.add_attempt("b", "submit", "submitting", "", [], [], "u")
    db.commit()
    assert not Greenhouse()._alone(ctx, now) and Greenhouse()._alone(ctx, now + timedelta(seconds=77))
    assert not Greenhouse()._alone(SimpleNamespace(db_path=None, row={"id": "a"}), now)
    db.close()


def test_waiting_ends_after_a_minute_and_leaves_time_for_every_check(inbox):
    assert inbox.get("Acme", SINCE) is None and inbox.seconds == mail.CODE_TIMEOUT == 60
    assert mail.TIME_AFTER < mail.CLOSE_NAME_AFTER <= mail.CODE_TIMEOUT - 30  # also after a slow board lookup


def test_a_code_that_comes_late_in_the_minute_is_still_used(inbox, monkeypatch):
    late, real = message(), mail.time.sleep

    def sleep(seconds):
        real(seconds)
        if inbox.seconds >= 50:
            inbox.messages = [late]
    monkeypatch.setattr(mail.time, "sleep", sleep)
    assert inbox.get("Acme", SINCE) == "001234" and 50 <= inbox.seconds < 60


@pytest.mark.parametrize("breaks, lasts, want", [(1, 60, "001234"), (2, 60, "001234"), (3, 60, None), (1, 4, None)])
@pytest.mark.parametrize("how", [TimeoutError, mail.imaplib.IMAP4.abort])
def test_a_connection_that_breaks_off_is_opened_again(inbox, monkeypatch, how, breaks, lasts, want):
    """Reading failed once, the letter with the code had come, and the application was given up."""
    inbox.messages, real, left = [message()], mail.imaplib.IMAP4_SSL.uid, [breaks]

    def uid(self, *args):
        if left[0]:
            left[0] -= 1
            raise how("connection lost")
        return real(self, *args)
    monkeypatch.setattr(mail.imaplib.IMAP4_SSL, "uid", uid)
    if want:
        assert inbox.get("Acme", SINCE, lasts) == want and inbox.get("Acme", SINCE, lasts) is None  # never handed out twice
    else:
        with pytest.raises(how):
            inbox.get("Acme", SINCE, lasts)


def test_a_refused_login_is_not_repeated(inbox, monkeypatch):
    tries = []

    def login(self, address, password):
        tries.append(address)
        raise mail.imaplib.IMAP4.error("Invalid credentials")
    monkeypatch.setattr(mail.imaplib.IMAP4_SSL, "login", login)
    with pytest.raises(mail.imaplib.IMAP4.error):
        inbox.get("Acme", SINCE)
    assert len(tries) == 1
