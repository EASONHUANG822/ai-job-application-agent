"""The short statement a posting asks every applicant to attach: known when it is asked for, written from
the resume and the posting only, kept as a Word file, and put up where the site takes it. Fictional applicant, local pages, no network."""
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import adapters, answers, cover_letter, forms, runner, statement
from jobagent.apply.adapters import Blocked, Dayforce, Failed, Greenhouse, Skip, Workday

IMG = ("Tell us your story. In addition to your application and resume, please attach a word document and in 300 words max, share why you’re interested in the role. "
       "What are the unique perspectives, abilities, and qualities you would bring to the role? What do you hope to learn?")
DUTIES = ["Assist in tracking customer concerns and escalations, coordinating follow-up with campus teams.",
          "Review camper, student-athlete, and family feedback to identify themes and opportunities for improvement.",
          "Support planning, coordination, and delivery of workshops for new hires."]
POSTING = "\n".join(["Experience Operations Intern, Summer 2027", "Duties:", *DUTIES, "Recruitment Process:", IMG,
                     "Video Interview with a Recruiter. If selected for next steps, you will be contacted by the recruiting team to schedule a video interview."])
RESUME = """Alex Rivera
Northlake Insurance, Operations Analyst Intern
Logged and categorised 1,240 customer complaints in Excel
Found that 38% of repeat complaints came from one claims form and proposed a shorter version
Organised a case competition for 180 students: booked rooms and scheduled 22 volunteers
Collected feedback forms and summarised the main themes"""
ROW = {"id": "j1", "company": "IMG Academy", "title": "Experience Operations Intern, Summer 2027", "resume": "SDE", "ats": "dayforce",
       "url": "https://jobs.dayforcehcm.com/en-US/acme/CAREERS/jobs/1"}

# ---------------------------------------------------------------- what counts as asking for one


@pytest.mark.parametrize("posting", [
    POSTING, POSTING.replace("Tell us your story.", "1. Tell us your story."), POSTING.replace("\n", "\n\n"),
    " ".join(POSTING.split()),  # the page gave all its text in one line
    "How to apply:\nPlease attach a short statement (200-300 words) explaining:\nwhy you are interested in this internship\nwhat you would bring to the team",
    "Applicants should upload a resume, a one-page personal statement as to why you are interested in this program, and a copy of transcripts.",
    "Submit your résumé, cover letter, and a short statement about why you want to intern with Dream First Bank and apply online."])
def test_a_statement_wanted_from_everybody(posting):
    assert statement.asked_for(posting)


def test_the_whole_of_it_goes_to_the_writer():
    for posting in (POSTING, " ".join(POSTING.split())):
        ask = statement.asked_for(posting)
        assert ask.text.endswith("Tell us your story." + IMG.partition("Tell us your story.")[2]) and (ask.most, ask.word) == (300, True)
    listed = statement.asked_for("Please attach a short statement (200-300 words) explaining:\nwhy you are interested in this internship\nwhat you would bring to the team\nWe offer lunch.")
    assert "bring to the team" in listed.text and (listed.least, listed.most, listed.word) == (200, 300, False)


@pytest.mark.parametrize("posting", [
    "You may attach a word document and share why you’re interested in the role.",
    "Optional: please attach a word document and share why you’re interested in the role.",
    "Optional\nPlease attach a word document and share why you’re interested in the role.",
    "Please attach a word document and share why you’re interested in the role. This is optional.",
    "We encourage you to attach a short statement about why you are interested in the role.",
    "Please e-mail a word document sharing why you’re interested in the role to jobs@acme.test.",
    "Please attach a word document and share why you’re interested in the role. Send it to jobs@acme.test.",
    "If selected, please submit a short statement about why you are interested in the role.",
    "After the interview please submit a short statement about why you are interested in the role.",
    "Selected candidates:\nPlease submit a short statement about why you are interested in the role.",
    "Please attach a writing sample in a word document and tell us why you are interested in the role.",
    "If you would like to apply for our Scholarship, please include a personal statement of no more than 300 words about why you are interested.",
    "Scholarship:\nPlease include a personal statement of no more than 300 words about why you are interested.",
    "Please submit a research statement outlining your research interests and why you want to join.",
    "Please include a cover letter or short paragraph telling us why you want this internship.",
    "Please attach your resume as a word document and tell us why you are interested in the role.",
    "Please attach a cover letter that says why you are interested in the role.",
    "Please attach a PDF statement about why you are interested in the role.",  # only Word files are made here
    "Please submit a 1,000 word essay about why you are interested in the role.",
    "Please attach a one paragraph statement of at least 600 words on why you are interested in the role.",
    "Please attach a word document with your availability.",  # nothing says what to write
    "Prepare and submit a brief statement explaining monthly variances to managers.", ""])
