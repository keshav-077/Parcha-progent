"""What the doctor should look at before signing. Deterministic: the same prescription always gives the same checks.

"must" = said once before signing; the doctor may sign in spite of it. "look" = worth a glance. Kept short on purpose: a doctor
who sees forty warnings reads none.
"""
import hashlib
import json
import re

from app.rx import formulary, numbers
from app.rx.build import NO_NAME, food_in, period_days, unanswered
from app.rx.extract import Finding
from app.rx.schema import Check, Choice, Line, Medicine, Rx
from app.rx.translit import sounds_in

ALLERGY_GROUPS = {
    "penicillin": {"penicillin"}, "sulfa": {"sulfa"}, "sulpha": {"sulfa"}, "sulphonamide": {"sulfa"}, "nsaid": {"nsaid"},
    "painkiller": {"nsaid"}, "pain killer": {"nsaid"}, "cephalosporin": {"cephalosporin"}, "quinolone": {"quinolone"},
}
# Said first and always in full before signing. Everything else is only mentioned.
DANGER = {"allergy", "allergy_rel", "pair", "condition", "max", "child", "next_patient", "wrong_slip"}
RELATED = {"penicillin": ("cephalosporin", "can cross-react with penicillin allergy")}

PAIRS = [  # (one side, other side, why). Class or generic name.
    ("pde5", "nitrate", "dangerous fall in blood pressure"),
    ("anticoagulant", "nsaid", "raises bleeding risk"),
    ("anticoagulant", "antiplatelet", "raises bleeding risk"),
    ("Warfarin", "Metronidazole", "raises INR"),
    ("Warfarin", "Fluconazole", "raises INR"),
    ("acei", "arb", "two blockers of the same system: kidney and potassium risk"),
    ("acei", "potassium_sparing", "can raise potassium"),
    ("arb", "potassium_sparing", "can raise potassium"),
    ("Clarithromycin", "Simvastatin", "muscle damage risk"),
    ("Clarithromycin", "Atorvastatin", "muscle damage risk"),
    ("opioid", "ssri", "serotonin syndrome risk"),
    ("opioid", "benzodiazepine", "can depress breathing"),
    ("Clopidogrel", "Omeprazole", "weakens clopidogrel"),
    ("Clopidogrel", "Esomeprazole", "weakens clopidogrel"),
    ("Methotrexate", "nsaid", "methotrexate toxicity risk"),
    ("Methotrexate", "Sulfamethoxazole", "bone marrow toxicity risk"),
    ("Domperidone", "Clarithromycin", "heart rhythm risk"),
    ("Theophylline", "Ciprofloxacin", "raises theophylline level"),
]
CONDITIONS = [  # (words in the history, class or generic, why)
    (r"pregnan|garbh|\bLMP\b|\bUPT\b|amenorr|(missed|late|delayed|overdue|no) (menstrual |monthly )?period|period(s)? (\w+ )?(missed|late|delayed|overdue)|missed menses", {"acei", "arb", "statin", "tetracycline", "nsaid", "Warfarin", "Methotrexate", "quinolone"}, "check she is not pregnant, or review it in pregnancy"),
    (r"kidney|renal|\bckd\b|creatinine (high|raised)", {"nsaid", "biguanide"}, "review in kidney disease"),
    (r"ulcer|gastritis|gi bleed", {"nsaid"}, "can worsen a stomach ulcer or gastritis"),
    (r"asthma|copd", {"betablocker_ns"}, "can trigger bronchospasm"),
    (r"asthma", {"nsaid"}, "ask about aspirin-sensitive asthma"),
    (r"heart failure|\bchf\b", {"nsaid", "Pioglitazone"}, "can worsen heart failure"),
    (r"liver|hepat|cirrho|jaundice", {"Paracetamol", "Methotrexate"}, "review dose in liver disease"),
]
CHILD = [
    (16, "Aspirin", "avoid aspirin under 16 (Reye's syndrome)"),
    (12, "Nimesulide", "nimesulide is not allowed under 12 in India"),
    (12, "opioid", "avoid opioids in young children"),
    (8, "tetracycline", "tetracyclines stain teeth under 8"),
    (18, "quinolone", "quinolones are usually avoided under 18"),
    (6, "Loperamide", "avoid loperamide in young children"),
]
# What patients themselves say, in their own script. The warning must not depend on the notes having kept it.
SPOKEN_CONDITIONS = {
    "pregnan": r"pregnan|garbh|प्रेग्नें|प्रेगनें|प्रेग्नन्|गर्भ|గర్భ|ప్రెగ్నె|கர்ப்ப|பிரக்னன்|ಗರ್ಭಿಣಿ|ಪ್ರೆಗ್ನೆ|ഗർഭ|പ്രെഗ്ന|গর্ভ|প্রেগন্যা|ગર્ભ|પ્રેગ્ન|ਗਰਭ|ਪ੍ਰੈਗਨ",
    "kidney": r"\bkidney|किडनी|కిడ్నీ|கிட்னி|சிறுநீரக|ಕಿಡ್ನಿ|കിഡ്നി|কিডনি|કિડની|ਕਿਡਨੀ",
}
NOT_THEIRS = re.compile(
    r"\b(no|not|never|nahi|nahin|ledu|illa|mother|father|wife|husband|sister|brother|daughter|son|amma|nanna|maa|papa|negative|are you|kya)\b|n't|\?|क्या|नहीं|नाही|లేదు|లేను|కాదు|இல்ல|ಇಲ್ಲ|ഇല്ല|না\b|নেই|નથી|ਨਹੀਂ"
    r"|माँ|मां|पिता|बहन|भाई|पत्नी|అమ్మ|నాన్న|భార్య|అక్క|చెల్లి|அம்மா|அப்பா|மனைவி", re.IGNORECASE)
