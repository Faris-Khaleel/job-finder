import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Run } from "@/lib/types";
import { formatDuration, relativeTime, stageLabel } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, RunBadge, Time } from "@/components/ui";

export default async function RunsPage() {
  const { data, error } = await tryApi<Run[]>("/api/runs?limit=100");

  return (
    <>
      <PageHeader
        eyebrow="Pipeline"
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

        <div className="notice">
          A run is a URI-addressable job: <span className="mono">GET /api/runs/&lt;id&gt;</span> returns every
          task, its attempts, result counters and error. Workers claim tasks with{" "}
          <span className="mono">FOR UPDATE SKIP LOCKED</span>, so multiple workers can run safely.
        </div>
      </div>
    </>
  );
}
