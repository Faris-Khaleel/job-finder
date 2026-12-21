import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { ApprovalQueueResponse, CandidateProfile } from "@/lib/types";
import { relativeTime, titleCase } from "@/lib/format";
import { EmptyState, ErrorPanel, PageHeader, Pagination, Score, Time } from "@/components/ui";
import {
  ApprovalStatusBadge,
  EligibilityBadge,
  ExplanationPanel,
} from "@/components/qualification";
import { ApprovalActions } from "@/components/approval-actions";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

const PAGE_SIZE = 10;

const STATES = ["awaiting_approval", "needs_info", "approved", "rejected", "qualified"];

const SORTS = [
  { value: "score", label: "Score" },
  { value: "qualified_at", label: "Qualified at" },
  { value: "created_at", label: "Queued at" },
  { value: "updated_at", label: "Updated" },
  { value: "company", label: "Company" },
  { value: "title", label: "Role" },
];

export default async function ApprovalsPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const q = one(params.q);
  const state = one(params.state);
  const eligibility = one(params.eligibility);
  const minScore = one(params.min_score);
  const maxScore = one(params.max_score);
  const source = one(params.source);
  const location = one(params.location);
  const company = one(params.company);
  const profileId = one(params.profile_id);
  const sort = one(params.sort) || "score";
  const order = one(params.order) || (sort === "company" || sort === "title" ? "asc" : "desc");
  const page = Math.max(1, Number(one(params.page)) || 1);

  const search = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    sort,
    order,
  });
  if (q) search.set("q", q);
  if (state) search.set("state", state);
  if (eligibility) search.set("eligibility", eligibility);
  if (minScore) search.set("min_score", minScore);
  if (maxScore) search.set("max_score", maxScore);
  if (source) search.set("source", source);
  if (location) search.set("location", location);
  if (company) search.set("company", company);
  if (profileId) search.set("profile_id", profileId);

  const [queueResult, profilesResult] = await Promise.all([
    tryApi<ApprovalQueueResponse>(`/api/approvals?${search.toString()}`),
    tryApi<CandidateProfile[]>("/api/candidate-profiles"),
  ]);
  const queue = queueResult.data;
  const profiles = profilesResult.data ?? [];

  const filterParams = {
    q,
    state,
    eligibility,
    min_score: minScore,
    max_score: maxScore,
    source,
    location,
    company,
    profile_id: profileId,
    sort,
    order,
  };

  function stateHref(nextState: string) {
    const next = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...filterParams, state: nextState })) {
      if (value) next.set(key, value);
    }
    const suffix = next.toString();
    return suffix ? `/approvals?${suffix}` : "/approvals";
  }

  const counts = queue?.counts ?? {};

  return (
    <>
      <PageHeader
        title="Approvals"
        description="Human approval queue for qualified and needs-review jobs. Approval records a manual handoff decision; LeadForge never submits an application or contacts an employer."
        actions={
          <>
            <Link href="/jobs" className="button secondary">
              Browse jobs
            </Link>
            <Link href="/schedules" className="button secondary">
              Schedules
            </Link>
            <Link href="/settings" className="button primary">
              Profile &amp; policy
            </Link>
          </>
        }
      />

      <div className="stack">
        {queueResult.error ? <ErrorPanel message={queueResult.error} /> : null}

        <div className="grid-stats">
          <div className="card stat accent">
            <div className="stat-label">Awaiting approval</div>
            <div className="stat-value">{counts.awaiting_approval ?? 0}</div>
            <div className="stat-foot">human decision required</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Needs info</div>
            <div className="stat-value">{counts.needs_info ?? 0}</div>
            <div className="stat-foot">waiting on missing detail</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Approved</div>
            <div className="stat-value">{counts.approved ?? 0}</div>
            <div className="stat-foot">manual handoff prepared · not submitted</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Rejected / skipped</div>
            <div className="stat-value">{counts.rejected ?? 0}</div>
            <div className="stat-foot">locked human decision</div>
          </div>
          <div className="card stat">
            <div className="stat-label">Total queue rows</div>
            <div className="stat-value">
              {Object.values(counts).reduce((sum, value) => sum + value, 0)}
            </div>
            <div className="stat-foot">filtered total: {queue?.total ?? 0}</div>
          </div>
        </div>

        <section className="card">
          <div className="card-body">
            <div className="pipeline-grid">
              <Link href={stateHref("")} className={`pipeline-cell${state === "" ? " active" : ""}`}>
                <span className="pipeline-count">{Object.values(counts).reduce((a, b) => a + b, 0)}</span>
                <span className="pipeline-label">All</span>
              </Link>
              {STATES.map((item) => (
                <Link
                  key={item}
                  href={stateHref(item)}
                  className={`pipeline-cell${state === item ? " active" : ""}`}
                >
                  <span className="pipeline-count">{counts[item] ?? 0}</span>
                  <span className="pipeline-label">{titleCase(item)}</span>
                </Link>
              ))}
            </div>
          </div>
        </section>

        <form className="card filters" method="get">
          <div className="field grow">
            <label htmlFor="q">Role, company or location</label>
            <input id="q" name="q" className="input" defaultValue={q} placeholder="QA Automation Engineer" />
          </div>
          <div className="field">
            <label htmlFor="state">State</label>
            <select id="state" name="state" className="select" defaultValue={state}>
              <option value="">Any state</option>
              {STATES.map((item) => (
                <option key={item} value={item}>
                  {titleCase(item)}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="eligibility">Eligibility</label>
            <select id="eligibility" name="eligibility" className="select" defaultValue={eligibility}>
              <option value="">Any</option>
              <option value="eligible">Eligible</option>
              <option value="needs_review">Needs review</option>
              <option value="ineligible">Ineligible</option>
            </select>
          </div>
          <div className="field" style={{ width: 84 }}>
            <label htmlFor="min_score">Min score</label>
            <input id="min_score" name="min_score" type="number" className="input" min={0} max={100} defaultValue={minScore} />
          </div>
          <div className="field" style={{ width: 84 }}>
            <label htmlFor="max_score">Max score</label>
            <input id="max_score" name="max_score" type="number" className="input" min={0} max={100} defaultValue={maxScore} />
          </div>
          <div className="field">
            <label htmlFor="source">Source / board</label>
            <input id="source" name="source" className="input" defaultValue={source} placeholder="bayt" />
          </div>
          <div className="field">
            <label htmlFor="company">Company</label>
            <input id="company" name="company" className="input" defaultValue={company} placeholder="Acme" />
          </div>
          <div className="field">
            <label htmlFor="location">Location</label>
            <input id="location" name="location" className="input" defaultValue={location} placeholder="Dubai" />
          </div>
          <div className="field">
            <label htmlFor="profile_id">Profile</label>
            <select id="profile_id" name="profile_id" className="select" defaultValue={profileId}>
              <option value="">Any</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="sort">Sort</label>
            <select id="sort" name="sort" className="select" defaultValue={sort}>
              {SORTS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="order">Order</label>
            <select id="order" name="order" className="select" defaultValue={order}>
              <option value="desc">Descending</option>
              <option value="asc">Ascending</option>
            </select>
          </div>
          <button className="button secondary" type="submit">
            Filter
          </button>
          <Link className="button ghost small" href="/approvals">
            Clear
          </Link>
        </form>

        {queue ? (
          queue.items.length === 0 ? (
            <div className="card">
              <div className="card-body">
                <EmptyState title="No approvals match this filter">
                  Queue rows are created when an active job passes the qualification threshold and
                  the eligibility gate is eligible or needs review. Re-score from Settings if the
                  queue is empty.
                </EmptyState>
              </div>
            </div>
          ) : (
            <>
              {queue.items.map((row) => {
                const match = row.match;
                const explanation = match?.explanation ?? null;
                const rules = match?.eligibility_reasons ?? row.eligibility_reasons ?? [];
                const hardBlockers = match?.hard_blockers ?? explanation?.hard_blockers ?? [];
                const score = row.score ?? match?.score ?? null;
                const passedThreshold = row.passed_threshold ?? match?.passed_threshold ?? null;
                const eligibilityStatus = row.eligibility_status ?? match?.eligibility_status ?? null;
                const recommendedCv = row.recommended_cv ?? match?.recommended_cv ?? null;
                const skipReason = row.skip_reason ?? match?.skip_reason ?? null;
                const sourceLabel = row.source ?? row.board ?? row.provider ?? "direct";
                return (
                  <section className="card" key={row.id}>
                    <div className="card-head">
                      <div>
                        <h2>
                          <Link href={`/jobs/${row.job_id}`} className="link">
                            {row.job_title ?? "Untitled role"}
                          </Link>
                        </h2>
                        <div className="cell-sub" style={{ marginTop: 4 }}>
                          {row.company_id ? (
                            <Link href={`/companies/${row.company_id}`} className="link">
                              {row.company_name ?? "Unknown company"}
                            </Link>
                          ) : (
                            row.company_name ?? "—"
                          )}
                          {row.location ? ` · ${row.location}` : ""}
                          {row.workplace_type ? ` · ${titleCase(row.workplace_type)}` : ""}
                        </div>
                      </div>
                      <div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                        <ApprovalStatusBadge status={row.approval_status} />
                        <EligibilityBadge status={eligibilityStatus} />
                        <Score value={score ?? 0} />
                      </div>
                    </div>
                    <div className="card-body">
                      <div className="cols">
                        <div className="stack">
                          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                            <span className="chip mono">source: {sourceLabel}</span>
                            <span className="chip mono">profile: {row.profile_name ?? "—"}</span>
                            <span className="chip mono">job: {row.job_status ?? "—"}</span>
                            {row.job_is_active === false ? <span className="badge bad">job inactive</span> : null}
                            {row.job_description_insufficient ? (
                              <span className="badge warn">thin description</span>
                            ) : null}
                            {row.decision_locked ? <span className="badge neutral">decision locked</span> : null}
                            {row.manual_handoff_reason ? (
                              <span className="badge ok">manual handoff ready</span>
                            ) : null}
                          </div>

                          <ExplanationPanel
                            score={score}
                            threshold={match?.threshold ?? explanation?.threshold}
                            passedThreshold={passedThreshold}
                            scoringVersion={match?.scoring_version}
                            eligibilityStatus={eligibilityStatus}
                            rules={rules}
                            explanation={explanation}
                            skipReason={skipReason}
                            hardBlockers={hardBlockers}
                            recommendedCv={recommendedCv}
                          />

                          {row.blocked_reason ? (
                            <div className="alert">
                              <strong>Last approval attempt blocked:</strong> {row.blocked_reason}
                            </div>
                          ) : null}
                          {row.manual_handoff_reason ? (
                            <div className="notice">
                              {row.manual_handoff_reason}
                              {row.approved_by ? ` · approved by ${row.approved_by}` : ""}
                              {row.approved_at ? (
                                <>
                                  {" "}
                                  · <Time value={row.approved_at} />
                                </>
                              ) : null}
                            </div>
                          ) : null}
                          {row.decision_reason ? (
                            <div className="cell-sub">
                              <strong>Decision note:</strong> {row.decision_reason}
                            </div>
                          ) : null}

                          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                            {(match?.matching_skills ?? []).map((skill) => (
                              <span className="badge ok" key={skill}>
                                {skill}
                              </span>
                            ))}
                            {(match?.missing_skills ?? []).map((skill) => (
                              <span className="badge neutral" key={`missing-${skill}`}>
                                missing: {skill}
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className="stack">
                          <div className="card" style={{ background: "var(--surface-softer)" }}>
                            <div className="card-body tight">
                              <dl className="kv" style={{ gridTemplateColumns: "110px minmax(0,1fr)" }}>
                                <dt>Queued</dt>
                                <dd>
                                  <Time value={row.created_at} />
                                  <div className="cell-sub">{relativeTime(row.created_at)}</div>
                                </dd>
                                <dt>Qualified</dt>
                                <dd>
                                  <Time value={row.qualified_at} />
                                </dd>
                                <dt>Latest event</dt>
                                <dd>
                                  {row.latest_event ? (
                                    <>
                                      <span className="mono">{row.latest_event.kind}</span>
                                      <div className="cell-sub">
                                        <Time value={row.latest_event.occurred_at} />
                                        {row.latest_event.note ? ` · ${row.latest_event.note}` : ""}
                                      </div>
                                    </>
                                  ) : (
                                    "—"
                                  )}
                                </dd>
                              </dl>
                            </div>
                          </div>

                          <div className="row" style={{ gap: 8 }}>
                            <Link href={`/jobs/${row.job_id}`} className="button secondary small">
                              Job &amp; evidence
                            </Link>
                            <Link href={`/applications/${row.id}`} className="button ghost small">
                              Application history →
                            </Link>
                            {row.job_url ? (
                              <a
                                className="button ghost small"
                                href={row.job_url}
                                target="_blank"
                                rel="noreferrer"
                              >
                                Original posting ↗
                              </a>
                            ) : null}
                          </div>

                          <ApprovalActions
                            applicationId={row.id}
                            approvalStatus={row.approval_status ?? "qualified"}
                            decisionLocked={Boolean(row.decision_locked)}
                          />
                        </div>
                      </div>
                    </div>
                  </section>
                );
              })}
              <div className="card">
                <Pagination
                  basePath="/approvals"
                  params={{ ...filterParams }}
                  page={page}
                  pageSize={PAGE_SIZE}
                  total={queue.total}
                />
              </div>
            </>
          )
        ) : null}
      </div>
    </>
  );
}
