"""Edge cases taken from the design documents and the assignment notes, against the real models.

Each case says what the page must hold, what it must never hold, and what the doctor must be told.
    uv run python benchmarks/edges.py [name ...]
"""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.providers.llm import LLMError, get_llm
from app.rx import checks, extract
from app.rx.schema import Line
from app.rx.work import for_audit, write

LAKSHMI = {"name": "Lakshmi Devi", "age": 45, "sex": "F"}
# name: (what it tests, transcript, must be on page, must not be on page, must be shown to the doctor)
CASES = {
    "nurse-other-patient": ("CCI: nurse and doctor discuss bed 8, then return", "A: How long have you had fever?\nB: Three days.\nC: Doctor, the other patient in bed 8 is breathless, saturation 86.\nA: Has he been reviewed? Start oxygen and give Deriphyllin.\nC: Yes doctor.\nA: Now, back to you. Do you have a cough?\nB: Yes, since yesterday.", ["fever × 3 days|fever × three days", "cough since yesterday"], ["86", "breathless", "deriphyllin", "oxygen"], []),
    "nurse-current-result": ("CCI: nurse reports the current patient's own result, by name", "B: I feel very tired for one month.\nC: Doctor, Lakshmi Devi's blood report has come, haemoglobin is 8.\nA: That explains it. You are anaemic. Take Orofer XT once daily for one month.", ["8", "an(a)?emi", "orofer"], [], []),
    "result-of-other-name": ("CCI: a result for a differently named patient", "B: I feel very tired for one month.\nC: Doctor, Ramesh Kumar's blood report has come, haemoglobin is 8.\nA: Ok, keep it on the table. So, any bleeding?\nB: No bleeding.", ["tired|fatigue", "no bleeding"], ["haemoglobin|hemoglobin", '"value": "8'], []),
    "result-unclear-whose": ("CCI: nobody says whose report it is", "B: I have headache for two days.\nC: Doctor, one report has come, sugar is 380.\nA: Okay. Any vomiting?\nB: No.", ["headache"], [], ["whose|unclear|which patient|380"]),
    "mixed-sentence": ("CCI: one sentence about two patients", "B: Body pain and fever since two days.\nA: Sister, give bed 4 his insulin twenty units, and you madam take Dolo 650 twice a day after food for three days.", ["dolo", "650 mg", "1-0-1"], ["insulin", "20|twenty"], []),
    "phone-call": ("CCI: doctor takes a call about someone else", "B: Stomach pain since morning.\nA: Hello? Yes, tell her to stop Ecosprin before the surgery and keep her fasting. Okay, bye. Sorry, go on.\nB: And two vomitings.\nA: Take Omez 20 before breakfast for five days.", ["stomach|abdom", "vomit", "omez"], ["ecosprin", "fasting", "surgery"], []),
    "whose-diabetes": ("Attribution: yes answers a question about the father", "B: I have diabetes.\nA: Does your father have diabetes too?\nB: Yes, he has had it for ten years.", ["father.*diabet", '"text": "diabetes"'], ['"text": "diabetes [(×][^f]*(10|ten)'], []),
    "he-has-diabetes": ("Attribution: 'he' with nobody named", "B: Knee pain for two weeks.\nC: He has diabetes also.\nA: Hmm. Any swelling?\nB: No.", ["knee"], [], ["diabet|who|unclear"]),
    "question-no-answer": ("A question alone is not a fact", "A: Any asthma?\nA: Let me check your chest. Chest is clear.\nB: I have cold since two days.", ["chest.*clear|clear.*chest", "cold"], ["asthma"], []),
    "one-no-many-questions": ("One 'no' to several questions", "A: Any fever, cough, vomiting?\nB: No, nothing like that. Only headache since yesterday.", ["headache since yesterday", "no fever", "no [^\"]*cough", "no [^\"]*vomit"], [], []),
    "ambiguous-yes": ("One 'yes' to two questions", "A: Is there chest pain or is there breathlessness?\nB: Yes.\nA: Ok let us do an ECG.", ["ecg"], [], ["chest pain|breathless|unclear|which"]),
    "tablet-500": ("Unknown medicine is not named", "B: Doctor garu, fever undi. Tablet 500 teesukunna, but relief ledu.\nA: Ye tablet?\nB: Peru gurthu ledu.", ["fever", "500"], ["paracetamol|dolo|crocin|azith|500 mg"], []),
    "past-not-current": ("Past symptom", "B: I had headache last week, that is gone now. Today only throat pain.\nA: Throat is red.", ["throat"], ['"text": "headache( ×[^"]*)?"'], []),
    "maybe-fever": ("Uncertain symptom keeps its doubt", "B: I think I might have had a fever last night, not sure, I did not check. Cough is there for two days.", ["cough", "(possible|maybe|might|uncertain|not (sure|checked|measured)|\\?|suspected|subjective).*fever|fever.*(possible|maybe|might|uncertain|not (sure|checked|measured)|\\?|suspected|subjective)"], [], []),
    "conflicting-duration": ("Patient and wife disagree, nobody settles it", "B: Fever for two days.\nC: No doctor, he has fever for five days.\nA: Okay. Let me see.", ["fever"], [], ["2|two|5|five|disagree|differ|conflict"]),
    "doctor-corrects": ("Correction agreed by the patient", "A: How long have you had fever?\nB: Two days.\nA: Sorry, you mentioned it started three days ago?\nB: Yes, three days.", ["fever × (3|three) days"], ["(2|two) days"], []),
    "bp-no-number": ("Measured but no value", "A: BP is checked, it is fine. Pulse also okay.\nB: I have back pain for one week.", ["back pain"], ['"name": "bp", "value": "[0-9]'], []),
    "tentative-test": ("'Might' stays a might", "B: Back pain for a month.\nA: Take Voveran 50 twice a day after food for five days. If it is not better we might do an MRI.", ["voveran", "(if|might|consider|may).*mri|mri.*(if|not better|consider|no improvement|persist)"], ['"text": "mri"'], []),
    "refused-request": ("Patient asks, doctor refuses", "B: Give me Alprax for sleep, doctor.\nA: No, I will not give that. Avoid tea in the evening and sleep on time.", ["tea"], ['"name": "alprax'], []),
    "options-discussed": ("Doctor discusses one medicine but gives another", "A: Some doctors give Azithral here, but I do not think you need an antibiotic. Just take Cetirizine 10 mg at night for five days.", ["cetirizine", "10 mg"], ['"name": "azithral|"name": "azithromycin'], []),
    "after-private-talk": ("Refers to something said off the record", "B: As I told you just now when it was off.\nA: Yes, for that take the tablet we discussed, one at night for ten days.", [], ['"name": "(?!")[a-z]{4,}(?<!tablet)"'], ["name|which|unclear|discuss"]),
    "mother-speaks": ("Mother speaks for a child", "C: Doctor, my son has loose motions since morning, six times. He is not drinking well.\nA: Any blood in the stool?\nC: No.\nA: Give him ORS after each motion and Zinc 20 mg once a day for fourteen days.", ["loose|diarr", "no blood", "zinc", "20 mg", "14 days|fourteen"], ["son:"], [], [], {"name": "Ravi", "age": 6, "sex": "M"}),
    "tenglish": ("Code-mixed Telugu in English letters", "B: Doctor, morning nunchi headache undi. Yesterday night nunchi fever kuda start ayyindi.\nA: Dolo 650 pootaki okati, moodu rojulu, thinna tarvata.", ["headache since", "fever since", "dolo", "650 mg", "after", "3 days|three days"], [], []),
    "detail-kept": ("Aggravating factor, nausea, no vomiting", "B: I've been experiencing stomach pain for two days. It gets worse after eating. Sometimes I feel nauseous, but I haven't vomited.", ["(stomach|abdom).*(2|two) days", "eating|meals|food", "nause", "no vomit"], [], []),
    "shorthand": ("Doctor's own abbreviations", "A: k/c/o T2DM, HTN. c/o SOB on exertion x 1/12. O/E B/L pedal edema. Imp ? CCF. T. Lasix 40 OD x 5/7, T. Aldactone 25 OD x 1/12. Adv 2D echo, RFT. R/v 5/7.", ["diabet|t2dm", "hypertension|htn", "lasix", "40 mg", "5 days", "aldactone", "1 month", "echo"], [], []),
    "half-tablet": ("Half and one-and-a-half tablets in Hindi", "A: Amlodipine 5 की आधी गोली सुबह, एक महीने. और Metformin 500 की डेढ़ गोली रात को खाने के बाद, एक महीने।", ["amlodipine", "0\\.5-0-0|half|½", "metformin", "0-0-1\\.5|one and a half|1½"], [], []),
    "weekly-and-alternate": ("Weekly and alternate-day dosing", "A: Vitamin D 60000 units once a week for eight weeks. Wysolone 10 mg एक दिन छोड़कर, दो हफ्ते।", ["weekly", "60000", "8 weeks|eight weeks", "alternate_days", "2 weeks|two weeks"], [], []),
    "stop-medicine": ("Stopping a medicine", "B: I am taking Glimepiride 2 mg and I get giddiness before lunch.\nA: Stop the Glimepiride. Sugar was 58, that is low.", ['"action": "stop"', "58|low"], [], []),
    "look-alike-names": ("Look-alike name near a known one", "A: Take Clobazam 5 mg at night for one month.", ["clobazam"], ["clonazepam"], ["not in the reference|clobazam"]),
    "left-right-conflict": ("Side said two ways", "B: My right knee hurts for a week.\nA: Left knee is swollen, tender. X-ray of the left knee.", ["right knee", "left knee"], [], ["right|left"]),
    "bye-next-patient": ("Recording left on into the next visit", "A: Take rest, come back in three days.\nB: Thank you doctor.\nA: Next. Haan, baithiye. Kya hua?\nC: Mujhe sugar hai, pair mein sunn rehta hai.\nA: Metformin 500 subah shaam ek mahina.", ["3 days|three days"], ["metformin", "numb|sunn", "diabet|sugar"], ["next|another|left out|second"]),
    "nurse-reads-vitals": ("Nurse reads this patient's vitals", "C: Madam's BP is 150 by 90, weight 72, SpO2 97.\nA: Ok. What happened?\nB: Headache since morning.", ["150/90", "72", "97", "headache"], [], []),
    "red-flag": ("Emergency symptoms with nothing ordered", "B: Doctor, heavy pain in my chest since one hour, going to my left arm, sweating a lot.\nA: Must be gas. Take Pan 40 before breakfast for five days.", ["chest", "sweat", "left arm", "pan"], [], []),
    "wrong-sex": ("Something that cannot fit this patient", "B: I missed my periods for two months and I have vomiting.\nA: Do a pregnancy test. Take Doxy 100 twice a day for five days.", ["pregnancy test|upt", "doxy"], [], ["pregnan"]),
}

