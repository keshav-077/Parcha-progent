"""The patient's copy. How to take each medicine comes from fixed phrases, never from a model."""
import json
import re

from pydantic import BaseModel, Field

from app.providers.llm import LLM, LLMError
from app.rx.build import period_days
from app.rx.schema import Medicine, Rx

LANGUAGES = {"en": "English", "hi": "हिन्दी", "te": "తెలుగు", "ta": "தமிழ்", "kn": "ಕನ್ನಡ", "ml": "മലയാളം", "mr": "मराठी", "bn": "বাংলা", "gu": "ગુજરાતી"}
KEYS = ["morning", "noon", "evening", "night", "before", "after", "with", "empty_stomach", "days", "weeks", "months",
        "SOS", "STAT", "times", "WEEKLY", "ALTERNATE_DAYS", "stop", "tests", "advice", "come_back", "medicines", "doubt"]
PHRASES = {lang: dict(zip(KEYS, row, strict=True)) for lang, row in {
    "en": ["Morning", "Afternoon", "Evening", "Night", "before food", "after food", "with food", "on an empty stomach", "{n} days", "{n} weeks", "{n} months",
           "only when needed", "one dose now", "{n} time(s) a day", "once a week", "every other day", "STOP this medicine", "Tests", "Advice", "Come back", "Medicines", "If anything is unclear, ask the doctor or the pharmacist."],
    "hi": ["सुबह", "दोपहर", "शाम", "रात", "खाने से पहले", "खाने के बाद", "खाने के साथ", "खाली पेट", "{n} दिन", "{n} हफ़्ते", "{n} महीने",
           "सिर्फ़ ज़रूरत पड़ने पर", "एक खुराक अभी", "दिन में {n} बार", "हफ़्ते में एक बार", "एक दिन छोड़कर", "यह दवा बंद करें", "जाँच", "सलाह", "दोबारा कब आएँ", "दवाइयाँ", "कुछ समझ न आए तो डॉक्टर या दवा दुकानदार से पूछें।"],
    "te": ["ఉదయం", "మధ్యాహ్నం", "సాయంత్రం", "రాత్రి", "భోజనానికి ముందు", "భోజనం తర్వాత", "భోజనంతో పాటు", "ఖాళీ కడుపుతో", "{n} రోజులు", "{n} వారాలు", "{n} నెలలు",
           "అవసరమైతేనే", "ఒక డోసు ఇప్పుడే", "రోజుకు {n} సారి/సార్లు", "వారానికి ఒకసారి", "రోజు విడిచి రోజు", "ఈ మందు ఆపండి", "పరీక్షలు", "సలహాలు", "మళ్ళీ ఎప్పుడు రావాలి", "మందులు", "ఏదైనా అర్థం కాకపోతే డాక్టర్‌ని లేదా ఫార్మసిస్ట్‌ని అడగండి."],
    "ta": ["காலை", "மதியம்", "மாலை", "இரவு", "உணவுக்கு முன்", "உணவுக்குப் பின்", "உணவுடன்", "வெறும் வயிற்றில்", "{n} நாட்கள்", "{n} வாரங்கள்", "{n} மாதங்கள்",
           "தேவைப்பட்டால் மட்டும்", "இப்போது ஒரு டோஸ்", "ஒரு நாளைக்கு {n} முறை", "வாரத்திற்கு ஒரு முறை", "ஒரு நாள் விட்டு ஒரு நாள்", "இந்த மருந்தை நிறுத்தவும்", "பரிசோதனைகள்", "ஆலோசனை", "மீண்டும் வர வேண்டியது", "மருந்துகள்", "சந்தேகம் இருந்தால் மருத்துவரிடம் அல்லது மருந்தாளரிடம் கேளுங்கள்."],
    "kn": ["ಬೆಳಿಗ್ಗೆ", "ಮಧ್ಯಾಹ್ನ", "ಸಂಜೆ", "ರಾತ್ರಿ", "ಊಟಕ್ಕೆ ಮೊದಲು", "ಊಟದ ನಂತರ", "ಊಟದ ಜೊತೆ", "ಖಾಲಿ ಹೊಟ್ಟೆಯಲ್ಲಿ", "{n} ದಿನ", "{n} ವಾರ", "{n} ತಿಂಗಳು",
           "ಅಗತ್ಯವಿದ್ದಾಗ ಮಾತ್ರ", "ಈಗ ಒಂದು ಡೋಸ್", "ದಿನಕ್ಕೆ {n} ಬಾರಿ", "ವಾರಕ್ಕೆ ಒಮ್ಮೆ", "ದಿನ ಬಿಟ್ಟು ದಿನ", "ಈ ಔಷಧಿ ನಿಲ್ಲಿಸಿ", "ಪರೀಕ್ಷೆಗಳು", "ಸಲಹೆ", "ಮತ್ತೆ ಯಾವಾಗ ಬರಬೇಕು", "ಔಷಧಿಗಳು", "ಅರ್ಥವಾಗದಿದ್ದರೆ ವೈದ್ಯರನ್ನು ಅಥವಾ ಫಾರ್ಮಸಿಸ್ಟ್ ಅನ್ನು ಕೇಳಿ."],
    "ml": ["രാവിലെ", "ഉച്ചയ്ക്ക്", "വൈകുന്നേരം", "രാത്രി", "ഭക്ഷണത്തിന് മുമ്പ്", "ഭക്ഷണത്തിന് ശേഷം", "ഭക്ഷണത്തോടൊപ്പം", "വെറും വയറ്റിൽ", "{n} ദിവസം", "{n} ആഴ്ച", "{n} മാസം",
           "ആവശ്യമെങ്കിൽ മാത്രം", "ഇപ്പോൾ ഒരു ഡോസ്", "ദിവസം {n} തവണ", "ആഴ്ചയിൽ ഒരിക്കൽ", "ഒന്നിടവിട്ട ദിവസങ്ങളിൽ", "ഈ മരുന്ന് നിർത്തുക", "പരിശോധനകൾ", "നിർദ്ദേശങ്ങൾ", "വീണ്ടും വരേണ്ടത്", "മരുന്നുകൾ", "സംശയമുണ്ടെങ്കിൽ ഡോക്ടറോടോ ഫാർമസിസ്റ്റിനോടോ ചോദിക്കുക."],
    "mr": ["सकाळी", "दुपारी", "संध्याकाळी", "रात्री", "जेवणापूर्वी", "जेवणानंतर", "जेवणासोबत", "रिकाम्या पोटी", "{n} दिवस", "{n} आठवडे", "{n} महिने",
           "फक्त गरज पडल्यास", "आत्ता एक डोस", "दिवसातून {n} वेळा", "आठवड्यातून एकदा", "एक दिवसाआड", "हे औषध बंद करा", "तपासण्या", "सल्ला", "पुन्हा कधी यायचे", "औषधे", "काही समजले नाही तर डॉक्टर किंवा औषध दुकानदाराला विचारा."],
    "bn": ["সকাল", "দুপুর", "সন্ধ্যা", "রাত", "খাবারের আগে", "খাবারের পরে", "খাবারের সঙ্গে", "খালি পেটে", "{n} দিন", "{n} সপ্তাহ", "{n} মাস",
           "শুধু প্রয়োজন হলে", "এখন একটি ডোজ", "দিনে {n} বার", "সপ্তাহে একবার", "একদিন পর পর", "এই ওষুধ বন্ধ করুন", "পরীক্ষা", "পরামর্শ", "আবার কবে আসবেন", "ওষুধ", "কিছু না বুঝলে ডাক্তার বা ফার্মাসিস্টকে জিজ্ঞাসা করুন।"],
    "gu": ["સવારે", "બપોરે", "સાંજે", "રાત્રે", "જમ્યા પહેલાં", "જમ્યા પછી", "જમવા સાથે", "ખાલી પેટે", "{n} દિવસ", "{n} અઠવાડિયા", "{n} મહિના",
           "જરૂર પડે ત્યારે જ", "હમણાં એક ડોઝ", "દિવસમાં {n} વાર", "અઠવાડિયામાં એક વાર", "એક દિવસ છોડીને", "આ દવા બંધ કરો", "તપાસ", "સલાહ", "ફરી ક્યારે આવવું", "દવાઓ", "કંઈ ન સમજાય તો ડૉક્ટર અથવા દવાવાળાને પૂછો."],
}.items()}
TIMES = {"OD": 1, "BD": 2, "TDS": 3, "QID": 4, "HS": 1}


