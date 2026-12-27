"""Engine, transactions and encrypted revision storage."""
import base64
import hashlib
import json
import secrets
from contextlib import contextmanager
from functools import lru_cache

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event, func, inspect, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.db.models import Base, Revision


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(12)}"


@lru_cache
def get_engine():
    url = get_settings().database_url
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _pragma(conn, _):
            conn.isolation_level = None  # begin transactions ourselves, see _begin
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        @event.listens_for(engine, "begin")
        def _begin(conn):
            # Take the write lock at the start, like Postgres row locks do, so a read that decides
            # "capture is allowed" cannot be followed by a write after a privacy cutoff committed.
            conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _add_new_columns() -> None:
    """Older databases gain columns added since. Only optional ones: anything more needs a real migration."""
    inspector, engine = inspect(get_engine()), get_engine()
    for table in Base.metadata.sorted_tables:
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name not in have:
                if not column.nullable:
                    raise RuntimeError(f"{table.name}.{column.name} needs a migration")
                kind = column.type.compile(engine.dialect)
                with engine.begin() as conn:
                    conn.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}')


def init_db() -> None:
    # Single-release demo schema. Later changes need a migration tool.
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        Base.metadata.create_all(engine)
        return _add_new_columns()
    with engine.connect() as gate:  # several copies start together: one prepares the tables, the others wait
        gate.exec_driver_sql("SELECT pg_advisory_lock(7206141)")
        try:
            Base.metadata.create_all(engine)
            _add_new_columns()
        finally:
            gate.exec_driver_sql("SELECT pg_advisory_unlock(7206141)")


@contextmanager
def transaction():
    session: Session = sessionmaker(get_engine(), expire_on_commit=False)()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


@lru_cache
def _fernet() -> Fernet:
    key = hashlib.sha256(b"at-rest:" + get_settings().app_secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def seal(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def unseal(data: bytes) -> bytes:
    return _fernet().decrypt(data)


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def pack(payload: dict) -> bytes:
    return seal(canonical(payload))


def unpack(data: bytes | None) -> dict:
    return json.loads(unseal(data)) if data else {}


def add_revision(db: Session, visit_id: str, kind: str, payload: dict) -> Revision:
    number = db.scalar(
        select(func.coalesce(func.max(Revision.number), 0)).where(Revision.visit_id == visit_id, Revision.kind == kind)
    )
    raw = canonical(payload)
    rev = Revision(
        id=new_id(kind[:3]), visit_id=visit_id, kind=kind, number=number + 1, payload=seal(raw),
        content_hash=hashlib.sha256(raw).hexdigest(),
    )
    db.add(rev)
    db.flush()
    return rev


def latest(db: Session, visit_id: str, kind: str) -> Revision | None:
    return db.scalar(
        select(Revision).where(Revision.visit_id == visit_id, Revision.kind == kind).order_by(Revision.number.desc()).limit(1)
    )
