"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { Settings, Suppression } from "@/lib/types";
import { formatDateTime } from "@/lib/format";

function ErrorLine({ error }: { error: string | null }) {
  return error ? <div className="alert" style={{ marginTop: 12 }}>{error}</div> : null;
}

export function CampaignForm() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({
    name: "",
    description: "",
    target_country: "United Arab Emirates",
    target_cities:
      "Dubai, Abu Dhabi, Sharjah, Ajman, Ras Al Khaimah, UAE, Remote UAE-eligible",
    target_titles:
      "QA Engineer, QA Automation Engineer, Software Test Engineer, Senior QA Engineer, SDET, Software Development Engineer in Test, Test Automation Engineer, Quality Assurance Engineer, Automation Engineer, Software Engineer, AI Engineer, Python Developer, Backend Engineer, Full Stack Engineer",
    job_boards: "bayt",
    job_search_terms: "",
    jobs_per_query: 15,
    job_age_hours: 72,
    min_job_score: 60,
    job_enrichment_enabled: true,
    contact_discovery_enabled: true,
    contacts_per_company: 4,
    max_companies: 25,
    min_confidence: 0.55,
    discovery_frequency: "manual",
  });

  function field<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    setForm((previous) => ({ ...previous, [key]: value }));
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const payload = {
        name: form.name.trim(),
        description: form.description.trim() || null,
        target_country: form.target_country,
        target_cities: form.target_cities
          .split(",")
          .map((value) => value.trim())
          .filter(Boolean),
        target_titles: form.target_titles
          .split(",")
          .map((value) => value.trim())
          .filter(Boolean),
        job_boards: form.job_boards
          .split(",")
          .map((value) => value.trim().toLowerCase())
          .filter(Boolean),
        job_search_terms: form.job_search_terms
          .split(",")
          .map((value) => value.trim())
          .filter(Boolean),
        jobs_per_query: Number(form.jobs_per_query),
        job_age_hours: Number(form.job_age_hours),
        min_job_score: Number(form.min_job_score),
        job_enrichment_enabled: form.job_enrichment_enabled,
        contact_discovery_enabled: form.contact_discovery_enabled,
        contacts_per_company: Number(form.contacts_per_company),
        max_companies: Number(form.max_companies),
        min_confidence: Number(form.min_confidence),
        discovery_frequency: form.discovery_frequency,
      };
      const created = await sendJson<{ id: string }>("/campaigns", "POST", payload);
      router.push(`/campaigns/${created.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <div className="form-grid">
        <div className="field grow">
          <label htmlFor="name">Name</label>
          <input
            id="name"
            className="input"
            required
            placeholder="UAE fintech QA leaders"
            value={form.name}
            onChange={(event) => field("name", event.target.value)}
          />
        </div>
        <div className="field grow">
          <label htmlFor="country">Country</label>
          <input
            id="country"
            className="input"
            value={form.target_country}
            onChange={(event) => field("target_country", event.target.value)}
          />
        </div>
      </div>
      <div className="field" style={{ marginTop: 12 }}>
        <label htmlFor="description">Description</label>
        <textarea
          id="description"
          className="textarea"
          placeholder="What this campaign is for and how records will be reviewed."
          value={form.description}
          onChange={(event) => field("description", event.target.value)}
        />
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <div className="field grow">
          <label htmlFor="cities">Cities (comma separated)</label>
          <input
            id="cities"
            className="input"
            value={form.target_cities}
            onChange={(event) => field("target_cities", event.target.value)}
          />
        </div>
        <div className="field grow">
          <label htmlFor="titles">Target titles</label>
          <input
            id="titles"
            className="input"
            value={form.target_titles}
            onChange={(event) => field("target_titles", event.target.value)}
          />
        </div>
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <div className="field grow">
          <label htmlFor="boards">Job boards (comma separated)</label>
          <input
            id="boards"
            className="input"
            placeholder="bayt"
            value={form.job_boards}
            onChange={(event) => field("job_boards", event.target.value)}
          />
        </div>
        <div className="field grow">
          <label htmlFor="terms">Job search terms (defaults to target titles)</label>
          <input
            id="terms"
            className="input"
            placeholder="QA Automation Engineer, SDET"
            value={form.job_search_terms}
            onChange={(event) => field("job_search_terms", event.target.value)}
          />
        </div>
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <div className="field">
          <label htmlFor="per_query">Jobs per query</label>
          <input
            id="per_query"
            className="input"
            type="number"
            min={1}
            max={100}
            value={form.jobs_per_query}
            onChange={(event) => field("jobs_per_query", Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="age">Max posting age (hours)</label>
          <input
            id="age"
            className="input"
            type="number"
            min={1}
            max={2160}
            value={form.job_age_hours}
            onChange={(event) => field("job_age_hours", Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="min_job_score">Min job match score</label>
          <input
            id="min_job_score"
            className="input"
            type="number"
            min={0}
            max={100}
            value={form.min_job_score}
            onChange={(event) => field("min_job_score", Number(event.target.value))}
          />
        </div>
        <div className="field" style={{ justifyContent: "flex-end" }}>
          <label className="check">
            <input
              type="checkbox"
              checked={form.job_enrichment_enabled}
              onChange={(event) => field("job_enrichment_enabled", event.target.checked)}
            />{" "}
            Enrich new job companies
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={form.contact_discovery_enabled}
              onChange={(event) => field("contact_discovery_enabled", event.target.checked)}
            />{" "}
            Discover contacts
          </label>
        </div>
      </div>
      <div className="form-grid" style={{ marginTop: 12 }}>
        <div className="field">
          <label htmlFor="contacts">Contacts per company</label>
          <input
            id="contacts"
            className="input"
            type="number"
            min={1}
            max={50}
            value={form.contacts_per_company}
            onChange={(event) => field("contacts_per_company", Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="max">Max companies</label>
          <input
            id="max"
            className="input"
            type="number"
            min={1}
            max={500}
            value={form.max_companies}
            onChange={(event) => field("max_companies", Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="confidence">Minimum confidence</label>
          <input
            id="confidence"
            className="input"
            type="number"
            step="0.05"
            min={0}
            max={1}
            value={form.min_confidence}
            onChange={(event) => field("min_confidence", Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="frequency">Discovery frequency</label>
          <select
            id="frequency"
            className="input"
            value={form.discovery_frequency}
            onChange={(event) => field("discovery_frequency", event.target.value)}
          >
            <option value="manual">Manual</option>
            <option value="hourly">Hourly</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="monthly">Monthly</option>
          </select>
        </div>
      </div>
      <div className="form-actions">
        <button className="button primary" type="submit" disabled={busy || !form.name.trim()}>
          {busy ? "Creating…" : "Create campaign"}
        </button>
      </div>
      <ErrorLine error={error} />
    </form>
  );
}

const WEIGHT_LABELS: Record<string, string> = {
  department: "Department fit",
  seniority: "Seniority",
  employment: "Current employment",
  geography: "Geography",
  hiring: "Hiring signal",
};

export function SettingsForm({ settings }: { settings: Settings }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [weights, setWeights] = useState<Record<string, number>>(settings.weights);
  const [contacts, setContacts] = useState(settings.default_contacts_per_company);
  const [publish, setPublish] = useState(settings.min_publish_confidence);
  const [minRelevance, setMinRelevance] = useState(settings.min_relevance_score ?? 0);
  const [retention, setRetention] = useState(settings.retention_days);

  const total = Object.values(weights).reduce((sum, value) => sum + Number(value), 0);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await sendJson("/settings", "PUT", {
        scoring_weights: weights,
        default_contacts_per_company: Number(contacts),
        min_publish_confidence: Number(publish),
        min_relevance_score: Number(minRelevance),
        retention_days: Number(retention),
      });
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
      <div className="field">
        <label>Relevance weights (auto-normalised to 100)</label>
        <div className="stack" style={{ gap: 10 }}>
          {Object.keys(WEIGHT_LABELS).map((key) => (
            <div key={key} className="meter-row" style={{ gridTemplateColumns: "150px minmax(0, 1fr) 90px 52px" }}>
              <span className="label">{WEIGHT_LABELS[key]}</span>
              <input
                className="input"
                type="range"
                min={0}
                max={100}
                value={weights[key] ?? 0}
                onChange={(event) =>
                  setWeights((previous) => ({ ...previous, [key]: Number(event.target.value) }))
                }
              />
              <input
                className="input"
                type="number"
                min={0}
                max={100}
                value={weights[key] ?? 0}
                onChange={(event) =>
                  setWeights((previous) => ({ ...previous, [key]: Number(event.target.value) }))
                }
              />
              <span className="value">{total ? Math.round(((weights[key] ?? 0) / total) * 100) : 0}%</span>
            </div>
          ))}
        </div>
      </div>

      <div className="form-grid" style={{ marginTop: 16 }}>
        <div className="field">
          <label htmlFor="contacts">Default contacts per company</label>
          <input
            id="contacts"
            className="input"
            type="number"
            min={1}
            max={50}
            value={contacts}
            onChange={(event) => setContacts(Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="publish">Minimum publish confidence</label>
          <input
            id="publish"
            className="input"
            type="number"
            step="0.05"
            min={0}
            max={1}
            value={publish}
            onChange={(event) => setPublish(Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="min-relevance">Minimum relevance score (0–100)</label>
          <input
            id="min-relevance"
            className="input"
            type="number"
            min={0}
            max={100}
            value={minRelevance}
            onChange={(event) => setMinRelevance(Number(event.target.value))}
          />
        </div>
        <div className="field">
          <label htmlFor="retention">Retention (days)</label>
          <input
            id="retention"
            className="input"
            type="number"
            min={1}
            max={3650}
            value={retention}
            onChange={(event) => setRetention(Number(event.target.value))}
          />
        </div>
      </div>

      <div className="form-actions">
        <button className="button primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save settings"}
        </button>
        {saved ? <span className="badge ok">saved</span> : null}
        <span className="faint mono" style={{ fontSize: 10.5 }}>
          total weight {total}
        </span>
      </div>
      <ErrorLine error={error} />
    </form>
  );
}

export function SuppressionManager({ entries }: { entries: Suppression[] }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [type, setType] = useState("email");
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson("/suppressions", "POST", { type, value: value.trim(), reason: reason.trim() || null });
      setValue("");
      setReason("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/suppressions/${id}`, "DELETE");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <form onSubmit={add} className="filters" style={{ padding: 0 }}>
        <div className="field">
          <label htmlFor="type">Type</label>
          <select id="type" className="select" value={type} onChange={(event) => setType(event.target.value)}>
            <option value="email">email</option>
            <option value="domain">domain</option>
            <option value="person">person</option>
            <option value="company">company</option>
          </select>
        </div>
        <div className="field grow">
          <label htmlFor="value">Value</label>
          <input
            id="value"
            className="input"
            required
            placeholder="name@company.com"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        </div>
        <div className="field grow">
          <label htmlFor="reason">Reason</label>
          <input
            id="reason"
            className="input"
            placeholder="unsubscribe / do not contact"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </div>
        <button className="button secondary" type="submit" disabled={busy || !value.trim()}>
          Add
        </button>
      </form>
      <ErrorLine error={error} />

      {entries.length > 0 ? (
        <div className="table-wrap" style={{ marginTop: 14 }}>
          <table>
            <thead>
              <tr>
                <th>Type</th>
                <th>Value</th>
                <th>Reason</th>
                <th>Added</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <td>
                    <span className="badge neutral">{entry.type}</span>
                  </td>
                  <td className="mono">{entry.value}</td>
                  <td className="dim">{entry.reason ?? "—"}</td>
                  <td className="dim nowrap">{formatDateTime(entry.created_at)}</td>
                  <td style={{ textAlign: "right" }}>
                    <button className="button ghost small" disabled={busy} onClick={() => remove(entry.id)}>
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="faint" style={{ marginTop: 14, fontSize: 12 }}>
          No suppressions. Suppressed emails and people are excluded from every export.
        </p>
      )}
    </div>
  );
}
