"""总核对说清楚是哪道题有问题，下次只重新作答那几道。"""
import pytest

import board  # noqa: F401  先把 EasonPilot 放进路径
import final_check
from jobagent.apply import answers, runner


class LLM:
    def __init__(self, reply):
        self.reply = reply

    def json_chat(self, system, user, max_tokens):
        return self.reply


def test_stop_names_its_questions(monkeypatch):
    monkeypatch.setattr(final_check.config, "profile", lambda: {})
    monkeypatch.setattr(final_check.config, "settings", lambda: {})
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(answers, "facts_text", lambda p: "")
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: "")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    job = {"company": "Acme", "title": "Intern", "location": "", "url": "", "jd": ""}
    sheet = {"files": [{"label": "Resume", "what": "resume", "file": "r.pdf"}], "fields": [], "page_title": "", "text": ""}
    reply = {"stop": [{"why": "问答里写错了公司名", "fields": ["Why us?"]}, {"why": "岗位只收公民", "fields": []}, "没按格式说的"], "notes": ["提醒"]}
    stop, notes = final_check.check(job, {}, sheet, LLM(reply))
    assert stop == ["问答里写错了公司名", "岗位只收公民", "没按格式说的"] and notes == ["提醒"]
    assert [s.fields for s in stop] == [["Why us?"], [], None]
    assert final_check.summary(stop, notes) == "有问题：问答里写错了公司名；岗位只收公民；没按格式说的。提醒：提醒"


def test_the_checker_is_told_what_was_sent_to_this_company(monkeypatch):
    """“以前投过我们吗”照记录答了 Yes，总核对看不到记录，当成编的拦下了。"""
    for name, value in (("profile", lambda: {}), ("settings", lambda: {})):
        monkeypatch.setattr(final_check.config, name, value)
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(answers, "facts_text", lambda p: "")
    monkeypatch.setattr(answers, "applied_note", lambda company: "December 26, 2026: Data Intern" if company == "Acme" else "")
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: "")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    llm, sheet = LLM({"stop": [], "notes": []}), {"files": [{"label": "Resume", "what": "resume", "file": "r.pdf"}], "fields": [], "page_title": "", "text": ""}
    told = []
    llm.json_chat = lambda system, user, max_tokens: told.append(user) or llm.reply
    job = {"company": "Acme Holdings page", "title": "Intern", "location": "", "url": "", "jd": ""}
    for row in ({"company": "Acme"}, {}):
        assert final_check.check(job, row, sheet, llm) == ([], [])
    assert "already sent to Acme: December 26, 2026: Data Intern" in told[0] and "already sent to Acme Holdings page: none" in told[1]


def test_the_instructions_are_the_same_text_for_every_job(monkeypatch):
    """说明里夹着这个岗位的工资和简历，Claude 存着的那份就用不上，九万多字每个岗位都重读一遍。"""
    profile = {**final_check.config.profile(), "resumes": {}}
    for name, value in (("profile", lambda: profile), ("settings", lambda: {})):
        monkeypatch.setattr(final_check.config, name, value)
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: f"- Experience: {row['resume']} work")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    llm, told = LLM({"stop": [], "notes": []}), []
    llm.json_chat = lambda system, user, max_tokens: told.append((system, user)) or llm.reply
    sheet = {"files": [{"label": "Resume", "what": "resume", "file": "r.pdf"}], "fields": [], "page_title": "", "text": ""}
    for company, resume, jd in (("Acme", "BA", "Pay: $23 - $25/hour."), ("Globex", "DS", "Pay: $30 - $32/hour."), ("Initech", "BA", "")):
        assert final_check.check({"company": company, "title": "Intern", "location": "", "url": "", "jd": jd}, {"company": company, "resume": resume}, sheet, llm) == ([], [])
    assert len({system for system, _ in told}) == 1
    a, b, c = (user for _, user in told)
    assert "$24 per hour" in a and "BA work" in a and "$31 per hour" in b and "DS work" in b and "expectation for this job" not in c