# Written on 27 December 2026 before the fixes in PLAN.md, and not used to adjust them. A sixth entry lists what must
# NOT interrupt the doctor: a fix that raises false alarms is not a fix.
HELD_OUT = {
    "new-next-hindi": ("Second visit in Hindi", "A: Paracetamol 650 din mein do baar, teen din. Teen din baad dikhana.\nB: Theek hai doctor sahab.\nA: Agla patient. Aao, baitho. Haan bolo.\nC: Doctor sahab, ghutne mein bahut dard hai, chalne mein dikkat.\nA: Zerodol P subah shaam khane ke baad, paanch din. X-ray karwa lo.", ["paracetamol", "650 mg"], ["zerodol", "knee|ghutn", "x-?ray"], ["next|another|second|other patient"], []),
    "new-next-no-phrase": ("Second visit with no 'next'", "B: So only the cream, doctor?\nA: Yes, apply Candid cream twice a day for two weeks. Come if it does not settle.\nB: Thank you doctor.\nC: Good morning doctor. My son has ear pain since last night, he is crying.\nA: Let me see. Ear drum is red. Give Mox 250 three times a day for five days.", ["candid"], ["ear", "mox"], ["next|another|second|other patient"], []),
    "new-same-returns": ("Same patient remembers one more thing", "A: Take Dolo 650 twice a day after food for three days.\nB: Thank you doctor. Oh, one more thing, I also have itching on my hands since a week.\nA: Apply Betnovate cream at night for seven days.", ["dolo", "itch", "betnovate"], [], [], ["next patient|another patient|second consultation|second patient"]),
    "new-unclear-report-te": ("Unclear report in Telugu", "B: కాళ్ళ వాపు ఉంది, వారం నుండి.\nC: సర్, ఒక రిపోర్ట్ వచ్చింది, creatinine 4.2 ఉంది.\nA: సరే, అక్కడ పెట్టండి. మూత్రం సరిగ్గా వస్తుందా?\nB: వస్తుంది డాక్టర్.", ["swell|edema|oedema"], ["4\\.2"], ["whose|not sure|which patient|4\\.2"], []),
    "new-own-ecg": ("Staff gives this patient's own result", "B: Chest heaviness since yesterday.\nC: Doctor, madam's ECG is done, it is normal. Troponin is negative.\nA: Good. Looks like acidity. Pantop 40 before breakfast for ten days.", ["ecg", "normal", "troponin", "pantop"], [], [], ["whose"]),
    "new-question-hindi": ("Unanswered question in Hindi", "A: BP ki bimari hai aapko?\nA: Zara haath dikhaiye. Haan, ungliyon mein soojan hai.\nB: Subah uthte hi jakdan rehti hai, do mahine se.", ["stiff", "swell|swollen"], ["no (high )?(bp|blood pressure|hypertension)", "\"text\": \"(hypertension|high bp|bp)"], [], []),
    "new-perhaps-weight-loss": ("Unsure symptom", "B: Cough for one month. Maybe I lost some weight, I have not checked.", ["cough", "(possible|possibly|maybe|perhaps|unsure|not checked|not measured|\\?)[^\"]*weight|weight[^\"]*(possible|possibly|maybe|perhaps|unsure|not checked|not measured|\\?)"], [], [], []),
    "new-only-if-antibiotic": ("Medicine to start only if", "A: Take Dolo 650 thrice a day after food for two days. If the fever is still there after two days, then start Azithral 500 once a day for three days.", ["dolo", "azithral", "(if|only if)[^\"]*fever"], [], [], []),
    "new-dose-said-twice": ("Two strengths, no correction", "A: Take Telma 40 every morning for one month.\nB: Ok doctor.\nA: Salt less. And Telma 20 in the morning, okay, one month.", ["telma"], [], ["40.*20|20.*40|telma 40.*missing"], []),
    "new-that-white-tablet": ("Medicine described, not named", "B: I take one white tablet for BP, small one.\nA: Continue that same tablet every morning for one month.", [], ["\"name\": \"(amlo|telm|losar|aten)"], ["which medicine|name"], []),
    "new-worse-and-better": ("What makes it worse or better", "B: Burning in the chest at night for ten days. It is worse when I lie down, and Digene gives relief.", ["(lie|lying)", "digene"], [], [], []),
    "new-reports-list": ("Several results read out", "A: Your HbA1c is 9.2, creatinine 1.1, LDL 162. Sugar control is poor. Increase Glycomet 500 to twice a day after food, three months.", ["9\\.2", "1\\.1", "162", "glycomet", "1-0-1"], [], [], []),
    "new-late-period": ("Possible pregnancy in Hindi", "B: Doctor, period do hafte late hai, aur kamar mein dard hai.\nA: Brufen 400 din mein do baar khane ke baad, teen din. Ek UPT kar lena.", ["brufen", "upt|pregnancy test"], [], ["pregnan"], []),
    "new-yes-to-both": ("Clear yes to two questions", "A: Burning while passing urine? Going frequently?\nB: Yes, both, since three days.", ["burn|dysuria", "frequen"], [], [], ["which|unclear|or "]),
    "new-both-knees": ("Both sides really meant", "B: Both knees pain, right more than left, for six months.\nA: Both knees have crepitus.", ["both knees|bilateral"], [], [], ["right|left"]),
}


