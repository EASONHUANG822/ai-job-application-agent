"""A question that went wrong in one pass over a form and right in the next. Local page, fictional answers, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import answers, forms, runner
from jobagent.apply.adapters import Failed, Lever

PAGE = "<form><div id=box><label for=r>Result*</label><input id=r required></div><label for=c>City*</label><input id=c required></form>"


@pytest.fixture
def step(monkeypatch, tmp_path):
    """`run(tries, redrawn)`: what each attempt at Result returns; after the first pass the site draws the box anew, showing `redrawn`."""
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(PAGE)

        def run(tries, redrawn="", right="Graduated", becomes="<input id=r required>", before=()):
            tries, qa, real, planned = list(tries), list(before), forms.fill_field, []

            def plan(todo, *a):
                planned.append([f["label"] for f in todo])
                items = [answers.Item(f, right if f["label"] == "Result" else "Springfield", "fact") for f in todo]
                return answers.Plan(items=[i for i in items if i.field.get("value") != i.value], kept=[i for i in items if i.field.get("value") == i.value])

            def fill(page, f, value, resolve):
                if f["label"] == "City":  # the last box of the pass: then the site draws the other one anew
                    err = real(page, f, value, resolve)
                    if len(planned) == 1:
                        page.evaluate("([v, kind]) => { const d = document.createElement('div'); d.innerHTML = '<label for=r>Result*</label>' + kind; box.replaceWith(d); d.id = 'box'; r.value = v; }", [redrawn, becomes])
                    return err
                return (tries.pop(0) if tries else None) or real(page, f, value, resolve)
            monkeypatch.setattr(answers, "plan", plan)
            monkeypatch.setattr(forms, "fill_field", fill)
            ctx = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={}, qa=[])
            try:
                runner._fill_step(page, Lever(), forms.snapshot(page), {}, ctx, tmp_path / "r.pdf", qa)
            finally:
                run.qa, run.planned, run.shown = qa, planned, page.locator("#r").input_value()
            return qa
        yield run
        b.close()


def test_wrong_first_and_right_in_the_next_pass_is_no_error(step):
    qa = step(["not in the list"] * 2)
    assert step.shown == "Graduated" and not [q for q in qa if q["error"]] and step.planned[1] == ["Result"]


def test_wrong_every_time_stops_the_job_and_is_said_once(step):
    with pytest.raises(Failed) as e:
        step(["not in the list"] * 9)
    assert str(e.value).count("Result") == 1 and [q for q in step.qa if q["error"]]


def test_the_site_s_own_guess_does_not_clear_the_error(step):
    with pytest.raises(Failed, match="Result"):
        step(["not in the list"] * 9, redrawn="Did Not Complete")
    assert step.planned[1] == ["Result"], "looked at again, although it shows something"


def test_what_the_site_shows_is_right_after_all(step):
    qa = step(["not in the list"] * 2, redrawn="Graduated")
    assert not [q for q in qa if q["error"]] and step.shown == "Graduated"


LIST = "<select id=r required><option value=''></option><option>Graduated</option><option>Did Not Complete</option></select>"


def test_answered_after_the_box_became_another_kind_is_no_error(step):
    """The ethnicity list was read before the site's script had made its own box of it."""
    qa = step(["not in the list"] * 2, becomes=LIST)
    assert step.shown == "Graduated" and not [q for q in qa if q["error"]]


def test_a_box_of_another_kind_that_stays_wrong_still_stops_the_job(step):
    with pytest.raises(Failed, match="Result"):
        step(["not in the list"] * 9, becomes=LIST)


def test_the_site_s_own_guess_in_a_box_of_another_kind_does_not_clear_the_error(step):
    with pytest.raises(Failed, match="Result"):
        step(["not in the list"] * 9, redrawn="Did Not Complete", becomes=LIST)


def test_what_an_earlier_page_was_given_clears_nothing_here(step):
    before = {"label": "Result", "kind": "select", "value": "Graduated", "basis": "fact", "error": None, "nth": 0}
    with pytest.raises(Failed, match="Result"):
        step(["not in the list"] * 9, redrawn="Did Not Complete", becomes=LIST, before=[before])
    assert step.qa[0]["value"] == "Graduated"


