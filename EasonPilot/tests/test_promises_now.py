"""Promises that hold from the moment the form is sent, and name none of the usual words ("non-compete", "waive", "release"): only
the last check, a model, was left to see them. What the applicant said yes to in general goes through as before. Made-up sentences."""
import time

import pytest

from jobagent import config
from jobagent.apply import answers

INTERVIEW = {"match": "^(?!.*(compet|solicit|arbitrat|indemnif|liquidated|class action|waive)).*(applicant|candidate|interview)\\w*\\b.*(non-?\\s?disclosure|confidentiality) agreement",
             "answer": "Yes, the applicant agrees to interview confidentiality agreements"}


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    p = {**config.profile(), "agreements": {"release_for_background_checks": True, "inventions_belong_to_employer": True, "arbitration": True, "sign_later_if_hired": True}}
    monkeypatch.setattr(config, "profile", lambda: p)
    monkeypatch.setattr(answers, "_entries", lambda: [INTERVIEW])


def stops(text):
    """The three ways a form may put it: on the page, printed beside a tick box, as the words of the box itself."""
    beside, own = ({"id": "a", "kind": "checkbox_single", **x} for x in ({"label": "I agree", "terms": text}, {"label": text}))
    return [bool(answers.binding_sentences(text)), bool(answers.binding_part(beside)), bool(answers.binds(own, True, "Acme"))]


SECRETS = """I agree not to disclose any confidential information.
I will not disclose or use any proprietary information of the Company.
I agree to keep all information I receive confidential.
I agree to maintain the confidentiality of all information provided to me.
I will hold in strict confidence everything I learn about the Company.
I shall refrain from disclosing any confidential information.
I am prohibited from disclosing confidential information.
I understand that I cannot disclose any trade secrets.
I acknowledge that I have a duty to keep Company information confidential.
I agree that everything I learn is confidential.
Applicant shall not disclose any confidential information.
Applicants agree not to disclose confidential information.
You agree to keep our discussions confidential.
By submitting this application you agree not to disclose any information about our products.
By clicking Submit, you promise to keep our information secret.
I agree not to take photographs or share anything I see during the visit.""".split("\n")
WORK = """I agree not to work for a competitor.
I agree not to work for a competitor for one year after leaving Acme, Inc.
I agree that I will not accept employment with a competitor.
You agree that you will not work for a competitor for 12 months.
I will not take a job with a competitor for one year.
I will not engage in any business that competes with the Company.
I agree not to compete with the Company.
I agree to stay out of the industry for one year.
I agree not to recruit employees of the Company.
I agree not to solicit clients.
I agree to be bound by a restrictive covenant.""".split("\n")
COURT = """I give up my right to sue.
I agree to give up my right to sue the Company for any reason.
I agree not to sue the Company.
I covenant not to sue.
I promise never to bring a lawsuit against the Company.
I will not take the Company to court.
I agree not to pursue legal remedies against the Company.
I am giving up my right to go to court.
I forfeit any right to bring a claim.
I agree not to join a class action.
I agree to bring claims only on an individual basis.
I will not hold the Company liable for any injury.
I waive trial by jury.
I give up the right to a jury trial.
Both parties waive jury trial.
Trial by jury is waived.
Applicant waives trial by jury.
No jury trial will be available for any dispute.
I agree that any dispute will be decided by a judge and not by a jury.
I agree to have all matters tried without a jury.""".split("\n")
SPEECH = """I will not give interviews to reporters.
I agree not to talk to journalists.
I will not discuss the interview with the press.
I won't post negative things on social media.
I will not post negative comments about the Company on social media.
I won't say anything bad about the Company online.
I agree not to leave negative reviews.
I will not criticize the Company publicly.""".split("\n")
MONEY = """I agree to repay the Company for training costs if I leave within one year.
If I leave within 12 months, I will reimburse the Company for the cost of my training.
I agree that training costs will be deducted from my final paycheck.
I agree to pay back my sign-on bonus if I resign within a year.
I owe the Company the cost of training if I quit.
I will be charged for the training if I leave early.
I agree to pay liquidated damages.
I will pay the Company's legal fees.
By applying you agree to pay a $500 fee if you decline an offer.
I assign all my inventions, including those made before my employment, to the Company.
I give the Company the rights to all ideas I share in this application.""".split("\n")


@pytest.mark.parametrize("text", SECRETS + WORK + COURT + SPEECH + MONEY)
def test_a_promise_that_holds_from_now_on_stops(text):
    assert stops(text) == [True] * 3


@pytest.mark.parametrize("text", """If hired, I may be required to sign a confidentiality agreement.
I understand that I may be required to sign a non-compete agreement if I am hired.
I understand that if I am offered employment, I may be required to sign a non-solicitation and non-disclosure agreement, as a condition of employment.
I agree that all inventions I make in the course of my employment belong to the Company.
I agree to resolve any dispute by binding arbitration and not in court before a jury.
I release from all liability all persons supplying such information.
I promise I will not bring any legal claims against my former employers due to their responses to any reference request.
I agree not to sue any person for providing information about me.
I will not hold my former employers liable for the information they give about me.""".split("\n"))
def test_what_he_said_yes_to_in_general_goes_through(text):
    assert stops(text) == [False] * 3


