"""Parcha: the API, the audio socket, the background worker and the built web app in one process."""
import asyncio
import csv
import gzip
import hashlib
import io
import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text

from app.api import auth, google, live, talk, visits
from app.api.visits import ApiError
from app.audio import journal
from app.config import SAMPLE_RATE, get_settings
from app.db.core import init_db, new_id, pack, transaction, unpack
from app.db.models import AudioFrame, Event, Patient, Tenant, Visit, ts
from app.jobs import runner
from app.providers import speech
from app.providers.llm import LLMError, get_llm
from app.rx import amend, fhir, formulary, render, work
from app.rx.schema import Rx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
for noisy in ("httpx", "websockets"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
STATIC = Path(__file__).resolve().parents[2] / "frontend" / "dist"
LANG = Literal["en", "hi", "te", "ta", "kn", "ml", "mr", "bn", "gu"]


def purge_audio() -> None:
    old = select(Visit.id).where(Visit.created_at < ts() - get_settings().audio_retention_hours * 3600)
    with transaction() as db:
        db.execute(delete(AudioFrame).where(AudioFrame.visit_id.in_(old)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings().validate_for_startup()
    init_db()
    stop = asyncio.Event()

    async def retention():
        while not stop.is_set():
            await asyncio.to_thread(purge_audio)
            try:
                await asyncio.wait_for(stop.wait(), 1800)
            except TimeoutError:
                pass

    tasks = []
    if getattr(app.state, "run_workers", True):
        tasks = [asyncio.create_task(runner.worker_loop(work.process, stop)), asyncio.create_task(retention())]
    yield
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Parcha", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(request: Request, call_next):
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > get_settings().max_upload_bytes + 100_000:
        return JSONResponse({"code": "TOO_LARGE", "message": "That file is too large (limit 40 MB)."}, 413)
    response = await call_next(request)
    response.headers.update({
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
        "Content-Security-Policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' ws: wss:; media-src 'self' blob:; worker-src 'self' blob:; "
                                   "style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
    })
    if get_settings().is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/v1/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ApiError)
async def api_error(_: Request, exc: ApiError):
    return JSONResponse({"code": exc.code, "message": exc.message, **exc.extra}, exc.status)


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException):
    return JSONResponse(exc.detail if isinstance(exc.detail, dict) else {"code": "ERROR", "message": str(exc.detail)}, exc.status_code)


Clinic = Depends(auth.tenant)


class Profile(BaseModel):
    doctor: str = Field("", max_length=80)
    degree: str = Field("", max_length=120)
    reg_no: str = Field("", max_length=60)
    clinic: str = Field("", max_length=120)
    address: str = Field("", max_length=200)
    phone: str = Field("", max_length=40)
    hours: str = Field("", max_length=100)
    capitals: bool = True
    print_patient_copy: bool = True


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class SignUp(Login):
    name: str = Field(min_length=1, max_length=80)


class PatientIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    age: float | None = Field(None, ge=0, le=125)
    sex: Literal["M", "F", "O", ""] = ""
    phone: str = Field("", max_length=20)
    no_recording: bool = False


class VisitIn(BaseModel):
    patient_id: str


class PauseIn(BaseModel):
    epoch: int = Field(ge=0)
    cutoff_sample: int | None = Field(None, ge=0)


class FinishIn(BaseModel):
    final_sample: int | None = Field(None, ge=0)
    captured: dict[str, int] = Field(default_factory=dict, max_length=200)


class ForgetIn(BaseModel):
    seconds: int = Field(60, ge=5, le=600)


class AsideIn(BaseModel):
    epoch: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class SplitIn(BaseModel):
    use: Literal["first", "second", "all", "move"]


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=30_000)


class PageIn(BaseModel):
    version: int
    rx: Rx
    ok: list[str] = Field(default_factory=list, max_length=200)
    seen: list[str] | None = Field(None, max_length=200)


class SignIn(BaseModel):
    version: int
    told: list[str] = Field(default_factory=list, max_length=200)


# ---- clinic ---------------------------------------------------------------------------------


@app.get("/healthz")
def healthz():
    with transaction() as db:
        db.execute(text("select 1"))
    s = get_settings()
    return {"ok": True, "speech": bool(s.gemini_api_key), "writer": bool(s.gemini_api_key or s.groq_api_key)}


