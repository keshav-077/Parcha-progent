# Parcha

Parcha listens to an OPD consultation and writes the prescription. The doctor talks normally, in any mix of Indian languages and English, presses Finish, checks what is highlighted, and signs. The patient leaves with a prescription and a copy in their own language.

What it assumes and what it leaves out: [ASSUMPTIONS.md](ASSUMPTIONS.md).

## Why it is built this way

| What is known about Indian OPDs | What Parcha does |
|---|---|
| Consultations of 2 to 3 minutes ([Delhi audit, 2.8 min](https://pmc.ncbi.nlm.nih.gov/articles/PMC6432812/)) | One press to start, one to finish |
| In that audit, duration was missing in 27.5% and dosing errors were found in 26.7% | Missing strength, timing or duration is highlighted, with one-tap answers |
| Only 51.7% of patients could repeat their dosage | A patient copy in nine languages, printed or on WhatsApp |
| The doctor's registration number was on 3.3% of prescriptions | A letterhead filled in once |
| The [NMC advises](https://medicaldialogues.in/health-news/nmc/how-to-write-a-prescription-check-out-nmcs-prescription-guidelines-for-doctors-115831) generic names, typed, in capitals | Generic name first, in capitals, with the spoken brand beside it |

## How a visit flows

```
microphone -> saved frame by frame (encrypted) -> live words on screen (Gemini Live)
Finish -> full transcription with speakers and times (Gemini; Groq Whisper if it is down)
       -> one call turns the conversation into prescription items, each citing the lines it came from
       -> fixed rules tidy units and times, match medicine names across scripts, and run safety checks
       -> the doctor sees the page, while a second model from another maker compares it with the conversation
Sign   -> locked, numbered revision -> print, WhatsApp, clinical note, FHIR R4
```

`backend/app/rx` holds the clinical logic, `audio` the recording journal, `providers` the speech and writing services, `api` the visits and logins. `frontend/src` is the web app.

## Run it

Python 3.12 through [uv](https://docs.astral.sh/uv/), Node 22, and a `.env` made from `.env.example`.

```bash
uv sync
cd frontend && npm ci && npm run build && cd ..
uv run uvicorn app.main:app --app-dir backend --port 8010
```

## Test it

```bash
uv run pytest                                  # stand-in models, no network
uv run python benchmarks/make_audio.py         # makes the invented recordings (needs a Gemini key)
uv run python benchmarks/evaluate.py           # real models on eight recordings; add --noise 8 for a noisy clinic
uv run python benchmarks/hostile.py            # real models on fourteen awkward visits
uv run python benchmarks/privacy.py             # spoken privacy requests, and ordinary visits that must not stop
uv run python benchmarks/live_check.py URL        # the whole app, on any running copy; deletes what it creates
```

## Host it

One container and a Postgres database. Set `APP_SECRET`, `DATABASE_URL`, `GEMINI_API_KEY` and `GROQ_API_KEY`, and run a single instance: the worker and the login limiter live in the same process.
