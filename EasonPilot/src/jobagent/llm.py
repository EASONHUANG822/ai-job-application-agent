"""Chat client for the OpenAI-compatible endpoint in .env, pooled over API keys and models.

The endpoint rate-limits hard ("inference exceeds tpm/rpm limit"). Every (key, model) pair is a slot with its own
pacing; a slot that gets a 429 cools down for a while and the next call goes to another key, then to the next model
in `llm.fallback_models` (settings.yaml). The model in .env (LLM_MODEL) is always preferred.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace

from openai import APIConnectionError, BadRequestError, InternalServerError, NotFoundError, OpenAI, RateLimitError

from . import claude_code, config

log = logging.getLogger("jobagent")


_NO_CREDIT = re.compile(r"credit_balance_exhausted|insufficient_quota|no credits remaining|insufficient balance", re.I)


def no_credit() -> str:
    """When the account ran out of money, by the last answer from the endpoint ("" = it hasn't). Waiting doesn't help: the user has to top it up."""
    p = config.DATA_DIR / "llm_no_credit"
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _mark_credit(ok: bool, why: str = "") -> None:
    p = config.DATA_DIR / "llm_no_credit"
    try:
        if ok:
            p.unlink(missing_ok=True)
        elif not p.exists():
            p.write_text(f"{datetime.now().isoformat(timespec='seconds')} {why}".strip(), encoding="utf-8")
    except OSError:
        pass  # only a note for the other programs


class Throttled(RuntimeError):
    """Every key and model stayed rate-limited for the whole patience window: try the job again later."""


class _RateLimiter:
    """Spaces request starts at least `interval` seconds apart across all threads (the endpoint 429s on bursts).
    The interval grows after each 429 and creeps back to 1/rps after successes, so a busy key stops being hammered."""

    MAX_INTERVAL = 30.0

    def __init__(self, rps: float):
        self.base = self.interval = 1.0 / rps
        self.lock = threading.Lock()
        self.next_slot = 0.0

    def slow_down(self) -> None:
        with self.lock:
            self.interval = min(self.MAX_INTERVAL, self.interval * 1.6)

    def speed_up(self) -> None:
        with self.lock:
            self.interval = max(self.base, self.interval * 0.9)

    def reserve(self) -> float:
        """Book the next slot and return how long the caller must wait for it."""
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + self.interval
        return slot - now

    def wait(self) -> None:
        time.sleep(max(0.0, self.reserve()))


@dataclass
class _Slot:
    client: OpenAI
    model: str
    key_no: int
    limiter: _RateLimiter
    temperature: float = 0.0
    cool_until: float = 0.0     # time.monotonic() before which this slot is skipped
    strikes: int = 0            # consecutive 429s
    broke: bool = False         # its account has no money left
    lock: threading.Lock = field(default_factory=threading.Lock)

    def rate_limited(self) -> None:
        with self.lock:
            self.strikes += 1
            self.cool_until = time.monotonic() + min(120.0, 15.0 * 1.6 ** (self.strikes - 1))
        self.limiter.slow_down()

    def succeeded(self) -> None:
        with self.lock:
            self.strikes = 0
        self.limiter.speed_up()


class LLM:
    """Thread-safe. Prefers the .env model on any key; uses the fallback models only while it is rate-limited."""

    PATIENCE = 400   # seconds one call may wait for a free slot before giving up (unattended batches can afford it)
    ANSWER = claude_code.TIMEOUT   # seconds Claude may take for one answer; not answered twice: give up
    BUSY = 10.0      # a slot whose pacing would make us wait longer than this goes behind the free ones

    def __init__(self, rps: float = 1.0, model: str | None = None, effort: str | None = None) -> None:
        """`model`: use this one first instead of LLM_MODEL (same endpoint and keys). `effort`: how long Claude may think
        (low | medium | high …), instead of `llm.effort`."""
        own = config.settings().get("llm") or {}
        self.claude = own.get("provider") == "claude_code"
        if self.claude:  # Claude Code's login on this computer; .env isn't read at all
            self.model = model if str(model or "").startswith("claude-") else own.get("model") or "claude-opus-5-6"
            self.models = list(dict.fromkeys([self.model, *(m for m in own.get("fallback_models") or [] if str(m).startswith("claude-"))]))
            self.effort, self.slots, self.usage = effort or own.get("effort") or "medium", [], Counter()
            return
        keys, base_url, default = config.llm_credentials()
        model = model or default
        fallbacks = (config.settings().get("llm") or {}).get("fallback_models") or []
        self.models = list(dict.fromkeys([model, *fallbacks]))
        # No SDK retries: its quick 429 retries only add to the burst; _create rotates slots instead.
        clients = [OpenAI(api_key=k, base_url=base_url, timeout=180, max_retries=0) for k in keys]
        self.slots = [_Slot(c, m, i, _RateLimiter(rps)) for m in self.models for i, c in enumerate(clients)]
        self.model = model
        self.usage: Counter[str] = Counter()   # successful calls per model, for the run summary
        self._turn = 0
        self._turn_lock = threading.Lock()

    @property
    def quick(self) -> LLM:
        """The same model thinking less, for questions whose answers stand in the prompt (filling in a form)."""
        if not self.claude:
            return self
        other = copy.copy(self)  # shares the count of calls
        other.effort = (config.settings().get("llm") or {}).get("quick_effort") or "low"
        other.ANSWER = 100  # the answers for one page take 5 s, 40 s at most
        return other

    @property
    def key_count(self) -> int:
        return 1 if self.claude else len({s.key_no for s in self.slots})

    def json_chat(self, system: str, user: str, max_tokens: int = 6000) -> dict:
        """One JSON-mode completion parsed into a dict. Reasoning tokens count toward max_tokens.
        A reply that isn't JSON (some models return '' when they run out of tokens) is retried on another model."""
        last, avoid = "", set()
        for _ in range(3):
            resp = self._create(system, user, max_tokens, avoid)
            last = resp.choices[0].message.content or ""
            try:
                return json.loads(last)
            except json.JSONDecodeError:
                m = re.search(r"\{.*\}", last, re.S)
                if m:
                    try:
                        return json.loads(m.group(0))
                    except json.JSONDecodeError:
                        pass
            log.info("LLM %s 没有返回 JSON（finish_reason=%s），换一个模型再问", resp.model,
                     getattr(resp.choices[0], "finish_reason", "?"))
            avoid.add(resp.model)
            if len(avoid) >= len(self.models):
                avoid.clear()
        raise ValueError(f"LLM 没有返回合法 JSON：{last[:200]!r}")

    def _ordered(self, avoid: set[str] = frozenset()) -> list[_Slot]:
        """Slots not cooling down: free ones before heavily paced ones, then the preferred model, keys taking turns."""
        with self._turn_lock:
            self._turn += 1
            turn = self._turn
        now, keys = time.monotonic(), self.key_count
        return sorted((s for s in self.slots if s.cool_until <= now and s.model not in avoid),
                      key=lambda s: (s.limiter.next_slot - now > self.BUSY, self.models.index(s.model),
                                     (s.key_no + turn) % keys))

    def _ask_claude(self, system: str, user, avoid: set[str]):
        """Same shape of answer as the OpenAI client gives."""
        why, silent = "", 0
        for k in range(4):
            left = [m for m in self.models if m not in avoid] or self.models
            model = left[k % len(left)]
            try:
                text = claude_code.ask(system, user, model, self.effort, timeout=self.ANSWER)
            except claude_code.Full as e:
                _mark_credit(False, str(e))
                raise Throttled(f"Claude 现在用不了：{e}") from None
            except claude_code.Failed as e:
                why, silent = str(e), silent + isinstance(e, claude_code.Silent)
                if silent >= 2:
                    raise Throttled(f"Claude 连着两次没有回答：{why}") from None
                log.info("Claude %s 没答成，再问一次：%s", model, why[:160])
                time.sleep(2 * (k + 1))
                continue
            _mark_credit(True)
            self.usage[model] += 1
            return SimpleNamespace(model=model, choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")])
        raise Throttled(f"Claude 连着 4 次没答成：{why}")

    def _create(self, system: str, user: str, max_tokens: int, avoid: set[str] = frozenset()):
        if self.claude:
            return self._ask_claude(system, user, avoid)
        deadline = time.monotonic() + self.PATIENCE
        while True:
            for s in self._ordered(avoid):
                s.limiter.wait()
                temperature = s.temperature
                try:
                    resp = s.client.chat.completions.create(
                        model=s.model,
                        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                        response_format={"type": "json_object"},
                        max_completion_tokens=max_tokens,  # OpenAI's newer models reject max_tokens (gpt-6-luna)
                        temperature=temperature,
                    )
                except RateLimitError as e:
                    if _NO_CREDIT.search(f"{getattr(e, 'code', '')} {e}"):  # An empty account was retried for minutes as if it were a busy one
                        s.cool_until, s.broke = time.monotonic() + 60, True
                    else:
                        s.rate_limited()
                    continue
                except (APIConnectionError, InternalServerError):
                    s.cool_until = time.monotonic() + 10  # transient network / server error
                    continue
                except BadRequestError as e:
                    if re.search(r"(?i)temperature", str(e)) and temperature != 1.0:  # what this call sent: another thread may have switched already
                        s.temperature = 1.0  # some models (kimi-k3) only accept temperature=1
                    else:
                        log.warning("LLM 模型 %s 不接受这种请求，之后不再使用：%s", s.model, str(e)[:160])
                        s.cool_until = math.inf
                    continue
                except NotFoundError as e:
                    log.warning("LLM 模型 %s 不存在，之后不再使用：%s", s.model, str(e)[:160])
                    s.cool_until = math.inf
                    continue
                s.succeeded()
                s.broke = False
                _mark_credit(True)
                self.usage[s.model] += 1
                resp.model = s.model  # the slot's name, whatever alias the endpoint echoes back
                return resp
            if all(s.broke or s.cool_until == math.inf for s in self.slots) and any(s.broke for s in self.slots):
                _mark_credit(False)
                raise Throttled("大模型账户的余额用完了，要充值")
            if time.monotonic() > deadline:
                raise Throttled("所有 API key 都被限流，稍后再试")
            soonest = min(s.cool_until for s in self.slots)
            if soonest == math.inf:
                raise RuntimeError("没有可用的 LLM 模型（都被判定为不可用）")
            time.sleep(min(30.0, max(0.5, soonest - time.monotonic())))
