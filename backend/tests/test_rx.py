import pytest
from app.providers.speech import _cut_commands, to_lines
from app.rx import checks, render
from app.rx.build import build, period_days
from app.rx.extract import Finding, audit
from app.rx.formulary import lookup
from app.rx.schema import HeardVisit, Line, Medicine, Rx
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
    assert [f.message for f in audit(w, lines(("A", "x")), '{"duration": "5 days"}')] == ["3 days", "allergy"]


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
    assert rx.complaints[0].text == "Possible fever since night, not checked" and rx.tests[0].text == "MRI (if not better)"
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
