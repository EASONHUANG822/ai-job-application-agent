"""Opt-in Gmail access for application codes. The inbox report may use the same login only when the applicant has
agreed to it (settings.yaml inbox.read_job_mail, see inbox.job_mailboxes), and so may Workday's account activation (inbox.open_activation_links); nothing else may."""
from __future__ import annotations

import getpass
import imaplib
import re
import ssl
import subprocess
import sys
import warnings
import webbrowser

from . import config
from .apply.mail import Mailbox

SERVICE = "jobagent.gmail.application-codes"
APP_PASSWORDS = "https://myaccount.google.com/apppasswords"
_PASSWORD = re.compile(r"[A-Za-z0-9]{16}")
_ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%-]{0,63}@"
                      r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")


def _valid(address: str) -> bool:
    return (isinstance(address, str) and len(address) <= 254 and ".." not in address
            and ".@" not in address and bool(_ADDRESS.fullmatch(address)))


def _security(*args: str, command: str | None = None) -> str | None:
    try:
        result = subprocess.run(["/usr/bin/security", *args], input=command, capture_output=True,
                                text=True, timeout=30)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout.rstrip("\r\n") if result.returncode == 0 else None


def _find(address: str, *, secret: bool) -> str | None:
    if sys.platform != "darwin" or not _valid(address):
        return None
    return _security("find-generic-password", "-s", SERVICE, "-a", address.lower(), *(["-w"] if secret else []))


def configured(address: str) -> bool:
    """Check metadata only, without requesting access to the stored password."""
    return _find(address, secret=False) is not None


def mailbox(address: str) -> Mailbox | None:
    password = _find(address, secret=True)
    if password and _PASSWORD.fullmatch(password):
        return Mailbox(address.lower(), password)
    return None


def activation_mailbox(address: str) -> Mailbox | None:
    """For the link that activates a Workday account the program has just made, once the applicant has agreed to it."""
    return mailbox(address) if (config.settings().get("inbox") or {}).get("open_activation_links") else None


def check_imap(box: Mailbox) -> None:
    """Check login and read-only access without fetching any messages."""
    with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=15) as client:
        client.login(box.address, box.app_password)
        status, _ = client.select("INBOX", readonly=True)
        if status != "OK":
            raise imaplib.IMAP4.error("无法只读打开 Gmail 收件箱")


def setup() -> bool:
    if sys.platform != "darwin" or sys.stdin is None or not sys.stdin.isatty():
        print("请在 Mac 的终端中运行邮箱验证码设置。")
        return False
    address = (config.profile().get("contact") or {}).get("email")
    if not _valid(address):
        print("请先在 config/profile.yaml 的 contact.email 填写有效的申请邮箱。")
        return False
    address = address.lower()
    print("请用申请邮箱登录 Google，开启两步验证，再为 EasonPilot 创建一个应用专用密码。")
    print("此密码可访问整个邮箱。程序只会以只读方式使用它：查找申请验证码" + (
        "、Workday 账号的激活链接" if (config.settings().get("inbox") or {}).get("open_activation_links") else "") + (
        "，和每天读求职邮件写汇报（求职邮件的内容会发给大模型分类；不想要就把 settings.yaml 的 inbox.read_job_mail 改成 false）。"
        if (config.settings().get("inbox") or {}).get("read_job_mail") else "，不会开启邮箱简报。"))
    print(f"验证通过后，密码将保存在 Mac 钥匙串中。你可以随时在 Google 撤销它。\n{APP_PASSWORDS}")
    try:
        opened = webbrowser.open(APP_PASSWORDS)
    except (OSError, webbrowser.Error):
        opened = False
    if not opened:
        print("请在浏览器中打开上面的链接。")
    try:
        # getpass normally falls back to echoing input if the terminal cannot suppress it.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            raw = getpass.getpass("请粘贴 16 位应用专用密码后按回车（输入隐藏，请勿输入 Google 登录密码）")
    except (EOFError, KeyboardInterrupt, OSError, getpass.GetPassWarning):
        print("\n已停止设置，没有保存密码。")
        return False
    password = re.sub("[ \u00a0\u202f]", "", raw)
    if not _PASSWORD.fullmatch(password):
        print("应用专用密码应为 16 位字母或数字，请重新设置。")
        return False
    try:
        check_imap(Mailbox(address, password))
    except (OSError, imaplib.IMAP4.error, EOFError):
        print("无法连接或登录 Gmail。请核对网络、申请邮箱、应用专用密码和 IMAP 权限。没有保存密码。")
        return False

    # Both values were allowlisted above. Pass the password through stdin, never as a process argument.
    command = f"add-generic-password -U -s {SERVICE} -a {address} -w {password}\n"
    result = _security("-i", command=command)
    saved = mailbox(address) if result is not None else None
    if saved is None or saved.app_password != password:
        print("Gmail 连接成功，但未能确认密码已保存。请检查 Mac 钥匙串权限后重试。")
        return False
    print("Gmail 只读连接测试通过，已为申请验证码保存应用专用密码。")
    return True