def test_pay_is_read_where_it_is_written(monkeypatch):
    """Freeman：公司网页那一页只是表格，读到的“正文”里没有工资；总表存的正文里写着 $25。两边写的不一样时，以公司网页今天写的为准。"""
    profile = {**final_check.config.profile(), "resumes": {}}
    for name, value in (("profile", lambda: profile), ("settings", lambda: {})):
        monkeypatch.setattr(final_check.config, name, value)
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: "")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    llm, told = LLM({"stop": [], "notes": []}), []
    llm.json_chat = lambda system, user, max_tokens: told.append(user) or llm.reply
    for page, jd in (("First Name Last Name Submit", "Pay Rate: $25 per hour"), ("Pay: $20 - $24/hour.", "Pay Rate: $25 per hour"), ("First Name", "Competitive pay")):
        sheet = {"files": [{"label": "Resume", "what": "resume", "file": "r.pdf"}], "fields": [], "page_title": "", "text": "", "posting": page}
        assert final_check.check({"company": "Acme", "title": "Intern", "location": "", "url": "", "jd": jd}, {"company": "Acme", "resume": "BA"}, sheet, llm) == ([], [])
    assert "$25 per hour, the middle" in told[0] and "$22 per hour, the middle" in told[1] and "expectation for this job" not in told[2]
    assert "page today" in told[1] and "Pay: $20 - $24/hour." in told[1] and "page today" not in told[0] + told[2]  # 数不一样时，网页上的原话也给核对看


def test_the_checker_reads_every_confirmed_resume(monkeypatch, tmp_path):
    """“带领四人小组”写在上传的简历里，总核对只看得到整理过的数据，当成编的拦下了。"""
    texts = {"da.pdf": "Led a team of four", "ds.pdf": "Seven classifiers", "no.pdf": "Not confirmed yet"}
    monkeypatch.setattr(final_check.config, "ROOT", tmp_path)
    monkeypatch.setattr(final_check, "PdfReader", lambda p: type("R", (), {"pages": [type("P", (), {"extract_text": lambda self: texts[p.name]})()]})())
    for name in texts:
        (tmp_path / name).write_text("x")
    got = final_check.resume_texts({"resumes": {"BA": {"pdf": "da.pdf", "reviewed": True}, "DS": {"pdf": "ds.pdf"}, "X": {"pdf": "no.pdf", "reviewed": False}, "Y": {"pdf": "gone.pdf"}}})
    assert "Led a team of four" in got and "Seven classifiers" in got and "Not confirmed" not in got
    assert final_check.resume_texts({}) == "(none)"


JD = "Hex is hiring a data intern for Summer 2027. " + "You will build dashboards and talk to customers about them. " * 6 + "You plan to graduate in December 2027 or in 2028."
ONLY = "We are only considering Juniors/Rising Seniors for our current internship openings."


class Gate:
    """假的大模型：记下问了几次、问了什么，照给定的答。"""
    def __init__(self, *problems, who=""):
        self.asked, self.reply = [], {"complete": True, "problems": [dict(zip(("kind", "verdict", "quote", "why"), p)) for p in problems], "who_may_apply": who}

    def json_chat(self, system, user, **kw):
        self.asked.append(user)
        return self.reply


def _page(monkeypatch, llm, posting="", fields=(), jd=JD):
    monkeypatch.setattr(final_check.config, "profile", lambda: {
        "education": [{"degree": "Master of Science", "level": "master", "end": "2027-12", "expected": True}],
        "work_authorization": {"us_citizen_or_permanent_resident": False, "visa_status": "F-1"}})
    job = {"company": "Hex", "title": "Data Intern", "location": "", "jd": jd}
    return final_check.check_page(job, {"posting": posting, "fields": list(fields)}, llm)


def test_a_condition_printed_only_on_the_form_stops_the_application(monkeypatch):
    llm = Gate(("degree", "fail", ONLY, "只收大三和即将升大四的本科生"))
    stop, notes = _page(monkeypatch, llm, JD, [{"label": "Graduation Year", "note": ONLY}])
    assert len(stop) == 1 and ONLY in stop[0] and "只收大三" in stop[0] and notes == []
    assert ONLY in llm.asked[0]
    # 招聘系统没给出正文时，用总表的 JD 加上申请表里的话
    assert _page(monkeypatch, Gate(("degree", "fail", ONLY, "x")), "", [{"label": "Graduation Year", "note": ONLY}])[0]


