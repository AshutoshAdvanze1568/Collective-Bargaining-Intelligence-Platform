"""Version 1.1 domain schema: one typed model per category, also used to build strict model output."""
from copy import deepcopy
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, StrictInt

RateUnit = Literal["hour", "day", "week", "biweekly", "month", "year"]


class Extensible(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True, allow_inf_nan=False)


class Metadata(Extensible):
    """Agreement identity and term, only when explicitly stated."""

    agreement_id: str | None = None
    agreement_name: str | None = None
    employer_name: str | None = None
    union_name: str | None = None
    union_local_number: str | None = None
    country: str | None = None
    province: str | None = None
    municipality: str | None = None
    sector: str | None = None
    effective_date: date | None = None
    expiry_date: date | None = None
    document_dated: date | None = None
    ratification_date: date | None = None
    currency: str | None = None
    total_pages: StrictInt | None = None
    source_document: str | None = None


class BargainingUnit(Extensible):
    """Who the agreement covers."""

    description: str | None = None
    inclusions: list[str] | None = None
    exclusions: list[str] | None = None


class Job(Extensible):
    """A job classification, with its exact printed title."""

    classification_id: str | None = None
    job_title: str = Field(min_length=1)
    job_group: str | None = None
    job_code: str | None = None
    pay_grade: str | None = None
    employment_type: str | None = None


class Wage(Extensible):
    """One stated monetary rate per title, step and effective period."""

    classification_id: str | None = None
    job_title: str = Field(min_length=1)
    wage_year: StrictInt | None = Field(default=None, ge=1900, le=2200)
    effective_date: date | None = None
    effective_until: date | None = None
    rate: FiniteFloat = Field(ge=0)
    rate_text: str | None = None
    rate_unit: RateUnit | None = None
    currency: str | None = None
    pay_step: str | None = None
    pay_grade: str | None = None
    job_code: str | None = None

class Period(Extensible):
    value: FiniteFloat | None = Field(default=None, gt=0)
    unit: str | None = None

class Measure(Extensible):
    """A stated quantitative contractual measure."""

    metric: str = Field(min_length=1)
    value: FiniteFloat | None = None
    unit: str | None = None

class Provision(Extensible):
    """A contractual provision with quantitative measures and conditions."""

    category: str = Field(min_length=1)
    topic: str | None = None
    summary: str | None = None
    conditions: list[str] | None = None
    exceptions: list[str] | None = None
    eligibility: str | None = None
    applies_to: str | None = None
    effective_date: date | None = None
    effective_until: date | None = None
    time_limit_value: FiniteFloat | None = Field(default=None, ge=0)
    time_limit_unit: str | None = None
    measures: list[Measure] | None = None

class WageAdjustment(Provision):
    """A stated compensation change, not an existing salary or base-rate ratio."""

    adjustment_percentage: FiniteFloat | None = None
    adjustment_amount: FiniteFloat | None = None
    rate_unit: RateUnit | None = None
    applies_to: str | None = None
    effective_until: date | None = None

class Premium(Provision):
    """A premium or allowance such as shift, standby or clothing."""

    premium_type: str | None = None
    amount: FiniteFloat | None = Field(default=None, ge=0)
    percentage: FiniteFloat | None = Field(default=None, ge=0)
    rate_unit: str | None = None


class Overtime(Provision):
    """Overtime, call-in and standby pay rules."""

    multiplier: FiniteFloat | None = Field(default=None, ge=0)
    threshold_hours: FiniteFloat | None = Field(default=None, ge=0)
    threshold_period: str | None = None
    minimum_paid_hours: FiniteFloat | None = Field(default=None, ge=0)


class Pension(Provision):
    """Pension and retirement terms."""

    plan_name: str | None = None
    employee_contribution_percentage: FiniteFloat | None = Field(default=None, ge=0)
    employer_contribution_percentage: FiniteFloat | None = Field(default=None, ge=0)
    minimum_age: FiniteFloat | None = Field(default=None, ge=0)
    minimum_service_years: FiniteFloat | None = Field(default=None, ge=0)


class Benefit(Extensible):
    """One benefit limit per record; separate person/family limits and periods."""

    category: str = Field(min_length=1)
    benefit_name: str | None = None
    coverage_amount: FiniteFloat | None = Field(default=None, ge=0)
    coverage_percentage: FiniteFloat | None = Field(default=None, ge=0)
    currency: str | None = None
    coverage_period: Period | None = None
    limit_type: str | None = None
    per_visit_limit: FiniteFloat | None = Field(default=None, ge=0)
    deductible: FiniteFloat | None = Field(default=None, ge=0)
    effective_date: date | None = None
    effective_until: date | None = None
    effective_date_rule: str | None = None
    eligibility: str | None = None
    conditions: list[str] | None = None
    exclusions: list[str] | None = None


class Vacation(Extensible):
    """One vacation tier per record."""

    minimum_service_years: FiniteFloat | None = Field(default=None, ge=0)
    entitlement_weeks: FiniteFloat | None = Field(default=None, ge=0)
    entitlement: FiniteFloat | None = Field(default=None, ge=0)
    entitlement_unit: str | None = None
    service_band: str | None = None
    paid: StrictBool | None = None
    effective_date: date | None = None
    eligibility: str | None = None
    conditions: list[str] | None = None


