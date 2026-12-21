from __future__ import annotations

import pytest

from app.providers import jobs as jobs_provider
from app.providers.jobs import (
    ATS_LABELS,
    DETECT_ONLY_ATS,
    SUPPORTED_ATS,
    ATSJobDiscovery,
    detect_ats,
)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, routes: dict[str, FakeResponse]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url: str, params=None):
        self.calls.append(url)
        for key, response in self.routes.items():
            if key in url:
                return response
        return FakeResponse(404, text="not found")


def _install(monkeypatch: pytest.MonkeyPatch, routes: dict[str, FakeResponse]):
    clients: list[FakeClient] = []

    def factory(*args, **kwargs):
        client = FakeClient(routes)
        clients.append(client)
        return client

    monkeypatch.setattr(jobs_provider.httpx, "Client", factory)
    return clients


def test_ats_taxonomy_and_detection() -> None:
    assert {"workday", "oracle"} == DETECT_ONLY_ATS
    assert {
        "greenhouse",
        "lever",
        "ashby",
        "pinpoint",
        "workable",
        "smartrecruiters",
        "teamtailor",
        "recruitee",
        "bamboohr",
    } == SUPPORTED_ATS
    assert set(ATS_LABELS) == SUPPORTED_ATS | DETECT_ONLY_ATS

    html = (
        "<a href='https://boards.greenhouse.io/acme'>Jobs</a>"
        "<a href='https://jobs.lever.co/acme'>Jobs</a>"
    )
    detected = detect_ats(html, [])
    assert ("greenhouse", "acme") in detected
    assert ("lever", "acme") in detected

    workday = detect_ats(
        "", ["https://acme.wd3.myworkdayjobs.com/en-US/careers/job/qa-1"]
    )
    assert ("workday", "acme") in workday
    oracle = detect_ats(
        "",
        ["https://acme.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs"],
    )
    assert any(ats == "oracle" for ats, _token in oracle)


def test_greenhouse_and_lever_adapters_extract_enriched_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {
        "boards-api.greenhouse.io": FakeResponse(
            200,
            {
                "meta": {"name": "Acme"},
                "jobs": [
                    {
                        "id": 101,
                        "title": "QA Automation Engineer",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/101",
                        "location": {"name": "Dubai, UAE"},
                        "departments": [{"name": "Quality"}],
                        "content": "<p>Python &amp; Playwright</p>",
                        "updated_at": "2026-12-18T10:00:00Z",
                    }
                ],
            },
        ),
        "api.lever.co": FakeResponse(
            200,
            [
                {
                    "id": "lev-1",
                    "text": "SDET",
                    "hostedUrl": "https://jobs.lever.co/acme/lev-1",
                    "applyUrl": "https://jobs.lever.co/acme/lev-1/apply",
                    "createdAt": 1766000000000,
                    "categories": {"location": "Dubai", "team": "Engineering"},
                    "descriptionPlain": "Own test automation.",
                    "lists": [{"text": "Requirements", "content": "<li>Python</li>"}],
                    "additionalPlain": "Hybrid role.",
                    "workplaceType": "hybrid",
                }
            ],
        ),
    }
    _install(monkeypatch, routes)
    provider = ATSJobDiscovery()
    gh = provider._greenhouse("acme")
    assert len(gh) == 1
    record = gh[0]
    assert record.provider == "greenhouse"
    assert record.board == "acme"
    assert record.external_id == "101"
    assert record.company_name == "Acme"
    assert record.location == "Dubai, UAE"
    assert record.department == "Quality"
    assert record.description == "Python & Playwright"
    assert record.apply_url == "https://boards.greenhouse.io/acme/jobs/101"
    assert record.posted_at is not None

    lever = provider._lever("acme")
    assert len(lever) == 1
    lrec = lever[0]
    assert lrec.provider == "lever"
    assert lrec.external_id == "lev-1"
    assert lrec.location == "Dubai"
    assert lrec.department == "Engineering"
    assert lrec.description and "Own test automation." in lrec.description
    assert "Requirements" in lrec.description and "Python" in lrec.description
    assert "Hybrid role." in lrec.description
    assert lrec.apply_url == "https://jobs.lever.co/acme/lev-1/apply"
    assert lrec.workplace_type == "hybrid"
    assert lrec.posted_at is not None and lrec.posted_at.year == 2025


