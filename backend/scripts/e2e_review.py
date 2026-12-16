"""Browser end-to-end check: review -> approve -> export.

Self-contained: builds a throwaway SQLite database with one company and one
person, starts the API and the built Next.js dashboard on free ports, drives
the real UI with Playwright, approves the person, downloads the approved CSV
and asserts that only the approved, domain-validated contact is exported.

Run from the backend virtualenv after ``npm run build`` in ``frontend/``::

    .venv/bin/python scripts/e2e_review.py
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONTEND = ROOT / "frontend"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait(url: str, timeout: float = 40.0) -> None:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310
                if response.status < 500:
                    return
        except Exception as exc:  # pragma: no cover - startup race
            last = exc
            time.sleep(0.4)
    raise RuntimeError(f"timed out waiting for {url}: {last}")


def _seed(db_path: str) -> None:
    """Create the schema and one reviewable person directly in the temp DB."""
    os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{db_path}"
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db import Base
    from app.models import Company, ContactMethod, Person

    engine = create_engine(
        f"sqlite+pysqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        company = Company(
            name="E2E Co",
            normalized_name="e2e co",
            domain="e2e.example",
            industry="Fintech",
            hq_city="Dubai",
            hq_country="United Arab Emirates",
            confidence=0.9,
            review_status="approved",
        )
        db.add(company)
        db.flush()
        person = Person(
            full_name="Sara Amjad",
            normalized_name="sara amjad",
            first_name="Sara",
            last_name="Amjad",
            current_company_id=company.id,
            current_title="Senior QA Manager",
            title_normalized="senior qa manager",
            department="quality_assurance",
            seniority="manager",
            location_city="Dubai",
            location_country="United Arab Emirates",
            relevance_score=81.0,
            confidence=0.8,
            review_status="needs_review",
            outreach_status="needs_review",
        )
        db.add(person)
        db.flush()
        db.add(
            ContactMethod(
                person_id=person.id,
                type="email",
                value="sara@e2e.example",
                normalized_value="sara@e2e.example",
                classification="publicly_published",
                is_public=True,
                confidence=0.8,
                provider="public_site",
            )
        )
        # A second, unapproved person must not show up in the export.
        other = Person(
            full_name="Una Approved",
            normalized_name="una approved",
            current_company_id=company.id,
            current_title="QA Manager",
            department="quality_assurance",
            seniority="manager",
            relevance_score=60.0,
            confidence=0.6,
            review_status="needs_review",
            outreach_status="not_eligible",
        )
        db.add(other)
        db.flush()
        db.add(
            ContactMethod(
                person_id=other.id,
                type="email",
                value="una@e2e.example",
                normalized_value="una@e2e.example",
                classification="publicly_published",
                is_public=True,
                confidence=0.8,
                provider="public_site",
            )
        )
        db.commit()
    engine.dispose()


def main() -> int:
    from playwright.sync_api import expect, sync_playwright

    with tempfile.TemporaryDirectory(prefix="leadforge-e2e-") as tmp:
        db_path = str(Path(tmp) / "e2e.sqlite3")
        _seed(db_path)
        api_port = _free_port()
        web_port = _free_port()
        api_url = f"http://127.0.0.1:{api_port}"
        web_url = f"http://127.0.0.1:{web_port}"
        e2e_key = "leadforge-e2e-key"
        env = {
            **os.environ,
            "DATABASE_URL": f"sqlite+pysqlite:///{db_path}",
            "ADMIN_API_KEY": e2e_key,
            "LEADFORGE_API_URL": api_url,
            "PYTHONUNBUFFERED": "1",
        }
        api = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            cwd=BACKEND,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        npm = shutil.which("npm") or "npm"
        web = subprocess.Popen(  # noqa: S603
            [npm, "run", "start", "--", "-p", str(web_port)],
            cwd=FRONTEND,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait(f"{api_url}/api/health")
            # Unauthenticated API access must be refused when a key is set.
            try:
                urllib.request.urlopen(f"{api_url}/api/overview", timeout=3)  # noqa: S310
                raise AssertionError("API allowed a request without the admin key")
            except urllib.error.HTTPError as exc:
                assert exc.code == 401
            _wait(web_url)
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page()
                errors: list[str] = []
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

                page.goto(f"{web_url}/people?q=Sara", wait_until="networkidle")
                page.get_by_role("link", name="Sara Amjad").click()
                expect(page.get_by_role("heading", name="Sara Amjad")).to_be_visible()

                page.get_by_role("button", name="Approve").click()
                expect(page.get_by_text("review: approved")).to_be_visible()
                expect(page.get_by_text("outreach: approved")).to_be_visible()

                page.goto(f"{web_url}/people", wait_until="networkidle")
                with page.expect_download() as download_info:
                    page.get_by_role("link", name="Export approved CSV").click()
                download = download_info.value
                content = Path(download.path()).read_text(encoding="utf-8")

                rows = list(csv.DictReader(io.StringIO(content)))
                people = {row["person"] for row in rows}
                assert "Sara Amjad" in people, f"approved person missing from export: {people}"
                assert "Una Approved" not in people, "unapproved person leaked into export"
                sara = next(row for row in rows if row["person"] == "Sara Amjad")
                assert sara["email"] == "sara@e2e.example"
                assert sara["email_classification"] == "publicly_published"
                assert not errors, f"console errors: {errors}"
                browser.close()
            print(f"e2e ok: approved Sara Amjad, exported {len(rows)} CSV row(s)")
            return 0
        finally:
            for proc in (web, api):
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
