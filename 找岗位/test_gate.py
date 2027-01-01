"""硬性条件关卡：不联网，不碰真实数据。"""
import json

import board
import gate
import manager
import pytest
import tag
from jobagent import config
from jobagent.db import DB
from test_board import FakeLLM, b, five, job  # noqa: F401

FILL = " Our interns learn from great people and ship real work." * 8


@pytest.fixture(autouse=True)
def nothing_ruled(monkeypatch, tmp_path):
    """本人真的按类答过的（拿不准怎么定.yaml）不影响测试。"""
    monkeypatch.setattr(gate, "RULINGS", tmp_path / "没有.yaml")


class LLM:
    def __init__(self, **reply):
        self.reply, self.asked = {"complete": True, "problems": [], "who_may_apply": "", **reply}, 0

    def json_chat(self, system, user, max_tokens=0):
        self.asked += 1
        return self.reply


def new(b, name, jd, **cols):  # noqa: F811
    jid = job(b, name, board.NEW)
    b.conn.execute("UPDATE jobs SET jd = ? WHERE id = ?", (jd + FILL, jid))
    return jid


def says(who, jd=None, problems=()):
    return gate.judge(jd or who, "Intern", {"complete": True, "who_may_apply": who, "problems": list(problems)}, "master")["verdict"]


@pytest.mark.parametrize("who", [
    "Currently pursuing a Bachelor's degree in Finance, Accounting, Economics, or a related field",
    "Must be currently enrolled in an accredited college as a rising junior or senior (undergraduate only).",
    "Currently a sophmore, junior, or senior enrolled in a Bachelor’s program",
    "rising college sophomores and juniors",
    "An undergraduate student in a four-year program with an expected graduation date of May/June 2028",
])
def test_undergraduate_only_fails_even_when_the_model_sees_no_problem(who):
    assert says(who, f"{who} Compensation: Undergraduate students: $21. Graduate students: $26.") == gate.FAIL


@pytest.mark.parametrize("who", [
    "Currently pursuing a Bachelor's or Master's degree in Computer Science",
    "pursuing a bachelor's degree or higher in Statistics",
    "Currently enrolled in an undergraduate or graduate program",
    "Currently pursuing a degree in Data Science",
    "Interns must be enrolled in a graduate, bachelor's or associate's degree program",
    "Pursuing or completed a degree in Information Systems. Eligible students should have completed at least 1 year of undergraduate learning",
    "Currently enrolled in or have recently completed a bachelor's degree in finance",
    "Currently pursuing a B.S., M.S., or Ph.D. in Computer Science",
])
def test_postings_open_to_masters_students_pass(who):
    assert says(who) == gate.PASS


@pytest.mark.parametrize("who, open_", [
    ("Must be currently enrolled in graduate and undergraduate programs at an accredited university", True),
    ("Internships are for students enrolled full-time in graduate & undergraduate degree programs", True),
    ("Currently enrolled in an undergraduate program. You will work with graduate and undergraduate students across campus", False),  # 说的是和谁一起做
    ("Currently enrolled in an undergraduate program. Supports the office of graduate and undergraduate programs", False)])
def test_graduate_named_before_undergraduate_counts_too(who, open_):
    """“graduate and undergraduate programs”收研究生；研究生写在前面的以前认不出来。"""
    assert (gate.undergrad_line(who) == "") == open_


def test_soft_or_unproven_problems_are_never_dropped():
    assert says("Currently pursuing a Bachelor's degree, or equivalent experience") == gate.ASK
    assert says("Candidates pursuing a Bachelor's Degree in Finance are preferred") == gate.ASK
    made_up = {"kind": "status", "verdict": "fail", "quote": "U.S. citizens only please", "why": "x"}
    assert says("", "We hire everyone.", [made_up]) == gate.ASK  # JD 里没有这句话
    assert says("", "U.S. citizens\xa0only, please.", [made_up]) == gate.FAIL  # 空格和标点不同没关系


def test_jobs_that_fail_leave_the_list_wherever_they_came_from(b):  # noqa: F811
    bad, late = new(b, "bad", "Currently pursuing a Bachelor's degree."), job(b, "late", board.NEW)
    done = job(b, "done", board.DONE)
    llm = LLM(who_may_apply="Currently pursuing a Bachelor's degree.")
    n, failed, out = gate.update(b, llm)
    assert (n, failed, [r["id"] for r in out]) == (1, 0, [bad]) and b.get(bad)["status"] == board.DROPPED
    assert "Currently pursuing" in b.get(bad)["reason"] and b.get(done)["status"] == board.DONE
    assert gate.verdict(b.get(late)) == "" and b.get(late)["status"] == board.NEW  # 还没有 JD
    b.conn.execute("UPDATE jobs SET jd = ? WHERE id = ?", ("Currently pursuing a Bachelor's degree." + FILL, late))  # JD 后来才补上：以前就是漏在这里
    assert [r["id"] for r in gate.update(b, llm)[2]] == [late]


