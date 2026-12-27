> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe — Product Requirements Document

**Version:** 1.1 | **Date:** 26 December 2026 | **Status:** Approved direction from discussion; proposed MVP specification, not clinical validation

**Companion documents:** [Architecture](architecture%20design.md), [Design](design.md), [Rules](rules.md), [Phases](phases.md), [Memory](memory.md).

> Amendment, 27 December 2026 (user-approved): see memory.md section 7 for the changes to the provider budget, job queue, web stack and ASR candidates. Where this document differs, section 7 applies.

## 1. Problem and product thesis

In a busy Indian outpatient department (OPD), appointments may last only a few minutes. Doctors must listen, examine, explain, prescribe, coordinate staff and write notes. A scribe that generates fluent notes but introduces mistakes, requires constant attention, delays the next patient or violates privacy creates more work than it saves.

Build an ambient clinical documentation assistant a doctor would choose to use again tomorrow. It listens only with permission, understands multilingual and multi-speaker encounters, produces an evidence-grounded draft, recovers important omissions, and lets the clinician edit and approve. It is not a diagnostic or treatment recommendation system. The doctor remains the author and accountable reviewer of the final record.

Our differentiation is not a chat interface or a generic speech-to-summary prompt. It is a traceable workflow that separates **what was heard, who said it, whom it concerns, what was documented, and what is still missing**.

## 2. Users and environment

| User | Need | Boundary |
|---|---|---|
| General physician / OPD doctor (primary) | Quickly start a visit, focus on patient, receive editable concise note | Must confirm identity/consent and approve the exact record |
| Patient (primary beneficiary) | Be heard accurately; know when recording; decline or pause without explanation | Patient privacy and correct attribution override completeness |
| Nurse, receptionist or authorized assistant | Coordinate queue and provide relevant context | Cannot approve notes as clinician; should see only role-authorized data |
| Caregiver / interpreter / family | Supply history or translate | New speaker is not automatically a new patient; consent policy applies |
| Administrator / clinic owner | Configure retention, provider permission, user roles and audit | No unrestricted patient transcript access by default |

MVP assumption: single clinic, general outpatient consultations, one doctor workstation, mock OPD queue and mock EMR; multiple logically isolated users/sessions tested. Ordinary laptop/desktop microphone or external USB microphone. Telugu, Hindi, Indian English and code-mixing are first evaluation targets; other languages are future expansion after validation. No specific GPU, provider subscription, live EMR or patient data access is assumed.

## 2.1 Approved model selection (revision 1.1)

Local Faster-Whisper Large-v3 (CTranslate2) is the user-approved initial primary ASR. AI4Bharat IndicConformer-600M multilingual is the user-approved required local challenger, not a second mandatory pass on every visit. Compare both on the same Telugu-English and Hindi-English code-mixed recordings before declaring a winner. No Saaras, Groq ASR, or other speech API in the active MVP path.

Use Silero VAD, FFmpeg normalization and local pyannote Community-1 as before. Near-realtime preview comes from overlapping local chunk inference, not a native ASR WebSocket; benchmark chunk latency and timestamps. IndicConformer must pass timing/coverage checks before it can replace Faster-Whisper in speaker-attributed transcription. Frozen SapBERT remains the CDR semantic matcher. Actual SOAP generation, CDR revision and clinical extraction use LLMs, not a separately trained note model.

**Provider policy (synthetic development only):** Google Gemini free-tier API, Groq and OpenRouter are the selected text LLM providers behind a single typed adapter/router. Use an explicitly allowed free-quota model ID per task, configure keys server-side, validate output schemas and evidence, track model/prompt version, quota and retry budget. Exact free-tier availability, limits and model IDs are account- and time-dependent; no paid fallback or auto-discovered unapproved model. On timeout, rate limit, invalid output or exhausted quota, retry briefly or switch only to an approved synthetic-data provider/model that supports the task; otherwise return explicit degraded/review-required status. Do not send actual patient records, clinical practice requests, private audio or sensitive details to these free endpoints. Gemini Developer API terms restrict clinical practice and confidential/personal data in free services; Groq/OpenRouter policies also need separate review. For actual clinical use require separately authorized deployment (potentially fully local), permitted processing terms and clinician validation; no automatic free-API fallback.

