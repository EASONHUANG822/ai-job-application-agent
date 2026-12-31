"""The questions of an application form, read before anything is filled in and without a browser.

Only what the employer's own public pages hand to anybody: Greenhouse's board API (jd.py reads the same data), Workable's
and BambooHR's public job data, and JazzHR's job page, which holds the whole form. Not read, and not to be worked around:
- Ashby: its page doesn't hold the form; the address that does is under /api/, which its robots.txt closes to programs.
- Rippling: a Cloudflare check on the first request.
- Workday, Oracle, iCIMS, SuccessFactors, UKG: the form comes after signing in.
- Lever, Jobvite: their pages aren't opened by programs.

Fields have the shape forms.snapshot gives (id, kind, label, required, options, note), so answers.plan() can be asked what
it would do with them.
"""
from __future__ import annotations

import re
import threading
import time
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from . import http, jd, rules

UA = {"User-Agent": "jobagent/1.0 (personal job search)"}
GAP = 2.0                       # seconds between two requests to one host
_next: dict[str, float] = {}
_lock = threading.Lock()
_closed: dict[str, str] = {}    # host → why it isn't asked again in this run


class Refused(Exception):
    """The site doesn't want a program here (401, 403, 429, a check page): it isn't asked again in this run."""


def _get(url: str) -> requests.Response:
    host = urlsplit(url).netloc.lower()
    with _lock:
        if host in _closed:
            raise Refused(_closed[host])
        at = max(time.monotonic(), _next.get(host, 0.0))
        _next[host] = at + GAP
    time.sleep(max(0.0, at - time.monotonic()))
    resp = requests.get(url, headers=UA, timeout=http.TIMEOUT)
    if resp.status_code in (401, 403, 429):
        with _lock:
            _closed[host] = f"{host} 不让程序读（{resp.status_code}）"
        raise Refused(_closed[host])
    resp.raise_for_status()
    return resp


def _text(html: str | None) -> str:
    return " ".join(jd.html_to_text(html or "").split())


def _field(n: int, kind: str, label: str, required, options=None, note: str = "") -> dict:
    label = re.sub(r"\s*\*\s*$", "", " ".join(str(label or "").split()))
    return {"id": f"q{n}", "kind": kind, "label": label, "required": bool(required), "value": [] if kind == "checkbox" else "",
            "options": [" ".join(str(o).split()) for o in options or []], "note": note, "nth": 0}


# ------------------------------------------------------------------ Greenhouse

_GH = {"input_text": "text", "textarea": "textarea", "input_file": "file", "multi_value_single_select": "combobox",
       "multi_value_multi_select": "checkbox"}


def greenhouse(url: str, company: str) -> list[dict] | None:
    detail = jd._greenhouse(url, company)
    return None if detail is None else greenhouse_fields(detail.questions or [])


def greenhouse_fields(questions: list[dict]) -> list[dict]:
    out = []
    for q in questions:
        # "Resume/CV" and "Cover Letter" come as a file or a text box: the file is what the program uses
        shown = [x for x in q.get("fields") or [] if x.get("type") in _GH]
        if not shown:
            continue  # input_hidden
        f = next((x for x in shown if x["type"] == "input_file"), shown[0])
        out.append(_field(len(out), _GH[f["type"]], q.get("label"), q.get("required"),
                          [v.get("label") for v in f.get("values") or []], _text(q.get("description"))))
    return out


# ------------------------------------------------------------------ Workable

_WORKABLE = {"text": "text", "email": "email", "phone": "tel", "paragraph": "textarea", "number": "number", "date": "date", "file": "file"}


def workable(url: str, company: str) -> list[dict] | None:
    if not (m := re.search(r"apply\.workable\.com/(?:[\w-]+/)?j/([A-Za-z0-9]+)", url)):
        return None
    return workable_fields(_get(f"https://apply.workable.com/api/v1/jobs/{m.group(1)}/form").json())


