"""Batch 50, looked at again by somebody else: a paper that is to be signed once hired, and the sentence behind it that makes it binding today; windows
that only look like a chat; Workday's assessment button where it is an offer. Fictional applicant, made-up pages, no network."""
import pytest
from test_covered_button import FORM, page  # noqa: F401
from test_reuse import browser  # noqa: F401
from test_signs_once_hired import his_yes, stops  # noqa: F401

from jobagent.apply import adapters, answers

LATER = ["If hired, I agree to sign the Company's non-compete agreement.", "If hired, I will be required to sign the Company's non-compete agreement."]


@pytest.mark.parametrize("text", [
    # another paper is signed now
    "I agree to sign a confidentiality agreement before an offer and, if hired, a non-compete agreement.", "I agree to sign a non-disclosure agreement, and a non-compete agreement if I am hired.",
    "I agree to enter into the Company's confidentiality agreement, and if hired I agree to sign it.",
    # it isn't about being hired here, or not only
    "If I am employed by a competitor, I agree to sign a non-disclosure agreement.", "Upon hire or before, I agree to sign the Company's non-disclosure agreement.",
    "I agree to enter into a confidentiality agreement with the Company if I am offered a position or not.",
    # more than the signature
    "If hired, I agree to sign the Company's non-compete agreement and will not compete with the Company.", "If hired, I agree to sign the Company's non-compete agreement and I may not join a competitor.",
    "If hired, I agree to sign the Company's 24-month non-compete agreement.", "If hired, I agree to sign the Company's Non-Compete Agreement and Indemnity Agreement.",
    "If hired, I agree to sign, and by these conditions I enter into, a confidentiality agreement.", "If hired, I agree to sign the non-compete agreement that I previously signed.",
    # in capitals nothing but the known words may stand in it either
    "IF HIRED, I AGREE TO SIGN THE COMPANY'S NON-COMPETE AGREEMENT AND PAY BACK MY TRAINING.", "IF HIRED, I WILL BE REQUIRED TO SIGN THE NON-COMPETE AGREEMENT AND PAY BACK MY TRAINING."])
def test_more_than_a_paper_for_later(text):
    assert stops(text)


@pytest.mark.parametrize("first", LATER)
@pytest.mark.parametrize("behind", [
    "This application serves as my signature.", "My typed name counts as my signature.", "By submitting this application I sign it.", "Clicking Submit counts as signing it.", "I accept its terms.",
    "I have read it and agree to it.", "Its terms apply from today.", "It is effective immediately.", "The same obligations apply to me as an applicant.", "Until then I agree to be bound by the same terms.",
    "The restriction lasts two years.", "Its duration is two years after my last day.", "If I break it I owe the Company $10,000.", "A breach costs $10,000.", "If I refuse to sign, I will owe the Company its hiring costs.",
    "A copy is attached and forms part of this application.", "The Company may fill in my signature.", "Should I break that agreement, the Company may take my last paycheck.", "My signature on this form binds me to that agreement.",
    "Its clauses are reproduced on this page and I consent to them.", "I will keep to it even if I am not hired.", "I also agree to the attached version.", "I understand that employment is at will. This application serves as my signature to that agreement."])
def test_the_sentence_behind_it_makes_it_binding(first, behind):
    assert stops(f"{first} {behind}")


def test_nor_behind_no_ties():
    assert stops("I confirm that I am not bound by any non-compete agreement. I accept the one attached.")
    assert stops("I am not subject to any non-compete agreement. This application serves as my signature to the Company's.")


@pytest.mark.parametrize("first", LATER)
@pytest.mark.parametrize("behind", [
    "I understand that my employment is at will.", "I certify that the information in this application is true and complete.", "My electronic signature below is my signature to this application.",
    "By signing and submitting this Employment Application, I certify I am genuinely interested in working for the Company.", "A copy of the agreement will be given to me with my offer.",
    "This application will remain active for 90 days.", "I must provide proof of my right to work in the United States.", "It is my responsibility to keep my contact details up to date.",
    "I agree to the terms of the privacy notice.", "I hereby represent that I have not signed any such covenants or, if signed, that I have fully disclosed such covenants to the Company."])
def test_other_sentences_behind_it_do_not(first, behind):
    assert not stops(f"{first} {behind}")


