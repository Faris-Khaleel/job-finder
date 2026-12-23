"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { sendJson } from "@/lib/client";
import type {
  AnswerBankEntry,
  ApplicationProfile,
  ApplicationProfileField,
  CandidateProfile,
} from "@/lib/types";
import { AnswerBankPanel } from "./answer-bank";

function initialDraft(profile: ApplicationProfile): Record<string, string> {
  const draft: Record<string, string> = {};
  for (const section of profile.sections) {
    for (const field of section.fields) {
      draft[field.key] = field.sensitive ? "" : (field.answer_text ?? "");
    }
  }
  return draft;
}

function baselineFor(field: ApplicationProfileField): string {
  return field.sensitive ? "" : (field.answer_text ?? "");
}

function splitMulti(value: string): string[] {
  return value
    .split(";")
    .map((item) => item.trim())
    .filter(Boolean);
}

function fieldStatus(field: ApplicationProfileField, changed: boolean) {
  if (changed) return <span className="badge info">unsaved</span>;
  if (field.has_answer && field.approved)
    return <span className="badge ok">saved</span>;
  if (field.has_answer)
    return <span className="badge warn">needs approval</span>;
  if (field.asked_in.length > 0)
    return <span className="badge warn">needed</span>;
  if (field.important) return <span className="badge neutral">not set</span>;
  return <span className="badge neutral">optional</span>;
}

