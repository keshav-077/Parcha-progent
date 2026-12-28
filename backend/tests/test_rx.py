from datetime import date

import pytest
from app.providers.speech import _cut_commands, to_lines
from app.rx import build as build_page
from app.rx import checks, cover, person, render
from app.rx.build import build, period_days
from app.rx.extract import Finding, Node, audit
from app.rx.formulary import lookup
from app.rx.schema import HeardPerson, HeardVisit, Item, Line, Medicine, Rx
from app.rx.translit import sounds_in
from conftest import Writer


def lines(*pairs):
    return [Line(n=i + 1, speaker=s, text=t) for i, (s, t) in enumerate(pairs)]


TWO = [{"id": "A", "role": "doctor"}, {"id": "B", "role": "patient"}]


def draft(heard, *pairs, last=None):
    return build(HeardVisit.model_validate({"speakers": TWO, **heard}), lines(*pairs), last)


def warn(rx, ln=(), found=(), age=40, level=None):
    return [c.message for c in checks.run(rx, list(ln), list(found), age) if level in (None, c.level)]


def med(name, strength="", **kw):
    base = {"id": name + strength, "frequency": "BD", "pattern": "1-0-1", "duration": "5 days", "by": "doctor"}
    return Medicine(name=name, strength=strength, **(base | kw))


# ---- whose words, whose medicine ------------------------------------------------------------


def test_another_patients_lines_never_reach_the_page():
    rx, ln, _ = draft({"left_out": [{"lines": [2], "why": "bed 5"}], "complaints": [{"text": "Fever", "since": "2 days", "lines": [1]}]},
                      ("B", "Fever for 2 days"), ("A", "Bed 5 BP is 90/60, give Emeset 4 mg"))
    assert [c.text for c in rx.complaints] == ["Fever × 2 days"] and ln[1].left_out == "bed 5" and not any("4 mg" in m for m in warn(rx, ln))


def test_a_line_used_and_left_out_at_once_is_asked_about_not_dropped():
    rx, ln, _ = draft({"left_out": [{"lines": [1], "why": "bed 4"}], "vitals": [{"name": "BP", "value": "90/60", "lines": [1]}], "medicines": [{"name": "Dolo", "strength": "650", "frequency": "BD", "duration": "3 days", "lines": [1]}]},
                      ("A", "BP 90/60, give bed 4 insulin and you take Dolo 650 twice a day for 3 days"))
    assert rx.medicines[0].held and rx.vitals[0].held
    asked = [c for c in checks.run(rx, ln, [], 40) if c.id.startswith("whose:")]
    assert len(asked) == 2 and all(not c.can_confirm and len(c.choices) == 2 for c in asked)


def test_a_medicine_named_only_by_the_patient_is_questioned():
    rx, ln, _ = draft({"medicines": [{"name": "Combiflam", "frequency": "BD", "duration": "3 days", "lines": [1]}]}, ("B", "I will take Combiflam"), ("A", "Hmm"))
    assert any("not by the doctor" in m for m in warn(rx, ln, level="must"))


def test_one_voice_alone_is_a_doctor_dictating():
    rx, ln, _ = build(HeardVisit.model_validate({"medicines": [{"name": "Dolo", "strength": "650", "frequency": "TDS", "duration": "3 days", "lines": [1]}]}), lines(("A", "Dolo 650 three times a day for 3 days")))
    assert ln[0].role == "doctor" and warn(rx, ln, level="must") == []


def test_the_patients_own_guess_is_kept_apart():
    rx, _, worries = draft({"patient_worries": [{"text": "Typhoid", "lines": [1]}]}, ("B", "I think it is typhoid"))
    assert not rx.diagnosis and worries[0].text == "Typhoid"


# ---- nothing is filled in silently -----------------------------------------------------------


def test_missing_strength_timing_and_duration_are_asked_for():
    rx, ln, _ = draft({"medicines": [{"name": "Telmisartan", "lines": [1]}]}, ("A", "Take Telmisartan"))
    must = " ".join(warn(rx, ln, level="must"))
    assert "which strength" in must and "how often" in must and "how many days" in must


def test_the_unit_is_added_only_for_a_known_strength():
    rx, _, _ = draft({"medicines": [{"name": "Amlodipine", "strength": "5", "lines": [1]}, {"name": "Xyzol", "strength": "500", "lines": [1]}, {"name": "Thyronorm", "strength": "50", "lines": [1]}]}, ("A", "Amlodipine 5, Xyzol 500, Thyronorm 50"))
    assert [m.strength for m in rx.medicines] == ["5 mg", "500", "50 mcg"]


def test_a_strength_that_was_not_said_is_flagged():
    rx, ln, _ = draft({"medicines": [{"name": "Dolo", "strength": "500", "frequency": "BD", "duration": "3 days", "lines": [1]}]}, ("A", "Dolo 650 twice a day for 3 days"))
    assert any("not clearly heard" in m for m in warn(rx, ln, level="must"))


def test_an_impossible_strength_is_flagged():
    assert any("not a usual strength" in m for m in warn(Rx(medicines=[med("Telmisartan", "400 mg")])))


def test_a_dose_that_fell_off_the_page_is_flagged():
    assert any("250 mg" in m for m in warn(Rx(), [Line(n=1, role="doctor", text="Give him 250 mg as well")], level="must"))


@pytest.mark.parametrize(("freq", "slots", "pattern"), [
    ("TDS", {"morning": 1, "evening": 1, "night": 1}, "1-1-1"), ("BD", {"morning": 1, "evening": 1}, "1-0-1"), ("BD", {"morning": 2, "night": 2}, "2-0-2"),
    ("HS", {}, "0-0-1"), ("OD", {}, ""), ("SOS", {}, "")])
def test_times_of_day_follow_the_convention(freq, slots, pattern):
    rx, _, _ = draft({"medicines": [{"name": "Dolo", "frequency": freq, "lines": [1], **slots}]}, ("A", "Dolo"))
    assert rx.medicines[0].pattern == pattern