def workable_fields(sections: list[dict]) -> list[dict]:
    out = []
    for f in (f for s in sections for f in s.get("fields") or []):
        kind, options = _WORKABLE.get(f.get("type")), [o.get("value") for o in f.get("options") or []]
        if f.get("type") == "boolean":
            kind, options = "radio", ["Yes", "No"]
        elif options:
            kind = "combobox" if f.get("singleOption") else "checkbox"
        if kind:  # "group": education and work history, filled from the resume
            out.append(_field(len(out), kind, f.get("label"), f.get("required"), options, _text(f.get("helper"))))
    return out


# ------------------------------------------------------------------ BambooHR

_BAMBOO = {"short": "text", "long": "textarea", "yes_no": "radio", "multi": "combobox", "checkbox": "checkbox_single", "date": "date", "file": "file"}


def bamboohr(url: str, company: str) -> list[dict] | None:
    if not (m := re.search(r"https?://([\w-]+)\.bamboohr\.com/careers/(\d+)", url)):
        return None
    return bamboohr_fields((_get(f"https://{m.group(1)}.bamboohr.com/careers/{m.group(2)}/detail").json().get("result") or {}).get("formFields") or {})


def bamboohr_fields(form: dict) -> list[dict]:
    out = []
    for name, f in form.items():
        if name == "customQuestions" or not isinstance(f, dict):
            continue  # [] = the employer doesn't ask for it (gender, veteran status …)
        options = [o.get("text") for o in f.get("options") or []]
        kind = "file" if name.endswith("FileId") else "combobox" if options else "text"
        out.append(_field(len(out), kind, f.get("label"), f.get("isRequired"), options))
    for f in form.get("customQuestions") or []:
        kind = _BAMBOO.get(f.get("type"), "text")
        options = ["Yes", "No"] if f.get("type") == "yes_no" else [o.get("option") for o in f.get("options") or []]
        out.append(_field(len(out), kind, f.get("question"), f.get("isRequired"), options))
    return out


# ------------------------------------------------------------------ JazzHR

_JAZZ_PARTS = {"resumator-city-value": "City", "resumator-state-value": "State", "resumator-postal-value": "Postal code"}


def jazzhr(url: str, company: str) -> list[dict] | None:
    if not re.search(r"\.applytojob\.com/apply/\w", url):
        return None
    return jazzhr_fields(_get(rules.jazzhr_page(url)).text)  # the old drawing has no <label>s: nothing could be read in advance


def jazzhr_fields(page: str) -> list[dict] | None:
    soup, out = BeautifulSoup(page, "html.parser"), []
    for label in soup.select("label[id^=resumator-]"):
        words, target = label.get_text(" ", strip=True), str(label.get("for") or "")
        el = soup.find(id=target)
        group = soup.select(f'input[name^="{el["name"]}"]') if el is not None and el.name == "input" and el.get("type") in ("radio", "checkbox") and el.get("name") else []
        if el is None or target == "resumator-resumetext-value":
            continue
        kind = {"select": "combobox", "textarea": "textarea"}.get(el.name) or \
            {"file": "file", "email": "email", "tel": "tel", "radio": "radio", "checkbox": "checkbox"}.get(el.get("type"), "text")
        options = [o.get_text(" ", strip=True) for o in el.find_all("option") if o.get("value")] if el.name == "select" else \
            [t for x in group if (t := x.parent.get_text(" ", strip=True))]
        out.append(_field(len(out), kind, words, words.rstrip().endswith("*"), options))
    for box, name in _JAZZ_PARTS.items() if out else ():
        if soup.find(id=box):
            out.append(_field(len(out), "text", name, False))
    return out or None


# ------------------------------------------------------------------

_HOSTS = ((re.compile(r"(^|\.)workable\.com$"), workable), (re.compile(r"\.bamboohr\.com$"), bamboohr),
          (re.compile(r"\.applytojob\.com$"), jazzhr))


def reader(url: str, ats: str):
    """The function that can read this form without a browser, or None."""
    host = urlsplit(url).netloc.lower()
    return greenhouse if ats == "greenhouse" else next((f for pat, f in _HOSTS if pat.search(host)), None)


def read(url: str, ats: str, company: str) -> list[dict] | None:
    """The form's fields; None when they can't be read this way (another system, or the posting is gone).
    Refused when the site turned the program away; other network errors propagate."""
    if (f := reader(url, ats)) is None:
        return None
    try:
        return f(url, company)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code in (404, 410):
            return None
        raise
