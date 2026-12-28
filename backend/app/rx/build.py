"""Heard items -> prescription. Fixed rules only: tidy units, times of day and sources. Nothing is invented."""
import re
from datetime import date, timedelta

from app.rx import formulary, numbers
from app.rx.schema import (
    Allergy,
    FollowUp,
    HeardMedicine,
    HeardVisit,
    Item,
    Line,
    Medicine,
    Rx,
    Vital,
)

NOBODY = re.compile(r"\b(one|a|some|this|that|the) report\b|\breport (has |have )?(come|aa?y[ai]|vachindi|vochindi)|एक रिपोर्ट|रिपोर्ट आ|ఒక రిపోర్ట్|రిపోర్ట్ వచ్చింది", re.IGNORECASE)
SOMEBODY = re.compile(r"\b(madam|sir's|her|his|your|patient's|this patient|aap|inka|inki|unka|mee|meeru)\b|आप|इनक|मैडम|మేడమ్|మీ |ఈమె|ఈయన", re.IGNORECASE)
DESCRIBES = {"the", "that", "this", "same", "one", "a", "an", "it", "his", "her", "your", "my", "old", "new", "earlier", "previous", "usual", "regular", "daily", "morning", "night", "small", "big", "little", "unknown", "unidentified", "unnamed", "some", "white", "yellow", "red", "pink", "blue", "green", "round", "tab", "tabs", "tablet", "tablets", "cap", "caps", "capsule", "capsules", "medicine", "medicines", "medication", "syrup", "injection", "pill", "pills", "drug", "drugs", "goli", "dawai", "dawa", "mandu", "mathirai", "for", "of", "bp", "sugar", "thyroid", "pressure", "heart", "pain", "fever", "cold", "cough", "gas", "stomach"}


def small(text: str) -> str:
    """In the middle of a sentence: "Fever" becomes "fever", "BP or sugar" and "TB" stay."""
    return text if text[:2].isupper() else text[:1].lower() + text[1:]


def nameless(name: str) -> bool:
    """"the white tablet for BP" describes a medicine; it does not name one. Nor does "500"."""
    return all(w in DESCRIBES or re.fullmatch(r"\d+(mg|mcg|ml|g)?|mg|mcg|ml|g", w) for w in re.findall(r"[^\W_]+", name.lower())) and not formulary.lookup(name)


NO_NAME = "Medicine taken, name not known"
SAYS_NOTHING = re.compile(r"(?i)\b(name|unit|unknown|unidentified|not known|remember\w*|recall|identif\w*|strength|dose)\b")
TOOK = {"take", "takes", "took", "taken", "taking", "had", "patient", "currently", "stopped", "a", "once"}


def unnamed(med: Medicine) -> str:
    """A medicine nobody could name. Only what was said about it, and no claim that it is taken regularly."""
    details = [f"“{med.strength}” was said"] if med.strength else []
    for part in re.split(r"\s*[,;.]\s*", med.note):
        words = re.findall(r"[^\W_]+", part.lower())
        if not SAYS_NOTHING.search(part) and any(not (w.isdigit() or w in TOOK or w in WORDS or w in ("tablet", "tablets", "medicine", "pill", "of", "one")) for w in words):
            details.append(part)
    return ", ".join([NO_NAME if med.action != "stop" else "Medicine stopped, name not known", *details])


MORNING = re.compile(
    r"morning|breakfast|empty stomach|subah|savere|nashta|udayam|poddu|parag|सुबह|सवेरे|सकाळ|नाश्त|खाली पेट|ఉదయ|పొద్దు|పరగడుపు|"
    r"காலை|ಬೆಳಿಗ್ಗೆ|ಬೆಳಗ್ಗೆ|രാവിലെ|সকাল|સવાર|ਸਵੇਰ|ସକାଳ|1-0-0", re.IGNORECASE)
