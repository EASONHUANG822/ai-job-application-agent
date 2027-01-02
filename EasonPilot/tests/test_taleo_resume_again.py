"""One name is taken six times by one employer on Taleo: "You cannot update the file … because you have already reached the maximum number of updates"
. A made-up employer with the site's own markup on this computer; made-up applicant; nothing goes online."""
import hashlib
import io
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from pypdf import PdfWriter

from jobagent import config
from jobagent.apply import ats_taleo_form, forms, runner
from jobagent.apply.adapters import Blocked
from jobagent.apply.ats_taleo import Taleo
from test_reuse import LLM, ROW, _own_cache, browser  # noqa: F401
from test_taleo_form import bar

NAME, SECOND, THIRD = "Resume_Alex_Rivera.pdf", "Resume_Alex_Rivera_2.pdf", "Resume_Alex_Rivera_3.pdf"
SCHOOLS = ("University of Michigan", "University of Toronto")
NO, WANT = "I do not want to upload a resume.", "I want to upload a resume."
STEPS = ("Resume Upload", "Education", "File Attachments", "Review and Submit")
RED = 'You cannot update the file "%s" because you have already reached the maximum number of updates allowed for this file. A file can be updated a maximum of 5 times.'


class Employer:
    """`files`: name → [content, how often it came]; `read`: the schools the site read from the last one; `rows`: what this job's draft holds."""

    def __init__(self, steps=STEPS, files=None, rows=("", "")):
        self.steps, self.files, self.rows = steps, {n: list(v) for n, v in (files or {}).items()}, list(rows)
        self.at, self.said, self.came, self.on, self.chose = 0, "", [], {}, "no"

    def page(self):
        name = self.steps[self.at]
        body = getattr(self, "_" + name.split()[0].lower())()
        nav = "".join(f'<button type="submit">{b}</button>' for b in (["Submit"] if self.at == len(self.steps) - 1 else ["Save and Continue"]))
        red = f'<div class="message-error" role="alert">{self.said}</div>' if self.said else ""
        return f'<title>{name}</title>{bar(self.at, steps=self.steps)}{red}<h1>{name}</h1><form method="post" enctype="multipart/form-data">{body}{nav}</form>'

    def _resume(self):
        want = self.chose == "want"  # "no" is ticked from the start, and the box is grey; either click sends the whole page off
        return f"""<fieldset><legend>Resume Upload Selection</legend><label><input type="radio" name="up" value="no"{" checked" * (not want)}> {NO}</label>
          <label><input type="radio" name="up" value="want"{" checked" * want}> {WANT}</label></fieldset><input type="hidden" name="force" id="force">
          <label for="f">Select the resume file to upload</label><input type="file" id="f" name="f"{" disabled" * (not want)}>
          <script>document.querySelectorAll('[name=up]').forEach((e) => e.addEventListener('click', () => {{ document.getElementById('force').value = '1'; e.form.submit(); }}));</script>"""

    def _education(self):
        return "".join(f"""<fieldset><legend>Education {i + 1}</legend><label for="x-efi-{i}-frm-dv_cs_education_Institution">School or University</label>
          <input id="x-efi-{i}-frm-dv_cs_education_Institution" name="s{i}" value="{v}"></fieldset>""" for i, v in enumerate(self.rows))

    def _file(self):
        return """<label for="a">Select the file to attach</label><input type="file" id="a" name="f"><table class="attachment-list"><thead><tr><th>Relevant Files</th><th>Resume</th>
          <th>File Name</th></tr></thead><tbody>%s</tbody></table>""" % "".join(
            f'<tr><td><input type="checkbox" id="r{i}" name="r" value="{n}"{" checked" * self.on.get(n, False)}></td><td><input type="checkbox" id="c{i}"></td><td>{n}</td></tr>'
            for i, n in enumerate(self.files))

    def _review(self):
        rows = "".join(f"<tr><td>{'Yes' if self.on.get(n) else 'No'}</td><td>Yes</td><td>{n}</td></tr>" for n in self.files)
        listed = f'<table class="list"><thead><tr><th>Relevant Files</th><th>Resume</th><th>File Name</th></tr></thead><tbody>{rows}</tbody></table>' * ("File Attachments" in self.steps)
        return "<p>The following information will be submitted</p>" + "".join(f"<p>School: {r}</p>" for r in self.rows) + listed

    def saved(self, form, file):
        """"Save and Continue" of the step that is open."""
        self.said, step = "", self.steps[self.at]
        if step == "Resume Upload":
            self.chose = form["up"][0]
            if form["force"] == ["1"]:
                return
            if self.chose == "want" and not file:
                self.said = 'You must select the resume file to upload. Click "Browse" and specify the relevant file.'
                return
        if file:
            name, content = file
            self.came.append(name)
            if name in self.files and self.files[name][1] >= 6:
                self.said = RED % name
                return
            self.files[name] = [content, self.files.get(name, [b"", 0])[1] + 1]
            if step == "Resume Upload":
                self.rows = ["U. of Mich.", "Univ Toronto"]  # its own reading of it replaces what was there
        if step == "Education":
            self.rows = [form[f"s{i}"][0] for i in range(len(self.rows))]
        if step == "File Attachments":
            self.on = {n: n in form.get("r", []) for n in self.files}
        self.at += 1


