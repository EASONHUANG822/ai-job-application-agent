"""Knorr-Bremse's own application window: everything in the shadow of <kb-apply-dialog>, three of them on the page."""
from types import SimpleNamespace

import pytest
from test_site_forms import browser, job, site  # noqa: F401

from jobagent.apply import forms, runner
from jobagent.apply.adapters import Blocked, Failed, Stalled, adapter_for
from jobagent.apply.ats_knorr import KnorrBremse
from jobagent.apply.ats_successfactors import SuccessFactors

PAGE = """<body><h1>Intern, Data (Summer 2027)</h1><div hidden><span itemprop=description>Who we are looking for: a student who likes trains.</span></div>
<label>Search jobs<input name=q></label><kb-job-posting></kb-job-posting><script>
const shade = (tag, html, then) => customElements.define(tag, class extends HTMLElement { connectedCallback() {
  if (this.shadowRoot) return; const r = this.attachShadow({mode: 'open'}); r.innerHTML = html; if (then) then(r, this); } });
shade('kb-button', '<a class=primary></a>');
shade('kb-upload-renderer', '<div>Resume/CV<span>*</span></div><div style="display:none"><input type=file></div><p id=names></p>', (r) => {
  r.querySelector('input').onchange = (e) => { if (!window.refuses) r.getElementById('names').textContent = e.target.files[0].name; }; });
shade('kb-apply-dialog', `<div class="wrapper-container" style="display:none"><div class=wrapper-main>
  <section><h3>Welcome to the Group Application!</h3></section>
  <section hidden><h3>Personal information</h3><label for=fn>First Name*</label><input id=fn name=firstName required>
    <label for=c>Country<span>*</span></label><select id=c required><option value="">Please select</option><option>Canada</option><option>United States</option></select>
    <label><input type=checkbox id=p required><span></span><label for=p>I hereby accept the data privacy statement.*</label></label></section>
  <section hidden><h3>Your Documents</h3><csb-upload name=resume><kb-upload-renderer></kb-upload-renderer></csb-upload></section>
  <section hidden><h3>Additional Information</h3><div role=group aria-labelledby=q1><label id=q1>Will you be enrolled in a degree program?<span>*</span></label>
    <label><input type=radio name=q value=undefined required><span>Yes</span></label><label><input type=radio name=q value=undefined required><span>No</span></label></div>
    <p>I hereby waive my right to a jury trial.</p></section>
  </div><kb-button class=btn-right></kb-button></div>`, (r) => {
    const parts = [...r.querySelectorAll('section')], b = r.querySelector('kb-button'); let at = 0;
    const show = () => { parts.forEach((s, i) => { s.hidden = i !== at; }); b.shadowRoot.querySelector('a').textContent = at === 3 ? 'Apply' : 'Next'; b.style.display = at === 4 ? 'none' : 'inline-block'; };
    b.onclick = async () => { if (at === 3) return send(window.server); if (at === 0 && !(r.host.presses = (r.host.presses || 0) + 1, r.host.presses > (window.deaf || 0))) return; at = Math.min(at + 1, 4); show(); };
    const says = (tag, words) => { const e = document.body.appendChild(document.createElement(tag)); e.attachShadow({mode: 'open'}).innerHTML = `<dialog>${words}</dialog>`;
      e.shadowRoot.querySelector('dialog').showModal(); };
    const send = async (answer) => { if (answer === 'wrong') return; await fetch('https://api.recruiting.test/cui/secure/apply', {method: 'POST', mode: 'no-cors', body: 'x'});
      if (answer) says('kb-error', `<h3>${answer}</h3>`); else location.href = 'https://careers.knorr-bremse.com/KBSignaling/content/application-success/?locale=en_US'; };
    r.getElementById('fn').onchange = () => { if (window.known) says('kb-email-exists', 'Email already exists'); };
    r.host.open = () => { r.querySelector('.wrapper-container').style.display = 'block'; show(); }; });
shade('kb-job-posting', '<kb-apply-dialog></kb-apply-dialog><a class=primary style="display:inline-block">Apply now </a><kb-apply-dialog></kb-apply-dialog><kb-apply-dialog></kb-apply-dialog>',
  (r) => { r.querySelector('a').onclick = () => { if (!window.closed_door) r.querySelectorAll('kb-apply-dialog')[1].open(); }; });
</script></body>"""
ROW = {"url": "https://example.test/1", "company": "Knorr-Bremse", "title": "Intern"}


def opened(site, before="", **kw):  # noqa: F811
    page, ctx, a = site(PAGE.replace("<script>", f"<script>{before}\n", 1)), job(posting="", seen=[], **kw), KnorrBremse()
    a.open(page, ROW, ctx, forms.snapshot)
    return page, ctx, a


def test_only_this_employers_address_gets_it():
    assert isinstance(adapter_for("successfactors", "https://careers.knorr-bremse.com/job/x/1/?ats=successfactors"), KnorrBremse)
    assert isinstance(adapter_for("successfactors", "https://career4.successfactors.com/career?company=knorr"), SuccessFactors)