def duration(text: str, p: dict) -> str:
    m = re.fullmatch(r"\s*(?:for\s+)?(\d+|one|two|three|four|five|six|a|an)\s*(day|week|month)s?\s*", text, re.IGNORECASE)
    if not m:
        return text
    unit = m.group(2).lower()
    n = period_days(text) // {"day": 1, "week": 7, "month": 30}[unit]
    if p is PHRASES["en"] and n == 1:
        return f"1 {unit}"
    return p[unit + "s"].format(n=n)


def slots(m: Medicine) -> dict[str, str]:
    parts = m.pattern.split("-") if re.fullmatch(r"[\d.½]+(-[\d.½]+){2,3}", m.pattern) else []
    names = ["morning", "noon", "evening", "night"] if len(parts) == 4 else ["morning", "noon", "night"]
    return {n: v for n, v in zip(names, parts, strict=False) if v != "0"}


def medicine_row(m: Medicine, p: dict, note: str) -> dict:
    title = " ".join(x for x in (m.name, m.strength) if x)
    if m.action == "stop":
        return {"title": title, "generic": m.generic, "slots": {}, "how": p["stop"], "days": "", "note": note, "stop": True}
    when = slots(m)
    how = [m.dose] if m.dose and (not when or not re.fullmatch(r"(?i)\s*(1|one)?\s*(tab|tablet|cap|capsule)s?\s*", m.dose)) else []
    if m.frequency in ("SOS", "STAT", "WEEKLY", "ALTERNATE_DAYS"):
        how.append(p[m.frequency])
        when = {} if m.frequency == "SOS" and m.pattern == "" else when
    elif not when and m.frequency in TIMES:
        how.append(p["times"].format(n=TIMES[m.frequency]))
    if m.food in ("before", "after", "with", "empty_stomach"):
        how.append(p[m.food])
    return {"title": title, "generic": m.generic, "slots": {p[k]: v for k, v in when.items()}, "how": ", ".join(how),
            "days": duration(m.duration, p), "note": note, "stop": False}


