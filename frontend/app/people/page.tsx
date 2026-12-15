import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Company, Page, Person } from "@/lib/types";
import { departmentShort, initials, trimEmployer } from "@/lib/format";
import {
  ClassificationBadge,
  EmptyState,
  ErrorPanel,
  OutreachBadge,
  PageHeader,
  Pagination,
  ReviewBadge,
  Score,
} from "@/components/ui";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

export default async function PeoplePage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const query = one(params.q);
  const companyId = one(params.company_id);
  const department = one(params.department);
  const review = one(params.review_status);
  const outreach = one(params.outreach_status);
  const minScore = one(params.min_score);
  const page = Math.max(1, Number(one(params.page)) || 1);

  const search = new URLSearchParams({ page: String(page), page_size: "25" });
  if (query) search.set("query", query);
  if (companyId) search.set("company_id", companyId);
  if (department) search.set("department", department);
  if (review) search.set("review_status", review);
  if (outreach) search.set("outreach_status", outreach);
  if (minScore) search.set("min_score", minScore);

  const [peopleResult, companiesResult] = await Promise.all([
    tryApi<Page<Person>>(`/api/people?${search.toString()}`),
    tryApi<Page<Company>>("/api/companies?page_size=200&uae_only=true"),
  ]);

  const people = peopleResult.data;
  const companies = companiesResult.data?.items ?? [];
  const selectedCompany = companies.find((company) => company.id === companyId);

  return (
    <>
      <PageHeader
        eyebrow="Contact graph"
        title="People"
        description="Profiles are linked to a company through evidence, then scored. Approval is a human decision and is required before export."
        actions={
          <a className="button secondary" href="/api/proxy/export/approved?format=csv">
            Export approved CSV
          </a>
        }
      />

      <div className="stack">
        <form className="card filters" method="get">
          <div className="field grow">
            <label htmlFor="q">Name or title</label>
            <input id="q" name="q" className="input" defaultValue={query} placeholder="QA manager" />
          </div>
          <div className="field">
            <label htmlFor="company">Company</label>
            <select id="company" name="company_id" className="select" defaultValue={companyId}>
              <option value="">All companies</option>
              {companies.map((company) => (
                <option key={company.id} value={company.id}>
                  {company.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="department">Department</label>
            <select id="department" name="department" className="select" defaultValue={department}>
              <option value="">Any</option>
              <option value="quality_assurance">Quality assurance</option>
              <option value="engineering">Engineering</option>
              <option value="integration">Integration</option>
              <option value="human_resources">Human resources</option>
              <option value="other">Other</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="review_status">Review</label>
            <select id="review_status" name="review_status" className="select" defaultValue={review}>
              <option value="">Any</option>
              <option value="pending">Pending</option>
              <option value="needs_review">Needs review</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="outreach_status">Outreach</label>
            <select id="outreach_status" name="outreach_status" className="select" defaultValue={outreach}>
              <option value="">Any</option>
              <option value="not_eligible">Not eligible</option>
              <option value="needs_review">Needs review</option>
              <option value="approved">Approved</option>
              <option value="suppressed">Suppressed</option>
            </select>
          </div>
          <div className="field" style={{ width: 90 }}>
            <label htmlFor="min_score">Min score</label>
            <input id="min_score" name="min_score" type="number" className="input" min={0} max={100} defaultValue={minScore} />
          </div>
          <button className="button secondary" type="submit">
            Filter
          </button>
          {companyId ? (
            <Link className="button ghost small" href="/people">
              Clear company
            </Link>
          ) : null}
        </form>

        {peopleResult.error ? <ErrorPanel message={peopleResult.error} /> : null}

        {selectedCompany ? (
          <div className="notice">
            Showing people at <strong>{selectedCompany.name}</strong> ·{" "}
            <Link href={`/companies/${selectedCompany.id}`} className="link">
              company record
            </Link>
          </div>
        ) : null}

        {people ? (
          <section className="card">
            <div className="card-head">
              <h2>{people.total.toLocaleString()} people</h2>
              <span className="mono faint">
                {people.items.filter((person) => person.review_status === "approved").length} approved on
                this page
              </span>
            </div>
            {people.items.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No people match this filter">
                  Run a campaign against a company to discover contacts.
                </EmptyState>
              </div>
            ) : (
              <>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Person</th>
                        <th>Department</th>
                        <th>Email</th>
                        <th className="num">Score</th>
                        <th>Review</th>
                        <th>Outreach</th>
                      </tr>
                    </thead>
                    <tbody>
                      {people.items.map((person) => (
                        <tr key={person.id}>
                          <td>
                            <div className="cell-main">
                              <span className="avatar">{initials(person.full_name)}</span>
                              <span style={{ minWidth: 0 }}>
                                <Link href={`/people/${person.id}`} className="link cell-title">
                                  {person.full_name}
                                </Link>
                                <div className="cell-sub">
                                  {trimEmployer(person.current_title, person.company_name) || "—"}
                                  {person.current_company_id ? (
                                    <>
                                      {" · "}
                                      <Link
                                        href={`/companies/${person.current_company_id}`}
                                        className="link"
                                      >
                                        {person.company_name ?? "—"}
                                      </Link>
                                    </>
                                  ) : null}
                                </div>
                              </span>
                            </div>
                          </td>
                          <td>
                            <span className="chip" title={person.department.replace(/_/g, " ")}>
                              {departmentShort(person.department)}
                            </span>
                            <div className="cell-sub">{person.seniority}</div>
                          </td>
                          <td>
                            <ClassificationBadge value={person.best_contact_classification} />
                            {person.email ? (
                              <div className="cell-sub mono cell-email" title={person.email}>
                                {person.email}
                              </div>
                            ) : null}
                          </td>
                          <td className="num">
                            <Score value={person.relevance_score} />
                          </td>
                          <td>
                            <ReviewBadge status={person.review_status} />
                          </td>
                          <td>
                            <OutreachBadge status={person.outreach_status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  basePath="/people"
                  params={{
                    q: query,
                    company_id: companyId,
                    department,
                    review_status: review,
                    outreach_status: outreach,
                    min_score: minScore,
                  }}
                  page={people.page}
                  pageSize={people.page_size}
                  total={people.total}
                />
              </>
            )}
          </section>
        ) : null}
      </div>
    </>
  );
}