PATTERN = {"BD": "1-0-1", "TDS": "1-1-1", "QID": "1-1-1-1", "HS": "0-0-1"}
UNITS = {"bp": "mmHg", "pulse": "/min", "spo2": "%", "rr": "/min", "weight": "kg", "height": "cm", "sugar": "mg/dL"}
PERIOD = re.compile(r"(\d+)\s*(day|week|month|year)", re.IGNORECASE)
WORDS = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}


def plain(text: str) -> str:
    """Doctor's shorthand: 5/7 is five days, 2/52 two weeks, 1/12 one month. A period in Hindi or Telugu is put in English."""
    if not text.isascii():
        amounts, units = numbers.numbers_in(text), numbers.units_in(text, numbers.TIME_UNITS)
        if len(amounts) == 1 and len(units) == 1:
            n, unit = amounts.pop(), units.pop()
            return f"{n:g} {unit}{'' if n == 1 else 's'}"
    names = {"7": "day", "52": "week", "12": "month"}
    return re.sub(r"(?<![\d/])(\d{1,2})/(7|52|12)(?![\d/])", lambda m: f"{m[1]} {names[m[2]]}{'' if m[1] == '1' else 's'}", text)


def period_days(text: str) -> int | None:
    """"5 days", "two weeks", "1 month" -> days."""
    lowered = re.sub(r"\b(" + "|".join(WORDS) + r")\b", lambda m: str(WORDS[m.group(1)]), text.lower())
    m = PERIOD.search(lowered)
    if not m:
        return None
    return int(m.group(1)) * {"day": 1, "week": 7, "month": 30, "year": 365}[m.group(2).lower()]


def tidy_strength(text: str, match: formulary.Match | None) -> str:
    """Adds the unit only when the spoken number is a listed strength of that medicine."""
    text = re.sub(r"\s+", " ", text.strip())
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return re.sub(r"(?i)(\d)\s*(mg|mcg|ml|g|iu|%)\b", lambda m: f"{m[1]} {m[2].lower() if m[2].lower() != 'iu' else 'IU'}", text)
    if not match or len(match.generics) != 1:
        return text
    value, generic = float(text), match.generics[0]
    if generic.name == "Cholecalciferol" and value >= 400:
        return f"{text} IU"
    if value in generic.strengths:
        return f"{text} mg"
    if value / 1000 in generic.strengths:
        return f"{text} mcg"
    return text


def since(text: str, said: str) -> str:
    """"Fever × 3 days", "Loose motions since morning", "Fever, at night"."""
    when = plain(re.sub(r"(?i)^(since|for|from|((the )?(past|last)(?!\s+(night|evening|week|month|year|time|visit)\b)))\s+", "", said.strip()))
    told = re.match(r"(?i)\s*since\s", said) is not None
    if not when:
        return text
    if period_days(when) or when[:1].isdigit():
        return f"{text} × {when}"
    start = re.match(r"(?i)(this |yesterday|morning|night$|evening|last|birth|childhood|mon|tue|wed|thu|fri|sat|sun)", when)
    return f"{text} since {when}" if start or told else f"{text}, {when}"


ALREADY_NO = re.compile(r"(?i)\b(not|never|without|cannot)\b|n't\b")
NOT_DONE = re.compile(r"(?i)\b(not|never|without|n't)\b.{0,20}\b(measur|check|record|test|examin|done|taken)|n't.{0,20}\b(measur|check|record|test|examin|done|taken)")


def only_another(symptom: str, said: list[Line]) -> bool:
    """"Any fever, vomiting or chest pain?" "No vomiting." answers one of the three. The others stay unanswered."""
    def about(text: str) -> set[str]:
        return {w[:5] for w in re.findall(r"[a-z]{4,}", text.lower())}
    asked = set().union(*(about(x.text) for x in said if x.text.rstrip().endswith("?")))
    told = [x.text for x in said if not x.text.rstrip().endswith("?")]
    named = set().union(*(about(t) for t in told)) & asked
    this = about(symptom)
    return bool(told and named and this & asked and not this & set().union(*(about(t) for t in told)) and all(re.match(r"(?i)\W*no\b(?!\W*$)", t) and len(t.split()) <= 6 for t in told))