def test_everything_else_is_left_to_the_last_check(posting):
    assert statement.asked_for(posting) is None


@pytest.mark.parametrize("words, least, most", [
    ("in 300 words max,", 180, 300), ("of no more than 250 words", 150, 250), ("(maximum 200 words)", 120, 200), ("of 150 to 250 words", 150, 250), ("of 200–300 words", 200, 300),
    ("of at least 200 words", 200, 300), ("that may not exceed 400 words", 240, 400), ("", 150, 250)])
def test_how_long_it_may_be(words, least, most):
    assert statement.asked_for(f"Please attach a short statement {words} about why you are interested in the role.")[1:3] == (least, most)


# ---------------------------------------------------------------- what may stand in it

SAID = [("I am interested in the Experience Operations internship at IMG Academy because it includes tracking customer concerns and escalations.", DUTIES[0]),
        ("At Northlake Insurance I logged and categorised 1,240 customer complaints in Excel.", "Logged and categorised 1,240 customer complaints in Excel"),
        ("I would bring that habit of sorting complaints until their common cause shows.", "Logged and categorised 1,240 customer complaints in Excel"),
        ("I found that 38% of repeat complaints came from one claims form and proposed a shorter version.", "Found that 38% of repeat complaints came from one claims form"),
        ("I organised a case competition for 180 students, booked the rooms and scheduled 22 volunteers.", "Organised a case competition for 180 students"),
        ("I collected feedback forms from them and summarised the main themes.", "Collected feedback forms and summarised the main themes"),
        ("I hope to learn how workshops for new hires are planned and delivered across a campus.", DUTIES[2]),
        ("I also want to learn how family feedback is reviewed and turned into themes for improvement.", DUTIES[1])]
ASK = statement.Ask(IMG, 100, 300, True)


def draft(*more, without=()):
    pairs = [p for i, p in enumerate(SAID) if i not in without] + list(more)
    return {"paragraphs": [" ".join(s for s, _ in pairs[:4]), " ".join(s for s, _ in pairs[4:])], "backing": [{"sentence": s, "source": b} for s, b in pairs if b], "forbids_ai": ""}


def wrong(reply, ask=ASK, most=280):
    return " / ".join(statement.problems(reply, ask, RESUME, POSTING, ROW["company"], ROW["title"], most))


def test_interest_in_a_duty_and_what_he_did_pass():
    assert wrong(draft()) == ""


@pytest.mark.parametrize("sentence, source, says", [
    ("I have loved sports since I was a child.", "", "story or praise"),
    ("I am passionate about tracking customer concerns.", DUTIES[0], "story or praise"),
    ("IMG Academy is a world-class employer.", "", "story or praise"),
    ("My family taught me to listen to customers.", "", "story or praise"),
    ("I played tennis at a sports academy for two years.", "", "no source line from the resume"),
    ("I played tennis at a sports academy for two years.", DUTIES[1], "no source line from the resume"),  # the posting is no proof of what he did
    ("I played tennis at a sports academy for two years.", "Organised a case competition for 180 students", "nothing of the kind"),
    ("I have coached young athletes.", "Coached young athletes", "not in the resume"),
    ("I logged 2,000 customer complaints.", "Logged and categorised 1,240 customer complaints in Excel", "2000"),
    ("I am interested in the role.", "share why you’re interested in the role", "the employer's request is no source"),
    ("I am interested in working with people.", "", "no source line"),
    ("I do not need visa sponsorship.", "", "visa"), ("I checked this statement with ChatGPT.", "", "AI tools"), ("I hope to learn from [manager].", DUTIES[0], "placeholder"),
    ("I track concerns — and themes.", DUTIES[0], "dashes")])
