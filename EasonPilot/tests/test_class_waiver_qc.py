"""Only alone, in other words; and an explanation that isn't one."""
import pytest

from jobagent import config
from jobagent.apply import answers

AGREED = "I agree that any dispute with the Company will be decided by binding arbitration"
ANALOG = ("Are you bound by any agreements with your current or previous employer that limit your actions after leaving their company? If yes, share the specific type of agreement and when it "
          "expires.{0}Examples:{0}Non-compete agreements, which prevent you from working for a competitor{0}Non-solicitation agreements, which restrict you from soliciting clients or employees from your former employer.")


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}}
    monkeypatch.setattr(config, "profile", lambda: profile)
    return profile


@pytest.mark.parametrize("more", [
    ", and no group action is allowed.", ", and I may not act as a private attorney general.", ", and not with other employees.", ". Group actions are not permitted.",
    ". Multi-party proceedings are not allowed.", ". There shall be no joinder of parties.", ". You may not participate in a class.", ". Neither of us will act for a group of people."])
def test_only_alone_in_other_words(more, yes):
    box = {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": AGREED + more}
    assert answers.binding_sentences(AGREED + more) and answers.binds(box, True, "Acme")


@pytest.mark.parametrize("between", [" ", "\n"])
def test_examples_under_a_question_promise_nothing(between):
    assert not answers.binding_sentences(ANALOG.format(between))


@pytest.mark.parametrize("text", [
    "I agree to the following: Non-compete agreements, which prevent you from working for a competitor.",
    "By signing below I accept:\nNon-compete agreement, which prevents you from working for a competitor for two years",
    "Non-Disclosure Agreement which prohibits you from disclosing our information.\nSignature"])
def test_the_same_words_without_a_question_stop(text):
    assert answers.binding_sentences(text)
