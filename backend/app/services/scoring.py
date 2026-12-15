"""Contact relevance scoring.

The score is a 0-100 weighted blend of five components. Weights are
configurable per campaign and default to the job-hunt profile in the spec.
Every score returns an explainable breakdown so reviewers can see *why* a
contact ranked where it did.
"""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from typing import Any

from app.enums import Department, Seniority

DEPARTMENT_DEPARTMENTS: dict[Department, dict[Seniority, float]] = {
    Department.ENGINEERING: {
        Seniority.MANAGER: 1.00,
        Seniority.HEAD: 0.95,
        Seniority.DIRECTOR: 0.92,
        Seniority.VP: 0.88,
        Seniority.C_LEVEL: 0.85,
        Seniority.LEAD: 0.80,
        Seniority.SENIOR_IC: 0.55,
        Seniority.IC: 0.45,
        Seniority.UNKNOWN: 0.35,
    },
    Department.QUALITY_ASSURANCE: {
        Seniority.MANAGER: 1.00,
        Seniority.HEAD: 0.95,
        Seniority.DIRECTOR: 0.90,
        Seniority.VP: 0.85,
        Seniority.LEAD: 0.80,
        Seniority.SENIOR_IC: 0.55,
        Seniority.IC: 0.45,
        Seniority.UNKNOWN: 0.35,
        Seniority.C_LEVEL: 0.80,
    },
    Department.INTEGRATION: {
        Seniority.MANAGER: 1.00,
        Seniority.HEAD: 0.95,
        Seniority.DIRECTOR: 0.90,
        Seniority.VP: 0.85,
        Seniority.LEAD: 0.80,
        Seniority.SENIOR_IC: 0.55,
        Seniority.IC: 0.45,
        Seniority.UNKNOWN: 0.35,
        Seniority.C_LEVEL: 0.80,
    },
    # Recruiters matter to a job hunt but rank below direct hiring managers.
    Department.HUMAN_RESOURCES: {
        Seniority.MANAGER: 0.60,
        Seniority.HEAD: 0.55,
        Seniority.DIRECTOR: 0.55,
        Seniority.VP: 0.50,
        Seniority.LEAD: 0.50,
        Seniority.SENIOR_IC: 0.45,
        Seniority.IC: 0.45,
        Seniority.UNKNOWN: 0.30,
        Seniority.C_LEVEL: 0.40,
    },
    Department.OTHER: {s: 0.05 for s in Seniority},
}

SENIORITY_SCORE: dict[Seniority, float] = {
    Seniority.C_LEVEL: 1.00,
    Seniority.VP: 0.90,
    Seniority.DIRECTOR: 0.88,
    Seniority.HEAD: 0.87,
    Seniority.MANAGER: 0.80,
    Seniority.LEAD: 0.65,
    Seniority.SENIOR_IC: 0.45,
    Seniority.IC: 0.30,
    Seniority.UNKNOWN: 0.20,
}


@dataclass
class ScoringContext:
    target_cities: list[str] = field(default_factory=list)
    target_country: str = "United Arab Emirates"
    company_country: str | None = None
    company_city: str | None = None
    open_jobs_total: int = 0
    open_jobs_by_department: dict[str, int] = field(default_factory=dict)
    hiring_signal_strength: float = 0.0


@dataclass
class ScoreBreakdown:
    total: float
    department: float
    seniority: float
    employment: float
    geography: float
    hiring: float
    weights: dict[str, float]
    hiring_influence: str
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "total": round(self.total, 1),
            "components": {
                "department": round(self.department, 1),
                "seniority": round(self.seniority, 1),
                "employment": round(self.employment, 1),
                "geography": round(self.geography, 1),
                "hiring": round(self.hiring, 1),
            },
            "weights": self.weights,
            "hiring_influence": self.hiring_influence,
            "notes": self.notes,
        }


DEFAULT_WEIGHTS = {
    "department": 30.0,
    "seniority": 25.0,
    "employment": 20.0,
    "geography": 15.0,
    "hiring": 10.0,
}


def _norm_weights(weights: dict[str, float]) -> dict[str, float]:
    clean = {k: max(0.0, float(weights.get(k, DEFAULT_WEIGHTS[k]))) for k in DEFAULT_WEIGHTS}
    total = sum(clean.values()) or 1.0
    return {k: v * 100.0 / total for k, v in clean.items()}


def score_department(department: Department, seniority: Seniority) -> float:
    table = DEPARTMENT_DEPARTMENTS.get(department, DEPARTMENT_DEPARTMENTS[Department.OTHER])
    return table.get(seniority, 0.2)


def score_seniority(seniority: Seniority) -> float:
    return SENIORITY_SCORE.get(seniority, 0.2)