def test_nothing_new_on_the_page_is_not_asked_again(monkeypatch):
    llm = Gate(("degree", "fail", "You plan to graduate in December 2027 or in 2028.", "x"))
    asks = [{"label": "Are you currently pursuing a Bachelor's degree at an accredited university?*", "note": "Please choose the degree you are pursuing."},
            {"label": "Will you, now or in the future, require sponsorship for employment visa status (e.g. H-1B visa status)?", "note": ""},
            {"label": "Highest degree", "note": "Only select No degree if you are not enrolled and have not previously earned a degree."},
            {"label": "I am a U.S. citizen", "note": ""}]
    eeo = JD + "\nWe hire without regard to race, citizenship or age.\nSenior Software Engineer, Payments Platform\nReply STOP to opt out of future messaging."
    assert _page(monkeypatch, llm, eeo, asks) == ([], []) and llm.asked == []


def test_what_the_gate_already_judged_is_not_overturned(monkeypatch):
    """总表 JD 里就有的那句关卡判过了，本人也可能已经点头；这里再判一次不同，不能翻案。"""
    old = "You plan to graduate in December 2027 or in 2028."
    page = JD + "\nThe internship lasts 12 weeks in our San Francisco office."
    assert _page(monkeypatch, Gate(("graduation", "fail", old, "x")), page) == ([], [])


def test_only_a_plain_hard_condition_stops(monkeypatch):
    for line, problem in ((f"Rising seniors are preferred for this internship role.", ("degree", "fail", "Rising seniors are", "x")),
                          ("Ideally you are enrolled in a Bachelor's program right now.", ("degree", "fail", "enrolled in a Bachelor's program", "x")),
                          ("Candidates must be enrolled in a relevant university program.", ("degree", "unclear", "must be enrolled in a relevant university program", "x")),
                          ("You are pursuing a degree in mechanical engineering.", ("major", "fail", "a degree in mechanical engineering", "x"))):
        stop, notes = _page(monkeypatch, Gate(problem), f"{JD}\n{line}")
        assert stop == [] and len(notes) == 1, line
    # 模型编出来的原句，页面上没有，不能停
    assert _page(monkeypatch, Gate(("status", "fail", "U.S. citizens only please", "x")), JD + "\nThe internship lasts 12 weeks in our office.")[0] == []
    # 要求写成短句、没有主语的，也是条件，不是在问
    assert _page(monkeypatch, Gate(("degree", "fail", "Are currently enrolled in a Bachelor's program", "x")), JD + "\n- Are currently enrolled in a Bachelor's program")[0]
    # 页面上今天多出来的一句，明确不符合
    line = "Applicants must be U.S. citizens to be considered for this role."
    assert _page(monkeypatch, Gate(("status", "fail", line, "只收公民")), f"{JD}\n{line}")[0] == [f"硬性条件不符合：只收公民（页面原句：“{line}”）"]


def test_a_stop_on_the_page_ends_the_check_there(monkeypatch):
    monkeypatch.setattr(final_check, "check_page", lambda job, sheet, llm=None: (["硬性条件不符合：x"], ["y"]))
    monkeypatch.setattr(final_check.config, "profile", lambda: {})
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    sheet = {"files": [{"label": "Resume", "what": "resume", "file": "r.pdf"}], "fields": []}
    assert final_check.check({}, {}, sheet, None) == (["硬性条件不符合：x"], ["y"])


def test_a_question_that_explains_itself_is_not_a_condition():
    """某公司：题里自己把 CPT 算作担保，照规矩答 Yes 照投，不是条件。"""
    ask = ("At any time in the future, will you require employer sponsorship to legally work in the United States "
           "(e.g. CPT/OPT would require visa; F-1 OPT EAD holders may require sponsorship)?")
    assert final_check.form_conditions([{"label": ask, "note": ""}]) == ""
    note = "This program is only open to rising seniors."
    assert final_check.form_conditions([{"label": ask, "note": note}]) == note


LETTER = {"label": "Cover Letter", "what": "cover_letter", "file": "Alex_Rivera_Cover_Letter.pdf", "text": "Dear Hiring Team, I screened 14,005 records."}


