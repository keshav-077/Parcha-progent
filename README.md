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

## Sign in and the tour

New visitors see a sign-in page: Google (if its key is set), email and password, or try it without an account. The first time, the tour (`frontend/src/Guide.tsx`) runs on the app itself: it puts a box around one element at a time and explains it with Scribe's voice. While it runs, `pretend` in `api.ts` answers with one saved, made-up visit, so nothing reaches the server or the AI services. `POST /v1/toured` remembers that it was seen.

`benchmarks/make_tour.py` prepares it: `talk` makes the acted conversation, `voice` records the lines in `frontend/src/tour-words.json` and compares each with its text, and `visit URL` runs the conversation through a running copy and saves what the app really wrote. Run `visit` again after changing the writing prompt or the page, and check that `ENGLISH` still matches the lines.

**Continue with Google.** In Google Cloud, create a web client with the return address `https://<your address>/v1/google/back`, publish the app under Audience, download the JSON, then run `infra/google.sh <file>` and `infra/deploy.sh`. Without it the button is not shown.

## Scribe's voice

With `SARVAM_API_KEY` set, one key does all three steps (`backend/app/providers/sarvam.py`): Saaras v4 hears, Sarvam 105B Conversations decides, Bulbul v4 Flash speaks. The model that decides gets text, and only when something besides "Hey Scribe" was said. If a step fails or the credit is used up, Gemini Live goes on with the words already heard (`providers/agent.py`), and Sarvam is left alone for a minute.

## How Scribe takes turns

`backend/app/api/talk.py` is one conversation. A pause is not the end: after 0.35 s of quiet the voice model is already asked, and while it decides, the quiet goes on being measured. What it wants to do is carried out after 0.9 s (start, finish), 1.2 s (changes) or 2.2 s (a medicine with no dose yet), and dropped if the doctor goes on speaking. Short answers ("All right", "Yes, doctor?") are kept in the browser (`frontend/public/voice`, made by `make_tour.py short`). The log has the time of every step (`scribe timing`), never what was said.

`benchmarks/turns.py make` records requests that trail off, `test` compares the old and new rule on them, and `live URL` holds real conversations with pauses.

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

**Anywhere:** one container and a Postgres database. Set `APP_SECRET`, `DATABASE_URL`, `GEMINI_API_KEY` and `GROQ_API_KEY`. Serve it over https, or browsers refuse the microphone.

**On AWS:** `infra/aws.yaml` describes the whole setup.

```
browser --https--> CloudFront --> load balancer --> app copy 1 | app copy 2   (ECS Fargate, two zones)
                                                           \__ PostgreSQL (RDS, private, encrypted, backed up)
Secrets Manager (keys)   ECR (scanned images)   CloudWatch (logs, alarms)
```

```bash
AWS_PROFILE=... AWS_REGION=ap-southeast-2 infra/deploy.sh     # build, push, deploy; prints the link
AWS_PROFILE=... AWS_REGION=ap-southeast-2 infra/destroy.sh    # removes all of it, visits included
```

- **Two copies are safe.** Work is leased from the database, a page asks any copy, and a copy that dies mid-visit costs nothing: the audio waits on the laptop and is sent again to the other one.
- **A bad release undoes itself** when its health check fails. More copies start when the processor is busy.
- **Closed by default.** The load balancer answers only our own CloudFront, the app only the balancer, the database only the app. The app itself has no AWS permissions.
- **For a real clinic, change three things:** a domain name, so that the step from CloudFront to the balancer is encrypted too; a standby database (`MultiAZ`) kept on deletion; and an address that receives the alarms.