def test_once_a_day_gets_no_time_unless_one_was_said():
    said = {"medicines": [{"name": "Dolo", "frequency": "OD", "morning": 1, "lines": [1]}]}
    assert draft(said, ("A", "Dolo दिन में एक बार"))[0].medicines[0].pattern == ""
    assert draft(said, ("A", "Dolo सुबह एक"))[0].medicines[0].pattern == "1-0-0"


# ---- medicine safety ------------------------------------------------------------------------


def test_allergy_is_caught_through_the_brand_name():
    rx = Rx(allergies=[{"id": "a", "text": "Penicillin"}], allergy_status="known", medicines=[med("Augmentin", "625"), med("Azithral", "500 mg"), med("Zifi", "200 mg")])
    must = warn(rx, level="must")
    assert any(m.startswith("ALLERGY: Penicillin. Augmentin") for m in must) and any("Zifi" in m and "cross-react" in m for m in must)
    assert not any("Azithral" in m for m in must)


def test_allergy_to_a_brand_covers_its_relatives():
    rx = Rx(allergies=[{"id": "a", "text": "Augmentin"}], allergy_status="known", medicines=[med("Mox", "500 mg")])
    assert any(m.startswith("ALLERGY") for m in warn(rx))


def test_same_ingredient_twice_and_two_painkillers():
    must = warn(Rx(medicines=[med("Dolo", "650 mg"), med("Combiflam"), med("Voveran", "50 mg")]), level="must")
    assert any("both contain Paracetamol" in m for m in must) and any("both NSAID" in m for m in must)


def test_medicines_already_taken_count_but_stopped_ones_do_not():
    history = [{"id": "h", "text": "Taking Warfarin 5 mg"}]
    assert any("bleeding" in m for m in warn(Rx(history=history, medicines=[med("Brufen", "400 mg")])))
    assert not any("bleeding" in m for m in warn(Rx(history=history, medicines=[med("Brufen", "400 mg"), med("Warfarin", "5 mg", action="stop")])))


def test_conditions_pregnancy_ulcer_and_a_relatives_illness():
    assert any("pregnancy" in m for m in warn(Rx(history=[{"id": "h", "text": "Pregnant, 5 months"}], medicines=[med("Telma", "40 mg")])))
    assert any("ulcer" in m for m in warn(Rx(history=[{"id": "h", "text": "Stomach ulcer last year"}], medicines=[med("Brufen", "400 mg")])))
    assert not any("ulcer" in m for m in warn(Rx(history=[{"id": "h", "text": "Father: stomach ulcer"}], medicines=[med("Brufen", "400 mg")])))


def test_children():
    rx = Rx(medicines=[med("Nise", "100 mg")])
    assert any("under 12" in m for m in warn(rx, age=6)) and any("weight" in m for m in warn(rx, age=6)) and not any("under 12" in m for m in warn(rx, age=30))


def test_daily_maximum():
    assert any("above the usual maximum" in m for m in warn(Rx(medicines=[med("Paracetamol", "1000 mg", frequency="OTHER", pattern="2-2-2")])))


def test_a_good_prescription_is_left_alone():
    rx = Rx(diagnosis=[{"id": "d", "text": "Viral fever"}], allergy_status="none", medicines=[med("Dolo", "650 mg", frequency="TDS", pattern="1-1-1"), med("Cetirizine", "10 mg", frequency="HS", pattern="0-0-1")])
    assert warn(rx) == []


# ---- names, second look, patient copy --------------------------------------------------------


@pytest.mark.parametrize(("name", "said"), [("Metformin", "మెట్ఫోర్మిన్ వేసుకుంటున్నాను"), ("Telmisartan", "टेल्मिसार्टन 40"), ("Gelusil", "ஜெலுசில் சிரப்"), ("Pantoprazole", "பான்டோபிரசோல்")])
def test_names_are_recognised_across_scripts(name, said):
    assert sounds_in(name, said) >= 0.7


def test_a_different_medicine_does_not_pass():
    assert sounds_in("Azithromycin", "अमलोडिपिन 5 रात को") < 0.7
    rx, ln, _ = draft({"medicines": [{"name": "Azithromycin", "heard": "अमलोडिपिन", "strength": "5", "frequency": "HS", "duration": "5 days", "lines": [1]}]}, ("A", "अमलोडिपिन 5 रात को 5 दिन"))
    assert any("Is it Azithromycin" in m for m in warn(rx, ln, level="must"))


def test_unknown_names_are_not_guessed():
    assert lookup("Zyxofenac") is None and lookup("Metformine").generic_name == "Metformin"


def test_second_look_must_give_the_right_value():
    w = Writer(audit=[{"kind": "wrong", "item": "m1", "message": "not explicit"}, {"kind": "wrong", "item": "m1", "message": "3 days", "should_be": "3 days"}, {"kind": "missed", "message": "allergy"}])
    assert [f.message for f in audit(w, lines(("A", "x")), '{"duration": "5 days"}')[0]] == ["3 days", "allergy"]


def test_second_look_is_dropped_once_the_doctor_rewrites_the_line():
    f = Finding(kind="wrong", item="m", message="It was 3 days", should_be="3 days")
    assert "It was 3 days" in warn(Rx(medicines=[med("Dolo", "650 mg", id="m", by="heard")]), found=[f])
    assert "It was 3 days" not in warn(Rx(medicines=[med("Dolo", "650 mg", id="m")]), found=[f])


RX = Rx(medicines=[med("Dolo", "650 mg", frequency="TDS", pattern="1-1-1", food="after", duration="3 days")], advice=[{"id": "v", "text": "Drink plenty of water"}])


@pytest.mark.parametrize("bad", ["많이 నీళ్లు తాగండి", "Baga neellu tagandi", "रोज पानी पिएं"])
def test_a_translation_in_the_wrong_letters_is_refused(bad):
    copy = render.patient_copy(RX, "te", Writer(translate=["", bad, ""]))
    assert not copy["translated"] and copy["advice"] == ["Drink plenty of water"]


def test_a_translation_that_changes_a_number_is_refused():
    rx = RX.model_copy(update={"advice": [], "tests": [], "follow_up": RX.follow_up.model_copy(update={"text": "Come back after 3 days"})})
    assert not render.patient_copy(rx, "hi", Writer(translate=["", "5 दिन बाद आएँ"]))["translated"]


