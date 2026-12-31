"""How a list writes a source: the group in front, a code in brackets behind it, the county's own portal."""
import pytest

from jobagent import config
from jobagent.apply import forms

KLA = ["Job Board: Facebook", "Social Network: Facebook", "Social Network: Linkedin", "Social Network: Whatsapp Groups", "Social Network: X.com"]
FIRST = ["New Contract/Acquisition", "Craigslist.com (ss)", "Indeed.com (ss)", "Other Internet job site (ss)", "TheBigJobSite - Website", "FirstStudentInc.com (ss)", "WorkAtFirst.com (ss)", "Facebook.com (ss)", "LinkedIn (ss)", "X (formerly Twitter) (ss)"]
RICHLAND = ["Career Builder", "Facebook county page", "Glassdoor", "Indeed", "LinkedIn county page", "Monster", "South Carolina Association of Counties", "Richland County Career Portal"]
RICHLAND_AT = "https://richlandonline.wd5.myworkdayjobs.com/x/job/1"


@pytest.mark.parametrize("options, gets", [
    (KLA, "Social Network: Linkedin"), (FIRST, "LinkedIn (ss)"), (["Social Networking - LinkedIn"], "Social Networking - LinkedIn"), (["Job Site: LinkedIn (xx)"], "Job Site: LinkedIn (xx)"),
    (RICHLAND, None), (["LinkedIn InMail (ss)"], None), (["LinkedIn Recruiter", "Social Network: LinkedIn Recruiter"], None), (["Social Network: LinkedIn county page"], None),
    (["LinkedIn (HR)"], None), (["LinkedIn (Recruiter)"], None), (["LinkedIn (InMail)"], None), (["Employee Network: LinkedIn"], None), (["LinkedIn Networking Event"], None)])
def test_linkedin_with_a_group_or_a_code(options, gets):
    assert forms.heard_option("LinkedIn", options) == gets


def test_a_code_changes_nothing_for_the_other_sources():
    assert forms.heard_option("Company Website", ["Indeed (ss)", "Company Website (ss)"]) == "Company Website (ss)" and forms.heard_option("Social Media", ["Social Media (ss)"]) == "Social Media (ss)"
    assert forms.heard_option("Social Media", ["Social Media (Facebook)"]) is None and forms.heard_option("Social Media", ["Social Network: Facebook"]) is None
    assert forms.heard_option("FirstStudentInc.com (ss)", FIRST) == "FirstStudentInc.com (ss)"  # as he wrote it himself, in answers.yaml


@pytest.mark.parametrize("company, options, url, gets", [
    ("First Student", FIRST, "https://firststudent.wd1.myworkdayjobs.com/x", "FirstStudentInc.com (ss)"),
    ("Richland County Government", RICHLAND, RICHLAND_AT, "Richland County Career Portal"),
    ("Richland County Government", ["Facebook county page", "LinkedIn county page", "County Job Portal", "Lexington County Career Portal", "Richland County School Portal", "Richland County employee"], RICHLAND_AT, None),
    ("First Student", ["FirstStudentIncentives.com", "FirstStudentInc.org.evil.com", "WorkAtFirst.com (ss)"], "https://firststudent.wd1.myworkdayjobs.com/x", None)])
def test_the_employers_own_site(company, options, url, gets):
    assert forms.own_site_option(company, options, url) == gets


def test_the_own_site_goes_before_linkedin(monkeypatch):
    p = config.profile()
    monkeypatch.setattr(config, "profile", lambda: {**p, "defaults": {**p["defaults"], "how_did_you_hear_options": ["Social Media", "Other"], "how_did_you_hear_last": ["LinkedIn"]}})
    f = {"label": "How Did You Hear About Us?", "heard": ["Social Media", "Other"], "heard_last": ["LinkedIn"]}
    first = lambda who, options: next((o for _, pick in forms._own_picks({**f, "employer_site": who}, "x") if (o := pick(options))), None)  # noqa: E731
    assert first(["First Student", ""], FIRST) == "FirstStudentInc.com (ss)" and first(["KLA", ""], KLA) == "Social Network: Linkedin"
    assert first(["Richland County Government", RICHLAND_AT], RICHLAND) == "Richland County Career Portal" and first(["Lexington", ""], RICHLAND) is None
