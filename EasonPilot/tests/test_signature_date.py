"""The date beside a signature is the applicant's own day, whatever the model's or the site's clock says."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, forms


@pytest.fixture
def evening(monkeypatch):
    """7 pm on 12/23 in St. Louis, already 12/24 in UTC."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(answers, "datetime", Clock)


@pytest.mark.parametrize("label, kind, fmt, want", [
    ("Today's Date", "date", "", "2026-12-23"), ("Date", "text", "", "12/23/2026"), ("Date signed", "date_parts", "MM/DD/YYYY", "12/23/2026")])
def test_signature_dates_never_come_from_the_model(evening, label, kind, fmt, want):
    f = {"id": "d", "label": label, "kind": kind, "format": fmt, "required": True, "value": ""}
    plan = answers.plan([f], None, config.profile(), None, None)  # no model to ask
    assert [(i.value, i.basis) for i in plan.items] == [(want, "fact")]


@pytest.mark.parametrize("label", ["Start date", "Graduation date", "Date of birth", "Date available", "Education 1 — End date"])
def test_other_dates_are_not_todays(evening, label):
    assert answers._deterministic({"id": "d", "label": label, "kind": "date"}, config.profile(), None) is None


def test_the_time_zone_is_the_one_in_the_settings(evening, monkeypatch):
    for zone, day in (("America/Chicago", "2026-12-23"), ("Asia/Shanghai", "2026-12-24")):
        monkeypatch.setattr(config, "settings", lambda: {"applying": {"timezone": zone}})
        assert f"{answers.today()}" == day


def test_tomorrows_date_filled_in_by_the_site_is_replaced(evening):
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content("<form><label>Today's Date<input type=date id=d value=2026-12-24></label></form>")
        f = forms.snapshot(page).fields[0]
        item = answers.plan([f], None, config.profile(), None, None).items[0]
        assert forms.fill_field(page, f, item.value, None) is None and page.input_value("#d") == "2026-12-23"
        b.close()


def test_a_date_inside_a_typed_signature_is_put_right(evening):
    class LLM:
        def json_chat(self, *a, **kw):
            return {"answers": {"s": {"value": "Alex Rivera, 12/24/2026", "basis": "fact"}, "t": {"value": "12/24/2026", "basis": "fact"}}}
    fields = [{"id": "s", "kind": "text", "label": "Electronic signature: your name and today's date", "required": True, "value": ""},
              {"id": "t", "kind": "text", "label": "When can you start?", "required": True, "value": ""}]
    row = {"company": "Acme", "title": "Intern", "resume": "SDE"}
    values = {i.field["id"]: i.value for i in answers.plan(fields, LLM(), config.profile(), row, config.ROOT / config.profile()["resumes"]["SDE"]["pdf"]).items}
    assert values == {"s": "Alex Rivera, 12/23/2026", "t": "12/24/2026"}
