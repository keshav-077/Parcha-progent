from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from app.api import google
from app.config import get_settings
from app.main import app
from fastapi.testclient import TestClient

ASHA = {"iss": "https://accounts.google.com", "aud": "our-app", "sub": "g-1", "email": "Asha@clinic.in", "email_verified": True, "name": "Asha Rao"}


@pytest.fixture
def on(doctor, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_id", "our-app")
    monkeypatch.setattr(get_settings(), "google_client_secret", "hidden")
    return monkeypatch


def browser():
    return TestClient(app, headers={"x-parcha": "1"}, follow_redirects=False)


def sign_in(http, on, person, state=None):
    asked = parse_qs(urlparse(http.get("/v1/google").headers["location"]).query)
    on.setattr(google, "who", lambda code, proof, back: person)
    return asked, http.get("/v1/google/back", params={"code": "c", "state": state or asked["state"][0]})


def test_google_opens_one_clinic_and_the_same_one_next_time(on):
    http = browser()
    asked, r = sign_in(http, on, ASHA)
    assert asked["redirect_uri"] == ["http://testserver/v1/google/back"] and asked["code_challenge_method"] == ["S256"] and "hidden" not in str(asked)
    assert r.headers["location"] == "/"
    me = http.get("/v1/me").json()
    assert me["profile"]["doctor"] == "Asha Rao" and me["email"] == "asha@clinic.in" and not me["toured"]
    http.post("/v1/patients", json={"name": "Ravi"})
    again = browser()
    sign_in(again, on, ASHA)
    assert again.get("/v1/day").json()["visits"][0]["patient"]["name"] == "Ravi"
    r = again.post("/v1/login", json={"email": "asha@clinic.in", "password": "google:whatever"})
    assert r.status_code == 401 and "Google" in r.json()["message"]


@pytest.mark.parametrize("wrong", [{"aud": "another-app"}, {"iss": "https://evil.example"}, {"email_verified": False}, {"email": ""}, {"sub": ""}])
def test_an_answer_not_meant_for_us_is_refused(on, wrong):
    http = browser()
    assert sign_in(http, on, ASHA | wrong)[1].headers["location"] == "/?signin=again" and http.get("/v1/me").status_code == 401


def test_the_answer_must_belong_to_this_browser(on):
    http = browser()
    assert sign_in(http, on, ASHA, state="somebody-else")[1].headers["location"] == "/?signin=again"
    assert browser().get("/v1/google/back", params={"code": "c", "state": ""}).headers["location"] == "/?signin=again"
    assert http.get("/v1/me").status_code == 401


def test_google_cannot_take_over_an_email_with_a_password(on):
    """Otherwise whoever typed that email here first would share the clinic of its real owner."""
    assert browser().post("/v1/signup", json={"name": "X", "email": "asha@clinic.in", "password": "longenough"}).status_code == 200
    http = browser()
    assert sign_in(http, on, ASHA)[1].headers["location"] == "/?signin=password" and http.get("/v1/me").status_code == 401


def test_cancelled_broken_or_switched_off(on, doctor):
    http = browser()
    assert http.get("/v1/ways").json() == {"google": True}
    state = parse_qs(urlparse(http.get("/v1/google").headers["location"]).query)["state"][0]
    assert http.get("/v1/google/back", params={"error": "access_denied"}).headers["location"] == "/?signin=cancelled"
    state = parse_qs(urlparse(http.get("/v1/google").headers["location"]).query)["state"][0]
    on.setattr(google.httpx, "post", lambda *a, **k: httpx.Response(400, request=httpx.Request("POST", "https://x")))
    assert http.get("/v1/google/back", params={"code": "c", "state": state}).headers["location"] == "/?signin=again"
    on.setattr(get_settings(), "google_client_secret", "")
    assert http.get("/v1/ways").json() == {"google": False} and http.get("/v1/google").headers["location"] == "/?signin=off"
