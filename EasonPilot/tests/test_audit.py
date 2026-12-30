"""Pre-submit check: read back what the page shows, compare with the facts, correct what can be corrected."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import audit
from jobagent.apply.adapters import Adapter, Failed, Greenhouse, sections_on_page
from jobagent.apply.forms import Snapshot

ROW = {"company": "Samsung Semiconductor", "title": "Intern", "resume": "SDE"}


def _f(i, kind, label, value, **kw):
    return {"id": f"f{i}", "kind": kind, "label": label, "value": value, "required": True, "nth": 0, "options": [], **kw}


def test_rules_catch_the_samsung_phone():
    profile = config.profile()
    dial = ["China +86", "United States +1", "Canada +1"]
    bad = [_f(0, "select", "Country", "China +86", options=dial), _f(1, "tel", "Phone", "0555 010 0199"),
           _f(2, "email", "Email", "someone@else.com"), _f(3, "text", "First Name", "Alex")]
    problems = audit.rule_problems(bad, profile, ROW)
    assert [(p.item, p.fix) for p in problems] == [(0, "United States +1"), (1, profile["contact"]["phone"]),
                                                   (2, profile["contact"]["email"])]
    good = [_f(0, "select", "Country", "United States +1", options=dial), _f(1, "tel", "Phone", "+1 555-010-0199"),
            _f(2, "combobox", "Country", "+1"), _f(3, "email", "Email", profile["contact"]["email"])]
    assert audit.rule_problems(good, profile, ROW) == []
    assert audit.rule_problems([_f(0, "combobox", "Country", "Canada +1")], profile, ROW)[0].fix == "United States"


def test_judge_maps_problems_to_fields():
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            assert "[1] Education 1 — End date year (text, required) = 2027" in user and "Applicant facts" in system
            return {"ok": False, "problems": [{"item": 1, "field": "Education 1 — End date year", "shown": "2027",
                                               "expected": "2028", "fix": "2028"},
                                              {"item": None, "field": "Work Experience 1 — From", "shown": "07/2025",
                                               "expected": "07/2026", "fix": "07/2026"}]}
    items = [_f(0, "text", "Education 1 — School", "University of Michigan"), _f(1, "text", "Education 1 — End date year", "2027")]
    got = audit.judge(FakeLLM(), config.profile(), ROW, items, "", [])
    assert [(p.item, p.field, p.fix) for p in got] == [(1, "Education 1 — End date year", "2028"),
                                                       (None, "Work Experience 1 — From", "07/2026")]


def test_corrections_are_used_on_refill():
    ctx = SimpleNamespace(corrections={})
    audit.remember(ctx, [audit.Problem("Work Experience 1 — From", "07/2025", "07/2026", "07/2026"),
                         audit.Problem("Start date month", "May", "July", "July", item=3, nth=2)])
    assert audit.correction(ctx, {"label": "Work Experience 1 — From", "nth": 0}) == "07/2026"
    assert audit.correction(ctx, {"label": "Start date month", "nth": 2}) == "July"
    assert audit.correction(ctx, {"label": "Start date month", "nth": 0}) is None   # another entry's month


PAGE = """<form id="f"><label for="c">Country</label>
<select id="c"><option></option><option>China +86</option><option>United States +1</option></select>
<label for="p">Phone</label><input id="p" type="tel" value="(555) 010-0199">
<label for="s">Will you now or in the future require sponsorship?</label>
<select id="s"><option></option><option>Yes</option><option selected>No</option></select></form>"""


def test_an_application_that_lost_a_school_is_filled_once_more(monkeypatch):
    """Workday drops a school or a job while it saves: 8 applications in four days stopped here, and all went through on the next try."""
    from jobagent.apply import forms, runner
    from jobagent.apply.adapters import Stalled
    monkeypatch.setattr(forms, "snapshot", lambda page, root: SimpleNamespace(fields=[], text=""))
    monkeypatch.setattr(runner, "_held", lambda *a: {})
    monkeypatch.setattr(runner.reuse, "drop", lambda *a: None)
    adapter, found = SimpleNamespace(root=None, relevant=lambda f: True), []
    monkeypatch.setattr(audit, "run", lambda *a: ([], list(found)))
    context = lambda: SimpleNamespace(row={"id": "j1"}, audit_rounds=0, audit_settled={}, filled_again=set())  # noqa: E731
    school, degree = (audit.Problem(f, "1 条", "简历上的 2 条", None) for f in ("教育经历条数", "Degree"))

    def outcome(ctx, *problems):
        found[:] = problems
        with pytest.raises((Stalled, Failed)) as e:
            runner._final_audit(None, adapter, ctx, [], lambda name: None)
        return type(e.value), "提交前总核对没通过" in str(e.value)

    ctx = context()
    assert outcome(ctx, school) == (Stalled, True) and outcome(ctx, school) == (Failed, True)  # once, not for ever
    ctx.row = {"id": "j2"}
    assert outcome(ctx, school, degree) == (Failed, True) and outcome(ctx, degree) == (Failed, True) and outcome(ctx, school) == (Stalled, True)


def test_final_audit_fixes_the_page_then_passes():
    from playwright.sync_api import sync_playwright
    from jobagent.apply.runner import _final_audit

    class FakeLLM:
        calls = 0

        def json_chat(self, system, user, max_tokens):
            FakeLLM.calls += 1
            assert "United States +1" in user   # the judge only runs once the rules are satisfied
            return {"ok": True, "problems": []}

    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(PAGE)
        page.select_option("#c", label="China +86")
        adapter, qa, shots = Adapter(), [], []
        adapter.root = "#f"
        ctx = SimpleNamespace(llm=FakeLLM(), profile=config.profile(), row=ROW, corrections={}, audit_rounds=0,
                              audit_settled={}, resume_pdf=None)
        checked = _final_audit(page, adapter, ctx, qa, shots.append)   # returns: passed after the fix
        assert checked[("select", "Country", 0)] == "United States +1"  # what _still_filled compares with, read before the judge
        assert page.eval_on_selector("#c", "e => e.options[e.selectedIndex].text") == "United States +1"
        assert ctx.corrections and FakeLLM.calls == 1 and qa[-1]["value"] == "通过" and not shots

        page.select_option("#c", label="China +86")   # keeps coming back wrong: give up, never submit
        ctx.audit_rounds = audit.MAX_ROUNDS
        try:
            _final_audit(page, adapter, ctx, qa, shots.append)
            raise AssertionError("should not pass")
        except Failed as e:
            assert "提交前总核对没通过" in str(e) and shots == ["before-submit"]
        b.close()


def test_greenhouse_unrecognized_section_blocks_submission(monkeypatch):
    snap = Snapshot([_f(0, "text", "Company name", "Acme Cloud"), _f(1, "text", "Title", "AI Engineer Intern"),
                     _f(2, "text", "Why us?", "")], [], [], False, "", "", "", [])
    assert sections_on_page(snap) == {"work"}
    page = SimpleNamespace(evaluate=lambda js, arg: {"edu": 0, "work": 0})   # the counter sees no blocks at all
    ctx = SimpleNamespace(row={"resume": "SDE"})
    problems = Greenhouse().check(page, snap, ctx)
    assert any("认不出它的结构" in p for p in problems)


def test_judge_cannot_override_fixed_rules_or_guess_fields():
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            assert "Work Experience 1 — Job Title = AI Engineer Intern" in user
            return {"ok": False, "problems": [
                {"item": None, "field": "I have a preferred name", "shown": "No", "expected": "Yes", "fix": "Yes"},
                {"item": None, "field": "Phone Number", "shown": "+86 0555 010 0199", "expected": "+1", "fix": "+1"},
                {"item": None, "field": "Job Title", "shown": "AI Engineer Intern Seattle", "expected": "AI Engineer Intern",
                 "fix": "AI Engineer Intern"},
                {"item": None, "field": "Work Experience 1 — Job Title", "shown": "AI Engineer Intern Seattle",
                 "expected": "AI Engineer Intern", "fix": "AI Engineer Intern"}]}
    qa = [{"label": "I have a preferred name", "kind": "checkbox_single", "value": "不勾选"},
          {"label": "Phone Number", "kind": "tel", "value": "(555) 010-0199"},
          {"label": "Work Experience 1 — Job Title", "kind": "text", "value": "AI Engineer Intern"}]
    profile = config.profile()
    got = {p.field: p.fix for p in audit.judge(FakeLLM(), profile, ROW, [], "Review\\nMy Information ...", qa)}
    assert "I have a preferred name" not in got                 # intentionally unchecked: the judge was wrong
    assert got["Phone Number"] == profile["contact"]["phone"]    # wrong on the page: the rule's value, not the judge's
    assert got["Job Title"] is None                              # which entry? don't guess: stop instead
    assert got["Work Experience 1 — Job Title"] == "AI Engineer Intern"



def test_duplicate_labels_are_told_apart():
    # An employer: a fix for "Field of Study" landed in the master's entry instead of the bachelor's
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            assert "- Field of Study #1 = Computer Science" in user and "- Field of Study #2 = Artificial Intelligence" in user
            return {"ok": False, "problems": [
                {"item": None, "field": "Field of Study #2", "shown": "Robotics", "expected": "Artificial Intelligence",
                 "fix": "Artificial Intelligence"},
                {"item": None, "field": "Field of Study", "shown": "x", "expected": "y", "fix": "y"}]}
    qa = [{"label": "Field of Study", "kind": "combobox", "value": "Computer Science", "nth": 0},
          {"label": "Field of Study", "kind": "combobox", "value": "Artificial Intelligence", "nth": 1}]
    got = audit.judge(FakeLLM(), config.profile(), ROW, [], "Review", qa)
    assert [(p.field, p.nth, p.fix) for p in got] == [("Field of Study", 1, "Artificial Intelligence"),
                                                      ("Field of Study", None, None)]   # ambiguous: stop, don't guess


WORKDAY = """<form id="f"><h2>{title}</h2>{body}
<button type="button" onclick="go({back})">Back</button>{next}</form>"""


def test_review_page_fixes_go_back_to_that_page_only():
    """Review shows a wrong job title: go back to My Experience, change only that field, Next back to Review."""
    from playwright.sync_api import sync_playwright
    from jobagent.apply.runner import _fix_on_earlier_pages
    pages = {
        0: WORKDAY.format(title="My Information", back=0, next='<button type="button" data-automation-id="pageFooterNextButton" onclick="go(1)">Save and Continue</button>',
                          body='<label for="n">Legal Name</label><input id="n" value="Alex Rivera">'),
        1: WORKDAY.format(title="My Experience", back=0, next='<button type="button" data-automation-id="pageFooterNextButton" onclick="go(2)">Save and Continue</button>',
                          body='<label for="t">Work Experience 1 — Job Title</label><input id="t" value="AI Engineer Intern Seattle">'
                               '<label for="d">Work Experience 1 — Role Description</label><input id="d" value="untouched">'),
        2: WORKDAY.format(title="Review", back=1, next='<button type="button" data-automation-id="pageFooterNextButton">Submit</button>', body="<p>Review</p>"),
    }
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content("<div id='app'></div>")
        page.evaluate("""(pages) => {
          window.store = {t: 'AI Engineer Intern Seattle'};
          window.go = (n) => { const t = document.getElementById('t'); if (t) store.t = t.value;
            document.getElementById('app').innerHTML = pages[n];
            const t2 = document.getElementById('t'); if (t2) t2.value = store.t; };
          go(2); }""", {str(k): v for k, v in pages.items()})
        from jobagent.apply.adapters import Workday
        adapter = Workday()
        adapter.root = "#f"
        fixed = _fix_on_earlier_pages(page, adapter, [audit.Problem("Work Experience 1 — Job Title", "AI Engineer Intern Seattle",
                                                                    "AI Engineer Intern", "AI Engineer Intern")])
        assert fixed and page.inner_text("h2") == "Review"
        assert page.evaluate("store.t") == "AI Engineer Intern"
        b.close()


def test_prefilled_fields_can_be_fixed_too():
    # An employer: Workday's parser pre-filled "AI Engineer Intern Seattle"; the planner kept it, so it isn't in qa
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            assert "- Work Experience 1 — Job Title = AI Engineer Intern Seattle" in user
            return {"ok": False, "problems": [{"item": None, "field": "Work Experience 1 — Job Title",
                                               "shown": "AI Engineer Intern Seattle", "expected": "AI Engineer Intern",
                                               "fix": "AI Engineer Intern"}]}
    seen = [{"label": "Work Experience 1 — Job Title", "kind": "text", "nth": 0, "value": "AI Engineer Intern Seattle"}]
    got = audit.judge(FakeLLM(), config.profile(), ROW, [], "Review", [], seen)
    assert [(p.field, p.fix) for p in got] == [("Work Experience 1 — Job Title", "AI Engineer Intern")]


def test_workday_skips_skills_and_steps_are_told_apart():
    from playwright.sync_api import sync_playwright
    from jobagent.apply.answers import _deterministic
    from jobagent.apply.forms import page_signature
    f = {"id": "s", "kind": "combobox", "prompt": True, "label": "Type to Add Skills", "value": "", "required": False}
    assert _deterministic(f, config.profile(), {"resume": "SDE", "ats": "workday"}).value == ""      # left alone
    assert _deterministic({**f, "required": True}, config.profile(), {"resume": "SDE", "ats": "workday"}).value.count(",") == 2
    assert _deterministic(f, config.profile(), {"resume": "SDE", "ats": "greenhouse"}).value.count(",") > 5
    with sync_playwright() as p:  # same URL, same job-title header: only the step heading changes
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content('<h1 data-automation-id="pageHeaderTitleText">Intern</h1><div data-automation-id="applyFlowPage"><h2>My Experience</h2></div>')
        one = page_signature(page)
        page.evaluate("document.querySelector('h2').innerText = 'Application Questions 1 of 2'")
        assert page_signature(page) != one
        b.close()


def test_glued_location_is_cut_from_job_titles():
    from jobagent.apply.answers import _deterministic
    row = {"resume": "AIE", "ats": "workday"}
    f = lambda v: {"id": "t", "kind": "text", "label": "Work Experience 2 — Job Title", "value": v}  # noqa: E731
    assert _deterministic(f("Technology Consultant Trainee Toronto"), config.profile(), row).value == "Technology Consultant Trainee"
    assert _deterministic(f("Technology Consultant Trainee"), config.profile(), row) is None   # already right
    assert _deterministic(f("Senior Engineer Toronto"), config.profile(), row) is None       # not a resume title


def test_judge_sees_options_of_earlier_dropdowns():
    degrees = ["Select One"] + [f"Certificate {i}" for i in range(40)] + ["Bachelor of Engineering", "Bachelor of Science (B.S.)"]
    hint = audit._options_hint("Bachelor of Science (B.S.)", degrees)
    assert "Bachelor of Engineering" in hint and "Certificate 3" not in hint and "Select One" not in hint
    assert audit._options_hint("Yes", ["Select One", "Yes", "No"]) == "   (options: Yes | No)"


def test_education_degree_follows_the_school_shown():
    from jobagent.apply.answers import _education_by_school
    opts = ["Select One", "Bachelor of Science (B.S.)", "Master of Science (M.S.)", "Doctor of Philosophy (Ph.D.)"]
    fields = [  # Workday listed the bachelor's school first and the planner gave it the Master's
        {"id": "s1", "kind": "combobox", "label": "Education 1 — School or University", "value": "University of Toronto"},
        {"id": "d1", "kind": "combobox", "label": "Education 1 — Degree", "value": "Master of Science (M.S.)", "options": opts},
        {"id": "f1", "kind": "combobox", "prompt": True, "label": "Field of Study", "nth": 0, "value": "Computer Science"},
        {"id": "s2", "kind": "combobox", "label": "Education 2 — School or University", "value": "The University of Michigan"},
        {"id": "d2", "kind": "combobox", "label": "Education 2 — Degree", "value": "Master of Science (M.S.)", "options": opts},
        {"id": "f2", "kind": "combobox", "prompt": True, "label": "Field of Study", "nth": 1, "value": "Computer and Information Science"},
    ]
    got = {k: v.value for k, v in _education_by_school(fields, {"resume": "AIE"}).items()}
    assert got == {"d1": "Bachelor of Science (B.S.)"}   # an existing major stays; the master's entry is already right


def test_middle_name_is_cleared():
    from jobagent.apply.answers import _deterministic
    f = {"id": "m", "kind": "text", "label": "Middle Name", "value": "Alex"}
    it = _deterministic(f, config.profile(), ROW)
    assert it.value == "" and it.basis == "clear"
    assert _deterministic({**f, "value": ""}, config.profile(), ROW).basis == "default"
    must = _deterministic({**f, "required": True}, config.profile(), ROW)  # The form doesn't go on without one
    assert (must.value, must.basis) == ("N/A", "fact")
    assert _deterministic({**f, "label": "Middle Initial", "required": True}, config.profile(), ROW).value == ""  # one letter has no room for it

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"ok": False, "problems": [{"item": 0, "field": "Middle Name", "shown": "Alex", "expected": "", "fix": ""}]}
    got = audit.judge(FakeLLM(), config.profile(), ROW, [f], "", [])
    assert [(p.fix, p.item) for p in got] == [("", 0)]   # clearing is a fix, not "can't tell"


def test_rule_values_are_compared_exactly():
    assert not audit._agrees("Alex Rivera", "Alex Alex Rivera")
    assert audit._agrees("Alex Rivera", "alex  rivera")
    assert audit._agrees("United States +1", "+1") and not audit._agrees("United States +1", "China +86")
    assert audit._agrees("(555) 010-0199", "+1 555 010 0199") and not audit._agrees("(555) 010-0199", "0555 010 0199")


def test_experience_follows_the_company_shown():
    from jobagent.apply.answers import _experience_by_company
    import yaml
    jobs = yaml.safe_load(open(config.ROOT / "config/resumes/SDE.yaml"))["experience"]
    fields = [
        {"id": "c1", "kind": "text", "label": "Work Experience 1 — Company", "value": "ACME CLOUD"},
        {"id": "t1", "kind": "text", "label": "Work Experience 1 — Job Title", "value": "AI Engineer Intern"},
        {"id": "d1", "kind": "textarea", "label": "Work Experience 1 — Role Description",
         "value": "Software Development) Seattle\n• " + jobs[0]["bullets"][0]},
        {"id": "c2", "kind": "text", "label": "Work Experience 2 — Company", "value": "Globex— Advisory"},
        {"id": "t2", "kind": "text", "label": "Work Experience 2 — Job Title", "value": jobs[1]["title"]},
        {"id": "d2", "kind": "textarea", "label": "Work Experience 2 — Role Description",
         "value": "\n".join("• " + b for b in jobs[1]["bullets"])},
    ]
    got = _experience_by_company(fields, {"resume": "SDE"})
    assert set(got) == {"t1", "d1"}                            # Globex's entry is already right
    assert got["t1"].value == jobs[0]["title"] and got["d1"].value.startswith("• " + jobs[0]["bullets"][0][:20])


def test_degree_levels_match_abbreviation_only_lists():
    from jobagent.apply.forms import best_option
    wawa = ["Select One", "Certificate", "DCS", "GED", "HS", "A.A.", "B.A.", "B.S.", "M.A.", "M.S.", "MBA", "JD", "PhD", "No Degree"]
    assert best_option("Bachelor's degree", wawa) == "B.S." and best_option("Master's Degree", wawa) == "M.S."
    assert best_option("Bachelor of Engineering", wawa + ["B.E."]) == "B.E."
    assert best_option("Bachelor's degree", wawa, fuzzy=False) is None   # strict checks stay strict
    assert best_option("Bachelor's degree", ["Masters Degree", "Bachelors Degree"]) == "Bachelors Degree"
    assert best_option("Master of Science", ["Bachelor of Science"]) is None
    assert best_option("Bachelor of Engineering", ["B.S.", "B.A.", "B.E/B.Tech", "M.S."]) == "B.E/B.Tech"  # An employer


def test_degree_rule_never_picks_another_field():
    from jobagent.apply.answers import _education_by_school
    jj = ["Select One", "Masters Degree or Equivalent", "Master of Science in Medicine or Surgery (MSc, MS, MSurg)",
          "University/Bachelors Degree or Equivalent"]
    fields = [{"id": "s1", "kind": "combobox", "label": "Education 1 — School or University", "value": "University of Michigan"},
              {"id": "d1", "kind": "combobox", "label": "Education 1 — Degree", "value": "Masters Degree or Equivalent", "options": jj}]
    assert _education_by_school(fields, {"resume": "AIE"}) == {}   # already a master's: keep it
    fields[1]["options"] = jj + ["Master of Science (M.S.)"]
    assert _education_by_school(fields, {"resume": "AIE"})["d1"].value == "Master of Science (M.S.)"


def test_bachelor_of_engineering_takes_bs_from_an_abbreviation_list():
    # An employer: "GED / HS / AA / BA / BS / …" with no B.E.; the planner's "B.Eng." failed, the retry
    # reads the options and asks this rule, which must take BS (a science degree), never BA
    from jobagent.apply.answers import _education_by_school
    sf = ["Select One", "GED", "HS", "AA", "BA", "BS", "MA", "MS", "MBA", "PhD"]
    fields = [{"id": "s1", "kind": "text", "label": "Education 1 — School or University", "value": "University of Michigan"},
              {"id": "d1", "kind": "combobox", "label": "Education 1 — Degree", "value": "MS", "options": sf},
              {"id": "s2", "kind": "text", "label": "Education 2 — School or University", "value": "University of Toronto"},
              {"id": "d2", "kind": "combobox", "label": "Education 2 — Degree", "value": "", "options": sf}]
    got = _education_by_school(fields, {"resume": "AIE"})
    assert {k: v.value for k, v in got.items()} == {"d2": "BS"}   # the master's already holds MS


def test_judge_never_rewrites_application_questions():
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"ok": False, "problems": [
                {"item": None, "field": "Master Required", "shown": "Master", "expected": "Bachelor's", "fix": "Bachelor's degree"},
                {"item": None, "field": "Education 2 — Degree", "shown": "B.S.", "expected": "B.E/B.Tech", "fix": "B.E/B.Tech"}]}
    seen = [{"label": "Master Required", "kind": "combobox", "nth": 0, "value": "Master"},
            {"label": "Education 2 — Degree", "kind": "combobox", "nth": 0, "value": "B.S."}]
    got = {p.field: p.fix for p in audit.judge(FakeLLM(), config.profile(), ROW, [], "Review", [], seen)}
    assert got == {"Master Required": None, "Education 2 — Degree": "B.E/B.Tech"}   # question: stop, don't overwrite


def test_your_education_headings_are_entries():
    # An employer: "Your Education 1" / "Your Work Experience 2" headings
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import _ENTRIES_JS
    html = """<form id="f"><h3>Your Education</h3><div><h4>Your Education 1</h4>
      <label for="s">School or University</label><input id="s" value="The University of Michigan"></div>
      <div><h4>Your Education 2</h4><label for="t">School or University</label><input id="t" value="UofT">
      <button type="button">Delete</button></div><button type="button">Add Another</button></form>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        labels = [f["label"] for f in forms.snapshot(page, "#f").fields]
        assert labels == ["Education 1 — School or University", "Education 2 — School or University"]
        assert page.evaluate(_ENTRIES_JS, None) == {"edu": 1}   # one Delete button: entry 1 has none
        b.close()



