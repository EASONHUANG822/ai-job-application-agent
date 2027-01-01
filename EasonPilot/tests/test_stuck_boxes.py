"""A pay box that takes a number only, a source
list with other names for the same thing, a click the page swallowed (Seagate), "OTHERS", an employer's question."""
from types import SimpleNamespace

import pytest

from jobagent import config
from jobagent.apply import answers, forms, resume_fill, runner


def profile(posted=None, own=None, **wa):
    p = config.profile()
    return {**p, "defaults": {**p["defaults"], "salary_expectation": "Negotiable", "salary_if_number": own if own is not None else {"hour": 25, "year": 52000}},
            "work_authorization": {**p["work_authorization"], **wa}, **({"posted_pay": posted} if posted else {})}


@pytest.mark.parametrize("label, posted, figure", [
    ("What is your desired base pay?", None, "25"), ("Desired annual base salary", None, "52000"), ("Desired hourly rate", None, "25"),
    ("What is your desired compensation?", {"amount": "24", "per": "hour"}, "24"), ("Desired annual salary", {"amount": "24", "per": "hour"}, "49920"),
    ("Desired hourly rate", {"amount": "62400", "per": "year"}, "30"), ("Desired salary", {"amount": "62400", "per": "year"}, "62400")])
def test_the_figure_for_a_box_that_takes_a_number_only(label, posted, figure):
    assert answers.pay_number(label, "Negotiable", profile(posted)) == figure


def test_only_the_pay_answer_is_turned_into_a_figure():
    assert answers.pay_number("Notice period", "Immediately", profile()) == "" == answers.pay_number("Desired pay", "", profile())
    assert answers.pay_number("Desired pay", "Negotiable", profile(own={})) == ""


@pytest.mark.parametrize("errors, kind, value, filled, left", [
    (["填了但网页上还是空的", None], "text", "Negotiable", ["Negotiable", "25"], None),
    (["填了但网页上还是空的"], "text", "Blue", ["Blue"], "填了但网页上还是空的"),
    (["TimeoutError: Locator.click: Timeout 8000ms exceeded.", None], "combobox", "Banking", ["Banking", "Banking"], None),
    (["下拉框里找不到"], "combobox", "Banking", ["Banking"], "下拉框里找不到")])
def test_a_box_that_did_not_take_the_answer_gets_one_more_try(monkeypatch, errors, kind, value, filled, left):
    tried, results = [], iter(errors)
    monkeypatch.setattr(forms, "fill_field", lambda page, f, v, get: tried.append(v) or next(results))
    monkeypatch.setattr(forms, "close_list", lambda page: None)
    f, it = {"kind": kind, "label": "Desired compensation"}, SimpleNamespace(value=value)
    err = runner._put(SimpleNamespace(wait_for_timeout=lambda ms: None), f, it, SimpleNamespace(profile=profile()), {})
    assert (tried, err) == (filled, left) and (it.value, f.get("picked")) == (("25", "25") if value == "Negotiable" else (value, None))


@pytest.mark.parametrize("label, listed, kept", [
    ("Language", ["Select One", "English", "Spanish"], "English"), ("Native language spoken", ["Select One", "English", "Spanish"], "Chinese"),
    ("Language", ["Select One", "English", "French", "Mandarin", "Spanish"], "Chinese"), ("Language", ["Select One", "French", "Spanish"], "Chinese")])
def test_the_disability_form_is_read_in_english(monkeypatch, label, listed, kept):
    """Workday's CC-305 form asks which language to show it in: English or Spanish. A list of the
    languages one speaks that has no Chinese stays an error: "English" would go beside "Native"."""
    said = lambda v: f"下拉框里找不到 {v!r}（看到的选项：{'、'.join(listed[:6])}）"  # noqa: E731
    monkeypatch.setattr(forms, "fill_field", lambda page, f, v, get: None if v in listed else said(v))
    f, it = {"kind": "combobox", "label": label}, SimpleNamespace(value="Chinese")
    err = runner._put(None, f, it, SimpleNamespace(profile=profile()), {})
    assert (it.value, err is None) == (kept, kept == "English")


ACUITY = ["Acuity Company Website", "Acuity Recruiter contacted me", "Associate Referral", "External Agency", "Job Board - Glassdoor",
          "Job Board - Indeed", "Job Board - Other", "LinkedIn", "Social Media - Facebook"]


