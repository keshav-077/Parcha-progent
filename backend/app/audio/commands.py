"""Commands read from the live words by fixed rules, many times a second.

They fill the slip while the doctor is still speaking, make "go private" instant, prove that "Hey Scribe" was really said, and keep
the basic commands working when the voice model cannot be reached. Everything else is for the assistant.
"""
import re

from app.audio import voice_pause
from app.rx import numbers, person
from app.rx.translit import latin

# ---- the live words, read by rules ------------------------------------------------------------

HINTS = ["Hey Scribe", "next patient", "new patient", "start", "finish", "go private", "years", "male", "female", "phone number"]
NEXT = r"\b(next|new|nex|agl[aei]|nay[ai]|naye|kott?ha|tarvat[hi]*a|adutha|pudhu)\b|अगल|नय[ाे]|नए|नेक्स्ट|న్యూ|కొత్త|తర్వాత|తరువాత|నెక్స్ట్|அடுத்த|புதிய|ಮುಂದಿನ|ಹೊಸ|അടുത്ത|പുതിയ|পরের|নতুন|पुढ|नवीन|આગળ|નવ[ાી]|ਅਗਲ"
FINISH = r"\b(finish(ed)?|done|complete[d]?|end (the )?(visit|recording)|over|khat[ha]*m|ho gaya|ay?ipoyindi|ayindi|write (the |a )?prescription|mudinj\w*)\b|ख[़]?त्म|हो गया|पूरा|फिनिश|అయిపోయి|పూర్తి|ఫినిష్|ప్రిస్క్రిప్షన్ రా|முடி|ಮುಗಿ|കഴിഞ്ഞ|শেষ|संपल|પૂરું|ਖਤਮ"
START = r"\b(start|begin|listen|shuru|suru|modalu|aarambh\w*|record this|write this)\b|शुरू|शुरु|स्टार्ट|सुरू|స్టార్ట్|మొదలు|ప్రారంభ|தொடங்க|ஆரம்ப|ஸ்டார்ட்|ಶುರು|ಸ್ಟಾರ್ಟ್|തുടങ്ങ|শুরু|શરૂ|ਸ਼ੁਰੂ"
AGE_WORD = r"years?|yrs?|year[- ]?old|yea|old|age[d]?|saal|sal|baras|umar|umr|vayas\w*|yell\w*|ell[au]|samvats\w*|vayadhu|vayathu|साल|वर्ष|बरस|उम्र|उमर|वय|వయ\S*|సంవత్స\S*|ఏళ్\S*|యేళ్\S*|வய\S*|ವಯ\S*|ವರ್ಷ\S*|വയ\S*|বছর|বয়স|વર્ષ|ઉંમર|ਸਾਲ"
MONTH_WORD = r"months?|mahin[ae]|nelal?[au]?|महीन\S*|నెల\S*|மாத\S*|ತಿಂಗ\S*|മാസ\S*|মাস|મહિન\S*"
PHONE_WORD = r"phone|mobile|number|whats ?app|contact|फोन|फ़ोन|मोबाइल|नंबर|ఫోన్|మొబైల్|నంబర్|போன்|எண்|ಫೋನ್|ഫോൺ|ফোন|ફોન"
SKIP = re.compile(
    r"(?i)(hey|hi|ok|okay|hello|hay|scribe|put|add|open|make|take|get|send|bring|write|please|patient'?s?|patiant|name|named|is|called|call|the|a|an|one|in|now|sir|madam|for|and|mr|mrs|ms|miss|master|baby|shri|smt|with|his|her|it'?s|my|this|that|to|us|"
    r"peru|naam|nam|mera|meraa|naa|na|hai|ka|ki|ko|mareez|mariz|rogi|bulao|pilavandi|karo|kar|kijiye|karein|bhejo|bhejiye|cheyyi|cheyi|chey|cheyandi|pampandi|pampu|recording|listening|visit|करो|कर|करें|कीजिए|भेजो|भेजिए|చెయ్యి|చేయి|చెయ్|చేయండి|పంపండి|పంపు|செய்|பண்ணு|ಮಾಡಿ|ಮಾಡು|ചെയ്യൂ|করুন|કરો|ਕਰੋ|पेशेंट|मरीज़?|मरीज|रोगी|नाम|है|का|की|को|मेरा|पेशंट|పేషెంట్|పేషంట్|రోగి|పేరు|నా|பேஷண்ட்|நோயாளி|பெயர்|ಪೇಷೆಂಟ್|ಹೆಸರು|പേഷ്യന്റ്|പേര്|নাম|રોગી|નામ|ਨਾਮ)")
