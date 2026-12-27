"""Postgres-backed job queue: leases, idempotency per input, bounded retry, fenced commits."""
import asyncio
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.core import new_id, transaction
from app.db.models import Job, Visit, ts

log = logging.getLogger("scribe.jobs")

LEASE_S = 45.0  # renewed every 15 s while working, so a restart is noticed within a minute
MAX_ATTEMPTS = 3
BUSY_WAITS = [3, 5, 8, 12, 20, 30, 40]  # about two minutes of trying before asking the doctor
WORKERS = 12
IDLE_S = 1.5  # twelve of them look in turn, so new work still starts within a fraction of a second


class StaleJob(Exception):
    """Input changed or lease lost: discard the result."""


class Busy(Exception):
    """An outside service is refusing or not answering. Wait and try again; this is not our failure."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class PermanentError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def enqueue(db: Session, visit: Visit, input_key: str) -> Job:
    job = db.scalar(select(Job).where(Job.visit_id == visit.id, Job.input_key == input_key))
    if job is None:
        job = Job(id=new_id("job"), visit_id=visit.id, input_key=input_key)
        db.add(job)
    elif job.status == "failed":
        job.status, job.attempts, job.error_code, job.lease_until = "queued", 0, None, 0.0
    db.flush()
    return job


class Context:
    def __init__(self, job_id: str, owner: str):
        self.job_id = job_id
        self.owner = owner

    def step(self, name: str) -> None:
        """Record progress and renew the lease. Raises if another worker took over."""
        with transaction() as db:
            n = db.execute(
                update(Job)
                .where(Job.id == self.job_id, Job.lease_owner == self.owner)
                .values(step=name, lease_until=ts() + LEASE_S)
            ).rowcount
        if not n:
            raise StaleJob()

    def guard(self, db: Session) -> None:
        """Call inside the result transaction, before writing."""
        n = db.execute(
            update(Job)
            .where(Job.id == self.job_id, Job.lease_owner == self.owner, Job.status == "running")
            .values(lease_until=ts() + LEASE_S)
        ).rowcount
        if not n:
            raise StaleJob()


Handler = Callable[[Context, str], None]  # (ctx, visit_id)


def claim(owner: str) -> tuple[str, str] | None:
    with transaction() as db:
        candidates = db.scalars(
            select(Job)
            .where(Job.status.in_(("queued", "running")), Job.lease_until < ts())
            .order_by(Job.created_at)
            .limit(5)
        ).all()
        for job in candidates:
            won = db.execute(
                update(Job)
                .where(Job.id == job.id, Job.lease_until < ts(), Job.status.in_(("queued", "running")))
                .values(status="running", lease_owner=owner, lease_until=ts() + LEASE_S, attempts=Job.attempts + 1)
            ).rowcount
            if won:
                db.refresh(job)
                return job.id, job.visit_id
    return None


def _finish(job_id: str, owner: str, **values) -> bool:
    with transaction() as db:
        return bool(
            db.execute(
                update(Job).where(Job.id == job_id, Job.lease_owner == owner).values(**values)
            ).rowcount
        )


def _fail_visit(visit_id: str, code: str) -> None:
    with transaction() as db:
        visit = db.get(Visit, visit_id)
        if visit and visit.state == "working":
            visit.state, visit.error_code = "failed", code


@contextmanager
def _heartbeat(job_id: str, owner: str):
    """Keep the lease while a long model call (for example a GPU cold start) is in flight."""
    done = threading.Event()

    def beat():
        while not done.wait(LEASE_S / 3):
            try:
                _finish(job_id, owner, lease_until=ts() + LEASE_S)
            except Exception:  # noqa: BLE001 - a missed beat only risks a fenced retry
                log.warning("heartbeat failed job=%s", job_id)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def run_one(handler: Handler, owner: str) -> bool:
    claimed = claim(owner)
    if not claimed:
        return False
    job_id, visit_id = claimed
    ctx = Context(job_id, owner)
    with transaction() as db:
        attempts = db.get(Job, job_id).attempts
    try:
        if attempts > MAX_ATTEMPTS + len(BUSY_WAITS):
            raise PermanentError("RETRIES_EXHAUSTED")
        with _heartbeat(job_id, owner):
            handler(ctx, visit_id)
        _finish(job_id, owner, status="done", step="done", lease_until=0.0)
    except StaleJob:
        _finish(job_id, owner, status="stale", step="stale", lease_until=0.0)
    except Busy as exc:
        if attempts > len(BUSY_WAITS):
            if _finish(job_id, owner, status="failed", error_code=exc.code, lease_until=0.0):
                _fail_visit(visit_id, exc.code)
        else:
            _finish(job_id, owner, status="queued", step="busy", error_code=exc.code, lease_until=ts() + BUSY_WAITS[attempts - 1])
    except PermanentError as exc:
        if _finish(job_id, owner, status="failed", error_code=exc.code, lease_until=0.0):
            _fail_visit(visit_id, exc.code)
    except Exception as exc:
        code = type(exc).__name__[:60]
        log.exception("job failed attempt=%d", attempts)
        if attempts >= MAX_ATTEMPTS:
            if _finish(job_id, owner, status="failed", error_code=code, lease_until=0.0):
                _fail_visit(visit_id, code)
        else:  # back off, then retry the same pinned input
            _finish(job_id, owner, status="queued", error_code=code, lease_until=ts() + 2.0 * attempts)
    return True


async def worker_loop(handler: Handler, stop: asyncio.Event, concurrency: int = WORKERS) -> None:
    pool = ThreadPoolExecutor(concurrency, thread_name_prefix="visit")  # its own threads: audio saving never waits behind writing
    loop = asyncio.get_running_loop()

    async def worker(n: int):
        owner = new_id(f"w{n}")
        while not stop.is_set():
            try:
                busy = await loop.run_in_executor(pool, run_one, handler, owner)
            except Exception:
                log.exception("worker error")
                busy = False
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), IDLE_S)
                except TimeoutError:
                    pass

    await asyncio.gather(*(worker(i) for i in range(concurrency)))
    pool.shutdown(wait=False)
