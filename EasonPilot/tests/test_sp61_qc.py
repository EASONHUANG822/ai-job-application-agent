"""QC of batch 52: the applicant's own school in more spellings, a record that is not left over from the first round, and windows that
only have an assistant's name. Fictional applicant, local pages, no network."""
import pytest
from playwright.sync_api import Error as PlaywrightError
from test_another_school import SHENZHEN, WASH
from test_oracle import SCHOOL_FORM, SCHOOLS, history
from test_reuse import browser  # noqa: F401

from jobagent import config, resume
from jobagent.apply import adapters, ats_oracle, forms


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page(viewport={"width": 1000, "height": 700})
    yield page
    page.close()


@pytest.fixture
def own(monkeypatch):
    p = {**config.profile(), "resumes": {"A": {}}, "education": [{"school": WASH, "aliases": ["LincolnU", "WUSTL", "Olin Business School", "Lincoln University"]}, {"school": SHENZHEN, "aliases": ["南京大学"]}]}
    monkeypatch.setattr(config, "profile", lambda: p)
    monkeypatch.setattr(resume, "structured", lambda kind=None: {"education": [{"school": WASH, "location": "St. Louis, MO"}, {"school": SHENZHEN, "location": "Nanjing, China"}]})


@pytest.mark.parametrize("school, listed", [(WASH, x) for x in (
    "Lincoln University (LincolnU)", "Lincoln University - Olin Business School", "Lincoln University - St. Louis (MO)", "Lincoln University St. Louis 179867", "WUSTL")] + [
    (SHENZHEN, x) for x in ("Nanjing University, People's Republic of China", "Nanjing University (China, People's Republic of)", "CN - Nanjing University", "Nanjing University, Mainland China",
                            "Nanjing University CHN", "Nanjing University (南京大学)", "Nanjing University (SZU)")])
def test_his_own_school_with_its_place_or_its_other_name(own, school, listed):
    others = ["George Lincoln University", "Lincoln University of Virginia", "Nanjing University of Technology", "Nanjing Technology University"]
    assert forms.listed_school(school, [*others, listed, "Other"], school) == listed


@pytest.mark.parametrize("school, listed", [(WASH, x) for x in (
    "George Lincoln University", "Lincoln University of Virginia", "Lincoln University (WA)", "Lincoln University School of Law, Topeka", "Eastern Lincoln University")] + [
    (SHENZHEN, x) for x in ("Nanjing University of Technology", "Nanjing Technology University", "Nanjing University Normal College", "Chinese University of Hong Kong, Nanjing")])
def test_never_a_school_that_sounds_like_it(own, school, listed):
    assert all(forms.listed_school(school, [listed, "Other"], term) is None for term in forms._search_terms(school))


@pytest.mark.parametrize("value", ["Nanjing University Affiliated High School", "Nanjing University of Technology", "Lincoln University High School", "南京中学"])
def test_a_school_that_only_begins_like_his_is_another_one(own, value):
    assert forms.listed_school(value, [WASH, SHENZHEN, "Lincoln University", value], value) in (value, None)  # None: a name without letters


@pytest.mark.parametrize("value", ["Lincoln University in St. Louis, Olin Business School", "Olin Business School at Lincoln University in St. Louis", "Lincoln Univ in St Louis",
                                   "The Lincoln University in St. Louis", "Lincoln University, Graduate School"])
def test_his_own_school_written_another_way(own, value):
    assert forms.listed_school(value, ["George Lincoln University"], "Lincoln University") is None
    assert forms.listed_school(value, ["George Lincoln University", WASH], "Lincoln University") == WASH


def test_the_record_is_what_stood_there_in_the_end(page, monkeypatch):
    """The form threw the first pick away and had the very school the second time: the record still said "Other"."""
    rounds = []

    def fill(page_, f, value, given, real=ats_oracle.fill_field):
        if value == SHENZHEN and not rounds:
            rounds.append(1)
            f["picked"] = "Other (Not Listed)"
            return None  # and the box is empty again
        return real(page_, f, value, given)
    monkeypatch.setattr(ats_oracle, "fill_field", fill)
    qa = history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM)[2]
    assert rounds and len(qa) == 2 and not any("页面上选的" in q["value"] for q in qa)


WINDOW = """<style>.w{position:fixed;right:12px;bottom:12px;width:330px;height:600px;background:#fff;z-index:9}</style><form onsubmit="window.sent = 1; return false"><p style="height:560px">Email</p>
<button id=next type=submit style="position:relative;left:78%%">Next</button></form><div class="w %s">%s</div>"""


def over_next(page, name, inner):
    page.route("**/*", lambda r: r.abort())
    page.set_content(WINDOW % (name, inner))
    try:
        adapters.click_through(page, page.locator("#next"), 500)
    except PlaywrightError as e:
        assert "intercepts pointer events" in str(e) and page.locator(".w").is_visible() and page.evaluate("window.sent") is None
        return "stays"
    assert page.evaluate("window.sent") == 1
    return "hidden"


@pytest.mark.parametrize("name, inner", [
    ("ai-assistant-widget", "<h2>Career Coach</h2><p>Before I can assist you, please review and accept our Terms and Conditions.</p><button>Accept</button><input type=file hidden><textarea required></textarea>"),
    ("ai-assistant-widget", "<h2>Career Coach</h2><textarea disabled>Accept the terms and conditions before you can proceed.</textarea>"),
    ("digital-assistant", "<p>By chatting you agree to our Privacy Policy. How can I help?</p><textarea></textarea>"),
    ("assistant-widget", "<p>Need help? Message us.</p><input placeholder=Message>")])
def test_an_assistants_window_goes(page, name, inner):
    assert over_next(page, name, inner) == "hidden"


@pytest.mark.parametrize("name, inner", [
    ("ai-assistant-widget", "<p>One moment, please. We help you in a second.</p><div class=cf-turnstile><input type=hidden name=cf-turnstile-response></div>"),
    ("virtual-assistant", "<p>To help you, please verify that you are human.</p><button>Verify</button>"),
    ("ai-assistant-widget", "<p>Help us</p><iframe src='https://client-api.arkoselabs.com/fc/x'></iframe>"),
    ("ai-assistant-consent", "<p>An AI assistant reviews applications. Do you consent to this?</p><button>Accept</button>"),
    ("career-assistant-terms", "<p>All disputes go to arbitration. We are here to help.</p><button>I agree</button>"),
    ("career-assistant-terms", "<p>Career Coach. Disputes are settled by binding arbitration.</p><button>Accept</button>"),
    ("career-assistant-questions", "<p>Help us: are you 18 or older?</p><label><input type=radio name=a>Yes</label><label><input type=radio name=a>No</label>"),
    ("career-assistant", "<p>We want to help you: are you allowed to work in the U.S.?</p><button>Yes</button><button>No</button>"),
    ("career-assistant", "<p>Help us: your highest degree</p><select><option>Bachelor<option>Master</select>"),
    ("digital-assistant", "<p>Let us help you. Enter your address to continue</p><input type=email><button>Continue</button>"),
    ("career-assistant-form", "<p>Need help?</p><label>First name<input value=Alex></label>"),
    ("career-assistant-form", "<p>Need help?</p><label>First name<input></label><label>Last name<input></label>"),
    ("career-assistant-question", "<p>Why do you want to work here?</p><textarea></textarea>"),
    ("career-assistant", "<h2>Privacy notice</h2><p>Read how we process your data before you go on.</p><button>Accept</button>")])
def test_a_window_of_the_application_stays_whatever_it_is_called(page, name, inner):
    assert over_next(page, name, inner) == "stays"
