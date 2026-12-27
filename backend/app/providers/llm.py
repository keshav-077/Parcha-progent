"""One typed text-model router with fallbacks.

Only explicitly configured provider:model pairs are called. No content is logged.
"""
import json
import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import get_settings

log = logging.getLogger("parcha.llm")
HEDGE_S = 4.0
T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code} {detail}".strip())
        self.code = code  # QUOTA | TIMEOUT | INVALID | BLOCKED | UNAVAILABLE


class LLM(Protocol):
    def run(self, task: str, system: str, user: str, schema: type[T]) -> T: ...


OPENAI_COMPATIBLE = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in response")
    return json.loads(text[start : end + 1])


class Router:
    def __init__(self, route: str, transport: httpx.BaseTransport | None = None, hedge_s: float | None = None):
        self.hedge_s = hedge_s
        s = get_settings()
        self.settings = s
        self.keys = {"gemini": s.gemini_api_key, "groq": s.groq_api_key, "openrouter": s.openrouter_api_key}
        self.route = [tuple(p.strip().split(":", 1)) for p in route.split(",") if ":" in p]
        self.client = httpx.Client(timeout=s.llm_timeout_s, transport=transport)
        self._lock = threading.Lock()
        self._day = ""
        self._calls = 0
        self._cooling: dict[tuple, float] = {}
        self._pool = ThreadPoolExecutor(8, thread_name_prefix="llm")

    def _spend(self) -> None:
        with self._lock:
            day = datetime.now(UTC).date().isoformat()
            if day != self._day:
                self._day, self._calls = day, 0
            if self._calls >= self.settings.llm_daily_call_budget:
                raise LLMError("QUOTA", "daily budget reached")
            self._calls += 1

    def _post(self, provider: str, model: str, system: str, user: str) -> str:
        if provider == "gemini":
            config: dict = {"temperature": 0, "responseMimeType": "application/json"}
            if model.startswith("gemini-3"):
                config["thinkingConfig"] = {"thinkingLevel": "low"}
            body = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": config,
            }
            url, headers = GEMINI_URL.format(model=model), {"x-goog-api-key": self.keys[provider]}
        else:
            body = {
                "model": model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            }
            url, headers = OPENAI_COMPATIBLE[provider], {"Authorization": f"Bearer {self.keys[provider]}"}
        try:
            r = self.client.post(url, json=body, headers=headers)
            if r.status_code == 400 and "thinking" in r.text.lower() and provider == "gemini":
                body["generationConfig"].pop("thinkingConfig", None)
                r = self.client.post(url, json=body, headers=headers)
        except httpx.TimeoutException:
            raise LLMError("TIMEOUT", provider) from None
        except httpx.HTTPError as exc:
            raise LLMError("UNAVAILABLE", type(exc).__name__) from None
        if r.status_code == 429:
            raise LLMError("QUOTA", provider)
        if r.status_code >= 400:
            raise LLMError("UNAVAILABLE", f"{provider} HTTP {r.status_code}")
        try:
            data = r.json()
            if provider == "gemini":
                parts = data["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts if not p.get("thought"))
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError):
            raise LLMError("INVALID", f"{provider} response shape") from None

    def run(self, task: str, system: str, user: str, schema: type[T]) -> T:
        """First good answer wins. If a model is slow or fails, the next one starts without waiting for it."""
        usable = [(p, m) for p, m in self.route if self.keys.get(p)]
        if not usable:
            raise LLMError("BLOCKED", "no permitted provider is configured")
        system = (
            f"{system}\n\nReply with ONE JSON object matching this JSON Schema. No prose.\n"
            f"{json.dumps(schema.model_json_schema(), separators=(',', ':'))}"
        )
        # Skip a model that just failed, so one exhausted quota does not slow every later visit.
        waiting = [c for c in usable if self._cooling.get(c, 0) <= time.monotonic()] or usable
        waiting, running, last = list(waiting), set(), LLMError("UNAVAILABLE")
        while waiting or running:
            if waiting:
                running.add(self._pool.submit(self._one, *waiting.pop(0), task, system, user, schema))
            done, running = wait(running, timeout=(self.hedge_s or HEDGE_S) if waiting else None, return_when=FIRST_COMPLETED)
            for future in done:
                try:
                    return future.result()
                except LLMError as exc:
                    last = exc
        raise last

    def _one(self, provider: str, model: str, task: str, system: str, user: str, schema: type[T]) -> T:
        prompt, last = user, LLMError("INVALID", task)
        for _ in range(2):  # one chance to repair badly formed output
            self._spend()
            started = time.monotonic()
            try:
                result = schema.model_validate(extract_json(self._post(provider, model, system, prompt)))
                log.info("llm ok task=%s model=%s ms=%d", task, model, (time.monotonic() - started) * 1000)
                return result
            except (ValidationError, ValueError) as exc:
                errors = exc.errors(include_input=False)[:5] if isinstance(exc, ValidationError) else str(exc)
                prompt = f"{user}\n\nYour last reply was invalid ({errors}). Return corrected JSON only."
            except LLMError as exc:
                last = exc
                break
        log.warning("llm failed task=%s model=%s code=%s", task, model, last.code)
        if pause := {"QUOTA": 60, "TIMEOUT": 60, "UNAVAILABLE": 30}.get(last.code):
            self._cooling[provider, model] = time.monotonic() + pause
        raise last


_override: LLM | None = None
_routers: dict[str, Router] = {}


def set_llm(llm: LLM | None) -> None:
    """Test hook."""
    global _override
    _override = llm


def get_llm(purpose: str = "extract") -> LLM:
    if _override is not None:
        return _override
    if purpose not in _routers:
        s = get_settings()
        _routers[purpose] = Router({"audit": s.audit_route, "guard": s.guard_route}.get(purpose, s.extract_route), hedge_s=1.5 if purpose == "guard" else None)
    return _routers[purpose]
