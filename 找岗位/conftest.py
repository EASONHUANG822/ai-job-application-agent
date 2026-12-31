"""测试里的假岗位都在同一个招聘系统上，不用真的等网站限速的那几秒；限速本身在 EasonPilot/tests/test_two_lanes.py 里测。"""
import sys

import pytest


@pytest.fixture(autouse=True)
def no_waiting_for_sites(monkeypatch, tmp_path_factory):
    try:
        from jobagent import site_pace  # 不能放在最上面：test_board.py 要先把资料夹换成临时的，再导入它
    except ImportError:  # 单独跑的、用不到 EasonPilot 的测试
        return
    folder = tmp_path_factory.mktemp("site_visits")
    monkeypatch.setattr(site_pace, "_folder", lambda: folder)
    monkeypatch.setattr(site_pace, "LIMITS", {"": site_pace.Limit(9, 0, 3600)})
    monkeypatch.setattr(site_pace, "configure", lambda limits: None)  # 总管计划.yaml 里真的数字


@pytest.fixture(autouse=True)
def always_online(monkeypatch):
    """投递前会问一声网通不通；测试不联网。"""
    if "apply_jobs" in sys.modules:
        monkeypatch.setattr(sys.modules["apply_jobs"], "online", lambda: True)
