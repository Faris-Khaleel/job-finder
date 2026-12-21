"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import { formatDubai } from "@/lib/format";
import type { InterviewEntry } from "@/lib/types";

export function InterviewWorkspace({
  interviews,
  applicationOptions,
}: {
  interviews: InterviewEntry[];
  applicationOptions: Array<{ id: string; label: string }>;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [month, setMonth] = useState("");
  const [applicationId, setApplicationId] = useState(applicationOptions[0]?.id ?? "");
  const [roundName, setRoundName] = useState("Technical interview");
  const [kind, setKind] = useState("video");
  const [startsAt, setStartsAt] = useState("");
  const [endsAt, setEndsAt] = useState("");
  const [location, setLocation] = useState("");
  const [meetingUrl, setMeetingUrl] = useState("");
  const [notes, setNotes] = useState("");

  const visible = month
    ? interviews.filter((row) => (row.starts_at ?? "").slice(0, 7) === month)
    : interviews;

  async function act(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await action();
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setBusy("create");
    setError(null);
    try {
      await sendJson("/interviews", "POST", {
        application_id: applicationId || null,
        round_name: roundName.trim() || null,
        kind,
        starts_at: startsAt ? new Date(startsAt).toISOString() : null,
        ends_at: endsAt ? new Date(endsAt).toISOString() : null,
        timezone: "Asia/Dubai",
        location: location.trim() || null,
        meeting_url: meetingUrl.trim() || null,
        status: "scheduled",
        source: "manual",
        confirmed_by_human: true,
        notes: notes.trim() || null,
        actor_id: "operator",
      });
      setStartsAt("");
      setEndsAt("");
      setLocation("");
      setMeetingUrl("");
      setNotes("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      {error ? <div className="alert">{error}</div> : null}

      <section className="card">
        <div className="card-head">
          <h2>Interviews</h2>
          <div className="row" style={{ gap: 8 }}>
            <label className="check" htmlFor="iv-month">
              Month
            </label>
            <input
              id="iv-month"
              className="input"
              type="month"
              value={month}
              onChange={(event) => setMonth(event.target.value)}
            />
            {month ? (
              <button type="button" className="button ghost small" onClick={() => setMonth("")}>
                Clear
              </button>
            ) : null}
          </div>
        </div>
        {visible.length === 0 ? (
          <div className="card-body">
            <p className="faint">
              No interviews{month ? " in this month" : ""}. Email interview invitations create
              suggested rows; confirm them explicitly.
            </p>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When (Asia/Dubai)</th>
                  <th>Round</th>
                  <th>Application</th>
                  <th>Status</th>
                  <th>Location / link</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((row) => (
                  <tr key={row.id}>
                    <td className="nowrap">
                      {formatDubai(row.starts_at)}
                      <div className="cell-sub">{row.timezone}</div>
                    </td>
                    <td>
                      <strong>{row.round_name ?? "Interview"}</strong>
                      <div className="cell-sub">
                        {row.kind} · source {row.source}
                      </div>
                    </td>
                    <td>
                      {row.application_id ? (
                        <Link href={`/applications/${row.application_id}`} className="link">
                          Open application
                        </Link>
                      ) : (
                        <span className="faint">unlinked</span>
                      )}
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          row.status === "completed"
                            ? "ok"
                            : row.status === "suggested" || !row.confirmed_by_human
                              ? "warn"
                              : "info"
                        }`}
                      >
                        {row.status}
                      </span>
                      <div className="cell-sub">
                        {row.confirmed_by_human ? "human confirmed" : "suggested · unconfirmed"}
                      </div>
                    </td>
                    <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                      {row.location ?? "—"}
                      {row.meeting_url ? (
                        <div>
                          <a className="link" href={row.meeting_url} target="_blank" rel="noreferrer">
                            meeting link ↗
                          </a>
                        </div>
                      ) : null}
                    </td>
                    <td>
                      <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                        {!row.confirmed_by_human ? (
                          <button
                            type="button"
                            className="button primary small"
                            disabled={busy !== null}
                            onClick={() =>
                              act(`confirm-${row.id}`, () =>
                                sendJson(`/interviews/${row.id}`, "PATCH", {
                                  confirmed_by_human: true,
                                  status: "scheduled",
                                  actor_id: "operator",
                                }),
                              )
                            }
                          >
                            Confirm
                          </button>
                        ) : null}
                        {row.status !== "completed" ? (
                          <button
                            type="button"
                            className="button secondary small"
                            disabled={busy !== null}
                            onClick={() =>
                              act(`complete-${row.id}`, () =>
                                sendJson(`/interviews/${row.id}`, "PATCH", {
                                  status: "completed",
                                  actor_id: "operator",
                                }),
                              )
                            }
                          >
                            Mark completed
                          </button>
                        ) : null}
                        <a
                          className="button ghost small"
                          href={`/api/proxy/interviews/${row.id}.ics`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          ICS
                        </a>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-head">
          <h2>Add interview</h2>
          <span className="mono faint">Asia/Dubai</span>
        </div>
        <div className="card-body">
          <form onSubmit={create}>
            <div className="form-grid">
              <div className="field grow">
                <label htmlFor="iv-app">Application</label>
                <select
                  id="iv-app"
                  className="select"
                  value={applicationId}
                  onChange={(event) => setApplicationId(event.target.value)}
                  disabled={busy !== null}
                >
                  <option value="">No application</option>
                  {applicationOptions.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="iv-round">Round name</label>
                <input
                  id="iv-round"
                  className="input"
                  value={roundName}
                  onChange={(event) => setRoundName(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="field">
                <label htmlFor="iv-kind">Kind</label>
                <select
                  id="iv-kind"
                  className="select"
                  value={kind}
                  onChange={(event) => setKind(event.target.value)}
                  disabled={busy !== null}
                >
                  <option value="video">video</option>
                  <option value="phone">phone</option>
                  <option value="onsite">onsite</option>
                  <option value="take_home">take_home</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="iv-start">Starts</label>
                <input
                  id="iv-start"
                  className="input"
                  type="datetime-local"
                  value={startsAt}
                  onChange={(event) => setStartsAt(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="field">
                <label htmlFor="iv-end">Ends</label>
                <input
                  id="iv-end"
                  className="input"
                  type="datetime-local"
                  value={endsAt}
                  onChange={(event) => setEndsAt(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="field">
                <label htmlFor="iv-location">Location</label>
                <input
                  id="iv-location"
                  className="input"
                  value={location}
                  onChange={(event) => setLocation(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="field grow">
                <label htmlFor="iv-url">Meeting URL</label>
                <input
                  id="iv-url"
                  className="input"
                  type="url"
                  value={meetingUrl}
                  onChange={(event) => setMeetingUrl(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
              <div className="field grow">
                <label htmlFor="iv-notes">Notes</label>
                <input
                  id="iv-notes"
                  className="input"
                  value={notes}
                  onChange={(event) => setNotes(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
            </div>
            <div className="form-actions">
              <button className="button primary" type="submit" disabled={busy !== null}>
                {busy === "create" ? "Saving…" : "Add interview"}
              </button>
            </div>
          </form>
        </div>
      </section>
    </div>
  );
}