def test_checked_once_until_the_posting_changes_and_the_applicant_has_the_last_word(b):  # noqa: F811
    jid, llm = new(b, "a", "Currently pursuing a Bachelor's degree."), LLM(who_may_apply="Currently pursuing a Bachelor's degree.")
    gate.update(b, llm)
    assert b.user_move(jid, board.NEW)  # 本人放回来
    assert gate.update(b, llm) == (0, 0, []) and llm.asked == 1 and b.get(jid)["status"] == board.NEW
    b.conn.execute("UPDATE jobs SET jd = jd || ' New line.' WHERE id = ?", (jid,))
    assert gate.update(b, llm)[0] == 1 and b.get(jid)["status"] == board.NEW


def test_a_failed_check_or_a_page_shell_is_never_a_yes(b, five):  # noqa: F811
    broken, shell, unsure, good = (new(b, n, f"{n} text.") for n in ("broken", "shell", "unsure", "good"))
    class Down:  # noqa: E306
        def json_chat(self, *a, **k):
            raise RuntimeError("429")
    assert gate.update(b, Down())[:2] == (0, 4)
    gate.update(b, LLM(complete=False), only=shell)
    gate.update(b, LLM(problems=[{"kind": "status", "verdict": "unclear", "quote": "unsure text", "why": "可能不收"}]), only=unsure)
    gate.update(b, LLM(), only=good)
    adb = DB(config.DB_PATH)
    for i in (broken, shell, unsure, good):
        adb.update(i, stage="eligible", reason="合适", screen_json=json.dumps({"jd_chars": 9999}))
    adb.commit()
    tag.tag(b, adb, llm=FakeLLM())
    adb.close()
    assert [b.get(i)["advice"] for i in (broken, shell, unsure, good)] == ["先确认", "没读到 JD", "先确认", "建议投"]


def test_advanced_degree_as_a_plus_does_not_open_an_undergraduate_job(b):  # noqa: F811
    jd = "Ideal Candidate Will Have: Currently pursuing Bachelors' degree math or statistics. Pluses: Advanced degree in statistics. Graduate students: $30."
    assert says("", jd) == gate.ASK
    assert says("", jd + " We accept undergraduate or graduate students.") == gate.PASS
    one, two = new(b, "one", jd), new(b, "two", jd)
    b.conn.execute("UPDATE jobs SET stage = 'skip' WHERE id = ?", (one,))
    assert [r["id"] for r in gate.update(b, LLM())[2]] == [one] and b.get(two)["status"] == board.NEW  # 两边都认为不符合的才拿掉


VIRTU = "THE CANDIDATE Bachelor's degree in finance, statistics, mathematics, or a related field preferred. Strong skills."
PAID = "The internship runs June 1st, 2026 through August 7th, 2026."


@pytest.mark.parametrize("title, jd, quote, why, verdict", [
    ("Trading Intern", VIRTU, "", "", gate.PASS),  # 最好有本科学位：本人有
    ("Trading Intern", VIRTU.replace(" preferred", ""), "", "", gate.ASK),  # 没说“最好”，还是要看一眼
    ("Trading Intern", "Candidates currently pursuing a Bachelor's degree in finance, preferred.", "", "", gate.ASK),  # 说的是在读本科生，写了“最好”也不放过
    ("Analytics Intern (Summer 2027)", PAID, PAID, "只写了 2026 年", gate.PASS),  # 忘了改年份
    ("Analytics Intern", PAID, PAID, "只写了 2026 年", gate.ASK),  # 标题没写今年，说不准
    ("Analytics Intern (Summer 2027)", "Must work January 2026 through May 2026.", "Must work January 2026 through May 2026.", "时间", gate.ASK),
])
def test_what_only_looked_like_a_problem_is_let_go(title, jd, quote, why, verdict):
    problems = [{"kind": "time", "sure": False, "quote": quote, "why": why}] if quote else []
    assert gate.judge(jd, title, {"complete": True, "who_may_apply": "", "problems": problems}, "master")["verdict"] == verdict


def test_jobs_already_marked_unsure_are_read_again_by_the_new_rule_without_the_model(b):  # noqa: F811
    a, z = new(b, "Virtu", VIRTU), new(b, "Other", "You must be authorized to work for any employer.")
    keep = {"kind": "status", "sure": False, "quote": "any employer", "why": "要能为任何雇主工作"}
    for jid, problems in ((a, [{"kind": "degree", "sure": False, "quote": "x", "why": gate.ONLY_ONE_LINE}]), (z, [keep])):
        b.conn.execute("UPDATE jobs SET hard = ? WHERE id = ?", (json.dumps({"key": "k", "verdict": gate.ASK, "problems": problems}), jid))
    assert gate.look_again(b) == 1 and gate.look_again(b) == 0
    rows = {r["id"]: json.loads(r["hard"]) for r in b.rows(board.NEW)}
    assert rows[a] == {"key": "k", "verdict": gate.PASS, "problems": []} and rows[z]["problems"] == [keep]