def test_the_same_source_under_another_name():
    assert forms.heard_option("Social Media", ACUITY) is None and forms.heard_option("Job Board", ACUITY) == "Job Board - Other"
    assert forms.heard_option("Company Website", ACUITY) == "Acuity Company Website"
    ardent = ["Social Media - Facebook", "Not Listed", "Other - Radio", "Job Board - Monster", "Website - College Alumni Site", "Website - Corporate Website", "Website - Indeed"]
    assert forms.heard_option("Corporate Website", ardent) == "Website - Corporate Website"
    assert not any(forms.heard_option(w, ardent) for w in ("Company Website", "Other", "Social Media", "Job Board", "Careers Page"))
    assert forms.heard_option("Direct Applicant", ["Direct Applicant/Employee Referral"]) is None and forms.heard_option("Job Sites", ["Job Sites and Career Fairs"]) is None
    assert forms.heard_option("Other Social Media", ["Facebook", "Instagram", "LinkedIn", "Other Social Media", "X"]) == "Other Social Media"  # An employer
    assert [c for c in ("Career Boards", "Job Sites", "Career Fair", "Campus / University - Job Board", "Employee Referral") if forms._ONLINE_CATEGORY.search(c)] == ["Career Boards", "Job Sites"]
    assert forms.heard_option("Company Website", ["Other Company Website", "Job Board Company Website"]) is None
    assert forms.heard_option("Company Website", ["CareerBuilder", "Company Web Site"]) == "Company Web Site"  # An employer
    assert forms.heard_option("Job Board", ["Job Board - Indeed", "Job Board - Glassdoor"]) is None


def test_others_is_a_school_that_is_not_listed():
    assert forms.is_unlisted_school("OTHERS") and forms.is_unlisted_school("Other (Provide Name in Next Field)")
    assert not forms.is_unlisted_school("Brothers College") and not forms.is_unlisted_school("Lincoln University")


@pytest.mark.parametrize("needs, wrong", [(False, "No"), (True, "Yes")])
def test_working_without_sponsorship_is_the_question_turned_round(needs, wrong):
    f = {"label": "Can you legally work in the United States without sponsorship?", "kind": "combobox", "options": ["Yes", "No"]}
    p = profile(requires_sponsorship_now_or_future=needs, requires_sponsorship_now=False)
    if needs:  # needed later only, and the question gives no time: the applicant decides
        assert answers._sensitive_conflict(f, "Yes", p) and answers._sensitive_conflict(f, "No", p)
    else:
        assert answers._sensitive_conflict(f, "Yes", p) is None and answers._sensitive_conflict(f, "No", p)


@pytest.mark.parametrize("label, right", [
    ("Candidates must be able to work in the US without sponsorship. Will you now or in the future require sponsorship?", "No"),
    ("Are you able to work for any US employer without sponsorship?", "No"),
    ("Can you work permanently in the United States without sponsorship?", "No"),
    ("Can you work in the U.S. on an ongoing basis without the need for future sponsorship?", "No"),
    ("Can you legally work in the U.S. without sponsorship?", "Yes"), ("Do you have the right to work in the United States without sponsorship?", "Yes")])
def test_the_other_ways_to_ask_about_working_without_sponsorship(label, right):
    """An employer that doesn't sponsor, by the applicant's own table (CLAUDE.md)."""
    f, p = {"label": label, "kind": "combobox", "options": ["Yes", "No"]}, profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False)
    wrong = {"Yes": "No", "No": "Yes"}[right]
    assert answers._sensitive_conflict(f, right, p) is None and answers._sensitive_conflict(f, wrong, p)