def test_work_or_other_experience_headings_are_entries():
    # An employer's Workday: "Work or Other Experience" with entries "Work or Other Experience 5". Unrecognized, the parser's
    # extra entry (a project read as a job) wasn't deleted and its empty Job Title / From / To sent the job to you
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import _ENTRIES_JS
    from jobagent.apply.audit import missing_entries
    html = """<form id="f"><h3>Work or Other Experience</h3><div><h4>Work or Other Experience 1</h4>
      <label for="a">Job Title</label><input id="a" value="AI Engineer Intern"><button type="button">Delete</button></div>
      <div><h4>Work or Other Experience 2</h4><label for="b">Job Title</label><input id="b" value="Medical-Assistant">
      <button type="button">Delete</button></div><button type="button">Add Another</button></form>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        labels = [f["label"] for f in forms.snapshot(page, "#f").fields]
        assert labels == ["Work Experience 1 — Job Title", "Work Experience 2 — Job Title"]
        assert page.evaluate(_ENTRIES_JS, None) == {"work": 2}
        b.close()
    text = "Work or Other Experience\nWork or Other Experience 1\nJob Title\nAI Engineer Intern\n"
    assert [p.field for p in missing_entries(text, {"work": 2})] == ["工作经历条数"]


def test_optional_and_required_tags_in_section_headings():
    # An employer's Workday: "Work History (Optional)" / "Education (Required)", entries "Work History
    # (Optional) 5". Unrecognized, the parser's extra entry (a project read as a job) kept its empty From / To
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import _ENTRIES_JS
    from jobagent.apply.audit import missing_entries
    html = """<form id="f"><h3>Work History (Optional)</h3>
      <div><h4>Work History (Optional) 1</h4><label for="a">Company</label><input id="a" value="Acme">
      <button type="button">Delete</button></div>
      <div><h4>Work History (Optional) 2</h4><label for="b">Company</label><input id="b" value="">
      <button type="button" onclick="this.parentElement.remove()">Delete</button></div>
      <button type="button">Add Another</button>
      <h3>Education (Required)</h3><div><h4>Education (Required) 1</h4>
      <label for="s">School or University</label><input id="s" value="State University"></div></form>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        labels = [f["label"] for f in forms.snapshot(page, "#f").fields]
        assert labels == ["Work Experience 1 — Company", "Work Experience 2 — Company",
                          "Education 1 — School or University"]
        assert page.evaluate(_ENTRIES_JS, None) == {"work": 2, "edu": 0}
        assert page.evaluate(_ENTRIES_JS, "work") is True       # deletes the last work entry
        assert page.evaluate(_ENTRIES_JS, None) == {"work": 1, "edu": 0}
        b.close()
    text = "Work History (Optional)\nWork History (Optional) 1\nCompany\nAcme\nEducation (Required)\n"
    assert [p.field for p in missing_entries(text, {"work": 2})] == ["工作经历条数"]


