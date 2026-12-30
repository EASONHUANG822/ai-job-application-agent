"""Lockton's statement names what somebody signs once employed, and that the house rules count then."""
import pytest

from jobagent import config
from jobagent.apply import answers

LOCKTON = ("I understand that if I am employed I will be required to sign a nondisclosure/nonsolicitation agreement and to abide by all rules and regulations of Lockton Companies.")


def _box(text):
    return {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}


def _with(monkeypatch, **agreements):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": agreements})


@pytest.mark.parametrize("text", [
    LOCKTON,
    LOCKTON.replace("Lockton Companies", "the Company"),
    LOCKTON.replace(" of Lockton Companies", ""),
    LOCKTON.replace("rules and regulations of Lockton Companies", "company policies and procedures"),
])
def test_signing_later_beside_the_house_rules(monkeypatch, text):
    _with(monkeypatch, sign_later_if_hired=True)
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Lockton")


def test_stops_without_his_yes(monkeypatch):
    _with(monkeypatch)
    assert answers.binding_sentences(LOCKTON)


@pytest.mark.parametrize("text", [
    LOCKTON[:-1] + ", the attached Non-Compete among them.",
    LOCKTON[:-1] + " and to pay back all training costs.",
    LOCKTON[:-1] + " and I waive my right to a jury trial.",
    LOCKTON.replace("all rules and regulations", "the terms of the attached agreement"),
    LOCKTON.replace("all rules and regulations of Lockton Companies", "the non-compete for two years"),
    LOCKTON.replace("I will be required to sign", "I am bound by"),
    LOCKTON.replace("if I am employed I will be required to sign", "I hereby sign"),
    LOCKTON + " I agree not to solicit clients of Lockton for two years.",
])
def test_anything_more_stops(monkeypatch, text):
    _with(monkeypatch, sign_later_if_hired=True)
    assert answers.binding_sentences(text)