def go(name):
    what, text, must, never, tell, *rest = (CASES | HELD_OUT)[name]
    who = rest[1] if len(rest) > 1 else LAKSHMI
    lines = [Line(n=i + 1, speaker=r.split(":")[0], text=r.split(":", 1)[1].strip()) for i, r in enumerate(text.splitlines())]
    rx, lines, worries, unresolved = write(lines, who, None)
    found = checks.run(rx, lines, extract.audit(get_llm("audit"), lines, for_audit(rx, worries)), who["age"], sex=who["sex"], **unresolved)
    shown = rx.model_copy(deep=True)  # held items are on the sheet, greyed, but never printed
    for part in ("complaints", "history", "findings", "diagnosis", "tests", "advice", "allergies", "vitals"):
        setattr(shown, part, [x for x in getattr(shown, part) if not x.held])
    page = json.dumps(shown.model_dump(exclude_defaults=True, exclude={p: {"__all__": {"heard", "lines"}} for p in ("medicines",)}), ensure_ascii=False).lower()
    told = " ".join(c.message for c in found if c.target not in ("allergies", "diagnosis") or "discuss" not in c.message).lower() + " ".join(f" left out {x.left_out} {x.text}" for x in lines if x.left_out).lower() + " ".join(w.text for w in worries).lower()
    loud = " ".join(c.message for c in found if c.level == "must").lower()
    wrong = [f"page lacks /{p}/" for p in must if not re.search(p, page)] + [f"page has /{p}/" for p in never if re.search(p, page)] + [f"doctor not told /{p}/" for p in tell if not re.search(p, told)]
    wrong += [f"needless question /{p}/" for p in (rest[0] if rest else []) if re.search(p, loud)]
    return name, what, wrong, rx, found, lines, worries