def test_jobs_it_cannot_submit_yet_wait_their_turn(b, monkeypatch):  # noqa: F811
    """能自动投的全部先核对，别的一轮只读几个，已经核对过的不受影响。"""
    import manager
    monkeypatch.setattr(gate, "LATER", 1), monkeypatch.setattr(manager, "open_systems", lambda plan=None: {"greenhouse"})
    ids = {n: job(b, n, board.NEW, ats) for n, ats in (("g1", "greenhouse"), ("g2", "greenhouse"), ("o1", "oracle"), ("o2", "oracle"), ("o3", "oracle"))}
    b.conn.execute("UPDATE jobs SET hard = ? WHERE id = ?", (json.dumps({"key": "k", "verdict": gate.PASS, "problems": []}), ids["o3"]))
    assert gate.later(b) == set()  # 没有 JD 的不占名额：有 54 个读到了 JD 的被它们挤在后面
    b.conn.execute("UPDATE jobs SET jd = ?", (FILL,))
    assert len(gate.later(b)) == 1 and gate.later(b) < {ids["o1"], ids["o2"]}
    assert gate.update(b, llm := LLM(), everything=True, limit=0)[0] == 0 and llm.asked == 0  # --limit 0：完全不问模型
    b.conn.execute("UPDATE jobs SET hard = ''")
    assert gate.update(b, llm := LLM(), everything=True, limit=2)[0] == 2 and llm.asked == 2
    assert {r["id"] for r in b.rows(board.NEW) if r["hard"]} == {ids["g1"], ids["g2"]}  # 现在就能自动投的先核对
    b.conn.execute("UPDATE jobs SET hard = ''")
    assert gate.update(b, llm := LLM(), everything=True)[0] == 5 and llm.asked == 5  # --all：一次核对完


ME = {"work_authorization": {"authorized_to_work_in_us": True, "requires_sponsorship_now_or_future": False, "permanent_or_indefinite": False, "authorized_for_any_employer": False},
      "contact": {"address": {"city": "Springfield", "country": "United States"}}}


@pytest.mark.parametrize("kind, quote, jd, want", [
    # 本人定过答 No 的
    ("status", "Applicants must be authorized to work for any employer in the U.S.", "", gate.FAIL),
    ("status", "Applicants must be authorized to work for any employer in the U.S.", "Students on F-1 CPT are welcome.", gate.ASK),
    ("status", "Candidates must be authorized to work ongoing in the United States without employer-sponsored work authorization.", "", gate.FAIL),
    ("status", "Must permanently reside and work in the U.S.", "", gate.FAIL),
    ("status", "lawful permanent resident of the U.S., or eligible to obtain the required authorizations", "", gate.ASK),
    # 本人定过没问题的，和资料里写着的
    ("status", "We will not provide sponsorship for employment visas or participate in STEM OPT for this position.", "", gate.PASS),
    ("status", "Applicants requiring sponsorship now or in the future (e.g., F-1 STEM OPT, H-1B) will not be considered.", "", gate.ASK),
    ("status", "We do not support CPT, OPT or STEM OPT.", "", gate.ASK),
    ("other", "US based applicants only", "", gate.PASS),
    ("status", "All applicants must be authorized to work in the United States at the time of application.", "", gate.PASS),
    # 现在就要住在当地
    ("other", "Local candidates only, please.", "", gate.FAIL),
    ("other", "Local candidates only, please.", "The office is in Springfield.", gate.ASK),
    ("other", "Currently located in Nashville, TN or Boston, MA.", "", gate.FAIL),
    ("other", "Must live in or near Phoenix, Arizona", "", gate.ASK),
    ("other", "For Current/Former HNTB Interns Only", "", gate.FAIL),
    # 专业
    ("major", "Pursuing a degree in Electrical, Mechanical, Chemical or Civil Engineering", "", gate.FAIL),
    ("major", "Pursuing a degree in Civil Engineering, Construction Management or a related field.", "", gate.FAIL),
    ("major", "Pursuing a degree in Civil Engineering, Statistics or a related field.", "", gate.ASK),
    ("major", "Psychology, Human Resources or other relevant major", "", gate.ASK),
    ("major", "Students should have an interest in civil and structural engineering.", "", gate.ASK),
    ("major", "A degree in Chemistry is preferred", "", gate.ASK),
])
def test_what_he_has_already_answered_is_not_left_unsure(monkeypatch, kind, quote, jd, want):
    monkeypatch.setattr(config, "profile", lambda: ME)
    p = {"kind": kind, "sure": False, "quote": quote, "why": "说不准"}
    r = {"term": "", "location": "", "id": "a", "title": "Intern", "jd": f"{quote} {jd}"}
    assert gate.reread(r, {"verdict": gate.ASK, "problems": [p]}, set())["verdict"] == want
    kept = gate.reread(r, {"verdict": gate.ASK, "problems": [p]}, {"a"})  # 本人点名照投的：不替他改成不符合
    assert kept["verdict"] == (gate.ASK if want == gate.FAIL else want) and gate.reread(r, {"verdict": gate.PASS, "problems": []}, set())["verdict"] == gate.PASS


