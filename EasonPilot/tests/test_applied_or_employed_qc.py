"""The other half of the question has to be about this employer too: the record of applications says nothing of SQL or of the government."""
import pytest

from jobagent.apply import answers
from jobagent.apply.forms import norm


@pytest.mark.parametrize("label", ["Have you applied or worked with SQL?", "Have you applied and/or worked with machine learning models?", "Have you applied or worked in an agile environment?",
                                   "Have you applied for a job or been employed by the federal government?", "Have you applied for a job or been employed by the U.S. Government?",
                                   "Have you applied for a position or worked for any of our competitors?", "Have you applied for a role or worked at a bank?"])
def test_not_about_this_employer(label):
    assert not answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("label", ["Have you applied for work or been employed by Blue Cross Blue Shield of Massachusetts?", "Have you applied to or worked for Acme Health?",
                                   "Have you applied for or been employed by Acme Health?", "Have you applied for employment with or been employed by The Acme Company?",
                                   "Have you applied or been employed here?", "Have you applied for a position or worked with us?"])
def test_about_this_employer(label):
    assert answers._asks_if_applied(norm(label))
