"""Mercedes-Benz's Taleo: the form CC-305 is a sheet in a frame; the page takes its values out when "Save and Continue" is pressed. No network."""
import html
import json
from datetime import date
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, forms
from jobagent.apply.adapters import Blocked
from jobagent.apply.ats_taleo import Taleo

URL = "https://acme.taleo.net/careersection/2/jobapply.ftl"
TICKS = ["Yes, I have a disability, or have had one in the past", "No, I do not have a disability and have not had one in the past", "I do not want to answer"]
TITLE = "<h1>Voluntary Self-Identification of Disability</h1>\n Form CC-305 OMB Control Number 1250-0005"


def _field(n, kind, text, **more):
    return {"fieldId": 10100 + n, "htmlFieldId": 10040 + n, "fieldType": kind, "value": "", "required": True, "editable": True, "dateField": False, "accessibilityText": text, **more}


def _paper(**more):
    fields = [_field(6, "textbox", "Name"), _field(7, "textbox", "Date", dateField=True), *(_field(8 + i, "checkbox", t) for i, t in enumerate(TICKS))]
    return {"pages": [{"fields": fields}], "dateFormat": "M/d/yy", "accessibilityText": TITLE, **more}


def _sheet(paper, one_only=True):
    """As the site's htmlDocumentIframeViewer.js leaves it: a tick's id ends in "-shadow", and its value turns to "Yes" or "No" with the click."""
    row = lambda f, kind, i: f'<p><input type="{kind}" id="{i}"><label for="{i}">{f["accessibilityText"]}</label></p>'  # noqa: E731
    rows = "".join(row(f, "checkbox", f"{f['fieldId']}-shadow") if f["fieldType"] == "checkbox" else row(f, "text", f["fieldId"]) for f in paper["pages"][0]["fields"])
    clear = "if (e.checked) all.forEach((o) => { if (o !== e) { o.checked = false; } });" if one_only else ""
    return f"""<body>{paper["accessibilityText"]}{rows}{paper.get("below", "")}<script>const all = [...document.querySelectorAll('[type=checkbox]')];
      all.forEach((e) => {{ e.value = ''; e.onclick = () => {{ {clear} all.forEach((o) => {{ o.value = o.checked ? 'Yes' : 'No'; }}); }}; }});</script></body>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture(autouse=True)
def applicant(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "eeo": {"disability": "Decline to answer"}})
    monkeypatch.setattr(answers, "today", lambda: date(2027, 1, 5))


def _at(browser, paper, one_only=True):
    pg = browser.new_page()
    pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body=_sheet(paper, one_only) if "htmlResource" in r.request.url else "<body></body>"))
    pg.goto(URL)
    pg.set_content(f"""<input type="text" class="pdf-data" style="display:none" value="{html.escape(json.dumps(paper))}">
      <iframe id="document-html-viewer" src="/careersection/htmlResourceViewer.jss?x=1" style="height:400px;width:600px"></iframe>""")
    pg.frame_locator("#document-html-viewer").locator("input").first.wait_for()
    return pg


def _ctx():
    return SimpleNamespace(qa=[], resume_pdf=None, job=None)


def _values(pg):
    f = pg.frame_locator("#document-html-viewer")
    return f.locator('[id="10106"]').input_value(), f.locator('[id="10107"]').input_value(), [f.locator(f'[id="{10108 + i}-shadow"]').is_checked() for i in range(3)]


@pytest.mark.parametrize("one_only", [True, False])
def test_the_sheet_is_filled_once_and_noted(browser, one_only):
    pg, ctx, a = _at(browser, _paper(), one_only), _ctx(), Taleo()
    assert a._paper(pg, ctx) is True
    assert _values(pg) == ("Alex Rivera", "1/5/27", [False, False, True])
    assert [q["value"] for q in ctx.qa] == ["Alex Rivera", "1/5/27", "I do not want to answer"]
    assert a._paper(pg, ctx) is False and len(ctx.qa) == 3  # looked at again: nothing left to do
    pg.close()


def test_what_an_earlier_visit_ticked_is_put_right(browser):
    pg, ctx = _at(browser, _paper(), one_only=False), _ctx()
    pg.frame_locator("#document-html-viewer").locator('[id="10108-shadow"]').check()
    Taleo()._paper(pg, ctx)
    assert _values(pg)[2] == [False, False, True]
    pg.close()


def test_the_profile_says_which_tick(browser, monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "eeo": {"disability": TICKS[1]}})
    pg = _at(browser, _paper())
    Taleo()._paper(pg, _ctx())
    assert _values(pg)[2] == [False, True, False]
    pg.close()


def _more(field):
    p = _paper()
    p["pages"][0]["fields"].append(field)
    return p


@pytest.mark.parametrize("paper", [
    _paper(accessibilityText="<h1>Mutual Arbitration Agreement</h1> Form CC-305"),
    _paper(accessibilityText="<h1>Non-Disclosure Agreement</h1>"),
    _paper(dateFormat="d.M.yy"),
    _paper(below="<p>I waive my right to a jury trial.</p>"),
    _more(_field(20, "textbox", "Signature")),
    _more(_field(21, "checkbox", "I agree to arbitrate every claim")),
])
def test_any_other_sheet_is_the_persons(browser, paper):
    pg, ctx = _at(browser, paper), _ctx()
    with pytest.raises(Blocked):
        Taleo()._paper(pg, ctx)
    assert _values(pg)[:2] == ("", "") and not ctx.qa
    pg.close()


@pytest.mark.parametrize("value", ['{"pages": [], "accessibilityText": "x"}', '{"nothing": 1}', "no json", ""])
def test_a_sheet_that_cannot_be_read(browser, value):
    pg = _at(browser, _paper())
    pg.locator(".pdf-data").evaluate("(e, v) => { e.value = v; }", value)
    with pytest.raises(Blocked):
        Taleo()._paper(pg, _ctx())
    assert _values(pg)[:2] == ("", "")
    pg.close()


def test_a_tick_the_site_does_not_take_over(browser):
    """The page around the sheet sends the box's value; a tick that leaves it empty would go out as nothing."""
    pg = _at(browser, _paper())
    pg.frames[1].evaluate("document.querySelectorAll('[type=checkbox]').forEach((e) => { e.onclick = null; })")
    with pytest.raises(Blocked):
        Taleo()._paper(pg, _ctx())
    pg.close()