export function ApplicationProfilePanel({
  profiles,
  initialProfile,
  activeProfileId,
}: {
  profiles: CandidateProfile[];
  initialProfile: ApplicationProfile;
  activeProfileId: string;
}) {
  const router = useRouter();
  const [profile, setProfile] = useState<ApplicationProfile>(initialProfile);
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    initialDraft(initialProfile),
  );
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [selectedProfile, setSelectedProfile] = useState(activeProfileId);

  useEffect(() => {
    setProfile(initialProfile);
    setDraft(initialDraft(initialProfile));
  }, [initialProfile]);

  const allFields = useMemo(
    () => profile.sections.flatMap((section) => section.fields),
    [profile],
  );
  const fieldByKey = useMemo(
    () => Object.fromEntries(allFields.map((field) => [field.key, field])),
    [allFields],
  );

  function isChanged(field: ApplicationProfileField): boolean {
    const value = (draft[field.key] ?? "").trim();
    return value !== "" && value !== baselineFor(field).trim();
  }

  function changedKeysFor(sectionId?: string): string[] {
    return allFields
      .filter((field) => !sectionId || field.section === sectionId)
      .filter(isChanged)
      .map((field) => field.key);
  }

  const allChanged = changedKeysFor();

  function update(key: string, value: string) {
    setDraft((current) => ({ ...current, [key]: value }));
    setSavedMessage(null);
  }

  function toggleMulti(field: ApplicationProfileField, option: string) {
    const current = splitMulti(draft[field.key] ?? "");
    const selected = current.includes(option);
    const exclusive = option.startsWith("I have not used");
    let next: string[];
    if (selected) {
      next = current.filter((item) => item !== option);
    } else if (exclusive) {
      next = [option];
    } else {
      next = [...current.filter((item) => !item.startsWith("I have not used")), option];
    }
    update(field.key, next.join("; "));
  }

  async function save(scope: string, keys: string[]) {
    if (keys.length === 0) return;
    setBusy(scope);
    setError(null);
    setSavedMessage(null);
    try {
      const answers = Object.fromEntries(keys.map((key) => [key, draft[key] ?? ""]));
      const response = await sendJson<ApplicationProfile>("/application-profile", "PATCH", {
        profile_id: profile.profile_id,
        answers,
        actor_id: "operator",
      });
      setProfile(response);
      setDraft(initialDraft(response));
      const savedCount = response.saved_keys?.length ?? keys.length;
      setSavedMessage(
        savedCount > 0
          ? `Saved and approved ${savedCount} answer${savedCount === 1 ? "" : "s"}. They are now available to the agent.`
          : "No stored values changed.",
      );
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  function switchProfile(nextId: string) {
    setSelectedProfile(nextId);
    router.push(`/answer-bank?profile=${nextId}`);
  }

  function renderInput(field: ApplicationProfileField) {
    const id = `field-input-${field.key}`;
    const value = draft[field.key] ?? "";
    const disabled = busy !== null;
    const placeholder = field.sensitive && field.has_answer
      ? "Enter a new value to replace the saved encrypted answer"
      : field.placeholder || (field.sensitive ? "Stored encrypted" : "");

    if (field.input === "select" || field.input === "yes_no") {
      const baseOptions = field.input === "yes_no" ? ["Yes", "No"] : field.options;
      const options =
        value && !baseOptions.includes(value) ? [...baseOptions, value] : baseOptions;
      return (
        <select
          id={id}
          className="select"
          value={value}
          onChange={(event) => update(field.key, event.target.value)}
          disabled={disabled}
        >
          <option value="">Select…</option>
          {options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      );
    }

    if (field.input === "multi_select") {
      const selected = splitMulti(value);
      return (
        <div className="profile-multiselect">
          {field.options.map((option) => {
            const checked = selected.includes(option);
            return (
              <label
                key={option}
                className={`profile-check${checked ? " selected" : ""}`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleMulti(field, option)}
                  disabled={disabled}
                />
                <span>{option}</span>
              </label>
            );
          })}
        </div>
      );
    }

    if (field.input === "textarea") {
      return (
        <textarea
          id={id}
          className="textarea"
          rows={3}
          value={value}
          placeholder={placeholder}
          onChange={(event) => update(field.key, event.target.value)}
          disabled={disabled}
        />
      );
    }

    return (
      <input
        id={id}
        className="input"
        type={field.input === "number" ? "number" : field.input}
        value={value}
        placeholder={placeholder}
        onChange={(event) => update(field.key, event.target.value)}
        disabled={disabled}
        autoComplete="off"
      />
    );
  }

  const percent =
    profile.total_count > 0
      ? Math.round((profile.answered_count / profile.total_count) * 100)
      : 0;

  return (
    <div className="stack">
      <section className="card">
        <div className="card-head">
          <h2>Your application profile</h2>
          <span className="mono faint">
            {profile.answered_count} / {profile.total_count} saved · {percent}%
          </span>
        </div>
        <div className="card-body stack" style={{ gap: 12 }}>
          <div className="profile-progress" aria-hidden="true">
            <span style={{ width: `${percent}%` }} />
          </div>
          <div className="notice">
            Fill these common details and questions once. Saving stores them in the
            answer bank, approves them for the agent, and keeps sensitive answers
            encrypted at rest — sensitive values are never shown back in plaintext.
          </div>

          {profile.pending_catalog_questions.length > 0 ? (
            <div className="profile-pending">
              <strong>Questions current applications are waiting on</strong>
              <div className="row" style={{ marginTop: 8 }}>
                {profile.pending_catalog_questions.map((question) => (
                  <a
                    key={question.key}
                    href={`#field-${question.key}`}
                    className="button secondary small"
                  >
                    {question.label}
                  </a>
                ))}
              </div>
              <p className="faint" style={{ margin: "8px 0 0", fontSize: 11.5 }}>
                Click a question to jump to its field. Your answer is saved once and
                reused on future forms.
              </p>
            </div>
          ) : null}

          {profile.open_package_questions.length > 0 ? (
            <div className="profile-pending">
              <strong>Unanswered questions on queued application packages</strong>
              <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                {profile.open_package_questions.map((question) => {
                  const catalogKey = question.field_key ?? question.answer_key ?? "";
                  const hasField = Boolean(fieldByKey[catalogKey]);
                  return (
                    <div
                      key={`${question.application_id}-${catalogKey}-${question.question_text}`}
                      className="row"
                      style={{ justifyContent: "space-between" }}
                    >
                      <span style={{ fontSize: 12 }}>
                        <span className="mono">{question.company_name ?? "Application"}</span>{" "}
                        <span className="dim">
                          {question.job_title ? `— ${question.job_title}` : ""}
                        </span>
                        : {question.question_text}
                      </span>
                      <span className="row" style={{ gap: 6 }}>
                        {hasField ? (
                          <a
                            href={`#field-${catalogKey}`}
                            className="button secondary small"
                          >
                            Answer
                          </a>
                        ) : (
                          <span className="faint" style={{ fontSize: 11 }}>
                            add via advanced answer bank
                          </span>
                        )}
                        <Link
                          href={`/applications/${question.application_id}`}
                          className="button ghost small"
                        >
                          View application
                        </Link>
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : null}

          <div className="row" style={{ justifyContent: "space-between" }}>
            <div className="row">
              {profiles.length > 1 ? (
                <div className="field" style={{ minWidth: 220 }}>
                  <label htmlFor="profile-switcher">Candidate profile</label>
                  <select
                    id="profile-switcher"
                    className="select"
                    value={selectedProfile}
                    onChange={(event) => switchProfile(event.target.value)}
                  >
                    {profiles.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <span className="faint" style={{ fontSize: 12 }}>
                  Profile: <span className="dim">{profile.profile_name}</span>
                </span>
              )}
              <Link href="/settings" className="button ghost small">
                Profile facts &amp; CVs
              </Link>
            </div>
            <button
              type="button"
              className="button primary"
              disabled={busy !== null || allChanged.length === 0}
              onClick={() => save("all", allChanged)}
            >
              {busy === "all"
                ? "Saving…"
                : allChanged.length > 0
                  ? `Save ${allChanged.length} change${allChanged.length === 1 ? "" : "s"}`
                  : "All changes saved"}
            </button>
          </div>

          {savedMessage ? (
            <div
              className="notice"
              style={{ borderColor: "var(--accent-line)", color: "var(--accent-text)" }}
            >
              {savedMessage}
            </div>
          ) : null}
          {error ? <div className="alert">{error}</div> : null}
        </div>
      </section>

      {profile.sections.map((section) => {
        const sectionChanged = changedKeysFor(section.id);
        const sectionAnswered = section.fields.filter((field) => field.has_answer).length;
        return (
          <section className="card" key={section.id} id={`section-${section.id}`}>
            <div className="card-head">
              <div>
                <h2>{section.title}</h2>
                <p className="faint" style={{ margin: "4px 0 0", fontSize: 11.5 }}>
                  {section.description}
                </p>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <span className="mono faint">
                  {sectionAnswered}/{section.fields.length} saved
                </span>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy !== null || sectionChanged.length === 0}
                  onClick={() => save(section.id, sectionChanged)}
                >
                  {busy === section.id ? "Saving…" : "Save section"}
                </button>
              </div>
            </div>
            <div className="card-body">
              <div className="profile-grid">
                {section.fields.map((field) => {
                  const changed = isChanged(field);
                  return (
                    <div
                      key={field.key}
                      id={`field-${field.key}`}
                      className={`profile-field${field.sensitive ? " sensitive" : ""}`}
                    >
                      <div className="profile-field-head">
                        <label className="profile-field-label" htmlFor={`field-input-${field.key}`}>
                          {field.label}
                        </label>
                        <div className="profile-badge-row">
                          {field.sensitive ? (
                            <span className="badge warn">encrypted</span>
                          ) : null}
                          {fieldStatus(field, changed)}
                        </div>
                      </div>
                      <div className="profile-question">{field.question}</div>
                      {renderInput(field)}
                      {field.sensitive && field.has_answer && !changed ? (
                        <div className="profile-help">
                          Saved encrypted value (v{field.version}) — type a new value
                          only to replace it.
                        </div>
                      ) : null}
                      {field.help ? <div className="profile-help">{field.help}</div> : null}
                      {field.asked_in.length > 0 ? (
                        <div className="profile-help">
                          <strong>Asked by:</strong> {field.asked_in.join(" · ")}
                        </div>
                      ) : null}
                      {field.version && field.updated_at ? (
                        <div className="profile-help mono">
                          v{field.version} · {field.approved ? "approved" : "needs approval"}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </div>
          </section>
        );
      })}

      {profile.other_entries.length > 0 ? (
        <section className="card">
          <div className="card-head">
            <h2>Other saved answers</h2>
            <span className="mono faint">{profile.other_entries.length} custom entries</span>
          </div>
          <div className="card-body stack" style={{ gap: 10 }}>
            <p className="faint" style={{ margin: 0, fontSize: 11.5 }}>
              These answers are outside the common catalog. Edit, approve or deactivate
              them in the advanced answer bank below.
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Key</th>
                    <th>Question</th>
                    <th>Category</th>
                    <th>Approved</th>
                    <th>Value</th>
                  </tr>
                </thead>
                <tbody>
                  {profile.other_entries.map((entry) => (
                    <tr key={entry.id}>
                      <td className="mono">
                        {entry.key}
                        {entry.is_sensitive ? (
                          <span className="badge warn" style={{ marginLeft: 6 }}>
                            sensitive
                          </span>
                        ) : null}
                      </td>
                      <td className="dim" style={{ maxWidth: 300, overflowWrap: "anywhere" }}>
                        {entry.question ?? "—"}
                      </td>
                      <td className="dim">{entry.category}</td>
                      <td>
                        <span className={`badge ${entry.approved ? "ok" : "warn"}`}>
                          {entry.approved ? "approved" : "needs approval"}
                        </span>
                      </td>
                      <td className="dim" style={{ maxWidth: 260, overflowWrap: "anywhere" }}>
                        {entry.is_sensitive
                          ? entry.has_answer
                            ? "•••••• encrypted"
                            : "—"
                          : (entry.answer_text ?? "—")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      ) : null}

      <details className="card profile-advanced">
        <summary>
          <span>Advanced: raw answer bank &amp; custom keys</span>
          <span className="mono faint">{profile.entries.length} active entries</span>
        </summary>
        <div className="card-body">
          <AnswerBankPanel profiles={profiles} entries={profile.entries as AnswerBankEntry[]} />
        </div>
      </details>
    </div>
  );
}