def test_ncr_asks_where_have_you_worked():
    # NCR Atleos: the parser's two extra jobs stayed and every date went into the row before its own
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import _ENTRIES_JS
    from jobagent.apply.audit import missing_entries
    month = '<div data-automation-id="formField-{0}"><label>{1}</label><div data-automation-id="dateInputWrapper"><input data-automation-id="dateSectionMonth-input"><input data-automation-id="dateSectionYear-input"></div></div>'
    job = '<div><h4>Where have you worked? {0}</h4><label for="c{0}">Company</label><input id="c{0}">' + month.format("startDate", "From") + '<button type="button">Delete</button></div>'
    html = '<form id="f"><h3>Where have you worked?</h3>' + job.format(1) + job.format(2) + """<button type="button">Add Another</button>
      <h3>Schools Attended</h3><div><h4>Schools Attended 1</h4><label for="s">School or University</label><input id="s"><button type="button">Delete</button></div>
      <button type="button">Add Another</button><h3>Fluent Languages</h3><label for="q">Which schools attended your last event?</label><input id="q"></form>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        labels = sorted(f["label"] for f in forms.snapshot(page, "#f").fields)
        assert labels == ["Education 1 — School or University", "Which schools attended your last event?", "Work Experience 1 — Company", "Work Experience 1 — From",
                          "Work Experience 2 — Company", "Work Experience 2 — From"]
        assert page.evaluate(_ENTRIES_JS, None) == {"work": 2, "edu": 1}
        b.close()
    text = "Where have you worked?\nWhere have you worked? 1\nCompany\nAcme\nSchools Attended\nSchools Attended 1\nSchool or University\nState University\n"
    assert [p.field for p in missing_entries(text, {"work": 2, "edu": 2})] == ["教育经历条数", "工作经历条数"]


def test_lever_location_is_picked_from_its_suggestions():
    # Lever keeps only a picked suggestion (hidden selectedLocation); typed text alone failed five times
    from playwright.sync_api import sync_playwright
    from jobagent.apply.adapters import pick_lever_location
    html = """<input id="location-input" name="location" required><input type="hidden" id="selected-location" value="">
      <div class="dropdown-results"></div>
      <script>
        const box = document.getElementById('location-input'), res = document.querySelector('.dropdown-results');
        box.addEventListener('input', () => {
          res.innerHTML = box.value.length > 3 ? '<div class="dropdown-location">Chicago, IL, USA</div>' : '';
          const hit = res.querySelector('.dropdown-location');
          if (hit) hit.onclick = () => { box.value = hit.innerText;
            document.getElementById('selected-location').value = '{"name":"Chicago, IL, USA"}'; res.innerHTML = ''; };
        });
      </script>"""
    profile = {"contact": {"address": {"city": "Chicago", "state": "Illinois"}}}
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        page.fill("#location-input", "Chicago, Illinois, United States")   # what the planner typed
        assert pick_lever_location(page, profile) is True
        assert page.input_value("#location-input") == "Chicago, IL, USA"
        assert pick_lever_location(page, profile) is False                  # already picked: left alone
        b.close()

def test_listed_countries_and_visa_status_rules():
    from jobagent.apply.answers import _deterministic
    hp = ("In order to comply with the U.S. Export Control regulations ... Please indicate if you are a citizen or permanent "
          "resident of ONE OR MORE of the countries listed below, by answering 'yes'. The countries are: Armenia, China "
          "(People's Republic of China), Cuba, Iran.")
    f = {"id": "x", "kind": "select", "label": hp, "options": ["Select One", "Yes", "No"], "value": ""}
    assert _deterministic(f, config.profile(), ROW).value == "Yes"
    f = {"id": "x", "kind": "combobox", "label": hp, "options": [], "value": "No"}   # pre-filled: options not read
    assert _deterministic(f, config.profile(), ROW).value == "Yes"
    f = {"id": "v", "kind": "select", "label": "Please indicate your current US employment visa status",
         "options": ["Select One", "F-1 OPT", "F-1 CPT", "F-1 Student", "H-1B"], "value": ""}
    assert _deterministic(f, config.profile(), ROW).value == "F-1 Student"
    f["options"] = ["Not Applicable (I am a US Citizen/Lawful Permanent Resident)", "F-1 OPT", "F-1 CPT", "H-1B"]
    assert _deterministic(f, config.profile(), ROW).value == "F-1 CPT"  # An employer: no plain F-1 → CPT (the user)
    f["options"] = ["F-1 OPT", "H-1B"]
    assert _deterministic(f, config.profile(), ROW) is None   # neither: the planner decides


def test_parser_junk_in_address_line_2_is_cleared():
    from jobagent.apply.answers import _deterministic
    it = _deterministic({"id": "a", "kind": "text", "label": "Address Line 2", "value": "0705"}, config.profile(), ROW)
    assert it.value == "" and it.basis == "clear"


def test_prefilled_workday_dropdown_keeps_its_question():
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    html = """<form id="f"><div><label id="q">Please indicate your current US employment visa status</label>
      <div><button type="button" aria-haspopup="listbox" aria-label="F-1 OPT Required">F-1 OPT</button></div></div>
      <div><label id="q2">Are you 18 or older?</label>
      <div><button type="button" aria-haspopup="listbox" aria-label="Select One Required">Select One</button></div></div></form>"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        labels = [f["label"] for f in forms.snapshot(page, "#f").fields]
        assert labels == ["Please indicate your current US employment visa status", "Are you 18 or older?"]
        b.close()


