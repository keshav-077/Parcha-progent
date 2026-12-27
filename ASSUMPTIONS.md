# Assumptions

**Who it is for.** A doctor in a small or mid-size general OPD, seeing 40 to 100 patients a day for 2 to 6 minutes each, speaking Telugu, Hindi, Tamil or another Indian language mixed with English. One doctor, one laptop or phone on the desk.

**What it writes.** In an Indian OPD the thing that has to be written is the prescription, not a Western-style clinical note. So the prescription is the product. The clinical (SOAP) note and a FHIR file come from the same content for hospitals that need them.

**What it must never get wrong.** The medicine, strength, timing, duration, allergy, and whose information it is. So:
- Anything not said is highlighted for the doctor, never filled in.
- If it is not clear whose report or symptom something is, or the recording has run on into the next patient, it asks. It does not decide alone.
- Allergy, duplicate, interaction, pregnancy, kidney, ulcer and child checks are fixed rules, not a model's opinion.
- A second model from a different maker compares the draft with the conversation.
- Nothing is final until the doctor signs, and signing is blocked while a serious question is open.
- How to take each medicine, in the patient's language, comes from fixed phrases, not from a model.

**What I left out on purpose.** It does not diagnose or suggest treatment. It does not decide doses for children. It does not connect to a hospital system, a lab or ABDM; the FHIR file is laid out for that but has not been validated by ABDM. It is one doctor per clinic, with no separate reception login.

**What I assumed about the clinic.**
- The patient agrees to be recorded; pressing Start records that. A patient who refuses can be marked, and then the microphone cannot be started. There is always "Write it myself".
- For private talk, anyone can say "Hey Scribe, go private", ask in their own words, or press Private. The microphone turns off and only a tap turns it on again. If a request is unclear, nothing is sent while the app asks, and no answer means private.
- The browser is a recent Chrome or Edge with internet. A short drop is fine: the recording waits on the device.
- The doctor reads the page before signing.

**Data.** Speech and text go to Google (Gemini). Groq gets the text for the second check, short sound clips the live words missed, and the whole recording only if Google's speech service is down. Recordings are encrypted and deleted after 24 hours. No real patient data was used to build or test it, and please do not enter any. This version cannot be used in a real clinic: Google's terms do not allow the Gemini API in clinical practice, even on a paid plan. A clinic version needs a provider that permits it, or open models on its own servers. The speech and writing services are separate parts of the code so they can be replaced.

**What I know is imperfect.**
- It was tested on invented conversations with computer-made voices, not on real clinic recordings. In one noisy test it heard a pulse of 82 as 80. Every line can be played back for this reason.
- The medicine list has about 200 generics and 300 brands. A medicine outside it is kept as heard and marked, but gets no safety checks.
- Spoken privacy requests are not certain to be caught, especially in a noisy room or when the language changes suddenly. The button is. What was said before going private has already reached Google for the live words, and sometimes a few seconds have reached Groq; "Also forget the last minute" deletes only our copy.
- The fixed phrases in the nine patient languages have not yet been read by native speakers.
