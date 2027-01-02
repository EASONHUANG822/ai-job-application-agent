"""Quality check of batch 73, second part: what is only said about licences doesn't stop a Taleo form, every empty certificate row goes, the day a
certification is signed is no certificate's, and Teamtailor's sentence counts only while the boxes below it are shut. Made-up forms, no network."""
from types import SimpleNamespace

import pytest

from jobagent.apply import answers, ats_taleo_form, forms
from jobagent.apply.adapters import Blocked, Skip
from jobagent.apply.ats_teamtailor import Teamtailor
from test_small_systems import AUTHORIZED, NEARBY, who_may_apply, yes_no
from test_taleo_form import STAR, at, certificate, page, with_resume  # noqa: F401


def rows(n: int, star_at: int = -1) -> str:
    """`n` certificate rows, each with a Remove of its own; the link to add one stays."""
    out = "<p>Do not list expired certifications.</p>"
    for i in range(n):
        one = certificate(star=STAR % "mandatory-img" if i == star_at else "")
        out += one[one.index("<fieldset"):one.rindex('<a href="#" id="et-page_0')].replace("Iter-0", f"Iter-{i}").replace("Certification 1", f"Certification {i + 1}") \
            .replace('id="row"', f'id="row{i}"').replace("getElementById('row')", f"getElementById('row{i}')")
    return out + one[one.rindex('<a href="#" id="et-page_0'):]


SAID = ["You must provide all licenses and certifications that apply to you.", "You must provide a valid license if the position requires driving.", "You must provide your license number.",
        "If hired, you must provide proof of certification.", "Applicants must provide current license at time of hire.", "You must enter any certifications you hold.", "You must enter 1 license number."]


@pytest.mark.parametrize("words", SAID)
def test_what_is_only_said_about_licences_stops_nothing(page, monkeypatch, words):  # noqa: F811
    a, _ = at(page, certificate(words=words))
    assert a.prepare(page, with_resume(monkeypatch)) and not page.locator("#row").count()
    a, _ = at(page, certificate(words=words, row=False))
    assert not a.prepare(page, with_resume(monkeypatch))


@pytest.mark.parametrize("words", [
    "You must specify 1 certification entry.", "You must specify at least 1 certification entry.", "You must specify a minimum of 1 certification entry.", "You must add at least one (1) license.",
    "You must provide at least one certification.", "You must add 2 certifications.", "You must enter a certification entry.", "You must specify 1 license/certification entry.",
    "You must specify 1 Certifications and Licenses entry.", "You must provide at least 1 valid professional license."])
def test_one_that_is_asked_for_is_the_persons(page, monkeypatch, words):  # noqa: F811
    a, _ = at(page, certificate(words=words))
    with pytest.raises(Blocked, match="必须填证书或执照"):
        a.prepare(page, with_resume(monkeypatch))
    assert page.locator("#row").count() == 1


@pytest.mark.parametrize("n", [1, 2, 3])
def test_every_empty_row_goes_at_once(page, monkeypatch, n):  # noqa: F811
    a, _ = at(page, rows(n))
    assert a.prepare(page, with_resume(monkeypatch)) and not page.locator('a[id$="cmdRemoveCertification"]').count()
    assert page.locator('a[id$="cmdAddCertification"]').count() == 1


@pytest.mark.parametrize("star_at", [0, 1, 2])
def test_a_star_in_any_row_stops_before_one_is_taken_away(page, monkeypatch, star_at):  # noqa: F811
    a, _ = at(page, rows(3, star_at))
    with pytest.raises(Blocked, match="必须填证书或执照"):
        a.prepare(page, with_resume(monkeypatch))
    assert page.locator('a[id$="cmdRemoveCertification"]').count() == 3


@pytest.mark.parametrize("n", [1, 3])
def test_only_the_certificates_own_remove_is_pressed(page, monkeypatch, n):  # noqa: F811
    others = "".join(f'<fieldset><legend>{x} 1</legend><a href="#" id="p-0-cmdRemove{y}" onclick="window.wrong = true; return false">Remove {x}</a></fieldset>'
                     for x, y in (("Education", "Education"), ("Work Experience", "Experience"), ("Attachment", "Attachment"), ("Skill", "Skill")))
    a, _ = at(page, others + rows(n) + others.replace("p-0-", "q-0-"))
    assert a.prepare(page, with_resume(monkeypatch)) and not page.evaluate("window.wrong") and not page.locator('a[id$="cmdRemoveCertification"]').count()


def caught(*fields):
    made = [{"id": str(i), "label": x, "kind": kind, "value": "", "nth": 0} for i, (x, kind) in enumerate(fields)]
    got = answers.of_a_certificate(made)
    return [f["label"] for f in made if f["id"] in got]


@pytest.mark.parametrize("kind", ["checkbox", "checkbox_single", "radio", "buttons"])
def test_the_day_a_certification_is_signed_is_todays(kind):
    assert not caught(("Certification", kind), ("Date", "text")) and not caught(("Certification", kind), ("Month", "select"), ("Day", "select"), ("Year", "select"))
    assert caught(("License", kind), ("Expiration Date", "text")) == ["Expiration Date"]


def test_a_named_certificate_still_keeps_its_date():
    assert caught(("Certification", "text"), ("Date", "text")) == ["Date"] and caught(("License", "combobox"), ("State", "select"), ("Month", "select"), ("Year", "select")) == ["Month", "Year"]


def team(page, body):  # noqa: F811
    t = Teamtailor()
    page.set_content(body)
    return t, forms.snapshot(page, t.root)


def test_right_answers_go_on_though_the_sentence_stays_printed(page):  # noqa: F811
    body = who_may_apply(yes_no("a", AUTHORIZED, "No", picked="Yes"), yes_no("b", NEARBY, "No", picked="Yes")).replace("getElementById('note').hidden = ", "getElementById('note').hidden = false && ")
    t, snap = team(page, body)
    assert page.locator("#note").is_visible() and not page.locator("#mail").is_disabled()
    t.clear_way(page, SimpleNamespace())
    t._barred(page, all_done=True)


@pytest.mark.parametrize("shut", ["<fieldset id=\"rest\" disabled>", "<fieldset id=\"rest\" aria-disabled=\"true\">", "<fieldset id=\"rest\" inert>"])
def test_the_wrong_answer_is_still_seen_however_the_rest_is_shut(page, shut):  # noqa: F811
    body = who_may_apply(yes_no("a", AUTHORIZED, "No", picked="Yes"), yes_no("b", NEARBY, "No", picked="No")).replace('<fieldset id="rest" disabled>', shut)
    if " disabled>" not in shut:
        body = body.replace("document.getElementById('rest').disabled = ", "window.unused = ")
    t, _ = team(page, body)
    with pytest.raises(Skip, match="有一题不符合就不能申请"):
        t.clear_way(page, SimpleNamespace())


def test_read_only_boxes_count_as_shut(page):  # noqa: F811
    body = who_may_apply(yes_no("b", NEARBY, "No", picked="No")).replace("document.getElementById('rest').disabled = ", "window.unused = ").replace('<fieldset id="rest" disabled>', '<fieldset id="rest">') \
        .replace('id="mail" type="email"', 'id="mail" type="email" readonly')
    t, _ = team(page, body)
    with pytest.raises(Skip, match="不符合就不能申请"):
        t.clear_way(page, SimpleNamespace())


def test_the_wording_is_one_pattern():
    assert not any(ats_taleo_form.WANTS_PAPERS.search(x) for x in SAID)
