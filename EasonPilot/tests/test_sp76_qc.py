"""QC of batch 70: what the statement's own check let through, an employer's "write it yourself", and a file lost after the upload.
Fictional applicant, local pages, no network, no model."""
import pytest

from jobagent.apply import cover_letter, runner, statement
from test_statement import (ASK, DUTIES, IMG, ITEM, POSTING, RESUME, ROW, TAKEN, Blocked, Failed, Writer, browser, ctx, dayforce, draft, fill, form, listed, planned, prepare,  # noqa: F401
                            wrong)

L = RESUME.split("\n")


@pytest.mark.parametrize("sentence, source", [
    # said in the present or as a wish, and resting on a line of the posting: nobody knows that he can
    ("I am fluent in Spanish and comfortable with upset families.", DUTIES[1]), ("I'm fluent in Spanish and Portuguese.", DUTIES[1]), ("I know Salesforce and use it for tracking customer concerns.", DUTIES[0]),
    ("I have experience with camper feedback and themes.", DUTIES[1]), ("I can calm upset families and follow up with campus teams.", DUTIES[0]), ("I would bring patience and a calm manner with families.", DUTIES[1]),
    ("I want to use my experience coaching student-athletes to support campus teams.", DUTIES[0]), ("I am interested in workshops for new hires, and I run such workshops at my university.", DUTIES[2]),
    ("I am interested in customer concerns because my team at Northlake handled hundreds of refunds.", DUTIES[0]), ("My interest in family feedback began when a coach listened to campers.", DUTIES[1]),
    ("My background includes campus workshops for new hires.", DUTIES[2]), ("Coaching young campers taught patience with family feedback.", DUTIES[1]), ("We tracked customer concerns together on campus.", DUTIES[0]),
    # stories and praise in other words
    ("I hope to learn how feedback is reviewed, as a former student-athlete.", DUTIES[1]), ("I am interested in family feedback because I come from a family of teachers.", DUTIES[1]),
    ("I am interested in this because I know first-hand how customer escalations feel.", DUTIES[0]), ("I admire how IMG Academy supports campus teams.", DUTIES[0]),
    ("IMG Academy is known around the world for its feedback to campers and families.", DUTIES[1]), ("IMG Academy has trained more Olympic athletes with its campus teams than any other school.", DUTIES[0]),
    ("IMG Academy serves thousands of campers and families every year.", DUTIES[1]),
    # a true line of the resume under a sentence that says more
    ("I led a crisis hotline with dozens of volunteers.", L[4]), ("I built a Tableau dashboard from the customer complaints.", L[2]), ("I logged customer complaints in Excel, SQL and Power BI.", L[2]),
    ("I managed five analysts with help from the customer team.", L[2]), ("I trained new staff on customer complaints for two years.", L[2]), ("At Northlake Insurance I won the award for the customer complaints project.", L[2]),
    ("I presented the results to the chief executive, and repeat complaints fell by half.", L[3]), ("I supervised volunteers at the Special Olympics.", L[4]), ("As a resident advisor I collected feedback forms.", L[5]),
    ("I graduated with high grades in customer analytics.", L[2]), ("I played tennis with friends of the school in many student tournaments.", L[4])])
def test_more_than_the_resume_says(sentence, source):
    assert wrong(draft((sentence, source)))


def test_a_scrap_backs_nothing():
    said = draft(("I ran the alumni club and its tennis camp.", ""))
    said["backing"].append({"sentence": "I", "source": L[4]})
    assert "no source line" in wrong(said)


@pytest.mark.parametrize("sentence, source", [
    ("I'm interested in how campus teams follow up on customer concerns.", DUTIES[0]), ("I was drawn to the role because it reviews camper and family feedback.", DUTIES[1]),
    ("I would like to see how themes are identified in family feedback.", DUTIES[1]), ("I would support workshops for new hires by planning and coordination.", DUTIES[2]),
    ("I want to develop my understanding of customer escalations.", DUTIES[0]), ("My goal is to learn how family feedback leads to improvement.", DUTIES[1]),
    ("My interest in the role is in the review of family feedback for themes.", DUTIES[1]), ("Two things interest me: tracking customer concerns and planning workshops.", DUTIES[0]),
    ("The internship includes support for workshops for new hires.", DUTIES[2]), ("I can sort a large number of complaints in Excel.", L[2]), ("In that internship, I summarised the main themes of feedback forms.", L[5]),
    ("I would bring experience with booking rooms and scheduling volunteers.", L[4])])
