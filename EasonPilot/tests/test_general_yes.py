"""The applicant's yes in general to two kinds of agreement. Everything else that binds still stops the job."""
import pytest

from jobagent import config
from jobagent.apply import answers

CHECKS = [
    "I hereby waive any and all rights and claims I may have regarding the employer, its agents, employees or representatives for seeking, gathering and using information, in a lawful manner, in the employment process.",
    "I hereby release NetApp, my former employers and all other persons from any and all claims, demands or liabilities arising out of or in any way related to such investigation or disclosure.",
    "I release from all liability all persons supplying such information.",
    # An employer's own words, "verify" missing
    "I authorize and release any and all former and/or present employers from any liability whatsoever in connection with 7-Eleven's attempts to my past employment and education.",
    "I also release 7-Eleven, Inc. from any and all liability whatsoever in connection with any attempt to verify my past employment or education.",
    "I give my consent to any former employer to provide information about me and will hold the Company and my former employer harmless from any claim made on that basis.",
    "From the date of my employment, I agree that any invention, discovery or the equivalent that I may make are the sole property of the Company and I agree to assign any and all rights to any such invention or discovery to the Company.",
    # An employer (SuccessFactors),
    "I hereby authorize former and present employer, educational institutions, law enforcement agencies, physicians, or other health care providers, and "
    "other sources of job related information, to give or verify any information they have regarding me, and I release them and their companies and SIA, its "
    "parent companies, subsidiaries, directors, officers and employees from any liability for damage resulting therefrom.",
    # An employer (Workday),
    "I authorize all such requested information to be furnished by any contacted party, and I release the Company and all parties contacted by the "
    "Company from any liability whatsoever concerning the information supplied by them to the Company.",
]
STILL_ASKED = [
    "You and the Company agree that any dispute shall be submitted to binding arbitration.",
    "I waive my right to a jury trial for any claim related to information I provide.",
    "I agree not to compete with the Company for one year, and that inventions belong to the Company.",
    "I agree that any claim relating to my employment must be filed no more than six months after the event, and I waive any statute of limitations to the contrary.",
    "I agree to indemnify and hold harmless the Company from any claim arising from the information I provide.",
    "I waive all claims for unpaid overtime against the Company and release it from any liability for information it holds.",
    "I agree to keep all information confidential under this non-disclosure agreement and waive any claim to it.",
    "I hereby release the Company from any and all liability of whatever kind.",
    # Each of these passed the first version
    "I hereby release and forever discharge the Company and its past, present and future officers from any and all claims, known or unknown, that I have against them.",
    "I waive any and all claims against Acme, its former and current employees and agents, arising out of my application, employment or termination.",
    "I grant the Company the right to use my photographs and release the Company from any claims arising from using them in advertising.",
    "I assume all risk of accident, loss or death and release the Company from all liability while using its facilities.",
    "I release anyone furnishing information about me from liability, and I agree not to work for any competitor for twelve months.",
    "I agree that all inventions I make are the sole property of the Company and that I will hold in strictest confidence all proprietary information.",
    "I release all persons from liability for providing information, and I will reimburse the Company for all costs and attorneys' fees.",
    "I release the Company from liability for verifying my references and waive my right to have any claim decided in court under its Dispute Resolution Program.",
    "I agree that all inventions belong to the Company and submit to the exclusive jurisdiction of the courts of Delaware.",
    "I agree to assign to the Company all inventions I have made before my employment as well as those I make during it, and they are the sole property of the Company.",
    "I agree that any invention I make within twelve months after leaving the Company shall be the sole property of the Company.",
    "I agree that all intellectual property shall belong to the Company whether or not it was made on my own time.",
    "I release the Company from any and all claims of any kind, including claims to any intellectual property, contract or tort.",
    "I consent to a drug test and release the Company and the laboratory from any liability arising from the information it provides.",
    "I release the Company from all liability for the use of artificial intelligence in reviewing the information I provide.",
    "I release the Company and everyone who provides information about me from any liability for the following claims:\nUnpaid wages\nDiscrimination",
    # and of its second round: a further promise behind the release
    *(f"I release former employers from liability for providing information and {x}." for x in (
        "agree to submit all controversies to JAMS for a binding decision", "agree to hold the Company harmless against all losses",
        "agree not to accept employment with a customer of the Company", "I will keep everything I learn about the Company private",
        "covenant not to sue the Company for any reason", "I may only bring claims individually and will not join others")),
    "I agree that inventions belong to the Company and I will not work for a customer or rival firm.",
    "I agree that inventions I make at any time and in any place, during or outside working hours, belong to the Company.",
    "I release the Company from liability for its decision not to hire me, based on information in my application.",
]


@pytest.fixture
def yes(monkeypatch):
    p = {**config.profile(), "agreements": {"release_for_background_checks": True, "inventions_belong_to_employer": True}}
    monkeypatch.setattr(config, "profile", lambda: p)
    return p


@pytest.mark.parametrize("text", CHECKS)
def test_without_his_yes_these_stop(text):
    assert answers.binding_sentences(text)


@pytest.mark.parametrize("text", CHECKS)
def test_with_his_yes_they_pass(text, yes):
    box = {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}
    assert not answers.binding_sentences(text) and not answers.binding_part(box) and not answers.binds(box, True, "Acme")


@pytest.mark.parametrize("text", STILL_ASKED)
def test_the_rest_still_stops(text, yes):
    assert answers.binding_sentences(text)


def test_a_yes_to_one_part_is_no_yes_to_the_arbitration_next_to_it(yes):
    box = {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": CHECKS[2] + " " + STILL_ASKED[0]}
    assert "arbitration" in answers.binding_part(box) and answers.binds(box, True, "Acme")
    assert len(answers.binding_sentences(CHECKS[2] + " " + STILL_ASKED[0])) == 1


def test_the_facts_say_what_he_agreed_to(yes):
    assert "Agreements: the applicant agrees to releasing" in answers.facts_text(yes) and "doesn't cover arbitration" in answers.facts_text(yes)
    assert "Agreements:" not in answers.facts_text({k: v for k, v in yes.items() if k != "agreements"})


def test_therefrom_needs_something_said_about_information_before_it(yes):
    assert answers.binding_sentences("I agree to tour the plant, and I release the Company from any liability for damage resulting therefrom.")
    assert answers.binding_sentences("I authorize the Company to verify my records, and I release the Company from any liability.")