def test_nobody_is_made_up_as_a_reference():
    box = lambda i, label, **kw: {"id": i, "label": label, "kind": "text", "value": "", "options": [], **kw}  # noqa: E731
    page = [box("a", "Name"), box("b", "Phone Number"), box("c", "Reference Type", kind="combobox"), box("d", "Years Known")]
    assert answers.of_a_reference(page) == {"a", "b"}
    assert answers.of_a_reference(page[:2]) == set()
    assert answers.of_a_reference([box("z", "First Name"), box("y", "Email"), *page]) == {"a", "b"}  # their own boxes stay theirs
    own = [box("n", "Full name"), box("e", "Email"), box("p", "Phone"), box("f", "Resume", kind="file"), box("r", "Reference Type", kind="combobox")]
    assert answers.of_a_reference(own) == set()
    needed = answers.plan([{**page[0], "required": True}, page[1]], None, profile(), None, None, page=page)
    assert needed.items == [] and len(needed.unknown) == 1
    # An employer (SuccessFactors) asks last, twice; the signature above the two people is the applicant's
    names = ["First Name", "Last Name", "E-Mail Address", "First & Last Name", "Today's Date"]
    person = ["Name", "Company", "Phone Number", "E-Mail Address", "Occupation/Job", "At the time of offer, may we contact your references?"]
    page = [box(str(i), label) for i, label in enumerate(names + person + person)]
    assert answers.of_a_reference(page) == {"5", "6", "7", "8", "9", "11", "12", "13", "14", "15"}
    # Knight Federal, an employer as they are read: Paylocity's upload is on every step
    page = [box("u", "Apply with resume", kind="file"), {**box("a", "Name"), "required": True}, box("e", "Email Address"), box("b", "Phone Number"),
            box("c", "Personal or Work Reference?", kind="combobox", options=["Personal", "Work"]), box("d", "Years Known", kind="combobox")]
    assert answers.of_a_reference(page) == {"a", "e", "b"}
    needed = answers.plan(page[1:4], None, profile(), None, None, page=page)
    assert needed.items == [] and needed.unknown == ["Name（要一位推荐人）"]
    # Western Midstream: "Phone #" comes after "Years Known" and got the applicant's own number
    person = ["Association", "Occupation", "Years Known", "Address", "City / State / Zip", "Phone #", "E-Mail"]
    page = [box(str(i), label) for i, label in enumerate(["Mobile Phone #", "Permanent Address", "Reference Name 1", *person, "Reference Name 2", *person,
                                                          "Electronic Signature (Enter Full Name):", "Today's Date", "Phone #"])]
    assert answers.of_a_reference(page) == {"2", "4", "6", "7", "8", "9", "10", "12", "14", "15", "16", "17"}


def test_the_second_field_of_study_alone_is_the_second_school_s():
    """An employer: everything else was in already, and the LLM gave the first school's field again."""
    from jobagent.apply import resume_fill
    data = {"education": [{"school": "State University", "field": "Statistics"}, {"school": "City College", "field": "Mathematics"}], "experience": []}
    box = lambda i, label, nth=0, value="": {"id": i, "label": label, "kind": "combobox", "prompt": True, "nth": nth, "value": value, "options": []}  # noqa: E731
    page = [box("a", "Education 1 — School or University", 0, "State University"), box("b", "Field of Study", 0, "Statistics"),
            box("c", "Education 2 — School or University", 0, "City College"), box("d", "Field of Study", 1), box("e", "From")]
    assert resume_fill.resolve(page[3:], data, page) == {"d": "Mathematics"}
    assert resume_fill.resolve(page[3:], data) == {}
    page[3]["options"] = ["Accounting", "Agriculture"]  # the prompt shows only its first entries: searched for, not left to the LLM
    assert resume_fill.resolve(page[3:], data, page) == {"d": "Mathematics"}
    page[3]["options"] = []
    # Workday may list the bachelor's school first: by the name above the box, not by its place
    page[0]["value"], page[2]["value"] = page[2]["value"], page[0]["value"]
    assert resume_fill.resolve(page[3:], data, page) == {"d": "Statistics"}
    page[2]["value"] = "Other"
    assert resume_fill.resolve(page[3:], data, page) == {}


def test_an_end_date_that_comes_up_alone_is_the_one_of_the_job_above_it():
    """Koch: it is there only once "Current?" says No, and the LLM gave the first internship's."""
    from jobagent.apply import resume_fill
    data = {"education": [{"school": "State University", "start": "2026-09", "end": "2028-05"}],
            "experience": [{"company": "Robo Inc", "title": "Intern", "start": "2026-04", "end": "2026-07"}, {"company": "Bank", "title": "Analyst", "start": "2023-06", "end": "2023-09"}]}
    box = lambda i, label, value="", kind="text": {"id": i, "label": label, "kind": kind, "nth": 0, "value": value, "options": []}  # noqa: E731
    page = [box("a", "Position Title", "Intern"), box("b", "Company", "ROBO INC"), box("c", "Start Date", "2026-04", "month"), box("d", "End Date", "", "month"),
            box("e", "Current?", "No", "radio"), box("f", "Education (Degree, Certification, Training)", "Master's Degree"), box("g", "End Date", "", "month")]
    assert resume_fill.resolve([page[3]], data, page) == {"d": "2026-07"}
    assert resume_fill.resolve([page[6]], data, page) == {}, "a school's date isn't the job's"
    assert resume_fill.resolve(page[:4], data, page) == {"a": "Intern", "b": "Robo Inc", "c": "2026-04", "d": "2026-07"}
    page[1]["value"] = "Another Company"
    assert resume_fill.resolve([page[3]], data, page) == {}
    data["experience"][0]["end"], page[1]["value"] = "present", "Robo Inc"
    assert resume_fill.resolve([page[3]], data, page) == {}


