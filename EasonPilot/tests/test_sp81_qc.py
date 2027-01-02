"""Quality check of batch 74: a resume that didn't go up is never taken for one that did, an application without an upload has its schools and jobs,
and whatever isn't certain stops. The made-up employer of test_taleo_resume_again; made-up applicant; nothing goes online."""
import json
import os
import subprocess
import sys

import pytest

from jobagent import config
from jobagent.apply import runner
from jobagent.apply.ats_taleo import Taleo
from test_reuse import LLM, ROW, _own_cache, browser  # noqa: F401
from test_taleo_resume_again import NAME, NO, SCHOOLS, SECOND, STEPS, WANT, Employer, fill, note, noted, resume, sha, site  # noqa: F401

THIS = "Resume_Alex_Rivera "
OTHER = "Resume_Alex_Rivera_Data_Science.pdf"


def again(it):
    it.at, it.chose, it.came = 0, "no", []


def ticked(it):
    return [it.files[n][0] for n, on in it.on.items() if on]


# ---- the wrong resume

class Profile(Employer):
    """The upload is in a step called otherwise, and once the site can't take the file: the older one of that name stays."""
    bad = True

    def _candidate(self):
        return self._resume()

    def saved(self, form, file):
        if self.steps[self.at] != "Candidate Profile":
            return Employer.saved(self, form, file)
        self.said, self.chose = "", form["up"][0]
        if form["force"] == ["1"]:
            return
        if file:
            self.came.append(file[0])
            if self.bad:
                self.said = "The file could not be uploaded. Try again later."
                return
            self.files[file[0]] = [file[1], 3]
        self.at += 1


def test_an_upload_that_failed_is_not_taken_for_one_that_went_up(fill, resume):  # noqa: F811
    it = Profile(steps=("Candidate Profile", *STEPS[1:]), files={NAME: [b"OLD", 2]}, rows=SCHOOLS)
    it.on = {NAME: True}
    out, _ = fill(it)
    assert out.status == "failed" and "could not be uploaded" in out.reason
    assert not (config.DATA_DIR / "taleo_resumes.json").exists() or not noted()
    again(it)
    it.bad = False
    assert fill(it)[0].status == "dry_run" and it.came == [NAME] and ticked(it) == [resume.read_bytes()]


class Files(Employer):
    """HDR's way: "No thanks" in the first step, the resume in the step for files. `shows`: what this draft's list has before anything came for it."""
    shows = None

    def _resume(self):
        return Employer._resume(self).replace(NO, "No thanks, I will fill out the online submission manually").replace(WANT, "Select the resume file to upload")

    def _listed(self, draw):
        every = self.files
        self.files = every if self.shows is None else {n: v for n, v in every.items() if n in self.shows}
        try:
            return draw(self)
        finally:
            self.files = every

    def _file(self):
        return self._listed(Employer._file)

    def _review(self):
        return self._listed(Employer._review)

    def saved(self, form, file):
        Employer.saved(self, form, file)
        if file and not self.said:
            self.on[file[0]] = True
            self.shows = None if self.shows is None else {*self.shows, file[0]}