@app.post("/v1/open")
def open_clinic(request: Request, response: Response):
    """First visit: a private, empty clinic. No form to fill before trying it."""
    if request.headers.get(auth.CSRF) != "1":
        raise ApiError(403, "CSRF", "Reload the page and try again.")
    tenant = auth.read(request.cookies.get(auth.COOKIE))
    if not tenant:
        auth.limit("open:" + (request.client.host if request.client else "?"), 40, 3600)
        tenant = auth.create(response)
    return me(tenant)


@app.get("/v1/me")
def me(clinic: str = Clinic):
    with transaction() as db:
        profile = unpack(db.get(Tenant, clinic).profile)
        # A clinic that already has visits does not need the tour.
        toured = bool(db.scalar(select(Event.id).where(Event.tenant_id == clinic, Event.type == "toured").limit(1)) or db.scalar(select(Visit.id).where(Visit.tenant_id == clinic).limit(1)))
    # `id` names this clinic inside one browser (whose voiceprint is it?) and opens nothing.
    return {"id": hashlib.sha256(f"browser:{clinic}".encode()).hexdigest()[:16], "toured": toured, "profile": Profile(**profile).model_dump(), "email": auth.email_of(clinic), "languages": render.LANGUAGES}


@app.put("/v1/me")
def save_profile(body: Profile, clinic: str = Clinic):
    with transaction() as db:
        db.get(Tenant, clinic).profile = pack(body.model_dump())
    return me(clinic)


@app.post("/v1/account")
def account(body: Login, clinic: str = Clinic):
    auth.claim(clinic, body.email, body.password)
    return me(clinic)


@app.post("/v1/signup")
def signup(body: SignUp, request: Request, response: Response):
    if request.headers.get(auth.CSRF) != "1":
        raise ApiError(403, "CSRF", "Reload the page and try again.")
    auth.limit("open:" + (request.client.host if request.client else "?"), 40, 3600)
    name = " ".join(body.name.split())
    if not name:
        raise ApiError(400, "NAME", "Please enter your name.")
    tenant = new_id("clinic")
    auth.claim(tenant, body.email, body.password, Tenant(id=tenant, profile=pack(Profile(doctor=name).model_dump())))
    auth.write(response, tenant)
    return me(tenant)


app.include_router(google.router)


@app.post("/v1/toured")
def toured(clinic: str = Clinic):
    """The tour for new users was finished or skipped: do not start it by itself again, on any device."""
    with transaction() as db:
        if not db.scalar(select(Event.id).where(Event.tenant_id == clinic, Event.type == "toured").limit(1)):
            db.add(Event(tenant_id=clinic, type="toured"))
    return {"ok": True}


@app.post("/v1/login")
def login(body: Login, request: Request, response: Response):
    if request.headers.get(auth.CSRF) != "1":
        raise ApiError(403, "CSRF", "Reload the page and try again.")
    tenant = auth.login(body.email, body.password)
    auth.write(response, tenant)
    return me(tenant)


@app.post("/v1/logout")
def logout(response: Response, clinic: str = Clinic):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/v1/medicines")
def medicines(clinic: str = Clinic):
    return formulary.suggestions()


# ---- patients and the day's list ------------------------------------------------------------


@app.get("/v1/patients")
def find_patients(q: str = "", clinic: str = Clinic):
    with transaction() as db:
        return visits.patients(db, clinic, q[:80])


@app.post("/v1/patients")
def add_patient(body: PatientIn, clinic: str = Clinic):
    """Adds the patient and puts them in today's list in one step."""
    with transaction() as db:
        patient = Patient(id=new_id("p"), tenant_id=clinic, data=pack(body.model_dump() | {"name": " ".join(body.name.split())}))
        db.add(patient)
        db.flush()
        return visits.view(db, visits.new_visit(db, clinic, patient.id))


@app.put("/v1/patients/{patient_id}")
def edit_patient(patient_id: str, body: PatientIn, clinic: str = Clinic):
    with transaction() as db:
        visits.patient_of(db, clinic, patient_id).data = pack(body.model_dump())
    return {"ok": True}


