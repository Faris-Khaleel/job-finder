"use client";

import { useRouter } from "next/navigation";
import { useTransition, useState } from "react";
import { sendJson } from "@/lib/client";
import { PlayIcon, CheckIcon, XIcon } from "./icons";

export function RunButton({
  path,
  label = "Run now",
  variant = "primary",
}: {
  path: string;
  label?: string;
  variant?: "primary" | "secondary";
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      await sendJson(path, "POST");
      startTransition(() => router.refresh());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="row" style={{ gap: 8 }}>
      <button className={`button ${variant}`} onClick={run} disabled={busy || pending}>
        <PlayIcon width={13} height={13} />
        {busy || pending ? "Starting…" : label}
      </button>
      {error ? <span className="badge bad">{error}</span> : null}
    </span>
  );
}

export function CompanyReview({ companyId, status }: { companyId: string; status: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [current, setCurrent] = useState(status);

  async function update(next: "approved" | "rejected" | "pending") {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/companies/${companyId}`, "PATCH", { review_status: next });
      setCurrent(next);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="row" style={{ gap: 8 }}>
      <span className={`badge ${current === "approved" ? "ok" : current === "rejected" ? "bad" : "neutral"}`}>
        {current.replace("_", " ")}
      </span>
      <button className="button secondary small" disabled={busy || current === "approved"} onClick={() => update("approved")}>
        <CheckIcon width={12} height={12} /> Approve
      </button>
      <button className="button ghost small" disabled={busy || current === "rejected"} onClick={() => update("rejected")}>
        <XIcon width={12} height={12} /> Reject
      </button>
      {error ? <span className="badge bad">{error}</span> : null}
    </span>
  );
}

export function PersonActions({
  personId,
  reviewStatus,
  outreachStatus,
}: {
  personId: string;
  reviewStatus: string;
  outreachStatus: string;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [review, setReview] = useState(reviewStatus);
  const [outreach, setOutreach] = useState(outreachStatus);

  async function review_(decision: "approve" | "reject") {
    setBusy(true);
    setError(null);
    try {
      const result = await sendJson<{ review_status: string; outreach_status: string }>(
        `/people/${personId}/review`,
        "POST",
        { decision },
      );
      setReview(result.review_status);
      setOutreach(result.outreach_status);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function suppress() {
    if (!confirm("Suppress this person? They will never be exported again.")) return;
    setBusy(true);
    setError(null);
    try {
      const result = await sendJson<{ review_status: string; outreach_status: string }>(
        `/people/${personId}/suppress`,
        "POST",
        { decision: "reject", reason: "operator suppression" },
      );
      setReview(result.review_status);
      setOutreach(result.outreach_status);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row" style={{ gap: 8 }}>
        <button
          className="button primary small"
          disabled={busy || review === "approved"}
          onClick={() => review_("approve")}
        >
          <CheckIcon width={12} height={12} /> Approve
        </button>
        <button
          className="button secondary small"
          disabled={busy || review === "rejected"}
          onClick={() => review_("reject")}
        >
          <XIcon width={12} height={12} /> Reject
        </button>
        <button className="button danger small" disabled={busy} onClick={suppress}>
          Suppress
        </button>
      </div>
      <div className="row" style={{ gap: 8 }}>
        <span className={`badge ${review === "approved" ? "ok" : review === "rejected" ? "bad" : "warn"}`}>
          review: {review.replace("_", " ")}
        </span>
        <span className={`badge ${outreach === "approved" ? "ok" : outreach === "suppressed" ? "bad" : "neutral"}`}>
          outreach: {outreach.replace("_", " ")}
        </span>
      </div>
      {error ? <div className="alert">{error}</div> : null}
    </div>
  );
}

export function CancelRun({ runId, disabled }: { runId: string; disabled: boolean }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function cancel() {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/runs/${runId}/cancel`, "POST");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  if (disabled) return null;
  return (
    <>
      <button className="button danger small" disabled={busy} onClick={cancel}>
        {busy ? "Cancelling…" : "Cancel run"}
      </button>
      {error ? <span className="badge bad">{error}</span> : null}
    </>
  );
}
