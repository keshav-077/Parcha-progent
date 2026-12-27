# Assumptions

**Who it is for.** A doctor in a small or mid-size general OPD, seeing 40 to 100 patients a day for 2 to 6 minutes each, speaking Telugu, Hindi, Tamil or another Indian language mixed with English. One doctor, one laptop or phone on the desk.

**How a new doctor starts.** With an email and password, or with one tap on "Try it without an account" (and with Google, once the clinic's Google key is set). The first time, a tour runs on the app itself: one box at a time around each part, with Scribe explaining it aloud and in text. It shows one made-up visit, works without a microphone or the AI services, and can be skipped or taken again. There is no password reset, because the app sends no email.

**What it writes.** In an Indian OPD the thing that has to be written is the prescription, not a Western-style clinical note. So the prescription is the product. The clinical (SOAP) note and a FHIR file come from the same content for hospitals that need them.

**The doctor has no hands or eyes to spare.** So Scribe, a voice assistant, runs the whole app after one tap in the morning:
- "Hey Scribe" and then any words, in any mix of languages: "just start", "we are done", "make Dolo three times a day", "who is next?". There is no list of phrases to learn. It answers aloud in a few words.
- A pause is not the end. Doctors stop to think ("add Dolo… 650, three times a day"), so it waits for the rest of the sentence, and carries nothing out until the doctor has really stopped.
- It is never silent after "Hey Scribe": it confirms what it did in a word or two, or says that it did not understand. If signing is blocked it says why, answers "what's that?", and the doctor can settle most questions by voice.
- After the visit it asks for what nobody mentioned (name, age, sex), then any open question, reads the medicines aloud and signs when the doctor says yes.
- "Hey Scribe" is recognised on the doctor's own computer. Between patients, and during private talk, nothing is sent anywhere. "Hey Scribe, continue" ends private talk.
- What is said to Scribe is kept out of the patient's record.
- Signing does not start the next recording: the last patient is still in the room, and their talk must not land on the next slip.

**What Scribe may not do.** These limits are in code, not only in its instructions:
- It can only do what a button does, from a fixed list. It cannot sign in or out, choose files, or pass an allergy warning.
- It talks only about the app. A medical answer of its own is held back before it is heard.
- A name, number, medicine or dose that was not spoken is refused.
- It signs only after the medicines were really read aloud and the doctor clearly said yes. A changed prescription is read again. An allergy or similar warning cannot be passed by voice.
- It cannot tell the doctor's voice from the patient's. Everything except signing and deleting can be undone.
- It acts only on an instruction. Deleting a visit, signing, separating patients and changing the letterhead need a clear yes; a signed prescription cannot be deleted by voice. "Undo that" takes back the last change.
- If name, age or sex were not typed but are said, they are filled in. Typed details are never changed; if the talk disagrees, it asks.

**Nothing that was said should be missing.** Omissions are the most common error of AI scribes ([18% of notes in one 2026 study](https://medinform.jmir.org/2026/1/e86474)). So a second reading lists every fact in the conversation without seeing the draft, compares, and adds what the draft lacks (coverage-directed revision, after [Hossain et al. 2026](https://arxiv.org/abs/2609.22239)). It adds a fact only if the lines support it, the right person said it, and every number was spoken. Only a missed medicine needs a tap, because a wrong one does harm. Habits, delicate matters and long lists of "no" stay in the record but are not printed on a paper that pharmacists and relatives read.

**What it must never get wrong.** The medicine, strength, timing, duration, allergy, and whose information it is. So:
- Anything not said is left blank or highlighted, never filled in.
- If it is not clear whose report or symptom something is, or the recording has run on into the next patient, it asks. It does not decide alone.
- Allergy, duplicate, interaction, pregnancy, kidney, ulcer and child checks are fixed rules, not a model's opinion.
- The second reading also looks for wrong or invented facts. It uses a different maker's model when that is available.
- Nothing is final until the doctor signs, and signing is blocked while a serious question is open.
- How to take each medicine, in the patient's language, comes from fixed phrases, not from a model.

**What I left out on purpose.** It does not diagnose or suggest treatment. It does not decide doses for children. It does not connect to a hospital system, a lab or ABDM; the FHIR file is laid out for that but has not been validated by ABDM. It is one doctor per clinic, with no separate reception login.

**What I assumed about the clinic.**
- The patient agrees to be recorded; pressing Start, or saying "Hey Scribe, start" in front of them, records that. A patient who refuses can be marked, and then the microphone cannot be started. There is always "Write it myself".
- For private talk, anyone can say "Hey Scribe, go private", ask in their own words, or press Private. The microphone stops sending, and only a tap or "Hey Scribe, continue" starts it again. If a request is unclear, nothing is sent while the app asks, and no answer means private.
- The browser is a recent Chrome or Edge with internet. A short drop is fine: the recording waits on the device.
- The doctor reads the page before signing.

**Data.** What the doctor says to Scribe goes to Sarvam, an Indian company; if Sarvam fails, to Google. The consultation itself goes to Google (Gemini). Groq gets the text for the second check, short sound clips the live words missed, and the whole recording only if Google's speech service is down. Recordings are encrypted and deleted after 24 hours. No real patient data was used to build or test it, and please do not enter any. This version cannot be used in a real clinic: Google's terms do not allow the Gemini API in clinical practice, even on a paid plan. A clinic version needs a provider that permits it, or open models on its own servers. The speech and writing services are separate parts of the code so they can be replaced.

**What I know is imperfect.**
- It was tested on invented conversations with computer-made voices and on six public role-played consultations in British and Canadian English, not on real clinic recordings. In one noisy test it heard a pulse of 82 as 80. Every line can be played back for this reason.
- Pauses were tested with computer-made voices in English, Hindi, Telugu and Tamil, not with real doctors in a real room. While Scribe is speaking, only "Hey Scribe" interrupts it.
- A long number read out one digit at a time, with gaps, can be cut short. Scribe reads it back and saves it only after a yes, so listen to it.
- "Hey Scribe" was tuned on computer-made Indian-accent voices with fan noise, background talk and quiet microphones. It is weaker in a room with strong echo. It can also wake by mistake; then a few seconds of sound are sent to be checked and thrown away, and nothing happens. Tapping the badge always works.
- The medicine list has about 200 generics and 300 brands. A medicine outside it is kept as heard and marked, but gets no safety checks.
- Spoken privacy requests are not certain to be caught, especially in a noisy room or when the language changes suddenly. The button is. What was said before going private has already reached Google for the live words, and sometimes a few seconds have reached Groq; "Also forget the last minute" deletes only our copy.
- The fixed phrases in the nine patient languages have not yet been read by native speakers.