def test_the_checker_reads_the_letter_that_is_sent_along(monkeypatch):
    monkeypatch.setattr(final_check.config, "profile", lambda: {})
    monkeypatch.setattr(final_check.config, "settings", lambda: {})
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(answers, "facts_text", lambda p: "")
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: "")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    job = {"company": "Acme", "title": "Intern", "location": "", "url": "", "jd": ""}
    resume = {"label": "Resume", "what": "resume", "file": "r.pdf"}
    asked = []

    class Reads(LLM):
        def json_chat(self, system, user, max_tokens):
            asked.append(user)
            return self.reply
    says = Reads({"stop": [{"why": "求职信里的公司名写错了", "fields": ["Cover Letter"]}], "notes": []})
    stop, _ = final_check.check(job, {}, {"files": [resume, LETTER], "fields": []}, says)
    assert stop[0].fields == ["Cover Letter"] and "<cover_letter>\nDear Hiring Team, I screened 14,005 records.\n</cover_letter>" in asked[0]
    final_check.check(job, {}, {"files": [resume], "fields": []}, says)
    assert "cover_letter" not in asked[1] and "Cover letter" not in asked[1]  # 没有求职信，和以前一字不差


def test_a_letter_that_cannot_be_read_stops_and_never_stands_in_for_the_resume():
    resume = {"label": "Resume", "what": "resume", "file": "r.pdf"}
    assert final_check.check_files([resume, LETTER], "r.pdf") == [] == final_check.check_files([resume], "r.pdf")
    assert "读不到它的正文" in final_check.check_files([resume, {**LETTER, "text": ""}], "r.pdf")[0]
    assert final_check.check_files([LETTER], "r.pdf") == ["没有看到上传了简历"]


PAPER = {"label": "Additional Documents", "what": "statement", "file": "Alex_Rivera_Statement.docx", "text": "I hope to learn how camper feedback is reviewed."}


def test_the_checker_reads_the_statement_a_posting_asks_everybody_for():
    """某公司：短文没进 Files，总核对说“缺这份文档”。现在看得到文件名和全文；招聘方自己在问兴趣，写兴趣不算编。"""
    resume = {"label": "Import Resume", "what": "resume", "file": "r.pdf"}
    assert final_check.check_files([resume, PAPER], "r.pdf") == []
    assert "启事要的短文（Additional Documents），但读不到它的正文" in final_check.check_files([resume, {**PAPER, "text": " "}], "r.pdf")[0]
    assert final_check.check_files([PAPER], "r.pdf") == ["没有看到上传了简历"]
    told = final_check.statements([resume, LETTER, PAPER])
    assert "<statement>\nI hope to learn how camper feedback is reviewed.\n</statement>" in told and "Alex_Rivera_Statement.docx" in told and "personal story" in told
    assert "14,005" not in told and "camper" not in final_check.letters([resume, LETTER, PAPER]) and final_check.statements([resume, LETTER]) == ""


@pytest.mark.parametrize("papers", [[PAPER], []])
def test_the_statement_stands_beside_the_list_of_files(monkeypatch, papers):
    for name, value in (("profile", {}), ("settings", {})):
        monkeypatch.setattr(final_check.config, name, lambda value=value: value)
    monkeypatch.setattr(final_check, "knowledge", lambda p: "")
    monkeypatch.setattr(answers, "job_profile", lambda p, row: p)
    monkeypatch.setattr(answers, "facts_text", lambda p: "")
    monkeypatch.setattr(final_check.audit, "_resume_summary", lambda row: "")
    monkeypatch.setattr(runner, "resolve_file", lambda *a: final_check.Path("r.pdf"))
    asked = []

    class Reads(LLM):
        def json_chat(self, system, user, max_tokens):
            asked.append(user)
            return {"stop": [], "notes": []}
    job = {"company": "Acme", "title": "Intern", "location": "", "url": "", "jd": ""}
    final_check.check(job, {}, {"files": [{"label": "Import Resume", "what": "resume", "file": "r.pdf"}, *papers], "fields": []}, Reads(""))
    assert ("Additional Documents: Alex_Rivera_Statement.docx" in asked[0]) is bool(papers) is ("<statement>" in asked[0])  # 没有短文，和以前一字不差


