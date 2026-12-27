> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe — Implementation Phases and Acceptance Plan

**Version:** 1.1 | **Date:** 26 December 2026 | **Status:** Roadmap, not a claim of completion

Goal: a working, safe synthetic OPD demonstration in the shortest feasible sequence, not six half-built services. Zero model training/fine-tuning. Build foundations first, measure speech, then patient isolation, clinical drafting and CDR. See PRD.md requirement IDs, architecture design.md, design.md and rules.md. The two source v1.2 specs in references/ provide original milestone details. This plan groups them into actionable phases; no fixed deadline was provided, so estimates are relative ordering, not calendar commitments.

## 1. Current status and dependencies

**27 December 2026 update (evidence in memory.md section 7).** Phases 2 to 5 are implemented and pass automated tests with fake speech and language models, including a headless-browser run. No real ASR, diarization or language model has been run, and nothing is deployed, so no phase has met its exit criteria. The table below is the earlier baseline.

| Phase | Status as of documentation baseline | Key dependency |
|---|---|---|
| 0. Repo, fixtures, contracts | Partial: two v1.2 designs, CLI prototype and tests exist | confirm environment/credentials and synthetic fixtures |
| 1. Speech baseline | Prototype only, no measured real ASR/diarization | Phase 0 and permitted model setup |
| 2. Authorized live capture & patient sessions | Planned | speech baseline, server/client contracts |
| 3. Clinical context isolation and ledger | Planned | immutable transcript and manifest |
| 4. Base SOAP and CDR | Planned | eligible evidence/fact ledger |
| 5. Verification, review, mock EMR | Planned | base and revision output |
| 6. End-to-end evaluation, readiness demo | Planned | P0 tests/phases above |
| 7. Future enhancements | Deferred | measured MVP, approval, explicit new scope |

“Prototype” means code sampled locally but not end-to-end validated. Only mark done when exit criteria and test evidence exist in memory.md. Earlier documents called speech Phase 1 and clinical Phase 2; here Phase 0–7 are implementation milestones, not contradictory research stages.

## 2. Phase 0: Foundation and synthetic benchmark corpus

**Objective:** reproducible work without real PHI. PRD R01/R16 groundwork.

Tasks:
- Inspect existing opd-speech/pipeline.py, requirements, tests and README. Preserve source prototype, refactor only with tests.
- Set Python 3.11/3.12 environment, FFmpeg, compatible Torch/TorchCodec/CTranslate2, browser dev and model credentials via .env.example placeholders. Verify actual API/model versions and permitted mode. No secret in repo.
- Initialize target modules, Pydantic contracts for session/frame/word/turn/source revision/quality, model adapter interfaces, config versioning, error types. Docker Compose local Postgres/Redis if needed, fixtures only.
- Create synthetic/role-play recordings with consent of actors: Telugu, Hindi, Indian English, intra-sentence code mix, one through five-plus voices, re-entry, overlap, soft speech, noise, key medical terms, short negatives, quantity/unit and corrections. Add sequential visits, interruptions and private intervals. Store gold annotations separately (word/turn times, speaker IDs/roles, subject/span, fact qualifiers, eligible reference note, scope/consent/transition events). No patient data in repo.
- Split development vs locked evaluation by encounter/speaker and ideally environment. Define language normalization for WER/CER without erasing numbers, negation or source text. Mark genuinely inaudible reference unknown. Record hardware/provider/prompt/config/version in run manifest.

Exit: fixture schema and consent policy agreed; deterministic tests run, labeled evaluation format valid, environment/model availability recorded. If keys/weights absent, continue with mock adapters and identify blocked integrations; no claimed live benchmark.

## 3. Phase 1: Best feasible speech-to-text pipeline (R06–R09)

