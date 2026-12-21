import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { AuditEvent, ExecutionLog, Run } from "@/lib/types";
import { formatDuration, relativeTime, stageLabel } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, RunBadge, Time } from "@/components/ui";

function summarizeJson(value: Record<string, unknown> | null | undefined): string {
  if (!value) return "—";
  const entries = Object.entries(value).filter(([, item]) => item !== null && item !== undefined);
  if (entries.length === 0) return "—";
  const text = entries
    .map(([key, item]) => `${key}=${typeof item === "string" ? item : JSON.stringify(item)}`)
    .join(" · ");
  return text.length > 220 ? `${text.slice(0, 220)}…` : text;
}

export default async function RunsPage() {
  const [runsResult, logsResult, auditResult] = await Promise.all([
    tryApi<Run[]>("/api/runs?limit=100"),
    tryApi<ExecutionLog[]>("/api/execution-logs?limit=100"),
    tryApi<AuditEvent[]>("/api/audit-events?limit=100"),
  ]);
  const { data, error } = runsResult;
  const logs = logsResult.data ?? [];
  const audit = auditResult.data ?? [];

  return (
    <>
      <PageHeader
        title="Discovery runs"
        description="Every stage is a row in the task queue. Failed tasks retry with backoff and resume from where they stopped."
      />

      <div className="stack">
        {error ? <ErrorPanel message={error} /> : null}

        <section className="card">
          <div className="card-head">
            <h2>Recent runs</h2>
            <span className="mono faint">{data?.length ?? 0}</span>
          </div>
          {data && data.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No runs yet">Start one from a campaign or a company record.</EmptyState>
            </div>
          ) : data ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Status</th>
                    <th>Final / current stage</th>
                    <th className="num">Tasks</th>
                    <th className="num">Failed</th>
                    <th>Duration</th>
                    <th>Triggered</th>
                    <th>Started</th>
                  </tr>
                </thead>
                <tbody>
                  {data.map((run) => {
                    const stats = run.stats ?? {};
                    return (
                      <tr key={run.id}>
                        <td>
                          <Link href={`/runs/${run.id}`} className="mono link">
                            {run.id.slice(0, 8)}
                          </Link>
                          {run.error ? <div className="cell-sub badge bad">error</div> : null}
                        </td>
                        <td>
                          <RunBadge status={run.status} />
                        </td>
                        <td className="dim nowrap">{stageLabel(run.stage)}</td>
                        <td className="num">
                          {stats.tasks_completed ?? 0}/{stats.tasks_total ?? 0}
                        </td>
                        <td className="num dim">{stats.tasks_failed ?? 0}</td>
                        <td className="mono dim nowrap">
                          {formatDuration(run.started_at, run.finished_at)}
                        </td>
                        <td className="dim">{run.triggered_by}</td>
                        <td className="dim nowrap" title={run.created_at}>
                          {relativeTime(run.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>

        <section className="card">
          <div className="card-head">
            <h2>Execution logs</h2>
            <span className="mono faint">{logs.length} recent task{logs.length === 1 ? "" : "s"}</span>
          </div>
          {logsResult.error ? (
            <div className="card-body">
              <ErrorPanel message={logsResult.error} />
            </div>
          ) : logs.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No task executions yet">
                Scheduled discovery, watchlist and manual run-now tasks appear here with attempts and
                result counters.
              </EmptyState>
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Run</th>
                    <th>Stage</th>
                    <th>Status</th>
                    <th className="num">Attempts</th>
                    <th>Error</th>
                    <th>Result summary</th>
                  </tr>
                </thead>
                <tbody>
                  {logs.map((log) => (
                    <tr key={log.id}>
                      <td className="dim nowrap">
                        <Time value={log.finished_at ?? log.started_at ?? log.created_at} />
                      </td>
                      <td>
                        <Link href={`/runs/${log.run_id}`} className="mono link">
                          {log.run_id.slice(0, 8)}
                        </Link>
                        <div className="cell-sub">
                          {log.run_kind ?? "campaign"} · {log.triggered_by ?? "—"}
                        </div>
                      </td>
                      <td>
                        <span className="mono">{log.stage}</span>
                        <div className="cell-sub">{log.task_type}</div>
                      </td>
                      <td>
                        <RunBadge status={log.status} />
                      </td>
                      <td className="num">
                        {log.attempts}/{log.max_attempts}
                      </td>
                      <td className="dim" style={{ maxWidth: 220, overflowWrap: "anywhere" }}>
                        {log.error ?? "—"}
                      </td>
                      <td className="dim" style={{ maxWidth: 380, overflowWrap: "anywhere" }}>
                        <span className="mono" style={{ fontSize: 11 }}>
                          {summarizeJson(log.result)}
                        </span>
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
            <h2>Audit events</h2>
            <span className="mono faint">{audit.length} recent · append-only</span>
          </div>
          {auditResult.error ? (
            <div className="card-body">
              <ErrorPanel message={auditResult.error} />
            </div>
          ) : audit.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No audit events yet">
                Approval decisions, policy changes, schedule edits and profile updates are recorded
                here.
              </EmptyState>
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Actor</th>
                    <th>Action</th>
                    <th>Entity</th>
                    <th>Payload</th>
                  </tr>
                </thead>
                <tbody>
                  {audit.map((event) => (
                    <tr key={event.id}>
                      <td className="dim nowrap">
                        <Time value={event.created_at} />
                      </td>
                      <td>
                        <span className="mono">{event.actor_id ?? "—"}</span>
                        <div className="cell-sub">{event.actor_type}</div>
                      </td>
                      <td>
                        <span className="badge neutral">{event.action}</span>
                      </td>
                      <td className="dim">
                        <span className="mono">{event.entity_type}</span>
                        {event.entity_id ? (
                          <div className="cell-sub mono">{event.entity_id.slice(0, 12)}</div>
                        ) : null}
                      </td>
                      <td className="dim" style={{ maxWidth: 420, overflowWrap: "anywhere" }}>
                        <span className="mono" style={{ fontSize: 11 }}>
                          {summarizeJson(event.payload)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="notice">
          A run is a URI-addressable job: <span className="mono">GET /api/runs/&lt;id&gt;</span> returns every
          task, its attempts, result counters and error. Workers claim tasks with{" "}
          <span className="mono">FOR UPDATE SKIP LOCKED</span>, so multiple workers can run safely.
        </div>
      </div>
    </>
  );
}
