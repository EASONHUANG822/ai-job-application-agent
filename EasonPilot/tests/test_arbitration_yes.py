"""Arbitration from now on, and jobs where a non-compete may have to be signed once hired."""
import pytest
from jobagent import config
from jobagent.apply import answers, forms

ARBITRATION = [
    # Entravision, Waste Connections, BJ's, Turner, Target, an employer, AIG, Oxford, Greystar, Aflac, Live Nation: their own sentences
    "As a condition of the Company considering my application for employment, the Company and I agree, to the fullest extent allowed by law, to resolve any controversy, claim or dispute relating to or arising out of this application or my eventual employment by final and binding arbitration.",
    "The Company and I mutually understand, contract and agree that any and all claims and disputes, past, present or future, arising out of or related to my application for employment, shall be decided by an arbitrator through arbitration and not by way of court or jury trial.",
    "Both I and the Company waive any right to pursue claims in arbitration on a class basis, as a collective action, or as a representative action.",
    "There will be no right or authority for any claim and/or dispute covered under this Arbitration Agreement to be brought, heard, or arbitrated as a class action and/or collective action.",
    "The parties agree that the aggrieved party must make a written “Request for Arbitration” of any claim to the other party no later than the expiration of the statute of limitations (deadline for filing) that applicable state or federal law prescribes for the claim.",
    "The Company and I agree to arbitrate any dispute that may arise regarding my application for employment and hiring decision related thereto.",
    "By continuing, you agree to the terms & conditions of Target’s Mutual Arbitration Agreement.",
    "If you accept an offer of employment, you will be required to sign a written agreement giving up your right to sue in court and agreeing to final and binding arbitration of certain employment-related claims.",
    "As a condition of initial employment or continued employment, the Company may require you to enter into an agreement that requires mandatory arbitration of certain disputes.",
    "I understand that, if hired, I will be required to consent to the terms of the Greystar Management Services, LLC mandatory arbitration agreement for the resolution of all employment related claims.",
    "I understand that if hired, my employment or termination will be resolved through mutually binding arbitration in accordance with the Aflac’s Mutual Agreement to Arbitrate Claims, which I have the right to review and request.",
    "Claims for workers’ compensation benefits, and discrimination charges filed with a governmental agency are not covered by this arbitration agreement, and such claims may be presented to the appropriate court or agency.",
]
LATER = [
    "If employed, I understand that as a condition of employment that I may be required to agree to and sign a non-solicitation, non-disclosure, and/or other similar agreements.",
    "I also agree to notify the organization during the pre-employment process of any non-solicitation, non-disclosure, and/or other similar agreements that I may have already signed with current and former employers.",
    "I also agree to notify the organization during the pre-employment process of any confidentiality, non-compete, and/or other similar agreements that I may have already signed with current and/or former employers, or other potential conflict.",
    "I understand that if I am offered employment, I may be required to sign a non-solicitation, non-disclosure and/or non-competition agreement, as a condition of employment.",
    "I also understand and agree that, as a condition of Company employment, I may be required to execute one or more agreements, including a “Non-Competition Agreement,” which may include provisions which restrict my ability to join a competitor of the Company if or when I leave Company employment.",
    "Additionally, if I am offered employment, it would be conditional upon my agreement to (1) sign and return to The Toro Company an employee agreement, which contains various obligations, including but not limited to, confidentiality, assignment of patentable inventions and non-competition obligations.",
    "I acknowledge that any job offer I receive from the Company is conditioned on my execution of all agreements the Company may require relating to employment, confidentiality, non-competition and/or non-solicitation, and the ownership of inventions developed by me while in the Company’s employ.",
    "Initial: I further understand that if I am offered employment, I may be required to sign an employment agreement regarding non-solicitation, non-competition, inventions and/or non-disclosure agreement, as a condition of employment, depending on the state in which I am employed.",
]
REFERENCES = [
    "I consent to being discussed by any person contacted by the organization and waive all rights to bring any action for defamation, invasion of privacy or any similar claim against anyone that provides information to the organization with a good faith belief that the information provided is true.",
    "I release such persons and organizations from any legal liability in making such statements.",
    "If required, and at an agreed upon time, I give The Toro Company permission to contact previous employers, references and others and release the Company and/or its authorized agents from any liability as a result of such contact.",
    "I hereby give the Company permission to contact schools, previous employers (unless otherwise indicated), references, and others, and hereby release the Company from any liability as a result of such contract.",  # Risewell Homes, "contract" is theirs
]
ASKED = [
    # more than arbitration
    "I agree that any arbitration claim must be filed within 180 days of the event or it is waived.",
    "I agree to arbitrate all disputes, and any demand for arbitration must be made within one (1) year of the event giving rise to the claim.",
    "I agree to binding arbitration and waive any longer statute of limitations.",
    "The Company and I agree to split the cost of the arbitration filing fee and arbitrator’s fee.",
    "I agree to arbitration, and the prevailing party shall recover its attorneys' fees and costs.",
    "I agree to arbitration and will pay half of the arbitrator's fees.",
    "I agree to submit all disputes to arbitration and waive any right to punitive damages.",
    "I agree to binding arbitration and release the Company from all claims arising before today.",
    "I agree to binding arbitration and to indemnify the Company against any losses.",
    "I agree to binding arbitration and will not compete with the Company for twelve months.",
    "I agree to arbitration and that I waive the right to file a charge with the EEOC.",
    # no arbitration in it
    "I agree to waive my right to a trial by jury in any action or proceeding involving any claim related to my employment.",
    "I agree to waive any right I may have to be a member of a class action lawsuit against the Company.",
    "US Arbitration-Policy For information regarding the employment arbitration policy please go to our site US/Non-California ONLY Waiver of Jury Trial Should I become employed, as a condition of my employment, I agree to waive my right to a trial by jury in any action.",
    "For any claim not subject to arbitration, I agree to waive my right to a jury trial, and all others are resolved by arbitration.",
    # an agreement made now
    "If hired, I agree to be bound by the attached Non-Competition Agreement.",
    "By submitting this application I accept the Company's Non-Disclosure Agreement, and as a condition of employment I may be required to sign others.",
    "As a condition of employment I may be required to sign a non-solicitation agreement, and I hereby agree not to solicit customers.",
    "I may be required to sign a non-disclosure agreement before the interview, which I accept.",
    "If employed, I may be required to sign a non-compete agreement and to repay training costs.",
    "I hereby agree to the Non-Disclosure Agreement with the Company.",
    "I agree to notify the Company of any non-compete agreements I may have signed and to indemnify the Company for any breach.",
    # near the references' sentences
    "I hereby give the Company permission to contact schools, previous employers, references, and others, and hereby release the Company from any liability.",
    "I hereby give the Company permission to contact schools, previous employers, references, and others, and hereby release the Company from any liability as a result of such contact or my employment.",
    "I consent to being discussed by any person and waive all rights to bring any action for defamation or wrongful termination against the organization.",
]


