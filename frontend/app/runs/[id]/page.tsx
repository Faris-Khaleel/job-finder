import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { RunDetail } from "@/lib/types";
import { formatDuration, stageLabel, titleCase } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, RunBadge, Time } from "@/components/ui";
import { CancelRun } from "@/components/actions";

/** Compact one-line summary of a task result; nested objects are counted. */
function resultSummary(result: Record<string, unknown> | null | undefined): string {
  if (!result) return "—";
  const parts: string[] = [];
  for (const [key, value] of Object.entries(result)) {
    if (value === null || value === undefined) continue;
    if (typeof value === "object") {
      const count = Array.isArray(value) ? value.length : Object.keys(value).length;
      parts.push(`${key}: ${count} ${Array.isArray(value) ? "items" : "fields"}`);
    } else {
      parts.push(`${key}: ${String(value)}`);
    }
  }
  return parts.length ? parts.join(" · ") : "—";
}

function StatLine({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="spread" style={{ padding: "7px 0", borderBottom: "1px solid var(--line)" }}>
      <span className="dim">{label.replace(/_/g, " ")}</span>
      <span className="mono">{value}</span>
    </div>
  );
}

export default async function RunDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { data: run, error } = await tryApi<RunDetail>(`/api/runs/${id}`);

  if (!run) {
    if (error?.includes("404")) notFound();
    return (
      <>
        <PageHeader eyebrow="Run" title="Discovery run" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const stats = run.stats ?? {};
  const byStage = stats.by_stage ?? {};
  const failures = run.tasks.filter((task) => task.status === "failed");

  return (
    <>
      <PageHeader
        eyebrow="Run detail"
        title={`Run ${run.id.slice(0, 8)}`}
        description={
          <>
            {run.triggered_by} · started <Time value={run.started_at} /> · duration{" "}
            {formatDuration(run.started_at, run.finished_at)}
          </>
        }
        actions={
          <>
            <Link href="/runs" className="button ghost">
              ← All runs
            </Link>
            <CancelRun runId={run.id} disabled={!["pending", "running"].includes(run.status)} />
          </>
        }
      />

      <div className="stack">
        <div className="row" style={{ gap: 8 }}>
          <RunBadge status={run.status} />
          <span className="chip mono">stage {stageLabel(run.stage)}</span>
          <span className="chip mono">{stats.tasks_completed ?? 0} completed</span>
          <span className="chip mono">{stats.tasks_failed ?? 0} failed</span>
          {run.campaign_id ? (
            <Link className="chip" href={`/campaigns/${run.campaign_id}`}>
              campaign ↗
            </Link>
          ) : null}
        </div>

        {run.error ? <div className="alert">{run.error}</div> : null}

        <div className="cols">
          <section className="card">
            <div className="card-head">
              <h2>Tasks</h2>
              <span className="mono faint">{run.tasks.length}</span>
            </div>
            {run.tasks.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No tasks queued yet" />
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Status</th>
                      <th className="num">Attempts</th>
                      <th>Result</th>
                      <th>Finished</th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.tasks.map((task) => (
                      <tr key={task.id}>
                        <td>
                          <span className="cell-title" style={{ fontSize: 12.5 }}>
                            {task.stage.replace(/_/g, " ")}
                          </span>
                          <div className="cell-sub mono">{task.task_type}</div>
                        </td>
                        <td>
                          <span
                            className={`badge ${
                              task.status === "completed"
                                ? "ok"
                                : task.status === "failed"
                                  ? "bad"
                                  : task.status === "running"
                                    ? "info"
                                    : "neutral"
                            }`}
                          >
                            {task.status}
                          </span>
                          {task.error ? <div className="cell-sub badge bad">{task.error}</div> : null}
                        </td>
                        <td className="num">
                          {task.attempts}/{task.max_attempts}
                        </td>
                        <td>
                          <span className="mono faint" style={{ fontSize: 10.5, overflowWrap: "anywhere" }}>
                            {resultSummary(task.result).slice(0, 120)}
                          </span>
                        </td>
                        <td className="dim nowrap">
                          <Time value={task.finished_at} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Totals</h2>
              </div>
              <div className="card-body" style={{ paddingTop: 8, paddingBottom: 8 }}>
                <StatLine label="Tasks total" value={stats.tasks_total ?? 0} />
                <StatLine label="Completed" value={stats.tasks_completed ?? 0} />
                <StatLine label="Failed" value={stats.tasks_failed ?? 0} />
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>By stage</h2>
              </div>
              <div className="card-body">
                {Object.keys(byStage).length === 0 ? (
                  <p className="faint">No stage counters yet.</p>
                ) : (
                  <div className="stack" style={{ gap: 16 }}>
                    {Object.entries(byStage).map(([stage, counters]) => (
                      <div key={stage}>
                        <div className="cell-title" style={{ marginBottom: 5 }}>
                          {titleCase(stage)}
                        </div>
                        {Object.entries(counters)
                          .filter(([key]) => key !== "tasks")
                          .map(([key, value]) => (
                            <StatLine key={key} label={key} value={value} />
                          ))}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {failures.length > 0 ? (
              <section className="card">
                <div className="card-head">
                  <h2>Failure detail</h2>
                </div>
                <div className="card-body">
                  {failures.map((task) => (
                    <div key={task.id} style={{ marginBottom: 10 }}>
                      <div className="cell-title">{task.stage}</div>
                      <div className="alert" style={{ marginTop: 4 }}>
                        {task.error}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}
          </div>
        </div>
      </div>
    </>
  );
}
