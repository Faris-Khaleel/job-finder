"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { JobIntakeResponse } from "@/lib/types";

export function JobIntakeForm() {
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<JobIntakeResponse | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const response = await sendJson<JobIntakeResponse>("/jobs/intake", "POST", {
        url: url.trim(),
        company_name: companyName.trim() || null,
      });
      setResult(response);
      setUrl("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <h2>Add job from URL</h2>
        <span className="mono faint">public URL · JSON-LD · dedupe &amp; provenance</span>
      </div>
      <div className="card-body">
        <form onSubmit={submit}>
          <div className="form-grid">
            <div className="field grow" style={{ gridColumn: "span 2" }}>
              <label htmlFor="intake-url">Job posting URL</label>
              <input
                id="intake-url"
                className="input"
                type="url"
                required
                placeholder="https://company.wd3.myworkdayjobs.com/en-US/careers/job/..."
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="field">
              <label htmlFor="intake-company">Company name (optional)</label>
              <input
                id="intake-company"
                className="input"
                placeholder="Required if the page has no employer data"
                value={companyName}
                onChange={(event) => setCompanyName(event.target.value)}
                disabled={busy}
              />
            </div>
          </div>
          <div className="form-actions">
            <button className="button primary" type="submit" disabled={busy || !url.trim()}>
              {busy ? "Fetching & parsing…" : "Add job URL"}
            </button>
            <span className="faint" style={{ fontSize: 11.5 }}>
              Workday and Oracle tenants are detected here (manual intake only). Public pages only —
              no login-walled or CAPTCHA-bypassed sources.
            </span>
          </div>
        </form>
        {error ? (
          <div className="alert" style={{ marginTop: 12 }}>
            {error}
          </div>
        ) : null}
        {result ? (
          <div className="notice" style={{ marginTop: 12 }}>
            <strong>
              {result.created_job ? "Job added" : "Existing job updated"}:{" "}
              <Link href={`/jobs/${result.job_id}`} className="link">
                {result.title}
              </Link>
            </strong>{" "}
            · {result.company_name ?? "unknown company"} · extractor{" "}
            <span className="mono">{result.extractor}</span>
            {result.detected_ats ? (
              <>
                {" "}
                · detected ATS <span className="mono">{result.detected_ats}</span>
                {result.detected_board ? ` (${result.detected_board})` : ""}
              </>
            ) : null}
            {result.duplicate_prevented ? " · duplicate merged into canonical job" : ""}
            {result.description_insufficient ? " · thin description flagged" : ""}
            {" · "}
            <Link href={`/runs/${result.run_id}`} className="link">
              intake run
            </Link>
          </div>
        ) : null}
      </div>
    </section>
  );
}
