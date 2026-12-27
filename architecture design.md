> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe — Architecture Design

**Version:** 1.1 | **Date:** 26 December 2026 | **Status:** Proposed target architecture; only the initial CLI speech prototype exists.

Read PRD.md for product scope, rules.md for invariants, design.md for algorithms and UX, phases.md for build gates, memory.md for decisions and verified status. Updated detailed v1.2 speech and clinical designs are retained in references/.

> Amendment, 27 December 2026 (user-approved): see memory.md section 7 for the changes to the provider budget, job queue, web stack and ASR candidates. Where this document differs, section 7 applies.

## 1. Architecture decisions

Use a modular monolith with independent background inference workers. Keep clinical state transitions deterministic and server-owned. One approved multilingual LLM can serve bounded structured tasks; no autonomous agent with EMR write permission, no LLM-generated patient identity, no new model training. Keep providers replaceable. Avoid deploying a separate microservice for every model, a graph database/vector database, cross-patient memory, or speculative medical RAG.

| Layer | Selected baseline / proposal | Alternative / constraint |
|---|---|---|
| UI | React/Next.js TypeScript; web desktop-first | Proposed implementation choice, not previously built |
| Capture | AudioWorklet, explicit microphone gate, PCM, local IndexedDB or managed spool | HTTPS/secure local context; device compatibility measured |
| Network | Authenticated FastAPI WebSocket audio + REST commands/events | Retry/ACK/idempotency and bounded reconnect; no provider secrets in browser |
| ASR | Local Faster-Whisper Large-v3 via CTranslate2, word timings, rolling chunk preview/final | Required local AI4Bharat IndicConformer-600M multilingual challenger (CTC/RNNT); paired Telugu-English/Hindi-English benchmark, timestamp validation; no active speech API |
| VAD / audio | Silero VAD, FFmpeg canonical 16 kHz mono PCM16; preserve raw/time maps | VAD hints, not permission to discard speech |
| Diarization | pyannote Community-1 whole-authorized-encounter, regular and exclusive tracks | optional provisional streaming diarizer later; count unknown, not fixed |
| Roles / CCI / facts / KG / notes / CDR revision / verifier | Gemini free, Groq and OpenRouter text-only provider adapters for synthetic development; Pydantic | Model IDs per task measured/pinned; real patients need separately approved clinical/local provider; no fine-tuning |
| CDR embeddings | frozen SapBERT, CPU, CLS + normalized cosine | English canonical terms with original wording and translation uncertainty |
| Orchestration | Python 3.11/3.12 FastAPI, async bounded workers, explicit state machine | LangGraph optional, not required; CPU/GPU work does not block API loop |
| Persistence | PostgreSQL + JSONB; immutable revision records; restricted encrypted object storage | local development with synthetic fixtures, not plaintext real PHI |
| Queue | Redis job/event transport with durable DB job state/outbox | at-least-once execution, stage idempotency and bounded retry |
| Export | mock queue/EMR initially, authorized adapter later | no real write until approved integration; FHIR profile TBD |

Model selections are candidates from the earlier research and designs, not a measured best system. Verify versions, feature support, credentials, limits, licenses, processing terms and compatibility at implementation. Do not assume internet, GPU or approved cloud access.

### 1.1 Selected modes and adapter contracts

Local Faster-Whisper Large-v3 (CTranslate2) is the user-approved initial primary ASR. AI4Bharat IndicConformer-600M multilingual is the user-approved required local challenger, not a second mandatory pass on every visit. Compare both on the same Telugu-English and Hindi-English code-mixed recordings before declaring a winner. No Saaras, Groq ASR, or other speech API in the active MVP path.

**Provider policy (synthetic development only):** Google Gemini free-tier API, Groq and OpenRouter are the selected text LLM providers behind a single typed adapter/router. Use an explicitly allowed free-quota model ID per task, configure keys server-side, validate output schemas and evidence, track model/prompt version, quota and retry budget. Exact free-tier availability, limits and model IDs are account- and time-dependent; no paid fallback or auto-discovered unapproved model. On timeout, rate limit, invalid output or exhausted quota, retry briefly or switch only to an approved synthetic-data provider/model that supports the task; otherwise return explicit degraded/review-required status. Do not send actual patient records, clinical practice requests, private audio or sensitive details to these free endpoints. Gemini Developer API terms restrict clinical practice and confidential/personal data in free services; Groq/OpenRouter policies also need separate review. For actual clinical use require separately authorized deployment (potentially fully local), permitted processing terms and clinician validation; no automatic free-API fallback.