def _months(*labels):
    """A page of empty boxes; one marked with * is a month box."""
    seen, out = {}, []
    for label in labels:
        name, kind = label.strip("*"), "month" if label.endswith("*") else "text"
        out.append({"id": f"{name} {seen.get(name, 0)}", "label": name, "kind": kind, "nth": seen.get(name, 0), "value": "", "options": []})
        seen[name] = seen.get(name, 0) + 1
    return out


JOB = ["Position Title", "Company", "Start Date*", "End Date*"]


@pytest.mark.parametrize("page, want", [
    ([*JOB, "Certification", "Start Date*", "End Date*"], {"Start Date 0": "2026-04", "End Date 0": "2026-07"}),
    ([*JOB[:3], "Current?", "Education (Degree, Certification, Training)", "Institution/Program", "End Date*"], {"Start Date 0": "2026-04"}),
    ([*JOB, "Are you willing to relocate?", "Start Date*"], {"Start Date 0": "2026-04", "End Date 0": "2026-07"}),
    ([*JOB, "Start Date*", "End Date*"], {"Start Date 0": "2026-04", "End Date 0": "2026-07"}),
    ([*JOB[:3], "Current?", *JOB, "Current?"], {"Start Date 0": "2026-04", "Start Date 1": "2023-06", "End Date 0": "2023-09"}),
    (["Start Date*", "End Date*", "Company", "Position Title"] * 2, {}),   # above their company: not told apart
    (["Company", "Position Title"] * 2 + ["Start Date*", "End Date*"] * 2, {})])
def test_a_month_is_a_job_s_only_inside_its_entry(page, want):
    """A certificate's, a school's and the applicant's own first day got the next internship's months."""
    from jobagent.apply import resume_fill
    data = {"education": [{"school": "State University", "start": "2026-09", "end": "2028-05"}],
            "experience": [{"company": "Robo Inc", "title": "Intern", "start": "2026-04", "end": "2026-07"}, {"company": "Bank", "title": "Analyst", "start": "2023-06", "end": "2023-09"}]}
    fields = _months(*page)
    got = resume_fill.resolve(fields, data, fields)
    assert {k: v for k, v in got.items() if "Date" in k} == want
    for f in fields:  # its job already in, the date is asked for alone
        f["value"] = got.get(f["id"], "") if "Date" not in f["id"] else ""
    alone = [f for f in fields if f["kind"] == "month"]
    assert resume_fill.resolve(alone, data, fields) == want


FIVE = ["Select One", "1 - Beginner", "2 - Classroom Study", "3 - Intermediate", "4 - Advanced", "5 - Fluent"]


def levels(page, p, said=(), kept=(), unknown=()):
    """field id → level, after the LLM `said` {id: value} (and `kept` what was there)."""
    by = {f["id"]: f for f in page}
    out = answers.Plan()
    out.items = [answers.Item(by[k], v, "llm") for k, v in dict(said).items()]
    out.kept = [answers.Item(by[k], v, "llm") for k, v in dict(kept).items()]
    out.unknown = list(unknown)
    answers._set_language_levels(out, page, p, None)
    return {it.field["id"]: it.value for it in out.items if not it.field["label"].startswith("Language")} | ({"unknown": out.unknown} if out.unknown else {})


@pytest.mark.parametrize("options, best, second", [
    (FIVE, "5 - Fluent", "4 - Advanced"), (["Advanced", "Beginner", "Classroom Study", "Fluent", "Intermediate"], "Fluent", "Advanced"),
    (["Beginner", "Intermediate", "Fluent"], "Fluent", "Fluent"),
    (["1 - Beginner", "2 - Intermediate", "3 - Advanced", "4 - Fluent", "5 - Business Fluent"], "5 - Business Fluent", "4 - Fluent"),
    (["Classroom Study / Beginner", "Elementary Proficiency", "Full Professional Proficiency", "Limited Working Proficiency",
      "Native,Bilingual, or Fluent Proficiency", "Professional Working Proficiency"], "Native,Bilingual, or Fluent Proficiency", "Full Professional Proficiency"),
    (["Yes", "No"], None, None), (["Superb", "Fluent"], None, None), (["Select One", "Average", "Excellent", "Not Qualified"] * 2, "Excellent", "Excellent"),
    (["Fluent", "Proficient", "Somewhat Proficient", "Not Proficient"], "Fluent", "Proficient"), (["Poor", "Fair", "Good", "Excellent"], "Excellent", "Good"),
    (["Select One", "Advanced", "Beginner", "Fluent", "Intermediate"] * 2, "Fluent", "Advanced")])
