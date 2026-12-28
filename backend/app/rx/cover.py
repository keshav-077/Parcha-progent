"""Coverage-directed revision (after Hossain et al., arXiv 2609.22239): nothing that was said may be missing from the page.

1. A second model lists the concepts of the conversation without seeing the draft.
2. Fixed rules find the concepts the draft does not hold.
3. The model writes only those, pointing at the lines.
4. Fixed rules decide what goes in: right speaker, an actual answer, every number spoken, not there already.
The paper adds everything and then loses precision, so step 4 is stricter. A medicine to prescribe is never added
silently: the doctor confirms that one thing.
"""
import re

from app.rx import numbers
from app.rx.build import period_days
from app.rx.extract import Finding, Node
from app.rx.schema import HeardItem, HeardVisit, Item, Line, Rx

LISTS = ("complaints", "history", "findings", "diagnosis", "tests", "advice")
FROM_DOCTOR = {"findings", "diagnosis", "tests", "advice", "medicines", "follow_up"}
EMPTY = {"the", "and", "for", "with", "has", "have", "had", "about", "patient", "since", "that", "this", "from", "was", "are", "not", "any", "his", "her", "per", "said",
         "reports", "reported", "feels", "feeling", "some", "sometimes", "history", "known", "taking", "takes", "does", "did", "been", "being", "their", "they", "who", "also",
         "denies", "without", "none", "advised", "advice", "currently", "approximately", "around", "provisional", "day", "days", "week", "weeks", "month", "months", "year", "years", "old"}
NO = re.compile(r"(?i)^(no|not|nope|nah|never|none|nothing|nahi|nahin|ledu|illa|नहीं|नही|జి? ?లేదు|లేదు|కాదు|இல்ல\w*|ಇಲ್ಲ|ഇല്ല|না|ના|ਨਹੀਂ)\b")
READABLE = re.compile(r"^[\x00-\u024f\u0900-\u097f\u0c00-\u0c7f\u2000-\u206f\s]*$")  # scripts whose number words we know


SAME = [(re.compile(rf"\b(?:{a})\b"), b) for a, b in (  # one illness, two names. Only true synonyms: a wrong pair would hide a fact
    (r"(?:high|raised|elevated) (?:blood pressure|bp)", "hypertension"), (r"high (?:blood )?sugar", "diabetes"), (r"heart attacks?", "myocardial infarction"),
    (r"shortness of breath|breathlessness|(?:difficulty|trouble) (?:in )?breathing|breathing difficulty|dyspnea", "dyspnoea"), (r"loose (?:motions?|stools?)|diarrhea", "diarrhoea"))]


def stems(text: str) -> set[str]:
    denied, text = _denies(text), text.lower()
    if denied:  # "No BP or sugar" is about the illnesses, not about a reading
        text = re.sub(r"\b(?:bp|blood pressure)\b", "hypertension", re.sub(r"\b(?:high|raised) (?=bp|blood pressure)", "", re.sub(r"\b(?:high )?(?:blood )?sugar\b", "diabetes", text)))
    for other, usual in SAME:
        text = other.sub(usual, text)
    return {w[:5] for w in re.findall(r"[a-z]{3,}", text) if w not in EMPTY} | {f"{float(n):g}" for n in re.findall(r"\d+(?:\.\d+)?", text)}


DAYS = {"monda", "tuesd", "wedne", "thurs", "frida", "satur", "sunda", "yeste", "janua", "febru", "march", "april", "june", "july", "augus", "septe", "octob", "novem", "decem"}  # as `stems` cuts them


def _exact(words: set[str]) -> set[str]:
    """Days, dates and numbers. Each is a fact of its own: "since Monday" is not said by "for 2 days"."""
    return {w for w in words if w[0].isdigit() or w in DAYS}


def _denies(text: str) -> bool:
    return re.match(r"(?i)(no|does not|do not|denies|never|non-)\b", text.strip()) is not None


def _kin(text: str) -> str:
    """Whose fact it is: "" for the patient. "Father has diabetes" says nothing about the patient's own diabetes."""
    m = re.search(r"(?i)\b((?:grand)?(?:father|mother)|dad|mom|brother|sister|son|daughter|wife|husband|uncle|aunt|cousin|child|children|family|relatives?|parents?)\b", text)
    return {"dad": "father", "mom": "mother"}.get(m[1].lower(), m[1].lower()) if m else ""


def _alike(a: str, b: str) -> bool:
    """Only facts about the same person, both said or both denied, can stand for one another."""
    return _denies(a) == _denies(b) and _kin(a) == _kin(b)


