"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { AutomationPolicy, CandidateProfile } from "@/lib/types";

function listValue(values: string[] | null | undefined): string {
  return (values ?? []).join(", ");
}

function parseList(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function triState(value: boolean | null | undefined): string {
  if (value === true) return "true";
  if (value === false) return "false";
  return "";
}

function fromTriState(value: string): boolean | null {
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

export function ProfileFactsForm({ profile }: { profile: CandidateProfile }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [applicationMode, setApplicationMode] = useState(profile.application_mode ?? "approval");
  const [authorizationCountries, setAuthorizationCountries] = useState(
    listValue(profile.work_authorization_countries),
  );
  const [authorizationStatus, setAuthorizationStatus] = useState(
    profile.work_authorization_status ?? "",
  );
  const [requiresSponsorship, setRequiresSponsorship] = useState(
    triState(profile.requires_sponsorship),
  );
  const [noticePeriod, setNoticePeriod] = useState(
    profile.notice_period_days != null ? String(profile.notice_period_days) : "",
  );
  const [languages, setLanguages] = useState(listValue(profile.languages));
  const [relocation, setRelocation] = useState(triState(profile.relocation_allowed));
  const [roleFamilies, setRoleFamilies] = useState(listValue(profile.role_families));
  const [seniorityTarget, setSeniorityTarget] = useState(profile.seniority_target ?? "");
  const [targetCountries, setTargetCountries] = useState(listValue(profile.target_countries));
  const [targetLocations, setTargetLocations] = useState(listValue(profile.target_locations));
  const [workModes, setWorkModes] = useState(listValue(profile.work_modes));
  const [minScore, setMinScore] = useState(
    profile.min_match_score != null ? String(profile.min_match_score) : "",
  );
  const [autopilotMinScore, setAutopilotMinScore] = useState(
    String(profile.autopilot_min_score ?? 85),
  );
  const [maxPerDay, setMaxPerDay] = useState(String(profile.max_applications_per_day ?? 10));

  const missing: string[] = [];
  if (parseList(authorizationCountries).length === 0) missing.push("work-authorization countries");
  if (requiresSponsorship === "") missing.push("requires sponsorship");
  if (parseList(languages).length === 0) missing.push("languages");
  if (relocation === "") missing.push("relocation allowed");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const payload: Record<string, unknown> = {
        application_mode: applicationMode,
        work_authorization_countries: parseList(authorizationCountries),
        work_authorization_status: authorizationStatus.trim() || null,
        requires_sponsorship: fromTriState(requiresSponsorship),
        notice_period_days: noticePeriod.trim() === "" ? null : Number(noticePeriod),
        languages: parseList(languages),
        relocation_allowed: fromTriState(relocation),
        role_families: parseList(roleFamilies),
        seniority_target: seniorityTarget.trim() || null,
        target_countries: parseList(targetCountries),
        target_locations: parseList(targetLocations),
        work_modes: parseList(workModes),
        min_match_score: minScore.trim() === "" ? null : Number(minScore),
        autopilot_min_score: Number(autopilotMinScore),
        max_applications_per_day: Number(maxPerDay),
      };
      await sendJson(`/candidate-profiles/${profile.id}`, "PATCH", payload);
      setSaved(true);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  const modeOptions = ["approval", "discovery", "draft"];
  if (!modeOptions.includes(applicationMode)) modeOptions.push(applicationMode);

  return (
    <form onSubmit={submit}>
      <div className="stack" style={{ gap: 14 }}>
        {missing.length > 0 ? (
          <div className="notice">
            <strong>Eligibility facts not fully recorded:</strong> {missing.join(", ")}. Until these
            are supplied by you, the eligibility gate will return{" "}
            <span className="mono">needs_review</span> rather than inventing an answer. Nothing here
            is inferred from your name or CV.
          </div>
        ) : (
          <div className="notice">
            Your eligibility facts are recorded. The gate evaluates them against posting evidence and
            keeps hard blockers out of the approval queue.
          </div>
        )}

        <div className="form-grid">
          <div className="field">
            <label htmlFor={`mode-${profile.id}`}>Application mode</label>
            <select
              id={`mode-${profile.id}`}
              className="select"
              value={applicationMode}
              onChange={(event) => setApplicationMode(event.target.value)}
              disabled={busy}
            >
              {modeOptions.map((mode) => (
                <option key={mode} value={mode}>
                  {mode}
                </option>
              ))}
            </select>
            <span className="faint" style={{ fontSize: 11 }}>
              POC default is approval. Autopilot and any submission path are out of POC.
            </span>
          </div>
          <div className="field grow">
            <label htmlFor={`auth-countries-${profile.id}`}>Work-authorization countries</label>
            <input
              id={`auth-countries-${profile.id}`}
              className="input"
              placeholder="United Arab Emirates"
              value={authorizationCountries}
              onChange={(event) => setAuthorizationCountries(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label htmlFor={`auth-status-${profile.id}`}>Work-authorization status</label>
            <input
              id={`auth-status-${profile.id}`}
              className="input"
              placeholder="e.g. UAE residence visa — operator supplied"
              value={authorizationStatus}
              onChange={(event) => setAuthorizationStatus(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`sponsor-${profile.id}`}>Requires sponsorship?</label>
            <select
              id={`sponsor-${profile.id}`}
              className="select"
              value={requiresSponsorship}
              onChange={(event) => setRequiresSponsorship(event.target.value)}
              disabled={busy}
            >
              <option value="">Not recorded</option>
              <option value="false">No</option>
              <option value="true">Yes</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`notice-${profile.id}`}>Notice period (days)</label>
            <input
              id={`notice-${profile.id}`}
              className="input"
              type="number"
              min={0}
              max={365}
              value={noticePeriod}
              onChange={(event) => setNoticePeriod(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label htmlFor={`languages-${profile.id}`}>Languages</label>
            <input
              id={`languages-${profile.id}`}
              className="input"
              placeholder="English, Arabic"
              value={languages}
              onChange={(event) => setLanguages(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`relocation-${profile.id}`}>Relocation allowed?</label>
            <select
              id={`relocation-${profile.id}`}
              className="select"
              value={relocation}
              onChange={(event) => setRelocation(event.target.value)}
              disabled={busy}
            >
              <option value="">Not recorded</option>
              <option value="false">No</option>
              <option value="true">Yes</option>
            </select>
          </div>
          <div className="field grow">
            <label htmlFor={`families-${profile.id}`}>Role families</label>
            <input
              id={`families-${profile.id}`}
              className="input"
              placeholder="qa, integration, ai"
              value={roleFamilies}
              onChange={(event) => setRoleFamilies(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`seniority-${profile.id}`}>Target seniority</label>
            <input
              id={`seniority-${profile.id}`}
              className="input"
              placeholder="senior"
              value={seniorityTarget}
              onChange={(event) => setSeniorityTarget(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label htmlFor={`countries-${profile.id}`}>Target countries</label>
            <input
              id={`countries-${profile.id}`}
              className="input"
              placeholder="United Arab Emirates"
              value={targetCountries}
              onChange={(event) => setTargetCountries(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label htmlFor={`locations-${profile.id}`}>Target locations</label>
            <input
              id={`locations-${profile.id}`}
              className="input"
              placeholder="Dubai, Abu Dhabi"
              value={targetLocations}
              onChange={(event) => setTargetLocations(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field grow">
            <label htmlFor={`modes-${profile.id}`}>Work modes</label>
            <input
              id={`modes-${profile.id}`}
              className="input"
              placeholder="hybrid, remote, onsite"
              value={workModes}
              onChange={(event) => setWorkModes(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`threshold-${profile.id}`}>Min match score</label>
            <input
              id={`threshold-${profile.id}`}
              className="input"
              type="number"
              min={0}
              max={100}
              placeholder="60"
              value={minScore}
              onChange={(event) => setMinScore(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`autopilot-score-${profile.id}`}>Autopilot floor (≥ 85)</label>
            <input
              id={`autopilot-score-${profile.id}`}
              className="input"
              type="number"
              min={85}
              max={100}
              value={autopilotMinScore}
              onChange={(event) => setAutopilotMinScore(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor={`max-day-${profile.id}`}>Max applications / day</label>
            <input
              id={`max-day-${profile.id}`}
              className="input"
              type="number"
              min={1}
              max={50}
              value={maxPerDay}
              onChange={(event) => setMaxPerDay(event.target.value)}
              disabled={busy}
            />
          </div>
        </div>

        <div className="form-actions">
          <button className="button primary" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save profile facts"}
          </button>
          {saved ? <span className="badge ok">saved</span> : null}
          <span className="faint mono" style={{ fontSize: 10.5 }}>
            profile facts are operator supplied and audited
          </span>
        </div>
        {error ? <div className="alert">{error}</div> : null}
      </div>
    </form>
  );
}

export function RescoreButton({ profileId }: { profileId: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<{
    scored: number;
    passed: number;
    disqualified: number;
    avg_score: number;
    queued_approvals: number;
    scoring_version: string;
  } | null>(null);

  async function rescore() {
    if (!confirm("Re-score every active job with weighted-v2 and queue qualifying matches?")) return;
    setBusy(true);
    setError(null);
    try {
      const result = await sendJson<{
        scored: number;
        passed: number;
        disqualified: number;
        avg_score: number;
        queued_approvals: number;
        scoring_version: string;
      }>(`/candidate-profiles/${profileId}/rescore`, "POST", { actor_id: "dashboard" });
      setSummary(result);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <button type="button" className="button secondary" disabled={busy} onClick={rescore}>
          {busy ? "Re-scoring active jobs…" : "Re-score active jobs (weighted-v2)"}
        </button>
        <Link href="/approvals" className="button ghost small">
          Open approval queue →
        </Link>
      </div>
      {summary ? (
        <div className="notice">
          Scored {summary.scored} · passed threshold {summary.passed} · disqualified{" "}
          {summary.disqualified} · avg score {summary.avg_score} · queued approvals{" "}
          {summary.queued_approvals} · version <span className="mono">{summary.scoring_version}</span>
        </div>
      ) : null}
      {error ? <div className="alert">{error}</div> : null}
    </div>
  );
}

export function AutomationPolicyPanel({ policy }: { policy: AutomationPolicy }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [maxPerDay, setMaxPerDay] = useState(String(policy.max_applications_per_day));
  const [minScore, setMinScore] = useState(String(policy.min_autopilot_score));
  const [employerPermission, setEmployerPermission] = useState(policy.require_employer_permission);
  const [reason, setReason] = useState("");

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await sendJson("/automation-policy", "PATCH", {
        max_applications_per_day: Number(maxPerDay),
        min_autopilot_score: Number(minScore),
        require_employer_permission: employerPermission,
        scheduler_timezone: "Asia/Dubai",
        actor_id: "operator",
      });
      setSaved(true);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function stop() {
    if (!confirm("Activate the global emergency stop? Scheduled discovery, watchlist polling and manual runs will be blocked.")) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson("/automation/emergency-stop", "POST", {
        reason: reason.trim() || null,
        actor_id: "operator",
      });
      setReason("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function resume() {
    if (!confirm("Resume automation? Schedules will be able to create runs again.")) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson("/automation/resume", "POST", {
        reason: reason.trim() || null,
        actor_id: "operator",
      });
      setReason("");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ gap: 14 }}>
      {policy.emergency_stop ? (
        <div className="alert">
          <strong>Global emergency stop is ACTIVE.</strong> Scheduled discovery, watchlist and
          manual schedule runs are halted. Resume only after reviewing provider health and logs.
        </div>
      ) : (
        <div className="notice">
          Emergency stop is off. POC mode stays approval-first: there is no submission, message
          sending or autopilot execution path in this build.
        </div>
      )}

      <dl className="kv">
        <dt>Application mode</dt>
        <dd>
          <span className="badge info">approval</span>{" "}
          <span className="faint">profile-level setting</span>
        </dd>
        <dt>Autopilot</dt>
        <dd>
          <span className="badge neutral">{policy.autopilot_enabled ? "flag on — no path" : "off"}</span>{" "}
          <span className="faint">deferred beyond POC</span>
        </dd>
        <dt>Email sending</dt>
        <dd>
          <span className="badge neutral">{policy.email_send_enabled ? "flag on" : "off"}</span>{" "}
          <span className="faint">no email connector in POC</span>
        </dd>
        <dt>Scheduler timezone</dt>
        <dd className="mono">{policy.scheduler_timezone}</dd>
        <dt>Updated</dt>
        <dd>
          <span className="mono">{policy.updated_by}</span>
          {policy.updated_at ? <span className="cell-sub"> · {policy.updated_at}</span> : null}
        </dd>
      </dl>

      <form onSubmit={save}>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="policy-max-day">Max applications / day</label>
            <input
              id="policy-max-day"
              className="input"
              type="number"
              min={1}
              max={50}
              value={maxPerDay}
              onChange={(event) => setMaxPerDay(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field">
            <label htmlFor="policy-min-score">Min autopilot score (≥ 85)</label>
            <input
              id="policy-min-score"
              className="input"
              type="number"
              min={85}
              max={100}
              value={minScore}
              onChange={(event) => setMinScore(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="field" style={{ justifyContent: "flex-end" }}>
            <label className="check">
              <input
                type="checkbox"
                checked={employerPermission}
                onChange={(event) => setEmployerPermission(event.target.checked)}
                disabled={busy}
              />{" "}
              Require employer automation permission (future gate)
            </label>
          </div>
        </div>
        <div className="form-actions">
          <button className="button secondary" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save policy"}
          </button>
          {saved ? <span className="badge ok">saved</span> : null}
        </div>
      </form>

      <div className="card" style={{ background: "var(--surface-softer)" }}>
        <div className="card-body tight">
          <div className="field">
            <label htmlFor="stop-reason">Emergency stop / resume reason (audited)</label>
            <input
              id="stop-reason"
              className="input"
              placeholder="e.g. provider anomaly under investigation"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="form-actions" style={{ marginTop: 10 }}>
            {policy.emergency_stop ? (
              <button type="button" className="button primary" disabled={busy} onClick={resume}>
                Resume automation
              </button>
            ) : (
              <button type="button" className="button danger" disabled={busy} onClick={stop}>
                Emergency stop
              </button>
            )}
            <span className="faint mono" style={{ fontSize: 10.5 }}>
              every stop/resume appends an audit event
            </span>
          </div>
        </div>
      </div>
      {error ? <div className="alert">{error}</div> : null}
    </div>
  );
}
