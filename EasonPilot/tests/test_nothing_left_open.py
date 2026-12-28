"""The last fixed check before Submit, no LLM: a question whose entry failed, or a blank one about sponsorship or work permission,
stops the application. Fictional applicant, no network."""
from types import SimpleNamespace

import pytest
from test_site_forms import browser, fields, site  # noqa: F401
from test_submit_marker import _Adapter, _db, _Page, _row, _snap, home  # noqa: F401

from jobagent.apply import forms, reuse, runner
from jobagent.apply.adapters import Adapter, Blocked, Stalled

SPONSOR = "Will you require sponsorship for employment now or in the future?"
TEN = [f"I require visa type {n} to work for Base now" for n in range(1, 11)]


def q(label, value, error=None, kind="text", nth=0):
    return {"kind": kind, "label": label, "value": value, "basis": "fact", "error": error, "nth": nth}


def ctx(**kw):
    return SimpleNamespace(**{"seen": [], "field_options": {}, "db_path": None, "row": {"id": "1"}} | kw)


def check(page, qa, c=None):
    runner._nothing_left_open(page, Adapter(), c or ctx(), qa, lambda tag: None)


def test_a_failed_question_stops_unless_the_page_was_read_to_call_it_optional(site):  # noqa: F811
    """"What percentage of time are you willing to travel", not required, takes a number only; the application was given up."""
    failed = [q("Available to Start", "05/17/2027", "填了但网页上还是空的")]
    stop = pytest.raises(Blocked, match="Available to Start」要填「05/17/2027」")
    page = site("<form><label>Available to Start<input id=a required></label></form>")
    with stop:
        check(page, failed)
    page = site("<form><label>Available to Start<input id=a></label></form>")
    check(page, failed)
    page.fill("#a", "2020")  # something else stands in it
    with stop:
        check(page, failed)
    page = site("<form><label>City<input id=b></label></form>")  # an earlier page, as it was left
    left = lambda **kw: ctx(seen=[{"label": "Available to Start", "kind": "text", "nth": 0, "value": "", "options": []} | kw])  # noqa: E731
    check(page, failed, left(required=False))
    for unsure in (left(required=True), left(), ctx()):  # required, not known, never seen
        with stop:
            check(page, failed, unsure)


@pytest.mark.parametrize("html, asked", [
    (f"<label for=a>{SPONSOR}</label><input id=a>", q(SPONSOR, "No", "填了但网页上还是空的")),  # not marked in a way we saw
    ("<label><input type=checkbox id=a>I confirm that this is true</label>", q("I confirm that this is true", "勾选", "超时", "checkbox_single")),
    ("<label for=a>Resume</label><input type=file id=a>", q("Resume", "resume", "没有可上传的文件", "file")),
    ("<h3>Work Experience</h3><h4>Work Experience 1</h4><label for=a>Company</label><input id=a>", q("Work Experience 1 — Company", "Acme", "超时")),
    *((f"<label for=a>{label}</label><input id=a>", q(label, "x", "超时")) for label in (  # a school or a job without a number, who he is, what the law asks
        "School", "End Date", "Degree", "Expected graduation date", "Company Name", "Email Address", "Mobile phone", "Full name", "Signature",
        "Are you a U.S. person as defined by ITAR?", "Do you hold an active security clearance?", "Are you at least 18 years of age?")),
    ("<label for=a>Please select what describes you</label><select id=a><option value=''></option><option>U.S. citizen</option><option>F-1 visa</option></select>",
     q("Please select what describes you", "F-1 student", "没有这个选项", "select")),
])
def test_what_never_stays_blank_after_it_failed(site, html, asked):  # noqa: F811
    page = site(f"<form>{html}</form>")
    assert [f["required"] for f in fields(page) if f["label"] == asked["label"]] == [False]
    with pytest.raises(Blocked, match="没填上"):
        check(page, [asked])


def test_a_failed_list_names_all_of_its_options(site):  # noqa: F811
    page = site(f"<form><label for=s>{SPONSOR}</label><input id=s role=combobox></form>")
    err = "下拉框里找不到 'No'（看到的选项：" + "、".join(TEN[:6]) + "）"
    with pytest.raises(Blocked) as e:
        check(page, [q(SPONSOR, "No", err, "combobox")], ctx(field_options={(SPONSOR, 0): TEN}))
    assert all(o in str(e.value) for o in TEN) and SPONSOR in str(e.value) and "要填「No」" in str(e.value)
    assert str(e.value).count(TEN[0]) == 1


def test_only_a_page_that_did_not_react_is_filled_again(site):  # noqa: F811
    # The computer had slept, "Gender" timed out; it went to the user instead of being tried again
    page = site("<form><label>Gender<input id=a required></label><label>City<input id=b required></label></form>")
    late = "TimeoutError: Locator.scroll_into_view_if_needed: Timeout 4999ms exceeded."
    one, both = [q("Gender", "Decline To Self Identify", late)], [q("Gender", "Decline To Self Identify", late), q("City", "St. Louis", "填了但网页上还是空的")]
    with pytest.raises(Stalled, match="Gender"):
        check(page, one, ctx(row={"id": "1", "ats": "greenhouse"}))
    for qa, ats in ((both, "greenhouse"), (one, "oracle")):  # a saved draft isn't filled twice
        with pytest.raises(Blocked) as e:
            check(page, qa, ctx(row={"id": "1", "ats": ats}))
        assert type(e.value) is Blocked