def _parts(body: bytes, kind: str) -> tuple[dict, tuple | None]:
    form, file = {}, None
    for part in body.split(b"--" + kind.split("boundary=")[1].encode())[1:-1]:
        head, _, value = part.removeprefix(b"\r\n").removesuffix(b"\r\n").partition(b"\r\n\r\n")
        name, sent = re.search(rb' name="([^"]*)"', head)[1].decode(), re.search(rb'filename="([^"]*)"', head)
        if sent is None:
            form.setdefault(name, []).append(value.decode())
        elif sent[1]:
            file = sent[1].decode(), value
    return form, file


@pytest.fixture
def site():
    """site(employer) → its address."""
    here = {}

    class Web(BaseHTTPRequestHandler):
        def _say(self, code, text="", **more):
            self.send_response(code)
            for k, v in ({"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(text.encode()))} | more).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(text.encode())

        def do_GET(self):
            self._say(200, here["it"].page() if self.path.startswith("/careersection") else "")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            here["it"].saved(*_parts(body, self.headers["Content-Type"]))
            self._say(303, Location=f"/careersection/form?step={here['it'].at}")

        def log_message(self, *a):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Web)
    threading.Thread(target=http.serve_forever, daemon=True).start()

    def at(employer):
        here["it"] = employer
        return f"http://127.0.0.1:{http.server_port}/careersection/form"
    yield at
    http.shutdown()
    http.server_close()


def pdf(title) -> bytes:
    w, out = PdfWriter(), io.BytesIO()
    w.add_blank_page(100, 100)
    w.add_metadata({"/Title": title})
    w.write(out)
    return out.getvalue()


@pytest.fixture
def resume(tmp_path, monkeypatch):
    """The applicant's resume, and the record of what each site has: notes(**jobs), notes() reads it."""
    data = tmp_path / "data"
    data.mkdir()
    path = tmp_path / NAME
    path.write_bytes(pdf("the one this job is to get"))
    monkeypatch.setattr(ats_taleo_form.config, "DATA_DIR", data)
    monkeypatch.setattr(runner, "resolve_file", lambda profile, row, what, accept="": path if what == "resume" else None)
    return path


def sha(content) -> str:
    return hashlib.sha256(content).hexdigest()[:16]


def note(**known):
    (config.DATA_DIR / "taleo_resumes.json").write_text(json.dumps({f"127.0.0.1 {k}": v for k, v in known.items()}))


def noted() -> dict:
    return {k.removeprefix("127.0.0.1 "): v for k, v in json.loads((config.DATA_DIR / "taleo_resumes.json").read_text()).items()}


@pytest.fixture
def fill(browser, site, resume, tmp_path, monkeypatch):  # noqa: F811
    """fill(employer) runs the real apply_job up to Submit and returns (outcome, what the last check was told)."""
    class Here(Taleo):
        open = lambda self, page, row, ctx, snapshot: page.goto(row["url"])  # noqa: E731

    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Here())

    def run(employer, job="job1"):
        sheets, url = [], site(employer)
        # the model wants the file sent, as it did at Chicago's every time
        llm = LLM(**{"Resume Upload Selection": WANT, **{f"Education {i + 1} — School or University": s for i, s in enumerate(SCHOOLS)}})
        ctx = runner.ApplyContext(llm=llm, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db",
                                  reviewer=lambda r, s: sheets.append(s) or [])
        return runner.apply_job(browser, {**ROW, "id": job, "ats": "taleo", "url": url}, ctx), (sheets or [None])[-1]
    return run


