"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { sendJson } from "@/lib/client";
import type { JobCV } from "@/lib/types";
import { DownloadIcon, PlayIcon } from "./icons";

function descriptionSourceLabel(source: string | null): string {
  switch (source) {
    case "job_description":
      return "tailored against full job description";
    case "short_description":
      return "tailored against short job description";
    case "title_only":
      return "title-only (no description captured yet)";
    default:
      return "no description source";
  }
}

export function TailoredCvPanel({
  jobId,
  profileId,
  cv,
}: {
  jobId: string;
  profileId: string | null;
  cv: JobCV | null;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function generate(force: boolean) {
    setBusy(true);
    setError(null);
    try {
      await sendJson<JobCV>(`/jobs/${jobId}/tailored-cv`, "POST", {
        profile_id: profileId,
        force,
      });
      startTransition(() => router.refresh());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  const generated = cv?.status === "generated" && Boolean(cv.download_url);
  const factCheck = cv?.fact_check ?? null;
  const downloadHref = cv?.download_url
    ? `/api/proxy${cv.download_url.replace(/^\/api/, "")}`
    : null;
  const checks = factCheck?.checks ?? {};
  const failedChecks = Object.entries(checks)
    .filter(([, ok]) => !ok)
    .map(([name]) => name);
  const hasCv = cv !== null && cv !== undefined;

  return (
    <section className="card">
      <div className="card-head">
        <h2>Tailored CV</h2>
        {hasCv ? (
          <span className={`badge ${generated ? "ok" : cv.status === "failed" ? "bad" : "warn"}`}>
            {cv.status}
          </span>
        ) : (
          <span className="mono faint">not generated</span>
        )}
      </div>
      <div className="card-body">
        {hasCv ? (
          <>
            {generated && downloadHref ? (
              <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <a
                  className="button primary"
                  href={downloadHref}
                  download={cv.filename ?? undefined}
                >
                  <DownloadIcon width={13} height={13} /> Download PDF
                </a>
                <button
                  className="button secondary"
                  onClick={() => generate(true)}
                  disabled={busy || pending}
                >
                  <PlayIcon width={12} height={12} />
                  {busy || pending ? "Generating…" : "Regenerate"}
                </button>
              </div>
            ) : (
              <button
                className="button primary"
                onClick={() => generate(true)}
                disabled={busy || pending}
              >
                <PlayIcon width={12} height={12} />
                {busy || pending ? "Generating…" : "Generate tailored CV"}
              </button>
            )}

            <p className="cell-sub" style={{ marginTop: 10, marginBottom: 0 }}>
              {descriptionSourceLabel(cv.description_source)}
              {cv.method ? ` · ${cv.method}` : ""}
              {cv.model ? ` (${cv.model})` : ""}
            </p>

            {cv.error ? (
              <p className="badge bad" style={{ marginTop: 10, display: "inline-block" }}>
                {cv.error}
              </p>
            ) : null}

            {cv.missing_keywords.length > 0 ? (
              <div style={{ marginTop: 10 }}>
                <div className="cell-sub" style={{ marginBottom: 5 }}>
                  Job terms not in the base CV (never added):
                </div>
                <div className="row" style={{ gap: 5, flexWrap: "wrap" }}>
                  {cv.missing_keywords.map((keyword) => (
                    <span className="badge neutral" key={keyword}>
                      {keyword}
                    </span>
                  ))}
                </div>
              </div>
            ) : null}

            {cv.matched_keywords.length > 0 ? (
              <div style={{ marginTop: 10 }}>
                <div className="cell-sub" style={{ marginBottom: 5 }}>
                  Highlighted from the base CV:
                </div>
                <div className="row" style={{ gap: 5, flexWrap: "wrap" }}>
                  {cv.matched_keywords.map((keyword) => (
                    <span className="badge ok" key={keyword}>
                      {keyword}
                    </span>
                  ))}
                </div>
              </div>
            ) : null}

            {factCheck ? (
              <p className="cell-sub" style={{ marginTop: 10, marginBottom: 0 }}>
                {factCheck.passed ? (
                  <span className="badge ok">fact gate passed</span>
                ) : (
                  <span className="badge bad">
                    fact gate failed{failedChecks.length ? `: ${failedChecks.join(", ")}` : ""}
                  </span>
                )}
                {factCheck.llm_rejected ? (
                  <span className="faint"> · LLM rewrite rejected: {factCheck.llm_rejected}</span>
                ) : null}
              </p>
            ) : null}
          </>
        ) : (
          <>
            <button
              className="button primary"
              onClick={() => generate(false)}
              disabled={busy || pending}
            >
              <PlayIcon width={12} height={12} />
              {busy || pending ? "Generating…" : "Generate tailored CV"}
            </button>
            <p className="faint" style={{ fontSize: 11.5, marginTop: 10, marginBottom: 0 }}>
              Reorders real CV content toward this role using a deterministic fact gate. New
              skills, numbers or claims are never invented.
            </p>
          </>
        )}

        {error ? (
          <p className="badge bad" style={{ marginTop: 10, display: "inline-block" }}>
            {error}
          </p>
        ) : null}
      </div>
    </section>
  );
}
