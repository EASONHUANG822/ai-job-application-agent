"""作战室的语音输入：把录音交给本机的识别程序（job-agent/voice/ear.py），拿回文字。不联网，录音不存盘。

识别程序装在 voice/ 自己的环境里，不动 EasonPilot 的。它占 2.5 GB 内存，所以点了麦克风才开（warm），说话的工夫就开好了；
20 分钟没人说话就自己关。启动它的程序关了，它也跟着关。
"""
from __future__ import annotations

import json
import socket
import subprocess
import threading
from pathlib import Path

HOME = Path(__file__).resolve().parents[1] / "voice"
IDLE = 20 * 60  # 秒
WAIT = 60  # 一段录音最多等多少秒，包括开程序
CAGE = '(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (literal "/dev/null"))'  # 不能联网，不能写硬盘


def command() -> list[str]:
    return ["/usr/bin/sandbox-exec", "-p", CAGE, str(HOME / "env/bin/python"), "-I", str(HOME / "ear.py")]


class Ear:
    """识别程序。一次听一段，几个网页同时说就排队。"""

    def __init__(self):
        self.lock, self.proc, self.line = threading.Lock(), None, None

    def _open(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        self._close()
        ours, theirs = socket.socketpair()
        with theirs:
            self.proc = subprocess.Popen([*command(), str(theirs.fileno()), str(IDLE)], pass_fds=[theirs.fileno()], cwd="/",
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         env={"PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"})
        ours.settimeout(WAIT)
        self.line = ours

    def _close(self) -> None:
        if self.line:
            self.line.close()
        if self.proc:
            self.proc.kill()
            self.proc.wait()
        self.proc = self.line = None

    def warm(self) -> None:
        """先开起来。已经开着，或者正在听，就什么也不做。"""
        if self.lock.acquire(blocking=False):
            try:
                self._open()
            finally:
                self.lock.release()

    def hear(self, sound: bytes, words: str) -> str:
        with self.lock:
            for last in (False, True):
                self._open()
                try:
                    self.line.sendall(json.dumps({"size": len(sound), "words": words}).encode() + b"\n" + sound)
                    with self.line.makefile("rb") as f:
                        got = f.readline()
                    if not got:
                        raise ConnectionError("识别程序关了")
                    break
                except TimeoutError:
                    self._close()
                    raise
                except OSError:  # 刚好到时间自己关了：再开一次
                    self._close()
                    if last:
                        raise
            got = json.loads(got)
            if "text" not in got:
                raise RuntimeError(got.get("error"))
            return got["text"]


EAR = Ear()
