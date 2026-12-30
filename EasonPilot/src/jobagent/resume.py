"""Structured resumes: each resume file is parsed once (by the LLM) into config/resumes/<KIND>.yaml, which you can read
and correct. Form fields that just copy the resume (work experience, education, skills) are then filled straight from
it, with no LLM call per job. If the resume file changes, the YAML is stale and is ignored until `jobagent resume parse`.

Two optional files say more than a one-page resume can:
- config/resumes/details.yaml: longer role descriptions and skills, laid over every parsed resume. It is separate so that
  parsing a new resume doesn't overwrite it.
- profile.yaml → knowledge_base: the applicant's own notes, which the LLM reads together with the resume.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from datetime import date
from pathlib import Path

import yaml

from . import config

log = logging.getLogger("jobagent")

DIR = config.CONFIG_DIR / "resumes"
DETAILS = "details.yaml"
KINDS = ("AIE", "SDE")
_DATE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_LEVELS = ("master", "bachelor", "phd", "associate", "other")

PROMPT = """Turn the resume below into JSON. Copy names exactly as written on the resume (company, job title, school,
degree, location); never invent or embellish anything. Keep entries in the order they appear (most recent first).

{{"experience": [{{"company": "...", "title": "...", "location": "...", "start": "YYYY-MM", "end": "YYYY-MM or present",
                  "bullets": ["one string per bullet, verbatim"]}}],
 "education": [{{"school": "...", "degree": "e.g. M.S. in Computer Science", "level": "master|bachelor|phd|associate|other",
                 "field": "the major, e.g. Computer Science", "location": "...", "start": "YYYY-MM", "end": "YYYY-MM",
                 "gpa": "as written, or empty", "honors": "as written, or empty"}}],
 "projects": [{{"name": "...", "url": "...", "tech": ["..."], "bullets": ["..."]}}],
 "skills": {{"<category as written>": ["skill", "..."]}}}}

Resume:
<resume>
{text}
</resume>"""


def default_kind(profile: dict | None = None) -> str:
    """The resume used when nothing says otherwise: the one marked `default: true`, else SDE, else the first listed."""
    resumes = (profile or config.profile())["resumes"]
    if marked := next((k for k, r in resumes.items() if (r or {}).get("default")), None):
        return marked
    return "SDE" if "SDE" in resumes else next(iter(resumes))


def kinds(profile: dict | None = None) -> list[str]:
    """The resumes the profile lists, AIE first as before."""
    resumes = (profile or config.profile())["resumes"]
    return [k for k in KINDS if k in resumes] + [k for k in resumes if k not in KINDS]


def known(kind: str | None) -> str:
    """`kind` if it can have a parsed file of its own, else the default. AIE counts even when it isn't in the profile:
    with one resume, AIE.yaml is a second parse of the same file."""
    return kind if kind in KINDS and "SDE" in config.profile()["resumes"] or kind in config.profile()["resumes"] \
        else default_kind()


def source(kind: str, profile: dict | None = None) -> Path:
    """The file applications upload for this resume: the PDF, or the .docx until a PDF exists.
    A profile with only one resume (SDE) uses it for both kinds."""
    resumes = (profile or config.profile())["resumes"]
    r = resumes.get(kind) or resumes[default_kind(profile)]
    pdf = config.ROOT / (r.get("pdf") or r["docx"])
    return pdf if pdf.exists() or not r.get("docx") else config.ROOT / r["docx"]


def _sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def validate(data: dict, text: str) -> list[str]:
    """Problems that mean the parse can't be trusted: names not on the resume, malformed dates, missing parts."""
    problems, flat = [], _squash(text)
    if not data.get("experience") or not data.get("education"):
        problems.append("没有解析出工作经历或教育经历")
    for kind, keys in (("experience", ("company", "title")), ("education", ("school",))):
        for i, e in enumerate(data.get(kind) or [], 1):
            for k in keys:
                if not e.get(k) or _squash(e[k]) not in flat:
                    problems.append(f"{kind} #{i} 的 {k} {e.get(k)!r} 在简历原文里找不到")
            for k in ("start", "end"):
                v = str(e.get(k, ""))
                if not (_DATE.match(v) or (k == "end" and v == "present")):
                    problems.append(f"{kind} #{i} 的 {k} 日期格式不对：{v!r}")
    for i, e in enumerate(data.get("education") or [], 1):
        if e.get("level") not in _LEVELS:
            problems.append(f"education #{i} 的 level 不认识：{e.get('level')!r}")
    return problems


def parse(kind: str, llm) -> Path:
    """Parse one resume with the LLM, check it against the original text, and write config/resumes/<KIND>.yaml."""
    from .apply.answers import resume_text
    path = source(kind)
    text = resume_text(str(path))
    data = llm.json_chat("You convert resumes into structured JSON. Reply with JSON only.", PROMPT.format(text=text),
                         max_tokens=8000)
    data = {k: data.get(k) or ([] if k != "skills" else {}) for k in ("experience", "education", "projects", "skills")}
    problems = validate(data, text)
    if problems:
        raise ValueError("简历解析结果和原文对不上，没有保存：\n  " + "\n  ".join(problems))
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"{kind}.yaml"
    header = (f"# 由 `jobagent resume parse` 从 {path.relative_to(config.ROOT)} 解析（{date.today()}），请核对。\n"
              "# 可以直接改这个文件；简历文件换了或改了，要重新运行 `uv run jobagent resume parse`。\n")
    body = yaml.safe_dump({"source": str(path.relative_to(config.ROOT)), "source_sha1": _sha1(path), **data},
                          allow_unicode=True, sort_keys=False, width=120)
    out.write_text(header + body, encoding="utf-8")
    _cache.clear()
    return out


