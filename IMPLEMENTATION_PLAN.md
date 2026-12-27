> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe: architecture review and master plan

**Verdict: the design is sound and the full P0 scope looks buildable before the deadline.** It is now 23:39 IST on 26 December, so you have about 24 hours. I estimate about 10 hours of my time, mostly builds, model runs and fixes, plus about 2.5 hours of yours. The latest safe start is about 10:00 tomorrow.

The main risks are outside the code:
1. **Telugu speech accuracy** with the approved primary model.
2. **No GPU host exists yet.**
3. **Free LLM quotas** may support only a handful of visits a day.
4. **Evaluators testing alone** have no way in except a live microphone.

Nothing has been built, installed or changed.

---

## A. Repository assessment

**Coverage.** I read all eight listed documents start to finish, plus the agent instruction and MCP config files. The external facts below come from provider pages, some read only in the relevant sections.

**Missing from the repository:**
- The `opd-speech/` prototype and its tests, which `memory.md` §2 lists as present.
- The `references/` folder. The two specs sit at the repository root instead.
- Any code, tests, dependency manifests or git history.

| Category | Status |
|---|---|
| Documented and approved | PRD v1.1, rules S01–S39, decisions D01–D18 |
| Implemented | Nothing here |
| Tested | Nothing here. The ten historical prototype tests can't be verified |
| Unverified | All accuracy, latency, threshold, hardware and quota assumptions |

**This machine:** Ryzen 5 5600H, 16 GB RAM (about 2.5 GB free), no NVIDIA GPU.
**Accounts:** GitHub works. AWS has expired, Hugging Face and Railway are signed out, and Google Cloud billing is off. I found no LLM keys in the environment.

### Critical findings

"Before build" means it must be settled before implementation starts.

| # | Severity | Finding and source | Impact | Resolution | Before build |
|---|---|---|---|---|---|
| F1 | Critical | Whisper Large-v3 is the primary ASR (D02), but its published Telugu WER is 39%, 80% and 95% on three datasets; Hindi is 17%, 35% and 45% | Telugu visits could produce wrong notes that look fluent | Benchmark first, then choose the best model **per language** instead of one global winner | Yes |
| F2 | Critical | "Local" ASR (PRD §2.1) conflicts with a hosted app; no GPU is available | Nothing to submit | Read "local" as "open weights in our own containers, no speech API" | Yes |
| F3 | Critical | Free LLM limits vs 5–8+ calls per visit (Clinical §12.1). Groq lists 100 requests and 200K tokens/day per model; OpenRouter gives 50 requests/day | My estimate is 25–35K tokens per visit, so about 6–8 visits/day on either | Decision 2 below | Yes |
| F4 | High | No upload or typed-transcript path in the architecture §6 API | An evaluator alone can't stage a multi-speaker visit | Add both, with the same consent and isolation rules | Yes |
| F5 | High | Output is SOAP only (PRD R12); Indian OPD paperwork is usually a prescription-style slip | Weakens the "keep using it after day one" case | Print an OPD slip from the **same approved facts**, only as the doctor stated them | Yes |
| F6 | High | IndicConformer's model card documents no word timestamps (Speech §6.3) | Its words can't be assigned to speakers | Align against its own CTC output. If that fails validation, diarize first and transcribe each speaker segment | Yes |
| F7 | High | No flag for text produced where nobody spoke (Speech §11.1) | Whisper can invent text in silence | Add `POSSIBLE_HALLUCINATION`; exclude that text from facts until reviewed | No |
| F8 | High | Voice pause has no retroactive cutoff (Speech §4.6) | Speech between the command and its detection is kept | Cut off at the end of the spoken command; delete later frames and text | Yes |
| F9 | High | No model for concurrent evaluators | They would see each other's queues | Give each visitor a private demo tenant | Yes |
| F10 | High | "Acknowledge" vs "block" at approval is undefined (S28, S30) | Either unsafe sign-off or stuck users | Use the table in section E | Yes |
| F11 | High | Real evaluators' voices, plus free Gemini terms that allow product-improvement use and human review | Privacy problem | Role-play attestation and clear notice before recording | Yes |
| F12 | Medium | Boundary stop on "plausible" cues (PRD §4.6) | False stops lose real consultation | Require a closing/arrival phrase plus a second signal; one-click resolution | No |
| F13 | Medium | IndicConformer needs pinned ONNX packages and remote code; Whisper and pyannote need different CUDA stacks | Dependency conflicts | One container image per model; pin and read the remote code | Yes |
| F14 | Medium | A 30–50 recording set (Speech §15.1) isn't achievable by tomorrow | Weak statistics | Small set, reported as a smoke test with raw counts | No |
| F15 | Low | Redis and Next.js add moving parts | More to break | Postgres job table and a Vite React app; D11 allows this | Yes |

