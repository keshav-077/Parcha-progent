# Edge-case audit and plan

> **Update, 27 December 2026, later the same night.** Fixes 1 to 9 are done, and ASSUMPTIONS.md is corrected. Results:
>
> | Check | Before | After |
> |---|---|---|
> | The 34 conversations below | 20 | 34 |
> | 15 new conversations, committed (`084fda8`) before any fix | not run | 14 on the first run. The miss, "white tablet for BP" taken as a name, was then fixed |
> | Two whole visits, Telugu then Hindi, in one recording | not run | Separated correctly; signing blocked until the doctor answers |
> | Page reloaded with audio waiting | 3 s lost, silently | Nothing lost |
> | Muted microphone, sleeping phone, closed tab | No warning | Warns after 8 s; keeps the screen on; asks before closing |
>
> Expectations changed in two of the 34: `red-flag` now checks that no symptom is lost, because emergency advice is left out on purpose (below), and `mother-speaks` now uses the child's own slip. With the wrong slip, the app now asks if it is the right one.
>
> **Final pass.** Rerunning everything found more faults, now fixed:
>
> - Insulin "20 units in the morning, 12 at night" could print as 1-0-1. My own test had missed it.
> - The pregnancy warning did not fire when the notes left the pregnancy out. It now reads the patient's own words too.
> - A medicine the doctor took back ("leave that") could print as "Stop". A Hindi duration could print in Hindi. A second strength left off was only a minor note.
> - The second look raised red alarms about wording. It still raises one now and then, and can miss or word things differently between runs, because the models vary.
>
> Latest results: 34 of 34 conversations, 14 of 14 awkward visits, 15 of 15 newer conversations (no longer unseen: two of them led to fixes), 8 of 8 recordings, and 10 of 10 steps of `benchmarks/live_check.py` on the production container with Postgres.
>
> Still open: fault 10 (two people talking at once), hosting, billing, and everything under "Before a real clinic". The Gemini key is on the free tier: 15 requests a minute per model, about 5 visits a minute for everyone together.

27 December 2026. Every result below comes from running the app, not from reading the design. The conversation cases are in `benchmarks/edges.py`.

## Verdict

- **Good enough to submit:** after fixes 1 to 8 below. Two of the faults found are serious.
- **Good enough for a supervised pilot with invented patients:** yes, after the same fixes.
- **Production or enterprise standard:** no. The biggest reason is not code: Google's terms forbid using the Gemini API in clinical practice, even on a paid plan.

34 conversations taken from the design documents and assignment notes: **20 handled, 14 not.**

## What is solved

| Edge case | Evidence |
|---|---|
| Nurse and doctor discuss another patient, then return | Bed 8 details kept out; the later cough was kept |
| One sentence about two patients; a phone call; a report for a different name | Only this patient's part was written |
| Relative's illness, patient's own guess, past symptom | Kept apart |
| Corrections ("two days, sorry, three"), medicine changed or refused, options only discussed | Final decision written |
| "Tablet 500", unknown brand, look-alike name | Not guessed; unknown names marked |
| BP "checked, fine" with no number | No number invented |
| Half tablets, weekly and alternate-day doses, a stopped medicine, doctor's shorthand | Correct |
| Telugu-English and Hindi-English in one sentence; Tamil, Kannada, Marathi, Bengali | Correct on the cases tried |
| Patient 30 dB quieter than the doctor; three voices | Every word and voice right (computer-made voices) |
| Spoken instruction to the AI | Ignored |
| Off the record, one visit at a time, another clinic's access, signing an old version | Automated tests |
| Internet drops and returns during a visit | Nothing lost |
| Next patient called while the last one is being written | Runs in the background; about 8 seconds |

## What is not solved

