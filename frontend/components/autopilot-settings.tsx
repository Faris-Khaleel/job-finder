"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type {
  ApiKeyMetadata,
  CandidateProfile,
  SecretMetadata,
} from "@/lib/types";

export function CvApprovalPanel({ profile }: { profile: CandidateProfile }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [previewText, setPreviewText] = useState<Record<string, string>>({});

  async function setApproval(cvId: string, approved: boolean) {
    setBusy(cvId);
    setError(null);
    try {
      await sendJson(`/candidate-cvs/${cvId}/approve`, "POST", {
        approved,
        role_family: (profile.role_families ?? [])[0] ?? "general",
        actor_id: "operator",
      });
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  async function preview(cvId: string) {
    setPreviewId(previewId === cvId ? null : cvId);
    if (previewText[cvId]) return;
    setBusy(cvId);
    setError(null);
    try {
      const response = await fetch(`/api/proxy/candidate-cvs/${cvId}/preview`, { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload?.detail ?? `${response.status}`);
      setPreviewText((previous) => ({
        ...previous,
        [cvId]: payload.content_md || "(no Markdown content stored)",
      }));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack" style={{ gap: 10 }}>
      {profile.cvs.length === 0 ? (
        <p className="faint">
          No CV variant stored. Import one with <span className="mono">leadforge import-cv</span>{" "}
          before enabling autopilot.
        </p>
      ) : (
        profile.cvs.map((cv) => (
          <div key={cv.id} className="card" style={{ background: "var(--surface-softer)" }}>
            <div className="card-body tight stack" style={{ gap: 8 }}>
              <div className="spread">
                <div>
                  <strong>{cv.name}</strong>
                  {cv.version ? <span className="cell-sub"> · {cv.version}</span> : null}
                  <div className="cell-sub mono">
                    {cv.content_hash ? `hash ${cv.content_hash.slice(0, 16)}…` : "no content hash"}
                    {cv.role_family ? ` · role ${cv.role_family}` : ""}
                    {cv.variant_key ? ` · variant ${cv.variant_key}` : ""}
                  </div>
                </div>
                <span className={`badge ${cv.approved_for_autopilot ? "ok" : "warn"}`}>
                  {cv.approved_for_autopilot ? "autopilot approved" : "not approved"}
                </span>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy !== null}
                  onClick={() => setApproval(cv.id, true)}
                >
                  Approve for autopilot
                </button>
                <button
                  type="button"
                  className="button danger small"
                  disabled={busy !== null || !cv.approved_for_autopilot}
                  onClick={() => setApproval(cv.id, false)}
                >
                  Revoke autopilot approval
                </button>
                <button
                  type="button"
                  className="button ghost small"
                  disabled={busy !== null}
                  onClick={() => preview(cv.id)}
                >
                  {previewId === cv.id ? "Hide preview" : "Preview Markdown"}
                </button>
                {cv.approved_by ? (
                  <span className="cell-sub">
                    by {cv.approved_by} {cv.approved_at ? `· ${cv.approved_at}` : ""}
                  </span>
                ) : null}
              </div>
              {previewId === cv.id ? (
                <pre
                  className="mono"
                  style={{
                    margin: 0,
                    padding: 10,
                    background: "var(--panel)",
                    border: "1px solid var(--line)",
                    borderRadius: "var(--radius-sm)",
                    fontSize: 11,
                    whiteSpace: "pre-wrap",
                    maxHeight: 320,
                    overflow: "auto",
                  }}
                >
                  {previewText[cv.id] ?? "Loading…"}
                </pre>
              ) : null}
            </div>
          </div>
        ))
      )}
      {error ? <div className="alert">{error}</div> : null}
    </div>
  );
}

const SCOPES = [
  "jobs:write",
  "applications:approve",
  "applications:submit",
  "email:send",
  "settings:write",
  "secrets:manage",
  "api_keys:manage",
];

export function CredentialsPanel({
  secrets,
  apiKeys,
}: {
  secrets: SecretMetadata[];
  apiKeys: ApiKeyMetadata[];
}) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [secretName, setSecretName] = useState("");
  const [secretKind, setSecretKind] = useState("email_smtp");
  const [secretValue, setSecretValue] = useState("");
  const [keyName, setKeyName] = useState("");
  const [keyScopes, setKeyScopes] = useState<string[]>(["applications:submit", "applications:approve"]);
  const [newKey, setNewKey] = useState<string | null>(null);

  async function addSecret(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      let value: unknown = secretValue;
      try {
        value = JSON.parse(secretValue);
      } catch {
        value = secretValue;
      }
      await sendJson("/secrets", "POST", {
        name: secretName.trim(),
        kind: secretKind,
        value,
        actor_id: "operator",
      });
      setSecretName("");
      setSecretValue("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function removeSecret(id: string) {
    if (!window.confirm("Delete this secret? Connected accounts using it will stop working.")) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/secrets/${id}`, "DELETE");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function addKey(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNewKey(null);
    try {
      const created = await sendJson<ApiKeyMetadata>("/api-keys", "POST", {
        name: keyName.trim(),
        scopes: keyScopes,
        actor_id: "operator",
      });
      setNewKey(created.key ?? null);
      setKeyName("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function revokeKey(id: string) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/api-keys/${id}`, "DELETE");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ gap: 18 }}>
      {error ? <div className="alert">{error}</div> : null}
      <div>
        <h3 style={{ marginBottom: 8 }}>Secrets (write-only metadata)</h3>
        <form onSubmit={addSecret} className="filters" style={{ padding: 0 }}>
          <div className="field">
            <label htmlFor="secret-name">Name</label>
            <input
              id="secret-name"
              className="input"
              required
              placeholder="email:me@example.com"
              value={secretName}
              onChange={(event) => setSecretName(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor="secret-kind">Kind</label>
            <select
              id="secret-kind"
              className="select"
              value={secretKind}
              onChange={(event) => setSecretKind(event.target.value)}
              disabled={busy}
            >
              <option value="email_smtp">email_smtp</option>
              <option value="email_imap">email_imap</option>
              <option value="generic">generic</option>
            </select>
          </div>
          <div className="field grow">
            <label htmlFor="secret-value">Value (JSON or text; never shown again)</label>
            <input
              id="secret-value"
              className="input mono"
              type="password"
              required
              placeholder='{"host":"smtp.example.com","username":"...","password":"..."}'
              value={secretValue}
              onChange={(event) => setSecretValue(event.target.value)}
              disabled={busy}
            />
          </div>
          <button className="button secondary" type="submit" disabled={busy || !secretName.trim() || !secretValue}>
            Store secret
          </button>
        </form>
        {secrets.length > 0 ? (
          <div className="table-wrap" style={{ marginTop: 10 }}>
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Kind</th>
                  <th className="num">Version</th>
                  <th>Last used</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {secrets.map((secret) => (
                  <tr key={secret.id}>
                    <td className="mono">{secret.name}</td>
                    <td className="dim">{secret.kind}</td>
                    <td className="num">v{secret.key_version}</td>
                    <td className="dim nowrap">{secret.last_used_at ?? "—"}</td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className="button danger small"
                        disabled={busy}
                        onClick={() => removeSecret(secret.id)}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="faint" style={{ marginTop: 8 }}>No secrets stored.</p>
        )}
      </div>

      <div>
        <h3 style={{ marginBottom: 8 }}>Scoped API keys</h3>
        <form onSubmit={addKey} className="filters" style={{ padding: 0 }}>
          <div className="field">
            <label htmlFor="key-name">Name</label>
            <input
              id="key-name"
              className="input"
              required
              placeholder="worker-autopilot"
              value={keyName}
              onChange={(event) => setKeyName(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label>Scopes</label>
            <div className="row" style={{ gap: 8 }}>
              {SCOPES.map((scope) => (
                <label className="check" key={scope}>
                  <input
                    type="checkbox"
                    checked={keyScopes.includes(scope)}
                    onChange={(event) =>
                      setKeyScopes((previous) =>
                        event.target.checked
                          ? [...previous, scope]
                          : previous.filter((item) => item !== scope),
                      )
                    }
                    disabled={busy}
                  />{" "}
                  {scope}
                </label>
              ))}
            </div>
          </div>
          <button className="button secondary" type="submit" disabled={busy || !keyName.trim()}>
            Create API key
          </button>
        </form>
        {newKey ? (
          <div className="alert" style={{ marginTop: 10 }}>
            Copy this key now; it is never shown again:{" "}
            <span className="mono" style={{ overflowWrap: "anywhere" }}>{newKey}</span>
          </div>
        ) : null}
        {apiKeys.length > 0 ? (
          <div className="table-wrap" style={{ marginTop: 10 }}>
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Prefix</th>
                  <th>Scopes</th>
                  <th>Last used</th>
                  <th>Revoked</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {apiKeys.map((key) => (
                  <tr key={key.id}>
                    <td>{key.name}</td>
                    <td className="mono">{key.key_prefix}…</td>
                    <td className="dim" style={{ fontSize: 11 }}>{key.scopes.join(", ")}</td>
                    <td className="dim nowrap">{key.last_used_at ?? "—"}</td>
                    <td>{key.revoked_at ? <span className="badge neutral">revoked</span> : <span className="badge ok">active</span>}</td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        type="button"
                        className="button danger small"
                        disabled={busy || Boolean(key.revoked_at)}
                        onClick={() => revokeKey(key.id)}
                      >
                        Revoke
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="faint" style={{ marginTop: 8 }}>No scoped API keys created.</p>
        )}
      </div>
    </div>
  );
}
