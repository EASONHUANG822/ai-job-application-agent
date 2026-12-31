"""先看题：不联网，不问大模型，不碰真实数据（test_board.py 里的假资料 Alex Rivera）。"""
import json
import os
import re
import time

from test_board import b, job  # noqa: F401  先导入：它把 JOBAGENT_HOME 指到临时文件夹
import ask_ahead as a
import board
import manager
import pytest
import yaml
from jobagent import config, form_questions as fq
from jobagent.apply import answers
from jobagent.db import DB

PLAN = {**manager.load_plan(), "不投的公司": [], "同一家公司一共最多": 3, "先停的系统": None, "Workday进得去的机房": ["wd12"], "投要注册账号的网站": True, "拿不准也投的岗位": []}
PASS, ASK = '{"verdict": "符合", "problems": [], "key": "x"}', '{"verdict": "拿不准", "problems": [%s], "key": "x"}'


@pytest.fixture(autouse=True)
def quiet(monkeypatch, tmp_path):
    for name, file in (("STORE", "先看题.json"), ("RETRIED", "重试记录.json"), ("SNIPPETS", "要加的答案.yaml")):
        monkeypatch.setattr(a, name, tmp_path / file)
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *x: "resume")
    monkeypatch.setattr(answers, "structured_resume", lambda kind: None)
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)
    monkeypatch.setattr(a, "answered_before", lambda: [(7, "以前问过的", "没有")])
    monkeypatch.setattr(manager, "load_plan", lambda: PLAN)
    monkeypatch.setattr(manager, "choices", lambda q: [])


def put(b, name, **cols):  # noqa: F811
    jid = job(b, name, cols.pop("status", board.NEW), cols.pop("ats", "greenhouse"))
    cols = {"advice": "建议投", "hard": PASS, "jd": "An internship.", **cols}
    b.conn.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), jid))
    return jid


def field(label, kind="combobox", options=("Yes", "No"), required=True, n=0):
    return {"id": f"q{n}", "kind": kind, "label": label, "required": required, "value": "", "options": list(options) if kind in answers.CHOICE_KINDS else [], "note": "", "nth": 0}


class Fake:
    """填表的题按 said 答（没写的 __UNKNOWN__），分组的题一题一组。"""
    def __init__(self, said=None, groups=None):
        self.said, self.groups, self.calls = said or {}, groups, []

    def json_chat(self, system, user, **k):
        self.calls.append(user)
        if system.startswith("You prepare questions"):
            return {"groups": self.groups or [{"members": [m["id"]], "ask": "问：" + m["question"], "match": "", "suggest": "有", "basis": ""} for m in json.loads(user)]}
        fields = json.loads(user.split("Form fields:\n", 1)[1])
        return {"answers": {f["id"]: {"value": self.said.get(f["label"], answers.UNKNOWN), "basis": "fact"} for f in fields}}


def test_reads_the_question_lists():
    gh = fq.greenhouse_fields([
        {"label": "Resume/CV", "required": True, "fields": [{"name": "resume", "type": "input_file"}, {"name": "resume_text", "type": "textarea"}]},
        {"label": "Do you smoke? *", "required": True, "description": "<p>We are <b>tobacco-free</b></p>", "fields": [{"type": "multi_value_single_select", "values": [{"label": "Yes"}, {"label": "No"}]}]},
        {"label": "", "required": False, "fields": [{"type": "input_hidden"}]}])
    assert [(f["kind"], f["label"], f["options"], f["note"]) for f in gh] == [("file", "Resume/CV", [], ""), ("combobox", "Do you smoke?", ["Yes", "No"], "We are tobacco-free")]
    wk = fq.workable_fields([{"fields": [{"type": "boolean", "label": "A car?", "required": True}, {"type": "group", "label": "Education"}, {"type": "dropdown", "label": "Which", "options": [{"value": "x"}], "singleOption": True}]}])
    assert [(f["kind"], f["options"], f["required"]) for f in wk] == [("radio", ["Yes", "No"], True), ("combobox", ["x"], False)]
    bb = fq.bamboohr_fields({"firstName": {"isRequired": True, "label": "First Name"}, "genderId": [], "coverLetterFileId": {"isRequired": True, "label": "Cover Letter"},
                             "customQuestions": [{"question": "Drive?", "type": "yes_no", "isRequired": True, "options": []}]})
    assert [(f["kind"], f["label"]) for f in bb] == [("text", "First Name"), ("file", "Cover Letter"), ("radio", "Drive?")]
    jz = fq.jazzhr_fields('<label id="resumator-q1-label" for="q1">Start date?<i>*</i></label><select id="q1"><option value="">-- none --</option><option value="1">Yes</option></select>'
                          '<label id="resumator-q2-label" for="q2">Why</label><textarea id="q2"></textarea>')
    assert [(f["kind"], f["label"], f["required"], f["options"]) for f in jz] == [("combobox", "Start date?", True, ["Yes"]), ("textarea", "Why", False, [])]
    assert fq.jazzhr_fields("<p>gone</p>") is None
    assert fq.reader("https://jobs.ashbyhq.com/x/1", "ashby") is None and fq.reader("https://jobs.lever.co/x/1", "lever") is None