@pytest.fixture
def yes(monkeypatch):
    p = {**config.profile(), "agreements": {"release_for_background_checks": True, "arbitration": True, "class_waiver": True, "arbitration_unread": True, "sign_later_if_hired": True}}
    monkeypatch.setattr(config, "profile", lambda: p)
    return p


def _box(text):
    return {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}


@pytest.mark.parametrize("text", ARBITRATION + LATER)
def test_covered_with_his_yes_only(text, monkeypatch, yes):
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Acme")
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {"release_for_background_checks": True}})
    assert answers.binds(_box(text), True, "Acme")


@pytest.mark.parametrize("text", REFERENCES)
def test_what_references_say(text, monkeypatch, yes):
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Acme")
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {"arbitration": True, "class_waiver": True, "arbitration_unread": True, "sign_later_if_hired": True}})
    assert answers.binding_sentences(text)


@pytest.mark.parametrize("text", ASKED)
def test_the_rest_still_stops(text, yes):
    assert answers.binds(_box(text), True, "Acme")


@pytest.mark.parametrize("text", [*ASKED, "I agree that I will not compete with the Company for one year after I leave."])
def test_and_stops_when_it_is_printed_on_the_page(text, yes):
    assert answers.binding_sentences(text)


@pytest.mark.parametrize("key,text", [("arbitration", LATER[0]), ("sign_later_if_hired", ARBITRATION[0])])
def test_one_yes_is_not_the_other(key, text, yes, monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {key: True}})
    assert answers.binds(_box(text), True, "Acme")