def test_closest_major_is_not_a_problem():
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"ok": False, "problems": [
                {"item": None, "field": "Field of Study #1", "shown": "Computer Science and Mathematics",
                 "expected": "Computer Science", "fix": "Computer Science"},
                {"item": None, "field": "Field of Study #2", "shown": "Mechanical Engineering",
                 "expected": "Artificial Intelligence", "fix": "Artificial Intelligence"}]}
    seen = [{"label": "Field of Study", "kind": "combobox", "nth": 0, "value": "Computer Science and Mathematics"},
            {"label": "Field of Study", "kind": "combobox", "nth": 1, "value": "Mechanical Engineering"}]
    got = audit.judge(FakeLLM(), config.profile(), ROW, [], "Review", [], seen)
    assert [(p.nth, p.fix) for p in got] == [(1, "Artificial Intelligence")]   # only the really wrong one


def test_degree_of_another_field_is_replaced():
    from jobagent.apply.answers import _education_by_school
    opts = ["Select One", "Associate of Arts (AA)", "Bachelor of Arts (BA)", "Bachelor of Science (BS)",
            "Master of Arts (MA)", "Master of Science (MS)", "MBA"]
    fields = [  # An employer: the B.Eng. stayed "Bachelor of Arts (BA)" because it is a bachelor's
        {"id": "s1", "kind": "combobox", "label": "Education 1 — School or University", "value": "University of Toronto"},
        {"id": "d1", "kind": "combobox", "label": "Education 1 — Degree", "value": "Bachelor of Arts (BA)", "options": opts},
        {"id": "s2", "kind": "combobox", "label": "Education 2 — School or University", "value": "University of Michigan"},
        {"id": "d2", "kind": "combobox", "label": "Education 2 — Degree", "value": "MBA", "options": opts},
    ]
    got = {k: v.value for k, v in _education_by_school(fields, {"resume": "AIE"}).items()}
    assert got == {"d1": "Bachelor of Science (BS)", "d2": "Master of Science (MS)"}
    expedia = ["Select One", "Associates", "Bachelors", "MBA", "Masters", "PhD"]
    fields = [fields[2], {**fields[3], "value": "MBA", "options": expedia}]
    assert _education_by_school(fields, {"resume": "AIE"})["d2"].value == "Masters"   # not MBA again


