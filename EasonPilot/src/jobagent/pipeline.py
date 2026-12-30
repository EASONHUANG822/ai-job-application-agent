"""Fetch → hard filter → LLM screen. Each step updates the DB; report.py turns it into files."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

import requests

from . import config, history, http, resume_match
from .db import DB, row_to_posting
from .jd import JobDetail, fetch_detail
from .llm import LLM
from .models import NO_TERM, Posting
from .rules import (DAY, applicant_schools, apply_order, blocked_company, coop_title, csv_category, detect_ats,
                    hard_filter, in_focus, job_id, same_job_key, too_old, unattended_tier)
from .screen import JD_UNREAD, fit_score, rate_fit, screen
from .sources import applyguy, coawp, notify, simplify, speedyapply

log = logging.getLogger("jobagent")

# Stages recomputed from scratch on every fetch; everything else is a settled decision.
REEVALUATED = ("new", "filtered", "duplicate", "pending", "error")
# Settled stages that still lead somewhere (the apply queue, the manual list): a blocklisted company, a posting
# older than max_age_days, or a co-op is pulled out of them.
QUEUED = ("eligible", "unsure", "manual", "blocked", "failed")
SOURCE_LABEL = {"Simplify": "SimplifyJobs", "SpeedyApply": "SpeedyApply", "Manual": "自己找到的"}
OFF_FOCUS = "岗位名称不在你的方向关键词里（settings.yaml 的 focus）"
# Later sources overwrite earlier ones on overlap: Simplify's richer fields (active flag, sponsorship, degrees) win.
SOURCES = (("ApplyGuy", applyguy), ("CoAwp", coawp), ("Notify", notify), ("SpeedyApply", speedyapply), ("Simplify", simplify))


@dataclass
class FetchStats:
    per_source: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    new: int = 0
    stages: dict[str, int] = field(default_factory=dict)


@dataclass
class ScreenStats:
    attempted: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)

    def merge(self, other: "ScreenStats") -> None:
        self.attempted += other.attempted
        for k, v in other.outcomes.items():
            self.outcomes[k] = self.outcomes.get(k, 0) + v


def fetch(db: DB) -> FetchStats:
    cfg, stats = config.settings(), FetchStats()
    term = cfg["term"]
    terms: dict[str, list[str]] = {}
    for name, module in SOURCES:
        source = cfg["sources"].get(name.lower())
        if not source:  # not listed in settings.yaml: this source is off
            continue
        try:
            postings = module.fetch(source, term)
        except Exception as e:  # one broken source shouldn't stop the other
            log.error("拉取 %s 失败：%s", name, e)
            stats.errors[name] = str(e)
            continue
        if source.get("focus_only"):  # lists of every field: keep only the applicant's own
            postings = [p for p in postings if in_focus(p.title, cfg.get("focus"))]
        for p in postings:  # a list that names the term beats a later one that doesn't
            jid = job_id(p.url)
            p.terms = terms.get(jid, p.terms) if p.terms == [NO_TERM] else p.terms
            terms[jid] = p.terms
        stats.per_source[name] = len(postings)
        stats.new += sum(db.upsert(p) for p in postings)
    db.commit()
    stats.stages = refilter(db)
    return stats


def refilter(db: DB) -> dict[str, int]:
    """Apply hard rules, applications.csv history, and company+title dedup to every unsettled row."""
    cfg = config.settings()
    hist = history.load(config.APPLICATIONS_CSV)
    term, max_failures = cfg["term"], cfg["applying"]["max_failures"]
    blocklist = cfg.get("blocked_companies")
    max_age, now, pins = cfg.get("max_age_days"), time.time(), set(pinned(db))
    prof = config.profile()
    who = {"level": config.applicant_level(prof), "schools": applicant_schools(prof),
           "citizen": bool(prof["work_authorization"]["us_citizen_or_permanent_resident"])}

    focus, picked = cfg.get("focus") or {}, set(hand_picked(db)) | pins

    def off_focus(r) -> str | None:
        """With `focus.required`, the keywords alone decide which jobs are wanted (the fit score never does); a job you
        added or queued by hand is wanted whatever its title."""
        if not focus.get("required") or r["source"] == "Manual" or r["id"] in picked or in_focus(r["title"], focus):
            return None
        return OFF_FOCUS

    def stale(r) -> str | None:  # a job you pinned is applied to whatever its age
        return None if r["id"] in pins else too_old(r["date_posted"], max_age, now)

    for r in db.rows(f"stage IN ({','.join('?' * len(QUEUED))})", QUEUED):
        if reason := blocked_company(r["company"], blocklist) or stale(r) or coop_title(r["title"]) or off_focus(r):
            db.update(r["id"], stage="filtered", reason=reason)  # back in REEVALUATED: returns once the rule lets it

    own = own_resumes(db)
    if resume_match.enabled(prof):  # `resumes` in profile.yaml may have changed: choose again for whatever isn't done
        for r in db.rows(f"stage IN ({','.join('?' * len(QUEUED + REEVALUATED))})", QUEUED + REEVALUATED):
            if (key := resume_match.choose(r, prof, own)) != r["resume"]:
                db.update(r["id"], resume=key)

    marks = ",".join("?" * len(REEVALUATED))
    taken: dict[str, str] = {}
    # Two settled rows can turn out to be one job: applied ones come first, then yours (pinned), then those a form
    # adapter can fill, and the later ones leave the queue. A skip doesn't count: you may have brought one of them back.
    settled = db.rows(f"stage NOT IN ({marks})", REEVALUATED, order="date_posted DESC")
    for r in sorted(settled, key=lambda r: (r["stage"] != "applied", r["stage"] == "skip", r["id"] not in pins,
                                            unattended_tier(r["ats"]))):
        first = taken.setdefault(same_job_key(r["company"], r["title"]), r["id"])
        if first != r["id"] and r["stage"] in QUEUED and r["id"] not in pins:
            db.update(r["id"], stage="duplicate", reason=f"与 {first} 同公司同岗位")

    counts: dict[str, int] = {}
    for r in db.rows(f"stage IN ({marks})", REEVALUATED, order="date_posted DESC"):
        p = row_to_posting(r)
        key = same_job_key(p.company, p.title)
        reason = blocked_company(p.company, blocklist) or hard_filter(p, term, **who) or stale(r) or off_focus(r)
        if reason:
            stage = "filtered"
        elif blocked := hist.blocking_status(p.url, p.company, p.title, max_failures):
            stage, reason = "done", f"applications.csv 已有记录（{blocked}）"
        elif taken.get(key, r["id"]) != r["id"]:
            stage, reason = "duplicate", f"与 {taken[key]} 同公司同岗位"
        else:
            taken[key] = r["id"]
            # keep an earlier error (or "Workday asked us to wait") visible until the retry actually runs
            stage = "error" if r["stage"] == "error" else "pending"
            reason = r["reason"] if r["stage"] in ("error", "pending") else None
        if stage != r["stage"] or reason != r["reason"] or r["resume"] is None:
            db.update(r["id"], stage=stage, reason=reason, resume=resume_match.choose(r, prof, own))
        counts[stage] = counts.get(stage, 0) + 1
    db.commit()
    return counts


def half_read(row, text: str) -> bool:
    """Judged on a small part of the description, `text` being all of it."""
    n = json.loads(row["screen_json"] or "{}").get("jd_chars")
    return row["stage"] in ("eligible", "unsure") and n is not None and len(text) > 500 and n < 0.6 * len(text)


def screen_pending(db: DB, limit: int | None = None, llm: LLM | None = None, ids: list[str] | None = None,
                   posted_after: float | None = None, workers: int | None = None,
                   texts: dict[str, str] | None = None) -> ScreenStats:
    """LLM-screen pending jobs posted within max_age_days, or only those posted after `posted_after` (or exactly `ids`,
    if they are still pending): the applicant's field first (settings.yaml `focus`), then the newest.
    `texts` (job id → description) screens the jobs we couldn't read ourselves, or read only in part, from a text read
    elsewhere, e.g. in a browser; a skip among them is not written to the history, so the applicant can still choose to apply."""
    cfg = config.settings()
    sc, term = cfg["screening"], cfg["term"]
    limit = sc["per_run"] if limit is None else limit
    if texts is not None:
        rows = [r for r in (db.get(i) for i in texts) if r is not None and (r["reason"] == JD_UNREAD or half_read(r, texts[r["id"]]))]
    elif ids:
        rows = [r for r in (db.get(i) for i in ids) if r is not None and r["stage"] in ("pending", "error")]
    else:
        where, params = "stage IN ('pending', 'error') AND active = 1", ()
        if posted_after:
            where, params = where + " AND date_posted >= ?", (posted_after,)
        elif max_age := cfg.get("max_age_days"):
            where, params = where + " AND (date_posted = 0 OR date_posted >= ?)", (time.time() - max_age * DAY,)
        rows = db.rows(where, params, order="date_posted DESC")
        rows = sorted(rows, key=lambda r: not in_focus(r["title"], cfg.get("focus")))[:limit]  # stable: newest first within each
    rows = [r for r in rows if not blocked_company(r["company"], cfg.get("blocked_companies"))]
    http.workday_interval = sc.get("workday_interval", http.workday_interval)
    stats = ScreenStats(attempted=len(rows))
    if not rows:
        return stats

    llm, profile = llm or LLM(rps=sc.get("llm_rps", 1.0)), config.profile()
    csv_rows = []
    with ThreadPoolExecutor(max_workers=workers or sc["workers"]) as pool:
        read = {jid: JobDetail(text, "given") for jid, text in (texts or {}).items()}
        futures = {pool.submit(screen, r, llm, profile, term, sc["jd_max_chars"],
                               **({"detail": read[r["id"]]} if r["id"] in read else {})): r for r in rows}
        for fut in as_completed(futures):
            r = futures[fut]
            attempts = r["screen_attempts"] + 1
            now = datetime.now().isoformat(timespec="seconds")
            try:
                res = fut.result()
            except http.RateLimited as e:  # not this job's fault: no attempt used up, read it in a later run
                db.update(r["id"], stage="pending", reason=str(e))
                db.commit()
                stats.outcomes["retry"] = stats.outcomes.get("retry", 0) + 1
                continue
            except Exception as e:
                stage = "unsure" if attempts >= sc["max_attempts"] else "error"
                reason = f"JD/LLM 出错 {attempts} 次：{type(e).__name__}: {str(e)[:160]}"
                db.update(r["id"], stage=stage, reason=reason, screen_attempts=attempts, screened_at=now)
                db.commit()  # not held until the next LLM reply: a submit marker on another connection waits on it
                stats.outcomes[stage] = stats.outcomes.get(stage, 0) + 1
                log.warning("[%s] %s — %s：%s", stage, r["company"], r["title"], reason)
                continue
            db.update(r["id"], stage=res.stage, reason=res.reason, screen_attempts=attempts,
                      screen_json=json.dumps(res.data, ensure_ascii=False), screened_at=now,
                      fit=fit_score(res.data.get("llm") or {}))
            if resume_match.enabled(profile):
                db.update(r["id"], resume=resume_match.choose(db.get(r["id"]), profile, own_resumes(db)))
            stats.outcomes[res.stage] = stats.outcomes.get(res.stage, 0) + 1
            log.info("[%s] %s — %s：%s", res.stage, r["company"], r["title"], res.reason)
            if res.stage == "skip" and texts is None:
                csv_rows.append({
                    "申请时间": history.now_str(), "公司名称": r["company"], "岗位名称": r["title"],
                    "类别": csv_category(r["category"] or ""), "使用简历": r["resume"] or "",
                    "申请链接": r["url"], "来源": SOURCE_LABEL.get(r["source"], r["source"]),
                    "状态": history.SKIPPED, "失败原因": f"筛选规则：{res.reason}",
                })
            db.commit()
    history.append(config.APPLICATIONS_CSV, csv_rows)
    return stats


class BacklogScreen(threading.Thread):
    """Screens older pending jobs on its own DB connection while today's applications run. Shares the run's LLM, so both stay within one rate limit, with fewer threads than
    the applications so today's jobs get most of it (a pre-submit check starved of the LLM once failed a job)."""

    def __init__(self, db_path, limit: int, llm: LLM) -> None:
        super().__init__(name="screen-backlog", daemon=True)
        self.db_path, self.limit, self.llm, self.stats = db_path, limit, llm, ScreenStats()

    def run(self) -> None:
        db = DB(self.db_path)
        try:
            workers = (config.settings().get("daily") or {}).get("backlog_workers", 2)
            self.stats = screen_pending(db, self.limit, self.llm, workers=workers)
        except Exception:
            log.exception("后台筛选出错")
        finally:
            db.close()


