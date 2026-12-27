"""Continue with Google: the usual web-server flow. The browser never sees a secret or a token."""
import base64
import hashlib
import json
import logging
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.api import auth
from app.config import get_settings

log = logging.getLogger("parcha.google")
router = APIRouter()
ASK, SWAP = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
STEP = "parcha_google"  # ties the answer to the browser that asked


def ready() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret)


def _here(request: Request) -> str:
    s = get_settings()
    return f"{'https' if s.is_production else request.url.scheme}://{request.headers.get('host', '')}/v1/google/back"


def _home(problem: str = "") -> RedirectResponse:
    r = RedirectResponse("/" + (f"?signin={problem}" if problem else ""), 303)
    r.delete_cookie(STEP, path="/v1/google")
    return r


@router.get("/v1/ways")
def ways():
    return {"google": ready()}


@router.get("/v1/google")
def ask(request: Request):
    if not ready():
        return _home("off")
    state, proof = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest()).rstrip(b"=").decode()
    r = RedirectResponse(ASK + "?" + urlencode({
        "client_id": get_settings().google_client_id, "redirect_uri": _here(request), "response_type": "code", "scope": "openid email profile",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"}), 303)
    r.set_cookie(STEP, f"{state}.{proof}", max_age=600, path="/v1/google", httponly=True, samesite="lax", secure=get_settings().is_production)
    return r


def who(code: str, proof: str, back: str) -> dict:
    """The answer comes straight from Google over TLS, so its signature needs no second check (OpenID Connect Core, 3.1.3.7)."""
    s = get_settings()
    r = httpx.post(SWAP, data={"code": code, "client_id": s.google_client_id, "client_secret": s.google_client_secret, "redirect_uri": back,
                               "grant_type": "authorization_code", "code_verifier": proof}, timeout=15)
    r.raise_for_status()
    body = r.json()["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


@router.get("/v1/google/back")
def back(request: Request, code: str = "", state: str = "", error: str = ""):
    wanted, _, proof = (request.cookies.get(STEP) or "").partition(".")
    if error:
        return _home("cancelled")
    if not ready() or not code or not wanted or not secrets.compare_digest(wanted.encode(), state.encode()):
        return _home("again")
    try:
        person = who(code, proof, _here(request))
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        log.warning("google sign-in failed: %s", type(exc).__name__)
        return _home("again")
    if person.get("aud") != get_settings().google_client_id or person.get("iss") not in ("https://accounts.google.com", "accounts.google.com") \
            or not person.get("sub") or not person.get("email") or person.get("email_verified") is not True:
        return _home("again")
    try:
        tenant = auth.by_google(person["sub"], person["email"], str(person.get("name") or ""))
    except HTTPException as exc:
        return _home("password" if exc.status_code == 409 else "again")
    r = _home()
    auth.write(r, tenant)
    return r
