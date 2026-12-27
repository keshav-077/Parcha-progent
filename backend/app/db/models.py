"""Tables. Anything about a person is stored encrypted; only ids, times and states are readable."""
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def ts() -> float:
    return datetime.now(UTC).timestamp()


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    profile: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=ts)


class Account(Base):
    __tablename__ = "accounts"
    email_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    email: Mapped[bytes] = mapped_column(LargeBinary)
    password: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[float] = mapped_column(Float, default=ts)


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)  # name, age, sex, phone
    created_at: Mapped[float] = mapped_column(Float, default=ts)


class Visit(Base):
    __tablename__ = "visits"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    token: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20), default="waiting")
    source: Mapped[str] = mapped_column(String(10), default="")  # mic, upload, text, hand
    consent_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    grant_version: Mapped[int] = mapped_column(Integer, default=0)
    current_epoch: Mapped[int] = mapped_column(Integer, default=0)
    run_no: Mapped[int] = mapped_column(Integer, default=0)
    checking: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    page: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # working prescription
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float, default=ts)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    ready_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    signed_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class Epoch(Base):
    """One continuous stretch of permitted recording."""
    __tablename__ = "epochs"
    __table_args__ = (UniqueConstraint("visit_id", "epoch_no"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id", ondelete="CASCADE"), index=True)
    epoch_no: Mapped[int] = mapped_column(Integer)
    grant_version: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[float] = mapped_column(Float)
    cutoff_sample: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sealed: Mapped[bool] = mapped_column(Boolean, default=False)
    captured_samples: Mapped[int | None] = mapped_column(Integer, nullable=True)  # as counted by the device


class AudioFrame(Base):
    __tablename__ = "audio_frames"
    __table_args__ = (UniqueConstraint("visit_id", "epoch_no", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id", ondelete="CASCADE"), index=True)
    epoch_no: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    start_sample: Mapped[int] = mapped_column(Integer)
    sample_count: Mapped[int] = mapped_column(Integer)
    checksum: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Revision(Base):
    """Never edited: what was heard, what the models proposed, and every signed prescription."""
    __tablename__ = "revisions"
    __table_args__ = (UniqueConstraint("visit_id", "kind", "number"),)
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # heard, analysis, signed
    number: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(Float, default=ts)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("visit_id", "input_key"),)
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id", ondelete="CASCADE"), index=True)
    input_key: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12), default="queued")
    step: Mapped[str | None] = mapped_column(String(40), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(40), nullable=True)
    lease_until: Mapped[float] = mapped_column(Float, default=0.0)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=ts)


class Event(Base):
    """Audit trail: who did what, when. Never clinical content."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    visit_id: Mapped[str | None] = mapped_column(String(40), index=True, nullable=True)
    type: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(Float, default=ts)
