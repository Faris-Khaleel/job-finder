import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { PocSummary } from "@/lib/types";
import { formatDubai, hoursLabel, relativeTime, titleCase } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, StatCard, Time } from "@/components/ui";

const SKIP_CATEGORIES: Array<{ key: string; label: string }> = [
  { key: "below_threshold", label: "Below threshold" },
  { key: "ineligible", label: "Eligibility gate failed" },
  { key: "hard_blocker", label: "Hard blocker (excluded title/company/role)" },
  { key: "other", label: "Other" },
];

export default async function AnalyticsPage() {
  const { data: summary, error } = await tryApi<PocSummary>("/api/analytics/poc-summary");

  if (!summary) {
    return (
      <>
        <PageHeader title="Analytics" />
        <ErrorPanel message={error ?? "Unknown error"} />
      </>
    );
  }

  const qualification = summary.qualification;
  const approvals = summary.approvals;
  const discovery = summary.discovery;
  const timing = summary.timing;
  const maxSkip = Math.max(1, ...qualification.skip_reasons.map((row) => row.count));

  return (
    <>
      <PageHeader
        title="POC analytics"
        description="Read-only summary of discovery, qualification, approval queue, duplicates prevented, skip reasons and time-to-qualify. Qualified means passed threshold AND eligibility = eligible; needs-review matches are counted separately."
        actions={
          <>
            <Link href="/approvals" className="button secondary">
              Approvals
            </Link>
            <Link href="/providers" className="button primary">
              Provider health
            </Link>
          </>
        }
      />

      <div className="stack">
        <div className="grid-stats">
          <StatCard
            label="Active jobs"
            value={summary.jobs.active}
            foot={`${summary.jobs.total} total · ${summary.jobs.new_7d} new in 7d`}
            accent
          />
          <StatCard
            label="Qualified jobs"
            value={qualification.qualified}
            foot={`passed threshold ${qualification.passed_threshold} · eligible ${qualification.eligible}`}
          />
          <StatCard
            label="Needs review"
            value={qualification.needs_review}
            foot={`${qualification.ineligible} ineligible · ${qualification.matches_total} scored`}
          />
          <StatCard
            label="Duplicates prevented"
            value={discovery.duplicates_prevented}
            foot="merged into existing canonical jobs"
          />
          <StatCard
            label="Awaiting approval"
            value={approvals.awaiting_approval}
            foot={`${approvals.approved} approved · ${approvals.rejected} rejected`}
          />
          <StatCard
            label="Avg time to qualify"
            value={hoursLabel(timing.avg_time_to_qualify_hours)}
            foot={`${timing.time_to_qualify_samples} sample${timing.time_to_qualify_samples === 1 ? "" : "s"}`}
          />
          <StatCard
            label="Avg time to decision"
            value={hoursLabel(timing.avg_time_to_decision_hours)}
            foot={`${timing.time_to_decision_samples} decision sample${timing.time_to_decision_samples === 1 ? "" : "s"}`}
          />
          <StatCard
            label="Description coverage"
            value={`${summary.jobs.description_coverage_pct}%`}
            foot={`${summary.jobs.described_active} active ≥ 200 chars · ${summary.jobs.description_insufficient_active} thin`}
          />
        </div>

        {summary.automation ? (
          <section className="card">
            <div className="card-head">
              <h2>Autopilot, submissions &amp; email</h2>
              <span className="mono faint">evidence-first outbound</span>
            </div>
            <div className="card-body">
              <div className="grid-stats">
                <StatCard
                  label="Submitted"
                  value={summary.automation.submitted}
                  foot={`${summary.automation.submission_uncertain} uncertain · ${summary.automation.manual_handoff} manual handoff`}
                  accent
                />
                <StatCard
                  label="Upcoming interviews"
                  value={summary.automation.upcoming_interviews}
                  foot={`${summary.automation.email_threads} email threads`}
                />
                <StatCard
                  label="Emails needing reply"
                  value={summary.automation.emails_needing_reply}
                  foot={`${summary.automation.email_messages} messages`}
                />
                <StatCard
                  label="Packages approved"
                  value={summary.automation.packages.approved ?? 0}
                  foot={`${Object.values(summary.automation.packages).reduce((a, b) => a + b, 0)} total versions`}
                />
                <StatCard
                  label="Attempts"
                  value={Object.values(summary.automation.attempts).reduce((a, b) => a + b, 0)}
                  foot={Object.entries(summary.automation.attempts)
                    .map(([state, count]) => `${state}: ${count}`)
                    .join(" · ") || "none"}
                />
                <StatCard
                  label="Outreach"
                  value={summary.automation.outreach.contacted ?? 0}
                  foot={`${summary.automation.outreach.planned ?? 0} drafts awaiting send`}
                />
              </div>
            </div>
          </section>
        ) : null}

        <div className="cols-even">
          <section className="card">
            <div className="card-head">
              <h2>Qualification</h2>
              <span className="mono faint">avg score {qualification.avg_score}</span>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <dl className="kv">
                <dt>Matches scored</dt>
                <dd>{qualification.matches_total}</dd>
                <dt>Eligible</dt>
                <dd>{qualification.eligible}</dd>
                <dt>Needs review</dt>
                <dd>{qualification.needs_review}</dd>
                <dt>Ineligible</dt>
                <dd>{qualification.ineligible}</dd>
                <dt>Passed threshold</dt>
                <dd>{qualification.passed_threshold}</dd>
                <dt>Qualified (eligible + passed)</dt>
                <dd>{qualification.qualified}</dd>
              </dl>
              <div>
                <h3 style={{ marginBottom: 8 }}>Scoring versions</h3>
                <div className="row" style={{ gap: 6 }}>
                  {Object.entries(qualification.scoring_versions).map(([version, count]) => (
                    <span className="chip mono" key={version}>
                      {version}: {count}
                    </span>
                  ))}
                </div>
              </div>
              <div>
                <h3 style={{ marginBottom: 8 }}>Needs-review rules</h3>
                {Object.keys(qualification.needs_review_rules).length === 0 ? (
                  <p className="faint">No needs-review eligibility rules triggered.</p>
                ) : (
                  <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                    {Object.entries(qualification.needs_review_rules)
                      .sort((a, b) => b[1] - a[1])
                      .map(([rule, count]) => (
                        <span className="badge warn" key={rule}>
                          {rule.replace(/_/g, " ")}: {count}
                        </span>
                      ))}
                  </div>
                )}
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Approval queue</h2>
              <span className="mono faint">{approvals.audit_events} audit event{approvals.audit_events === 1 ? "" : "s"}</span>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <dl className="kv">
                <dt>Total queue rows</dt>
                <dd>{approvals.total}</dd>
                <dt>Awaiting approval</dt>
                <dd>{approvals.awaiting_approval}</dd>
                <dt>Needs info</dt>
                <dd>{approvals.needs_info}</dd>
                <dt>Approved</dt>
                <dd>{approvals.approved}</dd>
                <dt>Rejected / skipped</dt>
                <dd>{approvals.rejected}</dd>
                <dt>Qualified (not queued)</dt>
                <dd>{approvals.qualified}</dd>
              </dl>
              <div>
                <h3 style={{ marginBottom: 8 }}>Decisions recorded</h3>
                <div className="row" style={{ gap: 6 }}>
                  {Object.entries(approvals.decisions).map(([decision, count]) => (
                    <span className="chip" key={decision}>
                      {titleCase(decision)}: {count}
                    </span>
                  ))}
                </div>
              </div>
              <div className="notice">
                Approve only marks a manual handoff. No submission or message-sending path exists in
                this POC.
              </div>
            </div>
          </section>
        </div>

        <div className="cols-even">
          <section className="card">
            <div className="card-head">
              <h2>Skip reasons</h2>
              <span className="mono faint">top {qualification.skip_reasons.length}</span>
            </div>
            <div className="card-body stack" style={{ gap: 12 }}>
              <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                {SKIP_CATEGORIES.map((category) => (
                  <span className="chip" key={category.key}>
                    {category.label}: {qualification.skip_reason_categories[category.key] ?? 0}
                  </span>
                ))}
              </div>
              {qualification.skip_reasons.length === 0 ? (
                <EmptyState title="No skip reasons recorded" />
              ) : (
                <div className="stack" style={{ gap: 10 }}>
                  {qualification.skip_reasons.map((row) => (
                    <div key={row.reason}>
                      <div className="spread" style={{ gap: 12 }}>
                        <span className="mono dim" style={{ fontSize: 11.5, overflowWrap: "anywhere" }}>
                          {row.reason}
                        </span>
                        <span className="mono">{row.count}</span>
                      </div>
                      <div className="progress" style={{ marginTop: 4 }}>
                        <span style={{ width: `${Math.round((row.count / maxSkip) * 100)}%` }} />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Discovery runs</h2>
              <span className="mono faint">last run {relativeTime(discovery.last_run_at)}</span>
            </div>
            <div className="card-body stack" style={{ gap: 14 }}>
              <dl className="kv">
                <dt>Runs total</dt>
                <dd>{discovery.runs_total}</dd>
                <dt>Scheduled runs</dt>
                <dd>{discovery.runs_scheduled}</dd>
                <dt>Completed / failed</dt>
                <dd>
                  {discovery.runs_completed} / {discovery.runs_failed}
                </dd>
                <dt>Active</dt>
                <dd>{discovery.runs_active}</dd>
                <dt>Last 24h</dt>
                <dd>{discovery.runs_last_24h}</dd>
                <dt>Jobs discovered events</dt>
                <dd>{discovery.jobs_discovered_events}</dd>
                <dt>Jobs closed events</dt>
                <dd>{discovery.jobs_closed_events}</dd>
                <dt>Feeds ok / failed</dt>
                <dd>
                  {discovery.feeds_ok} / {discovery.feeds_failed}
                </dd>
                <dt>Backfill updates</dt>
                <dd>{discovery.backfill_updated}</dd>
                <dt>Last run at</dt>
                <dd>
                  {formatDubai(discovery.last_run_at)}{" "}
                  <span className="cell-sub">({discovery.last_run_at ? <Time value={discovery.last_run_at} /> : "—"})</span>
                </dd>
              </dl>
              <div className="notice">
                A failed or partial poll never counts as a missing posting, and duplicates are
                counted when a source record merges into an existing canonical job.
              </div>
            </div>
          </section>
        </div>

        <section className="card">
          <div className="card-head">
            <h2>Provider states &amp; spend</h2>
            <Link href="/providers" className="button ghost small">
              Provider health →
            </Link>
          </div>
          <div className="card-body">
            {summary.providers.states.length === 0 ? (
              <p className="faint">No provider failure or circuit-breaker state recorded yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th>Status</th>
                      <th>Circuit</th>
                      <th className="num">Failures</th>
                      <th>Last error</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.providers.states.map((state) => (
                      <tr key={state.provider}>
                        <td className="mono">{state.provider}</td>
                        <td>
                          <span className={`badge ${state.status === "healthy" ? "ok" : state.status === "circuit_open" ? "bad" : "warn"}`}>
                            {state.status}
                          </span>
                        </td>
                        <td>
                          <span className={`badge ${state.circuit_open ? "bad" : "ok"}`}>
                            {state.circuit_open ? "open" : "closed"}
                          </span>
                        </td>
                        <td className="num">{state.consecutive_failures}</td>
                        <td className="dim">{state.last_error ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="row" style={{ gap: 8, marginTop: 14 }}>
              <span className="chip mono">
                24h spend ${summary.providers.spend.total_window_usd.toFixed(2)}
              </span>
              <span className="chip mono">
                all time ${summary.providers.spend.total_all_time_usd.toFixed(2)}
              </span>
            </div>
          </div>
        </section>

        <div className="notice">
          Generated <Time value={summary.generated_at} /> · definitions follow the audit analytics
          contract: qualified = passed threshold with eligibility = eligible.
        </div>
      </div>
    </>
  );
}
