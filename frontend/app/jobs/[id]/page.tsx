import Link from "next/link";
import { notFound } from "next/navigation";
import { tryApi } from "@/lib/api";
import type { JobDetail } from "@/lib/types";
import { formatSalary, relativeTime, titleCase } from "@/lib/format";
import {
  ApplicationStatusBadge,
  ClassificationBadge,
  EmptyState,
  ErrorPanel,
  Meta,
  OutreachBadge,
  PageHeader,
  ReviewBadge,
  RoleBadge,
  Score,
  Time,
} from "@/components/ui";
import { JobActions, StartApplicationButton } from "@/components/actions";
import { TailoredCvPanel } from "@/components/tailored-cv";
import { ExternalIcon } from "@/components/icons";

export default async function JobDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { data: job, error, status } = await tryApi<JobDetail>(`/api/jobs/${id}`);

  if (!job) {
    if (status === 404) notFound();
    return (
      <>
        <PageHeader eyebrow="Job" title="Job" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const applyUrl = job.sources.find((source) => source.apply_url)?.apply_url ?? null;
  const salary = formatSalary(job.salary_min, job.salary_max, job.salary_currency, job.salary_interval);
  const bestMatch = job.matches[0] ?? null;
  const existingApplication = job.applications[0] ?? null;

  return (
    <>
      <PageHeader
        eyebrow="Job record"
        title={job.title}
        description={
          <span>
            {job.company_id ? (
              <Link href={`/companies/${job.company_id}`} className="link">
                {job.company_name ?? "Company"}
              </Link>
            ) : (
              job.company_name ?? "Unknown company"
            )}
            {job.location ? ` · ${job.location}` : ""}
          </span>
        }
        actions={
          <>
            {existingApplication ? (
              <Link href={`/applications/${existingApplication.id}`} className="button primary">
                View application
              </Link>
            ) : (
              <StartApplicationButton
                jobId={job.id}
                profileId={bestMatch?.profile_id ?? null}
                cvId={bestMatch?.recommended_cv_id ?? null}
              />
            )}
            <JobActions jobId={job.id} />
            <a className="button secondary" href={job.url} target="_blank" rel="noreferrer">
              Source <ExternalIcon width={11} height={11} />
            </a>
            {applyUrl ? (
              <a className="button secondary" href={applyUrl} target="_blank" rel="noreferrer">
                Apply <ExternalIcon width={11} height={11} />
              </a>
            ) : null}
          </>
        }
      />

      <div className="stack">
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          {job.provider ? <span className="chip mono">{job.provider}</span> : null}
          {job.board ? <span className="chip mono">{job.board}</span> : null}
          {job.workplace_type ? <span className="chip">{titleCase(job.workplace_type)}</span> : null}
          {job.employment_type ? <span className="chip">{titleCase(job.employment_type)}</span> : null}
          {job.seniority ? <span className="chip">{job.seniority}</span> : null}
          {job.experience_range ? <span className="chip">{job.experience_range}</span> : null}
          <span className={`badge ${job.is_active ? "ok" : "neutral"}`}>
            {job.is_active ? "active" : "inactive"}
          </span>
          {job.department ? <span className="chip">{titleCase(job.department)}</span> : null}
          {existingApplication ? <ApplicationStatusBadge status={String(existingApplication.status)} /> : null}
        </div>

        <div className="cols">
          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Role details</h2>
                <span className="mono faint">score {Math.round(job.relevance_score ?? 0)}</span>
              </div>
              <div className="card-body">
                {(job.skills?.length ?? 0) > 0 ? (
                  <div className="row" style={{ gap: 6, flexWrap: "wrap", marginBottom: 14 }}>
                    {job.skills?.map((skill) => (
                      <span className="chip" key={skill}>
                        {skill}
                      </span>
                    ))}
                  </div>
                ) : null}
                {job.description ? (
                  <p className="subtle" style={{ whiteSpace: "pre-wrap", margin: 0, lineHeight: 1.65 }}>
                    {job.description}
                  </p>
                ) : (
                  <p className="faint">No description captured from this provider.</p>
                )}
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Source records</h2>
                <span className="mono faint">{job.sources.length} provider record{job.sources.length === 1 ? "" : "s"}</span>
              </div>
              {job.sources.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No provider source rows">
                    This job was found through the company careers/ATS stage.
                  </EmptyState>
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Provider</th>
                        <th>Board</th>
                        <th>URL</th>
                        <th>Apply</th>
                        <th>Posted</th>
                        <th>Last seen</th>
                      </tr>
                    </thead>
                    <tbody>
                      {job.sources.map((source) => (
                        <tr key={source.id}>
                          <td className="mono">{source.provider}</td>
                          <td className="mono dim">{source.board ?? "—"}</td>
                          <td>
                            <a className="link" href={source.url} target="_blank" rel="noreferrer">
                              {source.external_id ?? source.url.replace(/^https?:\/\//, "").slice(0, 40)}
                            </a>
                          </td>
                          <td>
                            {source.apply_url ? (
                              <a className="link" href={source.apply_url} target="_blank" rel="noreferrer">
                                apply
                              </a>
                            ) : (
                              <span className="faint">—</span>
                            )}
                          </td>
                          <td className="dim nowrap">{relativeTime(source.posted_at)}</td>
                          <td className="dim nowrap">{relativeTime(source.last_seen_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Job contacts</h2>
                <span className="mono faint">approved emails only</span>
              </div>
              {job.contacts.length === 0 ? (
                <div className="card-body">
                  <EmptyState title="No contacts ranked yet">
                    Score the company&apos;s people first, then click “Rank contacts”.
                  </EmptyState>
                </div>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Person</th>
                        <th>Role fit</th>
                        <th>Email</th>
                        <th className="num">Score</th>
                        <th>Review</th>
                      </tr>
                    </thead>
                    <tbody>
                      {job.contacts.map((contact) => (
                        <tr key={contact.id}>
                          <td>
                            <Link href={`/people/${contact.person_id}`} className="link cell-title">
                              {contact.full_name ?? "Unknown"}
                            </Link>
                            <div className="cell-sub">{contact.title ?? "—"}</div>
                          </td>
                          <td>
                            <RoleBadge role={contact.role_type} />
                            <div className="cell-sub">
                              {contact.reasons.slice(0, 2).join(" · ")}
                            </div>
                          </td>
                          <td>
                            {contact.emails.length > 0 ? (
                              contact.emails.map((email) => (
                                <div key={email.email}>
                                  <ClassificationBadge value={email.classification} />{" "}
                                  <span className="mono" style={{ fontSize: 11.5 }}>
                                    {email.email}
                                  </span>
                                </div>
                              ))
                            ) : (
                              <span className="badge neutral">no exportable email</span>
                            )}
                          </td>
                          <td className="num">
                            <Score value={contact.relevance_score} />
                          </td>
                          <td>
                            <ReviewBadge status={contact.review_status ?? "needs_review"} />
                            <div style={{ marginTop: 4 }}>
                              <OutreachBadge status={contact.outreach_status ?? "needs_review"} />
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="card-body">
                <p className="faint" style={{ fontSize: 11.5, margin: 0 }}>
                  Contact emails appear only when the person is approved for outreach and carries a
                  published, provider-verified or domain-validated address. Inferred addresses are
                  never shown or exported.
                </p>
              </div>
            </section>
          </div>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Overview</h2>
              </div>
              <div className="card-body">
                <Meta
                  items={[
                    ["Company", job.company_name ?? "—"],
                    ["Location", job.location ?? "—"],
                    ["Workplace", job.workplace_type ? titleCase(job.workplace_type) : "—"],
                    ["Employment", job.employment_type ? titleCase(job.employment_type) : "—"],
                    ["Salary", salary ?? "not listed"],
                    ["Skills", job.skills?.join(" · ") || "—"],
                    ["Posted", <Time key="p" value={job.posted_at} />],
                    ["Expires", <Time key="e" value={job.expires_at} />],
                    ["Last seen", <Time key="s" value={job.last_seen_at} />],
                    ["Provider", job.provider ?? "—"],
                    ["Board", job.board ?? "—"],
                  ]}
                />
              </div>
            </section>

            <TailoredCvPanel
              jobId={job.id}
              profileId={bestMatch?.profile_id ?? null}
              cv={job.tailored_cvs?.[0] ?? null}
            />

            <section className="card">
              <div className="card-head">
                <h2>Candidate matches</h2>
                <span className="mono faint">{job.matches.length} profile{job.matches.length === 1 ? "" : "s"}</span>
              </div>
              <div className="card-body">
                {job.matches.length === 0 ? (
                  <EmptyState title="Not scored yet">
                    Create a candidate profile and click “Score matches”.
                  </EmptyState>
                ) : (
                  <div className="stack">
                    {job.matches.map((match) => (
                      <div key={match.id} className="hunt-company">
                        <div className="spread">
                          <strong>{match.profile_name ?? "Candidate"}</strong>
                          <div className="row" style={{ gap: 6 }}>
                            {match.disqualified ? (
                              <span className="badge bad">disqualified</span>
                            ) : match.passed_threshold ? (
                              <span className="badge ok">passed</span>
                            ) : (
                              <span className="badge neutral">below threshold</span>
                            )}
                            <span className="mono">{match.score.toFixed(1)}</span>
                          </div>
                        </div>
                        <div style={{ marginTop: 10 }}>
                          <Score value={match.score} />
                        </div>
                        {match.recommended_cv ? (
                          <div className="cell-sub" style={{ marginTop: 8 }}>
                            Recommended CV: <strong>{match.recommended_cv.name}</strong>
                            {match.recommended_cv.version ? ` · ${match.recommended_cv.version}` : ""}
                          </div>
                        ) : null}
                        {match.matching_skills.length > 0 ? (
                          <div className="row" style={{ gap: 5, flexWrap: "wrap", marginTop: 10 }}>
                            {match.matching_skills.map((skill) => (
                              <span className="badge ok" key={skill}>
                                {skill}
                              </span>
                            ))}
                            {match.missing_skills.map((skill) => (
                              <span className="badge neutral" key={skill}>
                                missing: {skill}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {match.disqualifiers.length > 0 ? (
                          <ul className="hunt-list">
                            {match.disqualifiers.map((reason) => (
                              <li key={reason}>{reason}</li>
                            ))}
                          </ul>
                        ) : null}
                        {match.breakdown?.components ? (
                          <div className="stack" style={{ gap: 6, marginTop: 12 }}>
                            {Object.entries(match.breakdown.components).map(([name, part]) => (
                              <div className="meter-row" key={name} style={{ gridTemplateColumns: "90px minmax(0,1fr) 64px" }}>
                                <span className="label">{name}</span>
                                <span title={part.detail}>
                                  <span className="progress" style={{ display: "block" }}>
                                    <span
                                      style={{
                                        width: part.applicable ? `${Math.round((part.score ?? 0) * 100)}%` : "0%",
                                        background: part.applicable ? "var(--accent)" : "var(--line-strong)",
                                      }}
                                    />
                                  </span>
                                </span>
                                <span className="value">
                                  {part.applicable ? `${Math.round((part.score ?? 0) * 100)}%` : "n/a"}
                                </span>
                              </div>
                            ))}
                          </div>
                        ) : null}
                        {match.reasons.length > 0 ? (
                          <ul className="hunt-list">
                            {match.reasons.slice(0, 8).map((reason) => (
                              <li key={reason}>{reason}</li>
                            ))}
                          </ul>
                        ) : null}
                        {match.llm_used ? (
                          <div className="cell-sub" style={{ marginTop: 8 }}>
                            Optional local LLM adjustment was applied.
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {job.applications.length > 0 ? (
              <section className="card">
                <div className="card-head">
                  <h2>Tracked applications</h2>
                </div>
                <div className="table-wrap">
                  <table>
                    <tbody>
                      {job.applications.map((application) => (
                        <tr key={application.id}>
                          <td>
                            <Link href={`/applications/${application.id}`} className="link cell-title">
                              {String(application.status).replace(/_/g, " ")}
                            </Link>
                            <div className="cell-sub">
                              updated {relativeTime(application.updated_at)}
                            </div>
                          </td>
                          <td>
                            <ApplicationStatusBadge status={String(application.status)} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}
          </div>
        </div>
      </div>
    </>
  );
}
