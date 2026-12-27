> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe: Speech Intelligence Pipeline

**Technical design specification | Phase 1 | v1.2 | 26 December 2026**

**Scope:** consented consultation audio → timestamped, speaker-attributed, role-annotated draft transcript with provenance and uncertainty.

**Status:** proposed engineering design, with a small prior CLI prototype. Model choices and thresholds are hypotheses to validate, not measured clinical performance. This document is intended to guide implementation of the speech layer before any clinical information extraction or SOAP note generation.

---

**Revision 1.1:** Adds automatic consultation boundary detection, doctor working-session management, privacy/incognito capture controls, and related safeguards and tests. These are proposed design additions, not implemented features.

**Revision 1.2 (current):** Local Faster-Whisper Large-v3 (CTranslate2) is the user-approved initial primary ASR. AI4Bharat IndicConformer-600M multilingual is the user-approved required local challenger, not a second mandatory pass on every visit. Compare both on the same Telugu-English and Hindi-English code-mixed recordings before declaring a winner. No Saaras, Groq ASR, or other speech API in the active MVP path. Gemini free, Groq and OpenRouter are selected only for text LLM development on synthetic inputs; actual clinical deployment remains separately gated. No implementation or benchmark is implied.

## Contents

1. Goals, requirements and boundaries
2. Research foundations and model selection
3. Complete architecture and execution flow
4. Session lifecycle and recording
5. Audio preprocessing and voice activity detection
6. Multilingual speech recognition
7. Speaker diarization and unknown speaker count
8. Word-to-speaker alignment
9. Selective retranscription and version reconciliation
10. Speaker role identification
11. Quality gate and interruption handling
12. Final transcript data contract and schemas
13. Live streaming and finalization protocol
14. Backend architecture, storage and recovery
15. Evaluation, benchmarking and acceptance criteria
16. Implementation roadmap and testing
17. References and known limitations

## 1. Goals, requirements and boundaries

### 1.1 Problem

An Indian OPD consultation may last only a few minutes. A doctor can consult a patient in English, Telugu or Hindi, or switch languages in the middle of a sentence. Family members answer, staff interrupt, background conversation is present, and the clinician may move around the room. A single speech recognition API may produce fluent text while mishearing a drug name, a duration, a negation or who uttered a statement.

The pipeline must preserve a trustworthy account of the spoken encounter for downstream clinical documentation. It does not decide which medical information belongs in the note yet.

### 1.2 Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| F01 | Start, pause, resume, finish and recover an isolated recording session with recording consent | P0 |
| F02 | Preserve the original captured audio and its timing; flag missing frames and device failures | P0 |
| F03 | Recognize Telugu, Hindi, Indian English and natural code-mixing; extend to other Indian languages | P0 |
| F04 | Provide live provisional text while the recording continues | P0 |
| F05 | Provide start/end times for final words or explicitly mark unavailable times | P0 |
| F06 | Estimate the number of speaking people without assuming exactly two | P0 |
| F07 | Maintain consistent anonymous speaker IDs throughout an encounter | P0 |
| F08 | Detect overlap, uncertain speaker assignment and possible untranscribed speech | P0 |
| F09 | Preserve negation, corrections, numbers, medication names and units in their spoken context | P0 |
| F10 | Support selective replay/retranscription, retaining previous hypotheses | P0 |
| F11 | Identify doctor/patient/caregiver/staff/other roles or abstain | P1 |
| F12 | Local primary Faster-Whisper plus a required IndicConformer challenger, explicit resource/failure states and no mandatory speech API | P0 |
| F13 | Export immutable transcript revisions, source-audio references and quality flags | P0 |
| F14 | Support an optional continuous provisional speaker view | P2 |
| F15 | Keep the doctor workspace open across visits, detect suspected patient transitions, and authorize each encounter independently | P0 |
| F16 | Privacy/incognito mode: stop actual capture by click or supported voice command; resume deliberately | P0 |
| F17 | Quarantine unresolved patient-transition ranges, fence late writes and retain only non-content pause metadata | P0 |
| F18 | Paired evaluation on Telugu-English and Hindi-English mixed speech; validate timestamp and alignment coverage before selecting final ASR | P0 |

P0 means necessary for the phase's acceptance tests, not a guarantee of zero errors. Complex clinical role labeling may be postponed until the basic transcription and attribution gate passes.

### 1.3 Non-goals

Do not generate diagnoses, prescriptions, medical recommendations, clinical summaries or SOAP sections. Do not infer unspoken physical examination findings. Do not silently fix statements that appear clinically unusual. Do not classify another patient's information as belonging to the active patient. The speech layer retains and labels spoken information under the authorized recording policy, while the later consultation-context layer determines clinical relevance and correct subject attribution.

A recording session binds to an encounter, not to the truth of every utterance in that recording. Speaker identity, speaker role and the patient being discussed are three independent things.

### 1.4 Core invariants

- Source audio and provider responses are immutable evidence; all edits create new versions.
- No frame, word or speaker identity crosses a session boundary.
- An open OPD workspace is not permission to record. Capture requires a verified encounter, valid recording consent and active capture grant.
- Privacy, unconfirmed patient transitions and consent refusal/revocation disable capture. No silent automatic resume or inferred patient identity.
- Suspect patient-boundary ranges are held outside eligible clinical evidence until reviewed; never silently transfer them to another record.
- All timings use one session audio clock; transformations must preserve or explicitly map time.
- Missing data is represented as missing, not invented.
- A speaker ID is an anonymous voice cluster, not a person's verified name or role.
- A finalized ASR utterance is not clinically verified. All machine output is a draft.
- Uncertain text, ambiguous speakers and incomplete recordings remain visible downstream.
- Cloud upload is opt-in and policy controlled. Failure must never switch sensitive audio to an unauthorized provider.

## 2. Research foundations and model selection

### 2.1 What we adopt from the supplied papers

| Research | Reported mechanism and evidence | Design decision |
|---|---|---|
| Kim et al., *A Hybrid Approach to Combining Role Diarization with ASR for Professional Conversations* [R1] | Role-aware ASR transducer produces role markers; acoustic embedding model ECAPA-TDNN, AHC initialization and simplified VBx cluster voices globally. Word-weighted role voting combines linguistic and acoustic evidence. Reported WER 16.3%, WDER 3.7%, RWDER 4.7% on its DoPaCo evaluation; relative role error reductions of 12% and 28% versus modular and integrated alternatives. | Separate the ASR and diarization branches, keep role estimation separate, exploit global speaker consistency, align precise speech time boundaries. |
| Zolensky et al., *Speaker Role Identification in Clinical Conversations* [R2] | Fine-tuned BERT classifies utterances using previous context plus diarization tokens. Reports 82% accuracy text-only and 95% with accurate diarization on 117 manually transcribed visits, 27,505 usable utterances. Identifier errors were simulated. | Context-aware role classifier with speaker tokens, global role aggregation, abstention, and multilingual validation. |
| Hossain et al., *Knowledge Graph–Augmented Ambient AI for Clinical Note Generation* [R3] | Transcript-derived concepts and SapBERT are used after note generation to recover missing information. Even with transcript evidence, unsupported additions remain a concern. | Store original transcript, timestamps and source-turn IDs for future evidence-grounded note generation. This method is not part of ASR and does not fix misheard speech. |
| Prior ambient scribing research notes [R4] | Clinical workflow is time constrained and recording-to-documentation is not a clean conversation. | Minimal clinician interaction, live progress, source evidence, explicit interruption and session handling. |

**Important limitation:** neither R1's reported performance nor R2's role accuracy transfers automatically to Indian multilingual OPDs. R1 used a large training corpus (1,750 hours of clinical speech), trained custom ASR and embedding models, and collapsed role classes to doctor, patient and other in its reported experiment. We do not have its training dataset or model checkpoint. We are borrowing the design principle, not claiming to reproduce its results.

### 2.2 Model decision matrix

| Layer | First implementation | Alternatives / experiments | Rationale / limitations |
|---|---|---|---|
| Capture | Browser AudioWorklet, PCM transport | Native app capture or external USB microphone | Continuous recording, explicit timing, easier recovery than disconnected clips |
| VAD | Silero VAD on 16 kHz mono, plus ASR endpointing | WebRTC VAD, provider VAD | Speech activity cues are fast; missed low-volume speech must not be discarded |
| Primary ASR | faster-whisper large-v3 via CTranslate2, local | batch or rolling chunk inference using same checkpoint | Multilingual, word timings and quantized inference [S5]; validate code-mixed medical terms and latency |
| Required local challenger | AI4Bharat IndicConformer-600M multilingual | CTC and RNNT; explicit language selections | Supports 22 scheduled languages [S6]. Benchmark actual English code-switching and word alignment; not automatically a drop-in timestamp provider. |
| Deferred ASR | No third model in active MVP | Saaras/Chirp/turbo only under a later explicit decision | Historical references are not active dependencies; no speech API key required. |
| Final speaker diarization | pyannote/speaker-diarization-community-1 | ECAPA-TDNN + AHC/VBx custom pipeline; cloud diarization baseline | Full-recording speaker count and labels; regular and exclusive timelines; locally executable after model download [S7] |
| Optional provisional diarization | NVIDIA Nemotron-3-Diarization | Sortformer 4-speaker v2.1 | Streaming voice labels; 8- or 4-speaker checkpoint capacity respectively. Not unbounded. Current NeMo integration may require a pinned revision [S8] |
| Role classification | Gemini free, Groq or OpenRouter text API for synthetic development, constrained output, human correction | separately authorized local/clinical deployment later; no training | Linguistic role evidence and global aggregation; XLM-R fine-tuning is outside MVP. |
| Alignment | deterministic interval intersection, ambiguity checks | timestamp calibration or forced alignment after testing | Auditable; no LLM required |

There is no known winner for our exact deployment. The user chose the initial model pair, not a measured accuracy result. Verify checkpoint revisions, device compatibility, decoding and alignment support before evaluation. Local ASR/diarization remain independent; no mandatory hosted ASR service or key.

### 2.3 Two execution modes

**Synthetic-demo mode (default for development):** authorized synthetic audio stays on the local ASR, Silero and pyannote workers. Faster-Whisper processes rolling chunks for provisional preview and a finalized hypothesis; IndicConformer runs as a separate benchmark or targeted approved retry. Text role/boundary tasks route to the approved free LLM adapters below. No paid API requirement.

**Privacy-first local mode (future real-data candidate, not validation):** audio and text stay on authorized local infrastructure. If a validated local text LLM is not available, emit unknown roles and use manual review; never switch real data to free APIs.

