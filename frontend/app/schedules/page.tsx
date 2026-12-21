import Link from "next/link";
import { tryApi } from "@/lib/api";
import type {
  Company,
  Page,
  ProviderHealth,
  Run,
  Schedule,
  ScheduleRun,
  WatchlistEntry,
} from "@/lib/types";
import {
  formatDubai,
  formatDuration,
  recurrenceLabel,
  relativeTime,
  stageLabel,
  timeUntil,
} from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, RunBadge } from "@/components/ui";
import {
  ScheduleActions,
  ScheduleCreateForm,
  ScheduleEditForm,
  WatchlistManager,
} from "@/components/schedules";

export default async function SchedulesPage() {
  const [schedulesResult, watchlistResult, companiesResult, healthResult, runsResult] =
    await Promise.all([
      tryApi<Schedule[]>("/api/schedules"),
      tryApi<WatchlistEntry[]>("/api/watchlist"),
      tryApi<Page<Company>>("/api/companies?page_size=200"),
      tryApi<ProviderHealth>("/api/providers/health"),
      tryApi<Run[]>("/api/runs?limit=150"),
    ]);
  const schedules = schedulesResult.data ?? [];
  const allRuns = (runsResult.data ?? []) as ScheduleRun[];
  const runsBySchedule = new Map<string, ScheduleRun[]>();
  for (const run of allRuns) {
    if (!run.schedule_id) continue;
    const list = runsBySchedule.get(run.schedule_id) ?? [];
    if (list.length < 8) list.push(run);
    runsBySchedule.set(run.schedule_id, list);
  }
  const health = healthResult.data;

  return (
    <>
      <PageHeader
        title="Schedules"
        description="Asia/Dubai schedules for discovery, priority company polling and expiry cleanup. Runs are idempotent per slot, never overlap and can be paused, resumed or triggered manually."
        actions={
          <>
            <Link href="/runs" className="button secondary">
              Execution logs
            </Link>
            <Link href="/settings" className="button primary">
              Policy &amp; kill switch
            </Link>
          </>
        }
      />

      <div className="stack">
        {schedulesResult.error ? <ErrorPanel message={schedulesResult.error} /> : null}
        {health?.halted ? (
          <div className="alert">
            <strong>Automation is halted by the global emergency stop.</strong> Schedules cannot
            create runs until automation is resumed from{" "}
            <Link href="/settings" className="link">
              Settings → Automation policy
            </Link>
            .
          </div>
        ) : null}

        <div className="grid-stats">
          <div className="card stat accent">
            <div className="stat-label">Schedules</div>
            <div className="stat-value">{schedules.length}</div>
            <div className="stat-foot">{schedules.filter((item) => item.enabled).length} enabled</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Active runs</div>
            <div className="stat-value">
              {schedules.filter((item) => item.active_run).length}
            </div>
            <div className="stat-foot">overlap is blocked per schedule</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Watchlist</div>
            <div className="stat-value">{watchlistResult.data?.length ?? 0}</div>
            <div className="stat-foot">priority companies polled hourly</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Timezone</div>
            <div className="stat-value" style={{ fontSize: 22 }}>
              Asia/Dubai
            </div>
            <div className="stat-foot">{health?.generated_at ? `health checked ${relativeTime(health.generated_at)}` : "POC fixed timezone"}</div>
          </div>
        </div>

        {schedules.length === 0 && !schedulesResult.error ? (
          <div className="card">
            <div className="card-body">
              <EmptyState title="No schedules yet">
                Default schedules are created on first load or by the worker maintenance tick.
              </EmptyState>
            </div>
          </div>
        ) : null}

        {schedules.map((schedule) => {
          const runs = runsBySchedule.get(schedule.id) ?? [];
          return (
            <section className="card" key={schedule.id}>
              <div className="card-head">
                <div>
                  <h2>{schedule.name}</h2>
                  <div className="cell-sub" style={{ marginTop: 4 }}>
                    <span className="mono">{schedule.kind}</span> · {recurrenceLabel(schedule.recurrence)} ·{" "}
                    <span className="mono">{schedule.timezone}</span>
                  </div>
                </div>
                <div className="row" style={{ gap: 8, justifyContent: "flex-end" }}>
                  <span className={`badge ${schedule.enabled ? "ok" : "neutral"}`}>
                    {schedule.enabled ? "enabled" : "paused"}
                  </span>
                  {schedule.active_run ? <span className="badge info">running</span> : null}
                  <span className="mono faint">next {formatDubai(schedule.next_run_at)}</span>
                </div>
              </div>
              <div className="card-body">
                <div className="cols">
                  <div className="stack" style={{ gap: 12 }}>
                    <dl className="kv" style={{ gridTemplateColumns: "150px minmax(0,1fr)" }}>
                      <dt>Next run</dt>
                      <dd>
                        {formatDubai(schedule.next_run_at)}
                        <div className="cell-sub">
                          {schedule.next_run_at ? timeUntil(schedule.next_run_at) : "paused — no next run"}
                        </div>
                      </dd>
                      <dt>Last run</dt>
                      <dd>
                        {formatDubai(schedule.last_run_at)}
                        <div className="cell-sub">
                          {schedule.last_run_at ? relativeTime(schedule.last_run_at) : "not yet run"}
                        </div>
                      </dd>
                      <dt>Paused at</dt>
                      <dd>{schedule.paused_at ? formatDubai(schedule.paused_at) : "—"}</dd>
                      <dt>Active run</dt>
                      <dd>
                        {schedule.active_run ? (
                          <Link href={`/runs/${schedule.active_run.id}`} className="link mono">
                            {schedule.active_run.id.slice(0, 8)} · {stageLabel(schedule.active_run.stage)}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </dd>
                      <dt>Updated by</dt>
                      <dd className="mono">{schedule.updated_by}</dd>
                    </dl>
                    <div>
                      <div className="field">
                        <label>Config</label>
                        <pre
                          className="mono"
                          style={{
                            margin: 0,
                            padding: 10,
                            background: "var(--surface-softer)",
                            border: "1px solid var(--line)",
                            borderRadius: "var(--radius-sm)",
                            fontSize: 11,
                            overflowX: "auto",
                          }}
                        >
                          {JSON.stringify(schedule.config ?? {}, null, 2)}
                        </pre>
                      </div>
                    </div>
                  </div>

                  <div className="stack" style={{ gap: 12 }}>
                    <ScheduleActions schedule={schedule} />
                    <ScheduleEditForm key={schedule.updated_at ?? schedule.id} schedule={schedule} />
                    <div className="notice">
                      Each due slot creates one run keyed by{" "}
                      <span className="mono">(schedule_id, scheduled_for)</span>. If a run is active,
                      the due slot waits; missed slots are skipped without catch-up storms.
                    </div>
                  </div>
                </div>

                <div style={{ marginTop: 16 }}>
                  <div className="spread" style={{ marginBottom: 8 }}>
                    <h3>Recent runs</h3>
                    <span className="mono faint">{runs.length}</span>
                  </div>
                  {runsResult.error ? (
                    <ErrorPanel message={runsResult.error} />
                  ) : runs.length === 0 ? (
                    <p className="faint">No runs yet for this schedule.</p>
                  ) : (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Run</th>
                            <th>Status</th>
                            <th>Trigger</th>
                            <th>Scheduled slot</th>
                            <th>Duration</th>
                            <th>Created</th>
                            <th>Error</th>
                          </tr>
                        </thead>
                        <tbody>
                          {runs.map((run) => (
                            <tr key={run.id}>
                              <td>
                                <Link href={`/runs/${run.id}`} className="mono link">
                                  {run.id.slice(0, 8)}
                                </Link>
                              </td>
                              <td>
                                <RunBadge status={run.status} />
                              </td>
                              <td className="dim">{run.triggered_by}</td>
                              <td className="dim nowrap">{formatDubai(run.scheduled_for)}</td>
                              <td className="mono dim nowrap">
                                {formatDuration(run.started_at, run.finished_at)}
                              </td>
                              <td className="dim nowrap">{relativeTime(run.created_at)}</td>
                              <td className="dim" style={{ maxWidth: 240, overflowWrap: "anywhere" }}>
                                {run.error ?? "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </div>
            </section>
          );
        })}

        <section className="card">
          <div className="card-head">
            <h2>New schedule</h2>
            <span className="mono faint">Asia/Dubai only</span>
          </div>
          <div className="card-body">
            <ScheduleCreateForm />
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Priority company watchlist</h2>
            <span className="mono faint">{watchlistResult.data?.length ?? 0} companies</span>
          </div>
          <div className="card-body">
            {watchlistResult.error ? (
              <ErrorPanel message={watchlistResult.error} />
            ) : (
              <WatchlistManager
                entries={watchlistResult.data ?? []}
                companies={companiesResult.data?.items ?? []}
              />
            )}
          </div>
        </section>
      </div>
    </>
  );
}