@pytest.mark.parametrize("lang", list(render.LANGUAGES))
def test_dosing_never_depends_on_a_model(lang):
    row = render.patient_copy(RX, lang, Writer(down=["translate"]))["medicines"][0]
    p = render.PHRASES[lang]
    assert row["slots"] == {p["morning"]: "1", p["noon"]: "1", p["night"]: "1"} and p["after"] in row["how"] and "3" in row["days"]


def test_periods():
    assert [period_days(x) for x in ("3 days", "two weeks", "1 month", "after reports")] == [3, 14, 30, None]


def test_a_spoken_stop_removes_itself_and_what_follows_until_resumed():
    said = [("fever", 0.0, 0.5, "x"), ("scribe", 1.0, 1.4, "x"), ("pause", 1.4, 1.8, "x"), ("secret", 2.0, 2.4, "x"), ("cough", 3.1, 3.5, "x")]
    assert [x.text for x in to_lines(_cut_commands(said, [(0.0, 3.0), (3.0, 4.0)]))] == ["fever cough"]


def test_a_step_down_dose_is_not_called_a_duplicate():
    rx = Rx(medicines=[med("Wysolone", "40 mg"), med("Wysolone", "20 mg")])
    assert warn(rx, level="must") == [] and any("listed twice" in m for m in warn(rx))


def test_insulin_is_written_in_units():
    rx, _, _ = draft({"medicines": [{"name": "Mixtard insulin", "morning": 20, "night": 12, "lines": [1]}]}, ("A", "Mixtard 20 units morning, 12 night"))
    m = rx.medicines[0]
    assert (m.generic, m.pattern, m.dose) == ("Insulin", "20-0-12", "units")
    assert "units" in render.patient_copy(rx, "en", Writer())["medicines"][0]["how"]


def test_how_long_reads_naturally():
    rx, _, _ = draft({"complaints": [{"text": "Fever", "since": w, "lines": [1]} for w in ("3 days", "morning", "at night", "since yesterday")]}, ("B", "fever"))
    assert [c.text for c in rx.complaints] == ["Fever × 3 days", "Fever since morning", "Fever, at night", "Fever since yesterday"]


# ---- the audit of 27 December ----------------------------------------------------------------

STAFF = [*TWO, {"id": "C", "role": "staff"}]


def test_a_report_nobody_claimed_is_held():
    said = ("B", "Headache"), ("C", "Doctor, one report has come, sugar is 380")
    rx, ln, _ = draft({"speakers": STAFF, "vitals": [{"name": "Sugar", "value": "380", "lines": [2]}]}, *said)
    assert rx.vitals[0].held and any("whose is this" in m for m in warn(rx, ln, level="must"))
    rx, _, _ = draft({"speakers": STAFF, "vitals": [{"name": "Sugar", "value": "380", "lines": [2]}]}, said[0], ("C", "Doctor, madam's report has come, sugar is 380"))
    assert not rx.vitals[0].held


def test_a_question_nobody_answered_is_not_a_no():
    heard = {"denied": [{"text": "Asthma", "lines": [1]}]}
    assert draft(heard, ("A", "Any asthma?"), ("B", "I have a cold"))[0].complaints == []
    assert draft({"denied": [{"text": "Asthma", "lines": [1, 2]}]}, ("A", "Any asthma?"), ("B", "No"))[0].complaints[0].text == "No asthma"


def test_doubt_and_conditions_are_kept():
    rx, _, _ = draft({"complaints": [{"text": "Fever", "since": "last night", "certainty": "possible", "detail": "not checked", "lines": [1]}], "tests": [{"text": "MRI", "condition": "if not better", "lines": [2]}],
                      "medicines": [{"name": "Azithral", "strength": "500", "frequency": "OD", "duration": "3 days", "condition": "if fever continues after 2 days", "lines": [2]}]}, ("B", "maybe fever"), ("A", "MRI if not better. Azithral 500"))
    assert rx.complaints[0].text == "Possible fever since last night, not checked" and rx.tests[0].text == "MRI (if not better)"
    assert rx.medicines[0].note == "Start only if fever continues after 2 days"


def test_two_answers_are_a_one_tap_choice():
    rx = Rx(complaints=[{"id": "a", "text": "Fever × 2 days"}, {"id": "b", "text": "Fever × 5 days"}])
    c = next(c for c in checks.run(rx, [], [], 40) if c.id.startswith("two_answers"))
    assert [(x.label, x.drop) for x in c.choices] == [("2 days", ["b"]), ("5 days", ["a"])]


def test_left_and_right_are_asked_about_unless_both_were_meant():
    rx = Rx(complaints=[{"id": "a", "text": "Right knee pain"}], findings=[{"id": "b", "text": "Left knee swollen"}])
    assert any("Right knee or left knee" in m for m in warn(rx, level="must"))
    rx.complaints[0].text = "Both knees painful, right knee more"
    assert not any("knee or" in m for m in warn(rx))


def test_a_medicine_without_a_name_cannot_be_waved_through():
    rx, ln, _ = draft({"medicines": [{"name": "the tablet", "frequency": "HS", "duration": "10 days", "lines": [1]}]}, ("A", "take the tablet we discussed at night for ten days"))
    c = next(c for c in checks.run(rx, ln, [], 40) if c.id.startswith("no_name"))
    assert rx.medicines[0].name == "" and not c.can_confirm


def test_a_spoken_result_that_is_not_on_the_page():
    ln = [Line(n=1, role="staff", text="haemoglobin is 8")]
    assert any("haemoglobin 8" in m for m in warn(Rx(), ln, level="must"))
    assert not any("haemoglobin" in m for m in warn(Rx(findings=[{"id": "r", "text": "Haemoglobin 8"}]), ln))


