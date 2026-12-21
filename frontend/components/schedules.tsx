"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { sendJson } from "@/lib/client";
import type { Company, Schedule, WatchlistEntry } from "@/lib/types";
import { formatDubai } from "@/lib/format";
import { PlayIcon } from "./icons";

const PRIORITIES = ["urgent", "high", "normal", "low"];

export function ScheduleActions({ schedule }: { schedule: Schedule }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    setBusy("toggle");
    setError(null);
    try {
      await sendJson(`/schedules/${schedule.id}`, "PATCH", {
        enabled: !schedule.enabled,
        actor_id: "operator",
      });
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  async function runNow() {
    setBusy("run");
    setError(null);
    try {
      await sendJson(`/schedules/${schedule.id}/run-now`, "POST", {});
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="row" style={{ gap: 8 }}>
        <button
          type="button"
          className="button secondary small"
          disabled={busy !== null}
          onClick={toggle}
        >
          {busy === "toggle" ? "Saving…" : schedule.enabled ? "Pause" : "Resume"}
        </button>
        <button
          type="button"
          className="button primary small"
          disabled={busy !== null || Boolean(schedule.active_run)}
          onClick={runNow}
        >
          <PlayIcon width={12} height={12} />
          {busy === "run" ? "Starting…" : "Run now"}
        </button>
      </div>
      {schedule.active_run ? (
        <span className="cell-sub">active run {schedule.active_run.id.slice(0, 8)} · non-overlapping</span>
      ) : null}
      {error ? <span className="badge bad">{error}</span> : null}
    </div>
  );
}

function RecurrenceFields({
  kind,
  setKind,
  minutes,
  setMinutes,
  anchor,
  setAnchor,
  time,
  setTime,
  disabled,
}: {
  kind: string;
  setKind: (value: string) => void;
  minutes: string;
  setMinutes: (value: string) => void;
  anchor: string;
  setAnchor: (value: string) => void;
  time: string;
  setTime: (value: string) => void;
  disabled?: boolean;
}) {
  return (
    <>
      <div className="field">
        <label>Recurrence</label>
        <select
          className="select"
          value={kind}
          onChange={(event) => setKind(event.target.value)}
          disabled={disabled}
        >
          <option value="interval">Interval (minutes)</option>
          <option value="daily">Daily at HH:MM</option>
        </select>
      </div>
      {kind === "daily" ? (
        <div className="field">
          <label>Time (Asia/Dubai)</label>
          <input
            className="input"
            type="time"
            value={time}
            onChange={(event) => setTime(event.target.value)}
            disabled={disabled}
          />
        </div>
      ) : (
        <>
          <div className="field" style={{ width: 110 }}>
            <label>Minutes</label>
            <input
              className="input"
              type="number"
              min={5}
              max={1440}
              value={minutes}
              onChange={(event) => setMinutes(event.target.value)}
              disabled={disabled}
            />
          </div>
          <div className="field" style={{ width: 110 }}>
            <label>Anchor HH:MM</label>
            <input
              className="input"
              type="time"
              value={anchor}
              onChange={(event) => setAnchor(event.target.value)}
              disabled={disabled}
            />
          </div>
        </>
      )}
    </>
  );
}

export function ScheduleEditForm({ schedule }: { schedule: Schedule }) {
  const router = useRouter();
  const initial = schedule.recurrence ?? {};
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState(String(initial.kind ?? "interval"));
  const [minutes, setMinutes] = useState(String(initial.minutes ?? 60));
  const [anchor, setAnchor] = useState(String(initial.anchor ?? "00:00"));
  const [time, setTime] = useState(String(initial.time ?? "02:00"));
  const [configText, setConfigText] = useState(JSON.stringify(schedule.config ?? {}, null, 2));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      let config: Record<string, unknown>;
      try {
        config = JSON.parse(configText || "{}");
      } catch {
        throw new Error("Config must be valid JSON.");
      }
      const recurrence =
        kind === "daily"
          ? { kind: "daily", time }
          : { kind: "interval", minutes: Number(minutes), anchor: anchor || undefined };
      await sendJson(`/schedules/${schedule.id}`, "PATCH", {
        recurrence,
        config,
        actor_id: "operator",
      });
      setOpen(false);
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" className="button ghost small" onClick={() => setOpen(true)}>
        Edit recurrence
      </button>
    );
  }

  return (
    <form onSubmit={submit} className="card" style={{ background: "var(--surface-softer)", marginTop: 8 }}>
      <div className="card-body tight">
        <div className="form-grid">
          <RecurrenceFields
            kind={kind}
            setKind={setKind}
            minutes={minutes}
            setMinutes={setMinutes}
            anchor={anchor}
            setAnchor={setAnchor}
            time={time}
            setTime={setTime}
            disabled={busy}
          />
        </div>
        <div className="field" style={{ marginTop: 10 }}>
          <label>Config JSON (passed to the stage)</label>
          <textarea
            className="textarea"
            style={{ minHeight: 70, fontFamily: "var(--font-mono)", fontSize: 11.5 }}
            value={configText}
            onChange={(event) => setConfigText(event.target.value)}
            disabled={busy}
          />
        </div>
        <div className="form-actions" style={{ marginTop: 10 }}>
          <button className="button primary small" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save schedule"}
          </button>
          <button
            type="button"
            className="button ghost small"
            disabled={busy}
            onClick={() => setOpen(false)}
          >
            Cancel
          </button>
          {error ? <span className="badge bad">{error}</span> : null}
        </div>
      </div>
    </form>
  );
}