def test_a_site_that_refuses_is_not_asked_again(monkeypatch):
    asked = []

    class No:
        status_code = 403
    monkeypatch.setattr(fq.requests, "get", lambda url, **k: asked.append((url, k["headers"])) or No)
    monkeypatch.setattr(fq, "_closed", {})
    for _ in range(2):
        with pytest.raises(fq.Refused):
            fq.read("https://acme.bamboohr.com/careers/5", "other", "Acme")
    assert len(asked) == 1 and "Mozilla" not in asked[0][1]["User-Agent"]


def test_scan_asks_once_and_puts_the_same_question_together(b, monkeypatch):  # noqa: F811
    one, two, three = put(b, "one"), put(b, "two"), put(b, "three")
    put(b, "gone", status=board.DROPPED), put(b, "bad", hard='{"verdict": "不符合", "problems": [], "key": "x"}')
    car = field("Do you own a boat?")
    forms = {"one": [car, field("Are you at least 18 years of age?", n=1)], "two": [car], "three": [field("Favourite colour?", "text")]}
    llm = Fake({"Favourite colour?": "Blue"})
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, PLAN, llm, 5, read=lambda url, ats, company: forms[company])
    assert set(store["jobs"]) == {one, two, three} and len(llm.calls) == 2  # 一次答题，一次分组
    assert "18 years" not in llm.calls[0]  # 答案库里就是 Yes，不用问
    assert not store["jobs"][three]["blockers"] and [g["ask"] for g in store["questions"]] == ["问：Do you own a boat?"]
    assert sorted(store["questions"][0]["free"]) == sorted([one, two]) and "马上能填 2 个" in a.show(store)
    a.save(a.STORE, store)
    with a.closing(a.ReadOnly()) as ro:
        again = a.scan(ro, PLAN, llm, 5, read=lambda *x: 1 / 0)
    assert len(llm.calls) == 2 and len(again["questions"]) == 1  # 题没变：不再读，也不再问


def test_limit_leaves_the_rest_undecided(b):  # noqa: F811
    jid = put(b, "one")
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, PLAN, Fake(), 0, read=lambda *x: [field("Do you own a boat?")])
    assert store["jobs"][jid]["unsure"] == 1 and not store["questions"]  # 没判断的不当成答不了，也不当成答得了
    b.conn.execute("UPDATE jobs SET trial = '12-23 10:00 试填没完成：有必填题答不了：Do you own a boat?' WHERE id = ?", (jid,))
    assert not a.retry(b, store, PLAN)[0][1]


def test_a_question_about_the_source_keeps_this_firms_own_list(monkeypatch):
    """来源题家家问法一样、选项不一样：记下来的是最后停下的那家的，不能拿它来判断另一家。"""
    monkeypatch.setattr(manager, "choices", lambda q: ["LinkedIn"] if q in ("How did you hear?", "Shift?") else [])
    said = "12-30 10:00 试填没完成：有必填题答不了：How did you hear?（没有你指定的来源，列表只有：Select One、Agency (BPTN)、Current Employee）；Shift?（可在 config/answers.yaml 补充答案后重新排队）"
    assert [(f["label"], f["options"]) for f in a.remembered({"trial": said})] == [("How did you hear?", ["Select One", "Agency (BPTN)", "Current Employee"]), ("Shift?", ["LinkedIn"])]
    said = "12-30 10:00 试填没完成：有必填题答不了：How did you hear?（可在 config/answers.yaml 补充答案后重新排队）"
    assert [f["options"] for f in a.remembered({"trial": said})] == [["LinkedIn"]]