def test_synonyms_inside_longer_options():
    from jobagent.apply.forms import best_option
    assert best_option("Mobile", ["Select One", "Personal Cell", "Personal Landline"]) == "Personal Cell"  # An employer
    assert best_option("United States", ["Canada", "Other", "USA"]) == "USA"  # An employer
    assert best_option("United States of America", ["Canada", "United States", "Other"]) == "United States"
    # Fluor: the list had only got this far, and the applicant came from Latin America
    for w in ("United States", "United States of America", "USA"):
        for o in ("Lat. America Other", "N. America Other", "South America", "American Samoa", "US Virgin Islands", "Outside US"):
            assert best_option(w, ["Canada", o]) is None, (w, o)
    assert best_option("United States", ["Lat. America Other", "America (US)"]) == "America (US)"
    for o in ("America (U.S.)", "U.S. of America", "The U.S.", "USA (North America)", "North America - US", "US - Central"):  # its "s" is no South
        assert best_option("United States", ["Canada", "Latin America & Caribbean", o]) == o, o
    assert best_option("United States", ["Canada", "America Latina"]) is None


def test_what_a_correction_empties_is_filled_again():
    """Fluor: the last check put the country right, the state went with it, and the finished form was given up."""
    from jobagent.apply.runner import _final_audit
    html = """<form id="f"><label for="c">Country</label><select id="c" required><option></option><option>Lat. America Other</option><option>United States</option></select>
      <label for="s">State / Province *</label><select id="s" required><option></option></select>
      <label for="t">Suffix *</label><input id="t" required value="x"></form><script>
      var of = { 'Lat. America Other': ['Other Lat. America States'], 'United States': ['Illinois', 'Missouri'] };
      c.onchange = () => { s.innerHTML = '<option></option>' + (of[c.value] || []).map((x) => `<option>${x}</option>`).join(''); if (window.also) t.value = ''; };
      c.value = 'Lat. America Other'; c.onchange(); s.selectedIndex = 1;</script>"""
    judge = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": True, "problems": []})
    with sync_playwright() as p:
        b = p.chromium.launch()
        page, adapter = b.new_page(), Adapter()
        adapter.root = "#f"
        new = lambda: SimpleNamespace(llm=judge, profile=config.profile(), row=ROW, corrections={}, audit_rounds=0, audit_settled={}, resume_pdf=None)  # noqa: E731
        qa = [{"label": "Country", "kind": "select", "value": "United States", "nth": 0}, {"label": "State / Province", "kind": "select", "value": "Missouri", "nth": 0}]
        page.set_content(html)
        checked = _final_audit(page, adapter, new(), qa, lambda tag: None)
        assert (page.evaluate("[c.value, s.value]"), checked[("select", "State / Province", 0)]) == (["United States", "Missouri"], "Missouri")
        page.set_content(html)  # nothing is made up for a box that no answer was meant for
        page.evaluate("window.also = true")
        with pytest.raises(Failed, match="这些必填项没填上：Suffix"):
            _final_audit(page, adapter, new(), qa, lambda tag: None)
        page.set_content(html)  # and one that was empty before any correction still stops the form
        page.evaluate("window.also = false; c.value = 'United States'; c.onchange()")
        with pytest.raises(Failed, match="这些必填项没填上：State"):
            _final_audit(page, adapter, new(), qa, lambda tag: None)
        b.close()


