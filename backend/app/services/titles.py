"""Title taxonomy: department, seniority and hiring-influence classification.

Deterministic and configurable. Patterns are checked in priority order so that
"QA Engineering Manager" lands in Quality Assurance rather than Engineering and
"Head of Talent Acquisition" lands in HR rather than a generic leadership bucket.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.enums import Department, Seniority
from app.services.normalize import strip_diacritics


@dataclass(frozen=True)
class TitleMatch:
    department: Department
    seniority: Seniority
    pattern: str
    is_people_manager: bool


# Ordered rules: first match wins. Each entry is (department, regex).
_RULES: list[tuple[Department, str]] = [
    # --- Quality assurance (before engineering so "QA Engineering Manager"
    #     lands in QA, not Engineering) ------------------------------------
    (
        Department.QUALITY_ASSURANCE,
        r"\b(quality assurance|quality engineering|quality|qa|qe|sdet|"
        r"test automation|automation qa|testing)\b",
    ),
    # --- Non-software engineering ----------------------------------------
    # Facilities/plant/maintenance roles are engineering only in the building
    # sense; they are not software engineering and should not match an
    # engineering-leadership campaign.
    (
        Department.OTHER,
        r"\b(facilities|facility|plant|hvac|civil|mechanical|electrical|"
        r"building services|field service)\b"
        r"|\b(?:maintenance|facility|facilities|plant)\s+"
        r"(?:manager|engineer|engineering|technician|supervisor|director|head)\b"
        r"|\b(?:manager|director|head|supervisor|technician)\s+"
        r"(?:of\s+)?(?:maintenance|facilities|plant)\b",
    ),
    # --- Integration ------------------------------------------------------
    (
        Department.INTEGRATION,
        r"\b(integration|integrations|api platform|api|implementation|"
        r"solutions engineering|technical implementation)\b",
    ),
    # --- HR / talent ------------------------------------------------------
    (
        Department.HUMAN_RESOURCES,
        r"\b(talent acquisition|recruit|recruiter|recruitment|recruiting|talent partner|"
        r"people partner|hr business partner|hrbp|human resources|people operations|"
        r"talent management|hr)\b",
    ),
    # --- Engineering ------------------------------------------------------
    (
        Department.ENGINEERING,
        r"\b(cto|chief technology officer|chief technical officer|chief engineering officer)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(vp|vice president).{0,20}(engineering|technology|software|platform|development)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(director|dir)\.?.{0,20}(engineering|technology|software|platform|development)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(head of).{0,20}(engineering|technology|software|platform|development)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(engineering manager|software engineering manager|development manager|"
        r"technical manager|manager.{0,20}engineering)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(technical director|technical lead|tech lead|lead engineer|"
        r"principal engineer|staff engineer|architect)\b",
    ),
    (
        Department.ENGINEERING,
        r"\b(engineer|developer|sre|devops|programmer|data scientist|ml engineer|software)\b",
    ),
]

# Seniority keywords. Checked independently of department; the most senior
# signal in the title wins.
_SENIORITY_RULES: list[tuple[str, Seniority]] = [
    (r"\b(chief|cto|cio|ciso|coo|ceo|founder|co-founder|managing director)\b", Seniority.C_LEVEL),
    (r"\b(vp|vice president|svp|evp)\b", Seniority.VP),
    (r"\b(director)\b", Seniority.DIRECTOR),
    (r"\b(head of|head)\b", Seniority.HEAD),
    (r"\b(manager|mgr)\b", Seniority.MANAGER),
    (r"\b(lead|principal|staff)\b", Seniority.LEAD),
    (r"\b(senior|sr)\b", Seniority.SENIOR_IC),
]

# Default when no seniority keyword is present.
_DEPT_DEFAULT: dict[Department, Seniority] = {
    Department.ENGINEERING: Seniority.SENIOR_IC,
    Department.QUALITY_ASSURANCE: Seniority.IC,
    Department.INTEGRATION: Seniority.SENIOR_IC,
    Department.HUMAN_RESOURCES: Seniority.IC,
    Department.OTHER: Seniority.UNKNOWN,
}

_PEOPLE_MANAGER = re.compile(
    r"\b(manager|head|director|vp|vice president|chief|cto|lead|supervisor)\b", re.I
)

_DEPT_KEYWORDS: list[tuple[Department, re.Pattern[str]]] = [
    (Department.QUALITY_ASSURANCE, re.compile(r"\b(qa|quality|testing|test|sdet)\b", re.I)),
    (
        Department.INTEGRATION,
        re.compile(r"\b(integration|integrations|api|implementation|solution engineering)\b", re.I),
    ),
    (
        Department.HUMAN_RESOURCES,
        re.compile(
            r"\b(hr|hrbp|human resources|talent|recruit|recruiting|recruitment|"
            r"people|staffing|hiring)\b",
            re.I,
        ),
    ),
    (
        Department.ENGINEERING,
        re.compile(
            r"\b(engineer|engineering|software|developer|development|platform|infrastructure|"
            r"technical|technology|architect|devops|sre|data|ml|ai)\b",
            re.I,
        ),
    ),
]

# Extra normalisations applied before matching.
_ABBREVIATIONS = [
    (r"\bsr\.?\b", "senior"),
    (r"\bjr\.?\b", "junior"),
    (r"\bmgr\b", "manager"),
    (r"\beng\.?\b", "engineer"),
    (r"\bdev\b", "developer"),
    (r"\bq\.?a\.?\b", "qa"),
    (r"\bt/a\b", "talent acquisition"),
    (r"\bh/r\b", "hr"),
    (r"&", " and "),
]


def normalize_title(title: str) -> str:
    text = strip_diacritics(title or "").lower().replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\([^)]*\)", " ", text)  # drop parentheticals e.g. "(Remote)"
    text = re.sub(r"[|•·,;:/]+", " ", text)
    text = re.sub(r"\s+-\s+", " ", text)  # "QA - Lead" is two words, not a hyphenated one
    # "Business development" and "sales development" are go-to-market roles, not
    # software engineering. Collapsing the phrase stops "development" from
    # classifying a BD manager as an engineer.
    text = re.sub(r"\b(business|sales)\s+development\b", r"\1", text)
    for pattern, replacement in _ABBREVIATIONS:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def classify_title(title: str) -> TitleMatch:
    text = normalize_title(title)
    if not text:
        return TitleMatch(Department.OTHER, Seniority.UNKNOWN, "empty", False)

    for department, pattern in _RULES:
        if re.search(pattern, text):
            seniority = _seniority_only(text)
            if seniority == Seniority.UNKNOWN:
                seniority = _DEPT_DEFAULT[department]
            return TitleMatch(department, seniority, pattern, bool(_PEOPLE_MANAGER.search(text)))

    for department, rx in _DEPT_KEYWORDS:
        if rx.search(text):
            return TitleMatch(
                department,
                (
                    _seniority_only(text)
                    if _seniority_only(text) != Seniority.UNKNOWN
                    else _DEPT_DEFAULT[department]
                ),
                "keyword",
                bool(_PEOPLE_MANAGER.search(text)),
            )

    return TitleMatch(
        Department.OTHER,
        _seniority_only(text) or Seniority.UNKNOWN,
        "none",
        bool(_PEOPLE_MANAGER.search(text)),
    )


def _seniority_only(text: str) -> Seniority:
    for pattern, seniority in _SENIORITY_RULES:
        if re.search(pattern, text):
            return seniority
    return Seniority.UNKNOWN


# --- taxonomy used for matching campaign target titles --------------------

TITLE_SYNONYMS: dict[str, list[str]] = {
    "cto": ["chief technology officer", "chief technical officer", "cto"],
    "vp of engineering": ["vp engineering", "vice president engineering", "vp of engineering"],
    "director of engineering": [
        "director of engineering",
        "engineering director",
        "director engineering",
    ],
    "head of engineering": ["head of engineering", "head engineering"],
    "engineering manager": [
        "engineering manager",
        "software engineering manager",
        "development manager",
    ],
    "technical lead": ["technical lead", "tech lead", "lead engineer"],
    "head of qa": ["head of qa", "head of quality", "head of quality assurance"],
    "qa manager": ["qa manager", "quality assurance manager", "quality manager"],
    "test manager": ["test manager", "testing manager"],
    "qa lead": ["qa lead", "lead qa engineer", "quality assurance lead", "test lead"],
    "qa engineer": [
        "qa engineer",
        "quality engineer",
        "quality assurance engineer",
        "qa integration engineer",
        "qa automation engineer",
        "test automation engineer",
    ],
    "qa automation engineer": [
        "qa automation engineer",
        "test automation engineer",
        "automation qa engineer",
        "qa integration engineer",
    ],
    "sdet": [
        "sdet",
        "software development engineer in test",
        "software development engineer in testing",
        "test automation engineer",
    ],
    "integration engineer": [
        "integration engineer",
        "api integration engineer",
        "integration developer",
        "technical integration engineer",
    ],
    "api integration engineer": [
        "api integration engineer",
        "integration engineer",
        "api engineer",
    ],
    "api engineer": ["api engineer", "api platform engineer", "api integration engineer"],
    "ai qa engineer": [
        "ai qa engineer",
        "ai qa",
        "ai quality engineer",
        "ai test engineer",
        "model validation engineer",
        "llm evaluation engineer",
        "ai model validation engineer",
    ],
    "model validation engineer": [
        "model validation engineer",
        "ai qa engineer",
        "ai model validation engineer",
        "llm evaluation engineer",
    ],
    "test automation engineer": [
        "test automation engineer",
        "qa automation engineer",
        "automation qa engineer",
        "sdet",
    ],
    "software development engineer in test": [
        "software development engineer in test",
        "sdet",
        "test automation engineer",
    ],
    "test automation manager": ["test automation manager", "automation qa manager"],
    "director of quality engineering": [
        "director of quality engineering",
        "director quality engineering",
    ],
    "head of integration": ["head of integration", "head of integrations"],
    "integration manager": ["integration manager", "integrations manager"],
    "integration lead": ["integration lead", "integrations lead"],
    "api manager": ["api manager", "api platform manager"],
    "implementation manager": ["implementation manager", "technical implementation manager"],
    "solutions engineering manager": [
        "solutions engineering manager",
        "solutions engineering lead",
    ],
    "hr manager": ["hr manager", "human resources manager"],
    "head of hr": ["head of hr", "head of human resources", "hr director"],
    "talent acquisition manager": ["talent acquisition manager", "recruitment manager"],
    "talent acquisition specialist": [
        "talent acquisition specialist",
        "talent acquisition partner",
    ],
    "technical recruiter": ["technical recruiter", "engineering recruiter", "tech recruiter"],
    "engineering recruiter": ["engineering recruiter", "technical recruiter"],
    "recruitment manager": ["recruitment manager", "recruiting manager"],
    "hr business partner": ["hr business partner", "people partner", "hrbp"],
}

DEFAULT_TARGET_TITLES = [
    "CTO",
    "VP of Engineering",
    "Director of Engineering",
    "Head of Engineering",
    "Engineering Manager",
    "Technical Lead",
    "Head of QA",
    "QA Manager",
    "Test Manager",
    "QA Lead",
    "Head of Integration",
    "Integration Manager",
    "API Manager",
    "Implementation Manager",
    "HR Manager",
    "Head of HR",
    "Talent Acquisition Manager",
    "Technical Recruiter",
    "HR Business Partner",
]

# Departments that count as "direct hiring manager" territory for the job-hunt
# persona: engineering leadership + the adjacent functions.
TARGET_DEPARTMENTS = {
    Department.ENGINEERING,
    Department.QUALITY_ASSURANCE,
    Department.INTEGRATION,
    Department.HUMAN_RESOURCES,
}


_MATCH_ALIASES: dict[str, tuple[str, ...]] = {
    "qa": ("qa", "quality", "testing", "test", "sdet"),
    "ai": ("ai", "artificial intelligence", "ml", "machine learning", "llm"),
    "engineering": (
        "engineering",
        "software",
        "development",
        "platform",
        "technology",
        "technical",
    ),
    "engineering manager": (
        "engineering manager",
        "software engineering manager",
        "development manager",
    ),
    "hr": ("hr", "human resources", "people", "talent"),
    "recruiter": ("recruiter", "recruitment", "talent acquisition", "talent partner"),
    "recruitment": ("recruitment", "recruiting", "talent acquisition"),
    "lead": ("lead", "leader", "leading", "head"),
    "head": ("head", "leader", "lead", "director"),
    "director": ("director", "head", "vp", "vice president"),
    "vp": ("vp", "vice president"),
    "cto": ("cto", "chief technology officer", "chief technical officer"),
    "integration": ("integration", "integrations", "api", "implementation"),
}


def _contains_phrase(phrase: str, text: str) -> bool:
    """Whole-word/phrase containment. ``qa`` must not match ``qatar``."""
    if not phrase:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None


def matches_target_title(title: str, target_titles: list[str] | None) -> bool:
    """Deterministic match against campaign target titles.

    Every meaningful token of the target must appear in the title, allowing a
    small synonym set (qa/quality/testing, engineering/software/...). Matching
    is phrase-aware, so the token ``qa`` does not match ``Qatar``. This is
    stricter than a single-token substring check, which used to attach people
    whose only overlap was the word "lead".
    """
    if not title:
        return False
    current = normalize_title(title)
    title_department = classify_title(title).department
    targets = target_titles or DEFAULT_TARGET_TITLES
    for target in targets:
        # A title in an unrelated department ("Engineering and Maintenance
        # Manager", "Head of Marketing") is not a target even when its words
        # overlap a target phrase. Custom targets outside the built-in
        # departments (e.g. "Head of Product") still match their own department.
        if (
            title_department not in TARGET_DEPARTMENTS
            and title_department != classify_title(target).department
        ):
            continue
        key = normalize_title(target)
        variants = TITLE_SYNONYMS.get(target.strip().lower(), [key])
        for variant in variants:
            if _contains_phrase(normalize_title(variant), current):
                return True
        tokens = [t for t in key.split() if len(t) >= 2]
        if not tokens:
            continue
        matched = True
        for token in tokens:
            options = _MATCH_ALIASES.get(token, (token,))
            if not any(_contains_phrase(option, current) for option in options):
                matched = False
                break
        if matched:
            return True
    return False
