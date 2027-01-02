"""QC of batch 71: on SuccessFactors' profile only the lists of jobs and schools are touched, and the application itself always gets this
job's resume. Fictional applicant, local pages, no network."""
import pytest

from test_successfactors_profile import SAVED, form, page_like, read, rows  # noqa: F401

ONE = "{company: '%s', title: 'Helper', from: '01/01/2025', end: '02/01/2025', type: 'Public'}"


def with_list(name, before):
    """A list more on the profile, with three rows the applicant once wrote."""
    jobs, other = "${list('What is your previous work experience?', 'work')}", "${list('%s', 'vol')}" % name
    html = page_like(**SAVED)
    for old, new in (("var work = set.work || []", f"var vol = [{', '.join(ONE % x for x in ('Food Bank', 'Shelter', 'Library'))}]; var work = set.work || []"),
                     ("edu: () => edu };", "edu: () => edu, vol: () => vol };"), (jobs, other + jobs if before else jobs + other), ("fields = list === 'work' ?", "fields = list !== 'edu' ?")):
        assert html.count(old) == 1
        html = html.replace(old, new)
    return html


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("name", ["Volunteer Experience", "Work Permits/Visas", "Language Experience", "Work Preferences"])
def test_lists_that_are_not_jobs_keep_their_rows(form, name, before):  # noqa: F811
    page, ctx, a = form
    page.set_content(with_list(name, before))
    was = page.evaluate("JSON.stringify(vol)")
    a.prepare(page, ctx)
    assert rows(page) == [2, 2] and page.evaluate("JSON.stringify(vol)") == was
    assert {k.split(" — ")[0] for k in read(page, a) if " — " in k} == {"Work Experience 1", "Work Experience 2", "Education 1", "Education 2", *(f"{name} {i}" for i in (1, 2, 3))}


@pytest.mark.parametrize("saved", [True, False])
def test_the_application_gets_the_resume_of_this_job_whatever_the_profile_holds(form, saved):  # noqa: F811
    page, ctx, a = form
    page.set_content(page_like(**(SAVED if saved else {})))
    a.prepare(page, ctx)
    before = page.evaluate("uploads")
    page.evaluate("() => { for (const r of work) Object.assign(r, {company: 'A', title: 'B', from: 'x', end: 'y', type: 'Public'}); for (const r of edu) r.type = 'High School'; go(); }")
    assert page.locator("#fbja_apply").count() and a.prepare(page, ctx)
    assert page.evaluate("uploads") == before + 1