def ordered(text: str, condition: str) -> str:
    condition = re.sub(r"(?i)^only\s+", "", condition.strip())
    return f"{text} ({condition})" if condition and condition.lower() not in text.lower() else text


def unanswered(used: list[int], lines: list[Line]) -> bool:
    """It rests only on a doctor's question, and nobody else spoke before the doctor went on."""
    asked = [x for x in lines if x.n in used]
    if not asked or not all(x.role == "doctor" and re.search(r"\?\W*$", x.text) for x in asked):
        return False
    after = next((x for x in lines if x.n > asked[-1].n and x.text.strip()), None)
    return after is None or after.role == "doctor"


NO_ALLERGY = re.compile(r"(?i)^\W*(nk[dfa]*a|nil|none|no|nothing)\b|no known")
# The paper is shown to pharmacists and relatives. These, and habits, stay in the record; the doctor can still choose to print them.
DELICATE = re.compile(r"alcohol|cannabis|marijuana|ganja|cocaine|heroin|addict|sexual|\bHIV\b|syphilis|gonorrh|abortion|abuse|violence|suicid|self.?harm|schizo|bipolar|depress", re.IGNORECASE)
FOR_SYMPTOM = re.compile(
    r"\b(if|when|only)\b.*\b(fever|pain|vomit|headache|needed|required|itch|loose|cough)"
    r"|\b(ulti|ultai|bukhar|dard|khujli|khansi|jwaram|noppi|vanti|vanthi|fever|pain|vomiting)\b.{0,20}\b(to|toh|par|hone|aaye|unte|vaste|aite|ayite)\b", re.IGNORECASE)
# When to take it with food, as doctors say it. Used only if the model left it out.
FOOD = {
    "after": r"after (the )?(food|meals?|breakfast|lunch|dinner|eating)|khan[ae] ke baad|खान[ेा] के बाद|भोजन के बाद|जेवणानंतर|తిన్న ?(తర్వాత|తరువాత)|తిన్నాక|భోజనం (తర్వాత|తరువాత)|tinna ?(tarvata|taruvata)|tinnaka|"
             r"சாப்பிட்ட ?(பிறகு|பின்)|சாப்பாட்டுக்கு(ப்)? பி|ಊಟದ ನಂತರ|ಊಟ ಆದ|ഭക്ഷണ(ത്തിന്|ം) ?(ശേഷം|കഴിഞ്ഞ)|খাওয়ার পর|જમ્યા પછી|ਖਾਣੇ ਤੋਂ ਬਾਅਦ",
    "before": r"before (the )?(food|meals?|breakfast|lunch|dinner|eating)|khan[ae] se pehle|खान[ेा] से पहले|भोजन से पहले|जेवणाआधी|తినే ?ముందు|తినక ?ముందు|భోజనానికి ముందు|thine mundu|tine mundu|சாப்பிடு(ம்|வதற்கு) ?முன்|சாப்பாட்டுக்கு முன்|"
              r"ಊಟಕ್ಕೆ (ಮೊದಲು|ಮುಂಚೆ)|ಊಟದ ಮುಂಚೆ|ഭക്ഷണത്തിന് മുമ്പ്|খাওয়ার আগে|જમતા પહેલા|ਖਾਣੇ ਤੋਂ ਪਹਿਲਾਂ",
    "empty_stomach": r"empty stomach|khali pet|खाली पेट|रिकाम्या पोटी|ఖాళీ కడుపు|పరగడుపు|paragadupu|khali kadupu|வெறும் வயிற்|ಖಾಲಿ ಹೊಟ್ಟೆ|വെറും ?വയറ്റ|খালি পেট|ખાલી પેટ|ਖਾਲੀ ਪੇਟ"}


def food_in(text: str) -> str:
    """after, before or empty_stomach, if exactly one of them was said."""
    said = [k for k, words in FOOD.items() if re.search(words, text, re.IGNORECASE)]
    return said[0] if len(said) == 1 else ""