def _texts(rx: Rx) -> list[str]:
    out = [x.text for name in (*LISTS, "allergies") for x in getattr(rx, name)] + [f"{v.name} {v.value} {v.unit}" for v in rx.vitals]
    out += [f"{m.name} {m.generic} {m.strength} {m.dose} {m.frequency} {m.duration} {m.note} {m.food}" for m in rx.medicines]
    return [*out, rx.follow_up.text, "allergies allergy allergic" if rx.allergy_status != "not_asked" else ""]


def uncovered(nodes: list[Node], rx: Rx, lines: list[Line], about: str = "") -> list[Node]:
    """Concepts the page does not seem to hold. Too many is harmless: the next step skips what is there in other words."""
    left_out = {x.n for x in lines if x.left_out}
    texts, out = [*_texts(rx), about], []
    for n in nodes:
        words, page = stems(n.text), set().union(*(stems(t) for t in texts if _kin(t) == _kin(n.text)))
        if words and not (n.lines and set(n.lines) <= left_out) and (len(words & page) < 0.75 * len(words) or _exact(words) - page):
            out.append(n)
    return out[:40]


def denials(missing: list[Node], heard: HeardVisit) -> HeardVisit:
    """ "No cough" needs no rewriting: concepts of that kind go in as they are, and pass the same rules as everything else."""
    found = [HeardItem(text=m[1].strip(" ."), lines=n.lines) for n in missing if (m := re.match(r"(?i)(?:patient )?(?:no|denies)\s+(.{3,60})$", n.text.strip()))]
    found = [x for x in found if not re.search(r"(?i)allerg|smok|alcohol|drink|tobacco|drug|medic|condition|illness|family|father|mother|smell of|other symptom", x.text)]
    out: list[HeardItem] = []
    for x in [*heard.denied, *found]:  # the same denial in other words, once
        text = re.sub(r"(?i)^(no|denies)\s+", "", x.text)
        if not any(stems(text) & stems(y.text) and (stems(text) <= stems(y.text) or stems(y.text) <= stems(text)) for y in out):
            out.append(x)
    return heard.model_copy(update={"denied": out})


def answered_by(used: list[int], lines: list[Line]) -> list[int]:
    """If only the question was pointed at, take the answer that follows it as well."""
    cited = [x for x in lines if x.n in used]
    if not cited or not all(x.role == "doctor" and x.text.rstrip().endswith("?") for x in cited):
        return used
    out = list(used)
    for x in lines:
        if x.n > cited[-1].n:
            if x.role == "doctor":
                break
            out.append(x.n)
    return out[:40]


def _supported(text: str, used: list[int], section: str, by_n: dict[int, Line], solo: bool) -> bool:
    cited = [by_n[n] for n in used if n in by_n and not by_n[n].left_out]
    if not cited:
        return False
    if not solo:
        doctor, others = [x for x in cited if x.role in ("doctor", "unknown")], [x for x in cited if x.role != "doctor"]
        if section in FROM_DOCTOR and not doctor:
            return False
        if section not in FROM_DOCTOR and not others and all(x.text.rstrip().endswith("?") for x in cited):
            return False  # only the doctor's question
        if not _denies(text) and others and all(NO.match(x.text.strip()) and len(x.text.split()) <= 4 for x in others) and all(x.text.rstrip().endswith("?") for x in doctor):
            return False  # "Do you smoke?" "No."
    said = " ".join(x.text for x in cited)
    if not READABLE.match(said):
        return True
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)} <= numbers.numbers_in(said) | {float(n) for n in re.findall(r"\d+(?:\.\d+)?", said)}


def _there(text: str, texts: list[str]) -> bool:
    words = stems(text)
    return not words or any(_alike(t, text) and words <= stems(t) for t in texts)


def _settled(x, part: list) -> bool:
    """"Two days", "sorry, three": the draft read the same lines and kept the corrected value. The old one does not come back."""
    def parts(text: str) -> tuple[str, int | None]:
        name, _, when = text.partition(" × ")
        return name.strip().lower(), period_days(when.split(",")[0]) if when else None
    name, days = parts(x.text)
    return days is not None and any(parts(y.text)[0] == name and parts(y.text)[1] not in (None, days) and set(x.lines) < set(y.lines) for y in part)


def _again(x, part: list) -> bool:
    """The same words told once more: it leans on the same lines, and half of it is already there."""
    words = {w[:4] for w in stems(x.text) if not w[0].isdigit()}
    figures = {w for w in stems(x.text) if w[0].isdigit()}
    for y in part:
        old = stems(y.text)
        if _exact(stems(x.text)) - old:
            continue
        if set(x.lines) & set(y.lines) and _alike(x.text, y.text) and figures <= old and 2 * len(words & {w[:4] for w in old}) >= len(words):
            return True
    return False