### Contradictions between documents

| Conflict | Resolution |
|---|---|
| `phases.md` says no fixed deadline | The assignment deadline wins |
| Roles are P1 in Speech F11, P0 in PRD R08 | P0 |
| Speech §10.1 has seven roles, PRD R08 has six | Use the PRD's six; nurse and other clinician map to STAFF |
| `PAUSED`/`CREATED` vs `PRIVACY_PAUSED`/`IDLE` | Architecture names, plus the missing `MANUAL_ONLY` state |
| `ledger_status` vs `eligibility`; `revision_id` vs `transcript_revision_id` | `eligibility` and `transcript_revision_id` |
| Speech §10.4 describes fine-tuning; §14.1 and §14.4 mention hosted ASR | Superseded by S02 and v1.2 |
| Milliseconds vs sample offsets | Store integer samples; derive milliseconds |

---

## B. Requirements traceability

Acceptance criteria are those in PRD §5, plus the gates in section F.

| Requirement | Rules | Tasks | Module | Verified by |
|---|---|---|---|---|
| R01 identity, consent, manual mode | S05–S07, S15 | T08, T09, T21 | `sessions` | State and authorization tests |
| R02 next-patient handoff | S08, S09 | T09, T12 | `sessions`, `jobs` | Concurrent A/B test |
| R03 capture, spool, gaps | S16, S38 | T10, T11 | `audio`, web capture | Drop, duplicate, crash tests |
| R04 privacy | S10–S14 | T09, T11, T13 | `sessions`, web capture | Byte-level cutoff tests |
| R05 boundary | S08 | T13 | `sessions/boundary` | Labelled scenarios |
| R06, R19 multilingual ASR | S17, S20a, S39 | T03, T06, T13, T14 | `asr`, `providers` | Paired benchmark |
| R07 diarization | S18 | T14 | `diarization`, `alignment` | 1–5+ speaker clips |
| R08 roles | S18 | T15, T22 | `roles` | Abstention and override tests |
| R09 quality and retry | S19 | T15 | `quality` | Critical-token fixtures |
| R10 context isolation | S21, S22 | T16 | `context` | Interruption scenarios |
| R11 fact ledger | S23–S25 | T17 | `facts` | Qualifier fixtures |
| R12 SOAP | S25, S26 | T18 | `note` | Unsupported-claim tests |
| R13 CDR | S26, S27 | T19, T20 | `cdr` | Omission and ablation tests |
| R14 verification | S28, S29 | T20 | `verification` | Mutation tests |
| R15 review, approval, export | S30–S33 | T22, T23 | `review`, `export` | Stale and duplicate tests |
| R16 access and deletion | S34–S37 | T08, T25 | `auth` | Guessed-ID and log-scan tests |
| R17 background jobs | S06, S38 | T12 | `jobs` | Kill and retry tests |
| R18 keyboard, print, copy | – | T22, T23 | web | Browser tests |
| R20 | – | Deferred, as documented | – | – |

---

## C. Implementation strategy

**Order:** prove the risky externals, then sessions and capture, speech, clinical, review, hardening.
**Critical path:** T01 → T03 → T06 → T14 → T16 → T17 → T18 → T22 → T26 → T28.
**Independent work:** T04, T05 and T08 don't need the GPU. T21 needs only the contracts.

| Gate | Must be true | Time after start |
|---|---|---|
| G1 risk verdict | Hosted URL turns uploaded audio into text; ASR route chosen from data; LLM quota confirmed | 2.6 h |
| G2 capture | Live mic, privacy and handoff pass deterministic tests | 4 h |
| G3 **first real end-to-end version** | Hosted visit becomes a traceable draft note | 6.75 h |
| G4 feature complete | Review, approval, slip and evaluator flow work | 8 h |
| G5 release | All blockers in section F are clear | 10 h |