Configuration contract (illustrative, not code implemented): ASR_PRIMARY=faster_whisper_large_v3; ASR_CHALLENGER=indic_conformer_600m_multilingual; ALLOW_EXTERNAL_ASR=false; LLM_MODE=synthetic_demo; LLM_PROVIDERS=gemini,groq,openrouter; LLM_FREE_ONLY=true. The ASR adapter takes immutable audio ranges and returns timed or untimed words, raw text, metadata and source offsets. Reject unsupported timings; no invented speaker assignment. The text adapter takes task, pinned evidence, model config and output schema; return validated result or typed quota/error/review status, with provider/model/prompt provenance. API keys are server-side environment/secret manager only: GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY; specify free eligible model IDs after account check, not automatically selected paid aliases.

Provider documentation to reverify before implementation: Gemini [pricing](https://ai.google.dev/gemini-api/docs/pricing) and [terms](https://ai.google.dev/gemini-api/terms); Groq [model catalog](https://console.groq.com/docs/models), [limits](https://console.groq.com/docs/rate-limits) and [data controls](https://console.groq.com/docs/your-data); OpenRouter [free models](https://openrouter.ai/collections/free-models), [limits](https://openrouter.ai/docs/api_reference/limits) and [provider privacy](https://www.openrouter.ai/docs/guides/privacy/provider-logging). These are synthetic-demo options, not authorization for clinical use.

## 2. System context

~~~mermaid
flowchart TD
    D[Doctor and authorized patient encounter] --> UI[OPD workspace and review editor]
    Q[Mock OPD queue / identity and consent] --> UI
    UI --> G[Client microphone gate and epoch controller]
    G --> W[Authenticated audio ingest + capture grant validator]
    UI --> A[FastAPI authorization and session API]
    A --> DB[(PostgreSQL: sessions, revisions, jobs)]
    W --> O[(Restricted audio and evidence objects)]
    W --> J[Durable job dispatch]
    J --> S[Speech workers: ASR, VAD, diarization, alignment, roles]
    S --> DB
    S --> B[Boundary hints]
    B --> A
    A --> UI
    DB --> C[Clinical workers: CCI, facts, SOAP, KG/CDR, verify]
    O --> R[Authorized replay / selected retry]
    R --> S
    R --> UI
    C --> DB
    DB --> UI
    UI --> AP[Exact revision approval endpoint]
    AP --> DB
    DB --> E[Approved export worker]
    E --> M[Mock EMR]
~~~

External model boundaries: ASR, VAD, pyannote and SapBERT execute locally; no external ASR. Approved text LLM router receives minimum allowed synthetic transcript/context only; future authorized clinical mode is separate. CCI may need restricted captured third-party clauses to classify them, only under permission; otherwise use local/manual screening. Later generation tasks receive the eligible view only. Embed only eligible canonical terms in memory; no permanent multi-patient vector index. No model worker can update a patient binding or sign a note.

## 3. End-to-end pipeline and parallelism

~~~mermaid
flowchart TD
    A[Verify encounter and recording consent] --> G[Session manager + privacy gate]
    G -->|Active grant| CAP[Capture and durable frame journal]
    CAP --> V[Silero VAD / quality signals]
    CAP --> ASR[Local Faster-Whisper chunk preview]
    V --> BD[Consultation boundary hints]
    ASR --> BD
    BD -->|Possible transition| G
    G -->|Stop / seal| F[Freeze allowed manifest + boundary holds]
    CAP --> F
    ASR --> F
    F --> T[Final ASR hypothesis or approved retry]
    F --> D[Full-file pyannote on authorized ranges]
    T --> AL[Word-to-speaker interval alignment]
    D --> AL
    AL --> QC[Quality audit / selected re-ASR]
    QC --> R[Contextual role estimation + global aggregation]
    R --> TR[Immutable transcript revision]
    TR --> G2[Encounter and source eligibility gate]
    G2 --> C[CCI and subject checks]
    C --> E[Patient-eligible evidence view]
    E --> L[Atomic fact extraction + ledger]
    E --> KG[Independent KG extraction]
    L --> BASE[Base SOAP draft]
    BASE --> CMP[Extract draft concepts/claims]
    KG --> AUDIT[CDR exact / SapBERT / attribute / ledger audit]
    CMP --> AUDIT
    L --> AUDIT
    AUDIT --> PATCH[Evidence-grounded bounded patch]
    PATCH --> VER[Whole-note verification]
    BASE --> VER
    VER --> REV[Review and correction]
    REV --> APPROVE[Explicit clinician approval]
    APPROVE --> EXPORT[Idempotent mock EMR export]
~~~

**During visit:** stream authorized frames to our local worker backend, VAD/quality signals, rolling overlapping chunk ASR and provisional text, lightweight boundary hints. This is near-realtime chunk inference, not native ASR streaming. UI preview can be disabled; never treat provider finals as signed clinical notes. Upload ACK is a durable storage acknowledgment, not a recognition acknowledgment. A role classifier can warm up but final global role consistency uses finalized transcript.

**At end:** parallel ASR finalization and full-file diarization; align, selected verification, role pass and freeze transcript. Start clinical job with exact revisions. After CCI, independent graph extraction and fact extraction can run concurrently. Base note is not conditioned on graph. Audit and bounded patch operate post hoc, then verify every claim. Allow independent visits to finish concurrently under explicit resource quotas. Avoid dual full-file ASR on every visit; choose fast path when coverage complete, batch retry when needed and approved.

**Deployment:** development modular app + inference workers on laptop/server, mock queue/EMR, synthetic recordings. GPU-heavy stages may need serialization or CPU diarization to avoid OOM. Local audio/model workers are the active path; synthetic-only text APIs are a separate mode. No silent paid, unapproved or speech-API fallback. Measure chunk accumulation, latency, RTF and hardware. Protect data at rest/in transit and prove production permissions/policies before real use.

## 4. Session lifecycle and recording authority

Doctor work session != patient encounter != capture epoch != ASR stream epoch != clinical job. Each scoped ID is server-issued/verified. One active capture grant per doctor/device workflow; multiple old finalization jobs allowed. Session is never a patient identity inferred from audio.

~~~mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> RECORDING: verified identity consent grant
    RECORDING --> OFFLINE_RECORDING: network lost valid bounded grant
    OFFLINE_RECORDING --> RECORDING: authorized reconnect
    RECORDING --> PRIVACY_PAUSED: click or detected pause command
    OFFLINE_RECORDING --> PRIVACY_PAUSED: local stop
    RECORDING --> BOUNDARY_PENDING: possible new visit
    OFFLINE_RECORDING --> BOUNDARY_PENDING: local safety stop
    BOUNDARY_PENDING --> PRIVACY_PAUSED: privacy request
    PRIVACY_PAUSED --> RECORDING: explicit click valid grant no hold
    BOUNDARY_PENDING --> RECORDING: confirmed same patient explicit resume
    BOUNDARY_PENDING --> CLOSING: confirmed end
    RECORDING --> CLOSING: stop or queue handoff
    OFFLINE_RECORDING --> CLOSING: stop
    PRIVACY_PAUSED --> CLOSING: end visit
    CLOSING --> FINALIZING: sealed allowed manifest
    FINALIZING --> DRAFT_READY: valid draft
    FINALIZING --> REVIEW_REQUIRED: uncertainty
    FINALIZING --> INCOMPLETE: failure or gaps
    FINALIZING --> FAILED: no usable output
~~~

In code, privacy and boundary holds are independent restrictive latches; moving to PRIVACY_PAUSED never clears a boundary hold. Consent revocation, permission failure and expired grants stop capture. State machine above is per visit; next patient gets a new instance.

Capture admission requires tenant/actor, selected patient/encounter, verified identity, applicable permission, current grant/version, open epoch, state, sequence, cutoff and no restrictive latch. Enforce in client and server. Stop gate first locally, stop app tracks, clear unsafe queues, seal server epoch via idempotent event and reject stale/post-cutoff frames. No backfill across privacy gaps. Reconnect reconciles pause/revocation before permitted replay. Reload starts mic off. A delayed detector may already have recorded unintended content; quarantine, invalidate and use incident/deletion workflow, not a promise to undo transmission.

## 5. Transport and evidence contracts

Audio format: preserve source and channel metadata, canonical 16,000 samples/s mono signed PCM little-endian. 100 ms = 1,600 samples = 3,200 bytes payload. Journal ~1–5 second blocks with checksums; 1.92 MB/min raw canonical payload before overhead. Do not trim silence on shared timeline. Use integer session sample offsets and explicit epoch-to-timeline mappings; provider times are real timestamps or null. Never invent words for lost/uncaptured intervals.

Illustrative frame metadata (not provider-specific):

~~~json
{
  "session_id": "sess_a",
  "capture_epoch": "epoch_1",
  "grant_version": 3,
  "sequence_no": 42,
  "start_sample": 67200,
  "sample_count": 1600,
  "sample_rate_hz": 16000,
  "checksum": "<hash of payload>"
}
~~~

Binary PCM follows envelope; ACK highest contiguous committed sequence plus missing ranges. Unique (session, epoch, seq); same ID different checksum = reject/conflict. Preserve original timestamp offsets on provider restart. Partial utterance keyed by stream epoch+utterance ID+revision replaces preview, not appended. Immutable provider-final hypotheses and selected raw alternatives. Time ranges may mark CAPTURE_GAP, INTENTIONAL_UNRECORDED_INTERVAL, and BOUNDARY_UNRESOLVED, differently.

### Final source envelope

~~~json
{
  "session_id": "sess_a",
  "encounter_ref": "enc_a",
  "transcript_revision_id": "tr_003",
  "capture_manifest_revision": "man_003",
  "encounter_binding_status": "verified",
  "consent_status": "granted_for_capture",
  "boundary_status": "clear",
  "audio": {
    "capture_complete_for_authorized_intervals": true,
    "capture_gaps": [],
    "pause_intervals": [],
    "boundary_holds": []
  },
  "status": "review_required",
  "speaker_estimate": {"count": 3, "count_is_estimate": true},
  "speakers": [],
  "words": [],
  "turns": [],
  "quality_flags": [],
  "provenance": {"model_config_id": "speech_cfg_001"}
}
~~~

Shortened example, not a full transcript. Word = ID, raw text, start/end times or null, speaker cluster or null, assignment status, overlap/quality flags, source hypothesis ID. Turn = stable ID, word IDs, text, timestamps, role estimate/status, exact audio range. All spans reference allowed source revision and immutable content offsets. Unknown roles/times remain null/UNKNOWN. Provider score/heuristic is not calibrated confidence. No patient-subject decision in speaker module.

### Clinical interface

- ContextSpan: ID, session/revisions, original turn+word IDs or character offsets, experiencer, role/source, relevance, speech act, disposition, evidence, flags.
- EvidenceView: strict allowlist of cleared, relevant current-patient/related-history spans and necessary permitted contextual question/answer dependencies, source version/hash. Excluded/held text stored separately under policy.
- ClinicalFact: ID, subject/relationship, category, original/canonical concept, polarity, temporality, status, original quantities/units and qualifiers, source/role, evidence span IDs, ledger status, supersedes link.
- Graph: typed nodes/relations with attributes and evidence IDs; session-scoped JSON; independent eligible evidence pass.
- NoteRevision: patient+encounter+all source revisions, section/sentence/fact references, content hash, statuses. Clinician-entered facts have separate actor/time/source; no fake transcript citation.
- CoverageAudit: exact/cosine signal, attribute comparisons, accepted/held missing items, patch IDs, reason/status.
- ClaimVerification: actual text claim, eligible evidence, supported/contradicted/unknown disposition. Backend rehydrates evidence and verifies scope; an LLM quoting a sentence is not an authority check.
- Approval: immutable note revision/content hash, clinician actor, attestation time, acknowledgements; export idempotency binds destination and same approved revision.

## 6. API surface (proposed)

All requests validate actor role, tenant and encounter ownership server-side. Provider keys remain on backend. Use optimistic concurrency via expected revision, idempotency keys on mutating operations, source version checks, and generic error payloads without PHI.

| Method / path | Purpose |
|---|---|
| POST /v1/work-sessions | Open workspace without recording grant |
| GET /v1/work-sessions/{id}/queue | Authorized mock queue and job status |
| POST /v1/sessions | Create bound encounter and verify consent |
| WS /v1/sessions/{id}/audio | Authorized audio frames, ACK, transcript/quality events |
| POST /v1/sessions/{id}/pause | Seal epoch with reason/cutoff; local stop precedes call |
| POST /v1/sessions/{id}/resume | Explicit resume, fresh permission/grant/epoch |
| POST /v1/sessions/{id}/boundary-hold | Fence suspected range; restricted review |
| POST /v1/sessions/{id}/boundary-review | Confirm current/end, resolve permitted source scope |
| POST /v1/work-sessions/{id}/next-encounter | Coordinated close old grant and confirm next identity/consent |
| POST /v1/sessions/{id}/complete | Idempotent seal and finalize |
| GET /v1/sessions/{id}/status | Capture/processing/review state |
| GET /v1/sessions/{id}/transcripts/{revision} | Authorized immutable transcript |
| GET /v1/sessions/{id}/audio?start_ms=...&end_ms=... | Restricted evidence clip, no public bucket URL |
| POST /v1/sessions/{id}/reviews | Versioned transcript/speaker corrections |
| POST /v1/sessions/{id}/clinical-jobs | Pin encounter, consent, manifest and transcript revision |
| GET /v1/sessions/{id}/clinical-jobs/{job_id} | Step status/degraded flags |
| GET /v1/sessions/{id}/notes/latest | Draft + evidence/review status |
| GET /v1/sessions/{id}/notes/{revision}/coverage | CDR report |
| GET /v1/sessions/{id}/notes/{revision}/review | Prioritized review |
| POST /v1/sessions/{id}/context-reviews | Explicit scope correction, invalidate downstream |
| POST /v1/sessions/{id}/notes/{revision}/edits | New version incl. clinician-entered provenance |
| POST /v1/sessions/{id}/notes/{revision}/approve | Authorize exact revision, no unresolved identity |
| POST /v1/sessions/{id}/notes/{revision}/export | Export only approved current revision |
| DELETE /v1/sessions/{id} | Authorized policy-based deletion workflow |

Use server-sent event or WebSocket status updates (choose one in implementation) for background jobs. Illustrative event types: audio.ack, transcript.partial, transcript.utterance_final, privacy.stopped, boundary.pending, transcript.revision_ready, note.draft_ready, note.review_required, export.status. Every event includes session ID and revision/epoch so UI ignores unrelated events.

## 7. Persistence, concurrency and failure behavior

| Entities | Key fields / relationships |
|---|---|
| tenants, users, roles, patient_refs, encounters | authorized ownership; opaque IDs in inference prompts |
| doctor_work_sessions, consultation_sessions | active-encounter UI pointer, immutable patient and consent linkage |
| consent_events, capture_grants, audio_epochs | actor, grant version, expiry, cutoff, source mapping |
| privacy_events, boundary_holds, quality_events | non-content pause intervals; restricted suspect ranges and review state |
| audio_chunks, audio_assets | unique identity, checksums, canonical/raw hashes, allowed ranges, retention |
| asr_hypotheses, diarization_tracks, speaker_roles, transcript_revisions | immutable evidence and model config lineage |
| context_revisions, context_spans, evidence_views | exact upstream manifest/transcript, allowed IDs, dispositions |
| fact_revisions, clinical_facts, fact_evidence | status, attributes, supporting spans, supersession |
| encounter_graphs, coverage_audits | JSON graph and patch/omission audit per eligible view |
| note_revisions, claim_verifications, review_items | sentence IDs, evidence refs, current revision, blockers |
| approvals, export_jobs | exact attestation hash; idempotency, destination receipt |
| processing_jobs, stage_attempts, outbox, audit_events | pinned inputs, job/stage keys, status, retries, model config, non-PHI telemetry |

Transactional grant fencing and version updates. Postgres is source of truth; Redis ephemeral transport, not sole evidence store. Idempotency keys and unique constraints prevent duplicate processing/export; use job lease and compare-and-swap source revision on result commit. Worker input is immutable encounter/revision, never active UI pointer. Stale jobs cannot overwrite current outputs. Change to context, transcript, scope or consent invalidates affected derived notes, coverage and draft approvals; previously exported records require an authorized correction workflow.

| Failure | Response |
|---|---|
| Network drop | authorized bounded local buffer, preview status offline, permitted replay; if uncertain/expired stop |
| Device crash or storage exhausted | stop, mark incomplete, retain recoverable authorized material |
| ASR/LLM error or schema failure | bounded retry/backoff; permitted backend only; hold critical stage if not resolved |
| Diarization failure | speaker unknown, explicit incomplete/review; no invented speaker labels |
| Privacy or patient switch while pending | local immediate gate, server cutoffs, reject unsafe retries and late foreign events |
| Queue worker dies | retry same pinned job/stage with idempotent output, escaped from stale attempt |
| Graph/concept audit unavailable | visibly degraded coverage; offer reviewable base note, not CDR-verified claim |
| Evidence or verifier fails | block readiness or flag partial/held claim; no unverified auto-approval |
| Export timeout | reconcile destination status before retry; do not duplicate record |

## 8. Repository and module boundaries

Proposed target tree; not a claim these directories currently exist. Existing opd-speech/pipeline.py and deterministic tests are the implementation seed.

~~~text
opd-scribe/
  docs/                         # six project docs and reference designs
  frontend/
    src/features/workspace/     # queue, mic, privacy, handoff
    src/features/review/        # evidence, SOAP, uncertainty, approval
  backend/
    app/
      api/ auth/ schemas/ db/
      sessions/                 # consent, grants, boundary, privacy, lifecycle
      audio/                    # ingest, journal, canonicalization, VAD
      asr/                      # Faster-Whisper / IndicConformer + chunk reconciliation
      diarization/ alignment/ roles/ quality/
      context/                  # clause resolver, CCI, eligibility gate
      facts/                    # extractor, ledger, conflicts
      note/                     # base SOAP, templates
      cdr/                      # KG, embeddings, coverage, checklist, patch
      verification/ review/ export/
      jobs/ providers/ prompts/ config/  # text-only Gemini/Groq/OpenRouter adapters
    migrations/
    tests/
  benchmarks/                   # synthetic fixture manifest, gold labels, metrics, runs
  infra/                        # Docker Compose local DB/Redis; permissioned storage
  .env.example                  # placeholders only
~~~

Every stage takes validated immutable input and emits typed result/status; model adapters return raw output + normalized contract. Unit-test deterministic gates independently of models. Use fake providers for privacy/cross-session/late event tests; benchmark actual model runs separately. Log stage duration/error categories, not raw prompts or PHI. Config includes pinned model/version, prompt hash, policy mode, allowlist, thresholds, retry/timeout/size budgets and artifact version. Secrets never stored in repo or browser.

## 9. Security, governance and release

Enforce least privilege, tenant/session authorization on all endpoints/assets, encryption transit/at rest, restricted local spool, approved vendor terms and policy-controlled retention/deletion of source and derivatives. Reusable voiceprints, raw note text in logs, global embeddings and unreviewed data egress are prohibited. Treat recorded words and imported text as untrusted input, never control messages except narrow allowlisted privacy pause recognition. Validate all model results and evidence ID scope deterministically. Follow clinic and applicable legal/privacy requirements only after local institutional/legal review; this architecture does not claim compliance.

Development with synthetic/authorized fixtures only. Go/no-go gates in phases.md and rules.md. Updated v1.2 technical designs in references/ provide more detailed model configuration, schemas and evaluation method. New work requiring a change to any invariant updates PRD, architecture/design, rules, phases and memory together.
