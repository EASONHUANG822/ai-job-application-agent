"""导师：不联网，用假的大模型，不碰真实数据。"""
import json
from datetime import datetime, timedelta

import board
import mail_report
import mentor
import pytest
from jobagent import config
from jobagent.db import DB
from test_board import b, job  # noqa: F401


@pytest.fixture
def adb(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    db = DB(tmp_path / "jobs.db")
    yield db
    db.close()


@pytest.fixture
def cases(tmp_path):
    c = mentor.Cases(tmp_path / "导师.db")
    yield c
    c.close()


def attempt(adb, jid, reason, status="blocked", url="https://jobs.example.com/1", minutes=0, mode="dry_run"):
    at = (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason, answers, screenshots, final_url) VALUES (?, ?, ?, ?, ?, '[]', '[]', ?)",
                     (jid, at, mode, status, reason, url))
    adb.conn.commit()


class Model:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def json_chat(self, system, user, max_tokens=0):
        self.asked.append((system, json.dumps(user, ensure_ascii=False)))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


SAYS = {"kind": "程序", "cause": "按钮没点", "plan": "改 open", "ask": "", "agree": True, "message": "先修按钮"}


def test_same_question_and_same_system_are_one_problem(b, adb):  # noqa: F811
    ids = [job(b, n, board.NEW, "other") for n in "abcdefg"]
    ukg = "https://recruiting2.ultipro.com/x"
    attempt(adb, ids[0], "页面上没有找到申请表（这个网站可能需要先登录，请手动投）", url=ukg)
    attempt(adb, ids[1], "页面上没有找到申请表（这个网站可能需要先登录，请手动投）", url="https://acme.rec.pro.ukg.net/y")
    for k in (2, 3):
        attempt(adb, ids[k], "有必填题答不了：Zip Code；Reason for Leaving（可在 config/answers.yaml 补充答案后重新排队）")
    attempt(adb, ids[4], "遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投")
    attempt(adb, ids[5], "有必填题答不了：Zip code *"), attempt(adb, ids[5], "已填完", "dry_run", minutes=1)  # 后来填成了
    attempt(adb, ids[6], "岗位已关闭或不再接受申请", "skip")
    got = {k: sorted(f["jobs"]) for k, f in mentor.stuck(b, adb).items()}
    assert sorted(got.values()) == sorted([sorted(ids[:2]), sorted(ids[2:4]), [ids[4]]])


def test_review_talks_reopens_and_closes_by_itself(b, adb, cases):  # noqa: F811
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "找不到「下一步」或「提交」按钮（这个网站可能需要先登录，请手动投）")
    (n,) = mentor.review(b, adb, cases, 5, Model(SAYS))
    assert cases.get(n)["status"] == mentor.TALKING and cases.get(n)["plan"] == "改 open"
    assert mentor.review(b, adb, cases, 5, Model(SAYS)) == []  # 说过的不再重新分析
    llm = Model({**SAYS, "message": "同意"})
    mentor.say(b, adb, cases, n, "我觉得先改正则", llm)
    assert "我觉得先改正则" in llm.asked[0][1] and [t["who"] for t in cases.talk(n)] == ["导师", "Claude", "导师"]
    cases.update(n, status=mentor.WAITING)
    assert mentor.collect(b, adb, cases) == []  # 还没重试，不算又出现
    attempt(adb, j, "找不到「下一步」或「提交」按钮", minutes=1)
    assert mentor.collect(b, adb, cases) == [n] and cases.talk(n)[-1]["who"] == "系统"
    attempt(adb, j, "已填完", "dry_run", minutes=2)
    mentor.collect(b, adb, cases)
    assert cases.get(n)["status"] == mentor.SOLVED and b.get(j)["status"] == board.NEW  # 不动总表的状态