class _Out(BaseModel):
    lines: list[str] = Field(default_factory=list)


# Letters each language may use, besides English. A stray word in another script is refused.
SCRIPT = {"hi": (0x0900, 0x097F), "mr": (0x0900, 0x097F), "bn": (0x0980, 0x09FF), "gu": (0x0A80, 0x0AFF), "ta": (0x0B80, 0x0BFF),
          "te": (0x0C00, 0x0C7F), "kn": (0x0C80, 0x0CFF), "ml": (0x0D00, 0x0D7F)}


def proper(source: str, text: str, lang: str) -> bool:
    low, high = SCRIPT[lang]
    letters = [ord(c) for c in text if c.isalpha()]
    if any(cp > 0x024F and not low <= cp <= high for cp in letters):
        return False
    own = sum(low <= cp <= high for cp in letters)
    wordy = len(re.findall(r"[a-z]{3,}", source)) >= 2
    return re.findall(r"\d+", source) == re.findall(r"\d+", text) and (own > 0 or not wordy)


def translate(llm: LLM, texts: list[str], lang: str) -> list[str] | None:
    """Free text only (advice, tests, notes). Refused if a number changes or a line goes missing."""
    if lang == "en" or not any(texts):
        return texts
    try:
        out = llm.run(
            "translate",
            f"Translate each line for a patient into simple spoken {LANGUAGES[lang]}, written in its own script (never in English letters)."
            "  Keep medicine and test names in "
            "English letters. Keep every number as digits. Add nothing. Return the same number of lines in the same order.",
            json.dumps(texts, ensure_ascii=False), _Out).lines
    except LLMError:
        return None
    if len(out) != len(texts) or not all(proper(a, b, lang) for a, b in zip(texts, out, strict=True)):
        return None
    return out