def score_geography(
    city: str | None, country: str | None, ctx: ScoringContext
) -> tuple[float, str]:
    target_cities = {c.strip().lower() for c in (ctx.target_cities or [])}
    uae = {"uae", "united arab emirates", "u.a.e", "ae"}
    located_uae = bool(country and country.strip().lower() in uae)
    city_l = (city or "").strip().lower()

    if city_l and city_l in target_cities:
        return 1.0, f"in target city {city}"
    if located_uae or (city_l and city_l in {"dubai", "abu dhabi", "sharjah", "ajman", "al ain"}):
        return 0.90, "based in UAE"
    if not country and ctx.company_country and ctx.company_country.strip().lower() in uae:
        return 0.55, "location unknown, UAE employer"
    if country or city:
        return 0.15, "outside target geography"
    return 0.40, "location unknown"


def score_hiring(department: Department, ctx: ScoringContext) -> tuple[float, str]:
    dept_jobs = ctx.open_jobs_by_department.get(department.value, 0)
    if dept_jobs > 0:
        return 1.0, f"{dept_jobs} open role(s) in department"
    if ctx.open_jobs_total >= 5:
        return 0.85, f"{ctx.open_jobs_total} open roles at company"
    if ctx.open_jobs_total >= 1:
        return 0.70, f"{ctx.open_jobs_total} open role(s) at company"
    if ctx.hiring_signal_strength >= 0.5:
        return 0.55, "hiring signal detected"
    return 0.15, "no hiring activity detected"


def score_person(
    *,
    department: Department,
    seniority: Seniority,
    employment_confidence: float,
    city: str | None,
    country: str | None,
    is_people_manager: bool,
    ctx: ScoringContext,
    weights: dict[str, float] | None = None,
) -> ScoreBreakdown:
    w = _norm_weights(weights or DEFAULT_WEIGHTS)
    dept = score_department(department, seniority)
    sen = score_seniority(seniority)
    emp = max(0.0, min(1.0, employment_confidence))
    geo, geo_note = score_geography(city, country, ctx)
    hire, hire_note = score_hiring(department, ctx)

    total = (
        dept * w["department"] / 100.0 * 100.0
        + sen * w["seniority"] / 100.0 * 100.0
        + emp * w["employment"] / 100.0 * 100.0
        + geo * w["geography"] / 100.0 * 100.0
        + hire * w["hiring"] / 100.0 * 100.0
    )

    confirmed = bool(
        is_people_manager
        and department
        in {Department.ENGINEERING, Department.QUALITY_ASSURANCE, Department.INTEGRATION}
        and ctx.open_jobs_by_department.get(department.value, 0) > 0
    )

    notes = [geo_note, hire_note]
    return ScoreBreakdown(
        total=max(0.0, min(100.0, total)),
        department=dept * w["department"],
        seniority=sen * w["seniority"],
        employment=emp * w["employment"],
        geography=geo * w["geography"],
        hiring=hire * w["hiring"],
        weights={k: round(v, 1) for k, v in w.items()},
        hiring_influence="confirmed" if confirmed else "inferred",
        notes=notes,
    )


def is_outreach_eligible(
    *,
    review_status: str,
    outreach_status: str,
    suppressed: bool,
    min_confidence: float,
    confidence: float,
    best_contact_classification: str | None,
) -> tuple[bool, str]:
    if suppressed or outreach_status == "suppressed":
        return False, "suppressed"
    if review_status != "approved":
        return False, "not approved"
    if confidence < min_confidence:
        return False, "below confidence threshold"
    if best_contact_classification in (None, "unverified", "invalid", "unavailable", "inferred"):
        return False, "no verified professional channel"
    return True, "eligible"


_COMPONENTS = ("department", "seniority", "employment", "geography", "hiring")


def parse_score_breakdown(raw: str | dict[str, Any] | None) -> dict[str, Any] | None:
    """Decode a stored score breakdown, flattening it for the dashboard.

    Early rows were written with ``str(dict)`` (single quotes, ``None``), which
    is not JSON; later rows are real JSON. Both are accepted, and the
    ``components`` sub-dict is lifted to the top level so a meter list can read
    ``breakdown.department`` directly.
    """
    if not raw:
        return None
    data: Any = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            try:
                data = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                return None
    if not isinstance(data, dict):
        return None
    out: dict[str, Any] = {"total": data.get("total"), "weights": data.get("weights") or {}}
    components = data.get("components")
    if isinstance(components, dict):
        out.update({k: components.get(k, 0.0) for k in _COMPONENTS})
    else:
        out.update({k: data.get(k, 0.0) for k in _COMPONENTS})
    out["hiring_influence"] = data.get("hiring_influence")
    out["notes"] = data.get("notes") or []
    return out
