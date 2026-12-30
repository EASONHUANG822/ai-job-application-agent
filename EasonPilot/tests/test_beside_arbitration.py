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


GOOD = ["We do not, currently, disclose such information to third parties for their direct marketing purposes. If we change this policy, we will update this provision and provide instructions on how you may "
        "make a request for such details.",
        "YOU UNDERSTAND THAT SUBMISSION OF THIS FORM DOES NOT GUARANTEE EMPLOYMENT OR AN INTERVIEW AND DOES NOT REPLACE THE HIRING PROCESS.",
        "It will not be sold to other companies nor will it be shared with Greystar associates not involved in recruiting, screening, hiring, record-keeping, legal compliance, or human resource management.",
        "We will not sell or share your personal information.", "Your information will not be sold to third parties.", "The Company does not disclose personal data to other organizations.",
        "Submission of this application does not constitute an offer of employment.",
        "We do not discriminate in hiring or employment against any individual on the basis of race, color, gender, national origin, ancestry, religion, physical or mental disability, age, veteran status, "
        "sexual orientation, gender identity, marital status or any other status protected by law.",
        "I understand that a false statement, a false answer, an omission or a misleading statement may result in a decision not to hire me, the withdrawal of any offer of employment, or the termination of my "
        "employment with the Company regardless of when it is discovered.",
        "I understand that if any false information is given, or any material fact suppressed, I will not be employed, or, if I am already employed when the information becomes known, my employment may be terminated."]


@pytest.mark.parametrize("text", GOOD)
def test_the_employer_s_word_about_itself(text):
    """Greystar's privacy statement and terms, the four sentences that would have stopped it one after the other."""
    assert not answers.binding_sentences(f"{ARB}\n{text}")


@pytest.mark.parametrize("text", [
    "We will not disclose your information and you will not disclose ours.", "We do not disclose such information to third parties, nor will the applicant disclose the information of the Company.",
    "It is not to be disclosed to third parties.", "It shall not be disclosed.", "This information shall not be disclosed to any other companies.", "It will not be sold or disclosed to other companies.",
    "You will not disclose such information to third parties.", "Such information is not disclosed to third parties by candidates.",
    "Your information will not be sold to third parties and you will not disclose ours.",
    "We will not share your information with Competitors nor will Applicant share Company Information with third parties.",
    "We do not disclose such information to third parties, and all claims must be filed within 6 months.",
    "If we change this policy, we will update this provision and you will be bound by it.",
    "If we change this policy, we will update this provision and provide instructions on how you may make a request for arbitration.",
    "We do not discriminate in hiring, and you will not disclose what you learn.", "We do not discriminate in hiring; I agree not to compete.",
    "Acme does not discriminate in hiring but claims must be filed within 180 days.", "I shall not discriminate or hire away employees.",
    "I understand that a false statement may result in a decision not to hire me and that I will not work for a competitor.",
    "I understand that false information means I will not be hired and I shall pay the costs.", "You will not discriminate, recruit or hire our people.",
    "I will not hire or solicit any employee of the Company.", "I understand that I will not be employed unless I sign the agreement not to compete.",
    "Employees shall not recruit, hire or discriminate."])
def test_a_duty_of_his_beside_it_still_stops(text):
    assert answers.binding_sentences(f"{ARB}\n{text}")
