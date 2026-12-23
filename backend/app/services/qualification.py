"""Eligibility gate and weighted qualification v2.

This module implements the POC qualification model:

* A mandatory eligibility gate with nine pass/fail/needs_review rules, each
  carrying the profile fact and a quoted evidence snippet from the posting.
* Weighted scoring (skills 30, experience 25, seniority 15, role relevance 15,
  location 10, compensation 5) with missing-data renormalisation.
* A structured explanation stored on ``JobMatch.explanation``.

Everything here is deterministic. Missing data reduces confidence or makes a
component not applicable; it is never invented. The optional LLM nudge lives
in ``job_matching`` and cannot change eligibility.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import EligibilityStatus, RuleStatus
from app.models import CandidateCV, CandidateProfile, Company, JobApplication, JobOpening
from app.services.normalize import find_uae_city, mentions_uae

QUALIFICATION_VERSION = "weighted-v2"
COMPONENT_WEIGHTS: dict[str, float] = {
    "skills": 30.0,
    "experience": 25.0,
    "seniority": 15.0,
    "role_relevance": 15.0,
    "location": 10.0,
    "compensation": 5.0,
}
ELIGIBILITY_RULES: tuple[str, ...] = (
    "posting_open_and_fresh",
    "work_authorization",
    "sponsorship",
    "clearance_licenses",
    "mandatory_language",
    "location_work_mode",
    "authorization_recorded",
    "not_already_applied",
    "policy_signals",
)
DESCRIPTION_INSUFFICIENT_CHARS = 200
FRESHNESS_DAYS = 30
REPOST_WINDOW_DAYS = 180

# Application statuses that mean the operator already applied / is in process.
_APPLIED_STATUSES = {
    "applied",
    "contacted_recruiter",
    "follow_up_required",
    "interview_scheduled",
    "offer_received",
}

GCC_COUNTRIES = {
    "united arab emirates",
    "saudi arabia",
    "qatar",
    "kuwait",
    "oman",
    "bahrain",
}

# canonical country -> regex matching aliases/adjectives in posting text.
_COUNTRY_PATTERNS: list[tuple[str, str]] = [
    ("united arab emirates", r"u\.?a\.?e\.?|united arab emirates|emirati"),
    ("saudi arabia", r"saudi arabia|k\.?s\.?a\.?|saudi"),
    ("qatar", r"qatar|qatari"),
    ("kuwait", r"kuwait|kuwaiti"),
    ("oman", r"oman|omani"),
    ("bahrain", r"bahrain|bahraini"),
    ("united states", r"u\.?s\.?a?\.?|united states(?: of america)?|american"),
    ("united kingdom", r"u\.?k\.?|united kingdom|britain|british|england|english national"),
    ("european union", r"e\.?u\.?|european union|europe"),
    ("india", r"india|indian"),
    ("pakistan", r"pakistan|pakistani"),
    ("egypt", r"egypt|egyptian"),
    ("jordan", r"jordan|jordanian"),
    ("lebanon", r"lebanon|lebanese"),
    ("canada", r"canada|canadian"),
    ("australia", r"australia|australian"),
    ("germany", r"germany|german"),
    ("france", r"france|french"),
    ("netherlands", r"netherlands|dutch"),
    ("ireland", r"ireland|irish"),
    ("singapore", r"singapore|singaporean"),
    ("malaysia", r"malaysia|malaysian"),
    ("philippines", r"philippines|filipino"),
    ("south africa", r"south africa|south african"),
    ("nigeria", r"nigeria|nigerian"),
    ("kenya", r"kenya|kenyan"),
]
_COUNTRY_RX: list[tuple[str, re.Pattern[str]]] = [
    (country, re.compile(rf"(?<![a-z])(?:{pattern})(?![a-z])", re.I))
    for country, pattern in _COUNTRY_PATTERNS
]
_COUNTRY_ALTERNATION = "|".join(f"(?:{pattern})" for _, pattern in _COUNTRY_PATTERNS)
_COUNTRY_GROUP_NAMES = (
    "prefix_country",
    "country_only",
    "cit_country",
    "cit_only",
    "auth_country",
    "permit_country",
    "visa_country",
    "required_country",
    "country",
    "country2",
    "country3",
    "country4",
)

_NO_SPONSORSHIP_RX = re.compile(
    r"\b(?:"
    r"no\s+(?:visa\s+|work\s+permit\s+)?sponsorship|"
    r"sponsorship\s+(?:is\s+)?not\s+(?:available|provided|offered|supported)|"
    r"(?:cannot|can't|unable\s+to|will\s+not|won't|do\s+not|don't|does\s+not)\s+"
    r"(?:provide\s+|offer\s+)?sponsor(?:ship)?|"
    r"without\s+(?:visa\s+)?sponsorship|"
    r"visa\s+sponsorship\s+(?:is\s+)?not\s+(?:available|provided|offered)|"
    r"not\s+able\s+to\s+(?:provide\s+)?sponsor"
    r")\b",
    re.I,
)
_SPONSORSHIP_OFFERED_RX = re.compile(
    r"\b(?:"
    r"(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:provided|available|offered|supported)|"
    r"(?:employment|work|residence)\s+visa\s+(?:is\s+|are\s+)?(?:provided|offered|included|sponsored|arranged)|"
    r"\bvisa\s+(?:is\s+)?(?:provided|offered|included|sponsored|arranged)|"
    r"benefits?\s+(?:include|includes|including)[^.\n]{0,120}\b(?:employment|work|residence)\s+visa\b|"
    r"(?:we\s+)?(?:will|can|do)\s+sponsor\s+(?:visas?|work\s+permits?|relocation)|"
    r"visa\s+(?:support|assistance)\s+(?:is\s+)?(?:provided|available|offered)|"
    r"relocation\s+(?:and\s+visa\s+)?(?:support|package)\s+(?:is\s+)?(?:provided|available|offered)"
    r")\b",
    re.I,
)
_AUTH_TO_WORK_RX = re.compile(
    rf"\b(?:authori[sz]ed|eligible|permitted|right)\s+to\s+work\s+in\s+(?:the\s+)?(?P<auth_country>{_COUNTRY_ALTERNATION})\b"
    rf"|\b(?:work|employment)\s+(?:authori[sz]ation|permit|visa)\s+(?:in|for)\s+(?:the\s+)?(?P<permit_country>{_COUNTRY_ALTERNATION})\b"
    rf"|\b(?:must|should)\s+(?:have|hold)\s+(?:a\s+)?valid\s+(?:work\s+permit|residence\s+visa|work\s+visa)\s+(?:for|in)\s+(?:the\s+)?(?P<visa_country>{_COUNTRY_ALTERNATION})\b"
    rf"|\b(?P<required_country>{_COUNTRY_ALTERNATION})\s+work\s+(?:authori[sz]ation|permit)\s+(?:is\s+)?required\b",
    re.I,
)
_NATIONALS_RX = re.compile(
    rf"\b(?:(?:only\s+)?(?P<prefix_country>{_COUNTRY_ALTERNATION})\s+(?:nationals?|citizens?)(?:\s+only)?|"
    rf"only\s+(?P<country_only>{_COUNTRY_ALTERNATION})\s+(?:nationals?|citizens?))\b",
    re.I,
)
_CITIZENSHIP_REQUIRED_RX = re.compile(
    rf"\b(?:citizenship\s+(?:is\s+)?required|must\s+be\s+(?:a|an)\s+(?P<cit_country>{_COUNTRY_ALTERNATION})\s+(?:national|citizen)|"
    rf"citizenship\s*:\s*(?:only\s+)?(?P<cit_only>{_COUNTRY_ALTERNATION}))\b",
    re.I,
)
_PREFERRED_AFTER_RX = re.compile(
    r"^\s*(?:is\s+|are\s+)?(?:preferred|encouraged|welcome|a\s+plus|an\s+advantage|desirable)",
    re.I,
)
_PREFERRED_WINDOW_RX = re.compile(
    r"\b(?:preferred|nice\s+to\s+have|a\s+plus|advantage|desirable|bonus|is\s+an\s+asset)\b", re.I
)

_CLEARANCE_RX = re.compile(
    r"\b(?:security\s+clearance|clearance\s+(?:is\s+)?required|active\s+clearance)\b"
    r"|\b(?:must|required\s+to)\s+(?:hold|have|possess|obtain)\s+(?:an?\s+)?(?:active\s+|valid\s+|current\s+)?(?:[a-z0-9/+.-]+\s+){0,3}?(?:clearance|licen[cs]e|certification|certificate)\b"
    r"|\b(?:licen[cs]e|certification|certificate)\s+(?:is\s+)?(?:required|mandatory)\b"
    r"|\b(?:pmp|cissp|cisa|cism|cfa|cpa|prince2|itil|ccna|ccnp|mcse|rhce|aws\s+certified|azure\s+certified|comptia|oscp)\b[^.\n]{0,40}\b(?:required|mandatory|must)\b"
    r"|\bmust\s+be\s+(?:a\s+)?certified\b"
    r"|\bmandatory\s+(?:certification|licen[cs]e|clearance)\b",
    re.I,
)

_LANGUAGE_NAMES = (
    "arabic",
    "english",
    "french",
    "german",
    "spanish",
    "italian",
    "russian",
    "mandarin",
    "chinese",
    "hindi",
    "urdu",
    "malayalam",
    "tagalog",
    "turkish",
    "portuguese",
    "dutch",
    "polish",
    "swedish",
    "japanese",
    "korean",
    "hebrew",
    "punjabi",
    "tamil",
    "persian",
    "farsi",
)
_LANGS = "|".join(_LANGUAGE_NAMES)
_LANGUAGE_REQ_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"\b(?:fluent|fluency|proficiency|proficient|native|excellent|strong|good|professional|working)\s+"
        rf"(?:in\s+|command\s+of\s+)?(?:written\s+(?:and|&)\s+spoken\s+)?(?:the\s+)?(?P<lang>{_LANGS})\b",
        re.I,
    ),
    re.compile(
        rf"\b(?P<lang>{_LANGS})\s+(?:language\s+)?(?:is\s+)?(?:required|mandatory|essential|a\s+must)\b",
        re.I,
    ),
    re.compile(
        rf"\b(?:must\s+)?(?:speak|speaking|written\s+(?:and|&)\s+spoken|fluency\s+in|proficiency\s+in)\s+"
        rf"(?:the\s+)?(?P<lang>{_LANGS})\b",
        re.I,
    ),
    re.compile(
        rf"\b(?:required|mandatory)\s+(?:languages?|fluency)\s*:?\s*(?:the\s+)?(?P<lang>{_LANGS})\b",
        re.I,
    ),
    re.compile(
        rf"\b(?P<lang>{_LANGS})\s*:\s*(?:fluent|native|required|proficient|mandatory)\b",
        re.I,
    ),
    re.compile(
        rf"\b(?:native|fluent)\s+(?P<lang>{_LANGS})\s+(?:speaker|speakers)\b",
        re.I,
    ),
)

_SUSPICIOUS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:registration|processing|training|application|upfront|setup|joining)\s+fee\b"
        r"|\bpay\s+(?:a\s+|an\s+|the\s+)?(?:fee|deposit|money|registration|amount)\b"
        r"|\bsecurity\s+deposit\b|\bwire\s+transfer\b|\bsend\s+money\b"
        r"|\b(?:whatsapp|telegram)[- ]only\b"
        r"|\bcontact\s+(?:us\s+)?(?:only\s+)?(?:via|on)\s+(?:whatsapp|telegram)\b"
        r"|\bbuy\s+(?:your\s+own\s+)?(?:laptop|equipment|tools)\b"
        r"|\bguaranteed\s+(?:job|income|salary|returns?)\b"
        r"|\bno\s+experience\s+(?:required|needed)\b[^.\n]{0,60}\b(?:high\s+salary|salary|\$\d)",
        re.I,
    ),
    re.compile(
        r"\b(?:only\s+(?:males?|females?|men|women)|(?:males?|females?|men|women)\s+only)\b"
        r"|\bmarried\s+(?:only|required)\b"
        r"|\bage\s+(?:between\s+|of\s+)?\d{2}\s*(?:-|to)\s*\d{2}\b"
        r"|\bnationality\s*:\s*(?:only\s+)?(?!any\b|all\b|open\b)[a-z]+\b"
        r"|\b(?:christian|muslim|hindu|jewish|sikh)\s+(?:only|required)\b"
        r"|\bno\s+(?:children|kids|pregnancy)\b",
        re.I,
    ),
)

_NON_SOFTWARE_TITLE_RX = re.compile(
    r"\b(?:qa/qc|qaqc|qc|civil|mechanical|electrical|hvac|plumbing|welding|construction|"
    r"facade|piping|commissioning|instrumentation|roads?|landscaping)\b",
    re.I,
)
_SOFTWARE_TITLE_RX = re.compile(
    r"\b(?:software|sdet|test\s+automation|automation|api|playwright|selenium|python|"
    r"integration|data|ai|ml|devops|cloud)\b",
    re.I,
)

_ROLE_FAMILY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "qa",
        re.compile(
            r"\b(?:quality\s+assurance|quality\s+engineering|qa|qe|sdet|test\s+automation|"
            r"automation\s+testing|automated\s+testing|test\s+engineer|test\s+analyst|"
            r"software\s+tester|tester|testing\s+engineer|api\s+testing|model\s+validation|"
            r"quality\s+engineer|quality\s+analyst)\b",
            re.I,
        ),
    ),
    (
        "integration",
        re.compile(
            r"\b(?:integration|integrations|api\s+integration|api\s+platform|middleware|"
            r"mulesoft|boomi|workato|zapier|ipaas|solutions?\s+engineer)\b",
            re.I,
        ),
    ),
    (
        "ai",
        re.compile(
            r"\b(?:ai|artificial\s+intelligence|machine\s+learning|ml\s+engineer|llm|genai|"
            r"generative\s+ai|data\s+scientist|nlp|computer\s+vision|mlops|prompt\s+engineer)\b",
            re.I,
        ),
    ),
    ("fullstack", re.compile(r"\b(?:full\s*stack|fullstack|full-stack)\b", re.I)),
    (
        "frontend",
        re.compile(r"\b(?:frontend|front-end|front\s+end|react|angular|vue|ui\s+engineer)\b", re.I),
    ),
    (
        "backend",
        re.compile(
            r"\b(?:backend|back-end|back\s+end|api\s+engineer|python\s+developer|"
            r"python\s+engineer|software\s+engineer|software\s+developer|"
            r"software\s+development|application\s+developer)\b",
            re.I,
        ),
    ),
    (
        "devops",
        re.compile(
            r"\b(?:devops|sre|site\s+reliability|platform\s+engineer|infrastructure|"
            r"cloud\s+engineer|kubernetes|systems\s+engineer)\b",
            re.I,
        ),
    ),
    (
        "data",
        re.compile(
            r"\b(?:data\s+engineer|data\s+analyst|data\s+architect|analytics\s+engineer|"
            r"bi\s+developer|business\s+intelligence|database\s+administrator|dba)\b",
            re.I,
        ),
    ),
    ("mobile", re.compile(r"\b(?:mobile|ios|android|flutter|react\s+native)\b", re.I)),
    (
        "security",
        re.compile(
            r"\b(?:security\s+engineer|cybersecurity|cyber\s+security|soc\s+analyst|"
            r"penetration|infosec)\b",
            re.I,
        ),
    ),
    ("product", re.compile(r"\b(?:product\s+manager|product\s+owner|product\s+lead)\b", re.I)),
    ("design", re.compile(r"\b(?:designer|ux|ui\s+design|graphic)\b", re.I)),
    (
        "management",
        re.compile(
            r"\b(?:engineering\s+manager|development\s+manager|head\s+of\s+engineering|"
            r"director\s+of\s+engineering|vp\s+engineering|technical\s+director)\b",
            re.I,
        ),
    ),
    (
        "go_to_market",
        re.compile(
            r"\b(?:sales|marketing|account\s+manager|account\s+executive|business\s+development|"
            r"growth|seo|content|copywriter|brand)\b",
            re.I,
        ),
    ),
    (
        "finance_ops",
        re.compile(
            r"\b(?:accountant|finance|financial|auditor|payroll|hr|human\s+resources|"
            r"recruiter|talent\s+acquisition|operations\s+manager|admin|administrative|"
            r"customer\s+(?:service|care|support)|support\s+agent|legal|counsel|"
            r"compliance\s+officer)\b",
            re.I,
        ),
    ),
]
_TECHNICAL_FAMILIES = {
    "qa",
    "integration",
    "ai",
    "fullstack",
    "frontend",
    "backend",
    "devops",
    "data",
    "mobile",
    "security",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def canonical_country(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    for country, rx in _COUNTRY_RX:
        if rx.search(text):
            return country
    return text[:80]


def _country_from_groups(match: re.Match[str]) -> str | None:
    groups = match.groupdict()
    for name in _COUNTRY_GROUP_NAMES:
        value = groups.get(name)
        if value:
            return canonical_country(value)
    return None


def _excerpt(text: str, match: re.Match[str] | None, width: int = 180) -> str:
    if match is None or not text:
        return ""
    start = max(0, match.start() - 50)
    end = min(len(text), match.end() + 70)
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet[:width]


def _preferred_near(text: str, match: re.Match[str]) -> bool:
    after = text[match.end() : match.end() + 45]
    if _PREFERRED_AFTER_RX.search(after):
        return True
    window = text[max(0, match.start() - 45) : min(len(text), match.end() + 45)]
    return bool(_PREFERRED_WINDOW_RX.search(window))


def _first_mandatory_match(
    patterns: tuple[re.Pattern[str], ...], text: str
) -> re.Match[str] | None:
    for pattern in patterns:
        for match in pattern.finditer(text):
            if not _preferred_near(text, match):
                return match
    return None


def _normalize_language(value: str) -> str:
    return re.sub(r"[^a-z]", "", (value or "").lower())


def _profile_authorized_countries(profile: CandidateProfile) -> list[str]:
    countries: list[str] = []
    for value in profile.work_authorization_countries or []:
        canonical = canonical_country(str(value))
        if canonical and canonical not in countries:
            countries.append(canonical)
    if countries:
        return countries
    # Legacy operator-supplied text field is still an explicit profile fact.
    for raw in (profile.work_authorization, profile.work_authorization_status):
        if not raw:
            continue
        text = str(raw)
        for country, rx in _COUNTRY_RX:
            if rx.search(text) and country not in countries:
                countries.append(country)
    return countries


def _profile_declared_nationality(profile: CandidateProfile) -> str | None:
    """Return an explicitly recorded nationality/citizenship country, if any.

    Work authorization (for example a residence visa) is not citizenship and
    must never satisfy a "nationals only" restriction.
    """
    for raw in (profile.work_authorization_status, profile.work_authorization):
        if not raw:
            continue
        text = str(raw)
        if not re.search(r"\b(citizen|citizenship|national|nationality)\b", text, re.I):
            continue
        for country, rx in _COUNTRY_RX:
            if rx.search(text):
                return country
    return None


def _profile_target_countries(profile: CandidateProfile) -> list[str]:
    countries: list[str] = []
    for value in profile.target_countries or []:
        canonical = canonical_country(str(value))
        if canonical and canonical not in countries:
            countries.append(canonical)
    if countries:
        return countries
    location_text = " ".join(str(v) for v in (profile.target_locations or []) if v)
    if mentions_uae(location_text):
        countries.append("united arab emirates")
    for country, rx in _COUNTRY_RX:
        if rx.search(location_text) and country not in countries:
            countries.append(country)
    return countries


def _normalize_work_mode(value: str) -> str:
    low = (value or "").strip().lower()
    if "remote" in low or "wfh" in low or "work from home" in low:
        return "remote"
    if "hybrid" in low:
        return "hybrid"
    if "onsite" in low or "on-site" in low or "on site" in low:
        return "onsite"
    return low


def _profile_work_modes(profile: CandidateProfile) -> list[str]:
    modes: list[str] = []
    for value in profile.work_modes or []:
        mode = _normalize_work_mode(str(value))
        if mode and mode not in modes:
            modes.append(mode)
    return modes


def _profile_languages(profile: CandidateProfile) -> list[str]:
    out: list[str] = []
    for value in profile.languages or []:
        norm = _normalize_language(str(value))
        if norm and norm not in out:
            out.append(norm)
    return out


def _job_facts(job: JobOpening) -> dict[str, Any]:
    location = job.location or ""
    workplace = _normalize_work_mode(job.workplace_type or "")
    title_low = (job.title or "").lower()
    loc_low = location.lower()
    remote_hint = any(
        token in text
        for token in ("remote", "work from home", "wfh", "anywhere", "worldwide")
        for text in (loc_low, title_low)
    )
    if not workplace and remote_hint:
        workplace = "remote"
    if not workplace:
        if "hybrid" in loc_low:
            workplace = "hybrid"
        elif any(token in loc_low for token in ("on-site", "onsite", "on site")):
            workplace = "onsite"
    city = job.location_city or find_uae_city(location) or find_uae_city(title_low)
    country = canonical_country(job.location_country) if job.location_country else None
    if country is None:
        for candidate, rx in _COUNTRY_RX:
            if rx.search(location):
                country = candidate
                break
    if country is None and (city or mentions_uae(location)):
        country = "united arab emirates"
    if country == "uae":
        country = "united arab emirates"
    remote_country = None
    if workplace == "remote":
        scope_text = " ".join(filter(None, [location, job.title]))
        if re.search(r"\b(?:worldwide|anywhere|global|work\s+from\s+anywhere)\b", loc_low):
            remote_country = "worldwide"
        else:
            for candidate, rx in _COUNTRY_RX:
                if rx.search(scope_text):
                    remote_country = candidate
                    break
    return {
        "location": location,
        "city": city,
        "country": country,
        "workplace": workplace or None,
        "remote": workplace == "remote" or remote_hint,
        "remote_country": remote_country,
    }


# ---------------------------------------------------------------------------
# Role families
# ---------------------------------------------------------------------------


def is_non_software_title(title: str | None) -> bool:
    text = title or ""
    return bool(_NON_SOFTWARE_TITLE_RX.search(text)) and not bool(_SOFTWARE_TITLE_RX.search(text))


def classify_role_family(text: str | None, *, title_first: bool = True) -> str:
    """Return a role-family key from a title (or description as fallback)."""
    title = (text or "").strip()
    if not title:
        return "other"
    if title_first and is_non_software_title(title):
        return "other"
    for family, rx in _ROLE_FAMILY_PATTERNS:
        if rx.search(title):
            return family
    return "other"


def _job_role_family(job: JobOpening) -> tuple[str, str]:
    title = job.title or ""
    if is_non_software_title(title):
        return "other", "title indicates a non-software QA/engineering role"
    for family, rx in _ROLE_FAMILY_PATTERNS:
        if rx.search(title):
            return family, "title"
    description = job.description or ""
    if description:
        for family, rx in _ROLE_FAMILY_PATTERNS:
            if family in {"finance_ops", "go_to_market"}:
                continue
            if rx.search(description):
                return family, "description"
    return "other", "unclassified"


def _profile_role_families(profile: CandidateProfile) -> set[str]:
    configured = [str(v).strip() for v in (profile.role_families or []) if str(v).strip()]
    if configured:
        families: set[str] = set()
        for value in configured:
            low = value.lower()
            matched = next(
                (
                    family
                    for family, rx in _ROLE_FAMILY_PATTERNS
                    if low == family or rx.search(value)
                ),
                None,
            )
            if matched:
                families.add(matched)
        return families
    sources: list[str] = []
    sources.extend(str(t) for t in (profile.target_titles or []) if t and str(t).strip())
    if profile.current_title:
        sources.append(profile.current_title)
    families = set()
    for text in sources:
        for family, rx in _ROLE_FAMILY_PATTERNS:
            if rx.search(text):
                families.add(family)
                break
    return families


# ---------------------------------------------------------------------------
# Scoring components
# ---------------------------------------------------------------------------


def _skills_component(
    job: JobOpening,
    profile: CandidateProfile,
    cvs: list[CandidateCV],
    *,
    insufficient: bool,
) -> dict[str, Any]:
    from app.services.job_matching import (
        _job_skill_list,
        _profile_skills,
        extract_skills,
        match_skills,
        skill_key,
    )

    job_skills = _job_skill_list(job.skills, job.title, job.description)
    profile_displays, profile_keys = _profile_skills(profile, cvs)
    base: dict[str, Any] = {
        "weight": COMPONENT_WEIGHTS["skills"],
        "applicable": True,
        "matched": [],
        "missing": [],
    }
    if not job_skills:
        return {
            **base,
            "applicable": False,
            "score": None,
            "detail": (
                "no explicit skills found; description is too thin to extract skills"
                if insufficient
                else "no explicit skills found in posting"
            ),
        }
    if not profile_keys:
        return {
            **base,
            "applicable": False,
            "score": None,
            "detail": "profile has no skills configured",
        }

    matching, missing = match_skills(job_skills, profile_displays)
    description = job.description or ""
    preferred_rx = re.compile(r"\b(?:preferred|nice\s+to\s+have|bonus|a\s+plus|desirable)\b", re.I)
    preferred_match = preferred_rx.search(description)
    preferred_keys: set[str] = set()
    if preferred_match:
        preferred_text = description[preferred_match.start() :]
        explicit_primary = {skill_key(s) for s in (job.skills or []) if s}
        for skill in extract_skills(preferred_text):
            key = skill_key(skill)
            if key not in explicit_primary:
                preferred_keys.add(key)
    matching_set = set(matching)
    total_weight = 0.0
    matched_weight = 0.0
    for skill in job_skills:
        weight = 0.5 if skill_key(skill) in preferred_keys else 1.0
        total_weight += weight
        if skill in matching_set:
            matched_weight += weight
    score = _clamp(matched_weight / total_weight) if total_weight else 0.0
    detail = f"{len(matching)}/{len(job_skills)} skills matched"
    if preferred_keys:
        detail += " (preferred-only skills weighted lower)"
    if insufficient:
        # Thin descriptions give explicit skills lists only partial context;
        # mark the component as low confidence and discount it slightly so a
        # near-empty posting cannot look like a perfect match.
        score = score * 0.92
        detail += "; low confidence: posting description is thin (8% discount)"
    return {
        **base,
        "score": round(score, 3),
        "matched": matching,
        "missing": missing,
        "low_confidence": insufficient,
        "detail": detail,
    }


def _experience_component(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    from app.services.job_matching import parse_experience_range

    base = {"weight": COMPONENT_WEIGHTS["experience"], "applicable": False, "score": None}
    if profile.years_experience is None:
        return {**base, "detail": "profile years of experience not configured"}
    years = float(profile.years_experience)
    parsed = parse_experience_range(job.experience_range) or parse_experience_range(job.description)
    if parsed is None:
        return {**base, "detail": "no experience years stated in posting"}
    low, high = parsed
    if high is not None:
        range_text = f"{low:g}-{high:g} yrs required"
    else:
        range_text = f"{low:g}+ yrs required"
        high = low + 30.0
    if low <= years <= high:
        score = 1.0
        detail = f"{years:g} yrs vs {range_text}"
    elif years < low:
        gap = low - years
        score = max(0.0, 1.0 - gap / 4.0)
        detail = f"{years:g} yrs vs {range_text} ({gap:g} yrs short)"
    else:
        gap = years - high
        score = max(0.55, 1.0 - gap / 12.0)
        detail = f"{years:g} yrs vs {range_text} (above range)"
    return {
        "weight": COMPONENT_WEIGHTS["experience"],
        "applicable": True,
        "score": round(score, 3),
        "detail": detail,
    }


_SENIORITY_CHECKS: tuple[tuple[re.Pattern[str], int, str], ...] = (
    (
        re.compile(r"\b(?:chief|cto|ceo|cio|founder|co-founder|managing director)\b", re.I),
        9,
        "executive",
    ),
    (re.compile(r"\b(?:vp|vice president|svp|evp)\b", re.I), 8, "vp"),
    (re.compile(r"\bdirector\b", re.I), 7, "director"),
    (re.compile(r"\bhead\b", re.I), 6, "head"),
    (re.compile(r"\b(?:manager|mgr)\b", re.I), 5, "manager"),
    (re.compile(r"\b(?:lead|principal|staff)\b", re.I), 5, "lead"),
    (re.compile(r"\b(?:senior|sr|mid-senior|mid senior)\b", re.I), 4, "senior"),
    (re.compile(r"\bmid(?:-level)?\b", re.I), 3, "mid"),
    (re.compile(r"\b(?:junior|jr|entry|graduate|associate)\b", re.I), 2, "junior"),
    (re.compile(r"\bintern(?:ship)?\b", re.I), 1, "intern"),
)


def _seniority_level(text: str | None) -> tuple[int, str] | None:
    if not text:
        return None
    for rx, level, label in _SENIORITY_CHECKS:
        if rx.search(text):
            return level, label
    return None


def _posting_seniority(job: JobOpening) -> tuple[int, str] | None:
    for text in (job.title, job.seniority, job.description):
        parsed = _seniority_level(text)
        if parsed:
            return parsed
    return None


def _target_seniority(profile: CandidateProfile) -> tuple[int, str] | None:
    if profile.seniority_target:
        parsed = _seniority_level(str(profile.seniority_target))
        if parsed:
            return parsed
    if profile.years_experience is not None:
        years = float(profile.years_experience)
        if years < 2:
            return 2, "junior"
        if years < 5:
            return 3, "mid"
        if years < 8:
            return 4, "senior"
        if years < 12:
            return 5, "lead"
        return 6, "head"
    return None


def _seniority_component(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    base = {"weight": COMPONENT_WEIGHTS["seniority"], "applicable": False, "score": None}
    posting = _posting_seniority(job)
    if posting is None:
        return {**base, "detail": "posting seniority not stated"}
    target = _target_seniority(profile)
    if target is None:
        return {**base, "detail": "target seniority and years of experience not configured"}
    posting_level, posting_label = posting
    target_level, target_label = target
    diff = posting_level - target_level
    penalties = {0: 1.0, 1: 0.8, 2: 0.55, -1: 0.75, -2: 0.5}
    score = 0.3 if abs(diff) >= 3 else penalties.get(diff, 0.3)
    if diff == 0:
        detail = f"posting '{posting_label}' matches target '{target_label}'"
    elif diff > 0:
        detail = f"posting '{posting_label}' is above target '{target_label}'"
    else:
        detail = f"posting '{posting_label}' is below target '{target_label}' (overqualified)"
    return {
        "weight": COMPONENT_WEIGHTS["seniority"],
        "applicable": True,
        "score": round(score, 3),
        "detail": detail,
    }


def _role_relevance_component(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    from app.services.job_matching import _title_component

    base = {"weight": COMPONENT_WEIGHTS["role_relevance"], "applicable": False, "score": None}
    profile_families = _profile_role_families(profile)
    has_targets = bool(
        profile_families
        or [t for t in (profile.target_titles or []) if str(t).strip()]
        or profile.current_title
    )
    if not has_targets:
        return {**base, "detail": "no target roles configured"}
    job_family, source = _job_role_family(job)
    if job_family == "other":
        return {
            **base,
            "applicable": True,
            "score": 0.15,
            "detail": "role could not be classified into a target role family",
        }
    if job_family in profile_families:
        family_score = 1.0
        detail = f"role family '{job_family}' matches profile targets"
    elif job_family in _TECHNICAL_FAMILIES:
        family_score = 0.25
        detail = f"role family '{job_family}' is a technical role outside profile targets"
    else:
        family_score = 0.1
        detail = f"role family '{job_family}' is outside profile targets"
    if source == "description":
        detail += " (classified from description; title was not specific)"
    title_score, _ = _title_component(job.title, profile)
    score = 0.75 * family_score + 0.25 * title_score if title_score is not None else family_score
    return {
        "weight": COMPONENT_WEIGHTS["role_relevance"],
        "applicable": True,
        "score": round(_clamp(score), 3),
        "family": job_family,
        "detail": detail,
    }


def _work_mode_excluded(job_facts: dict[str, Any], profile: CandidateProfile) -> bool:
    modes = _profile_work_modes(profile)
    workplace = job_facts.get("workplace")
    if not modes or not workplace:
        return False
    if workplace == "onsite":
        return "onsite" not in modes
    return workplace not in modes


def _location_component(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    base = {"weight": COMPONENT_WEIGHTS["location"], "applicable": False, "score": None}
    has_prefs = bool(
        [v for v in (profile.target_locations or []) if str(v).strip()]
        or [v for v in (profile.target_countries or []) if str(v).strip()]
        or _profile_work_modes(profile)
        or _profile_authorized_countries(profile)
    )
    if not has_prefs:
        return {**base, "detail": "no location preferences configured"}
    facts = _job_facts(job)
    city = facts.get("city")
    country = facts.get("country")
    workplace = facts.get("workplace")
    tier = ""
    if facts.get("remote"):
        remote_country = facts.get("remote_country")
        authorized = set(_profile_authorized_countries(profile))
        targets = set(_profile_target_countries(profile))
        allowed = authorized | targets
        if remote_country in (None, "worldwide"):
            score = 0.70
            tier = "worldwide remote"
        elif remote_country in allowed:
            score = 0.85
            tier = (
                "UAE-eligible remote"
                if remote_country == "united arab emirates"
                else f"remote eligible in {remote_country}"
            )
        else:
            score = 0.20
            tier = f"remote restricted to {remote_country}"
        if _work_mode_excluded(facts, profile):
            score = score * 0.5
            tier += "; work mode 'remote' not in profile work modes"
        return {
            "weight": COMPONENT_WEIGHTS["location"],
            "applicable": True,
            "score": round(_clamp(score), 3),
            "detail": tier,
        }
    if country == "united arab emirates":
        city_low = (city or "").lower()
        if "dubai" in city_low:
            score, tier = 1.0, "Dubai, United Arab Emirates"
        elif "abu dhabi" in city_low:
            score, tier = 0.95, "Abu Dhabi, United Arab Emirates"
        else:
            score, tier = 0.85, "United Arab Emirates" + (f" ({city})" if city else "")
    elif country in GCC_COUNTRIES:
        sponsorship_text = f"{job.description or ''} {job.title or ''}"
        if _SPONSORSHIP_OFFERED_RX.search(sponsorship_text) or _NO_SPONSORSHIP_RX.search(
            sponsorship_text
        ):
            score, tier = 0.55, f"GCC role in {country}; sponsorship addressed in posting"
        else:
            score, tier = 0.40, f"GCC role in {country}; sponsorship not stated"
    elif country:
        sponsorship_text = f"{job.description or ''} {job.title or ''}"
        if _SPONSORSHIP_OFFERED_RX.search(sponsorship_text) or "relocation" in (
            sponsorship_text.lower()
        ):
            score = 0.45
            tier = f"international role in {country} with sponsorship/relocation stated"
        else:
            score, tier = 0.25, f"international role in {country}; sponsorship not stated"
    else:
        score, tier = 0.30, "job location unknown"
    if _work_mode_excluded(facts, profile):
        score = score * 0.5
        tier += f"; work mode '{workplace}' not in profile work modes"
    return {
        "weight": COMPONENT_WEIGHTS["location"],
        "applicable": True,
        "score": round(_clamp(score), 3),
        "detail": tier,
    }


def _compensation_component(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    from app.services.job_matching import _salary_component

    base = {"weight": COMPONENT_WEIGHTS["compensation"], "applicable": False, "score": None}
    if job.salary_min is None and job.salary_max is None:
        return {**base, "detail": "not disclosed in posting"}
    if profile.salary_min is None:
        return {**base, "detail": "profile salary floor not configured"}
    raw, detail = _salary_component(job, profile)
    if raw is None:
        return {**base, "detail": detail}
    return {
        "weight": COMPONENT_WEIGHTS["compensation"],
        "applicable": True,
        "score": round(_clamp(raw), 3),
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# Eligibility gate
# ---------------------------------------------------------------------------


def _rule(
    rule: str,
    status: RuleStatus,
    *,
    profile_fact: str,
    evidence: str,
) -> dict[str, Any]:
    return {
        "rule": rule,
        "status": status.value,
        "profile_fact": profile_fact,
        "evidence": evidence[:400],
    }


def _check_posting_open(job: JobOpening, now: datetime, *, freshness_days: int) -> dict[str, Any]:
    evidence = "posting marked active"
    if not job.is_active or (job.close_reason and job.status in {"closed", "expired"}):
        return _rule(
            "posting_open_and_fresh",
            RuleStatus.FAIL,
            profile_fact="posting must be open and freshly verified",
            evidence=job.close_reason or "posting is inactive",
        )
    if job.status in {"closed", "expired"}:
        return _rule(
            "posting_open_and_fresh",
            RuleStatus.FAIL,
            profile_fact="posting must be open and freshly verified",
            evidence=job.close_reason or f"posting status is {job.status}",
        )
    expires = _aware(job.expires_at)
    if expires is not None and expires < now:
        return _rule(
            "posting_open_and_fresh",
            RuleStatus.FAIL,
            profile_fact="posting must be open and freshly verified",
            evidence=f"posting expired on {expires.date().isoformat()}",
        )
    verified = _aware(job.last_verified_at or job.last_seen_at or job.first_seen_at)
    if verified is None:
        return _rule(
            "posting_open_and_fresh",
            RuleStatus.NEEDS_REVIEW,
            profile_fact="posting must be open and freshly verified",
            evidence="posting has no verification timestamp",
        )
    age = now - verified
    if age > timedelta(days=freshness_days):
        return _rule(
            "posting_open_and_fresh",
            RuleStatus.FAIL,
            profile_fact="posting must be open and freshly verified",
            evidence=(
                f"last verified {verified.date().isoformat()} "
                f"({age.days} days ago; window {freshness_days} days)"
            ),
        )
    evidence = f"last verified {verified.date().isoformat()} ({max(age.days, 0)} days ago)"
    return _rule(
        "posting_open_and_fresh",
        RuleStatus.PASS,
        profile_fact="posting must be open and freshly verified",
        evidence=evidence,
    )


def _check_work_authorization(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    body = f"{job.title}\n{job.description or ''}"
    authorized = _profile_authorized_countries(profile)
    declared_nationality = _profile_declared_nationality(profile)
    fact = (
        "profile work authorization: " + ", ".join(authorized)
        if authorized
        else "profile work authorization countries not recorded"
    )
    if declared_nationality:
        fact += f"; declared nationality: {declared_nationality}"

    # 1) Exclusive citizenship / nationals restrictions.
    for rx in (_NATIONALS_RX, _CITIZENSHIP_REQUIRED_RX):
        for match in rx.finditer(body):
            if _preferred_near(body, match):
                continue
            before = body[max(0, match.start() - 30) : match.start()].lower()
            if rx is _NATIONALS_RX and re.search(r"\b(?:and|or|including|both|with)\s*$", before):
                return _rule(
                    "work_authorization",
                    RuleStatus.NEEDS_REVIEW,
                    profile_fact=fact,
                    evidence=_excerpt(body, match),
                )
            country = _country_from_groups(match)
            if not country:
                continue
            if declared_nationality == country:
                return _rule(
                    "work_authorization",
                    RuleStatus.PASS,
                    profile_fact=fact,
                    evidence=_excerpt(body, match),
                )
            if declared_nationality:
                return _rule(
                    "work_authorization",
                    RuleStatus.FAIL,
                    profile_fact=fact,
                    evidence=_excerpt(body, match),
                )
            return _rule(
                "work_authorization",
                RuleStatus.NEEDS_REVIEW,
                profile_fact=fact,
                evidence=_excerpt(body, match)
                + " (nationality not recorded; work authorization is not citizenship)",
            )

    # 2) Must be authorized to work in X (ambiguous unless clearly onsite? -> needs review).
    match = _AUTH_TO_WORK_RX.search(body)
    if match:
        country = _country_from_groups(match)
        if country and country in authorized:
            return _rule(
                "work_authorization",
                RuleStatus.PASS,
                profile_fact=fact,
                evidence=_excerpt(body, match),
            )
        return _rule(
            "work_authorization",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=_excerpt(body, match),
        )

    return _rule(
        "work_authorization",
        RuleStatus.PASS,
        profile_fact=fact,
        evidence="no nationality or work-authorization restriction stated",
    )


def _check_sponsorship(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    body = f"{job.title}\n{job.description or ''}"
    requires = profile.requires_sponsorship
    fact = f"profile requires_sponsorship={requires}"
    if profile.work_authorization_status:
        fact += f"; status: {profile.work_authorization_status}"
    no_match = _NO_SPONSORSHIP_RX.search(body)
    if no_match:
        if requires is True:
            return _rule(
                "sponsorship",
                RuleStatus.FAIL,
                profile_fact=fact,
                evidence=_excerpt(body, no_match),
            )
        if requires is False:
            return _rule(
                "sponsorship",
                RuleStatus.PASS,
                profile_fact=fact,
                evidence=_excerpt(body, no_match),
            )
        return _rule(
            "sponsorship",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=_excerpt(body, no_match),
        )
    offer_match = _SPONSORSHIP_OFFERED_RX.search(body)
    if offer_match:
        return _rule(
            "sponsorship",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence=_excerpt(body, offer_match),
        )
    if requires is True:
        return _rule(
            "sponsorship",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence="posting does not state whether visa sponsorship is available",
        )
    if requires is False:
        return _rule(
            "sponsorship",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence="no sponsorship restriction stated; profile does not require sponsorship",
        )
    return _rule(
        "sponsorship",
        RuleStatus.NEEDS_REVIEW,
        profile_fact=fact,
        evidence="profile requires_sponsorship not recorded",
    )


def _check_clearance(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    body = f"{job.title}\n{job.description or ''}"
    for match in _CLEARANCE_RX.finditer(body):
        if _preferred_near(body, match):
            continue
        return _rule(
            "clearance_licenses",
            RuleStatus.NEEDS_REVIEW,
            profile_fact="profile records no mandatory clearance/license/certification data",
            evidence=_excerpt(body, match),
        )
    return _rule(
        "clearance_licenses",
        RuleStatus.PASS,
        profile_fact="profile records no mandatory clearance/license/certification data",
        evidence="no mandatory security clearance, license or certification stated",
    )


def _check_language(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    body = f"{job.title}\n{job.description or ''}"
    required: list[str] = []
    evidence_match: re.Match[str] | None = None
    for pattern in _LANGUAGE_REQ_PATTERNS:
        for match in pattern.finditer(body):
            if _preferred_near(body, match):
                continue
            lang = _normalize_language(match.group("lang"))
            if lang and lang not in required:
                required.append(lang)
            if evidence_match is None:
                evidence_match = match
    profile_langs = _profile_languages(profile)
    fact = (
        "profile languages: " + ", ".join(profile_langs)
        if profile_langs
        else "profile languages not recorded"
    )
    if not required:
        return _rule(
            "mandatory_language",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence="no mandatory language requirement stated",
        )
    missing = [lang for lang in required if lang not in profile_langs]
    if not profile_langs:
        return _rule(
            "mandatory_language",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=_excerpt(body, evidence_match),
        )
    if missing:
        return _rule(
            "mandatory_language",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=_excerpt(body, evidence_match),
        )
    return _rule(
        "mandatory_language",
        RuleStatus.PASS,
        profile_fact=fact,
        evidence=_excerpt(body, evidence_match),
    )


def _check_location(job: JobOpening, profile: CandidateProfile) -> dict[str, Any]:
    facts = _job_facts(job)
    targets = _profile_target_countries(profile)
    authorized = _profile_authorized_countries(profile)
    allowed_countries = set(targets) | set(authorized)
    modes = _profile_work_modes(profile)
    relocation = profile.relocation_allowed
    fact_parts = []
    if targets:
        fact_parts.append("target countries: " + ", ".join(targets))
    if modes:
        fact_parts.append("work modes: " + ", ".join(modes))
    fact_parts.append(f"relocation_allowed={relocation}")
    fact = "; ".join(fact_parts)
    workplace = facts.get("workplace")
    country = facts.get("country")
    location = facts.get("location") or "location not stated"

    if facts.get("remote"):
        remote_country = facts.get("remote_country")
        if remote_country in (None, "worldwide"):
            if remote_country == "worldwide" or "worldwide" in location.lower():
                if modes and "remote" not in modes:
                    return _rule(
                        "location_work_mode",
                        RuleStatus.NEEDS_REVIEW,
                        profile_fact=fact,
                        evidence=f"posting is remote; profile work modes: {', '.join(modes)}",
                    )
                return _rule(
                    "location_work_mode",
                    RuleStatus.PASS,
                    profile_fact=fact,
                    evidence="worldwide remote role (no country restriction stated)",
                )
            return _rule(
                "location_work_mode",
                RuleStatus.NEEDS_REVIEW,
                profile_fact=fact,
                evidence=f"remote role but location eligibility unclear: {location}",
            )
        if remote_country in allowed_countries:
            if modes and "remote" not in modes:
                return _rule(
                    "location_work_mode",
                    RuleStatus.NEEDS_REVIEW,
                    profile_fact=fact,
                    evidence=f"posting is remote; profile work modes: {', '.join(modes)}",
                )
            return _rule(
                "location_work_mode",
                RuleStatus.PASS,
                profile_fact=fact,
                evidence=f"remote role restricted to {remote_country}; profile is eligible",
            )
        return _rule(
            "location_work_mode",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=f"remote role restricted to {remote_country}; profile authorization unclear",
        )

    if not country and not facts.get("city"):
        return _rule(
            "location_work_mode",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence="posting location not stated",
        )
    in_allowed = bool(country and country in allowed_countries)
    if not in_allowed and not allowed_countries:
        return _rule(
            "location_work_mode",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=(
                f"location '{location}'; profile target countries and authorization not recorded"
            ),
        )
    if in_allowed:
        if workplace and modes and workplace not in modes:
            return _rule(
                "location_work_mode",
                RuleStatus.NEEDS_REVIEW,
                profile_fact=fact,
                evidence=f"{workplace} role in {location}; profile work modes: {', '.join(modes)}",
            )
        return _rule(
            "location_work_mode",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence=f"{workplace or 'role'} in target location: {location}",
        )
    # Onsite/hybrid outside target countries.
    if workplace == "remote":
        return _rule(
            "location_work_mode",
            RuleStatus.NEEDS_REVIEW,
            profile_fact=fact,
            evidence=f"remote role in {location}; eligibility unclear",
        )
    if relocation is True:
        return _rule(
            "location_work_mode",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence=f"{workplace or 'onsite'} role in {location}; profile allows relocation",
        )
    if relocation is False:
        return _rule(
            "location_work_mode",
            RuleStatus.FAIL,
            profile_fact=fact,
            evidence=(
                f"{workplace or 'onsite'} role in {location}; profile does not allow relocation"
            ),
        )
    return _rule(
        "location_work_mode",
        RuleStatus.NEEDS_REVIEW,
        profile_fact=fact,
        evidence=f"{workplace or 'onsite'} role in {location}; relocation not recorded",
    )


def _check_authorization_recorded(profile: CandidateProfile) -> dict[str, Any]:
    authorized = _profile_authorized_countries(profile)
    if authorized:
        return _rule(
            "authorization_recorded",
            RuleStatus.PASS,
            profile_fact="profile work authorization: " + ", ".join(authorized),
            evidence="profile work authorization recorded",
        )
    return _rule(
        "authorization_recorded",
        RuleStatus.NEEDS_REVIEW,
        profile_fact="profile work authorization facts are not recorded",
        evidence="profile work_authorization_countries is unset",
    )


def _check_already_applied(
    db: Session | None, job: JobOpening, profile: CandidateProfile, now: datetime
) -> dict[str, Any]:
    fact = f"checked for prior applications by profile {profile.name}"
    if db is None:
        return _rule(
            "not_already_applied",
            RuleStatus.PASS,
            profile_fact=fact,
            evidence="no prior application found",
        )
    applied_rows = db.execute(
        select(JobApplication, JobOpening)
        .join(JobOpening, JobOpening.id == JobApplication.job_id)
        .where(JobApplication.status.in_(_APPLIED_STATUSES))
        .where((JobApplication.profile_id == profile.id) | (JobApplication.profile_id.is_(None)))
    ).all()
    for application, applied_job in applied_rows:
        if applied_job.id == job.id:
            return _rule(
                "not_already_applied",
                RuleStatus.FAIL,
                profile_fact=fact,
                evidence=(
                    f"existing application {application.id} has status '{application.status}'"
                ),
            )
    window_start = now - timedelta(days=REPOST_WINDOW_DAYS)
    from app.services.job_lifecycle import job_fingerprint

    current_fp = job.fingerprint or job_fingerprint(job)
    repost_source = job.repost_of_id
    for application, applied_job in applied_rows:
        applied_at = _aware(application.applied_at or application.created_at)
        if applied_at is not None and applied_at < window_start:
            continue
        if repost_source and applied_job.id == repost_source:
            return _rule(
                "not_already_applied",
                RuleStatus.FAIL,
                profile_fact=fact,
                evidence=(
                    f"posting is a repost of applied job '{applied_job.title}' "
                    f"(application {application.id})"
                ),
            )
        applied_fp = applied_job.fingerprint or job_fingerprint(applied_job)
        if current_fp and applied_fp and current_fp == applied_fp and applied_job.id != job.id:
            return _rule(
                "not_already_applied",
                RuleStatus.FAIL,
                profile_fact=fact,
                evidence=(
                    f"same role fingerprint as applied job '{applied_job.title}' "
                    f"within {REPOST_WINDOW_DAYS} days (application {application.id})"
                ),
            )
    return _rule(
        "not_already_applied",
        RuleStatus.PASS,
        profile_fact=fact,
        evidence="no prior application for this job or role fingerprint",
    )


def _check_policy_signals(job: JobOpening) -> dict[str, Any]:
    body = f"{job.title}\n{job.description or ''}"
    for pattern in _SUSPICIOUS_PATTERNS:
        match = pattern.search(body)
        if match:
            return _rule(
                "policy_signals",
                RuleStatus.NEEDS_REVIEW,
                profile_fact="human review required for suspicious or discriminatory signals",
                evidence=_excerpt(body, match),
            )
    return _rule(
        "policy_signals",
        RuleStatus.PASS,
        profile_fact="no suspicious or discriminatory signals required review",
        evidence="no suspicious or discriminatory signals detected",
    )


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


@dataclass
class QualificationOutcome:
    score: float
    explanation: dict[str, Any]
    eligibility_status: str
    eligibility_reasons: list[dict[str, Any]]
    skip_reason: str | None
    passed_threshold: bool
    threshold: float
    hard_blockers: list[str] = field(default_factory=list)
    description_insufficient: bool = False


def evaluate_eligibility(
    db: Session | None,
    job: JobOpening,
    profile: CandidateProfile,
    *,
    now: datetime | None = None,
    freshness_days: int = FRESHNESS_DAYS,
) -> dict[str, Any]:
    now = _aware(now) or datetime.now(UTC)
    rules = [
        _check_posting_open(job, now, freshness_days=freshness_days),
        _check_work_authorization(job, profile),
        _check_sponsorship(job, profile),
        _check_clearance(job, profile),
        _check_language(job, profile),
        _check_location(job, profile),
        _check_authorization_recorded(profile),
        _check_already_applied(db, job, profile, now),
        _check_policy_signals(job),
    ]
    statuses = [rule["status"] for rule in rules]
    if RuleStatus.FAIL.value in statuses:
        status = EligibilityStatus.INELIGIBLE.value
    elif RuleStatus.NEEDS_REVIEW.value in statuses:
        status = EligibilityStatus.NEEDS_REVIEW.value
    else:
        status = EligibilityStatus.ELIGIBLE.value
    return {"status": status, "rules": rules}


def score_components(
    job: JobOpening,
    profile: CandidateProfile,
    *,
    cvs: list[CandidateCV] | None = None,
    insufficient: bool = False,
) -> tuple[float, dict[str, Any]]:
    cvs = cvs or []
    components = {
        "skills": _skills_component(job, profile, cvs, insufficient=insufficient),
        "experience": _experience_component(job, profile),
        "seniority": _seniority_component(job, profile),
        "role_relevance": _role_relevance_component(job, profile),
        "location": _location_component(job, profile),
        "compensation": _compensation_component(job, profile),
    }
    total_weight = sum(
        COMPONENT_WEIGHTS[name]
        for name, component in components.items()
        if component.get("applicable") and component.get("score") is not None
    )
    weighted_total = 0.0
    output: dict[str, Any] = {}
    for name, component in components.items():
        entry = dict(component)
        if not entry.get("applicable") or entry.get("score") is None:
            entry["applicable"] = False
            entry["score"] = None
            output[name] = entry
            continue
        weight = COMPONENT_WEIGHTS[name]
        share = weight / total_weight if total_weight else 0.0
        contribution = float(entry["score"]) * share * 100.0
        weighted_total += contribution
        entry["weight"] = weight
        entry["applicable"] = True
        entry["contribution"] = round(contribution, 2)
        output[name] = entry
    score = round(_clamp(weighted_total / 100.0) * 100.0, 1)
    return score, output


def qualify_job(
    db: Session | None,
    job: JobOpening,
    profile: CandidateProfile,
    *,
    cvs: list[CandidateCV] | None = None,
    threshold: float = 60.0,
    now: datetime | None = None,
    hard_blockers: list[str] | None = None,
) -> QualificationOutcome:
    now = _aware(now) or datetime.now(UTC)
    cvs = cvs or []
    from app.services.job_matching import _disqualifiers, recommend_cv

    company = db.get(Company, job.company_id) if db is not None and job.company_id else None
    blockers = (
        list(hard_blockers)
        if hard_blockers is not None
        else (_disqualifiers(db, job, profile, company, now=now) if db is not None else [])
    )
    description_text = (job.description or "").strip()
    description_chars = len(description_text)
    insufficient = description_chars < DESCRIPTION_INSUFFICIENT_CHARS
    eligibility = evaluate_eligibility(db, job, profile, now=now)
    score, components = score_components(job, profile, cvs=cvs, insufficient=insufficient)
    explanation: dict[str, Any] = {
        "version": QUALIFICATION_VERSION,
        "score": score,
        "threshold": float(threshold),
        "eligibility": eligibility,
        "components": components,
        "hard_blockers": blockers,
        "skip_reason": None,
        "recommended_cv_id": None,
        "description_quality": {
            "chars": description_chars,
            "insufficient": insufficient,
        },
    }
    eligibility_status = eligibility["status"]
    passed = (
        not blockers
        and eligibility_status != EligibilityStatus.INELIGIBLE.value
        and score >= float(threshold)
    )
    skip_reason: str | None = None
    if blockers:
        skip_reason = "hard_blocker: " + "; ".join(blockers)
    elif eligibility_status == EligibilityStatus.INELIGIBLE.value:
        failed = [rule for rule in eligibility["rules"] if rule["status"] == RuleStatus.FAIL.value]
        summary = "; ".join(f"{rule['rule']} ({rule['evidence']})" for rule in failed)
        skip_reason = "ineligible: " + summary
    elif score < float(threshold):
        skip_reason = f"below_threshold: score {score:.1f} < threshold {float(threshold):.1f}"
    explanation["skip_reason"] = skip_reason

    # Recommended CV is deterministic and already computed by the matcher.
    from app.services.job_matching import _job_skill_list, _profile_skills

    job_skills = _job_skill_list(job.skills, job.title, job.description)
    _, profile_keys = _profile_skills(profile, cvs)
    cv, _cv_details = recommend_cv(job, profile, cvs, job_skills, profile_keys)
    explanation["recommended_cv_id"] = str(cv.id) if cv is not None else None

    return QualificationOutcome(
        score=score,
        explanation=explanation,
        eligibility_status=eligibility_status,
        eligibility_reasons=list(eligibility["rules"]),
        skip_reason=skip_reason,
        passed_threshold=passed,
        threshold=float(threshold),
        hard_blockers=blockers,
        description_insufficient=insufficient,
    )


def qualification_summary(explanation: dict[str, Any] | None) -> dict[str, Any]:
    """Compact read-only view for list payloads."""
    explanation = explanation or {}
    eligibility = explanation.get("eligibility") or {}
    return {
        "version": explanation.get("version"),
        "score": explanation.get("score"),
        "threshold": explanation.get("threshold"),
        "eligibility_status": eligibility.get("status"),
        "skip_reason": explanation.get("skip_reason"),
        "hard_blockers": explanation.get("hard_blockers") or [],
        "description_quality": explanation.get("description_quality"),
    }


def profile_needs_review_rules(explanation: dict[str, Any] | None) -> list[str]:
    eligibility = (explanation or {}).get("eligibility") or {}
    return [
        rule["rule"]
        for rule in eligibility.get("rules") or []
        if rule.get("status") == RuleStatus.NEEDS_REVIEW.value
    ]


__all__ = [
    "COMPONENT_WEIGHTS",
    "DESCRIPTION_INSUFFICIENT_CHARS",
    "ELIGIBILITY_RULES",
    "QUALIFICATION_VERSION",
    "QualificationOutcome",
    "canonical_country",
    "classify_role_family",
    "evaluate_eligibility",
    "is_non_software_title",
    "job_facts",
    "profile_needs_review_rules",
    "qualification_summary",
    "qualify_job",
    "score_components",
]


def job_facts(job: JobOpening) -> dict[str, Any]:
    return _job_facts(job)
