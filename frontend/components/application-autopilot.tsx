"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { sendJson } from "@/lib/client";
import type {
  ApplicationSubmission,
  OutreachEntry,
} from "@/lib/types";

function toneForStatus(status: string | null | undefined): string {
  switch (status) {
    case "submitted":
    case "succeeded":
    case "approved":
      return "ok";
    case "submission_uncertain":
    case "uncertain":
    case "manual_handoff":
      return "warn";
    case "blocked":
    case "failed":
    case "rejected":
      return "bad";
    default:
      return "neutral";
  }
}

export function ApplicationAutopilotPanel({
  applicationId,
  submission,
  outreach,
  profileMode,
}: {
  applicationId: string;
  submission: ApplicationSubmission;
  outreach: OutreachEntry[];
  profileMode: string | null;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [channel, setChannel] = useState("");
  const [mode, setMode] = useState(profileMode === "autopilot" ? "autopilot" : "approval");
  const packageRow = submission.package;
  const [coverLetter, setCoverLetter] = useState(packageRow?.cover_letter_md ?? "");
  const [introduction, setIntroduction] = useState(packageRow?.introduction ?? "");
  const [recruiterMessage, setRecruiterMessage] = useState(packageRow?.recruiter_message ?? "");
  const [manualRef, setManualRef] = useState("");
  const [manualNote, setManualNote] = useState("");
  const [reconcileDecision, setReconcileDecision] = useState("keep");
  const [reconcileRef, setReconcileRef] = useState("");
  const [reconcileNote, setReconcileNote] = useState("");

  // Sync editable package text when a new package version arrives from the server.
  useEffect(() => {
    setCoverLetter(packageRow?.cover_letter_md ?? "");
    setIntroduction(packageRow?.introduction ?? "");
    setRecruiterMessage(packageRow?.recruiter_message ?? "");
  }, [packageRow?.id, packageRow?.version, packageRow?.content_hash, packageRow?.cover_letter_md, packageRow?.introduction, packageRow?.recruiter_message]);

  async function act(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      const response = await action();
      if (response && typeof response === "object") {
        setResult(response as Record<string, unknown>);
      }
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  const status = submission.submission_status;

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <span className={`badge ${toneForStatus(status)}`}>
          submission: {(status ?? "none").replace(/_/g, " ")}
        </span>
        {submission.submission_channel ? (
          <span className="chip mono">channel: {submission.submission_channel}</span>
        ) : null}
        {submission.submission_confirmation_ref ? (
          <span className="chip mono">ref: {submission.submission_confirmation_ref}</span>
        ) : null}
        <span className={`badge ${submission.autopilot_enabled ? "warn" : "neutral"}`}>
          policy autopilot: {submission.autopilot_enabled ? "on" : "off"}
        </span>
        <span className={`badge ${submission.emergency_stop ? "bad" : "ok"}`}>
          emergency stop: {submission.emergency_stop ? "ACTIVE" : "off"}
        </span>
        <span className="chip mono">profile mode: {submission.profile_mode ?? "—"}</span>
      </div>
      {submission.submission_note ? (
        <div className="notice">{submission.submission_note}</div>
      ) : null}

      {error ? <div className="alert">{error}</div> : null}
      {result ? (
        <div className="notice mono" style={{ fontSize: 11, overflowWrap: "anywhere" }}>
          {JSON.stringify(result).slice(0, 900)}
        </div>
      ) : null}

      <section className="card" style={{ background: "var(--surface-softer)" }}>
        <div className="card-head">
          <h2>Application package</h2>
          <span className="mono faint">
            {packageRow
              ? `v${packageRow.version} · ${packageRow.status} · ${packageRow.fresh ? "hash bound" : "STALE"}`
              : "not generated"}
          </span>
        </div>
        <div className="card-body stack" style={{ gap: 12 }}>
          {!packageRow ? (
            <>
              <p className="faint">
                Generate a deterministic, fact-gated package from the profile, base CV and job. Mandatory
                questions must be answered from approved answer-bank entries.
              </p>
              <div>
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy !== null}
                  onClick={() =>
                    act("package", () =>
                      sendJson(`/applications/${applicationId}/package`, "POST", {
                        actor_id: "operator",
                      }),
                    )
                  }
                >
                  {busy === "package" ? "Generating…" : "Generate package"}
                </button>
              </div>
            </>
          ) : (
            <>
              <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <span className={`badge ${packageRow.fact_check?.passed ? "ok" : "bad"}`}>
                  fact gate: {packageRow.fact_check?.passed ? "passed" : "failed"}
                </span>
                <span className="chip mono">hash {packageRow.content_hash.slice(0, 12)}…</span>
                {packageRow.cv ? (
                  <span className={`badge ${packageRow.cv.approved_for_autopilot ? "ok" : "warn"}`}>
                    CV: {packageRow.cv.name} ·{" "}
                    {packageRow.cv.approved_for_autopilot ? "autopilot approved" : "not autopilot approved"}
                  </span>
                ) : (
                  <span className="badge warn">no CV</span>
                )}
                {packageRow.approved_by ? (
                  <span className="cell-sub">approved by {packageRow.approved_by}</span>
                ) : null}
              </div>
              {packageRow.fact_check && (packageRow.fact_check.new_numbers?.length || packageRow.fact_check.unsupported_skills?.length) ? (
                <div className="alert">
                  {packageRow.fact_check.new_numbers?.length ? (
                    <div>Unsupported numbers: {packageRow.fact_check.new_numbers.join(", ")}</div>
                  ) : null}
                  {packageRow.fact_check.unsupported_skills?.length ? (
                    <div>Unsupported skills: {packageRow.fact_check.unsupported_skills.join(", ")}</div>
                  ) : null}
                </div>
              ) : null}

              <div className="field">
                <label htmlFor="pkg-cover">Cover letter</label>
                <textarea
                  id="pkg-cover"
                  className="textarea"
                  style={{ minHeight: 130 }}
                  value={coverLetter}
                  onChange={(event) => setCoverLetter(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="pkg-intro">Introduction</label>
                  <textarea
                    id="pkg-intro"
                    className="textarea"
                    value={introduction}
                    onChange={(event) => setIntroduction(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
                <div className="field">
                  <label htmlFor="pkg-recruiter">Recruiter message</label>
                  <textarea
                    id="pkg-recruiter"
                    className="textarea"
                    value={recruiterMessage}
                    onChange={(event) => setRecruiterMessage(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
              </div>
              <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy !== null}
                  onClick={() =>
                    act("edit", () =>
                      sendJson(`/applications/${applicationId}/package`, "PATCH", {
                        cover_letter_md: coverLetter,
                        introduction,
                        recruiter_message: recruiterMessage,
                        actor_id: "operator",
                      }),
                    )
                  }
                >
                  {busy === "edit" ? "Saving…" : "Save as new package version"}
                </button>
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy !== null || packageRow.status === "approved" || !packageRow.fact_check?.passed || !packageRow.fresh}
                  onClick={() =>
                    act("approve", () =>
                      sendJson(`/applications/${applicationId}/approve`, "POST", {
                        package_id: packageRow.id,
                        actor_id: "operator",
                      }),
                    )
                  }
                >
                  {busy === "approve" ? "Approving…" : "Approve package & bind hash"}
                </button>
                <button
                  type="button"
                  className="button danger small"
                  disabled={busy !== null}
                  onClick={() => {
                    const reason = window.prompt("Reason for rejecting the package?") ?? "";
                    if (!reason.trim()) return;
                    act("reject-package", () =>
                      sendJson(`/applications/${applicationId}/package/reject`, "POST", {
                        package_id: packageRow.id,
                        reason,
                        actor_id: "operator",
                      }),
                    );
                  }}
                >
                  Reject package
                </button>
              </div>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Field</th>
                      <th>Question</th>
                      <th>Required</th>
                      <th>Status</th>
                      <th>Answer snapshot</th>
                    </tr>
                  </thead>
                  <tbody>
                    {packageRow.answers.map((item) => (
                      <tr key={item.field_key}>
                        <td className="mono">{item.field_key}</td>
                        <td className="dim">{item.question_text}</td>
                        <td>{item.required ? "yes" : "no"}</td>
                        <td>
                          <span
                            className={`badge ${
                              item.status === "matched" ? "ok" : item.required ? "warn" : "neutral"
                            }`}
                          >
                            {item.status.replace(/_/g, " ")}
                          </span>
                        </td>
                        <td className="dim mono" style={{ fontSize: 11 }}>
                          {item.is_sensitive
                            ? item.has_sensitive_value
                              ? "encrypted · decrypted only at submission"
                              : "missing sensitive answer"
                            : item.value_preview || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </section>

      <section className="card" style={{ background: "var(--surface-softer)" }}>
        <div className="card-head">
          <h2>Submit / handoff</h2>
          <span className="mono faint">gated · evidence-first</span>
        </div>
        <div className="card-body stack" style={{ gap: 12 }}>
          {status === "manual_handoff" ? (
            <>
              <div className="notice">
                Manual handoff is prepared. Submit on the original posting, then record the
                confirmation below. No automated submission happened.
              </div>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="manual-ref">Confirmation reference</label>
                  <input
                    id="manual-ref"
                    className="input"
                    value={manualRef}
                    onChange={(event) => setManualRef(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
                <div className="field grow">
                  <label htmlFor="manual-note">Note</label>
                  <input
                    id="manual-note"
                    className="input"
                    value={manualNote}
                    onChange={(event) => setManualNote(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
              </div>
              <div>
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy !== null || (!manualRef.trim() && !manualNote.trim())}
                  onClick={() =>
                    act("manual-confirm", () =>
                      sendJson(`/applications/${applicationId}/manual-handoff/confirm`, "POST", {
                        confirmation_ref: manualRef.trim() || null,
                        note: manualNote.trim() || null,
                        actor_id: "operator",
                      }),
                    )
                  }
                >
                  {busy === "manual-confirm" ? "Recording…" : "Confirm manual submission"}
                </button>
              </div>
            </>
          ) : null}
          {status === "submission_uncertain" ? (
            <>
              <div className="alert">
                Submission outcome is uncertain. No automatic retry will happen. Reconcile using
                positive evidence before retrying.
              </div>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="reconcile-decision">Reconcile decision</label>
                  <select
                    id="reconcile-decision"
                    className="select"
                    value={reconcileDecision}
                    onChange={(event) => setReconcileDecision(event.target.value)}
                    disabled={busy !== null}
                  >
                    <option value="keep">Keep uncertain</option>
                    <option value="submitted">Confirmed submitted</option>
                    <option value="retry">Confirmed not received — allow retry</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="reconcile-ref">Confirmation reference</label>
                  <input
                    id="reconcile-ref"
                    className="input"
                    value={reconcileRef}
                    onChange={(event) => setReconcileRef(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
                <div className="field grow">
                  <label htmlFor="reconcile-note">Note</label>
                  <input
                    id="reconcile-note"
                    className="input"
                    value={reconcileNote}
                    onChange={(event) => setReconcileNote(event.target.value)}
                    disabled={busy !== null}
                  />
                </div>
              </div>
              <div>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy !== null}
                  onClick={() =>
                    act("reconcile", () =>
                      sendJson(`/applications/${applicationId}/reconcile`, "POST", {
                        decision: reconcileDecision,
                        confirmation_ref: reconcileRef.trim() || null,
                        note: reconcileNote.trim() || null,
                        actor_id: "operator",
                      }),
                    )
                  }
                >
                  {busy === "reconcile" ? "Reconciling…" : "Apply reconciliation"}
                </button>
              </div>
            </>
          ) : null}
          {status !== "submitted" && status !== "submission_uncertain" ? (
            <>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="submit-channel">Channel</label>
                  <select
                    id="submit-channel"
                    className="select"
                    value={channel}
                    onChange={(event) => setChannel(event.target.value)}
                    disabled={busy !== null}
                  >
                    <option value="">Auto (email → form → manual)</option>
                    <option value="manual">Manual handoff only</option>
                    <option value="email">Email application (SMTP)</option>
                    <option value="web_form">Web form (Playwright, allowlisted hosts)</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="submit-mode">Mode</label>
                  <select
                    id="submit-mode"
                    className="select"
                    value={mode}
                    onChange={(event) => setMode(event.target.value)}
                    disabled={busy !== null}
                  >
                    <option value="approval">approval (human-approved package)</option>
                    <option value="autopilot">autopilot (full gate truth table)</option>
                  </select>
                </div>
              </div>
              <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="button primary small"
                  disabled={busy !== null}
                  onClick={() => {
                    const warning =
                      mode === "autopilot"
                        ? "Submit through the autopilot gate? This can send an email or submit a form if every gate passes."
                        : "Submit this application through the selected channel?";
                    if (!window.confirm(warning)) return;
                    act("submit", () =>
                      sendJson(`/applications/${applicationId}/submit`, "POST", {
                        channel: channel || null,
                        mode,
                        actor_id: "operator",
                      }),
                    );
                  }}
                >
                  {busy === "submit" ? "Submitting…" : "Submit application"}
                </button>
                <span className="faint" style={{ fontSize: 11.5 }}>
                  Gate snapshot is audited before any outbound request. Uncertain outcomes are never
                  retried automatically.
                </span>
              </div>
            </>
          ) : null}

          {submission.attempts.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Attempt</th>
                    <th>Channel</th>
                    <th>State</th>
                    <th>Started</th>
                    <th>Error</th>
                    <th>Confirmation</th>
                  </tr>
                </thead>
                <tbody>
                  {submission.attempts.map((attempt) => (
                    <tr key={attempt.id}>
                      <td className="mono">#{attempt.attempt_no} {attempt.id.slice(0, 8)}</td>
                      <td>
                        <span className="mono">{attempt.channel}</span>
                        <div className="cell-sub">{attempt.adapter}</div>
                      </td>
                      <td>
                        <span className={`badge ${toneForStatus(attempt.state)}`}>{attempt.state}</span>
                      </td>
                      <td className="dim nowrap">{attempt.started_at ?? "—"}</td>
                      <td className="dim" style={{ maxWidth: 220, overflowWrap: "anywhere" }}>
                        {attempt.error_code ? <div className="mono">{attempt.error_code}</div> : null}
                        {attempt.error_message ?? "—"}
                      </td>
                      <td className="mono dim">{attempt.confirmation_ref ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {submission.evidence.length > 0 ? (
            <div>
              <h3 style={{ marginBottom: 8 }}>Evidence artifacts</h3>
              <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                {submission.evidence.map((artifact) => (
                  <span className="chip mono" key={artifact.id} title={artifact.path ?? undefined}>
                    {artifact.kind} · {artifact.sha256?.slice(0, 10) ?? "no-hash"} ·{" "}
                    {artifact.bytes ?? 0} B
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </section>

      <section className="card" style={{ background: "var(--surface-softer)" }}>
        <div className="card-head">
          <h2>Recruiter outreach</h2>
          <span className="mono faint">approval required before every send</span>
        </div>
        <div className="card-body stack" style={{ gap: 12 }}>
          <div>
            <button
              type="button"
              className="button secondary small"
              disabled={busy !== null}
              onClick={() =>
                act("outreach", () =>
                  sendJson(`/applications/${applicationId}/outreach-drafts`, "POST", {
                    actor_id: "operator",
                  }),
                )
              }
            >
              {busy === "outreach" ? "Drafting…" : "Generate outreach drafts (top 2 approved contacts)"}
            </button>
          </div>
          {outreach.length === 0 ? (
            <p className="faint">
              No outreach drafts. Contacts must be approved for outreach with an exportable email
              (published, provider-verified or domain-validated; inferred addresses never appear).
            </p>
          ) : (
            outreach.map((contact) => (
              <div key={contact.id} className="card" style={{ background: "var(--panel)" }}>
                <div className="card-body tight stack" style={{ gap: 8 }}>
                  <div className="spread">
                    <div>
                      <strong>{contact.person_name ?? "Contact"}</strong>
                      <span className="cell-sub"> · {contact.person_title ?? "—"} · {contact.role_type ?? "other"}</span>
                    </div>
                    <span
                      className={`badge ${
                        contact.status === "contacted" || contact.status === "responded"
                          ? "ok"
                          : contact.approved_by
                            ? "info"
                            : "warn"
                      }`}
                    >
                      {contact.status}
                      {contact.approved_by ? " · approved" : " · needs approval"}
                    </span>
                  </div>
                  {contact.draft_text ? (
                    <textarea className="textarea" readOnly value={contact.draft_text} />
                  ) : null}
                  <div className="row" style={{ gap: 8 }}>
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={busy !== null || contact.status !== "planned" || Boolean(contact.approved_by)}
                      onClick={() =>
                        act(`approve-${contact.id}`, () =>
                          sendJson(`/outreach/${contact.id}/approve`, "POST", {
                            actor_id: "operator",
                          }),
                        )
                      }
                    >
                      Approve outreach
                    </button>
                    <button
                      type="button"
                      className="button primary small"
                      disabled={busy !== null || contact.status !== "planned" || !contact.approved_by}
                      onClick={() =>
                        act(`send-${contact.id}`, () =>
                          sendJson(`/outreach/${contact.id}/send`, "POST", {
                            actor_id: "operator",
                          }),
                        )
                      }
                    >
                      Send outreach
                    </button>
                    {contact.sent_message_id ? (
                      <span className="cell-sub mono">sent {contact.sent_message_id}</span>
                    ) : null}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}
