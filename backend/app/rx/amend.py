"""Doctor says or types a correction: "make Dolo twice a day, add Pan 40 before breakfast for 5 days"."""
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field

from app.providers.llm import LLM
from app.rx.build import medicine, vital
from app.rx.extract import RULES
from app.rx.schema import Allergy, FollowUp, HeardMedicine, Item, Rx, Text, _list

PROMPT = RULES + """

TASK: the DOCTOR is correcting the prescription below. The instruction may be in any Indian language or English.
Return only the changes asked for. section: complaints, history, allergies, vitals, findings, diagnosis, medicines,
tests, advice or follow_up. op: add, update or remove. id: the id of the existing item for update and remove.
For medicines fill `medicine`: on update give only the fields that change. For vitals use name, value, unit.
For everything else use text (short clinical English). If the instruction is unclear or asks for something you would
have to choose yourself (for example "give a good antibiotic"), return no changes and say why in `question`."""


class Change(BaseModel):
    op: Literal["add", "update", "remove"]
    section: Literal["complaints", "history", "allergies", "vitals", "findings", "diagnosis", "medicines", "tests", "advice", "follow_up"]
    id: Text = ""
    text: Text = ""
    name: Text = ""
    value: Text = ""
    unit: Text = ""
    medicine: HeardMedicine | None = None


class Changes(BaseModel):
    changes: Annotated[list[Change], BeforeValidator(_list)] = Field(default_factory=list)
    question: Text = ""


def apply(llm: LLM, rx: Rx, instruction: str) -> tuple[Rx, int, str]:
    out = llm.run("amend", PROMPT, f"PRESCRIPTION\n{rx.model_dump_json(exclude_defaults=True)}\n\nDOCTOR SAYS\n{instruction}", Changes)
    rx, done = rx.model_copy(deep=True), 0
    used = {i.id for part in (rx.complaints, rx.history, rx.allergies, rx.findings, rx.diagnosis, rx.medicines, rx.tests, rx.advice) for i in part}

    def fresh() -> str:
        n = 1
        while f"e{n}" in used:
            n += 1
        used.add(f"e{n}")
        return f"e{n}"

    for c in out.changes[:20]:
        if c.section == "follow_up":
            rx.follow_up = FollowUp(by="doctor") if c.op == "remove" else FollowUp(text=(c.text or c.value)[:300], by="doctor")
            done += 1
            continue
        if c.section == "vitals":
            name = c.name or c.id
            rx.vitals = [v for v in rx.vitals if v.name.lower() != name.lower()]
            if c.op != "remove" and (v := vital(name, c.value or c.text, c.unit, [])):
                rx.vitals.append(v.model_copy(update={"by": "doctor"}))
            done += 1
            continue
        items = getattr(rx, c.section)
        at = next((i for i, x in enumerate(items) if x.id == c.id), None)
        if c.op == "remove":
            if at is not None:
                items.pop(at)
                done += 1
        elif c.section == "medicines" and c.medicine:
            if at is None and not c.medicine.name.strip():
                continue
            if at is None:
                items.append(medicine(c.medicine, fresh(), [], instruction).model_copy(update={"by": "doctor"}))
            else:
                old = items[at]
                new = medicine(c.medicine.model_copy(update={"name": c.medicine.name or old.name}), old.id, [], instruction)
                given = {k: v for k, v in new.model_dump().items() if v not in ("", [], None) and k not in ("id", "action", "heard", "lines")}
                if c.medicine.frequency and not new.pattern:
                    given["pattern"] = ""
                if c.medicine.change.lower() in ("stop", "stopped", "continue"):
                    given["action"] = new.action
                items[at] = old.model_copy(update=given | {"by": "doctor"})
            done += 1
        elif c.text.strip():
            if at is None:
                items.append((Allergy if c.section == "allergies" else Item)(id=fresh(), text=c.text[:600], by="doctor"))
            else:
                items[at] = items[at].model_copy(update={"text": c.text[:600], "by": "doctor"})
            done += 1
    if rx.allergies:
        rx.allergy_status = "known"
    return rx, done, out.question
