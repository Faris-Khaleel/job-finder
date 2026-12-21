import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { CandidateProfile, JobList } from "@/lib/types";
import { formatSalary, relativeTime, titleCase } from "@/lib/format";
import {
  EmptyState,
  ErrorPanel,
  PageHeader,
  Pagination,
  Score,
} from "@/components/ui";
import { JobIntakeForm } from "@/components/job-intake";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

const PAGE_SIZE = 25;

const SORT_COLUMNS = [
  { key: "role", label: "Role", defaultOrder: "asc" },
  { key: "location", label: "Location", defaultOrder: "asc" },
  { key: "board", label: "Board", defaultOrder: "asc" },
  { key: "skills", label: "Skills", defaultOrder: "asc" },
  { key: "salary", label: "Salary", defaultOrder: "desc" },
  { key: "posted", label: "Posted", defaultOrder: "desc" },
  { key: "score", label: "Score", defaultOrder: "desc" },
] as const;

type JobSortKey = (typeof SORT_COLUMNS)[number]["key"];
type SortOrder = "asc" | "desc";

const DEFAULT_SORT_ORDER: Record<JobSortKey, SortOrder> = {
  role: "asc",
  location: "asc",
  board: "asc",
  skills: "asc",
  salary: "desc",
  posted: "desc",
  score: "desc",
};

