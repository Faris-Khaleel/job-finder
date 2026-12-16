"""Retention and purge.

Two clocks are used, both operator-controlled:

* ``freshness_expires_at`` — a record's evidence is considered stale after the
  freshness window (30 days by default). Stale, unreviewed people are purged.
* ``RETENTION_DAYS`` — the hard ceiling on how long any personal data row is
  kept. Approved and suppressed people survive freshness expiry but are still
  deleted at this ceiling; the suppression-list entry itself is retained.

Provider usage rows are operational telemetry and are purged on the same hard
ceiling. Evidence rows for deleted people are removed with them (they are not
linked by a foreign key).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.enums import OutreachStatus, ReviewStatus
from app.models import (
    AppSetting,
    CampaignContact,
    Company,
    Evidence,
    Person,
    ProviderUsage,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class PurgeReport:
    people_deleted: int = 0
    evidence_rows_deleted: int = 0
    provider_usage_deleted: int = 0
    companies_marked_stale: int = 0
    dry_run: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _delete_people(db: Session, people: list[Person], *, dry_run: bool) -> int:
    if not people:
        return 0
    ids = [p.id for p in people]
    evidence_count = 0
    if dry_run:
        evidence_count = len(
            db.scalars(
                select(Evidence.id).where(
                    Evidence.entity_type == "person", Evidence.entity_id.in_(ids)
                )
            ).all()
        )
        return evidence_count
    result = db.execute(
        delete(Evidence).where(Evidence.entity_type == "person", Evidence.entity_id.in_(ids))
    )
    evidence_count = int(result.rowcount or 0)
    # SQLite does not enforce ON DELETE CASCADE by default; delete explicitly.
    db.execute(delete(CampaignContact).where(CampaignContact.person_id.in_(ids)))
    for person in people:
        db.delete(person)
    return evidence_count


def purge_expired(
    db: Session,
    *,
    now: datetime | None = None,
    retention_days: int | None = None,
    dry_run: bool = False,
) -> PurgeReport:
    """Delete records that exceeded freshness or the hard retention ceiling.

    Mainline (unreviewed) people are removed once their freshness expires, or
    once they are older than the retention window. Approved and suppressed
    people are kept until the hard retention window; the separate suppression
    list entry survives so the do-not-contact decision is never forgotten.
    """
    settings = get_settings()
    now = now or utcnow()
    if retention_days is None:
        row = db.get(AppSetting, "overrides")
        configured = (row.value or {}).get("retention_days") if row and row.value else None
        try:
            retention_days = int(configured) if configured is not None else None
        except (TypeError, ValueError):
            retention_days = None
    days = settings.retention_days if retention_days is None else retention_days
    cutoff = now - timedelta(days=days)
    report = PurgeReport(dry_run=dry_run)

    stale = db.scalars(
        select(Person).where(or_(Person.freshness_expires_at < now, Person.discovered_at < cutoff))
    ).all()
    approved_statuses = {ReviewStatus.APPROVED.value, OutreachStatus.APPROVED.value}
    to_delete: list[Person] = []
    for person in stale:
        if person.suppressed:
            # Exempt from the short freshness purge, but not from the hard
            # retention ceiling; SuppressionEntry survives person deletion.
            if person.discovered_at < cutoff:
                to_delete.append(person)
            continue
        approved = (
            person.review_status in approved_statuses or person.outreach_status in approved_statuses
        )
        if approved:
            # Approved records survive until the hard retention ceiling only.
            if person.discovered_at < cutoff:
                to_delete.append(person)
        else:
            to_delete.append(person)

    if dry_run:
        report.people_deleted = len(to_delete)
        report.evidence_rows_deleted = (
            len(
                db.scalars(
                    select(Evidence.id).where(
                        Evidence.entity_type == "person",
                        Evidence.entity_id.in_([p.id for p in to_delete]),
                    )
                ).all()
            )
            if to_delete
            else 0
        )
        report.provider_usage_deleted = len(
            db.scalars(select(ProviderUsage.id).where(ProviderUsage.created_at < cutoff)).all()
        )
        report.companies_marked_stale = len(
            db.scalars(
                select(Company.id).where(
                    Company.freshness_expires_at < now, Company.status != "stale"
                )
            ).all()
        )
        return report

    report.evidence_rows_deleted = _delete_people(db, to_delete, dry_run=False)
    report.people_deleted = len(to_delete)

    usage = db.execute(delete(ProviderUsage).where(ProviderUsage.created_at < cutoff))
    report.provider_usage_deleted = int(usage.rowcount or 0)

    expired_companies = db.scalars(
        select(Company).where(Company.freshness_expires_at < now, Company.status != "stale")
    ).all()
    for company in expired_companies:
        company.status = "stale"
    report.companies_marked_stale = len(expired_companies)
    db.flush()
    return report
