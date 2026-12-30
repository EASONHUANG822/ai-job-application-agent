"""Review of batch 39: promises beside an equal opportunity sentence or one about false answers, the review page of Avature, its greeting page after something was filled."""
import pytest
from test_avature_form import KNOWN, NAME, K, bar, browser, buttons, site, wizard  # noqa: F401

from jobagent import config
from jobagent.apply import answers, forms

ARB = "I understand that, if hired, I will be required to consent to the terms of the Acme Services, LLC mandatory arbitration agreement for the resolution of all employment related claims."


@pytest.fixture
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}, "resumes": {"A": "a.pdf"}}
    monkeypatch.setattr(config, "profile", lambda: profile)


@pytest.mark.parametrize("text", [
    "Acme does not discriminate in hiring, and applicants give up any right to bring an action against it.", "We do not discriminate in hiring, and you forfeit any remedy beyond reinstatement.",
    "Acme does not discriminate in hiring, and any dispute is heard individually and not as a class action.", "The Company does not discriminate in hiring, and you relinquish the right to act as a group.",
    "We do not discriminate in hiring but you shall keep what you learn here private.", "We do not discriminate in hiring, and you will not hire away our employees after leaving.",
    "I understand that if I give false information I will not be hired and I give up all remedies.", "I understand that false information means I will not be hired and I forfeit any right to recover.",
    "I understand that any omission means I will not be employed, and I will keep the interview questions private.",
    "I understand that, unless I accept the Dispute Resolution Agreement, or if my answers are false, I will not be hired.",
    "I understand that if an answer is false I will not be hired and shall owe the Company a penalty of $500.", "I understand that false answers mean I will not be employed and that I must reimburse the Company.",
    "I understand that false answers mean I will not be employed and that disputes are decided one by one, not as a group.",
    "I understand that if any information is false, I will not be employed and will not be permitted to be employed at any other company."])
def test_a_promise_beside_a_harmless_sentence_stops(yes, text):
    assert not answers._promises_nothing(text) and answers._worse_beside(f"{ARB} {text}")


@pytest.mark.parametrize("text", [
    "We do not discriminate in hiring or employment against any individual on the basis of race, color, gender, national origin, ancestry, religion, physical or mental disability, age, veteran status, sexual orientation, "
    "gender identity, marital status, pregnancy, citizenship, or any other factor protected by anti-discrimination laws.",
    "Acme Health System (“AHS”), Acme Medical Corporation d/b/a Acme Associates and their subsidiaries and affiliates (collectively referred to herein as “Acme Group”) do not discriminate in hiring or employment on the basis of "
    "race, religion, sex or any other class protected by law.",
    "It is our policy not to discriminate against any applicant or employee in hiring on any basis protected by federal, state or local law.",
    "I understand that a false statement, a false answer, an omission or a misleading statement may result in a decision not to hire me, the withdrawal of any offer of employment, or the termination of my employment with "
    "Shepherd Electric Company regardless of when such false, misleading, or erroneous information is discovered, to the extent permitted by law.",
    "I understand that if any false information is given, or any material fact suppressed, I will not be employed, or, if I am already employed when the information becomes known, my employment may be terminated."])
def test_the_harmless_sentence_itself_passes(yes, text):
    assert answers._promises_nothing(text) and not answers._worse_beside(f"{ARB} {text}")


@pytest.mark.parametrize("button", ["<button id=3125-save>Save</button>", "<button type=button>Continue</button>"])
@pytest.mark.parametrize("top", ["", bar(5, 5)])
def test_the_review_page_is_the_last_whatever_its_own_form_says(site, button, top):  # noqa: F811
    """Its form can name the review itself as the page to go to. Its button sends the application: pressed as "next", neither check would have run."""
    form = wizard(NAME, "ApplicationReview", at=4, top=top).replace("<button type=button onclick='sent()'>Continue</button>", button)
    nxt, sub = buttons(*site("ApplicationReview?jobId=7", {"ApplicationReview": form}))
    assert nxt is None and sub in ("Save", "Continue")


def test_the_greeting_page_is_only_gone_through_before_anything_was_filled(site):  # noqa: F811
    """The same words under a "Thank you" at the end would begin the application a second time."""
    page, a, ctx = site("ApplicationConfirmation?jobId=7", {"ApplicationConfirmation": KNOWN, "ApplicationMethods": "<label>Resume<input type=file></label>"}, qa=[{"label": "First Name", "value": "Alex"}])
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is not True and page.url.endswith("/ApplicationConfirmation?jobId=7")