CHAIN = """<form id=form></form><script>
let made = 0;
function ask(n) {
  if (n > LAST || made >= n) return;
  made = n;
  const d = document.createElement('div');
  d.innerHTML = `<label for=q${n}>Company ${n}*</label><input id=q${n} required>`;
  form.append(d);
  d.querySelector('input').addEventListener('input', () => setTimeout(() => ask(n + 1), 50));
}
ask(1);
</script>"""


@pytest.mark.parametrize("last,filled", [(6, 6), (40, 8)])
def test_one_question_after_the_other_is_followed_to_the_end(monkeypatch, tmp_path, last, filled):
    """"Add another company? Yes" brings up the next one, five deep; after the third pass the rest stayed empty.
    A form that never stops asking doesn't keep the program."""
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    monkeypatch.setattr(answers, "plan", lambda todo, *a: answers.Plan(items=[answers.Item(f, "Acme", "fact") for f in todo], kept=[]))
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        page.set_content(CHAIN.replace("LAST", str(last)))
        ctx, qa = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={}, qa=[]), []
        runner._fill_step(page, Lever(), forms.snapshot(page), {}, ctx, tmp_path / "r.pdf", qa)
        assert [page.locator(f"#q{n}").input_value() for n in range(1, filled + 1)] == ["Acme"] * filled
        assert [q["label"] for q in qa] == [f"Company {n}" for n in range(1, filled + 1)]


def _asked(monkeypatch, tmp_path, page, new, cache=None):
    """What the LLM is told about the `new` boxes of `page`: {label: what stands right above it}."""
    import json

    from jobagent import config
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    monkeypatch.setattr(answers, "_shared_get", lambda k: None)
    monkeypatch.setattr(answers, "_shared_put", lambda *a: None)
    told = {}

    class LLM:
        def json_chat(self, system, user, **kw):
            told.update({d["id"]: d for d in json.loads(user[user.index("Form fields:\n") + len("Form fields:\n"):])})
            return {"answers": {i: {"value": "2026", "basis": "resume"} for i in told}}
    row = {"company": "Melotech", "title": "Intern", "resume": "SDE", "ats": "ashby", "id": "x", "url": "https://x"}
    answers.plan([f for f in page if f["id"] in new], LLM(), config.profile(), row, tmp_path / "r.pdf", {} if cache is None else cache, page=page)
    return {told[i]["label"]: [(x["question"], x["answer"]) for x in told[i].get("boxes_right_above_this_one_on_the_form", [])] for i in told}


def _box(i, label, value="", kind="text", **kw):
    return {"id": i, "kind": kind, "label": label, "value": value, "options": ["Yes", "No"] if kind == "buttons" else [], "required": True, "nth": 0, **kw}


def test_a_bare_box_of_a_later_round_is_shown_with_what_stands_above_it(monkeypatch, tmp_path):
    """"End year" came up under the internship; asked alone it got the year of graduation."""
    job = [_box("c", "Most recent company", "Initech"), _box("r", "Role", "Data Product Intern"), _box("s", "Start year", "2026", "number", nth=1), _box("w", "Do you still work here?", "No", "buttons")]
    school = [_box("u", "University (second degree)", ""), _box("d", "Degree (second degree)", "")]
    page = [_box("g", "Expected graduation year", "2027", "number"), *school, *job, _box("e", "End year", "", "number"), _box("m", "Add another company?", "Yes", "buttons")]
    above = [("Most recent company", "Initech"), ("Role", "Data Product Intern"), ("Start year", "2026"), ("Do you still work here?", "No")]
    assert _asked(monkeypatch, tmp_path, page, {"u", "d", "e"})["End year"] == above
    # all asked together: they stand above each other in the list already
    assert _asked(monkeypatch, tmp_path, [{**f, "value": ""} for f in page], {f["id"] for f in page})["End year"] == []
    # a question that says itself what it is about needs no more
    assert _asked(monkeypatch, tmp_path, [*job, _box("q", "Which year do you expect to finish your current degree?")], {"q"}) == {"Which year do you expect to finish your current degree?": []}


def test_the_kept_answer_of_a_bare_date_goes_with_what_stands_above_it(monkeypatch, tmp_path):
    cache = {}
    first = [_box("c", "Company", "Initech"), _box("e", "End year", "", "number")]
    assert _asked(monkeypatch, tmp_path, first, {"e"}, cache) and _asked(monkeypatch, tmp_path, first, {"e"}, cache) == {}
    assert _asked(monkeypatch, tmp_path, [_box("c", "School", "Springfield College"), first[1]], {"e"}, cache) == {"End year": [("School", "Springfield College")]}