BARE_YES = re.compile(r"(?i)((yes|yeah|yah|ya|ha|haa|haan|han|ji|avunu|aunu|aam|aama|howdu|athe|hyan|ho|doctor|sir|madam|garu|హా|అవును|ఆ|అవునండి|డాక్టర్|గారు|हाँ|हां|हा|जी|होय|डॉक्टर|ஆமா|ஆமாம்|ஆம்|ಹೌದು|അതെ|হ্যাঁ|হা|હા|ਹਾਂ)\s*){1,3}")
ONE_OFF = {"SOS", "STAT"}
ON_SKIN = re.compile(r"gel|cream|oint|lotion|spray|drop|inhal|powder|patch", re.IGNORECASE)
LIQUID = re.compile(r"syr|susp|liquid|solution|\bml\b", re.IGNORECASE)
IF_NEEDED = re.compile(r"\bsos\b|needed|only (if|when)|if (fever|pain)|when (fever|pain)", re.IGNORECASE)


def _mg(strength: str) -> float | None:
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(mg|mcg|g)?\s*$", strength, re.IGNORECASE)
    if not m or not m.group(2):
        return None
    return float(m.group(1)) * {"mg": 1, "mcg": 0.001, "g": 1000}[m.group(2).lower()]


def _per_day(m: Medicine) -> float | None:
    if re.fullmatch(r"[\d.]+(-[\d.]+){2,3}", m.pattern):
        return sum(float(x) for x in m.pattern.split("-"))
    return {"OD": 1, "HS": 1, "BD": 2, "TDS": 3, "QID": 4}.get(m.frequency)


def _nums(text: str) -> set[float]:
    return {float(x) for x in re.findall(r"\d+(?:\.\d+)?", numbers.normalize(text))}


LABS = re.compile(
    r"\b(ha?emoglobin|hb|hba1c|creatinine|urea|sugar|glucose|cholesterol|ldl|hdl|triglycerides?|tsh|platelets?|wbc|tlc|esr|crp|bilirubin|sgpt|sgot|"
    r"potassium|sodium|uric acid|vitamin d|b12|inr|spo2|saturation|bp|pulse|temperature|weight)\b[^\d.?!]{0,24}(\d+(?:[./]\d+)?)", re.IGNORECASE)