class Leave(Extensible):
    """One leave type and eligibility group per record."""

    leave_type: str = Field(min_length=1)
    entitlement_working_days: FiniteFloat | None = Field(default=None, ge=0)
    firefighter_hours: FiniteFloat | None = Field(default=None, ge=0)
    minimum_service_weeks: FiniteFloat | None = Field(default=None, ge=0)
    maximum_top_up_weeks: FiniteFloat | None = Field(default=None, ge=0)
    salary_replacement_percentage: FiniteFloat | None = Field(default=None, ge=0)
    paid: StrictBool | None = None
    eligibility: str | None = None
    effective_date: date | None = None
    conditions: list[str] | None = None


class Staffing(Extensible):
    """Staffing levels and workload rules."""

    category: str | None = None
    summary: str | None = None
    minimum_full_time_employees: StrictInt | None = Field(default=None, ge=0)
    conditions: list[str] | None = None


class Supplement(Extensible):
    """A letter or memorandum; never merge it into the base provision."""

    title: str = Field(min_length=1)
    document_dated: date | None = None
    effective_date: date | None = None
    affected_clauses: list[str] | None = None
    summary: str | None = None


MODELS: dict[str, type[Extensible]] = {
    "agreement_metadata": Metadata, "bargaining_unit": BargainingUnit, "job_classifications": Job,
    "wages": Wage, "wage_adjustments": WageAdjustment, "benefits": Benefit,
    "pension_and_retirement": Pension, "leave_entitlements": Leave, "vacation_entitlements": Vacation,
    "premiums_and_allowances": Premium, "working_conditions": Provision, "overtime": Overtime,
    "seniority_and_promotion": Provision, "job_security": Provision, "staffing_and_workload": Staffing,
    "grievance_and_arbitration": Provision, "health_and_safety": Provision, "union_rights": Provision,
    "management_rights": Provision, "training_and_development": Provision,
    "supplemental_agreements": Supplement, "other_provisions": Provision,
}
CATEGORIES = tuple(MODELS)
ARRAY_CATEGORIES = CATEGORIES[2:]
_INTERNAL_FIELDS = ("agreement_id", "source_document", "total_pages", "classification_id")
_DROP_KEYS = {"title", "default", "minLength", "maxLength", "minimum", "maximum",
              "exclusiveMinimum", "exclusiveMaximum", "format", "description"}


def _strict(node: Any) -> Any:
    """Convert a Pydantic JSON schema to the subset accepted by strict structured outputs."""
    if isinstance(node, list):
        return [_strict(item) for item in node]
    if not isinstance(node, dict):
        return node
    result: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("properties", "$defs"):
            result[key] = {name: _strict(item) for name, item in value.items() if name not in _INTERNAL_FIELDS}
        elif key not in _DROP_KEYS:
            result[key] = _strict(value)
    if "properties" in result:
        result.update(required=list(result["properties"]), additionalProperties=False)
    return result


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def response_schema(categories: tuple[str, ...]) -> dict:
    variants: list[dict] = []
    definitions: dict[str, Any] = {}
    strings = {"type": "array", "items": {"type": "string"}}
    for name in categories:
        schema = deepcopy(MODELS[name].model_json_schema())
        definitions.update(_strict({"$defs": schema.pop("$defs", {})})["$defs"])
        variants.append(_object({
            "category": {"type": "string", "enum": [name]}, "source_ids": strings,
            "source_clause": {"anyOf": [{"type": "string"}, {"type": "null"}]}, "data": _strict(schema)}))
    result = _object({"records": {"type": "array", "items": {"anyOf": variants}}, "warnings": strings})
    if definitions:
        result["$defs"] = definitions
    return result


class DomainDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.1"] = "1.1"
    agreement_metadata: Metadata
    bargaining_unit: dict[str, Any] = Field(default_factory=dict)
    job_classifications: list[Job] = Field(default_factory=list)
    wages: list[Wage] = Field(default_factory=list)
    wage_adjustments: list[WageAdjustment] = Field(default_factory=list)
    benefits: list[Benefit] = Field(default_factory=list)
    pension_and_retirement: list[Pension] = Field(default_factory=list)
    leave_entitlements: list[Leave] = Field(default_factory=list)
    vacation_entitlements: list[Vacation] = Field(default_factory=list)
    premiums_and_allowances: list[Premium] = Field(default_factory=list)
    working_conditions: list[Provision] = Field(default_factory=list)
    overtime: list[Overtime] = Field(default_factory=list)
    seniority_and_promotion: list[Provision] = Field(default_factory=list)
    job_security: list[Provision] = Field(default_factory=list)
    staffing_and_workload: list[Staffing] = Field(default_factory=list)
    grievance_and_arbitration: list[Provision] = Field(default_factory=list)
    health_and_safety: list[Provision] = Field(default_factory=list)
    union_rights: list[Provision] = Field(default_factory=list)
    management_rights: list[Provision] = Field(default_factory=list)
    training_and_development: list[Provision] = Field(default_factory=list)
    supplemental_agreements: list[Supplement] = Field(default_factory=list)
    other_provisions: list[Provision] = Field(default_factory=list)
    contractual_clauses: list[dict[str, Any]] = Field(default_factory=list)
    source_tables: list[dict[str, Any]] = Field(default_factory=list)
    quality_validation: dict[str, Any]
