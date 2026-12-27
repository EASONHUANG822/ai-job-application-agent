"""No browser, network or real Keychain access in these tests."""
import ssl
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from jobagent import code_access as access

ADDRESS = "alex.rivera@example.com"
PASSWORD = "abcd1234efgh5678"


@pytest.fixture(autouse=True)
def mac(monkeypatch):
    terminal = SimpleNamespace(platform="darwin", stdin=Mock())
    terminal.stdin.isatty.return_value = True
    monkeypatch.setattr(access, "sys", terminal)
    monkeypatch.setattr(access.webbrowser, "open", Mock())
    monkeypatch.setattr(access.getpass, "getpass", Mock(return_value="abcd 1234 efgh 5678"))
    monkeypatch.setattr(access.imaplib, "IMAP4_SSL", MagicMock())
    client = access.imaplib.IMAP4_SSL.return_value.__enter__.return_value
    client.select.return_value = ("OK", [b"0"])
    command = Mock(return_value=SimpleNamespace(returncode=0, stdout=PASSWORD + "\n"))
    monkeypatch.setattr(access.subprocess, "run", command)
    return SimpleNamespace(client=client, command=command)


def test_configured_only_checks_the_applicants_entry(mac):
    assert access.configured(ADDRESS.upper())
    args, = mac.command.call_args.args
    assert args == ["/usr/bin/security", "find-generic-password", "-s", access.SERVICE, "-a", ADDRESS]
    assert access.mailbox(ADDRESS).app_password == PASSWORD
    assert mac.command.call_args.args[0] == [*args, "-w"]
    mac.command.return_value.returncode = 44
    assert not access.configured("other@example.com")
    assert access.mailbox("other@example.com") is None
    assert "other@example.com" in mac.command.call_args.args[0]


def test_keychain_unavailable_or_invalid(mac):
    mac.command.return_value.stdout = "invalid"
    assert access.mailbox(ADDRESS) is None
    mac.command.side_effect = access.subprocess.TimeoutExpired("security", 30)
    assert access.mailbox(ADDRESS) is None
    assert not access.configured(ADDRESS)


def test_setup_checks_imap_before_writing_then_verifies_secret(mac, capsys):
    def security(args, **kwargs):
        mac.client.select.assert_called_once_with("INBOX", readonly=True)
        assert PASSWORD not in str(args) and kwargs["capture_output"]
        if args == ["/usr/bin/security", "-i"]:
            assert kwargs["input"] == f"add-generic-password -U -s {access.SERVICE} -a {ADDRESS} -w {PASSWORD}\n"
        else:
            assert "-w" in args and ADDRESS in args
        return SimpleNamespace(returncode=0, stdout=PASSWORD + "\n")
    mac.command.side_effect = security
    assert access.setup()
    assert mac.command.call_count == 2
    access.webbrowser.open.assert_called_once_with(access.APP_PASSWORDS)
    args, kwargs = access.imaplib.IMAP4_SSL.call_args
    assert args == ("imap.gmail.com",) and kwargs["timeout"] > 0
    assert kwargs["ssl_context"].verify_mode == ssl.CERT_REQUIRED and kwargs["ssl_context"].check_hostname
    mac.client.login.assert_called_once_with(ADDRESS, PASSWORD)
    mac.client.fetch.assert_not_called()
    mac.client.search.assert_not_called()
    assert PASSWORD not in str(capsys.readouterr())


@pytest.mark.parametrize("failure", ["no-inbox", "bad-login", "network"])
def test_connection_failure_does_not_write_or_leak(mac, failure, capsys):
    if failure == "no-inbox":
        mac.client.select.return_value = ("NO", [PASSWORD])
    else:
        error = OSError if failure == "network" else access.imaplib.IMAP4.error
        mac.client.login.side_effect = error(PASSWORD)
    assert not access.setup()
    mac.command.assert_not_called()
    assert PASSWORD not in str(capsys.readouterr())


def test_save_must_be_verified(mac):
    mac.command.return_value.stdout = "abcdefgh12345678"
    assert not access.setup()


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError, access.getpass.GetPassWarning])
def test_setup_stops_if_cancelled_or_input_cannot_be_hidden(mac, error):
    access.getpass.getpass.side_effect = error
    assert not access.setup()
    access.imaplib.IMAP4_SSL.assert_not_called()
    mac.command.assert_not_called()


@pytest.mark.parametrize("invalid", ["short", "abcd1234efgh567;", "abcd1234\nefgh5678", "ａｂｃｄ1234efgh5678"])
def test_bad_password_never_leaves_process(mac, invalid):
    access.getpass.getpass.return_value = invalid
    assert not access.setup()
    access.imaplib.IMAP4_SSL.assert_not_called()
    mac.command.assert_not_called()


@pytest.mark.parametrize("address", ["not-email", "a@localhost", "a@gmail.com\nquit", "a;bad@gmail.com", None])
def test_invalid_addresses_cannot_reach_security(mac, monkeypatch, address):
    monkeypatch.setattr(access.config, "profile", lambda: {"contact": {"email": address}})
    assert not access.configured(address) and access.mailbox(address) is None and not access.setup()
    mac.command.assert_not_called()
    access.webbrowser.open.assert_not_called()


def test_no_prompt_outside_mac_terminal(mac):
    access.sys.stdin.isatty.return_value = False
    assert not access.setup()
    access.sys.stdin.isatty.return_value = True
    access.sys.platform = "linux"
    assert not access.setup() and not access.configured(ADDRESS) and access.mailbox(ADDRESS) is None
    mac.command.assert_not_called()
    access.webbrowser.open.assert_not_called()
    access.getpass.getpass.assert_not_called()
