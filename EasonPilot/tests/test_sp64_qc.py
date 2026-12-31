"""QC of batch 55: Oracle's Degree read as a plain box. Fictional applicant, a local page."""
import pytest

from jobagent.apply import ats_oracle
from test_oracle import SCHOOL_FORM, SCHOOLS, history, page  # noqa: F401
from test_reuse import browser  # noqa: F401

# `LIST`: a list that opens once something is typed, though nothing marks the box as one; what is only typed is lost, or becomes the first hit
BOX = """<label>Degree *<input id="deg" required></label><div id="drop"></div><img src="data:," onerror="
  const L = LIST, inp = document.getElementById('deg'), drop = document.getElementById('drop'); let ok = false;
  const hits = () => L.filter((x) => x.toLowerCase().includes(inp.value.toLowerCase()));
  inp.addEventListener('input', () => { ok = false; setTimeout(() => { if (inp.value) drop.replaceChildren(...hits().map((t) => { const o = document.createElement('div');
    o.setAttribute('role', 'option'); o.innerText = t; o.onmousedown = (e) => { e.preventDefault(); inp.value = t; ok = true; drop.replaceChildren(); }; return o; })); }, 150); });
  inp.addEventListener('blur', () => { if (L.length && !ok) inp.value = FIRST ? hits()[0] || '' : ''; drop.replaceChildren(); });">"""
HTML = SCHOOL_FORM.replace("function add() {", "function add() { if (!el('deg').value) return; (window.got = window.got || []).push(el('deg').value);")
DEGREES = "['Associate of Arts', 'Master of Science Bioethics', 'Master of Science', 'Bachelor of Science Nursing', 'Bachelor of Science']"


@pytest.fixture(autouse=True)
def science(monkeypatch):
    monkeypatch.setattr(ats_oracle.resume_fill.config, "bachelor_kind", lambda: "science")


@pytest.mark.parametrize("first", ["false", "true"])
def test_a_list_nobody_marked_as_one(page, monkeypatch, first):  # noqa: F811
    changed, tiles, qa = history(page, monkeypatch, extra=BOX.replace("LIST", DEGREES).replace("FIRST", first), data=SCHOOLS, html=HTML)
    assert page.evaluate("window.got") == ["Master of Science", "Bachelor of Science"] and len(tiles) == len(qa) == 2


def test_a_plain_box_beside_an_open_list_of_something_else(page, monkeypatch):  # noqa: F811
    other = "<div role=option>Master of Arts</div><div role=option>Master's Degree</div>"
    changed, tiles, qa = history(page, monkeypatch, extra=BOX.replace("LIST", "[]").replace("FIRST", "false") + other, data=SCHOOLS, html=HTML)
    assert page.evaluate("window.got") == ["Master of Science", "Bachelor of Science"] and len(tiles) == len(qa) == 2


def test_no_degree_and_no_level_is_not_typed(page, monkeypatch, caplog):  # noqa: F811
    caplog.set_level("INFO")
    bare = {"education": [{k: v for k, v in e.items() if k not in ("degree", "level")} for e in SCHOOLS["education"]]}
    changed, tiles, qa = history(page, monkeypatch, extra=BOX.replace("LIST", "[]").replace("FIRST", "false"), data=bare, html=HTML)
    assert not tiles and not qa and "没读到它的选项" in caplog.text
