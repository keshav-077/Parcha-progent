"""What the models return (Heard*) and what the prescription holds (Rx)."""
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _text(v):
    return "" if v is None else str(v)


def _list(v):
    return [] if v is None else v


def _num(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


Text = Annotated[str, BeforeValidator(_text)]
Lines = Annotated[list[int], BeforeValidator(_list)]
Num = Annotated[float | None, BeforeValidator(_num)]
Frequency = Literal["OD", "BD", "TDS", "QID", "HS", "SOS", "STAT", "WEEKLY", "ALTERNATE_DAYS", "OTHER", ""]
FREQUENCIES = set(Frequency.__args__)
Food = Literal["before", "after", "with", "empty_stomach", "any", ""]


def _freq(v):
    v = _text(v).upper().replace(" ", "_")
    return v if v in FREQUENCIES else ("OTHER" if v else "")


def _food(v):
    v = _text(v).lower().replace(" ", "_")
    return v if v in Food.__args__ else ""


class Heard(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lines: Lines = Field(default_factory=list)
    whose: Text = Field("patient", description="patient, or unsure if nobody made clear whom it is about")


class HeardItem(Heard):
    text: Text


class HeardComplaint(HeardItem):
    since: Text = ""
    detail: Text = Field("", description="what makes it worse or better, what comes with it, where it goes")
    certainty: Text = Field("sure", description="sure or possible")


class HeardOrder(HeardItem):
    condition: Text = Field("", description="only if it depends on something, e.g. if not better in 5 days")


class HeardResult(Heard):
    name: Text
    value: Text
    unit: Text = ""


class HeardUnclear(Heard):
    question: Text


class HeardAllergy(Heard):
    to: Text
    reaction: Text = ""


class HeardVital(Heard):
    name: Text
    value: Text
    unit: Text = ""


class HeardDiagnosis(HeardItem):
    certainty: Text = "provisional"


class HeardMedicine(Heard):
    heard: Text = Field("", description="exact words copied from the line, in the original script")
    name: Text = Field(description="the name that was said, in English letters; never a different medicine")
    form: Text = ""
    strength: Text = ""
    dose: Text = Field("", description="amount per dose if said, e.g. 1 tablet, 5 ml")
    frequency: Annotated[Frequency, BeforeValidator(_freq)] = ""
    morning: Num = None
    noon: Num = None
    evening: Num = None
    night: Num = None
    food: Annotated[Food, BeforeValidator(_food)] = ""
    duration: Text = ""
    route: Text = ""
    note: Text = ""
    condition: Text = Field("", description="only if it is to be started later or if something happens")
    change: Text = "new"


class HeardPast(HeardItem):
    who: Text = ""


class HeardFollowUp(Heard):
    text: Text = ""
    after: Text = ""


class HeardSpeaker(BaseModel):
    id: Text
    role: Text


class HeardOther(Heard):
    why: Text = ""


class HeardPerson(Heard):
    """The patient's own details, if they were spoken."""
    name: Text = ""
    age: Num = None
    age_unit: Text = Field("years", description="years, months or days")
    birth_year: Num = None
    birth_month: Num = None
    sex: Text = Field("", description="M, F or O, only if it was said")
    phone: Text = ""


class HeardVisit(BaseModel):
    model_config = ConfigDict(extra="ignore")
    speakers: Annotated[list[HeardSpeaker], BeforeValidator(_list)] = Field(default_factory=list)
    patient_language: Text = "en"
    patient: HeardPerson | None = None
    left_out: Annotated[list[HeardOther], BeforeValidator(_list)] = Field(default_factory=list)
    complaints: Annotated[list[HeardComplaint], BeforeValidator(_list)] = Field(default_factory=list)
    denied: Annotated[list[HeardItem], BeforeValidator(_list)] = Field(default_factory=list)
    conditions: Annotated[list[HeardComplaint], BeforeValidator(_list)] = Field(default_factory=list)
    taking: Annotated[list[HeardMedicine], BeforeValidator(_list)] = Field(default_factory=list)
    allergies: Annotated[list[HeardAllergy], BeforeValidator(_list)] = Field(default_factory=list)
    no_allergies: Heard | None = None
    habits: Annotated[list[HeardItem], BeforeValidator(_list)] = Field(default_factory=list)
    family_social: Annotated[list[HeardPast], BeforeValidator(_list)] = Field(default_factory=list)
    results: Annotated[list[HeardResult], BeforeValidator(_list)] = Field(default_factory=list)
    vitals: Annotated[list[HeardVital], BeforeValidator(_list)] = Field(default_factory=list)
    findings: Annotated[list[HeardItem], BeforeValidator(_list)] = Field(default_factory=list)
    diagnosis: Annotated[list[HeardDiagnosis], BeforeValidator(_list)] = Field(default_factory=list)
    medicines: Annotated[list[HeardMedicine], BeforeValidator(_list)] = Field(default_factory=list)
    tests: Annotated[list[HeardOrder], BeforeValidator(_list)] = Field(default_factory=list)
    advice: Annotated[list[HeardItem], BeforeValidator(_list)] = Field(default_factory=list)
    follow_up: HeardFollowUp | None = None
    same_as_last: Heard | None = None
    unclear: Annotated[list[HeardUnclear], BeforeValidator(_list)] = Field(default_factory=list)
    next_patient_from: int | None = None
    patient_worries: Annotated[list[HeardItem], BeforeValidator(_list)] = Field(default_factory=list)


# ---- the prescription -----------------------------------------------------------------------

SECTIONS = ["complaints", "history", "findings", "diagnosis", "tests", "advice"]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=40)
    text: str = Field("", max_length=600)
    lines: list[int] = Field(default_factory=list, max_length=40)
    by: Literal["heard", "doctor", "last_visit"] = "heard"
    held: bool = False  # nobody made clear whose this is: shown greyed, never printed, blocks signing
    added: bool = False  # the first reading missed it; the coverage check put it here
    quiet: bool = False  # kept in the record, not printed on the paper others may read


class Allergy(Item):
    reaction: str = Field("", max_length=200)


class Vital(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=30)
    value: str = Field("", max_length=30)
    unit: str = Field("", max_length=20)
    lines: list[int] = Field(default_factory=list, max_length=40)
    by: Literal["heard", "doctor", "last_visit"] = "heard"
    held: bool = False
    added: bool = False


class Medicine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=40)
    name: str = Field("", max_length=120)
    generic: str = Field("", max_length=200)
    form: str = Field("", max_length=30)
    strength: str = Field("", max_length=40)
    dose: str = Field("", max_length=60)
    frequency: Annotated[Frequency, BeforeValidator(_freq)] = ""
    pattern: str = Field("", max_length=20)  # 1-0-1 (morning-noon-night) or 1-1-1-1
    food: Annotated[Food, BeforeValidator(_food)] = ""
    duration: str = Field("", max_length=60)
    note: str = Field("", max_length=300)
    action: Literal["new", "continue", "change", "stop"] = "new"
    heard: str = Field("", max_length=300)
    held: bool = False
    added: bool = False
    lines: list[int] = Field(default_factory=list, max_length=40)
    by: Literal["heard", "doctor", "last_visit"] = "heard"


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field("", max_length=300)
    date: str = Field("", max_length=10)
    lines: list[int] = Field(default_factory=list, max_length=40)
    by: Literal["heard", "doctor", "last_visit"] = "heard"