export function ScheduleCreateForm() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [scheduleKind, setScheduleKind] = useState("discovery");
  const [kind, setKind] = useState("interval");
  const [minutes, setMinutes] = useState("180");
  const [anchor, setAnchor] = useState("00:00");
  const [time, setTime] = useState("02:00");
  const [configText, setConfigText] = useState("{}");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      let config: Record<string, unknown>;
      try {
        config = JSON.parse(configText || "{}");
      } catch {
        throw new Error("Config must be valid JSON.");
      }
      const recurrence =
        kind === "daily"
          ? { kind: "daily", time }
          : { kind: "interval", minutes: Number(minutes), anchor: anchor || undefined };
      await sendJson("/schedules", "POST", {
        name: name.trim(),
        kind: scheduleKind,
        timezone: "Asia/Dubai",
        recurrence,
        config,
        actor_id: "operator",
      });
      setName("");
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
        <div className="field grow">
          <label htmlFor="sched-name">Name</label>
          <input
            id="sched-name"
            className="input"
            required
            placeholder="Evening QA discovery"
            value={name}
            onChange={(event) => setName(event.target.value)}
            disabled={busy}
          />
        </div>
        <div className="field">
          <label htmlFor="sched-kind">Stage kind</label>
          <select
            id="sched-kind"
            className="select"
            value={scheduleKind}
            onChange={(event) => setScheduleKind(event.target.value)}
            disabled={busy}
          >
            <option value="discovery">discovery</option>
            <option value="watchlist">watchlist</option>
            <option value="expiry">expiry</option>
          </select>
        </div>
        <RecurrenceFields
          kind={kind}
          setKind={setKind}
          minutes={minutes}
          setMinutes={setMinutes}
          anchor={anchor}
          setAnchor={setAnchor}
          time={time}
          setTime={setTime}
          disabled={busy}
        />
        <div className="field grow">
          <label htmlFor="sched-config">Config JSON</label>
          <input
            id="sched-config"
            className="input mono"
            value={configText}
            onChange={(event) => setConfigText(event.target.value)}
            disabled={busy}
          />
        </div>
      </div>
      <div className="form-actions">
        <button className="button primary" type="submit" disabled={busy || !name.trim()}>
          {busy ? "Creating…" : "Create schedule"}
        </button>
        <span className="faint mono" style={{ fontSize: 10.5 }}>
          timezone fixed to Asia/Dubai in this POC
        </span>
        {error ? <span className="badge bad">{error}</span> : null}
      </div>
    </form>
  );
}