def test_a_late_period_counts_as_possible_pregnancy_but_not_for_a_man():
    rx = Rx(complaints=[{"id": "a", "text": "Missed period × 2 months"}], medicines=[med("Doxy", "100 mg")])
    assert any("pregnan" in m for m in [c.message for c in checks.run(rx, [], [], 30, sex="F")])
    assert not any("pregnan" in m for m in [c.message for c in checks.run(rx, [], [], 30, sex="M")])


def test_shorthand_durations():
    rx, _, _ = draft({"medicines": [{"name": "Lasix", "strength": "40", "frequency": "OD", "duration": "5/7", "lines": [1]}]}, ("A", "Lasix 40 OD 5/7"))
    assert rx.medicines[0].duration == "5 days"


@pytest.mark.parametrize(("said", "at", "strong"), [
    ([("A", "Use the cream"), ("B", "Thank you doctor"), ("C", "Good morning doctor, my son has ear pain")], 3, True),
    ([("A", "Come after three days"), ("B", "Thank you doctor. Oh, one more thing, I have itching")], None, False),
    ([("A", "How long?"), ("B", "Three days"), ("C", "Sir, bed 8 is breathless")], None, False)])
def test_signs_that_the_next_patient_has_started(said, at, strong):
    from app.rx.handover import suspect
    found, sure = suspect(lines(*said))
    assert sure is strong and (found == at or not strong)


@pytest.mark.parametrize(("name", "no_name"), [("white tablet for BP", True), ("same medicine", True), ("Dolo", False), ("Zorbitex", False), ("Pink-X", False)])
def test_a_description_is_not_a_name(name, no_name):
    from app.rx.build import nameless
    assert nameless(name) is no_name


@pytest.mark.parametrize(("name", "said", "is_held"), [("Ram", "one report has come, 380 gram", True), ("H", "one report has come, sugar 380", True), ("Ram Prasad", "Ram's report has come, sugar 380", False)])
def test_a_name_must_be_a_whole_word(name, said, is_held):
    rx, _, _ = build(HeardVisit.model_validate({"speakers": STAFF, "vitals": [{"name": "Sugar", "value": "380", "lines": [2]}]}), lines(("B", "Headache"), ("C", said)), None, "M", name)
    assert rx.vitals[0].held is is_held


def test_a_denied_side_is_not_a_conflict():
    assert not any(" or left " in m for m in warn(Rx(complaints=[{"id": "a", "text": "Pain in left ear"}, {"id": "b", "text": "No right ear pain"}])))
    assert not any(" or left " in m for m in warn(Rx(complaints=[{"id": "a", "text": "Pain in left ear, not the right ear"}])))


def test_the_second_look_sees_only_what_was_said():
    from app.rx.work import for_audit
    text = for_audit(Rx(allergy_status="none", diagnosis=[{"id": "d", "text": "Viral fever (provisional)"}], medicines=[med("Dolo", "650 mg", frequency="HS", pattern="0-0-1", form="tablet"), med("Mixtard", pattern="20-0-12", frequency="OTHER", dose="units")]), [])
    assert "at night" in text and "morning 20 units, night 12 units" in text and "says there are none" in text
    assert not any(x in text for x in ("0-0-1", '"650 mg"', "tablet", "provisional"))


def test_if_there_is_fever_means_when_needed():
    rx, _, _ = draft({"medicines": [{"name": "Dolo", "strength": "650", "condition": "if there is fever", "lines": [1]}]}, ("A", "Dolo 650 if there is fever"))
    assert rx.medicines[0].frequency == "SOS"


def test_if_the_fever_continues_is_a_later_start_not_when_needed():
    rx, _, _ = draft({"medicines": [{"name": "Azithral", "strength": "500", "condition": "if fever continues after 2 days", "lines": [1]}]}, ("A", "If fever continues after 2 days start Azithral 500"))
    assert rx.medicines[0].frequency == ""
    assert "Azithral: how often?" in warn(rx)


@pytest.mark.parametrize(("role", "text", "warned"), [
    ("patient", "Doctor I am five months pregnant, BP was high", True),
    ("patient", "నేను ఐదో నెల గర్భవతిని", True),
    ("patient", "मैं प्रेग्नेंट हूँ, सिर दर्द है", True),
    ("attendant", "She is pregnant", True),
    ("patient", "No, I am not pregnant", False),
    ("patient", "नहीं, मैं प्रेग्नेंट नहीं हूँ", False),
    ("patient", "My sister is pregnant", False),
    ("doctor", "Are you pregnant?", False),
])
def test_pregnancy_said_by_the_patient_warns_even_if_the_notes_lost_it(role, text, warned):
    ln = [Line(n=1, role=role, text=text)]
    rx = Rx(medicines=[med("Telma", "40 mg")])
    assert any("pregnan" in c.message for c in checks.run(rx, ln, [], 27, sex="F")) is warned


def test_a_withdrawn_order_is_not_silently_printed_as_stop():
    rx = Rx(medicines=[med("Azithral", "500 mg", action="stop", duration="3 days", by="heard")])
    c = next(c for c in checks.run(rx, [], [], 35) if c.id.startswith("stop_or_never"))
    assert c.level == "must" and c.choices[0].drop == ["Azithral500 mg"]
    plain = Rx(medicines=[med("Azithral", "500 mg", action="stop", duration="", frequency="", pattern="", by="heard")])
    assert not [c for c in checks.run(plain, [], [], 35) if c.id.startswith("stop_or_never")]


@pytest.mark.parametrize(("heard", "want"), [
    ({"frequency": "BD", "morning": 20, "night": 12}, "20-0-12"),
    ({"frequency": "BD", "morning": 20, "evening": 12}, "20-0-12"),
    ({"morning": 20, "night": 12}, "20-0-12"),
    ({"frequency": "TDS", "morning": 10, "noon": 6, "night": 8}, "10-6-8"),
    ({"frequency": "TDS", "morning": 2, "evening": 1, "night": 1}, "2-1-1"),
    ({"frequency": "TDS", "morning": 1, "evening": 1, "night": 1}, "1-1-1"),
    ({"frequency": "BD", "morning": 2, "night": 2}, "2-0-2"),
    ({"frequency": "BD"}, "1-0-1"),
    ({"frequency": "TDS", "morning": 20, "night": 12}, "20-0-12"),
])
def test_unequal_doses_are_never_flattened(heard, want):
    rx, _, _ = draft({"medicines": [{"name": "Mixtard", "lines": [1], **heard}]}, ("A", "Mixtard morning and night"))
    assert rx.medicines[0].pattern == want