PARTS = r"knee|ear|eye|leg|arm|hand|foot|shoulder|hip|breast|ankle|elbow|wrist|side|kidney|flank"


def _printed(part) -> str:
    """The words the page shows. Quotes of what was heard, ids and dates must not count as "it is on the page"."""
    if isinstance(part, dict):
        return " ; ".join(_printed(v) for k, v in part.items() if k not in ("id", "heard", "lines", "by", "generic", "date"))
    if isinstance(part, list):
        return " ; ".join(_printed(v) for v in part)
    return part if isinstance(part, str) else ""


OFTEN = [("BD", r"\b(twice|bd|b\.d|two times|2 times)\b"), ("TDS", r"\b(thrice|tds|tid|three times|3 times)\b"), ("QID", r"\b(four times|4 times|qid)\b"),
         ("SOS", r"\b(sos|when needed|if needed|as needed)\b"), ("OD", r"\b(once|od|daily|every ?day)\b")]


def _already_there(should_be: str, m: Medicine) -> bool:
    """The correction the second look asks for is how often it is taken, and the page says exactly that."""
    code = next((c for c, words in OFTEN if re.search(words, should_be, re.IGNORECASE)), "")
    if not code or not _nums(should_be) <= _nums(f"{m.strength} {m.dose} {m.pattern} {m.duration}"):
        return False
    night, morning = (re.search(w, should_be, re.IGNORECASE) for w in (r"\bnight|bedtime", r"\bmorning"))
    slots = m.pattern.split("-")
    if (night and slots[-1] == "0") or (morning and slots[0] == "0") or ((night or morning) and not m.pattern):
        return False
    return code == ("OD" if m.frequency == "HS" else m.frequency)


def _conflicts(rx: Rx, add) -> None:
    """Two answers to one question: ask, never choose."""
    groups: dict[str, list] = {}
    for c in rx.complaints:
        if " × " in c.text or " since " in c.text:
            groups.setdefault(re.split(r" × | since ", c.text)[0].strip().lower(), []).append(c)
    for name, same in groups.items():
        told: dict[str, list] = {}  # what was said about how long, without the rest of the line
        for c in same:
            told.setdefault(re.split(r" × | since ", c.text, maxsplit=1)[1].split(",")[0].strip(), []).append(c)
        if len(told) > 1:
            lines = [n for c in same for n in c.lines]
            if len({period_days(w) is None for w in told}) > 1:  # "2 days" and "since Monday" can both be true: nothing is dropped
                add("must", "two_answers", f"{name.capitalize()}: {' and since '.join(sorted(told, key=lambda w: period_days(w) is None))}. Do they fit together?", same[0].id, "", "|".join(told), lines)
            else:
                add("must", "two_answers", f"{name.capitalize()}: {' or '.join(told)}? Both were said", same[0].id, "", "|".join(told), lines,
                    [Choice(label=w, drop=[o.id for o in same if o not in mine]) for w, mine in told.items()])
    plain = {re.sub(r"\s*(\(| × | since |,).*", "", x.text).strip().lower(): x for x in [*rx.complaints, *rx.history] if not re.match(r"(?i)no\b", x.text)}
    for x in [*rx.complaints, *rx.history]:
        for part in re.split(r"(?i),\s*no\s+", re.sub(r"(?i)^no\s+", "", x.text)) if re.match(r"(?i)no\s", x.text) else ():
            if (yes := plain.get(part.strip().lower())) is not None:  # "Diabetes" and "No diabetes" on one page
                add("must", "yes_and_no", f"{yes.text}: yes or no? The page says both", yes.id, "", part, sorted({*yes.lines, *x.lines}), [Choice(label="They do not have it", drop=[yes.id])])
    sides: dict[str, dict[str, list]] = {}
    page = [*rx.complaints, *rx.findings, *rx.tests]
    if not any(re.search(r"\b(both|bilateral|b/l)\b", x.text, re.IGNORECASE) for x in page):
        for x in page:
            if re.match(r"(?i)no\b", x.text):  # "No right ear pain" agrees with pain on the left
                continue
            for side, part in re.findall(rf"(?i)\b(left|right)\s+({PARTS})", re.sub(r"(?i)\b(not|no|never)\b[^,.;]*", "", x.text)):
                sides.setdefault(part.lower(), {}).setdefault(side.lower(), []).append(x)
    for part, found in sides.items():
        if len(found) == 2:
            items = [x for v in found.values() for x in v]
            add("must", "side", f"Right {part} or left {part}? Both are on the page", items[0].id, "", part, [n for x in items for n in x.lines])