def _told(sheet) -> list[str]:
    return [f"{f['label']}: {f['file']}" for f in sheet["files"]]


def test_a_first_application_sends_it_as_before(fill, resume):
    it = Employer()
    out, sheet = fill(it)
    assert out.status == "dry_run", out.reason
    assert it.came == [NAME] and it.on == {NAME: True} and it.rows == list(SCHOOLS)
    assert noted() == {"files": {NAME: {"sha": sha(resume.read_bytes())}}, "job1": f"Resume_Alex_Rivera {sha(resume.read_bytes())}"}
    assert _told(sheet) == [f"Select the resume file to upload: {NAME}"]


def test_the_name_is_used_up_and_the_site_has_this_very_file(fill, resume):
    """Nothing tells before the red line that the name is used up. The schools are the draft's; what is wrong in them is put right all the same."""
    it = Employer(files={NAME: [resume.read_bytes(), 6]}, rows=("U. of Mich.", "Univ Toronto"))
    note(other=f"Resume_Alex_Rivera {sha(resume.read_bytes())}")
    out, sheet = fill(it)
    assert out.status == "dry_run", out.reason
    assert it.came == [NAME] and it.chose == "no" and it.on == {NAME: True} and it.rows == list(SCHOOLS)
    assert noted()["files"] == {NAME: {"sha": sha(resume.read_bytes()), "full": True}}
    assert _told(sheet) == [f"Relevant Files（草稿里已经有的文件）: {NAME}"], "the refused upload doesn't pass for sent"
    assert any("网站上已经有这份简历" in str(f["value"]) for f in sheet["fields"])
    it.at, it.chose, it.came = 0, "no", []
    assert fill(it, "job2")[0].status == "dry_run" and not it.came, "from then on the red line isn't waited for"


@pytest.mark.parametrize("known", [{}, {"other": "Resume_Alex_Rivera 0123456789abcdef"}, {"other": "Resume_Alex_Rivera 0123456789abcdef", "third": "same"},
                                   {"other": "Resume_Alex_Rivera_Finance same"}])
def test_the_name_is_used_up_and_the_site_has_another_file_or_nobody_knows(fill, resume, known):
    """The same words under another name; the last check reads on the page which one that is."""
    this = sha(resume.read_bytes())
    it = Employer(files={NAME: [b"%PDF-1.4 the one before", 6]})
    note(**{k: f"Resume_Alex_Rivera {this}" if v == "same" else v.replace("same", this) for k, v in known.items()})
    it.on = {NAME: True}  # ticked by an earlier application
    out, sheet = fill(it)
    assert out.status == "dry_run", out.reason
    assert it.came == [NAME, SECOND] and it.files[SECOND][0] == resume.read_bytes() and it.on == {NAME: False, SECOND: True} and it.rows == list(SCHOOLS)
    assert noted()["files"][SECOND] == {"sha": this} and noted()["files"][NAME]["full"] and noted()["job1"] == f"Resume_Alex_Rivera {this}"
    assert _told(sheet) == [f"Select the resume file to upload（网站上的名字：{SECOND}）: {NAME}"]
    it.at, it.chose, it.came = 0, "no", []
    out, sheet = fill(it, "job2")  # the next job there: the site has it, under the second name
    assert out.status == "dry_run" and not it.came and it.on == {NAME: False, SECOND: True} and SECOND in _told(sheet)[0]


def test_a_draft_that_has_had_it_isnt_sent_it_again(fill, resume):
    """A trial and the real run, or a second try: there is room left, and nothing new to read."""
    it = Employer()
    assert fill(it)[0].status == "dry_run"
    it.at, it.chose = 0, "no"
    out, sheet = fill(it)
    assert out.status == "dry_run" and it.came == [NAME] and it.chose == "no" and it.on == {NAME: True} and it.rows == list(SCHOOLS)
    assert _told(sheet) == [f"Relevant Files（草稿里已经有的文件）: {NAME}"]
    it.at, it.chose = 0, "no"
    assert fill(it, "job2")[0].status == "dry_run" and it.came == [NAME, NAME], "another job's draft has no schools yet"
    it.at, it.chose = 0, "no"
    resume.write_bytes(pdf("corrected since"))
    assert fill(it)[0].status == "dry_run" and it.came == [NAME] * 3 and it.files[NAME][0] == resume.read_bytes()


