"""Project paths, YAML config, and LLM credentials."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(os.environ.get("JOBAGENT_HOME") or Path(__file__).resolve().parents[2])
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "jobagent.db"
SHORTLIST_DIR = ROOT / "shortlists"
RUN_LOG_DIR = ROOT / "run_logs"
APPLICATIONS_CSV = ROOT / "applications.csv"


def _load(name: str) -> dict:
    path = CONFIG_DIR / name
    if not path.exists():
        raise SystemExit(f"缺少 {path}：先运行 `uv run jobagent init`，再按 config/{name.replace('.yaml', '.example.yaml')} 的注释填写\n"
                         f"(missing {path}: run `uv run jobagent init`, then fill it in)")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@lru_cache
def settings() -> dict:
    return _load("settings.yaml")


@lru_cache
def profile() -> dict:
    return _load("profile.yaml")


def degree_level(edu: dict) -> str:
    """master | bachelor | phd | associate | other: education[].level, else read from the degree name."""
    if edu.get("level"):
        return str(edu["level"]).lower()
    d = str(edu.get("degree", "")).lower()
    for level, pattern in (("phd", r"ph\.?\s?d|doctor"), ("master", r"master|\bm\.?\s?(s|sc|eng|a|phil)\b|\bmba\b"),
                           ("bachelor", r"bachelor|\bb\.?\s?(s|sc|eng|e|a|tech)\b"), ("associate", r"associate")):
        if re.search(pattern, d):
            return level
    return "other"


def bachelor_kind(p: dict | None = None) -> str:
    """engineering | science | other: what the applicant's own bachelor's degree is called, so a list offering both
    "Bachelor of Engineering" and "Bachelor of Science" gets the real one."""
    d = next((str(e.get("degree", "")).lower() for e in (p or profile())["education"] if degree_level(e) == "bachelor"), "")
    if re.search(r"bachelor of engineering|\bb\.?\s?(eng|e)\b", d):
        return "engineering"
    return "science" if re.search(r"bachelor of science|\bb\.?\s?sc?\b", d) else "other"


def major_alternatives(field: str) -> list[str]:
    """profile education[].field_alternatives of the degree that names this field: what to pick, in order, when a
    form's list lacks the major itself."""
    want = " ".join(str(field or "").lower().split())
    return next((list(e["field_alternatives"]) for e in profile()["education"]
                 if want and e.get("field_alternatives") and want in str(e.get("degree", "")).lower()), [])


def heard_options(company: str = "") -> list[str]:
    """profile defaults.how_did_you_hear_options: the only picks allowed for "how did you hear about us", in order.
    Empty: any neutral option, else the first one. A company with its own `heard_options` entry in answers.yaml
 gets exactly those; "Acme Website" is offered to an employer alone."""
    base = list((profile().get("defaults") or {}).get("how_did_you_hear_options") or [])
    path, name = CONFIG_DIR / "answers.yaml", _words(company)
    own = [e for e in (yaml.safe_load(path.read_text(encoding="utf-8")) or [] if path.exists() else []) if e.get("heard_options")]
    for e in own:
        if name and f" {_words(e.get('company'))} " in f" {name} ":
            return list(e["heard_options"])
    site = lambda o: re.fullmatch(r"(?i)(?!(?:other|our|your|the|company|corporate|careers?|employer|job|school)\b)(.+) website", o)  # noqa: E731
    out = [o for o in base if not (m := site(o)) or f" {_words(m.group(1))} " in f" {name} "]
    # "Company Website" goes by the employer's own name in its list: "Acme Website"
    if name and "Company Website" in out:
        named = re.sub(r"(?i)[\s,]+(inc|llc|ltd|corp|corporation|co|plc|lp|company)\.?$", "", company.strip())
        out += [o for n in dict.fromkeys((company.strip(), named)) for k in ("Website", "Careers Website", "Career Site", "Careers Site", "Careers Page", "Corporate Site", "Corp Site") if (o := f"{n} {k}") not in out]
        host = "".join(_words(named).split())  # its site by address: "Freddiemac.com/Careers"
        out += [f"{host}.com/careers", f"{host}.com", f"{host}careers.com"]
    return out


def heard_last() -> list[str]:
    """profile defaults.how_did_you_hear_last: picked only when a list has none of heard_options() and not the employer's own site."""
    return list((profile().get("defaults") or {}).get("how_did_you_hear_last") or [])


def _words(s) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(s or "").lower()))


def applicant_level(p: dict | None = None) -> str:
    """The degree the applicant is studying for now (the first education entry)."""
    edu = (p or profile())["education"]
    return degree_level(edu[0]) if edu else "other"


def llm_credentials() -> tuple[list[str], str, str]:
    """Return ([api keys], base_url, model) from .env. Extra keys: LLM_API_KEY_2 … LLM_API_KEY_9 (same endpoint/model)."""
    load_dotenv(ROOT / ".env")
    missing = [n for n in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL") if not os.environ.get(n)]
    if missing:
        raise RuntimeError(f"缺少 {', '.join(missing)}，请写在 {ROOT / '.env'}")
    keys = [os.environ["LLM_API_KEY"]] + [os.environ[k] for k in (f"LLM_API_KEY_{i}" for i in range(2, 10)) if os.environ.get(k)]
    return list(dict.fromkeys(keys)), os.environ["LLM_BASE_URL"], os.environ["LLM_MODEL"]
