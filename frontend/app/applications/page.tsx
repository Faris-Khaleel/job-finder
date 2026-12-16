import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Application, CandidateProfile } from "@/lib/types";
import { relativeTime, titleCase } from "@/lib/format";
import {
  ApplicationStatusBadge,
  EmptyState,
  ErrorPanel,
  PageHeader,
  Score,
  Time,
} from "@/components/ui";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

const PIPELINE_STATUSES = [
  "discovered",
  "shortlisted",
  "ready_to_apply",
  "applied",
  "contacted_recruiter",
  "follow_up_required",
  "interview_scheduled",
  "offer_received",
  "rejected",
  "not_relevant",
  "closed",
  "expired",
];

export default async function ApplicationsPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const status = one(params.status);
  const profileId = one(params.profile_id);

  const [allResult, followupsResult, profilesResult] = await Promise.all([
    tryApi<Application[]>("/api/applications?limit=500"),
    tryApi<Application[]>("/api/applications/followups?limit=50"),
    tryApi<CandidateProfile[]>("/api/candidate-profiles"),
  ]);
  const all = allResult.data ?? [];
  const followups = followupsResult.data ?? [];
  const profiles = profilesResult.data ?? [];
  const counts = new Map<string, number>();
  for (const application of all) {
    const key = String(application.status);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const applications = all.filter((application) => {
    if (status && String(application.status) !== status) return false;
    if (profileId && application.profile_id !== profileId) return false;
    return true;
  });
  const activeCount = all.filter(
    (application) =>
      !["not_relevant", "rejected", "closed", "expired"].includes(String(application.status)),
  ).length;

  return (
    <>
      <PageHeader
        eyebrow="Application tracker"
        title="Applications"
        description="Every status change is validated and appended to an audit history. The tracker records manual actions and never sends messages or submits applications."
        actions={
          <>
            <a className="button secondary" href="/api/proxy/applications/export" target="_blank" rel="noreferrer">
              Export shortlist JSON
            </a>
            <Link href="/jobs" className="button primary">
              Browse jobs
            </Link>
          </>
        }
      />

      <div className="stack">
        {allResult.error ? <ErrorPanel message={allResult.error} /> : null}

        <div className="grid-stats">
          <div className="card stat accent">
            <div className="stat-label">Tracked applications</div>
            <div className="stat-value">{all.length}</div>
            <div className="stat-foot">{activeCount} active in pipeline</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Follow-ups due</div>
            <div className="stat-value">{followups.length}</div>
            <div className="stat-foot">due date passed or flagged</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Interviews</div>
            <div className="stat-value">{counts.get("interview_scheduled") ?? 0}</div>
            <div className="stat-foot">scheduled stage</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Offers</div>
            <div className="stat-value">{counts.get("offer_received") ?? 0}</div>
            <div className="stat-foot">offer received stage</div>
          </div>
        </div>

        {followups.length > 0 ? (
          <section className="card">
            <div className="card-head">
              <h2>Pending follow-ups</h2>
              <span className="mono faint">{followups.length} due</span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Status</th>
                    <th>Follow up</th>
                    <th>Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {followups.slice(0, 20).map((application) => (
                    <tr key={application.id}>
                      <td>
                        <Link href={`/applications/${application.id}`} className="link cell-title">
                          {application.job_title ?? "Untitled role"}
                        </Link>
                        <div className="cell-sub">{application.company_name ?? "—"}</div>
                      </td>
                      <td>
                        <ApplicationStatusBadge status={String(application.status)} />
                      </td>
                      <td className="dim nowrap">
                        <Time value={application.follow_up_at} />
                      </td>
                      <td className="dim">{application.notes ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}

        <section className="card">
          <div className="card-head">
            <h2>Pipeline</h2>
            <Link className="button ghost small" href="/applications">
              Clear filters
            </Link>
          </div>
          <div className="card-body">
            <div className="pipeline-grid">
              {PIPELINE_STATUSES.map((item) => {
                const active = status === item;
                return (
                  <Link
                    key={item}
                    href={active ? "/applications" : `/applications?status=${item}`}
                    className={`pipeline-cell${active ? " active" : ""}`}
                  >
                    <span className="pipeline-count">{counts.get(item) ?? 0}</span>
                    <span className="pipeline-label">{titleCase(item)}</span>
                  </Link>
                );
              })}
            </div>
          </div>
        </section>

        <form className="card filters" method="get">
          <div className="field">
            <label htmlFor="status">Status</label>
            <select id="status" name="status" className="select" defaultValue={status}>
              <option value="">All statuses</option>
              {PIPELINE_STATUSES.map((item) => (
                <option key={item} value={item}>
                  {titleCase(item)}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="profile_id">Candidate profile</label>
            <select id="profile_id" name="profile_id" className="select" defaultValue={profileId}>
              <option value="">All profiles</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name}
                </option>
              ))}
            </select>
          </div>
          <button className="button secondary" type="submit">
            Filter
          </button>
        </form>

        <section className="card">
          <div className="card-head">
            <h2>{applications.length.toLocaleString()} application{applications.length === 1 ? "" : "s"}</h2>
            <span className="mono faint">newest activity first</span>
          </div>
          {applications.length === 0 ? (
            <div className="card-body">
              <EmptyState title="No applications in this view">
                Open a job and click “Track application” to add it to the pipeline.
              </EmptyState>
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Status</th>
                    <th>Match</th>
                    <th>CV</th>
                    <th>Applied</th>
                    <th>Follow up</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {applications.map((application) => (
                    <tr key={application.id}>
                      <td>
                        <Link href={`/applications/${application.id}`} className="link cell-title">
                          {application.job_title ?? "Untitled role"}
                        </Link>
                        <div className="cell-sub">
                          {application.company_id ? (
                            <Link href={`/companies/${application.company_id}`} className="link">
                              {application.company_name ?? "—"}
                            </Link>
                          ) : (
                            application.company_name ?? "—"
                          )}
                          {application.location ? ` · ${application.location}` : ""}
                        </div>
                      </td>
                      <td>
                        <ApplicationStatusBadge status={String(application.status)} />
                      </td>
                      <td>
                        {application.match ? (
                          <Score value={application.match.score} />
                        ) : (
                          <span className="faint">—</span>
                        )}
                      </td>
                      <td className="dim">
                        {application.cv ? (
                          <>
                            {application.cv.name}
                            {application.cv.version ? (
                              <div className="cell-sub">{application.cv.version}</div>
                            ) : null}
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="dim nowrap">
                        <Time value={application.applied_at} />
                      </td>
                      <td className="dim nowrap">
                        {application.follow_up_at ? <Time value={application.follow_up_at} /> : "—"}
                      </td>
                      <td className="dim nowrap">{relativeTime(application.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