def _corrected(qa, more="", corrections=None):
    """The country is put right by the last check; what stands in the state and in a box that came up with it afterwards."""
    from jobagent.apply.runner import _final_audit
    html = """<form id="f"><label for="c">Country</label><select id="c" required><option></option><option>Lat. America Other</option><option>United States</option></select>
      <label for="s">State *</label><select id="s" required><option></option></select><div id="more"></div></form><script>
      var of = { 'Lat. America Other': ['Other Lat. America States'], 'United States': ['Illinois', 'Missouri'] };
      c.onchange = () => { s.innerHTML = '<option></option>' + (of[c.value] || []).map((x) => `<option>${x}</option>`).join(''); more.innerHTML = window.asks || ''; };
      c.value = 'Lat. America Other'; c.onchange(); s.selectedIndex = 1;</script>"""
    judge = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": True, "problems": []})
    with sync_playwright() as p:
        b = p.chromium.launch()
        page, adapter, why = b.new_page(), Adapter(), ""
        adapter.root = "#f"
        page.set_content(html)
        page.evaluate("(h) => { window.asks = h; }", more)
        ctx = SimpleNamespace(llm=judge, profile=config.profile(), row=ROW, corrections=corrections or {}, audit_rounds=0, audit_settled={}, resume_pdf=None)
        try:
            _final_audit(page, adapter, ctx, [{"label": "Country", "kind": "select", "value": "United States", "nth": 0}, *qa], lambda tag: None)
        except Failed as e:
            why = str(e)
        out = page.evaluate("[s.value, ...[...document.querySelectorAll('#more input')].map((x) => x.value)]")
        b.close()
    return out, why


def test_only_the_last_word_on_a_question_is_put_back():
    state = lambda v, **kw: {"label": "State", "kind": "select", "value": v, "nth": 0, **kw}  # noqa: E731
    assert _corrected([state("Illinois"), state("Missouri")]) == (["Missouri"], "")
    assert _corrected([state("Illinois")], corrections={("state", 0): "Missouri"}) == (["Missouri"], "")  # the check's own earlier correction
    assert _corrected([state("Illinois"), state("Missouri", error="选不中")]) == ([""], "这些必填项没填上：State")


def test_a_box_that_has_only_just_come_up_gets_nothing_put_back():
    state = {"label": "State", "kind": "select", "value": "Missouri", "nth": 0}
    city = lambda v: {"label": "City", "kind": "text", "value": v, "nth": 0, "error": None}  # noqa: E731
    for said in ("Saint Louis", "（网页上已经没有这一格，没填）"):  # the applicant's own city from page 1; our own note on a box that went away
        assert _corrected([city(said), state], "<label>City *<input required></label>") == (["Missouri", ""], "这些必填项没填上：City")


def test_judge_leaves_the_profile_gender_alone():
    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"ok": False, "problems": [{"item": 0, "field": "How would you describe your gender identity?",
                                               "shown": "Man", "expected": "I don't wish to answer", "fix": None}]}
    f = {"id": "g", "kind": "select", "label": "How would you describe your gender identity?", "value": "Man",
         "options": ["Man", "Woman", "I don't wish to answer"]}
    assert audit.judge(FakeLLM(), config.profile(), ROW, [f], "", []) == []  # An employer


def test_judge_retries_a_cut_off_reply():
    calls = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("LLM 没有返回合法 JSON：'{\"'")
            return {"ok": True, "problems": []}
    assert audit.judge(FakeLLM(), config.profile(), ROW, [], "", []) == [] and len(calls) == 2  # An employer


def test_degree_prefers_the_general_option_of_the_field():
    from jobagent.apply.answers import _education_by_school, _degree_fit
    kla = ["Select One", "Bachelors of Arts or Science (Bachelors)", "Masters of Technology (Masters)",
           "Masters of Arts or Science or Business Administration (Masters)", "Doctorate (PhD)"]
    fields = [{"id": "s2", "kind": "combobox", "label": "Education 2 — School or University", "value": "The University of Michigan"},
              {"id": "d2", "kind": "combobox", "label": "Education 2 — Degree", "value": "Masters of Technology (Masters)",
               "options": kla}]
    got = _education_by_school(fields, {"resume": "AIE"})  # The review kept the parsed M.Tech.
    assert got["d2"].value == "Masters of Arts or Science or Business Administration (Masters)"
    assert _degree_fit("MASTER - IN PROGRESS", "master") == 3 and _degree_fit("Master of Science in Medicine or Surgery", "master") == 0
    assert _degree_fit("Bachelor of Arts (BA)", "bachelor") == 0 and _degree_fit("B.S.", "bachelor") == 3