def test_only_what_he_must_decide_reaches_the_user(b, adb, cases):  # noqa: F811
    ask, wall, no = job(b, "Ask", board.NEW, "greenhouse"), job(b, "Wall", board.NEW, "other"), job(b, "No", board.NEW, "other")
    b.conn.execute("UPDATE jobs SET advice = '建议投' WHERE id IN (?, ?)", (ask, wall))
    attempt(adb, ask, "有必填题答不了：Have you published a paper?")
    attempt(adb, wall, "遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投"), attempt(adb, no, "遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投")
    llm = Model({"kind": "本人", "cause": "资料里没有", "plan": "", "ask": "发表过论文吗？<b>", "message": "只有他知道"})
    assert len(mentor.review(b, adb, cases, 5, llm)) == 1 and len(llm.asked) == 1  # 人机验证的不问大模型
    (c,) = cases.rows(mentor.TALKING)
    assert mentor.for_user(b, cases)[0] == [] and c["ask"] == "发表过论文吗？<b>"  # 导师不直接问他，先交给 CEO
    cases.update(c["n"], status=mentor.USER)  # CEO 决定要问
    decide, hand = mentor.for_user(b, cases)
    assert [d["text"] for d in decide] == ["发表过论文吗？<b>"] and "Ask" in decide[0]["note"] and [h["text"].split(" — ")[0] for h in hand] == ["Wall"]
    r = mail_report.report(adb, b, datetime(2026, 12, 23), datetime(2026, 12, 24))
    r[mail_report.DECIDE], r[mail_report.HAND] = decide, hand
    assert "发表过论文吗？&lt;b&gt;" in mail_report.as_html(r) and "投递要你定的 1 件" in mail_report.as_text(r)


def test_mentor_reads_code_but_never_secrets(b, adb, cases):  # noqa: F811
    files = mentor.readable()
    assert "找岗位/mentor.py" in files and not [f for f in files if any(w in f for w in (".env", "credentials", "profile.yaml", ".db"))]
    for name in ("EasonPilot/.env", "EasonPilot/credentials.txt", "找岗位/../EasonPilot/.env", "/etc/hosts", "EasonPilot/config/profile.yaml"):
        assert mentor.look({"file": name}).startswith("不能看")
    assert "def look" in mentor.look({"grep": r"^def look"}) and "正则写错" in mentor.look({"grep": "("})
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "浏览器操作出错：x")
    llm = Model({"look": [{"file": "EasonPilot/credentials.txt"}, "乱写"]}, SAYS)
    (n,) = mentor.review(b, adb, cases, 5, llm)
    assert "不能看这个文件" in llm.asked[1][1] and cases.get(n)["cause"] == "按钮没点"


def test_a_failed_analysis_is_tried_again_next_time(b, adb, cases):  # noqa: F811
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "浏览器操作出错：x")
    assert mentor.review(b, adb, cases, 5, Model({})) == [] and cases.rows(mentor.NEW)
    assert len(mentor.review(b, adb, cases, 5, Model(SAYS))) == 1


def test_claude_settles_a_problem_from_the_command_line(b, adb, cases, monkeypatch, tmp_path, capsys):  # noqa: F811
    j = job(b, "Acme", board.NEW, "greenhouse")
    attempt(adb, j, "有必填题答不了：Can you work for any employer?")
    (n,) = mentor.review(b, adb, cases, 5, Model(SAYS))
    monkeypatch.setattr(mentor, "DB_PATH", tmp_path / "导师.db")
    for cmd, status in (("take", mentor.WORKING), ("user", mentor.USER), ("park", mentor.PARKED), ("hand", mentor.BY_HAND), ("fixed", mentor.WAITING)):
        monkeypatch.setattr("sys.argv", ["mentor.py", cmd, str(n), "说明"])
        mentor.main()
        assert cases.get(n)["status"] == status and cases.get(n)["ask"] == ("说明" if cmd == "user" else "")
    assert len(mentor.for_user(b, cases)[0]) == 0 and mentor.collect(b, adb, cases) == []