def score_fit(db: DB, llm: LLM | None = None) -> int:
    """Give a fit score to eligible jobs that don't have one (screened before scores existed, or the reply lacked it).
    Returns how many got one; a job whose JD can't be read stays unrated and is tried again next time."""
    rows = db.rows("stage = 'eligible' AND active = 1 AND fit IS NULL")
    # a JD that couldn't be read at screening won't be readable for a score either: don't ask again every run
    rows = [r for r in rows if not json.loads(r["screen_json"] or "{}").get("jd_missing")]
    if not rows:
        return 0
    cfg = config.settings()
    sc, term = cfg["screening"], cfg["term"]
    llm, profile = llm or LLM(rps=sc.get("llm_rps", 1.0)), config.profile()
    log.info("给 %d 个可投岗位打匹配分……", len(rows))
    scored = 0
    with ThreadPoolExecutor(max_workers=sc["workers"]) as pool:
        futures = {pool.submit(rate_fit, r, llm, profile, term, sc["jd_max_chars"]): r for r in rows}
        for fut in as_completed(futures):
            r = futures[fut]
            try:
                fit = fut.result()
            except Exception as e:
                log.warning("匹配分失败 %s — %s：%s: %s", r["company"], r["title"], type(e).__name__, str(e)[:120])
                continue
            if fit is not None:
                db.update(r["id"], fit=fit)
                db.commit()
                scored += 1
    return scored


