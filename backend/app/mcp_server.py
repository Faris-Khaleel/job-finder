"""MCP server exposing LeadForge to an AI assistant.

The server reads the same PostgreSQL database as the API and never sends
messages. Every write it performs is either a discovery run or a suppression.

Run with::

    python -m app.mcp_server          # stdio transport

Example client config::

    {"mcpServers": {"leadforge": {"command": "python", "args": ["-m", "app.mcp_server"],
      "cwd": "/path/to/backend"}}}
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import func, or_, select

from app.api.routes import (
    _is_exportable_contact,
    _person_out,
    _provider_status,
    approved_records,
)
from app.config import get_settings
from app.db import SessionLocal
from app.enums import ContactClassification, OutreachStatus, ReviewStatus
from app.models import (
    Company,
    ContactMethod,
    ContactVerification,
    DiscoveryRun,
    Evidence,
    JobOpening,
    Person,
    SuppressionEntry,
)
from app.pipeline.runner import create_run, execute_run_sync
from app.services.suppression import (
    email_suppressed,
    normalize_suppression_value,
    person_suppression_reason,
    reconcile_all_people,
)

mcp = MCPServer(
    "leadforge",
    instructions=(
        "Self-hosted company and contact discovery. Never presents inferred "
        "emails as verified; export_approved returns reviewed records only. "
        "This server never sends messages."
    ),
)


def _company_payload(company: Company) -> dict[str, Any]:
    return {
        "id": str(company.id),
        "name": company.name,
        "domain": company.domain,
        "website_url": company.website_url,
        "industry": company.industry,
        "hq_city": company.hq_city,
        "hq_country": company.hq_country,
        "employee_count_range": company.employee_count_range,
        "careers_url": company.careers_url,
        "linkedin_url": company.linkedin_url,
        "confidence": company.confidence,
        "review_status": company.review_status,
    }


@mcp.tool()
def list_companies(
    query: str = "",
    uae_only: bool = True,
    limit: int = 25,
) -> dict[str, Any]:
    """List discovered companies, optionally filtered by name/domain text."""
    db = SessionLocal()
    try:
        stmt = select(Company)
        if query:
            like = f"%{query.strip()}%"
            stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
        if uae_only:
            stmt = stmt.where(Company.hq_country == "United Arab Emirates")
        rows = db.scalars(stmt.order_by(Company.name).limit(min(limit, 100))).all()
        return {"count": len(rows), "companies": [_company_payload(c) for c in rows]}
    finally:
        db.close()


@mcp.tool()
def get_company(identifier: str) -> dict[str, Any]:
    """Fetch one company by UUID or registrable domain (e.g. ``tabby.ai``)."""
    db = SessionLocal()
    try:
        company: Company | None = None
        try:
            company = db.get(Company, uuid.UUID(identifier))
        except ValueError:
            company = db.scalar(select(Company).where(Company.domain == identifier.lower()))
        if company is None:
            return {"error": "company not found"}
        people = db.scalars(
            select(Person)
            .where(Person.current_company_id == company.id)
            .order_by(Person.relevance_score.desc())
            .limit(10)
        ).all()
        jobs = (
            db.scalar(
                select(func.count(JobOpening.id)).where(
                    JobOpening.company_id == company.id, JobOpening.is_active.is_(True)
                )
            )
            or 0
        )
        payload = _company_payload(company)
        payload.update(
            {
                "description": company.description,
                "people_count": db.scalar(
                    select(func.count(Person.id)).where(Person.current_company_id == company.id)
                )
                or 0,
                "open_jobs": jobs,
                "top_people": [_person_out(db, p, company.name) for p in people],
            }
        )
        return payload
    finally:
        db.close()


@mcp.tool()
def list_people(
    query: str = "",
    company: str = "",
    department: str = "",
    min_score: float = 0.0,
    approved_only: bool = False,
    limit: int = 25,
) -> dict[str, Any]:
    """Search people. ``company`` accepts a name fragment or a domain."""
    db = SessionLocal()
    try:
        stmt = select(Person, Company.name).join(
            Company, Company.id == Person.current_company_id, isouter=True
        )
        if query:
            like = f"%{query.strip()}%"
            stmt = stmt.where(or_(Person.full_name.ilike(like), Person.current_title.ilike(like)))
        if company:
            like = f"%{company.strip()}%"
            stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
        if department:
            stmt = stmt.where(Person.department == department)
        if min_score:
            stmt = stmt.where(Person.relevance_score >= min_score)
        if approved_only:
            stmt = stmt.where(
                Person.review_status == ReviewStatus.APPROVED.value,
                Person.outreach_status == OutreachStatus.APPROVED.value,
                Person.suppressed.is_(False),
            )
        rows = db.execute(stmt.order_by(Person.relevance_score.desc()).limit(min(limit, 100))).all()
        if approved_only:
            exportable = []
            for person, name in rows:
                if person_suppression_reason(db, person):
                    continue
                methods = db.scalars(
                    select(ContactMethod).where(ContactMethod.person_id == person.id)
                ).all()
                company = (
                    db.get(Company, person.current_company_id)
                    if person.current_company_id
                    else None
                )
                if any(
                    _is_exportable_contact(m) and not email_suppressed(db, m.value, company=company)
                    for m in methods
                ):
                    exportable.append((person, name))
            rows = exportable
        return {
            "count": len(rows),
            "people": [_person_out(db, person, name) for person, name in rows],
        }
    finally:
        db.close()


@mcp.tool()
def get_person(person_id: str) -> dict[str, Any]:
    """Full person record: contacts, verification checks, evidence and jobs."""
    db = SessionLocal()
    try:
        person = db.get(Person, uuid.UUID(person_id))
        if person is None:
            return {"error": "person not found"}
        company = db.get(Company, person.current_company_id) if person.current_company_id else None
        payload = _person_out(db, person, company.name if company else None)
        methods = db.scalars(
            select(ContactMethod).where(ContactMethod.person_id == person.id)
        ).all()
        contact_payload = []
        for m in methods:
            checks = db.scalars(
                select(ContactVerification)
                .where(ContactVerification.contact_method_id == m.id)
                .order_by(ContactVerification.checked_at.desc())
                .limit(10)
            ).all()
            contact_payload.append(
                {
                    "value": m.value,
                    "classification": m.classification,
                    "is_public": m.is_public,
                    "source_url": m.source_url,
                    "verified_at": m.verified_at.isoformat() if m.verified_at else None,
                    "checks": [
                        {
                            "check": c.check,
                            "result": c.result,
                            "detail": c.detail,
                            "provider": c.provider,
                            "checked_at": c.checked_at.isoformat(),
                        }
                        for c in checks
                    ],
                }
            )
        payload["contact_methods"] = contact_payload
        evidence = db.scalars(
            select(Evidence)
            .where(Evidence.entity_type == "person", Evidence.entity_id == person.id)
            .order_by(Evidence.extracted_at.desc())
            .limit(30)
        ).all()
        payload["evidence"] = [
            {
                "field": e.field,
                "value": e.value,
                "source_url": e.source_url,
                "confidence": e.confidence,
            }
            for e in evidence
        ]
        return payload
    finally:
        db.close()


@mcp.tool()
def start_discovery(
    company_id: str = "",
    campaign_id: str = "",
    wait: bool = True,
) -> dict[str, Any]:
    """Start a discovery run for one company or a campaign.

    ``wait=true`` executes inline, which can take minutes; use ``wait=false``
    when a worker process is already running.
    """
    db = SessionLocal()
    try:
        run = create_run(
            db,
            company_id=uuid.UUID(company_id) if company_id else None,
            campaign_id=uuid.UUID(campaign_id) if campaign_id else None,
            triggered_by="mcp",
        )
        db.commit()
        db.refresh(run)
        if wait:
            run = execute_run_sync(db, run.id)
        return {
            "run_id": str(run.id),
            "status": run.status,
            "stats": run.stats,
            "error": run.error,
        }
    finally:
        db.close()


@mcp.tool()
def get_run(run_id: str) -> dict[str, Any]:
    """Check the status and per-task results of a discovery run."""
    db = SessionLocal()
    try:
        run = db.get(DiscoveryRun, uuid.UUID(run_id))
        if run is None:
            return {"error": "run not found"}
        return {
            "run_id": str(run.id),
            "status": run.status,
            "stage": run.stage,
            "stats": run.stats,
            "error": run.error,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        }
    finally:
        db.close()


@mcp.tool()
def export_approved(campaign_id: str = "") -> dict[str, Any]:
    """Approved, outreach-eligible records only (JSON/CSV-equivalent payload).

    Records that are pending review, rejected, suppressed or lack a
    publicly-published/provider-verified/domain-validated email are excluded.
    """
    db = SessionLocal()
    try:
        records = approved_records(db, uuid.UUID(campaign_id) if campaign_id else None)
        return {
            "approved_only": True,
            "count": len(records),
            "records": [r.model_dump(mode="json") for r in records],
        }
    finally:
        db.close()


@mcp.tool()
def provider_status() -> dict[str, Any]:
    """Health, enabled flags, 24h request counts and cost per provider."""
    db = SessionLocal()
    try:
        return {"providers": [p.model_dump() for p in _provider_status(db)]}
    finally:
        db.close()


@mcp.tool()
def suppress(value: str, entry_type: str = "email", reason: str = "operator request") -> dict:
    """Add an email/domain/person/company to the suppression list."""
    if entry_type not in {"email", "domain", "person", "company"}:
        return {"error": "entry_type must be email, domain, person or company"}
    db = SessionLocal()
    try:
        normalized = normalize_suppression_value(entry_type, value)
        if not normalized:
            return {"error": "invalid suppression value"}
        existing = db.scalar(
            select(SuppressionEntry).where(
                SuppressionEntry.type == entry_type,
                SuppressionEntry.normalized_value == normalized,
            )
        )
        if existing:
            return {"status": "exists", "id": str(existing.id)}
        entry = SuppressionEntry(
            type=entry_type,
            value=value.strip(),
            normalized_value=normalized,
            reason=reason,
        )
        db.add(entry)
        db.flush()
        reconcile_all_people(db)
        db.commit()
        db.refresh(entry)
        return {"status": "created", "id": str(entry.id)}
    finally:
        db.close()


@mcp.tool()
def classification_legend() -> dict[str, str]:
    """Explain what each email classification guarantees."""
    return {
        ContactClassification.PUBLICLY_PUBLISHED.value: "Found verbatim on a public page",
        ContactClassification.PROVIDER_VERIFIED.value: (
            "Mailbox accepted by SMTP RCPT probe or confirmed by a paid verification provider"
        ),
        ContactClassification.DOMAIN_VALIDATED.value: (
            "Mail domain accepts mail (MX); mailbox unconfirmed"
        ),
        ContactClassification.CATCH_ALL.value: (
            "Domain accepts any address; cannot confirm the person"
        ),
        ContactClassification.INFERRED.value: "Guessed from a naming pattern; not verified",
        ContactClassification.UNVERIFIED.value: "Not checked yet",
        ContactClassification.INVALID.value: "Rejected by a verification check",
        ContactClassification.UNAVAILABLE.value: "No contact method available",
    }


# ---------------------------------------------------------------------------
# Jobs, matching, job contacts, application tracking and job discovery tools
# ---------------------------------------------------------------------------


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _approval_error(action: str) -> dict[str, Any]:
    return {
        "error": f"{action} requires explicit approval: call again with approved=true",
        "approval_required": True,
    }


def _run_payload(db: Any, run: Any) -> dict[str, Any]:
    from app.models import DiscoveryTask

    payload: dict[str, Any] = {
        "run_id": str(run.id),
        "status": run.status,
        "stage": run.stage,
        "campaign_id": str(run.campaign_id) if run.campaign_id else None,
        "triggered_by": run.triggered_by,
        "cancel_requested": run.cancel_requested,
        "stats": run.stats,
        "error": run.error,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
    tasks = db.scalars(
        select(DiscoveryTask)
        .where(DiscoveryTask.run_id == run.id)
        .order_by(DiscoveryTask.created_at)
    ).all()
    payload["tasks"] = [
        {
            "id": str(task.id),
            "stage": task.stage,
            "status": task.status,
            "attempts": task.attempts,
            "max_attempts": task.max_attempts,
            "error": task.error,
            "result": task.result,
            "available_at": task.available_at.isoformat() if task.available_at else None,
            "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        }
        for task in tasks
    ]
    return payload


@mcp.tool()
def search_jobs(
    query: str = "",
    company: str = "",
    city: str = "",
    provider: str = "",
    board: str = "",
    min_score: float = 0.0,
    active_only: bool = True,
    limit: int = 25,
    offset: int = 0,
) -> dict[str, Any]:
    """Search stored job listings by text, company, city, board or score."""
    from app.services.job_presenter import job_base_payload, search_job_openings

    db = SessionLocal()
    try:
        rows, total = search_job_openings(
            db,
            query=query,
            company=company,
            city=city,
            provider=provider,
            board=board,
            min_score=min_score or None,
            active=True if active_only else None,
            limit=min(max(1, limit), 200),
            offset=max(0, offset),
        )
        return {
            "count": len(rows),
            "total": total,
            "jobs": [job_base_payload(db, job, company_obj) for job, company_obj in rows],
        }
    finally:
        db.close()


@mcp.tool()
def list_jobs(
    provider: str = "",
    board: str = "",
    company: str = "",
    city: str = "",
    min_score: float = 0.0,
    include_inactive: bool = False,
    profile_id: str = "",
    limit: int = 25,
    offset: int = 0,
) -> dict[str, Any]:
    """List jobs with structured filters; optionally minimum match for a profile."""
    from app.services.job_presenter import job_base_payload, search_job_openings

    db = SessionLocal()
    try:
        pid = None
        if profile_id:
            pid = _uuid_or_none(profile_id)
            if pid is None:
                return {"error": "profile_id must be a UUID"}
        rows, total = search_job_openings(
            db,
            company=company,
            city=city,
            provider=provider,
            board=board,
            min_score=min_score or None,
            active=None if include_inactive else True,
            profile_id=pid,
            limit=min(max(1, limit), 200),
            offset=max(0, offset),
        )
        return {
            "count": len(rows),
            "total": total,
            "include_inactive": include_inactive,
            "jobs": [job_base_payload(db, job, company_obj) for job, company_obj in rows],
        }
    finally:
        db.close()


@mcp.tool()
def get_job(job_id: str) -> dict[str, Any]:
    """Fetch one job with sources, matches, contacts and applications."""
    from app.models import JobOpening
    from app.services.job_presenter import job_detail_payload

    db = SessionLocal()
    try:
        jid = _uuid_or_none(job_id)
        job = db.get(JobOpening, jid) if jid else None
        if job is None:
            return {"error": "job not found"}
        return job_detail_payload(db, job)
    finally:
        db.close()


@mcp.tool()
def get_job_matches(job_id: str, profile_id: str = "") -> dict[str, Any]:
    """Return deterministic match scores, reasons, missing skills and CV advice."""
    from app.models import JobOpening
    from app.services.job_presenter import job_matches_payload

    db = SessionLocal()
    try:
        jid = _uuid_or_none(job_id)
        job = db.get(JobOpening, jid) if jid else None
        if job is None:
            return {"error": "job not found"}
        pid = None
        if profile_id:
            pid = _uuid_or_none(profile_id)
            if pid is None:
                return {"error": "profile_id must be a UUID"}
        matches = job_matches_payload(db, job, profile_id=pid)
        return {"job_id": str(job.id), "count": len(matches), "matches": matches}
    finally:
        db.close()


@mcp.tool()
def get_job_contacts(job_id: str, role: str = "") -> dict[str, Any]:
    """Ranked hiring contacts for a job. Only approved exportable emails appear."""
    from app.models import JobOpening
    from app.services.job_presenter import job_contacts_payload

    db = SessionLocal()
    try:
        jid = _uuid_or_none(job_id)
        job = db.get(JobOpening, jid) if jid else None
        if job is None:
            return {"error": "job not found"}
        roles = {role.strip()} if role.strip() else None
        contacts = job_contacts_payload(db, job, roles=roles)
        return {"job_id": str(job.id), "count": len(contacts), "contacts": contacts}
    finally:
        db.close()


@mcp.tool()
def start_job_discovery(
    campaign_id: str = "",
    search_terms: list[str] | None = None,
    locations: list[str] | None = None,
    sites: list[str] | None = None,
    results_per_query: int = 0,
    wait: bool = False,
    approved: bool = False,
) -> dict[str, Any]:
    """Start robots-gated job board discovery for a campaign or ad-hoc query.

    Consequential (outbound job board requests): requires ``approved=true``.
    """
    from app.models import Campaign

    if approved is not True:
        return _approval_error("start_job_discovery")
    db = SessionLocal()
    try:
        cid = None
        if campaign_id:
            cid = _uuid_or_none(campaign_id)
            if cid is None:
                return {"error": "campaign_id must be a UUID"}
            if db.get(Campaign, cid) is None:
                return {"error": "campaign not found"}
        if cid is None and not (search_terms and any(str(t).strip() for t in search_terms)):
            return {"error": "provide campaign_id or non-empty search_terms"}
        payload: dict[str, Any] = {}
        if search_terms:
            payload["search_terms"] = [str(t) for t in search_terms if str(t).strip()]
        if locations:
            payload["locations"] = [str(item) for item in locations if str(item).strip()]
        if sites:
            payload["sites"] = [str(item) for item in sites if str(item).strip()]
        if results_per_query:
            payload["results_per_query"] = int(results_per_query)
        run = create_run(
            db,
            campaign_id=cid,
            start_stage="discover_job_listings",
            payload=payload,
            triggered_by="mcp",
        )
        db.commit()
        db.refresh(run)
        if wait:
            run = execute_run_sync(db, run.id)
            db.refresh(run)
        return _run_payload(db, run)
    finally:
        db.close()


@mcp.tool()
def get_discovery_status(run_id: str = "", limit: int = 10) -> dict[str, Any]:
    """Status of a discovery run (with tasks) or recent runs and campaigns."""
    from app.models import Campaign, DiscoveryRun

    db = SessionLocal()
    try:
        if run_id:
            rid = _uuid_or_none(run_id)
            run = db.get(DiscoveryRun, rid) if rid else None
            if run is None:
                return {"error": "run not found"}
            return _run_payload(db, run)
        runs = db.scalars(
            select(DiscoveryRun)
            .order_by(DiscoveryRun.created_at.desc())
            .limit(min(max(1, limit), 50))
        ).all()
        campaigns = db.scalars(
            select(Campaign).order_by(Campaign.created_at.desc()).limit(50)
        ).all()
        from app.services.automation import last_maintenance_summary

        return {
            "runs": [_run_payload(db, run) for run in runs],
            "campaigns": [
                {
                    "id": str(campaign.id),
                    "name": campaign.name,
                    "status": campaign.status,
                    "discovery_frequency": campaign.discovery_frequency,
                    "last_run_at": campaign.last_run_at.isoformat()
                    if campaign.last_run_at
                    else None,
                    "next_run_at": campaign.next_run_at.isoformat()
                    if campaign.next_run_at
                    else None,
                    "job_boards": campaign.job_boards,
                    "job_search_terms": campaign.job_search_terms,
                }
                for campaign in campaigns
            ],
            "maintenance": last_maintenance_summary(db),
        }
    finally:
        db.close()


@mcp.tool()
def enrich_job_company(job_id: str, wait: bool = False, approved: bool = False) -> dict[str, Any]:
    """Start company enrichment/people discovery for the job's company.

    Consequential (outbound requests): requires ``approved=true``.
    """
    if approved is not True:
        return _approval_error("enrich_job_company")
    from app.models import Company, JobOpening

    db = SessionLocal()
    try:
        jid = _uuid_or_none(job_id)
        job = db.get(JobOpening, jid) if jid else None
        if job is None:
            return {"error": "job not found"}
        company = db.get(Company, job.company_id)
        if company is None:
            return {"error": "company not found"}
        run = create_run(db, company_id=company.id, triggered_by="mcp")
        db.commit()
        db.refresh(run)
        if wait:
            run = execute_run_sync(db, run.id)
            db.refresh(run)
        payload = _run_payload(db, run)
        payload["company"] = {"id": str(company.id), "name": company.name, "domain": company.domain}
        return payload
    finally:
        db.close()


@mcp.tool()
def find_job_hiring_managers(job_id: str) -> dict[str, Any]:
    """Hiring-manager, recruiter and agency contacts ranked for one job."""
    from app.enums import JobContactRole
    from app.models import JobOpening
    from app.services.job_presenter import job_contacts_payload

    db = SessionLocal()
    try:
        jid = _uuid_or_none(job_id)
        job = db.get(JobOpening, jid) if jid else None
        if job is None:
            return {"error": "job not found"}
        contacts = job_contacts_payload(db, job)
        managers = [c for c in contacts if c["role_type"] == JobContactRole.HIRING_MANAGER.value]
        internal = [
            c for c in contacts if c["role_type"] == JobContactRole.INTERNAL_RECRUITER.value
        ]
        agency = [c for c in contacts if c["role_type"] == JobContactRole.AGENCY_RECRUITER.value]
        return {
            "job_id": str(job.id),
            "job_title": job.title,
            "hiring_managers": managers,
            "internal_recruiters": internal,
            "agency_recruiters": agency,
            "notes": "Contacts are suggestions until reviewed and approved for outreach.",
        }
    finally:
        db.close()


@mcp.tool()
def get_application_history(application_id: str = "", job_id: str = "") -> dict[str, Any]:
    """Full application record with append-only events and logged contacts."""
    from app.models import JobApplication
    from app.services.job_presenter import application_payload

    db = SessionLocal()
    try:
        app: JobApplication | None = None
        if application_id:
            aid = _uuid_or_none(application_id)
            app = db.get(JobApplication, aid) if aid else None
            if app is None:
                return {"error": "application not found"}
        elif job_id:
            jid = _uuid_or_none(job_id)
            if jid is None:
                return {"error": "job_id must be a UUID"}
            app = db.scalar(select(JobApplication).where(JobApplication.job_id == jid))
            if app is None:
                return {"error": "application not found for job"}
        else:
            return {"error": "provide application_id or job_id"}
        return application_payload(db, app, include_history=True)
    finally:
        db.close()


@mcp.tool()
def list_pending_followups(limit: int = 50) -> dict[str, Any]:
    """Applications with a due follow-up or a follow_up_required status."""
    from app.services.applications import list_pending_followups as service_followups
    from app.services.job_presenter import application_payload

    db = SessionLocal()
    try:
        rows = service_followups(db, limit=min(max(1, limit), 200))
        return {
            "count": len(rows),
            "followups": [application_payload(db, app) for app in rows],
        }
    finally:
        db.close()


@mcp.tool()
def update_application_status(
    application_id: str,
    status: str,
    note: str = "",
    follow_up_at: str = "",
    interview_at: str = "",
    approved: bool = False,
) -> dict[str, Any]:
    """Transition an existing application status (validated, append-only event).

    Consequential (mutates the application lifecycle): requires ``approved=true``.
    """
    if approved is not True:
        return _approval_error("update_application_status")
    from app.models import JobApplication
    from app.services.applications import (
        ApplicationError,
        InvalidTransitionError,
        transition_application,
    )
    from app.services.job_presenter import application_payload

    db = SessionLocal()
    try:
        aid = _uuid_or_none(application_id)
        app = db.get(JobApplication, aid) if aid else None
        if app is None:
            return {"error": "application not found"}
        kwargs: dict[str, Any] = {}
        if follow_up_at:
            parsed = _parse_dt(follow_up_at)
            if parsed is None:
                return {"error": "follow_up_at must be an ISO datetime"}
            kwargs["follow_up_at"] = parsed
        if interview_at:
            parsed = _parse_dt(interview_at)
            if parsed is None:
                return {"error": "interview_at must be an ISO datetime"}
            kwargs["interview_at"] = parsed
        try:
            transition_application(
                db,
                app,
                status,
                note=note or None,
                created_by="mcp",
                **kwargs,
            )
        except InvalidTransitionError as exc:
            db.rollback()
            return {"error": str(exc), "error_type": "invalid_transition"}
        except ApplicationError as exc:
            db.rollback()
            return {"error": str(exc), "error_type": "application_error"}
        db.commit()
        db.refresh(app)
        return application_payload(db, app, include_history=True)
    finally:
        db.close()


@mcp.tool()
def export_shortlisted_jobs(
    profile_id: str = "",
    statuses: list[str] | None = None,
    approved: bool = False,
) -> dict[str, Any]:
    """Export shortlisted jobs with approved, exportable contacts only.

    Consequential (exports contact data): requires ``approved=true``.
    """
    if approved is not True:
        return _approval_error("export_shortlisted_jobs")
    from app.services.applications import ApplicationError, shortlisted_export

    db = SessionLocal()
    try:
        pid = None
        if profile_id:
            pid = _uuid_or_none(profile_id)
            if pid is None:
                return {"error": "profile_id must be a UUID"}
        try:
            records = shortlisted_export(
                db,
                profile_id=pid,
                statuses=set(statuses) if statuses else None,
            )
        except ApplicationError as exc:
            return {"error": str(exc), "error_type": "application_error"}
        return {"approved_only": True, "count": len(records), "records": records}
    finally:
        db.close()


@mcp.tool()
def get_provider_health() -> dict[str, Any]:
    """Provider health, enabled flags, 24h request counts and job board stats."""
    from app.models import ProviderUsage

    db = SessionLocal()
    try:
        settings = get_settings()
        since = datetime.now(UTC) - timedelta(hours=24)
        operation_rows = db.execute(
            select(
                ProviderUsage.provider,
                ProviderUsage.operation,
                func.count(ProviderUsage.id),
            )
            .where(ProviderUsage.provider == "jobspy", ProviderUsage.created_at >= since)
            .group_by(ProviderUsage.provider, ProviderUsage.operation)
        ).all()
        jobspy_usage = {operation: int(count) for _, operation, count in operation_rows}
        return {
            "providers": [p.model_dump() for p in _provider_status(db)],
            "jobspy": {
                "enabled": bool(settings.jobspy_enabled),
                "sites": settings.jobspy_sites,
                "respect_robots_txt": bool(settings.respect_robots_txt),
                "usage_24h_by_operation": jobspy_usage,
            },
        }
    finally:
        db.close()


if __name__ == "__main__":
    mcp.run()
