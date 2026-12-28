"""Multilingual number and unit extraction used to stop invented or altered values.

Deliberately asymmetric: note/fact text is read strictly, source text leniently (all scripts
and spellings), so a mismatch means the value really is not in what was said.
"""
import re
import unicodedata
from itertools import pairwise

from app.rx.translit import latin, skeleton

EN = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "once": 1,
    "twice": 2, "thrice": 3, "half": 0.5,
}
MULT = {"hundred": 100, "thousand": 1000}
HI = {
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7, "आठ": 8,
    "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "पन्द्रह": 15,
    "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "आधा": 0.5, "डेढ़": 1.5,
    "ढाई": 2.5,
}
HI_MULT = {"सौ": 100, "हज़ार": 1000, "हजार": 1000}
# Romanized words that are also ordinary English words only count next to a time/dose word.
ROMAN = {
    "ek": 1, "teen": 3, "paanch": 5, "panch": 5, "chhe": 6, "saat": 7, "aath": 8, "dus": 10,
    "pandrah": 15, "bees": 20, "pachas": 50, "okati": 1, "oka": 1, "rendu": 2, "moodu": 3, "mudu": 3,
    "naalugu": 4, "nalugu": 4, "aidu": 5, "ayidu": 5, "aaru": 6, "enimidi": 8, "tommidi": 9, "padi": 10,
}
ROMAN_AMBIGUOUS = {"do": 2, "char": 4, "das": 10, "nau": 9, "edu": 7, "sau": 100}
UNIT_WORDS = {
    "din", "dino", "dinon", "hafte", "hafta", "mahine", "mahina", "saal", "ghante", "goli", "baar",
    "mg", "ml", "days", "day", "rojulu", "rojula", "rojuluga", "vaaram", "nela", "nelalu",
}
TE_STEMS = [
    ("ఒక", 1), ("రెండ", 2), ("రెండ్", 2), ("మూడ", 3), ("మూడ్", 3), ("నాలుగ", 4), ("నాల్గ", 4), ("నాల్", 4),
    ("ఐద", 5), ("అయిద", 5), ("ఐదు", 5), ("ఆరు", 6), ("ఆర్రో", 6), ("ఏడు", 7), ("ఎనిమిది", 8),
    ("తొమ్మిది", 9), ("పది", 10), ("పదిహేను", 15), ("ఇరవై", 20), ("యాభై", 50), ("వంద", 100),
]

DOSE_UNITS = {
    "mg": ["mg", "milligram", "milligrams", "मिलीग्राम", "एमजी", "మిల్లీగ్రామ", "మిల్లీగ్రాము", "ఎంజీ", "ఎంజి"],
    "mcg": ["mcg", "microgram", "micrograms", "माइक्रोग्राम", "మైక్రోగ్రామ"],
    "g": ["g", "gm", "gms", "gram", "grams", "ग्राम", "గ్రాము"],
    "ml": ["ml", "millilitre", "milliliter", "millilitres", "milliliters", "एमएल", "मिलीलीटर", "ఎంఎల్"],
    "units": ["unit", "units", "iu", "यूनिट", "యూనిట్"],
    "mmhg": ["mmhg", "mm hg"],
    "f": ["°f", "fahrenheit"],
    "c": ["°c", "celsius", "centigrade"],
    "kg": ["kg", "kgs", "kilo", "kilos", "किलो", "కిలో"],
    "percent": ["%", "percent", "प्रतिशत", "శాతం"],
}
TIME_UNITS = {
    "hour": ["hour", "hours", "hr", "hrs", "घंटा", "घंटे", "घंटों", "ghanta", "ghante", "గంట"],
    "day": [
        "day", "days", "daily", "din", "dino", "dinon", "दिन", "दिनों", "रोज", "रोज़", "roz", "रोజు",
        "రోజు", "రోజుల", "రోజులు", "రోజులుగా", "్రోజు", "rojulu", "rojula", "roju", "yesterday", "kal",
        "कल", "నిన్న", "ninna", "today", "आज", "ఈరోజు", "tonight", "morning", "night",
    ],
    "week": ["week", "weeks", "weekly", "hafta", "hafte", "हफ्ता", "हफ्ते", "हफ़्ते", "सप्ताह", "వారం", "వారాల", "వారాలు", "vaaram"],
    "month": ["month", "months", "monthly", "mahina", "mahine", "महीना", "महीने", "महीनों", "నెల", "nela"],
    "year": ["year", "years", "saal", "साल", "वर्ष", "సంవత్సర", "ఏళ్ళు", "ఏళ్లు", "ఏళ్ల", "samvatsaram"],
}
NEGATIONS = [
    "no", "not", "never", "nothing", "none", "without", "denies", "don't", "dont", "doesn't", "didn't",
    "haven't", "hasn't", "isn't", "nahi", "nahin", "nai", "नहीं", "नही", "ना", "न", "बिना", "లేదు",
    "లేవు", "లేదండి", "కాదు", "వద్దు", "ledu", "levu", "kaadu", "ledandi", "stopped", "negative",
]

_INDIC_DIGITS = {ord(c): str(i) for i, c in enumerate("०१२३४५६७८९")}
_INDIC_DIGITS |= {ord(c): str(i) for i, c in enumerate("౦౧౨౩౪౫౬౭౮౯")}


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_INDIC_DIGITS).casefold()


