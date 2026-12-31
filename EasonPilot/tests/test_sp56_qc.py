"""质检第 49 批（弹窗第 4、5 条）：点完以后。虚构的公司和申请人，网页都是自己写的，不联网。放在引擎的 tests/ 里跑。"""
import re
import time
from types import SimpleNamespace

import pytest
from test_he_submits import browser_, site  # noqa: F401
from test_he_submits_sites import APPLY, BOXES, on
from test_successfactors_wizard import PAGE as WIZARD

from jobagent.apply import forms, person, runner
from jobagent.apply.adapters import Adapter, Blocked, Failed, Unconfirmed
from jobagent.apply.ats_successfactors import SuccessFactors

# 旧版 SuccessFactors：一页的表，点 Apply 先问隐私声明，点了 Accept 才真的交
OLD = f"""<title>Career Opportunities: Intern (1)</title><body><div id=rcmJobApplicationCtr><div id=e></div>{BOXES}
  <span role=button tabindex=0 id=save>Save</span><span role=button tabindex=0 id="9:_submitBtn">Apply</span></div><script>
  const post = (what) => fetch('/xi/ajax/remoting/call/plaincall/' + what + '.dwr', {{method: 'POST', body: '1'}});
  const statement = () => {{ document.getElementById('e').innerHTML = '<div role=dialog>Data privacy statement<button id=yes>Accept</button><button id=no>Decline</button></div>';
    document.getElementById('yes').onclick = () => post('rcmHybridJobApplicationControllerProxy.applyJob').then(() => {{ AFTER }});
    document.getElementById('no').onclick = () => {{ document.getElementById('e').innerHTML = ''; }}; }};
  document.getElementById('save').onclick = () => post('rcmHybridJobApplicationControllerProxy.saveJobApplication');
  document.getElementById('9:_submitBtn').onclick = () => {{ post('rcmDpcsControllerProxy.getDpcs2Config'); statement(); }}</script></body>"""
IN = "document.title = 'Career Opportunities: Successfully Applied to Intern'; document.body.innerHTML = '<h1>Your application has been submitted.</h1>'"


def closes(page):
    page.close()


# ---- 1. 会不会重复投

def test_the_statement_read_and_nothing_accepted_is_not_sent(site):  # noqa: F811
    site.html = OLD.replace("AFTER", IN)
    site.do = [APPLY, on("#no")]
    with pytest.raises(Blocked, match="没有提交|没等到"):
        site.go(SuccessFactors())


def test_accepted_and_the_window_closed_at_once_is_looked_up(site):  # noqa: F811
    """点了 Accept，申请已经发出去，他马上把窗口关了：不能说没提交、放回名单。"""
    site.html = OLD.replace("AFTER", "")
    site.do = [APPLY, lambda page: (on("#yes")(page), page.wait_for_timeout(200), page.close())]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go(SuccessFactors())


def test_accepted_and_no_confirmation_is_looked_up(site):  # noqa: F811
    site.html = OLD.replace("AFTER", "")
    site.do = [APPLY, on("#yes")]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go(SuccessFactors())


def test_accepted_while_the_program_was_deciding_that_the_form_is_back(site, monkeypatch):  # noqa: F811
    """程序正要叫他“再点一次”，就在这零点几秒里他点了 Accept。计数清零把这一下忘了，表又还在：以前会记成“没有提交”，放回名单再投一次。"""
    site.html, real, done = OLD.replace("AFTER", ""), runner._still_sending, []

    def looks(page):
        out = real(page)
        if not done:
            done.append(1), on("#yes")(page)
        return out
    monkeypatch.setattr(runner, "_still_sending", looks)
    site.do = [APPLY]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go(SuccessFactors())
    assert done


def test_a_first_press_that_may_have_sent_it_stays_in_doubt(site):  # noqa: F811
    """第一次点，申请发出去了，网页没说话；第二次只弹出隐私声明。不能因为第二次什么都没发就说没交上。"""
    site.html = OLD.replace("AFTER", "").replace("onclick = () => { post('rcmDpcs", "onclick = () => { if (!window.n) { window.n = 1; post('rcmHybridJobApplicationControllerProxy.applyJob'); document.getElementById('e').innerHTML = '<p class=error style=color:red>Please try again</p>'; return; } post('rcmDpcs")
    site.do = [APPLY, APPLY]
    with pytest.raises((Unconfirmed, Failed, Blocked)) as e:
        site.go(SuccessFactors())
    assert not isinstance(e.value, Blocked) or "网站把表退了回来" in str(e.value), e.value


# ---- 2. 什么算他点了提交

