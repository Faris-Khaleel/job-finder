# ruff: noqa: E501
"""Human-friendly catalog of common application details and questions.

The answer bank is the source of truth (encrypted for sensitive answers,
approved-only for agent use). This module adds labels, sections, input types
and option lists so a person can fill common details in the dashboard once
instead of answering the same questions on every application form.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AnswerBankEntry,
    ApplicationPackage,
    CandidateProfile,
    Company,
    JobApplication,
    JobOpening,
)
from app.services.answer_bank import (
    answer_payload,
    entry_value,
    list_answers,
    match_answer,
    normalize_key,
    upsert_answer,
)


@dataclass(frozen=True)
class ProfileField:
    key: str
    section: str
    label: str
    question: str
    input: str = "text"
    options: tuple[str, ...] = ()
    placeholder: str = ""
    help: str = ""
    sensitive: bool = False
    asked_in: tuple[str, ...] = ()
    important: bool = False


SECTIONS: tuple[dict[str, str], ...] = (
    {
        "id": "personal",
        "title": "Personal details",
        "description": "Identity details used on application forms. Sensitive values stay encrypted.",
    },
    {
        "id": "contact",
        "title": "Contact & address",
        "description": "How employers reach you and the address details forms ask for.",
    },
    {
        "id": "eligibility",
        "title": "Eligibility & availability",
        "description": "Right-to-work, sponsorship, notice period and location preferences.",
    },
    {
        "id": "compensation",
        "title": "Compensation",
        "description": "Current salary and the expectations you authorise the agent to quote.",
    },
    {
        "id": "education",
        "title": "Education",
        "description": "Degree details forms ask for on almost every application.",
    },
    {
        "id": "experience",
        "title": "Experience & job-specific questions",
        "description": "Reusable experience answers and questions currently blocking queued applications.",
    },
    {
        "id": "declarations",
        "title": "Voluntary declarations",
        "description": "Equal-opportunity and background questions. Optional unless a form requires them.",
    },
    {
        "id": "preferences",
        "title": "Preferences",
        "description": "Small preferences employers ask about on forms.",
    },
)

FIELDS: tuple[ProfileField, ...] = (
    # --- personal ---------------------------------------------------------
    ProfileField(
        key="title",
        section="personal",
        label="Title / salutation",
        question="Title / salutation",
        input="select",
        options=("Mr.", "Ms.", "Mrs.", "Dr."),
        placeholder="Select title",
    ),
    ProfileField(
        key="full_name",
        section="personal",
        label="Full name",
        question="Full name",
        input="text",
        placeholder="First and last name",
        important=True,
    ),
    ProfileField(
        key="date_of_birth",
        section="personal",
        label="Date of birth",
        question="Date of Birth",
        input="date",
        sensitive=True,
        help="Encrypted. Forms that ask for date of birth use the saved value.",
    ),
    ProfileField(
        key="nationality",
        section="personal",
        label="Nationality / citizenship",
        question="Nationality / citizenship",
        input="text",
        sensitive=True,
        help="Encrypted. Type a new value only to replace the saved answer.",
    ),
    ProfileField(
        key="gender",
        section="personal",
        label="Gender",
        question="Gender",
        input="select",
        options=("Male", "Female", "Prefer not to answer"),
        sensitive=True,
        help="Voluntary. Encrypted if you choose to store it.",
    ),
    # --- contact ----------------------------------------------------------
    ProfileField(
        key="email",
        section="contact",
        label="Email address",
        question="Email address",
        input="email",
        placeholder="you@example.com",
        important=True,
    ),
    ProfileField(
        key="phone",
        section="contact",
        label="Phone number",
        question="Phone number",
        input="tel",
        placeholder="+971 50 000 0000",
        important=True,
    ),
    ProfileField(
        key="has_alternate_phone",
        section="contact",
        label="Alternate phone number available?",
        question="Do you have an alternate phone number?",
        input="yes_no",
    ),
    ProfileField(
        key="address_line1",
        section="contact",
        label="Address line 1",
        question="Address line 1",
        input="text",
        sensitive=True,
        help="Encrypted. Used for address fields on application forms.",
    ),
    ProfileField(
        key="city",
        section="contact",
        label="City",
        question="City",
        input="text",
        asked_in=(),
    ),
    ProfileField(
        key="country",
        section="contact",
        label="Country",
        question="Country",
        input="text",
    ),
    ProfileField(
        key="postal_code",
        section="contact",
        label="Postal / ZIP code",
        question="Postal / ZIP code",
        input="text",
        sensitive=True,
        help="Encrypted. Some forms require a postal code even when none is used.",
    ),
    ProfileField(
        key="linkedin_url",
        section="contact",
        label="LinkedIn profile URL",
        question="LinkedIn profile URL",
        input="url",
        placeholder="https://linkedin.com/in/...",
    ),
    ProfileField(
        key="portfolio_url",
        section="contact",
        label="Portfolio, website or GitHub",
        question="Portfolio, personal website or GitHub URL",
        input="text",
        placeholder="https://...",
    ),
    # --- eligibility ------------------------------------------------------
    ProfileField(
        key="work_authorization",
        section="eligibility",
        label="Work authorization",
        question="Are you authorized to work in the role country?",
        input="textarea",
        sensitive=True,
        important=True,
        help="Encrypted. Example: right-to-work status / visa you hold. Type a new value only to replace it.",
    ),
    ProfileField(
        key="requires_sponsorship",
        section="eligibility",
        label="Requires visa sponsorship?",
        question="Will you now or in the future require visa sponsorship?",
        input="yes_no",
        sensitive=True,
        important=True,
        help="Encrypted. Keep this truthful on every form.",
    ),
    ProfileField(
        key="notice_period",
        section="eligibility",
        label="Notice period / earliest start",
        question="Notice period or earliest start date",
        input="select",
        options=(
            "Immediate (0 days)",
            "2 weeks",
            "1 month",
            "2 months",
            "3 months",
        ),
        important=True,
        help="Your saved answer says Immediate (0 days). Confirm this if a portal only offers 2 weeks or longer.",
    ),
    ProfileField(
        key="relocation",
        section="eligibility",
        label="Willing to relocate?",
        question="Are you willing to relocate?",
        input="yes_no",
    ),
    ProfileField(
        key="based_in_dubai_or_relocate",
        section="eligibility",
        label="Based in Dubai or able to relocate there?",
        question="Are you currently based in Dubai or able to relocate there for this opportunity?",
        input="yes_no",
    ),
    ProfileField(
        key="languages",
        section="eligibility",
        label="Languages",
        question="Languages",
        input="text",
        placeholder="English, Arabic",
        help="Comma-separated.",
    ),
    # --- compensation -----------------------------------------------------
    ProfileField(
        key="current_salary_aed_monthly",
        section="compensation",
        label="Current salary (monthly)",
        question="What is your current salary (monthly, AED)?",
        input="text",
        placeholder="AED 16,000 per month",
    ),
    ProfileField(
        key="expected_salary_aed_monthly",
        section="compensation",
        label="Expected salary (monthly)",
        question="What is your expected salary in AED per month?",
        input="text",
        placeholder="AED 20,000 per month",
        sensitive=True,
        important=True,
        help="Encrypted. Enter a new value only to replace the saved encrypted answer.",
    ),
    ProfileField(
        key="salary_expectation",
        section="compensation",
        label="Salary expectation (range / wording)",
        question="Salary expectation",
        input="text",
        placeholder="AED 15,000–25,000 per month",
        sensitive=True,
        help="Encrypted. Used when a form asks for a range or free-text expectation.",
    ),
    # --- education --------------------------------------------------------
    ProfileField(
        key="highest_education",
        section="education",
        label="Highest education qualification",
        question="Highest Education Qualification",
        input="select",
        options=("Bachelor's", "Master's", "PhD", "Diploma", "High School"),
        important=True,
    ),
    ProfileField(
        key="university",
        section="education",
        label="University / school name",
        question="University/School Name",
        input="text",
        placeholder="University of Jordan",
        important=True,
    ),
    ProfileField(
        key="major",
        section="education",
        label="Major / area of study",
        question="Major",
        input="text",
        placeholder="Computer Science",
        important=True,
    ),
    ProfileField(
        key="graduation_date",
        section="education",
        label="Education completion date",
        question="Education Completion Date",
        input="text",
        placeholder="2022-06",
        help="Month and year, e.g. 2022-06.",
    ),
    # --- experience -------------------------------------------------------
    ProfileField(
        key="current_job_title",
        section="experience",
        label="Current / latest job title",
        question="Job Title",
        input="text",
        placeholder="API Integration Engineer",
        important=True,
    ),
    ProfileField(
        key="current_employer",
        section="experience",
        label="Current / latest employer",
        question="Employer",
        input="text",
        placeholder="Shory",
        important=True,
    ),
    ProfileField(
        key="current_role_start",
        section="experience",
        label="Current role start date",
        question="Start Date",
        input="text",
        placeholder="2024-11",
        help="Month and year, e.g. 2024-11.",
    ),
    ProfileField(
        key="current_work_location",
        section="experience",
        label="Current work location",
        question="Current Work Location",
        input="text",
        placeholder="Dubai, United Arab Emirates",
    ),
    ProfileField(
        key="date_available",
        section="eligibility",
        label="Date available to start",
        question="Date Available",
        input="date",
        help="Leave blank if you prefer to answer with your notice period.",
    ),
    ProfileField(
        key="years_experience",
        section="experience",
        label="Years of experience",
        question="Years of experience",
        input="number",
        placeholder="4",
    ),
    ProfileField(
        key="qa_automation_share",
        section="experience",
        label="Share of QA work automated",
        question="In your current or most recent QA role, roughly how much of your testing work was automated rather than manual?",
        input="select",
        options=("Less than 25%", "25–50%", "50–75%", "More than 75%"),
    ),
    ProfileField(
        key="qa_automation_tools_extensive",
        section="experience",
        label="QA automation tools used extensively",
        question="Which of the following QA automation tools have you used extensively?",
        input="text",
        placeholder="Selenium, Postman, JMeter, Cypress",
        help="Comma-separated.",
    ),
    ProfileField(
        key="python_automated_tests_experience_1y",
        section="experience",
        label="1+ year writing automated tests in Python?",
        question="Do you have at least 1 year of professional experience writing automated tests in Python?",
        input="yes_no",
    ),
    ProfileField(
        key="automation_qa_python_experience_3y",
        section="experience",
        label="3+ years as Automation QA / Quality Engineer (Python)?",
        question="Do you have 3 or more years of experience as an Automation QA or Quality Engineer, writing tests mainly in Python?",
        input="yes_no",
    ),
    ProfileField(
        key="automation_framework_ci_quality_gate",
        section="experience",
        label="Built an automation framework + CI/CD quality gate?",
        question="Have you built a test automation framework from scratch, not only added tests to an existing one, and integrated it into a CI/CD pipeline as a quality gate?",
        input="yes_no",
    ),
    ProfileField(
        key="ai_in_testing_workflow",
        section="experience",
        label="Built AI into a testing workflow?",
        question="Have you built AI into a testing workflow, for example generating tests from specs, AI-driven browser automation with Playwright, or AI triage of CI failures?",
        input="yes_no",
    ),
    ProfileField(
        key="java_automation_years",
        section="experience",
        label="Hands-on test automation with Java (years)",
        question="How many years of hands-on test automation experience do you have using Java?",
        input="select",
        options=("0-3", "3-5", "5+"),
        asked_in=(
            "Emirates — Senior QA Engineer, Group Services (FP&A) (job 27209)",
        ),
        help="Pick the honest band for Java automation experience. The same band options appear on Emirates forms.",
    ),
    ProfileField(
        key="playwright_automation_years",
        section="experience",
        label="Hands-on Playwright UI automation (years)",
        question="How many years of hands-on UI automation experience do you have using Playwright?",
        input="select",
        options=("0-3", "3-5", "5+"),
        asked_in=(
            "Emirates — Senior QA Engineer, Group Services (FP&A) (job 27209)",
        ),
        help="Pick the honest band for Playwright UI automation experience.",
    ),
    ProfileField(
        key="fpna_domain_experience",
        section="experience",
        label="FP&A / EPM domain QA experience",
        question="Do you have direct QA experience testing Financial Planning & Analysis (FP&A) or Enterprise Performance Management (EPM) systems?",
        input="select",
        options=(
            "Yes – 3+ years direct FP&A/EPM testing",
            "General QA experience only (No FP&A domain experience)",
            "Yes – 1 to 2 years FP&A/EPM testing",
        ),
        asked_in=(
            "Emirates — Senior QA Engineer, Group Services (FP&A) (job 27209)",
        ),
        help="Pick the honest option; do not claim FP&A domain experience unless you have it.",
    ),
    ProfileField(
        key="ai_qa_task_breakdown",
        section="experience",
        label="AI tools used for QA tasks",
        question="Which of the following QA tasks have you used AI tools for?",
        input="multi_select",
        options=(
            "Test case and test data generation",
            "Writing or maintaining test automation scripts (e.g., GitHub Copilot, Testim, Mabl)",
            "Defect analysis, log parsing, or root-cause triage",
            "I have not used AI tools in my QA workflow yet",
        ),
        asked_in=(
            "Emirates — Senior QA Engineer, Group Services (FP&A) (job 27209)",
        ),
        help="Select all that apply. The last option is exclusive.",
    ),
    ProfileField(
        key="russian_proficiency",
        section="experience",
        label="Russian proficiency (spoken & written)",
        question="Do you have proficiency in both spoken and written Russian?",
        input="yes_no",
        asked_in=("Raw Ventures — QA Engineer, CTRM Platform",),
        help="Needed for Raw Ventures. Answer truthfully; Yes/No.",
    ),
    # --- declarations -----------------------------------------------------
    ProfileField(
        key="visa_or_work_permit_details",
        section="eligibility",
        label="Visa / work permit kind, start and expiry",
        question=(
            "If you are currently on a visa or work permit, please specify what kind, the "
            "start date and the expiration date (including any extensions). If not, type N/A."
        ),
        input="text",
        sensitive=True,
        placeholder="N/A or visa kind + dates",
        help="Encrypted if stored. Enter N/A if you are not currently on a visa or work permit.",
    ),
    ProfileField(
        key="permanent_resident_other_country",
        section="eligibility",
        label="Permanent resident in another country?",
        question=(
            "Since obtaining your most recent citizenship, did you afterwards become a "
            "permanent resident in any other country/region?"
        ),
        input="yes_no",
        help="This does not include temporary statuses such as student visas or time-limited work permits.",
    ),
    ProfileField(
        key="permanent_resident_country",
        section="eligibility",
        label="Country/region of permanent residency",
        question="In what country/region are you a permanent resident?",
        input="text",
        placeholder="United Arab Emirates",
    ),
    ProfileField(
        key="government_employee",
        section="declarations",
        label="Government employee (current or past 3 years)",
        question=(
            "Are you currently or, in the past three years, have you been a direct employee "
            "of any government entity?"
        ),
        input="select",
        options=(
            "No, I was NEVER a government employee.",
            "Yes, I am a FORMER government employee.",
            "Yes, I am a CURRENT government employee.",
        ),
    ),
    ProfileField(
        key="non_compete_agreement",
        section="declarations",
        label="Subject to a non-compete agreement?",
        question=(
            "Are you subject to a non-competition agreement or other agreement which would "
            "preclude or restrict your employment at a new employer?"
        ),
        input="yes_no",
    ),
    ProfileField(
        key="disability",
        section="declarations",
        label="Disability status",
        question="Do you have a disability?",
        input="select",
        options=("No", "Yes", "Prefer not to answer"),
        sensitive=True,
        asked_in=("Amazon Web Services — Senior Forward Deployed Engineer",),
        help="Voluntary equal-opportunity question. Encrypted if stored.",
    ),
    ProfileField(
        key="veteran",
        section="declarations",
        label="Veteran / military service status",
        question="Have you served in the military?",
        input="select",
        options=("No", "Yes", "Prefer not to answer"),
        sensitive=True,
        help="Voluntary. Encrypted if stored.",
    ),
    ProfileField(
        key="criminal_record",
        section="declarations",
        label="Criminal record / background check",
        question="Do you have a criminal record?",
        input="yes_no",
        sensitive=True,
        help="Encrypted if stored. Only fill if you are comfortable and forms ask.",
    ),
    # --- preferences ------------------------------------------------------
    ProfileField(
        key="contact_other_vacancies",
        section="preferences",
        label="May we contact you about other vacancies?",
        question="May we contact you about other relevant vacancies?",
        input="yes_no",
    ),
)

FIELDS_BY_KEY: dict[str, ProfileField] = {field.key: field for field in FIELDS}


def _is_present(entry: AnswerBankEntry | None) -> bool:
    return bool(
        entry
        and entry.active
        and (entry.encrypted_answer or entry.answer_text or entry.structured_value)
    )


def _entry_value_safe(entry: AnswerBankEntry) -> str | None:
    if not entry.active:
        return None
    try:
        return entry_value(entry)
    except Exception:
        return None


def _field_payload(field: ProfileField, entry: AnswerBankEntry | None) -> dict[str, Any]:
    present = _is_present(entry)
    sensitive = bool(field.sensitive or (entry and entry.is_sensitive))
    value: str | None = None
    structured_value: dict[str, Any] | None = None
    if present and entry is not None and not sensitive:
        value = entry.answer_text
        structured_value = entry.structured_value
        if value is None and structured_value is not None:
            value = str(structured_value)
    return {
        "key": field.key,
        "section": field.section,
        "label": field.label,
        "question": field.question,
        "input": field.input,
        "options": list(field.options),
        "placeholder": field.placeholder,
        "help": field.help,
        "sensitive": sensitive,
        "asked_in": list(field.asked_in),
        "important": field.important,
        "entry_id": str(entry.id) if entry else None,
        "has_answer": present,
        "approved": bool(entry and entry.approved_at is not None and entry.active),
        "active": bool(entry.active) if entry else False,
        "version": entry.version if entry else None,
        "updated_at": entry.updated_at.isoformat() if entry and entry.updated_at else None,
        "answer_text": value,
        "structured_value": structured_value,
        "notes": entry.notes if entry else None,
    }


def _open_package_questions(
    db: Session,
    profile_id: Any,
    entries: list[AnswerBankEntry],
) -> list[dict[str, Any]]:
    """Questions on queued applications that still need an approved answer."""
    applications = db.scalars(
        select(JobApplication).where(
            JobApplication.profile_id == profile_id,
            JobApplication.submission_status != "submitted",
        )
    ).all()
    pending: list[dict[str, Any]] = []
    for application in applications:
        package = db.scalar(
            select(ApplicationPackage)
            .where(
                ApplicationPackage.application_id == application.id,
                ApplicationPackage.status == "approved",
            )
            .order_by(ApplicationPackage.version.desc())
            .limit(1)
        )
        if package is None:
            continue
        job = db.get(JobOpening, application.job_id)
        company = db.get(Company, job.company_id) if job and job.company_id else None
        for answer in package.answers or []:
            if answer.get("status") != "needs_answer":
                continue
            question_text = str(answer.get("question_text") or answer.get("field_key") or "")
            matched, _, _ = match_answer(question_text, entries)
            if matched is not None and matched.approved_at is not None and matched.active:
                continue
            field_key = str(answer.get("field_key") or "")
            if field_key in FIELDS_BY_KEY:
                matched_field = next(
                    (entry for entry in entries if entry.key == field_key and entry.approved_at),
                    None,
                )
                if matched_field is not None:
                    continue
            pending.append(
                {
                    "application_id": str(application.id),
                    "company_name": company.name if company else None,
                    "job_title": job.title if job else None,
                    "field_key": answer.get("field_key"),
                    "answer_key": answer.get("answer_key"),
                    "question_text": question_text,
                    "field_type": answer.get("field_type"),
                }
            )
    return pending


def build_profile_payload(db: Session, profile: CandidateProfile) -> dict[str, Any]:
    all_entries = list_answers(db, profile.id, include_inactive=True)
    active_entries = [entry for entry in all_entries if entry.active]
    by_key = {entry.key: entry for entry in active_entries}
    inactive_by_key = {entry.key: entry for entry in all_entries if not entry.active}

    sections: list[dict[str, Any]] = []
    answered = 0
    total_catalog = 0
    for section in SECTIONS:
        fields = [
            _field_payload(field, by_key.get(field.key) or inactive_by_key.get(field.key))
            for field in FIELDS
            if field.section == section["id"]
        ]
        total_catalog += len(fields)
        answered += sum(1 for item in fields if item["has_answer"])
        sections.append(
            {
                "id": section["id"],
                "title": section["title"],
                "description": section["description"],
                "fields": fields,
            }
        )

    catalog_keys = set(FIELDS_BY_KEY)
    open_questions = _open_package_questions(db, profile.id, active_entries)
    pending_fields = [
        {
            "key": item["key"],
            "label": item["label"],
            "question": item["question"],
            "sensitive": item["sensitive"],
            "asked_in": item["asked_in"],
        }
        for section in sections
        for item in section["fields"]
        if item["asked_in"] and not item["has_answer"]
    ]
    return {
        "profile_id": str(profile.id),
        "profile_name": profile.name,
        "sections": sections,
        "answered_count": answered,
        "total_count": total_catalog,
        "other_entries": [
            answer_payload(entry) for entry in active_entries if entry.key not in catalog_keys
        ],
        "entries": [answer_payload(entry) for entry in active_entries],
        "pending_catalog_questions": pending_fields,
        "open_package_questions": open_questions,
    }


def save_profile_answers(
    db: Session,
    profile: CandidateProfile,
    answers: dict[str, Any],
    *,
    actor_id: str = "operator",
) -> list[AnswerBankEntry]:
    """Upsert and approve catalog answers supplied by the person.

    Empty values are ignored (they never clear an existing answer). Sensitive
    fields are encrypted by ``upsert_answer``; sensitive plaintext is never
    returned in the profile payload.
    """
    existing_entries = {
        entry.key: entry
        for entry in list_answers(db, profile.id, include_inactive=True)
    }
    saved: list[AnswerBankEntry] = []
    for raw_key, raw_value in answers.items():
        key = normalize_key(raw_key)
        field = FIELDS_BY_KEY.get(key)
        if field is None:
            raise ValueError(f"unknown application profile field: {raw_key}")
        if raw_value is None:
            continue
        if isinstance(raw_value, (list, tuple)):
            value = "; ".join(str(item).strip() for item in raw_value if str(item).strip())
        else:
            value = str(raw_value).strip()
        if not value:
            continue
        existing = existing_entries.get(key)
        if existing is not None:
            existing_value = _entry_value_safe(existing)
            if (
                existing.active
                and existing.approved_at is not None
                and existing_value == value
            ):
                continue
        entry = upsert_answer(
            db,
            profile_id=profile.id,
            key=key,
            category=(existing.category if existing and existing.category else field.section),
            question=(existing.question if existing and existing.question else field.question),
            answer_text=value,
            is_sensitive=field.sensitive or bool(existing and existing.is_sensitive),
            requires_explicit_approval=field.sensitive or bool(existing and existing.is_sensitive),
            active=True,
            notes=existing.notes if existing else None,
            actor_id=actor_id,
            approve=True,
        )
        existing_entries[key] = entry
        saved.append(entry)
    return saved


__all__ = [
    "FIELDS",
    "FIELDS_BY_KEY",
    "SECTIONS",
    "ProfileField",
    "build_profile_payload",
    "save_profile_answers",
]