@pytest.mark.parametrize("title, quote, fine", [
    ("Data Intern", "Duration: May 31, 2007 - July 23, 2027", True),  # 年份打错了
    ("2027 Applied Science Internship", "internship between May 2026 and September 2026", True),  # 忘了改年份（Amazon）
    ("Applied Science Internship", "internship between May 2026 and September 2026", False),
    ("2027 Internship", "internship between May 2026 and December 2026", False),
    ("2027 Internship", "Available January 2027 to May 2027", False),
    ("Data Intern", "from June 2027 to August 2028", False),
])
def test_a_mistyped_year_is_not_a_different_summer(title, quote, fine):
    assert gate.old_year({"kind": "time", "quote": quote}, title) == fine


def test_at_least_a_bachelors_includes_masters_students():
    assert says("", "Candidates must be pursuing (at minimum) a Bachelor's degree in IT.") == gate.PASS
    assert says("", "Must be at least a junior pursuing a Bachelor's degree in IT.") == gate.ASK


@pytest.mark.parametrize("quote, kind, want", [
    ("Junior or senior level student currently enrolled in an accredited college, seeking an undergraduate degree in Computer Science", "degree", gate.OTHER),
    ("Current Rising Junior or Senior in an accredited degree program is required", "degree", gate.OTHER),
    ("Currently pursuing a Bachelor's degree in business or a related field, or equivalent experience", "degree", "没说死只收本科"),
    ("ability to access all applicable export-controlled information without additional export licensing being required", "status", "不另办许可"),
    ("must be based in the city associated with the role and have the full right to work in the relevant country", "other", gate.OTHER),
    ("Working toward bachelor's degree", "degree", gate.OTHER), ("Enrolled in an MBA Program", "degree", gate.OTHER),
    ("MBA or similar degree", "degree", "MBA或同等学位"), ("This role may require an export license for candidates with citizenship in certain countries", "status", "可能查国籍"),
    ("Must be based in Chicago", "other", "要住在当地")])
def test_a_firm_line_is_not_mixed_with_the_soft_ones(quote, kind, want):
    """本人对“没说死的”说一句照投，不能把写死了的也放过去。"""
    assert gate.topic({"kind": kind, "quote": quote, "why": ""}) == want


@pytest.mark.parametrize("kind, quote, want", [
    ("major", "Currently pursuing a degree in Accounting; two years of college coursework preferred.", "专业沾边"),
    ("major", "Must be currently pursuing a degree in Information Technology", "专业沾边"),
    ("major", "Bachelor's degree in Marketing or a related field is required", "专业沾边"),
    ("major", "Currently pursuing a BS or MS in Electrical Engineering, Electronics, or a related field", "专业不对口"),
    ("major", "biology, geography or geographic information systems, or closely related field", "专业不对口"),  # 不是信息系统
    ("major", "Currently enrolled in Ag Business, Crop Science, or other Agriculture related degree program.", "专业不对口"),  # 不是商科
    ("major", "enrolled in a degreed program that supports the company's business requirements. Typically in the following areas:", gate.OTHER),
    ("major", "Refining/Logistics: Process Engineering, Mechanical Engineering, etc.", gate.OTHER),
    ("major", "Any Engineering", gate.OTHER),
    ("degree", "Must be pursuing a business or business-related degree at a 2 or 4 year college", "没写学历层次"),
    ("degree", "enrolled in an accredited 2- or 4-year program with a declared major", "没写学历层次"),
    ("degree", "pursuing a bachelor's degree at a 4 year college", gate.OTHER),  # 写了本科的不算“没写层次”
    ("degree", "currently pursuing a college degree and have 0–4 years of college education", gate.OTHER),
    ("time", "our Summer Internship cohort runs from late May through September.", "九月才结束"),
    ("time", "Internship runs from May 2027 through December 2027, back in September", gate.OTHER),
])
def test_what_used_to_be_asked_one_job_at_a_time_is_asked_once(monkeypatch, tmp_path, kind, quote, want):
    """六十多个岗位只卡在专业上，全归在“各不相同”，没人问过他。合成几句问；他没答之前一个也不放。"""
    p = {"kind": kind, "sure": False, "quote": quote, "why": "说不准"}
    assert gate.topic(p) == want
    monkeypatch.setattr(gate, "RULINGS", tmp_path / "r.yaml"), gate.rulings.cache_clear()
    monkeypatch.setattr(config, "profile", lambda: ME)
    r = {"term": "", "location": "", "id": "a", "title": "Intern", "jd": quote}
    if kind != "major":  # 专业的，别的规则可能先判了不符合
        assert gate.reread(r, {"verdict": gate.ASK, "problems": [p]}, set())["verdict"] == gate.ASK
    gate.rulings.cache_clear()


@pytest.mark.parametrize("quote, want", [
    ("Must be a U.S. citizen or green card holder living in the United States", None), ("Must be a U.S. person; STEM OPT is not accepted", None),
    ("US based applicants only; no visa holders", None), ("US based applicants only", "")])