def patient_copy(rx: Rx, lang: str, *writers: LLM) -> dict:
    lang = lang if lang in PHRASES else "en"
    p = PHRASES[lang]
    parts = [[m.note for m in rx.medicines], [i.text for i in rx.tests], [i.text for i in rx.advice], [rx.follow_up.text]]
    flat = [t for part in parts for t in part]
    done = next((t for t in (translate(w, flat, lang) for w in writers) if t is not None), None)
    out, at = [], 0
    for part in parts:
        out.append((done or flat)[at : at + len(part)])
        at += len(part)
    return {
        "language": lang, "label": LANGUAGES[lang], "translated": done is not None, "words": p,
        "medicines": [medicine_row(m, p, n) for m, n in zip(rx.medicines, out[0], strict=True)],
        "tests": [t for t in out[1] if t], "advice": [t for t in out[2] if t], "follow_up": out[3][0], "date": rx.follow_up.date,
    }


def as_text(copy: dict, patient: str, clinic: dict) -> str:
    """The same copy as a plain message (WhatsApp)."""
    p, rows = copy["words"], []
    rows.append(f"*{clinic.get('doctor') or clinic.get('clinic') or 'Prescription'}*")
    rows += [patient, "", f"*{p['medicines']}*"] if copy["medicines"] else [patient]
    for i, m in enumerate(copy["medicines"], 1):
        when = ", ".join(f"{k} {v}" for k, v in m["slots"].items())
        rows.append(f"{i}. *{m['title']}*" + "".join(f"\n   {x}" for x in (when, m["how"], m["days"], m["note"]) if x))
    for label, items in (("tests", copy["tests"]), ("advice", copy["advice"])):
        if items:
            rows += ["", f"*{p[label]}*"] + [f"• {t}" for t in items]
    if copy["follow_up"] or copy["date"]:
        rows += ["", f"*{p['come_back']}*: " + " ".join(x for x in (copy["follow_up"], f"({copy['date']})" if copy["date"] else "") if x)]
    if clinic.get("phone"):
        rows += ["", f"☎ {clinic['phone']}"]
    return "\n".join(rows)


def soap(rx: Rx) -> str:
    """The same content as a clinical note, for referral letters, insurance or an existing record system."""
    def join(items):
        return "; ".join(i.text for i in items)
    meds = [f"{'STOP ' if m.action == 'stop' else ''}{m.name} {m.strength} {m.pattern or m.frequency} {m.food.replace('_', ' ')} {m.duration}".split() for m in rx.medicines]
    allergy = "Allergic to " + join(rx.allergies) if rx.allergies else {"none": "No known allergies"}.get(rx.allergy_status, "Allergies not discussed")
    return "\n".join([
        "S: " + ". ".join(x for x in (join(rx.complaints), join(rx.history), allergy) if x),
        "O: " + ("; ".join([f"{v.name} {v.value} {v.unit}".strip() for v in rx.vitals] + [i.text for i in rx.findings]) or "Not recorded"),
        "A: " + (join(rx.diagnosis) or "Not recorded"),
        "P: " + ("; ".join([" ".join(m) for m in meds] + [i.text for i in (*rx.tests, *rx.advice)] + ([rx.follow_up.text] if rx.follow_up.text else [])) or "Not recorded"),
    ])