def test_an_honest_sentence_still_passes(sentence, source):
    assert wrong(draft((sentence, source))) == ""


def test_what_he_brings_is_his_and_what_he_brings_it_to_is_theirs():
    said = draft(("I would bring that habit of writing things down to campus workshops.", L[2]))
    said["backing"].append({"sentence": "I would bring that habit of writing things down to campus workshops.", "source": DUTIES[2]})
    assert wrong(said) == ""


def test_st_louis_is_one_name():
    said = draft(("I study at a university in St. Louis and would like to see family feedback reviewed.", "Studies at a university in St. Louis"))
    assert " / ".join(statement.problems(said, ASK, RESUME + "\nStudies at a university in St. Louis", POSTING, ROW["company"], ROW["title"], 280)) == ""


# ---------------------------------------------------------------- to be written by the applicant himself


@pytest.mark.parametrize("words", ["Please write this yourself.", "It must be your own original work.", "We want to hear your own voice, not a chatbot.", "No AI please.", "We want to hear from you, not ChatGPT.",
                                   "Responses should be human-written.", "We can tell when a statement is written by AI, so please don’t."])
def test_his_own_words_are_wanted(ctx, words):
    ctx.posting = POSTING.replace(IMG, f"{IMG} {words}")
    with pytest.raises(cover_letter.NoLetter, match="要你自己写"):
        prepare(ctx)
    assert not ctx.llm.asked


@pytest.mark.parametrize("words", ["You will create original work for our social media.", "We use AI to match candidates.", "Experience with AI tools is a plus.", "You will help build a chatbot."])
def test_elsewhere_these_words_are_duties(ctx, words):
    ctx.posting = f"{POSTING}\n{words}"
    assert prepare(ctx).exists()


def test_one_on_file_is_not_used_once_the_employer_says_no(ctx):
    prepare(ctx)
    ctx.posting += "\nPlease do not use AI to write your application."
    with pytest.raises(cover_letter.NoLetter, match="要你自己写"):
        prepare(ctx)


@pytest.mark.parametrize("words, stops", [
    ("Please do not use AI to write your application materials.", True), ("Please do <b>not</b> use ChatGPT for your application.", True), ("<a href=#>Applications written by AI are not accepted</a>", True),
    ("We do not use AI to reject applications.", False), ("AI may help us sort applications.", False)])
def test_the_form_itself_says_it(dayforce, ctx, planned, words, stops):
    page = dayforce(TAKEN, form().replace("<label>First Name", f"<p>{words}</p><label>First Name"))
    if not stops:
        fill(page, ctx)
        assert len(page.evaluate("sent")) == 1
        return
    with pytest.raises(Blocked, match="要你自己写"):
        fill(page, ctx)
    assert page.evaluate("sent") == [] and not ctx.llm.asked


# ---------------------------------------------------------------- what the page shows when the step is done


def test_lost_after_the_upload(dayforce, ctx, planned, monkeypatch):
    page = dayforce(TAKEN)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: page.evaluate("document.querySelector('.ant-upload-list-item-container').remove()"))
    with pytest.raises(Failed, match="又不见了"):
        fill(page, ctx)


def test_the_resume_stays_and_no_other_box_is_touched(dayforce, ctx, planned):
    page = dayforce(TAKEN)
    page.evaluate("h => { document.querySelector('[id$=files_resume]').closest('.ant-upload-wrapper').querySelector('.ant-upload-list').innerHTML = h; }", ITEM % ("r.pdf", "r.pdf"))
    fill(page, ctx)
    assert listed(page, "resume") == ["r.pdf"] and not listed(page, "coverLetter") and page.evaluate("sent.map((x) => x[0])") == ["additionalDocument"]


def test_one_left_there_by_another_job_goes(dayforce, ctx, planned):
    page = dayforce(TAKEN, form(ITEM % (("Alex_Rivera_Statement.docx",) * 2)))
    fill(page, ctx)
    assert page.evaluate("sent.length") == 1 and listed(page) == ["Alex_Rivera_Statement.docx"]