def test_language_levels_go_by_the_language_above(options, best, second):
    """Kept by place on the page, the answers changed languages when English came first."""
    box = lambda i, label, value="", opts=(): {"id": i, "label": label, "kind": "combobox", "value": value, "options": list(opts)}  # noqa: E731
    p = {"language_levels": {"Chinese": "highest", "English": "advanced"}}
    for first, other in (("English", "Chinese"), ("Chinese", "English")):
        page = [box("l1", "Language", first), box("a", "Overall", "", options), box("l2", "Language", other), box("b", "Overall", "", options), box("c", "Reading", "", options)]
        want = {"English": second, "Chinese": best}
        assert levels(page, p) == ({"a": want[first], "b": want[other], "c": want[other]} if best else {})
    assert levels([box("a", "Overall", "", options)], p) == {}
    assert not answers._shareable(box("l", "Language", "", ["English", "Chinese"]))
    assert not answers._shareable(box("a", "Overall", "", FIVE))


def test_language_levels_follow_the_language_planned_now():
    box = lambda i, label, value="", opts=(): {"id": i, "label": label, "kind": "combobox", "value": value, "options": list(opts)}  # noqa: E731
    p = {"language_levels": {"Chinese": "highest", "English": "advanced"}}
    page = [box("l1", "Language", "Chinese"), {**box("n", "I am fluent in this language."), "kind": "checkbox_single"}, box("a", "Overall", "", FIVE),
            box("l2", "Language", "English"), box("b", "Overall", "", FIVE)]
    right = {"a": "4 - Advanced", "b": "5 - Fluent"}
    assert levels(page, p, {"l1": "English", "l2": "Chinese"}) == right  # the names change places in this very round
    assert levels(page, p, {"l1": "English", "l2": "Chinese", "a": "5 - Fluent", "b": "4 - Advanced"}) == right  # whatever the LLM says
    assert levels(page, p, {"l1": "English", "l2": "Chinese"}, unknown=["Overall", "Overall（选项里没有 'Working knowledge'）"]) == right
    page[2]["value"], page[4]["value"] = "5 - Fluent", "4 - Advanced"
    assert levels(page, p, {"a": "4 - Advanced", "b": "5 - Fluent"}) == {"n": True}  # right already; and the native language is ticked as fluent: not touched
    # a skill's own level, and the site's language menu at the top
    page = [box("l", "Language", "English"), box("s", "Skill", "Excel"), box("a", "Proficiency", "", FIVE)]
    assert levels(page, p) == {}
    page = [box("l", "Language", "English"), box("a", "Overall", "", ["Fluent", "Less than fluent", "None"])]
    assert levels(page, p) == {}


def test_a_word_in_front_makes_it_another_major():
    """An employer: "Healthcare Business Analytics" was taken for "Business Analytics"."""
    own = lambda *o: forms.own_major("Business Analytics", list(o))  # noqa: E731
    assert own("Healthcare Business Analytics", "Finance") is None
    assert own("Healthcare Business Analytics", "Business Analytics") == "Business Analytics"
    for o in ("Business Analytics (MS)", "Statistics / Business Analytics", "Information Systems and Business Analytics", "Applied Business Analytics"):
        assert own(o) == o
    for o in ("Master of Science Business Analytics", "Master's Business Analytics", "52.1301 Business Analytics", "Business > Business Analytics", "(BA) Business Analytics"):
        assert own(o) == o
    assert own("MBA in Business Analytics") is None
    assert forms.own_major("Mathematics and Applied Mathematics", ["Mathematics", "Finance"]) == "Mathematics"


