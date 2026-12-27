"""The site reads the uploaded resume and types over the form when it is done. Fictional
applicant, local page, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import adapters, answers, forms, runner
from jobagent.apply.adapters import Failed, Lever

FORM = """<form><label>Resume/CV*<input type=file id=r></label><span id=busy style="display:none">Analyzing resume...</span>
<span id=ok style="display:none">Success!</span><label>Email*<input id=e required></label><label>Phone<input id=p></label></form>
<script>r.onchange = () => { busy.style.display = 'inline'; setTimeout(() => { busy.style.display = 'none'; ok.style.display = 'inline';
  setTimeout(() => { e.value = 'alex@school.example'; }, 300); }, %d); }</script>"""


@pytest.fixture
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


@pytest.fixture
def resume(tmp_path, monkeypatch):
    path = tmp_path / "Resume_Alex.pdf"
    path.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: path)
    return path


def test_nothing_is_typed_until_the_resume_has_been_read(page, resume, monkeypatch):
    page.set_content(FORM % 6000)
    values = {"file": "resume", "text": "alex@example.test"}

    def plan(todo, *a):
        items = [answers.Item(f, values[f["kind"]], "fact") for f in todo if f["label"] != "Phone"]
        return SimpleNamespace(items=items, unknown=[], conflicts=[], kept=[], open_ended=[], cover_letter_required=False)
    monkeypatch.setattr(answers, "plan", plan)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    ctx = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, audit_fixes={}, resume_pdf=resume, row={}, qa=[])
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    runner._fill_step(page, Lever(), forms.snapshot(page), {}, ctx, resume, [])
    page.wait_for_timeout(1000)
    assert page.locator("#ok").is_visible() and page.locator("#e").input_value() == "alex@example.test"


def test_a_resume_read_after_the_check_is_noticed(page, resume):
    page.set_content(FORM % 3000)
    page.locator("#e").fill("alex@example.test")
    ctx, shots = SimpleNamespace(resume_pdf=None), []
    checked = runner._filled(page, Lever(), ctx)
    page.locator("#r").set_input_files(str(resume))
    runner._still_filled(page, Lever(), ctx, {k: v for k, v in checked.items() if k[0] != "file"}, shots.append)  # nothing changed yet
    page.wait_for_timeout(4000)
    with pytest.raises(Failed, match="自己改了这几格.*Email"):
        runner._still_filled(page, Lever(), ctx, checked, shots.append)
    assert shots == ["before-submit"]


def test_it_does_not_wait_forever_nor_for_other_words(page, resume, monkeypatch):
    monkeypatch.setattr(adapters, "RESUME_READ_SECONDS", 1)
    page.set_content(FORM % 60000)
    page.locator("#r").set_input_files(str(resume))
    with pytest.raises(Failed, match="解析简历超过"):
        Lever().resume_read(page)
    page.set_content("<p>Processing resume data is part of this internship, from day one to the end of the summer.</p><p hidden>Parsing resume</p>")
    Lever().resume_read(page)