---

## D. Engineering tasks

**These apply to every task:**
- Code goes at this repository's root as `backend/app/…`, `frontend/`, `inference/`, `benchmarks/`. Existing docs stay in place.
- Inputs are immutable and pinned to tenant, session and revision. Outputs are typed.
- Failures return a typed status, never fake success.
- Done means the listed check passes, no earlier test breaks, and `memory.md` records the actual result.
- Estimates are my own time, including runs and fixes.

### Stage 1: prove the risks

**T01 Accounts and secrets** (you, 30–45 min)
- Do: create or sign in to Modal, Railway, Hugging Face, Gemini, Groq and OpenRouter. Accept the pyannote Community-1 and IndicConformer terms.
- Failure: a missing Modal or Hugging Face account blocks T03.
- Done: a script confirms each key works without printing it.

**T02 Scaffold and contracts** (10 min; needs approval)
- Refs: Architecture §5, §8. Files: `schemas/`, `config/`, `.env.example`, lockfiles, local git.
- Do: Python 3.12 via uv, Pydantic models, generated TypeScript types.
- Done: contract round-trip tests pass; unknown enums and foreign IDs are rejected.

**T03 GPU spike** (45 min; needs T01, T02)
- Refs: Speech §6, §7.2. Files: `inference/{whisper,conformer,diarize,embed}.py`.
- Contract: audio range + config → raw hypothesis, words or nulls, timings, model revision.
- Do: one image per model, weights baked in or on a volume.
- Failure: out of memory → split onto separate workers.
- Done: cold start, real-time factor and memory are recorded for each model.

**T04 LLM router** (20 min; needs T01, T02)
- Refs: Architecture §1.1, S39. Files: `providers/`, `prompts/`.
- Contract: `run(task, evidence, schema)` → validated result, or `QUOTA`, `TIMEOUT`, `INVALID`, `BLOCKED`.
- Do: pinned model IDs, one repair retry, one approved fallback, token and quota accounting.
- Done: mocked 429, bad JSON and no-provider cases pass; live Telugu/Hindi schema probe recorded.

**T05 Fixtures and scorer** (20 min + 45 min of yours)
- Refs: Speech §15, Clinical §13. Files: `benchmarks/`.
- Do: you record about 8 role-play clips; I write synthetic scripts, gold labels and scorers for WER, CER, critical tokens and leakage. Development and locked sets stay separate.
- Failure: no recordings → report synthetic-only results as such.
- Done: the scorer passes hand-computed cases.

**T06 Paired ASR benchmark** (35 min; needs T03, T05)
- Refs: Speech §6.4, experiments E1–E4.
- Do: Whisper auto and hinted vs IndicConformer CTC and RNNT on identical clips; validate CTC timing against known boundaries.
- Output: a language → model and timing-method table.
- Failure: Telugu weak on both → label it experimental in the UI and tell you.
- Done: a results file with raw counts; route pinned in config.

**T07 Hosted skeleton** (25 min; needs T02, T03)
- Files: `Dockerfile`, `infra/`.
- Do: deploy web, API, Postgres and WebSocket; upload → Whisper → text.
- Done: it works from a phone network and survives a redeploy.

### Stage 2: sessions and capture

**T08 Database, auth, isolation** (15 min; needs T02)
- Refs: Architecture §7. Files: `db/`, `auth/`, `migrations/`.
- Do: signed cookie, private demo tenant per visitor, tenant-scoped repositories, short audio retention.
- Done: every endpoint denies another tenant's IDs.

**T09 Session state machine** (15 min; needs T08)
- Refs: Architecture §4, Speech §4.5–4.7. Files: `sessions/`.
- Do: grants, epochs and cutoffs; separate privacy and boundary latches; handoff; manual mode.
- Failure: unknown or expired authority → microphone off.
- Done: exhaustive transition tests; no path resumes automatically.

**T10 Audio ingest** (20 min; needs T09)
- Refs: Architecture §5. Files: `audio/`, `api/ws.py`.
- Contract: envelope + PCM → highest contiguous ACK and missing ranges.
- Do: checksum, dedupe, reorder, gaps; upload uses the same journal.
- Done: duplicate, reordered, conflicting and post-cutoff frame tests pass.