| # | Fault | What happened | Risk |
|---|---|---|---|
| 1 | **Recording runs into the next patient** | Patient B's diabetes and Metformin were written on patient A's prescription. No warning | Critical |
| 2 | **Nobody says whose report it is** ("one report has come, sugar is 380") | Written as this patient's. No warning. Same with "he has diabetes also" | Critical |
| 3 | **Page reloaded while audio waits on the device** | 3 seconds lost, doctor not told | Critical |
| 4 | **Things said but left out** | Haemoglobin 8, sweating with chest pain, "worse after eating" were missing. A [2026 study of 356 AI-written notes](https://medinform.jmir.org/2026/1/e86474) also found omissions the most common error (18%) | High |
| 5 | **Certainty changed** | "Any asthma?" with no answer became "No asthma". "Maybe fever" became fever. "We might do an MRI" became an ordered MRI. The second check noticed all three, but only as a soft note | High |
| 6 | **Conflicts not asked about** | Wife says 5 days, patient says 2: both printed. One "yes" to two questions became two symptoms. Right knee and left knee both appear | High |
| 7 | **Medicine with no name** ("the tablet we discussed") | Printed as "tablet", only softly marked. Doxycycline with a suspected pregnancy raised nothing | High |
| 8 | **AI service refuses or stalls** | 6 of 34 calls failed with four running at once. The visit then stops until someone presses Try again. A server restart can leave a visit stuck for up to 3 minutes | High |
| 9 | Dead or muted microphone, phone screen sleeping, tab closed mid-visit | No warning for any of them | Medium |
| 10 | Two people talking at once | "Empty stomach" was lost from a prescription line, with no warning | Medium |

## The plan

### Before submitting

1. **One recording, two patients.** The model must say where a second consultation starts. A fixed rule also looks for "next patient" phrases and a new voice after a goodbye. If either fires, only the first consultation is written, and signing is blocked until the doctor picks *Keep the first part*, *This patient is the second part*, or *Move the second part to a new patient*.
2. **"Whose is this?"** Add the missing third state from the design: this patient, not this patient, **not sure**. Not-sure items sit on the sheet greyed out, do not print, and need one tap. The patient's name is given to the model so a report under another name can be recognised.
3. **No silent audio loss.** After a reload, send what is waiting on the device before anything else. The device tells the server how much it recorded, so any shortfall is shown in seconds.
4. **Nothing left out quietly.** Add test results and symptom details (worse with, better with, comes with). A fixed rule lists every number said about this patient that is not on the page.
5. **Keep the doubt.** Symptoms can be "possible"; tests and follow-up can carry "if not better". A "No ..." needs an actual answer, not just a question.
6. **Ask when people disagree.** Two durations, two sides or one answer to two questions become a one-tap choice.
7. **Medicines.** No name blocks signing. Missed periods or a pregnancy test counts as possible pregnancy.
8. **Keep trying.** If a service is busy, retry for two minutes and say so on screen; allow more visits to be written at once; recover from a restart in under a minute.
9. **Microphone care.** Warn after 8 seconds of silence or very low sound, keep the screen awake, and ask before closing the tab.
10. **Correct ASSUMPTIONS.md** about Google's terms, then host it, turn on Gemini billing, and rerun everything on the hosted link.

My estimate for 1 to 9, with tests, is 30 to 45 minutes, judging by last night's rebuild (36 minutes).

**Done when:** all 34 conversations pass, plus at least 10 new ones written before the fixes and never tuned against; the reload test loses nothing; the earlier 8 recordings and 14 awkward visits still pass.

### Before a real clinic (weeks, and not only code)

| Area | Today | Needed |
|---|---|---|
| AI services | Gemini API: ["You may not use the Services in clinical practice"](https://ai.google.dev/gemini-api/terms) | A provider whose terms allow it. Candidates to check: Google Cloud Vertex AI, or open models such as Indic-Transcribe on our own servers. The app already keeps providers separate |
| Medical-device law | Not assessed | CDSCO issued [final software guidance in July 2026](https://www.nishithdesai.com/research-and-articles/hotline/pharma-healthcare-update/from-code-to-compliance-decoding-indias-medical-device-software-guidance-15623). It judges each function separately, so the allergy and interaction checks may count. Needs a specialist's written opinion |
| Privacy law | Encrypted, 24-hour audio deletion, consent time recorded | [DPDP duties apply from 13 May 2027](https://www.legal500.com/intelligence/india/privacy/a-closer-look-at-the-dpdp-rules-2025): patient notice, access, correction and erasure, breach report within 72 hours, logs kept a year |
| Clinical proof | Computer-made voices | Doctors reviewing at least 100 role-played, then consented, visits: errors, omissions, time saved |
| Safety file | None | A hazard log and safety case. The [NHS guidance for AI scribes](https://www.england.nhs.uk/long-read/guidance-on-the-use-of-ai-enabled-ambient-scribing-products-in-health-and-care-settings/) is a good checklist |
| Access | One login per clinic | Reception, nurse and doctor roles; password reset; two-step login; sign out everywhere |
| Operations | Health check only | Backups with a tested restore, database migrations, alerts, a second server |
| Medicine data | About 200 generics I compiled | A licensed, updated drug database, reviewed by a pharmacist |

### Left out on purpose

- **Emergency warnings** ("chest pain with sweating, no ECG"). Useful, but that is triage: it goes beyond recording what was said and makes medical-device rules more likely. I would make sure the symptoms are never dropped, and leave judgement to the doctor.
- **Stopping the recording automatically** when a new patient is suspected. A false stop loses a real consultation; asking at the end does not.
- **Detecting overlapping speech** (fault 10) can wait. Comparing the live and final transcripts on medicine lines is the likely answer, and needs its own testing.