@pytest.mark.parametrize("deaf", [0, 1])
def test_the_window_is_read_as_the_page_and_filled(site, tmp_path, deaf):  # noqa: F811
    resume = tmp_path / "Resume_Alex_Rivera_SDE.pdf"
    resume.write_bytes(b"%PDF-1.4")
    page, ctx, a = opened(site, f"window.deaf = {deaf};", resume_pdf=resume)
    assert "likes trains" in ctx.posting
    snap = forms.snapshot(page, a.root)
    assert [(f["label"], f["kind"], f["required"]) for f in snap.fields][:2] == [("First Name", "text", True), ("Country", "select", True)]
    assert len(snap.fields) == 3 and "privacy" in snap.fields[2]["label"] and a.next_button(snap) and a.submit_button(snap) is None and "Search" not in snap.text
    for f, v in zip(snap.fields, ("Alex", "United States", True)):
        assert forms.fill_field(page, f, v, lambda x: None) is None
    assert [f["value"] for f in forms.snapshot(page, a.root).fields][:2] == ["Alex", "United States"]
    runner.press_through(page, a.next_button(forms.snapshot(page, a.root)))
    assert a.prepare(page, ctx) and [q["value"] for q in ctx.qa] == ["resume"] and not a.prepare(page, ctx)
    runner.press_through(page, a.next_button(forms.snapshot(page, a.root)))
    snap = forms.snapshot(page, a.root)
    assert [(f["label"], f["options"]) for f in snap.fields] == [("Will you be enrolled in a degree program?", ["Yes", "No"])]
    assert forms.fill_field(page, snap.fields[0], "Yes", lambda x: None) is None
    snap = forms.snapshot(page, a.root)
    assert snap.fields[0]["value"] == ["Yes"] and a.next_button(snap) is None and a.submit_button(snap)["text"] == "Apply" and not a.is_success(snap)
    assert any("jury" in b for b in runner._binding_text(page, snap, SimpleNamespace(printed={}), a))  # what the window prints is read as well
    ctx.seen = [{"label": "First Name"}]
    assert not a.check_before_submit(page, ctx)
    out = sent(page, a, snap)
    assert (out.status, out.url.split("?")[0][-20:]) == ("submitted", "application-success/")  # its words stand in another shadow: only the address tells


def sent(page, a, snap):
    ctx = SimpleNamespace(code_active=False, submit_clicked=False, db_path=None, headed=False, part_sent=False, row=ROW, qa=[], unsure="")
    return runner._press_submit(page, a, a.submit_button(snap), ctx, [], [], lambda name: None)


def last_page(site, before):  # noqa: F811
    page, ctx, a = opened(site, before)
    for _ in range(2):
        runner.press_through(page, a.next_button(forms.snapshot(page, a.root)))
    return page, ctx, a, forms.snapshot(page, a.root)


@pytest.mark.parametrize("said", ["There is already a profile with this email address.", "You have already applied for this position."])
def test_the_sites_no_is_told_as_a_no(site, said):  # noqa: F811
    """Not "unconfirmed": three of those stop the whole line, and nothing is in."""
    page, ctx, a, snap = last_page(site, f"window.server = '{said}';")
    with pytest.raises(Failed, match=said):
        sent(page, a, snap)


def test_an_answer_that_says_neither_stays_open(site):  # noqa: F811
    page, ctx, a, snap = last_page(site, "window.server = 'Unknown error occurred';")
    net = forms.traffic(page)
    runner.press_through(page, a.submit_button(snap))
    page.locator("kb-error dialog[open]").wait_for()
    snap = forms.snapshot(page, None)
    assert a.turned_away() == "" and not a.kept_back(snap, net.sent) and not a.is_success(snap)


def test_apply_that_sends_nothing_has_sent_nothing(site):  # noqa: F811
    page, ctx, a, snap = last_page(site, "window.server = 'wrong';")
    net = forms.traffic(page)
    runner.press_through(page, a.submit_button(snap))
    page.wait_for_timeout(500)
    assert a.kept_back(forms.snapshot(page, None), net.sent) and a.kept_back(forms.snapshot(page, None), ["POST https://www.google-analytics.com/g/collect"])
    assert not a.kept_back(forms.snapshot(page, None), ["PUT https://storage.googleapis.com/x"])


def test_an_address_the_site_knows_goes_to_the_person(site):  # noqa: F811
    page, ctx, a = opened(site, "window.known = true;")
    f = forms.snapshot(page, a.root).fields[0]
    a.clear_way(page, ctx)
    forms.fill_field(page, f, "Alex", lambda x: None)
    page.keyboard.press("Tab")
    for hook in (a.clear_way, a.save):
        with pytest.raises(Blocked, match="登录"):
            hook(page, ctx)


@pytest.mark.parametrize("url, yes", [("https://careers.knorr-bremse.com/KBSignaling/content/application-success/?locale=en_US", True),
                                      ("https://careers.knorr-bremse.com/content/application-success/?locale=de_DE", True),
                                      ("https://careers.knorr-bremse.com/KBSignaling/job/Intern-Thank-you-for-your-application-success/1438172833/", False),
                                      ("https://careers.knorr-bremse.com/KBSignaling/job/x/1/?back=/application-success/", False)])
def test_only_the_page_after_a_sent_application_is_success(url, yes):
    snap = forms.Snapshot(fields=[], buttons=[], errors=[], frames=[], captcha=False, url=url, title="", text="Thank you for your application.")
    assert KnorrBremse().is_success(snap) is yes


def test_a_resume_that_does_not_show_is_no_resume(site, tmp_path, monkeypatch):  # noqa: F811
    resume = tmp_path / "Resume_Alex_Rivera_SDE.pdf"
    resume.write_bytes(b"%PDF-1.4")
    page, ctx, a = opened(site, "window.refuses = true;", resume_pdf=resume)
    monkeypatch.setattr("jobagent.apply.ats_knorr.SHOWN_SECONDS", 1)
    runner.press_through(page, a.next_button(forms.snapshot(page, a.root)))
    with pytest.raises(Exception, match="简历没有传上"):
        a.prepare(page, ctx)
    assert a.check_before_submit(page, ctx)


def test_a_window_that_stays_shut(site):  # noqa: F811
    with pytest.raises(Stalled, match="没有打开"):
        opened(site, "window.closed_door = true;")
