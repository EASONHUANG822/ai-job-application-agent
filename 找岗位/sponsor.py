"""担保等级：每个岗位接不接受 CPT、能不能转正、转正后担不担保、公司以前申报过没有，合起来评 A–E。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/sponsor.py                      # 给还没投的岗位评级，写进总表（不联网）
    EasonPilot/.venv/bin/python 找岗位/sponsor.py --show               # 按分组列出来，带 JD 原句、待确认的问题
    EasonPilot/.venv/bin/python 找岗位/sponsor.py company "Acme"  # 查一家公司近三年的申报
    EasonPilot/.venv/bin/python 找岗位/sponsor.py companies --field 数据科学 --n 30   # 反过来找：哪些公司近年担保这类职位
    EasonPilot/.venv/bin/python 找岗位/sponsor.py hunt --n 300          # 到这些公司的公开招聘页找 Summer 2027 实习

A 明确接受 CPT，而且明确愿意考虑以后担保     B JD 没有排除，公司近年给相近职位申报过，以后的政策仍未知
C 明确接受 CPT，但明确不转正或以后不担保     D 没写、写得有歧义、互相矛盾，或查不到记录       E JD 明确排除需要担保的人

等级只是信息：不改岗位状态，不改“建议投”，也不影响表单里 sponsorship 题的答案（那个看 CLAUDE.md 的表）。
公司的申报记录见 sponsor_data.py：只说明申报过，不代表这个岗位会担保。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

import board
import sponsor_data

HERE = Path(__file__).resolve().parent
ALIAS = HERE / "雇主别名.json"      # {总表里的公司名: [申报用的公司名, ...]}，只写核实过的
OPEN = (board.NEW, board.QUEUED, board.FAILED, board.MANUAL)
MEANING = {"A": "接受 CPT，也愿意考虑以后担保", "B": "公司近年担保过相近职位，以后的政策没写", "C": "接受 CPT，但不转正或以后不担保",
           "D": "待确认", "E": "明确不收需要担保的人"}
GROUPS = ("优先申请", "可积累经验", "待确认", "跳过")
ASK = ("Does this internship accept F-1 students with CPT authorization? If interns are considered for full-time positions, "
       "does this team consider candidates who may need H-1B sponsorship in the future?")

# ------------------------------------------------------------------ 从 JD 摘原句

_TOPIC = re.compile(r"(?i)sponsor(?!ed (social|lunch|event|benefit|program))|\bcpt\b|\bopt\b(?![- ](in|out)\b)|h-?1-?b|\bf-?1\b|curricular practical|immigration|"
                    r"work(ing)? (authori[sz]ation|permit)|\bvisas?\b|(authori[sz]ed|eligible|eligibility|permitted) (to|for) (legally )?(work|employment)|"
                    r"\bcitizens?(hip)?\b|green card|permanent resident|security clearance")
_NOT_TOPIC = re.compile(r"(?i)equal (employment )?opportunity|without regard|discriminat|regardless of|protected (veteran|class|characteristic)|"
                        r"sponsored (social|lunch|event|benefit|activit|volunteer|employee)|corporate citizen|citizen developer|good citizen|e-?verify|"
                        r"visa (card|inc|network|and mastercard)|citizens (bank|advice)|privacy")
_NEG = r"(?:\bnot\b|n[’']t\b|\bcannot\b|\bunable\b|\bno\b|\bnor\b|\bnever\b|\bwithout\b|\bunavailable\b|\bineligible\b|\bneither\b)"
_LATER = r"(?:\bfuture\b|\bat any (?:time|point)\b|\bever\b|\bongoing basis\b)"
_CPT = r"(?:\bcpt\b|curricular practical|\bf-?1\b)"

# 排除需要担保的人：说到将来的
_NO_LATER = re.compile(rf"(?i)(?=.*{_NEG})(?=.*{_LATER})(?=.*\b(sponsor|visa|immigration|require work authori[sz]ation))")
# 要求的身份，F-1 学生怎么都不满足：公民、绿卡、永久工作许可
_STATUS = [re.compile(p) for p in (
    r"(?i)(authori[sz]ed|authori[sz]ation|eligible|right) to work[^.;]*(\bpermanent(ly)?\b|without restriction|unrestricted|indefinite)",
    r"(?i)permanently (authori[sz]ed|eligible) to work",
    r"(?i)(must|required to) (be|have|hold|possess)[^.;]{0,30}((us|united states) citizen(ship)?|green card|permanent resident)(?![^.;]*\b(or|and)\b[^.;]*(authori[sz]ed|eligible|visa))",
    r"(?i)(us|united states) citizenship (is )?(required|needed|a must)|(us|united states) citizens only|only (us|united states) citizens",
)]
# 说到将来或任何雇主的工作许可，但没提担保：F-1 学生算不算满足，要问
_VAGUE = re.compile(rf"(?i)(authori[sz]ed|eligible|authori[sz]ation) (to|for) (work|employment)[^.;]*({_LATER}|\bany employer\b)")
# 连 CPT 都不接受，或者不肯出文件
_NO_CPT = re.compile(rf"(?i)({_NEG}[^.;]*(\bcpt\b|curricular practical|\bf-?1 (visa|student|status))|(\bcpt\b|\bf-?1\b)[^.;]*(not (be )?(accepted|eligible|considered|supported)|ineligible))|"
                     rf"\bany work authori[sz]ation requiring[^.;]*\bcpt\b")
_YES_CPT = re.compile(rf"(?i){_CPT}[^.;]*\b(welcome|accepted|accept|eligible|considered|support(ed)? available|support available|may apply|encouraged|are ok|confirm (that|with) your)\b|"
                      rf"\b(accept|welcome|support|open to|including|consider|eligible)\w*\b[^.;]*{_CPT}|"
                      rf"\b(through|via|on) {_CPT}[^.;]*\b(confirm|consult|check)|regarding {_CPT}")
# 以后（转正）担保：肯定的整句；带 may、limited 的只算“可能”
_OFFER = re.compile(r"(?i)visa sponsorship offered: yes|(sponsorship|h-?1-?b)\b[^.;]{0,60}\b(is |are )?(available|offered|provided|supported)\b|"
                    r"\b(eligible|open|considered|qualif\w+) (for|to)[^.;]{0,40}sponsor|"
                    r"\b(we|will|can|do|does|happy to|able to|willing to|company) (also )?(offer|provide|sponsor|support|consider)s?\b[^.;]{0,60}(sponsorship|\bvisas?\b|h-?1-?b)")
_HEDGE = re.compile(r"(?i)\bmay\b|\bmight\b|limited|case[- ]by[- ]case|not obligated|evaluated|generally|depending|certain|\bif\b|unless")
_NO_SPONSOR = re.compile(rf"(?i){_NEG}[^.;]*\b(sponsor|visa support|immigration)|sponsor[^.;]*{_NEG}|visa sponsorship offered: no")
_FULLTIME = re.compile(r"(?i)\bfull[- ]time (role|position|employment|job|hire|opportunit)|\bpermanent (role|position)|after (graduation|the internship)|conver(t|sion)")

_CONVERT = re.compile(r"(?i)return offers?|(consider\w*|evaluat\w+|potential\w*|possib\w+|pathways?|path|opportunit\w+|lead|pipeline|convert\w*|conversion|transition\w*|eligible|extend\w*|offers?)\b[^.;]{0,90}"
                      r"\bfull[- ]time (role|position|employment|job|offer|hire|opportunit|conversion|associate|analyst|program)|full[- ]time (offer|conversion)|"
                      r"\b(intern|internship)[^.;]{0,60}conver(t|sion)[^.;]{0,30}(full|permanent)")
_NO_CONVERT = re.compile(r"(?i)(internship|position|role|program)[^.;]{0,60}\b(not|n[’']t|no)\b[^.;]{0,30}\b(lead|convert|result|conversion|guarantee of (future )?employment beyond)\b[^.;]{0,50}(full[- ]time|permanent|employment|offer)|"
                         r"no (opportunity|possibility|option)[^.;]{0,30}(conver|full[- ]time)")
_SOFT = re.compile(r"(?i)not guarantee|no guarantee|isn[’']t guarantee")


def plain(s: str) -> str:
    """只给规则看的写法：缩写里的点会被当成句号。给人看的始终是原文。"""
    return re.sub(r"(?i)\bu\.\s?s\.(a\.)?", "US", s).replace("e.g.", "eg").replace("i.e.", "ie").replace("’", "'")


def sentences(jd: str) -> list[str]:
    """一句一句，保留原文。JD 里常在 U.S. 后面被断开，或者一句话折成几行：开头是小写的接回上一句。"""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", jd or ""))
    out: list[str] = []
    for line in (" ".join(x.split()) for x in text.splitlines()):
        for s in re.split(r"(?<=[.!?;])(?<!U\.S\.)(?<!e\.g\.)(?<!i\.e\.)\s+", line):
            if not s:
                continue
            if out and re.match(r"[a-z(]", s) and not re.search(r"[.!?;:]$", plain(out[-1])) and len(out[-1]) < 400:
                out[-1] += " " + s
            else:
                out.append(s)
    return out


def read_jd(jd: str) -> dict:
    """cpt / convert / future：yes、maybe、no、""（没写），exclude：是否排除需要担保的人；各带原句。"""
    f = {k: "" for k in ("cpt", "convert", "future", "exclude")} | {"quotes": {}, "unclear": []}

    def put(k, v, s):
        if not f[k] or (f[k] == "maybe" and v != "maybe"):
            f[k], f["quotes"][k] = v, s[:500]
        elif f[k] != v and k != "exclude" and "maybe" not in (f[k], v):  # 同一份 JD 里说法相反
            f["quotes"][k + " 相反"] = s[:500]
            f["conflict"] = True

    for raw in sentences(jd):
        s = plain(raw)
        if (m := _CONVERT.search(s)) or _NO_CONVERT.search(s):
            put("convert", "no" if _NO_CONVERT.search(s) and not _SOFT.search(s) else "yes", raw)
        if not _TOPIC.search(s) or _NOT_TOPIC.search(s):
            continue
        used = False
        if _NO_CPT.search(s):
            put("cpt", "no", raw)
            used = True
        elif _YES_CPT.search(s) and not re.search(rf"(?i){_NEG}[^.;]*sponsor[^.;]*{_CPT}", s):
            put("cpt", "yes", raw)
            used = True
        later = re.search(r"(?i)may be considered|evaluated separately", s)
        if any(p.search(s) for p in _STATUS):
            put("exclude", "status", raw)
            put("future", "no", raw)
            used = True
        elif _NO_LATER.search(s) and not later:
            put("exclude", "sponsor", raw)
            put("future", "no", raw)
            used = True
        elif _OFFER.search(s) and not _NO_SPONSOR.search(s):
            put("future", "maybe" if _HEDGE.search(s) else "yes", raw)
            used = True
        elif _HEDGE.search(s) and re.search(r"(?i)sponsor", s) and re.search(r"(?i)may be considered|evaluated separately|\bmay\b[^.;]{0,30}sponsor", s):
            put("future", "maybe", raw)
            used = True
        elif _NO_SPONSOR.search(s) and _FULLTIME.search(s) and re.search(r"(?i)after|conver|upon completion|return offer|full-time (role|position)s? (following|after)", s):
            put("future", "no", raw)
            used = True
        if not used and len(f["unclear"]) < 4:
            f["unclear"].append(raw[:500])
    return f


# ------------------------------------------------------------------ 公司的申报记录

# 名字后面只多了这些词，才当作同一家公司的另一个实体；多了 Financial、Capital 这类词的可能是别家，只列出来
_SAME = set("services service usa us u s america americas north holdings holding group international operations management global united states of and".split())


class History:
    """担保记录.db。没有这个库、或者库坏了，error 有内容：是没查成，不是没有记录。"""

    def __init__(self, path: Path | None = None, alias: Path | None = None):
        self.error, self.keys, path = "", {}, path or sponsor_data.DB
        try:
            if not path.exists():
                raise sqlite3.OperationalError("还没有 担保记录.db，先运行 sponsor_data.py")
            self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
            self.db.row_factory = sqlite3.Row
            self.meta = dict(self.db.execute("SELECT key, value FROM meta").fetchall())
            for (k,) in self.db.execute("SELECT DISTINCT key FROM employers"):
                self.keys.setdefault(k.replace(" ", ""), []).append(k)
            self.sorted = sorted({k for ks in self.keys.values() for k in ks})
        except sqlite3.Error as e:
            self.error = f"公司申报记录查询失败：{e}"
        alias = alias or ALIAS
        known = json.loads(alias.read_text(encoding="utf-8")) if alias.exists() else {}
        self.alias = {sponsor_data.key(k): [sponsor_data.key(n) for n in v] for k, v in known.items()}

    def match(self, company: str) -> tuple[list[str], list[str], str]:
        """（算同一家的实体，只是名字相近的，怎么对上的）。"""
        import bisect
        k = sponsor_data.key(company)
        if not k:
            return [], [], ""
        if k in self.alias:
            return [x for a in self.alias[k] for x in self.keys.get(a.replace(" ", ""), [])], [], "核实过的别名"
        same = list(self.keys.get(k.replace(" ", ""), []))
        how = "同名" if same else ""
        near = []
        for x in self.sorted[bisect.bisect_left(self.sorted, k + " "):]:
            if not x.startswith(k + " "):
                break
            if set(x[len(k) + 1:].split()) <= _SAME:
                same.append(x)
                how = how or "名字几乎一样，没有逐一核实是不是同一家"
            else:
                near.append(x)
        return same, near, how

    def look(self, company: str) -> dict:
        if self.error:
            return {"error": self.error}
        same, near, how = self.match(company)
        out = {"how": how, "near": [], "entities": [], "cases": 0, "related": 0, "source": self.meta["source"], "queried": date.today().isoformat(),
               "covers": self.meta["quarters"].split("、")[0] + " – " + self.meta["quarters"].split("、")[-1]}
        for k in same:
            for r in self.db.execute("SELECT name, fein, place, SUM(cases) cases, SUM(CASE WHEN field != '' THEN cases ELSE 0 END) related, "
                                     "SUM(CASE WHEN field != '' THEN new ELSE 0 END) new, SUM(CASE WHEN field != '' THEN entry ELSE 0 END) entry, "
                                     "MAX(last) last, SUM(dependent) dependent FROM employers WHERE key = ? GROUP BY fein", (k,)):
                e = dict(r)
                e["fields"] = [{"fy": x["fy"], "field": x["field"], "cases": x["cases"], "titles": x["titles"]} for x in self.db.execute(
                    "SELECT fy, field, cases, titles FROM employers WHERE key = ? AND fein = ? AND field != '' ORDER BY fy DESC, cases DESC LIMIT 6", (k, r["fein"]))]
                out["entities"].append(e)
        out["entities"].sort(key=lambda e: -e["related"])
        out["cases"], out["related"] = (sum(e[c] for e in out["entities"]) for c in ("cases", "related"))
        out["entities"] = out["entities"][:4]
        if near and not out["related"]:
            q = ",".join("?" * len(near[:200]))
            out["near"] = [r[0] for r in self.db.execute(f"SELECT name FROM employers WHERE key IN ({q}) GROUP BY key ORDER BY SUM(cases) DESC LIMIT 3", near[:200])]
        return out


def recent(h: dict) -> bool:
    """近期：最近一次认证在两年之内。"""
    return any(e["related"] and e["last"] >= f"{date.today().year - 2}{date.today():-%m-%d}" for e in h.get("entities", []))


# ------------------------------------------------------------------ 评级

def grade(f: dict, h: dict, has_jd: bool = True) -> tuple[str, str, list[str]]:
    """（等级，一句理由，要向公司确认的问题）。顺序：先看矛盾，再 E → A 或 C → B → D。"""
    ask = []
    if f["cpt"] != "yes":
        ask.append("这次实习收不收用 CPT 的 F-1 学生")
    if not f["convert"]:
        ask.append("实习结束能不能转正")
    if f["future"] in ("", "maybe"):
        ask.append("转正后考不考虑 H-1B 担保")
    refused = any(_NO_SPONSOR.search(plain(s)) for s in f["unclear"])
    if not has_jd:
        return "D", "没读到 JD，不知道有没有限制" + (f"；公司近年给相近职位申报过 {h['related']} 件" if recent(h) else ""), ask
    if f.get("conflict") or (f["exclude"] and f["future"] != "no"):
        return "D", "JD 里的说法互相矛盾", ask
    if f["cpt"] == "no":
        return "E", "JD 写明不接受 CPT，或不为它出文件", []
    if f["exclude"] == "status":
        return "E", "JD 要求公民、绿卡或永久工作许可", []
    if f["exclude"] and f["cpt"] != "yes":
        return "E", "JD 写明不收现在或将来需要担保的人", []
    if f["cpt"] == "yes" and f["future"] == "yes" and f["convert"] != "no":
        return "A", "接受 CPT，也写明可以考虑担保；转正和签证都没有保证", ask
    if f["cpt"] == "yes" and (f["future"] == "no" or f["convert"] == "no"):
        return "C", "接受 CPT，但" + ("以后不担保" if f["future"] == "no" else "不转正") + "，适合积累美国经验", []
    if refused and f["cpt"] != "yes":  # “No sponsorship for this internship”：CPT 行不行不清楚
        return "D", "JD 说不担保，没说 CPT 行不行" + ({"yes": "；但写了转正后可以考虑担保", "maybe": "；转正后可能考虑，见原句", "no": "；以后也不担保"}.get(f["future"], "，也没说以后怎样")), ask
    if any(_VAGUE.search(plain(s)) for s in f["unclear"]):
        return "D", "JD 要求将来或对任何雇主都有工作许可，F-1 学生算不算满足要先问", ask
    if h.get("error"):
        return "D", h["error"], ask
    if recent(h):
        e = h["entities"][0]
        if f["future"] == "yes":
            return "B", f"JD 写了提供担保，但没提 CPT；{e['name']} 近三个财年给相近职位申报过 {h['related']} 件", ask
        return "B", ("接受 CPT；" if f["cpt"] == "yes" else "") + f"{e['name']} 近三个财年给相近职位申报过 {h['related']} 件；以后的政策没写明", ask
    why = "JD 接受 CPT，没写以后担不担保" if f["cpt"] == "yes" else "JD 提到了工作许可，但没说清楚" if f["future"] or f["unclear"] else "JD 没提签证"
    if h.get("cases"):
        return "D", f"{why}；公司近三个财年申报过 {h['cases']} 件，但相近职位{'只有两年前的' if h['related'] else '一件也没有'}", ask
    return "D", why + ("；没对上公司的申报记录，名字相近的有 " + "、".join(h["near"]) if h.get("near") else "；近三个财年没查到这家公司的申报"), ask


def group(r) -> str:
    """推荐分组，只供查看，不放进待投。"""
    if r["status"] not in OPEN or r["advice"] == "不建议投" or r["sponsor"] == "E":
        return "跳过"
    if r["sponsor"] in ("", "D") or r["advice"] != "建议投":
        return "待确认"
    return "可积累经验" if r["sponsor"] == "C" else "优先申请"


def rate(r, hist: History, cache: dict | None = None) -> tuple[str, dict]:
    cache = cache if cache is not None else {}
    if r["company"] not in cache:
        cache[r["company"]] = hist.look(r["company"])
    f, h = read_jd(r["jd"]), cache[r["company"]]
    g, why, ask = grade(f, h, bool(r["jd"]))
    return g, {"why": why, "ask": ask, "cpt": f["cpt"], "convert": f["convert"], "future": f["future"], "quotes": f["quotes"], "unclear": f["unclear"],
               "history": h, "url": r["url"], "day": date.today().isoformat()}


def update(b: board.Board, hist: History | None = None) -> int:
    """给还没投的岗位评级。返回变了几个。"""
    hist, cache, n = hist or History(), {}, 0
    for r in b.rows(*OPEN):
        g, info = rate(r, hist, cache)
        text = json.dumps(info, ensure_ascii=False)
        same = lambda t: re.sub(r'"(day|queried)": "[^"]*"', "", t)  # noqa: E731  只是日期变了不算
        if r["sponsor"] != g or same(r["sponsor_info"]) != same(text):
            b.conn.execute("UPDATE jobs SET sponsor = ?, sponsor_info = ? WHERE id = ?", (g, text, r["id"]))
            n += 1
    return n


def brief(r) -> str:
    """大总管列名单时用的一句。"""
    return f"担保 {r['sponsor']}：{json.loads(r['sponsor_info'])['why']}" if r["sponsor"] else "担保：还没评"


def show(b: board.Board) -> str:
    out, rows = [], [r for r in b.rows(*OPEN) if r["sponsor"]]
    word = {"yes": "是", "no": "否", "maybe": "可能", "": "没写"}
    for name in GROUPS:
        mine = sorted((r for r in rows if group(r) == name), key=lambda r: (r["sponsor"], r["deadline"] or "9999"))
        out.append(f"\n## {name}（{len(mine)}）")
        for r in mine:
            i = json.loads(r["sponsor_info"])
            out.append(f"- [{r['sponsor']}] {r['company']} — {r['title']}（{r['location']}，截止 {r['deadline'] or '没写'}）：{i['why']}\n"
                       f"    CPT {word[i['cpt']]} · 转正 {word[i['convert']]} · 以后担保 {word[i['future']]} · {r['url']}（{r['id']}）")
            out += [f"    原句：{q}" for q in dict.fromkeys([*i["quotes"].values(), *i["unclear"][:2]])]
    return "\n".join(out)


# ------------------------------------------------------------------ 反过来找：先看哪些公司担保，再去找它们的实习

# 人力外包公司：申报的是派到客户那里的人，不是在招自己的实习生
_STAFFING = re.compile(r"(?i)staffing|randstad|kforce|insight global|populus|robert half|teksystems|\bapex systems|cognizant|infosys|tata consult|wipro|\bhcl|"
                       r"capgemini|tech mahindra|ltimindtree|compunnel|collabera|mastech|recruit|consultancy services|artech|aerotek|judge group")


def companies(hist: History, fields: list[str], n: int) -> list[dict]:
    """近两个财年给这些方向新雇用申报最多的公司。同一家的几个实体（名字几乎一样的）算一家，实体名仍分别列出。"""
    if hist.error:
        raise RuntimeError(hist.error)
    newest = hist.db.execute("SELECT MAX(fy) FROM employers").fetchone()[0]
    q = ",".join("?" * len(fields))
    merged: dict[str, dict] = {}
    for r in hist.db.execute(f"SELECT key, name, place, SUM(new) new, SUM(entry) entry, SUM(cases) cases, SUM(dependent) dependent, MAX(last) last, GROUP_CONCAT(titles, '；') titles "
                             f"FROM employers WHERE field IN ({q}) AND fy >= ? GROUP BY key, fein HAVING SUM(dependent) * 2 < SUM(cases) ORDER BY SUM(new) DESC", (*fields, newest - 1)):
        if _STAFFING.search(r["name"]):
            continue
        words = r["key"].split()
        while len(words) > 1 and words[-1] in _SAME:
            words.pop()
        m = merged.setdefault(" ".join(words), {"key": " ".join(words), "names": [], "new": 0, "entry": 0, "cases": 0, "last": "", "titles": "", "place": r["place"]})
        m["names"].append(r["name"])
        for c in ("new", "entry", "cases"):
            m[c] += r[c]
        m["last"] = max(m["last"], r["last"])
        m["titles"] = m["titles"] or "；".join(list(dict.fromkeys(r["titles"].split("；")))[:3])
    return sorted(merged.values(), key=lambda m: (-m["new"], -m["cases"]))[:n]


# 有的公司的实习岗位名里没有 intern：MSG“Summer 2027 Graduate Student Associate”、Doosan“Marketing Student Experience - Summer 2027”、DTE“Summer Student 2027”、
# Houlihan Lokey“Summer 2027 Financial Analyst (Class of 2028)”、M&T“Summer Executive Associate”、Mars & Co“Summer Consultant”、Burson 的 HBSI。
# 夏令营、辅导员、护士见习（Nurse Extern）、应届生入职（… - Summer 2027 Graduates）不在里面；方向和条件后面照样核对
_SUMMER_ROLE = (r"\bsummer\b(?:\W+(?:20)?27)?(?:\W+(?!camps?\b|school\b|day\b|programs?\b|nurs|sales\b|full\b|grad(?:s|uates)\b)[\w&'’]+){0,3}?\W+(?:analyst|associate|consultant|fellow(?:ship)?|trainee|scholar|student|externship)s?\b"
                r"|\bstudent (?:associate|analyst|trainee|experience)\b.*\bsummer\b|\bHBSI\b")
INTERN = re.compile(r"(?i)\bintern(ship)?s?\b|\bco-?op\b|" + _SUMMER_ROLE)
# 管实习生的正式员工，不是实习生：“Internship Coordinator”“Coordinator of Internships”“Intern Program Specialist”
_STAFF = re.compile(r"(?i)\b(?:coordinator|manager|director|supervisor|specialist|lecturer|faculty)\b[^-–—|(]{0,25}\b(?:of|and)\W+(?:\w+\W+){0,2}internships\b"
                    r"|\b(?:internships?|intern programs?)(?: program)? (?:coordinator|manager|director|supervisor|specialist|lecturer|advisor|preceptor|faculty)\b")


def intern(title: str) -> bool:
    """岗位名说的是不是给学生的实习。"""
    return bool(INTERN.search(title or "") and not (_STAFF.search(title) and not re.search(r"(?i)\bintern\W*$", title)))


OTHER_TIME = re.compile(r"(?i)\b(2025|2026|2028)\b|\b(fall|winter|spring|autumn)\b(?!.*summer)|new grad|recruiter|part[- ]time")


_US = re.compile(r"\b(US|USA|U\.S\.A?|United States|NYC|SF)\b|\b(?i:New York|San Francisco|Los Angeles|Chicago|Boston|Seattle|Austin|St\.? Louis|Palo Alto|Mountain View|"
                 r"Menlo Park|Miami|Dallas|Houston|Atlanta|Denver|Philadelphia|San Jose|San Diego|Jersey City|Charlotte|Stamford|Foster City|"
                 # 只写城市、不写州的也有；国外有同名大城市的不放（Birmingham、Cambridge、Richmond）
                 r"Baltimore|Bellevue|Brooklyn|Chattanooga|Cincinnati|Cleveland|Colorado Springs|Cupertino|Detroit|El Segundo|Fort Worth|Indianapolis|Irvine|Kansas City|"
                 r"La Jolla|Las Vegas|Long Beach|Los Altos|Milwaukee|Minneapolis|Nashville|Oakland|Phoenix|Pittsburgh|Redwood City|Sacramento|Salt Lake City|San Antonio|San Mateo|"
                 r"Santa Clara|Santa Monica|Scottsdale|Sunnyvale|Tampa|Washington,? D\.?C\.?)(?!\w)")


def in_us(place: str, title: str) -> bool:
    """这里的公司在全世界招人，只写 Warsaw、Toronto 的不能当成美国：要看得出是美国，或者地点空着、只写 Remote（之后读 JD 再核对）。"""
    from jobagent import rules
    if re.search(r"(?i)warsaw|toronto|london|dublin|belgrade|singapore|bangalore|bengaluru|berlin|canada|\bindia\b|\buk\b|emea|apac", title):
        return False
    if not place or re.fullmatch(r"(?i)remote|hybrid", place.strip()) or _US.search(place) or rules._US_STATE_NAMES.search(place):
        return True
    return any(x in rules.US_STATES for x in re.findall(r",\s*([A-Z]{2})\b", place)) and rules.is_us_location(place)


def openings(c: dict, get) -> tuple[str, str, list[dict]]:
    """这家公司在 Greenhouse、Ashby、Lever 的公开职位接口：（招聘系统，招聘页上的公司名，岗位）。网址里的代号是按公司名猜的，对得上名字才算。"""
    name = c["key"].replace(" ", "")
    if len(name) < 4:
        return "", "", []
    if (x := get(f"https://boards-api.greenhouse.io/v1/boards/{name}")) and sponsor_data.key(x.get("name", "")).replace(" ", "").startswith(name[:12]):
        jobs = (get(f"https://boards-api.greenhouse.io/v1/boards/{name}/jobs") or {}).get("jobs", [])
        return "greenhouse", x["name"], [{"title": j["title"], "url": j["absolute_url"], "location": (j.get("location") or {}).get("name", "")} for j in jobs]
    if x := get(f"https://api.ashbyhq.com/posting-api/job-board/{name}"):
        return "ashby", "", [{"title": j["title"], "url": j["jobUrl"], "location": j.get("location", "")} for j in x.get("jobs", [])]
    if isinstance(x := get(f"https://api.lever.co/v0/postings/{name}?mode=json"), list) and x:
        return "lever", "", [{"title": j["text"], "url": j["hostedUrl"], "location": (j.get("categories") or {}).get("location", "")} for j in x]
    return "", "", []


def hunt(b: board.Board, hist: History, fields: list[str], n: int, get=None) -> dict:
    """去担保最多的 n 家公司的公开招聘页找 Summer 2027 实习，写进 网上找到的.json；之后由 find_jobs.py 打开核对、读 JD，再进总表。"""
    import os
    from concurrent.futures import ThreadPoolExecutor

    import find_jobs
    import requests
    import yaml
    from jobagent import http, rules

    def ask(url):
        try:
            r = http.session().get(url, timeout=http.TIMEOUT)
            return r.json() if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None

    cfg = yaml.safe_load(find_jobs.CONFIG.read_text(encoding="utf-8"))
    exclude = find_jobs.words(cfg["排除"])
    settings = yaml.safe_load((find_jobs.AUTOAPPLY / "config/settings.yaml").read_text(encoding="utf-8"))
    focus = settings.get("focus")  # 要哪些方向，只看这里
    todo = companies(hist, fields, n)
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda c: openings(c, get or ask), todo))
    have = find_jobs.read_json(find_jobs.WEB_JOBS, [])
    seen = {rules.job_id(w["url"]) for w in have} | {r["id"] for r in b.rows()} | {j["id"] for j in find_jobs.load_jobs()}
    new, unread = [], [c for c, (site, *_) in zip(todo, got) if not site]
    for c, (_, brand, jobs) in zip(todo, got):
        raw = " ".join(c["names"][0].replace(",", " ").split()[:len(c["key"].split())])
        brand = brand.strip() or (raw.title() if raw.isupper() else raw)
        for j in jobs:
            t = j["title"]
            if intern(t) and not OTHER_TIME.search(t) and rules.in_focus(t, focus) and not find_jobs.excluded(t, exclude) \
                    and in_us(j["location"], t) and (jid := rules.job_id(j["url"])) not in seen:
                seen.add(jid)
                new.append({"company": brand, "title": t.strip(), "url": j["url"], "location": j["location"], "from": "担保过相近职位的公司"})
    if new:
        path = find_jobs.WEB_JOBS
        old = path.stat().st_mtime if path.exists() else None
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(have + new, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
        if old:
            os.utime(path, (old, old))  # 补货任务看这个文件的日期判断今天上网搜过没有；这里不算那一次
    return {"companies": len(todo), "read": len(todo) - len(unread), "new": new, "unread": unread}


def tell(h: dict, company: str) -> str:
    if h.get("error"):
        return h["error"]
    out = [f"{company}：{h['covers']} 共 {h['cases']} 件 H-1B 申报，相近职位 {h['related']} 件" + (f"（{h['how']}）" if h["how"] else "")]
    for e in h["entities"]:
        out.append(f"- {e['name']}（{e['place']}）：{e['cases']} 件，相近职位 {e['related']} 件，其中新雇用 {e['new']}、初级 {e['entry']}；最近 {e['last']}")
        out += [f"    FY{x['fy']} {x['field']} {x['cases']} 件：{x['titles']}" for x in e["fields"]]
    if h["near"]:
        out.append("名字相近、没当成同一家：" + "、".join(h["near"]) + "。核实后写进 雇主别名.json")
    return "\n".join([*out, f"来源：{h['source']}（查询日期 {h['queried']}）。申报过不等于获批，也不等于这个岗位会担保。"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true", help="只看，不更新")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("company", help="查一家公司的申报记录").add_argument("name")
    for cmd in ("companies", "hunt"):
        p = sub.add_parser(cmd)
        p.add_argument("--field", nargs="+", choices=list(sponsor_data.FIELDS), default=list(sponsor_data.FIELDS))
        p.add_argument("--n", type=int, default=30 if cmd == "companies" else 300)
    a = ap.parse_args()
    if a.cmd == "company":
        return print(tell(History().look(a.name), a.name))
    if a.cmd == "companies":
        for i, c in enumerate(companies(History(), a.field, a.n), 1):
            print(f"{i}. {c['names'][0]}（{c['place']}）：近两个财年 {c['cases']} 件，新雇用 {c['new']}，初级 {c['entry']}；{c['titles']}")
        return
    with closing(board.Board()) as b:
        if a.cmd == "hunt":
            x = hunt(b, History(), a.field, a.n)
            print(f"查了 {x['companies']} 家，读到 {x['read']} 家的公开招聘页；新找到 {len(x['new'])} 个，已写进 网上找到的.json：")
            print("\n".join(f"- {j['company']} — {j['title']}（{j['location']}）{j['url']}" for j in x["new"]))
            print("接着运行 find_jobs.py 核对、读 JD，再运行 tag.py。")
            print("没有公开接口、要上网搜官网的（担保多的在前）：" + "、".join(c["names"][0] for c in x["unread"][:40]))
            return
        if a.show:
            print(show(b))
        else:
            print(f"更新了 {update(b)} 个岗位的担保等级")
            b.export()
        rows = b.rows(*OPEN)
        print("等级：" + "，".join(f"{g} {n}" for g, n in sorted(Counter(r["sponsor"] or "还没评" for r in rows).items())))
        print("分组：" + "，".join(f"{g} {n}" for g in GROUPS if (n := sum(group(r) == g for r in rows))))


if __name__ == "__main__":
    main()
