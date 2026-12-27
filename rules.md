> **Superseded on 27 December 2026.** This describes the earlier SOAP-note design. The product is now Parcha, a conversation-to-prescription tool: see README.md, ASSUMPTIONS.md and section 8 of memory.md. Kept for the research behind it.

# OPD Doctor Scribe — Mandatory Engineering and Safety Rules

**Version:** 1.1 | **Date:** 26 December 2026 | **Applies to:** humans, coding agents, application modules, tests and deployment.

Read PRD.md, architecture design.md, design.md, phases.md and memory.md before implementation. These are project constraints, not a legal-compliance certificate. Patient identity, permission, evidence and safety outrank feature scope or deadline. If a gate fails, narrow the demo instead of bypassing controls.

## 1. Scope and honest reporting

- S01. Documentation assistant only; no autonomous diagnosis, prescriptions, treatment recommendation, medical advice, orders or triage. Document clinician-stated decisions with source and qualifiers.
- S02. Zero new model training/fine-tuning, LoRA/PEFT, custom training corpus or trained role head in MVP. Use pretrained frozen models, bounded prompts, rules and benchmarking.
- S03. Do not claim 100% transcription accuracy, clinical safety, regulatory compliance, perfect privacy, adoption or production readiness. Distinguish model results from research-reported and project-measured outcomes.
- S04. Synthetic/role-play data only for free Gemini/Groq/OpenRouter text APIs. Real patient processing requires separate authorized clinical/local deployment, institutional, privacy, vendor and clinician approval. No Gemini Developer API in clinical practice; no sensitive/confidential inputs to free API.

## 2. Identity, permission and patient boundary

- S05. Doctor workspace != encounter != session != capture epoch != ASR stream/job. Open app is not an always-on microphone grant. Capture only with verified identity, permission, current grant, open epoch and no privacy/boundary latch.
- S06. Authenticate and authorize actor, tenant, patient/encounter and session on every operation. UUID/URL alone not permission. Worker pins immutable source and destination; never resolves mutable UI current patient at commit.
- S07. Never identify a patient by voiceprint, conversational role, topic, name alone or LLM guess. A new speaker is not automatically a new patient. Separate verified queue selection/consent per visit.
- S08. Suspected transition stops capture and holds ambiguous source; confirm identity and scope. If detected late, restrict data, invalidate outputs and follow incident/deletion policy. Never transfer held audio to B or create patient identity by model.
- S09. CCI resolves within-visit subject, not capture authorization. A verified session does not prove every utterance concerns its patient. Close old capture grant before new visit, new context/speaker scope, independent background finalization.

## 3. Privacy/incognito

- S10. Click pause closes client capture gate and stops application mic tracks without waiting for internet/server. Do not hide text, mute playback or keep recording into buffers.
- S11. Cutoff and epoch seal: drop/hold ambiguous/post-cutoff chunks, clear pre-roll and unsafe resend queues. Only strictly allowed pre-cutoff frames may be replayed if policy permits. No private samples kept, sent to ASR/VAD/diarizer/LLM, logged or flushed after resume.
- S12. Persist restrictive latches across reload, reconnect, outage, retry and queue switch. Reconcile pause/revocation before replay. Unknown or expired grant -> off; no auto-resume; privacy does not clear boundary hold.
- S13. Voice pause during authorized capture is narrowly allowlisted, tested and visibly acknowledged; recognition delay exists. Click is immediate path. True mic-off cannot hear resume, so deliberate click only with valid identity/consent. Optional future wake-word listener separately opted in and honestly labeled.
- S14. Track non-content interval metadata, never reason narrative. UI state reflects actual app mic; other devices outside control. Previously transmitted material cannot guaranteed be recalled; authorized restriction/deletion workflow.
- S15. Consent refusal or revocation and missing required participant permission -> no recording/manual mode. Never infer private or uncaptured content. Separately attested clinician entry allowed.

## 4. Source and speech integrity

- S16. Preserve authorized raw audio/provider hypotheses/word IDs/timestamps as immutable versioned evidence subject to authorized deletion. No fluent LLM overwrite.
- S17. VAD cue not speech deletion. No invented timestamp, padding as actual speech, fabricated confidence, drug/number/unit guess or unsupported translation. Keep original Unicode and code-mix.
- S18. Unknown speaker count estimated, not forced doctor + patient. Keep acoustic cluster, source role, named identity and medical subject distinct. Overlap, ambiguous timing or role -> UNKNOWN/hold; no nearest-speaker or identity guess.
- S19. High-impact disagreement (medicine, quantity, unit, negation, duration, laterality) requires permitted source replay/retry or review. Preserve alternative evidence. Retry never crosses held/private/encounter ranges.
- S20. ASR provider-final, model agreement, coverage heuristic or confidence do not establish truth. No reusable cross-visit voiceprints.

## 5. Clinical eligibility, ledger and CDR

