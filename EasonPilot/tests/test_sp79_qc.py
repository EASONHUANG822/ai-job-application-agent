"""QC of batch 73 (one): an entry of a school goes only when the list was really asked; and what the page after Submit says. Local pages, fictional applicant."""
import json
from types import SimpleNamespace

import pytest
from test_phenom_no_such_school import MINUS, OTHERS, PAGE, SAID, key, left
from test_site_forms import browser  # noqa: F401

from jobagent import config, resume
from jobagent.apply import forms
from jobagent.apply.adapters import Skip, Unconfirmed
from jobagent.apply.ats_phenom import _REMOVE_ITS_ENTRY, Phenom

# as the site's own box does: it asks when nothing was typed for 0.2 s, says what it wants, and remembers every answer, a failure too
ASKS = [('oninput="look(this)"', 'oninput="clearTimeout(window.w8); window.w8 = setTimeout(() => look(this), 200)"'),
        ("{ method: 'POST' }", "{ method: 'POST', body: JSON.stringify({ ddoKey: 'applyGetReferences', formData: { value: word } }) }"),
        ("held[word] = down ?", "held[word] = down || (window.fails || []).includes(word) ?")]


@pytest.fixture
def form(browser, monkeypatch):  # noqa: F811
    context, until = browser.new_context(), forms._until_answered
    monkeypatch.setattr(forms, "_until_answered", lambda *a, floor=1800, **kw: until(*a, floor=min(floor, 900), **kw))  # the page here answers at once

    def serve(listed, school="City College", fails=(), how="{}"):
        monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University"}, {"school": school}]})
        monkeypatch.setattr(resume, "structured", lambda kind: {"education": [{"school": "State University"}, {"school": school, "location": "Nanjing, China"}], "experience": []})
        html = PAGE % (json.dumps(listed), 20, 0)
        for old, new in ASKS:
            assert html.count(old) == 1
            html = html.replace(old, new)
        html = html.replace("BUTTON", MINUS).replace("START", '["State University", ""]').replace("SAYS", "")

        def answer(r):
            if "/widgets" not in r.request.url:
                return r.fulfill(content_type="text/html; charset=utf-8", body=html)
            body = how if r.request.url.split("q=")[1] in fails else '{"applyGetReferences": {"status": "success", "statusCode": "SUCCESS"}}'
            return r.fulfill(content_type="application/json" if body.startswith("{") else "text/html", body=body)
        context.route("**/*", answer)
        page, a = context.new_page(), Phenom()
        page.goto("https://careers.example.test/1")
        page.evaluate("f => { window.fails = f; }", list(fails))
        a.tidy(page)
        ctx = SimpleNamespace(row={"resume": "DS", "company": "Acme"}, unlisted=set(), qa=[], seen=[], profile=config.profile(), insists=set())
        return page, lambda: a.leave_out_school(page, {key(2): SAID % (2, school)}, ctx), ctx
    yield serve
    context.close()


@pytest.mark.parametrize("has_other", [True, False])
def test_an_other_that_failed_while_the_box_was_being_filled(form, has_other):
    """The filling types "Other" itself. A failure then is "No matches found." for good, out of the box's memory: no request, nothing to hear."""
    page, leave, ctx = form([*OTHERS, *(["Other"] if has_other else [])])
    box = page.locator('[id="educationData[1].schoolName"]')
    page.evaluate("window.fails = ['other']")
    box.press_sequentially("Other", delay=20)
    page.wait_for_function("'other' in held")
    page.evaluate("window.fails = []")
    box.fill("")
    assert page.evaluate("held.other.length") == 0
    assert leave() == (0 if has_other else 2) and len(left(page)) == (2 if has_other else 1) and bool(ctx.unlisted) is not has_other


@pytest.mark.parametrize("how", ["{}", "<html>Please wait</html>", '{"message": "Too many requests"}', '{"applyGetReferences": null}', '{"applyGetReferences": {"data": [], "error": "timeout"}}'])
def test_an_answer_that_is_none(form, how):
    """Well before and after, and only the one word that would have shown the way out got no real answer, with a 200."""
    page, leave, ctx = form([*OTHERS, "Unlisted"], fails=["unlisted"], how=how)
    assert leave() == 0 and len(left(page)) == 2 and not ctx.unlisted


def test_the_country_of_the_resume_is_asked_for(form):
    page, leave, _ = form(OTHERS)
    assert leave() == 2 and "other china" in page.evaluate("window.asked")


@pytest.mark.parametrize("listed, goes", [("City Uni", False), ("City Uni (CN)", False), ("City Univ", False), ("City Uni of Technology", True), ("City Technology Uni", True)])
def test_a_list_that_writes_uni(form, listed, goes):
    """Merz' has "China Pharmaceutical Uni Nanjing Pharmaceutic"."""
    page, leave, ctx = form([*[o for o in OTHERS if not o.startswith("City")], listed], school="City University")
    assert leave() == (2 if goes else 0) and len(left(page)) == (1 if goes else 2)


ROWS = """<form><fieldset><legend>Work</legend>%s</fieldset><fieldset><legend>Education</legend>%s</fieldset></form>""" % tuple(
    "".join(f'<div class="array-item"><input id="{k}Data[{i}].{n}"><input id="{k}Data[{i}].from"><button class="react-datepicker__close-icon" aria-label="Close" type="button">x</button>'
            f'<button type="button" class="array-button-remove" aria-label="Remove {k}" onclick="window.gone = (window.gone || []).concat(\'{k}{i}\')"><div>-</div></button></div>' for i in range(2))
    for k, n in (("experience", "companyName"), ("education", "schoolName")))


@pytest.mark.parametrize("box, gone", [("educationData[1].schoolName", ["education1"]), ("educationData[0].schoolName", ["education0"])])
def test_no_job_and_no_other_school_goes(browser, box, gone):  # noqa: F811
    page = browser.new_page()
    page.set_content(ROWS)
    assert page.locator(f'[id="{box}"]').evaluate(_REMOVE_ITS_ENTRY) and page.evaluate("window.gone") == gone
    page.close()


@pytest.mark.parametrize("words, sent", [("status=offline-success", True), ("status=Offline-Success&jobApplicationId=undefined", True), ("status=success", True), ("", True),
                                         ("status=offline-apply", False), ("status=offline-failure", False), ("status=offline-success-error", False), ("status=offline", False), ("error=offline-success", False)])
def test_what_the_page_after_submit_says(words, sent):
    url, a = "https://careers.example.test/us/en/applythankyou?jobSeqNo=1&" + words, Phenom()
    assert a.is_success(SimpleNamespace(url=url)) is sent
    if sent:
        assert a._told(SimpleNamespace(url=url)) is None
    else:
        with pytest.raises(Unconfirmed):
            a._told(SimpleNamespace(url=url))
    with pytest.raises(Skip):
        a._told(SimpleNamespace(url=url.split("?")[0] + "?status=alreadyApplied"))
