"""Paycor Recruiting: no account. Up to four pages, each
posting to the next: a federal contractor's self-identification, Yes / No questions, then the form.

The pages were first described in atsfill's docs/adapters/paycor.md (github.com/shbernal/atsfill, MIT)."""
from __future__ import annotations

from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import Page

from .adapters import Blocked
from .ats_tidy import TidyAdapter

CAREER = "https://recruitingbypaycor.com/career/"


def ids(url: str) -> tuple[str, str] | None:
    q = parse_qs(urlsplit(url).query)
    client, job = q.get("clientId", [""])[0], (q.get("id") or q.get("gni") or [""])[0]
    return (client, job) if client and job else None


class Paycor(TidyAdapter):
    name = "paycor"
    HOSTS = ("recruitingbypaycor.com",)
    root = ".gnewtonSubmitResume"  # the resume has a form of its own, above the other
    TIDY = r"""
      let did = false;
      // the Yes / No questions are coloured <div>s that write true / false into a hidden box
      for (const w of root.querySelectorAll('.gnewtonQuestionWrapper')) {
        const q = w.querySelector('.gnewtonQuestion'), all = [...w.querySelectorAll('.gnewtonYes, .gnewtonNo')];
        if (!q || !all.length || w.classList.contains('radioGroup')) continue;
        const key = all[0].id.slice(2);
        w.id = w.id || 'ja-q-' + key;
        const l = document.createElement('label');
        l.htmlFor = w.id; l.hidden = true; l.textContent = words(q);
        w.append(l);
        const held = () => { const v = (document.getElementById(key) || {}).value;
          for (const a of all) a.setAttribute('aria-checked', String(v === (a.matches('.gnewtonYes') ? 'true' : 'false'))); };
        for (const a of all) { a.setAttribute('role', 'radio'); a.setAttribute('aria-labelledby', a.id); }
        w.addEventListener('click', held);
        held();
        w.setAttribute('role', 'radiogroup'); w.setAttribute('aria-required', 'true');
        w.classList.add('radioGroup');
        did = true;
      }
      // a choice's words stand beside its box, in no label
      for (const box of root.querySelectorAll('#gnewtonForm input[type="radio"], #gnewtonForm input[type="checkbox"]')) {
        const by = box.parentElement;
        if (box.closest('label') || box.hasAttribute('aria-label') || (box.id && document.querySelector(`label[for="${CSS.escape(box.id)}"]`))) continue;
        if (by.querySelectorAll('input:not([type="hidden"])').length === 1 && words(by)) did = set(box, 'aria-label', words(by)) || did;
      }
      // "Desired Compensation": currency, then an amount and a period whose own label is empty
      let asked = '';
      for (const l of root.querySelectorAll('#gnewtonForm .gnewtonQuestionLabelClass')) {
        if (words(l)) { asked = words(l).replace(/^\W+/, ''); continue; }
        const box = l.nextElementSibling && l.nextElementSibling.querySelector('input:not([type="hidden"]), select');
        if (asked && box && box.title) did = set(box, 'aria-label', `${asked} - ${box.title}`) || did;
      }
      // the resume goes up at once; its box is empty again afterwards and the file's name is kept in the other form
      const up = root.querySelector('#uploadResumeInput'), sent = root.querySelector('input[name="ajaxResumeHashFilename"]');
      if (up) {
        const title = up.form && up.form.querySelector('.gnewtonSectionTitleClass');
        if (title) { title.id = title.id || 'ja-resume-title'; did = set(up, 'aria-labelledby', title.id) || did; }
        did = set(up, 'aria-required', String(up.classList.contains('gnewtonRequired') && !(sent && sent.value))) || did;
      }
      for (const b of root.querySelectorAll('#saveBtn')) did = set(b, 'role', 'button') || did;
      return did;"""

    def start_url(self, row) -> str:
        """m=t: Paycor's own layout. Without it the page goes on to the employer's site, which shows this one in a frame."""
        if not (at := ids(row["url"])):
            raise Blocked("这个 Paycor 链接里没有公司和岗位编号，请手动投")
        return f"{CAREER}JobIntroduction.action?{urlencode({'clientId': at[0], 'id': at[1], 'm': 't'})}"

    def form_url(self, page: Page, row) -> str:
        return self.start_url(row).replace("JobIntroduction.action", "SubmitResume.action")