def test_what_is_made_up_or_does_not_belong_is_found(sentence, source, says):
    assert says in wrong(draft((sentence, source)))


def test_every_question_is_answered_within_the_limit():
    assert "hopes to learn" in wrong(draft(without=(6, 7))) and "would bring" in wrong(draft(without=(2,)))
    assert "IMG Academy, is missing" in wrong(draft(without=(0,))) and "why the applicant is interested" in wrong(draft(without=(0, 7)))
    assert "it must have 100 to 90" in wrong(draft(), most=90) and "it must have 200 to 280" in wrong(draft(), ASK._replace(least=200))


class Writer:
    def __init__(self, *replies):
        self.replies, self.asked, self.systems = list(replies), [], []

    def json_chat(self, system, user, **kw):
        self.systems.append(system)
        self.asked.append(user)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def compose(llm, posting=POSTING, **kw):
    return statement.write(llm, ASK, "", RESUME, ROW["company"], ROW["title"], posting, 280, **kw)


def test_a_bad_draft_is_corrected_once():
    bad = draft(("I played tennis for two years.", ""))
    llm = Writer(bad, draft())
    assert "1,240" in " ".join(compose(llm, stopped=["写错了公司名"])) and len(llm.asked) == 2 and "played tennis" in llm.asked[1] and "写错了公司名" in llm.asked[0]
    assert IMG in llm.systems[0]
    with pytest.raises(cover_letter.NoLetter, match="两稿"):
        compose(Writer(bad))


def test_none_where_ai_is_not_wanted():
    llm = Writer(draft())
    with pytest.raises(cover_letter.NoLetter, match="要你自己写"):
        compose(llm, POSTING + "\nPlease do not use AI to write your application.")
    assert not llm.asked
    with pytest.raises(cover_letter.NoLetter, match="要你自己写"):  # a wording only the writer noticed
        compose(Writer({**draft(), "forbids_ai": "We value your own voice."}), POSTING + "\nWe value your own voice.")


# ---------------------------------------------------------------- the file


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(answers, "resume_text", lambda path: RESUME)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(statement, "asked_for", lambda posting, real=statement.asked_for: (a := real(posting)) and a._replace(least=100))  # the draft above is a short one
    profile = {**config.profile()}
    profile["defaults"] = {**profile["defaults"], "cover_letter": "write_when_required"}
    return SimpleNamespace(profile=profile, row=ROW, llm=Writer(draft()), posting=POSTING, answer_cache={}, field_options={}, corrections={}, resume_pdf=None, seen=[], binds=[],
                           printed={}, mode="dry_run", qa=[], letter_sent=False, letter=None, paper=None, paper_sent="", started=1.0)


def prepare(ctx, **kw):
    return statement.prepare(ctx.llm, ctx.profile, {**ROW, **kw}, Path("r.pdf"), ctx.posting, statement.asked_for(ctx.posting))


def test_a_word_file_with_every_word_kept_and_used_again(ctx, tmp_path, monkeypatch):
    path = prepare(ctx)
    assert path == tmp_path / "cover_letters/j1/Alex_Rivera_Statement.docx" == runner.resolve_file(ctx.profile, ROW, "statement", "")
    assert path.name.count(".") == 1  # Dayforce refuses a name with two
    assert statement.lines_of(path) == ["Alex Rivera", "Experience Operations Intern, Summer 2027, IMG Academy", *draft()["paragraphs"]]
    assert len(statement.text(path).split()) <= 300 and sorted(p.name for p in path.parent.iterdir()) == ["Alex_Rivera_Statement.docx", "statement.json"]
    told = ctx.llm.systems[0]
    assert "F-1" not in told and "555" not in told and "180 to 280" not in told and "100 to 281" in told  # 300 less nine words of heading and ten to spare
    assert prepare(ctx) == path and len(ctx.llm.asked) == 1
    statement.reject("j1", ["短文里写错了公司名"])
    prepare(ctx)
    assert len(ctx.llm.asked) == 2 and "写错了公司名" in ctx.llm.asked[1]
    monkeypatch.setattr(answers, "resume_text", lambda path: RESUME + "\nA new line")
    prepare(ctx)
    assert len(ctx.llm.asked) == 3