The default MVP has no mandatory paid API or model-training cost; local compute, power, hosting and free-quota limitations still exist. Model winners and throughput remain unmeasured.

## 3. Goals and non-goals

### Goals

- Reduce active documentation time and avoid delaying the next visit; compare against a clinician's manual workflow.
- Produce a usable multilingual, timestamped, speaker-attributed transcript without assuming two speakers.
- Keep patient identity, recording permission, speaker roles and clinical subject distinct.
- Preserve critical medical details, uncertainty, negation, family history, times, quantities, units, explicit corrections and decision status.
- Use knowledge graph coverage-directed revision (CDR) to identify missing eligible facts without silently inventing evidence.
- Make the draft auditable with source replay, original wording and uncertainty flags.
- Support one coordinated patient handoff with true incognito microphone pause, reliable recovery and asynchronous processing.
- Zero model training or fine-tuning for the MVP; use pretrained models, configuration, prompts, deterministic guards and evaluation.

### Non-goals

- No autonomous diagnosis, treatment recommendation, prescription generation, order placement, triage or medical advice.
- No patient identification by biometrics, voiceprint, inferred name or demographics.
- No always-on recording between consultations or automatic new-patient recording without identity and consent. (27 December 2026: a spoken "Hey Scribe" may start a visit. The wake word is recognised on the device, so nothing is recorded or sent between consultations.)
- No reconstruction of unspoken exams, private discussions, lost audio or unsupported medications.
- No real EMR write, billing, insurance, specialty guideline RAG, cross-patient analytics, mobile app or live multimodal sensing in first demo.
- No promise of perfect transcription, diarization, CDR recall, legal compliance or readiness for real patient use.

## 4. Main journey

1. Doctor signs in and opens the OPD workspace. Queue shows next patient and previous draft status. Microphone is off.
2. Select/confirm a unique patient encounter and recording permission. If consent is refused or uncertain, stay in manual note mode. Verify microphone status.
3. Begin recording with one coordinated action and a persistent recording indicator. Doctor focuses on conversation; live transcript is optional and provisional.
4. A nurse or caregiver may join. Speaker diarization estimates voice identities, and context isolation later determines the patient being discussed. Do not exclude a nurse purely because of role.
5. Patient requests privacy; doctor clicks incognito or uses an enabled voice-pause command. Capture stops, microphone tracks close, private content is not journaled/uploaded, and a clear pause indicator stays visible. Click resume only after identity/consent still valid.
6. Doctor finishes or selects the next patient. Old capture grant closes; plausible unconfirmed boundaries stop capture and hold suspect evidence. Next session requires separate verified identity and consent, not voice recognition or a topic guess. Old note generation can continue in background.
7. Review the editable SOAP draft, prioritized uncertainty, evidence links and CDR additions. Doctor can replay permitted source snippets, correct transcript or attribution, or enter observations manually. Missing findings stay missing.
8. Approve exact final revision after resolving identity/critical blockers and acknowledging relevant gaps. Save to mock EMR. Old jobs cannot mutate another patient's note.

## 5. Functional requirements and acceptance

P0 = mandatory for release/demo gate. P1 = useful after safe MVP. P2 = explicitly deferred. Numbers below are requirements to test, not delivered capability.

