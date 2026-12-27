import os

import pytest
from app.api import auth
from app.config import get_settings
from app.db import core
from app.db.models import Base
from app.jobs import runner
from app.main import app
from app.providers import llm, speech
from app.providers.llm import LLMError
from app.rx import work
from app.rx.schema import Line
from fastapi.testclient import TestClient

app.state.run_workers = False


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # never read a developer's .env, never reach a real service
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_SECRET", "test-secret-test-secret-test-secret-000")
    database = os.environ.get("TEST_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", database or f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    cached = (get_settings, core.get_engine, core._fernet)
    for c in cached:
        c.cache_clear()
    auth._hits.clear()
    if database:
        Base.metadata.drop_all(core.get_engine())
    core.init_db()
    monkeypatch.setattr(work, "AGAIN", (0, 0))
    yield
    llm.set_llm(None)
    speech.set_transcriber(None)
    core.get_engine().dispose()
    for c in cached:
        c.cache_clear()


class Writer:
    """Stands in for the language models: canned answers per task, or an outage."""

    def __init__(self, extract=None, audit=None, amend=None, translate=None, guard=None, down=(), nodes=None, add=None):
        self.answers = {"extract": extract or {}, "audit": {"problems": audit or [], "add": add}, "nodes": {"nodes": nodes or []}, "amend": amend or {}, "translate": {"lines": translate or []}, "guard": guard or {}}
        self.down, self.calls = set(down), []

    def run(self, task, system, user, schema):
        self.calls.append((task, user))
        if task in self.down:
            raise LLMError("UNAVAILABLE", task)
        return schema.model_validate(self.answers[task])


def hears(*lines, model="fake"):
    """lines: (speaker, text). Every line lasts two seconds."""
    made = [Line(n=i + 1, speaker=s, text=t, start=i * 2.0, end=i * 2.0 + 1.8) for i, (s, t) in enumerate(lines)]
    calls = []
    speech.set_transcriber(lambda pcm, parts: (calls.append(len(pcm)) or (made, model)))
    return calls


def drain():
    while runner.run_one(work.process, "worker"):
        pass


class Doctor:
    def __init__(self):
        self.http = TestClient(app, headers={"x-parcha": "1"})
        assert self.http.post("/v1/open").status_code == 200

    def ok(self, method, url, **kw):
        r = self.http.request(method, url, **kw)
        assert r.status_code == 200, r.text
        return r.json()

    def patient(self, name="Asha", age=40, sex="F"):
        return self.ok("POST", "/v1/patients", json={"name": name, "age": age, "sex": sex})

    def typed(self, writer, text="Doctor: ok\nPatient: ok", **kw):
        llm.set_llm(writer)
        v = self.patient(**kw)
        self.ok("POST", f"/v1/visits/{v['id']}/text", json={"text": text})
        drain()
        return self.see(v["id"])

    def see(self, vid):
        return self.ok("GET", f"/v1/visits/{vid}")

    def save(self, v, **changes):
        return self.http.put(f"/v1/visits/{v['id']}/rx", json={"version": v["version"], "rx": v["rx"] | changes, "ok": changes.pop("ok", v["ok"])})

    def sign(self, v):
        v = self.ok("PUT", f"/v1/visits/{v['id']}/rx", json={"version": v["version"], "rx": v["rx"], "ok": [c["id"] for c in v["checks"]]})
        return self.ok("POST", f"/v1/visits/{v['id']}/sign", json={"version": v["version"]})


@pytest.fixture
def doctor():
    return Doctor()
