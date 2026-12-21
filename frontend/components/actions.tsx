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

export function JobActions({ jobId }: { jobId: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(action: "score" | "contacts") {
    setBusy(action);
    setError(null);
    try {
      await sendJson(`/jobs/${jobId}/${action === "score" ? "score" : "contacts/score"}`, "POST", {});
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <span className="row" style={{ gap: 8, flexWrap: "wrap" }}>
      <button className="button secondary small" disabled={busy !== null} onClick={() => run("score")}>
        {busy === "score" ? "Scoring…" : "Score matches"}
      </button>
      <button className="button secondary small" disabled={busy !== null} onClick={() => run("contacts")}>
        {busy === "contacts" ? "Ranking…" : "Rank contacts"}
      </button>
      {error ? <span className="badge bad">{error}</span> : null}
    </span>
  );
}

export function StartApplicationButton({
  jobId,
  profileId,
  cvId,
}: {
  jobId: string;
  profileId: string | null;
  cvId: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const created = await sendJson<{ id: string }>("/applications", "POST", {
        job_id: jobId,
        profile_id: profileId,
        cv_id: cvId,
        status: "shortlisted",
      });
      router.push(`/applications/${created.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
      setBusy(false);
    }
  }

  return (
    <span className="row" style={{ gap: 8 }}>
      <button className="button primary small" disabled={busy} onClick={start}>
        {busy ? "Tracking…" : "Track application"}
      </button>
      {error ? <span className="badge bad">{error}</span> : null}
    </span>
  );
}

const APPLICATION_STATUSES = [
  "discovered",
  "shortlisted",
  "not_relevant",
  "ready_to_apply",
  "applied",
  "contacted_recruiter",
  "follow_up_required",
  "interview_scheduled",
  "rejected",
  "offer_received",
  "closed",
  "expired",
];

function localInputValue(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

export function ApplicationControls({
  applicationId,
  status,
  notes,
  followUpAt,
}: {
  applicationId: string;
  status: string;
  notes: string | null;
  followUpAt: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [nextStatus, setNextStatus] = useState(status);
  const [nextNotes, setNextNotes] = useState(notes ?? "");
  const [nextFollowUp, setNextFollowUp] = useState(localInputValue(followUpAt));
  const [note, setNote] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const payload: Record<string, unknown> = {};
      if (nextStatus !== status) payload.status = nextStatus;
      if (nextNotes !== (notes ?? "")) payload.notes = nextNotes;
      if (nextFollowUp !== localInputValue(followUpAt)) {
        payload.follow_up_at = nextFollowUp ? new Date(nextFollowUp).toISOString() : null;
      }
      if (note.trim()) payload.note = note.trim();
      if (Object.keys(payload).length === 0) {
        setBusy(false);
        return;
      }
      await sendJson(`/applications/${applicationId}`, "PATCH", payload);
      setNote("");
      setSaved(true);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <div className="form-grid">
        <div className="field">
          <label htmlFor="app-status">Status</label>
          <select
            id="app-status"
            className="select"
            value={nextStatus}
            onChange={(event) => setNextStatus(event.target.value)}
          >
            {APPLICATION_STATUSES.map((item) => (
              <option key={item} value={item}>
                {item.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="app-followup">Follow-up due</label>
          <input
            id="app-followup"
            className="input"
            type="datetime-local"
            value={nextFollowUp}
            onChange={(event) => setNextFollowUp(event.target.value)}
          />
        </div>
        <div className="field grow">
          <label htmlFor="app-note">History note (optional)</label>
          <input
            id="app-note"
            className="input"
            placeholder="e.g. recruiter replied, interview booked"
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </div>
      </div>
      <div className="field" style={{ marginTop: 12 }}>
        <label htmlFor="app-notes">Private notes</label>
        <textarea
          id="app-notes"
          className="textarea"
          value={nextNotes}
          onChange={(event) => setNextNotes(event.target.value)}
        />
      </div>
      <div className="form-actions">
        <button className="button primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : "Update application"}
        </button>
        {saved ? <span className="badge ok">saved</span> : null}
        <span className="faint mono" style={{ fontSize: 10.5 }}>
          every change appends an event; nothing is sent
        </span>
      </div>
      {error ? <div className="alert" style={{ marginTop: 12 }}>{error}</div> : null}
    </form>
  );
}

export function CompanyAutomationToggle({
  companyId,
  allowed,
  blockReason,
  allowedBy,
}: {
  companyId: string;
  allowed: boolean;
  blockReason: string | null;
  allowedBy: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    let reason: string | null = null;
    if (allowed) {
      reason = window.prompt("Reason for disabling automated submission/outreach for this company?") ?? "";
      if (!reason.trim()) return;
    } else if (
      !window.confirm(
        "Allow automated application submission/outreach for this company? Every autopilot gate (CV approval, answers, caps, email policy) must still pass.",
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/companies/${companyId}/automation-permission`, "POST", {
        allowed: !allowed,
        reason: reason?.trim() || null,
        actor_id: "operator",
      });
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="row" style={{ gap: 8 }}>
      <span className={`badge ${allowed ? "ok" : "neutral"}`}>
        automation permission: {allowed ? "allowed" : "not allowed"}
      </span>
      <button type="button" className={`button small ${allowed ? "danger" : "secondary"}`} disabled={busy} onClick={toggle}>
        {busy ? "Saving…" : allowed ? "Disable automation" : "Allow automation"}
      </button>
      {allowedBy ? <span className="cell-sub">by {allowedBy}</span> : null}
      {!allowed && blockReason ? <span className="cell-sub">{blockReason}</span> : null}
      {error ? <span className="badge bad">{error}</span> : null}
    </span>
  );
}
