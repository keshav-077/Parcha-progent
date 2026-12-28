# OPD Doctor Scribe — Project Memory and Decision Log

**Version:** 1.1 | **Updated:** 26 December 2026 | **Status:** Updated provider/model decision, implementation not validated

This is the persistent project handoff for developers and coding agents. Read alongside PRD.md, architecture design.md, design.md, rules.md and phases.md. It is not a store of patient information, prompts with PHI, credentials or model output. Keep it brief, factual, versioned and updated with observed results.

## 1. Project origin and goal

User's assignment: “In a busy Indian OPD, a doctor may get only a few minutes with each patient, and a good part of that goes into writing. Build a doctor scribe that a doctor would want to keep using after the first day.” Open-ended product scope chosen by builder. User explicitly prioritized speech recognition first, detailed research-based design, no time to train/fine-tune, unknown speaker count, clinical context isolation and privacy. Do not convert project into a generic medical chatbot or an autonomous physician.

Key principles:
- Capture/transcribe first, then identify who spoke, resolve which patient's condition, structure facts, draft SOAP, recover missing supported facts with CDR and verify.
- No fixed two-speaker assumption. More voices may be nurses/caregivers, not new patients.
- Never mix sequential or interrupted consultations. New speaker and new patient context are different.
- Doctor should not manually stop/wait/start every visit. Persistent doctor workspace with separate encounter grants, coordinated queue handoff and possible boundary prompts. No always-on mic outside verified consent.
- Incognito = actual app mic off, not hiding transcription. Click or supported voice pause; deliberate click resume. Patient can refuse recording/manual workflow.
- Zero new training/fine-tuning, use pretrained models, rules, structured prompts, benchmarking and clinician review.
- All AI output drafts, not clinical advice. Clinician signs exact revision before mock export.

## 2. Current baseline (observed vs planned)

The latest two technical specifications are:
- OPD_Speech_Intelligence_Technical_Design.md, v1.2.
- OPD_Clinical_Intelligence_Technical_Design.md, v1.2.

They were previously saved as v1.1 and are now updated to v1.2 for the selected model/provider policy. This package incorporates synchronized full copies in references/, including consultation-boundary and privacy sections. The supplied OPD problem/edge-case notes (including Pasted text(8).txt) informed this consolidation. In a real repo, use these six docs as the coordinated project contract; the reference documents preserve deeper rationale/earlier numbering. Do not silently change the zero-training or patient-safety constraints.

Code currently observed in workspace:
~~~text
opd-speech/
  .gitignore
  README.md
  pipeline.py
  requirements.txt
  tests/test_pipeline.py
opd-speech-phase1.zip   # prior saved prototype
~~~

Existing prototype: small Python CLI, consent flag for recording, raw PCM recovery/manifest, FFmpeg normalization, optional Saaras realtime preview, Saaras batch or local faster-whisper ASR, pyannote Community-1 with unknown speaker count, deterministic word-speaker interval alignment, overlap/unknown flags, gaps, versioned output directory and raw provider data. Output audio/transcript are not production-encrypted. No automatic integration of preview/final hypotheses; prototype generates explicit processing UUID linked to input hash, not full server encounter binding.

Previous creation turn ran ten deterministic unit tests and synthetic FFmpeg normalization smoke test successfully. This documents historical observed tests, not a rerun or live ASR/diarization benchmark. Actual credentials/model weights/microphone and authorized clinical recordings were unavailable then. Current turn verified source files/document versions and documentation package only; did not rerun code or model tests.

Not implemented/validated: browser frontend, FastAPI/real grant and queue lifecycle, durable ACK/reconnect, true privacy gate/voice pause, automatic boundary detector, role classifier, full retry/reconciliation, encrypted access controls, CCI, fact ledger, base SOAP, KG/CDR, whole-note verifier, review, mock EMR and end-to-end clinical evaluation. No claim that any model is best on Indian OPD or clinician adoption confirmed. The new package does not alter the prototype implementation.

## 3. Research lineage and why we use it

These are supplied research papers/notes and previously researched documentation. Report their metrics as paper results, never ours.