| ID | Priority | Requirement | Acceptance / evidence |
|---|---|---|---|
| R01 | P0 | Authorized patient/encounter, recording consent, manual-only mode | Unknown identity, refused/revoked consent and expired grant cannot start recorder; verify server IDs |
| R02 | P0 | Persistent doctor workspace and coordinated next-patient handoff | Prior visit seals while next verified visit starts without waiting for finalization; no leaked context |
| R03 | P0 | Real capture, visible recording state, durable permitted spool, explicit gaps | Outage, duplicate/out-of-order frames, tab crash and device failure fixture; no silent loss |
| R04 | P0 | True privacy/incognito: click pause, voice pause when enabled, explicit click resume | App capture closes locally without network; zero private post-cutoff samples in journal/network/provider mocks; no automatic resume |
| R05 | P0 | Possible consultation boundary detection | Test consecutive visits, silence, nurse/caregiver arrival, new symptoms; suspect content held; no AI patient selection |
| R06 | P0 | Code-mixed live ASR plus finalized original-language transcript | Partial updates replace, finals versioned; original wording/timings available; critical term and language metrics reported |
| R07 | P0 | Unknown-count diarization and alignment | One through five-plus speakers, re-entry, similar voices, simultaneous speech; unknown labels on ambiguity, not forced pair |
| R08 | P0 | Contextual role estimation, abstention and correction | Doctor/patient/caregiver/staff/other/unknown; manual correction supported; no inferred patient identity |
| R09 | P0 | Quality checks, targeted retranscription, uncertainty review | Gaps, clipping, negations, medication names, units and inconsistent numbers flagged; alternatives preserve original |
| R10 | P0 | Consultation Context Isolation (CCI) | Patient A/B interruptions, family history, mixed clauses and unclear referents; only authorized eligible spans downstream |
| R11 | P0 | Atomic fact ledger | Source, experiencer, status, negation, time, quantity, unit, laterality, conditional plans and supersession preserved |
| R12 | P0 | Concise editable SOAP note | No forced fields, unsupported diagnosis or treatment; each AI-generated claim traceable |
| R13 | P0 | CDR independent KG, concept/fact coverage and verified patch | Base vs CDR evaluation; recover supported eligible omissions, no private/held/other-patient claim |
| R14 | P0 | Final whole-note factuality and evidence verification | Invented IDs, mismatched numbers/subject, unsupported claims and stale source blocked or held visibly |
| R15 | P0 | Clinician review, edits, exact-revision approval, mock EMR | Concurrency/update conflicts invalidate approval; signed note not overwritten; export idempotent |
| R16 | P0 | Role-scoped access, provider allowlist, secure retention/deletion | Unauthorized read/replay/export denied; no PHI in generic logs; deletion workflow test |
| R17 | P0 | Background jobs and transparent processing/error states | A/B simultaneous completion with session fencing; recover permitted work, no fake complete |
| R18 | P1 | Template preferences, keyboard navigation, print/copy approved note | No change to evidence coverage or sign-off requirement |
| R19 | P0 | Local ASR, benchmark required challenger and configure free-quota text LLM router for synthetic data | Same paired Telugu-English/Hindi-English clips, timestamp and critical-token quality; no paid/speech API fallback; real patient processing blocked on free endpoints |
| R20 | P2 | Streaming diarization, voice resume, additional models/languages, authorized FHIR integration | Separate validation and permission; not required for MVP |

## 6. Detailed edge-case requirements

| Situation | Expected behavior |
|---|---|
| Nurse discusses Patient B while doctor sees A | CCI labels B clauses OTHER_PATIENT; doctor's response about B also excluded; reassess return to A |
| Nurse reports a result for A | Keep if patient scope, source and relevance are supported |
| New family member/interpreter enters | Estimate additional voice/role; never switch record purely because voice changed |
| Father has diabetes | Related history with relationship; do not assert patient's diabetes |
| “Tablet 500” | Preserve spoken 500; unknown medicine and unit unless actually spoken/established; review, never invent mg |
| “No chest pain”, “could be viral”, or conditional follow-up | Retain negation, tentative assessment or conditional status |
| Clinician changes plan or corrects “two days” to “three days” | Explicit supersession with history; unresolved conflict if correction unclear |
| Exam/vital not spoken | Leave undocumented or clinician-entered; no assumed normal values |
| Low-volume or overlapping speech | Preserve permitted recording, mark unclear/missing, replay/retry only authorized evidence |
| Next patient begins without old stop | Possible transition stops capture, suspect interval held; no automatic patient selection or reassignment |
| Patient asks for privacy mid-visit | Actual mic stop; no hidden recording, reconnection or pre-roll; keep only non-content interval metadata |
| Voice resume while mic off | Cannot hear it; click resume. Optional future local detector is not true mic-off privacy |
| Consent refused or another party unwilling | Do not begin/continue recording until approved permission is established; manual documentation |
| Internet drop or application reload | Keep only authorized bounded offline capture if grant valid; recover permitted data, report losses; no silent mic restart |
| Doctor moves to B while A generates | A job pinned to A; B starts with separate context/grant; previous drafts accessible in authorized queue |
| New evidence invalidates approved note | Block unpublished stale version; already exported record requires authorized correction, never silent overwrite |
| CDR sees concept but not duration / polarity | Attribute-level audit detects missing or contradicted qualifier; no duplicate contradictory sentence |
| Note contains plausible unsupported clinical fact | Remove or hold; never use general medical knowledge as encounter evidence |

