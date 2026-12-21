import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Overview } from "@/lib/types";
import { formatDuration, relativeTime, stageLabel } from "@/lib/format";
import {
  EmptyState,
  ErrorPanel,
  PageHeader,
  ProviderDot,
  RunBadge,
  Score,
  StatCard,
  Time,
} from "@/components/ui";

const CLASS_COLORS: Record<string, string> = {
  publicly_published: "var(--class-published)",
  provider_verified: "var(--class-verified)",
  domain_validated: "var(--class-domain)",
  catch_all: "var(--class-catch-all)",
  inferred: "var(--class-inferred)",
  unverified: "var(--class-unverified)",
  invalid: "var(--class-invalid)",
  unavailable: "var(--class-unavailable)",
};

export default async function OverviewPage() {
  const { data, error } = await tryApi<Overview>("/api/overview");

  if (!data) {
    return (
      <>
        <PageHeader title="Overview" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const totalClassified = Object.values(data.email_classifications).reduce((a, b) => a + b, 0);
  const verifiedish =
    (data.email_classifications.publicly_published ?? 0) +
    (data.email_classifications.provider_verified ?? 0) +
    (data.email_classifications.domain_validated ?? 0);
  const reviewShare = data.people ? (data.people_needs_review / data.people) * 100 : 0;

  return (
    <>
      <PageHeader
        title="Overview"
        description="Companies, people and contact evidence collected by the local pipeline. Nothing here is sent anywhere."
        actions={
          <>
            <Link href="/people?review_status=pending" className="button secondary">
              Review queue{data.people_needs_review ? ` · ${data.people_needs_review}` : ""}
            </Link>
            <Link href="/approvals" className="button secondary">
              Approvals
            </Link>
            <Link href="/jobs" className="button secondary">
              Jobs
            </Link>
            <Link href="/campaigns" className="button primary">
              New discovery run
            </Link>
          </>
        }
      />

      <div className="stack">
        <div className="grid-stats">
          <StatCard
            label="Companies"
            value={data.companies}
            foot={`${data.companies_uae} with a UAE headquarters`}
            accent
          />
          <StatCard
            label="People"
            value={data.people}
            foot={
              <span>
                {data.people_needs_review} awaiting review · {data.people_approved} approved
              </span>
            }
          />
          <StatCard
            label="Contact methods"
            value={data.contacts}
            foot={`${verifiedish} published / verified / domain-valid`}
          />
          <StatCard
            label="Open jobs"
            value={data.jobs}
            foot={`${data.jobs_total} total · ${data.jobs_scored} scored`}
          />
          <StatCard
            label="High-match jobs"
            value={data.jobs_high_match}
            foot={`${data.candidate_profiles} candidate profile${data.candidate_profiles === 1 ? "" : "s"}`}
          />
          <StatCard
            label="Applications"
            value={data.applications}
            foot={`${data.applications_active} active · ${data.shortlisted_jobs} shortlisted`}
          />
          <StatCard
            label="Follow-ups due"
            value={data.followups_due}
            foot="manual outreach only, nothing sent"
          />
          <StatCard
            label="Active runs"
            value={data.active_runs}
            foot={`${data.campaigns} campaign${data.campaigns === 1 ? "" : "s"} configured`}
          />
        </div>

        <div className="cols">
          <section className="card">
            <div className="card-head">
              <h2>Discovery runs</h2>
              <Link href="/runs" className="button ghost small">
                All runs →
              </Link>
            </div>
            {data.recent_runs.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No runs yet">
                  Seed companies and start a run from a campaign.
                </EmptyState>
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Run</th>
                      <th>Status</th>
                      <th>Stage</th>
                      <th className="num">Tasks</th>
                      <th>Duration</th>
                      <th>Started</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.recent_runs.map((run) => {
                      const stats = run.stats ?? {};
                      return (
                        <tr key={run.id}>
                          <td>
                            <Link href={`/runs/${run.id}`} className="mono link">
                              {run.id.slice(0, 8)}
                            </Link>
                            <div className="cell-sub">{run.triggered_by}</div>
                          </td>
                          <td>
                            <RunBadge status={run.status} />
                          </td>
                          <td className="dim nowrap">{stageLabel(run.stage)}</td>
                          <td className="num">
                            {stats.tasks_completed ?? 0}/{stats.tasks_total ?? 0}
                          </td>
                          <td className="mono dim nowrap">
                            {formatDuration(run.started_at, run.finished_at)}
                          </td>
                          <td className="dim nowrap">{relativeTime(run.created_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <div className="stack">
            <section className="card">
              <div className="card-head">
                <h2>Email evidence mix</h2>
                <span className="mono faint">{totalClassified} methods</span>
              </div>
              <div className="card-body">
                <div className="split-bar">
                  {Object.entries(data.email_classifications)
                    .sort(([a], [b]) => (CLASS_COLORS[a] ? 0 : 1) - (CLASS_COLORS[b] ? 0 : 1))
                    .map(([key, count]) => (
                      <span
                        key={key}
                        style={{
                          width: `${totalClassified ? (count / totalClassified) * 100 : 0}%`,
                          background: CLASS_COLORS[key] ?? "var(--class-unverified)",
                        }}
                        title={`${key}: ${count}`}
                      />
                    ))}
                </div>
                <div className="legend">
                  {Object.entries(data.email_classifications)
                    .sort((a, b) => b[1] - a[1])
                    .map(([key, count]) => (
                      <span className="legend-item" key={key}>
                        <span
                          className="legend-swatch"
                          style={{ background: CLASS_COLORS[key] ?? "var(--class-unverified)" }}
                        />
                        {key.replace(/_/g, " ")} <span className="mono faint">{count}</span>
                      </span>
                    ))}
                  {totalClassified === 0 ? <span className="faint">No contact methods yet.</span> : null}
                </div>
                <div className="notice" style={{ marginTop: 14 }}>
                  Domain-validated means the mail domain accepts mail. It is not proof that the
                  mailbox exists, and the UI never labels it “verified”.
                </div>
              </div>
            </section>

            <section className="card">
              <div className="card-head">
                <h2>Providers</h2>
                <Link href="/settings" className="button ghost small">
                  Configure →
                </Link>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th>Status</th>
                      <th className="num">24h</th>
                      <th className="num">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.providers.map((provider) => (
                      <tr key={provider.name}>
                        <td>
                          <div className="cell-main">
                            <ProviderDot healthy={provider.healthy} enabled={provider.enabled} />
                            <span>{provider.name.replace(/_/g, " ")}</span>
                          </div>
                        </td>
                        <td>
                          <span className={`badge ${provider.enabled ? (provider.healthy ? "ok" : "bad") : "neutral"}`}>
                            {provider.enabled ? (provider.healthy ? "up" : "down") : "off"}
                          </span>
                        </td>
                        <td className="num dim">{provider.requests_24h}</td>
                        <td className="num dim">
                          {provider.paid ? `$${provider.cost_24h_usd.toFixed(2)}` : "free"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        </div>

        <div className="cols-even">
          <section className="card">
            <div className="card-head">
              <h2>Top companies by contact coverage</h2>
              <Link href="/companies" className="button ghost small">
                All companies →
              </Link>
            </div>
            {data.top_companies.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No company contacts yet" />
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Company</th>
                      <th>Industry</th>
                      <th className="num">People</th>
                      <th className="num">Avg score</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.top_companies.map((company) => (
                      <tr key={company.id}>
                        <td>
                          <Link href={`/companies/${company.id}`} className="link cell-title">
                            {company.name}
                          </Link>
                          <div className="cell-sub mono">{company.domain}</div>
                        </td>
                        <td className="dim">{company.industry ?? "—"}</td>
                        <td className="num">{company.people}</td>
                        <td className="num">
                          <Score value={company.avg_score} />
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
              <h2>Review load</h2>
              <span className="mono faint">approved-only downstream</span>
            </div>
            <div className="card-body">
              <div className="spread" style={{ marginBottom: 8 }}>
                <span className="dim">People awaiting a human decision</span>
                <span className="mono">
                  {data.people_needs_review}/{data.people}
                </span>
              </div>
              <div className="progress">
                <span style={{ width: `${Math.min(100, reviewShare)}%`, background: "var(--amber)" }} />
              </div>
              <p className="subtle" style={{ margin: "12px 0 16px" }}>
                Export, API and MCP only return people that were approved <em>and</em> carry a
                published, provider-verified or domain-validated email. Inferred addresses never
                leave the system.
              </p>
              <div className="row">
                <Link href="/people" className="button secondary small">
                  Open people
                </Link>
                <Link href="/settings" className="button ghost small">
                  Verification settings
                </Link>
              </div>
              <div className="faint mono" style={{ marginTop: 18, fontSize: 10.5 }}>
                generated <Time value={data.generated_at} />
              </div>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