def test_ashby_and_workable_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "api.ashbyhq.com": FakeResponse(
            200,
            {
                "org": {"name": "Ashby Co"},
                "jobs": [
                    {
                        "id": "ash-1",
                        "title": "Test Automation Engineer",
                        "jobUrl": "https://jobs.ashbyhq.com/ashbyco/ash-1",
                        "applyUrl": "https://jobs.ashbyhq.com/ashbyco/ash-1/apply",
                        "location": "Remote - EMEA",
                        "department": "QA",
                        "publishedAt": "2026-12-19T08:00:00Z",
                        "descriptionHtml": "<p>Playwright and Python</p>",
                        "employmentType": "FullTime",
                        "isRemote": True,
                        "compensation": {
                            "compensationTiers": [
                                {
                                    "components": [
                                        {
                                            "compensationType": "Salary",
                                            "minValue": 20000,
                                            "maxValue": 26000,
                                            "currencyCode": "AED",
                                            "interval": "Monthly",
                                        }
                                    ]
                                }
                            ]
                        },
                    }
                ],
            },
        ),
        "apply.workable.com": FakeResponse(
            200,
            {
                "name": "Workable Co",
                "jobs": [
                    {
                        "id": "wk-1",
                        "shortcode": "ABC123",
                        "title": "QA Engineer",
                        "url": "https://apply.workable.com/workableco/j/ABC123/",
                        "application_url": "https://apply.workable.com/workableco/j/ABC123/apply/",
                        "city": "Dubai",
                        "country": "United Arab Emirates",
                        "department": "Engineering",
                        "created_at": "2026-12-17T09:00:00Z",
                        "description": "<div>API testing</div>",
                        "telecommuting": True,
                        "employment_type": "Full-time",
                    }
                ],
            },
        ),
    }
    _install(monkeypatch, routes)
    provider = ATSJobDiscovery()
    ashby = provider._ashby("ashbyco")
    assert len(ashby) == 1
    arec = ashby[0]
    assert arec.company_name == "Ashby Co"
    assert arec.workplace_type == "remote"
    assert arec.salary_min == 20000.0
    assert arec.salary_max == 26000.0
    assert arec.salary_currency == "AED"
    assert arec.salary_interval == "monthly"
    assert arec.description == "Playwright and Python"
    assert arec.apply_url == "https://jobs.ashbyhq.com/ashbyco/ash-1/apply"

    workable = provider._workable("workableco")
    assert len(workable) == 1
    wrec = workable[0]
    assert wrec.external_id == "ABC123"
    assert wrec.location == "Dubai, United Arab Emirates"
    assert wrec.company_name == "Workable Co"
    assert wrec.workplace_type == "remote"
    assert wrec.description == "API testing"
    assert wrec.apply_url == "https://apply.workable.com/workableco/j/ABC123/apply/"