@app.get("/v1/day")
def day(date: str = "", clinic: str = Clinic):
    with transaction() as db:
        chosen = date or visits.today()
        rows = [visits.row(db, v) for v in db.scalars(select(Visit).where(Visit.tenant_id == clinic, Visit.day == chosen).order_by(Visit.token))]
    waits = sorted(r["ready_at"] - r["finished_at"] for r in rows if r["ready_at"] and r["finished_at"])
    return {"date": chosen, "visits": rows, "typical_seconds": round(waits[len(waits) // 2], 1) if waits else None}


@app.get("/v1/day.csv")
def register(date: str = "", clinic: str = Clinic):
    """The OPD register: signed visits only."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Token", "Name", "Age", "Sex", "Phone", "Complaints", "Diagnosis", "Medicines", "Tests", "Follow-up"])
    chosen = date or visits.today()

    def safe(v) -> str:  # a cell starting with = + - @ would run as a formula in Excel
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in "=+-@" else v

    with transaction() as db:
        for v in db.scalars(select(Visit).where(Visit.tenant_id == clinic, Visit.day == chosen, Visit.state == "signed").order_by(Visit.token)):
            rx, p = Rx.model_validate(visits.signed(db, v)[1]["rx"]), visits.row(db, v)["patient"]
            meds = "; ".join(" ".join(x for x in (m.name, m.strength, m.pattern or m.frequency, m.duration) if x) for m in rx.medicines)
            writer.writerow([safe(c) for c in (v.token, p["name"], p.get("age"), p.get("sex"), p.get("phone"), "; ".join(i.text for i in rx.complaints if not i.quiet),
                                              "; ".join(i.text for i in rx.diagnosis), meds, "; ".join(i.text for i in rx.tests), rx.follow_up.text)])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="opd-{chosen}.csv"'})


@app.post("/v1/visits")
def add_visit(body: VisitIn, clinic: str = Clinic):
    with transaction() as db:
        return visits.view(db, visits.new_visit(db, clinic, body.patient_id))


# ---- one visit ------------------------------------------------------------------------------


def act(clinic: str, visit_id: str, fn, *args) -> dict:
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id, lock=True)
        extra = fn(db, visit, *args)
        db.flush()
        return visits.view(db, visit) | (extra if isinstance(extra, dict) else {})


@app.get("/v1/visits/{visit_id}")
def get_visit(visit_id: str, clinic: str = Clinic):
    with transaction() as db:
        return visits.view(db, visits.load(db, clinic, visit_id))


@app.delete("/v1/visits/{visit_id}")
def remove(visit_id: str, clinic: str = Clinic):
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id, lock=True)
        visits.remove(db, visit)
    return {"ok": True}


@app.post("/v1/visits/{visit_id}/start")
def start(visit_id: str, clinic: str = Clinic):
    return act(clinic, visit_id, lambda db, v: {"grant": visits.start(db, v)})


@app.post("/v1/visits/{visit_id}/pause")
def pause(visit_id: str, body: PauseIn, clinic: str = Clinic):
    return act(clinic, visit_id, lambda db, v: {"cutoff": visits.pause(db, v, body.epoch, body.cutoff_sample, "button")})


@app.post("/v1/visits/{visit_id}/forget")
def forget(visit_id: str, body: ForgetIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.forget, body.seconds)


@app.post("/v1/visits/{visit_id}/finish")
def finish(visit_id: str, body: FinishIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.finish, body.final_sample, body.captured)


@app.post("/v1/visits/{visit_id}/ahead")
def ahead(visit_id: str, clinic: str = Clinic):
    """The page so far, while they are still talking. Shown as a preview; finishing uses it if nothing was said since."""
    auth.limit("ahead:" + clinic, 20, 600)
    with transaction() as db:
        visits.load(db, clinic, visit_id)
    try:
        return {"ahead": work.look_ahead(visit_id)}
    except (LLMError, speech.SpeechUnavailable):
        return {"ahead": None}


@app.post("/v1/visits/{visit_id}/aside")
def aside(visit_id: str, body: AsideIn, clinic: str = Clinic):
    """What the doctor said to Scribe during the visit is not part of the visit: that stretch becomes silence."""
    return act(clinic, visit_id, visits.aside, body.epoch, body.start, body.end)


@app.post("/v1/visits/{visit_id}/split")
def split(visit_id: str, body: SplitIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.split, body.use)


@app.post("/v1/visits/{visit_id}/retry")
def retry(visit_id: str, clinic: str = Clinic):
    def fn(db, v):
        if v.state != "failed":
            raise ApiError(409, "STATE", "There is nothing to retry.")
        heard = visits.latest(db, v.id, "heard")
        said = unpack(heard.payload) if heard else None
        visits.process(db, v)
        if said and said.get("lines"):  # the words are already known: only write the prescription again
            visits.add_revision(db, v.id, "heard", said | {"run": v.run_no})

    return act(clinic, visit_id, fn)


@app.post("/v1/visits/{visit_id}/by-hand")
def by_hand(visit_id: str, clinic: str = Clinic):
    return act(clinic, visit_id, visits.by_hand)


def _decode(file: UploadFile, seconds: int) -> bytes:
    raw = file.file.read(get_settings().max_upload_bytes + 1)
    if len(raw) > get_settings().max_upload_bytes:
        raise ApiError(413, "TOO_LARGE", "That file is too large (limit 40 MB).")
    try:
        return journal.decode_to_pcm(raw, seconds)
    except journal.DecodeError as exc:
        message = "That recording is too long." if str(exc) == "TOO_LONG" else "That file could not be read as audio."
        raise ApiError(400, str(exc), message) from None


@app.post("/v1/visits/{visit_id}/upload")
def upload(visit_id: str, file: UploadFile = File(...), clinic: str = Clinic):  # noqa: B008
    with transaction() as db:
        visits._fresh(visits.load(db, clinic, visit_id))
    return act(clinic, visit_id, visits.upload, _decode(file, get_settings().max_visit_seconds))


@app.post("/v1/visits/{visit_id}/text")
def typed(visit_id: str, body: TextIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.typed, body.text)


@app.put("/v1/visits/{visit_id}/rx")
def save(visit_id: str, body: PageIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.save, body.version, body.rx, body.ok, body.seen)


def _amend(clinic: str, visit_id: str, instruction: str) -> dict:
    auth.limit("amend:" + clinic, 30, 60)
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id)
        if visit.state != "ready":
            raise ApiError(409, "STATE", "Open the prescription for editing first.")
        page, version = unpack(visit.page), visit.version
    try:
        rx, done, question = amend.apply(get_llm("extract"), Rx.model_validate(page["rx"]), instruction[:2000])
    except LLMError:
        raise ApiError(503, "BUSY", "The writing service did not answer. Change it by hand, or try again.") from None
    if done:
        view = act(clinic, visit_id, visits.save, version, rx, page["ok"])
    else:
        with transaction() as db:
            view = visits.view(db, visits.load(db, clinic, visit_id))
    return view | {"heard": instruction, "changed": done, "question": question}


@app.post("/v1/visits/{visit_id}/say")
def say(visit_id: str, body: TextIn, clinic: str = Clinic):
    return _amend(clinic, visit_id, body.text)


@app.post("/v1/visits/{visit_id}/say-audio")
def say_audio(visit_id: str, file: UploadFile = File(...), clinic: str = Clinic):  # noqa: B008
    with transaction() as db:
        visits._willing(db, visits.load(db, clinic, visit_id))
    pcm = _decode(file, 120)
    try:
        lines, _ = speech.transcribe(pcm, [])
    except speech.SpeechUnavailable:
        raise ApiError(503, "BUSY", "The speech service did not answer. Type the change instead.") from None
    if not lines:
        raise ApiError(400, "NO_SPEECH", "Nothing was heard. Try once more.")
    return _amend(clinic, visit_id, " ".join(x.text for x in lines))


@app.post("/v1/visits/{visit_id}/repeat-last")
def repeat_last(visit_id: str, clinic: str = Clinic):
    return act(clinic, visit_id, visits.repeat_last)


@app.post("/v1/visits/{visit_id}/sign")
def sign(visit_id: str, body: SignIn, clinic: str = Clinic):
    return act(clinic, visit_id, visits.sign, body.version, body.told)


@app.post("/v1/visits/{visit_id}/reopen")
def reopen(visit_id: str, clinic: str = Clinic):
    return act(clinic, visit_id, visits.reopen)


@app.get("/v1/visits/{visit_id}/copy")
def patient_copy(visit_id: str, lang: LANG = "en", clinic: str = Clinic):
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id)
        rev, data = visits.signed(db, visit)
        patient, key = visits.row(db, visit)["patient"], f"copy-{lang}"
        cached = visits.latest(db, visit.id, key)
        if cached and unpack(cached.payload)["of"] == rev.id:
            return unpack(cached.payload)["copy"]
    copy = render.patient_copy(Rx.model_validate(data["rx"]), lang, get_llm("extract"), get_llm("audit"), get_llm("extract"))
    copy["message"] = render.as_text(copy, patient["name"], data["clinic"])
    if copy["translated"]:
        with transaction() as db:
            visits.add_revision(db, visit_id, key, {"of": rev.id, "copy": copy})
    return copy


@app.get("/v1/visits/{visit_id}/note")
def note(visit_id: str, clinic: str = Clinic):
    with transaction() as db:
        return {"text": render.soap(Rx.model_validate(visits.signed(db, visits.load(db, clinic, visit_id))[1]["rx"]))}


@app.get("/v1/visits/{visit_id}/fhir")
def as_fhir(visit_id: str, clinic: str = Clinic):
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id)
        _, data = visits.signed(db, visit)
        body = fhir.bundle(Rx.model_validate(data["rx"]), visits.row(db, visit)["patient"], data["clinic"], visit.id, data["signed_at"])
    return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="{visit_id}.fhir.json"'}, media_type="application/fhir+json")


@app.get("/v1/visits/{visit_id}/audio")
def audio_clip(visit_id: str, start: float, end: float, clinic: str = Clinic):
    if not 0 <= start < end or end - start > 60:
        raise ApiError(400, "RANGE", "That part cannot be played.")
    with transaction() as db:
        visit = visits.load(db, clinic, visit_id)
        pcm = journal.assemble(db, visit.id).pcm[int(start * SAMPLE_RATE) * 2 : int(end * SAMPLE_RATE) * 2]
        visits.log(db, visit, "audio.played")
    if not pcm:
        raise ApiError(404, "NO_AUDIO", "The recording has been deleted.")
    return Response(journal.to_wav(pcm), media_type="audio/wav")


@app.websocket("/v1/assistant")
async def assistant_stream(ws: WebSocket):
    await talk.scribe(ws)


@app.websocket("/v1/visits/{visit_id}/audio-stream")
async def audio_stream(ws: WebSocket, visit_id: str):
    await live.audio(ws, visit_id)


if STATIC.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @lru_cache(maxsize=8)
    def squeezed(file: Path, changed: float) -> bytes:
        return gzip.compress(file.read_bytes(), 6)

    @app.get("/wake/{name}")
    @app.get("/voice-id/{name}")
    def on_device(name: str, request: Request):
        """What runs on the device and is kept by the browser: the wake word (18 MB, sent at a third of that) and the voice comparison (43 MB, sent as 32)."""
        file = (STATIC / request.url.path.split("/")[1] / name).resolve()
        if not file.is_file() or not file.is_relative_to(STATIC):
            return JSONResponse({"code": "NOT_FOUND", "message": "Not found."}, 404)
        kind = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".txt": "text/plain"}.get(file.suffix, "application/octet-stream")
        # Scripts are asked for again each time, so an update never meets an old half. The two large files keep for a week.
        kept = {"Cache-Control": "no-cache" if file.suffix in (".js", ".mjs") else "public, max-age=604800", "Vary": "Accept-Encoding"}
        if "gzip" in request.headers.get("accept-encoding", "") and file.suffix != ".onnx":  # numbers do not get smaller
            return Response(squeezed(file, file.stat().st_mtime), media_type=kind, headers=kept | {"Content-Encoding": "gzip"})
        return FileResponse(file, media_type=kind, headers=kept)

    @app.get("/{path:path}")
    def web(path: str):
        if path.startswith("v1/"):
            return JSONResponse({"code": "NOT_FOUND", "message": "Not found."}, 404)
        file = (STATIC / path).resolve()
        if path and file.is_file() and file.is_relative_to(STATIC):
            return FileResponse(file)
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
