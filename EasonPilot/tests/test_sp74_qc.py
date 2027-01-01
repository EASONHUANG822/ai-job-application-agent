"""Batch 68 (a third password), seen by somebody who did not write it. Made-up passwords, a made-up home, no network."""
import html
import json

import pytest

from jobagent import config
from jobagent.apply import accounts
from test_reuse import browser  # noqa: F401

FIRST, SECOND, THIRD = "One-1", "Two-22", "Three-333"
ACME = accounts.Site(name="Acme", key="successfactors:acme", domains=())


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path), monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    (tmp_path / "data").mkdir()
    accounts._second_now.clear(), accounts._third_now.clear()

    def write(*spare, second=None, have=()):
        lines = [f"password{n}: {p}" for n, p in zip((2, 3), spare) if p]
        (tmp_path / "credentials.txt").write_text("\n".join(["email: a@b.co", f"password: {FIRST}", *lines]))
        if second is not None:
            (tmp_path / "data/second_password.json").write_text(json.dumps(second))
        if have:
            (tmp_path / "data/accounts.json").write_text(json.dumps({k: {"email": "a@b.co"} for k in have}))
    yield write
    accounts._second_now.clear(), accounts._third_now.clear()


def tried(for_good=False):
    """The passwords a site that refuses everything gets to see."""
    seen, now = [], accounts.password_at(ACME, FIRST)
    while len(seen) < 9:
        seen.append(now)
        if not accounts.switch_password(ACME, now, for_good):
            break
        now = accounts.password_at(ACME, FIRST)
    return seen


@pytest.mark.parametrize("for_good", [False, True])
def test_each_one_is_tried_once(home, for_good):
    home(SECOND, THIRD)
    assert tried(for_good) == [FIRST, SECOND, THIRD] and accounts.password_at(ACME, FIRST) == FIRST


def test_a_sign_up_given_up_before_does_not_make_it_go_round_for_ever(home):
    """The first was refused on the page for new accounts and that sign-up stopped; on the next job's form the rule stands beside the box."""
    home(SECOND, THIRD)
    assert accounts.switch_password(ACME, FIRST)
    assert tried(for_good=True) == [SECOND, THIRD]


def test_the_third_is_kept_after_such_a_sign_up(home):
    home(SECOND, THIRD)
    assert accounts.switch_password(ACME, FIRST) and accounts.switch_password(ACME, SECOND, for_good=True)
    assert accounts.password_at(ACME, FIRST) == THIRD and not accounts._second_now and accounts._listed(accounts._third_path()) == {ACME.key}


def test_accounts_from_before_keep_their_password(home):
    home(SECOND, THIRD, second=[ACME.key], have=[ACME.key])
    assert tried() == [SECOND] and accounts.password_at(ACME, FIRST) == SECOND
    other = accounts.Site(name="Beta", key="avature:beta", domains=())
    home(SECOND, THIRD, have=[other.key])
    assert not accounts.switch_password(other, FIRST) and accounts.password_at(other, FIRST) == FIRST


def test_without_any_spare_password_the_record_is_left_alone(home):
    home(second=[ACME.key])
    assert tried() == [FIRST] and accounts._listed(accounts._second_path()) == {ACME.key}


@pytest.mark.parametrize("third", ["Two-22-and-more", "a&b'c-9Z", 'x"y&z<1>Q', "q'w<e&9"])
def test_no_password_in_the_page_that_is_kept(home, browser, third):  # noqa: F811
    home(SECOND, third)
    page = browser.new_page()
    page.set_content("<p id=t></p><p id=a>x</p>")
    page.evaluate("s => { t.textContent = 'you typed ' + s; a.setAttribute('data-was', s); }", third)
    kept = accounts.page_source(page, ("a@b.co", FIRST), *accounts.spare_passwords())
    page.close()
    assert third not in kept and third not in html.unescape(kept) and "-and-more" not in kept
