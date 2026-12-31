"""第 42 批，质检另写的：点了“下一页”再没看到网页、Sysco 的 My Experience、职位名缩写、语言水平。只用自己写的网页和虚构的人。"""
from collections import Counter
from types import SimpleNamespace

import pytest
from test_reuse import LLM, ROW, Site, _own_cache, browser  # noqa: F401
from test_submit_marker import _db, _fake_run, _row, home  # noqa: F401

from jobagent import config
from jobagent.apply import answers, forms, runner
from jobagent.apply.adapters import _ENTRIES_JS, Workday

ONE = """<h1>Step 1</h1><form action="/2"><label for=n>First Name*</label><input id=n name=n required><button type=submit>Continue</button></form>"""
TWO = """<h1>Step 2</h1><form action="/3"><label for=c>Shoe size*</label><input id=c name=c required><button type=submit>Continue</button></form>"""
AGAIN = ONE.replace("<form", "<p role=alert>Something went wrong, try again</p><form")


def apply(browser, tmp_path, monkeypatch, pages):  # noqa: F811
    class Web(Site):
        NEXT = Site.NEXT

        def __init__(self): self.seen = []

        def open(self, page, row, ctx, snapshot):
            def answer(route):
                path = "/" + route.request.url.split("?")[0].rsplit("/", 1)[1]
                self.seen.append(path)
                body = pages.get(path)
                route.fulfill(status=200, content_type="text/html", body=body) if body else route.abort("namenotresolved")
            page.route("**/*", answer)
            page.goto("https://jobs.example/1")
    web = Web()
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": web)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"Shoe size": answers.UNKNOWN}), profile=config.profile(), mode="submit", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    return runner.apply_job(browser, ROW, ctx), ctx, web.seen


def test_next_was_pressed_and_the_net_went(browser, tmp_path, monkeypatch):  # noqa: F811
    out, ctx, seen = apply(browser, tmp_path, monkeypatch, {"/1": ONE})
    assert "/2" in seen and out.status in ("failed", "blocked", "retry") and ctx.turned


def test_another_page_came_so_next_sent_nothing(browser, tmp_path, monkeypatch):  # noqa: F811
    out, ctx, seen = apply(browser, tmp_path, monkeypatch, {"/1": ONE, "/2": TWO})
    assert "/2" in seen and out.status in ("failed", "blocked") and "Shoe size" in out.reason and not ctx.turned


def test_the_same_page_again_proves_nothing(browser, tmp_path, monkeypatch):  # noqa: F811
    out, ctx, seen = apply(browser, tmp_path, monkeypatch, {"/1": ONE, "/2": AGAIN.replace("<h1>", "<script>history.replaceState(0, '', '/1')</script><h1>")})
    assert "/2" in seen and out.status == "failed" and ctx.turned


@pytest.mark.parametrize("status", ["failed", "retry"])
def test_the_result_says_so(home, monkeypatch, status):  # noqa: F811
    """也要过得了“重试够了，改记失败”那一步；下一份从头算。"""
    db = _db(home / "jobs.db", "Acme Robotics")
    _fake_run(monkeypatch)

    def one(session, row, ctx):
        ctx.turned = "Step 1"
        return runner.Outcome(status, "x")
    monkeypatch.setattr(runner, "apply_job", one)
    results = runner._run_apply(db, "submit", 1, [_row(db, "Acme Robotics")["id"]], True, False, 1, SimpleNamespace(usage=Counter()), None)
    assert [(o.status, o.turned) for _, o in results] == [("failed", True)]


# ---- Sysco ----
@pytest.fixture(scope="module")
def page(browser):  # noqa: F811
    p = browser.new_page()
    p.route("**/*", lambda r: r.abort())
    yield p
    p.close()


def entry(name, n, size=3):
    return f'<div><h4>{name} {n}</h4><button type=button onclick="this.parentElement.remove(); window.gone = \'{name} {n}\'">Delete</button><label for=t{n}{name[:1]}>Job Title*</label><input id=t{n}{name[:1]} value=x></div>'


JOBS = "".join(entry("My Experience", n) for n in (1, 2))


@pytest.mark.parametrize("before", ["<h3>Certifications</h3>", "<h3>Languages</h3><h4>Languages 1</h4><button type=button>Delete</button>"])
def test_a_section_before_the_jobs_is_not_the_jobs(page, before):
    """整页的标题也叫 My Experience：它和真正那一栏之间的“Add”“Delete”不是工作经历的。"""
    page.set_content(f"""<form id=f><h2>My Experience</h2>{before}<button type=button id=wrong>Add</button>
      <h3>My Experience</h3>{JOBS}<button type=button id=right>Add Another</button><h3>Resume/CV</h3><button type=button>Add</button></form>""")
    assert page.evaluate(_ENTRIES_JS, None) == {"work": 2}
    assert page.evaluate("[...document.querySelectorAll('[data-ja-add]')].map((e) => e.id)") == ["right"]
    page.evaluate(_ENTRIES_JS, "work")
    assert page.evaluate("window.gone") == "My Experience 2"