NAME_CUE = re.compile(r"(?i)\b(name(?: is|'s)?|peru|naam)\b|పేరు|नाम|பெயர்|ಹೆಸರು|പേര്|নাম|નામ|ਨਾਮ")
NUMBER = re.compile(r"(?i)\d+|" + "|".join(sorted(numbers.EN, key=len, reverse=True)) + "|hundred")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\s,.;:!?।\"()]+", text)


GREET = re.compile(r"(?i)hey|hi|hay|he|a|ok|okay|hello|हे|हाय|హే|హాయ్|ஹே|ಹೇ|ഹേ|হে|હે|ਹੇ")
MISHEARD = re.compile(r"(?i)(de|sub|pre|re-?|his)?scri[bp]e[sd]?|script|scrib|cribe|స్క్రై\S*|स्क्रा\S*|ஸ்கிரை\S*")


def called(text: str) -> int | None:
    """Where the words after "Hey Scribe" begin, or None if it was not said. "Describe the pain" is not a call."""
    words = [w.strip(".,!?;:।'\"").lower() for w in text.split()]
    for i in range(min(len(words), 25) - 1, -1, -1):
        greeted = i > 0 and GREET.fullmatch(words[i - 1]) is not None
        if (voice_pause.is_name(words[i]) and (greeted or i == 0)) or (greeted and words[i - 1] not in ("he", "a") and MISHEARD.fullmatch(words[i])):
            return i + 1
    return None


def _strip_call(text: str) -> str:
    at = called(text)
    return " ".join(text.split()[at:]) if at is not None else re.sub(r"(?i)^\W*(hey|hi|ok|okay|hello)\b\W*", "", text)


def after_call(text: str) -> str:
    """The words after "Hey Scribe", if any."""
    return re.sub(r"[\W_]+", "", _strip_call(text))


# The three commands said a hundred times a day. Only when nothing else was said: then there is nothing to understand.
PLAIN = {"start": "start", "juststart": "start", "startnow": "start", "startrecording": "start", "pleasestart": "start", "begin": "start",
         "next": "next", "nextpatient": "next", "callthenextpatient": "next", "nextpatientplease": "next",
         "done": "finish", "wearedone": "finish", "weredone": "finish", "imdone": "finish", "iamdone": "finish", "finish": "finish", "finished": "finish", "wearefinished": "finish"}


def plain(text: str) -> str:
    """"start", "next" or "finish" if that is all that was said after "Hey Scribe"."""
    return PLAIN.get(after_call(text).lower(), "") if called(text) is not None else ""


def _phone(text: str) -> tuple[str, str]:
    """(ten digits or "", the text without them)"""
    cue = re.search(rf"(?i)\b({PHONE_WORD})\b|{'|'.join(w for w in PHONE_WORD.split('|') if not w.isascii())}", text)
    if cue:
        found = person.digits_in(text[cue.end() :])
        return (found[-10:] if len(found) in (10, 11, 12) else ""), text[: cue.start()]
    run = re.search(r"(?:\+?91[\s-]*)?\d(?:[\s,-]*\d){9}(?!\d)", text)
    return (re.sub(r"\D", "", run.group())[-10:], text[: run.start()] + " " + text[run.end() :]) if run else ("", text)