def test_degree_lists_with_bracketed_abbreviations_and_general_options():
    from jobagent.apply.forms import best_option
    reg = ["Select One", "Certificate: Diploma (Japan)", "High School (HS)", "Associate of Arts (A.A.)",
           "Bachelor of Science (B.S.)", "Bachelor of Arts (B.A.)", "Master of Business Administration (MBA)",
           "Master of Science (M.S.)", "Master of Health Administration (MHA)"]  # An employer
    assert best_option("Bachelor's degree", reg) == "Bachelor of Science (B.S.)"
    assert best_option("Bachelor of Engineering", reg) == "Bachelor of Science (B.S.)"
    jj = ["Select One", "Chartered Management Accountant", "MD", "Masters Degree or Equivalent",
          "Master of Science in Medicine or Surgery (MSc, MS, MSurg)", "University/Bachelors Degree or Equivalent"]
    assert best_option("Bachelor's degree", jj) == "University/Bachelors Degree or Equivalent"   # J&J C&SP
    assert best_option("Master's Degree", jj) == "Masters Degree or Equivalent"
    assert best_option("Master of Science", jj) == "Masters Degree or Equivalent"   # never the medicine one


def test_same_level_degree_complaint_goes_back_only_for_a_closer_option():
    """A trip back to correct a degree twice lost the other education entry: only take it when the fix is closer."""
    def judge(shown, fix):
        llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
            {"item": 0, "field": "Education 2 — Degree", "shown": shown, "expected": fix, "fix": fix}]})
        item = {"kind": "select", "label": "Education 2 — Degree", "value": shown, "options": [], "nth": 0}
        return [p.fix for p in audit.judge(llm, config.profile(), ROW, [item], "", [])]
    assert judge("BTECH", "Bachelors") == []  # no better: keep
    assert judge("Bachelor of Science (B.S.)", "Bachelor of Engineering — the exact option is not offered") == []
    assert judge("BS", "BE") == ["BE"]                                         # the B.Eng. itself: correct it
    assert judge("Masters", "Bachelors") == ["Bachelors"]                      # wrong level: correct it


def test_an_answer_that_did_not_save_is_entered_again_but_a_disagreement_is_not():
    """HP: the planned salary "30" showed "No Response" on the review page: re-enter it. A judge that wants a different
    answer to an application question still stops the job."""
    def judge(shown, fix, planned):
        llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
            {"item": None, "field": "What is your minimum annual salary requirement?", "shown": shown,
             "expected": fix, "fix": fix}]})
        seen = [{"label": "What is your minimum annual salary requirement?", "kind": "textarea", "nth": 0, "value": planned}]
        return [p.fix for p in audit.judge(llm, config.profile(), ROW, [], "Review", [], seen)]
    assert judge("No Response", "30", "30") == ["30"]
    assert judge("25", "30", "25") == [None]
    assert judge("No Response", "40", "30") == [None]


def test_major_the_list_does_not_offer_is_not_a_problem():
    """Greenhouse: Discipline lists no "Artificial Intelligence"; "Computer Science" is the closest pick,
    so the judge asking for the missing option must not stop the job. A major the list does offer is still corrected."""
    def judge(options, fix):
        llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
            {"item": 0, "field": "Education 2 — Discipline", "shown": "Computer Science", "expected": fix, "fix": fix}]})
        item = {"kind": "select", "label": "Education 2 — Discipline", "value": "Computer Science", "options": options, "nth": 0}
        return [p.fix for p in audit.judge(llm, config.profile(), ROW, [item], "", [])]
    assert judge(["Computer Science", "Engineering", "Mathematics"], "Artificial Intelligence") == []
    assert judge(["Computer Science", "Artificial Intelligence", "Engineering"], "Artificial Intelligence") == ["Artificial Intelligence"]


def test_empty_optional_section_is_not_a_problem():
    """An employer: the judge wanted the GitHub link in an empty optional Websites section."""
    llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
        {"item": None, "field": "Websites", "shown": "No Response", "expected": "https://github.com/x", "fix": "https://github.com/x"}]})
    assert audit.judge(llm, config.profile(), ROW, [], "Review", [], [{"label": "Websites", "kind": "text", "nth": 0, "value": ""}]) == []
    # Trinity's Workday skills box, left empty on purpose
    llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
        {"item": None, "field": "Type to Add Skills", "shown": "No Response", "expected": "AI & ML: PyTorch", "fix": None}]})
    seen = [{"label": "Type to Add Skills", "kind": "combobox", "nth": 0, "value": ""}]
    assert audit.judge(llm, config.profile(), ROW, [], "Review", [], seen) == []


def test_computing_major_correction_does_not_send_the_agent_back():
    llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"ok": False, "problems": [
        {"item": None, "field": "Field of Study", "shown": "Computer Science", "expected": "Artificial Intelligence",
         "fix": "Artificial Intelligence"}]})
    seen = [{"label": "Field of Study", "kind": "combobox", "nth": 0, "value": "Computer Science"}]  # the fill's own pick
    assert audit.judge(llm, config.profile(), ROW, [], "Review", [], seen) == []


def test_unoffered_major_keeps_the_current_pick_on_this_page(monkeypatch):
    """An employer (Greenhouse): the judge asked for "Artificial Intelligence", the Discipline list has none, and the
    closest pick "Computer Science" was already there: settled, not failed. A blank major or another field still fails."""
    from jobagent.apply import forms
    monkeypatch.setattr(forms, "fill_field", lambda page, f, v, cb: "下拉框里找不到 'Artificial Intelligence'（看到的选项：无）")
    page = SimpleNamespace(keyboard=SimpleNamespace(press=lambda k: None), wait_for_timeout=lambda ms: None, evaluate=lambda js: True)
    items = [{"label": "Discipline", "kind": "combobox", "value": "Computer Science"},
             {"label": "Discipline", "kind": "combobox", "value": ""},
             {"label": "Degree", "kind": "combobox", "value": "Bachelor's Degree"}]
    p = lambda i, shown: audit.Problem("Discipline" if i < 2 else "Degree", shown, "AI", "Artificial Intelligence", i)  # noqa: E731
    settled: dict = {}
    assert audit.fix_here(page, items, [p(0, "Computer Science")], settled)
    assert settled == {("discipline", "Computer Science"): True}
    assert not audit.fix_here(page, items, [p(1, "(blank)")], {})
    assert not audit.fix_here(page, items, [p(2, "Bachelor's Degree")], {})