def run(rx: Rx, lines: list[Line], findings: list[Finding], age: float | None, *, sex: str = "", unclear: list[dict] | None = None, handover: dict | None = None, differs: str = "", drafted: str = "") -> list[Check]:
    out: dict[str, Check] = {}
    by_n = {x.n: x for x in lines}
    everything_said = " ".join(x.text for x in lines if not x.left_out)

    def add(level, code, message, target="", field="", value="", at=(), choices=(), can_confirm=True):
        cid = f"{code}:{target}:{hashlib.sha1(str(value).lower().encode()).hexdigest()[:8]}"
        out.setdefault(cid, Check(id=cid, level=level, target=target, field=field, message=message, lines=list(at), choices=list(choices), can_confirm=can_confirm))

    if handover and not handover.get("answered"):
        start = by_n.get(handover["from"])
        words = start.text[:80] if start else ""
        if handover.get("cut"):
            add("must", "next_patient", f"Another patient seems to start at “{words}”. Only the first part is written here", "", "", handover["from"], [handover["from"]], can_confirm=False)
        else:
            add("must", "next_patient", f"Did another patient start at “{words}”?", "", "", handover["from"], [handover["from"]], can_confirm=False)
    if differs:
        add("must", "differs", differs, "", "", differs)
    spoken = [x for x in lines if x.text.strip()]
    others = [x for x in spoken if x.left_out and x.left_out not in ("Next patient", "Earlier patient")]
    if len(spoken) >= 3 and len(others) >= 0.6 * len(spoken) and not (rx.medicines or rx.complaints):
        add("must", "wrong_slip", "Most of this conversation does not seem to be about the patient named above. Is this the right slip?", "", "", len(others), [others[0].n], can_confirm=False)
    for name, part in (("complaints", rx.complaints), ("history", rx.history), ("findings", rx.findings), ("allergies", rx.allergies), ("diagnosis", rx.diagnosis), ("tests", rx.tests), ("advice", rx.advice), ("medicines", rx.medicines)):
        for x in part:
            if x.held:
                words = x.text if name != "medicines" else f"{x.name} {x.strength}".strip()
                if name == "medicines" and x.added:
                    add("must", "add_medicine", f"{words}: the doctor seems to have said this too. Prescribe it?", x.id, "name", words, x.lines, [Choice(label="Yes, add it", keep=[x.id]), Choice(label="No, leave it out", drop=[x.id])], False)
                    continue
                if name in ("complaints", "history") and unanswered(x.lines, lines):
                    add("must", "no_answer", f"“{words}” was asked about, but no answer was heard", x.id, name, words, x.lines, [Choice(label="They have it", keep=[x.id]), Choice(label="Leave it out", drop=[x.id])], False)
                    continue
                add("must", "whose", f"“{words}”: whose is this? It was not clear", x.id, name if name != "medicines" else "name", words, x.lines, [Choice(label="This patient", keep=[x.id]), Choice(label="Not this patient", drop=[x.id])], False)
    for x in rx.history:
        if x.text.startswith(NO_NAME) and x.by == "heard" and not x.held:
            add("must", "unknown_taken", f"{x.text}. Find out which one it was, or confirm that it is not known", x.id, "history", x.text, x.lines)
    for v in rx.vitals:
        if v.held:
            add("must", "whose", f"“{v.name} {v.value}”: whose is this? It was not clear", f"vital:{v.name}", "vitals", v.value, v.lines, [Choice(label="This patient", keep=[f"vital:{v.name}"]), Choice(label="Not this patient", drop=[f"vital:{v.name}"])], False)
    for u in unclear or []:
        add("must", "unclear", u["question"][:240], "", "", u["question"], [n for n in u.get("lines", []) if n in by_n])
    settled = {n for u in unclear or [] for n in u.get("lines", [])}
    told = [x for x in lines if x.text.strip() and not x.left_out]
    for i, x in enumerate(told):
        if x.role in ("patient", "attendant") and BARE_YES.fullmatch(re.sub(r"[.,;:!?।…'\"-]", " ", x.text).strip()) and x.n not in settled:
            before = []
            for y in reversed(told[:i]):
                if y.role != "doctor":
                    break
                before.insert(0, y)
            asked = [q.strip() for y in before for q in re.findall(r"[^.?!।]+\?", y.text)][-3:]
            choices = len(asked) + sum(len(re.findall(r"(?i)\bor\b(?! not)|\bya\b|\bleda\b|\bya phir\b|\sया\s|లేదా|அல்லது|ಅಥವಾ|അല്ലെങ്കിൽ|অথবা|અથવા|किंवा", q)) for q in asked)
            if choices >= 2 and not settled & {y.n for y in before}:
                add("must", "one_yes", f"“{x.text.strip()[:40]}”: to which question? {' / '.join(q[-70:] for q in asked)}", "", "", x.text + "".join(asked), [*(y.n for y in before), x.n])
    _conflicts(rx, add)

    active = [m for m in rx.medicines if m.action != "stop" and not (m.held and m.added) and (m.name.strip() or m.generic.strip())]
    known = {m.id: formulary.lookup(m.name) or formulary.lookup(m.generic) for m in rx.medicines}

    for m in rx.medicines:
        if m.held and m.added:
            continue  # one question at a time: first whether it is wanted at all
        label, match = m.name or "This medicine", known[m.id]
        said = " ".join(by_n[n].text for n in m.lines if n in by_n)
        if said and m.action != "new":  # "continue the BP tablet": its name was said earlier
            said = everything_said
        ask = "must" if m.action in ("new", "change") else "look"
        what = f"{m.name} {m.form} {m.dose}"
        if not m.name.strip():
            add("must", "no_name", "Which medicine? Its name was not said" + (f" ({m.note[:80]})" if m.note else ""), m.id, "name", m.note, m.lines, can_confirm=False)
            continue
        if m.by == "heard" and said:
            heard_ok = max([sounds_in(m.name, said)] + [sounds_in(g.name, said) for g in (match.generics if match else ())])
            if heard_ok < 0.7:
                add("must", "name", f"Heard “{m.heard or said[:60]}”. Is it {label}?", m.id, "name", m.name, m.lines)
            roles = {by_n[n].role for n in m.lines if n in by_n}
            if roles and "doctor" not in roles and "unknown" not in roles:
                add("must", "not_doctor", f"{label} was mentioned, but not by the doctor. Keep it?", m.id, "name", m.name, m.lines)
        if m.action == "stop":
            if m.by == "heard" and m.duration.strip() and m.frequency:  # a full new order that was then withdrawn looks like this
                add("must", "stop_or_never", f"Stop {label}: is the patient already taking it?", m.id, "name", m.name, m.lines,
                    [Choice(label="No, leave it out", drop=[m.id])])
            continue
        if not match:
            add("look", "unknown", f"{label} is not in the reference list. Check the spelling", m.id, "name", m.name, m.lines)
        given, single = _nums(m.strength), match.generics[0] if match and len(match.generics) == 1 else None
        if m.by == "heard" and said and given:
            digits = _nums(said) | numbers.numbers_in(said)
            if not given <= digits:
                add(ask, "strength_src", f"{label} {m.strength}: this strength was not clearly heard", m.id, "strength", m.strength, m.lines)
        if not m.strength.strip() and single and len(single.strengths) > 1 and not ON_SKIN.search(what):
            usual = ", ".join(f"{s:g}" for s in single.strengths)
            add("look" if LIQUID.search(what) else ask, "strength", f"{label}: which strength? ({usual} mg)", m.id, "strength", m.name, m.lines)
        mg = _mg(m.strength)
        if mg and single and single.strengths and mg not in single.strengths and not m.form.startswith(("inj", "syr", "susp")):
            usual = ", ".join(f"{s:g}" for s in single.strengths)
            add("must", "strength_odd", f"{label} {m.strength} is not a usual strength (usual: {usual} mg)", m.id, "strength", m.strength, m.lines)
        if not m.frequency and not m.pattern:
            add(ask, "frequency", f"{label}: how often?", m.id, "frequency", m.name, m.lines)
        if not m.duration.strip() and m.frequency not in ONE_OFF and not IF_NEEDED.search(m.note):
            add("look" if ON_SKIN.search(what) else ask, "duration", f"{label}: for how many days?", m.id, "duration", m.name, m.lines)
        foreign = next((x for x in (m.duration, m.dose, m.note) if re.search(r"[\u0900-\u0dff\u0600-\u06ff]", x)), "")
        if foreign:
            add("must", "language", f"{label}: “{foreign[:80]}” is not in English on the prescription", m.id, "duration", foreign, m.lines)
        per_day = _per_day(m)
        if mg and per_day and single and single.max_mg and (age is None or age >= 12) and mg * per_day > single.max_mg:
            add("must", "max", f"{label}: {mg * per_day:g} mg a day is above the usual maximum of {single.max_mg:g} mg", m.id, "frequency", f"{m.strength}{m.pattern}{m.frequency}", m.lines)

    # ---- allergy, duplicates, combinations -------------------------------------------------
    for a in rx.allergies:
        words = a.text.lower()
        groups = set().union(*(v for k, v in ALLERGY_GROUPS.items() if k in words)) if any(k in words for k in ALLERGY_GROUPS) else set()
        source = formulary.lookup(a.text)
        names = {g.name for g in source.generics} - {"Clavulanic acid"} if source else set()
        if source:
            groups |= source.classes & {"penicillin", "sulfa", "cephalosporin", "quinolone", "nsaid", "macrolide", "tetracycline"}
        for m in active:
            match = known[m.id]
            if match and (names & {g.name for g in match.generics} or groups & match.classes):
                add("must", "allergy", f"ALLERGY: {a.text}. {m.name} is {match.generic_name}", m.id, "name", a.text + m.name, a.lines + m.lines)
            elif match:
                for group, (other, why) in RELATED.items():
                    if group in groups and other in match.classes:
                        add("must", "allergy_rel", f"Allergy to {a.text}: {m.name} {why}", m.id, "name", a.text + m.name, a.lines + m.lines)
            elif words and (words in m.name.lower() or m.name.lower() in words):
                add("must", "allergy", f"ALLERGY: {a.text}", m.id, "name", a.text + m.name, a.lines + m.lines)
    if active and rx.allergy_status == "not_asked" and not rx.allergies:
        add("look", "allergy_ask", "Allergies were not discussed", "allergies")

    taking = []  # medicines the patient already takes also count, unless they were stopped
    listed = {g.name for m in active if known[m.id] for g in known[m.id].generics}
    stopped = {g.name for m in rx.medicines if m.action == "stop" and known[m.id] for g in known[m.id].generics}
    for h in rx.history:
        match = formulary.lookup(re.split(r",| \d", h.text[7:])[0]) if h.text.startswith("Taking ") else None
        if match and not {g.name for g in match.generics} & (listed | stopped):
            taking.append((h.id, match.label + " (already taking)", match))
    everything = [(m.id, m.name, known[m.id]) for m in active if known[m.id] and not ON_SKIN.search(f"{m.name} {m.form}")] + taking

    def has(match, what: str) -> bool:
        return what in match.classes or any(g.name == what for g in match.generics)

    for i, (ia, na, a) in enumerate(everything):
        for ib, nb, b in everything[i + 1 :]:
            shared = {g.name for g in a.generics} & {g.name for g in b.generics}
            if shared and na.lower() == nb.lower():
                one, two = (next((m for m in rx.medicines if m.id == i), None) for i in (ia, ib))
                if one and two and one.strength != two.strength and set(one.lines).isdisjoint(two.lines) and one.by == two.by == "heard":
                    add("must", "two_doses", f"{na}: {one.strength or 'no strength'} or {two.strength or 'no strength'}? Both were said", ib, "strength", f"{one.strength}{two.strength}", one.lines + two.lines,
                        [Choice(label=f"Only {one.strength}", drop=[ib]), Choice(label=f"Only {two.strength}", drop=[ia])])
                else:
                    add("look", "steps", f"{na} is listed twice. Fine if the dose steps up or down", ib, "name", na)
            elif shared:
                add("must", "duplicate", f"{na} and {nb} both contain {', '.join(sorted(shared))}", ib, "name", na + nb)
            elif "nsaid" in a.classes and "nsaid" in b.classes and not (has(a, "Aspirin") or has(b, "Aspirin")):
                add("must", "two_nsaid", f"{na} and {nb} are both NSAID painkillers", ib, "name", na + nb)
            for x, y, why in PAIRS:
                if (has(a, x) and has(b, y)) or (has(b, x) and has(a, y)):
                    add("must", "pair", f"{na} with {nb}: {why}", ib, "name", na + nb + x)
    background = " ; ".join(x.text for x in [*rx.history, *rx.diagnosis, *rx.complaints, *rx.tests] if not re.match(r"(?i)(mother|father|brother|sister|family|no )", x.text))
    for pattern, risky, why in CONDITIONS:
        if sex == "M" and pattern.startswith("pregnan"):
            continue
        words = next((v for k, v in SPOKEN_CONDITIONS.items() if pattern.startswith(k)), "")
        told = [x for x in lines if words and not x.left_out and x.role not in ("doctor",)
                and any(re.search(words, part, re.IGNORECASE) and not NOT_THEIRS.search(part) for part in re.findall(r"[^.,;!?।]+[?]?", x.text))]
        if told or re.search(pattern, background, re.IGNORECASE):
            for iid, name, match in everything:
                if any(has(match, r) for r in risky):
                    add("must", "condition", f"{name}: {why}", iid, "name", name + pattern, [x.n for x in told[:1]])
    if age is not None and age < 18:
        for limit, what, why in CHILD:
            for iid, name, match in everything:
                if age < limit and has(match, what):
                    add("must", "child", f"{name}: {why}", iid, "name", name)
        if age < 12 and active and not any(v.name == "Weight" and v.value for v in rx.vitals):
            add("look", "weight", "Child: weight is not recorded, so doses cannot be checked", "vitals")

    # ---- readings, dates, and anything said that fell off the page ----------------------------
    for v in rx.vitals:
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v.value)]
        limits = {"BP": (50, 260), "Pulse": (30, 220), "SpO2": (50, 100), "RR": (6, 80), "Weight": (1, 250), "Temp": (32, 110)}
        if nums and v.name in limits and not limits[v.name][0] <= nums[0] <= limits[v.name][1]:
            add("must", "vital", f"{v.name} {v.value} looks wrong", "vitals", v.name, v.value, v.lines)
        if v.by == "heard" and nums and v.lines:
            said = " ".join(by_n[n].text for n in v.lines if n in by_n)
            if not set(nums) <= _nums(said) | numbers.numbers_in(said):
                add("must" if _nums(said) else "look", "vital_src", f"{v.name} {v.value}: check this number", "vitals", v.name, v.value, v.lines)
    # What the draft held and the doctor removed is a decision, not something that got lost.
    page = _printed(rx.model_dump()) + " " + _printed(json.loads(drafted or "{}"))
    numbers_on_page = _nums(page)
    for x in lines:
        if not x.left_out and x.role in ("doctor", "unknown"):
            for value, unit in sorted(numbers.doses_in(x.text)):
                if value not in numbers_on_page:
                    add("must", "lost", f"“{value:g} {unit}” was said but is not on the prescription", "", "", value, [x.n])
    for x in lines:
        if not x.left_out:
            for name, value in LABS.findall(numbers.normalize(x.text)):
                if not re.search(rf"(?<![\d.]){re.escape(value)}(?!\.?\d)", page):
                    add("must", "lost", f"“{name} {value}” was said but is not on the prescription", "", "", f"{name}{value}", [x.n])
    for x in lines:
        taken = [m for m in rx.medicines if x.n in m.lines and m.action != "stop"]
        if not x.left_out and x.role == "doctor" and taken and food_in(x.text) and not any(m.food or m.by != "heard" for m in taken):
            add("look", "food", f"“{food_in(x.text).replace('_', ' ')}{'' if 'empty' in food_in(x.text) else ' food'}” was said, but it is not on {' or '.join(m.name for m in taken)}", taken[0].id, "food", food_in(x.text), [x.n])
    if not rx.diagnosis:
        add("look", "diagnosis", "No diagnosis was said", "diagnosis")

    texts = {i.id: i for part in (rx.complaints, rx.history, rx.findings, rx.diagnosis, rx.tests, rx.advice, rx.allergies, rx.medicines) for i in part}
    for f in findings:
        item = texts.get(f.item)
        if f.kind != "missed" and (item is None or item.by != "heard"):
            continue  # already removed or rewritten by the doctor
        if rx.allergy_status == "none" and "allerg" in f.message.lower():
            continue  # it is recorded, in its own place on the sheet
        if f.kind in ("not_said", "wrong") and re.search(r"(?i)\b(duplicat|repeat|listed twice|separate (item|entry|complaint)|same (symptom|complaint))", f.message) and item in rx.complaints:
            continue  # it was said; two different answers are asked about above
        if item is not None and re.search(r"(?i)\b(should be|belongs?|goes) (in|to|under)\b.*\b(history|denied|section|list|findings|complaints)\b", f.message):
            continue  # where on the sheet it stands, not whether it is true
        if f.kind == "not_said" and re.match(r"(?i)no\b", item.text if hasattr(item, "text") else ""):
            continue  # how a denial was worded is not worth the doctor's time
        serious = f.kind in ("not_said", "wrong_person") or (f.kind == "wrong" and item in [*rx.medicines, *rx.allergies, *rx.tests])
        serious = serious or (f.kind == "missed" and re.search(r"(?i)allerg|pregnan", f.message) is not None)
        if f.kind == "wrong" and item in rx.medicines and _already_there(f.should_be, item):
            serious = False
        if f.kind == "missed" and re.search(r"(?i)prescri|medicine|tablet|strength|dose", f.message):
            names = (formulary.lookup(w) for w in re.findall(r"[A-Za-z]{3,}", f.message))
            serious = serious or any(g and g.score >= 1 for g in names)  # a named medicine or strength left off is never minor
        add("must" if serious else "look", f"second_{f.kind}", f.message[:240], f.item if item else "", "",
            f.message, [n for n in f.lines if n in by_n], [Choice(label="Remove it", drop=[f.item])] if serious and item is not None and item not in rx.medicines else [])
    return sorted(out.values(), key=lambda c: (c.level != "must", not c.id.startswith("allergy")))