def test_smartrecruiters_teamtailor_recruitee_and_bamboohr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    teamtailor_html = """
    <html><body>
      <a href="/jobs/98765-senior-qa-engineer">Senior QA Engineer</a>
      <a href="/jobs/98765-senior-qa-engineer">Duplicate link</a>
      <a href="/about">About us</a>
    </body></html>
    """
    routes = {
        "api.smartrecruiters.com": FakeResponse(
            200,
            {
                "content": [
                    {
                        "id": "sr-1",
                        "name": "QA Lead",
                        "postingUrl": "https://jobs.smartrecruiters.com/Acme/sr-1",
                        "releasedDate": "2026-12-16T12:00:00Z",
                        "location": {"city": "Dubai", "country": "ae", "remote": True},
                        "department": {"label": "Quality"},
                        "typeOfEmployment": {"label": "Full-time"},
                        "company": {"name": "Smart Co"},
                    }
                ]
            },
        ),
        "teamtailor.com": FakeResponse(200, text=teamtailor_html),
        "recruitee.com": FakeResponse(
            200,
            {
                "offers": [
                    {
                        "id": 55,
                        "title": "SDET",
                        "careers_url": "https://acme.recruitee.com/o/sdet",
                        "city": "Dubai",
                        "country_code": "AE",
                        "remote": False,
                        "hybrid": True,
                        "department": "Engineering",
                        "published_at": "2026-12-15T10:00:00Z",
                        "description": "<p>Automation role</p>",
                        "employment_type": "permanent",
                        "salary": {
                            "min": 18000,
                            "max": 22000,
                            "currency": "AED",
                            "period": "month",
                        },
                    }
                ]
            },
        ),
        "bamboohr.com": FakeResponse(
            200,
            {
                "result": [
                    {
                        "id": 77,
                        "jobOpeningName": "QA Automation Engineer",
                        "location": {"city": "Dubai", "state": "Dubai", "country": "AE"},
                        "department": "Quality",
                        "postedDate": "2026-12-14",
                        "isRemote": False,
                        "employmentStatusLabel": "Full-Time",
                    }
                ]
            },
        ),
    }
    _install(monkeypatch, routes)
    provider = ATSJobDiscovery()

    sr = provider._smartrecruiters("Acme")
    assert len(sr) == 1
    assert sr[0].provider == "smartrecruiters"
    assert sr[0].location == "Dubai, ae"
    assert sr[0].workplace_type == "remote"
    assert sr[0].employment_type == "Full-time"
    assert sr[0].company_name == "Smart Co"
    assert sr[0].external_id == "sr-1"

    tt = provider._teamtailor("acme")
    assert len(tt) == 1
    assert tt[0].title == "Senior QA Engineer"
    assert tt[0].external_id == "98765"
    assert tt[0].url.startswith("https://acme.teamtailor.com/jobs/98765")

    rec = provider._recruitee("acme")
    assert len(rec) == 1
    assert rec[0].workplace_type == "hybrid"
    assert rec[0].salary_min == 18000
    assert rec[0].salary_max == 22000
    assert rec[0].salary_currency == "AED"
    assert rec[0].salary_interval == "month"
    assert rec[0].description == "Automation role"

    bb = provider._bamboohr("acme")
    assert len(bb) == 1
    assert bb[0].location == "Dubai, Dubai, AE"
    assert bb[0].employment_type == "Full-Time"
    assert bb[0].url == "https://acme.bamboohr.com/careers/77"
    assert bb[0].posted_at is not None and bb[0].posted_at.year == 2026


def test_discover_for_company_skips_detect_only_and_dedupes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {
        "boards-api.greenhouse.io": FakeResponse(
            200,
            {
                "meta": {"name": "Acme"},
                "jobs": [
                    {
                        "id": 1,
                        "title": "QA Engineer",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                        "location": {"name": "Dubai"},
                    }
                ],
            },
        ),
        "api.lever.co": FakeResponse(500, text="error"),
    }
    clients = _install(monkeypatch, routes)
    provider = ATSJobDiscovery()
    records = provider.discover_for_company(
        domain="acme.ae",
        careers_url="https://acme.ae/careers",
        careers_html=(
            "<a href='https://boards.greenhouse.io/acme'>GH</a>"
            "<a href='https://acme.wd3.myworkdayjobs.com/en-US/careers'>WD</a>"
        ),
        careers_links=[],
    )
    assert len(records) == 1
    assert records[0].provider == "greenhouse"
    # Workday was detected but skipped: only the Greenhouse board was fetched.
    assert [url for client in clients for url in client.calls] == [
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
    ]