def tokens(text: str) -> list[str]:
    out, cur = [], []
    for ch in normalize(text):
        if ch.isalnum() or unicodedata.category(ch).startswith("M") or ch in "'’%°":
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def numbers_in(text: str, *, lenient: bool = True) -> set[float]:
    norm = normalize(text)
    found = {float(m.replace(",", "")) for m in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", norm)}
    toks = tokens(text)
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        value = None
        if t in EN:
            value = float(EN[t])
            if value >= 20 and value == int(value) and nxt in EN and 0 < EN[nxt] < 10:
                value += EN[nxt]
                i += 1
                nxt = toks[i + 1] if i + 1 < len(toks) else ""
        elif t in MULT:
            value = float(MULT[t])
        elif lenient and t in HI:
            value = float(HI[t])
        elif lenient and t in HI_MULT:
            value = float(HI_MULT[t])
        elif lenient and t in ROMAN:
            value = float(ROMAN[t])
        elif lenient and t in ROMAN_AMBIGUOUS and nxt in UNIT_WORDS:
            value = float(ROMAN_AMBIGUOUS[t])
        elif lenient and any("\u0c00" <= c <= "\u0c7f" for c in t):
            for stem, v in sorted(TE_STEMS, key=lambda s: -len(s[0])):
                if t.startswith(stem):
                    value = float(v)
                    break
        if value is not None:
            mult = MULT.get(nxt) or (HI_MULT.get(nxt) if lenient else None)
            if mult and value < mult:
                found.add(value)
                value *= mult
                i += 1
            found.add(value)
        i += 1
    if lenient:
        joined = " ".join(toks)
        if re.search(r"\b(a|an) (hour|day|week|month|year)\b|yesterday|\bkal\b|कल|నిన్న|\bninna\b", joined):
            found.add(1.0)
        if re.search(r"\bonce\b", joined):
            found.add(1.0)
    return found


# English numbers as the recogniser writes them in Indian letters: फोर्टी, ఫార్టీ. By their sound.
_SOUND = {skeleton(s): w for s, w in {"van": "one", "thri": "three", "for": "four", "faiv": "five", "siks": "six", "sevan": "seven", "eit": "eight", "ten": "ten", "elevan": "eleven", "tvelv": "twelve",
                                      "fiftin": "fifteen", "tventi": "twenty", "tharti": "thirty", "forti": "forty", "fifti": "fifty", "siksti": "sixty", "seventi": "seventy", "eiti": "eighty", "nainti": "ninety",
                                      "handred": "hundred", "thausand": "thousand"}.items()}
_PLAIN = {"tu": "two", "too": "two", "nain": "nine"}


def figures(said: str) -> set[float]:
    """Every number the doctor may have said, for checking a request against it: also "forty" in Indian letters, and "six fifty" for 650."""
    words = [t if t.isascii() else _PLAIN.get(latin(t).lower()) or _SOUND.get(skeleton(t)) or t for t in tokens(said)]
    found = numbers_in(said) | numbers_in(" ".join(words))
    for i, (a, b) in enumerate(pairwise(words)):
        if 0 < EN.get(a, 0) < 10 and EN.get(b, 0) >= 10:
            more = EN.get(words[i + 2], 0) if i + 2 < len(words) and EN[b] >= 20 else 0
            found |= {EN[a] * 100.0 + EN[b], EN[a] * 100.0 + EN[b] + (more if 0 < more < 10 else 0)}
    return found


def units_in(text: str, table: dict[str, list[str]]) -> set[str]:
    norm = normalize(text)
    toks = set(tokens(text))
    glued = set(re.findall(r"\d\s*([a-z°%]+)", norm))
    found = set()
    for unit, forms in table.items():
        for form in forms:
            f = normalize(form)
            if f.isascii() and f.isalpha():
                hit = f in toks or f in glued
            elif f.isascii():
                hit = f in norm
            else:  # Indic scripts inflect, so match as substring
                hit = f in norm
            if hit:
                found.add(unit)
                break
    return found


def doses_in(text: str) -> set[tuple[float, str]]:
    """Written values that carry a measuring unit, e.g. (500.0, "mg"). These must never drop out of a note."""
    norm = normalize(text)
    found = set()
    for unit, forms in DOSE_UNITS.items():
        for form in forms:
            f = normalize(form)
            boundary = r"(?![a-z])" if f.isascii() and f.isalpha() else ""
            for match in re.finditer(rf"(\d+(?:\.\d+)?)\s*{re.escape(f)}{boundary}", norm):
                found.add((float(match.group(1)), unit))
    toks = tokens(text)  # "twelve units": the same number, written as a word
    for unit in ("mg", "mcg", "ml", "units"):
        forms = {normalize(f) for f in DOSE_UNITS[unit]}
        for i, t in enumerate(toks):
            if t in forms and i and not toks[i - 1][0].isdigit():
                start = i
                while start and i - start < 4 and not toks[start - 1][0].isdigit() and numbers_in(toks[start - 1]):
                    start -= 1
                said = numbers_in(" ".join(toks[start:i])) if start < i else set()
                if said:
                    found.add((max(said), unit))
    return found


def has_negation(text: str) -> bool:
    toks = tokens(text)
    return any(t in NEGATIONS or t.endswith(("n't", "లేదు", "లేవు")) for t in toks)


CRITICAL_PATTERN_WORDS = {"tablet", "capsule", "syrup", "injection", "गोली", "టాబ్లెట్"}


def is_critical(text: str) -> bool:
    """Spans worth a second recognizer: values, units, dose words or negation."""
    return bool(
        numbers_in(text) - {1.0}
        or units_in(text, DOSE_UNITS)
        or set(tokens(text)) & CRITICAL_PATTERN_WORDS
        or has_negation(text)
    )
