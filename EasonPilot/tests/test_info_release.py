"""Releasing "all such persons" from claims over "this information": covered by his yes to background checks, but only
together with the sentence before it, and only when neither says more."""
import pytest

from jobagent import config
from jobagent.apply import answers

ASKS = ("To this end, I hereby authorize, without reservation, any law enforcement agency, administrator, local, state or federal agency, institution, school or university (public or private), "
        "information service bureau, employer, or insurance company to furnish any and all background information (including, but not limited to, driving and/or motor vehicle records) requested by the Company.")
RELEASE = "I release all such persons and/or entities of any and all claims relating to and liability arising from the provision of this information."
END = "Checking the checkbox below is equivalent to a handwritten signature."


@pytest.fixture
def yes(monkeypatch):
    p = {**config.profile(), "agreements": {"release_for_background_checks": True, "inventions_belong_to_employer": True, "arbitration": True, "sign_later_if_hired": True}}
    monkeypatch.setattr(config, "profile", lambda: p)
    return p


def stops(text):
    """(the page read as a whole, the box that stands under it): both have to agree."""
    box = {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}
    found = bool(answers.binding_sentences(text)), bool(answers.binding_part(box))
    assert found[0] == found[1] == bool(answers.binds(box, True, "Acme")), found
    return found[0]


@pytest.mark.parametrize("asks", [
    ASKS, "I authorize any former employer, school or person to provide employment and education records to the Company.",
    "I hereby authorize my previous employers, schools and references to release any and all information, records and transcripts about me.".replace("any and all", "any and all education")])
@pytest.mark.parametrize("release", [
    RELEASE, "I hereby release the Company and all such persons from any liability resulting from the furnishing of such information.",
    "I release such\norganizations and the Company from all claims and liabilities arising from the disclosure of this information."])
def test_who_tells_and_what_stand_in_the_sentence_before(yes, asks, release):
    assert not stops(f"I understand that I may be asked for more. {asks} {release} {END}")
    assert not stops(f"{asks}\n{release}\n\n{END}")


def test_without_his_yes_it_stops(monkeypatch):
    p = {k: v for k, v in config.profile().items() if k != "agreements"}
    monkeypatch.setattr(config, "profile", lambda: p)
    assert stops(f"{ASKS} {RELEASE}")


@pytest.mark.parametrize("asks", [
    "", "I authorize the Company to verify what I wrote.", "I agree to tour the plant.",
    ASKS.replace("insurance company", "physician"), ASKS.replace("background information", "medical information"), ASKS.replace("background information", "information"),
    ASKS.replace("driving and/or", "drug test results,"), ASKS.replace("requested by the Company", "requested by the Company, including workers' compensation claims"),
    ASKS.replace("requested by the Company", "used by the Company's AI to assess me"), ASKS.replace("background information", "background information and biometric data"),
    ASKS.replace("background information", "credit information"), ASKS[:-1] + " and I agree to a medical examination.",
    "I agree to a drug test and hereby authorize any laboratory, school or employer to furnish any and all background information.",
    "I agree to the following: " + ASKS, "I will take a medical examination and\n" + ASKS, ASKS + " I will take a drug test.",
    ASKS + " I agree that an AI tool may assess me."])
def test_another_sentence_before_it_stops(yes, asks):
    assert stops(f"{asks} {RELEASE} {END}")


@pytest.mark.parametrize("release", [
    "I release all such persons and/or entities of any and all claims.", "I release the Company from any and all liability.",
    "I release the Company of any and all claims relating to and liability arising from the provision of this information.",  # nobody of those who tell: another sentence
    RELEASE.replace("the provision of this information", "the provision of this information or my employment"),
    RELEASE.replace("the provision of this information", "the provision of this information and any injury at the workplace"),
    RELEASE.replace("the provision of this information", "the provision of medical examinations"), RELEASE.replace("the provision of this information", "drug testing"),
    RELEASE.replace("the provision of this information", "the assessment of this information by artificial intelligence"),
    RELEASE.replace("any and all claims", "any and all claims, known or unknown,"), RELEASE.replace("this information", "this information, including claims for negligence"),
    RELEASE.replace("all such persons and/or entities", "the Company, its insurers and all such persons"), RELEASE[:-1] + " and agree to indemnify them.",
    RELEASE[:-1] + ", and I will repay the Company."])
def test_a_release_of_another_kind_stops(yes, release):
    assert stops(f"{ASKS} {release} {END}")


@pytest.mark.parametrize("after", [
    "This release also covers injuries during my interview.", "It includes medical records and drug tests.", "Also from claims over workplace accidents.",
    "I have read this page. The foregoing release extends to all claims against the Company.", "This applies to the results of a drug test as well."])
def test_a_sentence_that_takes_it_further_stops(yes, after):
    assert stops(f"{ASKS} {RELEASE} {after}")


@pytest.mark.parametrize("other", ["I waive my right to a jury trial.", "I agree to hold the Company harmless from any claim.", "I will not work for a competitor for one year under this non-compete agreement."])
def test_something_else_on_the_page_still_stops(yes, other):
    for text in (f"{ASKS} {RELEASE} {other}", f"{other} {ASKS} {RELEASE}"):
        assert stops(text)
        assert RELEASE not in answers.binding_sentences(text)


def test_everything_else_stays_where_it_was(yes):
    text = f"Read this. {ASKS} {RELEASE} {END}"
    assert answers._without_info_release(text) == text.replace(RELEASE, " " * len(RELEASE))


def test_a_long_text_is_read_quickly(yes):
    import time
    start = time.time()
    for text in ("I authorize " + "any school, " * 4000, ASKS[:-1] * 40, "I release all such " + "persons and " * 4000, (ASKS + " " + RELEASE[:-1] + " x. ") * 60):
        answers._without_info_release(text)
    assert time.time() - start < 5