def test_a_dose_lost_from_the_page_is_reported_even_when_said_in_words():
    ln = [Line(n=1, role="doctor", text="Mixtard twenty units in the morning and twelve units at night")]
    kept = med("Mixtard", pattern="20-0-12", by="heard", heard=ln[0].text, lines=[1])
    assert not [m for m in warn(Rx(medicines=[kept]), ln) if "was said but is not" in m]
    lost = kept.model_copy(update={"pattern": "1-0-1"})
    gone = [m for m in warn(Rx(medicines=[lost], follow_up={"date": "2026-12-20"}), ln) if "was said but is not" in m]
    assert len(gone) == 2, gone


@pytest.mark.parametrize(("said", "want"), [("दो हफ्ते", "2 weeks"), ("ఐదు రోజులు", "5 days"), ("एक महीना", "1 month"), ("5/7", "5 days"), ("10 days", "10 days")])
def test_periods_are_printed_in_english(said, want):
    rx, _, _ = draft({"medicines": [{"name": "Wysolone", "strength": "10", "frequency": "OD", "duration": said, "lines": [1]}]}, ("A", "Wysolone 10 " + said))
    assert rx.medicines[0].duration == want


def test_words_the_code_cannot_put_in_english_are_asked_about():
    assert any("not in English" in m for m in warn(Rx(medicines=[med("Dolo", "650 mg", duration="ஐந்து நாள்")]), level="must"))


def test_a_medicine_the_second_look_finds_missing_must_be_answered():
    rx = Rx(medicines=[med("Telma", "20 mg", by="heard")])
    gone = Finding(kind="missed", message="Doctor prescribed Telma 40 in line 1, but it is missing from the draft.", lines=[1])
    small = Finding(kind="missed", message="The patient also mentioned poor sleep.", lines=[1])
    assert gone.message in warn(rx, found=[gone], level="must")
    assert small.message in warn(rx, found=[small], level="look")


@pytest.mark.parametrize(("should_be", "level"), [("daily", "look"), ("once daily at night", "look"), ("twice daily", "must"), ("daily in the morning", "must"), ("10 mg daily", "must"), ("Amlong", "must")])
def test_a_correction_the_page_already_has_is_not_an_alarm(should_be, level):
    rx = Rx(medicines=[med("Amlodipine", "5 mg", frequency="HS", pattern="0-0-1", by="heard")])
    f = Finding(kind="wrong", item="Amlodipine5 mg", should_be=should_be, message="The frequency should be " + should_be, lines=[1])
    assert f.message in warn(rx, found=[f], level=level)


def test_uneven_insulin_does_not_also_show_one_amount():
    rx, _, _ = draft({"medicines": [{"name": "Mixtard", "dose": "20 units", "frequency": "BD", "morning": 20, "night": 12, "lines": [1]}]}, ("A", "Mixtard twenty units morning, twelve units night"))
    assert (rx.medicines[0].pattern, rx.medicines[0].dose) == ("20-0-12", "units")


@pytest.mark.parametrize(("speaker", "text", "asked"), [("A", "Haan, ungliyon mein soojan hai", True), ("B", "Haan ji", False)])
def test_a_question_nobody_answered_is_not_history(speaker, text, asked):
    rx, ln, _ = draft({"conditions": [{"text": "Hypertension", "lines": [1]}]}, ("A", "BP ki bimari hai aapko?"), (speaker, text), ("B", "Subah jakdan rehti hai"))
    found = [c for c in checks.run(rx, ln, [], 50) if c.id.startswith("no_answer")]
    assert rx.history[0].held is asked and bool(found) is asked
    assert all(c.level == "must" and not c.can_confirm and c.choices[1].drop == [rx.history[0].id] for c in found)


@pytest.mark.parametrize(("heard", "line", "want"), [
    ("Metformin 500 రెండు పూటలా తిన్న తర్వాత", "Metformin 500 రెండు పూటలా తిన్న తర్వాత", "after"), ("", "Omez 20 subah khali pet lena", "empty_stomach"), ("", "Dolo 650 khane ke baad", "after"),
    ("", "Dolo 650 twice a day", ""), ("", "One before food and the other after food", "")])
def test_food_timing_the_model_left_out_is_read_from_the_words(heard, line, want):
    rx, _, _ = draft({"medicines": [{"name": "Dolo", "heard": heard, "lines": [1]}]}, ("A", line), ("B", "ok"))
    assert rx.medicines[0].food == want


def test_food_timing_that_could_belong_to_two_medicines_is_asked_about():
    heard = {"medicines": [{"name": "Dolo", "heard": "Dolo 650", "lines": [1]}, {"name": "Cetzine", "heard": "Cetzine", "lines": [1]}]}
    rx, ln, _ = draft(heard, ("A", "Dolo 650 and Cetzine, after food"), ("B", "ok"))
    assert [m.food for m in rx.medicines] == ["", ""] and any("after food" in m and "Dolo or Cetzine" in m for m in warn(rx, ln))


def test_when_needed_in_hinglish():
    rx, _, _ = draft({"medicines": [{"name": "Emeset", "strength": "4", "condition": "ulti aaye to", "lines": [1]}]}, ("A", "Emeset 4 ulti aaye to"))
    assert rx.medicines[0].frequency == "SOS"


@pytest.mark.parametrize(("asked", "reply", "asks"), [("Any chest pain? Any breathlessness?", "Yes.", True), ("छाती में दर्द है? सांस फूलती है?", "जी हाँ डॉक्टर", True), ("Any chest pain? Any breathlessness?", "Yes, both.", False),
                                                      ("Any chest pain? Any breathlessness?", "Yes, chest pain.", False), ("Any chest pain?", "Yes.", False), ("Is there chest pain or is there breathlessness?", "Yes.", True), ("Is it paining or not?", "Yes.", False)])
