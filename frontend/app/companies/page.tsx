import Link from "next/link";
import { tryApi } from "@/lib/api";
import type { Company, Page } from "@/lib/types";
import {
  EmptyState,
  ErrorPanel,
  PageHeader,
  Pagination,
  ReviewBadge,
  Time,
} from "@/components/ui";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

export default async function CompaniesPage({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  const query = one(params.q);
  const industry = one(params.industry);
  const review = one(params.review_status);
  const uaeOnly = one(params.uae_only) === "1";
  const page = Math.max(1, Number(one(params.page)) || 1);

  const search = new URLSearchParams({ page: String(page), page_size: "25" });
  if (query) search.set("query", query);
  if (industry) search.set("industry", industry);
  if (review) search.set("review_status", review);
  if (uaeOnly) search.set("uae_only", "true");

  const { data, error } = await tryApi<Page<Company>>(`/api/companies?${search.toString()}`);

  return (
    <>
      <PageHeader
        eyebrow="Entity graph"
        title="Companies"
        description="Deduplicated by registrable domain. Every field carries the source URL that produced it."
        actions={
          <Link href="/campaigns" className="button secondary">
            Discover more
          </Link>
        }
      />

      <div className="stack">
        <form className="card filters" method="get">
          <div className="field grow">
            <label htmlFor="q">Search name or domain</label>
            <input id="q" name="q" className="input" defaultValue={query} placeholder="tabby.ai" />
          </div>
          <div className="field">
            <label htmlFor="industry">Industry</label>
            <input id="industry" name="industry" className="input" defaultValue={industry} placeholder="Fintech" />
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
          <label className="check" style={{ paddingBottom: 9 }}>
            <input type="checkbox" name="uae_only" value="1" defaultChecked={uaeOnly} /> UAE only
          </label>
          <button className="button secondary" type="submit">
            Filter
          </button>
        </form>

        {error ? <ErrorPanel message={error} /> : null}

        {data ? (
          <section className="card">
            <div className="card-head">
              <h2>{data.total.toLocaleString()} compan{data.total === 1 ? "y" : "ies"}</h2>
              <span className="mono faint">page {data.page}</span>
            </div>
            {data.items.length === 0 ? (
              <div className="card-body">
                <EmptyState title="No companies match this filter">
                  Seed companies with <span className="mono">leadforge seed</span> or add one through
                  the API.
                </EmptyState>
              </div>
            ) : (
              <>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Company</th>
                        <th>Industry</th>
                        <th>Location</th>
                        <th className="num">People</th>
                        <th className="num">Jobs</th>
                        <th className="num">Conf.</th>
                        <th>Review</th>
                        <th>Enriched</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.items.map((company) => (
                        <tr key={company.id}>
                          <td>
                            <Link href={`/companies/${company.id}`} className="link cell-title">
                              {company.name}
                            </Link>
                            <div className="cell-sub mono">{company.domain}</div>
                          </td>
                          <td className="dim">{company.industry ?? "—"}</td>
                          <td className="dim nowrap">
                            {[company.hq_city, company.hq_country].filter(Boolean).join(", ") || "—"}
                          </td>
                          <td className="num">{company.people_count ?? 0}</td>
                          <td className="num">{company.open_jobs ?? 0}</td>
                          <td className="num dim">{company.confidence.toFixed(2)}</td>
                          <td>
                            <ReviewBadge status={company.review_status} />
                          </td>
                          <td className="dim nowrap">
                            <Time value={company.last_enriched_at ?? company.discovered_at} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  basePath="/companies"
                  params={{ q: query, industry, review_status: review, uae_only: uaeOnly ? "1" : undefined }}
                  page={data.page}
                  pageSize={data.page_size}
                  total={data.total}
                />
              </>
            )}
          </section>
        ) : null}

      </div>
    </>
  );
}