def test_a_listed_major_never_falls_back_to_a_near_one(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"degree": "M.S. in Business Analytics, Financial Technology Analytics concentration", "field_alternatives": ["Business", "Finance"]}]})
    f = {"id": "m", "label": "Major", "kind": "select", "value": ""}
    pick = lambda value, *o: forms.major_pick(f, value, list(o))  # noqa: E731
    near = "Healthcare Business Analytics"
    assert pick("Business Analytics", near, "Finance") == (True, "Finance")
    assert pick(near, near, "Business", "Finance") == (True, "Business")  # the LLM named it itself
    assert pick("Business Analytics", near, "Other") == pick(near, near, "Other") == (True, None)
    assert pick("MBA in Business Analytics", "MBA in Business Analytics", "Finance") == (True, "Finance")
    assert pick("Business Analytics", near, "Business Analytics (MS)") == (True, "Business Analytics (MS)")
    assert pick("Mathematics", "Mathematics") == (False, None)
    assert forms.major_pick({**f, "label": "Degree"}, "Business Analytics", [near]) == (False, None)


MASTER = {"school": "State University", "degree": "M.S. in Business Analytics", "level": "master", "field": "Business Analytics", "start": "2026-08", "end": "2099-12"}
BACHELOR = {"school": "City College", "degree": "B.S. in Mathematics", "level": "bachelor", "field": "Mathematics and Applied Mathematics", "start": "2021-09", "end": "2025-06"}


@pytest.mark.parametrize("school, options, want", [
    (MASTER, ["MS in Business Analytics", "MS in Nursing", "Other"], "MS in Business Analytics"),
    (MASTER, ["BS in Business Analytics", "Other"], None), (MASTER, ["BS in Business Analytics", "MS in Mathematics"], None),
    (MASTER, ["Minor in Business Analytics", "Certificate in Business Analytics", "Minor in Mathematics", "Other"], None),
    (MASTER, ["Bachelor's Degree", "Master's Degree or Certificate"], "Master's Degree or Certificate"), (BACHELOR, ["MS in Mathematics", "Minor in Mathematics", "Other"], None), (BACHELOR, ["MS in Mathematics", "BS in Mathematics"], "BS in Mathematics"),
    # An employer: "Masters Certificate" was taken for the M.S., with "MA/MS" in the list
    *[(MASTER, o, "MA/MS") for o in (["Associates", "BA/BS", "MA/MS", "Masters Certificate", "PhD"], ["Masters Certificate", "MA/MS", "MBA"])],
    (BACHELOR, ["Associates", "BA/BS", "MA/MS", "Masters Certificate", "PhD"], "BA/BS"), (MASTER, ["MA/MS", "MS"], "MS"),
    (MASTER, ["Master's Certificate", "BA/BS", "Other"], None), (MASTER, ["MS/MBA", "Graduate Certificate"], None),
    (MASTER, ["Bachelor's Degree/Certificate", "Master's Degree/Certificate", "PhD"], "Master's Degree/Certificate"),
    (BACHELOR, ["Bachelor's Degree/Certificate", "Master's Degree/Certificate", "PhD"], "Bachelor's Degree/Certificate")])
def test_a_degree_that_names_a_major_must_be_this_school_s(monkeypatch, school, options, want):
    from jobagent.apply import resume_fill
    f = {"id": "d", "label": "Degree", "kind": "select", "value": "", "options": options}
    assert resume_fill._edu_value(f, "degree", school) == want
    # and with the school's name on the page ("Education 1 — Degree", Workday)
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"education": [school]})
    page = [{"id": "s", "label": "Education 1 — School or University", "kind": "text", "value": school["school"], "options": []}, {**f, "label": "Education 1 — Degree"}]
    got = answers._education_by_school(page, {"resume": "SDE"})
    assert (got["d"].value if "d" in got else None) == want


def test_pick_school_is_a_question_about_the_applicants_school():
    assert answers._WHICH_SCHOOL.search("Pick school:") and answers._WHICH_SCHOOL.search("Please select your university *")
    assert not answers._WHICH_SCHOOL.search("Please select your high school") and not answers._WHICH_SCHOOL.search("Select school year")


def test_no_module_defines_a_name_twice():
    """An edit doubled half of answers.py, and a second pattern of the same name took the first one's place."""
    import ast
    from collections import Counter
    for path in sorted((config.ROOT / "src" / "jobagent").rglob("*.py")):
        names = Counter()
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names[node.name] += 1
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                names.update(t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name))
        assert not (twice := [n for n, c in names.items() if c > 1]), f"{path.name}: {twice}"