## 7. Experience and workflow priorities

Use a calm, compact desktop-first workspace with patient identity, recording state, privacy control and next-patient action always visible. The clinician should not need to watch live words. Provide the review editor with evidence on demand, small number of meaningful status labels and prioritized blockers; do not bury significant identity/medication uncertainty under a high confidence badge. Never display another patient's excluded clinical detail in ordinary note review. Allow manual entry when recording is unavailable or unwanted.

Use generic fictional patients in demo. All generated content is labeled draft until doctor approval. The system can show “recording paused for part of visit,” but not force disclosure of the reason or pretend the missing interval was captured.

## 8. Outcome measures and launch goals

Measure on a locked, labeled synthetic/role-play OPD evaluation set and separate permitted clinician-reviewed examples. Use per-encounter results and distributions, not only pooled averages.

| Measure | Proposed target / method |
|---|---|
| Active documentation effort | Compare median doctor interaction/review time against manual notes; report edits/replays and workflow burden |
| First preview / finalized utterance | Measure p50/p95 including local chunk accumulation and compute; former 1.5/2.5 s goals aspirational, not promised |
| Stop-to-editable speech draft | p95 <= 15 s for <= 5-minute visits with adequate local chunk coverage; local batch may take longer |
| Stop-to-editable clinical note | Measure p50/p95 and component breakdown; provisional demo goal <= 30 s for typical short visit, revise after benchmark |
| Speech quality | WER/CER by language, critical-token exactness, speech coverage, missed short negatives, DER/speaker-attributed WER and role precision/recall plus abstention |
| Boundary and context | Detection delay, false pauses, hold rate, eligible-span precision/recall, wrong-subject fact/leakage rate |
| Clinical fidelity and completeness | Human-checked eligible claim precision/recall, qualifier correctness, unsupported additions and corrections; report CDR delta, F1 and review burden |
| Deterministic safety gates | Zero violations in cross-session authorization, held evidence, fabricated source IDs, cutoff/privacy, stale approval and duplicate export regression cases |
| Clinician adoption | Repeat-use intent, structured feedback, manual workflow comparison; no unsupported adoption claims |

Targets are proposed engineering acceptance criteria; no measured production performance yet. A zero-failure synthetic test suite is not evidence of zero real-world risk. Do not deploy real clinical use without clinic approval, consent/data safeguards, clinical validation and a verified provider arrangement.

## 9. Release scope and decisions pending

Must build speech baseline first; do not build fancy frontend/agents while core critical tokens and source provenance fail. Then add authorized capture/handoff, clinical isolation, ledger, SOAP, gated CDR and review. See phases.md. Keep optional features out of the demo critical path.

Pending: clinic recording/retention policy; approved cloud or local provider and hardware; doctor workflow validation; exact template preference; actual ASR benchmark winner; supported language coverage; real EMR adapter/profile. Until resolved, use synthetic fixtures, configurable providers, mock queue and mock EMR.

For the complete research lineage and original engineering requirements, see memory.md and the two v1.2 reference designs bundled in references/.