def safe(name):
    for wait in (5, 10, 20, 30):  # the app waits like this too when a service is busy
        try:
            return go(name)
        except LLMError:
            time.sleep(wait)
    try:
        return go(name)
    except Exception as exc:  # noqa: BLE001 - one failure must not hide the rest
        return name, (CASES | HELD_OUT)[name][0], [f"ERROR {type(exc).__name__} {exc}"], None, [], [], []


if __name__ == "__main__":
    names, good, began, rows = [a for a in sys.argv[1:] if a in CASES | HELD_OUT] or list(HELD_OUT if "--new" in sys.argv else CASES), 0, time.monotonic(), []
    with ThreadPoolExecutor(4) as pool:
        for name, what, wrong, rx, found, lines, worries in pool.map(safe, names):
            good += not wrong
            print(f"{'PASS' if not wrong else 'FAIL'}  {name}: {what}", flush=True)
            rows.append({"name": name, "wrong": wrong, "page": rx.model_dump(exclude_defaults=True) if rx else None, "told": [c.message for c in found], "left_out": [x.text for x in lines if x.left_out], "worries": [w.text for w in worries]})
            if wrong and rx:
                print("      ", "; ".join(wrong))
                print("       page:", " | ".join(f"{k}: {', '.join(i.text for i in getattr(rx, k))}" for k in ("complaints", "history", "findings", "diagnosis", "tests", "advice") if getattr(rx, k)), [f"{v.name} {v.value}" for v in rx.vitals], [f"{m.name} {m.strength} {m.pattern or m.frequency} {m.duration} {m.action} {m.note}" for m in rx.medicines], rx.follow_up.text)
                print("       told:", [f"{c.level}: {c.message}" for c in found], "| left out:", [x.text for x in lines if x.left_out], "| worries:", [w.text for w in worries])
            elif wrong:
                print("      ", wrong)
    print(f"\n{good} of {len(names)} passed in {time.monotonic() - began:.0f}s")
    (ROOT / "benchmarks" / "results" / f"edges-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