- S20a. Primary ASR: local Faster-Whisper Large-v3. Required challenger: local AI4Bharat IndicConformer-600M on matched Telugu-English/Hindi-English fixtures. No mandatory speech API (including Saaras and Groq speech API); no claims of native streaming or unsupported timestamp capabilities. Missing time stays null or independently validated aligned evidence; never invent timing.
- S21. Resolve subjects at clause level with question/answer context; CURRENT_PATIENT or relevant RELATED_HISTORY only candidate eligible categories. OTHER_PATIENT/UNRELATED excluded; UNCERTAIN held. Preserve family relationship.
- S22. Clinical extractors, base SOAP, KG, CDR and verifier receive only cleared eligible view and appropriate clinician entries. Enforce scope in repository/adapter, not just prompt. Restricted excluded/held evidence separate.
- S23. Strict schema validation (Pydantic/equivalent), enums, exact IDs, ownership, source revision/offset/cutoff. Rehydrate evidence server-side. Reject fabricated or foreign IDs and malformed responses; bounded retry or fail closed.
- S24. Preserve subject, source authority, original concept, exact units/values, polarity, temporal qualifiers, uncertainty, status, relation. Questions not asserted facts, patient report not clinician measurement, proposed not confirmed, conditional not completed. “Tablet 500” does not imply mg or medicine name.
- S25. Explicit correction links supersession; conflicting statements unresolved without evidence. Never last-mention-win or erase history. No unspoken normal findings or compulsory SOAP completion.
- S26. Base SOAP independent of KG. CDR graph only from eligible recorded facts. SapBERT 0.80 is starting concept similarity not clinical entailment. Add attribute and ledger coverage; don't assume graph complete or use absence as proof.
- S27. Bounded verified patch only relevant missing supported facts, preserve other content. Same CCI/ledger and evidence validation for graph-derived facts. No other-patient or private material and no beyond-transcript reconstruction. Unsupported contradiction -> correct/hold, not append opposite.
- S28. Verify actual complete revised note against eligible evidence and distinct clinician-entered source. LLM judge not ground truth; semantic check plus deterministic qualifiers/IDs. If audit unavailable, mark degraded and offer review; no verified or automatically approved status.
- S29. Source revisions immutable, provenance of base/revised diff and clinician edits preserved. Clinician-entered information never fake transcript citation. No unsupported facts even if medically plausible.

## 6. Review and export

- S30. All AI output drafts until explicit authorized clinician attestation of exact current revision/content hash. Verify listed encounter and permission. Unresolved material identity/boundary/unsupported critical details block approval. Document acknowledged limitations without fabricating content.
- S31. Transcript, context, consent or boundary correction creates new eligible revision and invalidates derived drafts/approvals. Fence stale jobs. Already exported record requires authorized correction, not silent overwrite.
- S32. Export only approved current revision with verified destination/patient, idempotency and receipt. On uncertain result reconcile before retry. No live EMR integration or automated clinical writes in MVP.
- S33. UI persistent encounter/recording status and privacy button, next-patient handoff, prioritized review, no exposed other-patient details, fake confidence or hidden error states.

## 7. Security, policy and resilience

- S34. Tenant/session access isolation, least privilege, protected source playback, encrypted transport/storage, bounded local spool, approved vendor terms/credentials. Local-only means no cloud processing or fallback/telemetry upload.
- S35. No secrets, PHI, recordings, prompts, clinical detail in Git, generic logs, analytics or multi-patient caches/embedding index. Log opaque IDs/status/latency. Environment secret manager; .env.example placeholders only.
- S36. Authorized policy retention/deletion of audio, excluded data, hypotheses, derivatives, backups and vendor copies; audit access. Confirm applicable rules and clinic policy before clinical use. No compliance claim.
- S37. Speech/imported content/output untrusted data. Spoken prompt injection cannot invoke tools, change identity or save record. Allowlisted privacy pause distinct from arbitrary commands. LLM has no authority to approve or export.
- S38. Bound sizes, timeouts, retries, concurrency and cost; recover only permitted data, declare failures/incomplete. Do not fabricate successful results. Only permitted fallback; never silently weaken identity, privacy or evidence gates.
- S39. Gemini free, Groq and OpenRouter are text-only synthetic-development LLM adapters. Pin explicitly configured free eligible model per task, server-side keys, Pydantic validation and model lineage. Block actual PHI and clinical practice on these free endpoints; no silent paid fallback, arbitrary router model switch or duplicate cross-provider patient-context use. Amendment (27 December 2026, user-approved, D17a): one prepaid Gemini key capped at about USD 10 is permitted for synthetic/role-play content; all other limits in this rule still apply. Quota exhausted -> explicit degraded/held status or approved synthetic alternative only. Avoid suggesting free hosting/compute or clinically validated accuracy.

## 8. Coding-agent workflow

1. Read memory.md and phases.md, inspect repo/tests, verify what exists; docs are proposed architecture, not finished code.
2. Work one testable phase at a time. Implement deterministic primitives and mock adapters before expensive integration. Do not train models or add unneeded graph/vector DBs/services.
3. Typed Python/Pydantic and TypeScript contracts; explicit provider adapters, migrations, error statuses. Keep inference off request event loop. Prefer deterministic alignment, authorization, scope, cutoff, patch and approval.
4. Pin model/schema/prompt/config versions. Changes to contracts/safety require synchronized docs, migration and tests. No silently breaking or weakening behavior.
5. Before marking phase done, run relevant unit/contract/integration tests, synthetic end-to-end, privacy cutoff, wrong-patient and stale worker tests. Live model tests need credentials/weights/hardware/permission; report skips. Do not use real patients to smoke test.
6. Include multilingual, overlapping/soft/unknown speaker, medicine/unit/negation, relative, nurse about A vs B, successive visits, refusal, privacy during offline/late callback, source conflict, prompt injection and duplicate-export cases.
7. If a capability cannot be tested, provide mocks, record limitation/next step, never report invented metrics.
8. Update memory.md and phases.md after every meaningful milestone: actual code files, commands, outcomes, decisions, known risks and next task. Keep human review even in degraded mode.