def additions(extra: Rx, lines: list[Line], *pages: Rx) -> tuple[Rx, list[Finding]]:
    """What may go on the page by itself, and what is only worth mentioning. `pages`: the draft, and the page as it is now."""
    by_n, solo = {x.n: x for x in lines}, len({x.speaker for x in lines}) <= 1
    for name in (*LISTS, "allergies", "vitals"):
        for x in getattr(extra, name):
            x.lines = answered_by(x.lines, lines)
    have, new, doubts = [t for p in pages for t in _texts(p)], Rx(), []

    def doubt(what: str, used: list[int]) -> None:
        doubts.append(Finding(kind="missed", message=f"“{what}” may have been said, but it was not clear enough to add", lines=used))

    def mark(x, prefix="s"):
        return x.model_copy(update={"id": prefix + x.id, "added": True})

    for name in LISTS:
        for x in getattr(extra, name):
            if name == "complaints" and x.text.startswith("No "):  # several denials share one line
                kept = [t for t in re.split(r", no ", x.text[3:]) if not any(_denies(h) and stems("No " + t) <= stems(h) for h in have)]
                if not kept:
                    continue
                x = x.model_copy(update={"text": "No " + ", no ".join(kept)})
            if _there(x.text, have) or any(_again(x, getattr(p, name)) or _settled(x, getattr(p, name)) for p in pages):
                continue
            if x.held or not _supported(x.text, x.lines, name, by_n, solo):
                doubt(x.text, x.lines)
                continue
            getattr(new, name).append(mark(x))
            have.append(x.text)
    for a in extra.allergies:
        if _there(a.text, [b.text for p in pages for b in p.allergies]) or re.match(r"(?i)(any |the |some )?(medic|drug|food)\w*$", a.text.strip()):
            continue
        if any(p.allergy_status == "none" for p in pages) or not _supported(a.text, a.lines, "allergies", by_n, solo):
            doubts.append(Finding(kind="missed", message=f"Allergy to {a.text}? It may have been said", lines=a.lines))
        else:
            new.allergies.append(mark(a))
    if new.allergies:
        new.allergy_status = "known"
    elif extra.allergy_status == "none" and all(p.allergy_status == "not_asked" for p in pages):
        new.allergy_status = "none"
    readings = {v.name.lower() for p in pages for v in p.vitals}
    for v in extra.vitals:
        if v.name.lower() not in readings:
            if v.held or not _supported(v.value, v.lines, "vitals", by_n, solo):
                doubt(f"{v.name} {v.value}", v.lines)
            else:
                new.vitals.append(v.model_copy(update={"added": True}))
    names = [f"{m.name} {m.generic}" for p in pages for m in p.medicines]
    for m in extra.medicines:
        if m.name.strip() and not any(stems(m.name) & stems(n) for n in names) and _supported(m.strength, m.lines, "medicines", by_n, solo):
            new.medicines.append(mark(m).model_copy(update={"held": True}))
    if extra.follow_up.text and not any(p.follow_up.text or p.follow_up.date for p in pages) and _supported(extra.follow_up.text, extra.follow_up.lines, "follow_up", by_n, solo):
        new.follow_up = extra.follow_up
    return new, doubts


def put(rx: Rx, new: Rx, seen: set[str] | None = None) -> Rx:
    """The page with the additions. What this window has already shown is not put back after the doctor removed it."""
    seen, rx = seen or set(), rx.model_copy(deep=True)
    for name in (*LISTS, "allergies", "medicines"):
        part = getattr(rx, name)
        fresh = [x for x in getattr(new, name) if x.id not in seen and x.id not in {y.id for y in part}]
        if name in ("complaints", "history"):  # "Smokes" beside "Smokes a pack a day": keep the fuller one
            part[:] = [y for y in part if not (y.by == "heard" and any(_alike(x.text, y.text) and stems(y.text) and stems(y.text) < stems(x.text) for x in fresh))]
        if name == "history":  # habits and illness before relatives, as they were asked
            part += fresh
        else:
            at = next((i for i, y in enumerate(part) if isinstance(y, Item) and y.text.startswith("No ")), len(part)) if name == "complaints" else len(part)
            part[at:at] = fresh
    if "allergy_status" not in seen:
        if rx.allergies:
            rx.allergy_status = "known"
        elif rx.allergy_status == "not_asked" and new.allergy_status == "none":
            rx.allergy_status = "none"
    rx.vitals += [v for v in new.vitals if f"vital:{v.name}" not in seen and v.name not in {y.name for y in rx.vitals}]
    if new.follow_up.text and "follow_up" not in seen and not (rx.follow_up.text or rx.follow_up.date):
        rx.follow_up = new.follow_up
    return rx


def count(new: Rx) -> int:
    return sum(len(getattr(new, n)) for n in (*LISTS, "allergies", "medicines", "vitals")) + bool(new.follow_up.text) + (new.allergy_status == "none")
