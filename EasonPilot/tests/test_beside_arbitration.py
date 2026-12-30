"""Beside an agreement to arbitrate the whole page is read strictly. What the page says of its voluntary survey, and questions about
other employers, are no promise."""
import pytest

from jobagent import config
from jobagent.apply import answers

ARB = "I understand that, if hired, I will be required to consent to the terms of the Acme Services, LLC mandatory arbitration agreement for the resolution of all employment related claims."


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}})


@pytest.mark.parametrize("text", [
    "Completion of this form is voluntary. Whatever your decision, it will not be considered in the hiring process or thereafter. Any information that you do provide will be recorded and maintained in a confidential file.",
    "The information you share is maintained separately and confidentially.",
    "Provision of this information is voluntary and information you provide will be treated confidentially.",
    "This information will be maintained by Target in accordance with all applicable laws and regulations, and will remain confidential.",
    "I choose not to disclose", "Choose not to Disclose", "I choose not to disclose this information (United States of America)",
    "Do you now, or have you in the past, have any personal relationships, such as friendships or family connections with vendors, contractors, or competitors of NCR Atleos?",
    "Do you currently work for a competitor of Linde or any of its affiliates and/or are you subject to any post-employment restrictions, such as a noncompete or other agreement, "
    "that could impact your ability to provide services to Linde?",
    "Have you signed an agreement with a current/previous employer containing a provision relating to assignment of rights to inventions, confidentiality of information, non-competition or non-solicitation?",
    "Have you received any disciplinary action in the last 6 months?", "Are you a prior employee of a Hitachi Group company?"])
def test_nothing_is_promised(text):
    assert not answers.binding_sentences(f"{ARB}\n{text}") and not answers.binding_sentences(f"{text}\n{ARB}")


@pytest.mark.parametrize("text", [
    "Any information that you do provide will be maintained confidentially by you.", "The information you provide will be kept confidential and you will not disclose it.",
    "This information will remain confidential, and disclosing it costs the applicant a fee.", "ANY INFORMATION YOU PROVIDE WILL BE TREATED AS OUR PROPERTY AND MAY BE DISCLOSED TO COMPETITORS",
    "Whatever your decision, it will not be considered in the hiring process unless a claim is filed within 30 days.",
    "Information we give you in interviews will be treated confidentially.", "The information will be treated confidentially by Candidates.",
    "I choose not to disclose what I learn in interviews", "I will not disclose this information",
    "Do you agree that the losing party shall pay all costs?", "Are you willing to share equally the fees of the arbitrator?", "Do you accept that claims must be filed within 180 days?",
    "Have you read this agreement, and do you waive any claim older than six months?", "Do you understand that you will not compete with the Company for one year?",
    "Are you under a duty to bring any dispute within 90 days by signing below?", "Will you keep our trade secrets confidential?",
    "The losing party shall pay the costs. Have you received any disciplinary action in the last 6 months?"])
def test_a_promise_still_stops(text):
    assert answers.binding_sentences(f"{ARB}\n{text}")
