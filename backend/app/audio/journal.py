"""Authorized audio journal: idempotent frames, cutoff enforcement, assembly with explicit gaps."""
import hashlib
import io
import wave
from dataclasses import dataclass, field

import av
import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import SAMPLE_RATE, get_settings
from app.db.core import seal, unseal
from app.db.models import AudioFrame, Epoch, Visit, ts


class FrameRejected(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def get_epoch(db: Session, visit_id: str, epoch_no: int) -> Epoch | None:
    return db.scalar(select(Epoch).where(Epoch.visit_id == visit_id, Epoch.epoch_no == epoch_no))


def ingest_frame(db: Session, visit: Visit, header: dict, payload: bytes) -> None:
    """Accept a frame only if it is provably inside an authorized capture interval."""
    try:
        epoch_no = int(header["epoch"])
        grant = int(header["grant_version"])
        seq = int(header["seq"])
        start = int(header["start_sample"])
        count = int(header["sample_count"])
        checksum = str(header["checksum"])
    except (KeyError, TypeError, ValueError):
        raise FrameRejected("MALFORMED") from None
    if visit.consent_at is None:
        raise FrameRejected("NO_CONSENT")
    if visit.state not in ("recording", "paused"):
        raise FrameRejected("SESSION_CLOSED")
    if seq < 0 or start < 0 or not 0 < count <= SAMPLE_RATE or count * 2 != len(payload):
        raise FrameRejected("MALFORMED")
    if start + count > get_settings().max_visit_seconds * SAMPLE_RATE:
        raise FrameRejected("TOO_LONG")
    epoch = get_epoch(db, visit.id, epoch_no)
    if epoch is None or epoch.grant_version != grant:
        raise FrameRejected("STALE_GRANT")
    if epoch.sealed:
        # Only offline replay of samples captured before the recorded cutoff.
        if epoch.cutoff_sample is None or start + count > epoch.cutoff_sample:
            raise FrameRejected("AFTER_CUTOFF")
    else:
        if visit.state != "recording" or epoch_no != visit.current_epoch:
            raise FrameRejected("NOT_CAPTURING")
        if epoch.expires_at < ts():
            raise FrameRejected("GRANT_EXPIRED")
    if hashlib.sha256(payload).hexdigest() != checksum:
        raise FrameRejected("CHECKSUM")
    existing = db.scalar(
        select(AudioFrame.checksum).where(
            AudioFrame.visit_id == visit.id, AudioFrame.epoch_no == epoch_no, AudioFrame.seq == seq
        )
    )
    if existing is not None:
        if existing != checksum:
            raise FrameRejected("CONFLICT")
        return
    db.add(
        AudioFrame(
            visit_id=visit.id, epoch_no=epoch_no, seq=seq, start_sample=start,
            sample_count=count, checksum=checksum, data=seal(payload),
        )
    )
    db.flush()


def ack(db: Session, visit_id: str, epoch_no: int) -> dict:
    seqs = list(
        db.scalars(
            select(AudioFrame.seq)
            .where(AudioFrame.visit_id == visit_id, AudioFrame.epoch_no == epoch_no)
            .order_by(AudioFrame.seq)
        )
    )
    contiguous = -1
    for s in seqs:
        if s != contiguous + 1:
            break
        contiguous = s
    present = set(seqs)
    missing = [s for s in range(contiguous + 1, (seqs[-1] if seqs else -1) + 1) if s not in present][:200]
    return {"epoch": epoch_no, "highest_contiguous_seq": contiguous, "missing": missing}


def max_sample(db: Session, visit_id: str, epoch_no: int) -> int:
    return db.scalar(
        select(func.coalesce(func.max(AudioFrame.start_sample + AudioFrame.sample_count), 0)).where(
            AudioFrame.visit_id == visit_id, AudioFrame.epoch_no == epoch_no
        )
    )


def seal_epoch(db: Session, epoch: Epoch, cutoff: int | None) -> int:
    """Seal at `cutoff` (exclusive, epoch-local). Samples at or after it are destroyed.

    Idempotent, and a later call may only tighten the cutoff, never widen it.
    """
    stored = max_sample(db, epoch.visit_id, epoch.epoch_no)
    cutoff = stored if cutoff is None else max(0, cutoff)
    if epoch.sealed and epoch.cutoff_sample is not None:
        cutoff = min(cutoff, epoch.cutoff_sample)
    epoch.sealed = True
    epoch.cutoff_sample = cutoff
    where = (AudioFrame.visit_id == epoch.visit_id, AudioFrame.epoch_no == epoch.epoch_no)
    db.execute(delete(AudioFrame).where(*where, AudioFrame.start_sample >= cutoff))
    for frame in db.scalars(
        select(AudioFrame).where(*where, AudioFrame.start_sample + AudioFrame.sample_count > cutoff)
    ):
        keep = cutoff - frame.start_sample
        pcm = unseal(frame.data)[: keep * 2]
        frame.sample_count = keep
        frame.checksum = hashlib.sha256(pcm).hexdigest()
        frame.data = seal(pcm)
    db.flush()
    return cutoff


def silence(db: Session, visit_id: str, epoch_no: int, start: int, end: int) -> None:
    """Overwrite a stretch with silence, so times stay right and nothing counts as lost."""
    for frame in db.scalars(select(AudioFrame).where(AudioFrame.visit_id == visit_id, AudioFrame.epoch_no == epoch_no, AudioFrame.start_sample < end, AudioFrame.start_sample + AudioFrame.sample_count > start)):
        pcm = bytearray(unseal(frame.data))
        a, b = max(0, start - frame.start_sample) * 2, min(frame.sample_count, end - frame.start_sample) * 2
        pcm[a:b] = bytes(b - a)
        frame.checksum, frame.data = hashlib.sha256(bytes(pcm)).hexdigest(), seal(bytes(pcm))
    db.flush()


@dataclass
class Assembled:
    pcm: bytes = b""
    parts: list[tuple[float, float]] = field(default_factory=list)  # seconds of each recorded stretch
    lost_seconds: float = 0.0

    @property
    def seconds(self) -> float:
        return len(self.pcm) / 2 / SAMPLE_RATE


def assemble(db: Session, visit_id: str) -> Assembled:
    """Join permitted samples only. A pause leaves no trace in the audio; lost audio is counted, never filled."""
    out, buf, lost = Assembled(), bytearray(), 0
    for epoch in db.scalars(select(Epoch).where(Epoch.visit_id == visit_id).order_by(Epoch.epoch_no)):
        began, expected = len(buf), 0
        for frame in db.scalars(
            select(AudioFrame).where(AudioFrame.visit_id == visit_id, AudioFrame.epoch_no == epoch.epoch_no)
            .order_by(AudioFrame.start_sample, AudioFrame.seq)
        ):
            data = unseal(frame.data)
            if frame.start_sample > expected:
                lost += frame.start_sample - expected
            elif frame.start_sample < expected:
                data = data[(expected - frame.start_sample) * 2 :]
            buf += data
            expected = max(expected, frame.start_sample + frame.sample_count)
        captured = epoch.captured_samples or 0
        if epoch.cutoff_sample is not None and epoch.sealed and epoch.cutoff_sample > expected:
            captured = max(captured, epoch.cutoff_sample)
        lost += max(0, captured - expected)
        if len(buf) > began:
            out.parts.append((began / 2 / SAMPLE_RATE, len(buf) / 2 / SAMPLE_RATE))
    out.pcm, out.lost_seconds = bytes(buf), lost / SAMPLE_RATE
    return out


def store_pcm(db: Session, visit_id: str, epoch_no: int, pcm: bytes) -> None:
    for seq, offset in enumerate(range(0, len(pcm), SAMPLE_RATE * 2)):
        chunk = pcm[offset : offset + SAMPLE_RATE * 2]
        db.add(
            AudioFrame(
                visit_id=visit_id, epoch_no=epoch_no, seq=seq, start_sample=offset // 2,
                sample_count=len(chunk) // 2, checksum=hashlib.sha256(chunk).hexdigest(), data=seal(chunk),
            )
        )
    db.flush()


class DecodeError(Exception):
    pass


def decode_to_pcm(raw: bytes, max_seconds: int) -> bytes:
    """Decode any common audio container to 16 kHz mono PCM16."""
    chunks: list[np.ndarray] = []
    total = 0
    try:
        with av.open(io.BytesIO(raw), mode="r") as container:
            if not container.streams.audio:
                raise DecodeError("NO_AUDIO_STREAM")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                for out in resampler.resample(frame):
                    arr = out.to_ndarray().reshape(-1)
                    total += arr.size
                    if total > max_seconds * SAMPLE_RATE:
                        raise DecodeError("TOO_LONG")
                    chunks.append(arr)
            for out in resampler.resample(None):
                chunks.append(out.to_ndarray().reshape(-1))
    except DecodeError:
        raise
    except Exception as exc:  # PyAV raises many types for corrupt input
        raise DecodeError("UNREADABLE_AUDIO") from exc
    if not chunks:
        raise DecodeError("EMPTY_AUDIO")
    return np.concatenate(chunks).astype("<i2").tobytes()


def to_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def to_ogg(pcm: bytes) -> bytes:
    """Small upload for the speech service: a 20 minute visit is about 5 MB."""
    out = io.BytesIO()
    with av.open(out, mode="w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=SAMPLE_RATE, layout="mono")
        stream.bit_rate = 32_000
        samples = np.frombuffer(pcm, dtype="<i2")
        for at in range(0, len(samples), SAMPLE_RATE):
            frame = av.AudioFrame.from_ndarray(samples[None, at : at + SAMPLE_RATE], format="s16", layout="mono")
            frame.sample_rate, frame.pts = SAMPLE_RATE, at
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))
    return out.getvalue()