def test_signs_that_mean_something_in_xml_survive(tmp_path):
    path, said = tmp_path / "x.docx", ['R&D <at> "3M" isn’t  new', "Überprüfung, 中文"]
    statement.save_docx(path, ["A & B"], said)
    assert statement.lines_of(path) == ["A & B", *said] and zipfile.ZipFile(path).testzip() is None
    path.write_bytes(b"PK no zip")
    assert statement.text(path) == ""


def test_a_file_that_reads_back_differently_is_never_used(ctx, monkeypatch, tmp_path):
    monkeypatch.setattr(statement, "lines_of", lambda path: ["Alex Rivera", "something else"])
    with pytest.raises(cover_letter.NoLetter, match="读回来"):
        prepare(ctx)
    assert statement.on_file("j1") is None


# ---------------------------------------------------------------- Dayforce's three places for files, as the page draws them

BLOCK = """<section test-id="%s-section"><h2>%s</h2><span class="ant-upload-wrapper"><div class="ant-upload ant-upload-select"><span class="ant-upload">
<input id="jobPostingApplication_files_%s" accept="doc,docx,jpg,pdf,png,rtf" type="file" name="file" style="display:none"><button type="button" test-id="%s-button">%s</button></span></div>
<div class="ant-upload-list ant-upload-list-text">%s</div></span></section>"""
ITEM = """<div class="ant-upload-list-item-container"><div class="w-44"><div class="ant-upload-list-item ant-upload-list-item-done"><span class="ant-upload-list-item-name" title="%s" style="display:inline-block;width:40px;
overflow:hidden;text-overflow:ellipsis">%s</span><span class="ant-upload-list-item-actions"><button title="Remove file" type="button" onclick="this.closest('.ant-upload-list-item-container').remove()">
<span aria-label="Delete" test-id="additional-documents-upload-delete-icon-button">x</span></button></span></div></div></div>"""
# what its own program does: list the file, ask the server, mark the entry; a name with two dots never gets as far
PAGE = """<title>Manual Application | Dayforce Jobs</title><main><label>First Name<input id=first required></label>%s<button type=button>Cancel</button><button type=button>Next</button></main><script>
window.sent = []; for (const e of document.querySelectorAll('input[type=file]')) e.onchange = async () => { const f = e.files[0], kind = e.id.split('_').pop(); e.value = '';
  if (window.picky || f.name.split('.').length > 2) { document.body.append('The document was not uploaded. Try again later.'); return; }
  const list = e.closest('.ant-upload-wrapper').querySelector('.ant-upload-list'); if (kind !== 'additionalDocument') list.innerHTML = ''; list.insertAdjacentHTML('beforeend', `%s`.replaceAll('NAME', f.name));
  const item = list.lastElementChild, mark = (s) => { item.querySelector('.ant-upload-list-item').className = 'ant-upload-list-item ant-upload-list-item-' + s; }; mark('uploading'); sent.push([kind, f.name]);
  const r = await fetch('/api/geo/acme/FileService/' + (kind === 'resume' ? 'uploadresume/acme' : 'uploadadditionaldocument/acme/' + (kind === 'coverLetter' ? 2 : 1)), {method: 'POST', body: f}).catch(() => null);
  if (window.forgets) item.remove(); else mark(r && r.ok ? 'done' : 'error'); };
</script>"""


def form(there=""):
    return PAGE % (BLOCK % ("resume-upload", "Resume Upload", "resume", "resume-upload", "Import Resume", "") + BLOCK % ("cover-letter-upload", "Cover Letter", "coverLetter", "cover-letter-upload", "Add Cover Letter", "")
                   + BLOCK % ("additional-documents-upload", "Additional Documents", "additionalDocument", "additional-documents-upload", "Add Additional Documents", there), (ITEM % ("NAME", "NAME")).replace("\n", ""))


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        yield b
        b.close()


