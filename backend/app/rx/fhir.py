"""A signed prescription as a FHIR R4 document bundle, laid out like ABDM's OP Consult record.

Text concepts only: no SNOMED or LOINC codes are guessed. Not validated against the ABDM profiles.
"""
import uuid
from datetime import UTC, datetime

from app.rx.schema import Rx

TIMING = {"OD": (1, 1, "d"), "BD": (2, 1, "d"), "TDS": (3, 1, "d"), "QID": (4, 1, "d"), "HS": (1, 1, "d"), "WEEKLY": (1, 1, "wk"), "ALTERNATE_DAYS": (1, 2, "d")}


def bundle(rx: Rx, patient: dict, clinic: dict, visit_id: str, signed_at: float) -> dict:
    when = datetime.fromtimestamp(signed_at, UTC).isoformat(timespec="seconds")
    entries: list[dict] = []

    def add(resource: dict) -> dict:
        ref = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{visit_id}/{len(entries)}')}"
        entries.append({"fullUrl": ref, "resource": resource | {"id": ref[9:]}})
        return {"reference": ref}

    who = add({"resourceType": "Patient", "name": [{"text": patient["name"]}],
               "gender": {"M": "male", "F": "female"}.get(patient.get("sex", ""), "other"),
               **({"telecom": [{"system": "phone", "value": patient["phone"]}]} if patient.get("phone") else {})})
    doctor = add({"resourceType": "Practitioner", "name": [{"text": clinic.get("doctor") or "Not recorded"}],
                  **({"identifier": [{"type": {"text": "Medical registration number"}, "value": clinic["reg_no"]}]} if clinic.get("reg_no") else {})})
    enc = add({"resourceType": "Encounter", "status": "finished", "class": {"code": "AMB", "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode"}, "subject": who})
    base = {"subject": who, "encounter": enc}
    sections: list[dict] = []

    def section(title: str, refs: list[dict]):
        if refs:
            sections.append({"title": title, "entry": refs})

    section("Chief complaints", [add({"resourceType": "Condition", "code": {"text": i.text}, **base}) for i in rx.complaints])
    section("Allergies", [add({"resourceType": "AllergyIntolerance", "code": {"text": a.text}, "patient": who,
                               **({"reaction": [{"manifestation": [{"text": a.reaction}]}]} if a.reaction else {})}) for a in rx.allergies])
    section("Medical history", [add({"resourceType": "Condition", "code": {"text": i.text}, **base}) for i in rx.history])
    section("Physical examination", [add({"resourceType": "Observation", "status": "final", "code": {"text": v.name}, "valueString": f"{v.value} {v.unit}".strip(), **base}) for v in rx.vitals]
            + [add({"resourceType": "Observation", "status": "final", "code": {"text": "Finding"}, "valueString": i.text, **base}) for i in rx.findings])
    section("Diagnosis", [add({"resourceType": "Condition", "category": [{"text": "encounter-diagnosis"}], "code": {"text": i.text}, **base}) for i in rx.diagnosis])
    meds = []
    for m in rx.medicines:
        repeat = dict(zip(("frequency", "period", "periodUnit"), TIMING[m.frequency], strict=True)) if m.frequency in TIMING else None
        text = " ".join(x for x in (m.dose, m.pattern or m.frequency, m.food.replace("_", " "), m.duration, m.note) if x)
        meds.append(add({"resourceType": "MedicationRequest", "status": "stopped" if m.action == "stop" else "active", "intent": "order", **base, "requester": doctor, "authoredOn": when,
                         "medicationCodeableConcept": {"text": " ".join(x for x in (m.name, m.strength, f"({m.generic})" if m.generic else "") if x)},
                         "dosageInstruction": [{"text": text, "asNeededBoolean": m.frequency == "SOS", **({"timing": {"repeat": repeat}} if repeat else {})}]}))
    section("Medications", meds)
    section("Investigation advice", [add({"resourceType": "ServiceRequest", "status": "active", "intent": "order", "code": {"text": i.text}, "requester": doctor, **base}) for i in rx.tests])
    plan = [i.text for i in rx.advice] + ([rx.follow_up.text] if rx.follow_up.text else [])
    if plan:
        section("Care plan", [add({"resourceType": "CarePlan", "status": "active", "intent": "plan", "description": ". ".join(plan), **base})])
    composition = {"fullUrl": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, visit_id)}", "resource": {
        "resourceType": "Composition", "id": str(uuid.uuid5(uuid.NAMESPACE_URL, visit_id)), "status": "final", "type": {"text": "Clinical consultation report"},
        **base, "date": when, "author": [doctor], "title": "OP Consultation", "section": sections}}
    return {"resourceType": "Bundle", "type": "document", "timestamp": when, "identifier": {"system": "urn:parcha:visit", "value": visit_id}, "entry": [composition, *entries]}
