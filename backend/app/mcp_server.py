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
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import func, or_, select

from app.api.routes import (
    _is_exportable_contact,
    _person_out,
    _provider_status,
    approved_records,
)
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


if __name__ == "__main__":
    mcp.run()