def test_a_waiver_answered_not_applicable_was_not_signed():
    """“California Applicants only … I waive my right …”答的是“不适用”，总核对却停下要他同意。"""
    waives = "By checking the following box, I waive my right to receive copies of public records obtained by the Company."
    ask = {"label": "California Applicants only: I understand. " + waives, "kind": "combobox", "value": "Not applicable"}
    def stops(*fields, text=ask["label"] + "* Not applicable", binds=waives + "*", more=()):
        return final_check.check_agreements({"company": "Nowhere Inc"}, {"binds": [binds], "fields": list(fields), "text": "", "printed": [text, *more]})
    assert not stops(ask) and not stops(ask, more=["Review " + ask["label"] + "* Not applicable"]), "the Review page prints it again, with the answer"
    assert stops(ask, more=[waives + " First & Last Name"]), "a signature on another page"
    assert stops({**ask, "value": "Yes"}) and stops({"label": "Pronouns", "kind": "combobox", "value": "N/A"})
    assert stops(ask, {**ask, "value": "I agree"}), "asked twice, agreed to once"
    assert stops({**ask, "kind": "text", "label": waives + " Middle Name (N/A if none)", "value": "N/A"})
    assert stops(ask, text=f"{ask['label']} … {waives} First & Last Name"), "printed once more above a signature"
    assert stops(ask, text=None) and stops(ask, text=""), "a page that couldn't be read"
    either = "By checking the following box or submitting this application, I waive my right to a trial by jury."
    assert stops({**ask, "label": either}, text=either + " Not applicable", binds=either)
    for way in ("or clicking Next", "or typing my name below", "or accepting employment", "below and signing", ", or clicking Next", ", typing my name below, or accepting employment"):
        either = f"By checking the following box {way}, I waive my right to a trial by jury."
        assert stops({**ask, "label": either}, text=either + " Not applicable", binds=either), way
    trial = "By submitting this application, I waive my right to a trial by jury."
    q = {"label": trial + " Do you live in California?", "kind": "combobox", "value": "Not applicable"}
    assert stops(q, text=q["label"], binds=trial), "binds whatever is picked"


def test_a_list_with_one_option_is_said_to_have_no_other():
    """GoFundMe：“最感兴趣的方向”只有一个选项，五个方向写在一起；总核对以为是全选了，拦下。"""
    f = {"label": "Which discipline interests you most?", "kind": "combobox", "value": "Frontend, iOS", "required": True, "note": "", "options": ["Frontend, iOS"]}
    assert "the only option on the site's list" in final_check._lines([f])
    assert "(options: Frontend, iOS | Other)" in final_check._lines([f | {"options": ["Frontend, iOS", "Other"]}])
    assert "were not recorded" in final_check._lines([f | {"options": []}])
    many = final_check._lines([f | {"value": "O3", "options": [f"O{i}" for i in range(40)]}])  # 只列前 25 个，要说后面还有
    assert "O24 | … 15 more)" in many and "more" not in final_check._lines([f | {"options": [f"O{i}" for i in range(25)]}])
    claim = {**f, "kind": "checkbox", "label": "Tick what applies", "value": "I am a U.S. citizen", "options": ["I am a U.S. citizen"]}  # 可以不勾，不能说“没有别的可选”
    half = f | {"value": "Backend", "options": ["Loading..."]}  # 选项没读全，和填着的对不上
    assert "nothing else to pick" not in final_check._lines([claim]) and "nothing else to pick" not in final_check._lines([half])


def test_the_whole_text_of_terms_that_stop_an_application_is_kept(monkeypatch, tmp_path):
    """Schneider：协议印在签名那一页，停下以后只剩第一句，问他之前读不到全文。"""
    monkeypatch.setattr(final_check.config, "DATA_DIR", tmp_path)
    binds, page = "By signing I waive my right to a trial by jury.", "Agreement. By signing I waive my right to a trial by jury. Each side pays its own costs."
    sheet = {"binds": [binds], "fields": [], "text": "", "printed": ["Another page", page, None]}
    assert final_check.check_agreements({"id": "abc123", "company": "Nowhere Inc", "title": "Intern"}, sheet)
    kept = (tmp_path / "debug" / "terms-abc123.txt").read_text(encoding="utf-8")
    assert "Each side pays its own costs" in kept and "Another page" not in kept
    assert final_check.check_agreements({"company": "Nowhere Inc"}, sheet) and len(list((tmp_path / "debug").iterdir())) == 1