@pytest.fixture
def attach(browser, site, resume, tmp_path, monkeypatch):  # noqa: F811
    """Like fill(), for an applicant who says "No thanks" first and attaches the resume later."""
    class Here(Taleo):
        open = lambda self, page, row, ctx, snapshot: page.goto(row["url"])  # noqa: E731

    def run(it, job="job1"):
        monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Here())
        url = site(it)
        llm = LLM(**{"Resume Upload Selection": "No thanks, I will fill out the online submission manually", "Select the file to attach": "resume",
                     **{f"Education {i + 1} — School or University": s for i, s in enumerate(SCHOOLS)}})
        ctx = runner.ApplyContext(llm=llm, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db", reviewer=lambda r, s: [])
        return runner.apply_job(browser, {**ROW, "id": job, "ats": "taleo", "url": url}, ctx)
    return run


def test_refused_in_the_step_for_files_says_nothing_about_what_the_site_has(attach, resume):  # noqa: F811
    """The record got this job's line while the file lay in the box; the refusal then took it for proof that the site has this very file."""
    it = Files(files={NAME: [b"OLD", 6]})
    it.shows = ()
    attach(it)
    assert it.came == [NAME, SECOND] and not noted()["files"][NAME]["sha"]
    it.shows = None
    again(it)
    out = attach(it, "job2")
    assert out.status != "dry_run" or ticked(it) == [resume.read_bytes()], (out.status, it.on)


def test_a_changed_resume_that_went_up_in_the_last_step_is_not_an_old_one(attach, resume):  # noqa: F811
    it = Files()
    note(other=THIS + "0123456789abcdef")  # another job had the version before
    assert attach(it).status == "dry_run" and ticked(it) == [resume.read_bytes()] and noted()["files"][NAME]["sha"] == sha(resume.read_bytes())
    again(it)
    assert attach(it).status == "dry_run" and not it.came


def test_hdrs_way_is_as_before(attach, resume):  # noqa: F811
    it = Files()
    for job, came in (("job1", [NAME]), ("job1", []), ("job2", [])):
        again(it)
        assert attach(it, job).status == "dry_run" and it.came == came and ticked(it) == [resume.read_bytes()]


def test_another_of_his_resumes_is_never_left_ticked(fill, resume):  # noqa: F811
    it = Employer(files={OTHER: [b"the other one", 3], NAME: [resume.read_bytes(), 6]}, rows=SCHOOLS)
    it.on = {OTHER: True}
    note(job1="Resume_Alex_Rivera_Data_Science 0123", files={OTHER: {"sha": "0123"}, NAME: {"sha": sha(resume.read_bytes()), "full": True}})
    out, _ = fill(it)
    assert out.status == "dry_run" and not it.came and it.on == {OTHER: False, NAME: True}


def test_with_the_letter_behind_it_it_is_nothing_for_the_next_job(fill, resume, monkeypatch):  # noqa: F811
    real = runner._put

    def put(page, f, it, ctx, row):
        err = real(page, f, it, ctx, row)
        ctx.letter_inside = ctx.letter_inside or f["kind"] == "file"
        return err
    monkeypatch.setattr(runner, "_put", put)
    it = Employer()
    assert fill(it)[0].status == "dry_run" and noted()["files"][NAME]["sha"] == ""
    monkeypatch.setattr(runner, "_put", real)
    it.files[NAME] = [b"RESUME AND THE LETTER OF JOB 1", 6]
    again(it)
    assert fill(it, "job2")[0].status == "dry_run" and ticked(it) == [resume.read_bytes()]


def test_what_nobody_knows_about_the_file_stops_it(fill, resume):  # noqa: F811
    it = Employer(steps=STEPS[1:], files={NAME: [b"who knows", 6]}, rows=SCHOOLS)
    note(files={NAME: {"sha": "", "full": True}})
    out, _ = fill(it)
    assert out.status == "failed" and "说不准" in out.reason


# ---- nothing was sent, so nothing was read

@pytest.fixture
def jobs(monkeypatch):
    from jobagent import resume as r
    data = {"education": [{"school": s, "degree": "x"} for s in SCHOOLS], "experience": [{"company": "Acme Robotics — Data", "title": "Intern"}]}
    monkeypatch.setattr(r, "structured", lambda kind: data)
    return data


class Work(Employer):
    """A step for jobs, its box only called "Employer"; `work`: who stands in it, None: no row at all."""
    work = None

    def _work(self):
        return "<h2>Work Experience</h2>" + ("" if self.work is None else f'<fieldset><legend>Work Experience 1</legend><label for="e">Employer</label><input id="e" name="e" value="{self.work}"></fieldset>') \
            + '<label for="why">Notes</label><input id="why" name="why">'

    def _review(self):
        return Employer._review(self) + f"<p>{self.work or ''}</p>"


def used_up(resume):  # noqa: F811
    note(other=THIS + sha(resume.read_bytes()), files={NAME: {"sha": sha(resume.read_bytes()), "full": True}})
    return {NAME: [resume.read_bytes(), 6]}


def test_a_new_draft_without_any_school_stops(fill, resume, jobs):  # noqa: F811
    it = Employer(files=used_up(resume), rows=())
    for _ in range(2):  # the second visit as well: this job's draft never had the resume
        again(it)
        out, _ = fill(it)
        assert out.status == "failed" and "学历里没有 University of Michigan、University of Toronto" in out.reason and "job1" not in noted()


@pytest.mark.parametrize("work, status", [(None, "failed"), ("Somebody Else Inc.", "failed"), ("Acme Robotics", "dry_run")])
def test_a_new_draft_needs_its_jobs_too(fill, resume, jobs, work, status):  # noqa: F811
    it = Work(steps=("Resume Upload", "Education", "Work Experience", *STEPS[2:]), files=used_up(resume), rows=SCHOOLS)
    it.work = work
    out, _ = fill(it)
    assert out.status == status and (status == "dry_run" or "工作经历里没有 Acme Robotics" in out.reason), (out.status, out.reason)


def test_a_form_that_asks_for_neither_goes_on(fill, resume, jobs):  # noqa: F811
    """HDR's has no such section; its "Add to My Job Cart" isn't one."""
    class Bare(Employer):
        def _final(self):
            return '<a href="#">Add to My Job Cart</a><label for="why">Notes</label><input id="why" name="why">'

        def _review(self):
            return Employer._review(self).replace("School:", "")
    it = Bare(steps=("Resume Upload", "Final Questions", "File Attachments", "Review and Submit"), files=used_up(resume), rows=())
    out, _ = fill(it)
    assert out.status == "dry_run", out.reason


# ---- other questions, other boxes, the record

class Alerts(Employer):
    m = None

    def _education(self):
        return """<fieldset><legend>Would you like text messages about new openings?</legend><label><input type="radio" name="m" value="y">Yes, and I agree to the message terms</label>
          <label><input type="radio" name="m" value="n">No thanks</label></fieldset>""" + Employer._education(self)

    def saved(self, form, file):
        self.m = form.get("m", self.m)
        Employer.saved(self, form, file)


@pytest.mark.parametrize("known", [{"job1": "this"}, {"files": {NAME: {"sha": "0123", "full": True}}}])
def test_no_thanks_to_something_else_is_left_to_the_planner(fill, resume, known):  # noqa: F811
    it = Alerts(steps=STEPS[1:], files={NAME: [resume.read_bytes(), 6]}, rows=SCHOOLS)
    note(**{k: THIS + sha(resume.read_bytes()) if v == "this" else v for k, v in known.items()})
    out, _ = fill(it)
    assert it.m is None and "换个名字" not in out.reason


def test_a_box_for_another_paper_beside_it_is_not_passed_over(fill, resume):  # noqa: F811
    class Two(Employer):
        def _resume(self):
            return Employer._resume(self) + '<label for="t">Transcript *</label><input type="file" id="t" name="t" required>'
    it = Two(files={NAME: [resume.read_bytes(), 2]})
    note(job1=THIS + sha(resume.read_bytes()))
    out, _ = fill(it)
    assert out.status == "blocked" and "成绩单" in out.reason


@pytest.mark.parametrize("text", ["[]", "null", "{broken", '{"127.0.0.1 files": "x"}', '{"127.0.0.1 files": {"%s": "x"}}' % NAME, '{"127.0.0.1 other": 3}'])
def test_a_damaged_record_is_none(fill, resume, text):  # noqa: F811
    (config.DATA_DIR / "taleo_resumes.json").write_text(text)
    it = Employer()
    assert fill(it)[0].status == "dry_run" and it.came == [NAME] and noted()["files"] == {NAME: {"sha": sha(resume.read_bytes())}}


def test_refused_under_two_new_names_it_is_the_persons(fill, resume):  # noqa: F811
    class Never(Employer):
        def saved(self, form, file):
            if file:
                self.files.setdefault(file[0], [b"", 6])
            Employer.saved(self, form, file)
    it, came = Never(files={NAME: [b"old", 6]}), []
    for _ in range(4):
        again(it)
        out, _ = fill(it)
        assert out.status in ("failed", "blocked")
        came += it.came
    assert out.status == "blocked" and "换了两个名字也不收" in out.reason and len(set(came)) == 3, came


def test_two_at_once_lose_nothing(tmp_path):
    code = """import sys
from pathlib import Path
from jobagent import config
from jobagent.apply.ats_taleo import Taleo
config.DATA_DIR = Path(sys.argv[1])
for i in range(60):
    Taleo._note(lambda known: known.setdefault("h files", {}).update({f"{sys.argv[2]}-{i}": {"sha": str(i)}}))"""
    many = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path), w], env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, sys.path))}) for w in "abc"]
    assert [p.wait(60) for p in many] == [0, 0, 0]
    assert len(json.loads((tmp_path / "taleo_resumes.json").read_text())["h files"]) == 180