def test_a_box_named_after_the_agreement(yes):
    for label in ("Arbitration Policy — I acknowledge", "I agree to the terms of the Arbitration Agreement"):
        assert not answers.binds({"id": "a", "label": label, "kind": "checkbox_single"}, True, "Acme")
    assert answers.binds({"id": "a", "label": "I agree to the terms of the Non-Compete Agreement", "kind": "checkbox_single"}, True, "Acme")


def test_the_facts_say_both(yes, monkeypatch):
    said = answers.facts_text(yes)
    assert "by arbitration instead of in court" in said and "may have to sign a non-compete" in said
    left = said.split("This doesn't cover ")[1].split("\n")[0]
    assert not left.startswith("arbitration") and "jury trial" in left and "shorter time to sue" in left
    without = {**yes, "agreements": {"release_for_background_checks": True}}
    assert "This doesn't cover arbitration, a non-compete" in answers.facts_text(without)


@pytest.mark.parametrize("options,pick", [
    (["Facebook", "LinkedIn", "Indeed"], "LinkedIn"), (["Indeed", "Job Board - LinkedIn"], "Job Board - LinkedIn"), (["LinkedIn Job Posting", "Glassdoor"], "LinkedIn Job Posting"),
    (["LinkedIn Recruiter", "Indeed"], None), (["Indeed / LinkedIn / Glassdoor"], None), (["LinkedIn message from an employee"], None), (["Indeed", "Glassdoor"], None),
    (["LinkedIn Event", "Linked In"], "Linked In")])
def test_linkedin(options, pick):
    assert forms.heard_option("LinkedIn", options) == pick


def _source(options, monkeypatch, last=("LinkedIn",), company="Acme"):
    p = config.profile()
    p = {**p, "defaults": {**p["defaults"], "how_did_you_hear_options": ["Social Media", "Other", "Company Website"], "how_did_you_hear_last": list(last)}}
    monkeypatch.setattr(config, "profile", lambda: p)
    f = {"id": "s", "label": "How did you hear about us?", "kind": "select", "required": True, "options": options, "value": ""}
    row = {"id": "j", "company": company, "url": "https://acme.wd5.myworkdayjobs.com/x/job/1", "title": "Intern", "screen_json": None, "resume": None}
    monkeypatch.setattr(answers, "LLM", lambda *a, **k: type("L", (), {"json_chat": lambda *a, **k: {"answers": [{"id": "s", "value": answers.UNKNOWN}]}})())
    return f, row, p


@pytest.mark.parametrize("options,want", [
    (["Indeed", "LinkedIn", "Handshake"], "LinkedIn"), (["LinkedIn", "Other"], "Other"), (["LinkedIn", "Acme Website"], "Acme Website"), (["Indeed", "Handshake"], None)])
def test_linkedin_comes_last(options, want, monkeypatch):
    f, row, p = _source(options, monkeypatch)
    picks = [o for w in config.heard_options("Acme") if (o := forms.heard_option(w, options))] or [o for o in [forms.own_site_option("Acme", options, row["url"])] if o] \
        or [o for w in config.heard_last() if (o := forms.heard_option(w, options))]
    assert (picks or [None])[0] == want
    chosen = next((o for _, pick in forms._own_picks({**f, "heard": config.heard_options("Acme"), "heard_last": config.heard_last(), "employer_site": ["Acme", row["url"]]}, "x") if (o := pick(options))), None)
    assert chosen == want