def test_an_optional_box_stays_empty(browser):
    pg = _at(browser, _more(_field(22, "textbox", "Employee ID (if applicable)", required=False)))
    assert Taleo()._paper(pg, _ctx()) is True
    pg.close()


def test_a_page_without_a_sheet(browser):
    pg = browser.new_page()
    pg.set_content("<p>Education</p>")
    assert Taleo()._paper(pg, _ctx()) is False
    pg.close()


def test_the_runner_reaches_it_on_a_step_without_boxes(browser):
    """prepare() is only asked on a page with boxes: this step has none, and "Save and Continue" was pressed over the empty sheet."""
    pg, ctx, a = _at(browser, _paper()), _ctx(), Taleo()
    ctx.row = {"url": URL, "company": "Acme"}
    snap = forms.snapshot(pg, a.root)
    assert not [f for f in snap.fields if a.relevant(f)]
    assert a.handle_auth(pg, snap, ctx) is True and _values(pg)[0] == "Alex Rivera"
    pg.close()


BUTTONS = """<input type="button" class="inputbutton" id="x-saveContinueCmdBottom" name="x-saveContinueCmdBottom" value="Save and Continue" onclick="window.sent = document.querySelector('.pdf-data').value">"""


@pytest.mark.parametrize("tied, left", [([1], [False, True]), ([0, 1], [True, True]), ([], [True, True])])
def test_only_a_button_that_takes_the_sheet_along(browser, tied, left):
    """The same button stands there twice, and the site's script for the sheet knows the second one only. With none of them tied yet nothing is hidden."""
    pg = _at(browser, _paper())
    pg.evaluate("""([b, tied]) => { document.body.insertAdjacentHTML('beforeend', b + b); tied.forEach((i) => {
      const e = document.querySelectorAll('.inputbutton')[i], own = e.onclick; e.onclick = null; e.addEventListener('click', () => { document.querySelector('.pdf-data').value = 'taken'; own(); }); }); }""", [BUTTONS, tied])
    a = Taleo()
    forms.snapshot(pg, a.root)  # both have their number by now
    a._paper(pg, _ctx())
    assert [b.is_visible() for b in pg.locator(".inputbutton").all()] == left
    if tied:
        nxt = a.next_button(forms.snapshot(pg, a.root))
        pg.locator(f'[data-ja-id="{nxt["id"]}"]').first.click(timeout=2000)
        assert pg.evaluate("window.sent") == "taken"
    pg.close()