def test_an_employer_with_no_step_for_files_gets_it_every_time(fill, resume):
    """Lockton's: what goes up in the first step is all it ever has."""
    it = Employer(steps=("Resume Upload", "Education", "Review and Submit"), files={NAME: [resume.read_bytes(), 5]})
    assert fill(it)[0].status == "dry_run" and it.came == [NAME]
    it.at, it.chose = 0, "no"
    out, sheet = fill(it)
    assert out.status == "dry_run" and it.came == [NAME, NAME, SECOND] and it.files[SECOND][0] == resume.read_bytes()
    assert _told(sheet) == [f"Select the resume file to upload（网站上的名字：{SECOND}）: {NAME}"]


def test_the_second_name_is_used_up_as_well(fill, resume):
    it = Employer(files={NAME: [b"old", 6], SECOND: [b"older", 6]})
    note(files={NAME: {"sha": "", "full": True}, SECOND: {"sha": "0123", "full": False}})
    out, _ = fill(it)
    assert out.status == "dry_run" and it.came == [SECOND, THIRD] and it.on == {NAME: False, SECOND: False, THIRD: True}


@pytest.mark.parametrize("more, sent", [({}, [NAME]), ({"files": {NAME: {"sha": "this", "full": True}}}, [SECOND])])
def test_without_the_file_in_the_list_it_is_not_finished(fill, resume, more, sent):
    """The record says that the site has it, and somebody has deleted it there: never sent without a resume, and the next visit brings it."""
    this = sha(resume.read_bytes())
    it = Employer(files={"Transcript.pdf": [b"t", 1]})
    note(job1=f"Resume_Alex_Rivera {this}", other=f"Resume_Alex_Rivera {this}", **json.loads(json.dumps(more).replace('"this"', f'"{this}"')))
    out, _ = fill(it)
    assert out.status == "failed" and "没有这次的简历" in out.reason and not it.came and "job1" not in noted()
    it.at, it.chose = 0, "no"
    assert fill(it)[0].status == "dry_run" and it.came == sent and it.on == {"Transcript.pdf": False, sent[0]: True}


def test_an_older_file_of_that_name_is_not_this_one(fill, resume):
    """A draft that opens behind the first step: the name in the list was taken for this resume, whatever stood in it."""
    it = Employer(steps=STEPS[1:], files={NAME: [b"old", 2]}, rows=("", ""))
    note(files={NAME: {"sha": "0123"}})
    out, _ = fill(it)
    assert out.status == "failed" and "改过以前的旧简历" in out.reason and "job1" not in noted()


def _at(browser, body, **kw):  # noqa: F811
    page = browser.new_page()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
    page.goto("https://acme.taleo.net/careersection/2/jobdetail.ftl?job=1")
    page.set_content(body)
    a = Taleo()
    a.tidy(page)
    return page, a, SimpleNamespace(**{"qa": [], "seen": [], "row": {"id": "1", "url": "u", "company": "Acme"}, "letter_inside": False} | kw)


@pytest.mark.parametrize("body", [RED % "Transcript_Alex.pdf", RED % "Resume_Alex_Rivera_Finance.pdf", "You can update a file a maximum of 5 times.", f'Your file "{NAME}" was updated.'])
def test_what_is_said_about_other_files_changes_nothing(browser, resume, body):  # noqa: F811
    page, a, ctx = _at(browser, bar(0, steps=STEPS) + f"<p>{body}</p><label for=f>Select the file to attach</label><input type=file id=f>", resume_pdf=resume)
    assert not a.once_is_enough(page, forms.snapshot(page, a.root), ctx) and not (config.DATA_DIR / "taleo_resumes.json").exists() and not ctx.qa
    page.close()


def test_with_no_box_for_it_the_person_is_asked(browser, resume):  # noqa: F811
    page, a, ctx = _at(browser, bar(0, steps=STEPS) + f"<p>{RED % NAME}</p>", resume_pdf=resume)
    with pytest.raises(Blocked, match="传满次数了"):
        a.once_is_enough(page, forms.snapshot(page, a.root), ctx)
    page.close()


def test_the_names_an_employer_sees(resume):
    """No number of a job in them, and nothing that looks like a slip."""
    assert SECOND == f"{resume.stem}_2.pdf" and not re.search(r"\d{3}|[a-f0-9]{8}", SECOND) and urlsplit("http://127.0.0.1:1").hostname == "127.0.0.1"