**T11 Browser capture and privacy** (25 min; needs T09, T10)
- Refs: Design §3. Files: `frontend/src/features/capture/`.
- Do: AudioWorklet, encrypted IndexedDB spool, local gate that stops tracks before any network call, resume only by click.
- Failure: permission denied or storage full → stop and show it.
- Done: browser tests find zero post-cutoff samples in storage and network, including offline and reload.

**T12 Job runner** (10 min; needs T08)
- Files: `jobs/`.
- Do: Postgres leases, idempotent stages, bounded retry, compare-and-swap on commit.
- Done: killing a worker mid-job yields one correct result; stale commits are rejected.

### Stage 3: speech

**T13 Preview, voice pause, boundary hints** (25 min; needs T06, T10, T11)
- Refs: Speech §4.5, §4.6, §6.2. Files: `asr/preview.py`, `sessions/{voice_pause,boundary}.py`.
- Do: overlapping chunks that replace earlier partials; allowlisted pause phrases; two-signal boundary rule.
- Failure: slow GPU → show backlog and keep recording.
- Done: measured preview and pause delay; nurse, silence and new-symptom cases don't switch patients.

**T14 Final transcript** (35 min; needs T06, T12)
- Refs: Speech §7, §8. Files: `asr/`, `diarization/`, `alignment/`.
- Do: ASR and pyannote in parallel; 0.65 coverage and 0.20 margin rules; overlap → unknown.
- Failure: diarization down → keep text, speaker unknown, mark incomplete.
- Done: randomized tests show no word is ever dropped; speaker counts reported on 1–5+ voice clips.

**T15 Quality, retry, roles** (15 min; needs T14, T04)
- Refs: Speech §9–§11. Files: `quality/`, `roles/`.
- Do: critical-token and hallucination flags; targeted retry with alternatives kept; quality-weighted role votes.
- Done: fifteen/fifty conflicts are flagged, never resolved; weak evidence gives UNKNOWN.

### Stage 4: clinical

**T16 Context isolation** (25 min; needs T04, T15)
- Refs: Clinical §4. Files: `context/`.
- Contract: transcript + manifest → a disposition for every clause and an immutable eligible view.
- Do: resolver call, independent verifier call, hold on disagreement.
- Failure: missing or invented IDs → hold.
- Done: the repository layer physically cannot return excluded text downstream.

**T17 Fact ledger** (15 min; needs T16)
- Refs: Clinical §5, §6. Files: `facts/`.
- Do: atomic facts; server fetches evidence text; numbers and units compared to source; corrections linked.
- Done: every row of the Clinical §5.4 table passes, including "tablet 500".

**T18 Base SOAP** (10 min; needs T17)
- Refs: Clinical §7. Files: `note/`.
- Do: LLM sentences with fact IDs; empty sections say not documented.
- Failure: LLM down → plain listing of accepted facts, labelled degraded.
- Done: no sentence lacks a valid fact.

**T19 Knowledge graph and coverage** (20 min; needs T03, T16, T18)
- Refs: Clinical §8.3–8.6. Files: `cdr/`.
- Do: independent graph pass, claims from the actual draft text, SapBERT at 0.80, attribute and ledger checks.
- Failure: empty extraction → audit incomplete, base note kept.
- Done: deliberately removed cough and duration are both found.

**T20 Patch and verification** (20 min; needs T19)
- Refs: Clinical §8.7, §9. Files: `cdr/patch.py`, `verification/`.
- Do: bounded add/update operations; verify every claim, including unchanged ones.
- Failure: verifier down → "automated checks did not run".
- Done: injected wrong number, polarity, subject and evidence IDs are all rejected.

### Stage 5: product

**T21 Workspace** (20 min; needs T02, T09)
- Refs: Design §1. Files: `features/workspace/`.
- Do: queue, verified patient, true mic state, privacy button, single next-patient action.
- Done: keyboard-only run of a full visit.

