"""注册：只点进申请入口、登录或注册账号，看到申请表第一页就停。不填申请表，不提交，不改总表状态。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/register.py <ID> [<ID> …]            # 不开窗口
    EasonPilot/.venv/bin/python 找岗位/register.py --headed <ID> [<ID> …]   # 开窗口，注册页有人机验证时等本人点一下（UKG 每家公司一次）

用 credentials.txt 的求职邮箱和密码，先试登录，没有账号才注册。人机验证不绕过：没开窗口就停下，开了窗口就叫本人点。
hold_companies（在外面投过的）里的公司不注册。
"""
from __future__ import annotations

import argparse
import logging
import sys
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
from playwright.sync_api import Error as PlaywrightError  # noqa: E402

from jobagent import config  # noqa: E402
from jobagent.apply import forms, pause, runner  # noqa: E402
from jobagent.apply.adapters import Blocked, Failed, Skip, adapter_for  # noqa: E402
from jobagent.apply.browser import BrowserSession  # noqa: E402

import board  # noqa: E402

OK = "到了申请表第一页"
PASSES = 12


def register(page, row: dict, ctx) -> str:
    """One job: to the first page of its form. Returns what happened, in words for the user."""
    ctx.row = row
    adapter = adapter_for(row.get("ats") or "other", row["url"])
    try:
        adapter.open(page, row, ctx, forms.snapshot)
        if type(adapter) is type(adapter_for("other")):  # the button led to another system
            adapter = adapter_for("other", page.url)
        for _ in range(PASSES):
            snap = forms.snapshot(page, adapter.root)
            if adapter.handle_auth(page, snap, ctx):
                continue
            if any(adapter.relevant(f) for f in snap.fields):
                return f"{OK}，但这一页有人机验证，要你本人来" if snap.captcha and snap.captcha_box != "done" else OK
            page.wait_for_timeout(3000)
        return "没成：登录以后没看到申请表"
    except (Blocked, Failed, Skip) as e:
        return f"停下：{e}"
    except PlaywrightError as e:
        return f"没成：网页没有反应（{type(e).__name__}）"  # its text can quote what was being typed


def held(company: str) -> bool:
    return any(forms.norm(company).startswith(forms.norm(c)) for c in config.settings()["applying"].get("hold_companies") or [])


def main() -> int:
    p = argparse.ArgumentParser(description="只注册或登录，到申请表第一页就停")
    p.add_argument("ids", nargs="+")
    p.add_argument("--headed", action="store_true", help="开着窗口，人机验证由本人点")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for name in ("httpx", "openai", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
    profile, stopped = config.profile(), 0
    # its own browser folder: 投递 may be running with the others
    with closing(board.Board()) as b, BrowserSession(config.DATA_DIR / "browser-profile-register", headless=not a.headed) as session:
        for jid in a.ids:
            row = b.get(jid)
            if row is None:
                print(f"{jid}：总表里没有这个岗位")
                stopped += 1
                continue
            if held(row["company"]):
                print(f"{row['company']}（{jid}）：你在外面投过这家公司，没有注册")
                continue
            if (why := pause.why(row)):
                print(f"{row['company']}（{jid}）：{why}")
                stopped += 1
                continue
            ctx = runner.ApplyContext(llm=None, profile=profile, mode="dry_run", mailbox=runner.Mailbox.from_env(profile["contact"]["email"]),
                                      credentials=runner.read_credentials(config.ROOT / "credentials.txt"), shots_dir=config.DATA_DIR,
                                      accounts_in_dry_run=True, headed=a.headed)
            page = session.new_page()
            said = register(page, dict(row), ctx)
            page.close()
            stopped += not said.startswith(OK)
            print(f"{row['company']}（{jid}）：{said}")
            for q in ctx.qa:
                print(f"   {q['label'][:160]}：{q['value']}")
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