@pytest.mark.parametrize("text", """I understand that all information in my application will be kept confidential.
I agree that Acme will not disclose my confidential information.
I agree that Acme may share my confidential information with its affiliates.
I agree that my personal information may be shared with third parties, who must keep it confidential.
I understand that the Company keeps my information confidential and I agree to its privacy policy.
We will not retaliate against you for discussing your wages.
The Company will reimburse my relocation expenses.
Do you agree to our Privacy Policy, under which we keep your data confidential?
I agree to the relocation policy, by which the Company will reimburse my relocation costs.
This policy does not prevent me from filing a charge with the EEOC.""".split("\n"))
def test_the_employers_own_word_is_no_promise_of_his(text):
    assert stops(text) == [False] * 3


@pytest.mark.parametrize("text", """You will maintain the confidentiality of employee records.
Candidates must be able to maintain confidentiality.
You will benchmark competitor products and share what you learn.
I will not be contacted about other recruiting opportunities.
I will not require sponsorship to work for the Company.
I will not be able to work on competition days.
I cannot share work samples because they are confidential.
I will not be able to participate in class activities.
I do not wish to disclose this information.
I will return the completed form to HR at no cost.
I will not be eligible for relocation reimbursement.
Employees are paid for jury duty.
I agree to the jury duty leave policy without loss of pay.
I am not subject to any agreement not to compete.
I agree not to submit confidential information in my application.
You shall not remove any copyright or proprietary notice from this website.
I agree to keep my password confidential.
You agree to maintain the confidentiality of your account and password.
I will not disclose to the Company any confidential information of any former employer.""".split("\n"))
def test_words_that_only_look_like_one(text):
    assert stops(text) == [False] * 3


APPLICANT = ["I will not disclose any confidential information that I learn during the interview.", "I understand that I must keep the interview questions confidential.",
             "You agree not to share any information about this assessment.", "I agree to keep what I am told in the hiring process confidential."]


@pytest.mark.parametrize("text", APPLICANT)
def test_secrets_of_the_interview_alone_have_his_yes(text, monkeypatch):
    """Applicants' confidentiality agreements that are about nothing else: his yes kept in answers.yaml. Without that entry they stop."""
    assert stops(text) == [False] * 3
    monkeypatch.setattr(answers, "_entries", lambda: [])
    assert stops(text) == [True] * 3


@pytest.mark.parametrize("text", ["I agree to keep the interview and all Company information confidential for five years.", "I will not discuss the interview with the press.",
                                  "I will not disclose what I learn in the interview, nor work for a competitor.", "I agree to keep the interview confidential and to pay damages if I do not.",
                                  "I agree to keep all information about the Company, its customers and employees confidential during the hiring process.",
                                  "I will not disclose any confidential information learned in the interview or during my employment."])
def test_more_than_the_secrets_of_the_interview_stops(text):
    assert stops(text) == [True] * 3


@pytest.mark.parametrize("text", ["I will not sue the Company for its decision not to hire me, over information in my application.",
                                  "I will not bring claims against former employers for giving references and I will not work for a competitor.",
                                  "I agree not to sue the Company for providing a drug test."])
def test_a_yes_to_references_covers_nothing_else(text):
    assert stops(text) == [True] * 3


@pytest.mark.parametrize("text", ["Do you agree to keep all company information confidential?", "Do you agree not to work for a competitor?", "Would you agree to repay relocation costs if you leave within 12 months?"])
def test_asked_as_a_question_it_is_the_yes_that_binds(text):
    assert answers.binds({"id": "a", "label": text, "kind": "radio", "options": ["Yes", "No"]}, "Yes", "Acme")


@pytest.mark.parametrize("text", ["Are you able to maintain confidentiality?", "Are you bound by any agreement not to disclose confidential information of a former employer?", "Do you currently work for a competitor?",
                                  "I agree to return all Company property when I leave.", "I agree to comply with all Company policies including the confidentiality policy."])
def test_questions_that_bind_nobody(text):
    assert stops(text) == [False] * 3


def test_a_list_of_promises_line_by_line():
    found = answers.binding_sentences("I agree to the following:\n1. Not disclose any confidential information.\n2. Not work for a competitor.\nThe Company is an equal opportunity employer.\nKeep in touch.")
    assert found == ["Not disclose any confidential information.", "Not work for a competitor."]
    assert not answers.binding_sentences("We offer the following:\nKeep your information confidential")
    assert not answers.binding_sentences("What you will do:\nMaintain the confidentiality of all customer information\nWork with competitors' data")


def test_the_courts_given_up_beside_arbitration_are_that_arbitration():
    """He agreed to arbitration, which means just this. A class waiver on the same page still stops."""
    page = "I agree that any dispute will be resolved by binding arbitration. I understand that I give up my right to go to court and to a jury."
    assert not answers.binding_sentences(page)
    assert answers.binding_sentences(page + " I agree not to join a class action.")
    assert answers.binding_sentences(page + " I agree not to work for a competitor.")


def test_a_long_page_is_read_in_no_time():
    page = "I will be part of the team and you agree with candidates that they will share all the work with the company and its customers " * 1500
    began = time.perf_counter()
    answers.binding_sentences(page)
    answers.binding_part({"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": page})
    assert time.perf_counter() - began < 5