@pytest.mark.parametrize("label", [SPONSOR, "Are you legally authorized to work in the United States?", "What is your current visa status?", "Country of citizenship"])
def test_a_blank_status_question_stops_even_when_optional(site, label):  # noqa: F811
    page = site(f"<form><label>{label}<select><option></option><option>Yes</option><option>No</option></select></label></form>")
    with pytest.raises(Blocked, match="是空的.*Yes / No"):
        check(page, [])
    page.select_option("select", "No")
    check(page, [])


def test_what_is_blank_on_purpose_passes(site):  # noqa: F811
    page = site("<form><label>If yes, what type of visa sponsorship do you need?<input></label><label>Middle name<input></label>"
                "<label><input type=checkbox>I am a U.S. citizen</label></form>")
    check(page, [q("Middle name", "")])


def test_an_error_that_was_put_right_does_not_stop(site):  # noqa: F811
    page = site("<form><label>City<input value='St. Louis'></label><label>Start date<input value=2027-05-17></label>"
                "<fieldset><legend>Tools</legend><label><input type=checkbox checked>R</label><label><input type=checkbox checked>SQL</label></fieldset></form>")
    check(page, [q("City", "St. Louis", "超时"), q("City", "St. Louis"),       # entered again, this time without an error
                 q("Start date", "05/17/2027", "超时"),                          # the page shows it after all
                 q("Tools", "SQL、R", "超时", "checkbox")])
    with pytest.raises(Blocked):
        check(page, [q("City", "Chicago", "超时")])  # it shows something else


def test_a_question_drawn_anew_under_a_longer_name_counts(site):  # noqa: F811
    """An employer (Paylocity): the record says the radio timed out; it had turned into a text box that holds "Other"."""
    page = site("<form><label>How did you hear about us? Online Job Board Company Website Other<input id=h value=Other required></label></form>")
    qa = [q("How did you hear about us?", "Other", "TimeoutError", "radio")]
    check(page, qa)
    page.fill("#h", "")
    with pytest.raises(Blocked):
        check(page, qa)


def test_an_earlier_step_counts_as_it_was_left(site):  # noqa: F811
    page = site("<form><label>Skills<input></label></form>")
    left = lambda v: ctx(seen=[{"label": SPONSOR, "kind": "combobox", "nth": 0, "value": v, "options": TEN}])  # noqa: E731
    check(page, [], left("No"))
    with pytest.raises(Blocked, match="visa type 10"):
        check(page, [], left(""))


@pytest.mark.parametrize("mode", ["dry_run", "submit"])
@pytest.mark.parametrize("reused", [False, True])
@pytest.mark.parametrize("value", ["", "No"])
def test_every_way_to_submit_goes_through_it(home, monkeypatch, mode, reused, value):  # noqa: F811
    """A trial, a real run, and one that uses the answers of an earlier trial."""
    path = home / "jobs.db"
    row, clicked = _row(_db(path, "Acme Robotics"), "Acme Robotics"), []
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": _Adapter())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_fill_step", lambda *a: None)
    monkeypatch.setattr(runner, "_final_audit", lambda page, adapter, c, *a: runner._filled(page, adapter, c))
    monkeypatch.setattr(runner, "_submit", lambda *a: clicked.append(1) or runner.Outcome("submitted", "ok"))
    if reused:
        monkeypatch.setattr(reuse, "load", lambda c: reuse.Checked({}, "2026-12-23", {}))

    def snapshot(page, root=None):
        snap = _snap()
        snap.fields = [{"id": "s", "kind": "combobox", "label": SPONSOR, "value": value, "required": False, "options": ["Yes", "No"]}]
        return snap
    monkeypatch.setattr(forms, "snapshot", snapshot)
    c = runner.ApplyContext(llm=None, profile={}, mode=mode, mailbox=None, credentials=None, shots_dir=home, db_path=path)
    out = runner.apply_job(SimpleNamespace(new_page=_Page), row, c)
    assert out.status == ("blocked" if not value else "dry_run" if mode == "dry_run" else "submitted"), out.reason
    assert len(clicked) == (mode == "submit" and bool(value))


def test_a_required_question_only_the_page_knows_about_stops(site):  # noqa: F811
    # The salary range is drawn as a kind of button the program did not read, so no list had it
    class Site(Adapter):
        def page_says_empty(self, page):
            return ["Which salary range do you expect?"]
    page = site("<form><label>Name<input id=a value=x></label></form>")
    with pytest.raises(Blocked, match="Which salary range do you expect.」网页标了必填，还空着"):
        runner._nothing_left_open(page, Site(), ctx(), [], lambda tag: None)
    check(page, [])


def test_a_box_the_site_has_switched_off_is_not_left_open(site):  # noqa: F811
    """Weave: "Still Student?" switches End Date off; the application was given up on over it, three times."""
    page = site("<form><label>End Date<select id=m required><option value=''>Month...</option><option>December</option></select></label></form>")
    seen = forms.snapshot(page, None).fields
    late = q("End Date", "December", "TimeoutError: Locator.select_option: Timeout 8000ms exceeded.", "select")
    with pytest.raises(Blocked, match="End Date"):
        check(page, [late], ctx(seen=seen))
    page.evaluate("document.getElementById('m').disabled = true")
    check(page, [late], ctx(seen=seen))