def match_resumes(db: DB, llm: LLM | None = None, texts: dict[str, str] | None = None) -> int:
    """Ask the LLM which resume fits each queued job that needs its description read, for jobs screened before this
    existed. Returns how many were settled. A site that asks us to wait ends the run; the rest keep the resume they have.
    `texts` (job id → description): only these jobs, from a description already read elsewhere, so no site is asked."""
    profile, own = config.profile(), own_resumes(db)
    if texts is None:
        rows = db.rows("stage IN ('eligible', 'unsure') AND active = 1")
    else:
        rows = [r for r in map(db.get, texts) if r is not None]
    rows = [r for r in rows if resume_match.needs_jd(r, profile, own)]
    if not rows:
        return 0
    sc = config.settings()["screening"]
    http.workday_interval = sc.get("workday_interval", http.workday_interval)
    llm, done = llm or LLM(rps=sc.get("llm_rps", 1.0)), 0
    log.info("给 %d 个岗位选简历……", len(rows))

    def settle(r, pick: dict | None) -> int:
        if not pick:
            return 0
        data = {**json.loads(r["screen_json"] or "{}"), "resume_pick": pick}
        db.update(r["id"], screen_json=json.dumps(data, ensure_ascii=False), resume=pick["key"])
        db.commit()
        return 1

    if texts is not None:
        with ThreadPoolExecutor(max_workers=sc["workers"]) as pool:
            asked = {pool.submit(resume_match.by_jd, r["company"], r["title"], texts[r["id"]], llm, profile): r for r in rows}
            return sum(settle(asked[f], f.result()) for f in as_completed(asked))
    for r in rows:
        try:
            detail = fetch_detail(r["url"], r["ats"], r["company"])
        except http.RateLimited as e:
            log.warning("%s；剩下的岗位先用默认简历", e)
            break
        except Exception as e:
            log.warning("读不到职位描述 %s — %s：%s", r["company"], r["title"], type(e).__name__)
            continue
        done += settle(r, detail and resume_match.by_jd(r["company"], r["title"], detail.text, llm, profile))
    return done


