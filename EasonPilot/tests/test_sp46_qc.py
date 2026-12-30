"""QC of batch 46: the phone number in the pattern the page names. Local pages, fictional applicant."""


import pytest
from test_reuse import LLM, _own_cache, browser, fill  # noqa: F401
from test_sp45_qc import form

from jobagent import config
from jobagent.apply import answers, forms, runner
from jobagent.apply.ats_phenom import Phenom

A, B = "(314) 555-0100", "314-555-0100"
T = "The value does not match the pattern 999-999-9999."


@pytest.fixture()
def write(browser):  # noqa: F811
    page = browser.new_page()

    def go(error, *boxes, extra=""):
        page.set_content(f'<form><div class="error" role="alert">{error}</div>' + "".join(f'<p><label for="b{i}">{label}</label><input id="b{i}" value="{value}" {extra}></p>' for i, (label, value) in enumerate(boxes)) + "</form>")
        done = runner._plain_phone(page, forms.snapshot(page))
        now = page.evaluate("[...document.querySelectorAll('input')].map((e) => e.value)")
        assert done == (now != [v for _, v in boxes])
        return now
    yield go
    page.close()


@pytest.mark.parametrize("error, now", [
    ("Phone number is not in the right format (xxx-xxx-xxxx)", B), ("Invalid phone (999-999-9999).", B), ("Enter it as ((999) 999-9999)", A), ("Phone format: (###)###-####", "(314)555-0100"),
    ("Please use +1 999-999-9999", "+1 " + B), ("Please use 1-999-999-9999", "1-" + B), ("Phone must be in the format NNN-NNN-NNNN", B), ("Use 000-000-0000", B), ("1. 999-999-9999", B),
    ("Use 999.999.9999", "314.555.0100"), ("Phone must have 10 digits", "3145550100")])
def test_every_way_to_write_the_pattern(write, error, now):
    assert write(error, ("Phone", A)) == [now]


def test_the_country_code_goes_when_the_pattern_has_none(write):
    assert write(T, ("Home Phone", "+1 (314) 555-0100"), ("Mobile Phone", "1-314-555-0100"), ("Work Phone", "+13145550100")) == [B] * 3
    assert write("Invalid phone", ("Home Phone", "+1 (314) 555-0100")) == ["+1 (314) 555-0100"]


def test_other_numbers_stay(write):
    boxes = [("Fax Number", A), ("Social Security Number", "123-45-6789"), ("Employer EIN", "12-3456789"), ("Start Date", "06/01/2027"), ("Phone screen date and time", "06/01/2027 10"),
             ("Work Phone", "(314) 555-0100 x12"), ("Phone", "+86 13912345"), ("Mobile", "+44 20 7946 09"), ("License number", "3145550100")]
    assert write(T, *boxes) == [v for _, v in boxes]
    for other in ("The value does not match the pattern 999-99-9999.", "Enter EIN as 99-9999999", "Enter the date as 99/99/9999", "ZIP must be 99999-9999", "Card number 9999-9999-9999-9999"):
        assert write(other, ("Home Phone", A)) == [A], other


def test_telephone_and_cellphone_are_phones(write):
    assert write(T, ("Telephone Number", A), ("Cellphone", A), ("Cellular Number", A)) == [B] * 3


def test_a_box_too_short_for_the_pattern_keeps_the_whole_number(write):
    assert write(T, ("Phone", "3145550100"), extra='maxlength="10"') == ["3145550100"]


STEP = form('<div class="field"><label for="p">Primary Phone</label><input id="p" required></div><div class="field"><label for="n">Nickname</label><input id="n" required></div><div class="error" role="alert" id="bad"></div>')
MOVE = """<script>window.kept = []; let heard = false; n.onkeydown = () => { heard = true };
  document.querySelector('form').onsubmit = (e) => { e.preventDefault(); const said = [];
  if (!/^\\d{3}-\\d{3}-\\d{4}$/.test(p.value)) said.push('The value does not match the pattern 999-999-9999.');
  if (!heard) { said.push('Nickname is required'); n.setAttribute('aria-invalid', 'true'); }
  if (said.length) { bad.innerHTML = said.map((s) => '<p>' + s + '</p>').join(''); return; }
  window.kept = [p.value, n.value];
  document.querySelector('form.rjsf').innerHTML = '<fieldset><legend>Review</legend><div class="field"><label for="z">Preferred name</label><input id="z"></div></fieldset><button type="submit">Submit</button>'; };</script>"""
ROW = {"id": "p1", "company": "Acme", "title": "Data Intern", "url": "https://careers.example.test/us/en/job/ACMEUS1EXTERNALENUS?ats=phenom", "ats": "phenom", "resume": "DE", "jd": "", "location": "Boston, MA"}


class Site(Phenom):
    kept = None

    def open(self, page, row, ctx, snapshot):
        page.route("**/*", lambda r: r.abort())
        page.set_content(STEP + MOVE)
        self.page = page
        self.tidy(page)

    def check_before_submit(self, page, ctx):
        self.kept = page.evaluate("window.kept")
        return super().check_before_submit(page, ctx)



def test_the_phone_and_a_box_called_empty_on_one_page(fill, monkeypatch):  # noqa: F811
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    site = Site()
    out, sheet = fill(site, LLM(), row=ROW)
    d = "".join(c for c in config.profile()["contact"]["phone"] if c.isdigit())[-10:]
    assert site.kept and site.kept[0] == f"{d[:3]}-{d[3:6]}-{d[6:]}" and site.kept[1], (out.status, out.reason)