@pytest.mark.parametrize("behind", [  # everyday company, all of it beside such a sentence in real applications
    "No representative of the Company may enter into any agreement for employment for a specified period.", "Only the president may make an agreement contrary to the foregoing, and it must be in writing and signed by the president.",
    "I understand that this application is not an employment agreement.", "Please sign and date below.", "This application must be signed.", "Refusal to take a drug test will end my application.",
    "I agree that any dispute will be resolved by binding arbitration under the Company's arbitration agreement.",
    'Restrictive covenants, also called "covenants not to compete," are agreements, usually for a specified time period, prohibiting work in areas deemed competitive with a prior job or employer.'])
def test_nor_do_the_everyday_ones(behind):
    assert not stops(f"{LATER[1]} {behind}")


@pytest.mark.parametrize("text", ["If hired, I agree to sign Acme Widgets, Inc.'s Confidentiality and Non-Solicitation Agreement.", "Upon employment, I agree to execute the company’s standard non-disclosure agreement as a condition of my employment.",
                                  "IF HIRED, I AGREE TO SIGN THE COMPANY'S CONFIDENTIALITY AGREEMENT."])
def test_a_paper_for_later_and_nothing_else(text):
    assert not stops(text)


def test_a_long_page_takes_no_time():
    import time
    start = time.monotonic()
    answers.binding_sentences((LATER[1] + " I understand that my employment is at will. ") * 400)
    answers.binding_sentences("If hired, I agree to sign the Company's confidentiality " + "and confidentiality " * 2500)
    assert time.monotonic() - start < 3


BOX = '<style>#c{position:fixed;right:10px;bottom:10px;width:300px;height:70%%;background:#fff;z-index:9} #f{text-align:right}</style><div id=c %s>%s</div>'


def covered(page, attrs, inside):  # noqa: F811
    page.set_content(FORM + BOX % (attrs, inside))
    page.evaluate("document.querySelector('#go').dataset.jaId = 'go'")
    said = page.evaluate(adapters._COVER_JS, "go")
    return said, page.evaluate("getComputedStyle(document.querySelector('#c')).display")


@pytest.mark.parametrize("attrs, inside", [
    ("", "<h3>Virtual assistant</h3><p>Are you 18?</p><label><input type=radio name=a required>Yes</label><button>Next</button>"),
    ("", "<h3>Career Assistant Intern</h3><p>You are applying for this job.</p><button>Go on</button>"), ("", "<h3>Virtual Assistant (Remote)</h3><button>Submit application</button>"),
    ("class=chat-window role=dialog aria-modal=true", "<h3>One more thing</h3><button>Yes</button>"), ("class=apply-chat", "<h3>Chat</h3><p>What is your phone number?</p><input required>"),
    ("", "<h3>Chat with us</h3><p>Enter the code we sent you</p><input type=tel>"), ("class=livechat", "<h3>Sign in</h3><button>Go on</button>"),
    ("", '<h3>Virtual assistant</h3><iframe title="recaptcha challenge"></iframe>')])
def test_what_may_be_the_applications_own_stays(page, attrs, inside):  # noqa: F811
    assert covered(page, attrs, inside) == ("", "block")


@pytest.mark.parametrize("attrs, inside", [("", "<h3>Career Coach</h3><p>Hi! Ask me about your application.</p><input placeholder='Type a message'>"), ("class=oda-chat-wrapper", "<h3>Hello</h3><textarea></textarea>")])
def test_a_chat_is_put_away(page, attrs, inside):  # noqa: F811
    assert covered(page, attrs, inside) == ("chat", "none")


BAR = '<div data-automation-id="applyFlowPage"><ol><li data-automation-id="progressBarActiveStep"></li></ol>%s</div>'


@pytest.mark.parametrize("html, test", [
    ('<h3>Take Assessment</h3><button data-automation-id="inlineAssessmentButton">Take Assessment</button><button>Save and Continue</button>', True), ("<button>Start your assessment</button>", True),
    ("<p>Optional: stand out.</p><button>Take Assessment</button><button>Save and Continue</button>", False), ("<label>Job title*<input required></label><button>Take Assessment</button>", False),
    ("<h1>Thank you for applying!</h1><button>Take Assessment</button>", False), ("<h1>Candidate Home</h1><button>Take Assessment</button><h2>My Applications</h2>", False)])
def test_an_assessment_only_where_the_form_waits_for_it(page, html, test):  # noqa: F811
    page.set_content(BAR % html)
    assert adapters.Workday().assessment(page) is test
