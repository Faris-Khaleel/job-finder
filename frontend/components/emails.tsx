"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { EmailAccount, EmailThreadEntry } from "@/lib/types";

const CATEGORIES = [
  "application_confirmation",
  "recruiter_reply",
  "interview_invitation",
  "assessment_request",
  "rejection",
  "offer",
  "information_request",
  "other",
];

function categoryTone(category: string | null): string {
  if (!category) return "neutral";
  if (category === "offer" || category === "application_confirmation") return "ok";
  if (category === "interview_invitation") return "info";
  if (category === "recruiter_reply" || category === "information_request" || category === "assessment_request") return "warn";
  if (category === "rejection") return "bad";
  return "neutral";
}

export function EmailWorkspace({
  threads,
  accounts,
  applicationOptions,
}: {
  threads: EmailThreadEntry[];
  accounts: EmailAccount[];
  applicationOptions: Array<{ id: string; label: string }>;
}) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [provider, setProvider] = useState("imap");
  const [emailAddress, setEmailAddress] = useState("");
  const [configText, setConfigText] = useState(
    JSON.stringify(
      {
        host: "imap.example.com",
        port: 993,
        username: "",
        password: "",
        smtp_host: "smtp.example.com",
        smtp_port: 587,
        mailbox: "INBOX",
        use_ssl: true,
        smtp_use_tls: true,
      },
      null,
      2,
    ),
  );
  const [oauthUrl, setOauthUrl] = useState<string | null>(null);
  const [filterCategory, setFilterCategory] = useState("");
  const [filterNeedsReply, setFilterNeedsReply] = useState(false);
  const [classifyChoice, setClassifyChoice] = useState<Record<string, string>>({});
  const [linkChoice, setLinkChoice] = useState<Record<string, string>>({});

  const visibleThreads = threads.filter((thread) => {
    if (filterCategory && thread.classification !== filterCategory) return false;
    if (filterNeedsReply && !thread.needs_reply) return false;
    return true;
  });

  async function act(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    setNotice(null);
    try {
      const response = await action();
      if (response && typeof response === "object") {
        setNotice(JSON.stringify(response).slice(0, 400));
      }
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  async function connect(event: React.FormEvent) {
    event.preventDefault();
    setBusy("connect");
    setError(null);
    setNotice(null);
    setOauthUrl(null);
    try {
      const payload: Record<string, unknown> = {
        provider,
        email_address: emailAddress.trim(),
        actor_id: "operator",
      };
      if (provider === "imap" || provider === "smtp") {
        let config: Record<string, unknown>;
        try {
          config = JSON.parse(configText);
        } catch {
          throw new Error("Config must be valid JSON.");
        }
        payload.config = config;
      }
      const response = await sendJson<Record<string, unknown>>("/email/accounts/connect", "POST", payload);
      if (response.authorization_url) {
        setOauthUrl(String(response.authorization_url));
        setNotice("Open the authorization URL to finish connecting the account.");
      } else {
        setEmailAddress("");
        router.refresh();
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      {error ? <div className="alert">{error}</div> : null}
      {notice ? <div className="notice mono" style={{ overflowWrap: "anywhere" }}>{notice}</div> : null}
      {oauthUrl ? (
        <div className="alert">
          <a className="link" href={oauthUrl} target="_blank" rel="noreferrer">
            Open OAuth authorization ↗
          </a>
        </div>
      ) : null}

      <section className="card">
        <div className="card-head">
          <h2>Email accounts</h2>
          <span className="mono faint">{accounts.length} connected</span>
        </div>
        <div className="card-body stack" style={{ gap: 14 }}>
          <form onSubmit={connect}>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="email-provider">Provider</label>
                <select
                  id="email-provider"
                  className="select"
                  value={provider}
                  onChange={(event) => setProvider(event.target.value)}
                  disabled={busy !== null}
                >
                  <option value="imap">IMAP + SMTP</option>
                  <option value="gmail">Gmail (OAuth)</option>
                  <option value="microsoft">Microsoft 365 (OAuth)</option>
                </select>
              </div>
              <div className="field grow">
                <label htmlFor="email-address">Email address</label>
                <input
                  id="email-address"
                  className="input"
                  type="email"
                  required
                  value={emailAddress}
                  onChange={(event) => setEmailAddress(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
            </div>
            {provider === "imap" || provider === "smtp" ? (
              <div className="field" style={{ marginTop: 12 }}>
                <label htmlFor="email-config">IMAP/SMTP config JSON (stored encrypted; never returned)</label>
                <textarea
                  id="email-config"
                  className="textarea mono"
                  style={{ fontSize: 11.5, minHeight: 140 }}
                  value={configText}
                  onChange={(event) => setConfigText(event.target.value)}
                  disabled={busy !== null}
                />
              </div>
            ) : (
              <p className="faint" style={{ marginTop: 10 }}>
                Gmail/Microsoft OAuth requires client credentials configured in the API environment
                (<span className="mono">GMAIL_CLIENT_ID</span> / <span className="mono">MICROSOFT_CLIENT_ID</span>).
                The returned URL completes the callback and stores tokens encrypted.
              </p>
            )}
            <div className="form-actions">
              <button className="button primary" type="submit" disabled={busy !== null || !emailAddress.trim()}>
                {busy === "connect" ? "Connecting…" : provider === "imap" ? "Connect IMAP account" : "Start OAuth"}
              </button>
            </div>
          </form>
          {accounts.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Account</th>
                    <th>Provider</th>
                    <th>Last sync</th>
                    <th>Last error</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {accounts.map((account) => (
                    <tr key={account.id}>
                      <td className="mono">{account.email_address}</td>
                      <td>{account.provider}</td>
                      <td className="dim nowrap">{account.last_sync_at ?? "never"}</td>
                      <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                        {account.last_error ?? "—"}
                      </td>
                      <td>
                        <div className="row" style={{ gap: 6 }}>
                          <button
                            type="button"
                            className="button secondary small"
                            disabled={busy !== null}
                            onClick={() =>
                              act(`sync-${account.id}`, () =>
                                sendJson(`/email/accounts/${account.id}/sync`, "POST", {}),
                              )
                            }
                          >
                            {busy === `sync-${account.id}` ? "Syncing…" : "Sync now"}
                          </button>
                          <button
                            type="button"
                            className="button danger small"
                            disabled={busy !== null}
                            onClick={() => {
                              if (!window.confirm("Disconnect and delete stored tokens?")) return;
                              act(`delete-${account.id}`, () =>
                                sendJson(`/email/accounts/${account.id}`, "DELETE"),
                              );
                            }}
                          >
                            Disconnect
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <h2>Threads</h2>
          <div className="row" style={{ gap: 8 }}>
            <select
              className="select"
              value={filterCategory}
              onChange={(event) => setFilterCategory(event.target.value)}
            >
              <option value="">All classifications</option>
              {CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {category.replace(/_/g, " ")}
                </option>
              ))}
            </select>
            <label className="check">
              <input
                type="checkbox"
                checked={filterNeedsReply}
                onChange={(event) => setFilterNeedsReply(event.target.checked)}
              />{" "}
              needs reply
            </label>
          </div>
        </div>
        <div className="card-body stack" style={{ gap: 14 }}>
          {visibleThreads.length === 0 ? (
            <p className="faint">
              No threads match. Connect an account and run a sync; local-only classification runs
              after fetching.
            </p>
          ) : (
            visibleThreads.map((thread) => (
              <div key={thread.id} className="card" style={{ background: "var(--surface-softer)" }}>
                <div className="card-body stack" style={{ gap: 10 }}>
                  <div className="spread" style={{ alignItems: "flex-start" }}>
                    <div>
                      <strong>{thread.subject || "(no subject)"}</strong>
                      <div className="cell-sub">
                        {thread.participants.join(", ") || "—"} ·{" "}
                        {thread.company_name ? `${thread.company_name} · ${thread.job_title ?? ""}` : "unlinked"}
                      </div>
                    </div>
                    <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      <span className={`badge ${categoryTone(thread.classification)}`}>
                        {thread.classification?.replace(/_/g, " ") ?? "unclassified"}
                      </span>
                      <span className="badge neutral">{thread.classification_status}</span>
                      <span className="badge neutral">link: {thread.link_status}</span>
                      {thread.needs_reply ? <span className="badge warn">needs reply</span> : null}
                    </div>
                  </div>

                  {thread.messages.map((message) => (
                    <div
                      key={message.id}
                      style={{
                        borderLeft: "2px solid var(--line-strong)",
                        paddingLeft: 10,
                      }}
                    >
                      <div className="cell-sub">
                        {message.direction === "inbound" ? "from" : "to"} {message.from_address} ·{" "}
                        {message.received_at ?? message.sent_at ?? "—"}
                        {message.classification ? (
                          <>
                            {" "}
                            · <span className="mono">{message.classification.category}</span>
                          </>
                        ) : null}
                        {Object.keys(message.untrusted_flags ?? {}).length > 0 ? (
                          <span className="badge warn" style={{ marginLeft: 6 }}>
                            untrusted pattern flagged
                          </span>
                        ) : null}
                      </div>
                      <p className="subtle" style={{ whiteSpace: "pre-wrap", margin: "4px 0 0" }}>
                        {(message.body_text || message.snippet || "").slice(0, 1800)}
                      </p>
                    </div>
                  ))}

                  <div className="form-grid">
                    <div className="field">
                      <label htmlFor={`classify-${thread.id}`}>Human classification (locked)</label>
                      <div className="row" style={{ gap: 6 }}>
                        <select
                          id={`classify-${thread.id}`}
                          className="select"
                          value={classifyChoice[thread.id] ?? thread.classification ?? "other"}
                          onChange={(event) =>
                            setClassifyChoice((previous) => ({
                              ...previous,
                              [thread.id]: event.target.value,
                            }))
                          }
                        >
                          {CATEGORIES.map((category) => (
                            <option key={category} value={category}>
                              {category.replace(/_/g, " ")}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="button secondary small"
                          disabled={busy !== null}
                          onClick={() =>
                            act(`classify-${thread.id}`, () =>
                              sendJson(`/emails/${thread.id}/classify`, "POST", {
                                category: classifyChoice[thread.id] ?? thread.classification ?? "other",
                                actor_id: "operator",
                              }),
                            )
                          }
                        >
                          Classify
                        </button>
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor={`link-${thread.id}`}>Link to application</label>
                      <div className="row" style={{ gap: 6 }}>
                        <select
                          id={`link-${thread.id}`}
                          className="select"
                          value={linkChoice[thread.id] ?? thread.application_id ?? ""}
                          onChange={(event) =>
                            setLinkChoice((previous) => ({
                              ...previous,
                              [thread.id]: event.target.value,
                            }))
                          }
                        >
                          <option value="">Choose application…</option>
                          {applicationOptions.map((option) => (
                            <option key={option.id} value={option.id}>
                              {option.label}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="button secondary small"
                          disabled={busy !== null || !(linkChoice[thread.id] ?? thread.application_id)}
                          onClick={() =>
                            act(`link-${thread.id}`, () =>
                              sendJson(`/emails/${thread.id}/link`, "POST", {
                                application_id: linkChoice[thread.id] ?? thread.application_id,
                                actor_id: "operator",
                              }),
                            )
                          }
                        >
                          Link
                        </button>
                      </div>
                    </div>
                  </div>

                  <div className="row" style={{ gap: 8 }}>
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={busy !== null}
                      onClick={() =>
                        act(`draft-${thread.id}`, () =>
                          sendJson(`/emails/${thread.id}/draft-reply`, "POST", {
                            actor_id: "operator",
                          }),
                        )
                      }
                    >
                      Generate reply draft
                    </button>
                    {thread.application_id ? (
                      <Link href={`/applications/${thread.application_id}`} className="button ghost small">
                        Application →
                      </Link>
                    ) : null}
                    <span className="faint" style={{ fontSize: 11 }}>
                      replies are fact-gated and require explicit approval before sending
                    </span>
                  </div>

                  {thread.drafts.length > 0 ? (
                    <div className="stack" style={{ gap: 8 }}>
                      {thread.drafts.map((draft) => (
                        <div key={draft.id} className="card" style={{ background: "var(--panel)" }}>
                          <div className="card-body tight stack" style={{ gap: 8 }}>
                            <div className="spread">
                              <span className={`badge ${draft.status === "sent" ? "ok" : draft.status === "failed" ? "bad" : draft.status === "approved" ? "info" : "neutral"}`}>
                                {draft.status}
                              </span>
                              <span className="cell-sub mono">
                                {draft.sent_message_id ? `sent ${draft.sent_message_id}` : draft.content_hash.slice(0, 12)}
                              </span>
                            </div>
                            <textarea className="textarea" readOnly value={draft.body_md} />
                            <div className="row" style={{ gap: 8 }}>
                              <button
                                type="button"
                                className="button secondary small"
                                disabled={busy !== null || draft.status !== "draft"}
                                onClick={() =>
                                  act(`approve-draft-${draft.id}`, () =>
                                    sendJson(`/email-drafts/${draft.id}/approve`, "POST", {
                                      actor_id: "operator",
                                    }),
                                  )
                                }
                              >
                                Approve draft
                              </button>
                              <button
                                type="button"
                                className="button primary small"
                                disabled={busy !== null || draft.status !== "approved"}
                                onClick={() =>
                                  act(`send-draft-${draft.id}`, () =>
                                    sendJson(`/email-drafts/${draft.id}/send`, "POST", {
                                      actor_id: "operator",
                                    }),
                                  )
                                }
                              >
                                Send reply
                              </button>
                              <button
                                type="button"
                                className="button ghost small"
                                disabled={busy !== null || ["sent", "sending"].includes(draft.status)}
                                onClick={() =>
                                  act(`discard-draft-${draft.id}`, () =>
                                    sendJson(`/email-drafts/${draft.id}/discard`, "POST", {
                                      actor_id: "operator",
                                    }),
                                  )
                                }
                              >
                                Discard
                              </button>
                              {draft.error ? <span className="badge bad">{draft.error}</span> : null}
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}
