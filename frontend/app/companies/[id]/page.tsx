import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { CompanyDetail, Evidence, Job } from "@/lib/types";
import { relativeTime, titleCase } from "@/lib/format";
import {
  ClassificationBadge,
  EmptyState,
  ErrorPanel,
  Meta,
  PageHeader,
  ReviewBadge,
  Score,
  Time,
} from "@/components/ui";
import { CompanyAutomationToggle, CompanyReview, RunButton } from "@/components/actions";
import { ExternalIcon } from "@/components/icons";

export default async function CompanyDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const [companyResult, jobsResult, evidenceResult] = await Promise.all([
    tryApi<CompanyDetail>(`/api/companies/${id}`),
    tryApi<Job[]>(`/api/companies/${id}/jobs`),
    tryApi<Evidence[]>(`/api/companies/${id}/evidence`),
  ]);

  if (!companyResult.data) {
    if (companyResult.status === 404) notFound();
    return (
      <>
        <PageHeader title="Company" />
        <ErrorPanel message={companyResult.error ?? "Unknown error"} />
      </>
    );
  }

  const company = companyResult.data;
  const jobs = jobsResult.data ?? [];
  const evidence = evidenceResult.data ?? [];
  const activeJobs = jobs.filter((job) => job.is_active);

  return (
    <>
      <PageHeader
        title={company.name}
        description={company.description ? company.description.slice(0, 320) : undefined}
        actions={
          <>
            <RunButton path={`/companies/${company.id}/refresh`} label="Re-enrich" variant="secondary" />
            <CompanyReview companyId={company.id} status={company.review_status} />
          </>
        }
      />

      <div className="stack">
        <div className="row" style={{ gap: 8 }}>
          {company.website_url ? (
            <a className="chip" href={company.website_url} target="_blank" rel="noreferrer">
              {company.domain} <ExternalIcon width={11} height={11} />
            </a>
          ) : null}
          {company.industry ? <span className="chip">{company.industry}</span> : null}
          {company.hq_city ? <span className="chip">{company.hq_city}</span> : null}
          {company.employee_count_range ? (
            <span className="chip">{company.employee_count_range} employees</span>
          ) : null}
          {company.funding_stage ? <span className="chip">{titleCase(company.funding_stage)}</span> : null}
          <span className="chip mono">confidence {company.confidence.toFixed(2)}</span>
          <ReviewBadge status={company.review_status} />
        </div>
        <CompanyAutomationToggle
          companyId={company.id}
          allowed={Boolean(company.automation_allowed)}
          blockReason={company.automation_block_reason ?? null}
          allowedBy={company.automation_allowed_by ?? null}
        />

        <div className="cols">
          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>People</h2>
                <Link href={`/people?company_id=${company.id}`} className="button ghost small">
                  All {company.people_count} →
                </Link>
              </div>
              {company.top_people.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No people discovered yet">
                    Re-enrich the company or start a campaign targeting this domain.
                  </EmptyState>
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Person</th>
                        <th>Department</th>
                        <th>Email</th>
                        <th className="num">Score</th>
                        <th>Review</th>
                      </tr>
                    </thead>
                    <tbody>
                      {company.top_people.map((person) => (
                        <tr key={person.id}>
                          <td>
                            <div className="cell-main">
                              <span className="avatar">
                                {person.full_name
                                  .split(" ")
                                  .slice(0, 2)
                                  .map((part) => part[0])
                                  .join("")}
                              </span>
                              <span style={{ minWidth: 0 }}>
                                <Link href={`/people/${person.id}`} className="link cell-title">
                                  {person.full_name}
                                </Link>
                                <div className="cell-sub">{person.current_title ?? "—"}</div>
                              </span>
                            </div>
                          </td>
                          <td className="dim nowrap">{titleCase(person.department)}</td>
                          <td>
                            <div className="cell-main">
                              <ClassificationBadge value={person.best_contact_classification} />
                            </div>
                            {person.email ? (
                              <div className="cell-sub mono">{person.email}</div>
                            ) : null}
                          </td>
                          <td className="num">
                            <Score value={person.relevance_score} />
                          </td>
                          <td>
                            <ReviewBadge status={person.review_status} />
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
                <h2>Job openings</h2>
                <span className="mono faint">{activeJobs.length} active</span>
              </div>
              {jobs.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No postings found">
                    The careers page or ATS may block unauthenticated reads.
                  </EmptyState>
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Role</th>
                        <th>Department</th>
                        <th>Location</th>
                        <th>Source</th>
                        <th className="num">Score</th>
                        <th>Posted</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jobs.slice(0, 60).map((job) => (
                        <tr key={job.id}>
                          <td>
                            <Link href={`/jobs/${job.id}`} className="link cell-title">
                              {job.title}
                            </Link>
                            <div className="cell-sub">
                              {job.workplace_type ? `${titleCase(job.workplace_type)} · ` : ""}
                              <a href={job.url} target="_blank" rel="noreferrer" className="link">
                                posting
                              </a>
                            </div>
                          </td>
                          <td className="dim nowrap">{job.department ?? "—"}</td>
                          <td className="dim nowrap">{job.location ?? "—"}</td>
                          <td className="mono faint nowrap">
                            {job.board ?? job.provider ?? job.source ?? "careers"}
                          </td>
                          <td className="num">
                            <Score value={job.relevance_score ?? 0} />
                          </td>
                          <td className="dim nowrap">
                            <Time value={job.posted_at} />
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
                <h2>Evidence</h2>
                <span className="mono faint">{evidence.length} fields</span>
              </div>
              <div className="card-body">
                {evidence.length === 0 ? (
                  <p className="faint">No company-level evidence recorded.</p>
                ) : (
                  <div className="evidence">
                    {evidence.slice(0, 40).map((row) => (
                      <div className="evidence-item" key={row.id}>
                        <span className="evidence-field">{row.field}</span>
                        <span>
                          <span>{row.value ?? "—"}</span>
                          {row.source_url ? (
                            <div>
                              <a className="ext" href={row.source_url} target="_blank" rel="noreferrer">
                                {row.source_url.slice(0, 90)}
                              </a>
                            </div>
                          ) : null}
                        </span>
                        <span className="mono faint conf">{row.confidence.toFixed(2)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Profile</h2>
              </div>
              <div className="card-body">
                <Meta
                  items={[
                    ["Domain", <span className="mono" key="d">{company.domain}</span>],
                    ["Industry", company.industry ?? "—"],
                    ["HQ", [company.hq_city, company.hq_country].filter(Boolean).join(", ") || "—"],
                    [
                      "Careers",
                      company.careers_url ? (
                        <a className="ext" href={company.careers_url} target="_blank" rel="noreferrer">
                          {company.careers_url.replace(/^https?:\/\//, "").slice(0, 40)}
                        </a>
                      ) : (
                        "—"
                      ),
                    ],
                    [
                      "LinkedIn",
                      company.linkedin_url ? (
                        <a className="ext" href={company.linkedin_url} target="_blank" rel="noreferrer">
                          company page
                        </a>
                      ) : (
                        "—"
                      ),
                    ],
                    ["Employees", company.employee_count_range ?? company.employee_count ?? "—"],
                    ["Discovered", <Time key="t" value={company.discovered_at} />],
                    ["Last enriched", <Time key="e" value={company.last_enriched_at} />],
                    ["Confidence", company.confidence.toFixed(2)],
                    ["Status", company.status],
                  ]}
                />
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Locations</h2>
              </div>
              <div className="card-body">
                {company.locations.length === 0 ? (
                  <p className="faint">No locations recorded.</p>
                ) : (
                  <div className="stack" style={{ gap: 12 }}>
                    {company.locations.map((location) => (
                      <div key={location.id}>
                        <div className="row" style={{ gap: 7 }}>
                          <span className="cell-title">{location.label ?? location.kind}</span>
                          {location.is_uae ? <span className="badge ok">uae</span> : null}
                        </div>
                        <div className="cell-sub">
                          {[location.city, location.country].filter(Boolean).join(", ") || "—"}
                        </div>
                        {location.source_url ? (
                          <a className="ext" href={location.source_url} target="_blank" rel="noreferrer">
                            source
                          </a>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Sources</h2>
                <span className="mono faint">{company.sources.length}</span>
              </div>
              <div className="card-body">
                {company.sources.length === 0 ? (
                  <p className="faint">No source records.</p>
                ) : (
                  <div className="stack" style={{ gap: 13 }}>
                    {company.sources.slice(0, 12).map((source) => (
                      <div key={source.url}>
                        <div className="row" style={{ gap: 6 }}>
                          <span className="badge neutral">{source.source_type}</span>
                          <span className="faint mono" style={{ fontSize: 9.5 }}>
                            {relativeTime(source.first_seen_at)}
                          </span>
                        </div>
                        <a
                          className="ext"
                          href={source.url}
                          target="_blank"
                          rel="noreferrer"
                          style={{ display: "block", marginTop: 3, overflowWrap: "anywhere" }}
                        >
                          {source.url}
                        </a>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
    </>
  );
}