### 1A. Audio + ASR baseline
- Preserve original, canonical 16 kHz PCM and sample map; test FFmpeg and gap handling.
- Implement/verify local Faster-Whisper Large-v3 primary adapter with word timestamps, then AI4Bharat IndicConformer-600M multilingual required challenger using CTC/RNNT and appropriate explicit language. Same Telugu-English and Hindi-English code-mixed clips plus monolingual controls, compare Faster-Whisper auto/te/hi hints and rolling chunks vs batch. No Saaras or Groq ASR in current MVP.
- Normalize partial/final response shape, word timings/nulls, hypotheses/provenance. Prevent duplicated partials; log non-PHI event metadata.
- Benchmark both on identical clips (noise, Telugu-English/Hindi-English, drugs, numbers/units, negation, speaker transitions) with locked labels; compare WER/CER, critical-token accuracy, missing speech/word-time coverage, RTF, p95 latency, CPU/GPU memory and compute. Challenger lacks assumed word timestamps: validate native support or independent forced alignment, otherwise null/hold attribution. Select final candidate based on critical error, code-mix fidelity, alignment compatibility and hardware, not general claims.

### 1B. Diarization + alignment
- Full-session pyannote Community-1 unknown count; regular/exclusive tracks, deterministic intersection and overlap abstention.
- Initial coverage >=0.65, margin >=0.20; evaluate and configure threshold. Turn grouping, preserve unassigned/untimed text, report speaker-count error, DER, attributed WER.
- Test same voice re-entry, similar voices and simultaneous speech; no two-speaker assumption. Keep timing maps for gaps/epochs.

### 1C. Quality and role identification
- VAD/diarizer speech missing words, capture gaps, critical token discrepancy; targeted permitted re-ASR and candidate reconciliation. Never cross unauthorized/private/held ranges.
- Context-role prompt with SPK tokens, 3–6 prior turns, quality-weighted global votes, unknown and manual override. No BERT fine-tuning or custom ASR.
- Freeze transcript revision, exact word/turn IDs, original source and flags. Validate schemas and evidence mapping.

Exit: working batch baseline on synthetic audio; actual model benchmark report if available; attributions and raw provenance verified, known limitations visible. Full end-to-end API/mic/model test required for claiming actual functional ASR pipeline. Baseline ranking not a promise that the top candidate is clinically safe.

## 4. Phase 2: Authorized live capture and session management (R01–R05, R16–R17)

### 2A. Minimal capture and backend
- Implement local chunk inference queue using VAD-assisted overlapping windows, timing offsets and reconciliation; benchmark preview delay and final batch. No native speech API WebSocket; browser-to-backend WebSocket still transports authorized frames.
- FastAPI auth/tenant/encounter, mock OPD queue, consent/manual-mode flow, grant and epoch state, secure storage, audio ingest WebSocket, ACK/dedupe/reconnect, bounded offline capture and error states.
- Minimal React/Next workspace, capture gate AudioWorklet, persistent actual recording state, provisional preview optional, finish and background jobs.
- Implement pinned worker state/idempotency; one active capture grant per doctor/device workflow, multiple allowed finalization jobs.

### 2B. True incognito (P0 before real recording demo)
- Click/keyboard local stop, track release, cutoff, clear post-cutoff buffers and pre-roll, seal server grant, stop provider forwarding.
- Narrow voice pause command implementation during authorized capture using available approved pretrained command recognizer/ASR. Report latency and unsupported language cases; always retain click.
- Explicit click resume with fresh valid epoch/grant, no auto-resume after crash/reconnect/next patient. Intentional gap metadata only. Consent refusal/manual-only.

### 2C. Handoff and automatic boundary hints
- Explicit queue switch / finish fences old session, triggers async finalize. Next patient confirmation + consent opens new session. No active mic between visits.
- Lightweight boundary hints from authorized ASR/VAD/provisional speaker metadata; structured LLM candidate enum, no identity guess. Possible transition pauses and holds suspect range; doctor resolves. Restrict and invalidate late contaminated outputs. CCI still needed for nurse interruption.
- State tests for concurrent A/B, old provider finals, offline pause/reconnect, straddling cutoff, consent revocation, stale callbacks and boundary uncertainty.

Exit: end-to-end simulated capture-to-transcript with per-session isolation; no private post-cutoff samples in deterministic client/storage/transport/provider-mock tests; unknown identity/consent cannot start. Verify real mic and permission behavior separately from mocked controls. No real model output leakage from old visit. Report boundary detector delay/false alarm/miss rates; do not claim zero model errors.

