"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import { CheckIcon, XIcon } from "./icons";

type Decision = "approved" | "rejected" | "needs_info";

const DECISIONS: Array<{ value: Decision; label: string; className: string }> = [
  { value: "approved", label: "Approve for manual handoff", className: "button primary small" },
  { value: "needs_info", label: "Needs info", className: "button secondary small" },
  { value: "rejected", label: "Reject / skip", className: "button danger small" },
];

export function ApprovalActions({
  applicationId,
  approvalStatus,
  decisionLocked,
}: {
  applicationId: string;
  approvalStatus: string;
  decisionLocked: boolean;
}) {
  const router = useRouter();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);

  const locked = decisionLocked || approvalStatus === "approved" || approvalStatus === "rejected";

  async function decide(decision: Decision) {
    if (reason.trim() === "" && decision !== "approved") {
      setError(`Add a short reason before marking this as ${decision.replace("_", " ")}.`);
      return;
    }
    setBusy(decision);
    setError(null);
    try {
      await sendJson(`/applications/${applicationId}`, "PATCH", {
        decision,
        decision_reason: reason.trim() || null,
        actor_id: "operator",
      });
      setReason("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  if (locked) {
    return (
      <div className="notice">
        This decision is locked ({approvalStatus.replace(/_/g, " ")}). Automated re-scoring cannot
        overwrite a human decision.
      </div>
    );
  }

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div className="field">
        <label htmlFor={`reason-${applicationId}`}>Decision note / reason</label>
        <input
          id={`reason-${applicationId}`}
          className="input"
          placeholder="e.g. strong fit, apply manually with tailored CV; or skip: role is on-site outside targets"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          disabled={busy !== null}
        />
      </div>
      <div className="row" style={{ gap: 8 }}>
        {DECISIONS.map((item) => (
          <button
            key={item.value}
            type="button"
            className={item.className}
            disabled={busy !== null}
            onClick={() => decide(item.value)}
          >
            {item.value === "approved" ? <CheckIcon width={12} height={12} /> : null}
            {item.value === "rejected" ? <XIcon width={12} height={12} /> : null}
            {busy === item.value ? "Saving…" : item.label}
          </button>
        ))}
        <span className="faint mono" style={{ fontSize: 10.5 }}>
          approve = manual handoff only · nothing is submitted or sent
        </span>
      </div>
      {error ? <div className="alert">{error}</div> : null}
    </div>
  );
}