@pytest.fixture
def dayforce(browser, monkeypatch):
    """Opens the imitation; `says` is what the server answers to an additional document, None: nothing at all."""
    monkeypatch.setattr(adapters, "PAPER_SECONDS", 2)
    page, now = browser.new_page(), {}

    def serve(route):
        if route.request.method == "GET":
            return route.fulfill(content_type="text/html; charset=utf-8", body=now["body"])
        if "uploadadditionaldocument" in route.request.url and now["says"] is None:
            return None
        return route.fulfill(**(now["says"] if "uploadadditionaldocument" in route.request.url else {"json": {"parseSucceeded": True}}))
    page.route("**/*", serve)

    def go(says=None, body=None):
        now.update(says=says, body=body or form())
        page.goto("https://jobs.dayforcehcm.com/acme/CAREERS/jobs/1/apply/manualApplication?step=0")
        return page
    yield go
    page.close()


TAKEN = {"json": {"fileId": 77, "fileName": "x"}}


def listed(page, kind="additionalDocument"):
    return page.evaluate("k => [...document.querySelector(`[id$=files_${k}]`).closest('.ant-upload-wrapper').querySelectorAll('.ant-upload-list-item-name')].map((e) => e.title)", kind)


def fill(page, ctx, adapter=None):
    return runner._fill_step(page, adapter or Dayforce(), forms.snapshot(page), ROW, ctx, Path("r.pdf"), ctx.qa)


@pytest.fixture
def planned(monkeypatch):
    """The other boxes aren't what is tested here. The resume went up before (Dayforce._import_resume)."""
    monkeypatch.setattr(answers, "plan", lambda fields, *a, **k: answers.Plan())
    monkeypatch.setattr(runner, "_resume_box", lambda *a: None)


def test_it_goes_up_once_among_the_additional_documents_and_the_last_check_reads_it(dayforce, ctx, planned):
    page = dayforce(TAKEN)
    fill(page, ctx)
    fill(page, ctx)  # the page is gone through a second time
    assert page.evaluate("sent") == [["additionalDocument", "Alex_Rivera_Statement.docx"]] and listed(page) == ["Alex_Rivera_Statement.docx"] and not listed(page, "coverLetter")
    assert [(q["label"], q["kind"], q["value"], q["error"]) for q in ctx.qa if q["kind"] == "file"] == [("Additional Documents", "file", "statement", None)] and len(ctx.llm.asked) == 1
    files = runner._sheet(page, Dayforce(), ctx, ctx.qa)["files"]
    assert files == [{"label": "Additional Documents", "what": "statement", "file": "Alex_Rivera_Statement.docx", "text": "\n".join(statement.lines_of(statement.on_file("j1")))}]
    assert "1,240 customer complaints" in files[0]["text"]


@pytest.mark.parametrize("says, script, error, why", [
    ({"status": 500, "body": "no"}, "", Failed, "没收下文件（HTTP 500）"), ({"status": 415, "json": {"fileId": None}}, "", Failed, "没收下文件"),
    ({"json": {"fileName": "x"}}, "", Failed, "没收下文件（HTTP 200）"),  # without a number it doesn't go out with the application
    ({"body": "<h1>Sorry</h1>", "content_type": "text/html"}, "", Failed, "没收下文件"),
    ({"status": 403, "body": "no"}, "", Blocked, "网站拒绝访问"), ({"status": 429, "body": "no"}, "", Blocked, "网站拒绝访问"),
    (None, "", Failed, "没等到网站回应"), (TAKEN, "window.picky = true", Failed, "没等到网站回应"),  # refused by the page before the server was asked
    (TAKEN, "window.forgets = true", Failed, "页面上却没列出")])
def test_not_taken_means_stop_and_never_that_it_is_there(dayforce, ctx, planned, says, script, error, why):
    page = dayforce(says)
    page.evaluate(script or "1")
    with pytest.raises(error, match=why):
        fill(page, ctx)
    assert not [q for q in ctx.qa if q["kind"] == "file"] and not ctx.paper_sent


