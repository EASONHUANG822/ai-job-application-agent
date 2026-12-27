"""Workable's one page, and the job-alert box that isn't an application, as small local pages. No network."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent import rules
from jobagent.apply import adapters, forms
from jobagent.apply.adapters import Adapter, Blocked, Failed, adapter_for
from jobagent.apply.ats_workable import Workable

URL = "https://apply.workable.com/acme/j/620DED398F/apply"
FORM = """<label>First name<input name=firstname></label><label>Phone<input name=phone></label>{}<button>Submit application</button>"""
REFUSED = '<span id="phone_error">The phone number is invalid.</span>'
HIDDEN = '<span id="phone_error" style="display:none">The phone number is invalid.</span><span id="email_error"></span>'
CHECK = '<iframe src="https://challenges.cloudflare.com/x" style="width:300px;height:65px"></iframe>'
ALERTS = """<a>Jobs</a><button>Continue with email</button><h3>Sign Up For Job Alerts!</h3><label>Name<input name=n></label>
<label>Email<input name=e></label><label>Resume File<input type=file></label><button>{}</button>"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body>check</body>"))
        yield pg
        b.close()


def at(page, body):
    page.goto(URL)
    page.set_content(body)
    page.wait_for_timeout(200)
    return forms.snapshot(page, None)


def test_the_address_picks_it():
    assert type(adapter_for(rules.detect_ats(URL), URL)) is Workable
    assert type(adapter_for("other", URL)) is Workable  # rows listed before the system had a name
    assert Workable().name == "generic"


def test_a_value_the_site_refuses_stops_before_submit(page):
    at(page, FORM.format(REFUSED))
    assert Workable().check_before_submit(page, None) == ["网站不收这一格：phone：The phone number is invalid."]
    at(page, FORM.format(HIDDEN))
    assert Workable().check_before_submit(page, None) == []


def test_after_submit_a_refused_value_means_nothing_was_sent(page):
    with pytest.raises(Failed, match="没有发出去"):
        Workable().email_code_needed(page, at(page, FORM.format(REFUSED)))


def test_the_small_human_check_counts_when_it_stays(page, monkeypatch):
    """It may be passing by itself: called a human check after 2 s, an application already sent was noted as not sent."""
    now = [100.0]
    monkeypatch.setattr("jobagent.apply.ats_workable.time.monotonic", lambda: now[0])
    w, snap = Workable(), at(page, FORM.format(CHECK))
    assert not snap.captcha  # 65 px: extract.js counts from 100
    assert w.email_code_needed(page, snap) is False and not snap.captcha
    now[0] += 16
    assert w.email_code_needed(page, snap) is False and snap.captcha and w.may_have_sent
    gone = at(page, FORM.format(""))
    assert w.email_code_needed(page, gone) is False and not gone.captcha
    back = at(page, FORM.format(CHECK))
    assert w.email_code_needed(page, back) is False and not back.captcha  # counted from the start again


def test_nothing_goes_into_a_job_alert_box(page):
    snap = at(page, ALERTS.format("Send Me Jobs"))
    assert not Adapter().has_form(snap)
    with pytest.raises(Blocked, match="订阅职位提醒"):
        Adapter().handle_auth(page, snap, type("C", (), {"guest_tried": True})())


def test_a_form_with_an_alert_box_beside_it_is_still_a_form(page):
    snap = at(page, ALERTS.format("Send Me Jobs") + "<button>Submit application</button>")
    assert Adapter().has_form(snap)
    assert not Adapter().handle_auth(page, snap, type("C", (), {"guest_tried": True})())
    assert adapters.looks_like_application(snap.fields)


def test_a_human_check_the_snapshot_cannot_see_still_calls_the_person():
    """The box sat in a closed shadow root, the button said "Submitting…" and the run ended without a word."""
    from types import SimpleNamespace as N
    from jobagent.apply.ats_workable import Workable
    frame = lambda url, w, h: N(url=url, frame_element=lambda: N(bounding_box=lambda: {"width": w, "height": h}))  # noqa: E731
    seen = lambda *frames: Workable()._box_in_sight(N(frames=frames))  # noqa: E731
    assert seen(frame("https://apply.workable.com/x", 900, 900), frame("https://challenges.cloudflare.com/cdn-cgi/x", 300, 65))
    assert not seen(frame("https://challenges.cloudflare.com/cdn-cgi/x", 0, 0), frame("https://apply.workable.com/x", 900, 900))