def test_no_module_uses_a_name_it_never_gets():
    """A name was used and its import forgotten, which only shows on the page that needs it."""
    import ast
    import builtins
    for path in [*(config.ROOT / "src" / "jobagent").rglob("*.py"), *(config.ROOT.parent / "找岗位").glob("*.py")]:
        used, bound = {}, {*dir(builtins), "__file__", "__name__", "__doc__"}
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Name):
                if isinstance(n.ctx, ast.Load):
                    used.setdefault(n.id, n.lineno)
                else:
                    bound.add(n.id)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bound.add(n.name)
            elif isinstance(n, ast.arg):
                bound.add(n.arg)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                bound.update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
                bound.add(n.name)
            elif isinstance(n, ast.MatchMapping) and n.rest:
                bound.add(n.rest)
        assert not (lost := {k: v for k, v in used.items() if k not in bound}), f"{path.name}: {lost}"


def test_another_schools_gpa_goes_in_the_first_pass():
    """An employer: cleared only on the way to Submit, and Workday then lost the master's entry."""
    from jobagent.apply import resume_fill
    f = {"id": "g", "label": "Overall Result (GPA)", "kind": "text", "value": "3.82"}
    none, some = {"school": "City College", "gpa": None}, {"school": "State University", "gpa": "3.82/4.00"}
    base = next(b for b in ("overall result gpa", "gpa", "overall result") if resume_fill._EDU["gpa"].match(b))
    assert resume_fill._edu_value(f, base, none) == "" and resume_fill._edu_value(f, base, some) == "3.82"
    assert resume_fill._edu_value({**f, "value": ""}, base, none) is None and resume_fill._edu_value({**f, "required": True}, base, none) is None


@pytest.mark.parametrize("label, right", [
    ("Are you currently on a sponsored visa or temporary work authorization?", "Yes"), ("Are you on a temporary visa?", "Yes"),
    ("Will you require a sponsored visa or temporary work authorization?", "No"), ("Do you now or in the future require visa sponsorship?", "No")])
def test_being_on_a_temporary_status_is_not_needing_sponsorship(label, right):
    """One run answered Yes and was stopped, the next answered No and was stopped too."""
    f = {"label": label, "kind": "buttons", "options": ["Yes", "No"]}
    p = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False, on_temporary_status=True)
    wrong = {"Yes": "No", "No": "Yes"}[right]
    assert answers._sensitive_conflict(f, right, p) is None
    if "sponsor" in label:
        assert answers._sensitive_conflict(f, wrong, p)


@pytest.mark.parametrize("label", [
    "Are you currently on a temporary visa that will require sponsorship in the future?", "Are you currently on a sponsored visa (e.g. H-1B)?",
    "Are you currently on a temporary work authorization and will you require sponsorship to continue working?",
    "Are you currently on a temporary work authorization (EAD, OPT or CPT)?", "Are you currently in a temporary employment status with BMW?"])
def test_a_longer_or_narrower_visa_question_is_not_the_bmw_one(label):
    """These ask something else, so the an employer answer must not reach them."""
    assert not answers._ON_TEMPORARY.search(label)
    assert answers._ON_TEMPORARY.search("Are you currently on a sponsored visa or temporary work authorization? *")


def test_read_speak_and_write_are_levels():
    """Dana-Farber asks Read / Speak / Write: the native language went in one step too low."""
    box = lambda i, label, value="", opts=(): {"id": i, "label": label, "kind": "combobox", "value": value, "options": list(opts)}  # noqa: E731
    p = {"language_levels": {"Chinese": "highest", "English": "advanced"}}
    page = [box("l1", "Language", "Chinese (Mandarin)")] + [box(k, k, "Advanced", ["Beginner", "Intermediate", "Advanced", "Fluent"]) for k in ("Read", "Speak", "Write", "Understand")]
    assert levels(page, p) == {k: "Fluent" for k in ("Read", "Speak", "Write", "Understand")}
    # a word for the bottom of the list that isn't known must not leave it all to the LLM; the page has "I am fluent in this language." in between
    for low in ("Beginning", "Minimal", "Some", "Unable"):
        page = [box("l1", "Language", "Chinese (Mandarin)"), {"id": "ok", "label": "I am fluent in this language.", "kind": "checkbox_single", "value": False}] + \
               [box(k, k, "", ["Select One", low, "Intermediate", "Advanced", "Fluent"]) for k in ("Read", "Speak", "Write")]
        assert {k: v for k, v in levels(page, p).items() if k != "ok"} == {k: "Fluent" for k in ("Read", "Speak", "Write")}
    listed = ["Minimal", "Intermediate", "Advanced", "Fluent"]
    assert answers._level(listed, "advanced") == "Advanced"
    # nothing is guessed when the unknown word may be the top one, or the known ones don't reach it
    for unsure in (["Advanced", "Fluent", "Superior"], ["Advanced", "Fluent", "C2"], ["Minimal", "Intermediate", "Advanced"], ["Minimal", "Expert", "Fluent"], ["Low", "Medium", "High"], ["Minimal", "Intermediate", "Fluent"]):
        assert answers._level(unsure, "highest") is None, unsure
    # words that only begin like them
    assert not any(answers._LEVEL_BOX.match(x) for x in ("written warning", "write your name", "speaker", "read and agree", "understanding of excel"))