export default async function JobsPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const query = one(params.q);
  const company = one(params.company);
  const city = one(params.city);
  const provider = one(params.provider);
  const board = one(params.board);
  const workplace = one(params.workplace_type);
  const minScore = one(params.min_score);
  const profileId = one(params.profile_id);
  const active = one(params.active);
  const page = Math.max(1, Number(one(params.page)) || 1);
  const showInactive = active === "all";
  const rawSort = one(params.sort);
  const sortKey: JobSortKey = SORT_COLUMNS.some((column) => column.key === rawSort)
    ? (rawSort as JobSortKey)
    : "score";
  const rawOrder = one(params.order);
  const sortOrder: SortOrder =
    rawOrder === "asc" || rawOrder === "desc" ? rawOrder : DEFAULT_SORT_ORDER[sortKey];

  const search = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String((page - 1) * PAGE_SIZE),
    sort: sortKey,
    order: sortOrder,
  });
  if (query) search.set("q", query);
  if (company) search.set("company", company);
  if (city) search.set("city", city);
  if (provider) search.set("provider", provider);
  if (board) search.set("board", board);
  if (workplace) search.set("workplace_type", workplace);
  if (minScore) search.set("min_score", minScore);
  if (profileId) search.set("profile_id", profileId);
  if (showInactive) search.set("active", "all");

  const filterParams = {
    q: query,
    company,
    city,
    provider,
    board,
    workplace_type: workplace,
    min_score: minScore,
    profile_id: profileId,
    active,
  };

  const sortHref = (key: JobSortKey) => {
    const nextOrder: SortOrder =
      sortKey === key ? (sortOrder === "asc" ? "desc" : "asc") : DEFAULT_SORT_ORDER[key];
    const next = new URLSearchParams();
    for (const [name, value] of Object.entries({
      ...filterParams,
      sort: key,
      order: nextOrder,
    })) {
      if (value) next.set(name, value);
    }
    return `/jobs?${next.toString()}`;
  };

  const [jobsResult, profilesResult] = await Promise.all([
    tryApi<JobList>(`/api/jobs?${search.toString()}`),
    tryApi<CandidateProfile[]>("/api/candidate-profiles"),
  ]);
  const jobs = jobsResult.data;
  const profiles = profilesResult.data ?? [];
  const selectedProfile = profiles.find((item) => item.id === profileId);

  return (
    <>
      <PageHeader
        title="Jobs"
        description="Job board postings deduplicated across providers with preserved source URLs, match scores and job-specific contacts."
        actions={
          <>
            <Link href="/applications" className="button secondary">
              Applications
            </Link>
            <Link href="/campaigns" className="button primary">
              Configure discovery
            </Link>
          </>
        }
      />

      <div className="stack">
        <JobIntakeForm />

        <form className="card filters" method="get">
          <div className="field grow">
            <label htmlFor="q">Role, company or keyword</label>
            <input id="q" name="q" className="input" defaultValue={query} placeholder="QA Automation Engineer" />
          </div>
          <div className="field">
            <label htmlFor="company">Company</label>
            <input id="company" name="company" className="input" defaultValue={company} placeholder="Acme" />
          </div>
          <div className="field">
            <label htmlFor="city">City</label>
            <input id="city" name="city" className="input" defaultValue={city} placeholder="Dubai" />
          </div>
          <div className="field">
            <label htmlFor="provider">Provider</label>
            <select id="provider" name="provider" className="select" defaultValue={provider}>
              <option value="">Any</option>
              <option value="jobspy">JobSpy</option>
              <option value="ats">ATS / direct</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="board">Board</label>
            <select id="board" name="board" className="select" defaultValue={board}>
              <option value="">Any</option>
              <option value="bayt">Bayt</option>
              <option value="linkedin">LinkedIn</option>
              <option value="indeed">Indeed</option>
              <option value="glassdoor">Glassdoor</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="workplace_type">Workplace</label>
            <select id="workplace_type" name="workplace_type" className="select" defaultValue={workplace}>
              <option value="">Any</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">On-site</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="profile_id">Match profile</label>
            <select id="profile_id" name="profile_id" className="select" defaultValue={profileId}>
              <option value="">Any</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ width: 90 }}>
            <label htmlFor="min_score">Min score</label>
            <input
              id="min_score"
              name="min_score"
              type="number"
              className="input"
              min={0}
              max={100}
              defaultValue={minScore}
            />
          </div>
          <div className="field">
            <label htmlFor="active">Listing state</label>
            <select id="active" name="active" className="select" defaultValue={active}>
              <option value="">Active only</option>
              <option value="all">Active + inactive</option>
            </select>
          </div>
          <input type="hidden" name="sort" value={sortKey} />
          <input type="hidden" name="order" value={sortOrder} />
          <button className="button secondary" type="submit">
            Filter
          </button>
          {Object.keys(params).length > 0 ? (
            <Link className="button ghost small" href="/jobs">
              Clear
            </Link>
          ) : null}
        </form>

        {jobsResult.error ? <ErrorPanel message={jobsResult.error} /> : null}
        {selectedProfile && !profileId ? null : selectedProfile ? (
          <div className="notice">
            Ranking against <strong>{selectedProfile.name}</strong> ·{" "}
            {selectedProfile.cvs.length} CV{selectedProfile.cvs.length === 1 ? "" : "s"} configured
          </div>
        ) : null}

        {jobs ? (
          <section className="card">
            <div className="card-head">
              <h2>{jobs.total.toLocaleString()} job{jobs.total === 1 ? "" : "s"}</h2>
              <span className="mono faint">
                {profiles.length} candidate profile{profiles.length === 1 ? "" : "s"}
              </span>
            </div>
            {jobs.items.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No jobs match this filter">
                  Configure a campaign with search terms and boards, then run job discovery.
                </EmptyState>
              </div>
            ) : (
              <>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        {SORT_COLUMNS.map((column) => {
                          const activeSort = sortKey === column.key;
                          const nextOrder: SortOrder = activeSort
                            ? sortOrder === "asc"
                              ? "desc"
                              : "asc"
                            : column.defaultOrder;
                          return (
                            <th
                              key={column.key}
                              className={column.key === "score" ? "num" : undefined}
                              aria-sort={
                                activeSort
                                  ? sortOrder === "asc"
                                    ? "ascending"
                                    : "descending"
                                  : "none"
                              }
                            >
                              <Link
                                href={sortHref(column.key)}
                                className={`sort-head${activeSort ? " active" : ""}`}
                                aria-label={`Sort by ${column.label} ${nextOrder === "asc" ? "ascending" : "descending"}`}
                              >
                                {column.label}
                                <span className="sort-indicator" aria-hidden="true">
                                  {activeSort ? (sortOrder === "asc" ? "↑" : "↓") : "↕"}
                                </span>
                              </Link>
                            </th>
                          );
                        })}
                      </tr>
                    </thead>
                    <tbody>
                      {jobs.items.map((job) => {
                        const salary = formatSalary(
                          job.salary_min,
                          job.salary_max,
                          job.salary_currency,
                          job.salary_interval,
                        );
                        return (
                          <tr key={job.id}>
                            <td>
                              <Link href={`/jobs/${job.id}`} className="link cell-title">
                                {job.title}
                              </Link>
                              <div className="cell-sub">
                                {job.company_id ? (
                                  <Link href={`/companies/${job.company_id}`} className="link">
                                    {job.company_name ?? "Unknown company"}
                                  </Link>
                                ) : (
                                  job.company_name ?? "—"
                                )}
                                {job.status && job.status !== "open" ? (
                                  <span className="badge neutral" style={{ marginLeft: 6 }}>
                                    {job.status}
                                  </span>
                                ) : null}
                                {job.description_insufficient ? (
                                  <span className="badge warn" style={{ marginLeft: 6 }}>
                                    thin description
                                  </span>
                                ) : null}
                                {job.repost_of_id ? (
                                  <span className="badge info" style={{ marginLeft: 6 }}>
                                    repost
                                  </span>
                                ) : null}
                                {!job.is_active && job.status === "open" ? (
                                  <span className="badge neutral" style={{ marginLeft: 6 }}>
                                    inactive
                                  </span>
                                ) : null}
                              </div>
                            </td>
                            <td className="dim nowrap">
                              {[job.location_city, job.location_country].filter(Boolean).join(", ") ||
                                job.location ||
                                "—"}
                              {job.workplace_type ? (
                                <div className="cell-sub">{titleCase(job.workplace_type)}</div>
                              ) : null}
                            </td>
                            <td className="mono faint nowrap">
                              {job.board ?? job.provider ?? job.source ?? "direct"}
                              {job.provider && job.board ? (
                                <div className="cell-sub">{job.provider}</div>
                              ) : null}
                            </td>
                            <td className="dim">
                              {(job.skills ?? []).slice(0, 4).join(", ") || "—"}
                              {(job.skills?.length ?? 0) > 4 ? "…" : ""}
                            </td>
                            <td className="mono dim nowrap">{salary ?? "—"}</td>
                            <td className="dim nowrap">{relativeTime(job.posted_at)}</td>
                            <td className="num">
                              <Score value={job.relevance_score ?? 0} />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  basePath="/jobs"
                  params={{
                    ...filterParams,
                    sort: sortKey,
                    order: sortOrder,
                  }}
                  page={page}
                  pageSize={PAGE_SIZE}
                  total={jobs.total}
                />
              </>
            )}
          </section>
        ) : null}
      </div>
    </>
  );
}