# These need a login, and their terms don't allow automated reading: the employer's own link works for both of us.
_LOGIN_BOARDS = re.compile(r"(^|\.)(linkedin\.com|joinhandshake\.com|indeed\.com|glassdoor\.com)$")


def add(db: DB, url: str, company: str = "", title: str = "") -> str:
    """Put a job you found yourself into the pipeline and screen it. Returns its ID."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SystemExit("请给完整的岗位链接（以 https:// 开头）")
    if _LOGIN_BOARDS.search(parts.hostname.lower()):
        raise SystemExit("LinkedIn、Handshake 这类网站要登录，程序不去读。请在网页上点 Apply，把跳转到的公司官网链接贴过来；"
                         "如果只能在站内申请，这个岗位请手动投。")
    jid, cfg = job_id(url), config.settings()
    if db.get(jid) is None:
        if not (company and title):
            http.workday_interval = cfg["screening"].get("workday_interval", http.workday_interval)
            try:
                detail = fetch_detail(url, detect_ats(url), company)
            except http.RateLimited as e:
                raise SystemExit(f"{e}。也可以用 --company 和 --title 写上公司和岗位名称先加进来。")
            except requests.RequestException as e:
                raise SystemExit(f"读不到这个链接（{type(e).__name__}），岗位没有加进来。")
            company, title = company or (detail and detail.company) or "", title or (detail and detail.title) or ""
        if not (company and title):
            raise SystemExit("页面上读不出公司或岗位名称，请加上 --company \"公司\" --title \"岗位名称\" 再运行一次。")
        db.upsert(Posting("Manual", company, title, url.strip(), date_posted=int(time.time()), terms=[NO_TERM]))
        db.commit()
        refilter(db)
    if db.get(jid)["stage"] in ("pending", "error"):
        screen_pending(db, ids=[jid])
    return jid


def pinned(db: DB) -> list[str]:
    """Jobs the user wants in the next run, in the order they were pinned (`jobagent mark ID next`)."""
    return json.loads(db.meta("apply_first") or "[]")


def hand_picked(db: DB) -> list[str]:
    """Jobs the user queued with `jobagent mark ID apply|next`: the focus keywords don't take them out again."""
    return json.loads(db.meta("hand_picked") or "[]")