def test_one_yes_to_two_questions_is_asked_about(asked, reply, asks):
    rx, ln, _ = draft({}, ("A", asked), ("B", reply))
    assert any("to which question?" in m for m in warn(rx, ln, level="must")) is asks


# ---- nothing that was said goes missing, and nothing else gets in -----------------------------


def extra(heard, *pairs, on=None):
    """What the coverage check may put on the page `on`, for these lines."""
    rx, ln, _ = draft(heard, *pairs)
    return cover.additions(rx, ln, on or Rx())


SMOKE = [("A", "Do you smoke?"), ("B", "About a pack a day, 10 to 15 years"), ("A", "Do you drink?"), ("B", "No")]


def test_a_missed_habit_is_added_by_itself_and_kept_off_the_printed_paper():
    new, doubts = extra({"habits": [{"text": "Smokes about a pack a day for 10 to 15 years", "lines": [1, 2]}]}, *SMOKE)
    assert [h.text for h in new.history] == ["Smokes about a pack a day for 10 to 15 years"] and new.history[0].added and new.history[0].quiet and not doubts


def test_a_no_never_becomes_a_yes():
    new, _ = extra({"habits": [{"text": "Drinks alcohol", "lines": [3, 4]}], "conditions": [{"text": "Diabetes", "lines": [3]}]}, *SMOKE)
    assert not new.history


def test_an_added_number_must_have_been_spoken():
    new, doubts = extra({"habits": [{"text": "Smokes 20 cigarettes a day", "lines": [1, 2]}]}, *SMOKE)
    assert not new.history and doubts


def test_a_diagnosis_from_the_patient_is_not_added():
    assert not extra({"diagnosis": [{"text": "Typhoid", "lines": [1]}]}, ("B", "It is typhoid I think"), ("A", "Hmm"))[0].diagnosis


def test_what_the_page_already_says_is_not_repeated():
    have = Rx(complaints=[{"id": "c1", "text": "Hearing loss, left side", "lines": [1]}, {"id": "c2", "text": "No fever, no cough", "lines": [2]}])
    new, _ = extra({"complaints": [{"text": "Hearing reduced on the left side", "lines": [1]}, {"text": "Dizziness", "lines": [1]}], "denied": [{"text": "fever", "lines": [2]}, {"text": "rash", "lines": [2]}]},
                   ("B", "My hearing has gone down and I feel dizzy"), ("B", "No fever, no cough, no rash"), ("A", "ok"), on=have)
    assert [c.text for c in new.complaints] == ["Dizziness", "No rash"]


def test_a_missed_medicine_is_one_question_never_a_silent_addition():
    new, _ = extra({"medicines": [{"name": "Pan", "strength": "40", "frequency": "OD", "lines": [1]}]}, ("A", "Take Pan 40 once a day"), ("B", "ok"))
    rx = cover.put(Rx(), new)
    asked = checks.run(rx, lines(("A", "Take Pan 40 once a day")), [], 40)
    must = [c for c in asked if c.level == "must"]
    assert rx.medicines[0].held and [c.id.split(":")[0] for c in must] == ["add_medicine"] and [c.label for c in must[0].choices] == ["Yes, add it", "No, leave it out"]


def test_additions_do_not_come_back_after_the_doctor_removed_them():
    new, _ = extra({"habits": [{"text": "Smokes about a pack a day for 10 to 15 years", "lines": [1, 2]}]}, *SMOKE)
    assert cover.put(Rx(), new).history and not cover.put(Rx(), new, {new.history[0].id}).history


def test_the_concept_list_points_only_at_gaps():
    rx = Rx(complaints=[{"id": "c", "text": "Chest pain since last night", "lines": [1]}])
    nodes = [Node(text="Chest pain began last night", lines=[1]), Node(text="Smokes a pack a day", lines=[2]), Node(text="Bed 4 has fever", lines=[3])]
    ln = lines(("B", "a"), ("B", "b"), ("A", "c"))
    ln[2].left_out = "bed 4"
    assert [n.text for n in cover.uncovered(nodes, rx, ln)] == ["Smokes a pack a day"]


def test_nkda_is_no_allergy_and_last_night_stays_last_night():
    rx, _, _ = draft({"allergies": [{"to": "NKDA", "lines": [1]}], "complaints": [{"text": "chest pain", "since": "last night", "lines": [1]}, {"text": "Breathless", "since": "since the pain started", "lines": [1]}, {"text": "Fever", "since": "last 3 days", "lines": [1]}]}, ("B", "I have NKDA allergy"))
    assert rx.allergy_status == "none" and not rx.allergies and [c.text for c in rx.complaints] == ["Chest pain since last night", "Breathless since the pain started", "Fever × 3 days"]


# ---- the patient's own details ----------------------------------------------------------------


def said(text, **kw):
    return person.spoken(HeardPerson(lines=[1], **kw), lines(("B", text)), doctor="Dr Anil Rao", today=date(2026, 12, 27))


@pytest.mark.parametrize(("text", "heard", "want"), [
    ("Sure 39, I'm a male.", {"age": 39, "sex": "M"}, {"age": 39, "sex": "M"}),
    ("My name is ravi kumar", {"name": "ravi kumar", "sex": "M"}, {"name": "Ravi Kumar"}),  # the sex was guessed from the name
    ("నా పేరు లక్ష్మి, వయసు 32", {"name": "Lakshmi", "age": 32}, {"name": "Lakshmi", "age": 32}),
    ("मेरा नाम रमेश है, मैं 45 साल का हूँ", {"name": "Ramesh", "age": 45}, {"name": "Ramesh", "age": 45}),
    ("My name is Jonathan Irving, six, twelve, eighty", {"name": "Jonathan Irving", "birth_year": 1980, "birth_month": 12}, {"name": "Jonathan Irving", "age": 46}),
    ("He is 8 months old", {"age": 8, "age_unit": "months"}, {"age": 0.7}),
    ("I am fine", {"age": 45, "name": "Suresh"}, {}),
    ("I am Anil Rao, your doctor", {"name": "Anil Rao"}, {}),
    ("nine eight four eight zero, one two three four five", {"phone": "9848012345"}, {"phone": "9848012345"}),
])
def test_only_spoken_details_are_filled(text, heard, want):
    assert said(text, **heard) == want


