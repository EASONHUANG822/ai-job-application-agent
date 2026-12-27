"""上传前的清理：去掉说明文字里的个人记录，代码怎么运行不变。只处理要上传的那一份，不改 job-agent。

清理的是注释、docstring、Markdown 和 YAML 注释里的：哪天对哪家公司做了什么、本人的授权和原话、学校和经历、这台电脑的路径。
要认的词（学校、公司名）写在 .git/scrub_words.yaml，这个文件本身不上传；没有它就不传，不能没清理就传。

    text     哪里出现都换（正则 → 换成什么）
    swap     测试文件里全换；别的文件只换注释和说明
    names    公司名：说明里换成“某公司”
    drop     说明里有这些字的，整句去掉
    block    清理完还剩这些字的文件，这次不传
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

WORDS = Path(__file__).resolve().parent.parent / ".git/scrub_words.yaml"
CJK = re.compile(r"[\u4e00-\u9fff]")
DAY = r"(?<![\d-])(?:20\d\d-\d\d-\d\d|1[0-2]-[0-3]\d)(?![\d-])(?:\s+\d\d:\d\d)?"
DAYS = rf"{DAY}(?:\s*(?:到|至|和|、|,|and|to|-|–)\s*{DAY})*"
WHO = r"(?:本人|用户|老板|(?<![其吉])他|你)"
SAID = r"(?:定的|定过|说的|说过|说了|说|要的|答的|答过|同意过|同意的|已?同意|改的|问的|确认属实|都确认属实)"
CLAUSE = re.compile(rf"[，,、；]?\s*{WHO}\s*{DAYS}[^，。；,（）()“”：:]{{0,14}}?{SAID}(?=[，。；,、（）()\s]|$)")
QUOTED = re.compile(rf"{WHO}[^。“”]{{0,40}}[：:]\s*“")
DECIDED = re.compile(r"(?i)\b(?:applicant|user|person|he|they)\b[^.;]{0,40}\b(?:asked|agreed|said|decided|chose|wants?|wanted|told|settled|approved|answered|confirmed)\b")
SENTENCE = re.compile(r"(?<=[。；！？])|(?<=[.;!?])(?=\s)|(?<=[.!?][\"”’)])(?=\s)|(?<=\n)(?=\s*(?:[-*|]|\d+\. |\n))")


@lru_cache(maxsize=1)
def words() -> dict:
    """读不到就报错：同步那边会停下，不传。"""
    w = yaml.safe_load(WORDS.read_text(encoding="utf-8"))
    names = sorted(w["names"], key=len, reverse=True)
    return {"text": [(re.compile(a), b) for a, b in w["text"]], "swap": [(re.compile(a), b) for a, b in w["swap"]],
            "names": re.compile(r"(?<![\w&/._-])(?:" + "|".join(re.escape(n).replace(r"\ ", r"\s+") for n in names) + r")(?![A-Za-z0-9_]|[./-][a-z])"),
            "drop": re.compile("|".join(w["drop"])), "block": re.compile("|".join(w["block"]))}


def past(text: str) -> bool:
    """有没有已经过去的日子：做过的事才是记录，将来的日期是举例。"""
    for d in re.findall(DAY, text):
        d = d.split()[0]
        if len(d) == 5:
            return True
        try:
            if date(2026, 9, 1) <= date.fromisoformat(d) <= date.today():
                return True
        except ValueError:
            pass
    return False


def personal(text: str) -> bool:
    return past(text) or bool(QUOTED.search(text) or words()["drop"].search(text))


def brackets(text: str) -> str:
    """带着个人记录的括号整个去掉，从最里面的开始。"""
    while True:
        stack, found = [], None
        for i, ch in enumerate(text):
            if ch in "（(":
                stack.append(i)
            elif ch in "）)" and stack:
                a = stack.pop()
                inside = text[a + 1:i]
                if personal(inside) or (len(inside) < 60 and words()["names"].search(inside)):
                    found = a, i + 1
                    break
        if not found:
            return text
        a, b = found
        while a and text[a - 1] in " \t":
            a -= 1
        text = text[:a] + text[b:]


def sentence(s: str) -> str:
    """一句话：能只去掉日期和是谁定的就只去掉这些，去不干净的整句不要。"""
    if not personal(s):
        return s
    s = CLAUSE.sub("", s)
    if not personal(s):
        return s
    if m := re.match(r"(\s*(?:[-*] )?)([^:：\n]{0,90})(?:：|:(?!\d))\s*(?=\S)", s):  # “某公司，日期：发生了什么”，留后半句
        rest = s[m.end():]
        if past(m[2]) and not QUOTED.search(s) and not personal(rest) and len(rest) > 5:
            return m[1] + rest[0].upper() + rest[1:]
    if words()["drop"].search(s) or QUOTED.search(s) or DECIDED.search(s) or (re.search(WHO, s) and re.search(SAID, s)):
        return "\n" if s.endswith("\n") else ""
    s = re.sub(rf"(?i),?\s*\b(?:on|since|until|up to|before|after|of|from|by|in)\s+{DAYS},?", "", s)

    def gap(m: re.Match) -> str:
        a, b = s[:m.start()][-1:], s[m.end():][:1]
        if a in "，," and a:
            return ""
        return " " if m[0][0] in " \t" and a and b and b not in ",.;:，。；：）)" and not (CJK.match(a) and CJK.match(b)) else ""
    s = re.sub(rf"(?:(?<=[A-Za-z]),)?[ \t]*{DAYS}(?:\s*(?:起|以来|以前|之前|那天|当天|凌晨|早上|上午|下午|晚上))?[ \t]*", gap, s)
    return re.sub(r"[，,](?=[。.）)])", "", s)


def rename(text: str) -> str:
    """公司名换成“某公司”。"""
    one, many = ("某公司", "几家公司") if CJK.search(text) else ("an employer", "several employers")
    text = re.sub(rf"(?<=[\"“])(?:{words()['names'].pattern})", "Acme", text)
    text = words()["names"].sub(one, text)
    text = re.sub(rf"{one}(?:(?:\s*[,，、/]\s*(?:and |or )?|\s+(?:and|or|和)\s+|和){one})+", many, text)
    if one == "某公司":
        return re.sub(r"(某公司|几家公司) +(?=[\u4e00-\u9fff])", r"\1", re.sub(r"(?<=[\u4e00-\u9fff，。；：]) +(?=某公司|几家公司)", "", text))
    return re.sub(r"(^\s*|[.!?]\s+)(an|several) (?=employer)", lambda m: m[1] + m[2].capitalize() + " ", text)


def prose(text: str, names: bool = True) -> str:
    """清理一段说明文字。没有个人记录的原样返回。"""
    for a, b in words()["swap"]:
        text = a.sub(b, text)
    if personal(text):
        text = "".join(sentence(s) for s in SENTENCE.split(brackets(text)))
    if names and words()["names"].search(text):
        text = rename(brackets(text))
    return text


def cleaned(text: str, names: bool = True) -> str:
    """清理，再去掉删字以后留下的空格和标点。没动过的行原样留着。"""
    new = prose(text, names)
    if new == text:
        return text
    new = re.sub(r"\n\s*([.。])\s*$", r"\1", new)
    same, out = set(text.split("\n")), []
    for line in new.split("\n"):
        if line not in same:
            line = re.sub(r"(?<=\S)[ \t]{2,}(?=[^\s#])", " ", line)
            line = re.sub(r"[ \t]+(?=[,.;:，。；：](?:\s|$))", "", line)
            line = re.sub(r"[，；、,;]+(?=[。；.](?:\s|$|[\u4e00-\u9fff]))", "", line)
            line = re.sub(r"([。；])[。；，]+", r"\1", line).rstrip()
        out.append(line)
    return "\n".join(out) if re.search(r"\w", new) else ""


def comment_block(lines: list[str], mark: str) -> list[str]:
    """连着几行的注释当成一段来清理。"""
    lead = re.match(rf"\s*{mark}+ ?", lines[0])[0]
    body = "\n".join(re.sub(rf"^\s*{mark}+ ?", "", x) for x in lines)
    out = cleaned(body)
    return lines if out == body else [f"{lead}{x}".rstrip() for x in out.split("\n") if x.strip()]


def by_lines(text: str, mark: str) -> str:
    """整行都是注释的那些行。"""
    out, block = [], []
    for line in [*text.split("\n"), None]:
        if line is not None and re.match(rf"\s*{mark}", line) and not line.startswith("#!"):
            block.append(line)
            continue
        if block:
            out += comment_block(block, mark)
            block = []
        if line is not None:
            out.append(line)
    return "\n".join(out)


def bare(tree: ast.AST) -> str:
    """去掉说明以后的代码。"""
    for x in ast.walk(tree):
        if isinstance(x, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(x, clean=False) is not None:
            x.body = x.body[1:]
    return ast.dump(tree)


def python(text: str) -> str:
    docs = {}
    for x in ast.walk(ast.parse(text)):
        if isinstance(x, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(x, clean=False) is not None:
            docs[x.body[0].value.lineno, x.body[0].value.col_offset] = len(x.body) > 1
    lines, edits = text.split("\n"), []
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        before = lines[t.start[0] - 1][:t.start[1]]
        if t.type == tokenize.STRING and t.start in docs:
            m = re.fullmatch(r"([rRuU]?)(\"\"\"|'''|\"|')(.*)\2", t.string, re.S)
            if not m or (new := cleaned(m[3])) == m[3]:
                continue
            if not m[3].startswith("\n"):
                new = new.lstrip()
            if new:
                edits.append((t.start, t.end, f"{m[1]}{m[2]}{new}{m[2]}"))
            elif docs[t.start] and not before.strip() and not lines[t.end[0] - 1][t.end[1]:].strip():
                edits.append(((t.start[0], 0), (t.end[0] + 1, 0), ""))
            else:
                edits.append((t.start, t.end, '"""说明略。"""'))
        elif t.type == tokenize.COMMENT and before.strip() and not re.match(r"#\s*(noqa|type:|pragma)", t.string):
            body = re.sub(r"^#+ ?", "", t.string)
            if (new := cleaned(body)) != body:
                edits.append(((t.start[0], len(before.rstrip())), t.end, f"  # {new.strip()}" if new.strip() else ""))
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    for (r1, c1), (r2, c2), new in sorted(edits, reverse=True):
        text = text[:starts[r1 - 1] + c1] + new + text[starts[r2 - 1] + c2:]
    inside = set()  # 多行字符串里以 # 开头的行不是注释
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER) and t.end[0] > t.start[0]:
            inside |= set(range(t.start[0], t.end[0] + 1))
    out, block = [], []
    for n, line in enumerate([*text.split("\n"), None], 1):
        if line is not None and re.match(r"\s*#", line) and n not in inside and not line.startswith("#!"):
            block.append(line)
            continue
        if block:
            out += comment_block(block, "#")
            block = []
        if line is not None:
            out.append(line)
    return "\n".join(out)


def scrub(name: str, text: str) -> str:
    """要上传的那一份。代码或设置和清理前不一样就报错，不传。"""
    for a, b in words()["text"]:
        text = a.sub(b, text)
    end = Path(name).suffix
    if end == ".lock":
        return text
    if Path(name).name.startswith("test_") or ".test." in name:
        for a, b in words()["swap"]:
            text = a.sub(b, text)
    new = text
    if end == ".py":
        new = python(text)
        if bare(ast.parse(new)) != bare(ast.parse(text)):
            raise ValueError("清理以后代码变了")
    elif end == ".md" and not Path(name).name.startswith("README"):
        parts = re.split(r"(?ms)(^```.*?^```$)", text)  # 代码块里是命令，不动
        new = "".join(x if x.startswith("```") else "\n".join(cleaned(line, Path(name).name != "找岗位来源.md") for line in x.split("\n")) for x in parts)
    elif end in (".yaml", ".toml", ".sh", ".command"):
        new = by_lines(text, "#")
        if end == ".yaml":
            new = re.sub(r"(?m)^([^#\n\"']*\S)(\s+)# (.+)$", lambda m: m[0] if (c := cleaned(m[3])) == m[3] else f"{m[1]}{m[2]}# {c}" if c else m[1], new)
            if yaml.safe_load(new) != yaml.safe_load(text):
                raise ValueError("清理以后设置变了")
    elif end in (".js", ".ts", ".tsx"):
        new = by_lines(text, "//")
    if m := words()["block"].search(new):
        raise ValueError(f"清理以后还有第 {new[:m.start()].count(chr(10)) + 1} 行的个人信息")
    return new