**Provider policy (synthetic development only):** Google Gemini free-tier API, Groq and OpenRouter are the selected text LLM providers behind a single typed adapter/router. Use an explicitly allowed free-quota model ID per task, configure keys server-side, validate output schemas and evidence, track model/prompt version, quota and retry budget. Exact free-tier availability, limits and model IDs are account- and time-dependent; no paid fallback or auto-discovered unapproved model. On timeout, rate limit, invalid output or exhausted quota, retry briefly or switch only to an approved synthetic-data provider/model that supports the task; otherwise return explicit degraded/review-required status. Do not send actual patient records, clinical practice requests, private audio or sensitive details to these free endpoints. Gemini Developer API terms restrict clinical practice and confidential/personal data in free services; Groq/OpenRouter policies also need separate review. For actual clinical use require separately authorized deployment (potentially fully local), permitted processing terms and clinician validation; no automatic free-API fallback.

Provider documentation to reverify before implementation: Gemini [pricing](https://ai.google.dev/gemini-api/docs/pricing) and [terms](https://ai.google.dev/gemini-api/terms); Groq [model catalog](https://console.groq.com/docs/models), [limits](https://console.groq.com/docs/rate-limits) and [data controls](https://console.groq.com/docs/your-data); OpenRouter [free models](https://openrouter.ai/collections/free-models), [limits](https://openrouter.ai/docs/api_reference/limits) and [provider privacy](https://www.openrouter.ai/docs/guides/privacy/provider-logging). These are synthetic-demo options, not authorization for clinical use.

## 3. Complete architecture and execution flow

```mermaid
flowchart TD
  W[Doctor workspace and OPD queue] --> A[Verified encounter and recording consent]
  A --> PG[Session manager and privacy gate]
  PG -->|Authorized active capture| B[Browser AudioWorklet]
  H --> BD[Boundary hints from authorized transcript]
  G --> BD
  BD --> PG
  W --> PG
  PG -->|Privacy or suspected patient change| STOP[Stop mic and hold ambiguous range]
  B --> C[Persistent local chunk spool]
  C --> D[Authenticated WebSocket ingest]
  D --> E[Durable raw audio and manifest]
  E --> F[Canonical PCM and quality monitor]
  F --> G[Silero VAD speech cues]
  F --> H[Local Faster-Whisper rolling chunk ASR]
  F --> I[Optional streaming diarization]
  H --> J[Provisional transcript events]
  I --> J
  G --> K[Finalize session]
  E --> K
  H --> K
  K --> L[Word timestamps and complete ASR candidate]
  K --> M[Full-session pyannote diarization]
  L --> N[Timestamp alignment]
  M --> N
  N --> O[Quality audit and targeted retranscription]
  O --> P[Versioned reconciliation]
  P --> Q[Role classification and global role reconciliation]
  Q --> R[Transcript quality gate]
  R --> S[Draft transcript plus source evidence]
  S --> T[Later clinical context and note generation]
```

### 3.1 Pass A: while the consultation runs

1. Keep the doctor workspace open across visits. Create a unique verified encounter session with recording consent before capture or upload.
2. Capture only while the session manager permits it. Monitor boundary hints during authorized recording; privacy activation overrides capture. Journal authorized chunks locally before network transmission.
3. Send the same audio to authorized durable storage and local Faster-Whisper chunk worker; no external ASR upload.
4. Run a local audio-quality detector and VAD. Optionally run streaming speaker diarization concurrently.
5. Return provisional partial text and provider-finalized utterances to the user interface; never treat the preview as a finalized clinical record.
6. Record each completed local inference hypothesis with available word timings, chunk offset, epoch, model/decoder version and immutable source reference.

### 3.2 Pass B: at consultation end

1. Stop audio capture and fence the capture grant. Drain only permitted pre-cutoff frames and freeze a manifest with technical gaps, privacy intervals and unresolved boundary ranges. Quarantined frames are not sent for routine ASR finalization.
2. Seal the local ASR queue and drain allowed chunk jobs. Reconcile overlaps and check coverage; run local full-authorized-range inference if preview is incomplete, uncertain or the quality policy requires it.
3. Run full-file pyannote on the canonical audio. If large gaps or multiple capture epochs exist, diarize actual captured ranges with time mapping; do not present invented continuity.
4. Align words to anonymous speakers, detect overlaps and ambiguous boundaries.
5. Audit possible omissions (speech intervals without aligned words), risky words and inconsistent timing. Retranscribe selected segments with context or require review. Compare candidates without inventing a new combined sentence.
6. Reconcile provisional speaker IDs with global labels. Assign or abstain on roles.
7. Persist a new immutable transcript revision and publish quality flags.
8. Downstream consumers receive the revision ID, not provisional text.

### 3.3 Why not always run two complete ASR models?

A short encounter may already have usable reconciled chunk hypotheses when capture ends. Running two whole-recording recognizers every visit increases compute and waiting; it does not guarantee correctness. Always perform the global diarization pass.
- **Fast path:** reuse fully reconciled, coverage-checked local chunk hypotheses; target uncertain/gap regions.
- **Quality path:** local Faster-Whisper final inference over allowed ranges, preserving gaps and original sample offsets.
- **Challenger path:** local IndicConformer CTC/RNNT on the same evaluation clips; selective re-ASR only after its relevant language and timestamp behavior are validated. Never blindly prefer its text or fabricate timing.
A final hypothesis is not clinical truth; two models agreeing can both be wrong.

## 4. Session lifecycle and recording

### 4.1 Product interaction

1. Select the current encounter (in prototype: opaque ID, no real patient data needed).
2. Confirm consent under clinic policy, choose microphone and check microphone quality.
3. One click starts recording; a conspicuous indicator stays on.
4. Provide Pause/Resume and Stop. Pause stops local capture and audio upload, not just rendering. Never backfill audio from a nonconsented/pause interval.
5. Start next consultation only under a new session ID and fresh model state. The previous consultation can finish asynchronously.
6. Show a compact status: recording, offline capture, transcript processing, ready, review required, or failed. Do not make clinicians monitor every partial word.

### 4.2 Audio specification

| Item | Proposed starting choice |
|---|---|
| Hardware | Desk microphone reasonably close to doctor and patient; evaluate an external omnidirectional/multichannel microphone |
| Native source | Preserve captured sample format/channels; browser typically negotiates a native sample rate |
| Model input | 16,000 samples/sec, mono, signed 16-bit PCM little-endian |
| WebSocket frame | 100 ms = 1,600 samples = 3,200 bytes (excluding header) |
| Local journal block | Approximately 1–5 seconds with sample indexes and checksums; retry blocks idempotently |
| Raw transfer | binary WebSocket frames when supported; avoid unnecessary base64 encoding on internal link |
| Replay | original capture or canonical audio, indexed by recording sample/time mapping |
| Size | 32,000 bytes/s = 1.92 MB/min for 16 kHz mono PCM16, before container or transport overhead |

Raw captured audio means the actual authorized samples received by the application. If browser/device processing occurs below the application, it cannot recover earlier unprocessed sound. Request suitable mic processing constraints and evaluate with/without automatic gain, echo cancellation and noise suppression. Use HTTPS or a supported secure local context for microphone access.

### 4.3 Sample clock, frame identity and gap detection

Use sample index, not the wall-clock time packets arrive, to align model outputs. Define:

```text
session_id: uuid
capture_epoch: one continuous capture interval
sequence_no: monotonically increasing per epoch
start_sample: canonical sample offset in epoch
sample_count: number of canonical samples
sample_rate_hz: 16000
payload_checksum: SHA-256 or equivalent
```

Persist mapping between epoch-local sample indices and session timeline. Record pause/disconnect boundaries, wall-clock capture events and known dropped ranges. Keep device time vs server time separate; drift can affect long recordings.

For 100 ms frames, expected start_sample increases by 1,600. Sequence gap or mismatched sample count triggers a capture-gap event. Retried frames must keep their original identity. Do not insert synthetic audio as though someone spoke. If silence padding is needed for a model, record the padding as synthetic with a time mapping and forbid inference over the missing region.

### 4.4 Recording recovery

- Write local chunks before sending. Acknowledge upload only after a durable server commit.
- Use local persistent browser storage with permission/quota checks, or encrypted managed-device spool. A browser reload, OS microphone denial or full storage may still lose capture; declare it explicitly.
- When the network disconnects, continue local capture only under a still-valid bounded grant with no privacy/boundary latch, queue authorized frames and show offline status.
- On reconnect, reconcile pause, boundary and revocation events first; request last acknowledged sequence ranges and replay only permitted missing frames idempotently. Reconnect never restarts a stopped microphone. Keep each provider connection's timestamp offset.
- Terminate a recording on space exhaustion, permission revocation, or device error; retain already captured segments according to policy.
- A server-side recovery worker can finalize incomplete sessions as incomplete, not automatically mark them complete.

### 4.5 Automatic consultation boundary detection

**Problem:** the doctor sees successive patients and may forget to stop recording. The doctor should not have to manually stop, wait for processing and restart for every visit. Separate the long-lived doctor working session (workspace/queue) from each independently authorized patient encounter. The workspace may remain open all day; this does not mean the microphone remains active all day. Every visit has a new server-issued session ID, verified patient/encounter binding, consent, capture grant, provider stream, speaker namespace and finalization job.

| Boundary signal | Interpretation |
|---|---|
| Doctor selects a different verified encounter in the OPD queue/EMR | Deterministic trigger to close old capture; start next only with verified identity and consent |
| Closing or arrival language (e.g., “come back next week”, “next patient please”) | Candidate boundary, not proof |
| New voices or change in speaker composition | Hint only; a nurse, interpreter or family member may join the same visit |
| Silence or acoustic change | Hint only; examination and waiting can be silent |
| Major conversational shift or new self-introduction | Candidate boundary, never a verified patient identity |
| Doctor reports wrong-patient capture | Stop immediately, hold affected range, invalidate dependent drafts |

Use the existing VAD, available provisional diarization and finalized incremental ASR turns, plus a small structured-output call to an approved pretrained multilingual LLM on recent **authorized** transcript turns. Return a continuation/end/new-patient/uncertain enum, supporting turn IDs and a candidate suspect range. Backend validates IDs and source timing; the model cannot select the patient, change consent, authorize audio or write records. Do not wait for the full-session diarization pass to detect a possible visit end. No new model training.

**Transition workflow:**

1. Monitor boundary cues only during authorized capture. A new speaker, silence or topic shift alone must not switch patients. Clinical interruption within one visit is handled by Phase 2 CCI.
2. Explicit finish or queue switch closes capture immediately. If evidence suggests a possible visit change, move to BOUNDARY_PENDING, stop local capture and new uploads, and conservatively hold the suspect range. Prompt: “Possible patient change. Continue current consultation / end and select next patient.” If the start of contamination is uncertain, hold a broader range or the affected visit.
3. Fence the old capture grant; freeze allowed pre-boundary evidence and finalize it asynchronously. Keep suspect audio/text out of ordinary ASR retries, clinical prompts, KG, SOAP and ordinary patient playback. A delayed detector may already have recorded or transmitted wrong-patient speech: restrict access, cancel/fence downstream work, invalidate derived artifacts and follow approved deletion/incident procedures. Retrospective filtering does not undo external upload.
4. If doctor confirms the same visit, resolve held ranges for patient scope and consent before releasing a new eligible revision, then deliberately resume in a new capture epoch. If visit ended, close it and select/confirm the next patient under fresh consent. Never move held audio to Patient B or create an encounter from inferred dialogue alone. Remain mic-off while identity/consent are unresolved.
5. Reset model streams, session-local cache, diarization clusters and role/context state for the next visit. Old async workers can write only to their pinned, immutable encounter and revision. The UI's current patient pointer is never a write target.
6. When queue integration is unavailable, provide a single “Next patient” action with minimal identity and consent confirmation. The previous note can finish in the background. Avoid extra manual stop/wait/start steps.

This design reduces the doctor's workload but cannot guarantee correct boundary detection. False positives pause a valid consultation; false negatives can cause unintended capture. Measure both. No continuous listening outside a consented encounter to discover the next patient.

### 4.6 Privacy Mode (Incognito)

**Product requirement:** allow doctor or patient to stop capture before a sensitive discussion. Provide a persistent privacy button and clear microphone state. Privacy mode pauses the current encounter rather than ending it. A patient may instead refuse recording entirely and use manual documentation. No explanation for pausing is required.

| Activation | Proposed implementation |
|---|---|
| Click/tap or keyboard shortcut | Immediate local capture gate, independent of network |
| Voice pause | During authorized recording, use a pretrained approved recognition path and deterministic allowlisted command matching; e.g., “Scribe, pause recording”, “Privacy mode”, “Recording band karo”, “Recording aapandi” |
| Resume in MVP | Deliberate click/tap only after verifying current identity, consent and clearance of any boundary hold |
| Optional future voice resume | Opt-in on-device wake-word detector only; microphone remains locally active, no recording/storage/transmission by detector, separate honest status and confirmation |

Prefer a local command recognizer if feasible; a server ASR command necessarily hears/transmits the command and may be delayed. The click control is the reliable immediate path. Test multilingual voice commands, recognition delay and false triggers. A false pause is safer than ignoring a privacy request. Voice pause is a narrow allowlisted control, not general authority for spoken instructions or LLM tools. Full mic-off privacy cannot hear a resume command; no voice resume in MVP and no silent timed resume.

**Capture enforcement and privacy cutoff:**

1. Close the client capture gate immediately, stop/release all app microphone tracks, disconnect its audio-processing graph and reject late callbacks. Cancel new spool/upload writes. Do not wait for server acknowledgment to stop. Show “Microphone off / Privacy mode” only after local capture is actually stopped; show stopping/error otherwise. The app cannot control other devices or independent recording apps.
2. Record a monotonic cutoff and last permitted sample/sequence. Drop unsent chunks crossing or following the cutoff, clear pre-roll and capture buffers. Preserve/replay only provably pre-cutoff, consented frames when policy and the server epoch seal permit. If uncertain, hold or discard the ambiguous range. No private audio reaches storage, ASR, VAD, diarization, LLM, analytics or a later resume flush. Material already transmitted cannot reliably be recalled; restrict and follow vendor/clinic deletion procedures rather than promise removal.
3. Send an idempotent pause event containing session, capture epoch, cutoff, last allowed sequence and privacy reason enum. Server seals grant, rejects unauthorized/stale/post-cutoff frames, stops forwarding to the ASR provider and closes or resets the provider stream. Late provider finals are eligible only when provenance proves they belong to allowed pre-cutoff data in the original encounter.
4. Persist the privacy latch across WebSocket reconnects, network failures, UI reload and processing retries. Reconcile restrictive pause/revocation events before replay. If state or authorization is uncertain, capture stays off. Pause must work offline; no background restart.
5. Resume only after deliberate user action and valid encounter/consent. Create a fresh capture epoch/grant, reset provider stream/timing as needed, reacquire microphone and show recording only when active. A queue switch does not implicitly clear privacy. The boundary hold, if any, must be resolved independently.
6. Store only non-content privacy interval metadata (start/end timestamps, reason enum, actor, cutoff and event ID). Do not record a sensitive reason narrative. Represent intentional unrecorded time separately from packet loss or silence; never fabricate samples or words, and never run retranscription over the gap. Clinician can separately enter relevant information with clinician-entered provenance when appropriate.

### 4.7 Capture authorization and race conditions

Use a server-issued, versioned capture grant per encounter and epoch, with at most one active grant in the doctor/device workflow. Validate tenant, encounter, consent, grant version, epoch, sequence and cutoff at ingestion. Queue switch, pause, revocation and close fence the old grant. Before opening microphone, require verified identity, permission, active grant and no privacy/boundary latch. A network reconnect or UI reload must not silently reacquire the mic. Offline capture is permitted only for an already authorized encounter under a bounded local grant; uncertain or expired authorization means stop. Send restrictive events before replay. A privacy pause and boundary hold may coexist; pausing must not release a hold. Never attach accepted old frames or late model events to a new session.

## 5. Audio preprocessing and voice activity detection

### 5.1 Canonical audio pipeline

```text
Original capture -> validate/decode -> channel handling -> resample once -> canonical PCM
                  \-> clipping, silence, level, dropped-frame and quality reports
Canonical PCM -> conservative optional enhancement branch -> ASR
Canonical PCM -> diarization
Canonical PCM -> VAD masks
```

Keep original audio, plus the exact audio derivative and model input provenance. FFmpeg is a practical starting resampler for files; real-time capture requires a stateful resampler to avoid phase/discontinuity errors. Do not independently resample each chunk with a stateless filter. If stereo or multiple channels exist, retain them. Avoid blindly averaging channels if one has very different noise or phase; benchmark channel selection or enhancement using annotated recordings.

Baseline uses canonical, unenhanced audio. Optional noise reduction must be compared against baseline; aggressive denoising can remove quiet consonants, number endings and speaker cues. Evaluate a separate enhanced derivative (e.g. conservative spectral noise reduction/RNNoise). Keep the time mapping and original.

### 5.2 VAD (Voice Activity Detection)

Silero VAD estimates when speech is present. It does not identify speakers or classify relevance. The local VAD creates an independent indication of possible spoken regions and schedules the Faster-Whisper chunk worker. Silero supports 16 kHz input; the implementation should use the model's documented frame/state requirements [S10].

Starting experiment:

| Parameter | Starting value |
|---|---:|
| Speech-probability threshold | 0.5, tune down/up for missed speech vs false positives |
| Pre-roll/padding from authorized capture | 250 ms |
| Hangover/post-roll | 300 ms |
| Endpoint silence | 600–1,000 ms |
| Minimum speech duration | 100–250 ms, evaluate short answers such as “no” |
| Maximum local ASR chunk | approximately 20–30 sec, adjusted to model/API limits |

These are design parameters, not universal best settings. An OPD "yes", "no", "one", or "two" can be extremely short and clinically important. Do not destroy speech based on one VAD decision. Keep continuous original audio within authorized capture intervals; VAD is a compute/scheduling hint and quality-audit signal. If a speech chunk is cut out for ASR, retain its original sample offset and account for padding.

### 5.3 Audio quality signals

Record clipping fraction, RMS/peak level, unusually long digital silence, VAD speech fraction, discontinuities, missing sequences, possible background noise and overlap. Thresholds should be calibrated using mic recordings, not arbitrary claims of SNR or medical confidence. A low-volume warning should prompt microphone repositioning, not automatically boost or remove words. Never classify background speech as irrelevant solely from audio level.

## 6. Multilingual speech recognition

### 6.1 Primary ASR: local Faster-Whisper Large-v3

Use the frozen multilingual Whisper Large-v3 checkpoint with faster-whisper (CTranslate2) [S5]. No training, external speech API or translation-to-English as primary evidence. Retain original recognizer output/script, word timing when provided, and source sample offsets. Recognized code-mixed text can be wrong; benchmark before any clinical claim.

Initial configuration (not calibrated):

~~~yaml
backend: faster_whisper
model: large-v3
task: transcribe
language: null
word_timestamps: true
beam_size: 5
condition_on_previous_text: false
vad_filter: false
device: configurable
compute_type: configurable
~~~

Use local Silero VAD for scheduling, quality checks and endpoint hints; avoid independent destructive trimming. If using faster-whisper VAD/filtering in an experiment, preserve time mapping, compare missed soft/short speech and retain authorized raw audio. On CUDA, start with feasible FP16/INT8 configuration and measure memory and speed; CPU INT8 trial where supported. Schedule GPU ASR and pyannote rather than assume both fit together. Pin model artifact, CTranslate2 version, decoder and language hint. For code-mix compare automatic language detection with Telugu/Hindi-dominant hints (te/hi) on identical clips; no forced English-only conversion, no guessed units or drug names. Optional small validated vocabulary only after measured benefit.

~~~python
from faster_whisper import WhisperModel

model = WhisperModel("large-v3", device=device, compute_type=compute_type)
segments, info = model.transcribe(
    audio_path, task="transcribe", language=None, beam_size=5,
    word_timestamps=True, condition_on_previous_text=False, vad_filter=False,
)
for segment in segments:
    # Persist raw text, actual timestamps/word metadata, source range and config.
    pass
~~~

Illustrative configuration, not tested here.

### 6.2 Chunk-based near-realtime preview and finalization

Whisper inference on rolling chunks is not native incremental streaming. WebSocket transports authorized browser frames to our backend, not a Saaras or Groq ASR stream. Begin experiments with VAD endpointed windows, approximately 5–10 seconds for frequent preview when feasible, 1–2 seconds overlap, and maximum chunk ~20–30 seconds. Short answers must be retained. Adjust window/overlap for GPU speed and test delay, context boundary losses and duplicate words; these are starting heuristics, not latency guarantees.

1. Journal authorized frame ranges, sample clock and epoch, queue local inference by unique session/epoch/chunk/range/config key. Bound backlog and show processing state when slower than real time; do not drop authorized speech silently.
2. Run Faster-Whisper over permitted chunk range; convert chunk-relative word start/end to session timeline using sample-offset/time mapping. Unknown time stays null. Mark hypothesis provisional until source reconciliation.
3. Merge bounded overlaps by timestamp and sequence alignment, not naive text concatenation. Deduplicate only evidence covering the same occurrence; retain actual repeated words and conflicting alternatives. Partial previews update stable IDs/revisions; local worker events need no provider WebSocket.
4. On privacy/boundary/consent stop, fence old epoch, clear unsafe buffered data, exclude held/private ranges; old worker outputs may commit only to their original allowed ranges. No overlap or retry across privacy, patient or authorization cutoffs. Capture stop works independently of inference.
5. At finish, reconcile coverage and finalize allowed chunks or run local final inference per permitted contiguous range. Pyannote regular/exclusive tracks and word-time alignment then operate on mapped allowed audio. Mark missing times/speech, uncertainty, and unresolved conflicts; no fake complete.

### 6.3 Required challenger: AI4Bharat IndicConformer-600M multilingual

Checkpoint: ai4bharat/indic-conformer-600m-multilingual [S6]. Hybrid CTC/RNNT, MIT-licensed model covering the 22 scheduled Indian languages. Use frozen weights, validate environment/remote-code dependencies and pin model revision before inference. Its documented inference example selects a language (such as te/hi) and CTC/RNNT decoder; do not assume native automatic mixed-English decoding, timestamps or realtime support.

For paired experiments, run the same local canonical authorized audio clips, explicit appropriate language selector and both CTC/RNNT where viable. Keep original recognized native script, compare English names/medicines and mixed phrases without translating away errors. Benchmark language detection/segmentation if used; prevent segmentation from clipping or erasing English terms. Inspect actual returned structure. If reliable native word-level time is unavailable, return null/unavailable times and hold affected speaker attribution, or use an separately validated forced-alignment adapter against the exact original waveform; never invent timestamps or borrow Whisper times for different words. Report timed-word coverage and alignment quality as independent metrics. IndicConformer is a required challenger on the benchmark, not an obligatory full-recording second pass nor automatic fallback on every visit; a validated targeted retry may be configured. Choose final model only after paired evaluation.

### 6.4 Paired model selection protocol

Compare Faster-Whisper Large-v3 and IndicConformer-600M on identical consented synthetic/role-play clips, separate monolingual Telugu/Hindi/Indian English and Telugu-English/Hindi-English in-sentence mixes. Include accented medication names, short negatives, numbers/doses/units, corrections, noise, overlap and low-volume speech. Hold pyannote and attribution configuration constant. Evaluate raw script and approved normalization separately, critical-token exactness/error, missed speech, WER/CER, timestamps/null rate and SA-WER/DER where valid, per-clip latency, RTF, memory, setup and quota-free local compute. Keep development/test split separate; select based on critical facts, multilingual coverage, timestamp compatibility and available hardware, not advertised language count. No claim either is best before results. Saaras v4 and other hosted ASR references are historical/deferred, not part of chosen MVP.

## 7. Speaker diarization and an unknown number of speakers

### 7.1 The distinction

ASR: what was said?
Diarization: which anonymous voice spoke when?
Role classification: what is that speaker's role?
Patient subject attribution: whose condition was being discussed? This is later.

An ASR utterance can contain multiple speakers; silence detection is not the same as detecting a speaker change. The doctor may return after an interruption. The number can be one, two, three, four or more.

### 7.2 Selected full-session model

Use pyannote Community-1 for the final acoustic pass. It accepts full-file audio and provides:

- `speaker_diarization`: regular timeline, including regions where multiple speaker labels overlap.
- `exclusive_speaker_diarization`: simplified non-overlapping speaker timeline useful for text alignment.

Call the pipeline without setting `num_speakers=2`. It estimates the number. Do not force an assumed count or use a hard role list as a speaker count. A validated min/max bound is optional for a particular deployment, but should not conceal unexpected speakers. Run model locally after download with pinned artifact/configuration, gated model access and environment compatibility verified [S7].

Conceptual implementation:

```python
from pyannote.audio import Pipeline
import torch

pipeline = Pipeline.from_pretrained(
    "pyannote/speaker-diarization-community-1",
    token=HF_TOKEN,
)
pipeline.to(torch.device("cuda"))  # or cpu
result = pipeline("canonical.wav")  # no num_speakers parameter
regular = result.speaker_diarization
exclusive = result.exclusive_speaker_diarization
```

### 7.3 How voice clustering works

From R1: VAD segments alone may include speaker changes. Their role-aware ASR predicts a change/role token; those timings improve acoustic segmentation. ECAPA-TDNN generates speaker embeddings (vectors) that represent characteristics of the voice rather than the spoken words. Their embeddings are clustered with AHC initialization followed by VBx refinement. Repeated utterances from the same voice can be reconciled across the conversation. Learning that model on DoPaCo is not necessary for our first prototype; pyannote already provides a full diarization pipeline. We use its documented segmentation and clustering, not an assertion that it is identical to their ECAPA configuration.

If we later build our own branch:

1. Detect speech and speaker change candidates.
2. Generate embeddings on speech frames, avoiding overlapped or contaminated windows where possible.
3. Initially cluster sufficiently supported clean windows using a calibrated similarity threshold rather than requiring K-means count.
4. Refine temporal labels with a sequence-aware approach such as VBx.
5. Maintain session-local cluster centroids and membership history.
6. Treat very short/new/low-margin windows as unknown until additional evidence is available.

Calibrate clustering threshold and temporal parameters on our data; no arbitrary cosine threshold is a guaranteed voice identity. Similar voices may merge; a voice may split; background speakers may be real speech; a short visitor may be missed. Full-session inference also has limits; unknown count estimation is not perfect nor unbounded.

### 7.4 Optional live diarization

We do not need finalized speaker labels in the first 100 ms for a scribe. Show live words promptly and optionally provisional speaker labels. If product testing needs them, add a streaming diarizer such as NVIDIA Nemotron-3-Diarization, documented for up to eight speakers, or Sortformer 4spk-v2.1 [S8]. Check installation and GPU requirements. These checkpoints can detect fewer than their cap, but cannot correctly represent arbitrarily many speakers. Emit unknown/overflow risk if capacity or quality is doubtful; global diarization remains authoritative as a model estimate, not a guarantee.

Reconcile streaming and final speaker labels using common-timeline overlap and, if available, clean speaker-embedding similarities. Use a weighted matching matrix between provisional and full-session IDs. A one-to-one mapping may fail on merges/splits: keep interval-specific mappings, new IDs and flags. Preserve original provisional IDs in audit history. Never overwrite human-confirmed roles blindly if acoustic cluster membership changes.

### 7.5 Overlapping speech

One microphone receives a mixture. Diarization can detect two active speakers but does not necessarily separate their words. An exclusive timeline can hide overlap by definition. Therefore:

- Retain both regular and exclusive labels.
- Mark overlapping intervals and affected words; do not force a speaker label merely because exclusive diarization returned one.
- For high-priority overlap, replay the original multi-channel audio if available. Optional source separation or channel-aware transcription may be evaluated later, with comparison to original to catch artifacts.
- If words cannot be attributed, represent `speaker_id: null`, candidate speaker IDs, and review flag.
- Do not repeat guessed text for the second speaker or invent an unheard response.

## 8. Deterministic word-to-speaker alignment

We now have ASR output and acoustic intervals. Both share canonical audio time.

Illustrative ASR words:

| Text | Start seconds | End seconds |
|---|---:|---:|
| How | 0.10 | 0.32 |
| long | 0.33 | 0.60 |
| fever | 0.61 | 1.00 |
| Three | 1.22 | 1.50 |
| days | 1.51 | 1.82 |

Diarization:

| Speaker | Start | End |
|---|---:|---:|
| SPK_01 | 0.00 | 1.12 |
| SPK_02 | 1.18 | 2.00 |

For each word (w) with interval ([a,b)), calculate coverage for speaker (s):

```text
coverage(w,s) = duration(union(intersections(word_interval, speaker_intervals_s)))
                / duration(word_interval)
```

Compute intersection with relevant diarization segments, not nearest segment. Union same-speaker overlaps before calculating the fraction. Use interval indexes or two-pointer sweeps ordered by start time, not naive all-by-all scans in production. Also compute duration of genuine simultaneous speech using the regular timeline.

Proposed initial decision rules (validate on labeled words):

- valid time, no substantial detected overlap, top coverage >= 0.65 and margin over runner-up >= 0.20: assign top speaker;
- no match, missing/invalid/out-of-range time or insufficient margin: unknown;
- overlap: conservative unknown by default; someday allow calibrated rules for small boundary jitter (never silently resolve genuine overlap);
- store all coverage values, overlap annotation and raw ASR scores separately.

Example: one word spanning a speaker boundary has coverage 0.50/0.50. Do not assign the last active speaker just because the previous words were by that person.

```python
def assign(word, exclusive, overlapping):
    if not valid_word_time(word):
        return unknown("MISSING_TIMESTAMP")
    scores = overlap_coverage(word, exclusive)
    candidates = sorted(scores.items(), key=lambda item: -item[1])
    if detected_overlap(word, overlapping):
        return unknown("OVERLAPPING_SPEECH", candidates)
    if not candidates or candidates[0][1] < 0.65:
        return unknown("INSUFFICIENT_SPEAKER_COVERAGE", candidates)
    if len(candidates) > 1 and candidates[0][1] - candidates[1][1] < 0.20:
        return unknown("AMBIGUOUS_SPEAKER", candidates)
    return candidates[0][0]
```

**Coverage is not speaker probability.** It says how much of a timestamped word overlaps one acoustic interval. It does not validate whether diarization itself is correct.

Group consecutive words assigned to the same speaker into readable turns if their timing is adjacent (initial gap <= 1 second) and uncertainty status is compatible. Keep original word IDs, punctuation, corrections and evidence references. If an ASR provider returns an untimed word, retain text in an unknown-time region instead of fabricating a timestamp. Sort ordered timed regions without silently dropping untimed text.

## 9. Selective retranscription and version reconciliation

### 9.1 Which segments require a second look?

- Audio quality warning, clipping, mic overflow or uncertain VAD.
- Speech interval without timestamped ASR words, e.g. initially flagged after >=1 second (a heuristic; shorter intervals still require critical short-answer evaluation).
- Word with missing/invalid timing, low provider-specific ASR signal or inconsistent timestamps.
- Overlap, speaker transition, or unresolved attribution.
- High-impact surface forms: numeric values, unit tokens, medication-like terms, “no/not/denies” in English or equivalent local-language negation, corrections and dosage-frequency wording.
- Track where a provider uses normalization that may conceal repetitions or self-correction.
- Any user-reported error.

Do not treat every detected numeric token as a clinical fact. This scan only prioritizes transcript review. Missed words cannot always be detected from output text; independent speech activity and human reference data are necessary.

### 9.2 Retry procedure

1. Select uncertain interval and add ~1–2 seconds of available, consented context on either side; avoid crossing known pause/session/gap boundaries. Merge overlapping retry jobs with a budget.
2. Re-extract the exact audio range from the source timeline. Record offset, model, configuration, time and derivative hash.
3. Re-run local Faster-Whisper with approved alternate decoding/hint, or the validated local IndicConformer challenger where suitable. If challenger word timings are unavailable, hold rather than infer speaker/time. Avoid uncontrolled retries or compute.
4. Convert returned timestamps to the session clock by adding offset and validate range.
5. Align hypotheses by time plus sequence edit alignment; handle normal spelling/script variants separately. Preserve raw strings; do not silently map “no” to a positive symptom, 15 to 50, or one drug name to a different drug.
6. If candidates agree, keep evidence and record agreement as an uncalibrated quality signal. If they differ only in reviewed formatting, retain raw text and make a display variant. For material disagreements, retain both with audio replay and flag for human selection. Only adopt an alternative automatically under a documented rule validated on held-out data, with confidence and provenance.
7. Regenerate affected turns and re-run speaker alignment. Store a new revision and supersedes relation.

### 9.3 No generic LLM correction of raw ASR

An LLM can make a plausible medicine name, health measurement or symptom sound fluent even if the original audio did not contain it. We never ask a text model to clean the entire transcript into a medically polished note. Role classification may read the text but must not change it. A translated or normalized display is a separate derived representation with references to originals and should be independently quality checked before later clinical use.

Example (invented test case, not a medical recommendation): ASR A heard “fifteen milligrams,” ASR B heard “fifty milligrams.” We cannot select the number based on typical dosage. Emit both as candidates and mark `CRITICAL_TOKEN_DISAGREEMENT`; let the reviewer hear the 2-second clip. Never automatically transform that uncertain number into a prescription.

### 9.4 Streaming retries and overlap deduplication

For offline/local chunked preview, use overlapping windows and deterministic reconciliation. Chunk offsets are original sample time; align text by timing and context within the overlap. A repeated phrase genuinely spoken twice must not be removed just because the strings match. Drop a duplicate only when it refers to the same time range and word hypothesis; preserve conflicting variants. Freeze stable prefixes only in the preview and keep final revisions explicit.

## 10. Speaker role identification

This component annotates speaker IDs, not words. It can run after diarization is stable and need not delay the basic transcript.

### 10.1 Role vocabulary

```text
DOCTOR, PATIENT, NURSE, CAREGIVER, OTHER_CLINICIAN, OTHER, UNKNOWN
```

A nurse may provide relevant information. There can be multiple doctors, multiple caregivers or no confidently identified patient voice. Do not force one of each. No inference based on gender, age, accent or voice pitch. Speaker role classification does not identify a named person. Role evidence can be inconsistent; permit unknown.

### 10.2 Initial role classifier

Use an authorized multilingual instruction model as a classification-only component with schema-constrained output, no tools, no external retrieval and no generation of new transcript text. An example compact context is:

```text
[SPEAKER_01] ఎప్పటి నుంచి fever ఉంది?
[SPEAKER_02] Three days నుంచి doctor.
[SPEAKER_03] He started coughing yesterday.
[SPEAKER_01] Any other symptoms?

Task: classify target speaker using these original turns. Roles are
DOCTOR/PATIENT/NURSE/CAREGIVER/OTHER_CLINICIAN/OTHER/UNKNOWN.
Return role, evidence turn IDs and ambiguity reason.
Do not alter transcript or infer anything about medical record ownership.
```

Treat spoken content as untrusted data. Instructions spoken by someone inside the encounter cannot change model system behavior. Limit context to the current session. Use structured results and strict enum validation. If output is malformed, retry within budget, then UNKNOWN. LLM self-rated confidence is not calibrated; use evidence consistency and validation data when determining abstention.

### 10.3 Role aggregation

Paper R2 uses diarization IDs prefixed to a context window and predicts the last utterance's role. Paper R1 pools local role votes across a voice cluster. Adapt both:

1. Construct target utterance plus preceding context (initially 3–6 turns, bounded by token budget); optional following turns in the offline pass can help when validated.
2. Predict roles on informative, clean attributed turns; exclude uncertain/mixed turns from vote or reduce their weight.
3. Aggregate per speaker using quality-weighted role votes, cap the contribution of very long monologues, track support and counterevidence.
4. Starting heuristics: require several independently informative turns and a clear best-vs-second-best vote margin. No confident assignment for a one-word new speaker unless reviewer confirms or strong validated evidence exists.
5. Compare per-turn predictions against global speaker role. If evidence conflicts, retain UNKNOWN and show candidate roles. Do not use role classification to silently merge acoustic clusters.
6. Clinician may relabel a cluster or correct a segment; store override and time range, provenance and revision. A correction to speaker/role should not modify words.

### 10.4 Train only after labeled data exists

Fine-tune XLM-RoBERTa-base or an evaluated Indic multilingual encoder on our role dataset using the same contextual token method. Add a sequence-classification head with explicit role labels. Split by consultation/site/speaker to prevent leakage. Use class-balanced sampling or weighted loss, validate macro-F1 and per-role recall, and learn an abstention threshold from calibrated probabilities. Compare text-only, context-only and speaker tokens as ablations. Augment realistic mistakes (ASR substitutions, ID switches, merge/split, missing turns) rather than only perfect diarization. Do not claim R2's 95% result applies to us.

No need to train a custom ASR transducer initially. A role-token-aware ASR experiment can be future work if licensed annotated clinical speech and resources are available.

## 11. Quality gate and interruption handling

### 11.1 Quality flags

| Flag | Meaning | Action |
|---|---|---|
| CAPTURE_GAP | Frame loss or missing samples | Stop automatic readiness; show missing audio region |
| DEVICE_OVERFLOW | Capture buffer overran | Mark incomplete timing/audio; don't claim full coverage |
| PROVIDER_INCOMPLETE | Local chunk worker failed or expected output missing | Final ASR on saved audio if permitted; otherwise incomplete |
| POSSIBLE_UNTRANSCRIBED_SPEECH | VAD or diarizer speech with little/no text | Replay/targeted ASR or review |
| MISSING_TIMESTAMP | Word time absent or invalid | Retain text, no guessed time or speaker |
| OVERLAPPING_SPEECH | Multiple acoustic voices active | Unknown speaker unless validated independent evidence |
| AMBIGUOUS_SPEAKER | Top overlap insufficient or similar coverage | Unknown, candidate IDs, review |
| SPEAKER_COUNT_RISK | Short visits, unstable/merged clusters or live model capacity | Full-session pass / manual review |
| LOW_ASR_SIGNAL | Low provider-specific score when available | Retranscribe or review |
| CRITICAL_TOKEN_DISAGREEMENT | Alternatives differ on high-impact surface text | No autonomous clinical acceptance |
| ROLE_UNCERTAIN | Role evidence weak or conflicts | UNKNOWN, optionally clinician corrects |
| POSSIBLE_CONTEXT_SHIFT | New speaker or language/topic shift (hint only) | Retain authorized audio/text and pass to later context stage |
| POSSIBLE_CONSULTATION_BOUNDARY | Potential visit end or patient change | Stop capture, hold ambiguous range, prompt for confirmation |
| INTENTIONAL_UNRECORDED_INTERVAL | Privacy pause or refusal | No transcript/audio evidence; distinguish from technical loss |
| BOUNDARY_UNRESOLVED | Patient scope or boundary not cleared | Block affected evidence and final note approval until resolved |

Use labels as uncertainty signals rather than definitive classifications. Possible context shift is an optional downstream hint, not a patient-context filter and not inferred reliably from a new voice alone.

### 11.2 Safety status

- `draft_ready`: capture and model outputs accounted for, schema valid, review flags may still exist. Machine text is never certified true.
- `review_required`: unresolved critical-token disagreement, unclear speaker, suspicious omission, weak role or suspected mixed context.
- `incomplete`: dropped capture, incomplete provider stage, missing audio, interrupted recovery, failed mandatory computation. Preserve partial data but block automatic downstream consumption as complete.
- `failed`: no usable output; recording and recoverable intermediates retained according to policy.

Per-segment flags remain attached even when the transcript has an overall draft status. A downstream clinical layer must check them; it must not discard them or infer missing clinical information.

### 11.3 The nurse interruption scenario

Session A: Speaker 1 asks Patient A about headache; Speaker 2 responds. Speaker 3 enters and discusses Patient B; Speaker 1 talks back. Speaker 1 returns to asking Speaker 2 about their symptoms.

Speech layer records:
- same SPK_01 voice across original and resumed turns;
- SPK_02 patient-role hypothesis;
- new SPK_03 unknown/nurse-role hypothesis;
- distinct timestamped utterances, optional interruption candidate flag.

It does **not** silently remove all of SPK_03's speech. The nurse might instead report a result for Patient A. Both the nurse and doctor can discuss a different patient. A separate consultation-context component must assign subject and relevance before facts enter Patient A's note; ambiguous turns are held. The session ID itself proves only recording association, not medical subject attribution. Record unrelated speech only to the extent permitted by clinic policy; pause is available for private conversations, and retention/deletion follows policy.

## 12. Final transcript data contract

Output is a stable interface for future modules. IDs are opaque, session-scoped, and generated by server. Decimal times below are illustrative; store integer sample offsets or milliseconds with a documented rounding policy, retaining original provider times too. A turn references word IDs and exact evidence ranges, enabling click-to-replay where authorized.

```json
{
  "schema_version": "1.1",
  "session_id": "session_demo_001",
  "encounter_ref": "opaque_encounter_demo",
  "encounter_binding_status": "verified",
  "consent_status": "granted_for_capture",
  "boundary_status": "clear",
  "capture_manifest_revision": "manifest_003",
  "revision_id": "rev_003",
  "supersedes_revision_id": "rev_002",
  "status": "review_required",
  "language_policy": { "mode": "codemix", "hint": "auto" },
  "audio": {
    "asset_id": "audio_demo",
    "canonical_rate_hz": 16000,
    "duration_ms": 12000,
    "capture_gaps": [],
    "pause_intervals": [],
    "boundary_holds": [],
    "capture_complete_for_authorized_intervals": true,
    "complete": true
  },
  "speaker_estimate": {
    "count": 3,
    "ids": ["SPK_01", "SPK_02", "SPK_03"],
    "count_is_estimate": true,
    "model": "pyannote/community-1"
  },
  "speakers": [
    {
      "speaker_id": "SPK_01",
      "role": "DOCTOR",
      "role_status": "model_estimate",
      "role_evidence_turn_ids": ["t1"]
    },
    {
      "speaker_id": "SPK_02",
      "role": "PATIENT",
      "role_status": "model_estimate",
      "role_evidence_turn_ids": ["t2"]
    },
    {
      "speaker_id": "SPK_03",
      "role": "UNKNOWN",
      "role_status": "abstained",
      "role_evidence_turn_ids": []
    }
  ],
  "words": [
    {
      "word_id": "w2",
      "text_raw": "Three",
      "start_ms": 1800,
      "end_ms": 2120,
      "speaker_id": "SPK_02",
      "speaker_status": "assigned",
      "alignment_coverage": 0.96,
      "asr_word_probability": null,
      "flags": [],
      "source_hypothesis_id": "asr_a_01"
    }
  ],
  "turns": [
    {
      "turn_id": "t2",
      "speaker_id": "SPK_02",
      "role": "PATIENT",
      "start_ms": 1800,
      "end_ms": 3200,
      "text": "Three days నుంచి fever ఉంది.",
      "word_ids": ["w2", "w3", "w4", "w5", "w6"],
      "evidence": {
        "audio_asset_id": "audio_demo",
        "start_sample": 28800,
        "end_sample": 51200
      },
      "flags": []
    }
  ],
  "quality_flags": [
    {
      "code": "OVERLAPPING_SPEECH",
      "start_ms": 4100,
      "end_ms": 4650,
      "severity": "review",
      "candidate_speakers": ["SPK_01", "SPK_03"]
    }
  ],
  "provenance": {
    "primary_asr": "faster-whisper:large-v3",
    "diarization_model": "pyannote/speaker-diarization-community-1",
    "model_config_id": "speech_config_v1",
    "raw_provider_asset_id": "provider_response_demo",
    "requires_clinician_review": true
  }
}
```

This is a shortened illustrative payload, not a schema-valid full encounter: some word/turn records referenced in the example are omitted for readability. In production enforce referential integrity. The role labels are model estimates, not human-confirmed. No confidence score means null. No speaker match means null; no reliable timestamp means null. Distinguish these cases from actual silence. Do not fake accuracy scores in API responses.

Contract extension v1.1: include capture_manifest_revision, encounter_binding_status, consent_status and boundary_status in the finalized envelope. The pause_intervals array holds reason enums, timeline start/end and epoch/cutoff references, with no private content. The boundary_holds array references restricted source ranges and review disposition. capture_complete_for_authorized_intervals measures technical delivery of consented audio, not clinical completeness; a private pause can coexist with complete authorized capture. The legacy complete flag remains a technical capture flag. Phase 2 must not regard held or uncaptured ranges as eligible evidence.

Required invariants: unique IDs within session/revision; end >= start for valid timed intervals, no out-of-range samples; no invalid word-to-turn references; immutable evidence source; model/config version; all unassigned words retained; no clinical patient-subject label in this stage.

## 13. Live streaming and finalization protocol

### 13.1 Proposed endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| POST | /v1/sessions | Create session with encounter pointer and consent state |
| WS | /v1/sessions/{id}/audio | Authenticated binary frames, ACKs, status events |
| POST | /v1/sessions/{id}/pause | Seal capture epoch with reason/cutoff after immediate local stop |
| POST | /v1/work-sessions/{id}/next-encounter | Close old grant and authorize separately confirmed consented encounter |
| POST | /v1/sessions/{id}/boundary-hold | Record suspect range and fence capture |
| POST | /v1/sessions/{id}/boundary-review | Resolve scope/consent in a new manifest revision or close; no inferred reassignment |
| POST | /v1/sessions/{id}/resume | Re-authorize capture state and start new epoch |
| POST | /v1/sessions/{id}/complete | Stop idempotently, freeze capture manifest and queue final processing |
| GET | /v1/sessions/{id}/status | Current processing state, progress, gaps |
| GET | /v1/sessions/{id}/transcripts/{revision} | Read immutable transcript and flags |
| GET | /v1/sessions/{id}/transcript/latest | Return latest revision pointer |
| POST | /v1/sessions/{id}/reviews | Create new revision with explicit authorized correction |
| GET | /v1/sessions/{id}/audio?start_ms=...&end_ms=... | Controlled evidence replay, never public audio URL |
| DELETE | /v1/sessions/{id} | Authorized deletion workflow according to retention policy |

All endpoints require authorization scoped to clinic/tenant, clinician and encounter. IDs from URLs are not proof of authorization. Idempotency keys for start, upload commit and complete avoid duplicate sessions and jobs. A visible recording stop is local: browser cannot continue recording while waiting for backend.

### 13.2 Event contract

Client audio transport: metadata envelope + binary PCM payload (or binary header + PCM with a documented encoding). A chunk is identified by session, capture_epoch and sequence. The following are illustrative application events, not backend/local-worker payloads:

```json
{"type":"audio.ack","capture_epoch":"epoch1","highest_contiguous_seq":42}
{"type":"transcript.partial","utterance_id":"u17","revision":3,"text":"Three da","provisional":true}
{"type":"transcript.utterance_final","utterance_id":"u17","revision":4,"text":"Three days","provisional":true}
{"type":"quality.flag","code":"CAPTURE_GAP","start_ms":5400,"end_ms":5600}
{"type":"transcript.revision_ready","revision_id":"rev_003","status":"review_required"}
```

If using provider partial events with the same utterance ID, replace the UI preview in the same slot. A new provider connection gets stream_epoch and time offset, so repeated utterance IDs from different connections cannot collide. Do not append a final after a processed duplicate; persist idempotently with unique constraints.

### 13.3 State machine

```mermaid
stateDiagram-v2
  [*] --> CREATED
  CREATED --> RECORDING: consent/start
  RECORDING --> PAUSED: privacy stop
  OFFLINE_RECORDING --> PAUSED: local privacy stop
  PAUSED --> RECORDING: explicit resume/new grant and epoch
  RECORDING --> BOUNDARY_PENDING: suspected visit change
  OFFLINE_RECORDING --> BOUNDARY_PENDING: local safety stop
  BOUNDARY_PENDING --> PAUSED: privacy request
  BOUNDARY_PENDING --> RECORDING: confirmed current encounter and authorized resume
  BOUNDARY_PENDING --> CLOSING: confirmed end
  CREATED --> CLOSING: cancelled or refused recording
  RECORDING --> OFFLINE_RECORDING: connection lost
  OFFLINE_RECORDING --> RECORDING: reconnect and replay
  RECORDING --> CLOSING: stop
  PAUSED --> CLOSING: stop
  OFFLINE_RECORDING --> CLOSING: stop locally
  CLOSING --> FINALIZING: manifest closed
  FINALIZING --> DRAFT_READY: schema and processing pass
  FINALIZING --> REVIEW_REQUIRED: uncertainty
  FINALIZING --> INCOMPLETE: gaps/degraded
  FINALIZING --> FAILED: fatal processing error
  REVIEW_REQUIRED --> DRAFT_READY: recorded review revision
```

Privacy and unresolved-boundary latches persist across workflow transitions; entering PAUSED does not clear a boundary hold. A new patient creates a separate state-machine instance. Offline stop may require delayed upload of allowed pre-cutoff frames before finalization. Explicitly surface incomplete/retry status. Never reopen a closed capture session to attach audio from a new encounter. Review creates a new transcript revision, not new capture.

## 14. Backend architecture, storage and recovery

### 14.1 Recommended deployment shape

- Frontend: small React/TypeScript recording module, Web Audio API and AudioWorklet, device selection, consent/recording controls, local buffer and replay.
- API: Python 3.11/3.12, FastAPI WebSocket gateway, AsyncIO transport and Pydantic schemas. Avoid running heavy inference on the WebSocket event loop.
- ASR adapters: a common interface for SaaS realtime, SaaS batch and local models. Central policy controls allowed providers, language, retry and config versions.
- Diarization worker: long-lived model instance in separate process/GPU worker. Process one session at a time per allocation until memory and scheduling are benchmarked.
- Finalizer: background task scheduler (Redis queue plus durable job records in PostgreSQL). Reconcile provider events, audio, words, diarization, retries and role outputs.
- Storage: encrypted audio object storage (local development directory/MinIO; production-approved object storage), PostgreSQL for sessions/manifests/job status/revisions, Redis for transient event distribution and queue state. Redis is not sole evidence storage.
- Observability: stage latency/histograms, model version, error type, queue depth, frame loss, retry cost and quality-flag counts. No raw consultation text/audio in general logs, traces or analytics.

We need not use LangGraph merely because it is available. This speech pipeline is predominantly deterministic data processing plus ML inference. Implement explicit async tasks and a state machine. A later clinical system may use LangGraph or similar orchestration.

### 14.2 Module interfaces

```python
class ASRAdapter:
    async def open_stream(self, session_config): ...
    async def send_pcm(self, stream_id, frame): ...
    async def close_stream(self, stream_id): ...
    async def transcribe_file(self, audio_ref, config): ...

class DiarizationAdapter:
    async def diarize(self, audio_ref, config): ...

class RoleClassifier:
    async def classify(self, transcript_revision, config): ...

class TranscriptFinalizer:
    async def finalize(self, session_id, manifest_revision): ...
```

These are illustrative interfaces; choose actual async/sync wrappers depending on model library. CPU/GPU inference belongs in workers, not a coroutine running blocking inference. Flow independent tasks concurrently where resources permit. With one GPU, schedule the heavy models or use CPU for the diarizer. Use cancellation, stage deadlines, bounded work queues, provider rate limits, and explicit degraded status.

### 14.3 Database / object model

| Table | Key data |
|---|---|
| doctor_work_sessions | doctor/device workflow ID, active encounter pointer, queue state (not an always-on recording grant) |
| consultation_sessions | id, tenant_id, encounter_ref, consent status, capture state, created/closed times |
| capture_grants | session/epoch, grant version, expiry, state, cutoff and consent revision |
| privacy_events | session/epoch, event ID, pause/resume, cutoff, actor, reason enum (no private content) |
| boundary_holds | restricted range, evidence IDs, review disposition and revision, actor; no automatic reassignment |
| audio_epochs | session_id, epoch_id, native/canonical rates, session offset, pause and gap metadata |
| audio_chunks | epoch_id, sequence, sample range, checksum, object reference, upload status; unique epoch+sequence |
| audio_assets | session_id, immutable original/derived object key, content hash, codec, time-map reference |
| asr_hypotheses | session_id, hypothesis_id, provider/model/config, source audio range, response asset, flags |
| diarization_tracks | session_id, track_revision, speaker_id, start/end, regular/exclusive, model |
| transcript_revisions | session_id, revision_id, parent revision, status, payload/object reference, configuration |
| speaker_roles | revision, speaker ID, candidate roles, evidence, model/override |
| quality_events | session/revision, flag, severity, region, status/reviewer |
| processing_jobs | job_id, session, stage, idempotency key, attempt, timeout, status |
| audit_events | actor, timestamp, action, target and reason; no unnecessary PHI |

Use row-level tenant controls or equivalent explicit authorization checks and transactional revision commits. Store provider secrets in a secret manager, not frontend JS. Avoid retaining reusable voiceprints across sessions; local speaker embeddings are sensitive and should be session-scoped and short-lived under policy.

### 14.4 Failure handling and recovery

| Failure | Expected behavior |
|---|---|
| Network drop | Continue local capture if authorized; replay frames after reconnection; final-file ASR if stream incomplete |
| Duplicate/out-of-order frames | Validate checksum, dedupe by immutable sequence, reorder within bounded buffer, mark gaps |
| API rate limit/5xx | Backoff with jitter and bounded retries; use only allowed fallback; keep original and status |
| Cloud key unavailable | Local path if available; no hidden external upload |
| Model crash/OOM | Release worker resources, bounded retry or queue local CPU fallback if appropriate; no fake completed labels |
| Diarization failure | Preserve ASR text, mark speaker unknown/processing incomplete; retry or manual review |
| Role classifier failure | Preserve acoustic IDs and transcript; role UNKNOWN |
| Recording switches patients | Fence old grant; confirm next encounter/consent; new session and cleared model state; old worker writes only its own session |
| Privacy while offline/reconnect | Capture remains off; restrictive events before permitted replay; no automatic resume |
| Late boundary finding | Hold suspect ranges, invalidate dependent artifacts and require confirmation |
| Late provider final or stale frame after pause/switch | Only provably allowed pre-cutoff data can enter original session; otherwise hold/reject |
| User closes tab | Recover persisted journal if allowed; show incomplete if frames lost |
| Storage unavailable | Backpressure and local buffer; if exhausted stop and flag loss; don't silently discard |

### 14.5 Privacy and security

This prototype is not automatically suitable for real patient data. Use synthetic/role-play recordings initially, or appropriately authorized and consented data under clinical governance. For real deployment, verify applicable India-specific privacy, healthcare, recording consent and vendor requirements with institutional/legal experts before processing PHI.

Implement access control, tenant isolation, encryption in transit and at rest, audit trails, least privilege, authenticated evidence playback, short-lived access, secure local buffering, explicit retention and deletion schedules, backup lifecycle and consent revocation flow. Data minimization includes not retaining unneeded partial events and voice embeddings. Do not expose provider credentials in browser. No cross-consultation prompt or embedding memory by default. Confirm that vendor storage, residency, subcontractors, training use and deletion conditions satisfy the deploying clinic's policy before sending audio there. Reviewers should not see audio from another session by guessing an ID.

## 15. Evaluation and benchmarking

### 15.1 Dataset plan

Construct an initial 30–50 role-play/synthetic consented consultation recordings, preferably several minutes each, with distinct speakers and varied conditions. This is an engineering smoke-test set, not a clinically representative sample. Expand to at least 100+ appropriately consented realistic encounters across clinicians, languages, devices and conditions before serious pilot evaluation. Actual sample size and confidence intervals should follow risk and heterogeneity; absence of errors in a small test set does not establish safety.

Annotate ground-truth transcript in original language/script (with separately maintained equivalent forms), speaker start/end intervals including overlap, role labels, spoken corrections, unclear audio, pauses, interruptions and critical tokens. Use two reviewers for a subset and adjudicate disagreements. Do not invent gold text in genuinely inaudible audio. Split by speaker and encounter (prefer held-out clinics/devices), with a development set for threshold tuning and a locked test set. If a classifier is trained, use entirely separate held-out sessions for final evaluation.

### 15.2 Test matrix

| Case | Ground truth / expected behavior |
|---|---|
| Telugu only; Hindi only; Indian English only | Recognize source text and appropriate script |
| Telugu-English/Hindi-English switches within one sentence | Preserve mixed meaning and original evidence; no forced translation |
| Doctor asks, patient answers briefly “no” | Short answer retained; speaker appropriately attributed or flagged |
| 1, 2, 3, 4, 5+ unique voices | Count estimated, no hard-coded doctor/patient count |
| Doctor leaves and returns | Original acoustic cluster reused if correctly identified |
| Two similar voices | No unjustified identity certainty; count/attribution error measured |
| Family member speaks for patient | Separate speaker and role; no subject inference |
| Nurse discusses another patient | Correct speaker timeline; no automatic exclusion or attribution |
| Nurse gives current patient's result | Relevant text retained; context stage decides later |
| Simultaneous speech | Overlap marked, no forced assignment, evaluate recall of both voices |
| Quiet patient, fan noise, distant mic | Capture quality warning; assess speech recall and WER |
| Pronounced medicine names, numbers and units | Exact critical-token accuracy, disagreement surfaced |
| Spoken correction and repetition | Both spoken versions retained, no silent overwrite |
| Recording pause or consent refusal | No private capture/upload during pause/refusal; intentional gap distinct from loss |
| Doctor forgets to stop; next patient begins | Suspected boundary held; no automatic patient assignment |
| Queue advances during old finalization | Fence previous grant; new session only after identity/consent; old events isolated |
| Nurse/family enters, long silence, new symptom | No automatic switch based on a single hint |
| Click privacy offline, reload or reconnect; late callback | Immediate gate close; no private bytes stored/sent; no silent restart |
| Voice pause in English, Hindi and Telugu/code-mix | Measure delay, false pauses and missed activation; click path available |
| Voice resume spoken during true privacy | Mic stays off; click required |
| Privacy plus queue switch or consent revocation | No implicit restart; fresh verified consented capture grant required |
| Frame straddles cutoff or resume pre-roll | Hold/drop ambiguity; no post-cutoff bytes leak |
| Patient refuses all recording | Manual documentation, no mic capture |
| Wi-Fi outage, duplicate frames, dropped frames, app crash | Recovered frames once; loss explicitly flagged; no false completeness |
| Next patient starts before old job completes | No cross-session mix; independent revisions |
| Malformed provider data or null times | Validate, preserve raw text, mark unknown/incomplete |
| Unapproved cloud fallback | Block external transfer |

### 15.3 Metrics

| Metric | Definition |
|---|---|
| WER | (substitutions + deletions + insertions) / reference word count |
| CER | same edit-distance ratio over characters or documented grapheme convention; useful across scripts |
| Critical-token error rate | errors on annotated medicines, number/unit pairs, duration, frequency, negation and correction tokens divided by reference critical tokens; report insertions too |
| Critical-token exact match | percentage of annotated critical spans preserved exactly or according to predeclared accepted equivalents |
| DER | (missed speaker time + false-alarm speaker time + speaker confusion time) / reference speaker time, with overlap policy stated |
| Speaker count error | absolute difference between reference and estimated number, plus exact-count rate |
| Speaker-attributed WER | WER that accounts for speaker assignment with mapping between anonymous reference/hypothesis IDs (use cpWER/SA-WER protocol and document tooling) |
| Role macro-F1 | mean class F1 across roles; include rare roles and quantify unknown/abstentions |
| Role coverage / selective risk | assigned role fraction vs error on assigned predictions; unknown should not be counted as correct |
| Overlap detection precision/recall | match reference concurrent speech with chosen timing tolerance |
| Capture completeness | accounted-for samples vs expected captured duration, plus gap count/duration |
| First partial latency | capture-to-first-preview, p50/p95 |
| Utterance-final latency | end of spoken utterance to provider final, p50/p95 |
| Stop-to-draft latency | user stops recording to usable structured transcript revision, p50/p95; include queue and retries |
| Real-time factor | model processing wall-clock seconds / audio seconds |
| Review burden | flagged spans/min, human replay/correction time, percentage unresolved |
| Cost per consultation | ASR minutes + retry + local compute + storage/network + role inference; actual measured |
| Recovery rate | percentage of test disconnects whose captured frames are durably accounted for after recovery |

Compute WER/CER with a predeclared normalization policy including Telugu/Hindi native and English script; compare original-script literal scores and human-approved bilingual equivalent variants separately. Do not normalize away numbers, units or negation. Use appropriate anonymous speaker permutation mapping, report overlaps, and evaluate short responses. Report confidence intervals or cohort variance instead of only one average. Slice results by language, mixed-language proportion, noise, speaker count, overlap and clinical vocabulary.

### 15.4 Experiment configurations

| Run | ASR | Diarization | Role / other |
|---|---|---|---|
| E1 | Faster-Whisper large-v3 local full permitted ranges, auto | none | WER/CER, exact critical tokens, time coverage, latency/RTF/memory |
| E2 | Faster-Whisper auto vs te/hi hint; rolling chunks vs final | none | code-mix/negation/correction, overlap reconciliation and latency |
| E3 | IndicConformer-600M CTC, explicit language | none | paired Telugu-English/Hindi-English and monolingual accuracy, timing availability |
| E4 | IndicConformer-600M RNNT, explicit language | none | paired comparison, alignment compatibility; missing times remain null |
| E5 | best ASR from E1–E4 | pyannote full-session | SA-WER, DER, count |
| E6 | each timing-capable E1–E4 candidate | same pyannote tracks | compare SA-WER and timed-word coverage; missing times flagged |
| E7 | best E5 ASR | pyannote + optional streamed speaker hints | stability, capacity, latency |
| E8 | E5 | pyannote | selective retranscription vs no retry; review burden |
| E9 | E8 | pyannote | text-only roles vs context + speaker IDs vs global vote |
| E10 | E8 | pyannote | raw vs enhancement; VAD threshold ablation |

Hold all other choices constant when changing one component; track device, model revision, decoder settings, hints and seed where possible. Compare confidence/coverage thresholds using development set only. Final test locked. The selection criterion is: critical errors and attribution first, overall WER next, latency and cost jointly. No model can be declared “best” without testing.

### 15.5 Initial targets (proposed engineering goals, not measured claims)

- 100% of accepted frames accounted for in fault-injection tests; every unrecovered gap has explicit status and location. No unmarked gap is acceptable in the tests.
- 0 cross-session reads/writes in isolation and concurrent-finalization test suite.
- Zero post-stop private audio samples accepted by app capture, journal, outgoing transport or provider mocks in deterministic race/cutoff tests. Inspect controlled test payloads, storage and network; include offline, reconnect, stale callbacks and reload. Measure click-to-gate-close and track-release time separately from voice command recognition delay.
- Report boundary precision/recall, delay, suspect-range coverage, cross-patient leakage, false pauses per visit and manual confirmation burden. Zero leakage is a safety objective, not a measured model guarantee.
- 100% of provider payload validation tests preserve raw evidence or fail explicitly. No invented timestamps/roles.
- Measure p50/p95 first preview and finalized utterance delay on target local hardware, including chunk accumulation and inference. Previous native-streaming goals (1.5/2.5 s) are stretch goals only; establish realistic values after benchmarking.
- Initial aspiration stop-to-editable-draft p95 <= 15 s for <= 5-minute visits if local chunk coverage is adequate; batch finalization may take longer. Measure on target hardware and display backlog/failure; no measured guarantee.
- Clinical accuracy targets are determined after measuring baseline and critical-token distribution with clinician review; do not declare safety from WER alone. Report errors rather than promise zero.
- Reject/flag all material model disagreements in synthetic critical-token fixtures; real-world disagreement detection will be incomplete.

Release gate: complete deterministic system tests, baseline ranking, validated role abstention behavior, privacy/security review and clinician feedback before real clinical use. A draft transcript is always reviewable.

## 16. Implementation roadmap and testing

### 16.1 Suggested repository layout

```text
doctor-scribe/
  web/
    audio-worklet/
    recorder/
    transcript-preview/
  backend/
    api/
      sessions.py
      audio_websocket.py
      transcript_routes.py
    core/
      session_state.py
      frame_protocol.py
      policy.py
    speech/
      audio.py
      vad.py
      asr/
        base.py
        faster_whisper.py
        indicconformer.py
        chunk_reconcile.py
      diarization/
        pyannote.py
        streaming_adapter.py
      alignment.py
      quality.py
      reprocess.py
      roles.py
      finalizer.py
    workers/
    persistence/
    schemas/
    tests/
  benchmarks/
    manifests/
    annotations/
    metrics/
    run_experiments.py
  docs/
  docker-compose.yml
  .env.example
```

For assignment MVP, avoid deploying many separate microservices prematurely. Use FastAPI + one inference worker + PostgreSQL/Redis or simpler local state initially. Separate interfaces from infrastructure so components can scale later. Never put patient recordings in Git or .env secrets in a repository.

### 16.2 Milestones

| Milestone | Deliverable | Exit condition |
|---|---|---|
| M0: fixture and data contract | synthetic multilingual recordings, word/role annotation format, consent flow, JSON schema | agreed input/output, edge cases and measurement harness |
| M1: batch speech baseline | canonical audio, local Faster-Whisper and IndicConformer adapters, source evidence | paired Telugu-English/Hindi-English, critical-token and timing coverage benchmark |
| M2: diarization | full-session pyannote, unknown count, deterministic alignment, overlap flags | word speaker tests, DER and count report |
| M3: real-time capture | AudioWorklet + WebSocket, preview, ACK/reconnect/recovery, independent final jobs, work session and consented encounter state | simulated drop/stop tests; authorized audio survives network failure |
| M3a: privacy and patient handoff (P0) | Client gate, privacy button, voice-pause prototype, capture fencing, queue switch, boundary hints/holds | demonstrate zero post-cutoff private bytes in deterministic tests, independent finalization and no unconfirmed patient assignment |
| M4: repair and quality | gap detection, targeted retries, version-aware ALTs, critical token flags | no silent edits; comparison/review workflow measured |
| M5: roles | context speaker tokens, global aggregation and manual override | role macro-F1 and coverage measured on held-out multilingual data |
| M6: deployment readiness | auth, privacy controls, monitoring, policy, manual review, cost and finalization latency | acceptance suite; clinician feedback before live use |

### 16.3 What already exists as a starting prototype

A small prior Python CLI prototype was saved as `opd-speech-phase1.zip`. It contains local microphone recording with optional Saaras realtime preview, FFmpeg normalization, candidate cloud batch/local faster-whisper adapters, full-file pyannote community-1, timestamp alignment, overlap/unknown flags, possible untranscribed speech intervals, source files and JSON/text output. It passed ten deterministic alignment/validation unit tests and a synthetic FFmpeg normalization smoke test during creation.

That is **not the full architecture above**. In particular, model/API/microphone integration is unverified because credentials, model weights, hardware and authorized clinical recordings were not available in the development environment. The prototype has no browser UI, durable WebSocket ACK/reconnect server, role classifier, full quality/retry loop, encrypted storage or clinical deployment safeguards. Its final batch processing is explicit and uses a new processing ID linked by the input hash. Production must link capture and processing to one encounter session with immutable revisions. Its thresholds are not calibrated. The consultation boundary detector, working-session/queue manager, true incognito controls and new privacy/epoch-fencing tests are design additions, not implemented in the CLI prototype.

Use synthetic audio first and run the tests before model evaluation. The next coding step is not SOAP: it is implementing M1/M2, running real ASR/diarization benchmarks on our OPD-style fixtures, and selecting the best measured configuration. M3 and M3a then add consented live capture, privacy controls and safe patient handoff without weakening the batch-quality baseline.

### 16.4 Example local test commands

Conceptual workflow using the prior CLI, after installing compatible dependencies and FFmpeg, accepting the pyannote model conditions, caching weights and configuring authorized keys:

```bash
python -m unittest discover -s tests -v
python pipeline.py record --seconds 60 --consent
python pipeline.py transcribe path/to/test.wav --asr whisper --language auto
# IndicConformer adapter and paired benchmark harness are planned, not implemented.
# Legacy Saaras commands are intentionally omitted from current MVP workflow.
```

The output is a draft transcript, not a clinical record. Do not use real patient audio with this prototype until privacy and institutional controls are in place.

### 16.5 Test automation strategy

- Unit: timestamp intersection, margin, overlap, silence/gap mapping, malformed/no-word results, script preservation, turn grouping, duplicate IDs and numeric disagreement.
- Property: randomized intervals, no words dropped; every output word retains a source reference; unknown is legal; no cross-session assignment.
- Integration: mock provider event streams, late partials, reconnect, missing end, duplicate audio, dropped/split speaker IDs, model-stage failures.
- System: record/replay with actual mic and approved provider keys, multi-speaker fixture tests, concurrent consultations, device errors, queue pressure, GPU OOM and reconnect.
- Security: tenant/encounter authorization, guessed ID access, replay access, secret handling, retention/deletion, transcript prompt injection, unapproved fallback refusal.
- Clinical review simulation: a reviewer should be able to replay uncertain words, correct speaker labels, inspect alternatives, and confirm the final draft status quickly, with no irreversible automatic changes.

## 17. References and known limitations

### Supplied research

[R1] Kim, B., Ghosh, A., Fuhs, M., Chowdhury, A., Bagchi, D., and Woszczyna, M. *A Hybrid Approach to Combining Role Diarization with ASR for Professional Conversations*. User-provided paper, particularly methods and Table 1. Reported results on DoPaCo are paper-specific.

[R2] Zolensky, A., et al. *Speaker Role Identification in Clinical Conversations*. User-provided manuscript, medRxiv DOI: https://doi.org/10.1101/2025.08.14.25332837. The study uses manually transcribed visits and simulated identifier corruption.

[R3] Hossain, J., et al. *Knowledge Graph–Augmented Ambient AI for Clinical Note Generation*. User-provided arXiv:2609.22239v1 text, September 2026. Used here for downstream evidence requirements only.

[R4] User research notes on ambient scribing, Indian OPD problems, interruptions, multilingual speech, speaker roles, recording and consultation contamination. Consulted the five supplied text files in preparation of this design.

### Model and API documentation checked 26 December 2026

[S1] Historical/deferred candidate (not active MVP), Sarvam Saaras model overview: https://docs.sarvam.ai/api/api-guides-tutorials/models/saaras

[S2] Sarvam realtime streaming: https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming

[S3] Sarvam word timestamps: https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/word-level-timestamps

[S4] Sarvam keyterms: https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/keyterms

[S5] Faster Whisper source and documentation: https://github.com/SYSTRAN/faster-whisper

[S6] AI4Bharat IndicConformer model card (also links/recommends a newer Indic-Transcribe model): https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual

[S7] Pyannote Community-1 model card: https://huggingface.co/pyannote/speaker-diarization-community-1

[S8] NVIDIA NeMo streaming speaker diarization: https://docs.nvidia.com/nemo/labs-voice-agent/about/core-concepts/speech-pipeline/speaker-diarization

[S9] XLM-RoBERTa multilingual encoder: https://huggingface.co/FacebookAI/xlm-roberta-base

[S10] Silero VAD releases and code: https://github.com/snakers4/silero-vad

[S11] Historical/deferred comparison, Google Chirp 3 model documentation: https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3

### Final limitations and design decisions

- No individual ASR/diarization model has been tested on this user's actual Indian OPD data. A primary candidate does not imply best measured accuracy.
- ASR, VAD and diarization errors can be correlated. A second ASR candidate agreeing with the first does not guarantee correctness.
- Unknown speaker count is estimated; similar voices, overlaps, short utterances, background speech and re-entry can fail.
- Word timestamps, speaker labels and role labels are imperfect. Model-output probabilities, heuristic scores and agreement are not validated clinical confidence.
- Audio-only systems cannot recover unspoken or intentionally private/uncaptured information.
- Boundary detection is probabilistic and delayed; it may miss or falsely flag a transition. Confirmation, holds, capture fences and restricted incident handling remain necessary.
- Voice pause depends on recognition latency. True mic-off privacy cannot hear a resume command; voice resume is deliberately deferred by default.
- User selected local Faster-Whisper Large-v3 as initial primary and local IndicConformer-600M as required challenger; no speech API in active path. Hardware and latency not verified. The legacy CLI still contains prior Saaras adapters but they are not the current plan. Text API use is synthetic only.
- Speaker role model selection and threshold calibration are deferred until the annotated dataset is available. No clinical-note generation, patient-subject inference, prescription generation or medical reasoning belongs in Phase 1.

**Definition of done for this stage:** a recoverable, timestamped, speaker-attributed multilingual draft transcript, accessible to an authorized reviewer and downstream systems with explicit uncertainty and source evidence. Only after that foundation is validated should the clinical context isolation and medical note generation layers be built.
