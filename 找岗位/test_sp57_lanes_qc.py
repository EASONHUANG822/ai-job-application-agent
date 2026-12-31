"""第 48 批质检：同一家公司的两个名字，不同时占两路窗口。用临时的总表，不联网。"""
import threading
import time
from contextlib import closing

import board
import together
from test_board import b  # noqa: F401
from test_manager import put
from test_together import own_places  # noqa: F401


def test_two_names_of_one_employer_never_take_two_lanes(b):  # noqa: F811
    """投递时一家只领一份（apply_jobs.one_at_a_time）：第二个窗口只会干等，等过两分钟还可能被没人看的那一路领走。"""
    want = (("Elm", "https://jobs.dayforcehcm.com/en-US/elm/CANDIDATEPORTAL/jobs/1", "dayforce"), ("Elm Labs Group", "https://elm.wd5.myworkdayjobs.com/x/2", "bamboohr"),
            ("Elm Laboratories", "https://elm.wd5.myworkdayjobs.com/x/3", "jazzhr"), ("Oak", "https://oak.wd5.myworkdayjobs.com/x/4", "jazzhr"))
    jobs = [dict(b.get(put(b, f"job{n}", company=c, ats=a, url=url))) for n, (c, url, a) in enumerate(want)]
    lock, busy, seen = threading.Lock(), [], []

    def run(cmd):
        r = next(j for j in jobs if j["id"] == cmd[-1])
        with lock:
            busy.append(r["company"]), seen.append(tuple(busy))
        time.sleep(0.15)
        with lock:
            busy.remove(r["company"])
        with closing(board.Board()) as own:
            own.move(r["id"], board.DONE, "投递 agent", "", only_from=(board.QUEUED,))
    together.go(jobs, run, lanes=6)
    assert len(seen) == 4 and max(map(len, seen)) >= 2
    assert not [x for x in seen if {"Elm Labs Group", "Elm Laboratories"} <= set(x)]