| Research | Original mechanism | Our adaptation / limit |
|---|---|---|
| Kim et al., A Hybrid Approach to Combining Role Diarization with ASR for Professional Conversations | Role-aware ASR tokens, ECAPA-TDNN acoustic embeddings, AHC/VBx clustering, word-weighted global role votes; DoPaCo WER 16.3%, WDER 3.7%, RWDER 4.7% | Independent ASR and pyannote + timestamp alignment, context-aware role prediction and global voting. No custom transducer/embedding training; paper dataset differs from Indian OPD |
| Zolensky et al., Speaker Role Identification in Clinical Conversations, DOI 10.1101/2025.08.14.25332837 | Fine-tuned BERT with contextual speaker identifier tokens; 95% under accurate diarization on 117 manually transcribed visits, simulated ID corruption | Multilingual pretrained instruction LLM + SPK IDs and context, global aggregation/unknown. No fine-tuning; cannot assume 95% on noisy ASR |
| Hossain et al., Knowledge Graph–Augmented Ambient AI for Clinical Note Generation, arXiv:2609.22239v1 (user-supplied text) | KOSMOS KG independent of base note, nodes vs draft concepts via exact + frozen SapBERT 0.80, missing-node checklist with quote anchors, post-hoc mandatory-add revision. Pitt-Bench 45 rehab visits; ACI-Bench 40 simulated test visits. Recall gains max 5.59 pp MedCon / 7.08 pp FactEHR; 75% additions judged transcript supported; precision/F1 declined; graph incomplete | Eligible-only graph, ledger/attribute coverage, bounded evidence patches, whole-note verification. Original paper doesn't use relation traversal; no training. Added safety gates are proposed, not proven. Can't recover unspoken/uncaptured facts |
| User OPD research / scenario list | Noisy speech, multilingual, brief visits, interruptions, trust, privacy, weak internet, corrections, multiple patients, workload | Context isolation + separate boundary manager, mic-level privacy, traceable review and concurrent per-session finalization |