# "If the fever continues after two days, start Azithral" is a later start, not "when needed"
STARTS_LATER = re.compile(r"contin|persist|still|after|\bnot\b|n't|\bno\b|worse|days?\b|tomorrow|start|begin|repeat|again", re.IGNORECASE)


def _slots(m: HeardMedicine, said: str) -> str:
    values = [m.morning, m.noon, m.evening, m.night]
    given = [v for v in values if v]
    if len(set(given)) > 1 and len(given) == {"BD": 2, "TDS": 3, "QID": 4}.get(m.frequency):
        # Unequal amounts (insulin 20 and 12) are the dose itself. Only their places follow the convention.
        amounts = [f"{v:g}" for v in given]
        if m.frequency != "BD":
            return "-".join(amounts)
        if not (m.morning and m.noon):
            return f"{amounts[0]}-0-{amounts[1]}"
    if (m.frequency in ("TDS", "QID") and len(set(given)) < 2) or (m.frequency == "BD" and len(set(given)) < 2 and not (m.morning and m.noon)):
        # Models place the middle dose oddly (1-0-1-1). The convention is fixed; only the amount can differ.
        amount = f"{given[0]:g}" if given else "1"
        return PATTERN[m.frequency].replace("1", amount)
    if any(values):
        if m.frequency == "OD" and m.morning and not (m.noon or m.evening or m.night) and not MORNING.search(said):
            return ""  # "once a day" with no time said: do not choose one
        a, b, c, d = (f"{v or 0:g}" for v in values)
        if m.evening and m.night:
            return f"{a}-{b}-{c}-{d}"
        return f"{a}-{b}-{c if m.evening else d}"
    return PATTERN.get(m.frequency, "")


ONE = re.compile(r"(?i)^(1|one)\s*(tab|tablet|cap|capsule|pill)s?\.?$")
PILL = re.compile(r"(?i)\b(tab|cap|pill|goli|gooli|maatra|matra|mathirai|billa)|गोल[ीि]|गोळी|टैब|कैप|మాత్ర|బిళ్ళ|టాబ్|క్యాప్|மாத்திரை|ಮಾತ್ರೆ|ഗുളിക|বড়ি|ট্যাবলেট|ગોળી|ਗੋਲੀ")


def medicine(m: HeardMedicine, mid: str, lines: list[int], said: str) -> Medicine:
    if nameless(m.name):
        number = re.search(r"\d+(?:\.\d+)?\s*(?:mg|mcg|ml|g)?\b", m.name)  # "tablet 500": the number is all that is known
        described = m.name if re.search(r"[^\W\d_]", m.name) else ""
        m = m.model_copy(update={"name": "", "strength": m.strength or (number.group() if number else ""), "note": m.note or described or m.heard[:80]})
    match = formulary.lookup(m.name)
    name = re.sub(r"\s+", " ", m.name).strip()
    strength = m.strength.strip()
    tail = re.search(r"\s(\d+(?:\.\d+)?)\s*(?:mg)?$", name, re.IGNORECASE)
    if tail and match and (not strength or strength.startswith(tail.group(1))):  # "Dolo 650" = Dolo, 650
        name, strength = name[: tail.start()].strip(" -"), strength or tail.group(1)
    frequency, pattern = m.frequency, _slots(m, said)
    if not frequency and pattern:
        doses = sum(1 for x in pattern.split("-") if x != "0")
        frequency = {1: "OD", 2: "BD", 3: "TDS", 4: "QID"}.get(doses, "OTHER")
    if frequency == "OD" and pattern == "0-0-1":
        frequency = "HS"
    when = f"{m.condition} {m.note}"
    if not frequency and FOR_SYMPTOM.search(when) and not STARTS_LATER.search(when):
        frequency = "SOS"  # "Dolo if there is fever"
    dose = m.dose.strip()
    if ONE.match(dose) and not PILL.search(said) and 1.0 not in numbers.numbers_in(re.sub(r"(?i)\b(an?|once)\b", "", said)):
        dose = ""  # models like to add "1 tablet"; nobody said it, and 1-0-1 already means one each time
    uneven = len(set(pattern.split("-")) - {"0"}) > 1  # 20-0-12 already says how many; "20 units" beside it would contradict
    if match and "insulin" in match.classes and (uneven or not re.search(r"(?i)unit|iu", dose)):
        dose = "units"
    action = {"continue": "continue", "change": "change", "increase": "change", "decrease": "change", "stop": "stop",
              "stopped": "stop"}.get(m.change.lower(), "new")
    return Medicine(
        id=mid, name=(match.label if match and match.score < 1 else name)[:120], generic=(match.generic_name if match else "")[:200],
        form=m.form.lower()[:30], strength=tidy_strength(strength, match)[:40], dose=dose[:60], frequency=frequency,
        pattern=pattern, food=m.food, duration=plain(m.duration)[:60], note="; ".join(x for x in (m.condition and "Start only " + re.sub(r"(?i)^(start )?(only )?", "", m.condition.strip()), m.note) if x)[:300], action=action,
        heard=m.heard[:300], lines=lines,
    )