_cache: dict[str, dict | None] = {}
_lock = threading.Lock()
_warned: set[str] = set()


def structured(kind: str | None) -> dict | None:
    """The parsed resume for this kind, or None when there is none or it no longer matches the resume file."""
    kind = known(kind)
    with _lock:
        if kind in _cache:
            return _cache[kind]
        path, data = DIR / f"{kind}.yaml", None
        if path.exists():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            src = source(kind)
            if data.get("source") != str(src.relative_to(config.ROOT)) or data.get("source_sha1") != _sha1(src):
                if kind not in _warned:
                    log.warning("简历 %s 改过了，结构化解析已过期：先用 LLM 读简历，运行 `uv run jobagent resume parse` 更新", kind)
                    _warned.add(kind)
                data = None
            else:
                data = _with_details(data)
        _cache[kind] = data
        return data


def details() -> dict:
    path = DIR / DETAILS
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def _with_details(data: dict) -> dict:
    """The parsed resume with details.yaml laid over it: bullets by company, and the skills list. Names, titles and
    dates stay the resume's. A job the resume leaves out is added only when the entry has a title and both dates."""
    extra = details()
    jobs = [dict(j) for j in data.get("experience") or []]
    for e in extra.get("experience") or []:
        job = next((j for j in jobs if _squash(j.get("company", "")) == _squash(e.get("company", ""))), None)
        if job is not None:
            job["bullets"] = e.get("bullets") or job.get("bullets")
        elif all(e.get(k) for k in ("company", "title", "start", "end")):
            jobs.append({**e, "added": True})
            jobs.sort(key=lambda j: str(j.get("start", "")), reverse=True)  # most recent first, like the resume
        else:
            log.warning("details.yaml 里的 %r 不在简历上，也没写全职位和起止年月，没有使用", e.get("company"))
    return {**data, "experience": jobs, "skills": extra.get("skills") or data.get("skills") or {}}


def details_outdated(profile: dict | None = None) -> bool:
    """The knowledge base changed after details.yaml was written from it (details.yaml → knowledge_sha1)."""
    path, noted = knowledge_path(profile), details().get("knowledge_sha1")
    return bool(noted and path and path.exists() and noted != _sha1(path))


def description(job: dict, maxlength: int | None = None) -> str:
    """One job's bullets as text for a description box. Over the limit, whole bullets are dropped from the end; a
    sentence is cut only when the first bullet alone is too long."""
    lines = [f"• {b}" for b in job.get("bullets") or []]
    if maxlength:
        while len(lines) > 1 and len("\n".join(lines)) > maxlength:
            lines.pop()
        if lines and len(lines[0]) > maxlength:
            return lines[0][:maxlength].rsplit(" ", 1)[0]
    return "\n".join(lines)


_SHORTER = (("Assistant", "Asst."), ("Associate", "Assoc."), ("Department", "Dept."), ("Development", "Dev."), ("Engineering", "Eng."), ("Management", "Mgmt."), ("Technology", "Tech."))


def job_title(job: dict, maxlength: int | None = None) -> str:
    """The title in a box that cuts it off: "Investment Assistant Inte" is stopped by the last check. The usual
    short forms, as few as it takes; one that still doesn't fit is left as it is, for that check to see."""
    title = short = job.get("title") or ""
    for word, brief in _SHORTER:
        if not maxlength or len(short) <= maxlength:
            return short
        short = re.sub(rf"\b{word}\b", brief, short)
    return short if len(short) <= maxlength else title


def knowledge_path(profile: dict | None = None) -> Path | None:
    kb = (profile or config.profile()).get("knowledge_base") or {}
    return config.ROOT / kb["file"] if kb.get("file") else None


def knowledge(profile: dict | None = None) -> str:
    """The applicant's knowledge base (Markdown) without the sections listed under `skip`, or "" when none is set.
    `skip` keeps grades and the like away from the LLM: a heading containing one of its entries is dropped together
    with everything below it, up to the next heading of the same or a higher level."""
    profile = profile or config.profile()
    path = knowledge_path(profile)
    if path is None:
        return ""
    if not path.exists():
        if "knowledge" not in _warned:
            log.warning("找不到个人知识库 %s，这次只用简历", path)
            _warned.add("knowledge")
        return ""
    skip = [str(s) for s in profile["knowledge_base"].get("skip") or []]
    out, dropped, fenced = [], 0, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced  # "# comment" inside a code block is not a heading
        elif not fenced and (m := re.match(r"(#{1,6})\s+(.*)", line)):
            level = len(m.group(1))
            if dropped and level <= dropped:
                dropped = 0
            if not dropped and any(s in m.group(2) for s in skip):
                dropped = level
        if not dropped:
            out.append(line)
    return "\n".join(out).strip()