FIRMS = ["Select an option", "Other", "Apple", "Box", "Micron", "Western Digital"]


def entry(options, kind="select", **more):
    return [{"id": "c", "kind": kind, "label": "Company", "value": "", "options": options, "required": True, "nth": 0, **more},
            {"id": "t", "kind": "text", "label": "Job Title", "value": "", "nth": 0}]


@pytest.mark.parametrize("company, options, more, want", [
    ("Robo Inc", FIRMS, {}, "Other"), ("Micron", FIRMS, {}, "Micron"), ("Robo Inc", ["Apple", "My employer", "Not listed"], {}, "Not listed"),
    ("Robo Inc", ["Apple", "Box"], {}, "Robo Inc"),  # nothing there to say so: stops, as before
    ("Robo Inc", ["Apple", "Other Apple company"], {}, "Robo Inc"),
    ("Robo Inc", FIRMS, {"kind": "combobox", "searches": True}, "Robo Inc"),  # perhaps read in part only: looked for first
    ("Robo Inc", [], {"kind": "text"}, "Robo Inc")])
def test_an_employer_the_list_lacks_is_other(company, options, more, want):
    """Sandisk: sixty firms of its trade, and "If your current or previous employer isn't listed, please select 'Other'"."""
    data = {"experience": [{"company": company, "title": "Intern", "start": "2026-04", "end": "2026-07"}]}
    assert resume_fill.resolve(entry(options, **more), data) == {"c": want, "t": "Intern"}


STEPS = ["Select an option", "Less than 2.0", "2.1-2.5", "2.6-2.9", "3.0-3.4", "3.5 and above"]


@pytest.mark.parametrize("mark, options, want", [
    ("3.82", STEPS, "3.5 and above"), ("3.5", STEPS, "3.5 and above"), ("3.20", STEPS, "3.0-3.4"), ("1.9", STEPS, "Less than 2.0"),
    ("3.45", STEPS, None), ("2.0", STEPS, None),  # between two ranges: not the program's to round
    ("3.5", ["3.0 to 3.5", "3.5 to 4.0"], None), ("3.5", ["3.0 \u2013 3.5", "Above 3.5"], "3.0 \u2013 3.5"), ("3.82", ["Below 3.0", "3.0+"], "3.0+"),
    ("3.82", ["Below 60", "60 - 80", "80 and above"], None),  # in percent
    ("3.82", ["First class", "Second class"], None), ("3.82", ["3.5/4.0", "3.9/4.0"], None), ("91", STEPS, None)])
def test_a_gpa_is_put_into_its_range(mark, options, want):
    """Sandisk has no "3.82" in its list, and the form was given up over it."""
    assert resume_fill.gpa_range(mark, options) == want


def test_a_schools_gpa_from_a_list():
    page = lambda kind, options: [{"id": "s", "kind": "text", "label": "Institution", "value": "", "nth": 0},  # noqa: E731
                                  {"id": "g", "kind": kind, "label": "GPA", "value": "", "options": options, "required": True, "nth": 0}]
    data = {"education": [{"school": "Riverton University", "gpa": "3.82/4.00"}]}
    got = lambda kind, options: resume_fill.resolve(page(kind, options), data).get("g")  # noqa: E731
    assert got("select", STEPS) == "3.5 and above" and got("select", ["3.90", "3.82", "3.92"]) == "3.82" and got("text", []) == "3.82"
    assert got("select", ["First class", "Second class"]) is None  # the planner's
    assert resume_fill.resolve(page("select", STEPS), {"education": [{"school": "Riverton University"}]}) == {"s": "Riverton University"}  # none given: not made up