def test_no_suggestion_without_a_source_for_personal_facts():
    g = {"keys": ["k"], "ask": "?", "suggest": "Yes", "basis": "", "already": 0, "match": "(", "one_company": False}
    q = {"label": "Will you need visa sponsorship (H-1B)?", "why": a.NO_ANSWER}
    got = a.checked(dict(g), [q])
    assert got["suggest"] == "" and re.search(got["match"], q["label"], re.I)  # 写坏的规则换成原题
    assert a.checked({**g, "basis": "签证表"}, [q])["suggest"] == "Yes"
    assert a.checked({**g, "match": "own a boat"}, [{"label": "Do you own a boat?", "why": a.NO_ANSWER}])["match"] == "own a boat"
    assert a.checked({**g, "match": ".*"}, [{"label": "Do you own a boat?", "why": a.NO_ANSWER}])["match"] != ".*"  # 什么都对得上的不要


def test_uncertain_conditions_are_one_question(b):  # noqa: F811
    quote = '{"kind": "status", "sure": false, "quote": "eligible to obtain an export license", "why": "w"}'
    ids = [put(b, n, hard=ASK % quote) for n in ("esri", "integra", "rfs")]
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, {**PLAN, "拿不准也投的岗位": [ids[2]]}, Fake(), 5, read=lambda *x: [field("Email", "text")])
    (g,) = store["questions"]
    assert g["why"] == a.CONDITION and sorted(g["free"]) == sorted(ids[:2]) and g["suggest"] == "不投"
    yes, no = a.snippet(g, "投", store["jobs"], "2026-12-25"), a.snippet(g, "不投", store["jobs"], "2026-12-25")
    assert "gate.py --answer 出口许可=投" in yes and "出口许可=不投" in no and yaml.safe_load(no) is None


def test_conditions_are_sorted_and_answered_the_way_gate_does(b):  # noqa: F811
    row = lambda quote, kind="other": ASK % json.dumps({"kind": kind, "sure": False, "quote": quote, "why": "w。"})  # noqa: E731
    based, odd, firm = (put(b, n, hard=row(q)) for n, q in (("k1", "Must be based in Los Angeles"), ("odd", "Must juggle"), ("firm", "Must be based in Boston; others will not be considered.")))
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, PLAN, Fake(), 5, read=lambda *x: [field("Email", "text")])
    assert sorted((g["condition"], g["jobs"]) for g in store["questions"]) == sorted([("要住在当地", [based]), ("", [odd]), ("", [firm])])  # 说死了的不归进同类
    g = next(g for g in store["questions"] if g["condition"])
    assert "gate.py --answer 要住在当地=投" in a.snippet(g, "投", store["jobs"]) and a.outlook(store) == ([based], [])


def test_family_facts_are_not_taken_from_the_works_here_rule(b):  # noqa: F811
    doctor = field("Are any of your immediate family members practicing health care professionals that may purchase our products?")
    here = field("Do you have any family member employed by our company?", n=1)
    jid = put(b, "heartflow")
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, PLAN, Fake({doctor["label"]: "No", here["label"]: "No"}), 5, read=lambda *x: [doctor, here])
    assert [x["label"] for x in store["jobs"][jid]["blockers"]] == [doctor["label"]]


def test_the_snippet_is_valid_and_fits(b):  # noqa: F811
    g = {"why": a.NO_ANSWER, "ask": "有车吗？", "match": "reliable (means of )?transport", "labels": ["Do you have reliable transportation?"], "companies": ["Envita"], "one_company": False, "jobs": []}
    (e,) = yaml.safe_load(a.snippet(g, 'Yes: "by bus"', {}, "2026-12-25"))
    assert e["answer"].startswith('Yes: "by bus"') and "company" not in e
    (e,) = yaml.safe_load(a.snippet({**g, "one_company": True}, "Yes", {}, "2026-12-25"))
    assert e["company"] == "Envita" and "Any other company: ignore this entry" in e["answer"]
    with pytest.raises(ValueError):
        a.snippet({**g, "labels": ["Something else"]}, "Yes", {})


def attempt(jid, status, at="2026-12-23T11:00:00"):
    adb = DB(config.DB_PATH)
    adb.conn.execute("UPDATE jobs SET ats = 'ashby' WHERE id = ?", (jid,))  # 假岗位的网址都是 Greenhouse 的
    adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason) VALUES (?, ?, 'submit', ?, '')", (jid, at, status))
    adb.commit(), adb.close()


