"""Name, age, sex and phone as spoken, for a slip that lacks them. Fixed rules check each one against the words."""
import re
from datetime import date

from app.rx import numbers
from app.rx.schema import HeardPerson, Line
from app.rx.translit import sounds_in

WALK_IN = "Walk-in patient"
SEX = {
    "F": r"\b(female|woman|lady|girl|mahila|aurat|stree|ladki|aa?da|aadadi|aadavallu|ammayi|penn|hengasu|pregnant|daughter|wife|mother|sister)\b|महिला|औरत|स्त्री|लड़की|मुलगी|మహిళ|స్త్రీ|ఆడ|అమ్మాయి|ఫీమేల్|फीमेल|பெண்|ಮಹಿಳೆ|ಹೆಣ್ಣು|സ്ത്രീ|মহিলা|মেয়ে|મહિલા|સ્ત્રી|ਔਰਤ",
    "M": r"\b(male|man|gentleman|boy|purush|aadmi|ladka|maga|magavaaru|mogavadu|abbayi|aann?|gandu|son|husband|father|brother)\b|पुरुष|आदमी|लड़का|मुलगा|పురుష|మగ|అబ్బాయి|(?<!ఫీ)మేల్|(?<!फी)मेल|ஆண்|ಪುರುಷ|ಗಂಡು|പുരുഷ|পুরুষ|ছেলে|પુરુષ|ਮਰਦ",
}
DIGIT = {"zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}


def digits_in(text: str) -> str:
    """"nine eight four, 8 0" -> 98480. "double five" -> 55."""
    out, times = "", 1
    for t in re.findall(r"\d|[a-z]+", numbers.normalize(text)):
        if t in ("double", "triple"):
            times = 2 if t == "double" else 3
            continue
        d = t if t.isdigit() else DIGIT.get(t, "")
        out, times = out + d * times, 1
    return out


def said_sex(sex: str, text: str) -> bool:
    return sex in SEX and re.search(SEX[sex], text, re.IGNORECASE) is not None


def _age(p: HeardPerson, text: str, today: date) -> float | None:
    heard = numbers.numbers_in(text)
    if p.age is not None and p.age in heard:
        years = p.age / {"month": 12, "day": 365}.get(p.age_unit.lower().rstrip("s"), 1)
        return round(years, 1) if 0 <= years <= 120 else None
    if p.birth_year and (p.birth_year in heard or p.birth_year % 100 in heard):
        years = today.year - int(p.birth_year) - (1 if p.birth_month and p.birth_month > today.month else 0)
        return float(years) if 0 <= years <= 120 else None
    return None


def spoken(p: HeardPerson | None, lines: list[Line], doctor: str = "", today: date | None = None) -> dict:
    """Only what the cited words really hold."""
    if p is None or p.whose.lower().startswith("unsure"):
        return {}
    cited = [x for x in lines if x.n in p.lines and not x.left_out]
    text, out = " ".join(x.text for x in cited), {}
    if not text:
        return {}
    name = " ".join(w.capitalize() if w.isascii() and (w.islower() or w.isupper()) else w for w in re.sub(r"(?i)^(mr|mrs|ms|miss|master|baby|shri|smt|dr)\.?\s+", "", p.name.strip()).split())[:80]
    parts = [w for w in re.findall(r"[^\W\d_]{2,}", name)]
    mine = {w.lower() for w in re.findall(r"[^\W\d_]{3,}", doctor)}
    if parts and all(sounds_in(w, text) >= 0.75 for w in parts) and not ({w.lower() for w in parts} & mine):
        out["name"] = name
    if (age := _age(p, text, today or date.today())) is not None:
        out["age"] = age
    if said_sex(p.sex.upper()[:1], text):
        out["sex"] = p.sex.upper()[:1]
    phone = digits_in(p.phone)[-10:]
    if len(phone) == 10 and phone in digits_in(text):
        out["phone"] = phone
    return out


def fill(patient: dict, heard: dict) -> tuple[dict, str]:
    """Blanks to fill (what was typed is never changed), and a question if the slip and the talk disagree."""
    blank = {k: v for k, v in heard.items() if (patient.get(k) in (None, "") or (k == "name" and patient.get("name", "").startswith("Walk-in")))}
    typed, said = patient.get("age"), heard.get("age")
    if typed is not None and said is not None and abs(typed - said) > max(2, 0.1 * typed):
        return blank, f"The slip says {typed:g} years, but {said:g} was said. Is this the right patient?"
    if patient.get("sex") in ("M", "F") and heard.get("sex") in ("M", "F") and patient["sex"] != heard["sex"]:
        return blank, "The slip and the conversation differ on male or female. Is this the right patient?"
    return blank, ""