def pressed(page):
    return page.evaluate("window.__jaPress.sent")


def test_save_on_the_old_form_is_not_the_press(site):  # noqa: F811
    site.html, seen = OLD.replace("AFTER", IN), []
    site.do = [lambda page: (on("#save")(page), seen.append(pressed(page)))]
    with pytest.raises(Unconfirmed):  # 存草稿也发出过东西：照旧去查邮箱，不重投
        site.go(SuccessFactors())
    assert seen == [0]


@pytest.mark.parametrize("what, n", [("#save", 0), ("#next", 0), ("#go", 1), ("#pic", 1)])
def test_in_a_plain_form_only_the_button_that_sends_counts(site, what, n):  # noqa: F811
    """“保存”“下一步”也会让网页交一次表（submit 事件）；看是哪个按钮引起的。"""
    site.page.goto("https://jobs.example.test/1")
    site.page.set_content(f"<form onsubmit='return false'>{BOXES}<button id=save name=s value=1>Save</button><input type=submit id=next value=Next><button id=go>Submit</button><button id=pic><img alt=''></button></form>")
    site.page.evaluate(runner._WATCH, "Submit")
    on(what)(site.page)
    assert (pressed(site.page) > 0) == bool(n)


def test_enter_in_a_box_counts_only_when_it_presses_submit(site):  # noqa: F811
    for first, n in (("<button>Save</button><button>Submit</button>", 0), ("<button>Submit</button><button>Save</button>", 1)):
        site.page.goto("https://jobs.example.test/1")
        site.page.set_content(f"<form onsubmit='return false'>{BOXES}{first}</form>")
        site.page.evaluate(runner._WATCH, "Submit")
        site.page.locator("input").first.press("Enter")
        assert (pressed(site.page) > 0) == bool(n), first


def test_on_the_newer_successfactors_form(site):  # noqa: F811
    """最后一步上还有 Save、Previous、每一步旁边的 Edit：都不算。"""
    site.page.goto("https://jobs.example.test/portalcareer?x=1")
    site.page.set_content(WIZARD + "<ui5-button-test ui5-button id=s1>Save</ui5-button-test><ui5-button-test ui5-button id=s2>Apply Filter</ui5-button-test><ui5-button-test ui5-button id=s3>Apply</ui5-button-test>")
    site.page.evaluate(runner._WATCH, "Apply")
    for what, n in (("#s1", 0), ("#s2", 0), ("#s3", 1)):
        site.page.locator(what).evaluate("e => e.scrollIntoView()")
        site.page.locator(what).click(force=True)
        assert (pressed(site.page) > 0) == bool(n), what


# ---- 提示说的和网页上的一样

def test_the_second_call_tells_him_where_to_click(site):  # noqa: F811
    site.html = OLD.replace("AFTER", IN)
    site.do = [APPLY, on("#yes")]
    assert site.go(SuccessFactors()).status == "submitted"
    assert "小窗里点" in site.said[1] and "红字" not in site.said[1] and "没交上" in site.said[1]


def test_and_when_he_forgot_the_box(site):  # noqa: F811
    site.html = site.html.replace("document.querySelector('#f').submit()", "0")
    site.do = [on("#go")]
    with pytest.raises(Blocked):
        site.go()
    assert "“我是真人”" in site.said[1] and "小窗" not in site.said[1]


# ---- 4. 点完以后他还在动

def clocked(monkeypatch, times):
    began = time.time()
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=lambda: began + (time.time() - began) * times, sleep=time.sleep, monotonic=time.monotonic))
    return lambda: (time.time() - began) * times


def test_the_window_goes_a_minute_after_he_has_stopped(site, monkeypatch):  # noqa: F811
    """他点完提交又点了几下别的，就走开了：窗口一分钟上下就收，不占着后面的。"""
    site.html = f"""<body><form>{BOXES}<button type=button id=go onclick="fetch('/check', {{method: 'POST', body: '1'}})">Submit Application</button></form><button id=more>Read more</button></body>"""
    passed, last = clocked(monkeypatch, 15), []

    def acts(page):
        page.locator("#go").click()
        real, n = page.wait_for_timeout, []

        def wait(ms):
            real(ms), n.append(1)
            if len(n) < 4:
                page.locator("#more").click(), last.append(passed())
        page.wait_for_timeout = wait
    site.do = [acts]
    with pytest.raises(Unconfirmed):
        site.go()
    assert len(last) == 3 and passed() - last[-1] < 60 + 90 and site.hidden == 1  # 六十秒，加上最后再看几眼的时间（钟走得快，一眼就是半分钟）