## 5. Phase 3: Consultation Context Isolation and fact ledger (R10–R11)

- Implement common text-only Gemini free / Groq / OpenRouter adapters (can begin in Phase 1C for roles/boundary). Model IDs configured and pinned per task, free quota only, server secret keys, structured JSON validation, retry/allowlisted synthetic fallback and quota-exhaustion statuses; no patient data or paid fallback. Test provider policy block, malformed output, quota 429 and no permitted provider.
- Consume pinned verified capture-manifest + immutable transcript. Reject held/private ranges for ordinary clinical generation. Define stable clause/evidence spans.
- Implement structured CCI resolver, per-clause dispositions, discourse state and independent attribution verifier using existing LLM; validate all IDs/ranges and complete span accounting. Manual/held paths.
- Store immutable eligible view; separate restricted audit/review. Explicit family/history relationship, staff about A vs staff about B, return cues, mixed clauses, ambiguous pronoun.
- Implement fact schema and clinical extraction, source/role/status, polarity, qualifiers, validation, correction/supersession, conflicting values and manual entry. Pin each output to evidence revision.
- Fixtures: “tablet 500” (unknown drug/unit), denied symptom, tentative diagnosis, past vs now, conditional plan, clinician correction, unrelated background, prompt injection, unknown source.

Exit: synthetic CCI and ledger tests show held, other-patient and private IDs structurally unavailable downstream; exact values and qualifiers preserved. Human-labeled eligible vs excluded judgments scored, abstention and false exclusions reported. CCI model can still err; independent checks/clinician remain.

## 6. Phase 4: Base SOAP + gated CDR (R12–R13)

- Draft concise SOAP from ledger and allowed context, no forced normal fields; actual claim+fact references, keep base revision.
- Build parallel independent KOSMOS-style KG using eligible source only; typed JSON nodes/edges/attributes and source IDs.
- Draft concept/claim extraction; frozen SapBERT CPU, CLS normalized cosine 0.80 initial; compare exact vs semantic. Check attributes and ledger coverage; nonessential/contradicted/uncertain/ineligible appropriately route.
- Build evidence checklist and bounded versioned patch. Validate new graph-derived facts as normal; no unrelated changes, no guessed qualifiers or privacy recovery. Preserve base vs revised diff.
- Evaluate plain eligible LLM vs ledger draft vs original node-level CDR vs gated CDR. Eligible claim/concept recall, precision, F1, unsupported added claims, critical errors, review burden, latency/cost. Human annotations, separate unavailable-from-transcript strata.

Exit: recover deliberately omitted supported concepts/attributes on fixtures without structurally accepted foreign/held evidence. Report measured delta and false additions; if CDR harms support or burden, ship omission suggestions/review-only rather than automatic patches. No graph DB, extra training or external medical RAG.

## 7. Phase 5: Whole-note verification and doctor review (R14–R15, R18)

- Verify actual note claims including unchanged base statements against eligible transcript/attested clinician entry: deterministic scope/qualifiers/IDs plus bounded semantic verifier. Unsupported or unresolved high-impact facts blocked/held. No false “verified” on unavailable stage.
- Build review UI: selected encounter/recording status, SOAP editor, uncertainty cards, allowed source replay, CDR diff, transcript and subject correction, manual entries. Evidence-only privacy marker.
- Immutable corrections/edit versions, rerun descendants on changed manifest/context, compare-and-swap approval exact revision/hash, actor/time/audit.
- Authorized mock EMR export and note history; idempotent destination receipt, timeout reconciliation. Previously exported correction workflow; no real integration.
- Add a quick doctor workflow feedback loop, note editing shortcuts and template preferences only once invariants pass.

Exit: approved synthetic note has traceable source or clinician entry per claim; clinician can reject/edit/review, stale/foreign/unresolved versions cannot approve or export; duplicate export prevented; no external clinical write.

## 8. Phase 6: End-to-end demo and release readiness

