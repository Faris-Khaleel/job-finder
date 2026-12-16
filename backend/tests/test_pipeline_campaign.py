from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.models import Campaign, CampaignCompany, Company
from app.pipeline.context import ProviderBundle
from app.pipeline.stages import stage_discover_companies
from app.providers.base import ProviderHealth, SearchProvider


class EmptySearch(SearchProvider):
    name = "empty"

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "test")

    def search(self, query, *, limit=10, language="en", engines=None):
        return []


def test_campaign_run_enqueues_attached_companies_even_with_zero_search_recall(db) -> None:
    campaign = Campaign(
        name="Attached only",
        target_country="United Arab Emirates",
        target_cities=["Dubai"],
        status="active",
        discovery_frequency="manual",
    )
    company = Company(name="Tabby", normalized_name="tabby", domain="tabby.ai", status="enriched")
    db.add_all([campaign, company])
    db.flush()
    db.add(CampaignCompany(campaign_id=campaign.id, company_id=company.id, status="discovered"))
    db.commit()

    bundle = ProviderBundle(search=EmptySearch(), scraper=None, settings=None)  # type: ignore[arg-type]
    task = SimpleNamespace(
        run_id=uuid.uuid4(),
        company_id=None,
        payload={"campaign_id": str(campaign.id)},
    )
    result = stage_discover_companies(db, bundle, task)
    assert result.stats["queries"] == 0
    assert result.stats["candidates"] == 0
    assert result.stats["attached_companies"] == 1
    assert result.stats["enqueued"] == 1
    stages = [t["stage"] for t in result.next_tasks]
    assert stages == ["enrich_company", "discover_jobs"]
    assert all(t["company_id"] == company.id for t in result.next_tasks)