def test_the_section_with_no_entry_yet(page):
    """网站没从简历里读出工作：这一栏只有一个 Add，也得认出来，不然整份申请没有工作经历。"""
    page.set_content("""<form id=f><h2>My Experience</h2><h3>My Experience</h3><p>DRIVER CANDIDATES: past 10 years.</p><button type=button id=right>Add</button>
      <h3>Resume/CV</h3><button type=button>Add</button></form>""")
    w = Workday.__new__(Workday)
    w.root = "#f"
    assert w._entries(page) == {"work": 0} and page.evaluate("[...document.querySelectorAll('[data-ja-add]')].map((e) => e.id)") == ["right"]


@pytest.mark.parametrize("heads", ["<h2>My Experience</h2>", "<h1>My Experience</h1><h2>My Experience</h2>", "<h2>My Experience</h2><h2>My Experience</h2><p>Tell us.</p>"])
def test_elsewhere_the_title_is_only_a_title(page, heads):
    page.set_content(f"""<form id=f>{heads}<h3>Work Experience</h3>{''.join(entry('Work Experience', n) for n in (1, 2, 3))}<button type=button id=w>Add Another</button>
      <h3>Education</h3><button type=button id=e>Add</button><h3>Languages</h3><button type=button>Add</button></form>""")
    assert page.evaluate(_ENTRIES_JS, None) == {"work": 3, "edu": 0}
    assert page.evaluate("[...document.querySelectorAll('[data-ja-add]')].map((e) => e.id)") == ["w", "e"]
    page.set_content(f"<form id=f>{heads}<h3>Resume/CV</h3><button type=button>Add</button><h3>Websites</h3><button type=button>Add</button></form>")
    assert page.evaluate(_ENTRIES_JS, None) == {}


@pytest.mark.parametrize("text, name", [("My Experience\nWork Experience\nWork Experience 1", "Work Experience 1"), ("My Experience\nMy Experience\nMy Experience 1", "My Experience 1"),
                                        ("My Experience\nIn my experience 1 year is enough\nWork Experience 1", "Work Experience 1")])
def test_the_text_of_the_review_page(text, name):
    import re
    assert re.findall(rf"(?im)^\s*{forms.work_section(text)} \d+\s*$", text)[-1].strip() == name


# ---- 职位名、语言水平 ----
def test_short_forms_are_for_a_title_box_only():
    words = "I was a Data Management Intern. I supported the Engineering team."
    box = {"label": "Please give your job title and what you did", "kind": "textarea", "maxlength": 60}
    assert answers._short_title(box, words) == words
    for label in ("Work Experience 2 — Job Title", "Job Title*", "Position Title", "Work Experience 1 — Title"):
        assert answers._short_title({"label": label, "kind": "text", "maxlength": 25}, "Investment Assistant Intern") == "Investment Asst. Intern"
    for label in ("Company", "Certification title held by", "Entitled", "Department"):
        assert answers._short_title({"label": label, "kind": "text", "maxlength": 25}, "Investment Assistant Intern") == "Investment Assistant Intern"
    assert answers._short_title({"label": "Job Title", "kind": "text", "maxlength": 27}, "Investment Assistant Intern") == "Investment Assistant Intern"  # 放得下就不动
    assert answers._fits(answers._short_title({"label": "Job Title", "kind": "text", "maxlength": 10}, "Investment Assistant Intern"), 10) == answers.UNKNOWN


@pytest.mark.parametrize("options, right", [(["None", "Basic", "Good", "Excellent"], "Excellent"), (["Yes", "No"], None), (["1", "2", "3"], None)])
def test_reading_and_writing_boxes(options, right):
    from test_stuck_boxes import levels
    p = {"language_levels": {"Chinese": "highest", "English": "advanced"}}
    box = lambda i, label, value="", opts=(): {"id": i, "label": label, "kind": "combobox", "value": value, "options": list(opts)}  # noqa: E731
    got = levels([box("l", "Language", "Chinese (Mandarin)"), box("r", "Read", "", options), box("w", "Write", "", options)], p)
    assert {k: v for k, v in got.items() if v in options} == ({"r": right, "w": right} if right else {})
    # 没有语言名在上面的“Read”“Understand”，不碰
    assert not levels([box("r", "Read", "", options), box("u", "Understand", "", options)], p)


def test_no_new_ending_is_a_level():
    for label in ("read this", "i understand", "understand the terms", "writes", "read only", "write in", "speak up"):
        assert not answers._LEVEL_BOX.match(label), label
