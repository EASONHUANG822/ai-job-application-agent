"""SuccessFactors' older portal: "My Candidate Profile", the page between signing in and the application (ats_successfactors.py leads to it).

The profile belongs to the applicant, not to a job, and the next application to the employer finds it as it was left. At Freeman its resume may be
missing, and the page is only answered. Belden doesn't go on without one: "Resume: field is required." There the site reads the file and
writes the rows of jobs and schools itself, five jobs for the three on the resume, two of them course projects, and a third school without a name. They
are brought to what the resume has, opened (a saved row shows only its title) and filled like everywhere else. A resume that is there already stays:
the one for this job goes into the application, on the next page."""
from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from . import ats_successfactors_wizard as wizard
from . import forms
from .adapters import Failed, resume_targets
from .forms import Snapshot

log = logging.getLogger("jobagent")

# the lists of jobs and of schools: how many rows each has, without those taken out ("Undo"), which stay on the page until it is saved.
# Tagged for the calls below
_ROWS_JS = """() => { const out = [];
  for (const s of document.querySelectorAll('.profileLowerLayout .sfCollapse[role="region"]')) {
    const name = (s.getAttribute('aria-label') || '').trim(), add = s.querySelector('.topBar_right a[id$="_link"]');
    // not "Volunteer Experience", "Work Permits/Visas", "Work Preferences": their rows were taken out, or turned into the resume's jobs (QC, 2027-01-02)
    const kind = /education/i.test(name) ? 'edu' : /employment|work|experience/i.test(name) && !/volunt|permit|visa|authori[sz]|eligib|preference|language|licen[cs]|certif|referenc/i.test(name) ? 'work' : '';
    if (!add || !kind) continue;
    const rows = [...s.querySelectorAll('.bg_info.bgElem')].filter((r) => !r.querySelector('.undo_button'));
    s.dataset.jaRows = out.length;
    s.querySelectorAll('[data-ja-row]').forEach((r) => r.removeAttribute('data-ja-row'));
    rows.forEach((r, i) => { r.dataset.jaRow = i + 1; });
    out.push({kind, name, n: rows.length});
  }
  return out; }"""


def box(snap: Snapshot) -> dict | None:
    """The resume's place on a profile that can't be left without one."""
    return next((f for f in snap.fields if f.get("profile") and re.match(r"(?i)resume|cv\b", f["label"])), None)


def _count(page: Page, i: int) -> int:
    lists = page.evaluate(_ROWS_JS)
    return lists[i]["n"] if i < len(lists) else -1


def own_rows(page: Page, ctx) -> bool:
    """As many rows as the resume has jobs and schools, all of them open. A list that is empty stays so: the page doesn't ask for it."""
    targets, changed, done = resume_targets(ctx), False, set()
    for i in range(len(page.evaluate(_ROWS_JS))):
        part, section = page.evaluate(_ROWS_JS)[i], page.locator(f'[data-ja-rows="{i}"]')  # tagged again: the page may have been drawn anew
        kind, n = part["kind"], part["n"]
        want = targets[kind]
        if kind == "work" and wizard.about_this_employer(part["name"], ctx.row["company"]):
            if wizard.had_a_job_here(ctx):
                raise Failed(f"「{part['name'][:80]}」问的是在本公司干过的经历，简历上有，请自己填这一段")
            want = 0
        elif not want or kind in done or not n:
            continue
        else:
            done.add(kind)
        while n != want:
            if n < want:
                section.locator('.topBar_right a[id$="_link"]').click(timeout=8000)
            else:
                section.locator(f'[data-ja-row="{n}"] a.delete_button').first.click(timeout=8000)
            for _ in range(20):
                page.wait_for_timeout(250)
                if (now := _count(page, i)) != n:
                    break
            if abs(now - want) >= abs(n - want):
                raise Failed(f"{'教育' if kind == 'edu' else '工作'}经历的行数改不了（现在 {n} 行，简历上 {want} 条）")
            n, changed = now, True
        shut = section.locator('[data-ja-row] [id$="_detailBtn"][aria-expanded="false"]')
        for _ in range(want):
            if not _count(page, i) or not shut.count():
                break
            shut.first.click(timeout=8000)
            page.wait_for_timeout(200)
            changed = True
    for _ in range(20):  # a date box just drawn calls itself "Date picker" for a moment: two of one name in a row, and nobody can tell which is the end
        if not page.locator('.profileLowerLayout [title="Date picker"]').count():
            break
        page.wait_for_timeout(150)
    return changed


def problems(snap: Snapshot, ctx) -> list[str]:
    """Rows that are not the resume's: the school, and the months of each job. Companies, and what was left empty: adapters.entry_problems."""
    from ..resume import structured
    from .resume_fill import _EDU, _WORK
    data, rows, out = structured(ctx.row["resume"]) or {}, {}, []
    for f in snap.fields:
        if f.get("own_row") and not f.get("chrome") and (m := re.match(r"(Work Experience|Education) (\d+) — (.+)$", f["label"])):
            rows.setdefault((m[1], int(m[2])), []).append((forms.norm(m[3]), f))
    for (kind, n), fields in rows.items():
        entries = data.get("education" if kind == "Education" else "experience") or []
        entry = entries[n - 1] if n <= len(entries) else None
        if entry is None:
            out.append(f"{'教育' if kind == 'Education' else '工作'}经历第 {n} 行简历上没有")
            continue
        for label, f in fields:
            value = str(f.get("value") or "")
            if kind == "Education" and _EDU["school"].match(label):
                if not (forms.best_option(entry["school"], [value], fuzzy=False) or forms.same_school(entry["school"], [value])):
                    out.append(f"教育经历第 {n} 行的学校是「{value or '空'}」，简历上是 {entry['school']}")
            elif kind != "Education":
                for what, said in (("start", "开始"), ("end", "结束")):
                    if _WORK[what].match(label) and forms._another_date(value, str(entry.get(what) or "")):
                        out.append(f"工作经历第 {n} 行的{said}日期是 {value}，简历上是 {entry[what]}")
    return out