def test_a_line_that_also_asks_for_citizenship_stays_unsure(monkeypatch, quote, want):
    """只看到“人在美国”就算符合，会把要公民、绿卡的也放进来。"""
    me = {"work_authorization": {"authorized_to_work_in_us": True, "requires_sponsorship_now_or_future": False, "authorized_for_any_employer": False, "permanent_or_indefinite": False},
          "contact": {"address": {"city": "St. Louis", "country": "United States"}}}
    monkeypatch.setattr(gate.config, "profile", lambda: me)
    assert gate.settled({"kind": "status", "sure": False, "quote": quote, "why": "w"}, "Intern", quote) == want


def test_one_answer_settles_every_job_stuck_on_the_same_thing(b, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(gate, "RULINGS", tmp_path / "r.yaml"), monkeypatch.setattr(gate, "approved", lambda: {approved})
    gate.rulings.cache_clear()
    itar = {"kind": "status", "sure": False, "quote": "or be eligible to obtain the required authorizations from the Department of State", "why": "出口管制"}
    maybe = {"kind": "status", "sure": False, "quote": "Some roles may be subject to U.S. export controls", "why": "可能要看国籍"}
    soft = {"kind": "degree", "sure": False, "quote": "Ideally pursuing a Bachelor's degree", "why": "写的是本科生，没提硕士，但不是硬性要求"}
    odd = {"kind": "time", "sure": False, "quote": "at least four months", "why": "四个月"}
    ids = {}
    for name, problems in (("a", [soft]), ("b", [soft]), ("both", [soft, maybe]), ("itar", [itar]), ("odd", [odd]), ("asked", [soft])):
        ids[name] = new(b, name, name)
        b.conn.execute("UPDATE jobs SET hard = ? WHERE id = ?", (json.dumps({"key": "k", "verdict": gate.ASK, "problems": problems}), ids[name]))
    approved = ids["asked"]  # 本人点名照投的，不再拿来问
    asked = [(k, len(one), len(more)) for k, one, more in gate.questions(b)]
    assert asked[0] == ("没说死只收本科", 2, 1) and asked[-1] == (gate.OTHER, 1, 0) and ("出口许可", 1, 0) in asked and ("可能查国籍", 0, 1) in asked
    gate.answer("没说死只收本科=投"), gate.answer("出口许可=不投")
    assert gate.look_again(b) == 5 and gate.look_again(b) == 0
    now = {n: gate.verdict(b.get(i)) for n, i in ids.items()}
    assert now == {"a": gate.PASS, "b": gate.PASS, "asked": gate.PASS, "both": gate.ASK, "itar": gate.FAIL, "odd": gate.ASK}
    assert [r["id"] for r in gate.drop(b)] == [ids["itar"]] and "你说过" in b.get(ids["itar"])["reason"]
    with pytest.raises(SystemExit):
        gate.answer("别的=投")
    gate.rulings.cache_clear()


def test_daily_internships_only_in_st_louis(b):  # noqa: F811
    """外地和远程的拿掉；本地的不因为学期中上班被拦；没写地点的留着看。"""
    import season
    part = "This is a part-time internship of 15 hours per week during the school year."
    llm = LLM(problems=[{"kind": "time", "verdict": "fail", "quote": part, "why": "学期中也要上班"}])
    ids = {}
    for name, place in {"far": "Austin, TX", "remote": "Remote in USA", "here": "Clayton, MO", "blank": ""}.items():
        ids[name] = new(b, name, part, location=place)
        b.conn.execute("UPDATE jobs SET location = ? WHERE id = ?", (place, ids[name]))
    ids["temp"] = new(b, "temp", "Answer the help desk.")
    b.conn.execute("UPDATE jobs SET location = 'Lewisburg, PA', title = 'Temporary Intern - IT, FT Day' WHERE id = ?", (ids["temp"],))
    ids["back"] = new(b, "back", part)
    b.conn.execute("UPDATE jobs SET location = 'Austin, TX' WHERE id = ?", (ids["back"],))
    b.move(ids["back"], board.DROPPED, "test"), b.move(ids["back"], board.NEW, "本人")
    season.update(b)
    gate.update(b, llm)
    got = {k: b.get(i) for k, i in ids.items()}
    assert got["far"]["status"] == got["remote"]["status"] == got["temp"]["status"] == board.DROPPED and "圣路易斯" in got["far"]["reason"]
    assert "Temporary" in got["temp"]["reason"]
    assert got["here"]["status"] == board.NEW and gate.verdict(got["here"]) == gate.PASS
    assert got["blank"]["status"] == board.DROPPED and "圣路易斯" not in got["blank"]["reason"]  # 没写地点：照硬性条件判
    assert got["back"]["status"] == board.NEW  # 本人放回来的不动


def test_one_he_let_through_is_not_taken_out_again(b, monkeypatch):  # noqa: F811
    """拿不准、点名放行了，四分钟后这一关又照“两边都认为不符合”改成了不投。"""
    one, two = new(b, "one", "Pursuing an undergraduate degree."), new(b, "two", "Pursuing an undergraduate degree.")
    gate.update(b, LLM())
    doubt = json.dumps({"verdict": gate.ASK, "problems": [{"kind": "degree", "sure": False, "quote": "pursuing an undergraduate degree", "why": "两处不一样"}]}, ensure_ascii=False)
    b.conn.execute("UPDATE jobs SET stage = 'skip', hard = ? WHERE id IN (?, ?)", (doubt, one, two))
    b.move(one, board.NEW, "test"), b.move(two, board.NEW, "test")
    plan = manager.load_plan()
    monkeypatch.setattr(manager, "load_plan", lambda: {**plan, "拿不准也投的岗位": [one]})
    assert [r["id"] for r in gate.drop(b)] == [two] and b.get(one)["status"] == board.NEW


@pytest.mark.parametrize("place,want", [("St. Louis, MO", True), ("Saint Louis, Missouri", True), ("Chesterfield, MO", True), ("Edwardsville, IL", True),
                                        ("St. Louis Park, MN", False), ("Louisville, KY", False), ("Chesterfield, VA", False), ("Remote", False), ("", False)])
def test_what_counts_as_st_louis(place, want):
    import season
    assert season.local(place) == want


def test_school_year_jobs_are_only_looked_for_in_st_louis():
    import boards
    import more_boards
    j = lambda title, place: {"title": title, "location": place, "url": "https://x.com/1", "posted": ""}  # noqa: E731
    take = lambda title, place: boards.wanted(j(title, place), {"titles": [r"\bdata\b"]}, None, None, {"level": "master"})  # noqa: E731
    assert take("Data Intern - Spring 2027", "St. Louis, MO") and take("Part-time Data Co-op", "Clayton, MO") and take("Data Intern - Summer 2027", "Austin, TX")
    assert not take("Data Intern - Spring 2027", "Austin, TX") and not take("Data Intern - Fall 2026", "St. Louis, MO")
    assert more_boards.body_no("The Spring 2027 internship", "Data Intern") and not more_boards.body_no("The Spring 2027 internship", "Data Intern", "St. Louis, MO")


@pytest.mark.parametrize("line", ["Must have and maintain a valid driver's license and satisfactory driving record", "Valid driver’s license required", "A valid drivers license and reliable transportation are required",
                                  "Interns must hold a current driving licence", "Employees must have a valid driver’s license and the ability to drive and/or fly to client locations",
                                  "Valid driver's license", "Possession of a valid Driver's License and excellent driving record", "Valid US driver's license and reliable vehicle"])  # 要求里直接列一条的也算，总核对看过 6 个，6 个都没让投
def test_a_posting_that_needs_a_driving_licence_is_found(line):
    assert gate.must_drive(f"Travel may come up. {line}. Pay is $25 an hour.") == line


@pytest.mark.parametrize("line", ["Valid driver's license and clean driving history preferred", "A valid driver's license may be required, depending on the role", "A driver’s license is strongly recommended",
                                  "We never ask for your bank account or driver's license number; reports are required", "Must have a valid driver's license or reliable transportation", "Must be able to obtain a driver's license",
                                  "Valid driver’s license and flexibility to travel if required", "Must know device driver licensing", "Must pass a screen; pick a driver's license class later", "",
                                  "Valid government ID or driver's license required", "Valid driver's license required when operating a company vehicle", "Driver's license required for employees who travel", "No driver's license required",
                                  "For positions that require driving, must have a valid driver's license", "Driver Positions: must have a valid driver's license", "We consider people holding a driver's license issued under Vehicle Code Section 12801.9"])
def test_anything_short_of_a_must_is_left_for_the_final_check(line):
    assert gate.must_drive(f"{line}. Pay is $25 an hour.") == ""


@pytest.mark.parametrize("line, must", [
    ("For internship positions requiring operation of a motor vehicle to complete their duties, applicants must possess a valid driver's license", False),  # Tanimura & Antle
    ("For roles that require driving a company car, interns must have a valid driver's license", False),
    ("For this position, applicants must possess a valid driver's license", True),
    ("For this position requiring operation of a motor vehicle, applicants must possess a valid driver's license", True),
    ("For these positions requiring operation of a motor vehicle, applicants must possess a valid driver's license", True),
    ("For internship positions requiring a background check, applicants must possess a valid driver's license", True),  # 和开车无关的条件不算
    ("This role is one of our positions requiring travel; applicants must possess a valid driver's license", True)])
def test_a_licence_only_some_positions_need_is_no_must(line, must):
    """“For … positions requiring …”说的是要开车的那些岗位；说的就是本岗位的照旧算。"""
    assert bool(gate.must_drive(f"Travel may come up. {line}. Pay is $25 an hour.")) == must


@pytest.mark.parametrize("said", ["No", "Yes", None])
def test_jobs_that_need_a_licence_go_only_when_he_has_none(b, monkeypatch, said):  # noqa: F811
    """要驾照，他没有。他后来考到了、改了 answers.yaml，就照常投。"""
    monkeypatch.setattr(gate.answers, "extra_answers", lambda: (("driver'?s licen[cs]e", said),) if said else ())
    must = "Must have a valid driver's license."
    drive, walk, back, named = new(b, "drive", must), new(b, "walk", "Driver's license preferred."), new(b, "back", must), new(b, "named", must)
    b.move(back, board.DROPPED, "test"), b.move(back, board.NEW, "本人")
    plan = manager.load_plan()
    monkeypatch.setattr(manager, "load_plan", lambda: {**plan, "拿不准也投的岗位": [named]})
    gate.update(b, LLM())
    assert {b.get(j)["status"] for j in (walk, back, named)} == {board.NEW}  # 没说死的、本人放回来的、说过拿不准也投的，都不动
    assert (b.get(drive)["status"] == board.DROPPED) == (said == "No")
    assert said != "No" or "驾照" in b.get(drive)["reason"]


@pytest.mark.parametrize("line", ["Bilingual English and Spanish is required", "Fluency in English and Spanish is mandatory", "Proficient in both English and Korean", "Fluency in Spanish",
                                  "Language – you speak native-level German and fluent English", "Spanish Language Fluency (Fluent or Native Speaker proficiency)", "Japanese fluency"])
def test_a_language_he_does_not_speak_is_found(line):
    assert gate.must_speak(f"Travel may come up. {line}. Pay is $25 an hour.") == line


def test_the_equal_opportunity_line_behind_it_is_no_wish():
    """Sony Music 迈阿密：“… English and Spanish required Sony Music is committed to providing equal employment opportunity …”，中间没有句号，“opportunity”被当成“有机会用到”。"""
    line = "Fluent in both spoken and written English and Spanish required"
    for end in ("Acme is committed to providing equal employment opportunity for all persons", "Acme is an equal opportunity employer", "Equal Opportunities for all"):
        assert gate.must_speak(f"Be here. {line} {end} regardless of age.").startswith(line)
    assert gate.must_speak("Fluent in Spanish? This is a great opportunity to use it. Pay is $25.") == "" == gate.must_speak("Opportunity to become fluent in Spanish. Pay is $25.")


@pytest.mark.parametrize("line", ["Fluency in Spanish preferred", "Bilingual English/Spanish skills are strongly encouraged", "Fluent in English or Spanish", "Spanish proficiency is a plus", "Fluency in Mandarin or Japanese required",
                                  "An adequate knowledge of French is required for positions in Quebec", "Must be fluent in English", "Fluent in Mandarin Chinese", "Native German company with offices in Ohio? Proficient in Excel", "",
                                  "We design for French and Italian brands", "Marketing - Corporate, International (bilingual: English/Spanish required)", "Our founders met at a Spanish restaurant", "Proficient in Python and SQL"])
def test_a_language_that_is_only_wished_for_stays(line):
    assert gate.must_speak(f"{line}. Pay is $25 an hour.") == ""


def test_jobs_in_a_language_he_does_not_speak_go_and_what_he_put_back_stays(b, monkeypatch):  # noqa: F811
    must = "Fluency in English and Spanish is mandatory."
    spanish, back, wish = new(b, "spanish", must), new(b, "back", must), new(b, "wish", "Spanish is a plus.")
    b.move(back, board.DROPPED, "test"), b.move(back, board.NEW, "本人")
    gate.update(b, LLM())
    assert b.get(spanish)["status"] == board.DROPPED and "语言" in b.get(spanish)["reason"]
    assert {b.get(j)["status"] for j in (back, wish)} == {board.NEW}
    profile = config.profile()
    monkeypatch.setattr(config, "profile", lambda: {**profile, "language_levels": {"English": "advanced", "Spanish": "highest"}})
    assert gate.must_speak(must) == ""


def test_the_degree_is_given_as_the_reason_before_the_licence(b, monkeypatch):  # noqa: F811
    """只写驾照的话，他以后考到驾照放回来，就没人记得学历也不符。"""
    monkeypatch.setattr(gate.answers, "extra_answers", lambda: (("driver'?s licen[cs]e", "No"),))
    quote = "Must be a rising junior pursuing a Bachelor's degree"
    both = new(b, "both", f"{quote}. Must have a valid driver's license.")
    gate.update(b, LLM(problems=[{"kind": "degree", "verdict": "fail", "quote": quote, "why": "只收在读本科"}]))
    assert b.get(both)["status"] == board.DROPPED and "驾照" not in b.get(both)["reason"]


@pytest.mark.parametrize(("line", "citizen", "want"), [
    ("In order to comply with the requirements of the ITAR and/or the EAR, applicants must qualify as a U.S. person under the ITAR and the EAR, or a person to be approved for an export license.", False, "拿不准"),
    ("ITAR: interns must be a U.S. Person as defined by 22 CFR 120.", False, "拿不准"),
    ("In order to comply with the ITAR, applicants must qualify as a U.S. person.", True, "符合"),
    ("Our export team is growing. Interns must be 18.", False, "符合"), ("We serve U.S. persons abroad; candidates must be curious.", False, "符合")])
def test_the_same_export_line_is_never_passed_one_day_and_stopped_the_next(monkeypatch, line, citizen, want):
    """An employer prints one and the same paragraph under every posting; the model let two of them through."""
    class Blind:
        def json_chat(self, *a, **k):
            return {"complete": True, "who_may_apply": "", "problems": []}
    profile = {"education": [{"degree": "MS", "level": "master", "end": "2027-12", "expected": True}], "work_authorization": {"us_citizen_or_permanent_resident": citizen}}
    monkeypatch.setattr(gate.config, "profile", lambda: profile)
    found = gate.check("AeroVironment", "Intern", "Remote", f"Help the test team. {line} Pay is $30 an hour.", Blind())
    assert found["verdict"] == want
    assert want == "符合" or gate.topic(found["problems"][0]) == "出口许可"


@pytest.mark.parametrize("quote", ["", "information that is subject to compliance with the ITAR", "not in the posting at all", "applicants must qualify as a U.S. person"])
@pytest.mark.parametrize("after", ["Pay is $30 an hour.", "This position may require access to export-controlled data."])
def test_whatever_half_of_the_line_the_model_quotes_it_stops(b, monkeypatch, quote, after):  # noqa: F811
    """只摘“受 ITAR 管制”那半句的，归到“可能查国籍”，本人说过那类照投，于是同一段话又放行了。"""
    monkeypatch.setattr(gate, "rulings", lambda: {"可能查国籍": gate.YES})
    jd = f"Help the test team. This gives access to information that is subject to compliance with the ITAR. Applicants must qualify as a U.S. person. {after}"
    reply = [{"kind": "status", "verdict": "unsure", "quote": quote, "why": "受 ITAR 出口管制"}] if quote else []
    class Model:
        def json_chat(self, *a, **k):
            return {"complete": True, "who_may_apply": "", "problems": reply}
    monkeypatch.setattr(gate.config, "profile", lambda: {"education": [{"degree": "MS", "level": "master", "end": "2027-12", "expected": True}], "work_authorization": {"us_citizen_or_permanent_resident": False}})
    found = gate.check("AeroVironment", "Intern", "Remote", jd, Model())
    assert gate.reread({"id": "x", "title": "Intern", "location": "Remote", "jd": jd, "term": ""}, found, set())["verdict"] == gate.ASK


@pytest.mark.parametrize("url, title, jd, stays", [
    # Barclays：岗位名和正文都没写年份，网址写着 2028
    ("https://x.wd3.myworkdayjobs.com/Site/job/New-York-745-7th-Avenue/Markets-Quantitative-Analyst-Summer-Internship-Program-2028-New-York_JR-0000139049", "Markets Quantitative Analyst Intern", "", False),
    ("https://x.wd3.myworkdayjobs.com/en-US/Site/job/New-York%252C-745/2028-Summer-Analyst_JR-1", "Summer Analyst", "", False),
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/Summer-Intern_R-2028-12066", "Fresh Sales Summer Intern", "", True),  # 岗位号
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/Summer-Intern_2028-12066", "Fresh Sales Summer Intern", "", True),
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/Summer-Intern-2028-Graduates_R-1", "Summer Intern", "", True),  # 哪年毕业
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/2028-Bachelor-graduates-Consulting-Intern-Summer-2027_R-1", "Consulting Intern", "", True),
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/Summer-Internship-2028_R-1", "Intern", "Join us in summer 2027.", True),  # 正文说的是 2027 年
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/Summer-Internship-2028_R-1", "Summer 2027 Intern", "", True),
    ("https://x.wd3.myworkdayjobs.com/Site/job/NY/2026-Summer-Intern_R-1", "Intern", "", True),  # 去年的旧网址常常接着用
    ("", "Intern", "", True)])
def test_a_later_summer_in_the_address_is_dropped(b, url, title, jd, stays):  # noqa: F811
    jid = new(b, "later", jd)
    b.conn.execute("UPDATE jobs SET url = ?, title = ? WHERE id = ?", (url, title, jid))
    assert [r["id"] for r in gate.drop(b)] == ([] if stays else [jid])
    assert (b.get(jid)["status"] == board.NEW) == stays and (stays or "2028" in b.get(jid)["reason"])


@pytest.mark.parametrize("jd, only", [
    ("Experience presenting reports to senior level managers.", False), ("Trains junior level support personnel. Accompanies senior level staff.", False),  # 说的是主管和员工，不是大四大三
    ("At least junior level in a bachelor's program.", True), ("Junior or senior level student in business.", True), ("Junior level standing required.", True),
    ("Currently enrolled in a Bachelor's or advanced degree program.", False), ("Pursuing a bachelor's degree. Advanced degree a plus.", True),
    ("Sophomores, juniors, seniors, and grad students are all welcome.", False)])
def test_senior_level_managers_are_not_seniors(jd, only):
    """麻州政府、White Cap 的岗位因为这几个字一直没进过总表。"""
    assert bool(gate.undergrad_line(jd)) is only