def vital(name: str, value: str, unit: str, lines: list[int]) -> Vital | None:
    canon = {"temperature": "Temp", "temp": "Temp", "blood pressure": "BP", "bp": "BP", "pulse": "Pulse", "pr": "Pulse",
             "heart rate": "Pulse", "spo2": "SpO2", "oxygen": "SpO2", "saturation": "SpO2", "rr": "RR", "weight": "Weight",
             "height": "Height", "sugar": "Sugar", "rbs": "Sugar", "fbs": "Sugar", "blood sugar": "Sugar"}
    name = canon.get(name.strip().lower(), name.strip()[:30])
    value = re.sub(r"(?i)\s*(over|by|upon|बाई|బై)\s*", "/", value.strip()) if name == "BP" else value.strip()
    if not value:
        return None
    if name == "Temp" and unit.strip().upper()[-1:] in ("F", "C"):
        unit = "°" + unit.strip().upper()[-1]
    if not unit:
        unit = UNITS.get(name.lower(), "")
        number = re.match(r"\d+(\.\d+)?", value)
        if name == "Temp" and number:
            unit = "°F" if float(number.group()) > 45 else "°C"
    return Vital(name=name, value=value[:30], unit=unit[:20], lines=lines)


def build(heard: HeardVisit, lines: list[Line], last: Rx | None = None, sex: str = "", patient_name: str = "") -> tuple[Rx, list[Line], list[Item]]:
    """Returns the draft, the lines with roles and left-out marks, and the patient's own worries."""
    by_n = {x.n: x.model_copy() for x in lines}
    roles = {s.id.strip("[] ").lower(): s.role.lower() for s in heard.speakers}
    solo = len({x.speaker for x in lines}) <= 1
    for x in by_n.values():
        x.role = "doctor" if solo else roles.get(x.speaker.lower(), x.role)
    for o in heard.left_out:
        for n in o.lines:
            if n in by_n:
                by_n[n].left_out = (o.why or "Not about this patient")[:120]
    count = {"n": 0}

    def src(item) -> list[int]:
        """Lines that exist. If all of them were also left out, the model contradicts itself: see `held`."""
        valid = [n for n in dict.fromkeys(item.lines) if n in by_n]
        return [n for n in valid if not by_n[n].left_out] or valid

    def held(item) -> bool:
        """Whose is it? The model may say it is unsure; two fixed rules do not rely on it."""
        if item.whose.lower().startswith("unsure"):
            return True
        cited = [by_n[n] for n in item.lines if n in by_n]
        if cited and all(x.left_out for x in cited):
            return True  # used for this patient, yet left out as someone else's: never drop it silently
        said = [by_n[n] for n in item.lines if n in by_n and not by_n[n].left_out]
        if not said or any(x.role in ("doctor", "patient") for x in said):
            return False
        text = " ".join(x.text for x in said)
        names = [w for w in patient_name.split() if len(w) > 1]
        named = any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.IGNORECASE) for w in names)  # "Ram" is not in "gram"
        if NOBODY.search(text) and not SOMEBODY.search(text) and not named:
            return True
        wrong = {"F": r"\b(he|his|him)\b", "M": r"\b(she|her)\b"}.get(sex)
        return bool(wrong and re.search(wrong, text, re.IGNORECASE))

    def answered(item) -> bool:
        """"No asthma" needs somebody's answer, not only the doctor's question."""
        said = [by_n[n] for n in item.lines if n in by_n]
        if not solo and only_another(item.text, said):
            return False
        return solo or not said or any(x.role not in ("doctor", "unknown") or not x.text.rstrip().endswith("?") and x.role != "doctor" for x in said)

    def nid(prefix: str) -> str:
        count["n"] += 1
        return f"{prefix}{count['n']}"

    def items(source, prefix, make=lambda x: x.text) -> list[Item]:
        out = []
        for x in source:
            text, used = make(x).strip(), src(x)
            text = text[:1].upper() + text[1:] if text[:2].islower() else text
            if text and used is not None:
                out.append(Item(id=nid(prefix), text=text[:600], lines=used[:40], held=held(x) or (prefix in "ch" and not solo and unanswered(used, list(by_n.values())))))
        return once(out)

    def once(found: list[Item]) -> list[Item]:
        """The same words again are the same fact: one line, resting on every place it was said."""
        out: dict[str, Item] = {}
        for x in found:
            if (same := out.get(x.text.lower())) is None:
                out[x.text.lower()] = x
            else:
                same.lines, same.held = sorted({*same.lines, *x.lines})[:40], same.held and x.held
        return list(out.values())

    rx = Rx(language=heard.patient_language[:2].lower() or "en")
    def complaint(x) -> str:
        text = since(x.text, x.since)
        if x.certainty.lower().startswith("poss") and "possible" not in text.lower():
            text = "Possible " + small(text)
        return f"{text}, {x.detail}" if x.detail and x.detail.lower() not in text.lower() else text

    def relative(x) -> str:
        text = re.sub(rf"(?i)^(his |her |the )?{re.escape(x.who)}('s)?\s+(has |had |is |was )?", "", x.text.strip()) if x.who else x.text
        return f"{x.who.capitalize()}: {text}" if x.who else text

    rx.complaints = items(heard.complaints, "c", complaint)
    denied = [(x, src(x)) for x in heard.denied if answered(x)]
    denied = [(re.sub(r"(?i)^(no|not|denies)\s+", "", x.text).strip(), used) for x, used in denied if used is not None and x.text.strip()]
    negative = [x for x in denied if ALREADY_NO.search(x[0])]  # "Blood pressure not measured" says no by itself
    denied = [x for x in denied if x not in negative]
    if denied:
        rx.complaints.append(Item(
            id=nid("c"), text="No " + ", no ".join(small(t) for t, _ in denied)[:590],
            lines=sorted({n for _, used in denied for n in used})[:40], quiet=len(denied) > 6))
    rx.complaints += [Item(id=nid("c"), text=t[:1].upper() + t[1:600], lines=used[:40]) for t, used in negative if not NOT_DONE.search(t)]
    rx.history = items(heard.conditions, "h", lambda x: f"{x.text} ({x.since})" if x.since else x.text)
    for m in heard.taking:
        if (used := src(m)) is not None and not re.match(r"(?i)\W*(no|none|nil)\b", m.name) and (m.name.strip() or m.note.strip() or m.heard.strip()):
            med = medicine(m, "x", used, " ".join(by_n[n].text for n in used))
            word = "Stopped" if med.action == "stop" else "Taking"
            detail = " ".join(x for x in (med.name, med.strength) if x)
            if not med.name.strip():
                rx.history.append(Item(id=nid("h"), text=unnamed(med)[:600], lines=used[:40], held=held(m)))
                continue
            rx.history.append(Item(id=nid("h"), text=f"{word} {detail}" + (f", {note}" if (note := re.sub(r"(?i)^(stopped|taking|currently taking)\s*", "", m.note.strip())) else ""), lines=used[:40], held=held(m)))
    habits = [x.model_copy(update={"quiet": True}) for x in items(heard.habits, "h")]
    rx.history = [x.model_copy(update={"quiet": bool(DELICATE.search(x.text))}) for x in rx.history + items(heard.family_social, "h", relative)] + habits
    nothing = [a for a in heard.allergies if NO_ALLERGY.search(a.to)]  # "I have NKDA allergy": no known drug allergies
    for a in heard.allergies:
        if (used := src(a)) is not None and a.to.strip() and a not in nothing:
            rx.allergies.append(Allergy(id=nid("a"), text=a.to[:600], reaction=a.reaction[:200], lines=used[:40]))
    if rx.allergies:
        rx.allergy_status = "known"
    elif nothing or (heard.no_allergies and src(heard.no_allergies)):
        rx.allergy_status = "none"
    for v in heard.vitals:
        if (used := src(v)) is not None and (made := vital(v.name, v.value, v.unit, used[:40])):
            rx.vitals.append(made.model_copy(update={"held": held(v)}))
    rx.findings = items(heard.findings, "f")
    rx.findings += [Item(id=nid("f"), text=t[:1].upper() + t[1:600], lines=used[:40]) for t, used in negative
                    if NOT_DONE.search(t) and t.lower() not in {f.text.lower() for f in rx.findings}]
    vital_values = {(v.name.lower(), v.value) for v in rx.vitals}
    results = [r for r in heard.results if r.name.strip() and r.value.strip() and (r.name.strip().lower(), r.value.strip()) not in vital_values]
    rx.findings += items(results, "r", lambda x: f"{x.name} {x.value} {x.unit}".strip())
    rx.diagnosis = items(heard.diagnosis, "d", lambda x: x.text + ("" if x.certainty.lower().startswith("def") or "?" in x.text else " (provisional)"))
    for m in heard.medicines:
        if (used := src(m)) is not None and (m.name.strip() or m.note.strip() or m.heard.strip()):
            made = medicine(m, nid("m"), used[:40], " ".join(by_n[n].text for n in used)).model_copy(update={"held": held(m)})
            alone = [n for n in used if by_n[n].role == "doctor" and sum(n in o.lines for o in heard.medicines) == 1]
            if not made.food and made.action != "stop":
                made.food = food_in(m.heard) or food_in(" ".join(by_n[n].text for n in alone))
            rx.medicines.append(made)
    if last and heard.same_as_last and src(heard.same_as_last):
        have = {(m.generic or m.name).lower() for m in rx.medicines}
        for m in last.medicines:
            if m.action != "stop" and (m.generic or m.name).lower() not in have:
                rx.medicines.append(m.model_copy(update={
                    "id": nid("m"), "by": "last_visit", "action": "continue", "lines": heard.same_as_last.lines[:40], "heard": ""}))
    rx.tests, rx.advice = items(heard.tests, "t", lambda x: ordered(x.text, x.condition)), items(heard.advice, "v")
    if heard.follow_up and (used := src(heard.follow_up)) is not None:
        rx.follow_up = FollowUp(text=plain(heard.follow_up.text or heard.follow_up.after)[:300], lines=used[:40])
        if days := period_days(plain(heard.follow_up.after or heard.follow_up.text)):
            rx.follow_up.date = (date.today() + timedelta(days=days)).isoformat()
    if last:  # an allergy never disappears because nobody repeated it
        known = {a.text.lower() for a in rx.allergies}
        rx.allergies += [a.model_copy(update={"id": nid("a"), "by": "last_visit", "lines": []}) for a in last.allergies if a.text.lower() not in known]
        if rx.allergies:
            rx.allergy_status = "known"
    return rx, list(by_n.values()), items(heard.patient_worries, "w")