class Rx(BaseModel):
    model_config = ConfigDict(extra="forbid")
    complaints: list[Item] = Field(default_factory=list, max_length=40)
    history: list[Item] = Field(default_factory=list, max_length=40)
    allergies: list[Allergy] = Field(default_factory=list, max_length=20)
    allergy_status: Literal["known", "none", "not_asked"] = "not_asked"
    vitals: list[Vital] = Field(default_factory=list, max_length=20)
    findings: list[Item] = Field(default_factory=list, max_length=40)
    diagnosis: list[Item] = Field(default_factory=list, max_length=20)
    medicines: list[Medicine] = Field(default_factory=list, max_length=30)
    tests: list[Item] = Field(default_factory=list, max_length=40)
    advice: list[Item] = Field(default_factory=list, max_length=40)
    follow_up: FollowUp = Field(default_factory=FollowUp)
    language: str = Field("en", max_length=8)


class Choice(BaseModel):
    label: str
    drop: list[str] = Field(default_factory=list)  # items removed when this answer is tapped
    keep: list[str] = Field(default_factory=list)  # held items released


class Check(BaseModel):
    id: str  # stable for the same problem, so "looks right" survives edits elsewhere
    level: Literal["must", "look"]
    target: str = ""  # id of the item, or a section name
    field: str = ""
    message: str
    lines: list[int] = Field(default_factory=list)
    choices: list[Choice] = Field(default_factory=list)
    can_confirm: bool = True  # False: must be answered, "it is fine" is not an answer


class Line(BaseModel):
    n: int
    speaker: str = ""
    role: str = "unknown"
    text: str
    start: float | None = None
    end: float | None = None
    left_out: str = ""
