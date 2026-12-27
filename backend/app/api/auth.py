"""Workspace cookie, optional email login. A workspace is one clinic; nothing crosses between them."""
import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response

from app.config import get_settings
from app.db.core import new_id, seal, transaction, unseal
from app.db.models import Account, Tenant

COOKIE, CSRF = "parcha", "x-parcha"
_hits: dict[str, deque] = defaultdict(deque)


def limit(key: str, count: int, seconds: float) -> None:
    """In memory, so each copy of the app counts for itself. A guard against floods, not an exact quota."""
    q, now = _hits[key], time.monotonic()
    while q and now - q[0] > seconds:
        q.popleft()
    if len(q) >= count:
        raise HTTPException(429, {"code": "SLOW_DOWN", "message": "Too many tries. Wait a minute and try again."})
    q.append(now)


def _mac(text: str) -> str:
    return hmac.new(get_settings().app_secret.encode(), text.encode(), hashlib.sha256).hexdigest()


def read(cookie: str | None) -> str | None:
    if not cookie or "." not in cookie or not hmac.compare_digest(_mac(cookie.rsplit(".", 1)[0]), cookie.rsplit(".", 1)[1]):
        return None
    with transaction() as db:
        tenant = cookie.rsplit(".", 1)[0]
        return tenant if db.get(Tenant, tenant) else None


def write(response: Response, tenant_id: str) -> None:
    response.set_cookie(COOKIE, f"{tenant_id}.{_mac(tenant_id)}", httponly=True, samesite="lax", secure=get_settings().is_production, max_age=90 * 24 * 3600)


def create(response: Response) -> str:
    tenant_id = new_id("clinic")
    with transaction() as db:
        db.add(Tenant(id=tenant_id))
    write(response, tenant_id)
    return tenant_id


def tenant(request: Request) -> str:
    if request.method not in ("GET", "HEAD") and request.headers.get(CSRF) != "1":
        raise HTTPException(403, {"code": "CSRF", "message": "Reload the page and try again."})
    tenant_id = read(request.cookies.get(COOKIE))
    if not tenant_id:
        raise HTTPException(401, {"code": "SIGNED_OUT", "message": "Please sign in again."})
    return tenant_id


def _hash(password: str, salt: bytes) -> str:
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def _email(value: str) -> tuple[str, str]:
    value = value.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) or len(value) > 200:
        raise HTTPException(400, {"code": "EMAIL", "message": "That email address does not look right."})
    return value, _mac("email:" + value)


def claim(tenant_id: str, email: str, password: str) -> None:
    email, digest = _email(email)
    if len(password) < 8:
        raise HTTPException(400, {"code": "PASSWORD", "message": "Use at least 8 characters."})
    with transaction() as db:
        if db.get(Account, digest) or db.query(Account).filter_by(tenant_id=tenant_id).first():
            raise HTTPException(409, {"code": "TAKEN", "message": "This email or clinic already has a login."})
        db.add(Account(email_hash=digest, tenant_id=tenant_id, email=seal(email.encode()), password=_hash(password, secrets.token_bytes(16))))


def login(email: str, password: str) -> str:
    _, digest = _email(email)
    limit("login:" + digest, 8, 300)
    with transaction() as db:
        account = db.get(Account, digest)
        stored = account.password if account else _hash("x", b"0" * 16)
        ok = hmac.compare_digest(_hash(password, bytes.fromhex(stored.split(":")[0])), stored)
        if not account or not ok:
            raise HTTPException(401, {"code": "WRONG", "message": "Email or password is not right."})
        return account.tenant_id


def email_of(tenant_id: str) -> str | None:
    with transaction() as db:
        account = db.query(Account).filter_by(tenant_id=tenant_id).first()
        return unseal(account.email).decode() if account else None
