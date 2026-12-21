"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { AnswerBankEntry, CandidateProfile } from "@/lib/types";

export function AnswerBankPanel({
  profiles,
  entries,
}: {
  profiles: CandidateProfile[];
  entries: AnswerBankEntry[];
}) {
  const router = useRouter();
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [key, setKey] = useState("");
  const [category, setCategory] = useState("general");
  const [question, setQuestion] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [isSensitive, setIsSensitive] = useState(false);
  const [approve, setApprove] = useState(true);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const visible = profileId ? entries.filter((entry) => entry.profile_id === profileId) : entries;

  function edit(entry: AnswerBankEntry) {
    setProfileId(entry.profile_id);
    setKey(entry.key);
    setCategory(entry.category);
    setQuestion(entry.question ?? "");
    setAnswerText(entry.is_sensitive ? "" : entry.answer_text ?? "");
    setIsSensitive(entry.is_sensitive);
    setApprove(false);
    setNotes(entry.notes ?? "");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!profileId || !key.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson("/answer-bank", "POST", {
        profile_id: profileId,
        key: key.trim(),
        category: category.trim() || "general",
        question: question.trim() || null,
        answer_text: answerText,
        is_sensitive: isSensitive,
        approve,
        notes: notes.trim() || null,
        actor_id: "operator",
      });
      setKey("");
      setQuestion("");
      setAnswerText("");
      setIsSensitive(false);
      setApprove(true);
      setNotes("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function act(label: string, action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
      void label;
    }
  }

  return (
    <div className="stack">
      <form className="card" onSubmit={submit}>
        <div className="card-head">
          <h2>Add or update answer</h2>
          <span className="mono faint">sensitive values encrypted at rest</span>
        </div>
        <div className="card-body">
          <div className="form-grid">
            <div className="field">
              <label htmlFor="ab-profile">Profile</label>
              <select
                id="ab-profile"
                className="select"
                value={profileId}
                onChange={(event) => setProfileId(event.target.value)}
                disabled={busy}
              >
                {profiles.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="ab-key">Key</label>
              <input
                id="ab-key"
                className="input mono"
                required
                placeholder="work_authorization"
                value={key}
                onChange={(event) => setKey(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="field">
              <label htmlFor="ab-category">Category</label>
              <input
                id="ab-category"
                className="input"
                value={category}
                onChange={(event) => setCategory(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="field grow" style={{ gridColumn: "span 2" }}>
              <label htmlFor="ab-question">Question wording (optional)</label>
              <input
                id="ab-question"
                className="input"
                placeholder="Are you authorized to work in the UAE?"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="field" style={{ gridColumn: "span 2" }}>
              <label htmlFor="ab-answer">Answer value</label>
              <textarea
                id="ab-answer"
                className="textarea"
                required
                value={answerText}
                onChange={(event) => setAnswerText(event.target.value)}
                disabled={busy}
                placeholder="Only values you supply; never inferred from your name or CV."
              />
            </div>
            <div className="field">
              <label htmlFor="ab-notes">Notes</label>
              <input
                id="ab-notes"
                className="input"
                value={notes}
                onChange={(event) => setNotes(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <label className="check">
                <input
                  type="checkbox"
                  checked={isSensitive}
                  onChange={(event) => setIsSensitive(event.target.checked)}
                  disabled={busy}
                />{" "}
                Sensitive (encrypted, masked in API/dashboard)
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={approve}
                  onChange={(event) => setApprove(event.target.checked)}
                  disabled={busy}
                />{" "}
                Approve immediately for form/autopilot use
              </label>
            </div>
          </div>
          <div className="form-actions">
            <button className="button primary" type="submit" disabled={busy || !profileId || !key.trim()}>
              {busy ? "Saving…" : "Save answer"}
            </button>
            <span className="faint" style={{ fontSize: 11.5 }}>
              Changing a value increments the version and resets approval; existing packages that
              used the old version become blocked until regenerated.
            </span>
          </div>
          {error ? <div className="alert" style={{ marginTop: 12 }}>{error}</div> : null}
        </div>
      </form>

      <section className="card">
        <div className="card-head">
          <h2>Answer bank</h2>
          <span className="mono faint">{visible.length} entries</span>
        </div>
        {visible.length === 0 ? (
          <div className="card-body">
            <p className="faint">No answers yet for this profile.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Question</th>
                  <th>Category</th>
                  <th>Version</th>
                  <th>Approved</th>
                  <th>Value</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((entry) => (
                  <tr key={entry.id}>
                    <td className="mono">
                      {entry.key}
                      {entry.is_sensitive ? <span className="badge warn" style={{ marginLeft: 6 }}>sensitive</span> : null}
                      {!entry.active ? <span className="badge neutral" style={{ marginLeft: 6 }}>inactive</span> : null}
                    </td>
                    <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                      {entry.question ?? "—"}
                    </td>
                    <td className="dim">{entry.category}</td>
                    <td className="num">v{entry.version}</td>
                    <td>
                      <span className={`badge ${entry.approved ? "ok" : "warn"}`}>
                        {entry.approved ? "approved" : "needs approval"}
                      </span>
                      {entry.approved_by ? <div className="cell-sub">{entry.approved_by}</div> : null}
                    </td>
                    <td className="dim" style={{ maxWidth: 240, overflowWrap: "anywhere" }}>
                      {entry.is_sensitive
                        ? entry.has_answer
                          ? "•••••• encrypted"
                          : "—"
                        : entry.answer_text ?? "—"}
                    </td>
                    <td>
                      <div className="row" style={{ gap: 6 }}>
                        <button
                          type="button"
                          className="button ghost small"
                          disabled={busy}
                          onClick={() => edit(entry)}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="button secondary small"
                          disabled={busy || entry.approved}
                          onClick={() =>
                            act("approve", () =>
                              sendJson(`/answer-bank/${entry.id}/approve`, "POST", {
                                actor_id: "operator",
                              }),
                            )
                          }
                        >
                          Approve
                        </button>
                        <button
                          type="button"
                          className="button danger small"
                          disabled={busy || !entry.active}
                          onClick={() => {
                            if (!window.confirm(`Deactivate answer '${entry.key}'?`)) return;
                            act("deactivate", () => sendJson(`/answer-bank/${entry.id}`, "DELETE"));
                          }}
                        >
                          Deactivate
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
