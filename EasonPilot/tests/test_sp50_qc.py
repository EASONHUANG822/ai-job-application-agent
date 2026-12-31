"""第 43 批，质检另写的：他自己点提交时，不能把没交上的记成投成，也不能把可能交上的记成“没有提交”。只有本机的假网站。"""
import pytest
from test_he_submits import FORM, SEND, THANKS, browser_, press, site, tick, tick_and_press  # noqa: F401

from jobagent.apply import runner
from jobagent.apply.adapters import Blocked, Failed, Unconfirmed

LATER = "fetch('/apply', {method: 'POST', body: 'all of it'})"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(runner, "LATE_SECONDS", 1)
    monkeypatch.setattr(runner, "COVER_SECONDS", 1)


def polite(html):
    return html.replace("<form ", "<p>Thank you for your interest in Acme. Please fill in the form.</p><form ", 1)


# ---- 没交上却记成投成 ----
def test_kind_words_over_the_form_are_no_confirmation(site):
    """“Thank you for your interest in Acme”本来就写在表上面：没人点过，不能两秒后就算投成。"""
    site.html = polite(site.html)
    with pytest.raises(Blocked, match="没有点提交"):
        site.go()
    assert site.posts == []


def test_nor_when_the_site_gives_the_form_back(site):
    site.html = polite(FORM.format(red="", onclick=SEND, more=""))
    site.answers = [polite(FORM.format(red="Please fix the highlighted errors.", onclick=SEND, more="")), THANKS]
    site.do = [tick_and_press, tick_and_press]
    assert site.go().status == "submitted" and len(site.posts) == 2 and len(site.said) == 2


# ---- 可能交上了却记成没有提交 ----
def test_pressed_and_the_window_closed_at_once(site):
    """点了提交马上关窗口，两次查看之间：看不到点击，但东西发出去了。"""
    site.html = FORM.format(red="", onclick=LATER, more="")

    def quick_hand(page):
        wait, n = page.wait_for_timeout, []

        def then(ms):
            n.append(1)
            wait(ms)
            if len(n) == 2:  # 上一次查看已经过去，下一次还没到
                press(page)
                wait(100)
                page.close()
                wait(1)
        page.wait_for_timeout = then
    site.do = [quick_hand]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert len(site.posts) == 1


def test_pressed_in_the_last_moment(site, monkeypatch):
    """五分钟刚到的那一刻点的。"""
    site.html = FORM.format(red="", onclick=LATER, more="")
    real, done = runner.forms.snapshot, []

    def slow(page, root):
        out = real(page, root)
        if site.said and not done and runner.time.time() > site.until:
            done.append(1)
            press(page)
        return out
    site.do = [lambda page: setattr(site, "until", runner.time.time() + 2.6)]
    monkeypatch.setattr(runner.forms, "snapshot", slow)
    monkeypatch.setattr(runner, "PERSON_WAIT", 2.7)
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert done


def test_a_box_that_sends_the_form_by_itself(site):
    """有的网站一打勾就自己把表发出去。"""
    def tick_sends(page):
        page.wait_for_timeout(900)
        tick(page)
        page.evaluate(LATER)
    real = runner._he_presses
    assert real
    calls = []

    def during(page):
        wait = page.wait_for_timeout

        def then(ms):
            wait(ms)
            if len(calls) == 1:
                tick(page), page.evaluate(LATER)
            calls.append(1)
        page.wait_for_timeout = then
    site.do = [during]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert len(site.posts) == 1 and tick_sends


def test_a_form_cleared_after_it_went_in_is_not_sent_twice(site):
    """交上以后网站把表清空、勾也没了，只有一句程序不认得的话：不能说“没交上，再点一次”。"""
    clear = LATER + ".then(() => { document.querySelector('#f').reset(); for (const i of document.querySelectorAll('input:not([type=file]), textarea')) i.value = ''; document.querySelector('#red').insertAdjacentHTML('afterend', '<p>All set! Talk soon.</p>'); })"
    site.html = FORM.format(red="", onclick=clear, more="")
    site.do = [tick_and_press, tick_and_press]
    with pytest.raises(Unconfirmed):
        site.go()
    assert len(site.posts) == 1 and not any("没交上" in s for s in site.said)


def test_a_form_that_stays_as_it_was_after_something_went_out(site):
    """表原样还在、勾没了、也没有红字：不确定。照实告诉他；他关窗口，就去查邮箱。"""
    site.html = FORM.format(red="", onclick=LATER + ".then(() => { document.querySelector('[name=g-recaptcha-response]').value = ''; })", more="")
    site.do = [tick_and_press, lambda page: page.close()]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert "不确定" in site.said[1] and "直接关掉窗口" in site.said[1]


def test_nobody_goes_on_after_that_either(site):
    site.html = FORM.format(red="", onclick=LATER + ".then(() => { document.querySelector('[name=g-recaptcha-response]').value = ''; })", more="")
    site.do = [tick_and_press]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()


def test_pressed_while_the_program_puts_the_files_back(site, monkeypatch):
    """表退回来，程序正在补简历，他已经又点了提交，然后关了窗口。"""
    site.html = FORM.format(red="", onclick="document.querySelector('#red').innerText = 'Please verify.'", more="")
    real = runner._files_again

    def meanwhile(page, *a):
        if not site.posts:  # 只点这一次
            page.evaluate("document.querySelector('#go').setAttribute('onclick', `" + LATER + "; return false`)")
            press(page)
            page.wait_for_timeout(200)
        return real(page, *a)
    monkeypatch.setattr(runner, "_files_again", meanwhile)
    site.do = [press, lambda page: page.close()]
    with pytest.raises((Unconfirmed, runner.PlaywrightError)):
        site.go()
    assert len(site.posts) == 1


# ---- 网页自己重新载入 ----
def test_a_page_loaded_anew_is_not_handed_to_him_empty(site):
    """某公司出过：等他点的时候网页自己重新载入，表空了。不能请他把空表交上去。"""
    empty = FORM.replace("value=Alex", "").replace("value=Rivera", "").replace('value="St. Louis"', "").format(red="", onclick=SEND, more="")

    def reload(page):
        site.html = empty
        page.reload()
    site.do = [reload, tick_and_press]
    with pytest.raises(Blocked, match="重新载入.*申请没有提交.*真人"):
        site.go()
    assert site.posts == [] and len(site.said) == 1


def test_a_form_given_back_empty_with_red_words(site):
    site.answers = [FORM.replace("value=Alex", "").replace("value=Rivera", "").replace('value="St. Louis"', "").format(red="Session expired", onclick=SEND, more="")]
    site.do = [tick_and_press, tick_and_press]
    with pytest.raises(Failed, match="Session expired"):
        site.go()
    assert len(site.posts) == 1


# ---- 网站自己的“确定”小窗 ----
def test_the_sites_own_are_you_sure(site):
    """点提交，网站弹自己的小窗，他点“Yes”才真的发出去。"""
    site.html = FORM.format(red="", onclick="document.querySelector('#sure').style.display = 'block'", more=f"<div id=sure style='display:none'>Are you sure?<button id=yes type=button onclick=\"{SEND}\">Yes</button></div>")

    def both(page):
        tick(page), press(page), page.wait_for_timeout(200), page.locator("#yes").click()
    site.do = [both]
    assert site.go().status == "submitted" and len(site.posts) == 1