def own_resumes(db: DB) -> dict[str, str]:
    """Resumes the user chose by hand (`jobagent mark ID apply --resume KEY`): job id → key."""
    return json.loads(db.meta("own_resumes") or "{}")


def unpin(db: DB, jid: str) -> None:
    if jid in (ids := pinned(db)):
        db.meta("apply_first", json.dumps([i for i in ids if i != jid]))


def queue_order(db: DB, rows: list) -> list:
    return apply_order(rows, time.time(), pinned(db))


def mark(db: DB, jid: str, decision: str, reason: str | None, resume: str | None = None) -> None:
    """Manual override: queue a job again (apply), put it first in the next run (next), never apply (skip), or record
    that you applied by hand (applied)."""
    r = db.get(jid)
    if r is None:
        raise SystemExit(f"找不到岗位 {jid}")
    if resume:
        if resume not in (keys := config.profile()["resumes"]):
            raise SystemExit(f"profile.yaml 里没有简历 {resume}，可以选：{'、'.join(keys)}")
        db.meta("own_resumes", json.dumps({**own_resumes(db), jid: resume}))
        db.update(jid, resume=resume)
    stage = {"apply": "eligible", "next": "eligible", "skip": "skip", "applied": "applied"}[decision]
    db.update(jid, stage=stage, reason=reason or f"人工标记为 {decision}")
    picks = [i for i in hand_picked(db) if i != jid] + ([jid] if stage == "eligible" else [])
    db.meta("hand_picked", json.dumps(picks))
    if decision == "next" and jid not in (ids := pinned(db)):
        db.meta("apply_first", json.dumps(ids + [jid]))
    elif decision != "next":
        unpin(db, jid)
    hist = history.load(config.APPLICATIONS_CSV)
    if stage == "eligible" and hist.blocking_status(r["url"], r["company"], r["title"]) == history.SKIPPED:
        # the file is append-only, so the old skip is overruled by a new row instead of being removed
        history.append(config.APPLICATIONS_CSV, [{
            "申请时间": history.now_str(), "公司名称": r["company"], "岗位名称": r["title"],
            "类别": csv_category(r["category"] or ""), "使用简历": r["resume"] or "",
            "申请链接": r["url"], "来源": SOURCE_LABEL.get(r["source"], r["source"]),
            "状态": history.RESTORED, "失败原因": reason or "人工恢复",
        }])
    if stage == "applied":  # you applied by hand: record it so the agent never applies again
        history.append(config.APPLICATIONS_CSV, [{
            "申请时间": history.now_str(), "公司名称": r["company"], "岗位名称": r["title"],
            "类别": csv_category(r["category"] or ""), "使用简历": r["resume"] or "",
            "申请链接": r["url"], "来源": "手动投递", "状态": history.SUBMITTED, "失败原因": "",
        }])
    if stage == "skip":
        history.append(config.APPLICATIONS_CSV, [{
            "申请时间": history.now_str(), "公司名称": r["company"], "岗位名称": r["title"],
            "类别": csv_category(r["category"] or ""), "使用简历": r["resume"] or "",
            "申请链接": r["url"], "来源": SOURCE_LABEL.get(r["source"], r["source"]),
            "状态": history.SKIPPED, "失败原因": reason or "人工标记跳过",
        }])
    db.commit()