def test_retry_only_what_can_work_now_and_only_once(b):  # noqa: F811
    boat = "12-23 10:00 试填没完成：有必填题答不了：Do you own a boat?（可在 config/answers.yaml 补充答案后重新排队）"
    ids = {n: put(b, n, trial=t, ats=s) for n, t, s in [
        ("known", boat, "ashby"), ("sent", boat, "ashby"), ("asked", boat.replace("a boat", "a plane"), "ashby"),
        ("refused", "12-23 10:00 试填没完成：网站拒绝程序访问（403），只能自己投", "ashby"), ("broke", "12-23 10:00 试填没完成：浏览器操作出错：Timeout", "ashby"),
        ("letter", "12-23 10:00 试填没完成：申请表必填 cover letter", "ashby"), ("fine", "12-23 10:00 试填完成，没有提交", "ashby")]}
    unsure = put(b, "unsure", trial=boat, status=board.UNSURE, ats="ashby")
    attempt(ids["sent"], "submitting"), attempt(ids["fine"], "dry_run", "2026-12-24T10:00:00")
    with a.closing(a.ReadOnly()) as ro:
        store = a.scan(ro, PLAN, Fake({"Do you own a boat?": "No"}), 5)
        rows = a.retry(ro, store, PLAN)
    assert {r["company"] for r, ok, _ in rows if ok} == {"known", "broke"}  # broke：同一个系统后来填通过了
    why = {r["company"]: w for r, _, w in rows}
    assert "点过提交" in why["sent"] and "a plane" in why["asked"] and "不绕过" in why["refused"] and "求职信" in why["letter"] and "unsure" not in why
    ok = [(r, w) for r, go, w in rows if go]
    assert sorted(a.put_back(b, ok)) == sorted([ids["known"], ids["broke"]]) and b.get(ids["known"])["trial"] == ""
    assert b.get(unsure)["trial"] == boat and b.get(ids["known"])["status"] == board.NEW
    b.conn.execute("UPDATE jobs SET trial = ? WHERE id = ?", (boat, ids["known"]))  # 又没填完
    (again,) = [x for x in a.retry(b, store, PLAN) if x[0]["company"] == "known"]
    assert not again[1] and "已经放回去" in again[2] and a.put_back(b, [(again[0], "")]) == []


def test_put_back_leaves_a_job_that_changed_meanwhile(b):  # noqa: F811
    jid = put(b, "one", trial="12-23 10:00 试填没完成：x")
    old = dict(b.get(jid))
    b.conn.execute("UPDATE jobs SET trial = '12-24 10:00 试填完成，没有提交' WHERE id = ?", (jid,))
    assert a.put_back(b, [(old, "")]) == [] and "试填完成" in b.get(jid)["trial"] and not a.load(a.RETRIED)


def test_waiting_ends_when_the_answers_change(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    for n in ("answers.yaml", "profile.yaml"):
        (tmp_path / n).write_text("")
        os.utime(tmp_path / n, (time.time() - 60,) * 2)
    assert a.waiting() == set()
    a.save(a.STORE, {"jobs": {"x": {"blockers": [{"why": a.NO_ANSWER}]}, "y": {"blockers": [{"why": a.CONDITION}]}, "z": {"blockers": []}}})
    assert a.waiting() == {"x"}
    os.utime(tmp_path / "answers.yaml", (time.time() + 60,) * 2)
    assert a.waiting() == set()


def test_a_required_letter_is_no_obstacle_once_the_program_writes_it(b, monkeypatch):  # noqa: F811
    box = [{**field("Cover Letter", "file"), "options": []}]
    old, new = "12-23 10:00 试填没完成：申请表必填 cover letter", "12-25 10:00 试填没完成：申请表必填 cover letter：读不到岗位描述，没法对着岗位写"
    ids = {n: put(b, n, trial=t, ats="ashby", jd=jd) for n, t, jd in [("old", old, "An internship."), ("new", new, "An internship."), ("noai", old, "Do not use AI for your application.")]}
    attempt(put(b, "fine", trial="x", ats="ashby"), "dry_run", "2026-12-24T10:00:00")
    look = lambda jid: [x["why"] for x in a.blockers(box, b.get(jid), {})[0]]  # noqa: E731
    assert look(ids["old"]) == [a.LETTER]
    profile = config.profile()
    monkeypatch.setattr(config, "profile", lambda: {**profile, "defaults": {**profile["defaults"], "cover_letter": "write_when_required"}})
    assert look(ids["old"]) == [] and look(ids["noai"]) == [a.LETTER]
    box[0]["label"] = "Resume and cover letter as one PDF"  # 简历和求职信合成一个文件传
    assert look(ids["old"]) == [] and look(ids["noai"]) == [a.LETTER]
    box[0]["label"] = "Cover Letter"
    with a.closing(a.ReadOnly()) as ro:
        rows = a.retry(ro, a.scan(ro, PLAN, Fake(), 5), PLAN)
    assert {r["company"]: ok for r, ok, _ in rows} == {"old": True, "new": False, "noai": False}