def test_a_file_of_an_earlier_visit_makes_way(dayforce, ctx, planned):
    """Its name doesn't say which text is in it. Another document there stays."""
    page = dayforce(TAKEN, form(ITEM % (("Alex_Rivera_Statement.docx",) * 2) + ITEM % (("Other.pdf",) * 2) + ITEM % (("Alex_Rivera_Statement.docx",) * 2)))
    fill(page, ctx)
    assert listed(page) == ["Other.pdf", "Alex_Rivera_Statement.docx"] and len(page.evaluate("sent")) == 1
    page = dayforce(TAKEN, form((ITEM % (("Alex_Rivera_Statement.docx",) * 2)).replace(".remove()", "")))
    ctx.paper_sent = ""
    with pytest.raises(Failed, match="删不掉"):
        fill(page, ctx)
    assert page.evaluate("sent") == []


def test_one_the_page_has_lost_goes_up_again(dayforce, ctx, planned):
    page = dayforce(TAKEN)
    fill(page, ctx)
    page.evaluate("document.querySelector('.ant-upload-list-item-container').remove()")
    fill(page, ctx)
    assert listed(page) == ["Alex_Rivera_Statement.docx"] and len(page.evaluate("sent")) == 2 and len([q for q in ctx.qa if q["kind"] == "file"]) == 1


def test_a_posting_that_asks_for_none_gets_none(dayforce, ctx, planned):
    page = dayforce(TAKEN)
    ctx.posting = POSTING.replace(IMG, "Apply online.")
    fill(page, ctx)
    ctx.posting, ctx.profile["defaults"]["cover_letter"] = POSTING, "skip_job_if_required"  # the applicant hasn't asked for such papers to be written
    fill(page, ctx)
    assert page.evaluate("sent") == [] and not ctx.llm.asked and not ctx.qa


@pytest.mark.parametrize("rule, error, why", [("Please do not use AI to write your application.", Blocked, "另附一篇短文：.*要你自己写"), ("", Skip, "另附一篇短文：.*两稿")])
def test_one_that_cannot_be_written_stops_with_the_reason(dayforce, ctx, planned, rule, error, why):
    page = dayforce(TAKEN)
    ctx.posting, ctx.llm = f"{POSTING}\n{rule}", Writer(draft(("I played tennis for two years.", "")))
    with pytest.raises(error, match=why):
        fill(page, ctx)
    assert page.evaluate("sent") == [] and not ctx.qa


@pytest.mark.parametrize("adapter", [Greenhouse(), Workday(), adapters.Adapter()])
def test_other_systems_go_on_as_before(dayforce, ctx, planned, adapter):
    """The same words in the posting, and a page with such a box: nothing is written, nothing uploaded, the last check decides."""
    page = dayforce(TAKEN)
    fill(page, ctx, adapter)
    assert page.evaluate("sent") == [] and not ctx.llm.asked and ctx.paper is None and not ctx.qa


def test_a_dayforce_form_without_that_box_goes_on_as_before(dayforce, ctx, planned):
    page = dayforce(TAKEN, form().replace("files_additionalDocument", "files_other"))
    fill(page, ctx)
    assert page.evaluate("sent") == [] and not ctx.llm.asked and not ctx.qa


@pytest.mark.parametrize("why, fields, dropped", [("短文写错了公司名", None, True), ("编造了经历", ["Additional Documents"], True), ("Additional Documents 里编造了经历", None, True), ("毕业时间不对", ["Graduation"], False)])
def test_one_the_last_check_refuses_is_written_anew(dayforce, ctx, planned, monkeypatch, tmp_path, why, fields, dropped):
    class Problem(str):
        pass
    page = dayforce(TAKEN)
    fill(page, ctx)
    problem = Problem(why)
    problem.fields = fields
    ctx.reviewer, ctx.db_path = lambda row, sheet: [problem], None
    monkeypatch.setattr(runner.reuse, "drop", lambda *a: None)
    with pytest.raises(Blocked, match="总核对"):
        runner._review(page, Dayforce(), ctx, ctx.qa, lambda tag: None)
    record = json.loads((tmp_path / "cover_letters/j1/statement.json").read_text())
    assert ("stopped" in record) is dropped and ("made_for" in record) is not dropped
