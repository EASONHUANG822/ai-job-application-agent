"""把 ~/job-agent 的代码同步到这个仓库，再推到 GitHub。单向：只读 job-agent，从不改它。

launchd 任务 com.easonpilot.sync 每 2 分钟运行一次；没有改动就什么都不做。
    python tools/sync.py            # 同步并推送
    python tools/sync.py --no-push  # 只复制和检查，不提交

只收名单里的代码。数据库、简历、资料、密码、投递记录都不在名单里；名单里的文件如果出现本人的联系方式或密钥，那个文件这次不传，并弹通知。
上传的那一份还会先去掉说明文字里的个人记录（scrub.py）；job-agent 里的原文不变。
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import yaml

import scrub

REPO = Path(__file__).resolve().parent.parent
SRC = Path.home() / "job-agent"
OLD, NEW = "AutoApply", "EasonPilot"
ENGINE = SRC / OLD
LOG, LAST, DONE = REPO / ".git/sync.log", REPO / ".git/sync.last_problem", REPO / ".git/sync.scrubbed.json"
MANAGED = [NEW, "找岗位", ".claude", "voice"]  # 只有这几个文件夹由程序增删；README、tools 不动
BOARD_DATA = {"岗位分类.yaml", "雇主别名.json", "公司官网.json", "验收标准.md", "找岗位来源.md"}  # 找岗位/ 里除了程序，只收这几个
NEVER = re.compile(r"(^|/)(\.env|credentials\.txt|(profile|answers|settings)\.yaml)$|(?<!uv)\.(db|csv|xlsx|pdf|docx|pem|key|p12|log|lock)$|(^|/)(data|materials|resumes)/")
KEYS = re.compile(r"\b(sk-(ant-|proj-)?[A-Za-z0-9_-]{32,}|gh[pousr]_\w{30,}|github_pat_\w{30,}|AKIA[0-9A-Z]{16})|-----BEGIN [A-Z ]*PRIVATE KEY")


def git(*a, cwd=REPO, check=True) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=false", *a], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {a[0]} 失败：{(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout


def say(text: str) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        print(f"{datetime.now():%m-%d %H:%M:%S}", text, file=f)
    print(text)


def problem(text: str) -> None:
    """同一个问题只弹一次通知。"""
    before = LAST.read_text(encoding="utf-8") if LAST.exists() else ""
    if text == before:
        return
    LAST.write_text(text, encoding="utf-8")
    if text:
        say("⚠ " + text)
        subprocess.run(["osascript", "-e", "on run a", "-e", 'display notification (item 1 of a) with title "EasonPilot 同步"', "-e", "end run", text[:200]], capture_output=True)


def private_values() -> tuple[list[str], str]:
    """本人的联系方式和密钥，只在内存里比对，不写进任何文件。读不到就停，不能没检查就传。"""
    p = yaml.safe_load((ENGINE / "config/profile.yaml").read_text(encoding="utf-8"))
    c = p["contact"]
    found = [c["email"], c["school_email"], c["address"]["street"], p["links"]["linkedin"], f"{p['name']['first']} {p['name']['last']}"]
    for line in (ENGINE / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("LLM_API_KEY", "GMAIL_APP_PASSWORD", "GMAIL_ADDRESS"):
            found.append(value.strip().strip("\"'"))
    for line in (ENGINE / "credentials.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            value = re.split(r"[:=：]\s*", line.strip(), maxsplit=1)[-1].strip()
            if " " not in value:  # 带空格的是说明文字
                found.append(value)
    return [v.lower() for v in found if len(v) >= 6], re.sub(r"\D", "", c["phone"])[-10:]


def wanted() -> dict[str, Path]:
    out = {}
    for f in git("ls-files", "-co", "--exclude-standard", "-z", cwd=ENGINE).split("\0"):
        if f and (ENGINE / f).is_file():
            out[f"{NEW}/{f}"] = ENGINE / f
    for f in (SRC / "找岗位").iterdir():
        if f.is_file() and (f.suffix in (".py", ".html") or f.name in BOARD_DATA):
            out[f"找岗位/{f.name}"] = f
    for f in [SRC / ".claude/launch.json", *(SRC / ".claude/skills").rglob("*")]:
        if f.is_file() and f.name != ".DS_Store" and "node_modules" not in f.parts:
            out[str(f.relative_to(SRC))] = f
    for name in ("ear.py", "requirements.txt"):
        if (SRC / "voice" / name).is_file():
            out[f"voice/{name}"] = SRC / "voice" / name
    return {k: v for k, v in out.items() if not NEVER.search(k)}


def renamed(text: str) -> str:
    """名字换成 EasonPilot；原作者的仓库名（MIT 许可证要求注明来源）保留。"""
    text = re.sub(rf"(?m)^cd {OLD}$", f"cd {NEW}/{NEW}", text)
    return re.sub(rf"(?<!Maxwell-LuoJY/){OLD}", NEW, text)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def copy() -> list[str]:
    """复制有变化的文件，返回被拦下来的。"""
    values, phone = private_values()
    files = wanted()
    have = {f for f in git("ls-files", "-z", "--", *MANAGED).split("\0") if f}
    if len(files) < max(50, len(have) // 2):
        raise RuntimeError(f"只读到 {len(files)} 个文件，比仓库里少太多，这次不同步")
    known = set(git("ls-files", "-z", cwd=ENGINE).split("\0"))
    rules = digest(Path(scrub.__file__).read_bytes() + scrub.WORDS.read_bytes())  # 没有词表就在这里停下，不传
    done, now = json.loads(DONE.read_text(encoding="utf-8")) if DONE.exists() else {}, {}
    held = []
    for name, src in files.items():
        raw, dst = src.read_bytes(), REPO / name
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            if name.removeprefix(f"{NEW}/") not in known:  # 图片这类看不了内容的，只收原来就公开的那几张
                held.append(name)
                continue
        else:
            low = text.lower()
            if any(v in low for v in values) or phone in re.sub(r"[\s().+-]", "", text) or KEYS.search(text):
                held.append(name)
                continue
            key = digest(raw + rules.encode())
            if dst.exists() and done.get(name) == [key, digest(dst.read_bytes())]:  # 原文、规则和上次清理好的都没变
                now[name] = done[name]
                continue
            try:
                raw = scrub.scrub(name, renamed(text)).encode("utf-8")
            except (ValueError, SyntaxError) as e:
                say(f"没有传 {name}：{e}")
                held.append(name)
                continue
            now[name] = [key, digest(raw)]
        if not dst.exists() or dst.read_bytes() != raw:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw)
            dst.chmod(src.stat().st_mode & 0o755)
    for name in have - set(files):
        (REPO / name).unlink(missing_ok=True)
    DONE.write_text(json.dumps(now), encoding="utf-8")
    return held


def main() -> None:
    lock = (REPO / ".git/sync.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    try:
        held = copy()
        if "--no-push" in sys.argv:
            print("拦下：", held or "没有")
            return
        git("add", "-A", "--", *MANAGED)
        changed = [f for f in git("diff", "--cached", "--name-only", "-z").split("\0") if f]
        if changed:
            names = "、".join(Path(f).name for f in changed[:3]) + (f" 等 {len(changed)} 个文件" if len(changed) > 3 else "")
            git("commit", "-q", "-m", f"同步：{names}", "-m", "\n".join(changed[:50]))
        if git("rev-list", "--count", "origin/main..HEAD").strip() != "0":
            git("push", "-q", "origin", "main")  # 不强推：GitHub 上被别处改过就报错，等人来看
            say(f"已推送（{len(changed)} 个文件）")
        problem(f"有个人信息或看不了内容，没有传：{'、'.join(held)}" if held else "")
    except Exception as e:
        problem(f"没同步成：{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