Use a short scripted demo with fictional A and B:
1. Start A verified consented visit, Telugu-English symptoms, staff interruption about B, A-related update, family history and explicit correction.
2. Pause via button/voice path, show real capture gate; demonstrate local off and deliberate click resume, no private data in mock provider/ledger.
3. Forget explicit stop or choose next; demonstrate suspected boundary/confirmation, A finalization in background and B separately verified.
4. Show diarization and original word-to-source links; flag unclear quantity.
5. Show A base draft missing supported cough, independent KG/CDR checklist, patch and final verification; no B data, no privacy claim. Review and mock approve/export exact revision.
6. Inject network/drop/stale events and demonstrate recoverable/incomplete states, no patient data mixing.
7. Present actual metrics + limitations; if actual model integration unavailable, explicitly label mock fixture replay.

**MVP acceptance matrix (minimum):**

| Test | Required outcome |
|---|---|
| 1–5+ speakers, overlap/re-entry | estimated count, speaker IDs or abstention; no hard pair |
| Mixed languages, noise, soft no, numbers/units | original text or explicit uncertainties with sources |
| Queue handoff while old worker completes | immutable A vs B writes/contexts; stale result rejected |
| Nurse about B vs nurse about A, mixed clause and family history | correct routing/hold; no structural ineligible evidence |
| Possible end or silence/new speaker | no inferred identity; conservative confirmation |
| Privacy pause while offline, cutoff, reload/reconnect | no post-cutoff private data accepted/storage/transport, no auto-resume |
| Voice pause command | measured recognition/latency; click immediate; no voice resume with mic off |
| Missing/uncertain permission | mic stays off; manual note mode |
| Conflicting medication/duration, negation/conditional plan | retain qualifiers, explicit correction or review |
| Unsupported KG node, wrong subject similarity, missing duration | reject/hold or valid qualifier-specific patch |
| Missing unspoken exam or private interval | no invented finding; manual provenance allowed |
| Source ID fabrication/prompt injection | reject, no tool authority or unauthorized output |
| Changed source after draft/approval | invalidate stale result, new review; exported correction workflow |
| Provider timeout, invalid JSON, queue failure | bounded retry/explicit degraded/failed states |
| Unauthorized playback/export, duplicate export | deny, no wrong patient or duplicate receipt |

No P0 shortcut. Deterministic suite must show zero cross-session breaches, accepted held/out-of-scope or fabricated source refs, private post-cutoff payloads and stale/duplicate signoff/export. These are test gates, not real-world guarantees. Evaluate model-based leakage, boundary recall, false pauses, ASR/diarization/role accuracy, eligible claim metrics and CDR delta vs base on locked fixtures with confidence intervals/detailed cases if feasible. Measure first partial, utterance final, speech stop-to-draft and clinical stop-to-note p50/p95, cost, active review time. Existing proposed targets in PRD (not measured). Obtain clinician feedback and review any potential real data pilot separately.

## 9. Phase 7: Deferred

- Live streaming diarization with measured capacity (e.g., available NVIDIA/NeMo checkpoint), extra Indian languages, local wake-word voice resume with separate privacy semantics, hardware options.
- Specialty templates, additional authorized EMR integration/FHIR profile, properly sourced reports or multimodal observations if clinic approves.
- Model comparison/independent verifier, graph extraction improvements, clinical ontology mapping with license. Training explicitly out of scope unless user later changes constraint.
- Production infrastructure, tenancy scale, data retention/policy, security testing and real-world clinical validation after formal go/no-go. No real clinical deployment implied by synthetic demo.

## 10. Implementation handoff checklist

Start now: Phase 0 environment/fixtures then Phase 1 baseline (existing CLI). Parallel work only where independent and no unsafe shortcut. Use mocks when provider blocked, do not invent API responses as measured results. After each milestone update memory.md: status, changed files, commands, observed results, limitations and next step. Track PRD R IDs and rules S IDs in issues and test names. Keep the synchronized v1.2 reference designs as detailed supporting specification; record subsequent changes as explicit revisions.