Other references carried from original specs: SapBERT Liu et al. NAACL 2021 (https://aclanthology.org/2021.naacl-main.334/); FactEHR arXiv:2412.12422 for atomic claim entailment evaluation. Model/provider docs cited in source specifications; link examples: https://docs.sarvam.ai/api/api-guides-tutorials/models/saaras ; https://github.com/SYSTRAN/faster-whisper ; https://huggingface.co/pyannote/speaker-diarization-community-1 ; https://huggingface.co/cambridgeltl/SapBERT-from-PubMedBERT-fulltext . Reverify actual endpoints/model versions, language availability, pricing, licenses/access, vendor/clinic policy before implementation. No external retrieval of patient facts or medicine suggestions.

## 4. Decision log

| ID | Decision | Reason / status |
|---|---|---|
| D01 | Speech baseline first; no training or fine-tuning | Explicit user priority |
| D02 | User-approved: local Faster-Whisper Large-v3 primary, local AI4Bharat IndicConformer-600M multilingual challenger; replaces Saaras primary | Required paired Telugu-English/Hindi-English benchmark and timing validation; no selected best until evaluated |
| D03 | Silero VAD; full allowed capture pyannote Community-1 unknown count; deterministic alignment | Borrow hybrid acoustic/text principle; no hardcoded speaker number |
| D04 | Role estimates with pretrained multilingual LLM/context/SPK IDs, global aggregation, UNKNOWN | Adapt research without custom trained BERT |
| D05 | Distinct work session, encounter, capture epoch/grant, stream and job | Concurrency, consent and patient identity safety |
| D06 | Boundary hints + explicit confirmed handoff, separate CCI | Patient change is not voice/topic change; doctor burden reduced without guessing identity |
| D07 | True privacy gate, voice or click pause, click-only resume | Mic-off cannot hear resume; network-independent local stop; no continuous listener |
| D08 | CCI clause eligibility + structured fact ledger | Wrong-subject/qualifier/authority protection, explicit conflicts |
| D09 | Base SOAP independent of KG; CDR eligible-only graph + SapBERT + attribute/ledger coverage, bounded patch | Research mechanism with extra provenance guards; evaluate precision tradeoff |
| D10 | Whole-note verification + clinician approval exact revision | Research doesn't guarantee correctness; no auto clinical record |
| D11 | Modular monolith FastAPI/Pydantic, next.js/React proposed, PostgreSQL JSONB, Redis background jobs | Practical familiar stack; exact frontend/queue/storage setup proposed without explicit user selection, can simplify without weakening rules |
| D12 | Mock queue/EMR, synthetic tests, no real deployment | Unknown clinic integration/policy/permissions |
| D13 | No Neo4j/vector DB, autonomous multiagent workflow, medical RAG or prescriptions | Avoid unnecessary complexity and scope; local JSON graph and embeddings sufficient |
| D14 | Preserve privacy/capture gap metadata, not content, separate manual provenance | No CDR recovery from intentional gaps or unspoken content |
| D15 | Initial heuristic 0.65 alignment coverage / 0.20 margin; 0.80 SapBERT, tuned only on dev set | Starting thresholds from earlier design/paper, not measured clinical confidence |
| D16 | First deployment assumptions desktop general OPD, Telugu/Hindi/Indian English; mock queue, configurable models | Proposed for assignment without explicit hardware, timeline, API budget or clinic specialty |
| D17 | User-approved Gemini free, Groq, OpenRouter for text LLM tasks in synthetic-data development only | Free-quota typed router, approved/pinned model IDs, no paid/unapproved fallback; production requires separate local/authorized provider |
| D18 | Local rolling overlapping Faster-Whisper preview; full authorized-range finalization if needed | No native ASR speech stream; test delay, timestamp coverage, gap and reconciliation |

Changes to D01, D05–D10, D12, D14 require explicit decision and updated safety/tests. Changing a candidate model requires benchmarking and config/version update, not claiming automatic improvement.

## 5. Implementation and benchmark memory

Prior CLI run instructions preserved in original README. Examples with synthetic/authorized data only:
~~~bash
python -m unittest discover -s tests -v
python pipeline.py transcribe path/to/synthetic.wav --asr whisper --language auto
# IndicConformer adapter and paired evaluator still need implementation.
# Prior CLI Saaras command is retired from chosen active path.
~~~

Run from opd-speech. Existing prototype requirements still declare faster-whisper, pyannote.audio, sarvamai, websockets, sounddevice; legacy Saaras code retained but not selected. New implementation needs verified local IndicConformer adapter and text-only Gemini/Groq/OpenRouter provider adapters; do not claim they exist. Compatible FFmpeg, Torch/TorchCodec, weights and credentials needed. Verify current actual settings before execution. Prototype has no browser/session security; do not use real patient recording. Model evaluation results pending: baseline WER/CER, medical token/number/negation accuracy, DER, speaker-attributed WER, role metrics + abstention, boundary detection, CCI, transcript-grounded recall/precision, CDR net improvements and unsupported additions, review time, latency, costs.

### Open questions / risk register

| Risk / unknown | Mitigation / next evidence |
|---|---|
| ASR mishears code-mix, medicine, soft negation | representative annotated fixtures, compare permitted models, target replay and human review |
| Diarization errors, role ambiguity | unknown-count test, abstention, global votes, no patient identity inference |
| Boundary detected late or false alarm | deterministic queue switch, local stop/hold, review, measure missed boundaries and interruption burden |
| Incognito race / voice latency / reconnect | immediate click gate, cutoff+epoch, payload inspection and state-machine tests |
| LLM misattributes or graph misses fact | CCI independent checks, scope gate, qualifier/ledger coverage, clinician review |
| CDR increases unsupported facts/review effort | base-vs-patch metrics, disable automated patch if harms fidelity |
| Unspoken/private details missing | explicit gap, clinician entry, no inference |
| Low-resource device, unreliable internet, provider terms | benchmark latency, bounded local spool; approved local mode, explicit failure |
| Actual provider, policy, model weights, budget, GPU and EMR | not specified/verified; resolve before real integration |
| Clinic consent/retention/governance and validation | formal authorized assessment before real patient use |

## 5.1 Current selection constraints

Local Faster-Whisper Large-v3 (CTranslate2) is the user-approved initial primary ASR. AI4Bharat IndicConformer-600M multilingual is the user-approved required local challenger, not a second mandatory pass on every visit. Compare both on the same Telugu-English and Hindi-English code-mixed recordings before declaring a winner. No Saaras, Groq ASR, or other speech API in the active MVP path.

**Provider policy (synthetic development only):** Google Gemini free-tier API, Groq and OpenRouter are the selected text LLM providers behind a single typed adapter/router. Use an explicitly allowed free-quota model ID per task, configure keys server-side, validate output schemas and evidence, track model/prompt version, quota and retry budget. Exact free-tier availability, limits and model IDs are account- and time-dependent; no paid fallback or auto-discovered unapproved model. On timeout, rate limit, invalid output or exhausted quota, retry briefly or switch only to an approved synthetic-data provider/model that supports the task; otherwise return explicit degraded/review-required status. Do not send actual patient records, clinical practice requests, private audio or sensitive details to these free endpoints. Gemini Developer API terms restrict clinical practice and confidential/personal data in free services; Groq/OpenRouter policies also need separate review. For actual clinical use require separately authorized deployment (potentially fully local), permitted processing terms and clinician validation; no automatic free-API fallback.

Provider documentation to reverify before implementation: Gemini [pricing](https://ai.google.dev/gemini-api/docs/pricing) and [terms](https://ai.google.dev/gemini-api/terms); Groq [model catalog](https://console.groq.com/docs/models), [limits](https://console.groq.com/docs/rate-limits) and [data controls](https://console.groq.com/docs/your-data); OpenRouter [free models](https://openrouter.ai/collections/free-models), [limits](https://openrouter.ai/docs/api_reference/limits) and [provider privacy](https://www.openrouter.ai/docs/guides/privacy/provider-logging). These are synthetic-demo options, not authorization for clinical use.

## 6. Next step and handoff

Implement Phase 0 and Phase 1 from phases.md, not SOAP UI first: inspect seed CLI, build synthetic multilingual fixtures with gold word/role labels, run existing tests and authorized actual baseline, compare ASR and speaker metrics, preserve provenance. Then build capture consent/privacy/session handoff before clinical generation. Work with mock services if integration unavailable. Do not falsely mark plans as complete.

### Update template (append after each meaningful coding milestone)

~~~text
Date:
Phase / requirement IDs:
Actual files changed:
Commands/tests run:
Observed results (include failures/skips):
Decisions or deviations and reason:
Known blockers/risks:
Next concrete task:
~~~

### Current entry

26 December 2026 — Consolidated six Markdown docs from the v1.1 designs and research/edge-case context. Added product/architecture boundaries, detailed pipeline, coding and safety invariants, phased acceptance and handoff memory.

26 December 2026, model selection update — User confirmed Faster-Whisper Large-v3 primary and IndicConformer challenger, paired Telugu-English/Hindi-English evaluation; Gemini free, Groq and OpenRouter for text LLM calls in synthetic development only. Updated six docs to v1.1 and standalone technical specifications to v1.2; rebuilt bundle. No application code, adapters or model tests executed/implemented in this documentation task. Next: Phase 0/1 local baseline and required challenger benchmark, typed text router integration. No measured winner or real patient deployment.

## 7. Implementation record, 27 December 2026

### Approved changes to earlier decisions

| ID | Change | Reason |
|---|---|---|
| D17a | One prepaid Gemini key capped at about USD 10 is allowed for synthetic/role-play content; Groq and OpenRouter stay optional fallbacks | Free quotas are too small for independent testing |
| D11a | Vite + React instead of Next.js; a database job table with leases instead of Redis | One container and one database to run for a week |
| D02a | ASR per language is chosen from a paired benchmark. Candidates: Faster-Whisper Large-v3, IndicConformer-600M and, added today, bodhan-ai/indic-transcribe-core (needs its own licence acceptance) | The IndicConformer model card now recommends the newer model; its published accuracy figures are the vendor's own |
| D19 | Added audio upload, typed transcript input and a printable OPD slip built only from approved sentences | Lets an evaluator test with their own examples |
| D20 | Hosting: GPU models on Modal, web/API/Postgres on Railway. "Local ASR" means self-hosted open-weight models; no speech API | No suitable local GPU |

### Built (paths)

backend/app (capture journal and privacy cutoff, session state machine, speech pipeline, context isolation, fact ledger, SOAP, missed-information audit, verification, review/approval/mock export), inference/modal_app.py, frontend/, Dockerfile, railway.json, benchmarks/ scripts.

### Commands run and observed results

- `pytest backend/tests`: 58 passed on SQLite and, through a temporary local Postgres, 58 passed.
- `ruff check backend benchmarks inference`: passed.
- `npm run build` in frontend: passed.
- Headless Edge run with a fake microphone and fake models: typed flow to export and slip; live capture, privacy stop (no samples added afterwards), resume, reload without auto-resume, finish and draft. No page errors.

### Not done or not verified

- No real speech or language model has run. No WER, accuracy, latency or cost has been measured.
- The Modal images have not been built; the Docker image has not been built; nothing is deployed.
- Gemini model IDs in LLM_ROUTE are unconfirmed until a key exists.
- Boundary and voice-pause phrase lists are untested on real speech.

### Next

Accounts and keys in .env; deploy inference; run benchmarks/eval_scenarios.py and benchmarks/asr_benchmark.py; set asr_route from results; deploy to Railway; test the hosted app with unseen role-play.

## UI redesign (27 December 2026)

Rebuilt frontend/ to the user-supplied UI/UX specification: entry screen, sidebar with queue, consultation workspace, handoff dialog, notes-to-review view, review with evidence markers and proposed-addition decisions, settings with mic test. Fixed two cases where the screen kept showing "Recording" after the mic had stopped (server rejection, device unplugged), and permission withdrawal not being reflected (consent values are lowercase).

Checked: `npm run build`; headless Edge with fake mic and fake models (record, privacy stop, resume, handoff, withdrawal, typed draft, approve, export, 390px width), no page errors.

Frontend-only limits: observations and addition decisions live in the browser tab and are lost on reload; the backend does not enforce addition decisions; no live speaker estimates during capture; no real sign-in. Not checked: boundary-hold screen, stale-revision conflict, offline/reconnect, device unplug, upload and audio playback, keyboard-only pass, contrast audit.

Visual pass (27 December 2026): same flows, restyled within the specification palette; added lucide-react and a self-hosted Inter (@fontsource-variable/inter). Same headless Edge check passed with no page errors.

### Live language-model runs, 27 December 2026

- Route changed to gemini-3.5-flash-lite, gemini-3.1-flash-lite, then Groq gpt-oss-120b. gemini-3.8-flash returned quota errors on every probe with the configured key.
- First run of benchmarks/eval_scenarios.py: 1 of 4 passed, up to 242 s per visit. Real defects: dropped dose, patient denial filed as a doctor's finding, invented pronoun, untranslated Telugu, patient remark merged into the impression.
- After fixes: 4 of 4 passed, 6 to 9 s per visit. Prompts and checker wording were adjusted against these four, so it is not held-out evidence.
- Added deterministic flags for doses and durations said but missing from the note.
- Quota errors still appear occasionally on flash-lite; the router falls back.
- SapBERT matching is unavailable until Modal is deployed, so the missed-information list has false positives.
- The Hugging Face token is fine-grained and returns 403 for all three gated models.

### Live text beside the visit, 27 December 2026

- Requested by the user: transcription of the people talking must appear on the side while the audio is going on.
- Design (differs from the earlier overlapping-window preview in the speech design, by decision): every 1.5 s the audio after the last settled word is transcribed again with a quick greedy pass. A word is settled when two passes in a row agree, when the last 0.8 s is silent, or when 15 s are waiting. Each pass starts where settled text ends, so nothing is repeated. Waiting words are shown grey. Speakers are added after the visit, by the full pass.
- Files: backend/app/speech/live.py (pure logic), backend/app/api/live.py (Preview), frontend/src/live.ts, LiveTranscript.tsx, Visit.tsx, capture.ts; benchmarks/live_latency.py.
- Privacy: live text is held only in the page and never stored; the settled position is saved so a reconnect carries on without repeats; a pass that finishes after a pause is discarded; text after a voice-command cutoff or a held possible-next-patient is removed from the page. Word times are clamped to the audio supplied.
- Defect found by the new tests: on SQLite a frame could be saved after a privacy cutoff because reads were not inside a transaction. Postgres was safe (row lock). SQLite now takes the write lock at transaction start.
- Results: 81 tests pass on SQLite and on a temporary Postgres. Headless Edge with a fake microphone and scripted speech: panel visible before recording, grey text then solid text, voice command stops capture, neither the command nor the words after it appear, nothing grey remains. Whole-app browser test (typed visit to export and slip, recording, privacy stop, reload, review) still passes.
- NOT measured: real speech model speed and accuracy. Modal is not configured on this computer and the Hugging Face token is refused by the gated models, so the models have never run. benchmarks/live_latency.py was checked only against a stand-in model: it reported a 1.4 s first text and a 1.7 s median settle delay, which reflects the pass cadence only.
- Next: `uvx modal setup`, a Read-type HF token with the three licences accepted, deploy inference/modal_app.py, run live_latency.py with role-play recordings, tune preview_step_s, and set the per-language recognizer from the benchmark.

## 8. Rebuild as Parcha, 27 December 2026

The user judged the previous application not good enough and gave full freedom to redesign. Branch `parcha`; the earlier version stays on `main`.

| Decision | Reason |
|---|---|
| The output is a prescription, not a SOAP note | It is what an Indian OPD doctor has to write; SOAP is derived from it |
| Speech by Gemini (gemini-transcribe-live-1, gemini-transcribe-1), Groq Whisper as backup. Replaces D02, D17, D18, D20 and rules S20a, S39 | Works with the keys available, no GPU account; Telugu and Hindi came out nearly word for word on test recordings |
| One extraction call plus an independent second look, instead of eight calls | Same guards, about 2 s instead of 8 to 240 s |
| Uncertain items stay visible and highlighted instead of being held back | The doctor can fix them in one tap |
| Automatic next-patient hold removed; lines about another patient are left out when the page is written | A false stop in mid-consultation costs more than it saves |
| Demo names, attestation boxes and the mock EMR removed | They were friction; one line about invented patients remains under Clinic and letterhead |

Evidence: automated tests on SQLite and Postgres; benchmarks/evaluate.py and benchmarks/hostile.py with real models (results in benchmarks/results). Prompts and rules were adjusted after the first run of each, so later passes are not independent evidence.

## 9. Edge-case audit and fixes, 27 December 2026

- PLAN.md holds the audit, the results and what remains. Conversation cases: benchmarks/edges.py (`--new` runs the held-out set).
- Rules added: when evidence conflicts, ask, never drop or choose silently. Items nobody claimed are held (greyed, not printed, block signing). Checks can carry one-tap choices; `can_confirm = False` means "it is fine" is not an answer.
- A recording with two consultations is cut at the second one (backend/app/rx/handover.py); the doctor can move the rest to a new patient.
- The patient's name is now sent to the models, to tell their report from someone else's.
- Busy services are retried for about two minutes. Job lease is 45 s. New nullable columns are added at startup; anything more needs a real migration tool.
- The Gemini Developer API terms forbid clinical practice even when paid, so a clinic version needs another provider.

## 10. Private mode by voice, 27 December 2026

- Trigger word "Hey Scribe" (not "Parcha": it means prescription and is said all day). backend/app/audio/voice_pause.py finds it by sound in any script; privacy.py judges every other finished sentence by meaning.
- Three outcomes: private, fine, unsure. Unsure: the device stops sending, a model listens to those seconds, the doctor is asked, and no answer within 12 s means private.
- Only a tap turns listening on again, because hearing "resume" would need an open microphone.
- Found with real speech: when the language changes suddenly, the live model can skip a sentence, repeat the last one or invent text. Words count only once they hold still; otherwise Whisper on Groq hears that gap.
- The check has its own model order (`GUARD_ROUTE`) so it does not use up the allowance of the model that writes first.
- Decided by the user: the "start once a day" idea (no start and stop for each patient) is postponed. Built later the same day, see section 11.
- Rules added after running with working AI judges: once "Hey Scribe" is heard, doubt becomes a question, never silence; if both listeners are busy the doctor is told; words that arrive late after a break are cut from before the break. A question nobody answered is held, one "yes" to two questions is asked about, and food timing the model left out is read from the words.
- Free-tier limits distort results: run the benchmark suites one at a time.

## 11. Hands-free OPD and the coverage check, 27 December 2026

- Asked for by the user: use CDR, do not give the doctor work, fill name, age and sex from the talk, start by voice.
- Wake word: sherpa-onnx keyword spotting compiled to WebAssembly, `frontend/public/wake`. Open vocabulary, no training. First version (English model, one listener started after a clean pause) heard 45 of 45 computer clips in the browser and failed with the user's real microphone: its noise suppression sends exact silence between words, and real rooms give no clean pause. Now: model zh-en 3M (2025-12-20) with phonemes, overlapping listeners every 0.4 s, sound brought to one loudness, raw microphone. In the browser, 23 clips each: normal 23, very quiet voice 22, loud fan 23, background talk 23, strong echo 15, harsh noise gate 10. False alarms: 8 in 34 minutes of non-stop talk, so a wake only counts if "Hey Scribe" is also in the words, or the badge was tapped.
- Live command: `/v1/scribe` streams the seconds after the wake word to the live recogniser; `commands.quick` reads action, name, age, sex and phone by rules on every update, so the slip fills while the doctor speaks and no writing model is needed.
- Building it: sherpa-onnx v2.0.4, `build-wasm-simd-kws.sh`, emsdk 4.0.23, needs CMake 3.24 or newer (the image has an older one and fails with "fst/fst.h not found").
- `/v1/command` understands the few seconds after the wake word; name, age, sex and phone must be in the words that were heard.
- CDR differs from the paper on purpose: the paper adds everything and loses precision. Here rules decide, and a medicine is only ever a question. SapBERT was replaced by word matching plus the reviser itself, to keep the container small.
- Changed from the first proposal: signing does not start the next recording, because the last patient is still in the room.
- `PageIn.seen` and `page.grew`: the second reading adds facts while the doctor may be typing, and neither side loses anything.

## 12. Scribe, the voice assistant, 27 December 2026

- Asked for by the user: any request in any words, answers by voice, asks for missing details at the end, no touch. Decided by the user: signing by voice after a read-back, and "Hey Scribe, continue" after private.
- `audio/assistant.py` is the list of actions and every check. `api/talk.py` is one conversation: the live recogniser shows the words and proves what was said; Gemini Live (`assistant_models`) understands and speaks. The page carries out actions with the same functions as its buttons.
- Found while testing: the model answers general medical questions and sometimes rambles after its question (once with veterinary advice). So a reply that used nothing from the app is held back and checked before it is heard, and every reply ends at its first question mark or 30 words.
- While a visit is recorded, the talk with Scribe is replaced by silence (`/aside`), and the older privacy guard is told to stand aside.
- `commands.quick` (rules) still fills the slip live, makes "go private" instant, and runs start, next, finish and private when the voice model is down.

## 13. AWS, 27 December 2026

- Decided by the user: production-style hosting on AWS (their friend's account, Sydney only) instead of one small server or Railway.
- `infra/aws.yaml`, `deploy.sh`, `destroy.sh`. Two Fargate copies, RDS, CloudFront. No NAT gateway (it would cost more than the app): app copies sit in public subnets but accept only the balancer.
- Tested with two copies behind one balancer: crashing the copy that held a live recording lost 0 seconds.
- Several copies start at once, so `init_db` takes a Postgres advisory lock. Flood limits are counted per copy.

## 14. Sign-in page and tour, 27 December 2026

- Decided by the user: an account or "Try it without an account", Google sign-in, and a tour for every new user. A first version with its own screens was refused: the tour must be the app itself, with a box around each element and an explanation.
- `App.tsx` is a gate (`SignIn`, then `Desk`, with `Guide` on top the first time). A clinic that already has visits does not get the tour. "Seen" is an `Event`, so the live database needed no change.
- Google: server-side code flow (`api/google.py`). An email that already has a password is refused, or whoever typed that email first would share its real owner's clinic.
- Found while making it: the second reading added "No hypertension" beside "No high blood pressure or diabetes" (`cover.stems` now knows a few true synonyms), and the model wrote "1 tablet" that nobody said (`build.ONE`).

## 15. Turn-taking, answers and explanations, 27 December 2026

- Reported by the user from the live site: slow after "Hey Scribe", could not tell a pause from the end, sometimes silent, and it said something must be settled before signing but not what.
- Cause of the cut-offs: a fixed 0.9 s of quiet, by loudness. On 240 made-up cases (4 languages, pauses of 0.5 to 2 s, fan and talk noise) that rule ended 147 too early (`benchmarks/turns.py test`).
- Now: Silero hears speech (`audio/turns.py`); after 0.35 s of quiet the voice model is asked, and decides from the meaning in about 0.8 s. Its request is carried out only after 0.9 to 2.2 s of quiet (`assistant.patience`) and dropped if the doctor goes on. `wait_for_more` is the model's way to say that the sentence is unfinished.
- Real-time conversations with pauses of 1.0 and 1.8 s (`turns.py live`): 18 of 20 not cut; one of the other two was already a complete request, the other only read aloud. In the browser: with a ready connection, listening 1.3 to 2.2 s after "start" and "Finished" 1.0 to 1.1 s after "we are done"; without one, up to 2.9 and 2.1 s.
- Tried and refused: Smart Turn v3.2 (tone only) could not tell unfinished from finished here (0.67 against 0.65 in English).
- `explain` and `separate_patients`: a blocked signature is explained from the app's own check and settled by voice, after a yes.
- The read-back left out doses such as "5 ml". Fixed; `was_read` now demands them.
- The free Gemini key refuses a handful of voice sessions at once ("exceeded your current quota"). So only one connection is made ready in advance on each copy (`SPARE_CONNECTIONS`): it saves about 0.9 s on short requests. Raise it once billing is on.
- Not done: interrupting Scribe by just speaking. It needs echo cancelling, which cannot be tested without real speakers.

## 16. Sarvam first, 27 December 2026

- Decided by the user: Sarvam is the main voice agent, Gemini the backup; Scribe should feel like Alexa and reduce manual work; it acts only when told to.
- Found on the user's own microphone (hard noise gate, exact silence between words): given only "Hey Scribe", Gemini Live started a visit 5 times in 8, in the live version too. Now the name alone is answered by the page's report, and no action runs without other words.
- `providers/sarvam.py` gives the same events as the Gemini link. The consultation itself still uses Gemini.

## 17. Who is listening, 28 December 2026

- The user's live test showed: sign-in opened an old visit; a visit whose page was reloaded looked private; "continue" was only known in one breath; "Hey Scribe" got no answer in 2 of 4 calls during visits; patient talk after "Yes, doctor?" filled in patient details.
- Private now needs a reason (button, clear request, or an unanswered "Go private?"), kept in `sessionStorage`. Anything else is "Not recording", where "Hey Scribe" works normally. A missed "Hey Scribe" no longer raises the privacy question; the page warns instead.
- Leaving private mode is strict on purpose. A first version with only the name and then "continue" ended private mode by itself once in 40 s of ordinary Telugu talk. Now: the whole phrase in one breath, or the name heard by two listeners, then "Still private. Say continue", then the word.
- Two faults found after the first deployment. The volume for the answer came from the first instant of the name (2 of 5 heard with a gated microphone; now from the whole name, 20 of 20 in Chrome). And after "Say continue" almost any talk counted as the answer (11 of 13 windows of 8 s). Now the word must stand alone, at most 1.6 s with quiet around it, and "start" is not accepted there: 0 of 43 windows.
- During a visit one call means one request. Sound is kept while Scribe listens and silenced only if it really was for Scribe (`end.mine`).
- A second "Hey Scribe" while it listens is answered again. A timer belongs to one sentence (`sentence_no`): an old one once closed a conversation in the middle of an answer.
- `importScripts` shares its names with the engine: a variable called `run` in worker.js breaks it.
- Browser tests: "Target crashed" can be the test's own time limit killing the browser. `window.say` waits until the clip has been played.
- Not done: telling the doctor's voice from others.

## 18. Whose "Hey Scribe" (28 December 2026)

- Decision (user): the voice is checked at the calling word only; everything after it stays as it was. Signing by voice needs "Hey Scribe, sign it" after the reading, so it passes the same check. No tap.
- Model: 3D-Speaker CAM++ zh_en advanced, on the device through onnxruntime-web, 0.1 s for one name. Best of six open models. The filter bank in `voice-id/worker.js` gives the same result as the reference (cosine 1.0000).
- "The doctor or anybody?" is too hard for a short phrase: 41 to 61 % recognised with a fan at 1 % strangers. "The doctor or this patient?" is what a clinic needs: 90 to 94 %, 96 to 98 % with one repeat, patients let in 1 to 2 %.
- Trap: a patient learned from "Hey Scribe" itself looks perfect in a test. In a visit the patient is known from ordinary talk, and the shared phrase makes every "Hey Scribe" a little like the doctor's. Hence the margin of 0.22.
- Trap: single pieces of talk cannot say whose they are (alike voices reach 0.56 to the doctor). Pieces are grouped first, and the group is judged: below 0.6 certainly somebody else, up to 0.72 perhaps. In 1,542 simulated dialogues (886 of them Telugu, same sex) the doctor was taken for a patient in fewer than 1 in 1,000 at 0.6.
- The doctor reads one passage when teaching, only so that groups can be compared with the doctor's ordinary talk.
- "Scribe" alone is no calling word: "prescribe" and "describe" contain it.
- Scribe never says its own name aloud (`TO_SIGN`): its microphone would hear it.
- A refused "finish the visit" stays in the visit's words, and the privacy guard took it for "stop recording". Its prompts now name the app's own commands.
- Limits: until somebody has talked for about 9 s only a floor protects (strangers 4 to 17 %); nearly identical voices, a recording or a cloned voice pass; all numbers are from recordings and computer voices, not from a clinic.

## 19. After signing (29 December 2026)

- Reported by the user: after signing, the next patient's recording began by itself. The log showed that nothing had been signed: signing was refused, then the model chose `start_visit` and the app recorded an unnamed new patient.
- Rule now, in `assistant.request` and not left to the model: without details and with nobody waiting, "next patient" opens the form and Scribe asks for name, age and sex. Recording starts with the answer. "Start" on the empty form still works without details.
- "Start" on a slip that was read aloud and not signed is most likely a misheard "sign it": it records nobody and says how to sign.
- "Hey Scribe ... sign it" with a pause: the page stopped listening for the name in the pause, so the call was not counted (`Ears.inside`).
- An answer given more than 2.5 s after the last words was cut after 0.2 s, because `word_at` was still that of the old sentence. "Meena Kumari, 28 years, female" had lost the age.
- After "One moment" the limit for "nothing came" was cancelled, so a conversation could hang for two minutes.
- With that listening fault gone, a patient who had not talked before could sign (score 0.53 to 0.57, floor 0.5). For 3 minutes after a reading the floor is 0.6, and a name whose sound cannot be compared signs nothing. A floor cannot be safe by itself: from saved measurements 1 to 15 % of strangers still pass 0.6 until the patient has talked.

## 20. "Sign it" means sign it (29 December 2026)

- Decision (user): Scribe does what the doctor says. If something is off, it is said once, in one message, with one question ("Should I sign it anyway?"). The next yes signs. No "Hey Scribe" is needed for that yes, and nothing refuses a signature: not an empty page, not an open question, not an allergy.
- `visits.before_signing` lists what is off, for the voice and for the Sign button. `visits.sign(told=...)` answers with what was not told yet. `_told` in `assistant.py` keeps for 3 minutes what the doctor has heard; every medicine line counts by its text, so after a change only what is new is read.
- Items whose owner is unclear and medicines without a name are left off the signed slip (`_on_slip`). Before, only the refusal kept them off the paper. The working page keeps them, so "Correct it" brings them back. A signed visit now shows the signed version.
- "Sign it", "yes" and "no" are read by fixed rules (`commands.signs`), without the model: about 1.1 to 2.7 s from the words to the signature. The last word counts ("wait... ok, sign it").
- The model alone never signs: it called `sign` for "follow up after one week". The doctor's own words must hold a yes.
- Whose yes: `VoiceId.another`. Ignored only if clearly closer to the patient (0.05; 0.15 if that voice may be the doctor's own talk). 60 generated voices: doctor wrongly ignored at most 1.1 %, patient noticed 85 to 97 %. 113 real people saying "yes": 0.4 % and 98 %. Voices that are much alike: 76 % and less. Before the patient has talked about 9 s nothing can be compared, and the yes counts.
- Traps: the model decides the same sentence a moment after the rule, and its old request then silenced the answer (`ruled`). The guard against invented medicines cut off the app's own allergy warning. A bare "Yes" is shorter than what counted as speech.
- "Pan forty" written in Indian letters was "not heard: 40" (`numbers.figures`); "six fifty" is 650.
- Never put a medicine, dose or illness into the instructions as an example: the model wrote the 500 of an example into another order.
