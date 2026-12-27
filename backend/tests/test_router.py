import time

import httpx
import pytest
from app.config import get_settings
from app.providers import llm
from app.providers.llm import LLMError, Router
from pydantic import BaseModel


class Answer(BaseModel):
    ok: bool


def reply(text='{"ok": true}'):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


def router(monkeypatch, handler, route="gemini:first,gemini:second"):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    seen = []

    def wrapped(request):
        seen.append("first" if "first" in str(request.url) else "second")
        return handler(seen[-1], len(seen))

    return Router(route, transport=httpx.MockTransport(wrapped)), seen


def test_an_exhausted_model_is_skipped_next_time(monkeypatch):
    r, seen = router(monkeypatch, lambda who, n: httpx.Response(429) if who == "first" else reply())
    assert r.run("t", "s", "u", Answer).ok and r.run("t", "s", "u", Answer).ok
    assert seen == ["first", "second", "second"]


def test_a_slow_model_is_overtaken(monkeypatch):
    monkeypatch.setattr(llm, "HEDGE_S", 0.1)

    def handler(who, n):
        if who == "first":
            time.sleep(1.5)
        return reply()

    r, _ = router(monkeypatch, handler)
    began = time.monotonic()
    assert r.run("t", "s", "u", Answer).ok and time.monotonic() - began < 1


def test_bad_output_is_repaired_once(monkeypatch):
    r, seen = router(monkeypatch, lambda who, n: reply("not json") if n == 1 else reply(), route="gemini:first")
    assert r.run("t", "s", "u", Answer).ok and len(seen) == 2


def test_everything_down_is_an_error_not_an_answer(monkeypatch):
    r, _ = router(monkeypatch, lambda who, n: httpx.Response(503))
    with pytest.raises(LLMError):
        r.run("t", "s", "u", Answer)
