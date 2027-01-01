"""QC: Taleo's boxes that suggest names, built as the page has them: a list at the end of the page, hidden by `visibility`, its choices
role=option. The form loop runs against a small server of our own that sends typed words back. Fictional applicant; nothing goes online."""
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from jobagent import config
from jobagent.apply import forms, runner
from jobagent.apply.ats_taleo import Taleo
from jobagent.apply.ats_tidy import TidyAdapter
from test_reuse import LLM, browser  # noqa: F401

SCHOOL, MAJOR, EMPLOYER = "x-efi-%d-frm-dv_cs_education_Institution", "x-efi-%d-frm-dv_cs_education_Program", "x-we-wei-0-frm-dv_cs_experience_Employer"
ASKS = {"Institution": "School or University", "Program": "Degree Program (if applicable)", "Employer": "Employer"}
OFFERS = {"Institution": ["University of Michigan - Dearborn", "University of Michigan (UMich)", "University of Texas at Austin", "Eastern Michigan University"],
          "Program": ["Computer Science Education", "Computer Science", "Business"], "Employer": ["Acme Analytics Brickworks"]}
VALUES = {"Education 1 — School or University": "University of Michigan", "Education 1 — Field of Study": "Computer Science",
          "Education 2 — School or University": "University of Texas at Austin", "Education 2 — Field of Study": "Computer Science", "Employer": "Acme Analytics"}
SCRIPT = """<script>{const ALL = %s; for (const e of document.querySelectorAll('.sugInput-input')) {
  const list = document.createElement('div'), kept = document.getElementById(e.id + '-hidden'); let t = 0;
  list.className = 'sugInput-sug'; list.id = e.id + '-list'; list.setAttribute('role', 'listbox'); list.style.cssText = 'visibility:hidden;position:absolute;left:500px;top:10px;background:#fff'; document.body.append(list);
  const shut = () => { list.style.visibility = 'hidden'; };
  const ask = () => { const hits = e.value ? ALL[e.id.split('_').pop()].filter((n) => n.toLowerCase().includes(e.value.toLowerCase())) : []; list.innerHTML = '';
    hits.forEach((n, i) => { const o = document.createElement('div'); o.className = 'sugInput-sug-div'; o.setAttribute('role', 'option'); o.innerHTML = `<span class="sugInput-sug-span" id="${e.id}-suggestion${i}">${n}</span>`;
      o.onmousedown = (x) => x.preventDefault(); o.onclick = () => { e.value = n; kept.value = 'id-' + n; shut(); }; list.append(o); });
    list.style.visibility = hits.length ? 'visible' : 'hidden'; };
  e.addEventListener('input', () => { kept.value = ''; clearTimeout(t); t = setTimeout(ask, 250); });
  e.addEventListener('blur', () => setTimeout(shut, 100)); e.addEventListener('keydown', (k) => k.key === 'Escape' && shut()); } }
  function on() { const d = {}; document.querySelectorAll('.sugInput-input').forEach((e) => { d[e.id] = [e.value, document.getElementById(e.id + '-hidden').value]; }); location.href = '/form?d=' + encodeURIComponent(JSON.stringify(d)); }</script>"""


def form(held, refused=(), offers=OFFERS):
    say = lambda i: ASKS[i.rsplit("_", 1)[1]]  # noqa: E731
    out = "".join(f'<div>The value you have entered in the field "{x}" is not valid. Please click "Select" and specify the appropriate value.</div>' for x in refused) + "<form onsubmit='return false'>"
    for i, (value, kept) in held.items():
        out += f"""<p><label for="{i}"><img class="mandatory-img" alt="">{say(i)}<span class="hidden-audible">. Required</span></label><input type="text" class="input-text sugInput-input" id="{i}" value="{value}">
          <input type="hidden" id="{i}-hidden" value="{kept}"></p>"""
        if i.endswith("Program"):
            out += f'<select id="{i[:-7]}StudyLevel"><option>Masters Degree</option></select>'
    return out + "</form>" + SCRIPT % json.dumps(offers)


class Small(TidyAdapter):
    name, TIDY = "taleo", Taleo.TIDY
    NEXT, SUBMIT = re.compile(r"(?i)^save and continue$"), re.compile(r"(?i)^submit$")

    def open(self, page, row, ctx, snapshot):
        page.goto("https://acme.example.test/form")
        self.tidy(page)


@pytest.fixture
def run(browser, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Small())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**VALUES), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")

    def go(*boxes, offers=OFFERS):
        """(the outcome, what each "Save and Continue" sent)"""
        held, sent, context = {b: ["", ""] for b in boxes}, [], browser.new_context()

        def serve(route):
            new = json.loads(parse_qs(urlsplit(route.request.url).query).get("d", ["null"])[0])
            if new:
                sent.append(new), held.update(new)
            refused = [ASKS[i.rsplit("_", 1)[1]] for i, (value, kept) in held.items() if value and not kept] if new else []
            last = "<form onsubmit='return false'><label for=r>Resume/CV*</label><input id=r type=file required></form><button type=button>Submit</button>"
            route.fulfill(content_type="text/html; charset=utf-8", body="<!doctype html><title>x</title><body>" + (
                last if new and not refused else form(held, refused, offers) + "<button type=button onclick='on()'>Save and Continue</button>") + "</body>")
        context.route("**/*", serve)
        try:
            return runner.apply_job(context, {"id": "t1", "company": "Acme", "title": "Data Intern", "url": "https://acme.example.test/form", "ats": "taleo", "resume": "SDE", "screen_json": "{}"}, ctx), sent
        finally:
            context.close()
    return go


def test_two_schools_sent_back_once_then_picked(run):
    out, sent = run(SCHOOL % 0, MAJOR % 0, SCHOOL % 1, MAJOR % 1)
    assert out.status == "dry_run", out.reason
    assert len(sent) == 2 and [v for v, _ in sent[1].values()] == ["University of Michigan (UMich)", "Computer Science", "University of Texas at Austin", "Computer Science"]
    assert all(kept == "id-" + v for v, kept in sent[1].values())


def test_an_employer_the_list_does_not_have_is_no_other_employer(run):
    """"Acme Analytics Brickworks" was the only suggestion for "Acme Analytics", and was picked."""
    out, sent = run(SCHOOL % 0, MAJOR % 0, EMPLOYER)
    assert out.status == "failed" and all(x[EMPLOYER] == ["Acme Analytics", ""] for x in sent), (out.status, sent[-1])


def test_a_major_the_list_does_not_have_stops_there(run):
    out, sent = run(SCHOOL % 0, MAJOR % 0, offers=OFFERS | {"Program": ["Marine Biology"]})
    assert out.status == "failed" and "Field of Study" in out.reason and len(sent) == 1, out.reason


def test_what_was_picked_stays_while_the_complaint_does(browser):  # noqa: F811
    page = browser.new_page()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body="<body>" + form(
        {SCHOOL % 0: ["University of Michigan (UMich)", "id-1"], SCHOOL % 1: ["University of Texas at Austin", ""], MAJOR % 1: ["Computer Science", ""]}, ["School or University"]) + "</body>"))
    page.goto("https://acme.example.test/form")
    a = Small()
    for _ in range(3):
        a.tidy(page)
        page.evaluate("document.body.append(document.createElement('i'))")  # the page draws something: the script runs again
    now = {f["label"]: (f["kind"], f["value"]) for f in forms.snapshot(page, None).fields if f["kind"] != "select"}
    page.close()
    assert list(now.values()) == [("text", "University of Michigan (UMich)"), ("combobox", ""), ("text", "Computer Science")], now