def test_nothing_changes_without_the_setting(monkeypatch):
    f, row, p = _source(["Indeed", "LinkedIn"], monkeypatch, last=())
    assert config.heard_last() == [] and next((o for _, pick in forms._own_picks({**f, "heard": config.heard_options("Acme")}, "x") if (o := pick(f["options"]))), None) is None


def test_what_a_non_compete_is_promises_nothing():
    """The examples behind "Are you bound by any agreements …?", answered No, stopped the application."""
    page = ("Are you bound by any agreements with your current or previous employer that limit your actions after leaving their company? "
            "If yes, share the specific type of agreement and when it expires. Examples:\nNon-compete agreements, which prevent you from working for a competitor\n"
            "Non-solicitation agreements, which restrict you from soliciting clients or employees from your former employer.\nNo")
    assert answers.binding_sentences(page) == []
    for more in ("Non-compete agreements, which prevent you from working for a competitor, are a condition of your employment.",
                 "Non-compete agreements, which prevent you from working for a competitor and which you accept by applying.",
                 "I agree to non-compete agreements, which prevent me from working for a competitor.",
                 "By applying you accept a non-compete agreement, which prevents you from working for a competitor."):
        assert answers.binding_sentences(more), more


ALONE = [
    "Both I and the Company waive any right to pursue claims in arbitration on a class basis, as a collective action, or as a representative action.",
    "I agree that any dispute with the Company will be decided by binding arbitration. Claims must be brought individually and not as part of a class.",
    "I agree to binding arbitration of any dispute with the Company, on an individual basis only.",
    "I agree to submit any dispute to binding arbitration. The arbitrator may not consolidate the claims of more than one person.",
    "I agree that any dispute with the Company will be decided by binding arbitration, and I waive any right to a class or collective action.",
    "Mutual Arbitration Agreement (US only) By continuing, you agree to the terms & conditions of Target’s Mutual Arbitration Agreement.",   # behind a link
]


@pytest.mark.parametrize("text", ALONE)
def test_alone_and_never_as_a_group_is_asked_by_itself(text, yes, monkeypatch):
    """He was asked about arbitration as "no going to court"; that he can't join others wasn't said."""
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {**yes["agreements"], "class_waiver": False, "arbitration_unread": False}})
    assert answers.binds(_box(text), True, "Acme") and answers.binding_sentences(text)
    said = answers.facts_text(config.profile())
    assert "rules out class" in said.split("This doesn't cover ")[1].split("\n")[0]


def test_plain_arbitration_needs_no_second_yes(yes, monkeypatch):
    text = ARBITRATION[0]
    assert not answers._AS_A_GROUP.search("a claim of discrimination against a protected class") and not answers._AS_A_GROUP.search("the class of work")
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {**yes["agreements"], "class_waiver": False, "arbitration_unread": False}})
    assert not answers.binds(_box(text), True, "Acme") and not answers.binding_sentences(text)


def test_an_agreement_nobody_can_read_has_its_own_yes(yes, monkeypatch):
    """Named or linked, its text not on the page: it may ask for costs or a shorter time to sue. One to be signed after hiring is read then (Greystar)."""
    monkeypatch.setattr(config, "profile", lambda: {**yes, "agreements": {**yes["agreements"], "arbitration_unread": False}})
    later = "I understand that, if hired, I will be required to consent to the terms of the Greystar Management Services, LLC mandatory arbitration agreement for the resolution of all employment related claims."
    assert not answers.binds(_box(later), True, "Acme") and not answers.binding_sentences(later)
    assert not answers.binds(_box(ARBITRATION[0]), True, "Acme")
    for text in (ALONE[-1], "I have read and agree to the Mutual Arbitration Agreement.",
                 "If hired, I will be required to sign a handbook, and I hereby agree to the terms of the Company's Arbitration Policy."):
        assert answers.binds(_box(text), True, "Acme"), text
    assert "isn't on the page" in answers.facts_text(config.profile()).split("This doesn't cover ")[1].split("\n")[0]