**T22 Review** (25 min; needs T20, T21)
- Refs: Clinical §11. Files: `features/review/`, `review/`.
- Do: editable note, evidence replay, CDR diff, few prioritized issues, speaker and subject correction that reruns later stages.
- Done: edits create revisions; other-patient detail never appears.

**T23 Approval, mock EMR, OPD slip** (15 min; needs T22)
- Refs: Architecture §5, §7. Files: `export/`, `features/print/`.
- Do: approve an exact content hash; idempotent export; print and copy.
- Done: stale approval fails; double export yields one receipt.

**T24 Evaluator experience** (15 min; needs T22)
- Do: microphone, upload or typed transcript; sample scripts; saved sample visits clearly labelled as such; role-play attestation.
- Done: someone new reaches a draft without help.

### Stage 6: harden and release

**T25 Safety suite** (20 min; needs T23): authorization, prompt injection, deletion, log scan. Done: all deterministic blockers pass.

**T26 Unseen evaluation** (45 min; needs T24): new scenarios, plus plain vs ledger vs node-CDR vs gated-CDR. Failure: CDR hurts precision → suggestions only. Done: results published with counts and failures.

**T27 Load and faults** (40 min; needs T24): five simultaneous visits, provider outage, GPU cold start, restart mid-job, budget caps. Done: every fault ends in recovery or a clear status.

**T28 Release** (20 min + 45 min of yours): final deploy, assumptions page, docs update, your acceptance run.

---

## E. Integration strategy

**Topology:** the browser talks only to one FastAPI service on Railway, which serves the UI and owns all state in Postgres. GPU workers on Modal are stateless: they receive an audio range and return results. LLM providers receive text only.

**Integration order:** contracts → hosted skeleton → capture → speech → clinical → review. Each step runs on the hosted URL before the next begins.

**Data ownership:** only the API changes state. Workers return values. The LLM can't write, approve, export or choose a patient.

**Invalidation:** any change to transcript, scope, consent or boundary marks later revisions stale and cancels approval.

| Approval condition | Behaviour |
|---|---|
| Unverified identity, unresolved boundary, invalid consent | Hard block |
| Contradicted, wrong-subject or unsupported AI claim | Hard block until edited or removed |
| Stale revision | Hard block |
| Unclear medicine, number or unit in the note | Resolve or mark as unclear |
| Privacy interval, capture gap, checks that didn't run | Specific acknowledgement |
| Unknown speaker with no effect on the note | Information only |

---

## F. Testing strategy

| Layer | Scope |
|---|---|
| Unit and property | Alignment, state machine, ledger, coverage, patching |
| Contract | Schemas, provider adapters, worker responses |
| Integration | Real Postgres, fake providers, late and duplicate events |
| Browser end-to-end | Playwright with a fake microphone |
| Live model | Hosted, small set, reported separately from mocked tests |
| Regression | Every bug found becomes a fixture |

**Release blockers. The required count is zero:**
- Cross-tenant or cross-session access.
- Post-cutoff audio stored or sent.
- Excluded, held or invented evidence accepted.
- Stale approval or duplicate export.
- Another patient's facts in a note, across the unseen scenarios.
- A changed number, unit or negation shown without a flag, across the unseen scenarios.
- Any failure shown as success.

**Targets, not results:** stop-to-note under 30 s for a short visit, and transcript under 15 s (PRD §8). I'll publish p50 and p95 whatever they are.

**Unseen scenarios** follow PRD §6 and Clinical §13.2 with new wording, medicines, bed numbers and language mixes.

---

## G. Deployment and operations

| Part | Choice | Cost basis |
|---|---|---|
| Web, API, Postgres | Railway Hobby, always on | $5/month including $5 usage |
| GPU models | Modal L4, scales to zero | About $0.96/h with CPU and memory. The $30 monthly credit covers about 31 h, or roughly 200 short visits |
| LLM | Decision 2 | $0 or about $10 |

- **Card:** Modal requires a payment method on file. I'd set a spend cap.
- **Cold starts:** warm the GPU when a visit is opened, not when recording ends. Actual delay gets measured in T03.
- **Abuse control:** per-visitor limits, audio length cap and a global daily budget.
- **Monitoring:** health page, stage timings, quota and GPU spend, error counts, external uptime check. No transcript text in logs.
- **Recovery:** database backup, pinned images, one-command redeploy, resumable jobs.