def quick(text: str, sure: bool = True) -> dict:
    """{"action", "patient", "rough"}. `rough`: the name was written in an Indian script, so its spelling here is a guess.
    Not `sure`: the device only thinks it heard "Hey Scribe". Then it must be in the words, or "I finished the tablets" could end a visit."""
    if not sure and called(text) is None:
        return {"action": "none", "patient": {}, "rough": False}
    if voice_pause.spot(("Hey Scribe " + _strip_call(text)).split()) is not None:
        return {"action": "private", "patient": {}, "rough": False}
    rest = _strip_call(text)
    action = "next" if re.search(NEXT, rest, re.IGNORECASE) else "finish" if re.search(FINISH, rest, re.IGNORECASE) else "start" if re.search(START, rest, re.IGNORECASE) else "none"
    if action == "finish":
        return {"action": action, "patient": {}, "rough": False}
    said: dict = {}
    said["phone"], body = _phone(rest)
    sexes = [(m.start(), s) for s in ("F", "M") if (m := re.search(person.SEX[s], body, re.IGNORECASE))]
    if sexes:
        said["sex"] = min(sexes)[1]
    near = re.search(rf"(?i)(\d{{1,3}})\s*({MONTH_WORD})", body)
    values = [v for v in numbers.numbers_in(body) if 0 < v <= 110 and v == int(v)]
    written = [float(n) for n in re.findall(r"(?<!\d)\d{1,3}(?!\d)", numbers.normalize(body)) if 0 < int(n) <= 110]
    if near:
        said["age"] = round(int(near[1]) / 12, 1)
    elif written or values:
        value = written[0] if written else max(values)
        months = re.search(rf"(?i)\b({MONTH_WORD})", body) and not re.search(rf"(?i)\b({AGE_WORD})", body)
        said["age"] = round(value / 12, 1) if months else value
    name: list[str] = []
    named = NAME_CUE.search(body)  # "పేరు లక్ష్మి": the name comes after the word for it
    for t in _tokens(re.sub(rf"(?i){NEXT}|{START}", " ", body[named.end() :] if named and _tokens(body[named.end() :]) else body)):
        stop = NUMBER.fullmatch(t) or re.fullmatch(rf"(?i){AGE_WORD}|{MONTH_WORD}|{PHONE_WORD}", t) or any(re.fullmatch(rf"(?:{person.SEX[s]})", t, re.IGNORECASE) for s in "FM") or numbers.numbers_in(t)
        if stop or SKIP.fullmatch(t):
            if name:
                break
            continue
        if len(t) > 1 or name:
            name.append(t)
        if len(name) == 4:
            break
    rough = any(not t.isascii() for t in name)
    if name:
        said["name"] = " ".join(w[:1].upper() + w[1:] for w in latin(" ".join(name)).split())[:80]
    said = {k: v for k, v in said.items() if v not in ("", None)}
    if action == "none" and (("age" in said or "sex" in said) and "name" in said or "phone" in said):
        action = "next"
    return {"action": action, "patient": said if action != "none" else {}, "rough": rough}


NAMED = re.compile(r"(?i)(?:\bmy name(?: is|'s)|\bname is|\bnaa? peru|\bmera naam|\ben peru|నా పేరు|मेरा नाम|என் பெயர்|ನನ್ನ ಹೆಸರು|എന്റെ പേര്|আমার নাম|माझं नाव|મારું નામ)\s+(?!is\b)(.{2,60})")
AGED = re.compile(rf"(?i)(?<!\d)(\d{{1,3}})\s*(?:-\s*)?(?:{AGE_WORD})\b(?!\s*(?:ago|back|se\b))|\b(?:age is|aged|i am|i'm|umar|vayasu|వయసు|उम्र)\s+(\d{{1,3}})\b(?!\s*(?:days?|weeks?|months?|times|kg|mg))")
OWN_SEX = re.compile(r"(?i)\bi(?:'m| am) (?:a )?(male|female|man|woman)\b|\b(male|female)\b(?= patient|[.,]?$)")


def overheard(text: str) -> dict:
    """The patient's own details in ordinary talk, only when plainly stated. Shown while they speak; what is saved is decided after Finish."""
    out: dict = {}
    if voice_pause.addressed(text):
        return out  # a command about the next patient, not this one's words
    if m := NAMED.search(text):
        words = []
        for t in _tokens(m[1]):
            if SKIP.fullmatch(t) or NUMBER.fullmatch(t) or re.fullmatch(r"(?i)i|i'm|am|doctor|dr|from|years?|age", t):
                break
            words.append(t)
        if words and not re.match(r"(?i)\W*(dr|doctor)\b", m[1]):
            out["name"] = " ".join(w[:1].upper() + w[1:] for w in latin(" ".join(words[:3])).split())
    if (m := AGED.search(text)) and 0 < int(m[1] or m[2]) <= 110:
        out["age"] = float(m[1] or m[2])
    if m := OWN_SEX.search(text):
        out["sex"] = "F" if re.search(r"(?i)female|woman", m[0]) else "M"
    return out
