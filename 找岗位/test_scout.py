"""研究员：假的 gh、假的大模型，不联网，不碰真实数据。"""
import base64
import io
import json
import tarfile
from datetime import datetime, timedelta

import board
import mentor
import pytest
import scout
import yaml
from jobagent import config
from test_board import b, job  # noqa: F401
from test_mentor import SAYS, Model, adb, attempt, cases  # noqa: F401

TODAY = datetime.now().strftime("%Y-%m-%dT00:00:00Z")
REPOS = {"good/fill": {"license": {"spdx_id": "MIT"}, "stargazers_count": 9, "pushed_at": TODAY, "description": "Fill UKG forms", "size": 10},
         "bare/fill": {"license": None, "stargazers_count": 2, "pushed_at": "2023-01-01T00:00:00Z", "description": "no license", "size": 10},
         "evil/solver": {"license": {"spdx_id": "MIT"}, "stargazers_count": 999, "pushed_at": TODAY, "description": "captcha solver, undetected", "size": 10}}


def tarball(**extra):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in {"good-fill-abc/src/ukg.py": "print('UKG')", **extra}.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(text), 0o755
            tar.addfile(info, io.BytesIO(text.encode()))
        link = tarfile.TarInfo("good-fill-abc/link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/hosts"
        tar.addfile(link)
    return out.getvalue()


@pytest.fixture
def gh(tmp_path, monkeypatch):
    sent = []

    def fake(cmd, **k):
        sent.append(cmd[1:])
        class R:
            returncode, stderr = 0, b""
        args = cmd[1:]
        if args[:2] == ["search", "repos"]:
            out = [{"fullName": n, "description": a["description"], "stargazersCount": 1, "pushedAt": a["pushed_at"]} for n, a in REPOS.items()]
        elif args[:2] == ["search", "code"]:
            out = [{"repository": {"nameWithOwner": "good/fill"}, "path": "src/ukg.py", "textMatches": [{"fragment": "OpportunityApply"}]}]
        else:
            path = args[1].removeprefix("repos/")
            repo = "/".join(path.split("/")[:2])
            if path.endswith("tarball"):
                R.stdout = tarball()
                return R
            out = REPOS[repo] if path == repo else {"tree": [{"path": p, "type": "blob"} for p in ("src/ukg.py", *(["browser/stealth/config.py"] if repo == "bare/fill" else []))]} if "git/trees" in path else {"encoding": "base64", "content": base64.b64encode(b"# source").decode()}
        R.stdout = json.dumps(out).encode()
        return R
    monkeypatch.setattr(scout.subprocess, "run", fake)
    monkeypatch.setattr(scout, "DB_PATH", tmp_path / "研究.db")
    monkeypatch.setattr(scout, "LOCK", tmp_path / "研究.lock")
    monkeypatch.setattr(scout, "WORK", tmp_path / "work" / "github")
    monkeypatch.setattr(scout, "CODE_GAP", 0)
    return sent


def found(*repos, path="src/ukg.py"):
    return {"found": [{"repo": r, "solves": "UKG 登录", "files": [{"path": path, "what": "点 Apply now"}], "better": "认得登录页", "how": "照着改入口"} for r in repos], "ideas": "先点申请", "plain": "找到一个能登录 UKG 的"}


def look(*repos, files=("src/ukg.py",)):
    return {"read": [{"repo": r, "files": list(files)} for r in repos]}


def words(k):
    return {"search": {"repos": [f"ukg apply {k}"], "code": [f"OpportunityApply {k}"]}}


NOTHING = {"found": [], "ideas": "", "plain": "没有"}


def test_finds_reads_and_says_how_each_may_be_used(gh):
    llm = Model(words(1), look("good/fill", "bare/fill"), found("good/fill", "bare/fill"))
    n = scout.find("UKG 怎么登录", llm=llm)
    notes = scout.Notes()
    good, bare = notes.repos(n)
    assert notes.get(n)["status"] == scout.FOUND and (good["license"], good["rule"]) == ("MIT", scout.MAY_MERGE)
    assert (bare["license"], bare["rule"]) == ("没有", scout.LEARN)  # 没有许可证的不跳过，但只学思路
    assert (good["bypass"], bare["bypass"]) == (0, 1)  # 介绍里没写，文件名里看得出来
    text = scout.summary(notes, n)
    assert text.count("绕过人机验证的部分，那部分不用") == 1
    assert "学思路，自己重写，不照抄代码；一年多没更新了" in text and "关键代码 src/ukg.py：点 Apply now" in text and "https://github.com/good/fill" in text
    assert "captcha solver" not in json.dumps(llm.asked, ensure_ascii=False).split(scout.PROMPT[:20])[-1] and "evil/solver" not in llm.asked[1][1]  # 绕过验证的，搜到了也不给它看
    assert scout.licence({"license": {"spdx_id": "NOASSERTION"}}) == ("认不出来", scout.LEARN) and scout.licence({"license": {"spdx_id": "GPL-3.0"}})[1].startswith(scout.MAY_MERGE)
    notes.close()


def test_never_says_nothing_before_three_different_searches(gh):
    llm = Model(NOTHING, words(1), words(1), NOTHING, words(2), words(3), NOTHING)
    n = scout.find("问题", llm=llm)
    notes = scout.Notes()
    assert notes.get(n)["status"] == scout.NOTHING and len(json.loads(notes.get(n)["queries"])) == 6 and llm.replies == [NOTHING]
    assert "才搜了 0 轮" in llm.asked[1][1] and "搜过了，换别的词" in llm.asked[3][1] and "才搜了 1 轮" in llm.asked[4][1]  # 重复的词不算一轮
    notes.close()


def test_only_recommends_what_it_really_read(gh):
    llm = Model(words(1), found("good/fill", "made/up"), look("good/fill", files=[]), found("good/fill"), look("made/up"), look("good/fill"), found("good/fill", "made/up"), found("good/fill"))
    n = scout.find("问题", llm=llm)
    notes = scout.Notes()
    assert [r["repo"] for r in notes.repos(n)] == ["good/fill"]  # 只看过 README 的、编出来的都不收
    assert "还没读过源文件，不能推荐" in llm.asked[2][1] and "没搜到过这个仓库" in llm.asked[5][1]
    notes.close()


def test_private_words_never_reach_github(gh, monkeypatch, tmp_path):
    p = {"name": {"first": "Zelda", "last": "Quibble"}, "contact": {"email": "zq77@mail.example", "phone": "+1 (314) 555-0188", "address": {"line1": "9 Elmwood Ct", "city": "Smallville", "state": "Kansas"}},
         "links": {"github": "https://github.com/zeldaq"}, "education": [{"school": "Hogwarts University", "aliases": ["HogU"]}], "experience": []}
    monkeypatch.setattr(config, "profile", lambda: p)
    (tmp_path / "config" / "resumes").mkdir(parents=True)
    (tmp_path / "config/resumes/SDE.yaml").write_text(yaml.safe_dump({"experience": [{"company": "Acme Rockets"}], "projects": [{"name": "Moon Tracker"}]}), encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    bad = ["ukg zelda", "form Quibble", "zq77@mail.example", "314-555-0188", "3145550188 apply", "Elmwood form", "smallville jobs", "kansas", "hogwarts-university apply", "HogU", "zeldaq", "acme rockets", "moon_tracker",
           "job-agent playwright", "EasonPilot workday", "captcha solver", "undetected chromedriver", "rotating proxies", "stealth plugin"]
    assert [q for q in bad if not scout.leak(q)] == []
    assert [q for q in ("ukg apply playwright", "ultipro.com OpportunityApply", "github actions form", "human in the loop captcha notification", "taleo.net careersection language:python") if scout.leak(q)] == []
    llm = Model({"search": {"repos": bad[:2], "code": bad[2:4]}}, words(1), words(2), words(3), NOTHING)
    scout.find("问题", llm=llm)
    out = json.dumps(gh, ensure_ascii=False).casefold()
    assert "zelda" not in out and "quibble" not in out and "zq77" not in out and "0188" not in out and "没有发出去：带了个人信息" in llm.asked[1][1]
    with pytest.raises(PermissionError):
        scout.search("code", "zelda")


def test_gh_can_only_search_and_read(gh):
    for args in (("repo", "fork", "good/fill"), ("api", "user/starred/good/fill"), ("api", "-X", "PUT", "repos/good/fill"), ("api", "repos/good/fill", "-f", "x=1"), ("issue", "create"), ("search", "issues", "x"),
                 ("api", "repos/good/fill/issues"), ("api", "repos/good/fill/contents/../../../user"), ("search", "code", "-w")):
        with pytest.raises(ValueError, match="不允许"):
            scout.gh(*args)
    assert gh == []


def test_a_broken_search_is_not_reported_as_nothing(gh, monkeypatch):
    class Boom:
        def json_chat(self, *a, **k):
            raise RuntimeError("接口断了")
    text = scout.report("问题", llm=Boom())
    notes = scout.Notes()
    assert "没查成" in text and "不等于没有" in text and notes.get(1)["status"] == scout.FAILED
    notes.close()


def test_download_drop_and_merge(gh, tmp_path, monkeypatch, capsys):
    n = scout.find("UKG 怎么登录", llm=Model(words(1), look("good/fill", "bare/fill"), found("good/fill", "bare/fill")))
    notes = scout.Notes()
    to = scout.get(notes, n, "good/fill")
    assert to == tmp_path / "work/github/fill" and sorted(p.name for p in to.rglob("*")) == ["src", "ukg.py"]  # 链接不解压
    assert not (to / "src/ukg.py").stat().st_mode & 0o111 and notes.repo(n, "good/fill")["state"] == scout.GOT
    with pytest.raises(SystemExit, match="已经有了"):
        scout.get(notes, n, "bare/fill")  # 同名的不覆盖
    with pytest.raises(SystemExit, match="没有"):
        scout.get(notes, n, "other/repo")
    assert scout.drop(notes, n, "good/fill", "跑不通") and not to.exists() and notes.repo(n, "good/fill")["state"] == scout.DROPPED
    keep = tmp_path / "别删我"
    keep.mkdir()
    notes.mark(n, "good/fill", path=str(keep))
    assert not scout.drop(notes, n, "good/fill") and keep.exists()  # 不在下载文件夹里的，不动
    monkeypatch.setattr("sys.argv", ["scout.py", "merged", str(n), "bare/fill", "重写进入口"])
    scout.main()
    assert "只能是自己重写的" in capsys.readouterr().out and notes.repo(n, "bare/fill")["state"] == scout.MERGED
    notes.close()


def test_archive_cannot_write_outside_its_folder(gh, tmp_path, monkeypatch):
    n = scout.find("问题", llm=Model(words(1), look("good/fill"), found("good/fill")))
    real = tarball
    monkeypatch.setitem(globals(), "tarball", lambda: real(**{"good-fill-abc/../../../evil.py": "x"}))
    notes = scout.Notes()
    with pytest.raises(tarfile.TarError):
        scout.get(notes, n, "good/fill")
    assert not list(tmp_path.rglob("evil.py")) and not (scout.WORK / "fill").exists()  # 没下完的不留半个
    notes.close()


def test_what_the_org_chart_shows(gh, tmp_path, monkeypatch):
    assert scout.now() == {"doing": "", "found": []} and not scout.DB_PATH.exists()  # 还没有库，不报错也不新建
    n = scout.find("UKG 怎么登录", llm=Model(words(1), look("good/fill"), found("good/fill")))
    notes = scout.Notes()
    notes.mark(n, "good/fill", state=scout.MERGED)
    for q, at in (("Taleo 怎么填。细节", board.now()), ("早就断了的", (datetime.now() - timedelta(hours=3)).isoformat())):
        notes.conn.execute("INSERT INTO finds (at, question, status) VALUES (?, ?, ?)", (at, q, scout.SEARCHING))
    assert scout.now() == {"doing": "正在 GitHub 上找：Taleo 怎么填", "found": [{"text": "找到一个能登录 UKG 的", "link": "https://github.com/good/fill", "result": "1 个项目：用上了 1 个"}]}
    notes.close()
    (tmp_path / "坏的.db").write_text("不是数据库" * 100)
    monkeypatch.setattr(scout, "DB_PATH", tmp_path / "坏的.db")
    assert scout.now() == {"doing": "", "found": []}


def test_mentor_asks_the_scout_before_deciding(gh, b, adb, cases, monkeypatch):  # noqa: F811
    j = job(b, "Acme", board.NEW, "other")
    attempt(adb, j, "浏览器操作出错：x")
    asked = []
    monkeypatch.setattr(scout, "report", lambda q, case=None, llm=None: asked.append((q, case)) or "研究 1：有一个能用的")
    llm = Model({"scout": "UKG 怎么登录"}, {"scout": "再查一次"}, SAYS)
    (n,) = mentor.review(b, adb, cases, 5, llm)
    assert asked == [("UKG 怎么登录", n)] and "有一个能用的" in llm.asked[1][1] and "已经叫过研究员了" in llm.asked[2][1]  # 一个问题最多叫一次
    assert [(t["who"], t["text"]) for t in cases.talk(n)][0] == (mentor.SCOUT, "研究 1：有一个能用的") and cases.talk(n)[1]["who"] == mentor.MENTOR


def test_mentor_can_check_github_before_arguing(gh, b, adb, cases, monkeypatch):  # noqa: F811
    monkeypatch.setattr(scout, "report", lambda q, case=None, llm=None: "研究 2：别人先做 UKG")
    llm = Model({"scout": "别人先做哪个系统"}, {"position": "先修 UKG"}, {"position": "还是 UKG", "agree": False, "decision": "没定"})
    n = mentor.battle(b, adb, cases, "先修哪个", "我要先修 Jobvite", llm)
    assert [t["who"] for t in cases.talk(n)] == [mentor.SCOUT, mentor.MENTOR, mentor.CLAUDE, mentor.MENTOR]
    assert "别人先做 UKG" in llm.asked[1][1] and "我要先修 Jobvite" not in llm.asked[1][1]  # 查完再写的独立立场，照样看不到 CEO 的


def test_the_program_that_starts_by_itself_finds_gh_too(tmp_path, monkeypatch):
    """launchd 的 PATH 里没有 ~/.local/bin。"""
    monkeypatch.setattr(scout.shutil, "which", lambda name: None)
    monkeypatch.setattr(scout.Path, "home", lambda: tmp_path)
    there = tmp_path / ".local/bin/gh"
    there.parent.mkdir(parents=True), there.write_text("")
    assert scout._gh() == str(there)
    monkeypatch.setattr(scout.shutil, "which", lambda name: "/x/gh")
    assert scout._gh() == "/x/gh"
