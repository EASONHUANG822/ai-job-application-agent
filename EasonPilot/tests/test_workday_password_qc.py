"""What the change for a password that is too short must not do to the other Workday sites."""
import json

import pytest

import test_workday_password as base
from jobagent.apply import accounts, adapters
from playwright.sync_api import Error as PlaywrightError
from test_workday_password import FIRST, SECOND, browser, visit  # noqa: F401


def kept():
    return json.loads(accounts._second_path().read_text()) if accounts._second_path().exists() else []


def site(monkeypatch, *pairs):
    text = base.PAGE
    for a, b in pairs:
        assert a in text
        text = text.replace(a, b)
    monkeypatch.setattr(base, "PAGE", text)


def test_an_account_older_than_the_rule_is_not_lost(visit, monkeypatch):  # noqa: F811
    """Its password is the first one; the site was out of order for one visit and now asks for twelve characters."""
    exists = ("const p = of('password');", "const p = of('password'); if (OLD) return create('An account with this email already exists.');")
    site(monkeypatch, exists, ("of('password') === (made || OLD) ?", "false ?"))
    end, given = visit(old=FIRST)
    assert "多次没有成功" in end and ["in", SECOND] in given
    monkeypatch.undo()
    monkeypatch.setattr(accounts, "backup_password", lambda: SECOND)
    accounts._second_now.clear()  # the next run
    assert not kept()
    assert visit(old=FIRST) == ("form", [["in", FIRST]])


def test_the_next_job_of_this_run_starts_with_the_first_again(visit, monkeypatch):  # noqa: F811
    site(monkeypatch, ("of('password') === (made || OLD) ?", "false ?"), ("form(); }\ncreate();", "create('An account with this email already exists.'); }\ncreate();"))
    visit(old=FIRST)
    monkeypatch.undo()
    monkeypatch.setattr(accounts, "backup_password", lambda: SECOND)
    assert visit(old=FIRST) == ("form", [["in", FIRST]])


def test_a_new_account_that_waits_for_its_email(visit, monkeypatch):  # noqa: F811
    """The link never came in the first run. The second run gets to the same account, with the same password."""
    site(monkeypatch, ("sessionStorage.made = JSON.stringify(p); form();", "app.innerHTML = '<p>Please check your email to verify your account.</p>' + signedOut();"),
         ("function form()", "function signedOut() { return box('password', 'password') + '<button data-automation-id=\"signInSubmitButton\" onclick=\"enter()\">Sign In</button>'; }\nfunction form()"))
    asked = []

    def no_mail(self, page, ctx, fresh, since=None):
        asked.append(fresh)
        raise adapters.Blocked("没收到")
    monkeypatch.setattr(adapters.Workday, "_verify_via_email", no_mail)
    end, given = visit()
    assert end == "没收到" and asked == [True] and given == [["in", FIRST], ["make", SECOND]]
    monkeypatch.undo()
    monkeypatch.setattr(accounts, "backup_password", lambda: SECOND)
    accounts._second_now.clear()
    site(monkeypatch, ("const p = of('password');", "const p = of('password'); if (OLD) return create('An account with this email already exists.');"))
    end, given = visit(old=SECOND)
    assert end == "form" and given[-1] == ["in", SECOND]


@pytest.mark.parametrize("rule", ["No more than 2 characters in a row may be the same", "A maximum of 3 characters from your user name"])
def test_other_numbers_are_not_the_length(visit, monkeypatch, rule):  # noqa: F811
    site(monkeypatch, ("<li>A numeric character</li>", f"<li>{rule}</li>"))
    end, given = visit(least=8)
    assert end == "form" and given == [["in", FIRST], ["make", FIRST]]


def test_a_list_that_goes_while_it_is_read(visit, monkeypatch):  # noqa: F811
    from playwright.sync_api import Locator
    read = Locator.inner_text

    def gone(self, **kw):
        if "passwordRulesList" in str(self):
            raise PlaywrightError("Locator.inner_text: Timeout 5000ms exceeded.")
        return read(self, **kw)
    monkeypatch.setattr(Locator, "inner_text", gone)
    end, given = visit(least=8)
    assert end == "form" and given == [["in", FIRST], ["make", FIRST]]


def test_a_link_from_the_email_that_leads_straight_in(visit, monkeypatch):  # noqa: F811
    site(monkeypatch, ("sessionStorage.made = JSON.stringify(p); form();", "app.innerHTML = '<p>Please check your email to verify your account.</p>' + box('password', 'password');"))
    monkeypatch.setattr(adapters.Workday, "_verify_via_email", lambda self, page, ctx, **kw: page.evaluate("form()"))
    assert visit() == ("form", [["in", FIRST], ["make", SECOND]]) and kept() == ["workday:acme.wd5.myworkdayjobs.com"]