**If something fails:**

| Failure | Fallback |
|---|---|
| Modal unavailable | Hugging Face GPU Space at $0.40–0.80/h |
| Railway unavailable | Cloud Run, after you enable billing |
| GPU down mid-week | Typed transcript and manual note still work |
| LLM quota gone | Approved fallback, then transcript plus manual note with a clear message |

---

## H. Delivery plan

| Milestone (27 Dec) | If we start by 01:00 | Latest safe start 10:00 |
|---|---|---|
| G1 risk verdict | 03:35 | 12:35 |
| G3 first end-to-end | 07:45 | 16:45 |
| G5 release-ready | 11:05 | 20:05 |
| Submit | By 18:00 | By 22:00 |

- **Must ship:** all P0 requirements, three input paths, OPD slip.
- **First to simplify if time runs short, with your approval:** automatic boundary hints become manual next-patient only; CDR patches become suggestions; voice pause becomes click only.
- **Never cut:** consent, privacy cutoff, isolation, evidence checks, approval.

**Not achievable by the deadline:** clinician validation, a statistically meaningful benchmark, and a full compliance review.

---

## I. Release readiness

- [ ] Full workflow passes on the hosted URL from a clean browser, by microphone, upload and typed text
- [ ] Two simultaneous visitors stay isolated
- [ ] All release blockers are at zero, with evidence saved
- [ ] Unexpected inputs handled: silence, music, non-medical talk, very long audio, unsupported language
- [ ] Benchmark results and known failures are published honestly
- [ ] Restart and redeploy rehearsed
- [ ] Credits and quotas cover seven days
- [ ] You have completed an unaided visit

**Assumptions register for submission:**
1. Role-play data only; not clinically validated.
2. One clinic, one doctor per workspace, mock queue and EMR.
3. English, Hindi and Telugu mixes, at the measured quality.
4. Audio is processed by open models in our cloud containers; text goes to an LLM provider.
5. Speaker count and roles are estimates.
6. Privacy mode controls only this app's microphone.
7. Voice pause has a recognition delay; the button is immediate.
8. Unspoken findings must be typed by the doctor.
9. Gemini's terms prohibit clinical use, even on paid plans, so real use needs a different provider.

---

## Decisions I need from you

1. **Hosting:** Modal plus Railway, with "local" meaning self-hosted open models. I recommend yes; otherwise the app can't be hosted.
2. **LLM budget:** I recommend changing D17 to allow one prepaid Gemini key capped at about $10. It is far less likely to run out mid-evaluation, and paid use isn't used to improve Google's products. The alternative keeps the free-only rule but adds a one-time $10 OpenRouter credit, raising its free cap from 50 to 1,000 requests a day.
3. **ASR:** choose the best model per language from the benchmark, rather than one winner.
4. **Scope additions:** audio upload, typed transcript and the OPD slip.
5. **Simplifications:** Postgres jobs instead of Redis, and Vite React instead of Next.js.

If you approve tonight, please do T01 before you sleep, since it blocks the GPU work. Send keys through a local `.env` file, not chat.

**Sources:** [Dolphin ASR paper (Whisper WER)](https://arxiv.org/pdf/2503.20212) · [BuzzASR Telugu](https://huggingface.co/BuzzASR/telugu), which reports a much worse Whisper result on one of the same datasets · [IndicConformer](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual) · [pyannote Community-1](https://huggingface.co/pyannote/speaker-diarization-community-1) · [faster-whisper](https://github.com/SYSTRAN/faster-whisper) · [Groq limits](https://console.groq.com/docs/rate-limits) · [OpenRouter limits](https://openrouter.ai/docs/api-reference/limits) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Gemini terms](https://ai.google.dev/gemini-api/terms) · [Modal pricing](https://modal.com/pricing) · [Modal billing](https://modal.com/docs/guide/billing) · [Railway pricing](https://railway.com/pricing) · [Hugging Face Spaces GPUs](https://huggingface.co/docs/hub/spaces-gpus) · [Cloud Run pricing](https://cloud.google.com/run/pricing)

Do you approve all five decisions as recommended, and may I start by creating the project code and a local git repository in this folder, then deploying to your Modal and Railway accounts once you've set them up?