def test_typed_details_are_never_changed_but_a_mismatch_is_asked_about():
    slip = {"name": "Ravi", "age": 45.0, "sex": "", "phone": ""}
    assert person.fill(slip, {"name": "Suresh", "age": 46.0, "sex": "M"}) == ({"sex": "M"}, "")
    blank, ask = person.fill(slip, {"age": 8.0})
    assert not blank and "45 years, but 8" in ask
    assert person.fill({"name": "Walk-in patient", "age": None, "sex": ""}, {"name": "Suresh"})[0] == {"name": "Suresh"}


def test_denials_the_first_reading_skipped_go_in_without_another_model():
    ln = lines(("A", "Have you had a cough?"), ("B", "No."), ("A", "Any fever?"), ("A", "Any rash?"), ("B", "No"), ("A", "Any allergies?"), ("B", "No"))
    for x in ln:
        x.role = "doctor" if x.speaker == "A" else "patient"
    nodes = [Node(text="No cough", lines=[1, 2]), Node(text="No fever", lines=[3]), Node(text="Denies rash", lines=[4, 5]), Node(text="No allergies", lines=[6, 7])]
    rx, _, _ = build(cover.denials(nodes, HeardVisit()), ln)
    new, _ = cover.additions(rx, ln, Rx())
    assert [c.text for c in new.complaints] == ["No cough, no rash"]  # nobody answered about fever


def test_the_answer_after_the_question_counts():
    ln = lines(("A", "Are your vaccinations up to date?"), ("B", "They are all up to date"))
    new, doubts = extra({"conditions": [{"text": "Vaccinations up to date", "lines": [1]}]}, *[(x.speaker, x.text) for x in ln])
    assert not doubts and [h.text for h in new.history] == ["Vaccinations up to date"]


def test_no_allergy_question_out_of_a_plain_no():
    new, doubts = extra({"allergies": [{"to": "medications", "lines": [1, 2]}]}, ("A", "Any allergies to medications?"), ("B", "None"))
    assert not new.allergies and not doubts


def test_a_relatives_illness_never_replaces_or_hides_the_patients_own():
    mine = Rx(history=[{"id": "h1", "text": "Diabetes", "lines": [1]}])
    talk = [("B", "I have diabetes"), ("A", "Does your father have it?"), ("B", "Yes, he has had diabetes for ten years")]
    new, _ = extra({"family_social": [{"text": "Father has diabetes for 10 years", "lines": [2, 3]}]}, *talk, on=mine)
    assert [h.text for h in cover.put(mine, new).history] == ["Diabetes", "Father has diabetes for 10 years"]
    father = Rx(history=[{"id": "h1", "text": "Father has diabetes for 10 years", "lines": [2, 3]}])
    new, _ = extra({"conditions": [{"text": "Diabetes", "lines": [1]}]}, *talk, on=father)
    assert [h.text for h in new.history] == ["Diabetes"]
    assert cover.uncovered([Node(text="Has diabetes", lines=[1])], father, lines(*talk))


def test_the_same_illness_under_another_name_is_not_added_twice():
    ln = lines(("doctor", "Any BP or sugar?"), ("patient", "No."), ("patient", "Loose motions since morning"))
    draft = Rx(complaints=[Item(id="c1", text="No high blood pressure or diabetes", lines=[1, 2]), Item(id="c2", text="Loose motions", lines=[3])])
    extra = Rx(complaints=[Item(id="c1", text="No hypertension", lines=[1, 2]), Item(id="c2", text="Diarrhoea", lines=[3])])
    assert not cover.additions(extra, ln, draft)[0].complaints
    draft.complaints[0].text = "No BP or sugar"
    extra = Rx(complaints=[Item(id="c1", text="No hypertension (BP), no cough", lines=[1, 2])])
    assert [x.text for x in cover.additions(extra, ln, draft)[0].complaints] == ["No cough"]
    assert build_page.small("BP or sugar") == "BP or sugar" and build_page.small("Fever") == "fever" and build_page.small("TB") == "TB"
    assert cover.stems("High blood sugar") == cover.stems("diabetes") and not cover.stems("BP 130/80 mmHg") & cover.stems("hypertension")


@pytest.mark.parametrize("said, dose", [("Dolo 650 twice a day", ""), ("Dolo 650 ek goli subah shaam", "1 tablet"), ("डोलो 650 सुबह एक शाम एक", "1 tablet"), ("Dolo one morning, one night", "1 tablet")])
def test_one_tablet_is_written_only_if_it_was_said(said, dose):
    rx, _, _ = draft({"medicines": [{"name": "Dolo", "strength": "650", "dose": "1 tablet", "frequency": "BD", "lines": [1]}]}, ("A", said))
    assert rx.medicines[0].dose == dose
    rx, _, _ = draft({"medicines": [{"name": "Dolo", "dose": "2 tablets", "frequency": "BD", "lines": [1]}]}, ("A", said))
    assert rx.medicines[0].dose == "2 tablets"


# ---- the edge case recordings of 28 December --------------------------------------------------


@pytest.mark.parametrize("taken", [
    {"name": "500", "note": "Takes one tablet 500, name not remembered"}, {"name": "", "strength": "500", "note": "Unknown tablet name"}, {"name": "tablet 500", "heard": "I took one tablet 500"},
    {"name": "unknown tablet", "strength": "500", "note": "500 was said as strength"}])
def test_a_tablet_nobody_could_name_is_settled_before_signing(taken):
    rx, ln, _ = draft({"taking": [{"lines": [1], "change": "continue", **taken}]}, ("B", "I took one tablet 500. I don't remember its name or unit."), ("A", "I cannot identify that tablet. I need to check."))
    assert [h.text for h in rx.history] == ["Medicine taken, name not known, “500” was said"]
    c = next(c for c in checks.run(rx, ln, [], 35) if c.id.startswith("unknown_taken"))
    assert c.level == "must" and c.can_confirm
    rx.history[0].text = "Took Crocin 500 once"
    assert not any("not known" in m for m in warn(rx, ln))


