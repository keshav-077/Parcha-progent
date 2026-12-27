# Parcha

Parcha listens to an OPD consultation and writes the prescription. The doctor talks normally, in any mix of Indian languages and English, says "Hey Scribe, finish", checks what is highlighted, and signs. The patient leaves with a prescription and a copy in their own language.

What it assumes and what it leaves out: [ASSUMPTIONS.md](ASSUMPTIONS.md).

## Why it is built this way

| What is known about Indian OPDs | What Parcha does |
|---|---|
| Consultations of 2 to 3 minutes ([Delhi audit, 2.8 min](https://pmc.ncbi.nlm.nih.gov/articles/PMC6432812/)) | One tap in the morning, then talk to Scribe: "start", "we are done", "make Dolo three times a day", "sign it". Everything also has a button |
| In that audit, duration was missing in 27.5% and dosing errors were found in 26.7% | Missing strength, timing or duration is highlighted, with one-tap answers |
| Only 51.7% of patients could repeat their dosage | A patient copy in nine languages, printed or on WhatsApp |
| The doctor's registration number was on 3.3% of prescriptions | A letterhead filled in once |
| The [NMC advises](https://medicaldialogues.in/health-news/nmc/how-to-write-a-prescription-check-out-nmcs-prescription-guidelines-for-doctors-115831) generic names, typed, in capitals | Generic name first, in capitals, with the spoken brand beside it |

## How a visit flows

```
"Hey Scribe" -> recognised on this computer (sherpa-onnx in the browser)
       -> a live voice model (Gemini Live) understands and answers aloud; it can only ask for listed actions
       -> code checks each one (state, was it really said, read back before signing) -> the page does what its button does
microphone -> saved frame by frame (encrypted) -> live words on screen (Gemini Live)
Finish -> full transcription with speakers and times (Gemini; Groq Whisper if it is down)
       -> one call turns the conversation into prescription items, each citing the lines it came from
       -> fixed rules tidy units and times, match medicine names across scripts, and run safety checks
       -> the doctor sees the page; name, age and sex that were spoken are filled in
       -> coverage check: a second model lists every fact without seeing the draft, rules find what the page lacks,
          the model writes only that, and rules let in only what the lines support
A pause in the talk -> the page so far is written and shown early; Finish uses it if nothing was said since
Sign   -> locked, numbered revision -> print, WhatsApp, clinical note, FHIR R4
```

`backend/app/rx` holds the clinical logic (`cover.py` is the coverage check, `person.py` the patient's details), `audio/assistant.py` what Scribe may do, `audio` the recording journal, `providers` the speech and writing services, `api` the visits and logins. `frontend/src` is the web app.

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
uv run python benchmarks/edges.py               # edge cases from the design documents; --new for the held-out ones
uv run python benchmarks/coverage.py --audio    # how many spoken facts reach the page, on six public role-played visits
uv run python benchmarks/assistant.py           # 42 requests to Scribe in English, Telugu and Hindi, with ones it must refuse
uv run python benchmarks/privacy.py             # spoken privacy requests, and ordinary visits that must not stop
uv run python benchmarks/live_check.py URL        # the whole app, on any running copy; deletes what it creates
```

## Credits

Wake word: [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0), see `frontend/public/wake/NOTICE.txt`. Coverage test: transcripts and audio by Fareez et al. (CC0) and PriMock57 (CC BY 4.0), not included here.

## Host it

One container and a Postgres database. Set `APP_SECRET`, `DATABASE_URL`, `GEMINI_API_KEY` and `GROQ_API_KEY`, and run a single instance: the worker and the login limiter live in the same process.