def test_plain_words_for_the_boss(b, adb, cases):  # noqa: F811
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "浏览器操作出错：x")
    words = {"plain_title": "按钮没点开", "plain_mentor": "先修按钮", "plain_ceo": "他编的"}
    (n,) = mentor.review(b, adb, cases, 5, Model({**SAYS, **words}))
    c = cases.get(n)
    assert (c["plain_title"], c["plain_mentor"], c["plain_ceo"]) == ("按钮没点开", "先修按钮", "")  # Claude 还没说过话，不替他表态
    assert mentor.plain(cases, Model({})) == 0  # 没有新的讨论，不用重写
    mentor.say(b, adb, cases, n, "我来改", Model({**SAYS, **words, "plain_ceo": "他来改"}))
    assert cases.get(n)["plain_ceo"] == "他来改"
    changed = cases.get(n)["changed"]
    cases.conn.execute("UPDATE cases SET plain_at = '2026-01-01T00:00:00' WHERE n = ?", (n,))
    llm = Model({str(n): {**words, "plain_ceo": "改好了"}, "999": words})
    assert mentor.plain(cases, llm) == 1 and len(llm.asked) == 1 and "我来改" in llm.asked[0][1]
    assert cases.get(n)["plain_ceo"] == "改好了" and cases.get(n)["changed"] == changed


def test_old_records_get_the_new_columns(tmp_path):
    db = mentor.sqlite3.connect(tmp_path / "old.db")
    db.execute("CREATE TABLE cases (n INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, status TEXT NOT NULL, jobs TEXT NOT NULL DEFAULT '[]', "
               "cause TEXT NOT NULL DEFAULT '', plan TEXT NOT NULL DEFAULT '', ask TEXT NOT NULL DEFAULT '', opened TEXT NOT NULL, changed TEXT NOT NULL)")
    db.execute("INSERT INTO cases (key, title, status, opened, changed) VALUES ('k', '旧问题', ?, '', '')", (mentor.TALKING,))
    db.commit(), db.close()
    c = mentor.Cases(tmp_path / "old.db")
    assert c.get(1)["title"] == "旧问题" and c.get(1)["plain_mentor"] == ""
    c.close()


def test_battle_starts_blind_and_stops_after_three_rounds(b, adb, cases, monkeypatch, tmp_path):  # noqa: F811
    llm = Model({"position": "先修 UKG"}, {"position": "还是 UKG", "attack": "没有证据", "agree": False, "decision": "没定"}, {"position": "行", "concede": "你说得对", "agree": True, "decision": "先修 Jobvite"})
    n = mentor.battle(b, adb, cases, "先修哪个", "我要先修 Jobvite", llm)
    assert "我要先修 Jobvite" not in llm.asked[0][1] and "我要先修 Jobvite" in llm.asked[1][1]  # 第一轮看不到 CEO 的立场
    assert [t["who"] for t in cases.talk(n)] == [mentor.MENTOR, mentor.CLAUDE, mentor.MENTOR] and "（不同意）" in cases.talk(n)[-1]["text"] and cases.get(n)["cause"] == "没有证据"
    assert mentor.battle(b, adb, cases, str(n), "Jobvite 不用账号", llm) == n
    assert cases.talk(n)[-1]["text"].endswith("（同意）") and (cases.get(n)["plan"], cases.get(n)["cause"]) == ("先修 Jobvite", "")
    mentor.battle(b, adb, cases, str(n), "第三轮", llm)
    with pytest.raises(SystemExit, match="已经辩了 3 轮"):
        mentor.battle(b, adb, cases, str(n), "第四轮", llm)
    mentor.collect(b, adb, cases)
    assert cases.get(n)["status"] == mentor.TALKING  # 议题没有卡住的岗位，但不能因此自动算解决
    monkeypatch.setattr(mentor, "DB_PATH", tmp_path / "导师.db")
    monkeypatch.setattr("sys.argv", ["mentor.py", "settle", str(n), "先修 Jobvite"])
    mentor.main()
    assert cases.get(n)["plain_ceo"] == mentor.PLAIN_CEO["settle"] and cases.get(n)["status"] == mentor.SOLVED and "谈拢了：先修 Jobvite" in cases.talk(n)[-1]["text"]
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "浏览器操作出错：x")
    (other,) = mentor.review(b, adb, cases, 5, Model(SAYS))
    with pytest.raises(SystemExit, match="没有这个议题"):
        mentor.battle(b, adb, cases, str(other), "x", llm)
