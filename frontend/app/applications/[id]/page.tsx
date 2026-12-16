import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { ApplicationDetail } from "@/lib/types";
import { formatDateTime, relativeTime, titleCase } from "@/lib/format";
import {
  ApplicationStatusBadge,
  EmptyState,
  ErrorPanel,
  Meta,
  PageHeader,
  Score,
  Time,
} from "@/components/ui";
import { ApplicationControls } from "@/components/actions";
import { ExternalIcon } from "@/components/icons";

export default async function ApplicationDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { data: application, error, status } = await tryApi<ApplicationDetail>(`/api/applications/${id}`);

  if (!application) {
    if (status === 404) notFound();
    return (
      <>
        <PageHeader eyebrow="Application" title="Application" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        eyebrow="Application record"
        title={application.job_title ?? "Untitled role"}
        description={
          <span>
            {application.company_id ? (
              <Link href={`/companies/${application.company_id}`} className="link">
                {application.company_name ?? "Company"}
              </Link>
            ) : (
              application.company_name ?? "Unknown company"
            )}
            {application.location ? ` · ${application.location}` : ""}
          </span>
        }
        actions={
          <>
            <Link href={`/jobs/${application.job_id}`} className="button secondary">
              Job record
            </Link>
            {application.job_url ? (
              <a className="button secondary" href={application.job_url} target="_blank" rel="noreferrer">
                Original posting <ExternalIcon width={11} height={11} />
              </a>
            ) : null}
          </>
        }
      />

      <div className="stack">
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          <ApplicationStatusBadge status={String(application.status)} />
          {application.workplace_type ? <span className="chip">{titleCase(application.workplace_type)}</span> : null}
          {application.provider ? <span className="chip mono">{application.provider}</span> : null}
          {application.board ? <span className="chip mono">{application.board}</span> : null}
          {application.job_is_active === false ? <span className="badge neutral">job inactive</span> : null}
        </div>

        <div className="cols">
          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Status & notes</h2>
                <span className="mono faint">validated transitions</span>
              </div>
              <div className="card-body">
                <ApplicationControls
                  applicationId={application.id}
                  status={String(application.status)}
                  notes={application.notes}
                  followUpAt={application.follow_up_at}
                />
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>History</h2>
                <span className="mono faint">{application.events.length} event{application.events.length === 1 ? "" : "s"}</span>
              </div>
              {application.events.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No events yet" />
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>When</th>
                        <th>Kind</th>
                        <th>Transition</th>
                        <th>Note</th>
                        <th>By</th>
                      </tr>
                    </thead>
                    <tbody>
                      {application.events.map((event) => (
                        <tr key={event.id}>
                          <td className="dim nowrap">
                            <Time value={event.occurred_at} />
                          </td>
                          <td className="mono">{event.kind}</td>
                          <td className="dim nowrap">
                            {event.from_status ? `${event.from_status} → ` : ""}
                            {event.to_status ?? "—"}
                          </td>
                          <td className="dim">{event.note ?? "—"}</td>
                          <td className="mono faint nowrap">{event.created_by}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Logged contacts</h2>
                <span className="mono faint">manual outreach only</span>
              </div>
              {application.contacts.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No outreach logged">
                    Record a person and channel through the API or MCP; inferred or unapproved
                    addresses are refused.
                  </EmptyState>
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Person</th>
                        <th>Channel</th>
                        <th>Status</th>
                        <th>Contacted</th>
                        <th>Notes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {application.contacts.map((contact) => (
                        <tr key={contact.id}>
                          <td>
                            <Link href={`/people/${contact.person_id}`} className="link cell-title">
                              {contact.person_name ?? "Unknown"}
                            </Link>
                            {contact.role_type ? (
                              <div className="cell-sub">{titleCase(contact.role_type)}</div>
                            ) : null}
                          </td>
                          <td className="mono">{contact.channel}</td>
                          <td>
                            <span className={`badge ${contact.status === "contacted" ? "info" : contact.status === "responded" ? "ok" : contact.status === "bounced" ? "bad" : "neutral"}`}>
                              {contact.status}
                            </span>
                          </td>
                          <td className="dim nowrap">
                            <Time value={contact.contacted_at} />
                          </td>
                          <td className="dim">{contact.notes ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Details</h2>
              </div>
              <div className="card-body">
                <Meta
                  items={[
                    ["Company", application.company_name ?? "—"],
                    ["Location", application.location ?? "—"],
                    ["Applied", <Time key="a" value={application.applied_at} />],
                    ["Interview", <Time key="i" value={application.interview_at} />],
                    ["Follow up", <Time key="f" value={application.follow_up_at} />],
                    ["Last contact", <Time key="c" value={application.last_contact_at} />],
                    ["Closed", <Time key="x" value={application.closed_at} />],
                    ["Created", <Time key="cr" value={application.created_at} />],
                    ["Updated", relativeTime(application.updated_at)],
                    ["Source", application.created_by],
                    [
                      "CV",
                      application.cv ? (
                        <>
                          {application.cv.name}
                          {application.cv.version ? ` · ${application.cv.version}` : ""}
                        </>
                      ) : (
                        "—"
                      ),
                    ],
                  ]}
                />
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Match</h2>
              </div>
              <div className="card-body">
                {application.match ? (
                  <div className="stack">
                    <Score value={application.match.score} />
                    {application.match.matching_skills.length > 0 ? (
                      <div className="row" style={{ gap: 5, flexWrap: "wrap" }}>
                        {application.match.matching_skills.map((skill) => (
                          <span className="badge ok" key={skill}>
                            {skill}
                          </span>
                        ))}
                        {application.match.missing_skills.map((skill) => (
                          <span className="badge neutral" key={skill}>
                            missing: {skill}
                          </span>
                        ))}
                      </div>
                    ) : null}
                    {application.match.reasons.length > 0 ? (
                      <ul className="hunt-list">
                        {application.match.reasons.slice(0, 8).map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ) : (
                  <p className="faint">No candidate match stored for this application.</p>
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
    </>
  );
}