export function WatchlistManager({
  entries,
  companies,
}: {
  entries: WatchlistEntry[];
  companies: Company[];
}) {
  const router = useRouter();
  const watched = new Set(entries.map((entry) => entry.company_id));
  const available = companies.filter((company) => !watched.has(company.id));
  const [companyId, setCompanyId] = useState(available[0]?.id ?? "");
  const [priority, setPriority] = useState("normal");
  const [interval, setIntervalValue] = useState("60");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function add(event: React.FormEvent) {
    event.preventDefault();
    if (!companyId) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson("/watchlist", "POST", {
        company_id: companyId,
        priority,
        check_interval_minutes: Number(interval),
        actor_id: "operator",
      });
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function update(entry: WatchlistEntry, changes: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/watchlist/${entry.id}`, "PATCH", { ...changes, actor_id: "operator" });
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  async function remove(entry: WatchlistEntry) {
    if (!confirm(`Remove ${entry.company_name ?? "this company"} from the priority watchlist?`)) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/watchlist/${entry.id}`, "DELETE");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" style={{ gap: 14 }}>
      <form onSubmit={add} className="filters" style={{ padding: 0 }}>
        <div className="field grow">
          <label htmlFor="watch-company">Company</label>
          <select
            id="watch-company"
            className="select"
            value={companyId}
            onChange={(event) => setCompanyId(event.target.value)}
            disabled={busy || available.length === 0}
          >
            {available.length === 0 ? <option value="">All companies are on the watchlist</option> : null}
            {available.map((company) => (
              <option key={company.id} value={company.id}>
                {company.name} · {company.domain}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="watch-priority">Priority</label>
          <select
            id="watch-priority"
            className="select"
            value={priority}
            onChange={(event) => setPriority(event.target.value)}
            disabled={busy}
          >
            {PRIORITIES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </div>
        <div className="field" style={{ width: 110 }}>
          <label htmlFor="watch-interval">Minutes</label>
          <input
            id="watch-interval"
            className="input"
            type="number"
            min={5}
            max={1440}
            value={interval}
            onChange={(event) => setIntervalValue(event.target.value)}
            disabled={busy}
          />
        </div>
        <button className="button secondary" type="submit" disabled={busy || !companyId}>
          Add to watchlist
        </button>
      </form>
      {error ? <div className="alert">{error}</div> : null}
      {entries.length === 0 ? (
        <p className="faint">No priority companies yet. The hourly watchlist poll will skip until one is added.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Company</th>
                <th>Priority</th>
                <th>Interval</th>
                <th>Last checked</th>
                <th className="num">Active jobs</th>
                <th>Enabled</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <td>
                    <div className="cell-title">{entry.company_name ?? "—"}</div>
                    <div className="cell-sub mono">{entry.company_domain ?? "—"}</div>
                  </td>
                  <td>
                    <select
                      className="select"
                      value={entry.priority}
                      disabled={busy}
                      onChange={(event) => update(entry, { priority: event.target.value })}
                    >
                      {PRIORITIES.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <input
                      className="input"
                      style={{ width: 82 }}
                      type="number"
                      min={5}
                      max={1440}
                      defaultValue={entry.check_interval_minutes}
                      disabled={busy}
                      onBlur={(event) => {
                        const next = Number(event.target.value);
                        if (next && next !== entry.check_interval_minutes) {
                          update(entry, { check_interval_minutes: next });
                        }
                      }}
                    />
                    <span className="faint mono" style={{ fontSize: 10.5 }}> min</span>
                  </td>
                  <td className="dim nowrap">{formatDubai(entry.last_checked_at)}</td>
                  <td className="num">{entry.active_jobs ?? 0}</td>
                  <td>
                    <button
                      type="button"
                      className={`button small ${entry.enabled ? "secondary" : "ghost"}`}
                      disabled={busy}
                      onClick={() => update(entry, { enabled: !entry.enabled })}
                    >
                      {entry.enabled ? "enabled" : "paused"}
                    </button>
                  </td>
                  <td style={{ textAlign: "right" }}>
                    <button
                      type="button"
                      className="button danger small"
                      disabled={busy}
                      onClick={() => remove(entry)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