def test_broader_majors_for_fields_lists_leave_out():
    from jobagent.apply.forms import broader_majors
    assert broader_majors("Artificial Intelligence")[0] == "Computer Science"
    assert broader_majors("B.Eng. in Artificial Intelligence")[0] == "Computer Science"
    assert broader_majors("Data Science")[0] == "Data Science"
    assert broader_majors("Mechanical Engineering") == []


def test_highest_completed_degree_is_not_the_one_in_progress():
    """An employer: "Highest Degree … you have completed?" went out as the M.S. still in progress."""
    profile = config.profile()
    opts = ["High School", "Bachelor's Degree (ex: BA, BS)", "Master's Degree (ex. MA, MS, ME'd)", "Doctorate"]
    q = "What is the Highest Degree or Level of Education you have completed?"
    [p] = audit.rule_problems([_f(0, "select", q, "Master's Degree (ex. MA, MS, ME'd)", options=opts)], profile, ROW)
    assert p.fix == "Bachelor's Degree (ex: BA, BS)"
    assert audit.rule_problems([_f(0, "select", q, "Bachelor's Degree (ex: BA, BS)", options=opts)], profile, ROW) == []
    assert audit.rule_problems([_f(0, "combobox", "What is the highest degree you have achieved?", "Masters Degree")],
                               profile, ROW)[0].fix == "Bachelor's degree"
    for ok in ("What is the highest level of education you are pursuing or have completed?", "Highest level of education",
               "Degree Status - Please identify your highest degree received or the highest degree currently in progress.",
               "What degree are you currently pursuing or what is your highest earned degree?"):  # An employer
        assert audit.rule_problems([_f(0, "select", ok, "Master's Degree (ex. MA, MS, ME'd)", options=opts)], profile, ROW) == []


@pytest.mark.parametrize("shown", ["-- No answer --", "No answer"])
def test_selected_placeholder_option_reads_as_empty(shown):
    # Zotec (JazzHR): "-- No answer --" is selected and has a value; "No" in it passed for the answer No. IRC's has no dashes
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    html = """<form id="f"><label for="q">Will you now or in the future require visa sponsorship?</label>
      <select id="q" required><option value="x" selected>SHOWN</option><option value="1">Yes</option>
      <option value="2">No</option></select></form>""".replace("SHOWN", shown)
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        f = forms.snapshot(page, "#f").fields[0]
        assert f["value"] == "" and f["options"] == ["Yes", "No"] and forms.is_empty(f)
        b.close()


def test_visible_recaptcha_checkbox_is_a_captcha_but_the_invisible_badge_is_not():
    # Zotec (JazzHR): a required "I'm not a robot" box; the run filled the form, clicked Submit and got "Please verify."
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    frame = '<iframe src="data:text/html,recaptcha/api2/anchor?k=x&size={size}" style="width:304px;height:{h}px"></iframe>'
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content("<form id='f'><input id='a'>" + frame.format(size="normal", h=78) + "</form>")
        assert forms.snapshot(page, "#f").captcha is True
        page.set_content("<form id='f'><input id='a'>" + frame.format(size="invisible", h=60) + "</form>")
        assert forms.snapshot(page, "#f").captcha is False
        b.close()


def test_a_degree_you_are_enrolled_in_answers_completed_or_enrolled():
    """An employer: the right answer, the M.S., was stopped as "should be Bachelor's"."""
    from jobagent.apply import audit
    assert not audit._HIGHEST_DONE.search("please select the highest level of education you have completed or are currently enrolled in")
    assert audit._HIGHEST_DONE.search("highest level of education you have completed")


WD_ENTRIES = """<form id="f"><h2>My Experience</h2>%s</form>"""


@pytest.mark.parametrize("name, works, kept", [("workday", True, ["BS", "MS"]), ("workday", False, None), ("greenhouse", True, ["BS"])])
def test_the_other_school_is_picked_again_too(name, works, kept):
    """Workday keeps only the entries that were changed on a visit."""
    from types import SimpleNamespace
    from jobagent.apply import runner
    entry = lambda n, own: (f'<div role="group" aria-labelledby="h{n}"><h4 id="h{n}">Education {n}</h4><label for="d{n}">Degree</label><select id="d{n}" onchange="this.dataset.changed=1">'  # noqa: E731
                            + "".join(f"<option{' selected' if o == own else ''}>{o}</option>" for o in ("Select One", "BA", "BS", "MS")) + "</select></div>")
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(WD_ENTRIES % (entry(1, "MS") + entry(2, "BS")))
        if not works:  # it doesn't take its own degree back
            page.evaluate("d1.addEventListener('change', () => { d1.value = 'BA'; })")
        page.select_option("#d2", "BS"), page.evaluate("d2.dataset.changed = 1")
        a = SimpleNamespace(name=name, root=None, relevant=lambda f: True)
        ok = runner._touch_other_entries(page, a, [("Education 2 — Degree", 0, "BS")]) if name == "workday" else True
        assert ok is works
        if works and name == "workday":  # a major doesn't say whose it is: then every school is picked again
            page.evaluate("document.querySelectorAll('select').forEach(s => delete s.dataset.changed)")
            assert runner._touch_other_entries(page, a, [("Field of Study", 1, "Mathematics")])
        if works:
            left = page.evaluate("[...document.querySelectorAll('select')].filter(s => s.dataset.changed).map(s => s.value).sort()")
            assert left == kept
        b.close()


def test_a_correction_elsewhere_leaves_the_schools_alone():
    from types import SimpleNamespace
    from jobagent.apply import runner
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(WD_ENTRIES % '<div role="group" aria-labelledby="h1"><h4 id="h1">Education 1</h4><label for="d1">Degree</label><select id="d1" onchange="this.dataset.changed=1"><option>BS<option>MS</select></div>')
        assert runner._touch_other_entries(page, SimpleNamespace(root=None, relevant=lambda f: True), [("Work Experience 1 — Job Title", 0, "Intern")])
        assert not page.evaluate("d1.dataset.changed")
        b.close()


def test_a_science_degree_is_not_commerce():
    from jobagent.apply.forms import best_option
    have = ["AA", "BA", "BBA", "BS", "Bachelor of Commerce", "MA", "MS", "PhD"]
    assert best_option("Bachelor of Science", have) == "BS" and best_option("Bachelors of Science", ["Bachelor of Science", "Bachelor of Commerce"]) == "Bachelor of Science"


def test_text_message_consent_is_no_part_of_another_question():
    """"I have a preferred name" and "SMS Opt-in" were read as one required question called "My Information"."""
    from jobagent.apply import forms
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content("""<form><h2>My Information</h2><p>* Indicates a required field</p><label for=a>I have a preferred name</label><input id=a name=preferredCheck type=checkbox>
          <div><label for=s>SMS Opt-in</label><div><input id=s type=checkbox data-automation-id=phone-sms-opt-in></div></div></form>""")
        got = [(f["kind"], f["label"], f["required"]) for f in forms.snapshot(page, None).fields]
        assert [k for k, _, _ in got] == ["checkbox_single"] * 2 and "SMS Opt-in" in got[1][1] and not got[1][2]
        b.close()