def test_what_was_said_about_an_unnamed_tablet_is_kept():
    rx, _, _ = draft({"taking": [{"name": "white tablet for BP", "note": "since 2 years", "lines": [1]}]}, ("B", "I take a white tablet for BP since 2 years"))
    assert rx.history[0].text == "Medicine taken, name not known, since 2 years"
    rx, _, _ = draft({"taking": [{"name": "white tablet for BP", "lines": [1]}]}, ("B", "I take a white tablet for BP"))
    assert rx.history[0].text == "Medicine taken, name not known, white tablet for BP"


def test_no_is_not_put_before_a_sentence_that_already_says_no():
    said = ("A", "I have not measured blood pressure in this consultation."), ("A", "No fever.")
    rx, _, _ = build(HeardVisit.model_validate({"denied": [{"text": "Blood pressure not measured", "lines": [1]}, {"text": "Fever", "lines": [2]}]}), lines(*said))
    assert [c.text for c in rx.complaints] == ["No Fever"] or [c.text for c in rx.complaints] == ["No fever"]
    assert [f.text for f in rx.findings] == ["Blood pressure not measured"]
    rx, _, _ = build(HeardVisit.model_validate({"denied": [{"text": "Does not vomit", "lines": [1]}, {"text": "not dizzy", "lines": [2]}]}), lines(*said))
    assert sorted(c.text for c in rx.complaints) == ["Does not vomit", "No dizzy"]


def test_the_same_complaint_twice_is_one_line_and_one_question():
    said = ("B", "Headache for two days."), ("C", "No, three days."), ("B", "It has been three days.")
    rx, ln, _ = draft({"complaints": [{"text": "Headache", "since": s, "lines": [n]} for n, s in ((1, "2 days"), (2, "3 days"), (3, "3 days"))]}, *said)
    assert [(c.text, c.lines) for c in rx.complaints] == [("Headache × 2 days", [1]), ("Headache × 3 days", [2, 3])]
    again = Finding(kind="not_said", item=rx.complaints[1].id, message="This is a duplicate entry for the same complaint.", lines=[2])
    asked = [c for c in checks.run(rx, ln, [again], 35) if c.level == "must"]
    assert [c.message for c in asked] == ["Headache: 2 days or 3 days? Both were said"] and [x.label for x in asked[0].choices] == ["2 days", "3 days"]


def test_a_start_day_is_a_fact_of_its_own():
    ln = lines(("B", "Headache for 2 days."), ("B", "The pain began on Monday and gets worse when I bend."))
    page = Rx(complaints=[Item(id="c1", text="Headache × 2 days, worse at night, worse when bending", lines=[1, 2])])
    assert cover.uncovered([Node(text="Headache for 2 days, worse at night, began Monday, worse when bending", lines=[1, 2])], page, ln)
    new, _ = cover.additions(Rx(complaints=[Item(id="c1", text="Headache since Monday", lines=[2])]), ln, page)
    assert [c.text for c in new.complaints] == ["Headache since Monday"]
    c = next(c for c in checks.run(cover.put(page, new), ln, [], 35) if c.id.startswith("two_answers"))
    assert c.message == "Headache: 2 days and since Monday. Do they fit together?" and not c.choices and c.can_confirm  # nothing is dropped by one tap


def test_the_same_day_again_is_still_a_repeat():
    ln = lines(("B", "The headache began on Monday."))
    page = Rx(complaints=[Item(id="c1", text="Headache since Monday", lines=[1])])
    assert not cover.additions(Rx(complaints=[Item(id="c1", text="Head pain began Monday", lines=[1])]), ln, page)[0].complaints


def test_one_answer_to_three_questions_is_one_answer():
    heard = {"denied": [{"text": x, "lines": [1, 2]} for x in ("Fever", "Vomiting", "Chest pain")]}
    asked = ("C", "Any fever, vomiting, or chest pain?")
    assert [c.text for c in draft(heard, asked, ("B", "No vomiting."))[0].complaints] == ["No vomiting"]
    for all_three in ("No.", "No, nothing.", "No fever, no vomiting, and no chest pain.", "No doctor."):
        assert [c.text for c in draft(heard, asked, ("B", all_three))[0].complaints] == ["No fever, no vomiting, no chest pain"]


def test_yes_and_no_for_the_same_illness_blocks_signing():
    rx = Rx(complaints=[{"id": "c", "text": "No fever, no diabetes", "lines": [2]}], history=[{"id": "h", "text": "Diabetes", "lines": [2]}, {"id": "f", "text": "Father: Diabetes", "lines": [1]}])
    asked = [c for c in checks.run(rx, [], [], 35) if c.id.startswith("yes_and_no")]
    assert [(c.level, c.message, c.choices[0].drop) for c in asked] == [("must", "Diabetes: yes or no? The page says both", ["h"])]
    rx.history = rx.history[1:]
    assert not any("yes or no" in m for m in warn(rx))


def test_a_corrected_value_does_not_come_back():
    ln = lines(("B", "Headache for 2 days."), ("A", "2 days or 3 days?"), ("B", "Sorry, it has been 3 days."))
    old = Rx(complaints=[Item(id="c1", text="Headache × 2 days", lines=[1])])
    settled, unread = (Rx(complaints=[Item(id="c1", text="Headache × 3 days", lines=n)]) for n in ([1, 2, 3], [3]))
    assert not cover.additions(old.model_copy(deep=True), ln, settled)[0].complaints
    assert cover.additions(old, ln, unread)[0].complaints  # the draft never looked at that line: ask


def test_where_a_true_fact_stands_is_not_a_question():
    rx = Rx(history=[{"id": "h", "text": "Father: Diabetes"}])
    assert not warn(rx, found=[Finding(kind="wrong_person", item="h", message="Father's diabetes belongs to family history, not patient history")], level="must")
    assert warn(rx, found=[Finding(kind="wrong_person", item="h", message="The diabetes is the brother's, not the father's")], level="must")
